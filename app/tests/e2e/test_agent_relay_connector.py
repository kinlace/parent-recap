"""A cloud agent reaching a local Household's Agent Connector through the Agent Relay (ADR 0062,
#1263), end to end on real sockets: the gateway's Agent Relay and sign-in, the Mac's outbound
connection, and the Mac's TLS endpoint for its relay address (relay_connector.py), with a
certificate of its own. The agent opens TLS to the relay hostname at the gateway's SNI listener,
so it talks to the Mac.

The agent finds the gateway as the authorization server in the Mac's Protected Resource Metadata,
signs in there, and then gets, for each JSON-RPC message, exactly what `parent-recap
agent-connector` answers over stdio. The Mac refuses a missing, expired, wrong-audience,
wrong-scope or revoked token, and every token until the gateway has sent its key and the
Household's grants. No call reaches the gateway's agents service: the Mac checks each token
itself."""
from __future__ import annotations

import asyncio
import datetime
import json
import logging
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from conftest import NOW, REAL_RUN
from family_brief import agent_connector
from family_brief import agent_relay as mac
from family_brief import relay_connector
from test_agent_connector import Client, archive
from test_agent_oauth import ISSUER
from test_agent_oauth import Gateway as SignInGateway
from test_agent_relay import FakeKeys, gw
from test_agent_relay_sign_in import AGENTS_KEY, DOMAIN, NEIGHBOUR, PARENT_R, FakeRelays, RelayAgent, make_signer
from test_brief_relay import br

pytestmark = pytest.mark.posix  # the gateway's Linux, and ssh-keygen as on the Mac

CREATE_CONNECTION = socket.create_connection  # before the harness fakes it: the gateway is real here
OTHER_HOST = f"zz9x2abcd999.{DOMAIN}"
INITIALIZE = {"jsonrpc": "2.0", "id": 0, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "muse", "version": "1"}}}


