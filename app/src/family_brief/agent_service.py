"""`parent-recap agents serve`: the hosted Agent Connector's service (ADR 0058, #1152), the remote
MCP server a Hosted Household's own agent, such as ChatGPT, reaches at the gateway's `/mcp`.

It speaks only HTTP, and the part of MCP's Streamable HTTP transport an agent's client needs: a
POST to `/mcp` with one JSON-RPC message, answered with JSON, never an event stream; `GET /mcp`
(the stream a server may open) and `DELETE /mcp` (ending a session it never keeps) answer 405. It
answers `initialize` and `ping` itself. For `tools/list` and each `tools/call` it runs
`parent-recap agent-connector` as the Household's own Linux user, through `sudo -u`, with that one
request on its stdin, and gives back its answer: the archive, the AI filter for agents (ADR 0056)
and the answers are phase 1's, and the service reads no Household's files itself. The sudoers line
gateway-setup.sh installs (ops/gateway/signup.sudoers) lets the service's user run that command,
without arguments, as any Household and nothing else.

Which Household a request is for comes from its bearer token alone: the token's grant in the
grants file (agent_grants.py), which the service's own sign-in made (agent_oauth.py, #1153), and
only a token for this server's /mcp. So isolation between Households rests on that mapping, as
SECURITY.md says. A request without such a token gets 401 with `WWW-Authenticate: Bearer
resource_metadata="…"`, which points the agent at the sign-in. The sign-in learns which Household
an address gets the Brief of by asking each Household's Agent Connector for its Recipients
(`Directory`), the same command run as it; it mails through the Brief relay on localhost.

Once the Agent Relay is on (AGENT_RELAY_DOMAIN set, from /etc/agent-relay/agent-relay.env), the
same sign-in serves relay Households too (ADR 0062, #1262): `GatewayRelays` asks the Agent Relay
which Gateway Key a connected relay hostname is, and the Brief relay which of the key's bound
addresses confirmed, both on localhost under the key the three share (AGENTS_MAIL_KEY). Their
access tokens are signed with an Ed25519 key the service makes in its own state the first time
(TOKEN_KEY, relay_tokens.py), whose public key reaches each computer through the Agent Relay. No
relay Household's request ever reaches this service's /mcp: its computer answers it.

Limits, so one agent can't slow the evening runs or the gateway: per connection (its grant) 60
calls an hour and 500 in 24 hours (then 429 with a short reason); one call at a time per Household
(another waits a few seconds, then gets 429), 30 seconds a call (90 for a refresh, which reads
Wilma, ADR 0060), and at most 4 calls at once on the server (a fifth waits as long, then gets 429).

Python's standard library only. It logs nothing of a request but what went wrong, with the
Household's label: never a token, a tool's arguments or an answer.
"""
from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.parse
import urllib.request
import logging
import os
import re
import signal
import socketserver
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol

from . import __version__
from .agent_connector import HOSTED_INSTRUCTIONS, RECIPIENTS_METHOD
from .agent_grants import Grant, Grants
from .agent_oauth import SCOPE, ClientDocuments, Relays, SignIn
from .email_code import RELAY_MAIL, RelayMail, Window, refused
from .relay_tokens import Signer
from .system import profile

log = logging.getLogger("family_brief.agent_service")

