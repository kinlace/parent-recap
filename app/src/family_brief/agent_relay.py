"""The computer's side of the Agent Relay (ADR 0062, #1260): its one outbound connection to the
gateway, authenticated with the Household's Gateway Key, over which the gateway forwards each TLS
connection an agent opens to the Household's relay hostname, as encrypted bytes.

`open_connection` asks the gateway (`GET /v1/relay/connect`, `Upgrade: parent-recap-relay`) and
returns the connection with the relay hostname the gateway gave the Household. `serve` then
passes each forwarded stream to the computer's own TLS server at `local`, which holds the
certificate for that hostname, so TLS ends on the computer: the gateway sees only encrypted bytes.
That server is the Agent Connector's endpoint for the Household's address (relay_connector.py, #1263).
`local` can also choose the server from the stream's ClientHello (`client_hello`), which is how
Let's Encrypt's TLS-ALPN-01 challenge reaches the certificate keeper (relay_certificate.py, #1261).

The frames match ops/gateway/agent_relay.py's: kind, stream id and payload length, then the
payload. The gateway also sends, in CONTROL frames, its public key and the Household's grants as
they stand, which `Connection.access` keeps, to check each agent's access token without asking the
gateway (relay_tokens.py, #1262). `heard` is when the gateway last sent anything, and `ping` asks it
for a PONG, so the resident process that keeps the connection open (relay_process.py, #1264) can
tell a connection that went silent, as after Wi-Fi loss, from a quiet one.

A stream whose server on the computer stops reading is closed once MAX_BUFFERED bytes wait for
it, so it can't fill the computer's memory or hold up the other streams; the gateway does the same
for an agent that stops reading, and limits how often a key connects (RelayLimited) (#1267).
Nothing here logs, so nothing of a stream can reach a log. Nothing here runs unless a caller
opens the connection; the Agent Relay is off by default.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import ssl
import struct
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from .relay_tokens import Access

HEADER = struct.Struct("!BII")
OPEN, DATA, CLOSE, PING, PONG, CONTROL = 1, 2, 3, 4, 5, 6
MAX_PAYLOAD = 64 * 1024
UPGRADE = "parent-recap-relay"
CONNECT_PATH = "/v1/relay/connect"
TIMEOUT = 20.0
MAX_RECORD = 5 + 16384 + 256
# Bytes that may wait for the computer's own server before its stream is closed (#1267).
MAX_BUFFERED = 4 * 1024 * 1024

Address = tuple[str, int]
Local = Address | Callable[[bytes], Address]


def client_hello(record: bytes) -> tuple[str | None, list[str]]:
    """The server name (lowercased) and the ALPN protocols a TLS ClientHello record offers; (None,
    []) for what isn't one."""
    name: str | None = None
    protocols: list[str] = []
    try:
        if len(record) < 9 or record[0] != 0x16 or record[5] != 0x01:
            return None, []
        p = 9 + 2 + 32  # record header, handshake header, client version, random
        p += 1 + record[p]  # session id
        p += 2 + int.from_bytes(record[p:p + 2])  # cipher suites
        p += 1 + record[p]  # compression methods
        end = min(p + 2 + int.from_bytes(record[p:p + 2]), len(record))
        p += 2
        while p + 4 <= end:
            kind, length = int.from_bytes(record[p:p + 2]), int.from_bytes(record[p + 2:p + 4])
            p += 4
            body = record[p:p + length]
            if kind == 0:  # server_name: a list of (type, name); type 0 is a host name
                q = 2
                while q + 3 <= len(body):
                    n = int.from_bytes(body[q + 1:q + 3])
                    if body[q] == 0 and name is None:
                        name = body[q + 3:q + 3 + n].decode("ascii").lower().rstrip(".") or None
                    q += 3 + n
            elif kind == 16:  # application_layer_protocol_negotiation: a list of 8-bit-long names
                q = 2
                while q < len(body):
                    n = body[q]
                    protocols.append(body[q + 1:q + 1 + n].decode("ascii", "replace"))
                    q += 1 + n
            p += length
    except (IndexError, UnicodeDecodeError):
        return None, []
    return name, protocols


