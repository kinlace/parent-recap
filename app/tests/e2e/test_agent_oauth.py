"""The hosted Agent Connector's sign-in (#1153, ADR 0058), driven as an MCP client such as ChatGPT
and the parent's browser drive it: discovery from /mcp's 401, ChatGPT's Client ID Metadata
Document, PKCE, the address and the code the fake mailer got, consent, the token and its refresh,
and then tool calls that read the Household of the address that got the code, and never another.
Claude Code's document, whose loopback redirect URIs are taken on any port (#1198), too. And what
the sign-in logs of a token request it refused (#1357).

The service runs in-process with the household host's fake, as test_agent_service.py runs it: the
sign-in learns whose Brief an address gets by running each Household's own Agent Connector. The
mail goes to a fake of the Brief relay's endpoint (test_agents_mail_relay.py tests the relay's
side, the confirmation mails' daily total among it). Time is the test's clock.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import re
import secrets
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
import yaml

from conftest import NOW, msg
from family_brief.agent_oauth import TOKEN_PER_IP, ClientDocuments, Mailer, SignIn
from family_brief.agent_service import AgentServer, Directory, Service, from_grants
from family_brief import agent_grants
from family_brief.agent_grants import DEMO_ADDRESS, REVIEW_ADDRESS, Grants
from family_brief.signup.host import PROGRAM
from fake_household_host import AGENTS, FakeHouseholdHost
from setup_page import CAN_LISTEN, Response, _Connection, _PairedServer

pytestmark = pytest.mark.posix  # the service runs on the Linux gateway, as Households' users

ISSUER = "https://gateway.example"
RESOURCE = ISSUER + "/mcp"
CHATGPT = "https://chatgpt.com/oauth/client.json"
CHATGPT_BACK = "https://chatgpt.com/connector_platform_oauth_redirect"
CHATGPT_DOCUMENT = {"client_id": CHATGPT, "client_name": "ChatGPT", "redirect_uris": [CHATGPT_BACK],
                    "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                    "token_endpoint_auth_method": "none"}
VIRTANEN, LAINE = "ph-0123abcd", "ph-89abcdef"
PARENT, OTHER = "parent@example.com", "laine@example.com"
MINUTE, HOUR = timedelta(minutes=1), timedelta(hours=1)


class Clock:
    """The service's time, moved on by the test: as a datetime, and as seconds for its limits."""

    def __init__(self) -> None:
        self.at = NOW

    def now(self):
        return self.at

    def seconds(self) -> float:
        return self.at.timestamp()


