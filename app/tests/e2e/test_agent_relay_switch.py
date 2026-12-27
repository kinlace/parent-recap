"""The Agent Relay's switch in `manage` (ADR 0062, #1265), through `parent-recap setup relay`:
off by default; `on` first shows the notice in the parent's language, with Let's Encrypt's terms,
and changes nothing; with the parent's yes it gets a send-only Gateway Key when there is none,
installs `cryptography` when it's missing, installs the resident process's login item and shows
the address once the Mac has it and its certificate. `off` stops the process, and the gateway
revokes the Household's grants and releases its address. Uninstall does what `off` does.

The gateway is its real Agent Relay (ops/gateway/agent_relay.py) on 127.0.0.1, in a thread of its
own, with the agents service's revocation as a fake; the certificate authority is tests/fake_acme.py.
launchd is the harness's jobs fake, which here runs the real resident process (relay_process.py)
in the gateway's thread when the login item is installed, and stops it when it's removed.
pip is the harness's process fake."""
from __future__ import annotations

import asyncio
import datetime
import json
import socket
import ssl
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

import pytest

from conftest import GATEWAY_KEY
from fake_acme import FakeAcme
from fake_system import LINUX, WINDOWS
from family_brief import agent_relay as mac
from family_brief import gateway as api
from family_brief import install_record, relay_certificate, relay_process, relay_switch
from family_brief.relay_certificate import Keeper
from test_agent_relay import FakeKeys, FakeRevoke, ask, gateway
from test_uninstall import set_up, uninstall

pytestmark = pytest.mark.posix  # the Agent Relay is Mac only for now (ADR 0062)

MADE_KEY = "sk-bf-made-on-request-0"  # the send-only key the gateway makes on request (fake_outbox.py)
# The real one, before the harness fakes the network the evening run waits for: Let's Encrypt's
# stand-in checks the challenge through the gateway with it.
REAL_CONNECT = socket.create_connection
METADATA = b"GET /.well-known/oauth-protected-resource HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"


class Gateway:
    """The gateway's Agent Relay in a thread of its own, which knows the Household's Gateway Key
    and the one it would make on request, and Let's Encrypt's stand-in, which checks through it.
    With `grants`, the agents service's feed of the gateway's key and each Household's grants,
    which a test changes in `feed`, as the service would (#1262)."""

    def __init__(self, tmp_path: Path, grants: dict[str, Any] | None = None) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.keys = keys = FakeKeys()
        keys.keys += [{"id": "id-9", "name": "household-9", "value": GATEWAY_KEY, "is_active": True},
                      {"id": "id-10", "name": "household-10", "value": MADE_KEY, "is_active": True}]
        self.revoke = FakeRevoke()
        self.feed = grants
        fed = {} if grants is None else {"grants": lambda: self.feed, "grants_every": 0.05}
        self.relay = self.call(gateway(tmp_path, keys, revoke=self.revoke, **fed))
        self.url = "http://%s:%d" % self.relay.connect_address
        # Its certificates are dated from the harness's held clock, but OpenSSL checks them by the
        # real one: with the usual 90 days they ran out for good on 26 December 2026.
        self.acme = FakeAcme(lifetime=datetime.timedelta(days=3650)).start()
        self.acme.validate_at = self.relay.sni_address

    def call(self, coro: Coroutine[Any, Any, Any]) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(30)

    def connected(self) -> set[str]:
        async def hosts() -> set[str]:
            return set(self.relay.by_host)
        return self.call(hosts())

    def drop_all(self) -> None:
        """Closes every computer's connection from the gateway's side, as a deploy does."""
        async def drop() -> None:
            for tunnel in list(self.relay.by_key.values()):
                tunnel.close()
        self.call(drop())

    def metadata(self, host: str) -> dict[str, Any]:
        """The Mac's Protected Resource Metadata, as an agent gets it at the address."""
        context = ssl.create_default_context(cadata=self.acme.root_pem)
        _, answer = self.call(ask(self.relay, host, context, METADATA))
        head, _, body = answer.partition(b"\r\n\r\n")
        assert head.startswith(b"HTTP/1.1 200"), head
        return json.loads(body)

    def stop(self) -> None:
        self.call(self.relay.stop())
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)
        self.acme.stop()


