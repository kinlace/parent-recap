"""Two Briefs of one day as the one evening the archive has a file for (#1414).

The archive names an evening by its day, and everything that reads it, older versions too, takes
one file a day. So a day's second Brief, such as the evening run's on the day a Household signed
up, is joined to what the file already has, as if one Brief had told both:

- Every Message either run read is there once, as the later run read it.
- When both Briefs reached the parents, their points are joined, each Kid's in one section. When
  only one did, only its points stay: the other's Messages come round again.
- A point both Briefs tell is there once: one in the same words, or one from the same Messages when
  both runs read those, as after a run that stopped before it noted them as seen. Of those Messages'
  points, the Brief's that has more stay, the later one's when they have as many: two tellings in
  other words can't be matched one by one. Nor does an earlier to-do stay that the later one says it
  repeats (#1435).
- A Personal Note is the same only when it is about the same Message, since the program's own line
  may have the words of another's, or none (#1226).
- The later Brief's events come first, as whoever lists what is coming up reads the evenings newest
  first and keeps the first of two that are the same (week_ahead).

Pure: actions/archive.py reads and writes the file."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any, TypeVar

from .brief import Brief, Citations, KidSection, RunNotes
from .reminders import PREFIXES, day_of, unprefixed

T = TypeVar("T")


@dataclass(frozen=True)
class Evening:
    """What the archive keeps of a day: the Messages as it writes them, the Brief and its run notes,
    the calendar events the Brief listed as new, and whether the Brief reached anyone."""
    messages: list[dict[str, Any]]
    brief: Brief
    notes: RunNotes
    created: list[dict[str, Any]]
    delivered: bool


def join(earlier: Evening, later: Evening, prefixes: Iterable[str] = PREFIXES) -> Evening:
    """The day's `earlier` evening, perhaps itself joined, with the `later` Brief's added. A
    re-reminder starts with one of the `prefixes`."""
    read, read_again = _ids(earlier), _ids(later)
    messages = [*(m for m in earlier.messages if _id(m) not in read_again), *later.messages]
    told = later if later.delivered or not earlier.delivered else earlier
    brief, notes, created = told.brief, told.notes, told.created
    if earlier.delivered and later.delivered:
        read_twice = {ref for _, ref in read & read_again}
        # Whether the later Brief tells all of the earlier one's Messages again, in the model's words.
        # The earlier one cites one of them, or they may be only those of a Brief that reached nobody.
        retold = read <= read_again and bool(_cited(earlier.brief) & read_twice) and later.notes.error is None
        brief = _briefs(earlier.brief, later.brief, read_twice, retold, tuple(prefixes))
        notes = later.notes if retold else _notes(earlier.notes, later.notes)
        created = _joined(earlier.created, later.created,
                          lambda c: (c.get("source"), c.get("external_id"), c.get("title"), c.get("start")),
                          later_first=True)
    # What the AI never saw goes by the Messages, not by which Brief counts: a Hosted Household's
    # archive strips by it (ADR 0057).
    held = list(dict.fromkeys([*(earlier.notes.held_back or []), *(later.notes.held_back or [])]))
    coverage = {**(earlier.notes.coverage or {}), **(later.notes.coverage or {})}
    return Evening(messages, brief, replace(notes, held_back=held or notes.held_back, coverage=coverage or None),
                   created, earlier.delivered or later.delivered)


def _id(message: dict[str, Any]) -> tuple[str, str]:
    return str(message["source"]), str(message["external_id"])


def _ids(evening: Evening) -> set[tuple[str, str]]:
    return {_id(m) for m in evening.messages}


def _cited(brief: Brief) -> set[str]:
    """The ids of the Messages the Brief's points cite."""
    points = [*(p for k in brief.kids for p in (*k.notices, *k.action_items)),
              *brief.events, *brief.personal, *brief.cancelled]
    return {ref for p in points for ref in p.refs or []}


def _joined(earlier: Iterable[T], later: Iterable[T], key: Callable[[T], Any], later_first: bool = False) -> list[T]:
    """Both Briefs' entries, in the order told, or the later one's first. Those with the same `key`
    are the same thing: of them, the Brief's that has more, the later one's when they have as many."""
    told: dict[Any, list[T]] = {}
    again: dict[Any, list[T]] = {}
    for entries, by_key in ((earlier, told), (later, again)):
        for entry in entries:
            by_key.setdefault(key(entry), []).append(entry)
    order = {**again, **told} if later_first else {**told, **again}
    return [entry for k in order for entry in max(again.get(k, []), told.get(k, []), key=len)]


def _words(text: str | None) -> str:
    return " ".join((text or "").casefold().split())


def _briefs(earlier: Brief, later: Brief, read_twice: set[str], retold: bool,
            prefixes: tuple[str, ...]) -> Brief:
    """The two Briefs as one. `read_twice` are the ids of the Messages both runs read."""
    def point(refs: list[str] | None, text: str | None, *more: str | None) -> tuple[Any, ...]:
        """What makes a point the same: the Messages it cites, if both runs read them, or its words."""
        cited = frozenset(refs or [])
        return (cited if cited and cited <= read_twice else _words(text), *more)

    # A re-reminder the later Brief told in other words knows those the earlier one had (#1435).
    told_again = {(k.kid, day_of(a), _words(w)) for k in later.kids for a in k.action_items for w in a.repeats or []}

    def section(kid: str | None) -> KidSection:
        before, after = ([k for k in b.kids if k.kid == kid] for b in (earlier, later))
        return KidSection(
            kid,
            _joined((n for k in before for n in k.notices), (n for k in after for n in k.notices),
                    lambda n: point(n.refs, n.text)),
            _joined((a for k in before for a in k.action_items
                     if (kid, day_of(a), _words(unprefixed(a.what, prefixes))) not in told_again),
                    (a for k in after for a in k.action_items),
                    lambda a: point(a.refs, a.what, a.by)))

    personal = _joined(earlier.personal, later.personal, lambda n: (frozenset(n.refs or []) or _words(n.text), n.kid))
    kids = list(dict.fromkeys(n.kid for n in personal))
    return Brief(
        # The Digest and the Group Digests cite nothing, so they are the later ones once it retold all.
        digest=later.digest if retold and later.digest
        else "\n\n".join(_joined(filter(None, [earlier.digest]), filter(None, [later.digest]), _words)),
        kids=[section(kid) for kid in dict.fromkeys(k.kid for k in (*earlier.kids, *later.kids))],
        events=_joined(earlier.events, later.events, lambda e: point(e.refs, e.title, e.kid, e.start),
                       later_first=True),
        groups=later.groups if retold and later.groups
        else _joined(earlier.groups, later.groups, lambda g: (g.group, _words(g.text))),
        personal=sorted(personal, key=lambda n: kids.index(n.kid)),  # each Kid's together, as in a Brief
        cancelled=_joined(earlier.cancelled, later.cancelled, lambda c: (c.id, c.kid)))


def _notes(earlier: RunNotes, later: RunNotes) -> RunNotes:
    counts = [n.citations for n in (earlier, later) if n.citations is not None]
    return RunNotes(
        error=later.error or earlier.error, incomplete=earlier.incomplete or later.incomplete,
        citations=Citations(*(sum(getattr(c, name) for c in counts) for name in ("entries", "unverified", "legacy")))
        if counts else None)
