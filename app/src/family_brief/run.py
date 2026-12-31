"""The evening run: it reads the Sources, has the model write the Brief, writes the calendar, sends
each Recipient their version and archives the night, reaching outside the program through `IO`.
What the Brief says is render.py's, and whether tonight sends one and leaves a trace is plan()'s."""
from __future__ import annotations

import json
import logging
import math
import time
import traceback
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Literal
from zoneinfo import ZoneInfo

from . import (ai_filter, gateway, held_back, languages, last_run, llm, personal_notes, private_files, recent_weeks, reminders,
               render, run_report, school_hours, slept, week_ahead, wilma_egress)
from . import sources as source_registry
from .actions import archive, calendar as calendar_action, email as email_action, imessage
from .brief import Brief, EarlierBrief, RunNotes
from .brief_text import MAINTAINERS, BriefText, Language
from .collectors.base import CalendarEvent, Message
from .config import Config
from .llm import retry
from .state import State
from .system import profile
from .summarize import extract_calendar_events, for_the_ai, household_names, placeholders_for, summarize
from .translate import per_language, translate

if TYPE_CHECKING:
    from .update import BriefNote

log = logging.getLogger("family_brief")


@dataclass(frozen=True)
class Options:
    """How `parent-recap run` was asked to run. A preview is a dry run that prints, for the setup
    page, how far it is and then the first Recipient's email. A first Brief, the hosted sign-up's,
    is made even on a quiet night, as a preview is, and sent to every Recipient."""
    dry_run: bool = False
    preview: bool = False
    first: bool = False
    sources: list[str] | None = None  # the connected ones when None
    lookback_hours: int | None = None  # each Source's own, caught up, when None
    if_missed: bool = False
    # Started by the system's scheduler (jobs.SCHEDULED), not by hand: a start well after the
    # Brief's time catches up a missed evening, and only within CATCH_UP_LIMIT (#894).
    scheduled: bool = False
    # The demo's Brief (#1029, demo/), which says it is one and nothing about the program's update.
    demo: bool = False


@dataclass(frozen=True)
class IO:
    """The ports the evening run reaches the world through, other than the Sources and the model:
    the mailer, iMessage, Google Calendar, the archive, the state and the network it waits for.
    `real()` gives the program's own."""
    send_mail: Callable[[Config, render.Mail], None]  # by the config's sender
    send_imessage: Callable[[list[str], str], None]
    calendar_ready: Callable[[], bool]
    # Every event of the next N days, and Parent Recap's own of the next M days.
    upcoming_events: Callable[[Config, int, int], list[dict]]
    create_events: Callable[[Config, State, list[CalendarEvent], list[dict]], None]
    remove_events: Callable[[Config, list[str]], list[str]]
    recent_points: Callable[[Config, str], list[EarlierBrief]]
    earlier_nights: Callable[[Config, str], list[week_ahead.EarlierNight]]  # for the Week Ahead
    write_archive: Callable[[Config, str, list[Message], Brief, RunNotes, list[dict], bool], Path]
    write_settled: Callable[[Config, str, list[reminders.Settled]], None]
    load_state: Callable[[Path], State]
    wait_for_network: Callable[[str], None]

    @classmethod
    def real(cls) -> IO:
        return cls(
            send_mail=lambda cfg, m: email_action.send(cfg, subject=m.subject, body_text=m.text,
                                                       body_html=m.html, to_addrs=m.to,
                                                       attachments=m.attachments),
            send_imessage=imessage.send,
            calendar_ready=calendar_action.is_configured,
            upcoming_events=calendar_action.get_upcoming_events,
            create_events=calendar_action.create_events,
            remove_events=calendar_action.remove_events,
            recent_points=archive.recent_points,
            earlier_nights=archive.earlier_nights,
            write_archive=archive.write,
            write_settled=archive.write_settled,
            load_state=State,
            wait_for_network=lambda host: wait_for_network(probe_host=host),
        )


# ── What tonight does

@dataclass(frozen=True)
class Plan:
    """How tonight's run ends: with no Brief (a quiet night), with the short Brief that says no
    Source could be read, or on an otherwise quiet night that one keeps failing, or with the Brief.
    Only a run that `sends` mails and iMessages, archives the night and saves the state; a dry run
    leaves no trace. A preview `shows` the setup page the Brief and sends nothing."""
    ending: Literal["quiet", "nothing_read", "still_failing", "brief"]
    sends: bool
    shows: bool = False


def plan(options: Options, *, anything_new: bool, nothing_could_be_read: bool,
         failing_to_tell: bool = False, nothing_to_show: bool | None = None) -> Plan:
    """What tonight does, from what was read (`anything_new`: Messages, events, or Action Items due
    soon), whether a quiet night has a Source that keeps failing to tell about (`failing_to_tell`,
    #1343) and, once the model has written the Brief, whether it has `nothing_to_show`."""
    if options.preview:
        # A preview shows a quiet night's Brief too, so the family sees what one looks like.
        return Plan("brief", sends=False, shows=True)
    if options.first:
        # So does a first Brief, which the family is told has been sent.
        return Plan("brief", sends=not options.dry_run)
    sends = not options.dry_run
    # Silence would look like a night with no news, so the parents hear what couldn't be read.
    quiet = Plan("still_failing" if failing_to_tell else "quiet", sends)
    if not anything_new:
        return Plan("nothing_read", sends) if nothing_could_be_read else quiet
    # A night the model finds nothing worth saying about, such as an ordinary timetable alone, is
    # as quiet as one with nothing new (#385). When nothing could be read, the Brief's notes say so.
    if nothing_to_show and not nothing_could_be_read:
        return quiet
    return Plan("brief", sends)


# ── Reading the Sources

def _all_kid_terms(cfg: Config) -> list[str]:
    terms: list[str] = []
    for k in cfg.kids:
        terms.extend(k.match_terms())
    return terms