class Launchd:
    """What launchd does with the relay's login item: runs the resident process while it's
    installed, as `parent-recap agent-relay` would, and stops it (SIGTERM) when it's removed."""

    def __init__(self, harness: Any, gw: Gateway) -> None:
        self.harness, self.gw = harness, gw
        self.task: Any = None
        self.started = 0
        harness.jobs.relay_launchd = self

    def __call__(self, program: list[str] | None) -> None:
        if program is None:
            if self.task is not None:
                task, self.task = self.task, None

                async def stop() -> None:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                self.gw.call(stop())
            return
        assert program[-1] == "agent-relay"
        config = self.harness.home / ".family" / "config.yaml"
        resident = relay_process.Resident(relay_process.find(config),
                                          Keeper(directory=self.gw.acme.directory, poll=0.05), config)

        async def start() -> Any:
            return asyncio.create_task(resident.run())
        self.task = self.gw.call(start())
        self.started += 1


@pytest.fixture
def gw(tmp_path, monkeypatch):
    monkeypatch.setattr(relay_process, "TICK", 0.05)
    monkeypatch.setattr(relay_process, "LONGEST_RETRY", 0.2)
    monkeypatch.setattr(relay_switch, "WAIT", 20.0)
    monkeypatch.setattr(relay_switch, "POLL", 0.05)
    server = Gateway(tmp_path / "gateway")
    yield server
    server.stop()


@pytest.fixture
def mac_on(harness, gw, monkeypatch):
    """A Mac whose config uses the test's gateway, with launchd running the resident process."""
    monkeypatch.setattr(socket, "create_connection", REAL_CONNECT)
    harness.config["llm"]["gateway_url"] = gw.url
    launchd = Launchd(harness, gw)
    yield launchd
    launchd(None)


@pytest.fixture
def pip(harness, monkeypatch):
    """`cryptography` missing until pip installs it: pip's commands, as the harness answered them."""
    monkeypatch.setitem(sys.modules, "cryptography", None)  # what a default install leaves out
    commands: list[list[str]] = []

    def answer(cmd: list[str], prog: str, **_k: Any) -> subprocess.CompletedProcess | None:
        if cmd[1:4] != ["-m", "pip", "install"]:
            return None
        commands.append(cmd)
        sys.modules.pop("cryptography", None)  # installed: importable again
        return subprocess.CompletedProcess(cmd, 0, "Successfully installed cryptography-48.0.1\n", "")
    harness.processes.answers.insert(0, answer)
    return commands


