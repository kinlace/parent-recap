"""`parent-recap signup status`: every Hosted Household's status in one place, for the maintainers
on the server (`sudo admin households` runs it as the sign-up service's user). For each Household in
the store it runs `signup health` with the shared program (ADR 0035) as that Household's user,
through the household host, and prints one line: its user with the note its Invite Link carried,
the time its Brief comes (its config's, which `signup health` says, #780), when its last run
ended and how, how long it took and its peak memory, each of doctor's checks by its key with its
status, and a mark when the last run failed or is overdue. A Household whose last run or doctor
named a cause for what it couldn't read, such as the Finnish egress for Wilma not answering (ADR
0046), is marked too, with that cause on a line of its own. Then each open Invite Link, by its note,
with its seats used of its seats and when it expires (#864), never its code; the public one (#1176)
with how many signed up through it. The summary counts the Households of the sign-up's cap.
Last, when the server waits for a reboot to apply updates, it says so (#745). With `--evening DATE`,
as the nightly check runs it, each Household's lines are followed by one in a fixed form for a
script, which says how that day's evening run ended (`evening_line`, #1429).

`signup health` is the Household's side: it reads its own last-run.json and state.json, runs
doctor's checks without the model's test call (which spends the Household's budget), and prints
one line of JSON with only times, exit codes, durations, peak memory, check keys and statuses,
the Brief's outcome and cause keys.
Doctor's words name the Recipients and the Kids, so none of them is sent; and the maintainers'
side takes from that line only what has those shapes, so no message text, subject, address or
Kid's name can reach its output whatever a Household's files hold.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .. import last_run, ops, wilma_egress
from ..config import Config
from ..state import State
from .host import PROGRAM, HostError, HouseholdHost
from .invites import CAP, HouseholdRecord, Invite, Store, setting
from .server import _last_json

HEALTH_SECONDS = 300  # doctor signs in to Wilma and downloads each MyClub calendar
# A run that started at its time is given this long to end before it counts as overdue.
GRACE = timedelta(hours=1)
LEVELS = {ops.OK: "ok", ops.WARN: "warn", ops.FAIL: "fail"}
MARKS = {"ok": "✅", "warn": "⚠️", "fail": "❌"}
KEY = re.compile(r"[a-z][a-z0-9-]{0,39}")  # a doctor check's key
# Its evening time, HH:MM; ops/gateway/admin keeps its own copy, as it can't import this.
EVENING = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
# Exists when a reboot is needed after updates, per Ubuntu's Server documentation:
# https://ubuntu.com/server/docs/how-to/software/upgrade-your-release/
REBOOT_REQUIRED = Path("/run/reboot-required")
# Begins with no mark, so it isn't read as a Household's line (`admin check`, ops/gateway/admin).
REBOOT_PENDING = "Reboot pending: the server waits for a reboot to apply updates"
# What each cause key a Household's side gives means, as the maintainers read it; any other key is
# left out.
CAUSES = {wilma_egress.CAUSE: f"wilma: {wilma_egress.UNREACHABLE}"}
# The evening slots, and so the day an evening line is about, are Helsinki's.
HELSINKI = ZoneInfo("Europe/Helsinki")
# How the Demo Household is named, without a mark, so it isn't read as a Household's line (`admin
# check`, ops/gateway/admin) and isn't counted.
DEMO_LINE = "— {user} (Demo Household)  made-up data, not checked or counted"


# ---------------------------------------------------------------- the Household's side

def cmd_health(args: argparse.Namespace) -> int:
    config = Path(os.path.expanduser(args.config or "~/.family/config.yaml"))
    print(json.dumps(health(config, datetime.now(timezone.utc))))
    return 0


def health(config: Path, now: datetime) -> dict[str, Any]:
    checks = [[c.key, LEVELS[c.status]] for c in ops.health_checks(str(config), skip_llm=True)]
    try:
        cfg = Config.load(config)
    except Exception:  # noqa: BLE001 - doctor's config check says it failed
        return {"checks": checks}
    last = last_run.read(cfg)
    state = State(cfg.resolved_state_path())
    # The last run's, and doctor's just now.
    causes = list(dict.fromkeys([*(last.causes if last else ()), *wilma_egress.causes()]))
    # Before this version noted how a run ended, only when it last got to its end.
    since = last.at if last else state.last_run_at or state.scheduled_at
    return {"last_run": last.at.isoformat() if last else None,
            "exit": last.exit if last else None,
            "seconds": last.seconds if last else None,
            "peak_mb": last.peak_mb if last else None,
            "overdue": overdue(since, cfg.schedule.daily_hour, cfg.schedule.daily_minute,
                               cfg.timezone, now),
            # Its own time, which its timer follows, in its timezone: households.json's is only
            # the slot the sign-up handed out (#780).
            "evening": f"{cfg.schedule.daily_hour:02d}:{cfg.schedule.daily_minute:02d}",
            "checks": checks,
            "delivered": delivered.isoformat() if (delivered := state.last_delivered()) else None,
            **({"brief": last.report["brief"]} if last and "brief" in last.report else {}),
            **({"unreadable": True} if last_run.unreadable(cfg) else {}),
            **({"causes": causes} if causes else {})}


def overdue(since: datetime | None, hour: int, minute: int, zone: str, now: datetime) -> bool:
    """Whether no run has ended since the latest evening run that should have by `now`: the
    latest time the evening job started, in the Household's timezone, more than GRACE ago."""
    local = now.astimezone(ZoneInfo(zone))
    due = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if due + GRACE > local:
        due -= timedelta(days=1)
    return since is None or since < due


