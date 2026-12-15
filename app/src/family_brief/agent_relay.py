"""The computer's side of the Agent Relay (ADR 0062, #1260): its one outbound connection to the
gateway, authenticated with the Household's Gateway Key, over which the gateway forwards each TLS
connection an agent opens to the Household's relay hostname, as encrypted bytes.

`open_connection` asks the gateway (`GET /v1/relay/connect`, `Upgrade: parent-recap-relay`) and
returns the connection with the relay hostname the gateway gave the Household. `serve` then
passes each forwarded stream to the computer's own TLS server at `local`, which holds the
certificate for that hostname, so TLS ends on the computer: the gateway sees only encrypted bytes.

The frames match ops/gateway/agent_relay.py's: kind, stream id and payload length, then the
payload. Nothing here runs unless a caller opens the connection; the Agent Relay is off by
default, and the resident process that will keep it open is #1264.
"""
from __future__ import annotations

import asyncio
import contextlib
import ssl
import struct
from urllib.parse import urlsplit

HEADER = struct.Struct("!BII")
OPEN, DATA, CLOSE, PING, PONG = 1, 2, 3, 4, 5
MAX_PAYLOAD = 64 * 1024
UPGRADE = "parent-recap-relay"
CONNECT_PATH = "/v1/relay/connect"
TIMEOUT = 20.0


class RelayError(Exception):
    """The gateway couldn't be reached, or didn't open the connection."""


class RelayRefused(RelayError):
    """The gateway refused the Gateway Key: wrong, or turned off."""


class Connection:
    """The open connection to the gateway; `host` is the Household's relay hostname."""

    def __init__(self, host: str, reader: asyncio.StreamReader,
                 writer: asyncio.StreamWriter) -> None:
        self.host = host
        self.reader, self.writer = reader, writer
        self.lock = asyncio.Lock()
        self.streams: dict[int, asyncio.Queue[bytes | None]] = {}
        self.tasks: set[asyncio.Task[None]] = set()

    async def send(self, kind: int, stream: int, payload: bytes = b"") -> None:
        async with self.lock:
            self.writer.write(HEADER.pack(kind, stream, len(payload)) + payload)
            await self.writer.drain()

    def close(self) -> None:
        self.writer.close()

    async def serve(self, local: tuple[str, int]) -> None:
        """Passes each stream the gateway opens to `local`, until the gateway closes the
        connection or `close` is called."""
        try:
            while True:
                kind, stream, length = HEADER.unpack(await self.reader.readexactly(HEADER.size))
                if length > MAX_PAYLOAD:
                    return
                payload = await self.reader.readexactly(length)
                if kind == OPEN:
                    queue: asyncio.Queue[bytes | None] = asyncio.Queue()
                    self.streams[stream] = queue
                    task = asyncio.create_task(self._stream(stream, queue, local))
                    self.tasks.add(task)
                    task.add_done_callback(self.tasks.discard)
                elif kind == DATA and stream in self.streams:
                    self.streams[stream].put_nowait(payload)
                elif kind == CLOSE and stream in self.streams:
                    self.streams.pop(stream).put_nowait(None)
                elif kind == PING:
                    await self.send(PONG, stream)
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            return
        finally:
            self.writer.close()
            for task in list(self.tasks):
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)

    async def _stream(self, stream: int, queue: asyncio.Queue[bytes | None],
                      local: tuple[str, int]) -> None:
        try:
            reader, writer = await asyncio.open_connection(*local)
        except OSError:
            self.streams.pop(stream, None)
            with contextlib.suppress(ConnectionError, OSError):
                await self.send(CLOSE, stream)
            return

        async def inbound() -> None:
            while (chunk := await queue.get()) is not None:
                writer.write(chunk)
                await writer.drain()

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
            if self.streams.pop(stream, None) is not None:
                with contextlib.suppress(ConnectionError, OSError):
                    await self.send(CLOSE, stream)


async def open_connection(gateway_url: str, key: str,
                          context: ssl.SSLContext | None = None) -> Connection:
    """The connection to the gateway at `gateway_url` (https, or http on a test's localhost),
    under the Gateway Key `key`. Raises RelayRefused for a key the gateway refuses, RelayError
    when it can't be reached or answers otherwise."""
    url = urlsplit(gateway_url)
    secure = url.scheme == "https"
    if url.scheme not in ("https", "http") or not url.hostname:
        raise RelayError("the gateway's address must be an https URL")
    port = url.port or (443 if secure else 80)
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(
            url.hostname, port, ssl=(context or ssl.create_default_context()) if secure else None,
            server_hostname=url.hostname if secure else None), TIMEOUT)
        writer.write((f"GET {CONNECT_PATH} HTTP/1.1\r\nHost: {url.netloc}\r\n"
                      f"x-api-key: {key}\r\nConnection: Upgrade\r\nUpgrade: {UPGRADE}\r\n\r\n")
                     .encode())
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TIMEOUT)
    except (TimeoutError, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as e:
        raise RelayError(f"couldn't reach the gateway ({e.__class__.__name__})") from None
    lines = head.decode("latin-1").split("\r\n")
    status = lines[0].split(" ")[1] if len(lines[0].split(" ")) > 1 else ""
    headers = {n.strip().lower(): v.strip()
               for n, _, v in (line.partition(":") for line in lines[1:] if line)}
    if status == "101" and headers.get("x-relay-host"):
        return Connection(headers["x-relay-host"], reader, writer)
    writer.close()
    if status == "401":
        raise RelayRefused("the gateway refused the Gateway Key")
    raise RelayError(f"the gateway answered {status or 'nothing'}")
