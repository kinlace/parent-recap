"""The hosted Agent Connector's sign-in (ADR 0058, #1153): our own OAuth 2.1 authorization server,
in the same service as /mcp (agent_service.py), through which a Hosted Household's parent connects
their agent, such as ChatGPT, with a code mailed to one of the Household's Recipients.

What a client finds, as the MCP authorization spec has it:

- Protected Resource Metadata (RFC 9728) at `/.well-known/oauth-protected-resource`, and at
  `/.well-known/oauth-protected-resource/mcp` too, the path RFC 9728 derives from the resource's;
  /mcp's 401 names the first in `WWW-Authenticate: Bearer resource_metadata="…"`.
- Authorization Server Metadata (RFC 8414) at `/.well-known/oauth-authorization-server`, the
  issuer being the gateway's own `https://host`.
- `/oauth/authorize`: authorization code with PKCE, S256 only; `resource` (RFC 8707) required and
  only /mcp's; one scope, `read`. Every redirect back to the client, success or error, carries
  `iss` (RFC 9207). A request whose client or redirect URI isn't known is never redirected: the
  page says why.
- Clients: a Client ID Metadata Document, a client id that is an HTTPS URL, such as ChatGPT's
  `https://chatgpt.com/oauth/client.json`, fetched (`ClientDocuments`: HTTPS only, at most
  MAX_DOCUMENT bytes in FETCH_SECONDS, no redirect, not from a private address, cached an hour),
  whose `redirect_uris` are the only ones taken, exactly but for an HTTP one to the loopback,
  taken on any port (RFC 8252 section 7.3: Claude Code's, #1198); or one that registered itself at
  `/oauth/register` (RFC 7591), kept in the grants file. Public clients only: no secret. A code
  is redeemed only with the very redirect URI it was issued for.
- `/oauth/token`: the code for an access token (an hour) and a refresh token, which is rotated on
  each use and lasts at most until the grant's 30 days end; a refresh token used again revokes the
  grant (agent_grants.py).

The authorize page asks for an address and answers the same whether or not it is known. Only once
the page has answered does the service look, by asking each Household's Agent Connector for its
Recipients (agent_service.Directory), whether it is a Recipient of exactly one Hosted Household;
then it mails that address a 6-digit code in the Recipient's language, which says to type it only
if they just started connecting an agent themselves. The code works 10 minutes and takes 5 tries;
an address gets at most 3 codes an hour, and each is one of the confirmation mails' MAILS_PER_DAY,
which the Brief relay counts as it sends it (`RelayMail`). After the code, a consent page names
the client and what it can read; allowing makes the grant, and mails the confirming address which
agent was connected, with a link that revokes that grant (`/oauth/disconnect`).

A relay Household's agent signs in here too (ADR 0062, #1262), once the Agent Relay is on
(`Relays`): its authorization request names the Household's own address,
`https://<label>.<relay domain>/mcp`, as its resource, and the code is mailed only to an address
that is a confirmed Recipient of the Household whose computer is connected there, the addresses its
Gateway Key is bound to and that confirmed (ADR 0033). Its access token isn't kept in the grants
file: the gateway signs it (relay_tokens.py), for an hour, with scope read and that address as its
audience, and the computer checks it itself. Its refresh token stays here, as a Hosted Household's
does. The relays read the grants that stand, to send each computer its own, at `GET
/v1/relay/grants` on localhost, which Caddy doesn't route, and when a computer turns the relay
off they revoke all of its grants at `POST /v1/relay/revoke` there (#1265). A Hosted Household's
sign-in doesn't change.

The Demo Household (#1155), with made-up data, alone signs in with a password instead, for
reviewers who can't get a mailed code: each of its reviewer addresses, DEMO_ADDRESSES (#1242), is
asked for its own password once `admin demo password` has set one, with the same 5 tries, and its
connection is mailed to no one. A password posted for any other address's sign-in is refused.

The sign-ins under way are kept in memory only, as are the per-IP counts on the authorize, token
and register endpoints, kept under a keyed hash that changes with each start, so no IP address is
stored anywhere. The grants file (agent_grants.py) holds what lasts: grants, hashed tokens and the
clients that registered themselves.

Python's standard library only.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from html import escape
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from . import agent_oauth_text as words
from .agent_grants import ACCESS, CODE, DEMO_ADDRESSES, DISCONNECT, GRANT_DAYS, REFRESH, Grant, Grants, Refused
from .relay_tokens import Signer, SigningError

log = logging.getLogger("family_brief.agent_oauth")

SCOPE = "read"
PROTECTED_RESOURCE = "/.well-known/oauth-protected-resource"
AUTHORIZATION_SERVER = "/.well-known/oauth-authorization-server"
AUTHORIZE, TOKEN, REGISTER, DISCONNECT_PATH = "/oauth/authorize", "/oauth/token", "/oauth/register", "/oauth/disconnect"
RELAY_GRANTS = "/v1/relay/grants"  # localhost only, for the Agent Relay (#1262)
RELAY_REVOKE = "/v1/relay/revoke"  # localhost only, for the Agent Relay when a computer turns it off (#1265)
# A relay hostname's one label under the relay domain (ops/gateway/agent_relay.py makes 12).
RELAY_LABEL = re.compile(r"[a-z0-9]{8,63}")

ACCESS_LIFETIME = timedelta(hours=1)
CODE_LIFETIME = timedelta(minutes=5)  # the authorization code's
MAILED_CODE_LIFETIME = timedelta(minutes=10)
TRIES = 5
MAILS_PER_ADDRESS_HOUR = 3
FLOW_LIFETIME = timedelta(minutes=30)  # a sign-in under way, from its first page
MAX_FLOWS = 500
# Per IP address an hour: the authorize pages (each GET and POST), which a parent's browser uses;
# the token endpoint, high so that an agent's company calling for many families from a few
# addresses, a refresh an hour per connection, isn't throttled (its tokens can't be guessed
# anyway); and self-registrations.
AUTHORIZE_PER_IP, TOKEN_PER_IP, REGISTER_PER_IP = 30, 1000, 10
MAX_CLIENTS = 1000  # self-registered, in all
CACHE_SECONDS = 3600
FETCH_SECONDS = 5
MAX_DOCUMENT = 16 * 1024
MAX_REDIRECT_URIS = 10
LOOPBACK = ("localhost", "127.0.0.1", "::1")  # the hosts of an HTTP redirect URI, on the parent's computer

ADDRESS = re.compile(r"[^\s@<>,;\"']+@[^\s@<>,;\"']+\.[^\s@<>,;\"']+")
SIX_DIGITS = re.compile(r"[0-9]{6}")
VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
# What a log line shows of a client id or a resource a token request gives: an id we made, or a
# plain URL. Never one with credentials, a query or an escape, which may hold an address, or with
# a host or a path segment of 43 characters, the length of our codes and tokens and a verifier's
# shortest.
LOGGABLE = re.compile(r"c-[0-9a-f]{16}|https?://[a-z0-9.-]{1,42}(:[0-9]{1,5})?(/[a-z0-9._~-]{0,42}){0,10}",
                      re.IGNORECASE)
# Why agent_grants.Refused says a code or refresh token wasn't redeemed, in the log's words.
NOT_REDEEMED = {"unknown": "isn't known, or its grant is gone", "expired": "has expired",
                "used": "was used before, so its grant is revoked"}
PAGE_HEADERS = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
                "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"}


@dataclass
class Reply:
    """What the sign-in answers a request: its status, body, content type and headers."""
    status: HTTPStatus
    body: bytes = b""
    kind: str = "text/plain; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)


def _json(status: HTTPStatus, body: dict[str, Any], headers: dict[str, str] | None = None) -> Reply:
    return Reply(status, json.dumps(body).encode(), "application/json", headers or {})


def _page(status: HTTPStatus, language: str, body: str) -> Reply:
    return Reply(status, words.page(language, body).encode(), "text/html; charset=utf-8", dict(PAGE_HEADERS))


def _loggable(given: str) -> str:
    return given if LOGGABLE.fullmatch(given) else "one that isn't logged"


# ── Mail, through the Brief relay


class Mailer:
    """Sends one plain-text mail; `counted` ones take one of the day's confirmation mails. True
    when it was handed over."""

    def send(self, to: str, subject: str, text: str, counted: bool) -> bool:  # pragma: no cover
        raise NotImplementedError


class RelayMail(Mailer):
    """The Brief relay's POST /v1/agents/mail on localhost, under the key the two share."""

    def __init__(self, url: str, key: str) -> None:
        self.url, self.key = url, key

    def send(self, to: str, subject: str, text: str, counted: bool) -> bool:
        body = json.dumps({"to": to, "subject": subject, "text": text, "counted": counted}).encode()
        request = urllib.request.Request(self.url, body, {"Content-Type": "application/json",
                                                          "x-agents-key": self.key})
        try:
            with urllib.request.urlopen(request, timeout=40) as r:
                return bool(json.loads(r.read()).get("sent"))
        except urllib.error.HTTPError as e:
            log.warning("The Brief relay didn't send a sign-in mail: %s", e.code)
        except (OSError, ValueError) as e:
            log.warning("The Brief relay couldn't be reached for a sign-in mail: %s", type(e).__name__)
        return False


