"""The maintainers' `admin` command on the gateway (ops/gateway/admin, #741): every task it lists,
refused without root; the tasks that run the shared program as the sign-up service's user, with
the same arguments and safeguards as the scripts they replaced; the Gateway Keys listed, made and
turned off or on through Bifrost's admin API, which is faked here, with no key's value printed but
by `key new`; a Household found from a Recipient's address; and the nightly check (#745), with
the Households' status, systemd and Email Delivery's SMTP faked: nothing wrong is mailed too, and
each kind of problem is in the mail, which holds only what the status prints, and a line for each
Household, without its note, says how its evening run ended (#1429); and the mail of a
new Household (`signed-up`, #814), with only its label, note and evening time."""
from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import io
import json
import smtplib
import sys
import threading
import time
import urllib.error
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest
import time_machine

from family_brief import agent_grants, last_run
from family_brief.signup.status import DEMO_LINE, REBOOT_PENDING, Status, evening_line, line

GATEWAY = Path(__file__).resolve().parents[3] / "ops" / "gateway"


def _load(name: str, path: Path) -> Any:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = sys.modules[name] = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


admin = _load("gateway_admin", GATEWAY / "admin")
relay = _load("brief_relay", GATEWAY / "brief_relay.py")

AI = {"id": "id-1", "name": "ai-pilot-a", "value": "sk-bf-secret-one", "is_active": True,
      "description": "Korhonen family, gateway AI, 2026-10-01",
      "created_at": "2026-10-01T08:00:00Z",
      "provider_configs": [{"provider": "anthropic"}],
      "budgets": [{"max_limit": 0.10, "current_usage": 0.02}]}
SEND = {"id": "id-2", "name": "send-pilot-b", "value": "sk-bf-secret-two", "is_active": False,
        "created_at": "2026-10-20T10:00:00.123456789+03:00"}
# Bifrost's request log, as its admin API lists it: a request's key, time, status and cost (no
# content, as disable_content_logging is on). Today is 2026-11-04 (UTC).
LOGS = [
    {"id": "r1", "virtual_key_id": "id-1", "timestamp": "2026-11-04T07:00:00Z",
     "status": "success", "cost": 0.02},
    # 18:00 UTC on 3 November, written in another zone.
    {"id": "r2", "virtual_key_id": "id-1", "timestamp": "2026-11-04T01:00:00.5+07:00",
     "status": "success", "cost": 0.01},
    {"id": "r3", "virtual_key_id": "id-1", "timestamp": "2026-10-10T21:00:00Z",
     "status": "success", "cost": 0.30},
    # Over 30 days ago, and last month.
    {"id": "r4", "virtual_key_id": "id-1", "timestamp": "2026-09-20T21:00:00Z",
     "status": "success", "cost": 1.00},
    # Bifrost refusing a send-only key's model call: no use, no cost.
    {"id": "r5", "virtual_key_id": "id-2", "timestamp": "2026-11-03T21:00:00Z",
     "status": "error", "cost": None},
    # A key since deleted from Bifrost.
    {"id": "r6", "virtual_key_id": "id-9", "timestamp": "2026-11-02T21:00:00Z",
     "status": "success", "cost": 0.05},
]


class FakeBifrost:
    """Bifrost's admin API for virtual keys: the list, POST to make one, PUT to change one. And its
    request log, newest first, from `start_time`, at most `log_page` requests a page."""

    def __init__(self, keys: list[dict], down: bool = False, logs: Any = (),
                 log_page: int = 1000) -> None:
        self.keys = [dict(k) for k in keys]
        self.logs = [dict(e) for e in logs]
        self.log_page = log_page
        # Whether a page of the request log says how many requests there are in all.
        self.log_total = True
        self.down = down
        self.made: list[dict] = []
        self.changed: list[tuple[str, dict]] = []
        self.log_queries: list[dict] = []

    def __call__(self, path: str, body: dict | None = None, method: str | None = None) -> dict:
        if self.down:
            raise urllib.error.URLError("connection refused")
        if path.startswith("/api/logs?"):
            query = dict(p.split("=", 1) for p in path.split("?", 1)[1].split("&"))
            self.log_queries.append(query)
            start = datetime.fromisoformat(query["start_time"])
            logs = sorted((e for e in self.logs
                           if datetime.fromisoformat(e["timestamp"]) >= start),
                          key=lambda e: datetime.fromisoformat(e["timestamp"]),
                          reverse=query["order"] == "desc")
            limit, offset = min(int(query["limit"]), self.log_page), int(query["offset"])
            pagination = {"limit": limit, "offset": offset,
                          **({"total_count": len(logs)} if self.log_total else {})}
            return {"logs": logs[offset:offset + limit], "pagination": pagination,
                    "stats": {"total_requests": len(logs)}}
        if method == "PUT":
            key_id = path.rsplit("/", 1)[1]
            key = next(k for k in self.keys if k["id"] == key_id)
            key.update(body or {})
            self.changed.append((key_id, body or {}))
            return {"message": "updated", "virtual_key": key}
        if body is not None:
            n = len(self.made)
            key = {**body, "id": f"id-made-{n}", "value": f"sk-bf-made-{n}"}
            self.made.append(body)
            self.keys.append(key)
            return {"message": "created", "virtual_key": key}
        offset = int(path.split("offset=")[1])
        page = self.keys[offset:offset + 100]
        return {"virtual_keys": page, "total_count": len(self.keys)}


class FakeSMTP:
    """Email Delivery's SMTP as smtplib.SMTP_SSL is called: each message it took, or `refuse`."""

    def __init__(self) -> None:
        self.sent: list[tuple[EmailMessage, list[str]]] = []
        self.logins: list[tuple[str, str]] = []
        self.refuse = False
        self.refuse_to: set[str] = set()

    def __call__(self, host: str, port: int, **_kw: Any) -> "FakeSMTP":
        assert port == 465
        return self

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *_exc: Any) -> None:
        return None

    def login(self, user: str, password: str) -> None:
        if self.refuse:
            raise smtplib.SMTPAuthenticationError(535, b"no")
        self.logins.append((user, password))

    def send_message(self, msg: EmailMessage, from_addr: str, to_addrs: list[str]) -> dict:
        self.sent.append((msg, to_addrs))
        return {a: (550, b"no such user") for a in to_addrs if a in self.refuse_to}


class Server:
    """The server's files as gateway-setup.sh leaves them, under tmp_path, and what `admin` ran."""

    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path
        etc = tmp_path / "etc"
        (etc / "bifrost").mkdir(parents=True)
        (etc / "bifrost" / "bifrost.env").write_text(
            "ANTHROPIC_API_KEY=sk-ant-provider\nBIFROST_ADMIN_USERNAME=admin\n"
            "BIFROST_ADMIN_PASSWORD=pa=ss\n")
        (etc / "signup").mkdir()
        (etc / "signup" / "signup.env").write_text("GATEWAY_HOST=gateway.example\n")
        (etc / "brief-relay").mkdir()
        (etc / "brief-relay" / "brief-relay.env").write_text(
            "BRIEF_SMTP_USERNAME=smtp-user\nBRIEF_SMTP_PASSWORD=smtp-pass\n")
        (etc / "brief-relay" / "maintainers.env").write_text(
            "MAINTAINERS_ADDRESS=ops@example.com,second@example.com\n")
        (tmp_path / "relay").mkdir()
        self.store = tmp_path / "store"
        self.store.mkdir()
        self.homes = tmp_path / "home"
        self.homes.mkdir()
        self.paths = admin.Paths(
            bifrost_env=etc / "bifrost" / "bifrost.env",
            signup_env=etc / "signup" / "signup.env",
            relay=GATEWAY / "brief_relay.py",
            relay_state=tmp_path / "relay",
            program="/usr/local/lib/parent-recap/bin/parent-recap",
            python=sys.executable,
            homes=self.homes,
            store=self.store,
            smtp_env=etc / "brief-relay" / "brief-relay.env",
            maintainers_env=etc / "brief-relay" / "maintainers.env",
            reboot_required=tmp_path / "run" / "reboot-required",
            wilma_egress_env=etc / "parent-recap" / "wilma-egress.env",
            agents_state=tmp_path / "agents" / "grants.json",
            agent_relay_state=tmp_path / "agent-relay",
            agent_relay_env=etc / "agent-relay" / "agent-relay.env",
            agent_grants=GATEWAY.parents[1] / "app" / "src" / "family_brief" / "agent_grants.py",
        )
        # What a program `admin` ran on this terminal and waited for does, such as a maintainer
        # changing a Household's Recipients; and its exit.
        self.on_call: Any = None
        self.call_exit = 0
        # The Finnish egress for Wilma (ADR 0046): whether its port answers, and each try.
        self.egress_up = True
        self.egress_tried: list[tuple[str, int]] = []
        # The decrypt service (ADR 0061): whether its socket answers a ping, and each try.
        self.secrets_up = True
        self.pinged: list[Path] = []
        self.bifrost = FakeBifrost([AI, SEND], logs=LOGS)
        self.ran: list[tuple[list[str], dict]] = []
        # What `admin` gave a program it ran on its stdin, when it gave any.
        self.fed: list[bytes] = []
        self.root_user = True
        # What the nightly check reads: `signup status`'s exit and output, and systemd's units.
        self.status = (0, "")
        self.enabled = {"caddy", "bifrost", "brief-relay", "parent-recap-signup"}
        self.down: set[str] = set()
        self.checked: list[list[str]] = []
        self.smtp = FakeSMTP()
        # What the maintainer types at `key new`'s question, one answer each time it asks; None
        # is no terminal to ask on.
        self.answers: list[str] | None = None
        self.asked: list[str] = []

    def ask(self, prompt: str) -> str:
        self.asked.append(prompt)
        return self.answers.pop(0)

    def run(self, argv: list[str], env: dict) -> tuple[int, str]:
        self.checked.append(argv)
        if argv[:2] == ["systemctl", "is-enabled"]:
            return (0 if argv[-1] in self.enabled else 1), ""
        if argv[:2] == ["systemctl", "is-active"]:
            return (3 if argv[-1] in self.down else 0), ""
        assert "BIFROST_ADMIN_PASSWORD" not in env
        return self.status

    def household(self, label: str, recipients: list[Any], note: str = "",
                  weekend: list[Any] | None = None) -> None:
        family = self.homes / label / ".family"
        family.mkdir(parents=True)
        email = {"to": recipients, **({"weekend_to": weekend} if weekend else {})}
        config = {"hosted": True, "kids": [{"name": "Mia Virtanen"}], "email": email,
                  "secret_note": "do-not-print"}
        (family / "config.yaml").write_text(json.dumps(config))  # JSON is YAML
        listed = json.loads((self.store / "households.json").read_text()) \
            if (self.store / "households.json").exists() else []
        listed.append({"user": label, "evening": "21:00", "created": "2026-11-01",
                       **({"note": note} if note else {})})
        (self.store / "households.json").write_text(json.dumps(listed))

    def admin(self, *args: str) -> int:
        def exec_as(argv: list[str], env: dict, stdin: bytes | None = None) -> int:
            self.ran.append((argv, env))
            if stdin is not None:
                self.fed.append(stdin)
            return 0

        def egress_answers(host: str, port: int) -> bool:
            self.egress_tried.append((host, port))
            return self.egress_up

        def ping(socket_path: Path) -> bool:
            self.pinged.append(socket_path)
            return self.secrets_up

        def call(argv: list[str], env: dict) -> int:
            self.ran.append((argv, env))
            if self.on_call:
                self.on_call()
            return self.call_exit
        try:
            return admin.main(list(args), paths=self.paths, is_root=lambda: self.root_user,
                              exec_as=exec_as, fetch=self.bifrost, today="2026-11-04",
                              run=self.run, smtp=self.smtp,
                              ask=self.ask if self.answers is not None else None,
                              answers=egress_answers, call=call, ping=ping,
                              secret=self.ask if self.answers is not None else None)
        except SystemExit as e:
            if isinstance(e.code, str):
                print(e.code, file=sys.stderr)
                return 1
            return e.code or 0