class _CollectorErrors(logging.Handler):
    """Remembers the first error each collector logs, so the brief can say what it missed.
    Collectors often log and return nothing rather than raise (e.g. MyClub's feed)."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.first: dict[str, str] = {}

    def emit(self, record: logging.LogRecord) -> None:
        self.first.setdefault(_source_of(record.name), record.getMessage())


# Where collectors log: in `collectors`, one module per Source named after it, and in a Source's
# own folder, `sources/<group>/<name>` (ADR 0051), named after the folder.
COLLECTOR_LOGS = ("family_brief.collectors", "family_brief.sources")


def _source_of(logger: str) -> str:
    """The Source whose collector logs as `logger`."""
    parts = logger.split(".")
    if parts[:2] == ["family_brief", "sources"]:  # a Source's folder, or the registry: no Source
        return parts[3] if len(parts) > 3 else logger
    return parts[-1]


def collect(cfg: Config, state: State, sources: list[str],
            coverage: dict[str, dict] | None = None,
            reading: Callable[[str], None] | None = None,
            refresh: bool = False) -> tuple[list[Message], list[CalendarEvent]]:
    """Run each collector, isolating failures. If `coverage` is given, it is filled with
    {source: {"count": n, "error": first error or None}} for the brief's coverage line, and for a
    Source that counts its events, "messages" when it had Messages too.
    `reading` is told each Source as its collector starts. With `refresh`, as the Agent Connector
    reads a Source again: by its record's `refresh` where it has one (ADR 0055)."""
    kid_terms = _all_kid_terms(cfg)
    messages: list[Message] = []
    direct_events: list[CalendarEvent] = []
    errors = _CollectorErrors()
    collectors_logs = [logging.getLogger(name) for name in COLLECTOR_LOGS]
    for collectors_log in collectors_logs:
        collectors_log.addHandler(errors)
    try:
        for record in source_registry.ALL:
            source = record.name
            if source not in sources:
                continue
            if reading:
                reading(source)
            count, messages_too, error = 0, 0, None
            try:
                read = (record.refresh or record.collect) if refresh else record.collect
                got = read(cfg, state, kid_terms)
                log.info("%s: collected %d messages, %d events", source, len(got.messages), len(got.events))
                messages.extend(got.messages)
                # A feed gives UTC; the Brief and the model's already-queued list use local time.
                direct_events.extend(e.in_zone(cfg.timezone) for e in got.events)
                count = len(got.events if record.counts_events else got.messages)
                # A Source that counts its events and has Messages too, such as eVaka's daycare's.
                messages_too = len(got.messages) if record.counts_events else 0
            except Exception as e:
                log.error("%s collector failed: %s\n%s", source, e, traceback.format_exc())
                error = str(e)
                # Its result is dropped, so the Messages it read before failing must stay unseen.
                state.forget_new_seen_messages(source)
            if coverage is not None:
                coverage[source] = {"count": count, "error": error or errors.first.get(source)}
                if messages_too:
                    coverage[source]["messages"] = messages_too
    finally:
        for collectors_log in collectors_logs:
            collectors_log.removeHandler(errors)
    return messages, direct_events


MAX_CATCH_UP_HOURS = 7 * 24


def _behind(coverage: dict[str, dict]) -> list[str]:
    """The Sources tonight's run didn't fully read, whose Messages may still be waiting: one that
    failed, or a Linked Device a day without a connection, whose groups' Messages come when it
    connects again (#1139)."""
    return [source for source, c in coverage.items() if c["error"] or c.get("not_connected_since")]


def _windows(cfg: Config) -> list[tuple[str, source_registry.Window]]:
    """Each Source that reads back a number of hours, by name, with the config section that says
    how many."""
    return [(s.name, s.lookback(cfg)) for s in source_registry.ALL if s.lookback]


def catch_up_lookback(cfg: Config, state: State) -> None:
    """After undelivered nights, or nights a Source failed, widen each Source's lookback to reach
    back to the last run that was caught up for it, so its Messages fall inside the window again.
    Capped at a week."""
    for source, source_cfg in _windows(cfg):
        caught_up_at = state.caught_up_at(source)
        if caught_up_at is None:
            continue
        gap = (datetime.now(timezone.utc) - caught_up_at).total_seconds() / 3600
        hours = min(math.ceil(gap) + 2, MAX_CATCH_UP_HOURS)  # same 2h slack as the 26h default
        if hours > source_cfg.lookback_hours:
            source_cfg.lookback_hours = hours
            log.info("%s lookback widened to %d hours to cover undelivered nights", source, hours)


def _read_back_to(cfg: Config, read: _Read) -> dict[str, datetime]:
    """How far back tonight's run read each Source that gave it Messages, of those that read back a
    number of hours."""
    gave = {m.source for m in read.messages}
    started = read.started.astimezone(timezone.utc)
    return {source: started - timedelta(hours=source_cfg.lookback_hours)
            for source, source_cfg in _windows(cfg) if source in gave}


NETWORK_WAIT = 5 * 60  # a Mac's Wi-Fi can take minutes to come back after a wake (#1207)


def wait_for_network(timeout_seconds: int = NETWORK_WAIT, probe_host: str = "api.anthropic.com") -> None:
    """Block until DNS+TCP to a key host works, at most `timeout_seconds`. Catches the
    wake-from-sleep case where launchd fires before Wi-Fi has reconnected: every networked
    Source read then fails. With no network at all, the Brief comes that much later."""
    import socket
    deadline = time.time() + timeout_seconds
    delay = 1
    while time.time() < deadline:
        try:
            socket.create_connection((probe_host, 443), timeout=3).close()
            return
        except OSError as e:
            log.info("Network not ready (%s); retry in %ds", e.__class__.__name__, delay)
            time.sleep(delay)
            delay = min(delay * 2, 8)
    log.warning("Network probe to %s never succeeded within %ds — proceeding anyway",
                probe_host, timeout_seconds)


def _nothing_could_be_read(cfg: Config, coverage: dict[str, dict]) -> bool:
    """Whether every Source was tried tonight and failed. A run of some Sources by hand didn't try
    the others, so it can't say."""
    return set(cfg.default_sources()) <= set(coverage) and all(c["error"] for c in coverage.values())


@dataclass
class _Read:
    """What tonight's run read: the Sources' Messages and events, whether one of those events is
    tomorrow and not told today already, what each Source gave (`coverage`), and the earlier
    Briefs' points, some perhaps due soon. `started` is when the run started, in the Household's
    zone: the Brief is for that evening even when a computer that slept finishes it the next day
    (#887)."""
    started: datetime
    messages: list[Message]
    direct_events: list[CalendarEvent]
    coverage: dict[str, dict]
    earlier: list[EarlierBrief]
    re_reminder: bool   # an earlier to-do tonight's Brief re-reminds (#1051, #1054)
    event_tomorrow: bool
    # On a Sunday, the coming Monday to Friday and the earlier evenings the Week Ahead is made from
    # (ADR 0053), and the week as known before tonight's Brief is written.
    week_days: list[date] = field(default_factory=list)
    week_nights: list[week_ahead.EarlierNight] = field(default_factory=list)
    week: list[week_ahead.WeekItem] = field(default_factory=list)

    @property
    def today(self) -> str:
        return self.started.strftime("%Y-%m-%d")

    @property
    def anything_new(self) -> bool:
        # A Sunday whose week has something sends its Brief, though nothing else is new.
        return bool(self.messages or self.direct_events or self.re_reminder or self.week)


