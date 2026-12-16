"""The macOS adapter of `family_brief.system.jobs`: LaunchAgents and `launchctl` (ADR 0020).
Callers' tests use fake_system.FakeJobs instead.

The outside edge is faked: `launchctl`, which loads and unloads the plists in a temporary HOME,
starts them by hand or at load when they ask to, and runs one-off jobs, which it reports as
running."""
from __future__ import annotations

import os
import plistlib
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

import pytest
from conftest import program

from family_brief import install_record
from family_brief.system import jobs, jobs_macos

# The launchd adapter.
pytestmark = pytest.mark.macos


class FakeLaunchctl:
    def __init__(self) -> None:
        self.loaded: set[str] = set()
        self.running: set[str] = set()
        self.kickstart_fails = False
        self.on_print: Callable[[], None] = lambda: None  # each time a one-off job is checked on
        self.bootstrapped: list[dict[str, Any]] = []  # each one-off job's plist
        self.ran: list[list[str]] = []

    def run(self, cmd: list[str], *_a: Any, **_k: Any) -> subprocess.CompletedProcess:
        assert cmd[0] == "launchctl", cmd
        self.ran.append(list(cmd))
        if cmd[1] == "load":
            self.loaded.add(Path(cmd[2]).stem)
            if plistlib.loads(Path(cmd[2]).read_bytes()).get("RunAtLoad"):
                self.running.add(Path(cmd[2]).stem)
        elif cmd[1] == "unload":
            self.loaded.discard(Path(cmd[2]).stem)
            self.running.discard(Path(cmd[2]).stem)
        elif cmd[1] == "list":
            return subprocess.CompletedProcess(cmd, 0, "".join(f"-\t0\t{label}\n"
                                                               for label in self.loaded), "")
        elif cmd[1] == "print":
            label = cmd[2].split("/")[-1]
            if label.startswith(f"{jobs_macos.PREFIX}bg."):  # a one-off job is always running
                self.on_print()
                return subprocess.CompletedProcess(cmd, 0, "\tstate = running\n", "")
            if label not in self.loaded:
                return subprocess.CompletedProcess(cmd, 113, "", "Could not find service")
            state = "running" if label in self.running else "not running"
            return subprocess.CompletedProcess(cmd, 0, f"\tstate = {state}\n", "")
        elif cmd[1] == "bootstrap":
            self.bootstrapped.append(plistlib.loads(Path(cmd[3]).read_bytes()))
        elif cmd[1] == "kickstart" and self.kickstart_fails:
            return subprocess.CompletedProcess(cmd, 1, "", "Kickstart failed: 5")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def verbs(self, verb: str) -> list[list[str]]:
        return [c for c in self.ran if c[1] == verb]


@pytest.fixture
def launchctl(harness, monkeypatch) -> FakeLaunchctl:
    fake = FakeLaunchctl()
    monkeypatch.setattr(jobs, "_adapter", jobs_macos)  # in place of the harness's fake
    monkeypatch.setattr(subprocess, "run", fake.run)
    monkeypatch.setattr(jobs_macos, "LAUNCH_AGENTS", harness.home / "Library" / "LaunchAgents")
    return fake


def both(log_dir: Path) -> list[jobs.Job]:
    return [jobs.Job(jobs.DAILY, "run", None, 21, 0, log_dir),
            jobs.Job(jobs.WEEKEND, "weekend-events", 5, 16, 0, log_dir)]


def test_installing_without_weekend_picks_removes_their_job(harness, launchctl, tmp_path):
    jobs.install(both(tmp_path))
    assert jobs.installed() == {"daily", "weekend-events"}

    jobs.install(both(tmp_path)[:1])

    assert jobs.installed() == {"daily"}
    assert jobs.program("weekend-events") is None
    assert jobs.program("daily")[1:] == ["-m", "family_brief", "run"]
    assert jobs.system_name("daily") == jobs_macos.DAILY_LABEL == "com.parentrecap.daily"