class FakeMail(Mailer):
    """The Brief relay's POST /v1/agents/mail: each mail it was handed, or refused as the relay
    refuses a code once the day's confirmation mails are used up."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.day_used_up = False

    def send(self, to: str, subject: str, text: str, counted: bool) -> bool:
        if counted and self.day_used_up:
            return False
        self.sent.append({"to": to, "subject": subject, "text": text, "counted": counted})
        return True

    def codes(self, to: str) -> list[str]:
        return [re.search(r"\b(\d{6})\b", m["text"])[1] for m in self.sent if m["to"] == to and m["counted"]]


class Quick:
    """A household host whose Agent Connector answers every tools/call at once, for the limits."""

    def __init__(self) -> None:
        self.calls = 0

    def run_as(self, name: str, argv: list[str], stdin: str, timeout: int) -> tuple[int, str]:
        request = json.loads(stdin)
        if request["method"] == "parent-recap/recipients":
            return 0, json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {
                "recipients": [{"address": PARENT, "language": "en"}] if name == VIRTANEN else []}}) + "\n"
        self.calls += 1
        return 0, json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {"tools": []}}) + "\n"


def evening(day: str, *messages) -> dict[str, Any]:
    return {"generated_at": f"{day}T21:00:00", "messages": [m.to_dict() for m in messages],
            "summary": {"per_kid": []}, "calendar_created": [], "delivered": True}


class Gateway:
    """The service with its sign-in, serving in the background."""

    def __init__(self, tmp: Path, host: Any = None, relays: Any = None) -> None:
        shared = tmp / "shared"
        (shared / "app" / ".venv" / "bin").mkdir(parents=True)
        self.host = host or FakeHouseholdHost(tmp / "home", shared, service=AGENTS)
        self.grants = Grants(tmp / "agents" / "grants.json")
        self.clock = Clock()
        self.mail = FakeMail()
        self.documents = {CHATGPT: json.dumps(CHATGPT_DOCUMENT).encode()}
        self.fetched: list[str] = []
        households = (lambda: sorted(self.host.users)) if host is None else (lambda: [VIRTANEN, LAINE])
        self.sign_in = SignIn(ISSUER, self.grants, Directory(households, self.host, clock=self.clock.seconds).find,
                              self.mail, ClientDocuments(self.fetch, clock=self.clock.seconds),
                              now=self.clock.now, spawn=lambda work: work(), clock=self.clock.seconds,
                              relays=relays)
        service = Service(from_grants(self.grants, self.clock.now), self.host, self.sign_in.resource,
                          self.sign_in.metadata_url, clock=self.clock.seconds)
        self.server = AgentServer(service, 0, listener=None if CAN_LISTEN else _PairedServer, sign_in=self.sign_in)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def fetch(self, url: str) -> bytes:
        self.fetched.append(url)
        if url not in self.documents:
            raise OSError("404")
        return self.documents[url]

    def stop(self) -> None:
        self.server.stop()
        self.thread.join(5)

    def household(self, name: str, config: dict[str, Any], recipients: list[Any], *messages: Any) -> None:
        home = self.host.create_user(name)
        (home / ".family").mkdir()
        (home / ".family" / "config.yaml").write_text(yaml.safe_dump(
            {**config, "hosted": True, "email": {**config["email"], "to": recipients}},
            allow_unicode=True, sort_keys=False))
        (home / "ParentRecap").mkdir()
        (home / "ParentRecap" / "2026-09-27.raw.json").write_text(json.dumps(evening("2026-09-27", *messages)))

    # ── What the client and the browser send

    def request(self, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None,
                caller: str = "203.0.113.7") -> Response:
        parts = urlsplit(self.server.url)
        conn = _Connection(parts.hostname, parts.port, timeout=60)
        try:
            conn.request(method, path, body, headers={"Host": "gateway.example", "X-Forwarded-For": caller,
                                                      **(headers or {})})
            r = conn.getresponse()
            return Response(r.status, {k.lower(): v for k, v in r.getheaders()}, r.read())
        finally:
            conn.close()

    def get(self, url: str, **kw: Any) -> Response:
        parts = urlsplit(url)
        assert url.startswith(ISSUER), url
        return self.request("GET", parts.path + (f"?{parts.query}" if parts.query else ""), **kw)

    def post_form(self, path: str, fields: dict[str, str], **kw: Any) -> Response:
        return self.request("POST", path, urlencode(fields).encode(),
                            {"Content-Type": "application/x-www-form-urlencoded"}, **kw)

    def mcp(self, token: str | None, method: str = "tools/list", params: dict[str, Any] | None = None) -> Response:
        body = {"jsonrpc": "2.0", "id": 1, "method": method, **({"params": params} if params else {})}
        return self.request("POST", "/mcp", json.dumps(body).encode(),
                            {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                             **({"Authorization": f"Bearer {token}"} if token else {})})


@pytest.fixture
def gateway(harness, tmp_path):
    g = Gateway(tmp_path)
    g.household(VIRTANEN, harness.config, [{"address": PARENT, "language": "fi"}, "partner@example.com"], msg(
        "wilma", "w-1", "2026-09-27T08:00:00+03:00", "Retki on perjantaina.", sender="Opettaja",
        subject="Retki perjantaina", kid="Mia"))
    g.household(LAINE, harness.config, [OTHER], msg(
        "wilma", "w-9", "2026-09-27T08:00:00+03:00", "Uimakoulu alkaa maanantaina.", sender="Opettaja",
        subject="Uimakoulu", kid="Mia"))
    yield g
    g.stop()


# ── A client's side of the sign-in


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_query(challenge: str, **changed: str | None) -> dict[str, str]:
    query = {"response_type": "code", "client_id": CHATGPT, "redirect_uri": CHATGPT_BACK, "state": "st-1",
             "scope": "read", "resource": RESOURCE, "code_challenge": challenge, "code_challenge_method": "S256",
             **changed}
    return {k: v for k, v in query.items() if v is not None}


def flow_of(page: Response) -> str:
    assert page.status == 200, page.body
    return re.search(r'name="flow" value="([^"]+)"', page.body.decode())[1]


def back(r: Response) -> dict[str, str]:
    """What a redirect to the client carries, which must be ChatGPT's redirect URI."""
    assert r.status == 303, (r.status, r.body)
    location = urlsplit(r.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == CHATGPT_BACK
    return {k: v[0] for k, v in parse_qs(location.query).items()}


class Agent:
    """One sign-in, as ChatGPT and the parent's browser go through it."""

    def __init__(self, gateway: Gateway, client_id: str = CHATGPT, redirect_uri: str = CHATGPT_BACK) -> None:
        self.g, self.client_id, self.redirect_uri = gateway, client_id, redirect_uri
        self.verifier, self.challenge = pkce()

    def start(self, **changed: str | None) -> Response:
        query = authorize_query(self.challenge, client_id=self.client_id, redirect_uri=self.redirect_uri, **changed)
        return self.g.get(f"{ISSUER}/oauth/authorize?{urlencode(query)}")

    def address(self, address: str) -> tuple[str, Response]:
        flow = flow_of(self.start())
        return flow, self.g.post_form("/oauth/authorize", {"flow": flow, "step": "address", "address": address})

    def code(self, flow: str, code: str) -> Response:
        return self.g.post_form("/oauth/authorize", {"flow": flow, "step": "code", "code": code})

    def consent(self, flow: str, answer: str = "allow") -> Response:
        return self.g.post_form("/oauth/authorize", {"flow": flow, "step": "consent", "answer": answer})

    def exchange(self, code: str, **changed: str) -> Response:
        return self.g.post_form("/oauth/token", {"grant_type": "authorization_code", "code": code,
                                                 "redirect_uri": self.redirect_uri, "client_id": self.client_id,
                                                 "code_verifier": self.verifier, "resource": RESOURCE, **changed})

    def refresh(self, refresh_token: str) -> Response:
        return self.g.post_form("/oauth/token", {"grant_type": "refresh_token", "refresh_token": refresh_token,
                                                 "client_id": self.client_id, "resource": RESOURCE})

    def connect(self, address: str = PARENT) -> dict[str, Any]:
        """The whole sign-in: its tokens."""
        flow, _ = self.address(address)
        assert self.code(flow, self.g.mail.codes(address)[-1]).status == 200
        got = back(self.consent(flow))
        tokens = self.exchange(got["code"])
        assert tokens.status == 200, tokens.body
        return tokens.json()


def call(g: Gateway, token: str, tool: str, **arguments: Any) -> dict[str, Any]:
    r = g.mcp(token, "tools/call", {"name": tool, "arguments": arguments})
    assert r.status == 200, (r.status, r.body)
    return r.json()["result"]


# ── The whole sign-in


def test_a_client_discovers_signs_in_with_the_mailed_code_refreshes_and_reads_its_household(gateway):
    g, agent = gateway, Agent(gateway)

    # Discovery, from /mcp's 401.
    unauthorized = g.mcp(None)
    assert unauthorized.status == 401
    said = unauthorized.headers["www-authenticate"]
    metadata_url = re.search(r'resource_metadata="([^"]+)"', said)[1]
    assert metadata_url == f"{ISSUER}/.well-known/oauth-protected-resource"
    resource = g.get(metadata_url).json()
    assert resource["resource"] == RESOURCE and resource["authorization_servers"] == [ISSUER]
    assert g.get(f"{ISSUER}/.well-known/oauth-protected-resource/mcp").json() == resource
    server = g.get(f"{ISSUER}/.well-known/oauth-authorization-server").json()
    assert server["issuer"] == ISSUER
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["client_id_metadata_document_supported"] is True
    assert server["authorization_response_iss_parameter_supported"] is True
    assert server["token_endpoint_auth_methods_supported"] == ["none"]
    assert {"authorization_code", "refresh_token"} <= set(server["grant_types_supported"])

    # The authorize page, for ChatGPT by its metadata document.
    query = authorize_query(agent.challenge)
    page = g.get(f"{server['authorization_endpoint']}?{urlencode(query)}", headers={"Accept-Language": "fi-FI,fi;q=0.9"})
    assert g.fetched == [CHATGPT]
    assert "ChatGPT" in page.body.decode() and "Sähköpostiosoite" in page.body.decode()
    assert "default-src 'none'" in page.headers["content-security-policy"]
    flow = flow_of(page)

    # The address, and the code mailed to it in its Recipient's language.
    asked = g.post_form("/oauth/authorize", {"flow": flow, "step": "address", "address": "Parent@Example.com"})
    assert asked.status == 200
    [mailed] = g.mail.sent
    assert mailed["to"] == PARENT and mailed["counted"] is True
    assert mailed["subject"] == "Parent Recapin koodisi"
    assert "vain, jos aloitit juuri itse" in mailed["text"] and "10 minuuttia" in mailed["text"]
    [code] = g.mail.codes(PARENT)

    # The code, then consent, which names the client and what it can read.
    consent = agent.code(flow, code)
    assert consent.status == 200
    text = consent.body.decode()
    assert "ChatGPT" in text and "chatgpt.com" in text and "30" in text
    got = back(agent.consent(flow))
    assert got["state"] == "st-1" and got["iss"] == ISSUER and got["code"]

    # The token, for /mcp only.
    tokens = agent.exchange(got["code"])
    assert tokens.status == 200 and tokens.headers["cache-control"] == "no-store"
    issued = tokens.json()
    assert issued["token_type"] == "Bearer" and issued["expires_in"] == 3600 and issued["scope"] == "read"

    # A tool call reads the Household whose Brief the address gets.
    recent = call(g, issued["access_token"], "recent_messages", days=7)
    assert [m["subject"] for m in recent["structuredContent"]["messages"]] == ["Retki perjantaina"]

    # The refresh rotates both tokens, and the new access token reads too.
    g.clock.at += 2 * HOUR
    assert g.mcp(issued["access_token"]).status == 401
    refreshed = agent.refresh(issued["refresh_token"])
    assert refreshed.status == 200, refreshed.body
    renewed = refreshed.json()
    assert renewed["refresh_token"] != issued["refresh_token"]
    assert g.mcp(renewed["access_token"]).status == 200

    # What the grants file keeps: the Household, the client, the resource and the address, no token.
    [grant] = g.grants.list()
    assert (grant.household, grant.client_id, grant.client_name, grant.resource, grant.address) == \
        (VIRTANEN, CHATGPT, "ChatGPT", RESOURCE, PARENT)
    stored = g.grants.path.read_text()
    for token in (issued["access_token"], issued["refresh_token"], renewed["access_token"],
                  renewed["refresh_token"], got["code"]):
        assert token not in stored


def test_a_token_of_one_household_never_reads_anothers(gateway):
    g = gateway
    virtanen = Agent(g).connect(PARENT)["access_token"]
    laine = Agent(g).connect(OTHER)["access_token"]

    mine = call(g, virtanen, "recent_messages", days=7)
    theirs = call(g, laine, "recent_messages", days=7)

    assert "Retki" in json.dumps(mine) and "Uimakoulu" not in json.dumps(mine)
    assert "Uimakoulu" in json.dumps(theirs) and "Retki" not in json.dumps(theirs)
    calls = [c for c in g.host.commands if c[1:] == [PROGRAM, "agent-connector"]]
    assert calls == g.host.commands  # the only command the service runs as a Household
    assert {g.grants.bearer(virtanen, g.clock.at).household, g.grants.bearer(laine, g.clock.at).household} == \
        {VIRTANEN, LAINE}


def test_expired_wrong_audience_revoked_and_reused_refresh_tokens_get_401_with_www_authenticate(gateway):
    g = gateway
    expired = Agent(g).connect()["access_token"]
    g.clock.at += HOUR
    assert g.mcp(expired).status == 401

    elsewhere = g.grants.grant(VIRTANEN, CHATGPT, "ChatGPT", "https://other.example/mcp", PARENT, g.clock.at)
    wrong_audience = g.grants.issue(elsewhere, "access", HOUR, g.clock.at)

    revoked = Agent(g).connect()["access_token"]
    for grant in g.grants.list(VIRTANEN):
        if grant.resource == RESOURCE:
            g.grants.revoke(VIRTANEN, grant.id)

    agent = Agent(g)
    tokens = agent.connect()
    first = agent.refresh(tokens["refresh_token"]).json()
    reused = agent.refresh(tokens["refresh_token"])
    assert reused.status == 400 and reused.json()["error"] == "invalid_grant"

    for token in (expired, wrong_audience, revoked, first["access_token"]):
        r = g.mcp(token)
        assert r.status == 401, token
        assert r.headers["www-authenticate"].startswith('Bearer resource_metadata="https://gateway.example/')
        assert 'error="invalid_token"' in r.headers["www-authenticate"]
    # The rotated refresh token went with its grant, too.
    assert agent.refresh(first["refresh_token"]).status == 400


# ── The authorization's answers


def test_iss_is_in_every_authorization_response_and_pkce_other_than_s256_is_refused(gateway):
    g, agent = gateway, Agent(gateway)

    plain = back(agent.start(code_challenge_method="plain"))
    none = back(agent.start(code_challenge=None, code_challenge_method=None))
    token_flow = back(agent.start(response_type="token"))
    other_resource = back(agent.start(resource="https://other.example/mcp"))
    other_scope = back(agent.start(scope="write"))
    flow, _ = agent.address(PARENT)
    agent.code(flow, g.mail.codes(PARENT)[-1])
    denied = back(agent.consent(flow, "deny"))
    allowed = back(Agent(g).consent(*_confirmed(g)))

    for refused in (plain, none):
        assert refused["error"] == "invalid_request" and "S256" in refused["error_description"]
    assert token_flow["error"] == "unsupported_response_type"
    assert other_resource["error"] == "invalid_target"
    assert other_scope["error"] == "invalid_scope"
    assert denied["error"] == "access_denied"
    for answer in (plain, none, token_flow, other_resource, other_scope, denied, allowed):
        assert answer["iss"] == ISSUER and answer["state"] == "st-1"
    assert "code" in allowed


def test_a_resource_with_an_uppercase_scheme_and_host_is_mcp_too(gateway):
    # The MCP authorization spec (2026-07-28), "Canonical Server URI": implementations SHOULD
    # accept uppercase scheme and host components.
    g, agent = gateway, Agent(gateway)

    page = agent.start(resource="HTTPS://Gateway.Example/mcp")
    other_path = back(agent.start(resource="https://gateway.example/MCP"))

    assert page.status == 200 and flow_of(page)
    assert other_path["error"] == "invalid_target"


def test_a_missing_resource_the_bare_origin_or_a_trailing_slash_is_mcp_too(gateway):
    # The OpenAI Platform's tool scan was refused at authorize while chatgpt.com wasn't (#1156).
    # This server protects one resource, so RFC 8707 lets it take any of these as /mcp.
    g = gateway

    pages = [Agent(g).start(resource=r) for r in
             (None, "https://gateway.example", "https://gateway.example/", "https://gateway.example/mcp/")]
    others = [back(Agent(g).start(resource=r)) for r in
              ("https://gateway.example/other", "https://other.example/", "https://gateway.example/mcp?x=1")]

    for page in pages:
        assert page.status == 200 and flow_of(page)
    for refused in others:
        assert refused["error"] == "invalid_target"


def _confirmed(g: Gateway) -> tuple[str]:
    agent = Agent(g)
    flow, _ = agent.address(PARENT)
    agent.code(flow, g.mail.codes(PARENT)[-1])
    return (flow,)


def test_an_unregistered_redirect_uri_or_unknown_client_is_refused_without_a_redirect(gateway):
    g = gateway

    elsewhere = Agent(g, redirect_uri="https://evil.example/cb").start()
    unknown = Agent(g, client_id="https://unknown.example/client.json").start()
    not_a_url = Agent(g, client_id="c-unknown").start()

    for refused in (elsewhere, unknown, not_a_url):
        assert refused.status == 400 and "location" not in refused.headers
    assert "return address" in elsewhere.body.decode()
    # A document whose client_id isn't its own URL is no client.
    g.documents["https://liar.example/client.json"] = json.dumps(CHATGPT_DOCUMENT).encode()
    assert Agent(g, client_id="https://liar.example/client.json").start().status == 400


CLAUDE_CODE = "https://claude.ai/oauth/claude-code-client-metadata"
CLAUDE_CODE_DOCUMENT = {"client_id": CLAUDE_CODE, "client_name": "Claude Code",
                        "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"],
                        "token_endpoint_auth_method": "none"}