def _read(cfg: Config, options: Options, io: IO, state: State, started: datetime) -> _Read:
    sources = options.sources or cfg.default_sources()
    log.info("Running collectors: %s (dry_run=%s)", sources, options.dry_run or options.preview)
    io.wait_for_network(llm.backend(cfg).probe_host)
    coverage: dict[str, dict] = {}
    if options.preview:
        _preview_step("reading", sources=[s.name for s in source_registry.ALL if s.name in sources])
    messages, direct_events = collect(
        cfg, state, sources, coverage,
        reading=(lambda source: _preview_step("reading", source=source)) if options.preview else None)
    # A Source the Household set up but that can't be read, such as a Linked Device that needs a
    # new pairing, is in the coverage line as one that failed, unless the run asked for others.
    for source, why in ({} if options.sources else source_registry.unread(cfg, state)).items():
        log.warning("%s not read: %s", source, why.reason)
        since = why.since.astimezone(ZoneInfo(cfg.timezone)).isoformat() if why.since else None
        coverage[source] = {"count": 0, "error": why.reason, "since": since}
    _not_connected(cfg, coverage)
    today = started.strftime("%Y-%m-%d")
    earlier = io.recent_points(cfg, today)
    # What today's Brief told already: a sign-up's first Brief may come minutes before that day's
    # evening run, which would send tomorrow's events and the week again as a second Brief (#1410).
    told = state.told_on(started.date()) if not options.first and not options.dry_run else None
    read = _Read(started, messages, direct_events, coverage, earlier,
                 archive.has_re_reminder(earlier, today, cfg.re_reminders),
                 bool(_tomorrows(direct_events, started) - (told or set())))
    read.week_days = week_ahead.week_after(started.date()) if told is None else []
    if read.week_days:
        read.week_nights = io.earlier_nights(cfg, today)
        read.week = _week(cfg, read, Brief(), [])
    return read


def _tomorrows(events: list[CalendarEvent], started: datetime) -> set[str]:
    """The hashes of the Sources' `events` on the day after the run `started`."""
    tomorrow = started.date() + timedelta(days=1)
    return {calendar_action.event_hash(e) for e in events if e.start.date() == tomorrow}


def _not_connected(cfg: Config, coverage: dict[str, dict]) -> None:
    """Marks WhatsApp's coverage with when its Linked Device last connected, in the Household's
    time, once it has been a day without a connection, so the Brief says it may miss the groups'
    messages (#1139). Not an error: the Source was read, and the Run Report keeps its count."""
    c = coverage.get("whatsapp")
    if c is None or c["error"]:
        return
    from .collectors import whatsapp
    if since := whatsapp.not_connected_since(cfg, datetime.now(timezone.utc)):
        c["not_connected_since"] = since.astimezone(ZoneInfo(cfg.timezone)).isoformat()


def _listed(cfg: Config, events: list[CalendarEvent]) -> list[CalendarEvent]:
    """The Sources' events a Brief lists when they are new: in ics mode only those of a Source the
    .ics takes (MyClub's only when asked for), in google mode all of them."""
    if cfg.google_calendar.mode == "google":
        return events
    return [e for e in events if (source := source_registry.named(e.source)) is None or source.in_ics(cfg)]


def _week(cfg: Config, read: _Read, brief: Brief, model_events: list[CalendarEvent]) -> list[week_ahead.WeekItem]:
    """The Week Ahead from tonight's Sources' events, tonight's `brief` and its `model_events`, and
    the earlier evenings' Briefs (ADR 0053). No model call."""
    t = languages.text(cfg, cfg.brief_language())
    called = reminders.caller(cfg, t)
    nights = [replace(n, brief=reminders.without(n.brief, brief.settled, t, called)) for n in read.week_nights]
    return week_ahead.household_items(cfg, read.week_days, _listed(cfg, read.direct_events), brief,
                                      model_events, nights)


# ── Writing the Brief

# How long `run --preview` tries a busy model for: the setup page gives up on the whole preview
# after 15 minutes (setup_server.Timeouts.brief), reading the Sources included.
PREVIEW_BUDGET = 10 * 60


def _fallback_brief(messages: list[Message], err: str, t: BriefText, cfg: Config, slept: bool = False) -> Brief:
    """Rule-based digest when the LLM call fails. Never leaks the raw error to iMessage. After the
    computer `slept` during the run, it says the model failed after it woke."""
    # Group by (kid_hint or 'unknown', source)
    buckets: dict[tuple[str, str], list[Message]] = {}
    for m in messages:
        key = (cfg.kid_called(m.kid_hint) or t.unsorted, m.source)
        buckets.setdefault(key, []).append(m)

    # A Gateway Key out of credit for the day is no fault to look into: it says so, and when it ends.
    if cfg.hosted:  # it can't open the archive, nor does the server sleep (#1367)
        header, spent, more = t.hosted_fallback_header, t.hosted_fallback_spent, t.hosted_fallback_more
    else:
        header = t.fallback_slept if slept else t.fallback_header
        spent, more = t.fallback_spent, t.fallback_more
    lines = [(spent if gateway.spent(err) else header).format(address=MAINTAINERS), ""]
    for (kid, source), msgs in sorted(buckets.items()):
        lines.append(f"**{kid} · {source}**{t.fallback_count.format(count=t.messages(len(msgs)))}")
        for m in msgs[:15]:
            at = m.timestamp.astimezone()
            ts = t.message_time.format(month=at.month, day=at.day, hour=at.hour, minute=at.minute)
            who = m.sender or m.chat_name or ""
            subj = (m.subject or m.body.replace("\n", " "))[:60]
            lines.append(f"  • {ts} {who}: {subj}")
        if len(msgs) > 15:
            lines.append(more.format(n=len(msgs) - 15, source=render.source_name(source, t)))
        lines.append("")
    return Brief(digest="\n".join(lines))


def _held_back(held: list[Message]) -> list[render.HeldBack]:
    """Tonight's Held-back Messages as the Brief lists them, each with the link and the group its
    Source's record gives. With no record, by sender and subject and with no link."""
    out = []
    for m in held:
        source = source_registry.named(m.source)
        group = source.group if source else None
        out.append(render.HeldBack(m.source, held_back.sender_name(m.sender), group(m) if group else m.subject,
                                   held_back.link(m), group_first=bool(group)))
    return out


def _ics_candidates(cfg: Config, state: State, events: list) -> list:
    """Events that would go into tonight's .ics attachment: those of a Source whose record lets
    them in (MyClub's only when asked for), and those the model found in the messages."""
    return [e for e in events
            if ((source := source_registry.named(e.source)) is None or source.in_ics(cfg))
            and not calendar_action.already_created(state, e)]


def _new_events(cfg: Config, state: State, events: list[CalendarEvent]) -> list[CalendarEvent]:
    """The Sources' events the Brief lists as new tonight: those not yet written, and in ics mode
    only those of a Source the .ics takes."""
    if cfg.google_calendar.mode == "ics":
        return _ics_candidates(cfg, state, events)
    return [e for e in events if not calendar_action.already_created(state, e)]


def _as_created(events: list) -> list[dict]:
    """Events the Brief lists without a Google write, shaped like `create_events` results."""
    return [{"title": e.title, "start": e.start_iso(), "kid": e.kid, "location": e.location,
             "description": e.description, "source": e.source, "external_id": e.external_id} for e in events]


@dataclass
class _Calendar:
    """Tonight's events as the Brief lists them, those attached as .ics, and why Google Calendar
    did not take them."""
    created: list[dict] = field(default_factory=list)
    ics_events: list[CalendarEvent] = field(default_factory=list)
    problem: render.CalendarProblem | None = None
    # The ids of the events Parent Recap added that tonight's Messages move or cancel but which
    # weren't moved or removed (#1316).
    left: list[str] = field(default_factory=list)


