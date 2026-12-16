"""The macOS adapter of `jobs`: LaunchAgents in ~/Library/LaunchAgents, loaded with `launchctl`.

A one-off run goes through launchd too. macOS grants permissions per responsible process. Started
from Terminal, Claude Code or Codex, that is the parent app, whose permissions differ. A launchd
job is its own responsible process, so it runs exactly as the evening job does."""
from __future__ import annotations

import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import FrameType
from typing import Callable

from .. import install_record, private_files, tools, versions
from . import jobs  # its names are read at call time: jobs imports this module first

LAUNCH_AGENTS = Path.home() / "Library" / "LaunchAgents"
PREFIX = "com.parentrecap."
DAILY_LABEL = f"{PREFIX}daily"
WEEKEND_LABEL = f"{PREFIX}weekend-events"
OURS = (DAILY_LABEL, WEEKEND_LABEL)
ALWAYS_LABEL = f"{PREFIX}linked-device"
RELAY_LABEL = f"{PREFIX}agent-relay"  # jobs.RELAY
OWN_CLOCK = True  # StartCalendarInterval is the Mac's local time


def system_name(name: str) -> str:
    return PREFIX + name


def _name(label: str) -> str:
    return label.removeprefix(PREFIX)


def _path(label: str) -> Path:
    return LAUNCH_AGENTS / f"{label}.plist"


def _domain() -> str:
    return f"gui/{os.getuid()}"


# ---------------------------------------------------------------- the evening jobs

# The evening jobs run under caffeinate, which holds power assertions until the program exits:
# a lid-closed MacBook woken for the job gets a DarkWake of seconds, and sleeps again mid-run
# without one (#832). -i keeps the Mac from idle sleep on any power, -s from sleeping at all on
# AC power only. Whether -i holds a lid-closed MacBook on battery is checked after release.
AWAKE = ["/usr/bin/caffeinate", "-i", "-s"]


def _plist(job: jobs.Job) -> dict:
    interval = {"Hour": job.hour, "Minute": job.minute}
    if job.weekday is not None:
        interval = {"Weekday": job.weekday, **interval}
    return {
        "Label": system_name(job.name),
        "ProgramArguments": [*AWAKE, str(versions.stable(Path(sys.executable))), "-m",
                             "family_brief", job.subcommand],
        "StartCalendarInterval": interval,
        "StandardOutPath": str(job.log_dir / f"{job.subcommand}-stdout.log"),
        "StandardErrorPath": str(job.log_dir / f"{job.subcommand}-stderr.log"),
        "EnvironmentVariables": {"PATH": _path_env(), "HOME": str(Path.home()),
                                 jobs.SCHEDULED: "1"},
        "Umask": private_files.UMASK,  # launchd creates the log files with the job's umask
        "RunAtLoad": False,
    }


def install(wanted: list[jobs.Job]) -> None:
    loaded = _loaded()
    for job in wanted:
        label = system_name(job.name)
        path = _path(label)
        plist = plistlib.dumps(_plist(job))
        # A job that is already as wanted keeps its file, as after an update that doesn't
        # change it (ADR 0047), so macOS has nothing new to announce.
        if not (label in loaded and _same(path, plist)):
            LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
            subprocess.run(["launchctl", "unload", str(path)], capture_output=True)
            path.write_bytes(plist)
            subprocess.run(["launchctl", "load", str(path)], check=True)
        install_record.add("launchd", str(path))
    kept = {system_name(job.name) for job in wanted}
    for label in OURS:
        if label not in kept:
            _remove(_path(label))


def _same(path: Path, plist: bytes) -> bool:
    try:
        return path.read_bytes() == plist
    except OSError:
        return False


def _remove(path: Path) -> None:
    if path.exists():
        subprocess.run(["launchctl", "unload", str(path)], capture_output=True)
        path.unlink()


def _plists() -> list[Path]:
    """Our jobs' plists, by our labels and from setup's record, which has older versions' too."""
    usual = [_path(label) for label in (*OURS, ALWAYS_LABEL, RELAY_LABEL)]
    return [p for p in dict.fromkeys([*usual, *(Path(p) for p in install_record.entries("launchd"))])
            if p.exists()]


def remove_all() -> None:
    for path in _plists():
        _remove(path)


