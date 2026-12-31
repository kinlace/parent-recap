"""`parent-recap agent-connector`: the Agent Connector, a read-only MCP server a Household's own AI
agent starts over stdio (#1090, ADR 0055). It answers from the archive the evening run writes and
writes nothing to it, through the AI filter for agents (agent_filter.py, ADR 0056).

The program speaks the small part of MCP an agent's client needs itself, newline-delimited JSON-RPC
2.0 on stdin and stdout: `initialize`, `ping`, `tools/list` and `tools/call`. Logs go to stderr, so
stdout carries only the protocol.

Tools:
- `list_sources`: the Sources the Household reads, when each was last read and whether it can be
  read again now (#1140).
- `recent_messages`: the messages of the last few days, optionally of one Source or one Kid.
- `brief`: the archived Brief of one evening, the latest by default, as text.
- `refresh`: reads the Sources where reading changes nothing (school Gmail, WhatsApp's Linked
  Device file, MyClub and Eepos) again now and gives what came since the last evening run (#1144).
  Never Wilma or eVaka, and never the evening run's state: a message the agent saw still reaches
  that evening's Brief.
- `upcoming`: the events, exams, Changed School Hours and Action Items due in the next days, per
  Kid, gathered from the archive as Sunday's Week Ahead gathers them (ADR 0053), and the homework
  Wilma gave, by when it is due (#1252).

Each call of a tool is counted per day (agent_connector_calls.py), by the tool's name only.

A Hosted Household's agent reaches it through the hosted Agent Connector service (agent_service.py,
ADR 0058), which runs this command as the Household's user for each request. There `refresh` reads
Wilma only, at most once every 15 minutes, keeping the time of the last one beside the evening
run's state (ADR 0060), and a range reaches back no further than the archive keeps (ADR 0057),
saying which dates it has. Its `list_sources` says so and, as its instructions do, that there is
nothing to connect for a Source the hosted version can't have, such as WhatsApp (#1180).

A Hosted Household's agent also gets Live Reads, which read Wilma now on the Household's existing
Wilma session, within the limits of live_reads.py (ADR 0063):
- `school_record`: the Kids' grades and lesson notes of the last days, their gradebooks and the
  printouts Wilma lists, each printout with a ref, for one Kid or all.
- `open`: one whole Wilma message or news item by its ref, or one file of a news item or one
  printout. It never marks anything read in Wilma: a message's text comes from the archive only,
  and a news item, its files and a printout, which have no read state, are read from Wilma now. A
  file comes back as its text when it is text or a PDF with text, as it is (an embedded resource)
  up to 5 MB, or as a note saying where it is in Wilma; nothing of it is kept.
The Demo Household's Live Reads answer from its made-up data (demo/hosted.py) and read no Wilma
(#1256).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import logging
import re
import os
import shutil
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import IO, Any
from zoneinfo import ZoneInfo

from . import (__version__, agent_connector_calls, held_back, live_reads, render, run, run_lock, school_hours,
               sources, week_ahead)
from .actions import archive
from .agent_filter import AgentFilter
from .brief import Brief, from_archive
from .collectors.base import CalendarEvent, Message
from .config import Config
from .state import State
from .week_ahead import NIGHTS_BACK

log = logging.getLogger(__name__)

NAME = "parent-recap"
PROTOCOL_VERSION = "2025-06-18"
# What the hosted service asks a Hosted Household's Agent Connector for its Brief's Recipients (#1153).
RECIPIENTS_METHOD = "parent-recap/recipients"
DEFAULT_DAYS = 3
UPCOMING_DAYS = 7
# How many days before today `upcoming` names those the archive misses: the last week's, which
# hold what is most likely coming up, rather than all the evenings it reads.
MISSING_DAYS_BACK = 6
MAX_DAYS = 31
# How often a Hosted Household's refresh may read again (ADR 0060), and the file beside state.json,
# in the Household's own folder, that keeps when it last did: the command runs anew for each request.
HOSTED_REFRESH_EVERY = timedelta(minutes=15)
REFRESHED_FILE = "agent-connector-refreshed.json"
# How many days back school_record reads by default, counting today (ADR 0063).
SCHOOL_RECORD_DAYS = 14


class ToolError(Exception):
    """A tool call the agent should correct, said to it in plain words."""


# ── The archive


@dataclass(frozen=True)
class _Evening:
    day: str
    at: datetime | None  # when the evening run archived it, with its zone
    messages: list[dict[str, Any]]
    summary: Any = None
    calendar_created: list[dict[str, Any]] = field(default_factory=list)
    delivered: bool = True  # archives from before the flag count as delivered


def _archived(cfg: Config, day: date) -> dict[str, Any] | None:
    """What the archive has of the evening of `day`, or None when it has none it can read."""
    path = cfg.archive.resolved_dir() / f"{day.isoformat()}.raw.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _evening(day: date, data: dict[str, Any]) -> _Evening:
    """An archived evening, with what isn't of the kind the archive writes left out."""
    messages = data.get("messages")
    created = data.get("calendar_created")
    return _Evening(day.isoformat(), _generated_at(data.get("generated_at")),
                    [m for m in messages if isinstance(m, dict)] if isinstance(messages, list) else [],
                    data.get("summary"),
                    [c for c in created if isinstance(c, dict)] if isinstance(created, list) else [],
                    data.get("delivered") is not False)


def _generated_at(value: Any) -> datetime | None:
    """An archived evening's generated_at, with its zone. One without a zone, as the evening run
    wrote before #1222, is the computer's local time, which the run wrote it in."""
    try:
        at = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return at if at is None or at.tzinfo else at.astimezone()


def _newest(evenings: list[_Evening], tz: ZoneInfo) -> str | None:
    """When the newest of `evenings` was archived, as every answer's as_of gives a time."""
    return _iso(max((e.at for e in evenings if e.at), default=None), tz)


def _last_run(cfg: Config, state: State) -> datetime | None:
    """When the evening run last ran. The Demo Household's job only writes its archive, just after
    midnight, so its newest evening stands for it, as the other tools' as_of give it (#1222)."""
    if not cfg.demo:
        return state.last_run_at
    days = _archived_days(cfg)
    data = _archived(cfg, days[-1]) if days else None
    return _evening(days[-1], data).at if data is not None else None


def _last_read(cfg: Config, state: State, source: str) -> datetime | None:
    """When the evening run last read `source` whole, or None before its first run."""
    if cfg.demo:
        return _last_run(cfg, state)
    return state.caught_up_at(source) if state.last_run_at else None


def _evenings(cfg: Config, first: date, last: date) -> list[_Evening]:
    """The archived evenings from `first` to `last`, oldest first. One that can't be read is skipped."""
    out = []
    day = first
    while day <= last:
        if (data := _archived(cfg, day)) is not None:
            out.append(_evening(day, data))
        day += timedelta(days=1)
    return out


def _archived_days(cfg: Config) -> list[date]:
    """The days the archive has an evening's file for, oldest first."""
    days = []
    try:
        for path in cfg.archive.resolved_dir().glob("*.raw.json"):
            try:
                days.append(date.fromisoformat(path.name.removesuffix(".raw.json")))
            except ValueError:
                continue
    except OSError:
        return []
    return sorted(days)


def _first_archived(cfg: Config) -> date | None:
    """The day of the oldest evening in the archive, or None with none yet."""
    return next(iter(_archived_days(cfg)), None)


def _missing_days(cfg: Config, first: date, yesterday: date) -> list[str]:
    """The days from `first` to `yesterday` the archive has no evening's file for, since its first
    one. Today's run may not have come yet, so today is never missing."""
    since = _first_archived(cfg)
    if since is None:
        return []
    out, day = [], max(first, since)
    while day <= yesterday:
        if not (cfg.archive.resolved_dir() / f"{day.isoformat()}.raw.json").exists():
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


# ── list_sources


def _labels_listed(listed: list[sources.Source]) -> str:
    """The Sources' labels as an English list: "A, B and C"."""
    names = [s.label() for s in listed]
    return " and ".join(filter(None, (", ".join(names[:-1]), names[-1]))) if names else ""


def _hosted_sources_note() -> str:
    """What the hosted version reads, and that there is nothing to connect for the Sources it can't
    have: a Hosted Household's agent would otherwise send the parent looking for a setting that
    doesn't exist (ADR 0029, #1180)."""
    return (f"This hosted version reads {_labels_listed(sources.hosted())} only; "
            f"{_labels_listed(sources.not_hosted())} are read only by Parent Recap on a family's own computer, "
            "so there is nothing to connect here: say so, and don't suggest connecting them.")


def _made_of(cfg: Config) -> tuple[str, ...]:
    """The Sources the Demo Household's archive is made of, which it names though it reads none
    (#1155); none for any other Household."""
    if not cfg.demo:
        return ()
    from .demo import hosted
    return hosted.SOURCES


def _refreshable(cfg: Config, source: sources.Source) -> bool:
    """Whether refresh reads `source` again: on a Hosted Household Wilma only (ADR 0060), elsewhere
    a Source where reading changes nothing (ADR 0055). The Demo Household reads none (#1155)."""
    if cfg.demo:
        return False
    return source.hosted_refreshable if cfg.hosted else source.refreshable


_HOSTED_EVERY = f"{int(HOSTED_REFRESH_EVERY.total_seconds()) // 60} minutes"


def _hosted_refreshed() -> str:
    """The Sources a Hosted Household's refresh reads: "Wilma"."""
    return _labels_listed([s for s in sources.hosted() if s.hosted_refreshable])


def _hosted_not_refreshed() -> str:
    """The Sources a Hosted Household can have that only its evening run reads: "MyClub, Eepos and eVaka"."""
    return _labels_listed([s for s in sources.hosted() if not s.hosted_refreshable])


def list_sources(cfg: Config, now: datetime) -> dict[str, Any]:
    """The Sources the Household connected, and those it set up that aren't read with why: when the
    evening run last read each, and whether it can be read again on a parent's request (ADR 0055).
    From the evening run's state, which it only reads. Before the first evening run it says there
    is no data yet and when the first Brief runs."""
    state = State(cfg.resolved_state_path())
    tz = ZoneInfo(cfg.timezone)
    as_of = _last_run(cfg, state)
    unread = sources.unread(cfg, state)
    listed = []
    made_of = _made_of(cfg)
    for source in sources.available():
        if not source.connected(cfg) and source.name not in unread and source.name not in made_of:
            continue
        item: dict[str, Any] = {
            "source": source.name, "name": source.label(),
            "last_read": _iso(_last_read(cfg, state, source.name), tz),
            "refreshable": _refreshable(cfg, source),
        }
        if source.name in unread:
            item["not_read_because"] = unread[source.name].reason
        listed.append(item)
    result: dict[str, Any] = {"as_of": _iso(as_of, tz), "sources": listed}
    if as_of is None:
        first = _first_brief_at(cfg, now.astimezone(tz))
        result["no_data_yet"] = True
        result["first_brief_at"] = first.isoformat()
        result["notes"] = [
            "There is no data yet: Parent Recap's first evening run hasn't happened. The first Brief "
            f"runs at {first:%H:%M} on {first:%A %Y-%m-%d} ({cfg.timezone}); after it, these Sources "
            "can be asked about."]
    if cfg.hosted:
        fresh = ("Nothing can be read again in the Demo Household: every Source is only as new as its last_read "
                 "time, from the last evening run." if cfg.demo else
                 f"{_hosted_refreshed()} can be read again with refresh when the parent asks for fresh news, at "
                 f"most every {_HOSTED_EVERY}; {_hosted_not_refreshed()} are only as new as their last_read "
                 "time, from the last evening run.")
        result["notes"] = [*result.get("notes", []), fresh, _hosted_sources_note()]
    elif as_of is not None:
        result["notes"] = [
            "A Source with refreshable true can be read again with refresh when the parent asks for fresh news; "
            "the others (such as Wilma and eVaka) are only as new as their last_read time, from the "
            "last evening run."]
    return result


def _first_brief_at(cfg: Config, now: datetime) -> datetime:
    """The evening run's next time after `now`, in the Household's zone."""
    at = now.replace(hour=cfg.schedule.daily_hour, minute=cfg.schedule.daily_minute, second=0, microsecond=0)
    return at if at > now else at + timedelta(days=1)


def _iso(at: datetime | None, tz: ZoneInfo) -> str | None:
    return at.astimezone(tz).isoformat(timespec="seconds") if at else None


# ── recent_messages


def reference(source: str, external_id: str) -> str:
    """A message's stable reference: the same for it in every result, and without its own id,
    which may hold an email address."""
    return "m-" + hashlib.sha256(f"{source}\0{external_id}".encode()).hexdigest()[:12]


