"""A relay Household's sign-in (ADR 0062, #1262), on the hosted Agent Connector's own sign-in: an
agent that names the Household's relay address as its resource gets a code mailed only to a
confirmed Recipient of that Household, the addresses its Gateway Key is bound to, and then an
access token the gateway signed, lasting an hour, with scope read and that address as its
audience, which the Household's computer checks itself (relay_tokens.Access). Refresh tokens stay
on the gateway. Each grant revoked, by its disconnect link or by `admin`, reaches the computer over
its relay connection in moments, and its token stops working there.

Driven as test_agent_oauth.py drives the hosted sign-in, with its Gateway; the relay Households'
lookups are a fake here, and the real ones (the Agent Relay, the Brief relay's bindings, the Mac's
connection) in the last test. The hosted sign-in is test_agent_oauth.py's, which runs unchanged.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from conftest import REAL_RUN, msg
from family_brief import agent_relay as mac
from family_brief.agent_oauth import Relays
from family_brief.agent_service import GatewayRelays
from family_brief.relay_tokens import Access, Signer, SigningError
from family_brief.system import profile
from test_agent_oauth import ISSUER, LAINE, OTHER, PARENT, VIRTANEN, Agent, Gateway, _logged, back
from test_agent_relay import FakeKeys, gw
from test_brief_relay import br

pytestmark = pytest.mark.posix  # the gateway's Linux, and ssh-keygen as on the Mac

DOMAIN = "relay.example"
HOST = f"k3f9x2abcd12.{DOMAIN}"
OTHER_HOST = f"zz9x2abcd999.{DOMAIN}"
ADDRESS = f"https://{HOST}/mcp"
PARENT_R = "parent@relay-family.example"
PARTNER_R = "partner@relay-family.example"  # bound to the key, never confirmed
NEIGHBOUR = "parent@neighbours.example"  # the other relay Household's
AGENTS_KEY = "agents-key-0123456789abcdef"
HOUR = timedelta(hours=1)


def make_signer(folder: Path) -> Signer:
    key = folder / "token-key"
    REAL_RUN([str(profile.current().ssh_keygen), "-q", "-t", "ed25519", "-N", "", "-C", "",
                    "-f", str(key)], check=True)
    return Signer(key)


class FakeRelays(Relays):
    """The relay Households: by hostname, the confirmed Recipients of the one connected there."""

    def __init__(self, signer: Signer, households: dict[str, list[tuple[str, str]]]) -> None:
        super().__init__(DOMAIN, signer, AGENTS_KEY)
        self.households = households
        self.asked: list[str] = []

    def recipients(self, host: str) -> list[tuple[str, str]]:
        self.asked.append(host)
        return self.households.get(host, [])


class RelayAgent(Agent):
    """An agent that signs in for a relay Household's address."""

    def __init__(self, gateway: Gateway, resource: str = ADDRESS) -> None:
        super().__init__(gateway)
        self.resource = resource

    def start(self, **changed: str | None) -> Any:
        return super().start(**{"resource": self.resource, **changed})

    def exchange(self, code: str, **changed: str) -> Any:
        return super().exchange(code, **{"resource": self.resource, **changed})

    def refresh(self, refresh_token: str) -> Any:
        return self.g.post_form("/oauth/token", {"grant_type": "refresh_token", "refresh_token": refresh_token,
                                                 "client_id": self.client_id, "resource": self.resource})


def snapshot_for(g: Gateway, host: str, key: str | None = AGENTS_KEY) -> Any:
    """What the Agent Relay reads, GET /v1/relay/grants, and would send `host`'s computer."""
    r = g.request("GET", "/v1/relay/grants", headers={"x-agents-key": key} if key is not None else {})
    if r.status != 200:
        return r.status
    got = r.json()
    mine = got["households"].get(host, {})
    return {"key": got["key"], "serial": mine.get("serial", 0), "grants": mine.get("grants", [])}


def computer(g: Gateway, host: str = HOST) -> Access:
    """The Household's computer, as it stands after the gateway's latest snapshot; its clock is
    the gateway's."""
    access = Access(f"https://{host}/mcp", clock=g.clock.seconds)
    assert access.update(snapshot_for(g, host))
    return access