def test_the_evening_jobs_run_under_caffeinate_so_the_mac_stays_awake_through_the_run(
        harness, launchctl, tmp_path):
    # A lid-closed MacBook woken for the job sleeps again within seconds without an assertion
    # (#832); caffeinate holds one until the program it starts exits.
    jobs.install(both(tmp_path))

    for label, subcommand in (("daily", "run"), ("weekend-events", "weekend-events")):
        plist = plistlib.loads((jobs_macos.LAUNCH_AGENTS / f"com.parentrecap.{label}.plist")
                               .read_bytes())
        assert plist["ProgramArguments"] == [
            "/usr/bin/caffeinate", "-i", "-s", sys.executable, "-m", "family_brief", subcommand]
        # What the job runs, as uninstall checks it, is the program under caffeinate.
        assert jobs.program(label) == [sys.executable, "-m", "family_brief", subcommand]
    assert {tuple(f.program) for f in jobs.found()} == {
        (sys.executable, "-m", "family_brief", "run"),
        (sys.executable, "-m", "family_brief", "weekend-events")}


def test_installing_a_job_as_it_is_leaves_its_file_and_its_load_alone(harness, launchctl,
                                                                      tmp_path):
    # An update that doesn't change a job's definition (ADR 0047): macOS has nothing to announce.
    jobs.install(both(tmp_path)[:1])
    plist = jobs_macos.LAUNCH_AGENTS / "com.parentrecap.daily.plist"
    os.utime(plist, (1_000_000, 1_000_000))
    launchctl.ran.clear()

    jobs.install(both(tmp_path)[:1])

    assert plist.stat().st_mtime == 1_000_000
    assert launchctl.verbs("load") == [] and launchctl.verbs("unload") == []
    assert jobs.installed() == {"daily"}
    assert install_record.entries("launchd") == [str(plist)]


def test_a_changed_job_or_one_not_loaded_is_installed_again(harness, launchctl, tmp_path):
    jobs.install(both(tmp_path)[:1])
    launchctl.loaded.clear()  # after a restart, seen from SSH

    jobs.install(both(tmp_path)[:1])
    jobs.install([jobs.Job(jobs.DAILY, "run", None, 20, 30, tmp_path)])

    assert len(launchctl.verbs("load")) == 3
    plist = plistlib.loads((jobs_macos.LAUNCH_AGENTS / "com.parentrecap.daily.plist").read_bytes())
    assert plist["StartCalendarInterval"] == {"Hour": 20, "Minute": 30}


def test_a_job_installed_from_a_versions_own_python_runs_it_through_app(harness, launchctl,
                                                                        tmp_path, monkeypatch):
    # The venv's scripts name their version's folder; the job must name `app`, which the next
    # version is switched to (ADR 0047).
    folder = harness.home / "ParentRecap"
    (folder / "versions" / "1.0.abc123").mkdir(parents=True)
    (folder / "runtime").mkdir()
    (folder / "app").symlink_to("versions/1.0.abc123")
    monkeypatch.setattr(sys, "executable",
                        str(folder / "versions" / "1.0.abc123" / ".venv" / "bin" / "python"))

    jobs.install(both(tmp_path)[:1])

    assert jobs.program("daily") == [str(folder / "app" / ".venv" / "bin" / "python"), "-m",
                                     "family_brief", "run"]


def test_a_plist_from_before_caffeinate_still_reads_as_its_program(harness, launchctl, tmp_path):
    jobs_macos.LAUNCH_AGENTS.mkdir(parents=True)
    (jobs_macos.LAUNCH_AGENTS / "com.parentrecap.daily.plist").write_bytes(plistlib.dumps(
        {"Label": "com.parentrecap.daily",
         "ProgramArguments": [sys.executable, "-m", "family_brief", "run"]}))

    assert jobs.program("daily") == [sys.executable, "-m", "family_brief", "run"]


