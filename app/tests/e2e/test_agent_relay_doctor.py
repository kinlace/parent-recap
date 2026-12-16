"""doctor's lines on the Agent Relay (ADR 0062, #1266), through `parent-recap doctor`: the switch,
the Mac's connection to the gateway, its certificate's expiry and how many agents are connected,
each with what to do when it's wrong, and never anything an agent asked or was answered.

As in test_agent_relay_switch.py, the gateway is its real Agent Relay on 127.0.0.1, here with a
grants feed the test sets, the certificate authority is tests/fake_acme.py, and the harness's
launchd fake runs the real resident process (relay_process.py), which keeps what doctor reads.
The certificate's rarer failures are set up as the certificate keeper leaves them on disk."""
from __future__ import annotations

import datetime
from typing import Any

import pytest

from conftest import GATEWAY_KEY, NOW  # the harness's clock
from fake_system import WINDOWS
from family_brief import ops, relay_certificate, relay_link
from test_agent_relay_switch import Gateway, eventually, mac_on, relay  # noqa: F401 - the fixtures
from test_doctor import nothing_loaded  # noqa: F401 - the fixture

pytestmark = pytest.mark.posix  # the Agent Relay is Mac only for now (ADR 0062)

ITEMS = ("Agent Relay", "Agent Relay connection", "Agent Relay certificate", "Agent Relay agents")
# A public key as the gateway's agents service sends it; the Mac checks only its form here.
PUBLIC_KEY = "ssh-ed25519 " + "A" * 68
GRANTS = ["g-0123abcd", "g-89abcdef"]


@pytest.fixture
def gw(tmp_path, monkeypatch):
    """The switch test's gateway, which also sends each computer its Household's grants."""
    from family_brief import relay_process, relay_switch
    monkeypatch.setattr(relay_process, "TICK", 0.05)
    monkeypatch.setattr(relay_process, "LONGEST_RETRY", 0.2)
    monkeypatch.setattr(relay_switch, "WAIT", 20.0)
    monkeypatch.setattr(relay_switch, "POLL", 0.05)
    server = Gateway(tmp_path / "gateway", grants={"key": PUBLIC_KEY, "households": {}})
    yield server
    server.stop()


def doctor(harness, capsys) -> tuple[dict[str, str], str]:
    """doctor's Agent Relay lines by item, and all it printed."""
    capsys.readouterr()
    harness.cli("doctor", "--skip-llm")
    out = capsys.readouterr().out
    return {item: line for line in out.splitlines() for item in ITEMS if f" {item}: " in line}, out


def turned_on(harness, capsys) -> dict[str, Any]:
    harness.store_gateway_key()
    harness.confirm("parent@example.com", "partner@example.com")
    code, said = relay(harness, capsys, "on", "--agreed")
    assert code == 0 and said["result"] == "on", said
    return said


# ── Off

def test_off_by_default_doctor_says_so_and_where_to_turn_it_on(harness, nothing_loaded, capsys):
    lines, _ = doctor(harness, capsys)

    assert list(lines) == ["Agent Relay"]  # no connection, certificate or agents while off
    assert lines["Agent Relay"].startswith(ops.OK)
    assert "off" in lines["Agent Relay"] and "manage" in lines["Agent Relay"]


def test_only_a_mac_has_the_relay_line(harness, nothing_loaded, capsys):
    harness.system = WINDOWS

    lines, _ = doctor(harness, capsys)

    assert lines == {}


def test_off_that_couldnt_reach_the_gateway_says_to_run_off_again(harness, nothing_loaded, mac_on, capsys):
    turned_on(harness, capsys)
    mac_on.gw.revoke.down = True
    assert relay(harness, capsys, "off")[1]["result"] == "release-failed"

    lines, _ = doctor(harness, capsys)

    assert list(lines) == ["Agent Relay"]
    line = lines["Agent Relay"]
    assert line.startswith(ops.WARN.strip()) and "setup relay off" in line
    assert "agents" in line  # what still stands at the gateway

    mac_on.gw.revoke.down = False
    relay(harness, capsys, "off")
    assert doctor(harness, capsys)[0]["Agent Relay"].startswith(ops.OK)


# ── On

def test_on_doctor_shows_the_address_the_connection_the_certificate_and_the_agents(
        harness, nothing_loaded, mac_on, capsys):
    said = turned_on(harness, capsys)
    [host] = mac_on.gw.connected()
    mac_on.gw.feed["households"][host] = {"serial": 2, "grants": GRANTS}  # two agents signed in
    assert eventually(lambda: relay_link.read().agents == 2)

    lines, out = doctor(harness, capsys)

    assert list(lines) == list(ITEMS)
    assert all(line.startswith(ops.OK) for line in lines.values()), lines
    assert said["address"] in lines["Agent Relay"]
    assert "connected to the gateway since" in lines["Agent Relay connection"]
    expires = datetime.datetime.fromisoformat(said["certificate_expires"]).astimezone()
    assert f"valid until {expires:%Y-%m-%d}" in lines["Agent Relay certificate"]
    assert "renews it by itself" in lines["Agent Relay certificate"]
    agents = lines["Agent Relay agents"]
    assert "2 agents connected" in agents and "disconnect" in agents and "connection email" in agents
    # Counts and times only: no grant, key, Recipient or anything an agent asked.
    relay_text = "\n".join(lines.values())
    assert not any(g in out for g in GRANTS) and GATEWAY_KEY not in out
    assert "@" not in relay_text


def test_no_agent_yet_doctor_says_where_to_add_the_address(harness, nothing_loaded, mac_on, capsys):
    said = turned_on(harness, capsys)
    assert eventually(lambda: relay_link.read().agents == 0)

    lines, _ = doctor(harness, capsys)

    agents = lines["Agent Relay agents"]
    assert agents.startswith(ops.OK) and "no agent connected yet" in agents
    assert said["address"] in agents and "custom connector" in agents