@pytest.fixture
def relays(harness, tmp_path) -> FakeRelays:
    # The gateway's and the computer's own ssh-keygen sign and check: the harness fakes every
    # other command.
    harness.processes.answers.insert(0, lambda cmd, prog, **k: REAL_RUN(cmd, **k) if prog == "ssh-keygen" else None)
    return FakeRelays(make_signer(tmp_path), {HOST: [(PARENT_R, "fi")], OTHER_HOST: [(NEIGHBOUR, "en")]})


@pytest.fixture
def gateway(harness, tmp_path, relays):
    g = Gateway(tmp_path, relays=relays)
    g.household(VIRTANEN, harness.config, [{"address": PARENT, "language": "fi"}], msg(
        "wilma", "w-1", "2026-09-27T08:00:00+03:00", "Retki on perjantaina.", sender="Opettaja",
        subject="Retki perjantaina", kid="Mia"))
    g.household(LAINE, harness.config, [OTHER])
    yield g
    g.stop()


def test_a_confirmed_recipient_gets_the_code_and_a_signed_hour_long_token_for_its_address(gateway, relays):
    g, agent = gateway, RelayAgent(gateway)

    flow, asked = agent.address("Parent@Relay-Family.example")
    assert asked.status == 200
    [mailed] = g.mail.sent
    assert mailed["to"] == PARENT_R and mailed["counted"] is True
    assert mailed["subject"] == "Parent Recapin koodisi"
    assert relays.asked == [HOST]
    assert agent.code(flow, g.mail.codes(PARENT_R)[-1]).status == 200
    got = back(agent.consent(flow))
    assert got["iss"] == ISSUER

    r = agent.exchange(got["code"])
    assert r.status == 200, r.body
    issued = r.json()
    assert issued["token_type"] == "Bearer" and issued["expires_in"] == 3600 and issued["scope"] == "read"
    assert issued["access_token"].startswith("prt1.")

    [grant] = g.grants.list()
    assert (grant.household, grant.resource, grant.address) == (HOST, ADDRESS, PARENT_R)
    claims = computer(g).check(issued["access_token"])
    assert claims is not None and claims.grant == grant.id and claims.audience == ADDRESS
    assert claims.expires == int(g.clock.seconds()) + 3600
    # Another Household's computer, and the hosted /mcp, read nothing with it.
    assert computer(g, OTHER_HOST).check(issued["access_token"]) is None
    assert g.mcp(issued["access_token"]).status == 401
    # The token says which grant, not whose: no address in it.
    assert PARENT_R not in json.dumps(claims.__dict__) and "relay-family" not in issued["access_token"]
    # The connection mail, as for a Hosted Household, with its disconnect link.
    [connected] = [m for m in g.mail.sent if not m["counted"]]
    assert connected["to"] == PARENT_R and "/oauth/disconnect?t=" in connected["text"]


@pytest.mark.parametrize("address", [PARTNER_R, NEIGHBOUR, PARENT, OTHER, "demo@parentrecap.com",
                                     "nobody@example.com"])
def test_the_code_goes_to_no_one_but_a_confirmed_recipient_of_that_household(gateway, relays, address):
    g = gateway
    known = RelayAgent(g).address(PARENT_R)[1]
    g.mail.sent.clear()
    page = RelayAgent(g).address(address)[1]

    assert g.mail.sent == []
    # The same page as for the address that got its code, so it says nothing of who does.
    strip = lambda body: re.sub(rb'value="[^"]+"|[^ <>]+@[^ <>]+', b"", body)  # noqa: E731
    assert page.status == 200 and strip(page.body) == strip(known.body)


def test_a_household_with_no_connected_computer_or_relay_sign_in_off_gets_no_code(gateway, relays, tmp_path):
    g = gateway
    unknown = f"https://nobody00000a.{DOMAIN}/mcp"
    RelayAgent(g, unknown).address(PARENT_R)
    assert g.mail.sent == []

    off = Gateway(tmp_path / "off")  # no relays: as the gateway is before the relay is turned on
    try:
        refused = back(RelayAgent(off).start())
        assert refused["error"] == "invalid_target"
    finally:
        off.stop()


@pytest.mark.parametrize("resource", [f"https://{HOST}", f"https://{HOST}/", f"HTTPS://{HOST.upper()}/mcp"])
def test_the_households_address_is_named_as_the_hosted_one_may_be(gateway, resource):
    g = gateway
    agent = RelayAgent(g, resource)
    flow, _ = agent.address(PARENT_R)
    agent.code(flow, g.mail.codes(PARENT_R)[-1])
    tokens = agent.exchange(back(agent.consent(flow))["code"])
    assert tokens.status == 200, tokens.body
    assert computer(g).check(tokens.json()["access_token"]) is not None


