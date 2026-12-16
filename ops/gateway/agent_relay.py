"""The Agent Relay (ADR 0062, #1260): a local Household's computer keeps one outbound connection to
the gateway, and the gateway forwards each TLS connection for that Household's relay hostname to
it, by the hostname the agent names in its ClientHello (SNI), as encrypted bytes it can't read.

Two listeners, both off unless AGENT_RELAY_SNI_LISTEN is set (README "The Agent Relay"):

- The computer's connection, on CONNECT_LISTEN (127.0.0.1:8084), behind Caddy at
  /v1/relay/connect, so it arrives over HTTPS: `GET /v1/relay/connect` with the Household's
  Gateway Key in `x-api-key` and `Upgrade: parent-recap-relay`. The key must be an active Bifrost
  virtual key (brief_relay.Bifrost), checked again every RECHECK_EVERY seconds, so revoking it
  closes the connection. The answer, `101 Switching Protocols`, names the Household's relay
  hostname in `x-relay-host`: a random label under AGENT_RELAY_DOMAIN, made the first time the key
  connects and kept for it (STATE_DIRECTORY/relay-hosts.json, the key's Bifrost id to the label),
  random because certificates are published in Certificate Transparency logs. A newer connection
  with the same key replaces the older one. After the 101 both sides speak in frames (`HEADER`):
  OPEN a stream, its DATA, CLOSE it, and PING/PONG to notice a dead connection.
- The agents' TLS connections, on AGENT_RELAY_SNI_LISTEN: the relay reads the ClientHello's
  server name and, for a relay hostname whose computer is connected, opens a stream over that
  computer's connection and passes the bytes both ways, the ClientHello first. Anything else is
  closed without an answer. The relay has no certificate for relay names: the computer holds its
  own and TLS ends there.

For the agents' sign-in (#1262), the relay also sends each computer, in a CONTROL frame, the
gateway's public key, with which the computer checks the access tokens the sign-in signed, and
its own Household's grants as they stand (family_brief/relay_tokens.py): when it connects, and
again whenever they change. It reads them every GRANTS_EVERY seconds from the hosted Agent
Connector's service (`GET /v1/relay/grants` on localhost), which holds the grants file, so a grant
revoked there, by its disconnect link or by `admin`, stops working on the computer in moments.
And the service, alone, may ask on CONNECT_LISTEN which Gateway Key a connected hostname is
(`GET /v1/relay/household?host=…`), to mail a sign-in code only to that key's confirmed
Recipients. Both are under the key the service shares with the relays (AGENTS_MAIL_KEY); without
it, neither is asked or answered.

Nothing of a stream is kept, and the log has per Household only when its computer connected and
disconnected, and for each stream its byte counts and how long it lasted.

Python's standard library only, like brief_relay.py, beside which it is installed and whose
Bifrost client it uses.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import signal
import struct
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from brief_relay import EX_CONFIG, Bifrost, JournalFormatter, Key, Refused

log = logging.getLogger("agent-relay")

# The frames after the 101: kind, stream id, payload length, then the payload.
HEADER = struct.Struct("!BII")
OPEN, DATA, CLOSE, PING, PONG = 1, 2, 3, 4, 5
# From the gateway only: JSON, the gateway's public key and the Household's grants (#1262).
CONTROL = 6
MAX_PAYLOAD = 64 * 1024
UPGRADE = "parent-recap-relay"
CONNECT_PATH = "/v1/relay/connect"
HOUSEHOLD_PATH = "/v1/relay/household"
# How often the grants are read from the agents service (#1262).
GRANTS_EVERY = 2.0
GRANTS_URL = "http://127.0.0.1:8083/v1/relay/grants"
HOSTS = "relay-hosts.json"
# 12 characters of 36: unguessable enough that a name in a CT log says nothing of the others.
LABEL_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789"
LABEL_LENGTH = 12
# How long a computer or an agent may take to say who it is.
HELLO_TIMEOUT = 10.0
MAX_REQUEST_HEAD = 8192
# A TLS record holds at most 2^14 bytes of plaintext; a ClientHello fits in one.
MAX_RECORD = 16384 + 256
# How often the key is checked again, and the connection pinged; a connection silent for
# DEAD_AFTER is closed, and its computer reconnects.
RECHECK_EVERY = 300.0
PING_EVERY = 30.0
DEAD_AFTER = 90.0
# Streams one computer may have open at once (rate limits per key are #1267's).
MAX_STREAMS = 100


# ── The ClientHello's server name

def server_name(record: bytes) -> str | None:
    """The host_name in a TLS ClientHello record's server_name extension, lowercased, or None."""
    try:
        if len(record) < 9 or record[0] != 0x16 or record[5] != 0x01:
            return None
        p = 9 + 2 + 32  # record header, handshake header, client version, random
        p += 1 + record[p]  # session id
        p += 2 + int.from_bytes(record[p:p + 2])  # cipher suites
        p += 1 + record[p]  # compression methods
        end = p + 2 + int.from_bytes(record[p:p + 2])
        p += 2
        while p + 4 <= min(end, len(record)):
            kind, length = int.from_bytes(record[p:p + 2]), int.from_bytes(record[p + 2:p + 4])
            p += 4
            if kind == 0:
                q, stop = p + 2, p + length
                while q + 3 <= stop:
                    name_type, n = record[q], int.from_bytes(record[q + 1:q + 3])
                    q += 3
                    if name_type == 0:
                        name = record[q:q + n].decode("ascii")
                        return name.lower().rstrip(".") if name else None
                    q += n
                return None
            p += length
    except (IndexError, UnicodeDecodeError):
        return None
    return None