def _write_calendar(cfg: Config, io: IO, state: State, events: list[CalendarEvent], sends: bool,
                    google_ready: bool, cancelled: list[str]) -> _Calendar:
    """Tonight's events written as the calendar mode says, and in google mode the events Parent
    Recap added that tonight's Messages cancel (`cancelled`, their Google ids) removed (ADR 0064).
    The events it should have moved or removed but didn't are `left` (#1316)."""
    mode = cfg.google_calendar.mode
    out = _Calendar()
    removed: list[str] = []
    if not sends:
        preview = _ics_candidates(cfg, state, events) if mode == "ics" else events
        log.info("DRY-RUN: calendar mode=%s, %d candidate events, %d to remove", mode, len(preview),
                 len(cancelled) if mode == "google" else 0)
        out.created = _as_created(preview)
    elif mode == "google":
        if not google_ready:
            out.problem = ("not_authorized", "")
        else:
            try:
                io.create_events(cfg, state, events, out.created)
            except Exception as e:
                log.error("Calendar write failed: %s\n%s", e, traceback.format_exc())
                msg = str(e)
                if "invalid_grant" in msg or "expired" in msg or "revoked" in msg:
                    out.problem = ("expired", "")
                else:
                    out.problem = ("write_failed", msg[:120].rstrip('.。 '))
            if not out.problem:
                try:
                    removed = io.remove_events(cfg, cancelled)
                except Exception as e:  # noqa: BLE001 - the cancelled events stay, as before
                    log.error("Removing the cancelled events failed: %s", e)
        if out.problem:
            # Nothing is lost when Google fails: tonight's events go out as .ics instead. Events
            # written before a mid-loop failure are already in state, so the filter drops them
            # from the .ics; they stay listed with their Google links.
            out.ics_events = _ics_candidates(cfg, state, events)
            out.created = out.created + _as_created(out.ics_events)
        # A moved event is in the state under the id of the one it replaces; any other stays.
        out.left = [ev.replaces for ev in events if ev.replaces
                    and state.created_event_id(calendar_action.event_hash(ev)) != ev.replaces]
        out.left += [event_id for event_id in cancelled if event_id not in removed]
    elif mode == "ics":
        out.ics_events = _ics_candidates(cfg, state, events)
        out.created = _as_created(out.ics_events)
    # A Source's events carry the Kid's configured name, which their calendar identity keeps.
    out.created = [{**c, "kid": cfg.kid_called(c.get("kid"))} for c in out.created]
    return out


def _left(upcoming: list[dict], ids: list[str]) -> list[dict]:
    """The events of tonight's calendar snapshot with these `ids`, each once, in the snapshot's order."""
    return [ev for ev in upcoming if ev.get("id") in ids]


@dataclass
class _Written:
    """Tonight's Brief as the model wrote it, with what the run needs to send and archive it."""
    night: render.Night
    notes: RunNotes
    for_ai: list[Message]
    held: list[Message]
    model_events: list[CalendarEvent]
    placeholders: ai_filter.Placeholders | None
    asked_model: bool = False


