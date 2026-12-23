"""Checks the model's citations against the inputs the program actually supplied.

The model cites input ids in each Notice's, Action Item's and calendar event's `refs`; it never
names a Source. Here each entry gets a program-derived `source` (the Sources its resolving refs
came from) and a `verified` flag, so a made-up item cannot also make up where it came from.
Calendar events are held to more, since they go into the family calendar and invite the partner:
one that cites none of tonight's Messages is dropped, and it keeps only links those Messages have.
So is a move or cancellation of an event Parent Recap added earlier (ADR 0064), which may only
name such an event."""
from __future__ import annotations

import logging
import re
from datetime import date

from . import held_back
from .ai_filter import LINK, LINK_CHARS
from .brief import ActionItem, Brief, Citations, EarlierBrief
from .brief_text import TEXT
from .collectors.base import ADDED_BY_PARENT_RECAP, Message

log = logging.getLogger(__name__)


# The prefixes the system prompt asks for on re-reminded Action Items, in any Brief language.
RE_REMINDER = tuple(t.re_reminder for t in TEXT.values())


# A web or mail link: the AI filter's, so a link it masks is the link checked here (see ai_filter).
_LINK = re.compile(rf"mailto:{LINK_CHARS}+|{LINK}", re.IGNORECASE)


# How far from the old event's day a move or cancellation of an event Parent Recap added may be,
# and how many such events one night may cancel (#1316): one misleading message can then remove
# a few events of the next two weeks, never all those of the next four.
CHANGE_DAYS = 14
MAX_CANCELLATIONS = 3


def keep_links(text: str, allowed: str) -> str:
    """`text` without the links that don't appear in `allowed`."""
    def check(m: re.Match[str]) -> str:
        link = m.group().rstrip(".,;:!?")
        if link.casefold() in allowed.casefold():
            return m.group()
        log.warning("Dropped a link the text it must come from doesn't have: %s", link)
        return m.group()[len(link):]
    return _LINK.sub(check, text)


def resolve(brief: Brief, messages: list[Message], upcoming_events: list[dict],
            already_captured: list[dict], earlier_briefs: list[EarlierBrief]) -> Citations:
    """Annotate every entry of a model-written Brief in place, and count them. The inputs are
    exactly what tonight's prompt showed the model, but the queued events day by day, where the
    prompt has a run of days as one period under its first day's id (summarize.periods)."""
    known: dict[str, set[str]] = {}

    def supply(ref: object, source: str) -> None:
        if ref:
            known.setdefault(str(ref), set()).add(source)

    for m in messages:
        supply(m.external_id, m.source)
    for ev in upcoming_events:  # existing Google Calendar events, cited by conflict Notices
        supply(ev.get("id"), "calendar")
    for ev in already_captured:  # events queued straight from a Source, e.g. MyClub
        supply(ev.get("external_id"), ev.get("source") or "calendar")
    # A re-reminder carries the earlier item's refs. Only the refs that resolved back then are
    # lent, each with its own Sources, so a carried-over ref cannot turn verified or pick up
    # the Source of another ref it sat next to.
    for day in earlier_briefs:
        for kid in day.kids:
            for entry in [*kid.notices, *kid.action_items]:
                for ref, sources in (entry.ref_sources or {}).items():
                    for source in sources:
                        supply(ref, source)

    # Briefs archived before citations existed have no refs to carry over, so their re-reminders
    # cannot verify. Counting them as unverified would inflate the rate for the first nights.
    # Deliberately loose: while any old-shape item is fed in, every unverified re-reminder counts
    # as legacy, so a made-up one is miscounted too. Matching the earlier item's text instead would
    # miscount genuine carry-overs the model rewords. Either way it ends 3 nights after upgrading.
    has_legacy = any(a.refs is None for day in earlier_briefs for kid in day.kids for a in kid.action_items)

    _resolve_events(brief, messages)
    _resolve_calendar_changes(brief, messages, upcoming_events)
    _resolve_undated(brief, {str(m.external_id) for m in messages} | {str(ev.get("id")) for ev in upcoming_events}
                     | {str(ev.get("external_id")) for ev in already_captured}, earlier_briefs)
    _link(brief, messages, earlier_briefs)

    counts = Citations()
    for entry in brief.entries():
        # Stored even when empty: an entry without refs reads as pre-citations tomorrow.
        refs = entry.refs = entry.refs or []
        entry.ref_sources = {r: sorted(known[r]) for r in refs if r in known}
        sources = set().union(*entry.ref_sources.values())
        entry.source = sorted(sources)
        entry.verified = bool(sources)
        counts.entries += 1
        if sources:
            continue
        if has_legacy and isinstance(entry, ActionItem) and entry.what.startswith(RE_REMINDER):
            entry.legacy = True
            counts.legacy += 1
        else:
            counts.unverified += 1
    return counts