def _kid_by_name(cfg: Config, name: str | None) -> str | None:
    """The Kid a Source names, by the name the Brief calls them, or None for no one Kid. Wilma
    gives the Kid's full name, WhatsApp the one the config has."""
    hint = (name or "").strip().casefold()
    if hint:
        for k in cfg.kids:
            terms = [t.casefold() for t in k.match_terms()]
            if hint in terms or hint.split()[0] in terms:
                return k.called()
    return None


def _kid_of(cfg: Config, m: Message) -> str | None:
    """The Kid a message is about, by the name the Brief calls them: its Source's hint, or else the
    one Kid whose names, class or activities its chat, subject or text gives."""
    if called := _kid_by_name(cfg, m.kid_hint):
        return called
    text = " ".join(x for x in (m.chat_name, m.subject, m.body) if x)
    found = [k.called() for k in cfg.kids
             if any(t and re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text, re.IGNORECASE)
                    for t in (*k.match_terms(), k.class_name))]  # Mia, never akatemia; 3B, never 13B
    return found[0] if len(found) == 1 else None


def _kid_named(cfg: Config, wanted: str) -> str:
    called = cfg.kid_called(wanted)
    if called is None or called not in {k.called() for k in cfg.kids}:
        raise ToolError(f"No Kid is called {wanted!r}. The Kids are: "
                        + ", ".join(k.called() for k in cfg.kids) + ".")
    return called


def _source_named(wanted: str) -> str:
    folded = wanted.strip().casefold()
    for s in sources.ALL:
        if folded == s.name or folded in (label.casefold() for label in s.labels.values()):
            return s.name
    raise ToolError(f"No Source is called {wanted!r}. The Sources are: "
                    + ", ".join(s.label() for s in sources.ALL) + ".")


def _max_days(cfg: Config) -> int:
    """The most days a range reaches back: on a Hosted Household, no further than its archive
    keeps (ADR 0057)."""
    return min(MAX_DAYS, cfg.archive.keep_days) if cfg.hosted else MAX_DAYS


def _check_days(days: Any, cfg: Config | None = None) -> None:
    """Refuses a number of days that isn't one, or one past the most. With `cfg`, a range that
    reaches back past what a Hosted Household's archive keeps says which dates it has."""
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days:
        raise ToolError(f"days must be a whole number from 1 to {MAX_DAYS if cfg is None else _max_days(cfg)}.")
    if cfg is not None and cfg.hosted and days > _max_days(cfg):
        kept = _archived_days(cfg)
        raise ToolError(
            f"This family's archive keeps the last {cfg.archive.keep_days} days only, so days can be at most "
            f"{_max_days(cfg)}. "
            + (f"It has evenings from {kept[0].isoformat()} to {kept[-1].isoformat()}." if kept
               else "It has no evening yet."))
    if days > MAX_DAYS:
        raise ToolError(f"days must be a whole number from 1 to {MAX_DAYS}.")


def recent_messages(cfg: Config, now: datetime, days: int = DEFAULT_DAYS, source: str | None = None,
                    kid: str | None = None) -> dict[str, Any]:
    """The archived messages of the last `days` days, newest first, through the AI filter for
    agents, with the Held-back Messages only counted per Source and the days the archive misses."""
    _check_days(days, cfg)
    want_source = _source_named(source) if source else None
    want_kid = _kid_named(cfg, kid) if kid else None
    tz = ZoneInfo(cfg.timezone)
    now = now.astimezone(tz)
    first = now.date() - timedelta(days=days - 1)  # the days counted, today included
    since = datetime.combine(first, datetime.min.time(), tz)
    # A message is archived on the evening it was read: its own day's, or a later one.
    evenings = _evenings(cfg, first, now.date())

    seen: set[tuple[str, str]] = set()
    picked: list[Message] = []
    kids: dict[tuple[str, str], str | None] = {}
    for evening in evenings:
        for raw in evening.messages:
            try:
                m = Message.from_dict(raw)
            except (KeyError, TypeError, ValueError):
                continue
            key = (m.source, m.external_id)
            if key in seen or m.timestamp < since:
                continue
            if want_source and m.source != want_source:
                continue
            kids[key] = _kid_of(cfg, m)
            if want_kid and kids[key] not in (want_kid, None):
                continue  # a message about no one Kid, such as the whole school's, stays
            seen.add(key)
            picked.append(m)

    shown, held = held_back.hold_back(picked, words=cfg.ai_filter.enabled)
    shown.sort(key=lambda m: m.timestamp, reverse=True)
    agent = AgentFilter(cfg, [m.to_dict() for m in shown])
    items = [_item(agent, m, kids[m.source, m.external_id], tz) for m in shown]

    result: dict[str, Any] = {
        "as_of": _newest(evenings, tz),
        "days": days,
        "messages": items,
        "held_back": _held_back(held),
        "missing_days": _missing_days(cfg, first, now.date() - timedelta(days=1)),
    }
    notes = []
    if result["as_of"] is None:
        notes.append("The archive has no evening in these days: the evening run hasn't archived "
                     "any messages from them.")
    if result["missing_days"]:
        notes.append("The archive has no evening for " + ", ".join(result["missing_days"])
                     + ": the evening run archived nothing that day (a quiet evening, or the computer was "
                       "off or the run failed). Messages from such a day usually come in the next evening's.")
    if held:
        notes.append(_HELD_BACK_NOTE)
    notes += _filter_notes(cfg)
    result["notes"] = notes
    return result


_HELD_BACK_NOTE = ("Some messages were held back because they look sensitive (health, special support, "
                   "bullying, child welfare); they are counted in held_back with where to read them.")


def _filter_notes(cfg: Config) -> list[str]:
    """What the agent is told of how the AI filter for agents changed the result."""
    if not cfg.ai_filter.enabled:
        return []
    return [("" if cfg.ai_filter.agent_sees_names else
             "Other people are shown as placeholders such as \"classmate A\" or \"teacher B\", the "
             "same person with the same placeholder throughout this result. ")
            + "Phone numbers, email addresses, links and bank accounts are shown as [phone 1], [email 1], "
              "[link 1] and [bank account 1]."]


# ── brief

_MAX_DATES_LISTED = 31  # the most dates an unknown date's answer lists, newest first


def brief(cfg: Config, now: datetime, day: str | None = None) -> dict[str, Any]:
    """The archived Brief of the evening of `day` (YYYY-MM-DD), or of the latest, as the text its
    archive's `.md` has, through the AI filter for agents, with its Held-back Messages counted per
    Source. The text's people are masked as those of that evening's and the earlier evenings' messages
    a Brief can re-remind from."""
    today = now.astimezone(ZoneInfo(cfg.timezone)).date()
    days = _archived_days(cfg)
    if cfg.hosted:  # what the archive keeps, though the evening run hasn't pruned it yet (ADR 0057)
        days = [d for d in days if d >= _oldest_kept(cfg, today)]
    if day is None:
        if not days:
            return {"date": None, "as_of": None, "text": None, "held_back": [],
                    "notes": [f"The archive has no Brief yet: the evening run hasn't run{_here(cfg)} yet. "
                              "Once it has, its Brief is here."]}
        wanted = days[-1]
    else:
        try:
            wanted = date.fromisoformat(day) if isinstance(day, str) and len(day) == 10 else None
        except ValueError:
            wanted = None
        if wanted is None:
            raise ToolError("date must be a day as YYYY-MM-DD"
                            + (f", such as {days[-1].isoformat()}, the latest Brief's." if days else "."))
        if wanted not in days:
            raise ToolError(_no_brief_on(cfg, wanted, days, today))
    data = _archived(cfg, wanted)
    if data is None:
        raise ToolError(f"The Brief of {wanted.isoformat()} can't be read from the archive.")
    evening = _evening(wanted, data)
    messages = evening.messages
    the_brief, run_notes = from_archive(data.get("summary"))
    created = data.get("calendar_created")
    created = [c for c in created if isinstance(c, dict) and c.get("title") and c.get("start")] \
        if isinstance(created, list) else []
    markdown = archive.brief_markdown(cfg, wanted.isoformat(), the_brief, created)

    earlier = _evenings(cfg, wanted - timedelta(days=NIGHTS_BACK), wanted - timedelta(days=1))
    agent = AgentFilter(cfg, [*messages, *(m for e in earlier for m in e.messages)])
    named = run_notes.held_back
    held = _held_back(_held_in(cfg, messages, [i for i in named if isinstance(i, str)]
                               if isinstance(named, list) else None))
    notes = []
    if data.get("delivered") is False:
        notes.append("This Brief was never sent to the parents (the sending failed); its messages came again "
                     "in the next evening's Brief.")
    if held:
        notes.append(_HELD_BACK_NOTE)
    notes += _filter_notes(cfg)
    return {"date": wanted.isoformat(), "as_of": _iso(evening.at, ZoneInfo(cfg.timezone)),
            "text": agent.text(markdown), "held_back": held, "notes": notes}


def _here(cfg: Config) -> str:
    """Where the evening run runs, as a Brief's answer says it: nowhere a Hosted Household's parent
    would call "this computer"."""
    return "" if cfg.hosted else " on this computer"


def _oldest_kept(cfg: Config, today: date) -> date:
    """The oldest evening a Hosted Household's archive keeps, as archive.prune keeps it (ADR 0057)."""
    return today - timedelta(days=cfg.archive.keep_days)


def _no_brief_on(cfg: Config, wanted: date, days: list[date], today: date) -> str:
    """Why the archive has no Brief of `wanted`, and the dates it has Briefs for. A Hosted
    Household's archive keeps only its last days (ADR 0057)."""
    if not days:
        return (f"There is no Brief for {wanted.isoformat()}: the archive has no Brief yet, as the evening run "
                f"hasn't run{_here(cfg)} yet.")
    if wanted >= today:
        why = "that evening's run hasn't happened yet"
    elif cfg.hosted and wanted < _oldest_kept(cfg, today):
        why = f"this family's archive keeps Briefs for {cfg.archive.keep_days} days only"
    elif wanted < days[0]:
        why = f"Parent Recap's first Brief{_here(cfg)} is {days[0].isoformat()}'s"
    else:
        why = "the evening run archived nothing that day (a quiet evening, or the computer was off or the run failed)"
    newest = [d.isoformat() for d in reversed(days[-_MAX_DATES_LISTED:])]
    older = len(days) - len(newest)
    return (f"There is no Brief for {wanted.isoformat()}: {why}. The archive has Briefs for "
            + ", ".join(newest)
            + (f", and {older} older ones back to {days[0].isoformat()}." if older else "."))


def _held_in(cfg: Config, raw: list[dict[str, Any]], ids: list[str] | None) -> list[Message]:
    """The evening's Held-back Messages: those its Brief names as held back, or, in an archive
    from before it named them, those the AI filter holds back now."""
    messages = []
    for m in raw:
        try:
            messages.append(Message.from_dict(m))
        except (KeyError, TypeError, ValueError):
            continue
    if ids is not None:
        wanted = set(ids)
        return [m for m in messages if m.external_id in wanted]
    return held_back.hold_back(messages, words=cfg.ai_filter.enabled)[1]


def _item(agent: AgentFilter, m: Message, kid: str | None, tz: ZoneInfo) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ref": reference(m.source, m.external_id),
        "source": sources.label_of(m.source),
        "kid": kid,
        "date": m.timestamp.astimezone(tz).isoformat(timespec="minutes"),
        "sender": agent.sender(m.sender),
        "chat": agent.text(m.chat_name),
        "subject": agent.text(m.subject),
        "text": agent.text(m.body),
    }
    if not agent.enabled and m.url:
        out["url"] = m.url
    return {k: v for k, v in out.items() if v is not None or k in ("kid", "sender")}


def _held_back(held: list[Message]) -> list[dict[str, Any]]:
    """The Held-back Messages counted per Source, with where the parent reads them."""
    return [{"source": sources.label_of(name), "count": count,
             "where": f"Read them in {sources.label_of(name)} itself, or in the evening Brief, which lists them."}
            for name, count in Counter(m.source for m in held).items()]


# ── refresh


