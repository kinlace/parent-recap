"""In-memory fakes of the OS services in `family_brief.system` (ADR 0020): secrets, the evening
jobs, the daily wake, the user's PATH, the entries where the system lists programs, the desktop
and the secret dialog. The harness puts one in place of each interface's adapter, so the program
reaches it through the same interface it uses on any system, and the tests of its callers fake
none of these services' commands. Only the adapters' own tests (test_secrets.py, test_jobs.py,
test_wake.py, test_user_path.py, test_entries.py, test_desktop.py, test_dialog.py and their
_windows twins) meet the system instead.

Each fake keeps what the system would keep, for a test to set up and check, and has its own
names for what the family reads (where a secret is, a job's name, the wake's line), so a test
asks the interface for them rather than spelling out macOS's. Only macOS-only features, which
have no interface (ADR 0020), still meet their commands in callers' tests: iMessage, and Finder
and the Passwords app beside them.

The system's profile is data, so its fake is FakeSystem's `profile`: the profile the program
sees, the one of the system the tests run on until a test makes it MACOS's, WINDOWS's or
LINUX's, so a Mac runs the Windows and Linux paths too. On Linux it starts as macOS's, as does
the profile of a test without it (conftest.py): the setup page's, doctor's and uninstall's tests
walk a family's own computer, and those that walk the hosted version's server set LINUX.
FakeSystem, the `system` fixture, puts all of them in place."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, ContextManager

import pytest

from family_brief.system import (desktop, dialog, entries, jobs, profile, profile_linux,
                                 profile_macos, profile_windows, secrets, user_path, wake,
                                 windows_only)
from family_brief.system.secrets_error import SecretsError

MACOS, WINDOWS, LINUX = profile_macos.PROFILE, profile_windows.PROFILE, profile_linux.PROFILE
# A PC whose OpenSSH client was removed: it can't check a release's signature, so it doesn't
# update itself (ADR 0052).
WINDOWS_WITHOUT_SSH_KEYGEN = dataclasses.replace(
    WINDOWS, ssh_keygen=Path(__file__).parent / "no-such-folder" / "ssh-keygen.exe")


class FakeSecrets(dict):
    """The secrets store: name -> secret."""

    DELETING_ASKS = "the store may ask you to allow deleting it"  # "": as on Windows

    def __init__(self) -> None:
        super().__init__()
        # Names whose secret the store asks the family about before it's read, as an item an
        # earlier version stored in the Keychain does. Nobody answers, so reading one fails;
        # storing it again replaces it with one that doesn't ask.
        self.asks: set[str] = set()
        self.refuses: SecretsError | None = None  # raised by every write and delete
        self.reachable_here = True                # False: as in tmux or over SSH on macOS
        self.typed: str | None = None             # what the family types at put_typed's prompt
        self.on_hosted_household = False          # True: as a Hosted Household's Linux user (ADR 0061)

    def hosted(self) -> bool:
        return self.on_hosted_household

    def get(self, name: str, default: str | None = None) -> str | None:  # type: ignore[override]
        if name in self.asks:
            raise SecretsError(f"the store asks before {name} can be read", "needs-prompt")
        return super().get(name, default)

    def put(self, name: str, value: str) -> None:
        if "\n" in value or "\r" in value:
            raise ValueError("a secret on one line only")
        if self.refuses:
            raise self.refuses
        self[name] = value
        self.asks.discard(name)

    def put_typed(self, name: str) -> None:
        if self.typed is None:
            raise SecretsError(f"{name} wasn't stored")
        self.put(name, self.typed)

    def has(self, name: str) -> bool:
        return name in self

    def delete(self, name: str) -> None:
        if self.refuses:
            raise self.refuses
        self.pop(name, None)
        self.asks.discard(name)

    def where(self, name: str) -> str:
        return f"Parent Recap / {name}"

    def reachable(self) -> bool:
        return self.reachable_here


class FakeJobs:
    """The system's scheduler: our jobs installed, which it will run at their time, and the one-off
    runs, which run `parent-recap` in this process with the evening job's environment."""

    def __init__(self, on_a_server: Callable[[], bool] = lambda: False) -> None:
        self._on_a_server = on_a_server  # a server's timers keep the Household's zone
        self.programs: dict[str, list[str]] = {}  # what each installed job runs, by its name
        self.loaded: set[str] = set()   # installed ones the system runs at their time; the rest
                                        # wait for the family to log in
        self.older: list[jobs.Found] = []  # jobs an older version left, found and removed with ours
        self.running: set[str] = set()     # run_now finds these already going
        self.started: list[str] = []       # each job run_now started
        self.start_fails: str | None = None  # run_now's NotStarted reason
        self.install_fails: str | None = None  # install's NotStarted reason, as systemctl's
        self.detached: list[list[str]] = []  # each one-off run's arguments, -c config first
        self.detached_fails: str | None = None  # the system didn't start a one-off run
        self.hangs = False                    # a one-off run doesn't finish in time
        # Around each one-off run, as the system gives the job its permissions.
        self.inside: Callable[[], ContextManager[None]] = contextlib.nullcontext
        self.always: list[str] | None = None   # the always-running job's command, if installed
        self.always_log_dir: Path | None = None
        self.always_running = False            # stopped, or ended with its link, when False
        self.always_restarts = 0               # how often restart_always started it again
        self.always_starts = 0                 # how often start_always started it after a stop
        self.relay: list[str] | None = None    # the Agent Relay's job's command, if installed
        self.relay_log_dir: Path | None = None
        # What launchd does when the relay's job is installed (its command) or removed (None): a
        # test that runs the resident process sets it.
        self.relay_launchd: Callable[[list[str] | None], None] | None = None
        self.relay_running = True  # False once its process ended and launchd waits for a login

    @property
    def OWN_CLOCK(self) -> bool:
        return not self._on_a_server()

    def add(self, *names: str, loaded: bool = True) -> None:
        """Our jobs `names` as `schedule install` leaves them, loaded or waiting for a login."""
        for name in names:
            subcommand = {jobs.DAILY: "run", jobs.WEEKEND: "weekend-events"}[name]
            self.programs[name] = [sys.executable, "-m", "family_brief", subcommand]
            if loaded:
                self.loaded.add(name)

    def install(self, wanted: list[jobs.Job]) -> None:
        if self.install_fails is not None:
            raise jobs.NotStarted(self.install_fails)
        self.programs = {job.name: [sys.executable, "-m", "family_brief", job.subcommand]
                         for job in wanted}
        self.loaded = set(self.programs)

    def remove_all(self) -> None:
        self.programs, self.loaded, self.older = {}, set(), []
        self.remove_always()
        self.remove_relay()

    def installed(self) -> set[str]:
        return self.loaded & set(self.programs)

    def waiting_for_login(self) -> set[str]:
        return set(self.programs) - self.loaded

    def found(self) -> list[jobs.Found]:
        always = {jobs.ALWAYS: self.always} if self.always else {}
        always |= {jobs.RELAY: self.relay} if self.relay else {}
        return [jobs.Found(self.system_name(name), self.where(name), program)
                for name, program in {**self.programs, **always}.items()] + self.older

    def program(self, name: str) -> list[str] | None:
        if name == jobs.RELAY:
            return self.relay
        return self.always if name == jobs.ALWAYS else self.programs.get(name)

    def install_always(self, program: list[str], log_dir: Path) -> None:
        self.always, self.always_log_dir, self.always_running = list(program), log_dir, True

    def remove_always(self) -> None:
        self.always, self.always_log_dir, self.always_running = None, None, False

    def always_status(self) -> jobs.AlwaysStatus:
        return jobs.AlwaysStatus(installed=self.always is not None, running=self.always_running)

    def stop_always(self) -> None:
        self.always_running = False

    def start_always(self) -> None:
        self.always_running = True
        self.always_starts += 1

    def restart_always(self) -> None:
        self.always_restarts += 1

    def install_relay(self, program: list[str], log_dir: Path) -> None:
        self.relay, self.relay_log_dir = list(program), log_dir
        if self.relay_launchd is not None:
            self.relay_launchd(self.relay)

    def remove_relay(self) -> None:
        was = self.relay
        self.relay, self.relay_log_dir = None, None
        if was is not None and self.relay_launchd is not None:
            self.relay_launchd(None)

    def relay_status(self) -> jobs.AlwaysStatus:
        return jobs.AlwaysStatus(installed=self.relay is not None,
                                 running=self.relay is not None and self.relay_running)

    def system_name(self, name: str) -> str:
        return f"Parent Recap {name}"

    def where(self, name: str) -> Path:
        return Path.home() / "Scheduler" / self.system_name(name)

    def run_now(self, name: str) -> None:
        if name not in self.loaded:
            raise jobs.NotInstalled()
        if name in self.running:
            raise jobs.AlreadyRunning()
        if self.start_fails is not None:
            raise jobs.NotStarted(self.start_fails)
        self.started.append(name)

    def run_detached(self, args: list[str], config: str | None, timeout: int,
                     progress: Callable[[str], None]) -> tuple[int | None, str]:
        argv = [*(["-c", str(Path(config).expanduser())] if config else []), *args]
        self.detached.append(argv)
        if self.detached_fails is not None:
            raise RuntimeError(self.detached_fails)
        if self.hangs:
            return None, ""
        from family_brief import __main__ as cli
        out = io.StringIO()
        with self.inside(), pytest.MonkeyPatch.context() as mp, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            mp.setattr(sys, "argv", ["family-brief", *argv])
            try:
                code = cli.main()
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 1
        progress(out.getvalue())
        return code, out.getvalue()