def _resolve_undated(brief: Brief, tonight: set[str], earlier_briefs: list[EarlierBrief]) -> None:
    """An Action Item without a date that cites nothing of `tonight`'s only repeats an earlier
    Brief's (#1361). Told once is enough for one whose message gave no date, so it is dropped. One
    that had a date gets it back, but only from the same Kid's item with the same words and a ref
    in common: one letter often asks for several things, and another's date would be made up."""
    earlier = [(kid.kid, a) for day in earlier_briefs for kid in day.kids for a in kid.action_items]

    def repeats(item: ActionItem, kid: str | None) -> bool:
        refs = set(item.refs or [])
        if item.by or refs & tonight:
            return False
        worded = [(k, e) for k, e in earlier if _unprefixed(e.what) == _unprefixed(item.what)]
        dates = {e.by for k, e in worded if k == kid and refs & set(e.refs or [])}
        if len(dates) == 1:
            item.by = dates.pop()
        same = worded or [(k, e) for k, e in earlier if refs & set(e.refs or [])]
        return item.by is None and bool(same) and all(e.by is None for _, e in same)

    for kid in brief.kids:
        kept = [a for a in kid.action_items if not repeats(a, kid.kid)]
        if len(kept) < len(kid.action_items):
            log.info("Dropped %d Action Items without a date that an earlier Brief told",
                     len(kid.action_items) - len(kept))
        kid.action_items = kept


def _unprefixed(what: str) -> str:
    return next((what[len(p):] for p in sorted(RE_REMINDER, key=len, reverse=True) if what.startswith(p)), what).strip()


def _link(brief: Brief, messages: list[Message], earlier_briefs: list[EarlierBrief]) -> None:
    """Give each Action Item the links to the Messages it cites, as their Sources gave them, never
    the model's (#1361): tonight's, and for a re-reminder those its earlier item had."""
    links = {r: link for day in earlier_briefs for kid in day.kids for a in kid.action_items
             for r, link in (a.ref_links or {}).items()}
    items = [a for kid in brief.kids for a in kid.action_items]
    cited = {r for a in items for r in a.refs or []}
    links |= {str(m.external_id): link for m in messages
              if str(m.external_id) in cited and (link := held_back.link(m))}
    for a in items:
        a.ref_links = {r: links[r] for r in a.refs or [] if r in links}


def _resolve_events(brief: Brief, messages: list[Message]) -> None:
    """Keep only the calendar events that cite one of tonight's Messages, and none whose event
    its Source already queues itself (its metadata's `calendar_event`). Each takes its `source`
    and `external_id` from the earliest of those, and loses any link none of them has. The
    earliest, since they make the event's identity: a rerun that also cites a later reminder
    must not write (and invite to) the event again."""
    by_id: dict[str, list[Message]] = {}
    for m in messages:
        by_id.setdefault(str(m.external_id), []).append(m)
    kept = []
    for ev in brief.events:
        refs = ev.refs = ev.refs or []
        cited = sorted(set(refs) & by_id.keys())
        if not cited:
            log.warning("Dropped calendar event %r at %s: no message it cites was read tonight (refs %s)",
                        ev.title, ev.start, refs)
            continue
        queued = sorted({m.metadata["calendar_event"] for r in cited for m in by_id[r]
                         if m.metadata.get("calendar_event")})
        if queued:  # such as a Wilma exam, which its Source puts in the calendar itself (ADR 0040)
            log.info("Dropped calendar event %r at %s: it is the Source's own %s",
                     ev.title, ev.start, ", ".join(queued))
            continue
        ev.ref_sources = {r: sorted({m.source for m in by_id[r]}) for r in cited}
        first = min((m for r in cited for m in by_id[r]), key=lambda m: (m.timestamp, m.source, str(m.external_id)))
        ev.external_id, ev.source = str(first.external_id), first.source
        allowed = "\n".join(f"{m.subject or ''}\n{m.body}\n{m.url or ''}" for r in cited for m in by_id[r])
        if ev.title is not None:
            ev.title = keep_links(ev.title, allowed)
        if ev.location is not None:
            ev.location = keep_links(ev.location, allowed)
        if ev.description is not None:
            ev.description = keep_links(ev.description, allowed)
        kept.append(ev)
    brief.events = kept