def refresh(cfg: Config, now: datetime, source: str | None = None) -> dict[str, Any]:
    """The refreshable Sources the Household reads, or the one `source`, read again now (ADR 0055):
    the Messages that came since the last evening run, through the AI filter for agents with the
    Held-back Messages only counted, the coming events the calendars give now, and each Source not
    read now with why. The evening run's state is read, never saved, so its seen marks stay as the
    run left them; the archive and the Linked Device's store are only read.

    On a Hosted Household it reads Wilma only, at most once every HOSTED_REFRESH_EVERY (ADR 0060):
    one sooner reads nothing and says when the last was and the next can be. A read that fails
    counts too, as it signed in all the same."""
    state = State(cfg.resolved_state_path())  # never saved
    tz = ZoneInfo(cfg.timezone)
    unread = sources.unread(cfg, state)
    made_of = _made_of(cfg)
    household = [s for s in sources.available() if s.connected(cfg) or s.name in unread or s.name in made_of]
    if source:
        wanted = sources.named(_source_named(source))
        if wanted not in household:
            raise ToolError(f"This family's Parent Recap doesn't read {wanted.label()}. It reads: "
                            + ", ".join(s.label() for s in household) + ".")
        if not _refreshable(cfg, wanted):
            raise ToolError(_not_refreshable(cfg, wanted, state, tz))
        household = [wanted]
    readable = [s.name for s in household if _refreshable(cfg, s) and s.name not in unread]
    waiting: list[str] = []  # what a Hosted Household's refresh would read, were it not too soon
    running: list[str] = []  # or were the evening run not reading it right now
    last_refresh = next_refresh = None
    if cfg.hosted and readable:
        last_refresh = _last_refresh(cfg)
        if run_lock.is_busy(cfg):
            # A second Wilma sign-in could end the evening run's session, and its Brief miss Wilma.
            running, readable = readable, []
        elif last_refresh is not None and timedelta(0) <= now - last_refresh < HOSTED_REFRESH_EVERY:
            waiting, readable = readable, []
            next_refresh = last_refresh + HOSTED_REFRESH_EVERY
        else:  # a time ahead of now, as after the clock was set back, doesn't hold refresh off
            _mark_refresh(cfg, now)  # before reading, so a read that fails or is stopped counts
            next_refresh = now + HOSTED_REFRESH_EVERY
    reading = cfg.model_copy(deep=True)  # each lookback reaches back to its last caught-up run
    run.catch_up_lookback(reading, state)
    coverage: dict[str, dict] = {}
    found, events = run.collect(reading, state, readable, coverage, refresh=True)

    not_refreshed = []
    for s in household:
        error = coverage.get(s.name, {}).get("error")
        if not _refreshable(cfg, s):
            why = _not_refreshable(cfg, s, state, tz)
        elif s.name in unread:
            why = f"{s.label()} can't be read now: it {unread[s.name].reason}, which the parent does on the setup page."
        elif s.name in running:
            why = (f"{s.label()} is being read by the evening run right now; refresh can read it again once that "
                   "run is done, in a few minutes. What the last evening run read of it is in recent_messages.")
        elif s.name in waiting and last_refresh and next_refresh:
            why = (f"{s.label()} was last read again at {last_refresh.astimezone(tz):%H:%M}, and can be read again "
                   f"from {next_refresh.astimezone(tz):%H:%M}. What the evening run read of it is in recent_messages.")
        elif error and cfg.hosted and next_refresh:
            why = (f"{s.label()} couldn't be read just now: {_failure(s, error)}. It can be read again from "
                   f"{next_refresh.astimezone(tz):%H:%M}; what the evening run read of it is in recent_messages.")
        elif error:
            why = (f"{s.label()} couldn't be read just now; try again later. What the evening run read of it "
                   "is in recent_messages.")
        else:
            continue
        not_refreshed.append({"source": s.label(), "why": why})

    new = _not_archived(cfg, found, now.astimezone(tz).date())
    kids = {(m.source, m.external_id): _kid_of(cfg, m) for m in new}
    shown, held = held_back.hold_back(new, words=cfg.ai_filter.enabled)
    shown.sort(key=lambda m: m.timestamp, reverse=True)
    agent = AgentFilter(cfg, [m.to_dict() for m in shown])
    since = _last_run(cfg, state)
    refreshed = [s.label() for s in household if s.name in coverage and not coverage[s.name]["error"]]
    if refreshed:
        notes = [(f"The messages are those that came since the last evening run ({_iso(since, tz)}); "
                  "recent_messages has the earlier ones. " if since else
                  "Parent Recap's evening run hasn't run yet, so the messages are all those of the last day or so. ")
                 + ("The events are the coming exams Wilma gives now, whether or not a Brief listed them."
                    if cfg.hosted else
                    "The events are the coming ones the calendars give now, whether or not a Brief listed them.")]
    else:
        notes = ["Nothing was read again now; not_refreshed says why. recent_messages and upcoming answer from "
                 "what the evening runs read."]
    if held:
        notes.append(_HELD_BACK_NOTE)
    if cfg.demo:
        notes.append("This is the Demo Household, a made-up family whose archive reads no Source, so refresh "
                     "has nothing new to give; the other tools answer from its archive.")
    notes += _filter_notes(cfg)
    result: dict[str, Any] = {
        "as_of": now.astimezone(tz).isoformat(timespec="seconds"),
        "since": _iso(since, tz),
        "refreshed": refreshed,
        "messages": [_item(agent, m, kids[m.source, m.external_id], tz) for m in shown],
        "events": [_event(cfg, agent, e) for e in sorted(events, key=lambda e: e.start)],
        "held_back": _held_back(held),
        "not_refreshed": not_refreshed,
        "notes": notes,
    }
    if cfg.hosted:
        result["next_refresh_at"] = _iso(next_refresh, tz)
    return result


def _not_refreshable(cfg: Config, source: sources.Source, state: State, tz: ZoneInfo) -> str:
    """Why `source` isn't read on a parent's request, and how fresh what the agent has of it is."""
    last = _last_read(cfg, state, source.name)
    fresh = (f"What it had is as of the last evening run that read it, {last.astimezone(tz):%Y-%m-%d %H:%M}"
             if last else "The evening run hasn't read it yet")
    if cfg.demo:
        return (f"{source.label()} can't be read again: this is the Demo Household, a made-up family whose "
                f"archive reads no Source. {fresh}; recent_messages gives it.")
    if cfg.hosted:
        return (f"{source.label()} can't be read again now: this hosted version reads only {_hosted_refreshed()} "
                f"again on request, and {source.label()} only in the evening run. {fresh}; recent_messages gives it.")
    return (f"{source.label()} can't be read again now: only the evening run reads it, as reading it has "
            "effects the family would notice (a sign-in that signs the parent out, or messages marked as "
            f"read that the evening Brief would then miss). {fresh}; recent_messages gives it.")


def _failure(source: sources.Source, error: str) -> str:
    """Why a Hosted Household's refresh couldn't read `source`, in one line and in the kind of words
    the Brief's coverage line uses."""
    return {"login": f"{source.label()} turned the sign-in down",
            "unreachable": f"the hosted server couldn't reach {source.label()}, and the maintainers know",
            }.get(render.problem(error)) or (error.splitlines() or [""])[0][:100]


def _refreshed_path(cfg: Config) -> Path:
    return cfg.resolved_state_path().parent / REFRESHED_FILE