class FakeWake:
    """The computer's repeating wakes, and the administrator dialog that sets and cancels them."""

    MANUAL_CANCEL = "cancel-wakes"

    def __init__(self, on_a_server: Callable[[], bool] = lambda: False) -> None:
        self._on_a_server = on_a_server
        self.wakes: list[str] = []   # the repeating wakes, as the system lists them
        self.never_sleeps = False
        # The family's answer in the dialog: "allow", "cancel" or "none" (no dialog can open).
        self.dialog = "allow"
        self.asked: list[str] = []   # what each dialog was for: "set HH:MM" or "cancel"
        # False: as on Windows, where only the family's own setting turns the wake on, so `set`
        # asks nobody and says not-set until it's in `wakes`.
        self.settable = True

    @property
    def OWN_SCHEDULE(self) -> bool:  # noqa: N802  the adapters' constant
        # As on Windows, the wake rides on the job's task, with no schedule of its own.
        return self.settable

    @property
    def SLEEPS(self) -> bool:  # noqa: N802  the adapters' constant
        # A family's own computer sleeps; the hosted version's server, under LINUX, never does.
        return not self._on_a_server()

    @staticmethod
    def line(hour: int, minute: int) -> str:
        """The wake setup gives for a job at hour:minute, at its own time, as this system lists it."""
        return f"wake every day at {hour:02d}:{minute:02d}"

    @staticmethod
    def old_line(hour: int, minute: int) -> str:
        """The wake versions before #832 gave for a job at hour:minute, 5 minutes before."""
        wake_h, wake_m = divmod(hour * 60 + minute - 5, 60)
        return f"wake every day at {wake_h % 24:02d}:{wake_m:02d}"

    def status(self, hour: int, minute: int) -> wake.WakeStatus:
        ours, old = self.line(hour, minute), self.old_line(hour, minute)
        return wake.WakeStatus(ours if ours in self.wakes else None,
                               [w for w in self.wakes if w not in (ours, old)], self.never_sleeps,
                               old if old in self.wakes else None)

    def set(self, hour: int, minute: int, replace: bool) -> str:
        if self.never_sleeps:
            return "never-sleeps"
        status = self.status(hour, minute)
        if status.ours:
            return "already-set"
        if status.others and not replace:
            return "other-schedule"
        if not self.settable:
            return "not-set"
        self.asked.append(f"set {hour:02d}:{minute:02d}")
        if self.dialog == "cancel":
            return "cancelled"
        if self.dialog == "none":
            return "no-dialog"
        self.wakes = [self.line(hour, minute)]  # a new schedule replaces the others
        return "set"

    def cancel(self) -> None:
        self.asked.append("cancel")
        if self.dialog in ("cancel", "none"):
            raise wake.NotCancelled(f"the dialog was cancelled. Run this instead: "
                                    f"{self.MANUAL_CANCEL}")
        self.wakes = []

    def manual_step(self, hour: int, minute: int) -> str:
        return f"set-wake {hour:02d}:{minute:02d}"