def _loaded() -> set[str]:
    out = subprocess.run(["launchctl", "list"], capture_output=True, text=True, encoding="utf-8").stdout
    return {line.split()[-1] for line in out.splitlines() if PREFIX in line}


def installed() -> set[str]:
    return {_name(label) for label in _loaded() if label not in (ALWAYS_LABEL, RELAY_LABEL)}


def waiting_for_login() -> set[str]:
    # launchd loads a LaunchAgent only for a desktop login, so after a restart, or seen from SSH,
    # an installed job isn't loaded.
    loaded = _loaded()
    return {_name(label) for label in OURS if label not in loaded and _path(label).exists()}


def _program(path: Path) -> list[str]:
    """The command the plist runs, without the caffeinate it runs under (AWAKE)."""
    try:
        args = [str(a) for a in plistlib.loads(path.read_bytes()).get("ProgramArguments", [])]
    except (OSError, plistlib.InvalidFileException, AttributeError):
        return []
    if args[:1] == AWAKE[:1]:
        args = args[1:]
        while args[:1] and args[0].startswith("-"):
            args = args[1:]
    return args


def found() -> list[jobs.Found]:
    return [jobs.Found(p.stem, p, _program(p)) for p in _plists()]


def program(name: str) -> list[str] | None:
    path = _path(system_name(name))
    return _program(path) or None if path.exists() else None


def run_now(name: str) -> None:
    target = f"{_domain()}/{system_name(name)}"
    probe = subprocess.run(["launchctl", "print", target], capture_output=True, text=True, encoding="utf-8")
    if probe.returncode != 0:
        raise jobs.NotInstalled()
    # Plain kickstart (no -k) leaves a running job alone, so say so instead of looking like a start.
    if re.search(r"^\tstate = running$", probe.stdout, re.M):
        raise jobs.AlreadyRunning()
    kick = subprocess.run(["launchctl", "kickstart", target], capture_output=True, text=True, encoding="utf-8")
    if kick.returncode != 0:
        raise jobs.NotStarted(f"launchctl couldn't start {system_name(name)}: "
                         f"{kick.stderr.strip() or kick.returncode}")


# ---------------------------------------------------------------- the always-running job

def install_always(program: list[str], log_dir: Path) -> None:
    _install_resident(ALWAYS_LABEL, program, log_dir)


def _install_resident(label: str, program: list[str], log_dir: Path) -> None:
    """A job that runs `program` from now and each login, started again after any exit but a
    successful one (jobs.LINK_ENDED, jobs.RELAY_DONE)."""
    path = _path(label)
    LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
    subprocess.run(["launchctl", "unload", str(path)], capture_output=True)
    with path.open("wb") as f:
        plistlib.dump({
            "Label": label,
            "ProgramArguments": program,
            "RunAtLoad": True,  # at load, which is now and at each login
            "KeepAlive": {"SuccessfulExit": False},
            "StandardOutPath": str(log_dir / f"{_name(label)}-stdout.log"),
            "StandardErrorPath": str(log_dir / f"{_name(label)}-stderr.log"),
            "WorkingDirectory": str(Path.home()),
            "EnvironmentVariables": {"PATH": _path_env(), "HOME": str(Path.home())},
            "Umask": private_files.UMASK,
        }, f)
    subprocess.run(["launchctl", "load", str(path)], check=True)
    install_record.add("launchd", str(path))


def remove_always() -> None:
    _remove(_path(ALWAYS_LABEL))


def restart_always() -> None:
    target = f"{_domain()}/{ALWAYS_LABEL}"
    kick = subprocess.run(["launchctl", "kickstart", "-k", target], capture_output=True, text=True,
                          encoding="utf-8")
    if kick.returncode != 0:
        raise RuntimeError(f"launchctl couldn't restart {ALWAYS_LABEL}: "
                           f"{kick.stderr.strip() or kick.returncode}")


def start_always() -> None:
    # stop_always unloaded it: loaded again, RunAtLoad starts it.
    subprocess.run(["launchctl", "load", str(_path(ALWAYS_LABEL))], check=True)


def always_status() -> jobs.AlwaysStatus:
    return _status(ALWAYS_LABEL)


def _status(label: str) -> jobs.AlwaysStatus:
    probe = subprocess.run(["launchctl", "print", f"{_domain()}/{label}"],
                           capture_output=True, text=True, encoding="utf-8")
    running = probe.returncode == 0 and bool(re.search(r"^\tstate = running$", probe.stdout, re.M))
    return jobs.AlwaysStatus(installed=_path(label).exists(), running=running)