def _write(cfg: Config, options: Options, io: IO, state: State, read: _Read, sends: bool,
           watch: slept.Watch, caught_up: bool) -> _Written:
    """Tonight's Brief. When the computer slept since the run started (`watch`), the Brief says it
    was finished late; the hosted server doesn't sleep, and its families have no computer to close.
    A Brief that catches up a missed evening (`caught_up`) says so too (#894)."""
    if sends:  # a dry run leaves no trace, so it uses what is already there
        languages.prepare_each(cfg, cfg.brief_languages())
    t = languages.text(cfg, cfg.brief_language())
    google_ready = cfg.google_calendar.mode == "google" and io.calendar_ready()

    # Existing Google Calendar events give the LLM context to avoid duplicates (google mode only).
    upcoming: list[dict] = []
    if google_ready:
        try:
            upcoming = io.upcoming_events(cfg, cfg.google_calendar.lookahead_days_context,
                                          calendar_action.OWN_EVENTS_AHEAD_DAYS)
        except Exception as e:
            log.warning("Failed to fetch upcoming events (continuing): %s", e)

    # Tonight's placeholders while the AI filter is on: the Brief's call and each translation share
    # them, so a value has the same placeholder in every prompt (ADR 0013).
    placeholders = placeholders_for(cfg)
    # Messages that look sensitive reach no model call: the Brief lists them itself (ADR 0013).
    for_ai, held = for_the_ai(cfg, read.messages)
    # Only the model tells a Source's event on the evening before it (#696), so tomorrow's asks it,
    # and one a parent must plan for when it's first listed (#777), so a new one does too.
    asks_model = bool(for_ai or read.re_reminder or read.event_tomorrow or _new_events(cfg, state, read.direct_events))
    if asks_model:
        if options.preview:
            _preview_step("writing")
        try:
            # Pass direct_events so the LLM doesn't duplicate them into calendar_events.
            already_captured = [e.to_dict() for e in read.direct_events]
            brief, notes = summarize(cfg, for_ai, upcoming, already_captured, read.earlier,
                                     budget=PREVIEW_BUDGET if options.preview else llm.CALL_BUDGET,
                                     placeholders=placeholders, now=read.started)
        except Exception as e:
            log.error("Summarizer failed: %s (falling back to rule-based digest)", e)
            brief, notes = Brief(), RunNotes(error=str(e))
    else:
        brief, notes = Brief(), RunNotes()
    asleep = not cfg.hosted and watch.asleep()  # the server doesn't sleep, nor is it "your computer"
    if asleep:
        log.warning("The computer slept for %d min during tonight's run, so the Brief says it was finished late",
                    watch.slept() // 60)
    if notes.error is not None:
        brief = _fallback_brief(for_ai, notes.error, t, cfg, asleep)
        # The program has the evening's reminders without the model (#1435).
        reminders.add(brief, [d for d in reminders.of_household(cfg, read.earlier, read.today, t) if d.now], t,
                      reminders.caller(cfg, t))

    notes.coverage = read.coverage  # kept in the archive for later checks
    if held:  # the messages in the archive that the AI never saw
        notes.held_back = [m.external_id for m in held]
    # A message to the Household about one of its Kids is never left out, held back or not (#1226).
    listed_held = personal_notes.complete(brief, for_ai, held, cfg.kid_called)
    # The Kids' changed school hours from Wilma's timetable, unless the model gave them (ADR 0054).
    brief.school_hours = school_hours.to_tell(read.messages, brief, cfg.kid_called)
    model_events = extract_calendar_events(brief, cfg.timezone, t.untitled)
    if read.week_days:
        brief.week = _week(cfg, read, brief, model_events)
        if placeholders is not None:  # the earlier evenings' people, for the translations (ADR 0013)
            placeholders.add_people(week_ahead.people(read.week_nights), keep_names=household_names(cfg))
    calendar = _write_calendar(cfg, io, state, model_events + read.direct_events, sends, google_ready,
                               [c.id for c in brief.cancelled])
    if notes.error is None and _is_first_brief(options, state, read):
        if options.preview and not asks_model:
            _preview_step("writing")
        brief.recent_weeks = recent_weeks.gather(cfg, read.started, read.messages, placeholders)
    date_str = read.today
    night = render.Night(
        date=date_str, tz=cfg.timezone, t=t, assistant=llm.backend(cfg).display_name, brief=brief,
        coverage=read.coverage, created=calendar.created, held_back=_held_back(listed_held),
        calendar_problem=calendar.problem, ics_events=calendar.ics_events,
        calendar_left=_left(upcoming, [*brief.left, *calendar.left]),
        # The rule-based fallback is a raw message list the model never wrote, and a night with only
        # Source events listed before or Held-back Messages asks no model: nothing to judge and no model to credit.
        model_wrote=(asks_model and notes.error is None) or brief.recent_weeks is not None,
        stamp=datetime.now(timezone.utc), incomplete=notes.incomplete,
        # The demo's Recipient set nothing up, so its Brief names nobody to write to.
        write_to=None if options.demo else email_action.write_to(cfg),
        hosted=cfg.hosted, slept=asleep, caught_up=caught_up, update=_what_the_update_did(cfg, options),
        demo=options.demo, unconfirmed=_unconfirmed(cfg, options))
    return _Written(night, notes, for_ai, held, model_events, placeholders, asks_model)


def _is_first_brief(options: Options, state: State, read: _Read) -> bool:
    """Whether tonight's Brief is the Household's first, made by the hosted sign-up or the setup
    page, and Wilma was read for it, so it gets the recent weeks (#1362). Once a Brief has reached
    anyone, no other does."""
    return ((options.first or options.preview) and not options.demo and "wilma" in read.coverage
            and not state.ever_delivered())


def _unconfirmed(cfg: Config, options: Options) -> tuple[str, ...]:
    """The Brief's Recipients who haven't confirmed their address yet, so the gateway sends them
    nothing (ADR 0033), for the Brief the others get to say (#1183). Only when the gateway sends
    for a Household whose Recipients confirm, someone has confirmed (else nobody would read it)
    and a key is stored: asking then mails nobody. Not in the setup page's Brief or the demo's.
    A gateway that can't be asked leaves the line out, never the Brief."""
    from . import send_key
    if options.preview or options.first or options.demo or not send_key.confirms(cfg):
        return ()
    try:
        status = send_key.ensure(cfg, ask=False)
    except Exception as e:  # noqa: BLE001 - the Brief goes out without the line
        log.warning("Couldn't ask the gateway who confirmed, for the Brief: %s", e)
        return ()
    if status.result != send_key.UNCONFIRMED or not status.anyone:
        return ()
    brief_to = {r.address.lower() for r in cfg.email.to}
    return tuple(a for a in status.unconfirmed if a in brief_to)


def _update_folder(cfg: Config, options: Options) -> Path | None:
    """Parent Recap's folder where tonight's Brief says what the evening's update did (#916): only
    on a family's own Mac or PC, where the program updates itself (ADR 0047, ADR 0052), and not
    in the setup page's Brief or the demo's."""
    if cfg.hosted or options.preview or options.first or options.demo or \
            profile.current().system not in ("macos", "windows"):
        return None
    from . import own_node
    return own_node.running_from()


def _what_the_update_did(cfg: Config, options: Options) -> BriefNote | None:
    """What the evening's update did since the last Brief, for this one to say. A note that can't
    be read is left out, never the Brief."""
    from . import update
    if (folder := _update_folder(cfg, options)) is None:
        return None
    try:
        return update.brief_note(folder, updates_on=cfg.updates.enabled)
    except Exception as e:  # noqa: BLE001 - the Brief goes out without the line
        log.warning("The update's note for the Brief couldn't be read: %s", e)
        return None


def _update_told(cfg: Config, options: Options, note: BriefNote | None) -> None:
    """Notes that tonight's Brief went out saying what the update did, so the next one doesn't."""
    from . import update
    if (folder := _update_folder(cfg, options)) is None:
        return
    try:
        update.told(folder, note)
    except OSError as e:
        log.warning("Couldn't note that the Brief said what the update did: %s", e)


def _versions(cfg: Config, written: _Written) -> list[render.Version]:
    """One version of tonight's Brief per language among the Recipients, the original first.
    Everything the Household shares (Google Calendar, the archive) stays the original's (ADR
    0004). Translations use tonight's placeholders."""
    brief, error = written.night.brief, written.notes.error
    original = cfg.brief_language()

    def translate_into(language: Language) -> Brief | None:
        return None if error is not None else translate(cfg, brief, original, language, written.placeholders,
                                                        written.night.date)

    def in_language(language: Language, to: list[str], translated: Brief | None) -> render.Version:
        t = languages.text(cfg, language)
        if translated is None:
            # The model is down, so there is nothing to translate; the raw list comes in their words.
            assert error is not None
            fallback = _fallback_brief(written.for_ai, error, t, cfg, written.night.slept)
            fallback.week = brief.week  # as written: the model that would translate it is down
            fallback.kids = brief.kids  # the reminders, as written
            fallback.school_hours = brief.school_hours
            fallback.personal = brief.personal  # as written: the model that would translate it is down
            return render.Version(t, to, fallback)
        events = extract_calendar_events(translated, cfg.timezone, t.untitled)
        return render.Version(t, to, translated, {
            (ev.title, ev.start_iso()): tev for ev, tev in zip(written.model_events, events)})

    return per_language(
        "the Brief", original, cfg.brief_recipients_by_language(), translate_into, in_language,
        lambda to, note: render.Version(languages.text(cfg, original), to, brief, translation_note=note),
        lambda language: languages.text(cfg, language).translation_failed)


# ── The setup page's preview

def _preview_step(step: str, **more: object) -> None:
    """How far `run --preview` has got, as one line of JSON for the setup page."""
    print(json.dumps({"preview": step, **more}, ensure_ascii=False), flush=True)


def _log_preview(cfg: Config, coverage: dict[str, dict], held: list[Message], written: _Written) -> None:
    """One line about the setup page's Brief in the evening job's log, which a preview otherwise
    leaves no trace in, so a "my first Brief looks wrong" report can be looked into afterwards.
    Counts only: no message text, names or subjects, and no error text, which can name an address."""
    read = ", ".join(f"{s} failed" if c["error"] else f"{s} {c['count']}" for s, c in coverage.items())
    brief, created = written.night.brief, written.night.created
    line = (f"Setup preview: read {read or 'nothing'}; {len(held)} held back; "
            f"Digest {len(brief.digest)} chars, "
            f"{sum(len(k.notices) for k in brief.kids)} Notices, "
            f"{sum(len(k.action_items) for k in brief.kids)} Action Items, {len(created)} new events")
    if brief.recent_weeks is not None:
        line += f", {len(brief.recent_weeks.entries)} entries from recent weeks"
    if written.notes.error is not None:
        line += "; the model failed, so it lists the messages"
    log.info(line)
    # The page's run sends its own output to the page, which drops it, so the line goes to the
    # evening job's log as well (`jobs.Job`'s <subcommand>-stderr.log), dated, to be read days later.
    path = cfg.archive.resolved_dir() / "logs" / "run-stderr.log"
    try:
        if not path.parent.is_dir():  # before the evening job is installed
            path.parent.mkdir(parents=True, exist_ok=True)
            private_files.tighten(cfg)
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} INFO {log.name} | {line}\n")
    except OSError as e:
        log.warning("Couldn't add the preview's line to %s: %s", path, e)