PORT = 8083  # beside Bifrost's 8080, the Brief relay's 8081 and the sign-up's 8082
MCP = "/mcp"
HEALTH = "/health"  # for gateway-setup.sh's check on localhost; Caddy sends only /mcp and OAuth's
GRANTS = Path("/var/lib/parent-recap-agents/grants.json")  # where `sudo admin agents` reads them
# The shared program every Hosted Household runs (ADR 0035), as signup/host.py names it, and the one
# command the service may run as a Household (ops/gateway/signup.sudoers).
PROGRAM = "/usr/local/lib/parent-recap/bin/parent-recap"
AGENT_CONNECTOR = [PROGRAM, "agent-connector"]
HOUSEHOLD = re.compile(r"ph-[0-9a-f]{8}")  # a Hosted Household's user, as signup/host.py makes it
CALL_SECONDS = 30
# A refresh signs in to Wilma and reads it (ADR 0060), and a Live Read reads it and may sign in
# (ADR 0063), which takes longer than reading the archive.
REFRESH_SECONDS = 90
READS_WILMA = frozenset({"refresh", "school_record", "open"})
WAIT_SECONDS = 5  # how long a call waits for its Household's, or the server's, turn before 429
AT_ONCE = 4
CALLS_PER_HOUR, CALLS_PER_DAY = 60, 500  # per connection: its grant, whose access token changes hourly
HOUSEHOLDS_GROUP = "parent-recap-households"
# For relay Households' sign-in (#1262): the Brief relay, the Agent Relay's CONNECT_LISTEN, and the
# key that signs their access tokens, which the service makes in its own state.
BRIEF_RELAY = "http://127.0.0.1:8081"
AGENT_RELAY = "http://127.0.0.1:8084"
TOKEN_KEY = Path("/var/lib/parent-recap-agents/token-key")
MAX_BODY = 64 * 1024
PROTOCOL_VERSION = "2025-06-18"  # agent_connector.py's, when the client asks for none
# The methods answered by running the Agent Connector as the Household; the others need no archive.
FORWARDED = frozenset({"tools/list", "tools/call"})
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class HostError(RuntimeError):
    """A command run as a Household that couldn't be run."""


class TimedOut(HostError):
    """A command run as a Household that didn't end in time."""


class RunsAsHousehold(Protocol):
    def run_as(self, name: str, argv: list[str], stdin: str, timeout: int) -> tuple[int, str]:
        """Runs `argv` as the user `name` with `stdin` as its input, and returns its exit code
        and output. Raises TimedOut when it didn't end in `timeout` seconds, and an error when it
        couldn't be run."""


class SudoHost:
    """The server's: `sudo -n -u ph-XXXXXXXX -H -- argv`, from /. A command that runs past its
    time is sent SIGTERM, which sudo passes on to it and which ends the Agent Connector, and sudo
    is killed 2 seconds later if it still runs. (Killing sudo can't reach the command itself,
    which runs as the Household's user: the service's user may signal only sudo.)"""

    def run_as(self, name: str, argv: list[str], stdin: str, timeout: int) -> tuple[int, str]:
        if not HOUSEHOLD.fullmatch(name):
            raise ValueError(f"not a Household's user: {name!r}")
        try:
            p = subprocess.Popen(["sudo", "-n", "-u", name, "-H", "--", *argv], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 encoding="utf-8", errors="replace", cwd="/")
        except OSError as e:
            raise HostError(f"sudo couldn't be run: {e.strerror}") from None
        try:
            out, err = p.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            p.send_signal(signal.SIGTERM)
            try:
                p.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.communicate()
            raise TimedOut(f"{name}'s command didn't end within {timeout} seconds") from None
        return p.returncode, out + err


@dataclass
class Answer:
    """What the service answers a request: its status, its JSON body if any, and its headers."""
    status: HTTPStatus
    body: dict[str, Any] | None = None
    headers: dict[str, str] = field(default_factory=dict)


class Busy(Exception):
    """A call that waited its turn too long."""