@pytest.fixture
def server(tmp_path: Path) -> Server:
    return Server(tmp_path)


# ── The command


def test_help_lists_every_task_one_line_each(server, capsys):
    assert server.admin("--help") == 0
    out = capsys.readouterr().out
    for task in ("invite", "households", "keys", "cost", "key new", "key off", "key on",
                 "key name", "find",
                 "remove", "check", "household", "signed-up", "reports", "secrets encrypt",
                 "agents [ph-XXXXXXXX|RELAY-HOST]", "agents revoke", "relay revoke"):
        assert sum(line.lstrip().startswith(task + " ") for line in out.splitlines()) == 1, task
    assert sum(line.lstrip().startswith("relay  ") for line in out.splitlines()) == 1


@pytest.mark.parametrize("args", [(), ("help",)])
def test_no_task_or_help_prints_the_same_list(server, capsys, args):
    server.admin("--help")
    listed = capsys.readouterr().out
    server.admin(*args)
    assert capsys.readouterr().out == listed


@pytest.mark.parametrize("args", [("--help",), ("keys",), ("households",), ("find", "a@b.fi")])
def test_without_root_it_refuses_and_says_why(server, capsys, args):
    server.root_user = False
    assert server.admin(*args) == 1
    err = capsys.readouterr().err
    assert "root" in err and "sudo admin" in err
    assert server.ran == [] and server.bifrost.changed == []


def test_an_unknown_task_is_refused_with_the_list(server, capsys):
    assert server.admin("revoke") == 2
    captured = capsys.readouterr()
    assert "revoke" in captured.err and "key off" in captured.err


# ── Tasks the shared program does


def test_invite_runs_signup_invite_as_the_service_with_the_gateway_s_address(server):
    assert server.admin("invite", "--recipient", "parent@example.com:fi", "--note", "Virtanen") == 0
    [(argv, env)] = server.ran
    assert argv == ["sudo", "-u", "parent-recap-signup", "-H", "--",
                    "/usr/local/lib/parent-recap/bin/parent-recap", "signup", "invite",
                    "--url", "https://gateway.example",
                    "--recipient", "parent@example.com:fi", "--note", "Virtanen"]
    assert "BIFROST_ADMIN_PASSWORD" not in env


def test_invite_without_the_gateway_s_address_is_refused(server, capsys):
    server.paths.signup_env.write_text("")
    assert server.admin("invite") == 1
    assert "GATEWAY_HOST" in capsys.readouterr().err and server.ran == []


def test_invite_public_runs_signup_invite_public_as_the_service(server):
    assert server.admin("invite", "--public") == 0
    [(argv, _)] = server.ran
    assert argv[-4:] == ["invite", "--url", "https://gateway.example", "--public"]


def test_households_runs_signup_status_as_the_service_with_the_sign_up_s_cap(server):
    assert server.admin("households") == 0
    [(argv, env)] = server.ran
    assert argv == ["sudo", "-u", "parent-recap-signup", "-H", "--",
                    "/usr/local/lib/parent-recap/bin/parent-recap", "signup", "status",
                    "--cap", "25"]
    assert "BIFROST_ADMIN_PASSWORD" not in env
    server.paths.signup_env.write_text("GATEWAY_HOST=gateway.example\nHOSTED_CAP=30\n")
    assert server.admin("households") == 0
    assert server.ran[-1][0][-2:] == ["--cap", "30"]


def test_remove_runs_signup_remove_with_the_admin_login_on_its_stdin_only(server, monkeypatch):
    # sudo logs the variables it preserves with the command line (`ENV=… ; COMMAND=…`), and the
    # read-only `mini` login reads that journal (#1091): the login is in no argv and no env.
    monkeypatch.setenv("BIFROST_ADMIN_PASSWORD", "pa=ss")
    assert server.admin("remove", "ph-0123abcd") == 0
    [(argv, env)] = server.ran
    assert argv == ["sudo", "-u", "parent-recap-signup", "-H", "--",
                    "/usr/local/lib/parent-recap/bin/parent-recap", "signup", "remove",
                    "ph-0123abcd"]
    assert not any("pa=ss" in a or "BIFROST_ADMIN" in a for a in argv)
    assert not any("pa=ss" in v or k.startswith("BIFROST_ADMIN") for k, v in env.items())
    assert server.fed == [b"BIFROST_ADMIN_USERNAME=admin\nBIFROST_ADMIN_PASSWORD=pa=ss\n"]
    assert "ANTHROPIC_API_KEY" not in env and b"sk-ant-provider" not in server.fed[0]


@pytest.mark.skipif(sys.platform == "win32", reason="admin runs on the Linux gateway only: its "
                    "exec replaces the process with sh, which Windows has neither of")
def test_exec_feeds_the_given_bytes_to_the_program_s_stdin(tmp_path):
    # The real exec replaces the process, so it runs in a child of its own.
    import subprocess
    out = tmp_path / "out"
    script = tmp_path / "run.py"
    script.write_text(
        "import importlib.machinery, importlib.util, sys\n"
        "loader = importlib.machinery.SourceFileLoader('gateway_admin', sys.argv[1])\n"
        "spec = importlib.util.spec_from_loader('gateway_admin', loader)\n"
        "admin = sys.modules['gateway_admin'] = importlib.util.module_from_spec(spec)\n"
        "loader.exec_module(admin)\n"
        "admin._exec(['sh', '-c', 'cat > \"$0\"', sys.argv[2]], {'PATH': '/bin:/usr/bin'},\n"
        "            stdin=b'x=1\\n')\n")
    code = subprocess.run([sys.executable, str(script), str(GATEWAY / "admin"), str(out)],
                          stdin=subprocess.DEVNULL, timeout=30).returncode
    assert code == 0 and out.read_text() == "x=1\n"


@pytest.mark.parametrize("args", [(), ("ph-0123abcd", "ph-89abcdef")])
def test_remove_takes_exactly_one_label(server, capsys, args):
    assert server.admin("remove", *args) == 2
    assert "usage" in capsys.readouterr().err and server.ran == []


@pytest.mark.parametrize("change, command", [((), "show"), (("recipients",), "recipients"),
                                             (("myclub",), "myclub")])
def test_household_runs_its_signup_command_as_the_household_s_own_user(server, change, command):
    server.household("ph-0123abcd", ["parent@example.com"])

    assert server.admin("household", "ph-0123abcd", *change) == 0

    [(argv, env)] = server.ran
    # What the maintainer types, addresses and links, goes to its stdin: none is an argument,
    # since sudo logs each command line.
    assert argv == ["sudo", "-u", "ph-0123abcd", "-H", "--",
                    "/usr/local/lib/parent-recap/bin/parent-recap", "signup", command]
    assert "BIFROST_ADMIN_PASSWORD" not in env


@pytest.mark.parametrize("label", ["ph-89abcdef", "ph-0123ABCD", "parent-recap-signup", "root"])
def test_household_refuses_a_label_that_is_no_household_s(server, capsys, label):
    server.household("ph-0123abcd", ["parent@example.com"])

    assert server.admin("household", label) == 1

    assert "no Hosted Household" in capsys.readouterr().err and server.ran == []


def test_household_without_any_household_refuses_every_label(server, capsys):
    assert server.admin("household", "ph-0123abcd") == 1
    assert server.ran == []


@pytest.mark.parametrize("args", [(), ("ph-0123abcd", "evening"),
                                  ("ph-0123abcd", "recipients", "parent@example.com")])
def test_household_takes_a_label_and_one_change_and_no_address(server, capsys, args):
    server.household("ph-0123abcd", ["parent@example.com"])
    assert server.admin("household", *args) == 2
    assert "usage" in capsys.readouterr().err and server.ran == []