# ── The demo's Brief

def demo_mail(cfg: Config, messages: list[Message], events: list[CalendarEvent],
              coverage: dict[str, dict]) -> tuple[render.Mail, str | None]:
    """The demo's Brief (#1029) as a mail to `cfg`'s one Recipient, made from the made-up
    Household's `messages` and `events` as tonight's would be from what the Sources gave: the AI
    filter, Held-back Messages, the model's Brief and the new events as .ics. `cfg` keeps its state
    in a folder of the demo's own: nothing is saved there, and no Source is read. With the error
    the model's call ended on, when the Brief is the rule-based list instead."""
    started = datetime.now(ZoneInfo(cfg.timezone))
    tomorrow = started.date() + timedelta(days=1)
    read = _Read(started, messages, events, coverage, earlier=[], re_reminder=False,
                 event_tomorrow=any(e.start.date() == tomorrow for e in events))
    # In ics mode the run reaches none of IO's ports while it writes the Brief.
    written = _write(cfg, Options(demo=True), IO.real(), State(cfg.resolved_state_path()), read,
                     sends=True, watch=slept.Watch(), caught_up=False)
    [version] = _versions(cfg, written)
    return render.mail(written.night, version), written.notes.error


# ── The run

def _send(cfg: Config, io: IO, channel: str, make: Callable[[], render.Outgoing]) -> render.Outgoing | None:
    """Make one mail or iMessage and send it, giving what was sent. A failure, making it or
    sending it, is logged, and the others still go."""
    try:
        item = make()
        if isinstance(item, render.Mail):
            io.send_mail(cfg, item)
        else:
            io.send_imessage(item.to, item.text)
        return item
    except Exception as e:
        log.error("%s send failed: %s", channel, e)
        return None


def _send_short_brief(cfg: Config, io: IO, make: Callable[..., list[render.Outgoing]],
                      coverage: dict[str, dict], today: str) -> bool:
    """Send each Recipient, in their own language, the short Brief that `make` (render.nothing_read
    or render.still_failing) makes of the Sources' `coverage`: whether anyone got it."""
    languages.prepare_each(cfg, cfg.brief_languages())
    readers = [(languages.text(cfg, language), to)
               for language, to in cfg.brief_recipients_by_language().items()] if cfg.email.enabled else []
    items = make(coverage, today, llm.backend(cfg).display_name, languages.text(cfg, cfg.brief_language()),
                 readers, email_action.write_to(cfg), cfg.imessage.recipients if cfg.sends_imessage() else [],
                 cfg.hosted)
    sent = [_send(cfg, io, "email" if isinstance(item, render.Mail) else "imessage", lambda item=item: item)
            for item in items]
    return any(sent)


def _evening_of(cfg: Config, started: datetime) -> date:
    """The evening a run that `started` then belongs to: the latest whose time has come, so one by
    hand the next morning, or a catch-up after midnight, is no evening of its own."""
    return _latest_evening(cfg, started + EARLY).date()


def _failing_to_tell(cfg: Config, options: Options, state: State, read: _Read, evening: date,
                     caught_up: bool) -> dict[str, dict]:
    """The Sources that keep failing which the parents hear of if tonight is quiet (#1343), each
    with its coverage and since when, once the state has noted what failed on `evening`. A run of
    some Sources by hand has none and notes nothing."""
    if options.sources:
        return {}
    # A Source that starts failing in a run by hand before the Brief's time has its first evening
    # still to come; the evening's own run, late or not, is that evening.
    its_own = caught_up or read.started - _latest_evening(cfg, read.started + EARLY) <= ON_TIME
    first = evening if its_own else read.started.date()
    state.note_failing([s for s, c in read.coverage.items() if c["error"]], first, read.started)
    # A Linked Device that needs pairing gives its own `since`, when its link ended.
    return {s: {**read.coverage[s], "since": read.coverage[s].get("since") or state.failing_since(s).isoformat()}
            for s in state.failing_to_tell(evening)}


def _tell_failing(cfg: Config, io: IO, state: State, read: _Read, failing: dict[str, dict], evening: date,
                  sends: bool, report: last_run.Report) -> _Ended:
    """The end of a quiet night that tells the parents which Sources keep failing. When nobody got
    it, it isn't noted as told, so the next quiet night tells it."""
    log.warning("Nothing new to tell, but %s still can't be read; sending a short Brief that says so",
                ", ".join(failing))
    if not sends:
        log.info("DRY-RUN: body:\n%s", render.still_failing_text(
            failing, languages.text(cfg, cfg.brief_language()), llm.backend(cfg).display_name, cfg.hosted))
    elif _send_short_brief(cfg, io, render.still_failing, failing, read.today):
        state.mark_failing_told(failing, evening)
        report.brief_ended("sent")
    else:
        report.brief_ended("failed")
    return _quiet_night(state, read.coverage, sends)


def _deliver(cfg: Config, io: IO, state: State, written: _Written) -> tuple[bool, bool, bool]:
    """Send tonight's Brief to each Recipient: whether an email went out, whether anyone got it,
    and whether everyone did. Delivered once any enabled channel gets it out; with none enabled
    there is nothing to retry."""
    versions = _versions(cfg, written) if cfg.email.enabled else []
    night = written.night
    # Each mail is made as it goes, so one that can't be made leaves the others to go out.
    mails = [("email", lambda v=v: render.mail(night, v)) for v in versions]
    imessages = [("imessage", lambda: render.imessage(night, cfg.imessage.recipients))] \
        if cfg.sends_imessage() else []
    email_sent, everyone = False, True
    delivered = not (cfg.email.enabled or cfg.sends_imessage())
    for channel, make in mails + imessages:
        sent = _send(cfg, io, channel, make)
        everyone = everyone and sent is not None
        if sent:
            email_sent = email_sent or channel == "email"
            delivered = True
            state.mark_delivered_now(sent.to)
    return email_sent, delivered, everyone


def _quiet_night(state: State, coverage: dict[str, dict], sends: bool) -> _Ended:
    """The end of a night that sends no Brief, or only a short one about its Sources: it still ran,
    and read what it read."""
    state.mark_run_now()
    state.mark_caught_up_now(read=coverage, behind=_behind(coverage))
    if sends:
        state.save()
        return _Ended(0, "quiet")
    return _Ended(0)


def _report_sources(cfg: Config, report: last_run.Report, coverage: dict[str, dict]) -> None:
    """Each Source's result for the Run Report: what it read, or why it failed by a cause's key,
    never its error's text. WhatsApp's, while its Linked Device is paired, also says how many
    whole hours that has been without a connection (#1130)."""
    for source, c in coverage.items():
        if c["error"]:
            report.failed(source, _source_cause(c["error"]))
        else:
            report.read(source, c["count"])
    if "whatsapp" in coverage:
        from . import linked_device
        from .collectors import whatsapp
        if whatsapp.connected(cfg):
            hours = linked_device.link().hours_not_connected(datetime.now(timezone.utc))
            if hours is not None:
                report.not_connected("whatsapp", hours)