@pytest.mark.parametrize("resource", [f"https://{HOST}/other", f"http://{HOST}/mcp", f"https://{HOST}:8443/mcp",
                                      f"https://a.b.{DOMAIN}/mcp", f"https://{DOMAIN}/mcp",
                                      f"https://{HOST}/mcp?x=1"])
def test_anything_else_under_the_relay_domain_is_refused(gateway, resource):
    assert back(RelayAgent(gateway, resource).start())["error"] == "invalid_target"


def test_the_token_is_bound_to_the_address_its_grant_was_made_for(gateway, caplog):
    g = gateway
    caplog.set_level(logging.INFO)
    for other in (f"https://{OTHER_HOST}/mcp", f"{ISSUER}/mcp"):
        agent = RelayAgent(g)
        flow, _ = agent.address(PARENT_R)
        agent.code(flow, g.mail.codes(PARENT_R)[-1])
        code = back(agent.consent(flow))["code"]
        caplog.clear()
        r = agent.exchange(code, resource=other)
        assert r.status == 400 and r.json()["error"] == "invalid_target", other
        [refused] = _logged(caplog)
        assert f"it asked for the resource {other}, not its grant's {ADDRESS} (grant g-" in refused


def test_a_token_that_cant_be_signed_logs_one_line_with_why(gateway, relays, caplog, monkeypatch):
    g, agent = gateway, RelayAgent(gateway)
    first = agent.connect(PARENT_R)
    [grant] = g.grants.list()

    def broken(claims: dict[str, Any]) -> str:
        raise SigningError("ssh-keygen couldn't sign (exit 1)")

    monkeypatch.setattr(relays.signer, "sign", broken)
    caplog.set_level(logging.INFO)
    caplog.clear()
    assert agent.refresh(first["refresh_token"]).status == 500

    assert [r.levelno for r in caplog.records if r.name == "family_brief.agent_oauth"] == [logging.ERROR]
    [refused] = _logged(caplog)
    assert f"couldn't be signed: ssh-keygen couldn't sign (exit 1) (grant {grant.id}, " in refused


def test_a_refresh_for_an_address_not_served_any_more_logs_that_reason(gateway, caplog):
    g, agent = gateway, RelayAgent(gateway)
    first = agent.connect(PARENT_R)
    caplog.set_level(logging.INFO)
    caplog.clear()

    g.sign_in.relays = None  # the relay was turned off on the gateway
    refused = g.post_form("/oauth/token", {"grant_type": "refresh_token", "refresh_token": first["refresh_token"],
                                           "client_id": agent.client_id})

    assert refused.status == 400 and refused.json()["error"] == "invalid_grant"
    [line] = _logged(caplog)
    assert f"its grant's address {ADDRESS} isn't served any more (grant g-" in line


def test_refresh_tokens_stay_on_the_gateway_and_are_refused_once_the_grant_is_revoked(gateway):
    g, agent = gateway, RelayAgent(gateway)
    first = agent.connect(PARENT_R)
    assert first["refresh_token"] and not first["refresh_token"].startswith("prt1.")

    g.clock.at += 2 * HOUR
    assert computer(g).check(first["access_token"]) is None  # past its hour
    renewed = agent.refresh(first["refresh_token"])
    assert renewed.status == 200, renewed.body
    renewed = renewed.json()
    assert computer(g).check(renewed["access_token"]) is not None

    [connected] = [m for m in g.mail.sent if not m["counted"]]
    link = urlsplit(re.search(r"https://gateway\.example/oauth/disconnect\?t=\S+", connected["text"])[0])
    assert g.request("POST", f"{link.path}?{link.query}", b"").status == 200

    refused = agent.refresh(renewed["refresh_token"])
    assert refused.status == 400 and refused.json()["error"] == "invalid_grant"
    assert computer(g).check(renewed["access_token"]) is None  # the next snapshot hasn't the grant