def _last_refresh(cfg: Config) -> datetime | None:
    """When a Hosted Household's refresh last read, or None when it never did or that is unreadable."""
    try:
        at = datetime.fromisoformat(json.loads(_refreshed_path(cfg).read_text(encoding="utf-8"))["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return at if at.tzinfo else None


def _mark_refresh(cfg: Config, at: datetime) -> None:
    """Keeps `at` as when a Hosted Household's refresh last read. One that can't be kept reads
    nothing, or the 15 minutes wouldn't hold."""
    target = _refreshed_path(cfg)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f"{REFRESHED_FILE}.{os.getpid()}.partial")
        partial.write_text(json.dumps({"at": at.isoformat()}), encoding="utf-8")
        os.replace(partial, target)  # whole, so another request never reads half of it
    except OSError as e:
        log.warning("Agent Connector: couldn't keep when refresh last read (%s)", type(e).__name__)
        raise ToolError("Parent Recap can't read again just now; try again later. What the evening run read "
                        "is in recent_messages.") from None


def _not_archived(cfg: Config, found: list[Message], today: date) -> list[Message]:
    """The Messages of `found` that no evening the lookback reaches archived, each once. One the
    evening run read but didn't mark seen, as on an evening whose Brief wasn't sent, is archived."""
    first = today - timedelta(hours=run.MAX_CATCH_UP_HOURS, days=1)
    seen = {(m.get("source"), m.get("external_id")) for e in _evenings(cfg, first, today) for m in e.messages}
    out = []
    for m in found:
        if (m.source, m.external_id) not in seen:
            seen.add((m.source, m.external_id))
            out.append(m)
    return out


def _event(cfg: Config, agent: AgentFilter, e: CalendarEvent) -> dict[str, Any]:
    """A calendar's coming event as the agent reads it."""
    data = e.to_dict()
    out = {"source": sources.label_of(e.source), "kid": cfg.kid_called(e.kid) if e.kid else None,
           "title": agent.text(e.title), "start": data["start"], "end": data["end"],
           "location": agent.text(e.location), "description": agent.text(e.description) or None}
    return {k: v for k, v in out.items() if v is not None or k == "kid"}


# ── upcoming


def upcoming(cfg: Config, now: datetime, days: int = UPCOMING_DAYS, kid: str | None = None) -> dict[str, Any]:
    """What is coming up from today through the next `days` days, counting today, per Kid: the
    events, exams and Changed School Hours, and the Action Items due, through the AI filter for
    agents. The items are gathered as the Week Ahead gathers them (ADR 0053), from the archive
    alone: the Sources' events the evening Briefs listed and Wilma's exams and timetables, newest
    evening first, then the Briefs of the last evenings that reached the parents, each thing once.
    Wilma's homework is listed by when it is due, in place of a Brief's Action Item for it."""
    _check_days(days)
    want_kid = _kid_named(cfg, kid) if kid else None
    tz = ZoneInfo(cfg.timezone)
    today = now.astimezone(tz).date()
    window = [today + timedelta(days=n) for n in range(days)]
    evenings = _evenings(cfg, today - timedelta(days=week_ahead.NIGHTS_BACK), today)
    newest_first = list(reversed(evenings))

    messages: list[Message] = []
    seen: set[tuple[str, str]] = set()
    for evening in newest_first:
        for raw in evening.messages:
            try:
                m = Message.from_dict(raw)
            except (KeyError, TypeError, ValueError):
                continue
            if (m.source, m.external_id) not in seen:
                seen.add((m.source, m.external_id))
                messages.append(m)
    shown, held = held_back.hold_back(messages, words=cfg.ai_filter.enabled)

    # Wilma's exam Messages first, so an exam's ref is its Message's, as recent_messages gives it,
    # rather than the event the Brief listed for it. A Message counts from an evening whose Brief
    # never reached the parents too: it is what the Source said, as in recent_messages.
    source_events = [ev for m in shown if (ev := _exam_event(cfg, m, tz))]
    source_events += [ev for evening in newest_first if evening.delivered
                      for c in evening.calendar_created if (ev := _listed_event(c, tz))]
    told = [(e.day, from_archive(e.summary)[0]) for e in evenings if e.delivered]
    nights = [week_ahead.EarlierNight(day, brief) for (day, _), brief in zip(
        told, archive.without_settled(cfg, told, today.isoformat()))]
    week = week_ahead.household_items(cfg, window, source_events, Brief(), [], nights)

    agent = AgentFilter(cfg, [m for e in evenings for m in e.messages])
    kids = [k.called() for k in cfg.kids]
    rows: list[tuple[str | None, date, int, dict[str, Any]]] = []
    # Wilma's homework by when it is due: the day a Brief's Action Item for it gave, as the model read
    # the teacher's words, or else the day _homework_due reads from them. That Action Item is then
    # left out, so the homework shows once, by one date.
    homework = [m for m in shown if _homework_due(m)]
    keys = {(m.source, m.external_id) for m in homework}
    briefs_due: dict[tuple[str, str], date] = {}
    if homework:
        wide = [today + timedelta(days=n) for n in range(-week_ahead.NIGHTS_BACK, _HOMEWORK_DUE_WITHIN.days + 1)]
        for item in week_ahead.household_items(cfg, wide, [], Brief(), [], nights):
            if item.due and item.refs and set(item.refs) <= keys:
                for key in item.refs:
                    briefs_due.setdefault(key, item.day)
    homework_listed = False
    for m in homework:
        due = briefs_due.get((m.source, m.external_id)) or _homework_due(m)
        if due in window:
            homework_listed = True
            who = _kid_of(cfg, m)
            rows.append((who if who in kids else None, due, 1, _homework_item(agent, m, due)))
    for item in week:
        if item.due and item.refs and set(item.refs) <= keys:
            continue  # the Brief's Action Item for homework, listed as homework
        rows.append((item.kid if item.kid in kids else None, item.day, 1, _week_item(agent, item)))
    for who, hours, m in _changed_hours(cfg, shown, set(window)):
        rows.append((who, hours.day, 0, {
            "ref": reference(m.source, m.external_id), "kind": "school_hours", "date": hours.day.isoformat(),
            "source": sources.label_of(m.source),
            "text": f"School {hours.start}–{hours.end} (normally {hours.usual_start}–{hours.usual_end})"}))
    # The Changed School Hours first on their day, then the Week Ahead's own order.
    rows.sort(key=lambda r: (r[1], r[2]))
    groups = []
    for who in [*kids, None]:
        if want_kid and who not in (want_kid, None):
            continue
        got = [r[3] for r in rows if r[0] == who]
        if got:
            groups.append({"kid": who, "items": got})

    result: dict[str, Any] = {
        "as_of": _newest(evenings, tz),
        "days": days,
        "from": window[0].isoformat(),
        "to": window[-1].isoformat(),
        "kids": groups,
        "held_back": _held_back(held),
        "missing_days": _missing_days(cfg, today - timedelta(days=MISSING_DAYS_BACK), today - timedelta(days=1)),
    }
    notes = ["Each Kid's items are by date. An item with kid null is about the whole family or no one "
             "Kid. Items come from what Parent Recap already collected: the Sources' events and exams and "
             "the evening Briefs of the last four weeks. A to-do done since still shows, and something moved "
             "since may show on both days."]
    if homework_listed:
        notes.append("A homework item's date is when it is due, as Wilma gives homework no due date: the one the "
                     "evening Brief gave it, or the date or weekday its text names, or else the school day after "
                     "the lesson it was given in (given). Homework done since still shows.")
    if result["as_of"] is None:
        notes.append("The archive has no evening yet: the evening run hasn't archived anything, so nothing "
                     "is known to be coming up.")
    if result["missing_days"]:
        notes.append("The archive has no evening for " + ", ".join(result["missing_days"])
                     + ": the evening run archived nothing that day (a quiet evening, or the computer was "
                       "off or the run failed).")
    if held:
        notes.append("Some messages of these evenings were held back because they look sensitive (health, "
                     "special support, bullying, child welfare), so anything coming up in them isn't listed; "
                     "they are counted in held_back with where to read them.")
    result["notes"] = notes + _filter_notes(cfg)
    return result


def _listed_event(created: dict[str, Any], tz: ZoneInfo) -> CalendarEvent | None:
    """An event an evening Brief listed as new, as its archive keeps it, or None when its start
    can't be read. One archived before the list kept its Source has none."""
    try:
        text = str(created["start"])
        all_day = len(text) == 10
        start = datetime.combine(date.fromisoformat(text), datetime.min.time(), tz) if all_day \
            else datetime.fromisoformat(text)
    except (KeyError, ValueError):
        return None
    start = (start if start.tzinfo else start.replace(tzinfo=tz)).astimezone(tz)
    return CalendarEvent(str(created.get("source") or ""), str(created.get("external_id") or ""),
                         str(created.get("title") or ""), start, location=created.get("location"),
                         description=str(created.get("description") or ""), kid=created.get("kid"),
                         all_day=all_day)


def _exam_event(cfg: Config, m: Message, tz: ZoneInfo) -> CalendarEvent | None:
    """A Wilma exam Message as the all-day event on its day, or None for any other Message."""
    if m.source != "wilma" or m.metadata.get("wilma_kind") != "exam":
        return None
    try:
        day = date.fromisoformat(str(m.metadata.get("exam_date")))
    except ValueError:
        return None
    at = _EXAM_TIME.search(m.body or "")  # the collector's "Time: 08:30" line, when Wilma gives one
    return CalendarEvent("wilma", m.external_id, m.subject or "Exam",
                         datetime.combine(day, time(int(at[1]), int(at[2])) if at else time(0), tz),
                         kid=_kid_of(cfg, m), all_day=at is None)


_EXAM_TIME = re.compile(r"^Time: (\d{1,2})[:.](\d{2})\b", re.MULTILINE)

# What a teacher's homework text says it is due by (#1252): a day and month, "15.10." or
# "15.10.2026", or a school weekday as Finnish says "for Thursday", "torstaiksi".
_HOMEWORK_DATE = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(?:(\d{4})(?!\d))?")
# A number such as "kpl 3.4." or "s. 12.3." after one of these words is a chapter, page or exercise.
_NOT_A_DATE = re.compile(r"\b(?:kpl|kappale|luku|s|sivu|sivut|sivuja|teht|tehtävä|tehtävät|harj)\.?\s*$",
                         re.IGNORECASE)
# Monday to Friday as their "for …" form stems: keskiviikko (Wednesday) gives keskiviikoksi.
_WEEKDAYS_FI = ("maanantai", "tiistai", "keskiviiko", "torstai", "perjantai")
_HOMEWORK_WEEKDAY = re.compile(rf"\b({'|'.join(_WEEKDAYS_FI)})ksi\b", re.IGNORECASE)
# How far past its lesson a date in a homework's text may be to count as its due date, so a number
# _NOT_A_DATE misses, such as a chapter "3.2." in September, isn't read as one.
_HOMEWORK_DUE_WITHIN = timedelta(days=120)
_HOMEWORK_LINE = re.compile(r"^Homework: (.*)$", re.MULTILINE)


def _homework_due(m: Message) -> date | None:
    """When a Wilma homework Message is due, or None for any other Message. Wilma gives homework the
    date of its lesson only, so it is the date or weekday the teacher's text names after that
    lesson, or else the school day after it, when homework is usually due."""
    if m.source != "wilma" or m.metadata.get("wilma_kind") != "homework":
        return None
    try:
        lesson = date.fromisoformat(str(m.metadata.get("lesson_date")))
    except ValueError:
        return None
    text = _homework_text(m)
    for found in _HOMEWORK_DATE.finditer(text):
        if _NOT_A_DATE.search(text[:found.start()]):
            continue
        day, month, year = int(found[1]), int(found[2]), found[3]
        for y in ([int(year)] if year else [lesson.year, lesson.year + 1]):
            try:
                due = date(y, month, day)
            except ValueError:
                continue  # no such day that year; 29.2. may be the next
            if lesson < due <= lesson + _HOMEWORK_DUE_WITHIN:
                return due
    if weekday := _HOMEWORK_WEEKDAY.search(text):
        wanted = _WEEKDAYS_FI.index(weekday[1].casefold())
        return lesson + timedelta(days=(wanted - lesson.weekday() - 1) % 7 + 1)
    following = (lesson + timedelta(days=n) for n in range(1, 4))
    return next(day for day in following if day.weekday() < 5)


def _homework_text(m: Message) -> str:
    """What a homework Message says to do: its body's "Homework:" line, as the collector writes it."""
    found = _HOMEWORK_LINE.search(m.body or "")
    return found[1].strip() if found else (m.body or "")


def _homework_item(agent: AgentFilter, m: Message, due: date) -> dict[str, Any]:
    """A homework as the agent reads it: when it is due, the lesson it was given in, its subject,
    what to do and the ref recent_messages gives its Message."""
    out: dict[str, Any] = {
        "ref": reference(m.source, m.external_id),
        "kind": "homework",
        "date": due.isoformat(),
        "given": str(m.metadata.get("lesson_date")),
        "source": sources.label_of(m.source),
        "subject": agent.text((m.subject or "").removeprefix("Homework").lstrip(": ")) or None,
        "text": agent.text(_homework_text(m)),
    }
    return {k: v for k, v in out.items() if v is not None}


def _changed_hours(cfg: Config, messages: list[Message], window: set[date]
                   ) -> list[tuple[str | None, school_hours.SchoolHours, Message]]:
    """The Changed School Hours Wilma's timetable Messages gave for a day in `window`, each Kid's
    day once, from the newest Message (ADR 0054)."""
    out, seen = [], set()
    for m in sorted(messages, key=lambda m: m.timestamp, reverse=True):
        for data in m.metadata.get(school_hours.KEY) or []:
            hours = school_hours.SchoolHours.from_dict(data)
            if hours is None or hours.day not in window:
                continue
            if (hours.kid, hours.day) not in seen:  # two students no Kid matches stay two
                seen.add((hours.kid, hours.day))
                out.append((_kid_by_name(cfg, hours.kid), hours, m))
    return out


def _week_item(agent: AgentFilter, item: week_ahead.WeekItem) -> dict[str, Any]:
    """One Week Ahead item as the agent reads it: what it is, its day and time, its Source and a
    ref, the same as recent_messages gives the Message it comes from."""
    if item.due:
        kind = "due"
    elif any(source == "wilma" and ext.startswith("exam:") for source, ext in item.refs):
        kind = "exam"
    else:
        kind = "event"
    known = [(s, e) for s, e in item.refs if sources.named(s)]
    ref = reference(*known[0]) if known else "u-" + hashlib.sha256(
        f"{kind}\0{item.day}\0{item.kid}\0{item.text}".encode()).hexdigest()[:12]
    out: dict[str, Any] = {
        "ref": ref,
        "kind": kind,
        "date": item.day.isoformat(),
        "time": item.time,
        "source": sources.label_of(known[0][0]) if known else None,
        "text": agent.text(item.text),
        "detail": agent.text(item.detail) or None,
    }
    return {k: v for k, v in out.items() if v is not None or k == "source"}


# ── school_record, a Live Read (ADR 0063)


def school_record(cfg: Config, now: datetime, days: int = SCHOOL_RECORD_DAYS, kid: str | None = None
                  ) -> dict[str, Any]:
    """A Hosted Household's Kids' grades and lesson notes of the last `days` days, counting today,
    their whole gradebooks and the printouts Wilma lists, each printout with a ref
    (printout_reference), read from Wilma now on its existing Wilma session within the Live Reads'
    limits (live_reads.py), through the AI filter for agents: the Kids by name, teachers as
    placeholders, and a lesson note, gradebook row or printout title that looks sensitive held back
    and only counted. Grades are shown. Only graded exams, and only gradebook rows with a grade or
    one below them, are listed. Nothing read is kept or logged, and no printout is downloaded."""
    from .collectors import wilma

    _check_days(days)
    want_kid = _kid_named(cfg, kid) if kid else None
    source = _wilma_read(cfg, "no grades or lesson notes")
    tz = ZoneInfo(cfg.timezone)
    now = now.astimezone(tz)
    first, today = now.date() - timedelta(days=days - 1), now.date()
    if cfg.demo:  # made up, as its archive is, and no Wilma read (#1256)
        from .demo import hosted as demo
        record = demo.school_record(now, cfg.timezone)
    else:
        try:
            with live_reads.one(cfg, now, _last_refresh(cfg)):
                record = wilma.school_record(cfg, first, today)
        except live_reads.Refused as e:
            raise ToolError(e.said(tz)) from None
        except wilma.WilmaError as e:
            raise ToolError(f"Wilma couldn't be read just now: {_failure(source, str(e))}. Try again later; what "
                            "the evening runs read is in recent_messages.") from None

    def in_span(item: dict[str, Any]) -> date | None:
        try:
            day = date.fromisoformat(str(item.get("date") or ""))
        except ValueError:
            return None
        return day if first <= day <= today else None

    def kid_of(student: dict[str, Any]) -> str:
        name = student.get("name")
        return _kid_by_name(cfg, name) or str(name or "")

    grades = [(kid_of(s), day, g) for s, g in record.grades
              if (day := in_span(g)) and _given(g.get("grade"), g.get("verbalGrade"))]
    notes: list[tuple[str, date, Message]] = []
    for n, (student, note) in enumerate(record.notes):
        if (day := in_span(note)) is not None:
            notes.append((kid_of(student), day, _lesson_note(n, student, note, now)))
    if want_kid:
        grades = [g for g in grades if g[0] == want_kid]
        notes = [n for n in notes if n[0] == want_kid]
    shown, held = held_back.hold_back([m for _, _, m in notes], words=cfg.ai_filter.enabled)
    kept = {id(m) for m in shown}
    held_rows: list[int] = []  # a 1 for each gradebook row held back (_gradebook_row)
    gradebooks = [(kid_of(s), r) for s, r in record.gradebook or [] if _graded(r)]
    printouts = [(kid_of(s), s, p) for s, p in record.printouts or []
                 if _str(p.get("id")) and _str(p.get("title"))]
    if want_kid:
        gradebooks = [g for g in gradebooks if g[0] == want_kid]
        printouts = [p for p in printouts if p[0] == want_kid]
    sensitive = cfg.ai_filter.enabled
    held_printouts = [p for p in printouts if sensitive and held_back.sensitive(_str(p[2].get("title")))]
    printouts = [p for p in printouts if p not in held_printouts]
    agent = AgentFilter(cfg, [*({"source": "wilma", "sender": g.get("teacher")} for _, _, g in grades),
                              *(m.to_dict() for m in shown)])

    listed = [want_kid] if want_kid else [k.called() for k in cfg.kids]
    listed += sorted({who for who, _, _ in [*grades, *notes] if who not in listed})
    kids = []
    for who in listed:
        kids.append({
            "kid": who,
            "grades": [_grade(agent, day, g) for k, day, g in sorted(grades, key=lambda g: g[1], reverse=True)
                       if k == who],
            "lesson_notes": [_note(agent, day, m) for k, day, m in sorted(notes, key=lambda n: n[1], reverse=True)
                             if k == who and id(m) in kept],
            "gradebook": [r for k, row in gradebooks if k == who
                          if (r := _gradebook_row(agent, row, sensitive, held_rows)) is not None],
            "printouts": [{"title": agent.text(_str(p.get("title"))),
                           "ref": printout_reference(_str(s.get("studentNumber")) or "", _str(p.get("id")) or "")}
                          for k, s, p in printouts if k == who],
        })
    notes_said = [f"{_read_now(cfg)} grades lists the exams of these days that "
                  "have a grade; lesson_notes are what teachers marked for a lesson, such as an absence, a late "
                  "arrival, forgotten homework or feedback. gradebook is the whole of Wilma's gradebook "
                  "(Suoritukset), not only these days: each subject with its course, term and report-card grades, "
                  "the rows without a grade left out. printouts are the documents Wilma offers as PDFs "
                  "(Tulosteet), such as a report card, each with a ref; open gives what one says by its ref."]
    unread = [what for what, got in (("gradebook", record.gradebook), ("printouts", record.printouts)) if got is None]
    if unread:
        notes_said.append(f"Wilma's {' and '.join(unread)} couldn't be read just now, so "
                          f"{'they are' if len(unread) > 1 else 'it is'} empty here; the rest was read.")
    if record.problems:
        notes_said.append("One of this family's Wilma sign-ins couldn't be read just now, so its Kids may be "
                          "missing here.")
    if held or held_rows or held_printouts:
        notes_said.append("Some lesson notes, gradebook rows or printouts were held back because they look "
                          "sensitive (health, special support, bullying, child welfare); they are counted in "
                          "held_back with where to read them.")
    held_said = [(len(held), "lesson notes (Tuntimerkinnät)"), (len(held_rows), "gradebook (Suoritukset)"),
                 (len(held_printouts), "printouts (Tulosteet)")]
    return {
        "as_of": now.isoformat(timespec="seconds"),
        "days": days,
        "from": first.isoformat(),
        "to": today.isoformat(),
        "kids": kids,
        "held_back": [{"source": source.label(), "count": count, "where": f"Read them in Wilma itself, on its {where}."}
                      for count, where in held_said if count],
        "notes": notes_said + _filter_notes(cfg),
    }


def _read_now(cfg: Config) -> str:
    """Where a Live Read's answer came from: Wilma now, or for the Demo Household its made-up data
    (#1256)."""
    return ("This is the Demo Household, a made-up family: this is made up as its archive is, and no Wilma was "
            "read." if cfg.demo else "Read from Wilma now (as_of); nothing of it is kept.")


def printout_reference(student_number: str, printout_id: str) -> str:
    """A Wilma printout's stable reference, which `open` takes (#1255): the same for it in every
    result, one for each Kid it is listed under, and without Wilma's id or the student number."""
    return "p-" + hashlib.sha256(f"wilma\0printout\0{student_number}\0{printout_id}".encode()).hexdigest()[:12]


# ── open, a Live Read of news items (ADR 0063)

_MESSAGE_REF = re.compile(r"m-[0-9a-f]{12}")
_PRINTOUT_REF = re.compile(r"p-[0-9a-f]{12}")
_FILE_REF = re.compile(r"(m-[0-9a-f]{12})/([0-9]{1,3})")  # a news item's file on Wilma: its ref, then its number
FILE_MOST = 5 * 1024 * 1024  # the largest file open gives, as text or as it is (ADR 0063)
FILE_MOST_SAID = "5 MB"
TEXT_MOST = 60_000  # the most characters of a file's text open gives
PDF_PAGES = 100  # the most pages of a PDF whose text open reads
OPEN_FOLDER = "agent-connector-open"  # where the wilma CLI saves a download, for the call only
MORE_CONTENT = "_more_content"  # a result's content beyond its text, such as a file: never structured


def open_ref(cfg: Config, now: datetime, ref: Any) -> dict[str, Any]:
    """The whole Wilma message or news item a ref of recent_messages, upcoming or refresh names,
    through the AI filter for agents, a Held-back Message only counted. It never marks anything
    read in Wilma: Wilma marks a message read whenever its text is read, so a message's text comes
    from the archive only, and one not archived yet is said to be still unread (or already read),
    with refresh as the parent's choice. A news item has no read state, so it is read whole from
    Wilma now, a Live Read within live_reads.py's limits; so is the list that finds an item not
    archived. Wilma's other archived items (exams, homework, lesson notes, the timetable) come from
    the archive. Nothing read is kept or logged."""
    from .collectors import wilma

    if not isinstance(ref, str) or not ref.strip():
        raise ToolError("open needs a ref: the ref of a Wilma message or news item, as recent_messages, upcoming "
                        "and refresh give them.")
    ref = ref.strip()
    if _PRINTOUT_REF.fullmatch(ref):
        return _open_printout(cfg, now, ref)
    if file := _FILE_REF.fullmatch(ref):
        return _open_news_file(cfg, now, ref, file.group(1), int(file.group(2)))
    if not _MESSAGE_REF.fullmatch(ref):
        raise ToolError(f"{ref!r} isn't a ref open takes: it opens a Wilma message or news item by the ref "
                        "recent_messages, upcoming and refresh give it, such as m-0123456789ab, a news item's "
                        "file by the ref open gives it, such as m-0123456789ab/1, and a printout by the ref "
                        "school_record gives it, such as p-0123456789ab.")
    tz = ZoneInfo(cfg.timezone)
    now = now.astimezone(tz)
    found = _archived_ref(cfg, ref)
    if found is not None:
        m, evening = found
        if m.source != "wilma":
            label = sources.label_of(m.source)
            raise ToolError(f"This ref is a {label} item's. Only Wilma's messages and news items open here; "
                            f"recent_messages gives the {label} item as the evening run archived it.")
        if _wilma_kind(m) != "news" or not (m.metadata.get("raw_id") and m.metadata.get("student_number")):
            return _opened(cfg, m, _iso(evening.at, tz), "archive", tz)
    if cfg.demo:  # its archive is all it has: no Wilma is read (#1256)
        raise ToolError(f"No Wilma message or news item has the ref {ref} in this family's archive. "
                        "recent_messages and upcoming give the refs there are.")

    try:
        source = _wilma_read(cfg, "no Wilma message or news item")
    except ToolError as e:
        raise ToolError(f"{ref} can't be opened now. {e}") from None
    try:
        with live_reads.one(cfg, now, _last_refresh(cfg)), wilma.signed_in(cfg):
            if found is not None:
                m = found[0]
                live = wilma.news_item(cfg, m.external_id, m.metadata["raw_id"],
                                       {"studentNumber": m.metadata["student_number"], "name": m.kid_hint},
                                       m.timestamp)
            else:
                item = wilma.listed(cfg, lambda key: reference("wilma", key) == ref)
                if item is None:
                    raise ToolError(f"No Wilma message or news item has the ref {ref}: it is neither in this "
                                    "family's archive nor among what Wilma lists now, so it may be older than the "
                                    "archive keeps or gone from Wilma. recent_messages and upcoming give the refs "
                                    "there are.")
                if item.kind == "message":
                    return _not_archived_message(cfg, ref, item, now)
                live = wilma.news_item(cfg, item.key, item.item.get("wilmaId"), item.student, now)
    except live_reads.Refused as e:
        raise ToolError(e.said(tz)) from None
    except wilma.WilmaError as e:
        raise ToolError(f"Wilma couldn't be read just now: {_failure(source, str(e))}. Try again later; what "
                        "the evening runs read is in recent_messages.") from None
    return _opened(cfg, live, now.isoformat(timespec="seconds"), "Wilma", tz)


def _wilma_read(cfg: Config, nothing: str) -> sources.Source:
    """The Wilma Source, when this Household reads it and it can be read now; else a ToolError,
    which says the Household has `nothing` when it doesn't read Wilma."""
    source = sources.named("wilma")
    if cfg.demo and source is not None:  # its Wilma is made up, and never read (#1256)
        return source
    state = State(cfg.resolved_state_path())  # never saved
    unread = sources.unread(cfg, state)
    if source is None or not (source.connected(cfg) or source.name in unread):
        raise ToolError(f"This family's Parent Recap doesn't read Wilma, so it has {nothing} to give.")
    if source.name in unread:
        raise ToolError(f"Wilma can't be read now: it {unread[source.name].reason}, which the parent asks the "
                        "Parent Recap team about.")
    return source


def _archived_ref(cfg: Config, ref: str) -> tuple[Message, _Evening] | None:
    """The archived Message whose ref is `ref`, with the newest evening that archived it, or None."""
    days = _archived_days(cfg)
    for evening in reversed(_evenings(cfg, days[0], days[-1]) if days else []):
        for raw in evening.messages:
            if reference(str(raw.get("source")), str(raw.get("external_id"))) != ref:
                continue
            try:
                return Message.from_dict(raw), evening
            except (KeyError, TypeError, ValueError):
                continue
    return None


def _wilma_kind(m: Message) -> str:
    """What kind of Wilma item `m` is: message, news, exam, homework, note or the timetable's."""
    kind = m.metadata.get("wilma_kind")
    return kind if isinstance(kind, str) and kind else m.external_id.split(":", 1)[0]


def _opened(cfg: Config, m: Message, as_of: str | None, read_from: str, tz: ZoneInfo) -> dict[str, Any]:
    """The Wilma item `m`, whole, as open gives it: through the AI filter for agents, or only
    counted when it is held back."""
    shown, held = held_back.hold_back([m], words=cfg.ai_filter.enabled)
    head = {"as_of": as_of, "ref": reference(m.source, m.external_id), "source": sources.label_of(m.source),
            "kind": _wilma_kind(m)}
    if held:
        return _held_item(head, held)
    agent = AgentFilter(cfg, [m.to_dict() for m in shown])
    whence = ("Its text is as the evening run archived it, on the evening of as_of; open never reads a Wilma "
              "message from Wilma itself." if read_from == "archive" else
              "Read from Wilma now (as_of), whole; nothing of it is kept.")
    notes = [whence]
    ref = head["ref"]
    files = [f for f in m.metadata.get("files") or [] if isinstance(f, dict) and isinstance(f.get("number"), int)]
    attachments = [{"name": agent.text(str(f.get("label") or "")), "ref": f"{ref}/{f['number']}"} for f in files]
    if attachments:
        notes.append("attachments are this news item's files on Wilma, such as a letter or a form; open gives one "
                     "by its ref, read from Wilma now.")
    if linked := _wilma_files_linked(m):
        notes.append(f"Its text links {linked} file{'s' if linked > 1 else ''} on Wilma, which open can't give: the "
                     "wilma CLI can't fetch the files of a Wilma message, so the parent opens "
                     f"{'them' if linked > 1 else 'it'} from the message in Wilma (Viestit).")
    return {**head, **_item(agent, m, _kid_of(cfg, m), tz), **({"attachments": attachments} if attachments else {}),
            "opened": True, "read_from": read_from, "held_back": [], "notes": [*notes, *_filter_notes(cfg)]}


def _held_item(head: dict[str, Any], held: list[Message]) -> dict[str, Any]:
    """What open says of a held-back Wilma item, or of a file of one (#1327): only counted."""
    return {**head, "opened": False, "held_back": _held_back(held), "notes": [_HELD_BACK_NOTE]}


def _wilma_files_linked(m: Message) -> int:
    """How many links of a Wilma message's text go to a file on the Wilma it came from."""
    from urllib.parse import urlsplit

    if _wilma_kind(m) != "message" or not isinstance(m.metadata.get("wilma_url"), str):
        return 0
    host = urlsplit(m.metadata["wilma_url"]).netloc.lower()
    return len({u for u in re.findall(r"https://[^\s()<>\"]+", m.body or "")
                if host and urlsplit(u).netloc.lower() == host and re.search(r"/(attachment|files?)/", u)})


def _not_archived_message(cfg: Config, ref: str, item: Any, now: datetime) -> dict[str, Any]:
    """What open says of a Wilma message that came after the last evening run, which it doesn't
    read: Wilma would mark it read. Whether Wilma shows it as unread, and the parent's choices."""
    from .collectors import wilma

    tz = ZoneInfo(cfg.timezone)
    sent = wilma._parse_ts(item.item.get("sentAt"))
    unread = item.item.get("unread") is not False
    why = ("This Wilma message came after the last evening run, so Parent Recap hasn't archived its text, and open "
           "never reads a message from Wilma: Wilma marks a message read whenever its text is read. ")
    if unread:
        why += ("It is still unread in Wilma. refresh would read it, and Wilma would then mark it read, as it does "
                "when the evening run reads it: that is the parent's choice. Otherwise the parent reads it in Wilma, "
                "or open gives it after the next evening run.")
    else:
        why += ("Wilma shows it as already read in Wilma, so refresh, which reads the messages that came since the "
                "last evening run, gives its text; otherwise open gives it after the next evening run.")
    return {"as_of": now.isoformat(timespec="seconds"), "ref": ref, "source": "Wilma", "kind": "message",
            "kid": _kid_by_name(cfg, item.student.get("name")),
            "date": sent.astimezone(tz).isoformat(timespec="minutes") if sent else None,
            "opened": False, "held_back": [], "notes": [why]}


# ── open, a Live Read of a news item's file or a printout (#1255, ADR 0063)

def _open_news_file(cfg: Config, now: datetime, ref: str, item_ref: str, number: int) -> dict[str, Any]:
    """The file `number` of the Wilma news item `item_ref`, read from Wilma now, as open gives a file
    (_file_answer). A news item has no read state in Wilma, so reading its file changes nothing
    there. Only a news item's files on Wilma open: the wilma CLI can't fetch a message's. A file of
    a news item the archive holds back is only counted, as open says of the item (#1327). The Demo
    Household's are made up, as its archive is, and no Wilma is read (#1256)."""
    tz = ZoneInfo(cfg.timezone)
    now = now.astimezone(tz)
    found = _archived_ref(cfg, item_ref)
    news: Message | None = None
    if found is not None:
        m = found[0]
        if m.source != "wilma":
            raise ToolError(f"This ref is of a {sources.label_of(m.source)} item's file, and only the files of "
                            "Wilma's news items open here.")
        if _wilma_kind(m) != "news":
            raise ToolError(_MESSAGE_FILES.format(ref=item_ref, kind=f"Wilma {_wilma_kind(m)}"))
        if held := held_back.hold_back([m], words=cfg.ai_filter.enabled)[1]:
            return _held_item({"as_of": now.isoformat(timespec="seconds"), "ref": ref,
                               "source": sources.label_of(m.source), "kind": "attachment"}, held)
        if cfg.demo or (m.metadata.get("raw_id") and m.metadata.get("student_number")):
            news = m
    try:
        source = _wilma_read(cfg, "no Wilma news item")
    except ToolError as e:
        raise ToolError(f"{ref} can't be opened now. {e}") from None
    if cfg.demo:
        from .demo import hosted as demo
        if news is None:
            raise ToolError(f"No Wilma news item has the ref {item_ref} in this family's archive, so it has no file "
                            f"{number}. recent_messages and upcoming give the refs there are.")
        got = demo.news_file(news.external_id, number, now, cfg.timezone)
        if got is None:
            raise ToolError(_NO_FILE.format(ref=item_ref, number=number))
    else:
        got, news = _news_file_from_wilma(cfg, now, source, item_ref, number, news)
    agent = _file_filter(cfg, now, [news])
    where = f"among the news items (Tiedotteet), on the news item \"{agent.text(news.subject) or ''}\""
    return _file_answer(cfg, now, ref, "attachment", got, news, agent, where,
                        {"news_item": {"ref": item_ref, "subject": agent.text(news.subject)}})


def _news_file_from_wilma(cfg: Config, now: datetime, source: sources.Source, item_ref: str, number: int,
                          news: Message | None) -> tuple[Any, Message]:
    """The file `number` of the Wilma news item `item_ref`, `news` when the archive has it, read
    from Wilma now within live_reads.py's limits, with the news item."""
    from .collectors import wilma

    tz = ZoneInfo(cfg.timezone)
    try:
        with live_reads.one(cfg, now, _last_refresh(cfg)), wilma.signed_in(cfg), _download_folder(cfg) as folder:
            if news is None:
                item = wilma.listed(cfg, lambda key: reference("wilma", key) == item_ref)
                if item is None:
                    raise ToolError(f"No Wilma news item has the ref {item_ref}, so it has no file {number}: it is "
                                    "neither in this family's archive nor among what Wilma lists now. "
                                    "recent_messages and upcoming give the refs there are.")
                if item.kind == "message":
                    raise ToolError(_MESSAGE_FILES.format(ref=item_ref, kind="Wilma message"))
                news = Message(source="wilma", external_id=item.key, timestamp=now, sender=item.item.get("author"),
                               subject=str(item.item.get("title") or ""), chat_name="news",
                               kid_hint=item.student.get("name"),
                               metadata={"wilma_kind": "news", "raw_id": item.item.get("wilmaId"),
                                         "student_number": item.student.get("studentNumber")})
            got = wilma.download_news_file(cfg, news.metadata["raw_id"], number, news.metadata["student_number"],
                                           folder, FILE_MOST)
    except live_reads.Refused as e:
        raise ToolError(e.said(tz)) from None
    except wilma.WilmaError as e:
        if e.code == "not_found":
            raise ToolError(_NO_FILE.format(ref=item_ref, number=number)) from None
        raise ToolError(f"Wilma couldn't be read just now: {_failure(source, str(e))}. Try again later.") from None
    return got, news


_NO_FILE = "The Wilma news item {ref} has no file {number}: open {ref} lists its files with their refs."

_MESSAGE_FILES = ("{ref} is a {kind}'s ref, and only a Wilma news item's files open here: the wilma CLI can't "
                  "fetch the files a Wilma message links, so the parent opens them from the message in Wilma "
                  "(Viestit).")


def _open_printout(cfg: Config, now: datetime, ref: str) -> dict[str, Any]:
    """The Wilma printout whose ref school_record gave, read from Wilma now, as open gives a file
    (_file_answer). Wilma lists the printouts again to find it; one whose title looks sensitive is
    only counted and never downloaded, as school_record holds its title back. The Demo Household's
    are made up, as its archive is, and no Wilma is read (#1256)."""
    from .collectors import wilma
    from .demo import hosted as demo

    tz = ZoneInfo(cfg.timezone)
    now = now.astimezone(tz)
    try:
        source = _wilma_read(cfg, "no Wilma printouts")
    except ToolError as e:
        raise ToolError(f"{ref} can't be opened now. {e}") from None
    head = {"as_of": now.isoformat(timespec="seconds"), "ref": ref, "source": source.label(), "kind": "printout"}
    try:
        with ExitStack() as reading:
            if cfg.demo:
                listed = demo.school_record(now, cfg.timezone).printouts or []
            else:
                reading.enter_context(live_reads.one(cfg, now, _last_refresh(cfg)))
                reading.enter_context(wilma.signed_in(cfg))
                folder = reading.enter_context(_download_folder(cfg))
                listed = wilma.printouts(cfg)
            hit = next(((s, p) for s, p in listed
                        if printout_reference(_str(s.get("studentNumber")) or "", _str(p.get("id")) or "") == ref),
                       None)
            if hit is None:
                raise ToolError(f"No printout Wilma lists now has the ref {ref}: Wilma may no longer offer it. "
                                "school_record gives the refs of the printouts Wilma lists now.")
            student, printout = hit
            title = _str(printout.get("title")) or ""
            kid = _kid_by_name(cfg, student.get("name"))
            if cfg.ai_filter.enabled and held_back.sensitive(title):
                return {**head, "kid": kid, "opened": False, "held_back": [_PRINTOUT_HELD], "notes": [_HELD_FILE]}
            got = (demo.printout(printout.get("id"), now, cfg.timezone) if cfg.demo else
                   wilma.download_printout(cfg, printout.get("id"), student.get("studentNumber"), folder, FILE_MOST))
    except live_reads.Refused as e:
        raise ToolError(e.said(tz)) from None
    except wilma.WilmaError as e:
        raise ToolError(f"Wilma couldn't be read just now: {_failure(source, str(e))}. Try again later.") from None
    printout_message = Message(source="wilma", external_id=f"printout:{printout.get('id')}", timestamp=now,
                               subject=title, chat_name="printout", kid_hint=student.get("name"),
                               metadata={"wilma_kind": "printout"})
    agent = _file_filter(cfg, now, [])
    return _file_answer(cfg, now, ref, "printout", got, printout_message, agent,
                        f"among the printouts (Tulosteet), as \"{agent.text(title)}\"",
                        {"title": agent.text(title)})


_PRINTOUT_HELD = {"source": "Wilma", "count": 1, "where": "Read it in Wilma itself, on its printouts (Tulosteet)."}
_HELD_FILE = ("It was held back because it looks sensitive (health, special support, bullying, child welfare); "
              "held_back says where to read it.")


@contextmanager
def _download_folder(cfg: Config) -> Iterator[Path]:
    """An empty folder, the Household's own, for the wilma CLI to save one download in, which only
    the call reads: removed when the call ends, and before, in case a call that was stopped left
    one. Live Reads run one at a time, so no other call uses it."""
    folder = cfg.resolved_state_path().with_name(OPEN_FOLDER)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(mode=0o700, parents=True)
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _file_filter(cfg: Config, now: datetime, messages: list[Message]) -> AgentFilter:
    """The AI filter for agents of a file's text: it masks the people of `messages` and of the
    evenings the archive has from the last two weeks, such as the teachers who write to the
    family, as the Brief does."""
    today = now.date()
    archived = [m for e in _evenings(cfg, today - timedelta(days=14), today) for m in e.messages]
    return AgentFilter(cfg, [*(m.to_dict() for m in messages), *archived])


def _file_answer(cfg: Config, now: datetime, ref: str, kind: str, got: Any, about: Message, agent: AgentFilter,
                 where: str, more: dict[str, Any]) -> dict[str, Any]:
    """What open gives of a file read from Wilma now: a text file's or a PDF's text, through the
    AI filter for agents and only counted when it looks sensitive; another file as it is, as an
    embedded resource, up to FILE_MOST; or a note saying where in Wilma it is. `about` is the
    news item it belongs to or the printout, which the sensitive-words check reads the text as, and
    `where` where in Wilma the parent finds it. Nothing of it is kept or logged."""
    where_in, where = where, f"in Wilma {where}"
    head = {"as_of": now.isoformat(timespec="seconds"), "ref": ref, "source": "Wilma", "kind": kind,
            "kid": _kid_of(cfg, about)}
    if got.web_page:
        return {**head, **more, "opened": False, "held_back": [],
                "notes": [f"This link answers with a web page, not a file, so open can't give it: the parent opens "
                          f"it {where}."]}
    file = {"name": agent.text(got.label), "type": got.content_type, "size_bytes": got.size}
    if got.data is None:
        return {**head, **more, "file": file, "opened": False, "held_back": [],
                "notes": [f"The file is larger than {FILE_MOST_SAID}, the most open gives, so it wasn't read: the "
                          f"parent finds it {where}, as \"{file['name']}\"."]}
    notes = [_read_now(cfg)]
    text = _file_text(got)
    if text is None:
        resource = {"type": "resource", "resource": {
            "uri": f"parent-recap://wilma/{ref}", "mimeType": got.content_type or "application/octet-stream",
            "blob": base64.b64encode(got.data).decode("ascii")}}
        said = "The file is given as it is, as an embedded resource after this text"
        said += (": the AI filter for agents reads text only, so nothing in the file is replaced." if
                 cfg.ai_filter.enabled else ".")
        return {**head, **more, "file": file, "opened": True, "read_from": "Wilma", "held_back": [],
                "notes": [*notes, said, *_filter_notes(cfg)], MORE_CONTENT: [resource]}
    checked = Message(source=about.source, external_id=about.external_id, timestamp=about.timestamp,
                      sender=about.sender, subject=about.subject, body=text, chat_name=about.chat_name,
                      kid_hint=about.kid_hint, metadata=about.metadata)
    if held_back.hold_back([checked], words=cfg.ai_filter.enabled)[1]:
        where_held = (_PRINTOUT_HELD if kind == "printout" else
                      {"source": "Wilma", "count": 1, "where": f"Read it in Wilma itself, {where_in}."})
        return {**head, "opened": False, "held_back": [where_held], "notes": [_HELD_FILE]}
    if len(text) > TEXT_MOST:
        text = text[:TEXT_MOST]
        notes.append(f"The file's text is cut after its first {TEXT_MOST} characters; the parent reads the rest "
                     f"{where}.")
    return {**head, **more, "file": file, "text": agent.text(text), "opened": True, "read_from": "Wilma",
            "held_back": [], "notes": [*notes, *_filter_notes(cfg)]}


def _file_text(got: Any) -> str | None:
    """A file's text when it is a text file or a PDF with text, or None for any other file, such as
    an image or a scanned PDF."""
    content_type = (got.content_type or "").lower()
    if content_type.startswith("text/"):
        return got.data.decode("utf-8", errors="replace").replace("\r\n", "\n").strip()
    if content_type == "application/pdf" or got.data.startswith(b"%PDF-"):
        return _pdf_text(got.data)
    return None


def _pdf_text(data: bytes) -> str | None:
    """The text of a PDF's first PDF_PAGES pages, or None when it has no text to speak of, as a
    scanned letter has, or can't be read."""
    import pypdf

    logging.getLogger("pypdf").setLevel(logging.ERROR)  # its warnings may quote the file
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            return None
        pages = [(page.extract_text() or "").strip() for page in reader.pages[:PDF_PAGES]]
    except Exception:  # noqa: BLE001 - a PDF pypdf can't read is given as it is
        return None
    text = "\n\n".join(p for p in pages if p)
    return text if sum(c.isalnum() for c in text) >= 20 else None


def _graded(row: Any) -> bool:
    """Whether a gradebook row, or a row below it, has a grade."""
    return isinstance(row, dict) and (_given(row.get("grade"))
                                      or any(_graded(c) for c in row.get("children") or []))


def _gradebook_row(agent: AgentFilter, row: dict[str, Any], sensitive: bool, held: list[int]
                   ) -> dict[str, Any] | None:
    """A gradebook row as the agent reads it, with the rows below it that have a grade, or None for
    one without a grade or held back: when `sensitive`, a row whose name looks sensitive (such as
    special education) is held back with the rows below it, and counted in `held`."""
    name = _str(row.get("name"))
    if not _graded(row) or not name:
        return None
    if sensitive and held_back.sensitive(name):
        held.append(1)
        return None
    children = [r for c in row.get("children") or [] if isinstance(c, dict)
                if (r := _gradebook_row(agent, c, sensitive, held)) is not None]
    out = {"name": agent.text(name), "code": _str(row.get("code")), "grade": _str(row.get("grade")),
           "credits": _str(row.get("credits")), "date": _str(row.get("date")), "children": children or None}
    return {k: v for k, v in out.items() if v is not None}


def _given(*grades: Any) -> bool:
    return any(isinstance(g, (str, int, float)) and not isinstance(g, bool) and str(g).strip() for g in grades)


def _lesson_note(n: int, student: dict[str, Any], note: dict[str, Any], now: datetime) -> Message:
    """A lesson note as a Message, as the evening run makes it (collectors/wilma.py), for the AI filter's
    hold-back to check its words, its sender and its subject; never archived."""
    subject, kind = str(note.get("subject") or ""), str(note.get("typeLabel") or "")
    return Message(source="wilma", external_id=f"note:live:{n}", timestamp=now,
                   sender=str(note.get("teacher") or "") or None,
                   subject=f"Lesson note: {subject}" + (f" – {kind}" if kind else ""),
                   body=" ".join(str(note.get("note") or "").split()), chat_name="notes",
                   kid_hint=student.get("name"), metadata={"wilma_kind": "note", "lesson": note})


def _grade(agent: AgentFilter, day: date, g: dict[str, Any]) -> dict[str, Any]:
    out = {"date": day.isoformat(), "subject": agent.text(_str(g.get("subject"))), "exam": agent.text(_str(g.get("name"))),
           "grade": _str(g.get("grade")), "verbal_grade": agent.text(_str(g.get("verbalGrade"))),
           "info": agent.text(_str(g.get("info"))), "teacher": agent.sender(_str(g.get("teacher")))}
    return {k: v for k, v in out.items() if v is not None}


def _note(agent: AgentFilter, day: date, m: Message) -> dict[str, Any]:
    note = m.metadata["lesson"]
    start, end = _str(note.get("start")), _str(note.get("end"))
    out = {"date": day.isoformat(), "lesson": f"{start}–{end}" if start and end else start,
           "subject": agent.text(_str(note.get("subject"))), "kind": agent.text(_str(note.get("typeLabel"))),
           "teacher": agent.sender(m.sender), "note": agent.text(m.body or None)}
    return {k: v for k, v in out.items() if v is not None}


def _str(value: Any) -> str | None:
    """A field the wilma CLI printed, as text, or None when it is missing or empty."""
    if value is None or isinstance(value, (bool, dict, list)):
        return None
    return str(value).strip() or None


# ── The tools as the agent sees them

_SOURCE_LABELS = ", ".join(s.label() for s in sources.ALL)
# Every tool only reads and changes nothing, and every tool but refresh reads only the archive: so an
# agent such as ChatGPT runs it without asking the parent each time (#1152).
_READS_ONLY: dict[str, bool] = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}