def test_claude_code_signs_in_with_its_loopback_redirect_on_any_port(gateway):
    # Claude Code's document lists its loopback redirects with no port, then listens on a port
    # of its own each session (#1198, RFC 8252 section 7.3).
    g = gateway
    g.documents[CLAUDE_CODE] = json.dumps(CLAUDE_CODE_DOCUMENT).encode()
    agent = Agent(g, client_id=CLAUDE_CODE, redirect_uri="http://localhost:3118/callback")

    flow, _ = agent.address(PARENT)
    agent.code(flow, g.mail.codes(PARENT)[-1])
    r = agent.consent(flow)
    assert r.status == 303 and r.headers["location"].startswith("http://localhost:3118/callback?")
    code = parse_qs(urlsplit(r.headers["location"]).query)["code"][0]
    assert agent.exchange(code).status == 200
    for taken in ("http://127.0.0.1:50000/callback", "http://127.0.0.1/callback", "http://LOCALHOST:80/callback"):
        assert Agent(g, client_id=CLAUDE_CODE, redirect_uri=taken).start().status == 200, taken

    for refused in ("http://localhost:3118/other", "http://localhost:3118/callback/", "https://localhost:3118/callback",
                    "http://localhost:3118/callback?x=1", "http://user@localhost:3118/callback",
                    "http://localhost:99999/callback", "http://evil.example:3118/callback",
                    "http://localhost:3118/callback\n", "http://localhost:3118/call\tback", " http://localhost:3118/callback",
                    "http://[::1]:3118/callback"):  # not one of its loopback hosts
        page = Agent(g, client_id=CLAUDE_CODE, redirect_uri=refused).start()
        assert page.status == 400 and "location" not in page.headers, refused
    # An HTTPS redirect URI stays exact, port and all.
    assert Agent(g, redirect_uri="https://chatgpt.com:8443/connector_platform_oauth_redirect").start().status == 400