async def read_client_hello(reader: asyncio.StreamReader) -> tuple[bytes, str | None]:
    """The first TLS record, as read, and the server name in it."""
    head = await reader.readexactly(5)
    length = int.from_bytes(head[3:5])
    if head[0] != 0x16 or length > MAX_RECORD:
        return head, None
    record = head + await reader.readexactly(length)
    return record, server_name(record)


# ── The relay hostnames

class Hosts:
    """Each key's relay label, made once and kept (STATE_DIRECTORY/relay-hosts.json)."""

    def __init__(self, state: Path) -> None:
        self.path = state / HOSTS
        try:
            self.labels: dict[str, str] = json.loads(self.path.read_text())
        except FileNotFoundError:
            self.labels = {}

    def label(self, key_id: str) -> str:
        if key_id not in self.labels:
            taken = set(self.labels.values())
            label = ""
            while not label or label in taken:
                label = "".join(secrets.choice(LABEL_CHARS) for _ in range(LABEL_LENGTH))
            self.labels[key_id] = label
            self.path.parent.mkdir(parents=True, exist_ok=True)
            part = self.path.with_suffix(".part")
            part.write_text(json.dumps(self.labels, indent=1, sort_keys=True))
            part.chmod(0o600)
            part.replace(self.path)
        return self.labels[key_id]


# ── A computer's connection

class Tunnel:
    """One computer's connection: the streams forwarded over it."""

    def __init__(self, key: Key, value: str, host: str, reader: asyncio.StreamReader,
                 writer: asyncio.StreamWriter) -> None:
        self.key, self.value, self.host = key, value, host
        self.reader, self.writer = reader, writer
        self.streams: dict[int, Counted] = {}
        self.next_id = 0
        self.lock = asyncio.Lock()
        self.closed = asyncio.Event()
        self.heard = time.monotonic()
        self.sent: dict[str, Any] | None = None  # the last grants sent it

    async def send(self, kind: int, stream: int, payload: bytes = b"") -> None:
        async with self.lock:
            self.writer.write(HEADER.pack(kind, stream, len(payload)) + payload)
            await self.writer.drain()

    def open_stream(self, agent: asyncio.StreamWriter) -> int | None:
        if self.closed.is_set() or len(self.streams) >= MAX_STREAMS:
            return None
        self.next_id = self.next_id % 0xFFFFFFFF + 1
        self.streams[self.next_id] = Counted(agent)
        return self.next_id

    def close_stream(self, stream: int) -> None:
        agent = self.streams.pop(stream, None)
        if agent is not None:
            agent.close()

    def close(self) -> None:
        if not self.closed.is_set():
            self.closed.set()
            self.writer.close()
            for stream in list(self.streams):
                self.close_stream(stream)

    async def read_frames(self) -> None:
        """What the computer sends: each stream's bytes to its agent, until it closes."""
        while True:
            kind, stream, length = HEADER.unpack(await self.reader.readexactly(HEADER.size))
            if length > MAX_PAYLOAD:
                return
            payload = await self.reader.readexactly(length)
            self.heard = time.monotonic()
            if kind == DATA:
                agent = self.streams.get(stream)
                if agent is not None:
                    try:
                        agent.write(payload)
                        await agent.drain()
                    except ConnectionError:
                        self.close_stream(stream)
                        await self.send(CLOSE, stream)
            elif kind == CLOSE:
                self.close_stream(stream)
            elif kind == PING:
                await self.send(PONG, stream)
            elif kind != PONG:
                return