# ---------------------------------------------------------------- the maintainers' side

@dataclass(frozen=True)
class Status:
    user: str
    evening: str
    last_run: datetime | None = None
    exit: int | None = None
    overdue: bool = False
    checks: dict[str, str] = field(default_factory=dict)  # each key's worst status, in order
    seconds: int | None = None  # how long the last run took
    peak_mb: int | None = None  # and the most memory it used
    unknown: str | None = None  # why the Household's status couldn't be read
    note: str = ""  # the maintainers' note its Invite Link carried
    causes: tuple[str, ...] = ()  # the keys in CAUSES it named for what it couldn't read
    # The last run's Brief as its Run Report has it: its outcome and, when it failed, the cause.
    brief: dict[str, str] = field(default_factory=dict)
    delivered: datetime | None = None  # when a Brief last reached a Recipient, by any run
    unreadable: bool = False  # it answered, but couldn't say how or whether its last run ended

    @property
    def failed(self) -> bool:
        return self.exit not in (None, 0)


def status(host: HouseholdHost, household: HouseholdRecord) -> Status:
    try:
        code, out = host.run_as(household.user, [PROGRAM, "signup", "health"], "",
                                HEALTH_SECONDS)
    except HostError as e:
        return Status(household.user, household.evening, unknown=str(e), note=household.note)
    # Its output isn't quoted: doctor's log lines can name a Recipient or a Kid.
    said = _last_json(out)
    if code != 0 or "checks" not in said:
        return Status(household.user, household.evening,
                      unknown=f"signup health ended with {code} and said no status (a program "
                              "older than this command?)", note=household.note)
    # A program from before it said the time, or a config that won't load, says none: then the
    # slot households.json noted at sign-up.
    evening = said.get("evening")
    if not (isinstance(evening, str) and EVENING.fullmatch(evening)):
        evening = household.evening
    return Status(household.user, evening, last_run=_time(said.get("last_run")),
                  exit=last_run.number(said.get("exit")), overdue=said.get("overdue") is True,
                  checks=_checks(said["checks"]), seconds=last_run.number(said.get("seconds")),
                  peak_mb=last_run.number(said.get("peak_mb")), note=household.note,
                  causes=tuple(c for c in last_run.causes(said.get("causes")) if c in CAUSES),
                  brief=last_run.brief(said.get("brief")), delivered=_time(said.get("delivered")),
                  # A config that won't load says nothing of the last run.
                  unreadable="last_run" not in said or said.get("unreadable") is True)


def _time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _checks(given: Any) -> dict[str, str]:
    order = list(MARKS)
    worst: dict[str, str] = {}
    for item in given if isinstance(given, list) else []:
        if not (isinstance(item, list) and len(item) == 2):
            continue
        key, level = item
        if isinstance(key, str) and KEY.fullmatch(key) and level in MARKS:
            if order.index(level) >= order.index(worst.get(key, "ok")):
                worst[key] = level
    return worst


def line(s: Status) -> str:
    who = f"{s.user} ({s.note})" if s.note else s.user
    if s.unknown:
        return f"❓ {who}  {s.evening}  status unknown: {s.unknown}"
    mark = MARKS["fail" if s.failed else "warn" if s.overdue or s.causes else "ok"]
    if s.last_run is None:
        run = "no run yet"
    else:
        run = f"last run {s.last_run:%Y-%m-%d %H:%M} UTC, " + (
            f"failed (exit {s.exit})" if s.failed else "ok" if s.exit == 0 else "outcome unknown")
        # A run noted before these were, or on a platform without its peak, says less.
        run += "".join(f", {n} {unit}" for n, unit in ((s.seconds, "s"), (s.peak_mb, "MB"))
                       if n is not None)
    doctor = "  ".join(f"{MARKS[level]} {key}" for key, level in s.checks.items())
    return (f"{mark} {who}  {s.evening}  {run}" + (", overdue" if s.overdue else "")
            + f"\n   doctor: {doctor or '(no checks)'}"
            + "".join(f"\n   cause: {CAUSES[c]}" for c in s.causes))