def test_a_loopback_code_is_redeemed_only_with_the_port_it_was_issued_for(gateway):
    g = gateway
    g.documents[CLAUDE_CODE] = json.dumps(CLAUDE_CODE_DOCUMENT).encode()
    agent = Agent(g, client_id=CLAUDE_CODE, redirect_uri="http://127.0.0.1:50000/callback")
    flow, _ = agent.address(PARENT)
    agent.code(flow, g.mail.codes(PARENT)[-1])
    code = parse_qs(urlsplit(agent.consent(flow).headers["location"]).query)["code"][0]

    other_port = agent.exchange(code, redirect_uri="http://127.0.0.1:50001/callback")

    assert other_port.status == 400 and other_port.json()["error"] == "invalid_grant"


@pytest.mark.parametrize("address", ["10.0.0.5", "127.0.0.1", "169.254.169.254", "::1"])
def test_a_client_document_on_a_private_address_is_never_fetched(monkeypatch, address):
    import socket

    from family_brief import agent_oauth
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(family, socket.SOCK_STREAM, 6, "", (address, 443))])
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("connected"))

    with pytest.raises(ValueError, match="public address"):
        agent_oauth._fetch_https("https://chatgpt.com/oauth/client.json")
    assert ClientDocuments(agent_oauth._fetch_https).get("https://chatgpt.com/oauth/client.json") is None