def test_a_job_runs_at_its_time_with_owner_only_logs_in_the_log_folder(harness, launchctl, tmp_path):
    jobs.install(both(tmp_path))

    plist = plistlib.loads((jobs_macos.LAUNCH_AGENTS / "com.parentrecap.weekend-events.plist")
                           .read_bytes())
    assert plist["StartCalendarInterval"] == {"Weekday": 5, "Hour": 16, "Minute": 0}
    assert plist["StandardErrorPath"] == str(tmp_path / "weekend-events-stderr.log")
    assert plist["EnvironmentVariables"]["HOME"] == str(harness.home)
    assert plist["Umask"] == 0o077  # launchd creates the log files owner-only


def test_the_evening_job_tells_its_run_launchd_started_it(harness, launchctl, tmp_path):
    # So a late start after a wake is told from a run by hand, and caught up only within 10 hours (#894).
    jobs.install(both(tmp_path))

    plist = plistlib.loads((jobs_macos.LAUNCH_AGENTS / "com.parentrecap.daily.plist").read_bytes())
    assert plist["EnvironmentVariables"][jobs.SCHEDULED] == "1"


def job_path() -> list[str]:
    plist = plistlib.loads((jobs_macos.LAUNCH_AGENTS / "com.parentrecap.daily.plist").read_bytes())
    return plist["EnvironmentVariables"]["PATH"].split(":")


def test_a_jobs_path_has_the_native_installers_folder(harness, launchctl, tmp_path, monkeypatch):
    # Claude Code's native installer puts claude in ~/.local/bin. The shell that installs the job
    # may not have it on PATH yet, but the evening job must find claude there.
    program(harness.home / ".local" / "bin", "claude")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    jobs.install(both(tmp_path)[:1])

    assert str(harness.home / ".local" / "bin") in job_path()


def test_a_jobs_path_has_what_the_login_shell_finds(harness, launchctl, login_shell, tmp_path,
                                                    monkeypatch):
    # The family's own shell setup has claude and Node where the evening job's PATH wouldn't lead.
    folder = harness.home / "tools" / "bin"
    program(folder, "claude")
    program(folder, "node")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    login_shell(folder)

    jobs.install(both(tmp_path)[:1])

    assert str(folder) in job_path()


def test_a_job_installed_but_not_loaded_waits_for_a_login(harness, launchctl, tmp_path):
    jobs.install(both(tmp_path)[:1])
    launchctl.loaded.clear()  # after a restart, before anyone logs in

    assert jobs.installed() == set() and jobs.waiting_for_login() == {"daily"}


def test_removing_all_also_removes_an_older_versions_job_from_the_record(harness, launchctl,
                                                                         tmp_path):
    jobs.install(both(tmp_path))
    older = jobs_macos.LAUNCH_AGENTS / "com.family.daily.plist"
    older.write_bytes(plistlib.dumps({"Label": "com.family.daily", "ProgramArguments": ["python"]}))
    install_record.add("launchd", str(older))
    assert {j.system_name for j in jobs.found()} == {"com.parentrecap.daily",
                                                     "com.parentrecap.weekend-events",
                                                     "com.family.daily"}

    jobs.remove_all()

    assert jobs.found() == [] and jobs.installed() == set()
    assert list(jobs_macos.LAUNCH_AGENTS.iterdir()) == []


# ── the always-running job


FOLLOW = ["/ParentRecap/runtime/node-v24/bin/node", "/ParentRecap/app/linked-device.mjs", "follow"]