def test_the_grants_feed_is_for_the_relays_only_and_lists_relay_households_alone(gateway):
    g = gateway
    assert snapshot_for(g, HOST, key=None) == 401
    assert snapshot_for(g, HOST, key="wrong") == 401
    RelayAgent(g).connect(PARENT_R)
    Agent(g).connect(PARENT)

    got = g.request("GET", "/v1/relay/grants", headers={"x-agents-key": AGENTS_KEY}).json()
    assert list(got["households"]) == [HOST]
    assert got["key"] == g.sign_in.relays.signer.public_key
    # Not served beside the sign-in's public paths: Caddy routes none of /v1/ to the service.
    assert g.request("POST", "/v1/relay/grants", headers={"x-agents-key": AGENTS_KEY}).status in (404, 405)


def test_the_hosted_sign_in_never_asks_the_relays_and_reads_as_before(gateway, relays):
    g = gateway
    Agent(g).address(PARENT_R)  # the hosted /mcp: no Hosted Household's Brief goes to it
    assert g.mail.sent == []
    tokens = Agent(g).connect(PARENT)
    assert not tokens["access_token"].startswith("prt1.")
    assert g.mcp(tokens["access_token"]).status == 200
    assert relays.asked == []
    assert [grant.resource for grant in g.grants.list()] == [f"{ISSUER}/mcp"]


# ── End to end: the Agent Relay, the Brief relay's bindings and the Mac's connection