def test_secrets_encrypt_runs_the_migration_as_each_household_s_own_user(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    server.household("ph-89abcdef", ["other@example.com"])

    assert server.admin("secrets", "encrypt") == 0

    program = "/usr/local/lib/parent-recap/bin/parent-recap"
    assert [argv for argv, _ in server.ran] == [
        ["sudo", "-u", user, "-H", "--", program, "signup", "encrypt-secrets"]
        for user in ("ph-0123abcd", "ph-89abcdef")]
    assert all("BIFROST_ADMIN_PASSWORD" not in env for _, env in server.ran)
    assert "2 Households" in capsys.readouterr().out


def test_secrets_encrypt_goes_on_past_a_household_it_fails_for_and_names_it(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    server.household("ph-89abcdef", ["other@example.com"])
    server.call_exit = 1

    assert server.admin("secrets", "encrypt") == 1

    assert len(server.ran) == 2
    assert "ph-0123abcd, ph-89abcdef" in capsys.readouterr().err


@pytest.mark.parametrize("args", [(), ("decrypt",), ("encrypt", "ph-0123abcd")])
def test_secrets_takes_only_encrypt(server, capsys, args):
    assert server.admin("secrets", *args) == 2
    assert "usage" in capsys.readouterr().err and server.ran == []


def test_a_task_needing_the_admin_login_without_bifrost_env_says_to_run_setup(server, capsys):
    server.paths.bifrost_env.unlink()
    assert server.admin("remove", "ph-0123abcd") == 1
    assert "gateway-setup.sh" in capsys.readouterr().err and server.ran == []


# ── Gateway Keys


def test_keys_lists_every_key_and_never_its_value(server, capsys):
    # The relay's last send date for each key: the send-only key last sent on 2 November, the AI
    # key before its last model call.
    (server.paths.relay_state / "last-sent.json").write_text(
        json.dumps({"id-1": "2026-11-01", "id-2": "2026-11-02"}))
    assert server.admin("keys") == 0
    out = capsys.readouterr().out
    assert out.splitlines() == [
        "ai-pilot-a  id=id-1  Korhonen family, gateway AI, 2026-10-01  writes+sends  on  "
        "made 2026-10-01  last used 2026-11-04  today $0.02 of $0.10  30 days $0.33",
        "send-pilot-b  id=id-2  sends only  off  made 2026-10-20  last used 2026-11-02  "
        "today $0.00  30 days $0.00"]
    assert "sk-bf-" not in out


BOUND = {"keys": {"id-2": {"name": "send-pilot-b", "made": "2026-10-20", "recipients": [
    {"address": "Grandma@Example.com", "language": "fi", "token": "t-one",
     "confirmed": "2026-10-21T08:00:00Z"},
    {"address": "partner@example.fi", "language": "zh", "token": "t-two", "confirmed": None}]}}}
HOLDER_EMAIL = {"id": "id-4", "name": "send-pilot-d", "value": "sk-bf-four", "is_active": True,
                "description": "Lahti family, Parent@Example.com, own Claude Code or Codex, "
                               "2026-11-04"}


def test_keys_prints_no_address_only_how_many_are_bound_and_confirmed(server, capsys):
    """Its output is pasted into a chat (#781): no Recipient's or holder's address."""
    (server.paths.relay_state / "bindings.json").write_text(json.dumps(BOUND))
    server.bifrost.keys.append(HOLDER_EMAIL)
    assert server.admin("keys") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].startswith("send-pilot-b  id=id-2  sends only  ")
    assert lines[2] == "  2 addresses, 1 confirmed"
    assert lines[3].startswith("send-pilot-d  id=id-4  Lahti family, <address>, own Claude Code ")
    out = "\n".join(lines)
    for secret in ("@", "Grandma", "partner", "t-one", "sk-bf-"):
        assert secret not in out


def test_keys_leaves_out_an_address_set_by_hand_and_counts_a_key_with_none(server, capsys):
    (server.paths.relay_state / "bindings.json").write_text(json.dumps({"keys": {"id-2": {
        "name": "send-pilot-b", "made": "2026-10-20", "recipients": []}}}))
    server.bifrost.keys.append({**HOLDER_EMAIL,
                                "description": "Jörg (jörg@pörssi.fi), admin@host"})
    assert server.admin("keys") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[2] == "  0 addresses, 0 confirmed"
    assert "  Jörg (<address>), <address>  " in lines[3] and "@" not in lines[3]


def test_keys_with_addresses_prints_them_as_find_does(server, capsys):
    (server.paths.relay_state / "bindings.json").write_text(json.dumps(BOUND))
    server.bifrost.keys.append(HOLDER_EMAIL)
    assert server.admin("keys", "--addresses") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[2:4] == ["  Grandma@Example.com (fi): confirmed 2026-10-21T08:00:00Z",
                          "  partner@example.fi (zh): not confirmed"]
    assert lines[4].startswith("send-pilot-d  id=id-4  Lahti family, Parent@Example.com, ")
    assert "t-one" not in "\n".join(lines)


@pytest.mark.parametrize("args", [("--address",), ("--addresses", "x")])
def test_keys_takes_only_addresses(server, capsys, args):
    assert server.admin("keys", *args) == 2
    assert "keys [--addresses]" in capsys.readouterr().err


def test_keys_says_never_for_a_key_neither_bifrost_nor_the_relay_saw_used(server, capsys):
    server.bifrost.logs = []
    assert server.admin("keys") == 0
    out = capsys.readouterr().out.splitlines()
    assert "last used never" in out[0] and "last used never" in out[1]
    assert "today $0.00 of $0.10  30 days $0.00" in out[0]


def test_keys_reads_the_request_log_page_by_page_over_its_retention(server, capsys):
    server.bifrost.log_page = 2
    assert server.admin("keys") == 0
    assert "30 days $0.33" in capsys.readouterr().out
    queries = server.bifrost.log_queries
    assert [q["offset"] for q in queries] == ["0", "2", "4"]
    # Bifrost keeps 90 days of requests (config.json's log_retention_days). Oldest first, so a
    # request logged while it reads doesn't shift a page and get counted twice.
    assert {q["start_time"] for q in queries} == {"2026-08-06T00:00:00Z"}
    assert {q["order"] for q in queries} == {"asc"}


def test_without_a_total_the_request_log_is_read_until_an_empty_page(server, capsys):
    # This month has 4 requests: Bifrost's page of 3 is shorter than the 1000 asked for.
    server.bifrost.log_page, server.bifrost.log_total = 3, False
    assert server.admin("cost") == 0
    assert "  total  $0.08" in capsys.readouterr().out
    assert [q["offset"] for q in server.bifrost.log_queries] == ["0", "3", "4"]


def test_cost_without_the_key_list_says_so(server, capsys):
    bifrost = server.bifrost

    def no_keys(path: str, body: dict | None = None, method: str | None = None) -> dict:
        if path.startswith("/api/governance"):
            raise urllib.error.HTTPError(path, 401, "Unauthorized", None, io.BytesIO(b"{}"))
        return bifrost(path, body, method)
    server.bifrost = no_keys
    assert server.admin("cost") == 1
    err = capsys.readouterr().err
    assert "Gateway Keys" in err and "401" in err


def test_keys_without_the_request_log_still_lists_the_keys_and_says_why(server, capsys):
    bifrost = server.bifrost

    def no_logs(path: str, body: dict | None = None, method: str | None = None) -> dict:
        if path.startswith("/api/logs"):
            raise urllib.error.HTTPError(path, 404, "Not Found", None, io.BytesIO(b"{}"))
        return bifrost(path, body, method)
    server.bifrost = no_logs
    assert server.admin("keys") == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines()[0].startswith("ai-pilot-a  id=id-1  ")
    assert "last used ?" in captured.out and "today ?" in captured.out
    assert "request log" in captured.err and "404" in captured.err


def test_cost_prints_this_month_s_spend_per_key_and_the_total(server, capsys):
    assert server.admin("cost") == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0] == "Spend in 2026-11 (UTC) by Gateway Key, from Bifrost's request log:"
    assert lines[1:5] == ["  ai-pilot-a  id=id-1  $0.03",
                          "  send-pilot-b  id=id-2  $0.00",
                          "  id=id-9 (no longer a key)  $0.05",
                          "  total  $0.08"]
    assert "Anthropic Console" in out and "billed" in out
    assert "sk-bf-" not in out
    assert {q["start_time"] for q in server.bifrost.log_queries} == {"2026-11-01T00:00:00Z"}


def test_cost_without_the_request_log_says_so(server, capsys):
    bifrost = server.bifrost

    def no_logs(path: str, body: dict | None = None, method: str | None = None) -> dict:
        if path.startswith("/api/logs"):
            raise urllib.error.URLError("connection refused")
        return bifrost(path, body, method)
    server.bifrost = no_logs
    assert server.admin("cost") == 1
    captured = capsys.readouterr()
    assert "request log" in captured.err and captured.out == ""


def test_cost_takes_no_arguments(server, capsys):
    assert server.admin("cost", "2026-10") == 2
    assert "usage" in capsys.readouterr().err


def test_key_new_prints_the_new_key_s_name_and_value(server, capsys):
    assert server.admin("key", "new", "pilot-c", "Korhonen family") == 0
    assert capsys.readouterr().out == "ai-pilot-c  sk-bf-made-0\n"
    assert server.bifrost.made[0]["description"] == "Korhonen family, gateway AI, 2026-11-04"
    assert server.bifrost.made[0]["provider_configs"]


def test_key_new_send_only_has_no_provider(server, capsys):
    assert server.admin("key", "new", "pilot-c", "Korhonen family", "--send-only") == 0
    assert capsys.readouterr().out == "send-pilot-c  sk-bf-made-0\n"
    assert server.bifrost.made == [{"name": "send-pilot-c", "is_active": True,
                                    "description": "Korhonen family, own Claude Code or Codex, "
                                                   "2026-11-04"}]


def test_key_new_keeps_its_safeguards(server):
    assert server.admin("key", "new", "Virtanen family", "x") != 0
    assert server.bifrost.made == []


def test_key_new_keeps_the_holder_s_email_typed_after_who_holds_it(server, capsys):
    server.answers = ["  parent@example.com  "]
    assert server.admin("key", "new", "pilot-c", "Korhonen family", "--send-only") == 0
    assert server.bifrost.made[0]["description"] == (
        "Korhonen family, parent@example.com, own Claude Code or Codex, 2026-11-04")
    assert len(server.asked) == 1 and "email" in server.asked[0]
    # Kept only in the description: the key's name and its printed line don't hold it.
    assert server.bifrost.made[0]["name"] == "send-pilot-c"
    assert capsys.readouterr().out == "send-pilot-c  sk-bf-made-0\n"


def test_key_new_skips_the_email_on_enter(server):
    server.answers = [""]
    assert server.admin("key", "new", "pilot-c", "Korhonen family") == 0
    assert server.bifrost.made[0]["description"] == "Korhonen family, gateway AI, 2026-11-04"


def test_key_new_asks_again_for_an_email_that_isn_t_plain(server, capsys):
    server.answers = ["Parent <parent@example.com>", "parent", "parent@example.com"]
    assert server.admin("key", "new", "pilot-c", "Korhonen family") == 0
    assert len(server.asked) == 3
    assert "name@domain" in capsys.readouterr().err
    assert server.bifrost.made[0]["description"] == (
        "Korhonen family, parent@example.com, gateway AI, 2026-11-04")


def test_key_new_asks_on_the_terminal_with_the_question_off_stdout(server, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda *prompt: "parent@example.com")
    assert server.admin("key", "new", "pilot-c", "Korhonen family") == 0
    captured = capsys.readouterr()
    # stdout holds the key alone, so it can go to a file; the question is on stderr.
    assert captured.out == "ai-pilot-c  sk-bf-made-0\n" and "email" in captured.err
    assert "parent@example.com" in server.bifrost.made[0]["description"]