def test_the_always_running_job_starts_at_login_and_again_unless_its_link_ended(harness,
                                                                                launchctl,
                                                                                tmp_path):
    jobs.install_always(FOLLOW, tmp_path)

    plist = plistlib.loads((jobs_macos.LAUNCH_AGENTS / "com.parentrecap.linked-device.plist")
                           .read_bytes())
    assert plist["ProgramArguments"] == FOLLOW
    assert plist["RunAtLoad"] is True
    # launchd starts it again after any exit but a successful one, which is the link ending.
    assert plist["KeepAlive"] == {"SuccessfulExit": False} and jobs.LINK_ENDED == 0
    assert plist["Umask"] == 0o077  # as the evening job's
    assert plist["StandardOutPath"] == str(tmp_path / "linked-device-stdout.log")
    assert plist["StandardErrorPath"] == str(tmp_path / "linked-device-stderr.log")
    assert plist["EnvironmentVariables"]["HOME"] == str(harness.home)


def test_the_always_running_job_is_installed_running_stopped_and_removed(harness, launchctl,
                                                                         tmp_path):
    assert jobs.always_status() == jobs.AlwaysStatus(installed=False, running=False)

    jobs.install_always(FOLLOW, tmp_path)
    assert jobs.always_status() == jobs.AlwaysStatus(installed=True, running=True)

    jobs.stop_always()
    assert jobs.always_status() == jobs.AlwaysStatus(installed=True, running=False)

    jobs.install_always([*FOLLOW, "--again"], tmp_path)
    assert jobs.always_status() == jobs.AlwaysStatus(installed=True, running=True)
    assert jobs.program(jobs.ALWAYS) == [*FOLLOW, "--again"]

    jobs.remove_always()
    assert jobs.always_status() == jobs.AlwaysStatus(installed=False, running=False)
    assert list(jobs_macos.LAUNCH_AGENTS.iterdir()) == []
    jobs.remove_always()  # nothing left to remove