# How parents ask, from #1173: the words of a description are what an agent matches a question to.
# Each says what the tool answers and how (from the archive, in one call), never that an agent should
# prefer it: app directories don't allow that. Nothing here says reading changes nothing in Wilma,
# since Wilma shows a message the evening run read as read (#1177).
_ONE_CALL = ("It answers in one call from what the evening runs archived, without signing in to Wilma "
             "or any other Source.")
_PEOPLE = ("The kids appear by their names; other people as placeholders such as \"classmate A\" or "
           "\"teacher B\".")
_HELD_BACK = "Sensitive messages are only counted, with where to read them."
_AS_OF = "as_of says when the data was collected."

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_sources",
        "title": "Which school services Parent Recap reads, and how up to date",
        "description": (
            "The places Parent Recap reads this family's school, daycare and hobby news from (its Sources, "
            "such as Wilma, school email, WhatsApp class groups, MyClub, Eepos, eVaka), when each was last "
            "read, and whether it can be read again now. For questions such as \"is there anything new from "
            "school?\" or \"how up to date is this?\", and to see what the other tools can answer about. "
            "Call it before telling a parent a Source is missing or needs connecting. "
            f"{_ONE_CALL} {_AS_OF}"),
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": _READS_ONLY,
    },
    {
        "name": "recent_messages",
        "title": "Recent messages from Wilma, the school, daycare and clubs",
        "description": (
            "What the kids' school, daycare, clubs and class groups wrote in the last few days, newest "
            "first: Wilma messages and notices (Wilma-viesti, tiedote), school email, WhatsApp class groups, "
            "MyClub and others, as Parent Recap collected them for this family. For questions such as \"did "
            "the teacher write anything about the younger one this week?\", \"is there homework "
            "(läksyt)?\", \"did the school ask us to sign a permission slip (lupa) or reply to "
            "something?\", \"what did the tiedote say about the trip (retki)?\" or \"what did the class "
            "group say about Friday?\". Each message has its Source, Kid, date, sender, subject, text and a "
            f"stable ref. {_ONE_CALL} {_PEOPLE} {_HELD_BACK} {_AS_OF}"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "minimum": 1, "maximum": MAX_DAYS, "default": DEFAULT_DAYS,
                         "description": "How many days back, counting today."},
                "source": {"type": "string", "description": f"Only this Source, such as {_SOURCE_LABELS}."},
                "kid": {"type": "string", "description": "Only messages about this Kid, by name. Messages "
                        "about no one Kid, such as a notice to the whole school, are kept too."},
            },
            "additionalProperties": False,
        },
        "annotations": _READS_ONLY,
    },
    {
        "name": "brief",
        "title": "The evening Brief: the day's school news and to-dos",
        "description": (
            "The evening Brief Parent Recap sent this family, as text: a summary of the kids' school, "
            "daycare and hobby messages, what each kid has to do and by when (bring or pack something, "
            "sign a permission slip, pay, reply to a teacher), coming exams and events, and the class "
            "groups' news. The latest by default, or the one of a date. For questions such as \"what did "
            "tonight's Brief say?\", \"what does school want from us this week?\" or to re-read an earlier "
            f"evening's. {_ONE_CALL} {_PEOPLE} Sensitive messages the Brief left out are only counted, with "
            "where to read them. An unknown date's answer lists the dates there are Briefs for."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "format": "date",
                         "description": "The evening's date as YYYY-MM-DD. Leave it out for the latest Brief."},
            },
            "additionalProperties": False,
        },
        "annotations": _READS_ONLY,
    },
    {
        "name": "refresh",
        "title": "Read the email, WhatsApp groups and calendars again now",
        "description": (
            "Reads school email, the WhatsApp class groups, MyClub and Eepos again now and gives what came "
            "since the last evening run: the new messages, newest first, and the coming events of the "
            "calendars. For questions such as \"did the class group say anything since tonight's Brief?\". "
            "It takes a while, so recent_messages answers anything older. It never signs in to Wilma or "
            "eVaka: they are read only by the evening run; not_refreshed says so, and why any other Source "
            f"couldn't be read now. {_PEOPLE} {_HELD_BACK}"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "Only this Source, such as Gmail, WhatsApp, MyClub "
                           "or Eepos. Leave it out for all of them."},
            },
            "additionalProperties": False,
        },
        # It reads the Sources themselves, beyond the archive: the open world.
        "annotations": {**_READS_ONLY, "openWorldHint": True},
    },
    {
        "name": "upcoming",
        "title": "Coming up for the kids: exams, trips, things to bring, days off",
        "description": (
            "What is coming up for each kid from today through the next days (7 by default, today "
            "included): exams (koe, kokeet), homework (läksyt) with its subject and due date, trips (retki), "
            "days off and days with changed school hours, school and club events such as a parents' evening "
            "(vanhempainilta) or hobby practice (harrastus), and to-dos with their due date, such as what to "
            "bring or pack, a permission slip to sign or a reply a teacher asked for. For questions such as "
            "\"what does the younger one need to bring tomorrow?\", \"when is the next exam?\", \"is there "
            "homework for Monday?\", \"what's coming up this week?\" or \"does school finish early on "
            "Monday?\". Items are grouped by kid and dated, each with its kind (event, exam, homework, "
            "school_hours or due), Source and a stable ref; an item with kid null is for the "
            f"whole family. {_ONE_CALL} Other people appear as placeholders such as \"teacher B\". {_AS_OF}"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "minimum": 1, "maximum": MAX_DAYS, "default": UPCOMING_DAYS,
                         "description": "How many days ahead, counting today."},
                "kid": {"type": "string", "description": "Only this Kid, by name. Items for the whole "
                        "family are kept too."},
            },
            "additionalProperties": False,
        },
        "annotations": _READS_ONLY,
    },
]