@dataclass
class Service:
    """The service without its HTTP: `grants` gives the grant of an unexpired access token, or
    None for a token that reads none; a grant reads only when its tokens are for `resource`, this
    server's /mcp. `host` runs the Agent Connector as its Household. A 401 names `metadata_url`,
    the Protected Resource Metadata (agent_oauth.py)."""
    grants: Callable[[str], Grant | None]
    host: RunsAsHousehold
    resource: str
    metadata_url: str
    call_seconds: int = CALL_SECONDS
    refresh_seconds: int = REFRESH_SECONDS
    wait_seconds: float = WAIT_SECONDS
    at_once: int = AT_ONCE
    clock: Callable[[], float] = time.monotonic

    def __post_init__(self) -> None:
        self._running = threading.BoundedSemaphore(self.at_once)
        self._turns: dict[str, threading.Lock] = {}
        self._turns_lock = threading.Lock()
        self._per_hour = Window(CALLS_PER_HOUR, 3600, self.clock)
        self._per_day = Window(CALLS_PER_DAY, 24 * 3600, self.clock)

    def _unauthorized(self, error: str | None = None) -> Answer:
        said = f'Bearer resource_metadata="{self.metadata_url}", scope="{SCOPE}"'
        return Answer(HTTPStatus.UNAUTHORIZED, headers={"WWW-Authenticate": said + (f', error="{error}"' if error else "")})

    def post(self, authorization: str | None, content_type: str, body: bytes) -> Answer:
        """The answer to a POST to /mcp."""
        scheme, _, token = (authorization or "").strip().partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return self._unauthorized()
        grant = self.grants(token.strip())
        # A token for another resource is another server's: it reads nothing here.
        if grant is None or grant.resource != self.resource or not HOUSEHOLD.fullmatch(grant.household):
            return self._unauthorized("invalid_token")
        household = grant.household
        if content_type != "application/json":
            return Answer(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, _error(None, -32700, "The body must be JSON."))
        try:
            request = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            return Answer(HTTPStatus.BAD_REQUEST, _error(None, -32700, "Parse error"))
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return Answer(HTTPStatus.BAD_REQUEST, _error(None, -32600, "Invalid Request: one JSON-RPC message"))
        if "method" not in request:  # a client's answer to a request this server never makes
            return Answer(HTTPStatus.ACCEPTED)
        method, rid = request.get("method"), request.get("id")
        if not isinstance(method, str):
            return Answer(HTTPStatus.BAD_REQUEST, _error(rid, -32600, "Invalid Request"))
        if "id" not in request:  # a notification, such as notifications/initialized
            return Answer(HTTPStatus.ACCEPTED)
        if method == "initialize":
            return Answer(HTTPStatus.OK, _result(rid, _initialized(request.get("params"))))
        if method == "ping":
            return Answer(HTTPStatus.OK, _result(rid, {}))
        if method not in FORWARDED:
            return Answer(HTTPStatus.OK, _error(rid, -32601, f"Method not found: {method}"))
        # Per connection, as its access token changes each hour (decisions on #1153).
        over = refused(grant.id, self._per_hour, self._per_day)
        if over is self._per_hour:
            return Answer(HTTPStatus.TOO_MANY_REQUESTS,
                          _error(rid, -32000, f"This connection has asked {CALLS_PER_HOUR} times this hour, "
                                              "the most it may; try again later."), {"Retry-After": "600"})
        if over is self._per_day:
            return Answer(HTTPStatus.TOO_MANY_REQUESTS,
                          _error(rid, -32000, f"This connection has asked {CALLS_PER_DAY} times today, "
                                              "the most it may; try again tomorrow."), {"Retry-After": "3600"})
        try:
            return Answer(HTTPStatus.OK, self._forward(household, request))
        except Busy as e:
            return Answer(HTTPStatus.TOO_MANY_REQUESTS, _error(rid, -32000, str(e)),
                          {"Retry-After": str(max(1, round(self.wait_seconds)))})

    def _forward(self, household: str, request: dict[str, Any]) -> dict[str, Any]:
        """The Agent Connector's answer to `request`, run as `household` in its turn."""
        turn = self._turn(household)
        if not turn.acquire(timeout=self.wait_seconds):
            raise Busy("Another request for this family is still being answered; try again in a moment.")
        try:
            if not self._running.acquire(timeout=self.wait_seconds):
                raise Busy("Parent Recap is answering too many requests at once; try again in a moment.")
            try:
                return self._run(household, request)
            finally:
                self._running.release()
        finally:
            turn.release()

    def _turn(self, household: str) -> threading.Lock:
        with self._turns_lock:
            return self._turns.setdefault(household, threading.Lock())

    def _run(self, household: str, request: dict[str, Any]) -> dict[str, Any]:
        rid = request.get("id")
        line = json.dumps({k: request[k] for k in ("jsonrpc", "id", "method", "params") if k in request},
                          ensure_ascii=False) + "\n"
        params = request.get("params")
        refreshing = (request.get("method") == "tools/call" and isinstance(params, dict)
                      and params.get("name") in READS_WILMA)
        seconds = self.refresh_seconds if refreshing else self.call_seconds
        try:
            code, out = self.host.run_as(household, AGENT_CONNECTOR, line, seconds)
        except Exception as e:  # noqa: BLE001 - the agent is told, and the service keeps serving
            log.warning("The Agent Connector as %s didn't answer: %s", household, e)
            if isinstance(e, TimedOut):
                return _failed(request, f"Parent Recap didn't answer within {seconds} seconds; "
                                        "try again, or ask for less, such as fewer days.")
            return _failed(request, "Parent Recap couldn't answer this; try again later.")
        answer = _answer_in(out, rid)
        if answer is None:
            log.warning("The Agent Connector as %s answered nothing (exit code %s)", household, code)
            return _failed(request, "Parent Recap couldn't answer this; try again later.")
        return answer