def test_key_new_without_a_terminal_doesn_t_ask(server, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert server.admin("key", "new", "pilot-c", "Korhonen family") == 0
    assert server.bifrost.made[0]["description"] == "Korhonen family, gateway AI, 2026-11-04"


@pytest.mark.parametrize("ref", ["ai-pilot-a", "id-1"])
def test_key_off_turns_a_key_off_by_name_or_id_and_says_so(server, capsys, ref):
    assert server.admin("key", "off", ref) == 0
    assert server.bifrost.changed == [("id-1", {"is_active": False})]
    out = capsys.readouterr().out
    assert out == "ai-pilot-a (id=id-1) is now off: it can neither write nor send the Brief\n"
    assert "sk-bf-" not in out


def test_key_on_turns_a_key_back_on(server, capsys):
    assert server.admin("key", "on", "send-pilot-b") == 0
    assert server.bifrost.changed == [("id-2", {"is_active": True})]
    assert capsys.readouterr().out == "send-pilot-b (id=id-2) is now on\n"


def test_a_key_already_so_is_left_as_it_is(server, capsys):
    assert server.admin("key", "off", "send-pilot-b") == 0
    assert server.bifrost.changed == []
    assert capsys.readouterr().out == "send-pilot-b (id=id-2) was already off; nothing changed\n"


def test_an_unknown_key_is_refused_and_nothing_is_changed(server, capsys):
    assert server.admin("key", "off", "ai-nobody") == 1
    assert server.bifrost.changed == []
    assert "ai-nobody" in capsys.readouterr().err


def test_a_name_two_keys_share_is_refused_with_their_ids(server, capsys):
    server.bifrost.keys.append({**AI, "id": "id-3", "value": "sk-bf-secret-three"})
    assert server.admin("key", "off", "ai-pilot-a") == 1
    err = capsys.readouterr().err
    assert "id-1" in err and "id-3" in err and "sk-bf-" not in err
    assert server.bifrost.changed == []


def test_bifrost_down_changes_nothing_and_says_so(server, capsys):
    server.bifrost.down = True
    assert server.admin("key", "off", "ai-pilot-a") == 1
    assert "nothing changed" in capsys.readouterr().err


def test_bifrost_refusing_the_change_says_nothing_changed_and_prints_no_value(server, capsys):
    bifrost = server.bifrost

    def refuse(path: str, body: dict | None = None, method: str | None = None) -> dict:
        if method == "PUT":
            raise urllib.error.HTTPError(path, 500, "Internal", None, io.BytesIO(b"{}"))
        return bifrost(path, body, method)
    server.bifrost = refuse
    assert server.admin("key", "off", "ai-pilot-a") == 1
    err = capsys.readouterr().err
    assert "500" in err and "nothing changed" in err and "sk-bf-" not in err
    assert bifrost.changed == []


@pytest.mark.parametrize("args", [("key",), ("key", "off"), ("key", "off", "a", "b"),
                                  ("key", "delete", "a"), ("key", "name", "a"),
                                  ("key", "name", "a", "b", "c")])
def test_a_key_task_without_its_arguments_is_refused(server, capsys, args):
    assert server.admin(*args) == 2
    assert "usage" in capsys.readouterr().err and server.bifrost.changed == []


# A key made on request (ADR 0033), as the relay makes it: who holds it is only when.
ON_REQUEST = {"id": "id-7", "name": "on-request-4e4edb14", "value": "sk-bf-secret-seven",
              "is_active": True, "description": "made on request 2026-11-02",
              "created_at": "2026-11-02T18:00:00Z"}


@pytest.mark.parametrize("ref", ["on-request-4e4edb14", "id-7"])
def test_key_name_sets_who_holds_a_key_by_name_or_id_and_says_so(server, capsys, ref):
    server.bifrost.keys.append(dict(ON_REQUEST))
    assert server.admin("key", "name", ref, " 顺顺 ") == 0
    assert server.bifrost.changed == [("id-7", {"description": "顺顺"})]
    out = capsys.readouterr().out
    assert out == "on-request-4e4edb14 (id=id-7) is now held by 顺顺 (was: made on request " \
                  "2026-11-02)\n"
    assert server.admin("keys") == 0
    assert "on-request-4e4edb14  id=id-7  顺顺  sends only" in capsys.readouterr().out


def test_key_name_says_who_held_it_with_an_address_left_out_and_never_a_value(server, capsys):
    assert server.admin("key", "name", "ai-pilot-a", "Korhonen, mum@example.com") == 0
    assert server.bifrost.changed == [("id-1", {"description": "Korhonen, mum@example.com"})]
    out = capsys.readouterr().out
    assert out == "ai-pilot-a (id=id-1) is now held by Korhonen, <address> (was: Korhonen " \
                  "family, gateway AI, 2026-10-01)\n"
    assert "sk-bf-" not in out


def test_key_name_already_so_changes_nothing(server, capsys):
    assert server.admin("key", "name", "ai-pilot-a", "Korhonen  family, gateway AI, 2026-10-01") \
        == 0
    assert server.bifrost.changed == []
    assert "already held by" in capsys.readouterr().out


@pytest.mark.parametrize("holder", ["", "  ", "two\nlines"])
def test_key_name_refuses_a_holder_not_on_one_line(server, capsys, holder):
    assert server.admin("key", "name", "ai-pilot-a", holder) == 1
    assert "nothing changed" in capsys.readouterr().err
    assert server.bifrost.changed == []


def test_key_name_refuses_an_unknown_key_or_a_shared_name_and_changes_nothing(server, capsys):
    assert server.admin("key", "name", "ai-nobody", "顺顺") == 1
    assert "ai-nobody" in capsys.readouterr().err
    server.bifrost.keys.append({**AI, "id": "id-3", "value": "sk-bf-secret-three"})
    assert server.admin("key", "name", "ai-pilot-a", "顺顺") == 1
    err = capsys.readouterr().err
    assert "id-1" in err and "id-3" in err and "nothing changed" in err and "sk-bf-" not in err
    assert server.bifrost.changed == []


def test_key_name_with_bifrost_refusing_says_nothing_changed(server, capsys):
    bifrost = server.bifrost

    def refuse(path: str, body: dict | None = None, method: str | None = None) -> dict:
        if method == "PUT":
            raise urllib.error.HTTPError(path, 500, "Internal", None, io.BytesIO(b"{}"))
        return bifrost(path, body, method)
    server.bifrost = refuse
    assert server.admin("key", "name", "ai-pilot-a", "顺顺") == 1
    err = capsys.readouterr().err
    assert "500" in err and "nothing changed" in err and "sk-bf-" not in err


def test_the_key_tasks_log_nothing(server, caplog):
    server.admin("keys")
    server.admin("cost")
    server.admin("key", "off", "ai-pilot-a")
    server.admin("key", "name", "ai-pilot-a", "顺顺")
    server.admin("key", "new", "pilot-c", "Korhonen family")
    assert caplog.records == []


# ── Find a Household


def test_find_prints_each_household_with_the_address_and_its_note_only(server, capsys):
    server.household("ph-0123abcd", [{"address": "parent@example.com", "language": "fi"}],
                     note="Virtanen family")
    server.household("ph-89abcdef", ["other@example.com", "Parent@Example.com"])
    server.household("ph-00000000", [{"address": "nobody@example.com"}])
    assert server.admin("find", "PARENT@example.com") == 0
    out = capsys.readouterr().out
    assert out.splitlines() == ["ph-0123abcd (Virtanen family)", "ph-89abcdef"]
    for secret in ("Mia", "do-not-print", "other@example.com", "nobody"):
        assert secret not in out


def test_find_reads_weekend_picks_recipients_too(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"], weekend=["grandma@example.com"])
    assert server.admin("find", "grandma@example.com") == 0
    assert capsys.readouterr().out == "ph-0123abcd\n"


def test_find_with_no_match_says_so_and_exits_1(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    assert server.admin("find", "stranger@example.com") == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "no Household" in captured.err


def test_find_skips_a_home_that_is_no_household_s(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    (server.homes / "ubuntu" / ".family").mkdir(parents=True)
    (server.homes / "ubuntu" / ".family" / "config.yaml").write_text(
        json.dumps({"email": {"to": ["parent@example.com"]}}))
    assert server.admin("find", "parent@example.com") == 0
    assert capsys.readouterr().out == "ph-0123abcd\n"


def test_find_names_a_household_whose_config_it_couldn_t_read_and_nothing_of_it(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    (server.homes / "ph-89abcdef" / ".family").mkdir(parents=True)
    (server.homes / "ph-89abcdef" / ".family" / "config.yaml").write_text("email: [unclosed")
    assert server.admin("find", "parent@example.com") == 0
    captured = capsys.readouterr()
    assert captured.out == "ph-0123abcd\n"
    assert "ph-89abcdef" in captured.err and "unclosed" not in captured.err


def test_find_follows_no_link_a_household_put_in_place_of_its_config(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    outside = server.root / "root-only.yaml"
    outside.write_text(json.dumps({"email": {"to": ["parent@example.com"]}}))
    (server.homes / "ph-89abcdef" / ".family").mkdir(parents=True)
    try:
        (server.homes / "ph-89abcdef" / ".family" / "config.yaml").symlink_to(outside)
    except OSError:
        pytest.skip("this OS won't make a symlink here")
    assert server.admin("find", "parent@example.com") == 0
    assert capsys.readouterr().out == "ph-0123abcd\n"


@pytest.mark.parametrize("linked", [".family", "home"])
def test_find_follows_no_link_a_household_put_in_any_part_of_the_path(server, capsys, linked):
    """A Household's `.family`, or a home in place of a Household's, that is a link to a folder
    holding a config root alone can read."""
    server.household("ph-0123abcd", ["parent@example.com"])
    outside = server.root / "root-only"
    (outside / ".family").mkdir(parents=True)
    (outside / ".family" / "config.yaml").write_text(
        json.dumps({"email": {"to": ["parent@example.com"]}}))
    try:
        if linked == ".family":
            (server.homes / "ph-89abcdef").mkdir()
            (server.homes / "ph-89abcdef" / ".family").symlink_to(
                outside / ".family", target_is_directory=True)
        else:
            (server.homes / "ph-89abcdef").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this OS won't make a symlink here")
    assert server.admin("find", "parent@example.com") == 0
    assert capsys.readouterr().out == "ph-0123abcd\n"


def test_find_says_why_the_shared_program_couldn_t_read_the_configs(
        server, capsys, tmp_path, monkeypatch):
    server.household("ph-0123abcd", ["parent@example.com"])
    # A shared program's Python without PyYAML.
    broken = tmp_path / "broken.py"
    broken.write_text("raise ModuleNotFoundError(\"No module named 'yaml'\")\n")
    real_run = admin.subprocess.run
    monkeypatch.setattr(admin.subprocess, "run",
                        lambda argv, **kw: real_run([argv[0], str(broken)], **kw))
    assert server.admin("find", "parent@example.com") == 1
    assert "No module named 'yaml'" in capsys.readouterr().err


def test_find_finds_a_key_by_part_of_who_holds_it_and_prints_no_value(server, capsys):
    assert server.admin("find", "korhonen") == 0
    out = capsys.readouterr().out
    assert out.splitlines() == [
        "ai-pilot-a  id=id-1  Korhonen family, gateway AI, 2026-10-01  writes+sends  on  "
        "made 2026-10-01  last used 2026-11-04  today $0.02 of $0.10  30 days $0.33"]
    assert "sk-bf-" not in out


def test_find_finds_a_key_by_its_holder_s_email(server, capsys):
    server.bifrost.keys.append({"id": "id-4", "name": "send-pilot-d", "value": "sk-bf-four",
                                "is_active": True,
                                "description": "Lahti family, Parent@Example.com, own Claude "
                                               "Code or Codex, 2026-11-04"})
    assert server.admin("find", "parent@example.com") == 0
    out = capsys.readouterr().out
    assert out.startswith("send-pilot-d  id=id-4  Lahti family, Parent@Example.com, ")
    assert len(out.splitlines()) == 1 and "sk-bf-" not in out


def test_find_finds_a_key_made_on_request_by_an_address_bound_to_it(server, capsys):
    (server.paths.relay_state / "bindings.json").write_text(json.dumps({"keys": {"id-2": {
        "name": "send-pilot-b", "made": "2026-10-20",
        "recipients": [{"address": "Grandma@Example.com", "language": "fi", "token": "t-secret",
                        "confirmed": None}]}}}))
    assert server.admin("find", "grandma@example.com") == 0
    out = capsys.readouterr().out
    assert out.splitlines() == [
        "send-pilot-b  id=id-2  sends only  off  made 2026-10-20  last used never  "
        "today $0.00  30 days $0.00",
        "  Grandma@Example.com (fi): not confirmed"]
    assert "t-secret" not in out and "sk-bf-" not in out


def test_find_says_when_it_couldn_t_read_the_bound_addresses(server, capsys):
    (server.paths.relay_state / "bindings.json").write_text("{not json")
    assert server.admin("find", "grandma@example.com") == 1
    err = capsys.readouterr().err
    assert "bindings.json" in err and "nothing matched" in err


def test_find_prints_a_hosted_household_s_key_with_its_household_s_lines(server, capsys):
    server.bifrost.keys.append({"id": "id-5", "name": FAILED.user, "value": "sk-bf-five",
                                "is_active": True, "description": "Virtanen hosted"})
    server.status = status_of(OK, FAILED)
    assert server.admin("find", "virtanen") == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0].startswith(f"{FAILED.user}  id=id-5  Virtanen hosted  ")
    assert lines[1:] == line(FAILED).splitlines()
    assert OK.user not in out and "sk-bf-" not in out


def test_find_prints_both_a_household_and_a_key_that_match(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    server.bifrost.keys.append({"id": "id-4", "name": "send-pilot-d", "value": "sk-bf-four",
                                "is_active": True, "description": "Lahti, parent@example.com"})
    assert server.admin("find", "parent@example.com") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "ph-0123abcd" and lines[1].startswith("send-pilot-d  id=id-4  ")


def test_find_with_bifrost_down_still_finds_a_household_and_says_why(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    server.bifrost.down = True
    assert server.admin("find", "parent@example.com") == 0
    captured = capsys.readouterr()
    assert captured.out == "ph-0123abcd\n" and "Gateway Key" in captured.err


def test_find_with_no_household_on_the_server_still_finds_a_key(server, capsys):
    assert server.admin("find", "Korhonen") == 0
    assert capsys.readouterr().out.startswith("ai-pilot-a  id=id-1  ")


@pytest.mark.parametrize("args", [(), ("a@b.fi", "c@d.fi"), (" ",)])
def test_find_takes_exactly_one_address(server, capsys, args):
    assert server.admin("find", *args) == 2
    assert "usage" in capsys.readouterr().err


# ── The nightly check (#745)

OK = Status("ph-0000aaaa", "21:00", exit=0, checks={"config": "ok"})
FAILED = Status("ph-1111bbbb", "21:05", exit=1, checks={"config": "ok", "wilma": "fail"},
                note="Virtanen")
OVERDUE = Status("ph-2222cccc", "21:10", exit=0, overdue=True, checks={"config": "ok"})
UNKNOWN = Status("ph-3333dddd", "21:15", unknown="signup health ended with 2 and said no status")


def status_of(*households: Status, reboot: bool = False) -> tuple[int, str]:
    """What `signup status` prints and its exit, from its own `line`."""
    out = "".join(line(h) + "\n" for h in households)
    out += f"\n{len(households)} Households: ...\n" + (f"\n{REBOOT_PENDING}\n" if reboot else "")
    marked = any(h.failed or h.overdue or h.unknown for h in households)
    return (1 if marked else 0), out


def mail(server) -> str:
    [(msg, to)] = server.smtp.sent
    assert to == ["ops@example.com", "second@example.com"]
    assert msg["From"] == "Parent Recap <brief@parentrecap.com>"
    assert msg["To"] == "ops@example.com, second@example.com"
    return msg.get_content()


def all_well(server) -> bool:
    [(msg, _to)] = server.smtp.sent
    return msg["Subject"] == "Parent Recap server: all well (2026-11-04)"


def test_nothing_wrong_is_mailed_too_so_no_mail_means_the_check_didn_t_run(server, capsys):
    server.status = status_of(OK)
    assert server.admin("check", "--mail") == 0
    assert all_well(server)
    assert "nothing wrong" in mail(server) and OK.user not in mail(server)
    assert "nothing wrong" in capsys.readouterr().out
    # It ran the Households' status as the service's user, as `admin households` does.
    [argv] = [a for a in server.checked if "signup" in a]
    assert argv[:-1] == [
        "sudo", "-u", "parent-recap-signup", "-H", "--",
        "/usr/local/lib/parent-recap/bin/parent-recap", "signup", "status", "--evening"]


# How each Household's evening run ended, for a script (#1429). 23:00 in Helsinki, 4 November.
CHECK_TIME = datetime(2026, 11, 4, 21, 0, tzinfo=UTC)
EVENING = CHECK_TIME.date()


def evenings_of(*households: Status, day: Any = EVENING) -> tuple[int, str]:
    """What `signup status --evening` prints and its exit."""
    code, out = status_of()
    return max([code, *(status_of(h)[0] for h in households)]), "".join(
        f"{line(h)}\n{evening_line(h, day)}\n" for h in households) + out


def evening_lines(server, capsys, *args: str, at: datetime = CHECK_TIME) -> list[str]:
    capsys.readouterr()
    with time_machine.travel(at, tick=False):
        server.admin("check", *args)
    return [said for said in capsys.readouterr().out.splitlines() if said.startswith("household-day")]


def a_run(n: int, exit: int = 0, **brief: str) -> Status:
    return Status(f"ph-0000000{n}", "21:00", datetime(2026, 11, 4, 19, 2, tzinfo=UTC), exit,
                  brief=brief, note="Virtasen perhe, parent@example.com")


RUNS = [
    (a_run(1, outcome="sent"), "sent"),
    (a_run(2, outcome="nothing-to-tell"), "nothing-to-tell"),
    *((a_run(3, outcome="failed", cause=cause), f"failed cause={cause}")
      for cause in sorted(last_run.CAUSES)),
    (a_run(4, 1), "failed cause=unknown"),
    (Status("ph-00000005", "21:00", note="Virtanen", overdue=True), "no-run"),
    (Status("ph-00000006", "21:00", note="Virtanen", unknown="signup health ended with 2"),
     "unknown"),
]


@pytest.mark.parametrize("household, outcome", RUNS)
def test_the_nightly_check_prints_how_a_household_s_evening_ended_without_its_note(
        server, capsys, household, outcome):
    server.household(household.user, [], note=household.note)
    server.status = evenings_of(household)

    said = f"household-day date=2026-11-04 household={household.user} outcome={outcome}"
    assert evening_lines(server, capsys, "--mail") == [said]
    assert "household-day date=" not in mail(server)  # the mail is as it was
    [argv] = [a for a in server.checked if "signup" in a]
    assert argv[-2:] == ["--evening", "2026-11-04"]


def test_every_household_has_one_evening_line_but_the_demo(server, capsys):
    for h, _ in RUNS[:3]:
        server.household(h.user, [])
    listed = json.loads((server.store / "households.json").read_text())
    (server.store / "households.json").write_text(json.dumps(
        [*listed, {"user": "ph-0de00000", "evening": "00:05", "created": "", "demo": True}]))
    code, out = evenings_of(*(h for h, _ in RUNS[:3]))
    server.status = (code, DEMO_LINE.format(user="ph-0de00000") + "\n" + out)

    lines = evening_lines(server, capsys, "--mail")

    assert [said.split()[2] for said in lines] == [f"household={h.user}" for h, _ in RUNS[:3]]


@pytest.mark.parametrize("status", [(1, "sudo: unknown user parent-recap-signup\n"), (2, "")])
def test_when_the_status_can_t_be_read_every_evening_is_unknown(server, capsys, status):
    server.household("ph-0000aaaa", [], note="Virtanen")
    server.household("ph-1111bbbb", [])
    server.status = status
    assert evening_lines(server, capsys, "--mail") == [
        f"household-day date=2026-11-04 household={user} outcome=unknown"
        for user in ("ph-0000aaaa", "ph-1111bbbb")]


@pytest.mark.parametrize("said", [
    "household-day date=2026-11-04 household=ph-0000aaaa outcome=sent to Mia",
    "household-day date=2026-11-04 household=ph-0000aaaa outcome=Mia",
    "household-day date=2026-11-04 household=ph-0000aaaa outcome=failed cause=parent@example.com",
    "household-day date=2026-11-03 household=ph-0000aaaa outcome=sent"])
def test_a_line_not_of_the_form_or_of_another_day_isn_t_passed_on(server, capsys, said):
    server.household("ph-0000aaaa", [])
    server.status = (0, f"{line(OK)}\n{said}\n")
    assert evening_lines(server, capsys, "--mail") == [
        "household-day date=2026-11-04 household=ph-0000aaaa outcome=unknown"]


def test_the_check_by_hand_prints_no_evening_line(server, capsys):
    server.household(RUNS[0][0].user, [])
    server.status = evenings_of()
    assert evening_lines(server, capsys) == []
    [argv] = [a for a in server.checked if "signup" in a]
    assert argv[-1] == "status"


def test_the_evening_lines_are_printed_also_when_the_mail_can_t_go(server, capsys):
    server.household(RUNS[0][0].user, [])
    server.status = evenings_of(RUNS[0][0])
    server.smtp.refuse = True
    assert len(evening_lines(server, capsys, "--mail")) == 1 and server.smtp.sent == []


@pytest.mark.parametrize("at, day", [
    (CHECK_TIME, "2026-11-04"),
    # The server was down at 23:00: checked the next morning, about the evening it missed.
    (CHECK_TIME + timedelta(hours=9), "2026-11-04"),
    (CHECK_TIME + timedelta(hours=23, minutes=59), "2026-11-04"),
    (CHECK_TIME + timedelta(days=1), "2026-11-05"),
    # In summer Helsinki's 23:00 is 20:00 UTC.
    (datetime(2026, 7, 1, 20, 0, tzinfo=UTC), "2026-07-01")])
def test_a_check_is_about_the_evening_whose_check_was_due(server, capsys, at, day):
    server.household("ph-0000aaaa", [])
    assert evening_lines(server, capsys, "--mail", at=at) == [
        f"household-day date={day} household=ph-0000aaaa outcome=unknown"]


def test_the_check_s_hour_is_its_timer_s():
    timer = (GATEWAY / "parent-recap-check.timer").read_text(encoding="utf-8")
    assert f"OnCalendar=*-*-* {admin.CHECK_HOUR}:00:00 {admin.ZONE}\n" in timer


@pytest.mark.parametrize("households, code", [((OK,), 0), ((OK, FAILED), 1)])
def test_the_mail_counts_the_households(server, households, code):
    count = f"{len(households)} of 25 Households: {code} failed, 0 overdue, 0 unknown"
    server.status = (code, "".join(line(h) + "\n" for h in households) + f"\n{count}\n")
    assert server.admin("check", "--mail") == 0
    assert count in mail(server)


@pytest.mark.parametrize("created, named", [
    ("2026-11-04T13:29:00+00:00", True),
    ("2026-11-03T22:30:00+00:00", True),  # made after its evening time: its first run is today's
    ("2026-11-02T13:29:00+00:00", False)])
def test_a_household_just_made_is_named_with_how_its_run_went(server, created, named):
    server.store.mkdir(parents=True, exist_ok=True)
    (server.store / "households.json").write_text(json.dumps(
        [{"user": OK.user, "evening": "21:00", "created": created, "note": "public"}]))
    server.status = status_of(OK)
    assert server.admin("check", "--mail") == 0
    assert all_well(server)
    assert (f"New Households:\n{line(OK)}" in mail(server)) is named
    assert (OK.user in mail(server)) is named


@pytest.mark.parametrize("household", [FAILED, OVERDUE, UNKNOWN])
def test_a_household_marked_is_in_the_mail_with_its_lines_and_no_other(server, household):
    server.status = status_of(OK, household)
    assert server.admin("check", "--mail") == 0
    body = mail(server)
    for said in line(household).splitlines():
        assert said in body
    assert OK.user not in body and "Households: ..." not in body


def test_the_demo_household_s_line_is_never_in_the_mail(server):
    demo = DEMO_LINE.format(user="ph-0de00000")
    code, out = status_of(OK)
    server.status = (code, f"{demo}\n{out}")
    assert server.admin("check", "--mail") == 0
    assert all_well(server) and "ph-0de00000" not in mail(server)
    server.smtp.sent.clear()

    code, out = status_of(OK, FAILED)
    server.status = (code, f"{demo}\n{out}")
    assert server.admin("check", "--mail") == 0
    assert "ph-0de00000" not in mail(server)


def test_a_service_not_running_is_in_the_mail(server):
    server.status = status_of(OK)
    server.down = {"bifrost", "caddy"}
    assert server.admin("check", "--mail") == 0
    body = mail(server)
    assert "bifrost" in body and "caddy" in body and "brief-relay" not in body


def test_a_pending_reboot_is_in_the_mail(server):
    server.status = status_of(OK, reboot=True)
    server.paths.reboot_required.parent.mkdir()
    server.paths.reboot_required.write_text("*** System restart required ***\n")
    assert server.admin("check", "--mail") == 0
    assert "reboot" in mail(server)


def test_the_agent_relay_is_checked_only_once_it_is_turned_on(server):
    server.down = {"agent-relay"}
    assert server.admin("check", "--mail") == 0 and all_well(server)
    server.smtp.sent.clear()
    server.enabled = server.enabled | {"agent-relay"}
    assert server.admin("check", "--mail") == 0
    assert "Not running: agent-relay" in mail(server)


def test_every_problem_goes_in_one_mail_counted_in_the_relay_s_quota(server):
    server.status = status_of(FAILED, OVERDUE, UNKNOWN)
    server.down = {"brief-relay"}
    server.paths.reboot_required.parent.mkdir()
    server.paths.reboot_required.write_text("")
    assert server.admin("check", "--mail") == 0
    body = mail(server)
    for h in (FAILED, OVERDUE, UNKNOWN):
        assert h.user in body
    assert "brief-relay" in body and "reboot" in body
    assert server.smtp.logins == [("smtp-user", "smtp-pass")]
    quota = json.loads((server.paths.relay_state / "quota.json").read_text())
    assert quota["sent"] == 2  # one message, to each of the two maintainers


def test_a_status_that_couldn_t_be_read_is_in_the_mail_without_its_output(server):
    server.status = (1, "sudo: unknown user parent-recap-signup\n")
    assert server.admin("check", "--mail") == 0
    body = mail(server)
    assert "couldn't be read" in body and "sudo:" not in body


def test_without_the_sign_up_service_no_household_is_checked(server):
    server.enabled.discard("parent-recap-signup")
    server.status = (2, "")
    assert server.admin("check", "--mail") == 0
    assert all_well(server)
    assert not any("signup" in argv for argv in server.checked)


def test_a_service_not_enabled_isn_t_said_to_be_down(server):
    server.status = status_of(OK)
    server.enabled.discard("caddy")
    server.down = {"caddy"}
    assert server.admin("check", "--mail") == 0
    assert all_well(server)


SECRETS_UNIT = "parent-recap-secrets.socket"


def test_a_decrypt_service_that_answers_is_said_to_and_all_is_well(server, capsys):
    server.status = status_of(OK)
    server.enabled.add(SECRETS_UNIT)

    assert server.admin("check", "--mail") == 0

    assert server.pinged == [server.paths.secrets_socket]
    assert "✅ the decrypt service answers" in capsys.readouterr().out
    assert all_well(server)


def test_a_decrypt_service_that_doesn_t_answer_is_in_the_mail(server, capsys):
    server.status = status_of(OK)
    server.enabled.add(SECRETS_UNIT)
    server.secrets_up = False

    assert server.admin("check", "--mail") == 0

    assert "❌ the decrypt service doesn't answer" in capsys.readouterr().out
    body = mail(server)
    assert "The decrypt service doesn't answer (ADR 0061)" in body
    assert "vault.env" in body


def test_without_the_decrypt_service_installed_nothing_is_said_of_it(server, capsys):
    server.status = status_of(OK)

    assert server.admin("check", "--mail") == 0

    assert server.pinged == [] and "decrypt" not in capsys.readouterr().out


class FakeConn:
    """A socket.socket the check's ping connects: it takes the ping and answers `reply`."""

    def __init__(self, reply: bytes | OSError) -> None:
        self.reply, self.sent = reply, b""

    def __enter__(self) -> "FakeConn":
        return self

    def __exit__(self, *_exc: Any) -> None:
        return None

    def settimeout(self, _seconds: float) -> None:
        pass

    def connect(self, _path: str) -> None:
        if isinstance(self.reply, OSError):
            raise self.reply

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def recv(self, _size: int) -> bytes:
        return self.reply


@pytest.mark.skipif(sys.platform == "win32", reason="admin runs on the Linux gateway only: "
                    "Windows' socket module has no AF_UNIX")
@pytest.mark.parametrize("reply, answers", [
    (b'{"ok": true}\n', True), (b'{"ok": false, "error": "refused"}\n', False), (b"", False),
    (b"[]", False), (OSError("no such socket"), False)])
def test_ping_says_whether_the_service_answers_ok(monkeypatch, reply, answers):
    conn = FakeConn(reply)
    monkeypatch.setattr(admin.socket, "socket", lambda *_a: conn)

    assert admin._ping(Path("/run/parent-recap-secrets.sock")) is answers
    assert conn.sent in (b"", b'{"op": "ping"}\n')


def an_egress(server, address: str = "http://egress.example.ts.net:8888") -> None:
    """The Finnish egress for Wilma (ADR 0046) in the server's settings, as gateway-setup.sh
    writes it."""
    server.paths.wilma_egress_env.parent.mkdir(parents=True, exist_ok=True)
    server.paths.wilma_egress_env.write_text(f"WILMA_EGRESS_PROXY={address}\n")


def test_an_egress_that_answers_is_said_to_and_all_is_well(server, capsys):
    server.status = status_of(OK)
    an_egress(server)

    assert server.admin("check", "--mail") == 0

    assert server.egress_tried == [("egress.example.ts.net", 8888)]
    out = capsys.readouterr().out
    assert "✅ the Finnish egress for Wilma answers" in out and "nothing wrong" in out
    assert all_well(server)


def test_an_egress_that_doesn_t_answer_is_in_the_mail_without_its_address(server, capsys):
    server.status = status_of(OK)
    an_egress(server)
    server.egress_up = False

    assert server.admin("check", "--mail") == 0

    assert "❌ the Finnish egress for Wilma doesn't answer" in capsys.readouterr().out
    body = mail(server)
    assert "The Finnish egress for Wilma doesn't answer" in body
    assert "egress.example.ts.net" not in body


def test_an_egress_that_isn_t_an_http_address_is_in_the_mail(server):
    server.status = status_of(OK)
    an_egress(server, "socks5://egress.example.ts.net:1080")

    assert server.admin("check", "--mail") == 0

    assert server.egress_tried == []
    assert "isn't set right" in mail(server)


@pytest.mark.parametrize("settings", [None, "WILMA_EGRESS_PROXY=\n"], ids=["no-file", "empty"])
def test_without_an_egress_nothing_is_said_of_one(server, capsys, settings):
    server.status = status_of(OK)
    if settings is not None:
        server.paths.wilma_egress_env.parent.mkdir(parents=True)
        server.paths.wilma_egress_env.write_text(settings)

    assert server.admin("check", "--mail") == 0

    assert server.egress_tried == [] and "egress" not in capsys.readouterr().out
    assert all_well(server)


def test_a_household_with_a_cause_named_is_in_the_mail_with_it(server):
    caused = Status("ph-4444eeee", "21:20", exit=0, checks={"wilma": "ok"},
                    causes=("wilma-egress",))
    server.status = (1, line(caused) + "\n\n1 Households: ...\n")

    assert server.admin("check", "--mail") == 0

    body = mail(server)
    assert "ph-4444eeee" in body and "cause: wilma: Finnish egress unreachable" in body


def test_without_mail_it_prints_what_it_found_and_mails_nothing(server, capsys):
    server.status = status_of(OK, FAILED)
    assert server.admin("check") == 1
    assert server.smtp.sent == []
    assert FAILED.user in capsys.readouterr().out


def test_without_the_maintainers_address_it_says_where_it_is_set(server, capsys):
    server.status = status_of(FAILED)
    server.paths.maintainers_env.write_text("")
    assert server.admin("check", "--mail") == 1
    assert server.smtp.sent == []
    err = capsys.readouterr().err
    assert "MAINTAINERS_ADDRESS" in err and "gateway-setup.sh" in err


def test_an_address_that_isn_t_plain_is_refused(server, capsys):
    server.status = status_of(FAILED)
    server.paths.maintainers_env.write_text("MAINTAINERS_ADDRESS=Ops <ops@example.com>\n")
    assert server.admin("check", "--mail") == 1
    assert server.smtp.sent == [] and "MAINTAINERS_ADDRESS" in capsys.readouterr().err


def test_a_mail_email_delivery_refused_fails_the_check_and_says_why(server, capsys):
    server.status = status_of(FAILED)
    server.smtp.refuse = True
    assert server.admin("check", "--mail") == 1
    assert "refused the gateway's login" in capsys.readouterr().err


def test_a_maintainer_address_email_delivery_refused_is_said(server, capsys):
    server.status = status_of(FAILED)
    server.smtp.refuse_to = {"second@example.com"}
    assert server.admin("check", "--mail") == 0
    out = capsys.readouterr().out
    assert "mailed to 1 maintainer address;" in out and "refused 1" in out


@pytest.mark.parametrize("args", [("--email",), ("--mail", "x")])
def test_check_takes_only_mail(server, capsys, args):
    assert server.admin("check", *args) == 2
    assert "usage" in capsys.readouterr().err


# ── A new Household's mail (#814)

def test_signed_up_mails_the_household_s_label_note_and_evening_and_nothing_else(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"], note="via Zhao 2026-11-06 #3 · 王家")

    assert server.admin("signed-up", "ph-0123abcd") == 0

    [(msg, _)] = server.smtp.sent
    assert msg["Subject"] == "Parent Recap: a new Household, ph-0123abcd"
    body = mail(server)
    assert "ph-0123abcd (via Zhao 2026-11-06 #3 · 王家)" in body and "21:00" in body
    # Not from the Household's config: no address, no Kid, nothing it holds.
    for kept in ("parent@example.com", "Mia", "do-not-print"):
        assert kept not in body and kept not in "".join(capsys.readouterr())
    assert server.ran == [] and server.checked == []  # read as root, nothing run
    quota = json.loads((server.paths.relay_state / "quota.json").read_text())
    assert quota["sent"] == 2  # counted in the relay's day, as the check's mail


def test_signed_up_without_a_note_mails_the_label_alone(server):
    server.household("ph-0123abcd", ["parent@example.com"])

    assert server.admin("signed-up", "ph-0123abcd") == 0

    assert "\nph-0123abcd\n" in mail(server)


def test_signed_up_for_a_household_not_listed_mails_nobody(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])

    assert server.admin("signed-up", "ph-99999999") == 1

    assert server.smtp.sent == [] and "nobody was mailed" in capsys.readouterr().err


def test_signed_up_whose_mail_email_delivery_refused_fails_and_says_why(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    server.smtp.refuse = True

    assert server.admin("signed-up", "ph-0123abcd") == 1

    assert "the mail wasn't sent" in capsys.readouterr().err


def signed_up_in_turn(server: Server, count: int) -> list[str]:
    """Households ph-00000001 … listed and mailed of one at a time, as the sign-up does: each
    mail's subject."""
    subjects = []
    for n in range(1, count + 1):
        label = f"ph-{n:08x}"
        server.household(label, [f"{n}@example.com"])
        assert server.admin("signed-up", label) == 0
        subjects.append(server.smtp.sent[-1][0]["Subject"])
    return subjects


def test_the_sign_up_that_reaches_the_alert_mails_it_once(server):
    server.paths.signup_env.write_text("GATEWAY_HOST=gateway.example\nHOSTED_ALERT=3\n"
                                       "HOSTED_CAP=5\n")

    subjects = signed_up_in_turn(server, 5)

    alerts = [s for s in subjects if "hosted Households used" in s]
    assert alerts == ["Parent Recap: 3 of 5 hosted Households used, a new one ph-00000003"]
    body = server.smtp.sent[2][0].get_content()
    assert body.startswith("3 of the 5 Households the server hosts are used now")
    for option in ("raise the cap", "pause sign-up: HOSTED_CAP=0", "grow the server"):
        assert option in body
    assert "ph-00000003" in body and "3@example.com" not in body


def test_the_alert_mails_again_once_the_count_drops_below_and_reaches_it_again(server):
    server.paths.signup_env.write_text("GATEWAY_HOST=gateway.example\nHOSTED_ALERT=2\n")
    signed_up_in_turn(server, 2)
    listed = json.loads((server.store / "households.json").read_text())
    (server.store / "households.json").write_text(json.dumps(listed[1:]))  # one removed

    server.household("ph-0000000a", ["a@example.com"])
    assert server.admin("signed-up", "ph-0000000a") == 0

    subject = server.smtp.sent[-1][0]["Subject"]
    assert subject == "Parent Recap: 2 of 25 hosted Households used, a new one ph-0000000a"


def test_the_alert_does_not_count_the_demo_household(server):
    demo_household(server)  # beside ph-0123abcd
    assert server.admin("signed-up", "ph-0123abcd") == 0
    assert "hosted Households used" not in server.smtp.sent[-1][0]["Subject"]

    server.paths.signup_env.write_text("GATEWAY_HOST=gateway.example\nHOSTED_ALERT=1\n")
    assert server.admin("signed-up", "ph-0123abcd") == 0
    assert server.smtp.sent[-1][0]["Subject"].startswith("Parent Recap: 1 of 25 hosted")


def test_without_settings_the_alert_is_at_20_of_25(server):
    subjects = signed_up_in_turn(server, 21)

    assert [s for s in subjects if "hosted Households used" in s] == [
        "Parent Recap: 20 of 25 hosted Households used, a new one ph-00000014"]


@pytest.mark.parametrize("args", [(), ("ph-0123abcd", "x"), ("ph-0123abcd --mail",),
                                  ("../etc",), ("PH-0123ABCD",)])
def test_signed_up_takes_one_household_s_label_only(server, capsys, args):
    server.household("ph-0123abcd", ["parent@example.com"])

    assert server.admin("signed-up", *args) == 2

    assert server.smtp.sent == [] and "usage" in capsys.readouterr().err


# ── The hosted Agent Connector's grants (ADR 0058, #1154)

CONNECTED = datetime.fromisoformat("2026-12-01T08:00:00+00:00")


def connect(server: Server, label: str, address: str = "parent@example.com",
            client: str = "ChatGPT") -> tuple[str, str]:
    """A grant as the service makes it once `address` typed its code, and an access token of it."""
    grants = agent_grants.Grants(server.paths.agents_state)
    grant = grants.grant(label, "https://chatgpt.com/oauth/client.json", client,
                         "https://gateway.example/mcp", address, CONNECTED)
    return grant, grants.issue(grant, agent_grants.ACCESS, timedelta(hours=1), CONNECTED)


def can_read(server: Server, token: str) -> bool:
    """Whether the service would take the token: a None here is its 401."""
    return agent_grants.Grants(server.paths.agents_state).bearer(
        token, CONNECTED + timedelta(minutes=5)) is not None


def test_agents_lists_each_household_s_connections_without_address_kid_or_token(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    server.household("ph-89abcdef", ["other@example.com"])
    first, token = connect(server, "ph-0123abcd")
    can_read(server, token)  # used at 08:05
    second, _ = connect(server, "ph-89abcdef", "other@example.com", "Claude")

    assert server.admin("agents") == 0

    out = capsys.readouterr().out
    lines = [line for line in out.splitlines() if line.startswith("ph-")]
    assert lines == [
        f"ph-0123abcd  {first}  ChatGPT, connected 2026-12-01 08:00, last used "
        "2026-12-01 08:05, confirmed by <address>",
        f"ph-89abcdef  {second}  Claude, connected 2026-12-01 08:00, never used, "
        "confirmed by <address>"]
    assert "@" not in out and "Mia" not in out and token not in out
    assert server.ran == []


def test_agents_with_a_label_lists_that_household_s_only(server, capsys):
    connect(server, "ph-0123abcd")
    other, _ = connect(server, "ph-89abcdef", "other@example.com")

    assert server.admin("agents", "ph-0123abcd") == 0

    out = capsys.readouterr().out
    assert "ph-0123abcd" in out and other not in out and "ph-89abcdef" not in out


def test_agents_prints_no_address_a_client_put_in_its_own_name(server, capsys):
    connect(server, "ph-0123abcd", client="Agent of parent@example.com\x1b[2J")

    assert server.admin("agents") == 0

    out = capsys.readouterr().out
    assert "@" not in out and "\x1b" not in out and "Agent of <address>" in out


@pytest.mark.parametrize("args", [(), ("ph-0123abcd",)])
def test_agents_without_any_connection_says_so(server, capsys, args):
    assert server.admin("agents", *args) == 0
    assert "no agent connected" in capsys.readouterr().out


def test_agents_revoke_one_disconnects_it_and_no_other(server, capsys):
    gone, gone_token = connect(server, "ph-0123abcd")
    kept, kept_token = connect(server, "ph-0123abcd", client="Claude")

    assert server.admin("agents", "revoke", "ph-0123abcd", gone) == 0

    assert f"{gone} revoked" in capsys.readouterr().out
    assert not can_read(server, gone_token) and can_read(server, kept_token)
    server.admin("agents", "ph-0123abcd")
    out = capsys.readouterr().out
    assert kept in out and gone not in out


def test_agents_revoke_all_disconnects_every_one_of_the_household_only(server, capsys):
    _, first = connect(server, "ph-0123abcd")
    _, second = connect(server, "ph-0123abcd", client="Claude")
    _, other = connect(server, "ph-89abcdef", "other@example.com")

    assert server.admin("agents", "revoke", "ph-0123abcd", "--all") == 0

    assert "2 agent connections revoked" in capsys.readouterr().out
    assert not can_read(server, first) and not can_read(server, second)
    assert can_read(server, other)


def test_agents_revoke_refuses_another_household_s_grant(server, capsys):
    grant, token = connect(server, "ph-89abcdef")

    assert server.admin("agents", "revoke", "ph-0123abcd", grant) == 1

    assert "no agent connection" in capsys.readouterr().err and can_read(server, token)


def test_agents_lists_and_revokes_a_relay_households_agents_by_its_hostname(server, capsys):
    # A relay Household's grants are under its relay hostname (ADR 0062, #1262); the Agent Relay
    # sends its computer each change, so a revocation here reaches it in moments.
    host = "k3f9x2abcd12.relay.parentrecap.com"
    gone, _ = connect(server, host)
    kept, _ = connect(server, "ph-0123abcd")

    assert server.admin("agents", host) == 0
    assert gone in capsys.readouterr().out
    assert server.admin("agents", "revoke", host, "--all") == 0

    assert "1 agent connection revoked" in capsys.readouterr().out
    grants = agent_grants.Grants(server.paths.agents_state)
    assert [g.id for g in grants.list()] == [kept]
    assert grants.standing(CONNECTED)[host] == (1, [])


@pytest.mark.parametrize("args", [("revoke",), ("revoke", "ph-0123abcd"),
                                  ("revoke", "parent@example.com", "--all"),
                                  ("revoke", "ph-0123abcd", "g-01234567", "x"),
                                  ("revoke", "ph-0123abcd", "parent@example.com"),
                                  ("ph-0123abcd", "ph-89abcdef"), ("PH-0123ABCD",)])
def test_agents_takes_a_label_and_one_grant_or_all(server, capsys, args):
    _, token = connect(server, "ph-0123abcd")

    assert server.admin("agents", *args) == 2

    assert "usage" in capsys.readouterr().err and can_read(server, token)


# ── The Agent Relay's Households (ADR 0062, #1266)

RELAY_DOMAIN = "relay.parentrecap.com"


class RelayGateway:
    """The gateway's real Agent Relay with its state where `admin` reads it, in a loop of its own,
    and computers that connect to it with their Gateway Keys."""

    def __init__(self, server: Server) -> None:
        from test_agent_relay import FakeKeys, gw
        self.gw, self.keys, self.state = gw, FakeKeys(), server.paths.agent_relay_state
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.relay = self.start()

    def call(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(10)

    def start(self) -> Any:
        async def start() -> Any:
            relay = self.gw.AgentRelay(relay_module().Bifrost("http://bifrost", "u", "p", fetch=self.keys),
                                       self.state, RELAY_DOMAIN)
            await relay.start(("127.0.0.1", 0), ("127.0.0.1", 0))
            return relay
        return self.call(start())

    def restart(self) -> None:
        self.call(self.relay.stop())
        self.relay = self.start()

    def connect(self, key: str) -> Any:
        """A computer's connection, held open, serving nothing."""
        from family_brief import agent_relay as mac
        url = "http://%s:%d" % self.relay.connect_address

        async def connect() -> Any:
            connection = await mac.open_connection(url, key)
            asyncio.create_task(connection.serve(("127.0.0.1", 9)))
            return connection
        connection = self.call(connect())
        assert self.wait(lambda: connection.host in self.relay.by_host)
        return connection

    def drop(self, connection: Any) -> None:
        connection.close()
        assert self.wait(lambda: connection.host not in self.relay.by_host)

    def release(self, key: str) -> None:
        from family_brief import agent_relay as mac
        self.call(mac.release("http://%s:%d" % self.relay.connect_address, key))

    def wait(self, condition: Any) -> bool:
        async def holds() -> bool:
            return condition()
        for _ in range(200):
            if self.call(holds()):
                return True
            time.sleep(0.02)
        return False

    def stop(self) -> None:
        self.call(self.relay.stop())
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)


def relay_module() -> Any:
    return sys.modules["brief_relay"]


@pytest.fixture
def agent_relay(server):
    gateway = RelayGateway(server)
    yield gateway
    gateway.stop()


def relay_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if RELAY_DOMAIN in line or line.startswith("  ")]


def test_relay_lists_each_relay_household_with_its_connection_last_connected_and_agents(
        server, agent_relay, capsys):
    from test_agent_relay import KEY, OTHER_KEY
    with time_machine.travel(datetime(2026, 12, 1, 8, 0, tzinfo=UTC), tick=False):
        online = agent_relay.connect(KEY)
        offline = agent_relay.connect(OTHER_KEY)
    with time_machine.travel(datetime(2026, 12, 1, 9, 30, tzinfo=UTC), tick=False):
        agent_relay.drop(offline)
    grant, token = connect(server, online.host, client="Muse")

    assert server.admin("relay") == 0

    out = capsys.readouterr().out
    assert "times in UTC" in out
    assert relay_lines(out) == [
        f"{online.host}  household-1  connected since 2026-12-01 08:00, 1 agent connection",
        f"  {grant}  Muse, connected 2026-12-01 08:00, never used, confirmed by <address>",
        f"{offline.host}  household-2  not connected, last connected 2026-12-01 08:00, "
        "disconnected 2026-12-01 09:30, no agent connection"]
    # Nothing of what passed, no key, no address, no token.
    assert "@" not in out and KEY not in out and OTHER_KEY not in out and token not in out
    assert "sudo admin relay revoke" in out


def test_relay_after_the_gateway_restarted_shows_every_household_not_connected_until_it_comes_back(
        server, agent_relay, capsys):
    from test_agent_relay import KEY
    with time_machine.travel(datetime(2026, 12, 1, 8, 0, tzinfo=UTC), tick=False):
        connection = agent_relay.connect(KEY)
    agent_relay.restart()

    assert server.admin("relay") == 0

    [line] = relay_lines(capsys.readouterr().out)
    assert line.startswith(f"{connection.host}  household-1  not connected, last connected 2026-12-01 08:00, ")
    assert line.endswith(", no agent connection")


def test_relay_says_when_the_agent_relay_isnt_running_and_shows_none_connected(server, agent_relay, capsys):
    from test_agent_relay import KEY
    with time_machine.travel(datetime(2026, 12, 1, 8, 0, tzinfo=UTC), tick=False):
        connection = agent_relay.connect(KEY)
    server.down = {"agent-relay"}  # stopped without marking its computers gone, as a crash leaves it

    assert server.admin("relay") == 0

    out = capsys.readouterr().out
    assert "the Agent Relay isn't running" in out and "systemctl status agent-relay" in out
    assert f"{connection.host}  household-1  not connected, last connected 2026-12-01 08:00" in out


def test_relay_leaves_out_an_address_its_household_released(server, agent_relay, capsys):
    from test_agent_relay import KEY, OTHER_KEY
    gone = agent_relay.connect(KEY)
    kept = agent_relay.connect(OTHER_KEY)
    agent_relay.release(KEY)  # the family turned the relay off in manage

    assert server.admin("relay") == 0

    out = capsys.readouterr().out
    assert kept.host in out and gone.host not in out and "household-1" not in out


def test_relay_without_any_relay_household_says_so(server, capsys):
    assert server.admin("relay") == 0
    assert "no Household has turned the Agent Relay on" in capsys.readouterr().out


def test_relay_names_its_households_under_the_domain_the_settings_give(server, agent_relay, capsys):
    from test_agent_relay import KEY
    connection = agent_relay.connect(KEY)
    settings = server.paths.agent_relay_env
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text("AGENT_RELAY_DOMAIN=relay.example\n")

    assert server.admin("relay") == 0

    label = connection.host.split(".")[0]
    assert f"{label}.relay.example  household-1" in capsys.readouterr().out


def test_relay_revoke_disconnects_a_relay_household_s_agents(server, agent_relay, capsys):
    from test_agent_relay import KEY
    connection = agent_relay.connect(KEY)
    gone, gone_token = connect(server, connection.host)
    _, kept = connect(server, "ph-0123abcd")

    assert server.admin("relay", "revoke", connection.host, "--all") == 0

    assert "1 agent connection revoked" in capsys.readouterr().out
    assert not can_read(server, gone_token) and can_read(server, kept)
    assert server.admin("relay", "revoke", connection.host, gone) == 1  # already gone


@pytest.mark.parametrize("args", [("ph-0123abcd",), ("revoke", "ph-0123abcd", "--all"),
                                  ("revoke", "abcdefgh.relay.parentrecap.com"),
                                  ("revoke", "abcdefgh.relay.parentrecap.com", "parent@example.com"),
                                  ("revoke", "abcdefgh.relay.parentrecap.com", "--all", "x")])
def test_relay_takes_nothing_or_revoke_a_relay_hostname_and_one_grant_or_all(server, capsys, args):
    _, token = connect(server, "ph-0123abcd")

    assert server.admin("relay", *args) == 2

    assert "usage" in capsys.readouterr().err and can_read(server, token)


def test_remove_revokes_the_household_s_agents_before_it_removes_it(server, capsys):
    _, token = connect(server, "ph-0123abcd")
    _, other = connect(server, "ph-89abcdef", "other@example.com")

    assert server.admin("remove", "ph-0123abcd") == 0

    assert "ph-0123abcd: 1 agent connection revoked" in capsys.readouterr().out
    assert not can_read(server, token) and can_read(server, other)
    [(argv, _env)] = server.ran
    assert argv[-2:] == ["remove", "ph-0123abcd"]


# ── The Demo Household (#1155)

DEMO = "ph-0de00000"
PASSWORD = "reviewers-only-2026"


def demo_household(server: Server) -> None:
    """The Demo Household as `signup demo` marks it in households.json, beside a family's."""
    server.household("ph-0123abcd", ["parent@example.com"])
    listed = json.loads((server.store / "households.json").read_text())
    listed.append({"user": DEMO, "evening": "00:05", "created": "2026-12-10", "note": "Demo Household",
                   "demo": True})
    (server.store / "households.json").write_text(json.dumps(listed))
    server.paths.agents_state.parent.mkdir(parents=True, exist_ok=True)


def test_demo_runs_signup_demo_as_the_service(server):
    assert server.admin("demo") == 0

    [(argv, env)] = server.ran
    assert argv == ["sudo", "-u", "parent-recap-signup", "-H", "--", server.paths.program, "signup", "demo"]
    assert "BIFROST_ADMIN_PASSWORD" not in env


def test_demo_password_is_asked_twice_on_the_terminal_and_kept_only_hashed(server, capsys, monkeypatch):
    monkeypatch.setattr(agent_grants, "PASSWORD_ITERATIONS", 1000)
    demo_household(server)
    server.answers = [PASSWORD, PASSWORD]

    assert server.admin("demo", "password") == 0

    assert len(server.asked) == 2 and DEMO in server.asked[0]
    out = capsys.readouterr().out
    assert PASSWORD not in out and "@" not in out  # so it can be pasted
    assert PASSWORD not in server.paths.agents_state.read_text()
    grants = agent_grants.Grants(server.paths.agents_state)
    assert grants.demo(agent_grants.DEMO_ADDRESS) == DEMO and grants.demo(agent_grants.REVIEW_ADDRESS) is None
    assert grants.demo_password(agent_grants.DEMO_ADDRESS, PASSWORD) == DEMO
    assert grants.demo_password(agent_grants.DEMO_ADDRESS, "something-else") is None
    assert server.ran == []  # nothing run, nothing on a command line


def test_demo_password_sets_the_review_address_s_own_password(server, capsys, monkeypatch):
    monkeypatch.setattr(agent_grants, "PASSWORD_ITERATIONS", 1000)
    demo_household(server)
    server.answers = [PASSWORD, PASSWORD, "the-review-password", "the-review-password"]
    assert server.admin("demo", "password") == 0

    assert server.admin("demo", "password", "Review@ParentRecap.com") == 0

    assert agent_grants.REVIEW_ADDRESS in server.asked[2]
    out = capsys.readouterr().out
    assert "'review' reviewer address" in out and "@" not in out
    grants = agent_grants.Grants(server.paths.agents_state)
    assert grants.demo_password(agent_grants.REVIEW_ADDRESS, "the-review-password") == DEMO
    assert grants.demo_password(agent_grants.DEMO_ADDRESS, PASSWORD) == DEMO  # kept
    assert grants.demo_password(agent_grants.DEMO_ADDRESS, "the-review-password") is None


def test_demo_password_is_refused_for_any_other_address(server, capsys):
    demo_household(server)
    server.answers = [PASSWORD, PASSWORD]

    assert server.admin("demo", "password", "parent@example.com") == 1

    assert "only demo@parentrecap.com and review@parentrecap.com" in capsys.readouterr().err
    assert server.asked == [] and not server.paths.agents_state.exists()


@pytest.mark.parametrize("typed, why", [(["reviewers-only-2026", "reviewers-only-2027"], "differ"),
                                        (["short", "short"], "at least 12")])
def test_demo_password_that_differs_or_is_short_changes_nothing(server, capsys, typed, why):
    demo_household(server)
    server.answers = typed

    assert server.admin("demo", "password") == 1

    assert why in capsys.readouterr().err
    assert (not server.paths.agents_state.exists()
            or agent_grants.Grants(server.paths.agents_state).demo(agent_grants.DEMO_ADDRESS) is None)


def test_demo_password_without_a_demo_household_or_a_terminal_is_refused(server, capsys, monkeypatch):
    server.household("ph-0123abcd", ["parent@example.com"])
    server.answers = [PASSWORD, PASSWORD]
    assert server.admin("demo", "password") == 1
    assert "sudo admin demo" in capsys.readouterr().err

    demo_household_label_only = server.store / "households.json"
    listed = json.loads(demo_household_label_only.read_text())
    listed.append({"user": DEMO, "evening": "00:05", "created": "2026-12-10", "demo": True})
    demo_household_label_only.write_text(json.dumps(listed))
    server.answers = None  # no terminal
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert server.admin("demo", "password") == 1
    assert "terminal" in capsys.readouterr().err


@pytest.mark.parametrize("args", [("password", "x", "y"), ("show",), ("ph-0de00000",)])
def test_demo_takes_nothing_or_password(server, capsys, args):
    assert server.admin("demo", *args) == 2
    assert "usage" in capsys.readouterr().err and server.ran == []


def test_removing_the_demo_household_removes_its_password(server, capsys, monkeypatch):
    monkeypatch.setattr(agent_grants, "PASSWORD_ITERATIONS", 1000)
    demo_household(server)
    agent_grants.Grants(server.paths.agents_state).set_demo(DEMO, PASSWORD)

    assert server.admin("remove", DEMO) == 0

    assert "Demo Household's passwords removed" in capsys.readouterr().out
    assert agent_grants.Grants(server.paths.agents_state).demo(agent_grants.DEMO_ADDRESS) is None


def test_household_shows_the_demo_household_too(server):
    demo_household(server)
    assert server.admin("household", DEMO) == 0
    assert server.ran[-1][0][:3] == ["sudo", "-u", DEMO]


def test_remove_whose_agents_couldn_t_be_revoked_removes_nothing(server, capsys):
    connect(server, "ph-0123abcd")
    server.paths.agent_grants = server.root / "missing" / "agent_grants.py"
    sys.modules.pop("agent_grants", None)
    try:
        assert server.admin("remove", "ph-0123abcd") == 1
    finally:
        sys.modules.pop("agent_grants", None)

    assert "Nothing was removed" in capsys.readouterr().err and server.ran == []


def test_removing_a_recipient_revokes_the_agents_that_address_confirmed(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com", "Second@Example.com"])
    _, removed = connect(server, "ph-0123abcd", "parent@example.com")
    _, kept = connect(server, "ph-0123abcd", "second@example.com")
    _, other = connect(server, "ph-89abcdef", "parent@example.com")
    config = server.homes / "ph-0123abcd" / ".family" / "config.yaml"

    def maintainer_removes_parent() -> None:
        changed = json.loads(config.read_text())
        changed["email"]["to"] = ["Second@Example.com"]
        config.write_text(json.dumps(changed))
    server.on_call = maintainer_removes_parent

    assert server.admin("household", "ph-0123abcd", "recipients") == 0

    assert "1 agent connection by a Recipient no longer there revoked" in capsys.readouterr().out
    assert not can_read(server, removed)
    assert can_read(server, kept) and can_read(server, other)


def test_recipients_unchanged_revoke_no_agent(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    _, token = connect(server, "ph-0123abcd")
    server.call_exit = 1  # the maintainer didn't answer yes

    assert server.admin("household", "ph-0123abcd", "recipients") == 1

    assert can_read(server, token) and "revoked" not in capsys.readouterr().out


def test_recipients_with_a_config_it_can_t_read_say_the_agents_weren_t_checked(server, capsys):
    server.household("ph-0123abcd", ["parent@example.com"])
    _, token = connect(server, "ph-0123abcd")
    config = server.homes / "ph-0123abcd" / ".family" / "config.yaml"
    server.on_call = lambda: config.write_text("email: [unclosed")

    assert server.admin("household", "ph-0123abcd", "recipients") == 1

    assert "agents weren't checked" in capsys.readouterr().err and can_read(server, token)


def test_household_show_and_myclub_leave_the_agents_as_they_are(server):
    server.household("ph-0123abcd", ["parent@example.com"])
    _, token = connect(server, "ph-0123abcd", "gone@example.com")

    assert server.admin("household", "ph-0123abcd", "myclub") == 0

    assert can_read(server, token)