def evening_line(s: Status, day: date) -> str:
    """How a Household's evening run of `day` ended, for a script to read: its user and fixed
    words only, never its note. ops/gateway/admin logs only a line of this form (EVENING_LINE), and
    ops/gateway/README.md ("The nightly check") says what each word means."""
    outcome, cause = _evening(s, day)
    return (f"household-day date={day.isoformat()} household={s.user} outcome={outcome}"
            + (f" cause={cause}" if cause else ""))


def _evening(s: Status, day: date) -> tuple[str, str | None]:
    if s.unknown or not EVENING.fullmatch(s.evening):
        return "unknown", None
    due = datetime.combine(day, time.fromisoformat(s.evening), HELSINKI)
    # Before the last run's report: a second run that evening, such as a deploy's check, replaces
    # it, and has nothing left to tell.
    if s.delivered and s.delivered >= due and s.delivered.astimezone(HELSINKI).date() == day:
        return "sent", None
    if s.unreadable:
        return "unknown", None
    # A run that ended before the day's time, such as a deploy's check in the morning, isn't the
    # evening's. A first Brief sent after that time is the day's (#1410).
    if s.last_run is None or s.last_run < due:
        return "no-run", None
    if s.last_run.astimezone(HELSINKI).date() > day:
        return "unknown", None  # a later run's report has replaced that evening's
    outcome = s.brief.get("outcome")
    # Also when the run failed at a later step, and the short Brief on Sources that keep failing,
    # which `delivered` doesn't count.
    if outcome == "sent":
        return "sent", None
    if outcome == "failed" or s.failed:
        return "failed", s.brief.get("cause", last_run.UNKNOWN)
    return outcome or "unknown", None  # none: a report from before it held the Brief's outcome


def report(store: Store, host: HouseholdHost,
           reboot_required: Path = REBOOT_REQUIRED, now: datetime | None = None,
           cap: int = CAP, evening: date | None = None) -> int:
    """Prints each Household's status as it's read, with its `evening_line` of the day `evening`
    when one is given, then how many of the `cap` there are, then the open Invite Links, then
    whether the server waits for a reboot; 1 when any Household is marked or unknown."""
    code = _households(store, host, cap, evening)
    links = store.invites(now or datetime.now(timezone.utc))
    if links:
        # Begins with no mark, so it isn't read as a Household's line (`admin check`).
        print("\nOpen Invite Links:\n" + "\n".join(invite_line(i) for i in links))
    if reboot_required.exists():
        print(f"\n{REBOOT_PENDING}")
    return code


def invite_line(invite: Invite) -> str:
    """An open Invite Link as the maintainers tell it apart: its note, not its code, which
    signs a Household up."""
    if invite.public:
        return (f"- {invite.note or '(no note)'}: the public link, {invite.used} signed up, "
                "no expiry")
    seats = "seat" if invite.seats == 1 else "seats"
    return (f"- {invite.note or '(no note)'}: {invite.used} of {invite.seats} {seats} used, "
            f"until {invite.expires.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC")


def _households(store: Store, host: HouseholdHost, cap: int, evening: date | None) -> int:
    listed = store.households()
    households = [h for h in listed if not h.demo]
    # The Demo Household reads no Source and runs no evening run: named, but neither checked nor
    # counted, so it never marks the nightly check or holds up a deploy (#1155).
    for demo in (h for h in listed if h.demo):
        print(DEMO_LINE.format(user=demo.user), flush=True)
    if not households:
        print("No Hosted Households yet.")
        return 0
    found = []
    for household in households:
        s = status(host, household)
        found.append(s)
        print(line(s), flush=True)
        if evening:
            print(evening_line(s, evening), flush=True)
    failed = sum(s.failed for s in found if not s.unknown)
    late = sum(s.overdue for s in found if not s.unknown)
    unknown = sum(bool(s.unknown) for s in found)
    caused = sum(bool(s.causes) for s in found if not s.unknown)
    print(f"\n{len(found)} of {cap} Households: {failed} failed, {late} overdue, {unknown} unknown"
          + (f", {caused} with a cause named" if caused else ""))
    return 1 if failed or late or unknown or caused else 0


def cmd_status(args: argparse.Namespace) -> int:
    from . import store
    from .host_linux import LinuxHost
    # Only commands run as the Households: the gateway's admin login isn't needed.
    cap = args.cap if args.cap is not None else setting(os.environ, "HOSTED_CAP", CAP)
    return report(store(), LinuxHost("", ""), cap=cap, evening=args.evening)