def test_the_code_exchange_needs_the_verifier_the_redirect_uri_and_the_client_and_a_code_works_once(gateway):
    g, agent = gateway, Agent(gateway)
    flow, _ = agent.address(PARENT)
    agent.code(flow, g.mail.codes(PARENT)[-1])
    code = back(agent.consent(flow))["code"]

    wrong = agent.exchange(code, code_verifier=pkce()[0])

    assert wrong.status == 400 and wrong.json()["error"] == "invalid_grant"
    assert agent.exchange(code).status == 400  # used, and its grant revoked
    assert g.grants.list() == []
    for changed in ({"redirect_uri": "https://evil.example/cb"}, {"client_id": "https://other.example/c.json"},
                    {"resource": "https://other.example/mcp"}):
        g.clock.at += HOUR  # each address gets 3 codes an hour
        flow, _ = agent.address(PARENT)
        agent.code(flow, g.mail.codes(PARENT)[-1])
        assert agent.exchange(back(agent.consent(flow))["code"], **changed).status == 400, changed
    g.clock.at += HOUR
    flow, _ = agent.address(PARENT)
    agent.code(flow, g.mail.codes(PARENT)[-1])
    late = back(agent.consent(flow))["code"]
    g.clock.at += 5 * MINUTE
    assert agent.exchange(late).status == 400  # a code lasts 5 minutes


# ── What a refused token request logs (#1357)


def _code(g: Gateway, agent: Agent) -> str:
    """A fresh authorization code, an hour on, as each address gets 3 mailed codes an hour."""
    g.clock.at += HOUR
    flow, _ = agent.address(PARENT)
    agent.code(flow, g.mail.codes(PARENT)[-1])
    return back(agent.consent(flow))["code"]


def _logged(caplog) -> list[str]:
    """What the sign-in logged since the last call."""
    said = [r.getMessage() for r in caplog.records if r.name == "family_brief.agent_oauth"]
    caplog.clear()
    return said


def test_each_refused_token_request_logs_one_line_with_its_reason_the_grant_and_the_clients(gateway, caplog):
    g, agent = gateway, Agent(gateway)
    caplog.set_level(logging.INFO)
    other = "https://other.example/c.json"

    def line(why: str, grant: str, issued: str = CHATGPT, asked: str = CHATGPT) -> list[str]:
        return [f"A token request was refused: {why} (grant {grant}, issued to client {issued}, "
                f"asked by client {asked})"]

    client = "the client isn't the one the code was issued to"
    redirect = "its redirect_uri isn't the one the code was issued for"
    for changed, why, asked in (
            ({"client_id": other}, client, other),
            ({"redirect_uri": "https://evil.example/cb"}, redirect, CHATGPT),
            ({"client_id": other, "redirect_uri": "https://evil.example/cb"}, f"{client}, and {redirect}", other),
            ({"redirect_uri": ""}, "it gave no redirect_uri", CHATGPT),
            ({"code_verifier": pkce()[0]}, "the code_verifier doesn't match the code_challenge", CHATGPT),
            ({"resource": "https://other.example/mcp"},
             "it asked for the resource https://other.example/mcp, which isn't served here", CHATGPT)):
        code = _code(g, agent)
        [grant] = g.grants.list()
        caplog.clear()
        assert agent.exchange(code, **changed).status == 400
        assert _logged(caplog) == line(why, grant.id, asked=asked)
        g.grants.revoke(VIRTANEN, grant.id)

    code = _code(g, agent)
    [grant] = g.grants.list()
    g.clock.at += 5 * MINUTE
    caplog.clear()
    agent.exchange(code)
    assert _logged(caplog) == line("the code has expired", grant.id)
    g.grants.revoke(VIRTANEN, grant.id)

    tokens = agent.exchange(_code(g, agent)).json()
    [grant] = g.grants.list()
    assert agent.refresh(tokens["refresh_token"]).status == 200
    caplog.clear()
    agent.refresh(tokens["refresh_token"])
    assert _logged(caplog) == line("the refresh token was used before, so its grant is revoked", grant.id)
    agent.refresh(tokens["refresh_token"])
    assert _logged(caplog) == line("the refresh token isn't known, or its grant is gone", "unknown", "unknown")

    tokens = agent.exchange(_code(g, agent)).json()
    [grant] = g.grants.list()
    caplog.clear()
    Agent(g, client_id=other).refresh(tokens["refresh_token"])
    assert _logged(caplog) == line("the client isn't the one the refresh token was issued to", grant.id, asked=other)

    g.post_form("/oauth/token", {"grant_type": "password"})
    assert _logged(caplog) == line("its grant_type isn't supported", "unknown", "unknown", "none given")