# ── Relay Households (ADR 0062)


class Relays:
    """A relay Household's side of the sign-in, once the Agent Relay is on: the relay hostnames'
    `domain`, the `signer` of their access tokens, and the `key` the Agent Relay reads the grants
    with. `recipients` gives the confirmed Recipients, each with their language, of the Household
    whose computer is connected for a hostname."""

    def __init__(self, domain: str, signer: Signer, key: str) -> None:
        self.domain, self.signer, self.key = domain.lower().strip("."), signer, key

    def recipients(self, host: str) -> list[tuple[str, str]]:  # pragma: no cover
        raise NotImplementedError

    def hostname(self, host: str) -> bool:
        """Whether `host` is a relay hostname: one label under the domain."""
        label, dot, domain = host.partition(".")
        return bool(dot) and domain == self.domain and RELAY_LABEL.fullmatch(label) is not None


# ── Clients


@dataclass(frozen=True)
class Client:
    id: str
    name: str
    redirect_uris: tuple[str, ...]
    where: str  # the host of its metadata document, or "" for one that registered itself


class _Pinned(http.client.HTTPSConnection):
    """HTTPS to `host`'s certificate, but connected to the one address already checked, so a
    name that resolves again to another can't lead the fetch inside the server's network."""

    def __init__(self, host: str, address: str) -> None:
        super().__init__(host, 443, timeout=FETCH_SECONDS, context=ssl.create_default_context())
        self._address = address

    def connect(self) -> None:
        sock = socket.create_connection((self._address, 443), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)  # type: ignore[attr-defined]