def test_a_gateway_that_cant_be_reached_is_a_warning_with_what_to_check(
        harness, nothing_loaded, mac_on, capsys):
    turned_on(harness, capsys)
    mac_on.gw.call(mac_on.gw.relay.stop())  # the gateway is gone, as for the Mac without Wi-Fi
    assert eventually(lambda: relay_link.read().reason == "unreachable")

    lines, _ = doctor(harness, capsys)

    line = lines["Agent Relay connection"]
    assert line.startswith(ops.WARN.strip()) and "not connected to the gateway since" in line
    assert "can't reach the gateway" in line and "online" in line and "by itself" in line
    assert "agent-relay-stderr.log" in line
    assert "last said" in lines["Agent Relay agents"]  # not known now, only as last connected


def test_a_key_the_gateway_refuses_fails_and_points_at_the_gateway_key_line(
        harness, nothing_loaded, mac_on, capsys):
    turned_on(harness, capsys)
    mac_on.gw.keys.revoke(GATEWAY_KEY)  # `admin key off`
    mac_on.gw.drop_all()
    assert eventually(lambda: relay_link.read().reason == "refused")

    lines, _ = doctor(harness, capsys)

    line = lines["Agent Relay connection"]
    assert line.startswith(ops.FAIL) and "refuses this Household's Gateway Key" in line
    assert "Gateway Key line" in line


def test_a_process_that_isnt_running_fails_and_says_how_to_start_it(harness, nothing_loaded, mac_on, capsys):
    turned_on(harness, capsys)
    harness.jobs.relay_running = False  # it ended, and launchd starts it again only at login

    lines, _ = doctor(harness, capsys)

    line = lines["Agent Relay connection"]
    assert line.startswith(ops.FAIL) and "isn't running" in line
    assert "setup relay off" in line and "setup relay on --agreed" in line


def test_a_certificate_lets_encrypt_couldnt_check_fails_with_what_to_check(
        harness, nothing_loaded, mac_on, capsys):
    mac_on.gw.acme.fail_validation = True
    harness.store_gateway_key()
    assert relay(harness, capsys, "on", "--agreed")[1]["result"] == "certificate-waiting"

    lines, _ = doctor(harness, capsys)

    line = lines["Agent Relay certificate"]
    assert line.startswith(ops.FAIL) and "no certificate yet" in line
    assert "agents can't connect" in line and "through the gateway" in line and "tries again" in line


# ── The certificate as the keeper left it

HOST = "k3f9x2abcd12.relay.parentrecap.com"


def kept(harness, status: relay_certificate.Status, **link: Any) -> None:
    """The relay on, its process running and connected, and the certificate's state as the
    keeper wrote it."""
    harness.jobs.install_relay(["python", "-m", "family_brief", "agent-relay"], harness.home)
    folder = relay_certificate.folder()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / relay_certificate.STATUS).write_text(status.to_json())
    relay_link.write(relay_link.Link(host=HOST, connected=True, since=NOW, last_connected=NOW,
                                     agents=0, **link))


@pytest.mark.parametrize("status, mark, words", [
    (relay_certificate.Status(HOST, expires=NOW + datetime.timedelta(days=50), error="no answer",
                              kind="unreachable", next_try=NOW + datetime.timedelta(hours=2)),
     ops.WARN.strip(), ["valid until", "renewing it failed", "couldn't reach Let's Encrypt", "tries again by itself"]),
    (relay_certificate.Status(HOST, expires=NOW - datetime.timedelta(days=1), error="no answer",
                              kind="unreachable"),
     ops.FAIL, ["expired", "agents can't connect", "online"]),
    (relay_certificate.Status(HOST, error="the cryptography package isn't installed", kind="unavailable"),
     ops.FAIL, ["no certificate yet", "setup relay on --agreed"]),
    (relay_certificate.Status(HOST, error="too many", kind="rate_limited",
                              next_try=NOW + datetime.timedelta(hours=5)),
     ops.FAIL, ["no certificate yet", "Let's Encrypt asked this Mac to wait", "tries again by itself"]),
    (relay_certificate.Status(HOST, error="unauthorized", kind="refused"),
     ops.FAIL, ["no certificate yet", "agent-relay-stderr.log", "Parent Recap team"]),
    (relay_certificate.Status(HOST), ops.WARN.strip(), ["not yet", "by itself"]),
])
def test_the_certificate_line_says_what_is_wrong_and_what_to_do(harness, nothing_loaded, capsys,
                                                                 status, mark, words):
    kept(harness, status)

    lines, _ = doctor(harness, capsys)

    line = lines["Agent Relay certificate"]
    assert line.startswith(mark), line
    for word in words:
        assert word in line, (word, line)


def test_no_line_holds_a_certificate_error_s_own_words_beyond_its_kind(harness, nothing_loaded, capsys):
    # The keeper's error can quote the certificate authority; doctor says what kind it was.
    kept(harness, relay_certificate.Status(HOST, error="detail: parent@example.com said no", kind="refused"))

    lines, _ = doctor(harness, capsys)

    assert "@" not in "\n".join(lines.values())


def test_nothing_kept_yet_says_it_is_connecting(harness, nothing_loaded, capsys):
    harness.jobs.install_relay(["python", "-m", "family_brief", "agent-relay"], harness.home)

    lines, _ = doctor(harness, capsys)

    assert lines["Agent Relay"].startswith(ops.OK) and "no address yet" in lines["Agent Relay"]
    assert lines["Agent Relay connection"].startswith(ops.WARN.strip())
    assert "connecting" in lines["Agent Relay connection"]
    assert "doctor again" in lines["Agent Relay connection"]
