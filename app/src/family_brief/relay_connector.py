"""The Agent Connector at a relay Household's own address (ADR 0062, #1263): the computer serves the
remote MCP endpoint `https://<relay hostname>/mcp` over TLS on its relay connection, checks each
agent's access token itself, and answers through the local Agent Connector.

The gateway forwards each agent's TLS connection, still encrypted, over the computer's connection
(agent_relay.py); `Endpoint` is the TLS server those streams reach, with the certificate the
computer keeps for its hostname (relay_certificate.py's `Keeper.context`). It speaks the part of
MCP's Streamable HTTP transport the hosted Agent Connector speaks (agent_service.py): a POST to
`/mcp` with one JSON-RPC message, answered with JSON, never an event stream; `GET /mcp` and
`DELETE /mcp` answer 405. Its Protected Resource Metadata (RFC 9728), at
`/.well-known/oauth-protected-resource` and `…/mcp`, names the gateway as the authorization
server, so an agent signs in there exactly as for a Hosted Household.

Each POST's bearer token is checked here with what the gateway last sent over the connection
(relay_tokens.Access): its signature with the gateway's public key, this address as audience,
scope read, not expired, and a grant that stands, so a revoked grant stops at once. Nothing is
asked of the gateway per call. Until the gateway has sent its key and the Household's grants, no
token is taken (503).

A call that passes is answered by `agent_connector.handle` with the Household's config read
anew, as `parent-recap agent-connector` over stdio answers it: the same tools, the AI filter for
agents (ADR 0056), the names switch and the local refresh rules (ADR 0055). The answer to
`initialize` also tells the agent that an unreachable connector means the computer is off, asleep
or offline, or the relay turned off, and that a family with a Hosted Household can add the hosted
connector too (`agent_connector.RELAY_NOTE`, #1267); each tool's description repeats the first part
in a sentence (`agent_connector.RELAY_TOOL_NOTE`, #1356). One call at a time;
another waits a few seconds, then gets 429. A call gets 30 seconds, a refresh 90.

Nothing here runs unless a caller starts it; the Agent Relay is off by default, and the resident
process that keeps the connection and this endpoint up is #1264. It logs nothing of a request but
what went wrong: never a token, a tool's arguments or an answer.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import ssl
import threading
from collections.abc import Callable
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import agent_connector
from .agent_relay import Address, Connection, Local
from .config import Config
from .relay_tokens import SCOPE, Access

log = logging.getLogger(__name__)

MCP = "/mcp"
PROTECTED_RESOURCE = "/.well-known/oauth-protected-resource"
# The methods an agent may ask; anything else, such as the hosted service's own, isn't found.
METHODS = frozenset({"initialize", "ping", "tools/list", "tools/call"})
MAX_HEAD = 16 * 1024
MAX_BODY = 64 * 1024
HANDSHAKE_SECONDS = 20.0
IDLE_SECONDS = 60.0  # how long a kept-alive connection waits for its next request
CALL_SECONDS = 30.0
REFRESH_SECONDS = 90.0  # refresh reads the Sources again
WAIT_SECONDS = 5.0
NOT_READY_RETRY = "30"
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}

Answer = Callable[[dict[str, Any]], dict[str, Any] | None]


class _Busy(Exception):
    pass


def local(load: Callable[[], Config]) -> Answer:
    """The local Agent Connector's answer to one JSON-RPC message, with the config `load` gives
    read anew for each, so a change in `manage` applies to the next call."""
    def answer(request: dict[str, Any]) -> dict[str, Any] | None:
        cfg = load()
        out = agent_connector.handle(cfg, request, lambda: datetime.now(ZoneInfo(cfg.timezone)))
        result = out.get("result") if out is not None else None
        if not isinstance(result, dict):
            return out
        if request.get("method") == "initialize":
            result["instructions"] += " " + agent_connector.RELAY_NOTE
        elif request.get("method") == "tools/list":  # copies: the tools are the local connector's own
            result["tools"] = [{**tool, "description": f"{tool['description']} {agent_connector.RELAY_TOOL_NOTE}"}
                               for tool in result["tools"]]
        return out
    return answer


class Endpoint:
    """The TLS server for `host`'s relay address: tokens checked with `access`, the gateway at
    `issuer` named as the authorization server, calls answered by `answer`."""

    def __init__(self, host: str, access: Access, issuer: str, context: ssl.SSLContext, answer: Answer, *,
                 call_seconds: float = CALL_SECONDS, refresh_seconds: float = REFRESH_SECONDS,
                 wait_seconds: float = WAIT_SECONDS) -> None:
        self.host, self.access, self.issuer = host.lower(), access, issuer.rstrip("/")
        self.context, self.answer = context, answer
        self.call_seconds, self.refresh_seconds, self.wait_seconds = call_seconds, refresh_seconds, wait_seconds
        self.resource = f"https://{self.host}{MCP}"
        self.metadata_url = f"https://{self.host}{PROTECTED_RESOURCE}"
        self._turn = threading.Lock()
        self._server: asyncio.Server | None = None

    async def start(self) -> Address:
        """Listens on 127.0.0.1, which only `Connection.serve` reaches; returns the address."""
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0, ssl=self.context,
                                                  ssl_handshake_timeout=HANDSHAKE_SECONDS, limit=MAX_HEAD)
        host, port = self._server.sockets[0].getsockname()[:2]
        return host, port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._server.wait_closed(), 5)

    # ── HTTP

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while await self._one(reader, writer):
                pass
        except (TimeoutError, asyncio.IncompleteReadError, ConnectionError, OSError, ssl.SSLError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(writer.wait_closed(), 5)

    async def _one(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> bool:
        """Reads and answers one request; whether the connection stays open for another."""
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), IDLE_SECONDS)
        except asyncio.LimitOverrunError:
            await self._send(writer, HTTPStatus.REQUEST_HEADER_FIELDS_TOO_LARGE, b"Too large", close=True)
            return False
        except asyncio.IncompleteReadError:
            return False
        lines = head.decode("latin-1").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
            await self._send(writer, HTTPStatus.BAD_REQUEST, b"Bad request", close=True)
            return False
        method, target, version = parts
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if line:
                name, _, value = line.partition(":")
                headers[name.strip().lower()] = value.strip()
        close = headers.get("connection", "").lower() == "close" or (
            version == "HTTP/1.0" and headers.get("connection", "").lower() != "keep-alive")
        if "transfer-encoding" in headers:
            await self._send(writer, HTTPStatus.LENGTH_REQUIRED, b"Length required", close=True)
            return False
        try:
            length = int(headers.get("content-length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            await self._send(writer, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"Too large", close=True)
            return False
        body = await asyncio.wait_for(reader.readexactly(length), IDLE_SECONDS) if length else b""
        status, extra, payload, kind = await self._route(method, target.partition("?")[0], headers, body)
        await self._send(writer, status, payload, kind, extra, close)
        return not close

    async def _send(self, writer: asyncio.StreamWriter, status: HTTPStatus, body: bytes,
                    kind: str = "text/plain; charset=utf-8", headers: dict[str, str] | None = None,
                    close: bool = False) -> None:
        lines = [f"HTTP/1.1 {status.value} {status.phrase}"]
        for name, value in {**HEADERS, **(headers or {}), "Content-Type": kind,
                            "Content-Length": str(len(body)), **({"Connection": "close"} if close else {})}.items():
            lines.append(f"{name}: {value}")
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body)
        await writer.drain()

    async def _route(self, method: str, path: str, headers: dict[str, str], body: bytes
                     ) -> tuple[HTTPStatus, dict[str, str], bytes, str]:
        if path in (PROTECTED_RESOURCE, PROTECTED_RESOURCE + MCP):
            if method != "GET":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"Allow": "GET"}, b"Method not allowed", "text/plain; charset=utf-8"
            return HTTPStatus.OK, {}, _json(self.protected_resource()), "application/json"
        if path != MCP:
            return HTTPStatus.NOT_FOUND, {}, b"Not found", "text/plain; charset=utf-8"
        if method != "POST":
            return HTTPStatus.METHOD_NOT_ALLOWED, {"Allow": "POST"}, b"Method not allowed", "text/plain; charset=utf-8"
        status, extra, answer = await self.post(headers.get("authorization"),
                                                headers.get("content-type", "").split(";")[0].strip().lower(), body)
        if answer is None:
            return status, extra, b"", "text/plain; charset=utf-8"
        return status, extra, _json(answer), "application/json"

    def protected_resource(self) -> dict[str, Any]:
        """As the hosted Agent Connector's (agent_oauth.py), for this address."""
        return {"resource": self.resource, "authorization_servers": [self.issuer], "scopes_supported": [SCOPE],
                "bearer_methods_supported": ["header"], "resource_name": "Parent Recap"}

    # ── MCP

    def _unauthorized(self, error: str | None = None) -> tuple[HTTPStatus, dict[str, str], None]:
        said = f'Bearer resource_metadata="{self.metadata_url}", scope="{SCOPE}"'
        return HTTPStatus.UNAUTHORIZED, {"WWW-Authenticate": said + (f', error="{error}"' if error else "")}, None

    async def post(self, authorization: str | None, content_type: str, body: bytes
                   ) -> tuple[HTTPStatus, dict[str, str], dict[str, Any] | None]:
        """The answer to a POST to /mcp: its status, headers and JSON body, if any."""
        scheme, _, token = (authorization or "").strip().partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token:
            return self._unauthorized()
        if not self.access.ready:
            # The gateway hasn't sent its key and the Household's grants yet: no token is taken.
            return (HTTPStatus.SERVICE_UNAVAILABLE, {"Retry-After": NOT_READY_RETRY},
                    _error(None, -32000, "Parent Recap on this computer is still connecting; try again in a moment."))
        if await asyncio.to_thread(self.access.check, token) is None:
            return self._unauthorized("invalid_token")
        if content_type != "application/json":
            return HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {}, _error(None, -32700, "The body must be JSON.")
        try:
            request = json.loads(body)
        except (ValueError, UnicodeDecodeError, RecursionError):
            return HTTPStatus.BAD_REQUEST, {}, _error(None, -32700, "Parse error")
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return HTTPStatus.BAD_REQUEST, {}, _error(None, -32600, "Invalid Request: one JSON-RPC message")
        if "method" not in request:  # a client's answer to a request this server never makes
            return HTTPStatus.ACCEPTED, {}, None
        method, rid = request.get("method"), request.get("id")
        if not isinstance(method, str):
            return HTTPStatus.BAD_REQUEST, {}, _error(rid, -32600, "Invalid Request")
        if "id" not in request:  # a notification, such as notifications/initialized
            return HTTPStatus.ACCEPTED, {}, None
        if method not in METHODS:
            return HTTPStatus.OK, {}, _error(rid, -32601, f"Method not found: {method}")
        params = request.get("params")
        refreshing = method == "tools/call" and isinstance(params, dict) and params.get("name") == "refresh"
        seconds = self.refresh_seconds if refreshing else self.call_seconds
        forwarded = {k: request[k] for k in ("jsonrpc", "id", "method", "params") if k in request}
        try:
            answer = await asyncio.wait_for(asyncio.to_thread(self._run, forwarded), seconds)
        except _Busy:
            return (HTTPStatus.TOO_MANY_REQUESTS, {"Retry-After": str(max(1, round(self.wait_seconds)))},
                    _error(rid, -32000, "Another request is still being answered; try again in a moment."))
        except TimeoutError:
            # Says the computer is on, so an agent doesn't take it for RELAY_TOOL_NOTE's timeout.
            return HTTPStatus.OK, {}, _failed(request, "The family's computer is on, but Parent Recap didn't answer "
                                                       f"within {round(seconds)} seconds; try again, or ask for "
                                                       "less, such as fewer days.")
        except Exception as e:  # noqa: BLE001 - the agent is told, and the endpoint keeps serving
            log.warning("The Agent Connector couldn't answer over the Agent Relay: %s", type(e).__name__)
            return HTTPStatus.OK, {}, _failed(request, "Parent Recap couldn't answer this; try again, "
                                                       "or run `parent-recap doctor`.")
        return HTTPStatus.OK, {}, answer

    def _run(self, request: dict[str, Any]) -> dict[str, Any] | None:
        if not self._turn.acquire(timeout=self.wait_seconds):
            raise _Busy
        try:
            return self.answer(request)
        finally:
            self._turn.release()


async def answer_agents(connection: Connection, issuer: str, context: ssl.SSLContext, config: Path,
                        route: Callable[[Address], Local] | None = None) -> None:
    """Serves the Agent Connector on `connection` until it closes: each forwarded stream reaches
    the endpoint (through `route`, such as `Keeper.route`, which may send Let's Encrypt's check
    elsewhere), and each call is answered with the config at `config`."""
    endpoint = Endpoint(connection.host, connection.access, issuer, context, local(lambda: Config.load(config)))
    address = await endpoint.start()
    try:
        await connection.serve(route(address) if route else address)
    finally:
        await endpoint.stop()


def _json(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode()


def _error(rid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _failed(request: dict[str, Any], text: str) -> dict[str, Any]:
    """A call the Agent Connector didn't answer: a tool's call as the tool's own error, which the
    agent reads, and anything else as a JSON-RPC error."""
    if request.get("method") == "tools/call":
        return {"jsonrpc": "2.0", "id": request.get("id"),
                "result": {"content": [{"type": "text", "text": text}], "isError": True}}
    return _error(request.get("id"), -32603, text)