def test_a_refused_token_request_never_logs_a_code_a_token_a_verifier_or_an_address(gateway, caplog):
    g, agent = gateway, Agent(gateway)
    caplog.set_level(logging.DEBUG)
    code = _code(g, agent)
    # A client that puts a secret where its id or its resource belongs.
    dotted = "a1b2c3d4e5f6." * 4  # a verifier may have dots, as a host does
    refused = 0
    for secret in (code, agent.verifier, "A1b2" * 11, dotted, PARENT, "parent%40example.com"):
        for given in (secret, f"https://other.example/{secret}", f"https://other.example/c?x={secret}",
                      f"https://{secret}@other.example/c", f"https://{secret}/c", f"{CHATGPT}\n{secret}"):
            for name in ("client_id", "resource"):
                r = g.post_form("/oauth/token", {"grant_type": "authorization_code", "code": "x", name: given})
                assert r.status == 400
                refused += 1
    tokens = agent.exchange(code).json()
    agent.refresh(tokens["refresh_token"])
    agent.refresh(tokens["refresh_token"])  # used before: refused

    assert caplog.text.count("A token request was refused") == refused + 1
    for secret in (code, agent.verifier, "A1b2" * 11, dotted, *g.mail.codes(PARENT), tokens["access_token"],
                   tokens["refresh_token"], PARENT, "parent%40example.com"):
        assert secret not in caplog.text


# ── The address and the code


def shown(page: Response) -> str:
    """A page's text as the browser shows it."""
    return html.unescape(page.body.decode())


def normalized(page: Response, address: str) -> str:
    return re.sub(r'value="[^"]+"', 'value=""', page.body.decode().replace(address, "ADDRESS"))


def test_known_and_unknown_addresses_get_the_same_page_and_only_a_recipient_of_one_household_a_code(
        harness, gateway):
    g = gateway
    g.household("ph-00000001", harness.config, [OTHER])

    pages = {address: Agent(g).address(address)[1] for address in (PARENT, "stranger@example.com", OTHER)}

    assert {p.status for p in pages.values()} == {200}
    assert len({normalized(page, address) for address, page in pages.items()}) == 1
    # Only the address that gets exactly one Household's Brief got a code: the Laines' address
    # gets two Households' Briefs now, so it gets none.
    assert [m["to"] for m in g.mail.sent] == [PARENT]
    # Not an address at all is said, which tells nothing about any Household.
    _, bad = Agent(g).address("not an address")
    assert "isn't an email address" in shown(bad)


SIGNUP = "https://gateway.example/join/" + "P" * 32


def test_the_code_page_points_known_and_unknown_addresses_alike_at_the_public_link(harness,
                                                                                   gateway):
    g = gateway
    g.sign_in.signup_url = SIGNUP
    link = f'<a href="{SIGNUP}">{SIGNUP}</a>'

    pages = {address: Agent(g).address(address)[1] for address in (PARENT, "stranger@example.com")}

    assert all(link in p.body.decode() and "Not signed up to Parent Recap yet?" in shown(p)
               for p in pages.values())
    assert len({normalized(page, address) for address, page in pages.items()}) == 1
    # And on the page that says a code was wrong.
    flow, _ = (agent := Agent(g)).address(PARENT)
    [code] = g.mail.codes(PARENT)[-1:]
    wrong = agent.code(flow, f"{(int(code) + 1) % 10 ** 6:06d}")
    assert "isn't right" in shown(wrong) and link in wrong.body.decode()


def test_without_a_sign_up_address_the_code_page_has_no_sign_up_line(gateway):
    _, page = Agent(gateway).address(PARENT)
    assert page.status == 200 and "/join/" not in page.body.decode()
    assert "Not signed up" not in shown(page)


def test_a_code_works_10_minutes_and_5_tries(gateway):
    g, agent = gateway, Agent(gateway)
    flow, _ = agent.address(PARENT)
    [code] = g.mail.codes(PARENT)

    wrong = [agent.code(flow, f"{(int(code) + n) % 10 ** 6:06d}") for n in range(1, 5)]
    assert [r.status for r in wrong] == [200] * 4
    assert "Tries left: 1." in shown(wrong[-1])
    fifth = back(agent.code(flow, "000000" if code != "000000" else "111111"))
    assert fifth["error"] == "access_denied" and fifth["iss"] == ISSUER
    assert agent.code(flow, code).status == 400  # that sign-in is over

    flow, _ = agent.address(PARENT)
    late = g.mail.codes(PARENT)[-1]
    g.clock.at += 10 * MINUTE
    expired = agent.code(flow, late)
    assert expired.status == 200 and "isn't right, or it has expired" in shown(expired)


def test_an_address_gets_at_most_3_codes_an_hour_and_none_once_the_days_mails_are_used_up(gateway):
    g = gateway

    for _ in range(4):
        Agent(g).address(PARENT)
    assert len(g.mail.codes(PARENT)) == 3
    g.clock.at += HOUR
    flow, _ = Agent(g).address(PARENT)
    assert len(g.mail.codes(PARENT)) == 4

    g.clock.at += HOUR
    g.mail.day_used_up = True  # the relay refuses: the confirmation mails' MAILS_PER_DAY is used up
    agent = Agent(g)
    flow, page = agent.address(PARENT)
    assert page.status == 200 and len(g.mail.codes(PARENT)) == 4
    for code in g.mail.codes(PARENT):
        assert "isn't right" in shown(agent.code(flow, code))


# ── The connection mail