# A Hosted Household's refresh, which reads Wilma only, at most every 15 minutes (ADR 0060).
_HOSTED_REFRESH: dict[str, Any] = {
    "title": "Read Wilma again now",
    "description": (
        f"Reads {_hosted_refreshed()} again now and gives what came since the last evening run: the new "
        f"messages and notices, newest first, and coming exams. For questions such as \"did the teacher "
        f"write anything since tonight's Brief?\". It signs in to {_hosted_refreshed()}, at most once every "
        f"{_HOSTED_EVERY} for this family: a refresh sooner reads nothing and says when the next can "
        f"(next_refresh_at). {_hosted_not_refreshed()} are read only by the evening run; not_refreshed says "
        f"so, and why {_hosted_refreshed()} couldn't be read now. {_PEOPLE} {_HELD_BACK}"),
    "inputSchema": {
        "type": "object",
        "properties": {
            "source": {"type": "string", "description": f"Only this Source. Here only {_hosted_refreshed()} "
                       "is read again; leave it out."},
        },
        "additionalProperties": False,
    },
}

# A Hosted Household's Live Read of grades and lesson notes (ADR 0063). It reads Wilma itself, beyond the
# archive: the open world, as refresh.
_SCHOOL_RECORD: dict[str, Any] = {
    "name": "school_record",
    "title": "Grades, gradebook, lesson notes and printouts from Wilma, read now",
    "description": (
        "Each kid's exam grades (arvosanat) and lesson notes (tuntimerkinnät) in Wilma for the last days "
        f"({SCHOOL_RECORD_DAYS} by default, today included), read from Wilma now: each graded exam with its "
        "subject, date and grade, and what teachers marked for a lesson, such as an absence (poissaolo), a "
        "late arrival (myöhästyminen), forgotten homework or books, or feedback. Also each kid's whole "
        "gradebook (suoritukset): course, term and report card (todistus) grades by subject; and the "
        "printouts (tulosteet) Wilma offers as PDFs, such as a report card, each by title with a ref that "
        "open reads it by. For "
        "questions such as \"what grade did the older one get in the maths test?\", \"was anyone marked "
        "absent or late today?\", \"did a teacher note anything this week?\" or \"how is the term going in "
        "maths?\". For one kid or all. It signs in to Wilma only when the "
        "family's Wilma session has ended, at most once every 15 minutes, and reads Wilma at most "
        f"{live_reads.MOST} times in 15 minutes for this family; an answer it can't give now says from when it "
        f"can. {_PEOPLE} Sensitive lesson notes, gradebook rows and printouts are only counted, with where to "
        f"read them. {_AS_OF}"),
    "inputSchema": {
        "type": "object",
        "properties": {
            "kid": {"type": "string", "description": "Only this Kid, by name. Leave it out for all of them."},
            "days": {"type": "integer", "minimum": 1, "maximum": MAX_DAYS, "default": SCHOOL_RECORD_DAYS,
                     "description": "How many days back, counting today."},
        },
        "additionalProperties": False,
    },
    "annotations": {**_READS_ONLY, "openWorldHint": True},
}