def test_restarting_the_always_running_job_kickstarts_it_only_while_it_runs(harness, launchctl,
                                                                            tmp_path):
    # After a switch of version (ADR 0047), so it runs the version switched to.
    jobs.restart_always()  # not installed
    jobs.install_always(FOLLOW, tmp_path)
    jobs.stop_always()
    jobs.restart_always()  # stopped: it starts at the next login
    assert launchctl.verbs("kickstart") == []

    jobs.install_always(FOLLOW, tmp_path)
    jobs.restart_always()

    assert launchctl.verbs("kickstart") == [
        ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/com.parentrecap.linked-device"]]


def test_the_evening_jobs_leave_the_always_running_job_be_and_remove_all_takes_it(harness,
                                                                                  launchctl,
                                                                                  tmp_path):
    jobs.install_always(FOLLOW, tmp_path)

    jobs.install(both(tmp_path))
    jobs.install(both(tmp_path)[:1])

    assert jobs.always_status().running
    assert jobs.installed() == {"daily"}
    assert {j.system_name for j in jobs.found()} == {"com.parentrecap.daily",
                                                     "com.parentrecap.linked-device"}

    jobs.remove_all()

    assert jobs.always_status() == jobs.AlwaysStatus(installed=False, running=False)
    assert list(jobs_macos.LAUNCH_AGENTS.iterdir()) == []


# ── the Agent Relay's job (ADR 0062, #1264)


RELAY = ["/ParentRecap/app/.venv/bin/python", "-m", "family_brief", "agent-relay"]


def test_the_relay_job_starts_now_at_each_login_and_again_after_any_exit_but_nothing_to_keep(
        harness, launchctl, tmp_path):
    jobs.install_relay(RELAY, tmp_path)

    plist = plistlib.loads((jobs_macos.LAUNCH_AGENTS / "com.parentrecap.agent-relay.plist")
                           .read_bytes())
    assert plist["ProgramArguments"] == RELAY  # no caffeinate: it never keeps the Mac awake
    assert plist["RunAtLoad"] is True
    assert plist["KeepAlive"] == {"SuccessfulExit": False} and jobs.RELAY_DONE == 0
    assert plist["Umask"] == 0o077
    assert plist["StandardErrorPath"] == str(tmp_path / "agent-relay-stderr.log")
    assert jobs.relay_status() == jobs.AlwaysStatus(installed=True, running=True)
    assert jobs.program(jobs.RELAY) == RELAY


def test_removing_the_relay_job_unloads_it_and_leaves_the_others_be(harness, launchctl, tmp_path):
    jobs.install(both(tmp_path))
    jobs.install_always(FOLLOW, tmp_path)
    jobs.install_relay(RELAY, tmp_path)
    assert jobs.installed() == {"daily", "weekend-events"}  # not an evening job

    jobs.remove_relay()

    assert jobs.relay_status() == jobs.AlwaysStatus(installed=False, running=False)
    assert ["launchctl", "unload", str(jobs_macos.LAUNCH_AGENTS / "com.parentrecap.agent-relay.plist")] \
        in launchctl.verbs("unload")
    assert jobs.always_status().running and jobs.installed() == {"daily", "weekend-events"}
    jobs.remove_relay()  # nothing left to remove


def test_the_evening_jobs_leave_the_relay_job_be_and_remove_all_takes_it(harness, launchctl,
                                                                         tmp_path):
    jobs.install_relay(RELAY, tmp_path)
    jobs.install(both(tmp_path)[:1])

    assert jobs.relay_status().running
    assert "com.parentrecap.agent-relay" in {j.system_name for j in jobs.found()}

    jobs.remove_all()

    assert jobs.relay_status() == jobs.AlwaysStatus(installed=False, running=False)
    assert list(jobs_macos.LAUNCH_AGENTS.iterdir()) == []


# ── starting a job by hand


def test_run_now_kickstarts_the_loaded_job(harness, launchctl, tmp_path):
    jobs.install(both(tmp_path))

    jobs.run_now(jobs.WEEKEND)

    assert launchctl.verbs("kickstart") == [
        ["launchctl", "kickstart", f"gui/{os.getuid()}/com.parentrecap.weekend-events"]]


def test_run_now_tells_a_job_not_loaded_from_one_already_running_or_refused(harness, launchctl,
                                                                            tmp_path):
    with pytest.raises(jobs.NotInstalled):
        jobs.run_now(jobs.DAILY)

    jobs.install(both(tmp_path)[:1])
    launchctl.running.add(jobs_macos.DAILY_LABEL)
    with pytest.raises(jobs.AlreadyRunning):
        jobs.run_now(jobs.DAILY)

    launchctl.running.clear()
    launchctl.kickstart_fails = True
    with pytest.raises(jobs.NotStarted, match="Kickstart failed: 5"):
        jobs.run_now(jobs.DAILY)
    assert len(launchctl.verbs("kickstart")) == 1


# ── one-off runs, which leave no job or output behind however they end


@pytest.fixture
def temp(monkeypatch, tmp_path) -> Path:
    folder = tmp_path / "tmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    monkeypatch.setattr("time.sleep", lambda _s: None)
    return folder


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_bg_stopped_by_a_signal_boots_out_its_job_and_removes_its_output(harness, launchctl, temp,
                                                                         sig):
    launchctl.on_print = lambda: os.kill(os.getpid(), sig)
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}

    with pytest.raises(SystemExit) as stopped:
        harness.cli("bg", "run", "--dry-run", "--lookback-hours", "72")

    assert stopped.value.code == 128 + sig
    assert [c[2] for c in launchctl.verbs("bootout")] == [
        f"gui/{os.getuid()}/com.parentrecap.bg.{os.getpid()}"]
    assert list(temp.iterdir()) == []  # the output log holds the preview Brief
    assert {s: signal.getsignal(s) for s in before} == before


def test_bg_boots_out_its_job_when_it_times_out(harness, launchctl, temp):
    assert harness.cli("bg", "--timeout", "0", "doctor") == jobs.TIMED_OUT

    [job] = launchctl.bootstrapped
    assert job["ProgramArguments"][-1] == "doctor"
    assert len(launchctl.verbs("bootout")) == 1
    assert list(temp.iterdir()) == []
