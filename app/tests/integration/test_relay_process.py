"""The Agent Relay's resident process on the Mac (relay_process.py, ADR 0062, #1264), driven on
real sockets: the gateway's Agent Relay (ops/gateway/agent_relay.py) behind a test cable the
tests can cut, and a fake ACME server (tests/fake_acme.py) in Let's Encrypt's place.

The process connects with the Household's Gateway Key, gets its certificate through TLS-ALPN-01
and serves the Agent Connector at its address, which an agent then reaches through the gateway.
It comes back by itself after the gateway restarts, after the network went silent (Wi-Fi lost,
the connection neither closed nor answering), and at once after the Mac wakes from sleep; while
the gateway can't be reached it tries again ever more slowly up to a cap, and a refused key much
more slowly. Stopping it closes the connection. With nothing to keep (no Gateway Key) it ends
with RELAY_DONE, and once the installed version changed it ends so launchd starts the new one."""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from family_brief import relay_certificate as rc
from family_brief import relay_process
from family_brief.system import jobs
from fake_acme import FakeAcme
from test_agent_relay import KEY, FakeKeys, ask, gateway

pytestmark = pytest.mark.posix  # the Agent Relay is Mac only for now (ADR 0062)

METADATA = b"GET /.well-known/oauth-protected-resource HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"