def _fetch_https(url: str) -> bytes:
    """The body of an HTTPS GET of `url`, from a public address, through no proxy, without
    redirects, at most MAX_DOCUMENT bytes, each step within FETCH_SECONDS."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    addresses = [a[4][0] for a in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
    if not addresses or not all(ipaddress.ip_address(a).is_global for a in addresses):
        raise ValueError("the client's host isn't a public address")
    conn = _Pinned(host, addresses[0])
    try:
        conn.request("GET", parts.path + (f"?{parts.query}" if parts.query else ""),
                     headers={"Accept": "application/json", "User-Agent": "ParentRecap"})
        r = conn.getresponse()
        if r.status != 200:
            raise ValueError(f"the client's document answered {r.status}")
        body = r.read(MAX_DOCUMENT + 1)
    finally:
        conn.close()
    if len(body) > MAX_DOCUMENT:
        raise ValueError("the client's document is too large")
    return body


def document_url(client_id: str) -> bool:
    """Whether `client_id` is a Client ID Metadata Document's: an HTTPS URL with a path, a host
    that is a name, and no credentials, port, fragment or dot segments."""
    try:
        parts = urlsplit(client_id)
        port = parts.port
    except ValueError:
        return False
    host = parts.hostname or ""
    try:
        ipaddress.ip_address(host)
        is_ip = True
    except ValueError:
        is_ip = False
    segments = parts.path.split("/")
    return (parts.scheme == "https" and "." in host and not is_ip and host != "localhost"
            and parts.path not in ("", "/") and not parts.fragment and parts.username is None
            and port in (None, 443) and "." not in segments and ".." not in segments)


class ClientDocuments:
    """Client ID Metadata Documents, fetched by `fetch` and kept CACHE_SECONDS; one that can't be
    fetched or isn't one is no client."""

    def __init__(self, fetch: Callable[[str], bytes] = _fetch_https,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.fetch, self.clock = fetch, clock
        self._cache: dict[str, tuple[float, Client | None]] = {}
        self._lock = threading.Lock()

    def get(self, client_id: str) -> Client | None:
        if not document_url(client_id):
            return None
        with self._lock:
            cached = self._cache.get(client_id)
            if cached is not None and self.clock() - cached[0] < CACHE_SECONDS:
                return cached[1]
        client = self._load(client_id)
        with self._lock:
            if len(self._cache) > MAX_CLIENTS:
                self._cache.clear()
            # A document that failed is tried again after a minute, not an hour.
            self._cache[client_id] = (self.clock() - (CACHE_SECONDS - 60 if client is None else 0), client)
        return client

    def _load(self, client_id: str) -> Client | None:
        try:
            doc = json.loads(self.fetch(client_id))
        except Exception as e:  # noqa: BLE001 - any failure is no client
            log.info("A client's metadata document couldn't be read: %s", type(e).__name__)
            return None
        if not isinstance(doc, dict) or doc.get("client_id") != client_id:
            return None
        uris = doc.get("redirect_uris")
        if not isinstance(uris, list) or not uris or not all(isinstance(u, str) and _redirect_ok(u) for u in uris):
            return None
        host = urlsplit(client_id).hostname or ""
        name = doc.get("client_name")
        name = name.strip()[:100] if isinstance(name, str) and name.strip() else host
        return Client(client_id, name, tuple(uris[:MAX_REDIRECT_URIS]), host)


def _redirect_ok(uri: str) -> bool:
    """A redirect URI a client may give: HTTPS, or HTTP to this machine's loopback for a client
    on the parent's own computer, without a fragment."""
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    if parts.fragment or not parts.hostname:
        return False
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOOPBACK)


def _loopback_key(uri: str) -> tuple[str, str, str] | None:
    """An HTTP loopback redirect URI with its port left out, or None for any other: its host,
    path and query, which must match exactly; one with credentials, a fragment, or a space or
    control character, which urlsplit would drop and the redirect would carry, is none."""
    if any(c <= " " or c == "\x7f" for c in uri):
        return None
    try:
        parts = urlsplit(uri)
        parts.port  # a port that isn't one, such as 99999, raises
    except ValueError:
        return None
    if parts.scheme != "http" or parts.hostname not in LOOPBACK or "@" in parts.netloc or "#" in uri:
        return None
    return parts.hostname, parts.path, parts.query


def _registered_redirect(uri: str, client: Client) -> bool:
    """Whether `uri` is one of `client`'s redirect URIs: exactly, or for HTTP to the loopback,
    with any port, as RFC 8252 section 7.3 has it for an app on the parent's own computer that
    listens where it can (Claude Code lists `http://localhost/callback` and comes back on
    `http://localhost:3118/callback`, #1198)."""
    if uri in client.redirect_uris:
        return True
    key = _loopback_key(uri)
    return key is not None and any(_loopback_key(u) == key for u in client.redirect_uris)


# ── Limits kept in memory