def stop_always() -> None:
    # Unloaded, KeepAlive no longer applies; the plist stays, so the next login loads it again.
    path = _path(ALWAYS_LABEL)
    if path.exists():
        subprocess.run(["launchctl", "unload", str(path)], capture_output=True)


# ---------------------------------------------------------------- the Agent Relay's job

def install_relay(program: list[str], log_dir: Path) -> None:
    _install_resident(RELAY_LABEL, program, log_dir)


def remove_relay() -> None:
    # Unloading sends the process SIGTERM, on which it closes its connection to the gateway.
    _remove(_path(RELAY_LABEL))


def relay_status() -> jobs.AlwaysStatus:
    return _status(RELAY_LABEL)


def _path_env() -> str:
    from .. import llm
    dirs = llm.program_dirs()
    # Node for a claude installed with npm; the wilma CLI runs on Parent Recap's own (ADR 0011).
    found = tools.find("node")
    if found:
        dirs += [str(Path(found).resolve().parent), str(Path(found).parent)]
    dirs += ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
    seen: list[str] = []
    for d in dirs:
        if d not in seen:
            seen.append(d)
    return ":".join(seen)


# ---------------------------------------------------------------- one-off runs

def _exit_on_signal(signum: int, _frame: FrameType | None) -> None:
    raise SystemExit(128 + signum)


def run_detached(args: list[str], config: str | None, timeout: int,
                 progress: Callable[[str], None]) -> tuple[int | None, str]:
    """`jobs.run_detached` as a one-off launchd job. Its exit code is None when it was stopped."""
    work = Path(tempfile.mkdtemp(prefix="parent-recap-bg-"))
    label = f"{PREFIX}bg.{os.getpid()}"
    domain = _domain()
    out = work / "output.log"
    prog = [sys.executable, "-m", "family_brief"]
    if config:
        prog += ["-c", str(Path(config).expanduser())]
    plist_path = work / f"{label}.plist"
    plist_path.write_bytes(plistlib.dumps({
        "Label": label,
        "ProgramArguments": prog + args,
        "RunAtLoad": True,
        "StandardOutPath": str(out),
        "StandardErrorPath": str(out),
        "WorkingDirectory": str(Path.home()),
        "Umask": private_files.UMASK,
        "EnvironmentVariables": {"PATH": _path_env(), "HOME": str(Path.home()),
                                 "PYTHONUNBUFFERED": "1"},
    }))
    code: int | None = None
    # Python skips `finally` on SIGTERM, and the job belongs to launchd, so an agent's command
    # timeout would leave it running. Turning the signal into an exit lets the cleanup run.
    # Only the main thread can, so the setup page's reads, from its own threads, leave them be.
    main = threading.current_thread() is threading.main_thread()
    stops = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP) if main else ()
    before = {s: signal.signal(s, _exit_on_signal) for s in stops}
    try:
        r = subprocess.run(["launchctl", "bootstrap", domain, str(plist_path)], capture_output=True,
                           text=True, encoding="utf-8")
        if r.returncode != 0:
            raise RuntimeError(f"launchctl bootstrap failed: {r.stderr.strip() or r.returncode}")
        deadline = time.time() + timeout
        while code is None and time.time() < deadline:
            time.sleep(1)
            code = _job_exit_code(domain, label)
            if out.exists():
                progress(out.read_text(errors="replace"))
    finally:
        for s in stops:  # a second signal mustn't cut the cleanup short
            signal.signal(s, signal.SIG_IGN)
        subprocess.run(["launchctl", "bootout", f"{domain}/{label}"], capture_output=True)
        text = out.read_text(errors="replace") if out.exists() else ""
        shutil.rmtree(work, ignore_errors=True)
        for s, handler in before.items():
            signal.signal(s, signal.SIG_DFL if handler is None else handler)  # None: set outside Python
    return code, text


def _job_exit_code(domain: str, label: str) -> int | None:
    """The job's exit code once it has finished, None while it is starting or running."""
    r = subprocess.run(["launchctl", "print", f"{domain}/{label}"], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0 or re.search(r"^\tstate = running$", r.stdout, re.M):
        return None
    m = re.search(r"^\tlast exit code = (-?\d+)$", r.stdout, re.M)
    return int(m.group(1)) if m else None
