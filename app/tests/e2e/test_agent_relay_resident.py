"""`parent-recap agent-relay`, the Agent Relay's resident process that launchd keeps running on a
Mac once the relay is turned on (ADR 0062, #1264), end to end through main(): it connects to the
gateway the Household's config names, with the Gateway Key in the Keychain, and keeps the
connection until launchd stops it with SIGTERM, which closes it. Without a Gateway Key it ends at
once with RELAY_DONE, so launchd doesn't start it again. The evening run, while it is connected,
makes the same Brief as without it.

The gateway is its real Agent Relay (ops/gateway/agent_relay.py) on 127.0.0.1, in a thread of its
own; no certificate authority is reached. How the connection comes back after a drop, a sleep or
a gateway restart is in integration/test_relay_process.py."""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import threading
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

import pytest

from conftest import GATEWAY_KEY, html_for_golden
from family_brief import gateway as api
from family_brief import relay_process
from family_brief.config import Config
from family_brief.relay_certificate import Keeper
from family_brief.system import jobs
from nights import normal_night
from test_agent_relay import FakeKeys, gateway

pytestmark = pytest.mark.posix  # the Agent Relay is Mac only for now (ADR 0062)

NO_CA = "http://127.0.0.1:9/directory"  # nothing listens: the certificate's tries fail, harmlessly


class Gateway:
    """The gateway's Agent Relay, running in a thread of its own, which knows the Household's
    Gateway Key."""

    def __init__(self, tmp_path: Path) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        keys = FakeKeys()
        keys.keys.append({"id": "id-9", "name": "household-9", "value": GATEWAY_KEY, "is_active": True})
        self.relay = self.call(gateway(tmp_path, keys))
        self.url = "http://%s:%d" % self.relay.connect_address

    def call(self, coro: Coroutine[Any, Any, Any]) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(30)

    def connected(self) -> set[str]:
        async def hosts() -> set[str]:
            return set(self.relay.by_host)
        return self.call(hosts())

    def stop(self) -> None:
        self.call(self.relay.stop())
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)


@pytest.fixture
def gw(tmp_path, monkeypatch):
    monkeypatch.setattr(relay_process, "ACME_DIRECTORY", NO_CA)
    monkeypatch.setattr(relay_process, "TICK", 0.05)
    monkeypatch.setattr(relay_process, "LONGEST_RETRY", 0.2)
    server = Gateway(tmp_path)
    yield server
    server.stop()


def eventually(condition: Callable[[], bool], seconds: float = 15) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def test_it_keeps_the_households_connection_until_launchd_stops_it(harness, gw):
    harness.config["llm"]["gateway_url"] = gw.url
    harness.store_gateway_key()
    seen: list[set[str]] = []

    def launchd() -> None:
        if eventually(lambda: bool(gw.connected())):
            seen.append(gw.connected())
            os.kill(os.getpid(), signal.SIGTERM)  # as launchctl unload does
        else:  # never connected: take the key away, so the process ends instead of hanging the test
            harness.secrets.pop(api.ACCOUNT, None)
    stopper = threading.Thread(target=launchd, daemon=True)
    stopper.start()

    assert harness.cli("agent-relay") == jobs.RELAY_DONE
    stopper.join(5)

    assert len(seen) == 1 and len(seen[0]) == 1  # the Household's own address, at its gateway
    assert eventually(lambda: gw.connected() == set(), 5)  # stopped, it closed the connection


def test_without_a_gateway_key_it_ends_at_once_and_launchd_leaves_it_be(harness, gw, caplog):
    harness.config["llm"]["gateway_url"] = gw.url
    harness.gateway_key = None

    with caplog.at_level(logging.INFO, logger="family_brief.relay_process"):
        assert harness.cli("agent-relay") == jobs.RELAY_DONE

    assert "there's no Gateway Key" in caplog.text
    assert gw.connected() == set()


def test_a_gateway_address_without_https_never_gets_the_key(harness, gw, caplog):
    harness.config["llm"]["gateway_url"] = "http://gateway.example"
    harness.store_gateway_key()

    with caplog.at_level(logging.INFO, logger="family_brief.relay_process"):
        assert harness.cli("agent-relay") == jobs.RELAY_DONE

    assert "isn't https" in caplog.text
    assert GATEWAY_KEY not in caplog.text


def test_the_evening_brief_is_the_same_while_the_relay_is_connected(harness, gw, golden, tmp_path):
    normal_night(harness, "en")
    config = harness.home / ".family" / "config.yaml"
    keeper = Keeper(tmp_path / "relay", directory=NO_CA)
    resident = relay_process.Resident(lambda: relay_process.Target(gw.url, GATEWAY_KEY), keeper, config)

    async def start() -> asyncio.Task[int]:
        return asyncio.create_task(resident.run())
    running = gw.call(start())
    assert eventually(lambda: bool(gw.connected()))

    assert harness.run() == 0

    [email] = harness.sent
    golden("normal_night.en.txt", email.text)
    golden("normal_night.en.html", html_for_golden(email.html))
    assert gw.connected() == {resident.host}  # the run left the connection alone

    async def stop() -> None:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
    gw.call(stop())


def test_turned_on_it_is_installed_as_a_resident_job_running_this_install_through_app(harness):
    cfg = Config.model_validate(harness.config)

    relay_process.install(cfg)

    assert jobs.program(jobs.RELAY)[1:] == ["-m", "family_brief", "agent-relay"]
    assert harness.jobs.relay_log_dir == cfg.archive.resolved_dir() / "logs"
    assert jobs.relay_status().running

    relay_process.remove()

    assert jobs.relay_status() == jobs.AlwaysStatus(installed=False, running=False)