def _source_cause(error: str) -> str:
    """The key of the cause of a Source's `error`, or UNKNOWN when it has none yet."""
    if error.startswith(wilma_egress.UNREACHABLE):
        return wilma_egress.CAUSE
    if error == source_registry.NEEDS_PAIRING:
        return last_run.NEEDS_PAIRING
    return last_run.UNKNOWN


def _ai_result(error: str | None) -> str:
    """The AI's result for the Run Report, from the error the Brief's model call ended on."""
    if error is None:
        return "ok"
    if retry.TIMED_OUT in error:
        return "timed-out"
    if retry.busy(error) is not None:
        return "busy"
    return "failed"


@dataclass(frozen=True)
class _Ended:
    """How a run ended: its exit code, and `night`: "sent" when its Brief reached a Recipient,
    "quiet" when it decided to send nothing, None for a dry run or a Brief that went nowhere."""
    code: int
    night: Literal["sent", "quiet"] | None = None


def run(cfg: Config, options: Options, io: IO, caught_up: bool = False) -> int:
    """Tonight's evening run on `cfg`, which it leaves as it was given. `caught_up`: the scheduler
    started it late, for an evening the computer was off, asleep or signed out at (#894)."""
    return _run(cfg, options, io, caught_up).code


def _run(cfg: Config, options: Options, io: IO, caught_up: bool,
         report: last_run.Report | None = None) -> _Ended:
    """Tonight's run, telling `report` what each Source gave, the AI's result and the Brief's
    outcome as it goes."""
    report = report if report is not None else last_run.Report()
    # The evening the run started, kept if it ends tomorrow, and whether the computer slept since.
    watch, started = slept.Watch(), datetime.now(ZoneInfo(cfg.timezone))
    cfg = cfg.model_copy(deep=True)  # tonight's lookbacks are tonight's alone
    if options.lookback_hours is not None:
        for _, source_cfg in _windows(cfg):
            source_cfg.lookback_hours = options.lookback_hours
        log.info("Lookback overridden to %d hours (all sources)", options.lookback_hours)
    private_files.tighten(cfg)
    state = io.load_state(cfg.resolved_state_path())
    if options.lookback_hours is None:
        catch_up_lookback(cfg, state)

    read = _read(cfg, options, io, state, started)
    _report_sources(cfg, report, read.coverage)
    evening = _evening_of(cfg, started)
    failing = _failing_to_tell(cfg, options, state, read, evening, caught_up)
    tonight = plan(options, anything_new=read.anything_new,
                   nothing_could_be_read=_nothing_could_be_read(cfg, read.coverage), failing_to_tell=bool(failing))
    if tonight.ending == "still_failing":
        return _tell_failing(cfg, io, state, read, failing, evening, tonight.sends, report)
    if tonight.ending == "nothing_read":
        report.brief_ended("failed", last_run.NOTHING_READ)
        log.warning("No Source could be read; sending a short Brief that says so")
        if tonight.sends:
            # Nothing to retry if it doesn't get out: the next night that fails says it again.
            _send_short_brief(cfg, io, render.nothing_read, read.coverage, read.today)
        else:
            log.info("DRY-RUN: body:\n%s", render.nothing_read_text(
                read.coverage, languages.text(cfg, cfg.brief_language()), llm.backend(cfg).display_name, cfg.hosted))
    if tonight.ending != "brief":
        if tonight.ending == "quiet":
            log.info("Nothing new; exiting.")
            report.brief_ended("nothing-to-tell")
        return _quiet_night(state, read.coverage, tonight.sends)

    written = _write(cfg, options, io, state, read, tonight.sends, watch, caught_up)
    night = written.night
    if written.asked_model:
        report.asked_ai(cfg.llm.backend, _ai_result(written.notes.error))
    if tonight.sends:
        # Before the Messages that settled them count as seen, and on an evening that sends no Brief too.
        io.write_settled(cfg, night.date, night.brief.settled)
    tonight = plan(options, anything_new=True, nothing_could_be_read=_nothing_could_be_read(cfg, read.coverage),
                   failing_to_tell=bool(failing), nothing_to_show=render.nothing_to_show(night))
    if tonight.ending == "still_failing":
        return _tell_failing(cfg, io, state, read, failing, evening, tonight.sends, report)
    if tonight.ending == "quiet":
        log.info("Nothing to tell the family tonight; no Brief sent.")
        report.brief_ended("nothing-to-tell")
        return _quiet_night(state, read.coverage, tonight.sends)
    if tonight.shows:
        _preview_step("made", **render.preview(night))
        _log_preview(cfg, read.coverage, written.held, written)
    if not tonight.sends:
        # Dry runs leave no trace but a preview's log line: no archive, no state, no email.
        body = night.text()
        log.info("DRY-RUN: body (%d chars):\n%s", len(body), body)
        return _Ended(0)

    email_sent, delivered, everyone = _deliver(cfg, io, state, written)
    report.brief_ended("sent" if delivered else "failed")
    # Only mark .ics events as sent once the email actually went out, so a failed send retries tomorrow.
    if email_sent:
        for e in night.ics_events:
            state.mark_event_created(calendar_action.event_hash(e), "ics")
    # Saved before the archive, so a run that sent the Brief and then failed isn't caught up with a
    # second Brief (#776). The failure still shows in the log and last-run.json.
    state.mark_run_now()
    if delivered:
        if cfg.hosted:  # tomorrow's events only once the model wrote of them, not the raw list
            state.mark_told(started.date(), _tomorrows(read.direct_events, started)
                            if written.asked_model and written.notes.error is None else ())
        _update_told(cfg, options, night.update)
        # Its Messages count as seen only once the archive, which later evenings' reminders come
        # from, is written: until then the next run tells them again rather than lose one (#1402).
        state.save_before_archive(_read_back_to(cfg, read), behind=_behind(read.coverage))
    else:
        # Nobody saw tonight's Brief: leave its Messages unseen so tomorrow's Brief picks them up.
        log.warning("Brief not delivered; its messages will be collected again next run")
        state.forget_new_seen_messages()
        state.save()
    md_path = io.write_archive(cfg, night.date, read.messages, night.brief, written.notes, night.created, delivered)
    log.info("Archive written to %s", md_path)
    if delivered:
        state.mark_caught_up_now(read=read.coverage, behind=_behind(read.coverage))
        state.save()
    # A first Brief a Recipient didn't get fails, so the sign-up isn't said to have sent it.
    return _Ended(1 if options.first and not everyone else 0, "sent" if delivered else None)


# A start by the scheduler this long before the Brief's time still counts as at it: a clock set
# back as the job starts, or a scheduler a moment early.
EARLY = timedelta(minutes=5)


def _latest_evening(cfg: Config, now: datetime) -> datetime:
    """The evening run's latest time at or before `now`, in the Household's zone."""
    evening = now.replace(hour=cfg.schedule.daily_hour, minute=cfg.schedule.daily_minute,
                          second=0, microsecond=0)
    return evening - timedelta(days=1) if evening > now else evening