class RelayError(Exception):
    """The gateway couldn't be reached, or didn't open the connection."""


class RelayRefused(RelayError):
    """The gateway refused the Gateway Key: wrong, or turned off."""


class RelayLimited(RelayError):
    """The key connected too often; the gateway takes it again after `retry_after` seconds."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"the gateway takes this key's connection again in {retry_after} seconds")
        self.retry_after = retry_after


class Connection:
    """The open connection to the gateway; `host` is the Household's relay hostname, and `access`
    checks agents' tokens for its address with what the gateway sent."""

    def __init__(self, host: str, reader: asyncio.StreamReader,
                 writer: asyncio.StreamWriter) -> None:
        self.host = host
        self.access = Access(f"https://{host}/mcp")
        self.reader, self.writer = reader, writer
        self.lock = asyncio.Lock()
        self.streams: dict[int, asyncio.Queue[bytes | None]] = {}
        self.waiting: dict[int, int] = {}  # each stream's bytes not yet passed to its server
        self.running: dict[int, asyncio.Task[None]] = {}
        self.tasks: set[asyncio.Task[None]] = set()
        self.heard = time.monotonic()  # when the gateway last sent a frame, on the awake clock

    async def ping(self) -> None:
        """Asks the gateway for a PONG, which moves `heard` on."""
        await self.send(PING, 0)

    async def send(self, kind: int, stream: int, payload: bytes = b"") -> None:
        async with self.lock:
            self.writer.write(HEADER.pack(kind, stream, len(payload)) + payload)
            await self.writer.drain()

    def close(self) -> None:
        self.writer.close()

    async def serve(self, local: Local) -> None:
        """Passes each stream the gateway opens to `local`, until the gateway closes the
        connection or `close` is called. `local` is an address, or a function that picks one from
        the stream's first TLS record (its ClientHello)."""
        try:
            while True:
                kind, stream, length = HEADER.unpack(await self.reader.readexactly(HEADER.size))
                if length > MAX_PAYLOAD:
                    return
                payload = await self.reader.readexactly(length)
                self.heard = time.monotonic()
                if kind == OPEN:
                    queue: asyncio.Queue[bytes | None] = asyncio.Queue()
                    self.streams[stream] = queue
                    task = asyncio.create_task(self._stream(stream, queue, local))
                    self.tasks.add(task)
                    self.running[stream] = task
                    task.add_done_callback(self.tasks.discard)
                    task.add_done_callback(lambda _, s=stream: self.running.pop(s, None))
                elif kind == DATA and stream in self.streams:
                    self.waiting[stream] = self.waiting.get(stream, 0) + len(payload)
                    if self.waiting[stream] > MAX_BUFFERED:
                        # Its server isn't reading: the stream goes, the others carry on.
                        self.streams.pop(stream)
                        self.waiting.pop(stream, None)
                        if (task := self.running.get(stream)) is not None:
                            task.cancel()
                        await self.send(CLOSE, stream)
                    else:
                        self.streams[stream].put_nowait(payload)
                elif kind == CLOSE and stream in self.streams:
                    self.streams.pop(stream).put_nowait(None)
                    self.waiting.pop(stream, None)
                elif kind == PING:
                    await self.send(PONG, stream)
                elif kind == CONTROL:
                    with contextlib.suppress(ValueError, UnicodeDecodeError, RecursionError):
                        self.access.update(json.loads(payload))
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            return
        finally:
            self.writer.close()
            for task in list(self.tasks):
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)

    async def _stream(self, stream: int, queue: asyncio.Queue[bytes | None],
                      local: Local) -> None:
        first = b""
        if callable(local):
            while len(first) < 5 or len(first) < min(5 + int.from_bytes(first[3:5]), MAX_RECORD):
                chunk = await queue.get()
                if chunk is None:
                    self.streams.pop(stream, None)
                    return
                first += chunk
            local = local(first)
        try:
            reader, writer = await asyncio.open_connection(*local)
            writer.write(first)
        except OSError:
            self.streams.pop(stream, None)
            with contextlib.suppress(ConnectionError, OSError):
                await self.send(CLOSE, stream)
            return

        async def inbound() -> None:
            while (chunk := await queue.get()) is not None:
                writer.write(chunk)
                await writer.drain()
                if stream in self.waiting:
                    self.waiting[stream] -= len(chunk)

        async def outbound() -> None:
            while chunk := await reader.read(MAX_PAYLOAD):
                await self.send(DATA, stream, chunk)

        tasks = [asyncio.create_task(inbound()), asyncio.create_task(outbound())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            writer.close()
            self.waiting.pop(stream, None)
            if self.streams.pop(stream, None) is not None:
                with contextlib.suppress(ConnectionError, OSError):
                    await self.send(CLOSE, stream)


async def _ask(gateway_url: str, request: str, context: ssl.SSLContext | None
               ) -> tuple[str, dict[str, str], asyncio.StreamReader, asyncio.StreamWriter]:
    """Sends `request`, the head of a request with `{host}` for the Host header, to the gateway at
    `gateway_url` (https, or http on a test's localhost); the answer's status and headers, and the
    open stream."""
    url = urlsplit(gateway_url)
    secure = url.scheme == "https"
    if url.scheme not in ("https", "http") or not url.hostname:
        raise RelayError("the gateway's address must be an https URL")
    port = url.port or (443 if secure else 80)
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(
            url.hostname, port, ssl=(context or ssl.create_default_context()) if secure else None,
            server_hostname=url.hostname if secure else None), TIMEOUT)
        writer.write(request.replace("{host}", url.netloc, 1).encode())
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TIMEOUT)
    except (TimeoutError, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as e:
        raise RelayError(f"couldn't reach the gateway ({e.__class__.__name__})") from None
    lines = head.decode("latin-1").split("\r\n")
    status = lines[0].split(" ")[1] if len(lines[0].split(" ")) > 1 else ""
    headers = {n.strip().lower(): v.strip()
               for n, _, v in (line.partition(":") for line in lines[1:] if line)}
    return status, headers, reader, writer


async def open_connection(gateway_url: str, key: str,
                          context: ssl.SSLContext | None = None) -> Connection:
    """The connection to the gateway at `gateway_url` (https, or http on a test's localhost),
    under the Gateway Key `key`. Raises RelayRefused for a key the gateway refuses, RelayError
    when it can't be reached or answers otherwise."""
    status, headers, reader, writer = await _ask(
        gateway_url, f"GET {CONNECT_PATH} HTTP/1.1\r\nHost: {{host}}\r\nx-api-key: {key}\r\n"
        f"Connection: Upgrade\r\nUpgrade: {UPGRADE}\r\n\r\n", context)
    if status == "101" and headers.get("x-relay-host"):
        return Connection(headers["x-relay-host"], reader, writer)
    writer.close()
    if status == "401":
        raise RelayRefused("the gateway refused the Gateway Key")
    if status == "429":
        try:
            retry = max(1, int(headers.get("retry-after", "")))
        except ValueError:
            retry = 60
        raise RelayLimited(retry)
    raise RelayError(f"the gateway answered {status or 'nothing'}")


async def release(gateway_url: str, key: str, context: ssl.SSLContext | None = None) -> None:
    """Tells the gateway the family turned the relay off (#1265), under the Gateway Key `key`: it
    closes the key's connection, revokes every grant of the Household's address and forgets the
    address. Raises RelayRefused for a key the gateway refuses, RelayError when it can't be
    reached or couldn't revoke the grants yet (the address is then kept, to release again)."""
    status, _, _, writer = await _ask(
        gateway_url, f"DELETE {CONNECT_PATH} HTTP/1.1\r\nHost: {{host}}\r\nx-api-key: {key}\r\n"
        "Content-Length: 0\r\nConnection: close\r\n\r\n", context)
    writer.close()
    if status in ("200", "204"):
        return
    if status == "401":
        raise RelayRefused("the gateway refused the Gateway Key")
    raise RelayError(f"the gateway answered {status or 'nothing'}")
