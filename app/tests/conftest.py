"""The fixtures that fake the program's outside edges, so internals can be refactored without
touching tests. Each fakes one edge, and an integration test asks only for the one it uses:
  1. `sources`: each Source in the registry faked at its transport (fake_sources.py: Gmail's IMAP
     server, the MyClub feed's HTTP, the wilma CLI, the Linked Device's store), serving what
     `sources.tonight` holds for it to its real collector.
  2. `model`: every backend's model calls made to the llm package's in-memory Backend, which
     records each and answers from the replies it is given (fake_model.py, ADR 0023).
  3. `outbox`: email sending, iMessage and the Google Calendar API record what they are given,
     or fail (fake_outbox.py).
  4. `system`: the OS services in `family_brief.system` (secrets, the evening jobs, the daily wake,
     the desktop, the secret dialog) as in-memory fakes in place of their adapters, and the
     system's profile (fake_system.py, ADR 0020).
`harness` composes them and runs the real `parent-recap` in-process, for the end-to-end tests.
Everything else (config, state, archive) is real and lives in a temporary HOME. "Now" and the
local timezone are pinned. Regenerate golden files, all or one night's, with:

    pytest --update-goldens
    pytest --update-goldens=normal_night
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator
from zoneinfo import ZoneInfo

import pytest
import time_machine
import yaml

from family_brief import __main__ as cli, gateway, slept, tools, wilma_egress
from family_brief.collectors import local_files
from family_brief.collectors.base import CalendarEvent, Message
from family_brief.llm import retry
from family_brief.system import profile, profile_macos, secrets
from fake_model import FakeModel
from fake_outbox import FakeOutbox
from fake_sources import FakeSources
from fake_system import LINUX, MACOS, WINDOWS, FakeSystem
from goldens import Goldens

# The test layers, one folder each (README.md). Tests import helpers from tests in other layers
# (`from test_source_failures import ...`), so every layer's folder is on the path, whichever runs.
LAYERS = ("unit", "integration", "e2e", "adapters", "scripts")
sys.path += [str(Path(__file__).parent / layer) for layer in LAYERS]
# The Gateway Key the maintainers gave the Household, which every Brief is sent with (ADR 0032).
GATEWAY_KEY = "sk-bf-fake-gateway-key"
TZ = "Europe/Helsinki"
# A Sunday evening in autumn, after the nightly launchd slot.
NOW = datetime(2026, 9, 27, 21, 0, tzinfo=ZoneInfo(TZ))
# The default config's picked WhatsApp groups, by their ids
CLASS_GROUP, PIANO_GROUP = "120363000000000001@g.us", "120363000000000002@g.us"
GOLDEN_DIR = Path(__file__).parent / "golden"


REAL_RUN = subprocess.run  # before the harness fakes it


@pytest.fixture(autouse=True)
def _programs_only_where_the_test_puts_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """Not in this Mac's Homebrew or nix folders, and not where its login shell finds them.
    tools.find adds to PATH, which is put back after each test."""
    monkeypatch.setattr(profile_macos, "SYSTEM_DIRS", ())
    monkeypatch.delenv("SHELL", raising=False)
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))


@pytest.fixture(autouse=True)
def _a_family_s_own_computer_on_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    """On Linux, macOS's profile, as FakeSystem starts with there: Linux's is the hosted
    version's, which reads fewer Sources (ADR 0029), and a test of a server sets LINUX."""
    if profile.current() is LINUX:
        monkeypatch.setattr(profile, "current", lambda: MACOS)