@pytest.fixture
def acme() -> Any:
    server = FakeAcme().start()
    yield server
    server.stop()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Seconds where the real process has tens of them."""
    monkeypatch.setattr(relay_process, "TICK", 0.05)
    monkeypatch.setattr(relay_process, "PING_EVERY", 0.1)
    monkeypatch.setattr(relay_process, "DEAD_AFTER", 0.6)
    monkeypatch.setattr(relay_process, "FIRST_RETRY", 0.05)
    monkeypatch.setattr(relay_process, "LONGEST_RETRY", 0.4)
    monkeypatch.setattr(relay_process, "REFUSED_RETRY", 1.5)
    monkeypatch.setattr(relay_process, "STEADY", 0.5)

# The waits after each failed try with `quick`'s times and no jitter: doubling from FIRST_RETRY,
# then capped at LONGEST_RETRY.
BACKOFF = [0.05, 0.1, 0.2, 0.4, 0.4, 0.4, 0.4]


class Cable:
    """The Mac's network between it and the gateway's connect port: `connections` counts each the
    Mac opened, `cut` makes the open ones pass nothing either way without closing, as Wi-Fi lost
    under a connection does, and `down` refuses new ones until `up`."""

    def __init__(self) -> None:
        self.connections: list[float] = []  # when each was opened, on the monotonic clock
        self.cut_ones: set[int] = set()
        self.open: set[int] = set()
        self.is_down = False
        self.to: tuple[str, int] | None = None

    async def start(self, to: tuple[str, int]) -> "Cable":
        self.to = to
        self.server = await asyncio.start_server(self._pass, "127.0.0.1", 0)
        return self

    @property
    def url(self) -> str:
        host, port = self.server.sockets[0].getsockname()[:2]
        return f"http://{host}:{port}"

    def cut(self) -> None:
        self.cut_ones |= self.open

    async def _pass(self, mac_r: asyncio.StreamReader, mac_w: asyncio.StreamWriter) -> None:
        self.connections.append(time.monotonic())
        if self.is_down:
            mac_w.close()
            return
        number = len(self.connections)
        self.open.add(number)
        try:
            gw_r, gw_w = await asyncio.open_connection(*self.to)
        except OSError:
            mac_w.close()
            return

        async def pump(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            while data := await r.read(65536):
                if number not in self.cut_ones:
                    w.write(data)
                    await w.drain()
            w.close()
        try:
            await asyncio.gather(pump(mac_r, gw_w), pump(gw_r, mac_w), return_exceptions=True)
        finally:
            self.open.discard(number)

    async def stop(self) -> None:
        self.server.close()


class Mac:
    """The resident process, run as its own task, for the Household with the Gateway Key `key`."""

    def __init__(self, tmp_path: Any, acme: FakeAcme, url: Callable[[], str], key: str = KEY) -> None:
        self.keeper = rc.Keeper(tmp_path / "relay", directory=acme.directory, poll=0.05)
        self.process = relay_process.Resident(lambda: relay_process.Target(url(), key), self.keeper,
                                              tmp_path / "config.yaml")
        self.task = asyncio.create_task(self.process.run())

    async def stop(self) -> None:
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)


async def until(condition: Callable[[], bool], seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "never happened"
        await asyncio.sleep(0.02)


async def served(relay: Any, mac: Mac, acme: FakeAcme) -> dict[str, Any]:
    """The Mac's Protected Resource Metadata, as an agent gets it at the Household's address
    through the gateway, once the Mac holds its certificate."""
    await until(lambda: mac.process.host in relay.by_host and mac.keeper.status().expires is not None)
    context = __import__("ssl").create_default_context(cadata=acme.root_pem)
    _, answer = await ask(relay, mac.process.host, context, METADATA)
    head, _, body = answer.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200"), head
    return json.loads(body)


async def connected_again(relay: Any, mac: Mac, before: Any) -> None:
    """Until the gateway holds another connection of the Mac's than `before`. It hears that the
    old one ended only after the Mac opened the next, so until then a request can still go to the
    old one and be reset."""
    await until(lambda: relay.by_host.get(mac.process.host) not in (None, before))


def run(scenario: Callable[[], Awaitable[None]]) -> None:
    asyncio.run(asyncio.wait_for(scenario(), 60))


def test_it_connects_gets_its_certificate_and_serves_the_agent_connector_at_its_address(tmp_path, acme):
    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        cable = await Cable().start(relay.connect_address)
        mac = Mac(tmp_path, acme, lambda: cable.url)

        metadata = await served(relay, mac, acme)

        assert metadata["resource"] == f"https://{mac.process.host}/mcp"
        assert metadata["authorization_servers"] == [cable.url]  # the gateway it connects to
        assert acme.validated == [mac.process.host]
        assert len(cable.connections) == 1
        await mac.stop()
        await relay.stop()

    run(scenario)


def test_it_comes_back_by_itself_after_the_gateway_restarts(tmp_path, acme):
    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        connect, sni = relay.connect_address, relay.sni_address
        mac = Mac(tmp_path, acme, lambda: f"http://{connect[0]}:{connect[1]}")
        await served(relay, mac, acme)
        host = mac.process.host

        await relay.stop()  # a deploy: every computer's connection closes
        await asyncio.sleep(0.3)  # down for a moment: the Mac's tries fail meanwhile
        relay = gw_again(tmp_path)
        await relay.start(connect, sni)

        await served(relay, mac, acme)
        assert mac.process.host == host  # the same address, and the same certificate
        assert acme.validated == [host]
        await mac.stop()
        await relay.stop()

    run(scenario)


def gw_again(tmp_path: Any) -> Any:
    from test_agent_relay import DOMAIN, br, gw
    return gw.AgentRelay(br.Bifrost("http://bifrost", "u", "p", fetch=FakeKeys()), tmp_path / "state", DOMAIN)


def test_a_connection_gone_silent_as_after_wifi_loss_is_dropped_and_made_again(tmp_path, acme):
    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        cable = await Cable().start(relay.connect_address)
        mac = Mac(tmp_path, acme, lambda: cable.url)
        await served(relay, mac, acme)

        before = relay.by_host[mac.process.host]
        cable.cut()  # nothing passes and nothing closes: only the Mac's pings go unanswered
        cut_at = time.monotonic()

        await until(lambda: len(cable.connections) == 2)
        assert time.monotonic() - cut_at >= relay_process.DEAD_AFTER - relay_process.TICK
        await connected_again(relay, mac, before)
        await served(relay, mac, acme)
        await mac.stop()
        await relay.stop()

    run(scenario)


def test_a_quiet_connection_is_kept(tmp_path, acme):
    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        cable = await Cable().start(relay.connect_address)
        mac = Mac(tmp_path, acme, lambda: cable.url)
        await served(relay, mac, acme)

        await asyncio.sleep(relay_process.DEAD_AFTER * 3)  # no agent asks: the pings keep it

        assert len(cable.connections) == 1
        await mac.stop()
        await relay.stop()

    run(scenario)


def test_after_the_mac_wakes_it_connects_again_at_once(tmp_path, acme, clocks, monkeypatch):
    monkeypatch.setattr(relay_process, "DEAD_AFTER", 60.0)  # silence alone wouldn't tell yet

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        cable = await Cable().start(relay.connect_address)
        mac = Mac(tmp_path, acme, lambda: cable.url)
        await served(relay, mac, acme)

        before = relay.by_host[mac.process.host]
        clocks.sleep(3600)  # the lid was closed for an hour

        await until(lambda: len(cable.connections) == 2, 2)
        await connected_again(relay, mac, before)
        await served(relay, mac, acme)
        await mac.stop()
        await relay.stop()

    run(scenario)


def test_while_the_gateway_cant_be_reached_it_tries_again_ever_more_slowly_up_to_a_cap(tmp_path, acme, monkeypatch):
    # The waits the process asks for, not the gaps a busy runner measures between tries (#1322).
    monkeypatch.setattr(relay_process, "JITTER", 0.0)
    waits: list[float] = []
    real_pause = relay_process.Resident._pause

    async def recording_pause(self: relay_process.Resident, seconds: float) -> None:
        waits.append(seconds)
        await real_pause(self, seconds)

    monkeypatch.setattr(relay_process.Resident, "_pause", recording_pause)

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        cable = await Cable().start(relay.connect_address)
        cable.is_down = True
        mac = Mac(tmp_path, acme, lambda: cable.url)

        await until(lambda: len(waits) >= 7)
        assert waits[:len(BACKOFF)] == BACKOFF

        cable.is_down = False  # the network is back
        await served(relay, mac, acme)
        await mac.stop()
        await relay.stop()

    run(scenario)


@pytest.mark.parametrize("draw", [0.0, 0.5, 0.999])
def test_the_jitter_adds_at_most_its_share_to_each_wait(monkeypatch, draw):
    monkeypatch.setattr(relay_process, "random", SimpleNamespace(random=lambda: draw))
    waits = [relay_process._backoff(failures) for failures in range(1, len(BACKOFF) + 1)]
    assert waits == pytest.approx([w * (1 + relay_process.JITTER * draw) for w in BACKOFF])
    assert max(waits) < relay_process.LONGEST_RETRY * (1 + relay_process.JITTER)


def test_after_waking_it_tries_at_once_rather_than_waiting_out_its_pause(tmp_path, acme, clocks, monkeypatch):
    monkeypatch.setattr(relay_process, "FIRST_RETRY", 30.0)
    monkeypatch.setattr(relay_process, "LONGEST_RETRY", 30.0)

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        cable = await Cable().start(relay.connect_address)
        cable.is_down = True  # no network as the Mac went to sleep
        mac = Mac(tmp_path, acme, lambda: cable.url)
        await until(lambda: len(cable.connections) == 1)
        cable.is_down = False

        clocks.sleep(3600)

        await served(relay, mac, acme)
        assert len(cable.connections) == 2
        await mac.stop()
        await relay.stop()

    run(scenario)


def test_a_refused_key_is_tried_again_only_after_a_long_wait(tmp_path, acme):
    async def scenario() -> None:
        keys = FakeKeys()
        keys.revoke(KEY)
        relay = await gateway(tmp_path, keys)
        cable = await Cable().start(relay.connect_address)
        mac = Mac(tmp_path, acme, lambda: cable.url)

        await until(lambda: len(cable.connections) == 2, 5)

        assert cable.connections[1] - cable.connections[0] >= relay_process.REFUSED_RETRY - 0.1
        assert mac.process.host is None
        await mac.stop()
        await relay.stop()

    run(scenario)


def test_stopping_it_closes_the_connection(tmp_path, acme):
    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        mac = Mac(tmp_path, acme, lambda: "http://%s:%d" % relay.connect_address)
        await served(relay, mac, acme)

        await mac.stop()

        await until(lambda: relay.by_host == {}, 5)
        await relay.stop()

    run(scenario)


def test_with_nothing_to_keep_it_ends_and_launchd_leaves_it_be(tmp_path, acme):
    def nothing() -> relay_process.Target:
        raise relay_process.Done("there's no Gateway Key in the Keychain")

    async def scenario() -> int:
        keeper = rc.Keeper(tmp_path / "relay", directory=acme.directory)
        return await relay_process.Resident(nothing, keeper, tmp_path / "config.yaml").run()

    assert asyncio.run(asyncio.wait_for(scenario(), 10)) == jobs.RELAY_DONE


def test_a_key_the_keychain_wont_give_now_is_asked_for_again_later(tmp_path, acme, monkeypatch):
    monkeypatch.setattr(relay_process, "REFUSED_RETRY", 0.2)
    asked: list[float] = []

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address

        def target() -> relay_process.Target:
            asked.append(time.monotonic())
            if len(asked) < 3:
                raise relay_process.NotYet("macOS asks for the Keychain password first")
            return relay_process.Target("http://%s:%d" % relay.connect_address, KEY)
        keeper = rc.Keeper(tmp_path / "relay", directory=acme.directory, poll=0.05)
        task = asyncio.create_task(relay_process.Resident(target, keeper, tmp_path / "config.yaml").run())

        await until(lambda: relay.by_host != {}, 5)
        assert asked[1] - asked[0] >= 0.15
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await relay.stop()

    run(scenario)


def test_once_another_version_is_installed_it_ends_so_launchd_starts_that_one(tmp_path, acme, monkeypatch):
    version = ["/ParentRecap/versions/1.0.0.ab12"]
    monkeypatch.setattr(relay_process, "_version", lambda: version[0])

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        mac = Mac(tmp_path, acme, lambda: "http://%s:%d" % relay.connect_address)
        await served(relay, mac, acme)

        version[0] = "/ParentRecap/versions/1.1.0.cd34"  # an update switched `app`

        assert await asyncio.wait_for(mac.task, 5) == relay_process.RESTART != jobs.RELAY_DONE
        await until(lambda: relay.by_host == {}, 5)
        await relay.stop()

    run(scenario)


def test_an_http_gateway_is_taken_only_on_this_computer():
    assert relay_process.secure_enough("https://gateway.parentrecap.com")
    assert relay_process.secure_enough("http://127.0.0.1:8080")
    assert not relay_process.secure_enough("http://gateway.parentrecap.com")
    assert not relay_process.secure_enough("ftp://gateway.parentrecap.com")


def test_a_key_the_gateway_says_connected_too_often_waits_as_long_as_it_says(tmp_path, acme):
    tries: list[float] = []

    async def limited(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        tries.append(time.monotonic())
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 429 Too Many Requests\r\nRetry-After: 1\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()

    async def scenario() -> None:
        server = await asyncio.start_server(limited, "127.0.0.1", 0)
        mac = Mac(tmp_path, acme, lambda: "http://%s:%d" % server.sockets[0].getsockname()[:2])

        await until(lambda: len(tries) == 2, 5)

        assert tries[1] - tries[0] >= 0.95  # not the backoff's LONGEST_RETRY
        await mac.stop()
        server.close()

    run(scenario)