# A Hosted Household's Live Read of one whole Wilma message or news item (ADR 0063). A message comes from
# the archive, never read from Wilma, as Wilma marks a message read whenever its text is read; a news
# item, which has no read state, from Wilma now: the open world, as school_record.
_OPEN: dict[str, Any] = {
    "name": "open",
    "title": "Open a whole Wilma message or news item, an attachment or a printout",
    "description": (
        "The whole of one Wilma message or news item (Wilma-viesti, tiedote) by its ref, as recent_messages, "
        "upcoming and refresh give it: its full text with its sender, subject and date, and a news item's "
        "attachments (liitteet), each with a ref. Also one attachment by that ref, or one printout (tuloste) by "
        "the ref school_record gives it, such as a report card. For questions such as \"what exactly did the "
        "teacher write about the trip?\", \"what does the whole tiedote say?\", \"what is in the PDF attached to "
        "it?\" or \"what does the report card say?\". A Wilma message's text comes from what the evening runs "
        "archived, so opening it never marks it read in Wilma; one that came after the last evening run isn't "
        "archived yet, and the answer says so and what the parent can do. A news item, an attachment and a "
        "printout are read from Wilma now, on the family's existing Wilma session, within the same limits as "
        f"school_record ({live_reads.MOST} reads of Wilma in 15 minutes for this family); an answer it can't give "
        "now says from when it can. A file comes back as its text when it is a text file or a PDF with text, "
        f"any other file as it is, as an embedded resource, up to {FILE_MOST_SAID}, and a larger one as a note "
        "saying where it is in Wilma; nothing of it is kept. Only Wilma's items open. "
        f"{_PEOPLE} A sensitive message, file or printout is only counted, with where to read it. {_AS_OF}"),
    "inputSchema": {
        "type": "object",
        "properties": {
            "ref": {"type": "string", "description": "The item's ref, such as m-0123456789ab, from "
                    "recent_messages, upcoming or refresh; an attachment's, such as m-0123456789ab/1, from open; "
                    "or a printout's, such as p-0123456789ab, from school_record."},
        },
        "required": ["ref"],
        "additionalProperties": False,
    },
    "annotations": {**_READS_ONLY, "openWorldHint": True},
}

