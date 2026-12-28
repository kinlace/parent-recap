"""The sign-up service's household host on Linux (ADR 0031): the commands it gives sudo, and its
calls to Bifrost's admin API, each faked where the adapter meets it; and what ops/gateway's
signup.sudoers lets the service run as a Household, read as sudo reads it (#645)."""
from __future__ import annotations

import json as jsonlib
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import requests

from family_brief.setup_server.first_brief import BRIEF_LOOKBACK_HOURS
from family_brief import agent_service
from family_brief.signup import host_linux, signin
from family_brief.signup.host import PROGRAM, USER, HostError, user_name
from family_brief.signup.host_linux import LinuxHost
from fake_household_host import AGENTS, SUDOERS, allowed, household_rules, root_rules

NAME = "ph-0123abcd"


class Sudo:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[dict[str, Any]] = []
        self.answer = subprocess.CompletedProcess([], 0, f"/home/{NAME}\n", "")
        monkeypatch.setattr(subprocess, "run", self.run)

    def run(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        self.calls.append({"cmd": cmd, **kwargs})
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class Admin:
    """Bifrost's admin API: its virtual keys, by id."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.keys: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str, Any]] = []
        self.status = 200
        monkeypatch.setattr(requests, "request", self.request)

    def request(self, method: str, url: str, *, auth: Any, timeout: float, json: Any = None):
        assert auth == ("admin", "admin-password")
        self.calls.append((method, url, json))
        r = requests.Response()
        r.status_code = self.status
        body: Any = {}
        if self.status == 200 and method == "POST":
            key_id = str(len(self.keys) + 1)
            self.keys[key_id] = {"id": key_id, "name": json["name"], "value": f"sk-bf-{key_id}"}
            body = {"virtual_key": self.keys[key_id]}
        elif self.status == 200 and method == "GET":
            body = {"virtual_keys": list(self.keys.values())}
        elif self.status == 200 and method == "DELETE":
            self.keys.pop(url.rsplit("/", 1)[1])
        r._content = jsonlib.dumps(body).encode()
        return r


@pytest.fixture
def sudo(monkeypatch) -> Sudo:
    return Sudo(monkeypatch)


@pytest.fixture
def admin(monkeypatch) -> Admin:
    return Admin(monkeypatch)


HOST = LinuxHost("admin", "admin-password")


def test_a_user_is_made_and_removed_by_the_helper_through_sudo(sudo):
    assert HOST.create_user(NAME) == Path(f"/home/{NAME}")
    HOST.remove_user(NAME)

    assert [c["cmd"] for c in sudo.calls] == [["sudo", "-n", host_linux.HELPER, "add", NAME],
                                              ["sudo", "-n", host_linux.HELPER, "remove", NAME]]
    assert all(c["cwd"] == "/" for c in sudo.calls)


@pytest.mark.posix  # no pwd on Windows
def test_a_household_s_home_is_its_user_s_and_none_when_there_is_no_user(sudo, monkeypatch):
    import pwd
    users = {NAME: f"/home/{NAME}"}

    def getpwnam(name: str):
        if name not in users:
            raise KeyError(name)
        return type("Entry", (), {"pw_dir": users[name]})()
    monkeypatch.setattr(pwd, "getpwnam", getpwnam)

    assert HOST.home(NAME) == Path(f"/home/{NAME}")
    assert HOST.home("ph-ffffffff") is None
    with pytest.raises(ValueError):
        HOST.home("root")
    assert sudo.calls == []  # anyone may look a user up


def test_a_command_runs_as_the_household_with_its_input_on_stdin(sudo):
    sudo.answer = subprocess.CompletedProcess([], 3, "out\n", "err\n")

    code, out = HOST.run_as(NAME, ["/home/x/parent-recap", "signup", "household"],
                            '{"gateway_key": "sk-bf-secret"}', 60)

    assert (code, out) == (3, "out\nerr\n")
    [call] = sudo.calls
    assert call["cmd"] == ["sudo", "-n", "-u", NAME, "-H", "--", "/home/x/parent-recap",
                           "signup", "household"]
    assert call["input"] == '{"gateway_key": "sk-bf-secret"}' and call["timeout"] == 60


@pytest.mark.parametrize("name", ["root", "ph-../../x", "ph-0123ABCD", "ph-0123abcd9"])
def test_only_a_household_s_user_is_ever_given_to_sudo(sudo, name):
    for step in (HOST.create_user, HOST.remove_user, HOST.tell_maintainers,
                 lambda n: HOST.run_as(n, ["true"], "", 5)):
        with pytest.raises(ValueError):
            step(name)
    assert sudo.calls == []
    assert host_linux.USER.fullmatch(user_name())


def test_a_helper_that_fails_or_hangs_says_so(sudo):
    sudo.answer = subprocess.CompletedProcess([], 9, "", "useradd: user exists\n")
    with pytest.raises(HostError, match="useradd: user exists"):
        HOST.create_user(NAME)
    sudo.answer = subprocess.TimeoutExpired(["sudo"], 120)
    with pytest.raises(HostError, match="didn't end within 120 seconds"):
        HOST.remove_user(NAME)


def test_the_maintainers_are_mailed_through_admin_signed_up_as_root(sudo):
    sudo.answer = subprocess.CompletedProcess([], 0, "mailed to 2 maintainer addresses\n", "")

    HOST.tell_maintainers(NAME)

    [call] = sudo.calls
    assert call["cmd"] == ["sudo", "-n", "/usr/local/sbin/admin", "signed-up", NAME]
    assert call["cwd"] == "/" and call["input"] == ""


def test_a_mail_admin_couldn_t_send_says_why(sudo):
    sudo.answer = subprocess.CompletedProcess([], 1, "", "the mail wasn't sent: refused\n")
    with pytest.raises(HostError, match="admin signed-up failed \\(1\\): the mail wasn't sent"):
        HOST.tell_maintainers(NAME)


def test_a_gateway_key_is_minted_with_a_household_s_budget_and_revoked_by_its_name(admin):
    other = HOST.mint_key("ph-ffffffff")

    key = HOST.mint_key(NAME)

    assert (key, other) == ("sk-bf-2", "sk-bf-1")
    method, url, body = admin.calls[-1]
    assert (method, url) == ("POST", host_linux.ADMIN)
    assert body["name"] == NAME and body["is_active"] is True
    assert body["budgets"] == [{"max_limit": 0.10, "reset_duration": "1d"}]
    assert body["provider_configs"][0]["allowed_models"] == ["parent-recap"]

    assert HOST.revoke_key(NAME) is True
    assert HOST.revoke_key(NAME) is False  # one that isn't there is fine

    assert [k["name"] for k in admin.keys.values()] == ["ph-ffffffff"]


def test_an_admin_api_that_refuses_says_only_its_status(admin):
    admin.status = 401
    with pytest.raises(HostError, match=r"^the gateway's admin API answered POST with HTTP 401$"):
        HOST.mint_key(NAME)


def test_the_admin_login_comes_from_the_environment(monkeypatch):
    monkeypatch.delenv("BIFROST_ADMIN_USERNAME", raising=False)
    monkeypatch.setenv("BIFROST_ADMIN_PASSWORD", "x")
    with pytest.raises(HostError, match="BIFROST_ADMIN_USERNAME not set"):
        LinuxHost.from_env()


def test_signup_remove_reads_the_admin_login_from_its_stdin(monkeypatch):
    # `sudo admin remove` feeds it there, not in the environment that sudo logs (#1091).
    import io
    monkeypatch.delenv("BIFROST_ADMIN_USERNAME", raising=False)
    monkeypatch.delenv("BIFROST_ADMIN_PASSWORD", raising=False)
    host = LinuxHost.from_stdin(io.StringIO(
        "BIFROST_ADMIN_USERNAME=admin\nBIFROST_ADMIN_PASSWORD=pa=ss\n"))
    assert host._auth == ("admin", "pa=ss")


def test_a_login_missing_from_stdin_says_so_and_from_a_terminal_none_is_read(monkeypatch):
    import io

    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.delenv("BIFROST_ADMIN_USERNAME", raising=False)
    monkeypatch.delenv("BIFROST_ADMIN_PASSWORD", raising=False)
    with pytest.raises(HostError, match="BIFROST_ADMIN_PASSWORD not given on stdin"):
        LinuxHost.from_stdin(io.StringIO("BIFROST_ADMIN_USERNAME=admin\n"))
    with pytest.raises(HostError, match="not given on stdin"):
        LinuxHost.from_stdin(Terminal("BIFROST_ADMIN_USERNAME=a\nBIFROST_ADMIN_PASSWORD=b\n"))


# What the service runs as a Household, where it is on the server (#645, ADR 0035).
RUNS = [[PROGRAM, "signup", "household"],
        [PROGRAM, "run", "--first-brief", "--lookback-hours", str(BRIEF_LOOKBACK_HOURS)],
        [PROGRAM, "signup", "health"],
        [PROGRAM, "schedule", "uninstall"],
        signin.COMMAND]


def test_the_sudoers_rules_let_the_service_run_its_own_commands_as_a_household():
    rules = household_rules(SUDOERS.read_text())

    assert all(allowed(argv, rules) for argv in RUNS)


@pytest.mark.parametrize("argv", [
    ["/usr/bin/cat", f"/home/{NAME}/.config/wilmai/config.json"],
    ["/usr/bin/bash", "-c", "cat ~/.family/secrets/gateway-key"],
    ["/usr/bin/bash", "/usr/local/lib/parent-recap-signup/release/install.sh"],
    [PROGRAM, "run"],
    [PROGRAM, "run", "--first-brief", "--lookback-hours", "720000"],
    [PROGRAM, "signup", "household", "--extra"],
    # What it is asked, a password among it, goes on stdin only (ADR 0067).
    [PROGRAM, "signup", "signin", "--config", "/tmp/x.yaml"],
    [PROGRAM, "signup", "signin", "a-password"],
    [PROGRAM, "doctor"],
    ["/usr/local/lib/parent-recap/current/app/.venv/bin/python", "-c", "print(1)"],
    [f"/home/{NAME}/ParentRecap/app/.venv/bin/parent-recap", "signup", "health"],
])
def test_the_sudoers_rules_let_the_service_run_nothing_else_as_a_household(argv):
    assert not allowed(argv, household_rules(SUDOERS.read_text()))


def test_the_sudoers_rules_let_the_agents_service_run_only_the_agent_connector_as_a_household():
    # The hosted Agent Connector's service (#1152, ADR 0058): exactly `agent-connector`, the
    # command agent_service.py runs, with no other argument.
    rules = household_rules(SUDOERS.read_text(), AGENTS)

    assert rules == [[PROGRAM, "agent-connector"]]
    assert allowed(agent_service.AGENT_CONNECTOR, rules)
    for argv in (*RUNS, [PROGRAM, "agent-connector", "--config", "/tmp/x.yaml"],
                 [PROGRAM, "agent-connector", "serve"], [PROGRAM, "doctor"], ["/usr/bin/bash"]):
        assert not allowed(argv, rules), argv
    # That one line is all its user has: nothing as root, nor as anyone else.
    assert len([line for line in SUDOERS.read_text().splitlines() if line.startswith(AGENTS)]) == 1
    # The sign-up's user may not run it.
    assert not allowed(agent_service.AGENT_CONNECTOR, household_rules(SUDOERS.read_text()))


def test_the_agents_service_names_the_program_and_a_household_as_the_sign_up_does():
    assert agent_service.PROGRAM == PROGRAM
    assert agent_service.HOUSEHOLD.pattern == USER.pattern


@pytest.mark.posix  # a shell script, as on the server
def test_the_sudoers_rules_let_the_service_run_as_root_only_its_helper_and_admin_signed_up():
    rules = root_rules(SUDOERS.read_text())

    assert allowed([host_linux.HELPER, "add", NAME], rules)
    assert allowed([host_linux.ADMIN_COMMAND, "signed-up", NAME], rules)
    admin = host_linux.ADMIN_COMMAND
    for argv in ([admin, "households"], [admin, "deploy", "main"], [admin, "signed-up"],
                 ["/usr/bin/bash"]):
        assert not allowed(argv, rules), argv


@pytest.mark.posix  # a shell script, as on the server
def test_the_shared_program_runs_the_release_current_points_at_through_current(tmp_path):
    # As gateway-setup.sh lays it out (ADR 0035), each release's Python a stand-in that says how
    # it was run: the path it was run by is the one the evening jobs are written with.
    shared = tmp_path / "parent-recap"
    (shared / "bin").mkdir(parents=True)
    wrapper = shared / "bin" / "parent-recap"
    shutil.copy2(SUDOERS.with_name("parent-recap"), wrapper)
    for release in ("0.10.2", "0.11.0"):
        python = shared / release / "app" / ".venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.write_text(f'#!/bin/sh\necho {release} "$0" "$@"\n')
        python.chmod(0o755)
    current = shared / "current"
    ran = []
    for release in ("0.10.2", "0.11.0", "0.10.2"):  # deployed, upgraded, rolled back
        current.unlink(missing_ok=True)
        current.symlink_to(release)
        ran.append(subprocess.run([str(wrapper), "signup", "health"], capture_output=True,
                                  text=True, check=True).stdout.split())

    via = str(current / "app" / ".venv" / "bin" / "python")
    assert ran == [[release, via, "-m", "family_brief", "signup", "health"]
                   for release in ("0.10.2", "0.11.0", "0.10.2")]


def test_the_sudoers_rules_are_read_as_sudo_reads_them():
    rules = household_rules("parent-recap-signup ALL=(root) NOPASSWD: /x\n"
                            "parent-recap-signup ALL=(%parent-recap-households) NOPASSWD: /a/*/b c")

    assert rules == [["/a/*/b", "c"]]
    assert allowed(["/a/z/b", "c"], rules)
    assert not allowed(["/a/z/y/b", "c"], rules)  # a `*` stays within one folder
    assert not allowed(["/a/z/b"], rules) and not allowed(["/a/z/b", "c", "d"], rules)
    assert allowed(["/anything"], [["ALL"]]) and allowed(["/a", "any"], [["/a"]])