# ── The relay

class AgentRelay:
    """`grants` reads the gateway's public key and every relay Household's grants from the agents
    service ({"key": …, "households": {hostname: {"serial": n, "grants": [id, …]}}}), and
    `agents_key` is the key that service asks with; without them, neither is done."""

    def __init__(self, keys: Bifrost, state: Path, domain: str,
                 recheck_every: float = RECHECK_EVERY, ping_every: float = PING_EVERY,
                 dead_after: float = DEAD_AFTER, grants: Callable[[], dict[str, Any]] | None = None,
                 grants_every: float = GRANTS_EVERY, agents_key: str = "") -> None:
        self.keys, self.domain = keys, domain.lower().strip(".")
        self.hosts = Hosts(state)
        self.recheck_every, self.ping_every, self.dead_after = recheck_every, ping_every, dead_after
        self.grants, self.grants_every, self.agents_key = grants, grants_every, agents_key
        self.latest: dict[str, Any] | None = None  # what `grants` read last
        self.grants_answer = True
        self.by_key: dict[str, Tunnel] = {}
        self.by_host: dict[str, Tunnel] = {}
        self.servers: list[asyncio.Server] = []
        self.tasks: list[asyncio.Task[None]] = []

    async def start(self, connect: tuple[str, int], sni: tuple[str, int]) -> None:
        self.servers = [await asyncio.start_server(self.computer, *connect),
                        await asyncio.start_server(self.agent, *sni)]
        if self.grants is not None:
            self.tasks.append(asyncio.create_task(self._read_grants()))

    @property
    def connect_address(self) -> tuple[str, int]:
        return self.servers[0].sockets[0].getsockname()[:2]

    @property
    def sni_address(self) -> tuple[str, int]:
        return self.servers[1].sockets[0].getsockname()[:2]

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        for server in self.servers:
            server.close()
        for tunnel in list(self.by_key.values()):
            tunnel.close()
        for server in self.servers:
            await server.wait_closed()

    # The computer's side

    async def computer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HELLO_TIMEOUT)
            except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
                return
            target = head.split(b"\r\n", 1)[0].split(b" ")
            if len(target) > 1 and target[1].split(b"?")[0] == HOUSEHOLD_PATH.encode():
                status, reason, body = self._household(head)
                data = json.dumps(body).encode()
                writer.write(f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
                             f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode() + data)
                await writer.drain()
                return
            try:
                key, value = await self._key(head)
            except Refused as e:
                writer.write(f"HTTP/1.1 {e.status} {e.reason}\r\nContent-Length: 0\r\n"
                             "Connection: close\r\n\r\n".encode())
                await writer.drain()
                log.info("relay refused outcome=%s", e.status)
                return
            host = f"{self.hosts.label(key.id)}.{self.domain}"
            tunnel = Tunnel(key, value, host, reader, writer)
            older = self.by_key.get(key.id)
            if older is not None:
                older.close()
                log.info("relay replaced household=%s", key.name)
            self.by_key[key.id] = self.by_host[host] = tunnel
            writer.write(("HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\n"
                          f"Upgrade: {UPGRADE}\r\nX-Relay-Host: {host}\r\n\r\n").encode())
            await writer.drain()
            await self._push(tunnel)  # before any stream: the key and the grants as they stand
            await self._hold(tunnel)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    async def _key(self, head: bytes) -> tuple[Key, str]:
        lines = head.decode("latin-1").split("\r\n")
        if lines[0].split(" ")[:2] != ["GET", CONNECT_PATH]:
            raise Refused(404, "Not Found")
        headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
        if headers.get("upgrade", "").lower() != UPGRADE:
            raise Refused(426, "Upgrade Required")
        value = headers.get("x-api-key", "")
        key = await asyncio.to_thread(self.keys.key, value) if value else None
        if key is None:
            raise Refused(401, "Unauthorized")
        return key, value

    def _household(self, head: bytes) -> tuple[int, str, dict[str, Any]]:
        """GET /v1/relay/household?host=…, for the agents service only: the Gateway Key of the
        computer connected for that hostname, which the service's sign-in mails a code for."""
        lines = head.decode("latin-1").split("\r\n")
        headers = {n.strip().lower(): v.strip() for n, _, v in (line.partition(":") for line in lines[1:])}
        given = headers.get("x-agents-key", "")
        if not self.agents_key:
            return 404, "Not Found", {"error": "not found"}
        if not given or not secrets.compare_digest(given.encode(), self.agents_key.encode()):
            return 401, "Unauthorized", {"error": "missing or wrong key"}
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(lines[0].split(" ")[1]).query)
        host = (query.get("host") or [""])[0].lower().rstrip(".")
        tunnel = self.by_host.get(host)
        if lines[0].split(" ")[0] != "GET" or tunnel is None or tunnel.closed.is_set():
            return 404, "Not Found", {"error": "no computer is connected for that hostname"}
        return 200, "OK", {"key_id": tunnel.key.id, "name": tunnel.key.name}

    # The gateway's key and each Household's grants (#1262)

    async def _read_grants(self) -> None:
        while True:
            await self._refresh()
            await asyncio.sleep(self.grants_every)

    async def _refresh(self) -> None:
        """Reads the grants, and sends each connected computer its own if they changed. When the
        service doesn't answer, the last ones read stay."""
        try:
            got = await asyncio.to_thread(self.grants)  # type: ignore[arg-type]
            if not isinstance(got, dict) or not isinstance(got.get("key"), str) \
                    or not isinstance(got.get("households"), dict):
                raise ValueError("not the grants")
        except Exception as e:  # noqa: BLE001 - keep the last, ask again
            if self.grants_answer:
                log.warning("relay grants unread (%s)", e.__class__.__name__)
            self.grants_answer = False
            return
        if not self.grants_answer:
            log.info("relay grants read again")
        self.grants_answer = True
        self.latest = got
        for tunnel in list(self.by_key.values()):
            await self._push(tunnel)

    def _snapshot(self, host: str) -> dict[str, Any] | None:
        if self.latest is None:
            return None
        mine = self.latest["households"].get(host)
        mine = mine if isinstance(mine, dict) else {}
        serial, grants = mine.get("serial"), mine.get("grants")
        return {"key": self.latest["key"], "serial": serial if isinstance(serial, int) else 0,
                "grants": sorted(g for g in grants if isinstance(g, str)) if isinstance(grants, list) else []}

    async def _push(self, tunnel: Tunnel) -> None:
        sent = self._snapshot(tunnel.host)
        if sent is None or sent == tunnel.sent or tunnel.closed.is_set():
            return
        tunnel.sent = sent
        with contextlib.suppress(ConnectionError):
            await tunnel.send(CONTROL, 0, json.dumps(sent).encode())

    async def _hold(self, tunnel: Tunnel) -> None:
        since = time.monotonic()
        log.info("relay connected household=%s", tunnel.key.name)
        tasks = [asyncio.create_task(tunnel.read_frames()),
                 asyncio.create_task(self._ping(tunnel)),
                 asyncio.create_task(self._recheck(tunnel)),
                 asyncio.create_task(tunnel.closed.wait())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            tunnel.close()
            if self.by_key.get(tunnel.key.id) is tunnel:
                del self.by_key[tunnel.key.id]
                del self.by_host[tunnel.host]
            log.info("relay disconnected household=%s seconds=%.0f", tunnel.key.name,
                     time.monotonic() - since)

    async def _ping(self, tunnel: Tunnel) -> None:
        while True:
            await asyncio.sleep(self.ping_every)
            if time.monotonic() - tunnel.heard > self.dead_after:
                return
            await tunnel.send(PING, 0)

    async def _recheck(self, tunnel: Tunnel) -> None:
        while True:
            await asyncio.sleep(self.recheck_every)
            try:
                key = await asyncio.to_thread(self.keys.key, tunnel.value)
            except Refused:
                continue  # Bifrost didn't answer: keep the connection, ask again later
            if key is None or key.id != tunnel.key.id:
                log.info("relay key-off household=%s", tunnel.key.name)
                return

    # The agent's side

    async def agent(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                hello, name = await asyncio.wait_for(read_client_hello(reader), HELLO_TIMEOUT)
            except (TimeoutError, asyncio.IncompleteReadError, ConnectionError):
                return
            tunnel = self.by_host.get(name or "")
            stream = tunnel.open_stream(writer) if tunnel is not None else None
            if tunnel is None or stream is None:
                return
            await self._forward(tunnel, stream, hello, reader)
        finally:
            writer.close()

    async def _forward(self, tunnel: Tunnel, stream: int, hello: bytes,
                       reader: asyncio.StreamReader) -> None:
        since, bytes_in = time.monotonic(), len(hello)
        counted = tunnel.streams[stream]
        try:
            await tunnel.send(OPEN, stream)
            await tunnel.send(DATA, stream, hello)
            while stream in tunnel.streams:
                chunk = await reader.read(MAX_PAYLOAD)
                if not chunk:
                    break
                bytes_in += len(chunk)
                await tunnel.send(DATA, stream, chunk)
            if stream in tunnel.streams:
                tunnel.streams.pop(stream)
                await tunnel.send(CLOSE, stream)
        except ConnectionError:
            tunnel.streams.pop(stream, None)
            with contextlib.suppress(ConnectionError):
                if not tunnel.closed.is_set():
                    await tunnel.send(CLOSE, stream)
        finally:
            log.info("relay stream household=%s bytes_in=%d bytes_out=%d seconds=%.1f",
                     tunnel.key.name, bytes_in, counted.written, time.monotonic() - since)


class Counted:
    """The agent's writer, counting the bytes the computer sent it."""

    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self.writer, self.written = writer, 0

    def write(self, data: bytes) -> None:
        self.written += len(data)
        self.writer.write(data)

    async def drain(self) -> None:
        await self.writer.drain()

    def close(self) -> None:
        self.writer.close()


# ── The service

def read_grants(url: str, key: str) -> Callable[[], dict[str, Any]]:
    """The agents service's GET /v1/relay/grants, under the key it shares with the relays."""
    def read() -> dict[str, Any]:
        request = urllib.request.Request(url, headers={"x-agents-key": key})
        with urllib.request.urlopen(request, timeout=5) as r:
            return json.loads(r.read(1024 * 1024))
    return read


def _address(value: str) -> tuple[str, int]:
    host, _, port = value.rpartition(":")
    return host.strip("[]") or "0.0.0.0", int(port)


async def serve(relay: AgentRelay, connect: tuple[str, int], sni: tuple[str, int]) -> None:
    await relay.start(connect, sni)
    log.info("the Agent Relay listens: computers on %s:%d, agents on %s:%d",
             *relay.connect_address, *relay.sni_address)
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stopped.set)
    await stopped.wait()
    await relay.stop()


def main() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JournalFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    env = os.environ
    sni = env.get("AGENT_RELAY_SNI_LISTEN", "")
    if not sni:
        log.error("the Agent Relay is off: AGENT_RELAY_SNI_LISTEN is not set (README \"The Agent Relay\")")
        sys.exit(EX_CONFIG)
    missing = [v for v in ("BIFROST_ADMIN_USERNAME", "BIFROST_ADMIN_PASSWORD") if not env.get(v)]
    if missing:
        log.error("missing %s", ", ".join(missing))
        sys.exit(EX_CONFIG)
    keys = Bifrost(env.get("BIFROST_URL", "http://127.0.0.1:8080"),
                   env["BIFROST_ADMIN_USERNAME"], env["BIFROST_ADMIN_PASSWORD"])
    # The key the agents service shares with the relays (/etc/parent-recap-agents/mail.env): without
    # it no computer gets the gateway's key or its grants, so none takes a token (#1262).
    agents_key = env.get("AGENTS_MAIL_KEY", "")
    if not agents_key:
        log.warning("AGENTS_MAIL_KEY is not set: no computer gets the sign-in's key or grants")
    relay = AgentRelay(keys, Path(env.get("STATE_DIRECTORY", ".")),
                       env.get("AGENT_RELAY_DOMAIN", "relay.parentrecap.com"),
                       grants=read_grants(env.get("AGENT_RELAY_GRANTS_URL", GRANTS_URL), agents_key)
                       if agents_key else None, agents_key=agents_key)
    asyncio.run(serve(relay, _address(env.get("AGENT_RELAY_CONNECT_LISTEN", "127.0.0.1:8084")),
                      _address(sni)))


if __name__ == "__main__":
    main()