def relay(harness, capsys, *args: str) -> tuple[int, dict[str, Any]]:
    capsys.readouterr()
    code = harness.cli("setup", "relay", *args)
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def eventually(condition: Callable[[], bool], seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


# ── The notice

@pytest.mark.parametrize("language, words", [("fi", "Let's Encryptin tilaajasopimuksen"),
                                             ("zh", "订户协议"), ("en", "Subscriber Agreement")])
def test_on_first_shows_the_notice_in_the_parents_language_and_turns_nothing_on(
        harness, mac_on, capsys, language, words):
    harness.config["email"]["to"] = [{"address": "parent@example.com", "language": language}, "partner@example.com"]
    harness.gateway_key = None

    code, said = relay(harness, capsys, "on")

    assert code == 0 and said["result"] == "notice" and said["language"] == language
    assert words in said["notice"] and relay_switch.TERMS in said["notice"]
    assert said["terms"] == relay_switch.TERMS and said["on"] is False
    assert harness.jobs.relay is None  # off by default, and still off
    assert harness.key_requests == [] and gw_untouched(mac_on)
    assert relay(harness, capsys, "status")[1]["result"] == "off"


def gw_untouched(launchd: Launchd) -> bool:
    return launchd.started == 0 and launchd.gw.connected() == set() and launchd.gw.revoke.hosts == []


def test_the_notice_says_what_the_gateway_sees_and_cant_in_a_language_asked_for(harness, mac_on, capsys):
    _, said = relay(harness, capsys, "on", "--language", "en")

    text = said["notice"]
    assert "sees only that an agent connected, when, and how much data passed" in text
    assert "can't read" in text and "keeps none of them" in text
    assert "Let's Encrypt's Subscriber Agreement on your family's behalf" in text
    assert relay(harness, capsys, "on", "--language", "sv")[1]["language"] == "en"  # no text in sv: English


# ── On

def test_turned_on_it_gets_a_send_only_key_installs_cryptography_and_shows_the_address(
        harness, mac_on, pip, capsys):
    harness.config["llm"]["backend"] = "claude"
    harness.gateway_key = None  # its AI is its own: no key until it asks for one (ADR 0033)

    code, said = relay(harness, capsys, "on", "--agreed")

    assert code == 0, said
    assert said["result"] == "on" and said["key_requested"] is True
    [host] = mac_on.gw.connected()
    assert said["address"] == f"https://{host}/mcp"
    assert said["unconfirmed"] == ["parent@example.com", "partner@example.com"]
    assert "confirmed" in said["next"]
    assert harness.secrets[api.ACCOUNT] == MADE_KEY
    assert [r["address"] for r in harness.key_requests[0]] == ["parent@example.com", "partner@example.com"]
    [install] = pip
    assert install[0] == sys.executable and "--require-hashes" in install and install[-1] == "cryptography"
    assert harness.jobs.relay[-3:] == ["-m", "family_brief", "agent-relay"]
    assert mac_on.gw.acme.validated == [host]  # its own certificate, through TLS-ALPN-01
    assert mac_on.gw.metadata(host)["resource"] == said["address"]  # an agent reaches it there
    assert relay(harness, capsys, "status")[1] == {
        "result": "on", "address": said["address"], "certificate_expires": said["certificate_expires"]}


def test_a_household_with_its_key_and_cryptography_is_asked_for_neither(harness, mac_on, capsys):
    harness.store_gateway_key()
    harness.confirm("parent@example.com", "partner@example.com")

    code, said = relay(harness, capsys, "on", "--agreed")

    assert code == 0 and said["result"] == "on" and said["unconfirmed"] == []
    assert harness.key_requests == [] and "key_requested" not in said
    assert not [c for c in harness.commands if c[1:3] == ["-m", "pip"]]
    assert relay(harness, capsys, "on", "--agreed")[1]["address"] == said["address"]  # on already: the same
    assert mac_on.started == 1


def test_on_stops_before_anything_when_the_package_cant_be_installed(harness, mac_on, monkeypatch, capsys):
    harness.store_gateway_key()
    monkeypatch.setitem(sys.modules, "cryptography", None)
    harness.processes.answers.insert(0, lambda cmd, prog, **k: subprocess.CompletedProcess(
        cmd, 1, "", "ERROR: THESE PACKAGES DO NOT MATCH THE HASHES\n") if cmd[1:3] == ["-m", "pip"] else None)

    code, said = relay(harness, capsys, "on", "--agreed")

    assert code == 1 and said["result"] == "packages-failed" and "HASHES" in said["error"]
    assert harness.jobs.relay is None and gw_untouched(mac_on)


def test_on_installs_nothing_when_the_gateway_cant_be_reached(harness, mac_on, capsys):
    harness.store_gateway_key()
    harness.config["llm"]["gateway_url"] = "http://127.0.0.1:9"  # nothing listens

    code, said = relay(harness, capsys, "on", "--agreed")

    assert code == 1 and said["result"] == "unreachable"
    assert harness.jobs.relay is None


@pytest.mark.parametrize("platform", [WINDOWS, LINUX])
def test_it_is_mac_only(harness, mac_on, capsys, platform):
    harness.system = platform
    harness.store_gateway_key()

    code, said = relay(harness, capsys, "on", "--agreed")

    assert code == 1 and said["result"] == "mac-only"
    assert harness.jobs.relay is None and gw_untouched(mac_on)


def test_a_household_on_the_gateway_without_https_isnt_offered_it(harness, mac_on, capsys):
    harness.config["llm"]["gateway_url"] = "http://gateway.example"
    harness.store_gateway_key()

    assert relay(harness, capsys, "on", "--agreed")[1]["result"] == "not-offered"
    assert harness.jobs.relay is None


# ── Off

def test_off_stops_the_process_and_the_gateway_revokes_the_grants_and_releases_the_address(
        harness, mac_on, capsys):
    harness.store_gateway_key()
    _, on = relay(harness, capsys, "on", "--agreed")
    [host] = mac_on.gw.connected()

    code, said = relay(harness, capsys, "off")

    assert code == 0 and said == {"result": "off"}
    assert harness.jobs.relay is None
    assert eventually(lambda: mac_on.gw.connected() == set())
    assert mac_on.gw.revoke.hosts == [host]
    assert not (harness.home / ".family" / "relay" / relay_certificate.STATUS).exists()
    # The ACME account key stays for the next `on`; only uninstall removes it (#1301).
    assert (harness.home / ".family" / "relay" / relay_certificate.ACCOUNT).exists()
    assert relay(harness, capsys, "status")[1] == {"result": "off"}

    _, again = relay(harness, capsys, "on", "--agreed")
    assert again["result"] == "on" and again["address"] != on["address"]  # a new address


def test_off_that_cant_reach_the_gateway_says_so_and_releases_when_run_again(harness, mac_on, capsys):
    harness.store_gateway_key()
    relay(harness, capsys, "on", "--agreed")
    [host] = mac_on.gw.connected()
    mac_on.gw.revoke.down = True  # the gateway can't revoke the grants just now

    code, said = relay(harness, capsys, "off")

    assert code == 1 and said["result"] == "release-failed" and "off again" in said["next"]
    assert harness.jobs.relay is None  # off, and its connection closed, all the same
    assert eventually(lambda: mac_on.gw.connected() == set())
    mac_on.gw.revoke.down = False
    assert relay(harness, capsys, "off") == (0, {"result": "off"})
    assert mac_on.gw.revoke.hosts == [host]


def test_off_when_it_was_never_on_asks_the_gateway_nothing(harness, mac_on, capsys):
    harness.store_gateway_key()

    assert relay(harness, capsys, "off") == (0, {"result": "off"})
    assert gw_untouched(mac_on)


# ── Install, update and uninstall

def test_install_and_update_add_its_package_only_while_it_is_on(harness):
    from family_brief import relay_packages
    assert relay_packages.main(["wanted"]) == 1  # what install.sh asks: off by default
    harness.jobs.install_relay([sys.executable, "-m", "family_brief", "agent-relay"], harness.home)
    assert relay_packages.main(["wanted"]) == 0


def test_uninstall_does_what_off_does(harness, gw, monkeypatch, capsys):
    harness.config["llm"]["gateway_url"] = gw.url
    set_up(harness, monkeypatch)
    harness.store_gateway_key()
    install_record.add("keychain", api.ACCOUNT)  # as a key made on request is recorded
    connection = gw.call(mac.open_connection(gw.url, GATEWAY_KEY))  # the relay's, once on
    host = connection.host
    connection.close()
    harness.jobs.install_relay([sys.executable, "-m", "family_brief", "agent-relay"],
                               harness.home / "ParentRecap" / "logs")

    assert uninstall(harness) == 0
    assert "Agent Relay" in capsys.readouterr().out
    assert gw.revoke.hosts == []  # listing changes nothing

    assert uninstall(harness, "--confirm", "--keep-archive") == 0

    assert gw.revoke.hosts == [host]  # before the Gateway Key went from the Keychain
    assert harness.jobs.relay is None and api.ACCOUNT not in harness.secrets