class FakeUserPath:
    """The folders setup put on the user's PATH, in the order it put them."""

    def __init__(self) -> None:
        self.folders: list[Path] = []

    def add(self, folder: Path) -> None:
        if folder not in self.folders:
            self.folders.append(folder)

    def has(self, folder: Path) -> bool:
        return folder in self.folders

    def remove(self, folder: Path) -> None:
        if folder in self.folders:
            self.folders.remove(folder)

    @staticmethod
    def where() -> str:
        return "the PATH"


class FakeEntries:
    """The entries the install put where the system lists programs: each one's name, with the
    install folder it was made for. `foreign` names those with an entry's name the install didn't
    make. A Linux server, the hosted version's, gets none."""

    def __init__(self, linux: Callable[[], bool]) -> None:
        self.made: dict[str, Path] = {}
        self.foreign: set[str] = set()
        self.refuses: OSError | None = None  # raised by every place
        self._linux = linux

    def offered(self) -> bool:
        return not self._linux()

    @staticmethod
    def path(name: str) -> Path:
        return Path.home() / "Entries" / name

    def place(self, name: str, target: Path) -> None:
        if self.refuses:
            raise self.refuses
        if name in self.foreign:
            raise OSError(f"{self.path(name)} is there already, and Parent Recap's install didn't make it")
        self.made[name] = target

    def placed(self, name: str) -> bool:
        return name in self.made

    def remove(self, name: str) -> None:
        self.made.pop(name, None)

    @staticmethod
    def where() -> str:
        return "the programs list"