def test_each_new_connection_is_mailed_with_a_link_that_revokes_it(gateway):
    g = gateway
    tokens = Agent(g).connect()

    [connected] = [m for m in g.mail.sent if not m["counted"]]
    assert connected["to"] == PARENT and "ChatGPT" in connected["text"]
    assert connected["subject"] == "Parent Recapiisi yhdistettiin tekoälyavustaja"
    link = re.search(r"https://gateway\.example/oauth/disconnect\?t=\S+", connected["text"])[0]

    asked = g.get(link)  # a mail scanner opening it disconnects nothing
    assert asked.status == 200 and '<form method="post">' in asked.body.decode() and "Katkaise" in asked.body.decode()
    assert g.mcp(tokens["access_token"]).status == 200

    done = g.request("POST", urlsplit(link).path + "?" + urlsplit(link).query, b"")
    assert done.status == 200 and "Katkaistu" in done.body.decode()
    assert g.grants.list() == []
    assert g.mcp(tokens["access_token"]).status == 401
    assert g.get(link).status == 404


# ── Limits


def test_a_connection_gets_429_past_60_calls_an_hour_and_500_a_day(harness, tmp_path):
    host = Quick()
    g = Gateway(tmp_path, host=host)
    try:
        token = Agent(g).connect()
        access = token["access_token"]
        statuses = [g.mcp(access).status for _ in range(61)]
        assert statuses == [200] * 60 + [429]
        over = g.mcp(access)
        assert "60 times this hour" in over.json()["error"]["message"] and over.headers["retry-after"]

        agent = Agent(g)
        for hour in range(1, 9):
            g.clock.at += HOUR
            access = agent.refresh(token["refresh_token"]).json()
            token = access
            for _ in range(60):
                g.mcp(access["access_token"])
        assert host.calls == 500
        day = g.mcp(token["access_token"])
        assert day.status == 429 and "500 times today" in day.json()["error"]["message"]
    finally:
        g.stop()


def test_the_token_endpoint_is_limited_per_ip_and_no_ip_is_stored(gateway, caplog):
    g = gateway
    caplog.set_level(logging.INFO)
    Agent(g).connect()  # one exchange from this address
    # High, as an agent's company refreshes every user's connection from a few addresses.
    answers = [g.post_form("/oauth/token", {"grant_type": "refresh_token", "refresh_token": "x"}).status
               for _ in range(TOKEN_PER_IP)]
    assert answers == [400] * (TOKEN_PER_IP - 1) + [429]
    # Past the limit, one line a minute, so a flood doesn't fill the journal.
    limited = "too many token requests from its IP address this hour"
    assert g.post_form("/oauth/token", {"grant_type": "refresh_token", "refresh_token": "x"}).status == 429
    assert caplog.text.count(limited) == 1
    g.clock.at += MINUTE
    assert g.post_form("/oauth/token", {"grant_type": "refresh_token", "refresh_token": "x"}).status == 429
    assert caplog.text.count(limited) == 2
    assert "203.0.113.7" not in caplog.text
    assert g.post_form("/oauth/token", {"grant_type": "refresh_token", "refresh_token": "x"},
                       caller="198.51.100.1").status == 400
    assert "203.0.113.7" not in g.grants.path.read_text()


# ── Clients that register themselves


def test_a_client_registers_itself_and_signs_in_with_its_own_redirect_uri(gateway):
    g = gateway
    registered = g.request("POST", "/oauth/register", json.dumps(
        {"client_name": "Claude", "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
         "token_endpoint_auth_method": "none"}).encode(), {"Content-Type": "application/json"})
    assert registered.status == 201
    client = registered.json()
    assert client["token_endpoint_auth_method"] == "none" and client["client_name"] == "Claude"

    agent = Agent(g, client_id=client["client_id"], redirect_uri="https://claude.ai/api/mcp/auth_callback")
    flow, _ = agent.address(PARENT)
    consent = agent.code(flow, g.mail.codes(PARENT)[-1])
    assert "Claude" in consent.body.decode() and "named itself" in consent.body.decode()
    r = agent.consent(flow)
    assert r.status == 303 and r.headers["location"].startswith("https://claude.ai/api/mcp/auth_callback?")
    assert Agent(g, client_id=client["client_id"]).start().status == 400  # not its redirect URI

    for refused in ({"redirect_uris": ["http://evil.example/cb"]}, {"redirect_uris": []},
                    {"redirect_uris": ["https://a.example/cb"], "token_endpoint_auth_method": "client_secret_basic"}):
        assert g.request("POST", "/oauth/register", json.dumps(refused).encode(),
                         {"Content-Type": "application/json"}).status == 400, refused


# ── The Demo Household's password (#1155)

DEMO = "ph-0de00000"
PASSWORD = "reviewers-only-2026"
REVIEW_PASSWORD = "the-second-reviewer-2026"


def make_demo(g: Gateway) -> None:
    """The Demo Household, made as `signup demo` makes it, its archive written at once."""
    home = g.host.create_user(DEMO)
    assert g.host.run_own(DEMO, [PROGRAM, "signup", "household"], json.dumps({"demo": True}))[0] == 0
    assert any((home / "ParentRecap").glob("*.raw.json"))


@pytest.fixture
def demo(gateway, monkeypatch):
    """The gateway with the Demo Household, its password set as `admin demo password` sets it."""
    monkeypatch.setattr(agent_grants, "PASSWORD_ITERATIONS", 1000)  # the test's time, not the server's
    make_demo(gateway)
    gateway.grants.set_demo(DEMO, PASSWORD)
    return gateway


def password(g: Gateway, flow: str, given: str) -> Response:
    return g.post_form("/oauth/authorize", {"flow": flow, "step": "password", "password": given})


def test_the_demo_household_signs_in_with_its_password_and_reads_its_made_up_family(demo):
    g, agent = demo, Agent(demo)

    flow, asked = agent.address("Demo@ParentRecap.com")

    page = asked.body.decode()
    assert 'type="password"' in page and "Demo Household" in page
    assert g.mail.sent == []  # no code is mailed to it
    consent = password(g, flow, PASSWORD)
    assert consent.status == 200 and "ChatGPT" in consent.body.decode()
    got = back(agent.consent(flow))
    assert got["iss"] == ISSUER
    tokens = agent.exchange(got["code"]).json()

    recent = call(g, tokens["access_token"], "recent_messages")["structuredContent"]
    assert recent["messages"] and {m["kid"] for m in recent["messages"]} <= {"Emma", "Leo", None}
    [grant] = g.grants.list()
    assert (grant.household, grant.address) == (DEMO, DEMO_ADDRESS)
    assert g.mail.sent == []  # nor the connection mail: nobody reads its address
    assert PASSWORD not in g.grants.path.read_text()  # only its hash is kept