@dataclass(frozen=True)
class _SinceEvening:
    """How long ago the evening run's latest time, in the Household's zone, went by, and whether a
    run has been since. Before the first run, since the evening job was installed: it is installed
    with its first start still to come. A run that sent the Brief counts, even if a later step
    failed."""
    ago: timedelta
    ran: bool

    @property
    def missed(self) -> timedelta | None:
        """How long ago the evening went by with no run since; None when a run has been."""
        return None if self.ran else self.ago


def _since_evening(cfg: Config, state: State) -> _SinceEvening | None:
    """None when the state doesn't say when the last run was."""
    last = state.last_run_at or state.scheduled_at
    if last is None:  # installed by a version that didn't note when
        return None
    now = datetime.now(ZoneInfo(cfg.timezone))
    # A start just before the Brief's time is that evening's: without this the latest evening gone
    # by is yesterday's, which did run, and tonight's Brief would be skipped.
    evening = _latest_evening(cfg, now + EARLY)
    return _SinceEvening(max(now - evening, timedelta(0)), ran=last >= evening)


# A missed evening is caught up only this long after its time (#894): later, the next evening's
# run is near, and its lookback covers the missed one anyway.
CATCH_UP_LIMIT = timedelta(hours=10)
# A start by the scheduler this long after the Brief's time is still the evening's own, not a
# catch-up: a computer woken for the Brief, or the network it waits for, takes a while.
ON_TIME = timedelta(minutes=30)
# A start by hand through the scheduler (`schedule run-now`) leaves this file beside the state;
# the run it starts takes it, if it is this fresh, as a run by hand.
BY_HAND = "run-now"
BY_HAND_FRESH = timedelta(minutes=10)


def by_hand_path(cfg: Config) -> Path:
    """Where `schedule run-now` leaves its note for the run it starts."""
    return cfg.resolved_state_path().with_name(BY_HAND)


def mark_started_by_hand(cfg: Config) -> None:
    """Notes that a person is starting the evening job now, through the scheduler, so that run
    runs at any hour and isn't a catch-up."""
    path = by_hand_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")


def forget_started_by_hand(cfg: Config) -> None:
    """Takes back mark_started_by_hand's note, when the job wasn't started."""
    by_hand_path(cfg).unlink(missing_ok=True)


def _started_by_hand(cfg: Config) -> bool:
    """Whether `schedule run-now` started this run, a few minutes ago. Its note is used up."""
    path = by_hand_path(cfg)
    try:
        noted = path.read_text(encoding="utf-8").strip()
        path.unlink()
        at = datetime.fromisoformat(noted)
    except (OSError, ValueError):
        return False
    return abs(datetime.now(timezone.utc) - at) < BY_HAND_FRESH


def run_unless_caught_up(cfg: Config, options: Options, io: IO,
                         then: Callable[[], object] | None = None) -> int:
    """`run`, or with `if_missed` only when the evening run was missed (#386). A start by the
    scheduler (`scheduled`, or `if_missed`, the Windows sign-in task's) well after the Brief's time
    with no run since catches up the missed evening, with a line that says so, but only within
    CATCH_UP_LIMIT of it; after that it is left to the next evening run (#894). One that finds a
    run since, such as Windows' late start of a missed task after its sign-in task caught the
    evening up, does nothing. Checked under the run lock, so a catch-up started beside the evening
    run sees the state that run left. A run that isn't a dry run leaves its Run Report in
    last-run.json (ADR 0048), a crash as exit 1 with the exception's type and line, and sends it
    to the gateway when the Household does (run_report.py), after the Brief."""
    caught_up = False
    by_hand = options.scheduled and _started_by_hand(cfg)
    if options.if_missed or (options.scheduled and not by_hand and not cfg.hosted):
        since = _since_evening(cfg, io.load_state(cfg.resolved_state_path()))
        missed = since.missed if since else None
        if (options.if_missed and missed is None) or (since and since.ran):
            log.info("The evening run has run since its last time, so there is nothing to catch up")
            return 0
        if missed is not None and missed > ON_TIME and not cfg.hosted:
            if missed >= CATCH_UP_LIMIT:
                log.info("The evening run was missed %d hours ago, too long ago to catch up (%d hours "
                         "or more), so it is left to the next evening run, which covers it",
                         missed // timedelta(hours=1), CATCH_UP_LIMIT // timedelta(hours=1))
                return 0
            caught_up = True
            log.info("The evening run was missed, so it runs now")
    if options.dry_run:
        return run(cfg, options, io, caught_up)
    started = time.monotonic()
    report = last_run.Report(_how_started(options, by_hand, caught_up))
    try:
        ended = _run(cfg, options, io, caught_up, report)
    except BaseException as e:
        report.ended_on(e)
        # A run stopped by hand doesn't wait on the gateway: its report goes with the next run's.
        _report(cfg, 1, time.monotonic() - started, report, send=isinstance(e, Exception))
        raise
    _report(cfg, ended.code, time.monotonic() - started, report)
    _prune_archive(cfg)
    if then is not None and _updates_after(cfg, options, by_hand, caught_up, ended):
        try:
            then()
        except Exception:  # noqa: BLE001 - the Brief is out; the next evening tries again
            log.exception("The update after the evening run stopped; the run's result stands")
    return ended.code


def _report(cfg: Config, code: int, seconds: float, report: last_run.Report, send: bool = True) -> None:
    """Writes the run's Run Report, and queues and, with `send`, sends it to the gateway when the
    Household sends it (run_report.py). Never fails the run."""
    if last_run.record(cfg, code, seconds, wilma_egress.causes(), report):
        run_report.queue(cfg)
        if send:
            run_report.send(cfg)


def _prune_archive(cfg: Config) -> None:
    """On a Hosted Household, deletes what its archive holds from before `archive.keep_days`
    (ADR 0057), and strips the Held-back Messages an older version kept whole to what the Brief
    listed (#1133). Never fails the run: what is left is tried again the next evening."""
    try:
        if stripped := archive.strip_held_back(cfg):
            log.info("Stripped the held-back messages' text from %d archived evenings", stripped)
    except Exception:  # noqa: BLE001 - the Brief is out
        log.exception("Stripping the held-back messages' text from the archive stopped; the next evening tries again")
    try:
        if pruned := archive.prune(cfg):
            log.info("Deleted or shortened %d archive files older than %d days", pruned, cfg.archive.keep_days)
    except Exception:  # noqa: BLE001 - the Brief is out
        log.exception("Deleting the archive older than %d days stopped; the next evening tries again",
                      cfg.archive.keep_days)


def _how_started(options: Options, by_hand: bool, caught_up: bool) -> str:
    """How the run was started, as the Run Report says it (last_run.STARTED)."""
    if caught_up:
        return "catch-up"
    # The Windows sign-in task's start (if_missed) is the scheduler's too.
    return "schedule" if (options.scheduled or options.if_missed) and not by_hand else "by-hand"


def _updates_after(cfg: Config, options: Options, by_hand: bool, caught_up: bool,
                   ended: _Ended) -> bool:
    """Whether the program's update follows this run (run_unless_caught_up's `then`)."""
    if not options.scheduled or by_hand or cfg.hosted or options.first or options.preview:
        return False
    return ended.night == "sent" or (ended.night == "quiet" and not caught_up)