def certificate(host: str, folder: Path) -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """The Mac's own certificate for `host`, as relay_certificate.py's Keeper would hold: its
    server context, and an agent's client context that trusts only it. Valid for years either
    side, as OpenSSL checks it against the real clock, not the harness's."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(datetime.datetime(2020, 1, 1, tzinfo=datetime.UTC))
            .not_valid_after(datetime.datetime(2100, 1, 1, tzinfo=datetime.UTC))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    (folder / "cert.pem").write_bytes(pem)
    (folder / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                       serialization.NoEncryption()))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(folder / "cert.pem", folder / "key.pem")
    return server, ssl.create_default_context(cadata=pem.decode())


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


class World:
    """The gateway (its Agent Relay and its agents service's sign-in) and the Mac (its connection
    and its endpoint), with the harness's Household on the Mac."""

    def __init__(self, harness: Any, tmp_path: Path, feed: bool = True) -> None:
        self.harness, self.tmp_path, self.feed = harness, tmp_path, feed
        self.signer = make_signer(tmp_path)
        self.relays = FakeRelays(self.signer, {})
        self.gateway = SignInGateway(tmp_path / "gateway", relays=self.relays)
        self.reached: list[str] = []  # what the agents service was asked, by path
        sign_in, service = self.gateway.sign_in, self.gateway.server.service
        handle, post = sign_in.handle, service.post
        sign_in.handle = lambda method, path, *a, **k: (self.reached.append(path), handle(method, path, *a, **k))[1]
        service.post = lambda *a, **k: (self.reached.append("/mcp"), post(*a, **k))[1]

    async def start(self) -> None:
        read = gw.read_grants(f"{self.gateway.server.url}/v1/relay/grants", AGENTS_KEY)

        def grants() -> dict[str, Any]:
            if not self.feed:
                raise OSError("the agents service isn't answering")
            return read()
        self.relay = gw.AgentRelay(br.Bifrost("http://bifrost", "u", "p", fetch=FakeKeys()), self.tmp_path / "state",
                                   DOMAIN, grants=grants, grants_every=0.05, agents_key=AGENTS_KEY)
        await self.relay.start(("127.0.0.1", 0), ("127.0.0.1", 0))
        address, port = self.relay.connect_address
        self.connection = await mac.open_connection(f"http://{address}:{port}", "sk-bf-relay-household-one")
        self.host = self.connection.host
        self.resource = f"https://{self.host}/mcp"
        self.relays.households.update({self.host: [(PARENT_R, "fi")], OTHER_HOST: [(NEIGHBOUR, "en")]})
        (self.tmp_path / "mac").mkdir()
        server_ctx, self.client_ctx = certificate(self.host, self.tmp_path / "mac")
        self.config = self.harness.home / ".family" / "config.yaml"
        self.serving = asyncio.create_task(relay_connector.answer_agents(self.connection, ISSUER, server_ctx,
                                                                         self.config))

    async def stop(self) -> None:
        self.connection.close()
        await asyncio.wait_for(self.serving, 10)
        await self.relay.stop()
        self.gateway.stop()

    # ── The agent

    async def sign_in(self, resource: str | None = None, address: str = PARENT_R) -> str:
        tokens = await asyncio.to_thread(RelayAgent(self.gateway, resource or self.resource).connect, address)
        return tokens["access_token"]

    async def https(self, method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None
                    ) -> Response:
        """One request to the Household's address, through the gateway's SNI listener."""
        sni_host, sni_port = self.relay.sni_address
        reader, writer = await asyncio.wait_for(asyncio.open_connection(
            sni_host, sni_port, ssl=self.client_ctx, server_hostname=self.host), 10)
        head = {"Host": self.host, "Connection": "close", "Content-Length": str(len(body)), **(headers or {})}
        writer.write(f"{method} {path} HTTP/1.1\r\n".encode() + "".join(f"{k}: {v}\r\n" for k, v in head.items()).encode()
                     + b"\r\n" + body)
        await writer.drain()
        raw = await asyncio.wait_for(reader.read(), 60)
        writer.close()
        top, _, rest = raw.partition(b"\r\n\r\n")
        lines = top.decode("latin-1").split("\r\n")
        return Response(int(lines[0].split(" ")[1]),
                        {n.strip().lower(): v.strip() for n, _, v in (line.partition(":") for line in lines[1:])}, rest)

    async def mcp(self, token: str | None, request: dict[str, Any]) -> Response:
        return await self.https("POST", "/mcp", json.dumps(request).encode(), {
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            **({"Authorization": f"Bearer {token}"} if token else {})})

    async def until_taken(self, token: str) -> None:
        await until(lambda: self.connection.access.check(token) is not None)