def test_the_password_is_refused_for_every_other_household(demo):
    g = demo
    # A family's address, or one of no Household, is never asked for a password: the code page.
    for address in (PARENT, OTHER, "nobody@example.com"):
        agent = Agent(g)
        flow, asked = agent.address(address)
        assert 'type="password"' not in asked.body.decode()
        refused = password(g, flow, PASSWORD)
        assert refused.status == 400 and 'type="password"' not in refused.body.decode()
        assert agent.consent(flow).status == 400  # nothing was confirmed
    assert [m["to"] for m in g.mail.sent] == [PARENT, OTHER]
    assert g.grants.list() == []


def test_a_wrong_password_takes_5_tries_and_then_ends_the_sign_in(demo):
    g, agent = demo, Agent(demo)
    flow, _ = agent.address(DEMO_ADDRESS)

    for left in (4, 3, 2, 1):
        assert f"Tries left: {left}" in password(g, flow, "not-the-password").body.decode()
    ended = back(password(g, flow, "not-the-password"))
    assert ended["error"] == "access_denied" and ended["iss"] == ISSUER
    assert password(g, flow, PASSWORD).status == 400  # the right one, too late


def test_without_a_password_set_the_demo_address_is_asked_for_a_code_as_any_other(gateway):
    make_demo(gateway)

    _, asked = Agent(gateway).address(DEMO_ADDRESS)

    assert 'type="password"' not in asked.body.decode()
    assert gateway.mail.sent == []  # and no code is mailed to it: nobody reads it


def test_a_new_password_disconnects_the_agents_connected_with_the_old_one(demo):
    g, agent = demo, Agent(demo)
    flow, _ = agent.address(DEMO_ADDRESS)
    password(g, flow, PASSWORD)
    tokens = agent.exchange(back(agent.consent(flow))["code"]).json()
    assert g.mcp(tokens["access_token"]).status == 200

    g.grants.set_demo(DEMO, "a-new-password-for-2027")

    assert g.mcp(tokens["access_token"]).status == 401
    assert g.grants.demo_password(DEMO_ADDRESS, PASSWORD) is None
    assert g.grants.demo_password(DEMO_ADDRESS, "a-new-password-for-2027") == DEMO


def connect(g: Gateway, address: str, given: str) -> dict[str, Any]:
    """An agent connected to the Demo Household through `address` and its password: its tokens."""
    agent = Agent(g)
    flow, asked = agent.address(address)
    assert 'type="password"' in asked.body.decode()
    assert password(g, flow, given).status == 200
    return agent.exchange(back(agent.consent(flow))["code"]).json()


def test_the_review_address_signs_in_with_its_own_password_to_the_same_household(demo):
    g = demo
    g.grants.set_demo(DEMO, REVIEW_PASSWORD, REVIEW_ADDRESS)

    tokens = connect(g, "Review@ParentRecap.com", REVIEW_PASSWORD)

    assert g.mcp(tokens["access_token"]).status == 200
    [grant] = g.grants.list()
    assert (grant.household, grant.address) == (DEMO, REVIEW_ADDRESS)
    assert g.mail.sent == []  # no code, no connection mail: nobody reads it
    # Each address takes only its own password.
    agent = Agent(g)
    flow, _ = agent.address(DEMO_ADDRESS)
    assert "Tries left: 4" in password(g, flow, REVIEW_PASSWORD).body.decode()


def test_a_new_password_for_one_address_leaves_the_other_s_agents_connected(demo):
    g = demo
    g.grants.set_demo(DEMO, REVIEW_PASSWORD, REVIEW_ADDRESS)
    demo_tokens = connect(g, DEMO_ADDRESS, PASSWORD)
    review_tokens = connect(g, REVIEW_ADDRESS, REVIEW_PASSWORD)

    g.grants.set_demo(DEMO, "a-new-review-password", REVIEW_ADDRESS)

    assert g.mcp(review_tokens["access_token"]).status == 401
    assert g.mcp(demo_tokens["access_token"]).status == 200
    assert g.grants.demo_password(DEMO_ADDRESS, PASSWORD) == DEMO


def test_without_its_password_set_the_review_address_is_asked_for_a_code_and_mailed_none(demo):
    _, asked = Agent(demo).address(REVIEW_ADDRESS)

    assert 'type="password"' not in asked.body.decode()
    assert demo.mail.sent == []


def test_a_password_can_be_set_only_for_the_reviewer_addresses(demo):
    with pytest.raises(ValueError, match="only demo@parentrecap.com and review@parentrecap.com"):
        demo.grants.set_demo(DEMO, PASSWORD, PARENT)


def test_a_grants_file_written_before_the_review_address_keeps_its_password(demo):
    g = demo
    data = json.loads(g.grants.path.read_text())
    hashed = data["demo"]["passwords"][DEMO_ADDRESS]
    data["demo"] = {"household": DEMO, "address": DEMO_ADDRESS, "password": hashed}  # as #1155 wrote it
    g.grants.path.write_text(json.dumps(data))

    tokens = connect(g, DEMO_ADDRESS, PASSWORD)
    g.grants.set_demo(DEMO, REVIEW_PASSWORD, REVIEW_ADDRESS)

    assert g.mcp(tokens["access_token"]).status == 200
    assert g.grants.demo_password(DEMO_ADDRESS, PASSWORD) == DEMO
    assert g.grants.demo_password(REVIEW_ADDRESS, REVIEW_PASSWORD) == DEMO