def _resolve_calendar_changes(brief: Brief, messages: list[Message], upcoming_events: list[dict]) -> None:
    """Keep only the moves and cancellations of an event in tonight's calendar snapshot that Parent
    Recap added (ADR 0064), each event moved or cancelled once, and a move before a cancellation.
    An event that would move any other event, or one already moved, is added as a new one. A
    cancellation of any other event, of one already moved or cancelled, or that cites none of
    tonight's Messages is dropped.

    A change to an event Parent Recap added is held to more (#1316): a move only for the same Kid
    and to a day within CHANGE_DAYS of the old one, a cancellation only for the same Kid, of an
    event within CHANGE_DAYS of the Message that cancels it, and at most MAX_CANCELLATIONS a night.
    Any other is dropped too, and the event's id goes into `brief.left`, so the Brief says it may
    still be in the calendar as before."""
    ours = {str(ev["id"]): ev for ev in upcoming_events if ev.get(ADDED_BY_PARENT_RECAP) and ev.get("id")}
    by_id: dict[str, list[Message]] = {}
    for m in messages:
        by_id.setdefault(str(m.external_id), []).append(m)
    taken: set[str] = set()
    for ev in brief.events:
        if ev.replaces is None:
            continue
        if ev.replaces not in ours or ev.replaces in taken:
            log.warning("Calendar event %r at %s is added, not moved: %s isn't an event Parent Recap "
                        "added, or another event moves it", ev.title, ev.start, ev.replaces)
            ev.replaces = None
            continue
        old = ours[ev.replaces]
        if not _same_kid(ev.kid, old) or not _near(_day(ev.start), _day(old.get("start"))):
            log.warning("Calendar event %r at %s is added, not moved: %s is another Kid's or on a day "
                        "more than %d days off", ev.title, ev.start, ev.replaces, CHANGE_DAYS)
            _leave(brief, ev.replaces)
            ev.replaces = None
            continue
        taken.add(ev.replaces)
    kept = []
    for c in brief.cancelled:
        refs = c.refs = c.refs or []
        cited = sorted(set(refs) & by_id.keys())
        if c.id not in ours or c.id in taken or not cited:
            log.warning("Dropped the cancellation of calendar event %s: not an event Parent Recap added, "
                        "moved or cancelled already, or citing no message read tonight (refs %s)", c.id, refs)
            continue
        old = ours[c.id]
        sent = max(m.timestamp for r in cited for m in by_id[r]).date()
        if not _same_kid(c.kid, old) or not _near(_day(old.get("start")), sent) \
                or len(kept) >= MAX_CANCELLATIONS:
            log.warning("Left calendar event %s: its cancellation is for another Kid, more than %d days "
                        "from the message, or one more than %d tonight", c.id, CHANGE_DAYS, MAX_CANCELLATIONS)
            _leave(brief, c.id)
            taken.add(c.id)
            continue
        c.ref_sources = {r: sorted({m.source for m in by_id[r]}) for r in cited}
        taken.add(c.id)
        kept.append(c)
    brief.cancelled = kept


def _same_kid(kid: str | None, old: dict) -> bool:
    """Whether `kid` is the Kid of the snapshot's event `old`. An event written without a Kid
    (one for the whole Household the model gave none) may be any Kid's."""
    return not old.get("kid") or (kid or None) == old["kid"]


def _day(when: object) -> date | None:
    """The day an event's `start` (a date, or a date and time) is on, or None if it isn't one."""
    try:
        return date.fromisoformat(str(when)[:10])
    except ValueError:
        return None


def _near(a: date | None, b: date | None) -> bool:
    """Whether both days are known and at most CHANGE_DAYS apart."""
    return a is not None and b is not None and abs((a - b).days) <= CHANGE_DAYS


def _leave(brief: Brief, event_id: str) -> None:
    """Note that the event `event_id` stays as it was, so the Brief says so, once."""
    if event_id not in brief.left:
        brief.left.append(event_id)