@pytest.fixture(autouse=True)
def _no_finnish_egress(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No Finnish egress for Wilma (ADR 0046) whatever this computer's /etc has, and nothing a
    test before found about one: a test of it sets its own (test_wilma_egress.py)."""
    monkeypatch.setattr(wilma_egress, "SETTINGS", Path(__file__).with_name("no-wilma-egress.env"))
    wilma_egress.reset()
    yield
    wilma_egress.reset()


@pytest.fixture(autouse=True)
def _no_run_report_leaves(monkeypatch: pytest.MonkeyPatch) -> None:
    """A run's Run Report never reaches the real gateway (ADR 0048): without the outbox, which
    takes it (fake_outbox.py), the gateway doesn't answer."""
    def unanswered(url: str, *_a: Any, **_k: Any) -> Any:
        raise gateway.GatewayError(f"couldn't reach the gateway at {gateway.host(url)} (tests)")
    monkeypatch.setattr(gateway, "post_report", unanswered)


@pytest.fixture
def login_shell(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[Path], None]:
    """The family's login shell, whose own setup (fish, nix, a custom npm prefix) puts the folder
    given on its PATH, which this process's PATH doesn't have. It runs for real, past the
    harness's fakes, the way tools.find asks it: `$SHELL -l -c 'command -v NAME'`."""
    shell = tmp_path / "login-shell"

    def put_on_path(folder: Path) -> None:
        shell.write_text('#!/bin/sh\n[ "$1" = -l ] && [ "$2" = -c ] || exit 64\n'
                         f'PATH="{folder}:$PATH" exec /bin/sh -c "$3"\n')
        shell.chmod(0o755)
        monkeypatch.setenv("SHELL", str(shell))
        others = subprocess.run

        def run(cmd: list[str], *a: Any, **k: Any) -> subprocess.CompletedProcess:
            return (REAL_RUN if cmd[0] == str(shell) else others)(cmd, *a, **k)
        monkeypatch.setattr(subprocess, "run", run)
    return put_on_path


@pytest.fixture
def windows_programs(harness: "Harness", monkeypatch: pytest.MonkeyPatch) -> Path:
    """Programs found as Windows finds them: by their Windows names, in Windows' usual folders,
    with %LOCALAPPDATA% in the test's home, which is returned. PATH leads to none of them, and
    off Windows, Windows' own `which` isn't tried, since it can't run there. The program sees
    Windows' profile."""
    harness.system = WINDOWS
    if os.name != "nt":
        monkeypatch.setattr(tools.shutil, "which", lambda *_a, **_k: None)
    local = harness.home / "AppData" / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("PATH", str(harness.home / "Windows" / "System32"))
    return local


@pytest.fixture
def credential_manager(harness: "Harness", monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Windows' own Credential Manager in place of the harness's fake secrets store, under a name
    of the test's own, so no secret of the family whose PC runs the tests is touched. The test
    adds the names it stores to the list given, and their credentials are deleted after it."""
    from family_brief.system import secrets_windows
    monkeypatch.setattr(secrets, "_adapter", secrets_windows)
    monkeypatch.setattr(secrets_windows, "TARGET",
                        f"Parent Recap test {uuid.uuid4().hex[:8]}/{{name}}")
    stored: list[str] = []
    yield stored
    for name in stored:
        secrets.delete(name)


def program(folder: Path, name: str, text: str = "#!/bin/sh\n") -> Path:
    """An executable `name` in `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text)
    (folder / name).chmod(0o755)
    return folder / name


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        # A test's layer is the folder it's in, so `-m unit` and the others select by folder.
        layer = item.path.relative_to(Path(__file__).parent).parts[0]
        if layer not in LAYERS:
            raise pytest.UsageError(f"{item.path.name} is in no layer's folder: {', '.join(LAYERS)}")
        item.add_marker(getattr(pytest.mark, layer))
        # The one way a test says it needs macOS, Windows, or either of macOS and Linux (posix), so
        # each CI job runs every other test.
        if sys.platform != "darwin" and item.get_closest_marker("macos"):
            item.add_marker(pytest.mark.skip(reason="needs macOS"))
        if sys.platform != "win32" and item.get_closest_marker("windows"):
            item.add_marker(pytest.mark.skip(reason="needs Windows"))
        if sys.platform == "win32" and item.get_closest_marker("posix"):
            item.add_marker(pytest.mark.skip(reason="needs macOS or Linux"))


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--update-goldens", nargs="?", const="*", default=None, metavar="PATTERN",
                     help="Rewrite the golden files whose names match PATTERN (a glob, or a name "
                          "up to a dot such as normal_night; all without one) from the current "
                          "output instead of comparing.")


# ── Golden files

_GOLDENS = pytest.StashKey[Goldens]()


def pytest_configure(config: pytest.Config) -> None:
    pattern = config.getoption("--update-goldens")
    # `--update-goldens tests/e2e` would take the folder for its pattern and rewrite nothing.
    if pattern and ("/" in pattern or os.sep in pattern or pattern.endswith(".py")):
        raise pytest.UsageError(f"--update-goldens takes a golden file name pattern, not a path "
                                f"({pattern}); write it as --update-goldens=PATTERN")
    config.stash[_GOLDENS] = Goldens(GOLDEN_DIR, pattern)


def pytest_terminal_summary(terminalreporter: Any, config: pytest.Config) -> None:
    goldens = config.stash.get(_GOLDENS, None)
    if goldens is None or goldens.pattern is None:
        return
    terminalreporter.section("golden files rewritten")
    for line in goldens.summary():
        terminalreporter.write_line(line)


@pytest.fixture
def golden(request: pytest.FixtureRequest) -> Callable[[str, str], None]:
    return request.config.stash[_GOLDENS].check


def without_unread_note(text: str) -> str:
    """The Brief's text without its last paragraph, which says which version sent it (#669) and
    that the address it comes from, Parent Recap's own, is unread and whom to write to instead
    (ADR 0032)."""
    body, last = text.rsplit("\n\n", 1)
    assert "parent@example.com" in last or "hello@parentrecap.com" in last, last  # the latter when hosted
    return body


def html_for_golden(html: str) -> str:
    # The Brief's HTML is one long line; a newline per tag makes golden diffs reviewable.
    return html.replace("><", ">\n<") + "\n"


def ics_for_golden(payload: bytes) -> str:
    return payload.decode("utf-8").replace("\r\n", "\n")


def ics_files_for_golden(attachments: list[tuple[str, bytes, str]]) -> str:
    """A mail's .ics files, one per event (#1034), each under its file name."""
    files = [(name, payload, mime) for name, payload, mime in attachments if name.endswith(".ics")]
    assert files and all(mime == "application/ics" for *_, mime in files)
    return "".join(f"=== {name}\n{ics_for_golden(payload)}" for name, payload, _ in files)


# ── The fixtures the harness is composed of

class Processes:
    """`subprocess.run` for the program under test: each command it starts is recorded in
    `commands` and answered by the first of `answers` that knows it, and any other fails the test.
    What is left here has no interface of its own, so it meets its command: ADR 0020's gap, the
    macOS-only features (iMessage's osascript, `open` for the Passwords app), the Sources' own programs, and Claude Code's and Codex's sign-in and plugin
    commands. A model call never is one: the model is the in-memory Backend (fake_model.py)."""

    def __init__(self, mp: pytest.MonkeyPatch) -> None:
        self.commands: list[list[str]] = []
        self.envs: list[dict[str, str] | None] = []  # each command's environment, None: the program's
        # Each takes the command, its program's name and run's arguments, and gives its result,
        # or None for a command it doesn't know.
        self.answers: list[Callable[..., subprocess.CompletedProcess | None]] = []
        mp.setattr(subprocess, "run", self.run)

    def run(self, cmd: list[str], *_a: Any, **kwargs: Any) -> subprocess.CompletedProcess:
        # Windows' claude.exe, or codex.CMD as `which` names it, in PATHEXT's capitals.
        prog, ext = os.path.splitext(Path(cmd[0]).name)
        prog = prog if ext.lower() in (".exe", ".cmd") else prog + ext
        self.commands.append(list(cmd))
        self.envs.append(kwargs.get("env"))
        for answer in self.answers:
            result = answer(cmd, prog, **kwargs)
            if result is not None:
                return result
        raise AssertionError(f"unexpected subprocess in test: {cmd[:3]}")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The family's home folder, empty, as HOME, with none of this computer's sign-ins or
    sessions in the environment."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # Windows' Path.home()
    # Where install.ps1 puts Parent Recap, so uninstall never finds the PC's own install.
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    # Over SSH, macOS's dialogs aren't tried, and in tmux or SSH setup warns that the Keychain
    # can't be written: a test that wants that sets these itself. The wilma CLI's config and
    # Codex's home are the ones in the temporary HOME.
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
                "CLAUDE_CODE_OAUTH_TOKEN", "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "TMUX",
                "WILMAI_CONFIG_PATH", "XDG_CONFIG_HOME", "CODEX_HOME"):
        monkeypatch.delenv(var, raising=False)
    return home


@pytest.fixture
def processes(monkeypatch: pytest.MonkeyPatch) -> Processes:
    return Processes(monkeypatch)


@pytest.fixture
def system(processes: Processes, monkeypatch: pytest.MonkeyPatch) -> FakeSystem:
    """The OS services' in-memory fakes and the system's profile (fake_system.py)."""
    fake = FakeSystem(monkeypatch)
    processes.answers.append(fake.open_command)
    return fake


@pytest.fixture
def sources(home: Path, system: FakeSystem, processes: Processes,
            monkeypatch: pytest.MonkeyPatch) -> FakeSources:
    """Each Source in the registry faked at its transport (fake_sources.py), read with
    default_config()."""
    fake = FakeSources(home, default_config(), system.secrets, monkeypatch)
    processes.answers.append(fake.program)
    return fake


@pytest.fixture
def model(processes: Processes, monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    """The model, as the in-memory Backend every adapter calls (fake_model.py)."""
    fake = FakeModel(monkeypatch)
    processes.answers.append(fake.program_command)
    return fake


@pytest.fixture
def outbox(home: Path, processes: Processes, monkeypatch: pytest.MonkeyPatch) -> FakeOutbox:
    """Email, iMessage and Google Calendar, recording what goes out (fake_outbox.py)."""
    fake = FakeOutbox(home, monkeypatch)
    processes.answers.append(fake.osascript)
    return fake


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The pauses between tries of a busy model, in seconds: each moves the run's monotonic clock
    on instead of being slept."""
    paused: list[float] = []
    monkeypatch.setattr(retry, "_sleep", paused.append)
    monkeypatch.setattr(retry, "_clock", lambda: sum(paused))
    return paused


class Clocks:
    """The clock that stops while the computer sleeps and the wall clock (slept.py): `sleep`
    moves the wall clock alone, as a closed laptop does."""

    def __init__(self) -> None:
        self.awake, self.wall = 1000.0, NOW.timestamp()

    def sleep(self, seconds: float) -> None:
        self.wall += seconds

    def stay_awake(self, seconds: float) -> None:
        self.awake += seconds
        self.wall += seconds


@pytest.fixture
def clocks(monkeypatch: pytest.MonkeyPatch) -> Clocks:
    """The computer's two clocks, which a test moves, and a running model call that looks at them
    every hundredth of a second. Waiting for the computer to stay awake after a sleep moves both
    clocks on instead of being slept."""
    fake = Clocks()
    monkeypatch.setattr(slept, "_awake", lambda: fake.awake)
    monkeypatch.setattr(slept, "_wall", lambda: fake.wall)
    monkeypatch.setattr(retry, "SLEEP_CHECK", 0.01)
    monkeypatch.setattr(retry, "_nap", fake.stay_awake)
    return fake


# ── Harness

def _to(part: str, name: str) -> property:
    """The harness's `name`, which is `name` of its fixture `part`."""
    return property(lambda h: getattr(getattr(h, part), name),
                    lambda h, value: setattr(getattr(h, part), name, value))


class Harness:
    """The four fixtures together, for a test that runs the program end to end: `run` and `cli`
    write the config and call main(). Each fixture's attributes are the harness's too, by the
    names the tests use."""

    def __init__(self, home: Path, sources: FakeSources, model: FakeModel, outbox: FakeOutbox,
                 system: FakeSystem, processes: Processes, monkeypatch: pytest.MonkeyPatch) -> None:
        self.home = home
        self._sources, self.model, self.outbox, self._system = sources, model, outbox, system
        self.processes = processes
        # The Gateway Key setup stored, which sends every Brief (ADR 0032); None for a Household
        # the Parent Recap team hasn't given one yet.
        self.gateway_key: str | None = GATEWAY_KEY
        self._install(monkeypatch)

    config = _to("_sources", "config")
    sources = _to("_sources", "tonight")
    source_fakes = _to("_sources", "fakes")
    lookback_hours = _to("_sources", "lookback_hours")
    model_reply = _to("model", "reply")
    model_error = _to("model", "error")
    model_calls = _to("model", "calls")
    signed_in = _to("model", "signed_in")
    claude_plugins = _to("model", "claude_plugins")
    claude_marketplaces = _to("model", "claude_marketplaces")
    plugin_calls = _to("model", "plugin_calls")
    claude_removes = _to("model", "claude_removes")
    sent = _to("outbox", "sent")
    email_error = _to("outbox", "email_error")
    relay_answer = _to("outbox", "relay_answer")
    relay_keys = _to("outbox", "relay_keys")
    key_requests = _to("outbox", "key_requests")
    key_answer = _to("outbox", "key_answer")
    made_keys = _to("outbox", "made_keys")
    confirmations = _to("outbox", "confirmations")
    binds = _to("outbox", "binds")
    reports = _to("outbox", "reports")
    report_answer = _to("outbox", "report_answer")
    problems = _to("outbox", "problems")
    problem_answer = _to("outbox", "problem_answer")
    imessages = _to("outbox", "imessages")
    imessage_error = _to("outbox", "imessage_error")
    calendar = _to("outbox", "calendar")
    secrets = _to("_system", "secrets")
    jobs = _to("_system", "jobs")
    wake = _to("_system", "wake")
    user_path = _to("_system", "user_path")
    entries = _to("_system", "entries")
    desktop = _to("_system", "desktop")
    dialog = _to("_system", "dialog")
    system = _to("_system", "profile")  # the profile the program sees
    signs_in_after_update = _to("_system", "signs_in_after_update")
    elevated = _to("_system", "elevated")
    opened = _to("_system", "opened")
    commands = _to("processes", "commands")  # every process started

    # Paths
    @property
    def archive_dir(self) -> Path:
        return self.home / "ParentRecap"

    @property
    def state_path(self) -> Path:
        return self.home / ".family" / "state.json"

    def state(self) -> dict[str, Any]:
        return json.loads(self.state_path.read_text())

    def write_archive(self, day: str, data: Any) -> None:
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        (self.archive_dir / f"{day}.raw.json").write_text(text)

    def model_prompt(self, i: int = -1) -> str:
        return self.model.prompt(i)

    def model_payload(self, i: int = -1) -> dict[str, Any]:
        return self.model.payload(i)

    # Run
    def run(self, *args: str) -> int:
        self.set_up_sources()
        return self.cli("run", *args)

    def set_up_sources(self) -> None:
        """What each Source's setup leaves on the family's computer (fake_sources.py), and the
        Gateway Key the Brief is sent with, where the test hasn't put them itself. `run` does
        this; a test reading the Sources another way, such as the setup page's preview, calls it."""
        self._sources.set_up()
        self.store_gateway_key()

    def confirm(self, *addresses: str) -> None:
        """The Recipients press the link in the gateway's confirmation email (ADR 0033)."""
        self.outbox.confirm(*addresses)

    def store_gateway_key(self) -> None:
        """The Gateway Key setup stored, unless the test has put one or there's none to store."""
        if self.gateway_key is not None:
            self.secrets.setdefault(gateway.ACCOUNT, self.gateway_key)

    def cli(self, *args: str) -> int:
        cfg_path = self.home / ".family" / "config.yaml"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(yaml.safe_dump(self.config, allow_unicode=True, sort_keys=False))
        argv = ["family-brief", "-c", str(cfg_path), *args]
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(sys, "argv", argv)
            return cli.main()

    # What no fixture fakes: the network the run waits for
    def _install(self, mp: pytest.MonkeyPatch) -> None:
        self.probed: list[str] = []  # each host the run waited for the network on

        def connect(address: tuple[str, int], *_a: Any, **_k: Any) -> _FakeSocket:
            self.probed.append(address[0])
            return _FakeSocket()
        mp.setattr(socket, "create_connection", connect)

    def authorize_google_calendar(self) -> None:
        self.outbox.authorize_google_calendar()


class _FakeSocket:
    def close(self) -> None:
        pass


def default_config() -> dict[str, Any]:
    return {
        "timezone": TZ,
        # Pilot configs were copied from an example that said zh; a config without the key gets en.
        "summary_language": "zh",
        "kids": [
            {"name": "Mia", "aliases": ["米娅"], "grade": 3, "class_name": "3B",
             "school": "Kilo School", "activities": ["football"],
             "myclub_ical_url": "https://example.myclub.fi/ical/mia.ics"},
            {"name": "Leo", "aliases": ["小狮"], "grade": 1, "class_name": "1A",
             "school": "Kilo School", "activities": ["piano"]},
        ],
        "gmail": {"username": "parent@example.com", "allowlist_domains": ["kilo.example.fi"]},
        "wilma": {"enabled": True},
        "whatsapp": {"enabled": True, "chats": [
            {"name": "3B parents", "id": CLASS_GROUP, "kid": "Mia", "label": "class"},
            {"name": "Leo piano", "id": PIANO_GROUP, "kid": "Leo", "label": "piano"},
        ]},
        "google_calendar": {"mode": "ics"},
        "email": {"enabled": True, "to": ["parent@example.com", "partner@example.com"]},
        "imessage": {"enabled": False},
        "llm": {"backend": "claude"},
        "archive": {"dir": "~/ParentRecap"},
        "state_path": "~/.family/state.json",
    }


@pytest.fixture
def harness(home: Path, sources: FakeSources, model: FakeModel, outbox: FakeOutbox,
            system: FakeSystem, processes: Processes, monkeypatch: pytest.MonkeyPatch):
    """The four fixtures composed, for the end-to-end tests: an integration test asks only for
    the one it uses."""
    h = Harness(home, sources, model, outbox, system, processes, monkeypatch)
    # tick=False: every datetime.now() in the run sees exactly NOW, so output is byte-stable.
    with time_machine.travel(NOW, tick=False):
        yield h


# ── Fixture builders

# A model reply with something to say, for tests that need the night's Brief to go out: a night
# the model finds nothing to say about, as fake_model.QUIET, sends none (#385).
SAYS_SOMETHING = {"per_kid": [], "calendar_events": [], "message_digest": "- Something new tonight"}


def msg(source: str, ext_id: str, when: str, body: str, *, sender: str | None = None,
        subject: str | None = None, chat: str | None = None, kid: str | None = None,
        url: str | None = None, metadata: dict[str, Any] | None = None) -> Message:
    return Message(source=source, external_id=ext_id,
                   timestamp=datetime.fromisoformat(when).astimezone(ZoneInfo("UTC")),
                   sender=sender, subject=subject, body=body, chat_name=chat, kid_hint=kid,
                   url=url, metadata=metadata or {})


def local_message(when: str, text: str, *, chat: str, sender: str | None = None) -> Message:
    """A message of a Local Files `.json` file, with the id its Source makes of it."""
    timestamp = datetime.fromisoformat(when).astimezone(ZoneInfo("UTC"))
    return Message(source="local_files", external_id=local_files.message_id(chat, sender, text, timestamp),
                   timestamp=timestamp, sender=sender, body=text, chat_name=chat)


def myclub_event(ext_id: str, title: str, start: str, end: str, kid: str = "Mia") -> CalendarEvent:
    """An event of `kid`'s MyClub feed, titled `title` there, as the MyClub Source gives it."""
    return CalendarEvent(source="myclub", external_id=ext_id, title=f"⚽ {title}",
                         start=datetime.fromisoformat(start), end=datetime.fromisoformat(end),
                         location="Leppävaara field", description="MyClub", kid=kid)


def calendar_link_event(ext_id: str, title: str, start: str, end: str,
                        kid: str | None = None) -> CalendarEvent:
    """An event of a calendar link's feed, titled `title` there, as the calendar links Source gives
    it; `kid` is the Kid of the link it came through."""
    return CalendarEvent(source="calendar_link", external_id=ext_id, title=f"📅 {title}",
                         start=datetime.fromisoformat(start), end=datetime.fromisoformat(end),
                         location="Ice hall", description="From the team app", kid=kid)


def eepos_student(student_id: int, first: str, last: str, nickname: str | None = None) -> dict[str, Any]:
    """One of a guardian's students as an Eepos school's portal lists them: with the address,
    phone, birth date and start of the henkilötunnus the portal sends too, which Parent Recap
    never keeps."""
    return {"id": student_id, "person_id": student_id + 5000,
            "person": {"firstname": first, "lastname": last, "nickname": nickname,
                       "address": "Kilotie 7 B 12", "postcode": "02610", "phone": "+358401112233",
                       "birthdate": "2016-03-14", "ssn_start": "140316", "email": "kid@example.fi"}}


def eepos_entry(title: str, day: str, start: str | None = "15:15:00", end: str | None = "16:00:00", *,
                students: tuple[int, ...] = (), kind: str = "lesson", school: str = "emo",
                room: str | None = "Ahertajantie, luokka 12", canceled: bool = False,
                entire_day: bool = False) -> dict[str, Any]:
    """An entry of an Eepos school's calendar as its portal's JSON gives it, at `school` (which the
    fake portal serves it at and leaves out), for each of `students` by their ids on Eepos."""
    return {"school": school, "type": kind, "title": title, "titleParts": [title], "subTitle": None,
            "date": day, "startTime": start, "endTime": end, "duration": 45, "roomId": 7,
            "roomName": room, "isCanceled": canceled, "isEntireDay": entire_day, "color": "#3a87ad",
            "sourceRefType": kind, "sourceRefId": sum(map(ord, title + day)),
            "relatedRefs": [*({"refType": "student", "refId": s} for s in students),
                            {"refType": "teacher", "refId": 88}],
            "flags": [], "participants": [], "children": [], "source": None}


def evaka_child(child_id: str, first: str, last: str, preferred: str = "") -> dict[str, Any]:
    """One of a guardian's children as a city's eVaka lists them: with the unit, the group and the
    placement eVaka sends too, which Parent Recap never keeps."""
    return {"id": child_id, "firstName": first, "lastName": last, "preferredName": preferred,
            "duplicateOf": None, "imageId": "4b3c2a1e-0000-4000-8000-000000000001",
            "group": {"id": "9e0d1c2b-0000-4000-8000-000000000002", "name": "Kotiloiset"},
            "unit": {"id": "8d7c6b5a-0000-4000-8000-000000000003", "name": "Päiväkoti Kilonpuisto"},
            "permittedActions": ["READ_ABSENCES"], "absenceApplicationCreationPossible": False,
            "serviceApplicationCreationPossible": True, "upcomingPlacementIsCalendarOpen": None,
            "upcomingPlacementStartDate": None, "upcomingPlacementType": None, "upcomingPlacementUnit": None}


def evaka_event(title: str, start: str, end: str | None = None, *, children: tuple[str, ...] = (),
                city: str = "espoo", description: str = "", booked: dict[str, tuple[str, str, str]] | None = None
                ) -> dict[str, Any]:
    """An event of a city's eVaka calendar as its citizen API gives it, in `city` (which the fake
    serves it in and leaves out), from the day `start` to `end`, for each of `children` by their ids.
    With `booked`, a discussion survey instead: each child's booked time, as its day, start and end."""
    event_id = hashlib.sha256(f"{title}{start}".encode()).hexdigest()[:8] + "-0000-4000-8000-000000000000"
    period = {"start": start, "end": end or start}
    attending = {c: [{"periods": [period], "type": "GROUP", "groupName": "Kotiloiset",
                      "unitName": "Päiväkoti Kilonpuisto"}] for c in children}
    times = {c: [{"id": f"{c[:8]}-t", "childId": c, "date": day, "startTime": begins, "endTime": ends,
                  "isEditable": True},
                 {"id": f"{c[:8]}-free", "childId": None, "date": day, "startTime": "08:00:00",
                  "endTime": "08:30:00", "isEditable": True}]
             for c, (day, begins, ends) in (booked or {}).items()}
    return {"city": city, "id": event_id, "title": title, "description": description,
            "eventType": "DISCUSSION_SURVEY" if booked else "DAYCARE_EVENT", "period": period,
            "attendingChildren": {**attending, **{c: [] for c in times if c not in attending}},
            "timesByChild": times}


def evaka_thread(title: str, content: str, sent_at: str, *, children: tuple[str, ...] = (),
                 sender: str = "Kilonpuisto - Kotiloiset", sender_type: str = "GROUP",
                 kind: str = "BULLETIN", recipients: int = 24, replies: tuple[tuple[str, str, str], ...] = (),
                 attachments: tuple[str, ...] = ()) -> dict[str, Any]:
    """A thread of the guardian's received messages as eVaka's `messages/received` gives one
    (CitizenMessageThread.Regular, at espoon-voltti/evaka@2ad3203f): `content` from `sender` at
    `sent_at`, to `recipients` guardians' accounts, the guardian's first, and about each of
    `children` by their ids on eVaka; then each of `replies`, as its sender's name, type and time,
    with the same text."""
    def account(name: str, kind_: str, n: int) -> dict[str, Any]:
        return {"id": hashlib.sha256(f"{name}{n}".encode()).hexdigest()[:8] + "-0000-4000-8000-0000000000a0",
                "name": name, "type": kind_, "personId": None}
    thread_id = hashlib.sha256(f"{title}{sent_at}".encode()).hexdigest()[:8] + "-0000-4000-8000-0000000000b0"
    guardians = [account("Virtanen Anna", "CITIZEN", 0),
                 *(account(f"Huoltaja {n}", "CITIZEN", n) for n in range(1, recipients))]

    def message(n: int, who: dict[str, Any], at: str, text: str) -> dict[str, Any]:
        return {"id": thread_id[:8] + f"-{n:04d}-4000-8000-0000000000c0", "threadId": thread_id,
                "contentId": thread_id[:8] + f"-{n:04d}-4000-8000-0000000000d0", "sender": who,
                "sentAt": at, "content": text, "contentDeletedAt": None, "readAt": None,
                "recipients": guardians if who["type"] != "CITIZEN" else [account(sender, sender_type, 0)],
                "recipientNames": None,
                "attachments": [{"id": f"{thread_id[:8]}-{a}", "name": name, "contentType": "application/pdf"}
                                for a, name in enumerate(attachments)] if n == 0 else []}
    return {"type": "Regular", "id": thread_id, "urgent": False, "messageType": kind, "title": title,
            "sensitive": False, "isCopy": False, "applicationStatus": None,
            "children": [{"childId": c, "firstName": "", "lastName": "", "preferredName": ""} for c in children],
            "messages": [message(0, account(sender, sender_type, 0), sent_at, content),
                         *(message(n, account(name, kind_, 0), at, content)
                           for n, (name, kind_, at) in enumerate(replies, 1))]}


def _millis(when: str) -> int:
    """An ISO time as the epoch milliseconds Konnect gives times in."""
    return int(datetime.fromisoformat(when).timestamp() * 1000)


def konnect_child(child_id: str, first: str, last: str) -> dict[str, Any]:
    """One of a parent's children as a Konnect portal lists them: with the group, its phone number,
    the location, the avatar and the birth date the portal sends too, which Parent Recap never
    keeps."""
    return {"id": child_id, "fullname": f"{first} {last}", "firstName": first, "middleName": None,
            "lastName": last, "hasActivePlacements": True, "dateOfBirth": 1462053600000,
            "avatar": {"resourceItemId": "avatar-77", "fileName": "cropPhoto.jpg", "contentType": "image/jpeg"},
            "avatars": {"thumbUrl": "https://resource.example.test/avatar-77-thumb.jpg?Signature=sig"},
            "childGroup": {"id": "group-9", "name": "Groep Zonnebloem", "phoneNumber": "+31600000009",
                           "location": {"id": "loc-9", "name": "BSO Locatie Testlaan"}}}


def konnect_conversation(subject: str, html: str, sent: str, *, children: tuple[dict[str, Any], ...] = (),
                         written: str = "Groep Zonnebloem", from_parent: bool = False,
                         message_id: str | None = None) -> dict[str, Any]:
    """A conversation as the portal's Messages page lists it (`logbook/overview`): its latest
    message in full, as HTML, written by `written` at `sent`, about each of `children` (as
    konnect_child gives them, whole), or the parent's own when `from_parent`."""
    message_id = message_id or "msg-" + hashlib.sha256(f"{subject}{sent}".encode()).hexdigest()[:8]
    return {"lastLogMessageMessageId": message_id, "logMessageIds": [f"log-{message_id}"],
            "logMessageMessageId": message_id, "subject": subject, "message": html,
            "lastWritten": written, "type": "from_parent_message" if from_parent else "to_parent_message",
            "date": _millis(sent), "childFirstName": children[0]["firstName"] if children else None,
            "children": list(children), "isNew": False, "lastFromParent": from_parent, "unread": True}


def konnect_news(title: str, snippet: str, published: str, *, attachment: bool = False) -> dict[str, Any]:
    """A news item as the portal's Messages page lists it (`htmlnews/view`): the start of its text."""
    return {"id": "news-" + hashlib.sha256(f"{title}{published}".encode()).hexdigest()[:8], "title": title,
            "contentSnippet": snippet, "publishDate": _millis(published), "isNew": True,
            "containsAttachment": attachment}


def konnect_newsletter(subject: str, snippet: str, sent: str, *, service: bool = False) -> dict[str, Any]:
    """A newsletter or service message as the portal's Messages page lists it (`newsletter`)."""
    return {"generatedHtmlNewsLetterId": "nl-" + hashlib.sha256(f"{subject}{sent}".encode()).hexdigest()[:8],
            "sendDate": _millis(sent), "mailSubject": subject, "contentSnippet": snippet, "fullSource": None,
            "newsLetterType": "servicemessage" if service else "newsletter", "unread": True}


def konnect_planned(child: str, start: str, end: str, *, portal: str = "mijnbso", code: str = "attend",
                    booking_type: str | None = None, status: str | None = None) -> dict[str, Any]:
    """A time the child `child` (by its id) is planned at `portal`'s care, as its Agenda gives it
    (a planning part), with the portal and the child, which the fake portal puts it in its day by."""
    return {"portal": portal, "child": child, "startTime": _millis(start), "endTime": _millis(end),
            "attend": code != "absent", "option": code == "tentative", "extraInfo": None,
            "absentType": None, "bookingType": booking_type,
            "bookingStatus": f"booking.status.{status}" if status else None,
            "childGroup": {"id": "group-9", "name": "Groep Zonnebloem",
                           "location": {"id": "loc-9", "name": "BSO Locatie Testlaan"}},
            "bookingId": None, "canCancel": False, "toConfirmProduct": None,
            "plannedAttendanceCode": {"code": code, "label": f"planned.attendance.code.{code}"},
            "plannedAttendanceSubCode": {"code": "planned", "label": "planned.attendance.sub.code.planned"},
            "interchangeFromDate": None, "interchangeToDate": None, "readOnly": False}


def evaka_sensitive_thread(sender: str, sent_at: str, *, unread: bool = True) -> dict[str, Any]:
    """A sensitive thread as eVaka gives it to a guardian signed in with a password
    (CitizenMessageThread.Redacted): its sender, when its last message was sent and whether it is
    unread, and nothing of what it says."""
    thread_id = hashlib.sha256(f"{sender}{sent_at}".encode()).hexdigest()[:8] + "-0000-4000-8000-0000000000e0"
    return {"type": "Redacted", "id": thread_id, "urgent": False,
            "sender": {"id": "5e6f7a8b-0000-4000-8000-0000000000f0", "name": sender, "type": "PERSONAL",
                       "personId": None},
            "lastMessageSentAt": sent_at, "hasUnreadMessages": unread}


def socialschools_child(first: str, display: str, groups: tuple[str, ...]) -> dict[str, Any]:
    """One of a parent's children as Social Schools lists it under the parent's role at a school:
    its names and its groups' names, with the ids, year and photo it sends too, which Parent Recap
    never keeps."""
    return {"id": 600 + len(first), "roleType": 3, "uniqueId": 700 + len(display), "firstName": first,
            "displayName": display, "groups": list(groups), "yearClass": "leerjaar-5",
            "avatarUrl": "https://files.socialschools.eu/avatars/child-0001.jpg"}


def socialschools_post(post_id: int, title: str, body: str, created: str, *, groups: tuple[str, ...] = ("Groep 5",),
                       school: int = 7, author: str = "Juf Bakker", attachments: tuple[str, ...] = ()
                       ) -> dict[str, Any]:
    """A post of a school's feed as Social Schools' `communityposts` gives it, at `school` (which
    the fake serves it at and leaves out): its HTML `body`, posted in each of `groups` at `created`,
    with each of `attachments` by its file name and a signed link."""
    return {"school": school, "id": post_id, "title": title, "body": body, "created": created,
            "communities": [{"id": 900 + n, "groupId": 3, "name": g} for n, g in enumerate(groups)],
            "author": {"id": 77, "displayName": author, "avatarUrl": None},
            "commentsCount": 0, "likesCount": 2, "isPinned": False,
            "media": [{"id": 300 + n, "fileName": name, "url": f"https://files.socialschools.eu/{n}?sig=x"}
                      for n, name in enumerate(attachments)]}


def socialschools_event(event_id: int, title: str, start: str, end: str | None = None, *, all_day: bool = False,
                        groups: tuple[str, ...] = ("Groep 5",), school: int = 7, description: str = "",
                        location: str = "") -> dict[str, Any]:
    """An event of a school's calendar as Social Schools' `events` gives it, at `school` (which the
    fake serves it at and leaves out): a whole day as midnight UTC to the midnight after its last
    day, as Social Schools writes it, or a time with its offset."""
    return {"school": school, "id": event_id, "title": title, "description": description, "start": start,
            "end": end, "allDay": all_day, "location": location,
            "communities": [{"id": 900 + n, "name": g} for n, g in enumerate(groups)]}