class Thread:
    def __init__(self, server: ThreadingHTTPServer) -> None:
        self.server = server
        self.thread = threading.Thread(target=server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def brief_relay(tmp_path: Path, key_id: str) -> Thread:
    """The Brief relay with one key made on request, bound to PARENT_R (confirmed) and PARTNER_R
    (not), serving its localhost endpoints."""
    bindings = tmp_path / "bindings.json"
    bindings.write_text(json.dumps({"keys": {key_id: {"name": "household-1", "made": "2026-12-01", "recipients": [
        {"address": PARENT_R, "language": "fi", "token": "t1", "confirmed": "2026-12-01T19:00:00Z"},
        {"address": PARTNER_R, "language": "en", "token": "t2", "confirmed": None}]}}}))
    relay = br.Relay(keys=None, cap=None, mailer=None, stop_url="", bindings=br.Bindings(bindings),
                     confirm_url="", agents_key=AGENTS_KEY)
    return Thread(ThreadingHTTPServer(("127.0.0.1", 0), br.handler(relay)))


async def until(condition: Callable[[], bool], seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "never happened"
        await asyncio.sleep(0.05)


def test_each_revoked_grant_reaches_the_computer_over_its_connection_and_its_token_stops_there(tmp_path):
    async def scenario() -> None:
        service: dict[str, Callable[[], dict[str, Any]]] = {}  # the agents service, once it runs
        relay = gw.AgentRelay(br.Bifrost("http://bifrost", "u", "p", fetch=FakeKeys()), tmp_path / "state",
                              DOMAIN, grants=lambda: service["grants"](), grants_every=0.1, agents_key=AGENTS_KEY)
        await relay.start(("127.0.0.1", 0), ("127.0.0.1", 0))
        address, port = relay.connect_address
        connection = await mac.open_connection(f"http://{address}:{port}", "sk-bf-relay-household-one")
        serving = asyncio.create_task(connection.serve(("127.0.0.1", 9)))
        brief = brief_relay(tmp_path, "id-1")
        real = GatewayRelays(DOMAIN, make_signer(tmp_path), AGENTS_KEY, relay_url=f"http://{address}:{port}",
                             brief_url=f"http://127.0.0.1:{brief.server.server_address[1]}")
        g = Gateway(tmp_path / "gateway", relays=real)
        service["grants"] = gw.read_grants(f"{g.server.url}/v1/relay/grants", AGENTS_KEY)
        g.clock.at = type(g.clock.at).fromtimestamp(time.time(), g.clock.at.tzinfo)  # the computer's clock
        on_mac = connection.access
        resource = f"https://{connection.host}/mcp"
        try:
            # The partner's address is bound but never confirmed: no code.
            await asyncio.to_thread(RelayAgent(g, resource).address, PARTNER_R)
            assert g.mail.sent == []

            agent = RelayAgent(g, resource)
            first = (await asyncio.to_thread(agent.connect, PARENT_R))["access_token"]
            second = (await asyncio.to_thread(RelayAgent(g, resource).connect, PARENT_R))["access_token"]
            await until(lambda: on_mac.check(first) is not None and on_mac.check(second) is not None)
            assert on_mac.key == real.signer.public_key

            # By the disconnect link in the connection mail.
            link = urlsplit(re.search(r"https://gateway\.example/oauth/disconnect\?t=\S+",
                                      [m for m in g.mail.sent if not m["counted"]][0]["text"])[0])
            assert (await asyncio.to_thread(g.request, "POST", f"{link.path}?{link.query}", b"")).status == 200
            await until(lambda: on_mac.check(first) is None)
            assert on_mac.check(second) is not None

            # By `admin`, which changes the grants file itself.
            g.grants.revoke_household(connection.host)
            await until(lambda: on_mac.check(second) is None)
        finally:
            connection.close()
            await serving
            await relay.stop()
            g.stop()
            brief.stop()

    asyncio.run(asyncio.wait_for(scenario(), 60))


# ── Turning the relay off (#1265)

def revoke(g: Gateway, host: str, key: str | None = AGENTS_KEY) -> Any:
    """What the Agent Relay asks when a computer turns the relay off: POST /v1/relay/revoke."""
    return g.request("POST", "/v1/relay/revoke", json.dumps({"host": host}).encode(),
                     headers={"Content-Type": "application/json",
                              **({"x-agents-key": key} if key is not None else {})})


def test_the_relay_alone_revokes_every_grant_of_a_household_that_turned_the_relay_off(gateway):
    g = gateway
    mine = [RelayAgent(g).connect(PARENT_R), RelayAgent(g).connect(PARENT_R)]
    hosted = Agent(g).connect(PARENT)
    assert revoke(g, HOST, key=None).status == 401
    assert revoke(g, HOST, key="wrong").status == 401
    assert revoke(g, f"{ISSUER}/mcp").status == 400  # only a relay hostname's grants
    assert len(g.grants.list(HOST)) == 2

    r = revoke(g, HOST)

    assert r.status == 200 and r.json() == {"revoked": 2}
    assert g.grants.list(HOST) == []
    assert snapshot_for(g, HOST)["grants"] == []
    for tokens in mine:
        assert RelayAgent(g).refresh(tokens["refresh_token"]).status == 400
    assert g.mcp(hosted["access_token"]).status == 200  # a Hosted Household's are left alone
    assert revoke(g, HOST).json() == {"revoked": 0}


def test_turning_off_on_the_mac_revokes_its_agents_through_the_relay_and_frees_its_address(tmp_path):
    async def scenario() -> None:
        service: dict[str, Any] = {}  # the agents service, once it runs
        relay = gw.AgentRelay(br.Bifrost("http://bifrost", "u", "p", fetch=FakeKeys()), tmp_path / "state",
                              DOMAIN, grants=lambda: service["grants"](), grants_every=0.1, agents_key=AGENTS_KEY,
                              revoke=lambda host: service["revoke"](host))
        await relay.start(("127.0.0.1", 0), ("127.0.0.1", 0))
        address, port = relay.connect_address
        url = f"http://{address}:{port}"
        connection = await mac.open_connection(url, "sk-bf-relay-household-one")
        serving = asyncio.create_task(connection.serve(("127.0.0.1", 9)))
        brief = brief_relay(tmp_path, "id-1")
        real = GatewayRelays(DOMAIN, make_signer(tmp_path), AGENTS_KEY, relay_url=url,
                             brief_url=f"http://127.0.0.1:{brief.server.server_address[1]}")
        g = Gateway(tmp_path / "gateway", relays=real)
        service["grants"] = gw.read_grants(f"{g.server.url}/v1/relay/grants", AGENTS_KEY)
        service["revoke"] = gw.revoke_grants(f"{g.server.url}/v1/relay/revoke", AGENTS_KEY)
        resource = f"https://{connection.host}/mcp"
        try:
            agent = RelayAgent(g, resource)
            tokens = await asyncio.to_thread(agent.connect, PARENT_R)
            assert len(g.grants.list(connection.host)) == 1

            await mac.release(url, "sk-bf-relay-household-one")

            await asyncio.wait_for(serving, 5)  # the gateway closed the connection
            assert g.grants.list(connection.host) == []
            refused = await asyncio.to_thread(agent.refresh, tokens["refresh_token"])
            assert refused.status == 400 and refused.json()["error"] == "invalid_grant"
            again = await mac.open_connection(url, "sk-bf-relay-household-one")
            assert again.host != connection.host  # a new address when turned on again
            again.close()
        finally:
            connection.close()
            await asyncio.gather(serving, return_exceptions=True)
            await relay.stop()
            g.stop()
            brief.stop()

    asyncio.run(asyncio.wait_for(scenario(), 60))
