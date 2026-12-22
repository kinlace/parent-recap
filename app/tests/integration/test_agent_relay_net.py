"""ops/gateway/agent-relay-net, which brings agents' connections to the Agent Relay on an IP address
of its own (ADR 0065): run with `ip` and `iptables` faked, for the rules it adds and removes and
the settings it refuses. The unit and gateway-setup.sh are read as written."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

GATEWAY = Path(__file__).resolve().parents[3] / "ops" / "gateway"
SCRIPT = GATEWAY / "agent-relay-net"
SETTINGS = {"AGENT_RELAY_PRIVATE_IP": "10.20.0.40", "AGENT_RELAY_SNI_LISTEN": "0.0.0.0:8085"}

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="a script of the Linux gateway")

IP = """#!/bin/sh
echo "ip $*" >>"$RAN"
case "$*" in
  "-4 route show default") echo "default via 10.20.0.1 dev enp0s6 proto dhcp src 10.20.0.32 metric 100" ;;
  "-4 -o addr show")
    echo "2: enp0s6    inet 10.20.0.32/24 metric 100 brd 10.20.0.255 scope global dynamic enp0s6"
    echo "2: enp0s6    inet 10.20.0.40/32 scope global enp0s6" ;;
esac
"""
# The nat table still has the script's chain, from a run before, jumped to once; filter has none.
IPTABLES = """#!/bin/sh
echo "iptables $*" >>"$RAN"
case "$*" in
  "-w -t nat -S AGENT-RELAY") exit 0 ;;
  "-w -t filter -S AGENT-RELAY") exit 1 ;;
  *"-D PREROUTING"*) [ "$(grep -c -e '-D PREROUTING' "$RAN")" = 1 ] ;;
esac
"""


@pytest.fixture
def net(tmp_path):
    """Runs the script; gives its exit, its stderr and the commands that change something."""
    for name, text in {"ip": IP, "iptables": IPTABLES}.items():
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o755)

    def run(*args: str, **settings: str) -> tuple[int, str, list[str]]:
        ran = tmp_path / "ran"
        ran.write_text("")
        done = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=30,
                              env={"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
                                   "RAN": str(ran), **settings})
        return done.returncode, done.stderr, [line for line in ran.read_text().splitlines()
                                              if not line.startswith("ip -4") and " -S " not in line]
    return run


OLD_RULES_GONE = ["iptables -w -t nat -D PREROUTING -j AGENT-RELAY"] * 2 + [
    "iptables -w -t nat -F AGENT-RELAY", "iptables -w -t nat -X AGENT-RELAY"]


def test_up_sends_443_of_the_relays_address_to_the_relay_and_replaces_its_own_old_rules(net):
    code, _, ran = net("up", **SETTINGS)
    assert code == 0
    assert ran == [
        *OLD_RULES_GONE,
        "ip addr replace 10.20.0.40/32 dev enp0s6",
        "iptables -w -N AGENT-RELAY",
        "iptables -w -A AGENT-RELAY -p tcp --syn --dport 8085 -m connlimit --connlimit-above 200 "
        "-j REJECT --reject-with tcp-reset",
        "iptables -w -A AGENT-RELAY -p tcp --dport 8085 -m conntrack --ctstate DNAT "
        "--ctorigdst 10.20.0.40 -j ACCEPT",
        "iptables -w -I INPUT 1 -j AGENT-RELAY",
        "iptables -w -t nat -N AGENT-RELAY",
        "iptables -w -t nat -A AGENT-RELAY -d 10.20.0.40/32 -p tcp --dport 443 -j REDIRECT --to-ports 8085",
        "iptables -w -t nat -I PREROUTING 1 -j AGENT-RELAY",
    ]


def test_down_removes_only_its_own_rules_and_needs_no_settings(net):
    assert net("down") == (0, "", OLD_RULES_GONE)


@pytest.mark.parametrize("wrong, said", [
    ({"AGENT_RELAY_PRIVATE_IP": ""}, "AGENT_RELAY_PRIVATE_IP"),
    ({"AGENT_RELAY_PRIVATE_IP": "relay.parentrecap.com"}, "AGENT_RELAY_PRIVATE_IP"),
    # The gateway's own address: Caddy's traffic would go to the relay.
    ({"AGENT_RELAY_PRIVATE_IP": "10.20.0.32"}, "the server's own address"),
    ({"AGENT_RELAY_SNI_LISTEN": "127.0.0.1:8085"}, "0.0.0.0:PORT"),
])
def test_wrong_settings_change_nothing(net, wrong, said):
    code, err, ran = net("up", **{**SETTINGS, **wrong})
    assert code == 1 and said in err and ran == []


def test_the_rules_are_there_only_while_the_relay_runs_and_it_cant_fail_a_deploy():
    unit = (GATEWAY / "agent-relay.service").read_text()
    assert "ExecStartPre=+/usr/local/lib/brief-relay/agent-relay-net up\n" in unit
    assert "ExecStopPost=+/usr/local/lib/brief-relay/agent-relay-net down\n" in unit
    setup = (GATEWAY / "gateway-setup.sh").read_text()
    assert 'install -m 0755 "$here/agent-relay-net" /usr/local/lib/brief-relay/agent-relay-net' in setup
    assert "systemctl restart agent-relay || echo" in setup