class Window:
    """At most `limit` events per key in the last `seconds`."""

    def __init__(self, limit: int, seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit, self.seconds, self.clock = limit, seconds, clock
        self._seen: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def take(self, key: str) -> bool:
        """Counts one event for `key`, or False, counting nothing, when it is over the limit."""
        return refused(key, self) is None

    def full(self, key: str) -> bool:
        with self._lock:
            return len(self._kept(key)) >= self.limit

    def _add(self, key: str) -> None:
        with self._lock:
            self._seen[key] = [*self._kept(key), self.clock()]

    def _kept(self, key: str) -> list[float]:
        now = self.clock()
        if len(self._seen) > 10_000:  # forget whoever has no event in the window
            self._seen = {k: v for k, v in self._seen.items() if v and now - v[-1] < self.seconds}
        kept = [t for t in self._seen.get(key, []) if now - t < self.seconds]
        self._seen[key] = kept
        return kept


_counting = threading.Lock()


def refused(key: str, *windows: Window) -> Window | None:
    """Counts one event for `key` in each of `windows`; or, counting nothing, the first window
    that is over its limit."""
    with _counting:
        for w in windows:
            if w.full(key):
                return w
        for w in windows:
            w._add(key)
    return None


# ── A sign-in under way


@dataclass
class Flow:
    client: Client
    redirect_uri: str
    state: str | None
    challenge: str
    language: str
    started: datetime
    address: str | None = None
    household: str | None = None
    recipient_language: str = "en"
    code_hash: str | None = None
    code_expires: datetime | None = None
    tries: int = 0
    confirmed: bool = False
    demo: bool = False  # the Demo Household's address, which signs in with its password (#1155)
    resource: str = ""  # what its tokens will be for: /mcp, or a relay Household's address


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _pkce(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()


class SignIn:
    """The authorization server. `find` gives the Households (and the Recipient's language in
    each) whose Brief an address gets; `spawn` runs the lookup and mail after a page answered."""

    def __init__(self, issuer: str, grants: Grants, find: Callable[[str], list[tuple[str, str]]],
                 mailer: Mailer, documents: ClientDocuments | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 spawn: Callable[[Callable[[], None]], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, signup_url: str = "",
                 relays: Relays | None = None) -> None:
        self.issuer = issuer.rstrip("/")
        self.relays = relays
        # The public Invite Link (#1176), which the code page points a parent not signed up yet
        # at; none without it.
        self.signup_url = signup_url
        self.resource = self.issuer + "/mcp"
        self.grants, self.find, self.mailer = grants, find, mailer
        self.documents = documents or ClientDocuments()
        self.now = now
        self.spawn = spawn or (lambda work: threading.Thread(target=work, daemon=True).start())
        self._flows: dict[str, Flow] = {}
        self._lock = threading.Lock()
        self._salt = secrets.token_bytes(32)
        self.per_ip = {AUTHORIZE: Window(AUTHORIZE_PER_IP, 3600, clock), TOKEN: Window(TOKEN_PER_IP, 3600, clock),
                       REGISTER: Window(REGISTER_PER_IP, 3600, clock)}
        self.limited = Window(1, 60, clock)  # the log's lines on token requests past TOKEN_PER_IP
        self.mails = Window(MAILS_PER_ADDRESS_HOUR, 3600, clock)

    # ── What /mcp says without a token

    @property
    def metadata_url(self) -> str:
        return self.issuer + PROTECTED_RESOURCE

    # ── Requests

    def handle(self, method: str, path: str, query: str, body: bytes, headers: Any, caller: str) -> Reply | None:
        """The answer to a request on one of the sign-in's paths, or None for any other path."""
        if method == "GET" and path in (PROTECTED_RESOURCE, PROTECTED_RESOURCE + "/mcp"):
            return _json(HTTPStatus.OK, self.protected_resource())
        if method == "GET" and path == AUTHORIZATION_SERVER:
            return _json(HTTPStatus.OK, self.authorization_server())
        if method == "GET" and path == RELAY_GRANTS:
            return self.relay_grants(headers)
        if method == "POST" and path == RELAY_REVOKE:
            return self.relay_revoke(headers, body)
        if path not in (AUTHORIZE, TOKEN, REGISTER, DISCONNECT_PATH):
            return None
        language = words.page_language(headers.get("Accept-Language") or "")
        if path == DISCONNECT_PATH and method in ("GET", "POST"):
            return self.disconnect(query, post=method == "POST")
        if path == AUTHORIZE and method in ("GET", "POST"):
            if not self.per_ip[AUTHORIZE].take(self._ip(caller)):
                return _page(HTTPStatus.TOO_MANY_REQUESTS, language, words.para(words.text(language)["busy"]))
            if method == "GET":
                return self.authorize(parse_qs(query), language)
            return self.step(_form(body))
        if path == TOKEN and method == "POST":
            if not self.per_ip[TOKEN].take(self._ip(caller)):
                if self.limited.take(self._ip(caller)):
                    form = _form(body)
                    self._log_refused("too many token requests from its IP address this hour", form,
                                      self._whose(form))
                return _json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "slow_down",
                                                            "error_description": "Too many requests; wait a while."})
            return self.token(_form(body))
        if path == REGISTER and method == "POST":
            if not self.per_ip[REGISTER].take(self._ip(caller)):
                return _json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "invalid_client_metadata",
                                                            "error_description": "Too many registrations; wait an hour."})
            return self.register(body)
        return Reply(HTTPStatus.METHOD_NOT_ALLOWED, b"Method not allowed",
                     headers={"Allow": "GET" if path != TOKEN and path != REGISTER else "POST"})

    def _ip(self, caller: str) -> str:
        return hmac.new(self._salt, caller.encode(), hashlib.sha256).hexdigest()

    def _resource(self, given: str | None) -> str | None:
        """The resource `given` names, as its tokens will be for: /mcp, this server's own, or,
        once the Agent Relay is on, a relay Household's address, `https://<relay hostname>/mcp`;
        None for any other, which its caller logs so the next mismatch can be read.

        The MCP authorization spec (2026-07-28, "Canonical Server URI") says to accept an
        uppercase scheme and host, so those are compared without case. A missing resource is /mcp
        (RFC 8707 lets the server pick its default), and the bare origin and a trailing slash are
        taken as the address's /mcp: the OpenAI Platform's tool scan was refused with one of them
        (#1156)."""
        if not given:
            return self.resource
        try:
            parts, ours = urlsplit(given), urlsplit(self.resource)
            port = parts.port
        except ValueError:
            parts, port = None, None
        if parts is not None and (parts.scheme.lower(), parts.netloc.lower(), parts.query, parts.fragment) == \
                (ours.scheme, ours.netloc, "", "") and parts.path.rstrip("/") in ("", ours.path):
            return self.resource
        if parts is not None and self.relays is not None and parts.scheme.lower() == "https" and port is None \
                and not parts.query and not parts.fragment and parts.path.rstrip("/") in ("", "/mcp") \
                and self.relays.hostname(parts.netloc.lower()):
            return f"https://{parts.netloc.lower()}/mcp"
        return None

    def _relay(self, resource: str) -> str | None:
        """The relay hostname a resource is the address of, or None for /mcp."""
        return None if resource == self.resource else urlsplit(resource).hostname

    # ── Metadata

    def protected_resource(self) -> dict[str, Any]:
        return {"resource": self.resource, "authorization_servers": [self.issuer], "scopes_supported": [SCOPE],
                "bearer_methods_supported": ["header"], "resource_name": "Parent Recap"}

    def authorization_server(self) -> dict[str, Any]:
        return {"issuer": self.issuer,
                "authorization_endpoint": self.issuer + AUTHORIZE,
                "token_endpoint": self.issuer + TOKEN,
                "registration_endpoint": self.issuer + REGISTER,
                "scopes_supported": [SCOPE],
                "response_types_supported": ["code"],
                "response_modes_supported": ["query"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["none"],
                "client_id_metadata_document_supported": True,
                "authorization_response_iss_parameter_supported": True}

    # ── The authorize pages

    def client(self, client_id: str) -> Client | None:
        if document_url(client_id):
            return self.documents.get(client_id)
        known = self.grants.client(client_id)
        if known is None:
            return None
        return Client(client_id, str(known.get("client_name") or "An agent"),
                      tuple(u for u in known.get("redirect_uris") or [] if isinstance(u, str)), "")

    def _back(self, redirect_uri: str, **params: str | None) -> Reply:
        """A redirect to the client, with `iss` as every one of the authorization's carries."""
        sent = {k: v for k, v in params.items() if v is not None}
        sent["iss"] = self.issuer
        joiner = "&" if urlsplit(redirect_uri).query else "?"
        return Reply(HTTPStatus.SEE_OTHER, b"", headers={"Location": redirect_uri + joiner + urlencode(sent),
                                                         **PAGE_HEADERS})

    def authorize(self, query: dict[str, list[str]], language: str) -> Reply:
        def one(name: str) -> str | None:
            values = query.get(name) or []
            return values[0] if len(values) == 1 else None

        language = words.page_language(one("ui_locales") or "") if one("ui_locales") else language
        t = words.text(language)
        client_id, redirect_uri = one("client_id") or "", one("redirect_uri") or ""
        client = self.client(client_id) if client_id else None
        if client is None:
            return _page(HTTPStatus.BAD_REQUEST, language, words.para(t["stopped"].format(why="the agent isn't known")))
        if not _registered_redirect(redirect_uri, client):
            return _page(HTTPStatus.BAD_REQUEST, language,
                         words.para(t["stopped"].format(why="the agent's return address isn't one it registered")))
        state = one("state")

        def refuse(error: str, description: str) -> Reply:
            return self._back(redirect_uri, error=error, error_description=description, state=state)

        if one("response_type") != "code":
            return refuse("unsupported_response_type", "Only response_type=code is supported.")
        challenge, method = one("code_challenge"), one("code_challenge_method")
        if method != "S256" or not challenge or not CHALLENGE.fullmatch(challenge):
            return refuse("invalid_request", "PKCE with code_challenge_method=S256 is required.")
        resource = self._resource(one("resource"))
        if resource is None:
            log.info("An agent asked for a resource other than %s: %r", self.resource, (one("resource") or "")[:200])
            return refuse("invalid_target", f"resource must be {self.resource}.")
        scope = one("scope")
        if scope is not None and set(scope.split()) - {SCOPE}:
            return refuse("invalid_scope", f"The only scope is {SCOPE}.")
        flow = Flow(client, redirect_uri, state, challenge, language, self.now(), resource=resource)
        flow_id = self._keep(flow)
        if flow_id is None:
            return _page(HTTPStatus.TOO_MANY_REQUESTS, language, words.para(t["busy"]))
        return self._address_page(flow_id, flow)

    def _keep(self, flow: Flow) -> str | None:
        with self._lock:
            now = self.now()
            for fid in [f for f, kept in self._flows.items() if now - kept.started >= FLOW_LIFETIME]:
                del self._flows[fid]
            if len(self._flows) >= MAX_FLOWS:
                return None
            flow_id = secrets.token_urlsafe(24)
            self._flows[flow_id] = flow
            return flow_id

    def _flow(self, flow_id: str) -> Flow | None:
        with self._lock:
            flow = self._flows.get(flow_id)
            if flow is not None and self.now() - flow.started >= FLOW_LIFETIME:
                del self._flows[flow_id]
                return None
            return flow

    def _end(self, flow_id: str) -> bool:
        """Ends a sign-in; whether it was still under way."""
        with self._lock:
            return self._flows.pop(flow_id, None) is not None

    def _address_page(self, flow_id: str, flow: Flow, error: str = "") -> Reply:
        t = words.text(flow.language)
        inner = (words.para(t["address_ask"].format(client=flow.client.name))
                 + (words.para(error, error=True) if error else "")
                 + f'<label>{escape(t["address"])}<input type="email" name="address" autocomplete="email" required>'
                 f'</label><button type="submit">{escape(t["send"])}</button>')
        return _page(HTTPStatus.OK, flow.language,
                     words.form({"flow": flow_id, "step": "address"}, inner, AUTHORIZE))

    def _code_page(self, flow_id: str, flow: Flow, error: str = "") -> Reply:
        t = words.text(flow.language)
        # The same for every address, known or not (ADR 0058), so it says nothing of who gets a
        # Brief.
        inner = (words.para(t["code_ask"].format(address=flow.address))
                 + (words.para(error, error=True) if error else "")
                 + (words.signup_line(flow.language, self.signup_url) if self.signup_url else "")
                 + f'<label>{escape(t["code"])}<input name="code" inputmode="numeric" autocomplete="one-time-code" '
                 f'pattern="[0-9]{{6}}" maxlength="6" required></label><button type="submit">{escape(t["next"])}</button>')
        return _page(HTTPStatus.OK, flow.language, words.form({"flow": flow_id, "step": "code"}, inner, AUTHORIZE))

    def _password_page(self, flow_id: str, flow: Flow, error: str = "") -> Reply:
        t = words.text(flow.language)
        inner = (words.para(t["password_ask"].format(address=flow.address))
                 + (words.para(error, error=True) if error else "")
                 + f'<label>{escape(t["password"])}<input type="password" name="password" '
                 f'autocomplete="current-password" required></label><button type="submit">{escape(t["next"])}</button>')
        return _page(HTTPStatus.OK, flow.language, words.form({"flow": flow_id, "step": "password"}, inner, AUTHORIZE))

    def _consent_page(self, flow_id: str, flow: Flow) -> Reply:
        t = words.text(flow.language)
        where = flow.client.where or t["self_registered"]
        inner = (f"<h2>{escape(t['consent_ask'].format(client=flow.client.name))}</h2>"
                 + words.para(t["consent_what"].format(client=flow.client.name, where=where))
                 + words.para(t["consent_how_long"].format(address=flow.address))
                 + f'<button type="submit" name="answer" value="allow">{escape(t["allow"])}</button>'
                 f'<button type="submit" name="answer" value="deny">{escape(t["deny"])}</button>')
        return _page(HTTPStatus.OK, flow.language, words.form({"flow": flow_id, "step": "consent"}, inner, AUTHORIZE))

    def step(self, form: dict[str, str]) -> Reply:
        """A POST from one of the authorize pages."""
        flow_id = form.get("flow", "")
        flow = self._flow(flow_id)
        if flow is None:
            language = "en"
            return _page(HTTPStatus.BAD_REQUEST, language, words.para(words.text(language)["expired"]))
        t = words.text(flow.language)
        step = form.get("step")
        if step == "address" and flow.address is None:
            address = form.get("address", "").strip().lower()
            if len(address) > 254 or not ADDRESS.fullmatch(address):
                return self._address_page(flow_id, flow, t["not_an_address"])
            # The Demo Household's reviewer addresses alone are asked for a password, each only
            # once one is set; every other address gets the same code page, known or not (#1155).
            # A relay Household's sign-in has no password: the Demo Household is a hosted one.
            demo = self.grants.demo(address) if self._relay(flow.resource) is None else None
            with self._lock:  # one address a sign-in, however many posts come at once
                if flow.address is not None:
                    return self._password_page(flow_id, flow) if flow.demo else self._code_page(flow_id, flow)
                flow.address = address
                if demo is not None:
                    flow.demo, flow.household = True, demo
            if flow.demo:
                return self._password_page(flow_id, flow)
            self.spawn(lambda: self._mail_code(flow, address))
            return self._code_page(flow_id, flow)
        if step == "password" and flow.demo and not flow.confirmed:
            with self._lock:  # counted before it is compared, as a code's tries are
                flow.tries += 1
                tries = flow.tries
            household = (self.grants.demo_password(flow.address, form.get("password", ""))
                         if tries <= TRIES and flow.address is not None else None)
            if household is not None and household == flow.household:
                with self._lock:
                    flow.confirmed = True
                return self._consent_page(flow_id, flow)
            if tries >= TRIES:
                self._end(flow_id)
                return self._back(flow.redirect_uri, error="access_denied",
                                  error_description="The password was wrong too many times.", state=flow.state)
            return self._password_page(flow_id, flow, t["wrong_password"].format(left=TRIES - tries))
        if step == "code" and flow.address is not None and not flow.confirmed:
            code = form.get("code", "").strip()
            # Each try is counted, and refused once they are used up, before the code is
            # compared, so posts sent at once get no more than TRIES between them.
            with self._lock:
                flow.tries += 1
                tries = flow.tries
                right = (tries <= TRIES and flow.code_hash is not None and flow.code_expires is not None
                         and self.now() < flow.code_expires and SIX_DIGITS.fullmatch(code) is not None
                         and hmac.compare_digest(flow.code_hash, _hash(code)))
                if right:
                    flow.confirmed = True
            if right:
                return self._consent_page(flow_id, flow)
            if tries >= TRIES:
                self._end(flow_id)
                return self._back(flow.redirect_uri, error="access_denied",
                                  error_description="The code was wrong too many times.", state=flow.state)
            return self._code_page(flow_id, flow, t["wrong_code"].format(left=TRIES - tries))
        if step == "consent" and flow.confirmed:
            if not self._end(flow_id):  # another post answered it already
                return _page(HTTPStatus.BAD_REQUEST, flow.language, words.para(t["expired"]))
            if form.get("answer") != "allow":
                return self._back(flow.redirect_uri, error="access_denied",
                                  error_description="The parent didn't allow it.", state=flow.state)
            return self._granted(flow)
        return _page(HTTPStatus.BAD_REQUEST, flow.language, words.para(t["expired"]))

    def _mail_code(self, flow: Flow, address: str) -> None:
        """After the page answered: the code, to an address that gets exactly one Hosted
        Household's Brief, or, for a relay Household's address, that is one of its confirmed
        Recipients, within its mails an hour."""
        host = self._relay(flow.resource)
        try:
            if host is None:
                found = self.find(address)
            else:
                found = [(host, language) for a, language in self.relays.recipients(host)  # type: ignore[union-attr]
                         if a.strip().lower() == address][:1]
        except Exception as e:  # noqa: BLE001 - nothing is mailed, and the page has answered
            log.warning("The Households' Recipients couldn't be read: %s", type(e).__name__)
            return
        # The Demo Household's addresses are no one's mailbox: before a password is set, they
        # get no code either (#1155).
        if len(found) != 1 or address in DEMO_ADDRESSES or not self.mails.take(_hash(address)):
            return
        household, language = found[0]
        code = f"{secrets.randbelow(10 ** 6):06d}"
        with self._lock:
            flow.household, flow.recipient_language = household, language
            flow.code_hash, flow.code_expires = _hash(code), self.now() + MAILED_CODE_LIFETIME
        t = words.text(language)
        if not self.mailer.send(address, t["code_subject"], t["code_body"].format(code=code), counted=True):
            with self._lock:
                flow.code_hash = None

    def _granted(self, flow: Flow) -> Reply:
        if flow.household is None or flow.address is None:  # a mailed code or the demo's password confirms
            raise RuntimeError("a sign-in confirmed without a Household")
        now = self.now()
        grant = self.grants.grant(flow.household, flow.client.id, flow.client.name, flow.resource or self.resource,
                                  flow.address, now)
        code = self.grants.issue(grant, CODE, CODE_LIFETIME, now, challenge=flow.challenge,
                                 redirect_uri=flow.redirect_uri, client_id=flow.client.id)
        link = self.grants.issue(grant, DISCONNECT, timedelta(days=GRANT_DAYS), now,
                                 language=flow.recipient_language)
        t = words.text(flow.recipient_language)
        body = t["connected_body"].format(client=flow.client.name, address=flow.address,
                                          link=f"{self.issuer}{DISCONNECT_PATH}?t={link}")
        address = flow.address
        if not flow.demo:  # the Demo Household's address is no one's mailbox
            self.spawn(lambda: self.mailer.send(address, t["connected_subject"], body, counted=False) or None)
        log.info("An agent was connected to %s (%s)", flow.household, grant)
        return self._back(flow.redirect_uri, code=code, state=flow.state)

    # ── The token endpoint

    def token(self, form: dict[str, str]) -> Reply:
        """The tokens for a code or a refresh token. A refused request logs one line saying why
        (#1357), more exactly than the client is told: which of the client and the redirect URI
        didn't match, and whether a code or refresh token was unknown, expired or used."""
        whose: Grant | Refused | None = None  # whose code or refresh token it is, once known

        def refuse(error: str, description: str, why: str, status: HTTPStatus = HTTPStatus.BAD_REQUEST) -> Reply:
            self._log_refused(why, form, whose, logging.ERROR if status >= 500 else logging.INFO)
            return _json(status, {"error": error, "error_description": description})

        given = form.get("resource")
        resource = self._resource(given) if given else None
        if given and resource is None:
            whose = self._whose(form)
            return refuse("invalid_target", f"resource must be {self.resource}.",
                          f"it asked for the resource {_loggable(given)}, which isn't served here")
        client_id = form.get("client_id", "")
        now = self.now()
        kind = form.get("grant_type")
        if kind == "authorization_code":
            redeemed = self.grants.redeem(form.get("code", ""), CODE, now)
            if isinstance(redeemed, Refused):
                whose = redeemed
                return refuse("invalid_grant", "The code isn't valid, has expired or was used.",
                              f"the code {NOT_REDEEMED[redeemed.why]}")
            grant, held = redeemed
            whose = grant
            verifier = form.get("code_verifier", "")
            mismatches = []
            if held.get("client_id") != client_id:
                mismatches.append("the client isn't the one the code was issued to")
            if held.get("redirect_uri") != form.get("redirect_uri"):
                mismatches.append("its redirect_uri isn't the one the code was issued for"
                                  if form.get("redirect_uri") else "it gave no redirect_uri")
            if mismatches:
                self.grants.revoke(grant.household, grant.id)
                return refuse("invalid_grant", "The code was issued to another client or redirect_uri.",
                              ", and ".join(mismatches))
            if not VERIFIER.fullmatch(verifier) or not hmac.compare_digest(_pkce(verifier), str(held.get("challenge"))):
                self.grants.revoke(grant.household, grant.id)
                return refuse("invalid_grant", "The code_verifier doesn't match the code_challenge.",
                              "the code_verifier doesn't match the code_challenge")
        elif kind == "refresh_token":
            redeemed = self.grants.redeem(form.get("refresh_token", ""), REFRESH, now)
            if isinstance(redeemed, Refused):
                whose = redeemed
                return refuse("invalid_grant", "The refresh token isn't valid, has expired or was used.",
                              f"the refresh token {NOT_REDEEMED[redeemed.why]}")
            grant, held = redeemed
            whose = grant
            if held.get("client_id") != client_id:
                self.grants.revoke(grant.household, grant.id)
                return refuse("invalid_grant", "The refresh token was issued to another client.",
                              "the client isn't the one the refresh token was issued to")
        else:
            whose = self._whose(form)
            return refuse("unsupported_grant_type", "Only authorization_code and refresh_token are supported.",
                          "its grant_type isn't supported")
        # A token is for the address its grant was made for, and no other.
        if resource is not None and resource != grant.resource:
            return refuse("invalid_target", f"resource must be {grant.resource}.",
                          f"it asked for the resource {resource}, not its grant's {grant.resource}")
        if grant.resource != self.resource and (self.relays is None or not self.relays.hostname(
                urlsplit(grant.resource).hostname or "")):
            return refuse("invalid_grant", "This connection's address isn't served any more.",
                          f"its grant's address {grant.resource} isn't served any more")
        try:
            return _json(HTTPStatus.OK, self._tokens(grant, client_id, now), {"Pragma": "no-cache"})
        except SigningError as e:
            return refuse("server_error", "The access token couldn't be made; connect again later.",
                          f"a relay Household's access token couldn't be signed: {e}",
                          HTTPStatus.INTERNAL_SERVER_ERROR)

    def _whose(self, form: dict[str, str]) -> Grant | None:
        """The grant of a token request's code or refresh token, for the log, redeeming neither."""
        found = (self.grants.peek(form.get("code", ""), CODE, self.now())
                 or self.grants.peek(form.get("refresh_token", ""), REFRESH, self.now()))
        return found[0] if found else None

    def _log_refused(self, why: str, form: dict[str, str], whose: Grant | Refused | None,
                     level: int = logging.INFO) -> None:
        """The one line a refused token request logs. Of what the client sent it has only what
        `_loggable` lets through: never a code, a token, a verifier or an address."""
        grant_id = whose.id if isinstance(whose, Grant) else whose.grant_id if whose else ""
        issued, asked = whose.client_id if whose else "", form.get("client_id", "")
        log.log(level, "A token request was refused: %s (grant %s, issued to client %s, asked by client %s)", why,
                grant_id or "unknown", _loggable(issued) if issued else "unknown",
                _loggable(asked) if asked else "none given")

    def _tokens(self, grant: Grant, client_id: str, now: datetime) -> dict[str, Any]:
        ends = grant.expires or now + ACCESS_LIFETIME
        lifetime = min(ACCESS_LIFETIME, ends - now)
        if grant.resource == self.resource:
            access = self.grants.issue(grant.id, ACCESS, ACCESS_LIFETIME, now)
        else:
            # A relay Household's: signed, and checked by its computer, not kept here (ADR 0062).
            # It says which grant it is, not whose.
            access = self.relays.signer.sign({  # type: ignore[union-attr]
                "iss": self.issuer, "aud": grant.resource, "scope": SCOPE, "gid": grant.id, "gen": grant.serial,
                "iat": int(now.timestamp()), "exp": int((now + lifetime).timestamp())})
        refresh = self.grants.issue(grant.id, REFRESH, timedelta(days=GRANT_DAYS), now, client_id=client_id)
        return {"access_token": access, "token_type": "Bearer", "refresh_token": refresh, "scope": SCOPE,
                "expires_in": int(lifetime.total_seconds())}

    # ── The relay Households' grants, for the Agent Relay (#1262)

    def relay_grants(self, headers: Any) -> Reply:
        """GET /v1/relay/grants, under the key the relays share with this service: the public key
        that checks relay Households' access tokens, and for each relay Household, by hostname,
        the number of its last grant and the ids of those that stand. The Agent Relay reads it
        every few seconds and sends each computer its own."""
        if self.relays is None:
            return Reply(HTTPStatus.NOT_FOUND, b"Not found")
        given = headers.get("x-agents-key") or ""
        if not given or not hmac.compare_digest(given.encode(), self.relays.key.encode()):
            return _json(HTTPStatus.UNAUTHORIZED, {"error": "missing or wrong key"})
        households = {household: {"serial": serial, "grants": ids}
                      for household, (serial, ids) in self.grants.standing(self.now()).items()
                      if self.relays.hostname(household)}
        return _json(HTTPStatus.OK, {"key": self.relays.signer.public_key, "households": households})

    def relay_revoke(self, headers: Any, body: bytes) -> Reply:
        """POST /v1/relay/revoke {"host": …}, under the same key: revokes every grant of that relay
        Household, whose computer turned the relay off in `manage` (#1265), before the Agent Relay
        forgets its hostname. The next snapshot leaves them out, and their refresh tokens are
        refused."""
        if self.relays is None:
            return Reply(HTTPStatus.NOT_FOUND, b"Not found")
        given = headers.get("x-agents-key") or ""
        if not given or not hmac.compare_digest(given.encode(), self.relays.key.encode()):
            return _json(HTTPStatus.UNAUTHORIZED, {"error": "missing or wrong key"})
        try:
            host = json.loads(body).get("host")
        except (ValueError, UnicodeDecodeError, AttributeError):
            host = None
        if not isinstance(host, str) or not self.relays.hostname(host.lower()):
            return _json(HTTPStatus.BAD_REQUEST, {"error": "host must be a relay hostname"})
        revoked = self.grants.revoke_household(host.lower())
        log.info("The relay was turned off for %s: %d agent(s) disconnected", host.lower(), revoked)
        return _json(HTTPStatus.OK, {"revoked": revoked})

    # ── Dynamic Client Registration

    def register(self, body: bytes) -> Reply:
        def refuse(error: str, description: str) -> Reply:
            return _json(HTTPStatus.BAD_REQUEST, {"error": error, "error_description": description})

        try:
            asked = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            return refuse("invalid_client_metadata", "The body must be JSON.")
        if not isinstance(asked, dict):
            return refuse("invalid_client_metadata", "The body must be a JSON object.")
        uris = asked.get("redirect_uris")
        if (not isinstance(uris, list) or not uris or len(uris) > MAX_REDIRECT_URIS
                or not all(isinstance(u, str) and len(u) <= 500 and _redirect_ok(u) for u in uris)):
            return refuse("invalid_redirect_uri", "redirect_uris must be HTTPS URLs, or HTTP to localhost.")
        method = asked.get("token_endpoint_auth_method", "none")
        if method != "none":
            return refuse("invalid_client_metadata", "Only public clients: token_endpoint_auth_method none.")
        name = asked.get("client_name")
        name = " ".join(name.split())[:100] if isinstance(name, str) and name.strip() else "An agent"
        if self.grants.clients() >= MAX_CLIENTS:
            return refuse("invalid_client_metadata", "No more clients can register now.")
        now = self.now()
        client_id = self.grants.register(name, uris, now)
        return _json(HTTPStatus.CREATED, {
            "client_id": client_id, "client_id_issued_at": int(now.timestamp()), "client_name": name,
            "redirect_uris": uris, "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": SCOPE})

    # ── The link in the mail saying an agent was connected

    def disconnect(self, query: str, post: bool) -> Reply:
        """GET asks, so a mail scanner that opens the link disconnects nothing; the page's button
        posts, which revokes the grant."""
        token = (parse_qs(query).get("t") or [""])[0]
        held = self._disconnect_link(token)
        if held is None:
            body = "".join(words.para(words.text(lang)["disconnect_gone"]) for lang in words.LANGUAGES)
            return _page(HTTPStatus.NOT_FOUND, "en", body)
        grant, language = held
        t = words.text(language)
        if post:
            self.grants.revoke(grant.household, grant.id)
            log.info("A parent disconnected an agent from %s (%s)", grant.household, grant.id)
            return _page(HTTPStatus.OK, language, words.para(t["disconnected"].format(client=grant.client_name)))
        inner = (words.para(t["disconnect_ask"].format(client=grant.client_name))
                 + f'<button type="submit">{escape(t["disconnect"])}</button>')
        return _page(HTTPStatus.OK, language, words.form({}, inner))

    def _disconnect_link(self, token: str) -> tuple[Grant, str] | None:
        if not token or len(token) > 100:
            return None
        found = self.grants.peek(token, DISCONNECT, self.now())
        if found is None:
            return None
        grant, held = found
        return grant, str(held.get("language") or "en")


def _form(body: bytes) -> dict[str, str]:
    """A form-encoded body's fields, each its first value."""
    try:
        fields = parse_qs(body.decode("utf-8"), keep_blank_values=True, max_num_fields=50)
    except (UnicodeDecodeError, ValueError):
        return {}
    return {k: v[0] for k, v in fields.items() if v}