async def until(condition: Callable[[], bool], seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not await asyncio.to_thread(condition):
        assert time.monotonic() < deadline, "never happened"
        await asyncio.sleep(0.05)


@pytest.fixture
def world(harness, tmp_path, monkeypatch):
    monkeypatch.setattr(socket, "create_connection", CREATE_CONNECTION)
    # The gateway's and the Mac's own ssh-keygen sign and check: the harness fakes every other command.
    harness.processes.answers.insert(0, lambda cmd, prog, **k: REAL_RUN(cmd, **k) if prog == "ssh-keygen" else None)
    archive(harness)
    return World(harness, tmp_path)


def run(world: World, scenario: Callable[[World], Any]) -> None:
    async def whole() -> None:
        await world.start()
        try:
            await scenario(world)
        finally:
            await world.stop()
    asyncio.run(asyncio.wait_for(whole(), 120))


def call(rid: int, tool: str, **arguments: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}


def test_an_agent_finds_the_gateway_signs_in_and_gets_the_local_connectors_own_answers(world, harness, capsys,
                                                                                         monkeypatch):
    requests = [INITIALIZE, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, call(2, "recent_messages"),
                call(3, "brief"), call(4, "list_sources"), call(5, "upcoming"), call(6, "no_such_tool")]
    over_stdio = Client(harness, capsys, monkeypatch).session(*requests)  # also writes the Household's config

    async def scenario(w: World) -> None:
        # Discovery, as a cloud agent's MCP client does it.
        refused = await w.mcp(None, INITIALIZE)
        assert refused.status == 401
        metadata_url = f"https://{w.host}/.well-known/oauth-protected-resource"
        assert refused.headers["www-authenticate"] == f'Bearer resource_metadata="{metadata_url}", scope="read"'
        for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            metadata = await w.https("GET", path)
            assert metadata.status == 200 and metadata.headers["content-type"] == "application/json"
            assert metadata.json() == {"resource": w.resource, "authorization_servers": [ISSUER],
                                       "scopes_supported": ["read"], "bearer_methods_supported": ["header"],
                                       "resource_name": "Parent Recap"}
        server = (await asyncio.to_thread(w.gateway.request, "GET", "/.well-known/oauth-authorization-server")).json()
        assert server["issuer"] == ISSUER

        token = await w.sign_in()
        await w.until_taken(token)
        w.reached.clear()

        for request in requests:
            answer = await w.mcp(token, request)
            assert answer.status == 200, answer.body
            expected = over_stdio[request["id"]]
            if request is INITIALIZE:  # the same, with what an unreachable connector means (#1267)
                said = expected["result"]["instructions"]
                expected["result"]["instructions"] = said + " " + agent_connector.RELAY_NOTE
            if request["method"] == "tools/list":  # the same, with that in a sentence (#1356)
                for tool in expected["result"]["tools"]:
                    tool["description"] += " " + agent_connector.RELAY_TOOL_NOTE
            assert answer.json() == expected, request
        assert (await w.mcp(token, {"jsonrpc": "2.0", "method": "notifications/initialized"})).status == 202
        # The hosted service's own method isn't an agent's.
        unknown = (await w.mcp(token, {"jsonrpc": "2.0", "id": 9, "method": "parent-recap/recipients"})).json()
        assert unknown["error"]["code"] == -32601

        # The Mac checked every token itself: the agents service was asked nothing but the grants
        # the relay reads for every computer.
        assert set(w.reached) <= {"/v1/relay/grants"}

    run(world, scenario)
    assert over_stdio[2]["result"]["isError"] is False and over_stdio[2]["result"]["structuredContent"]["messages"]


def test_missing_expired_wrong_audience_wrong_scope_and_revoked_tokens_are_refused(world, harness, capsys,
                                                                                     monkeypatch):
    Client(harness, capsys, monkeypatch).session()  # writes the Household's config

    async def scenario(w: World) -> None:
        async def refused(authorization: str | None, error: str | None = "invalid_token") -> None:
            r = await w.https("POST", "/mcp", json.dumps(INITIALIZE).encode(), {
                "Content-Type": "application/json", **({"Authorization": authorization} if authorization else {})})
            assert r.status == 401, (authorization, r.status, r.body)
            said = r.headers["www-authenticate"]
            assert said.startswith(f'Bearer resource_metadata="https://{w.host}/.well-known/oauth-protected-resource"')
            assert (f'error="{error}"' in said) if error else ("error=" not in said)
            assert r.body == b""

        await refused(None, error=None)
        await refused("Basic dXNlcjpwYXNz", error=None)
        await refused("Bearer not-a-token")

        valid = await w.sign_in()
        await w.until_taken(valid)
        assert (await w.mcp(valid, INITIALIZE)).status == 200

        # Expired: signed in two hours ago, so its hour is over.
        w.gateway.clock.at = NOW - datetime.timedelta(hours=2)
        expired = await w.sign_in()
        w.gateway.clock.at = NOW
        await refused(f"Bearer {expired}")

        # Another relay Household's address, and the hosted connector's.
        await refused(f"Bearer {await w.sign_in(f'https://{OTHER_HOST}/mcp', NEIGHBOUR)}")
        grant = next(g for g in w.gateway.grants.list() if g.household == w.host and g.resource == w.resource)
        claims = {"iss": ISSUER, "aud": w.resource, "scope": "read", "gid": grant.id, "gen": grant.serial,
                  "iat": int(NOW.timestamp()), "exp": int(NOW.timestamp()) + 3600}
        await refused(f"Bearer {w.signer.sign({**claims, 'aud': f'{ISSUER}/mcp'})}")
        # Another scope than read.
        await refused(f"Bearer {w.signer.sign({**claims, 'scope': 'write'})}")
        assert (await w.mcp(w.signer.sign(claims), INITIALIZE)).status == 200  # the same, with scope read

        # Revoked, as `admin` or the disconnect link does: refused once the grants reach the Mac.
        w.gateway.grants.revoke_household(w.host)
        await until(lambda: w.connection.access.check(valid) is None)
        await refused(f"Bearer {valid}")

    run(world, scenario)


def test_no_token_is_taken_before_the_gateway_has_sent_its_key_and_the_households_grants(world, harness, capsys,
                                                                                          monkeypatch):
    Client(harness, capsys, monkeypatch).session()
    world.feed = False

    async def scenario(w: World) -> None:
        token = await w.sign_in()
        await asyncio.sleep(0.3)
        waiting = await w.mcp(token, INITIALIZE)
        assert waiting.status == 503 and waiting.headers["retry-after"]
        assert "still connecting" in waiting.json()["error"]["message"]

        w.feed = True
        await w.until_taken(token)
        assert (await w.mcp(token, INITIALIZE)).status == 200

    run(world, scenario)


def test_the_instructions_say_an_unreachable_connector_means_the_computer_is_off_and_name_the_hosted_one(
        world, harness, capsys, monkeypatch):
    over_stdio = Client(harness, capsys, monkeypatch).session(INITIALIZE)[0]["result"]["instructions"]

    async def scenario(w: World) -> None:
        token = await w.sign_in()
        await w.until_taken(token)
        said = (await w.mcp(token, INITIALIZE)).json()["result"]["instructions"]
        assert said.startswith(over_stdio)
        relayed = said[len(over_stdio):]
        for words in ("can't be reached", "off, asleep or offline", "relay was turned off", "new address",
                      "don't guess", "hosted Parent Recap",
                      "Wilma", "not merged"):
            assert words in relayed, words

    run(world, scenario)
    assert "asleep" not in over_stdio  # over stdio the agent is on the same computer


def test_each_tool_says_what_no_answer_means_over_the_relay_only(world, harness, capsys, monkeypatch):
    """#1356: an agent whose call failed said the server was busy and suggested waiting."""
    listing = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    client = Client(harness, capsys, monkeypatch)
    before = client.session(listing)[1]["result"]["tools"]

    async def scenario(w: World) -> None:
        token = await w.sign_in()
        await w.until_taken(token)
        for _ in range(2):  # said once each time, however often the agent lists the tools
            relayed = (await w.mcp(token, listing)).json()["result"]["tools"]
            assert [t["name"] for t in relayed] == [t["name"] for t in before]
            for tool in relayed:
                for words in ("off, asleep or offline", "relay turned off", "waiting doesn't", "new address"):
                    assert tool["description"].count(words) == 1, (tool["name"], words)

    run(world, scenario)
    after = client.session(listing)[1]["result"]["tools"]
    assert after == before  # over stdio the agent is on the same computer
    assert not any("asleep" in tool["description"] for tool in after)


def test_no_request_or_answer_content_reaches_any_log_or_disk(world, harness, capsys, monkeypatch, caplog):
    """The agent's question (a marked kid's name) and the answer (a class group's message) pass
    through the gateway and the Mac, and neither appears in any log line, on stdout or stderr, in
    any file the gateway keeps, or in any file the Mac wrote while answering."""
    Client(harness, capsys, monkeypatch).session()
    caplog.set_level(logging.DEBUG)
    asked, answered = "Quillon-Marker-Kid", "liikuntavaatteet"

    def files(root: Path) -> dict[Path, bytes]:
        return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} if root.exists() else {}

    async def scenario(w: World) -> None:
        token = await w.sign_in()
        await w.until_taken(token)
        before = files(harness.home)
        capsys.readouterr()
        caplog.clear()

        got = await w.mcp(token, call(1, "recent_messages"))
        assert answered in got.body.decode()
        await w.mcp(token, call(2, "upcoming", kid=asked))
        await w.mcp(token, call(3, "brief", date=asked))
        await w.mcp(token, call(4, "no_such_tool", note=asked))
        await asyncio.sleep(0.2)

        written = {p: b for p, b in files(harness.home).items() if before.get(p) != b}
        for path, data in [*written.items(), *files(w.tmp_path / "state").items(),
                           *files(w.tmp_path / "gateway").items()]:
            for secret in (asked, answered):
                assert secret.encode() not in data, (secret, path)

    run(world, scenario)
    seen = capsys.readouterr()
    for secret in (asked, answered):
        assert secret not in caplog.text
        assert secret not in seen.out and secret not in seen.err