def _answer_in(out: str, rid: Any) -> dict[str, Any] | None:
    """The Agent Connector's answer to the request `rid` among the lines of its output, which
    carry its stderr's warnings too."""
    for line in out.splitlines():
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("jsonrpc") == "2.0" and "id" in data and data["id"] == rid \
                and ("result" in data or "error" in data):
            return data
    return None


def _failed(request: dict[str, Any], text: str) -> dict[str, Any]:
    """A request the Agent Connector didn't answer: a tool's call as the tool's own error, which
    the agent reads, and anything else as a JSON-RPC error."""
    if request.get("method") == "tools/call":
        return _result(request.get("id"), {"content": [{"type": "text", "text": text}], "isError": True})
    return _error(request.get("id"), -32603, text)


def _initialized(params: Any) -> dict[str, Any]:
    """The answer to initialize: as the Agent Connector over stdio gives it (agent_connector.py)."""
    asked = params.get("protocolVersion") if isinstance(params, dict) else None
    return {"protocolVersion": asked if isinstance(asked, str) else PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "parent-recap", "title": "Parent Recap", "version": __version__},
            "instructions": HOSTED_INSTRUCTIONS}


def _result(rid: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def from_grants(grants: Grants, now: Callable[[], datetime] = lambda: datetime.now(UTC)
                ) -> Callable[[str], Grant | None]:
    """The grant of an unexpired access token in the grants file, or None."""
    return lambda token: grants.bearer(token, now())


class Directory:
    """Which Hosted Households' Brief an address gets, for the sign-in (agent_oauth.py): asked of
    each Household's own Agent Connector (`parent-recap/recipients`, run as it like any call), as
    the service can read no Household's config itself, and kept `keep_seconds`. `households`
    lists the Households' users. The sign-up service, whose user may not run the Agent Connector,
    asks through a command of its own instead (`_recipients`, signup/signin.py)."""

    def __init__(self, households: Callable[[], list[str]], host: RunsAsHousehold,
                 keep_seconds: float = 600, clock: Callable[[], float] = time.monotonic) -> None:
        self.households, self.host, self.keep_seconds, self.clock = households, host, keep_seconds, clock
        self._read_at: float | None = None
        self._by_address: dict[str, list[tuple[str, str]]] = {}
        self._lock = threading.Lock()

    def find(self, address: str) -> list[tuple[str, str]]:
        """Each Household whose Brief `address` gets, with the Recipient's language there."""
        with self._lock:
            if self._read_at is None or self.clock() - self._read_at >= self.keep_seconds:
                self._by_address = self._read()
                self._read_at = self.clock()
            return list(self._by_address.get(address.strip().lower(), []))

    def _read(self) -> dict[str, list[tuple[str, str]]]:
        by_address: dict[str, list[tuple[str, str]]] = {}
        for household in self.households():
            if not HOUSEHOLD.fullmatch(household):
                continue
            try:
                recipients = self._recipients(household)
            except Exception as e:  # noqa: BLE001 - one Household that doesn't answer isn't found
                log.warning("%s's Recipients couldn't be read: %s", household, e)
                continue
            for r in recipients if isinstance(recipients, list) else []:
                if isinstance(r, dict) and isinstance(r.get("address"), str):
                    entry = (household, str(r.get("language") or "en"))
                    found = by_address.setdefault(r["address"].strip().lower(), [])
                    if entry[0] not in [h for h, _ in found]:
                        found.append(entry)
        return by_address

    def _recipients(self, household: str) -> Any:
        """The Household's own answer: its Recipients, each `{"address", "language"}`."""
        asked = json.dumps({"jsonrpc": "2.0", "id": 1, "method": RECIPIENTS_METHOD}) + "\n"
        _code, out = self.host.run_as(household, AGENT_CONNECTOR, asked, CALL_SECONDS)
        return ((_answer_in(out, 1) or {}).get("result") or {}).get("recipients")


class GatewayRelays(Relays):
    """The relay Households' Recipients, as the gateway's relays know them: the Agent Relay says
    which Gateway Key the computer connected for a hostname has (`/v1/relay/household`), and the
    Brief relay which addresses bound to that key confirmed (`/v1/agents/recipients`). A hostname
    with no computer connected has none."""

    def __init__(self, domain: str, signer: Signer, key: str, relay_url: str = AGENT_RELAY,
                 brief_url: str = BRIEF_RELAY) -> None:
        super().__init__(domain, signer, key)
        self.relay_url, self.brief_url = relay_url.rstrip("/"), brief_url.rstrip("/")

    def recipients(self, host: str) -> list[tuple[str, str]]:
        try:
            household = self._ask(f"{self.relay_url}/v1/relay/household?{urllib.parse.urlencode({'host': host})}")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            raise
        answer = self._ask(f"{self.brief_url}/v1/agents/recipients", {"key_id": str(household["key_id"])})
        return [(r["address"].strip().lower(), str(r.get("language") or "en"))
                for r in answer.get("recipients") or [] if isinstance(r, dict) and isinstance(r.get("address"), str)]

    def _ask(self, url: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data, {"x-agents-key": self.key, "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=10) as r:
            answer = json.loads(r.read(1024 * 1024))
        if not isinstance(answer, dict):
            raise ValueError("not an answer")
        return answer


def token_signer(key_file: Path) -> Signer:
    """The signer of relay Households' access tokens, with its key made first if there is none:
    an Ed25519 key without a passphrase, readable by the service alone."""
    if not key_file.exists():
        subprocess.run([str(profile.current().ssh_keygen), "-q", "-t", "ed25519", "-N", "", "-C", "",
                        "-f", str(key_file)], check=True, capture_output=True, timeout=30)
        log.info("Made the key that signs relay Households' access tokens: %s", key_file)
    return Signer(key_file)


def households_group() -> list[str]:
    """The Hosted Households' users: the members of their group, as household-user adds them."""
    import grp  # the Linux gateway's
    try:
        return [m for m in grp.getgrnam(HOUSEHOLDS_GROUP).gr_mem if HOUSEHOLD.fullmatch(m)]
    except KeyError:
        return []


# ── HTTP


class AgentServer:
    def __init__(self, service: Service, port: int, listener: type[ThreadingHTTPServer] | None = None,
                 sign_in: SignIn | None = None) -> None:
        self.service = service
        self.httpd = (listener or _HTTPServer)(("127.0.0.1", port), _Handler)
        self.httpd.service = service  # type: ignore[attr-defined]
        self.httpd.sign_in = sign_in  # type: ignore[attr-defined]
        self.port = self.httpd.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def serve_forever(self) -> None:
        self.httpd.serve_forever(poll_interval=0.1)

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:  # without the look-up of the host's name
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), int(port)


class _Handler(BaseHTTPRequestHandler):
    server_version = "ParentRecap"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        pass  # a request line says nothing worth keeping

    def do_GET(self) -> None:
        path, _, query = self.path.partition("?")
        if path == HEALTH:
            return self._send(Answer(HTTPStatus.OK), b"ok", "text/plain; charset=utf-8")
        if path != MCP and self._signed_in("GET", path, query, b""):
            return
        self._other(path)

    def do_POST(self) -> None:
        path, _, query = self.path.partition("?")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            self.close_connection = True
            return self._send(Answer(HTTPStatus.REQUEST_ENTITY_TOO_LARGE), b"Too large",
                              "text/plain; charset=utf-8")
        body = self.rfile.read(length)
        if path != MCP:
            if self._signed_in("POST", path, query, body):
                return
            return self._other(path)
        service: Service = self.server.service  # type: ignore[attr-defined]
        answer = service.post(self.headers.get("Authorization"), self.headers.get_content_type(), body)
        if answer.body is None:
            return self._send(answer, b"", "text/plain; charset=utf-8")
        self._send(answer, json.dumps(answer.body, ensure_ascii=False).encode(), "application/json")

    def do_DELETE(self) -> None:
        self._other(self.path.partition("?")[0])

    def _signed_in(self, method: str, path: str, query: str, body: bytes) -> bool:
        """Whether the sign-in answered the request, on one of its paths (agent_oauth.py)."""
        sign_in: SignIn | None = self.server.sign_in  # type: ignore[attr-defined]
        if sign_in is None:
            return False
        # Caddy sets X-Forwarded-For to the client's address; the last one is the one it saw. It
        # is kept only as a keyed hash in memory, to count requests.
        caller = (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[-1].strip()
        reply = sign_in.handle(method, path, query, body, self.headers, caller)
        if reply is None:
            return False
        self._send(Answer(reply.status, headers=reply.headers), reply.body, reply.kind)
        return True

    def _other(self, path: str) -> None:
        """Any request but a POST to /mcp or one the sign-in answers: 405 at /mcp, which takes
        only POST, else 404."""
        if path == MCP:
            return self._send(Answer(HTTPStatus.METHOD_NOT_ALLOWED, headers={"Allow": "POST"}),
                              b"Method not allowed", "text/plain; charset=utf-8")
        self._send(Answer(HTTPStatus.NOT_FOUND), b"Not found", "text/plain; charset=utf-8")

    def _send(self, answer: Answer, body: bytes, kind: str) -> None:
        self.send_response(answer.status)
        for name, value in {**HEADERS, **answer.headers, "Content-Type": kind,
                            "Content-Length": str(len(body))}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


# ── The command


def cmd_serve(args: argparse.Namespace) -> int:
    host_name, mail_key = os.environ.get("GATEWAY_HOST", ""), os.environ.get("AGENTS_MAIL_KEY", "")
    if not host_name or not mail_key:
        # 78: a setting is missing, which restarting won't fix (the unit doesn't restart on it).
        print("parent-recap agents serve: GATEWAY_HOST or AGENTS_MAIL_KEY isn't set "
              "(gateway-setup.sh writes them; see ops/gateway/README.md)", file=sys.stderr)
        return 78
    grants = Grants(Path(args.grants))
    host = SudoHost()
    # The public Invite Link, which the code page points a parent not signed up yet at (#1176):
    # from signup.env, which the unit reads too; without it, or with one not https, no line.
    signup_url = os.environ.get("SIGNUP_URL", "").strip()
    if signup_url and not signup_url.startswith("https://"):
        log.warning("SIGNUP_URL isn't an https:// address, so the sign-in page doesn't show it")
        signup_url = ""
    # Relay Households' sign-in (#1262), only once the Agent Relay is on: its settings file, which
    # the unit reads too, names the relay domain.
    relays = None
    domain = os.environ.get("AGENT_RELAY_DOMAIN", "").strip()
    if domain:
        try:
            relays = GatewayRelays(domain, token_signer(Path(args.token_key)), mail_key)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            log.error("Relay Households can't sign in: the token key %s can't be used (%s)", args.token_key, e)
    sign_in = SignIn(f"https://{host_name}", grants, Directory(households_group, host).find,
                     RelayMail(args.relay, mail_key), ClientDocuments(), signup_url=signup_url, relays=relays)
    service = Service(from_grants(grants), host, sign_in.resource, sign_in.metadata_url)
    server = AgentServer(service, args.port, sign_in=sign_in)
    log.info("The hosted Agent Connector is served on %s%s for %s", server.url, MCP, sign_in.resource)
    server.serve_forever()
    return 0


def register(sub: Any) -> None:
    p = sub.add_parser("agents", help="The hosted Agent Connector's service (ADR 0058)")
    steps = p.add_subparsers(dest="agents", required=True)
    serve = steps.add_parser("serve", help="Serve the hosted Agent Connector on 127.0.0.1 (the systemd "
                             "unit's command)")
    serve.add_argument("--port", type=int, default=PORT)
    serve.add_argument("--grants", default=os.environ.get("AGENT_GRANTS") or str(GRANTS),
                       help="The grants file (default: AGENT_GRANTS, or the one `sudo admin agents` reads)")
    serve.add_argument("--relay", default=RELAY_MAIL, help="The Brief relay's endpoint the sign-in's mail goes "
                       "through, under AGENTS_MAIL_KEY")
    serve.add_argument("--token-key", default=os.environ.get("AGENT_TOKEN_KEY") or str(TOKEN_KEY),
                       help="The key that signs relay Households' access tokens, made there if missing "
                       "(used only when AGENT_RELAY_DOMAIN is set)")
    serve.set_defaults(func=cmd_serve)