@dataclass
class Window:
    """A terminal window: the command it runs, the variables it's given and its title."""
    argv: list[str]
    env: dict[str, str]
    title: str


class FakeDesktop:
    """The browser, the text editor and terminal windows, and the computer's languages."""

    def __init__(self) -> None:
        self.opened: list[str] = []      # each page and file opened, in order
        self.windows: list[Window] = []  # each terminal window opened, in order
        self.forgotten: list[str] = []   # each window's title, once what it ran with is removed
        self.opens = True                # False: nothing opens, as in a sandbox or over SSH
        self.languages: list[str] = ["en-FI"]  # preferred, first first
        self.terminal = False            # True: someone types at stdin's terminal
        # Runs in each window as it opens, as the family would there; a test sets it.
        self.in_window: Callable[[Window], None] | None = None

    def open_url(self, url: str) -> bool:
        if self.opens:
            self.opened.append(url)
        return self.opens

    def open_file(self, path: Path) -> bool:
        return self.open_url(str(path))

    def open_terminal(self, argv: list[str], env: dict[str, str], title: str) -> bool:
        if not self.opens:
            return False
        window = Window(list(argv), dict(env), title)
        self.windows.append(window)
        if self.in_window:
            self.in_window(window)
        return True

    def forget_terminal(self, title: str) -> None:
        self.forgotten.append(title)

    def preferred_languages(self) -> list[str]:
        return list(self.languages)

    def typing_at_terminal(self) -> bool:
        return self.terminal


class FakeDialog:
    """The secret dialog: what the family types and which button they press. `button` is "save",
    "other" (the dialog's second choice), "cancel", or "fails" (no desktop session to show it
    on)."""

    def __init__(self) -> None:
        self.typed = ""
        self.button = "save"
        self.shown: list[str] = []  # each dialog's message

    def ask(self, message: str, other: str | None) -> str:
        self.shown.append(message)
        if self.button == "cancel":
            raise dialog.Cancelled()
        if self.button == "fails":
            raise dialog.NoWayToAsk()
        if self.button == "other":
            raise dialog.OtherChosen()
        return self.typed


class FakeSystem:
    """The fake of each OS service, in place of its adapter, as `secrets`, `jobs`, `wake`,
    `user_path`, `entries`, `desktop` and `dialog`, and `profile`, the system's profile the program sees."""

    def __init__(self, mp: pytest.MonkeyPatch) -> None:
        self.secrets = FakeSecrets()
        self.jobs = FakeJobs(lambda: self.profile is LINUX)
        self.wake = FakeWake(lambda: self.profile is LINUX)
        self.user_path = FakeUserPath()
        self.entries = FakeEntries(lambda: self.profile is LINUX)
        self.desktop = FakeDesktop()
        self.dialog = FakeDialog()
        # This system's, or macOS's on Linux, until a test makes it another's.
        self.profile: profile.Profile = profile.current()
        if self.profile is LINUX:
            self.profile = MACOS
        # Whether Windows signs the family back in after an update restart; None: never set.
        self.signs_in_after_update: bool | None = True
        self.elevated = False  # whether it runs as administrator on Windows
        self.opened: list[str] = []  # what the macOS-only steps' `open` opened
        for module, fake in ((secrets, self.secrets), (jobs, self.jobs), (wake, self.wake),
                             (user_path, self.user_path), (entries, self.entries),
                             (desktop, self.desktop),
                             (dialog, self.dialog)):
            mp.setattr(module, "_adapter", fake)
        mp.setattr(profile, "current", lambda: self.profile)
        mp.setattr(windows_only, "signs_back_in_after_update", lambda: self.signs_in_after_update)
        mp.setattr(windows_only, "elevated", lambda: self.elevated)

    def open_command(self, cmd: list[str], prog: str, **_k: Any) -> subprocess.CompletedProcess | None:
        """`open`, which the macOS-only step runs for the Passwords app: macOS-only, so behind no
        interface (ADR 0020)."""
        if prog != "open":
            return None
        self.opened.append(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0, "", "")