# The server's instructions, which an agent reads once when it connects: the same over stdio and from
# the hosted service (agent_service.py), which answers initialize itself. A Hosted Household's
# refresh reads Wilma only, at most every 15 minutes (ADR 0060); the rest is the last evening run's.
_ASKED_ABOUT = (
    "Parent Recap answers questions about this family's kids' school, daycare and hobbies: what to bring "
    "or pack tomorrow, homework, exams, trips, days off, permission slips and replies a teacher asked for, "
    "sports and hobby practice, and what Wilma, the school email, the class groups and the clubs said. "
    "Parents often ask in Finnish (koe, kokeet, läksyt, Wilma-viesti, tiedote, retki, vanhempainilta, "
    "lupa, harrastus), and some in Swedish (prov, läxor, utflykt, föräldramöte) or Russian (контрольная, "
    "домашнее задание, экскурсия, родительское собрание). ")
INSTRUCTIONS = (
    _ASKED_ABOUT + "Each tool answers in one call from the archive Parent Recap keeps on this family's "
    "computer from its evening runs; none signs in to Wilma or eVaka. refresh reads the school email, "
    "WhatsApp groups, MyClub and Eepos again on request. The tools only read: none sends a message, "
    "replies to a teacher or signs anything. Each answer's as_of says when its data was collected.")
HOSTED_INSTRUCTIONS = (
    _ASKED_ABOUT + "Each tool but refresh, school_record and open answers in one call from the archive of this "
    "family's evening runs, so its answers are as of the last evening run, which each answer's as_of gives; "
    f"none of them signs in to Wilma or any other Source. refresh reads {_hosted_refreshed()} again on "
    f"request, at most every {_HOSTED_EVERY}. school_record reads the kids' grades, gradebooks, lesson "
    "notes and printouts from Wilma now, on the family's existing Wilma session. open gives one whole Wilma "
    "message, as the evening runs archived it, or one whole news item, attachment or printout, read from Wilma "
    "now. The tools only read: none "
    "sends a message, replies to a teacher or signs anything. " + _hosted_sources_note())

# Added to INSTRUCTIONS when a cloud agent reaches this computer through the Agent Relay
# (relay_connector.py, ADR 0062, #1267): when the computer is off, the agent's connection fails, so
# the agent has to know what that means. Nothing is kept on the gateway to answer instead.
RELAY_NOTE = (
    "This connector runs on the family's own computer and reaches you through Parent Recap's relay, "
    "which keeps no copy of anything. If it can't be reached (a connection error or a timeout), the "
    "family's computer is off, asleep or offline, or the relay was turned off: tell the parent that, "
    "suggest trying again once the computer is on and online, and don't guess an answer. A relay turned "
    "on again has a new address, which the parent adds here in place of the old one. A family that also has "
    "a hosted Parent Recap can add the hosted Parent Recap connector as a second connector, which answers about the "
    "school Sources it reads (Wilma and MyClub) while this computer is off; the two are not merged, "
    "so say which one an answer came from.")

# Ends each tool's description over the Agent Relay (#1356): Muse, whose calls failed with the computer
# asleep and with the relay off, said the server was busy and suggested waiting, though RELAY_NOTE had
# told it when it connected. On every tool, as a client may load only some; short, as each chat pays for it.
RELAY_TOOL_NOTE = (
    "If a call gets no answer (a connection error or a timeout), tell the parent their computer is most "
    "likely off, asleep or offline, or the relay turned off: waiting doesn't help, opening the computer "
    "does, and a relay turned on again has a new address to add here.")


def tools(cfg: Config) -> list[dict[str, Any]]:
    """The tools this Household's agent gets. A Hosted Household's refresh reads Wilma only, at most
    every 15 minutes (ADR 0060), and its recent_messages reaches back only as far as its archive
    keeps (ADR 0057)."""
    if not cfg.hosted:
        return TOOLS
    # Live Reads, a Hosted Household's only (ADR 0063); the Demo Household's are made up (#1256).
    live = [_SCHOOL_RECORD, _OPEN]
    out = []
    for tool in TOOLS:
        if tool["name"] == "refresh":
            tool = {**tool, **_HOSTED_REFRESH}
        if tool["name"] == "recent_messages":
            schema = tool["inputSchema"]
            days = {**schema["properties"]["days"], "maximum": _max_days(cfg)}
            tool = {**tool, "inputSchema": {**schema, "properties": {**schema["properties"], "days": days}}}
        out.append(tool)
    return [*out, *live]


def _call(cfg: Config, now: Callable[[], datetime], name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name not in {t["name"] for t in tools(cfg)}:
        raise ToolError(f"No tool is called {name!r}.")
    agent_connector_calls.count(cfg, name, now())  # the tool's name only, never its arguments
    if name == "list_sources":
        return list_sources(cfg, now())
    if name == "recent_messages":
        return recent_messages(cfg, now(), days=arguments.get("days", DEFAULT_DAYS),
                               source=arguments.get("source"), kid=arguments.get("kid"))
    if name == "brief":
        return brief(cfg, now(), arguments.get("date"))
    if name == "refresh":
        return refresh(cfg, now(), arguments.get("source"))
    if name == "upcoming":
        return upcoming(cfg, now(), days=arguments.get("days", UPCOMING_DAYS), kid=arguments.get("kid"))
    if name == "school_record":
        return school_record(cfg, now(), days=arguments.get("days", SCHOOL_RECORD_DAYS), kid=arguments.get("kid"))
    if name == "open":
        return open_ref(cfg, now(), arguments.get("ref"))
    raise ToolError(f"No tool is called {name!r}.")


# ── The protocol


def handle(cfg: Config, request: Any, now: Callable[[], datetime]) -> dict[str, Any] | None:
    """The answer to one JSON-RPC message, or None for a notification."""
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
        return _error(request.get("id") if isinstance(request, dict) else None, -32600, "Invalid Request")
    method, params, rid = request["method"], request.get("params") or {}, request.get("id")
    if "id" not in request:
        return None  # notifications/initialized and the like
    if method == "initialize":
        asked = params.get("protocolVersion") if isinstance(params, dict) else None
        return _result(rid, {
            "protocolVersion": asked if isinstance(asked, str) else PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": NAME, "title": "Parent Recap", "version": __version__},
            "instructions": HOSTED_INSTRUCTIONS if cfg.hosted else INSTRUCTIONS,
        })
    if method == "ping":
        return _result(rid, {})
    if method == "tools/list":
        return _result(rid, {"tools": tools(cfg)})
    if method == RECIPIENTS_METHOD and cfg.hosted:
        # The hosted service's sign-in asks it, run as each Household, whose Brief an address
        # gets (agent_oauth.py, #1153). The service never forwards it from an agent.
        return _result(rid, {"recipients": [{"address": r.address.strip().lower(), "language": cfg.language_of(r)}
                                            for r in cfg.email.to]})
    if method == "tools/call":
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return _error(rid, -32602, "tools/call needs a tool name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _error(rid, -32602, "arguments must be an object")
        try:
            out = _call(cfg, now, params["name"], arguments)
        except ToolError as e:
            return _result(rid, {"content": [{"type": "text", "text": str(e)}], "isError": True})
        except Exception as e:  # noqa: BLE001 - the agent is told, and the server keeps serving
            log.warning("The Agent Connector's %s failed: %s", params["name"], type(e).__name__)
            return _result(rid, {"content": [{"type": "text", "text": "Parent Recap couldn't answer this; "
                                              "try again, or run `parent-recap doctor`."}], "isError": True})
        more = out.pop(MORE_CONTENT, [])  # a file open gives as it is, after the text
        return _result(rid, {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}, *more],
                             "structuredContent": out, "isError": False})
    return _error(rid, -32601, f"Method not found: {method}")


def _result(rid: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def serve(cfg: Config, stdin: IO[str], stdout: IO[str], now: Callable[[], datetime] | None = None) -> int:
    """Answers the agent's messages, one JSON-RPC message a line, until it closes stdin."""
    clock = now or (lambda: datetime.now(ZoneInfo(cfg.timezone)))
    for line in stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except ValueError:
            answer: dict[str, Any] | None = _error(None, -32700, "Parse error")
        else:
            answer = handle(cfg, request, clock)
        if answer is not None:
            stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


def cmd_agent_connector(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    # The program's logging goes to stderr, as stdout is the protocol's, and only warnings: the
    # agent's client keeps stderr in its own logs, and the evening run's lines name messages' ids.
    root = logging.getLogger()
    level = root.level
    root.setLevel(logging.WARNING)
    try:
        return serve(cfg, sys.stdin, sys.stdout)
    finally:
        root.setLevel(level)


def register(sub: Any) -> None:
    p = sub.add_parser("agent-connector", help="The Agent Connector: a read-only MCP server over stdio that "
                       "the family's own AI agent starts, answering from the archive")
    p.set_defaults(func=cmd_agent_connector)
