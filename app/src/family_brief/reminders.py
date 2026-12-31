"""The earlier to-dos tonight's Brief reminds of, and the check that each one is in it (#1435).

The program works out which are due: on the evening before the due date (#1051), or every evening
until then with `re_reminders: daily` (#1054). The model accounts for each: still open, an Action
Item that `reminds` of it, or settled, citing the Message of tonight that shows it done, cancelled
or changed. One it accounts for in neither way the program adds itself, in the words of the latest
Brief that told it: a reminder too many is better than one lost.

What was settled is kept (actions/archive.py), so it doesn't come back on a later evening, whose
model no longer sees that Message."""
from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from .brief import ActionItem, Brief, EarlierBrief, KidSection
from .brief_text import TEXT, BriefText
from .config import Config, ReReminders

log = logging.getLogger(__name__)

# The prefixes a re-reminded Action Item starts with, in any Brief language, longest first.
PREFIXES = tuple(sorted({t.re_reminder for t in TEXT.values()}, key=len, reverse=True))


@dataclass
class Due:
    """An earlier to-do to remind of tonight. `item` is as the latest Brief that told it has it, and
    `told` every wording it was told in, without a re-reminder's prefix."""
    id: str
    kid: str | None
    item: ActionItem
    told: list[str]

    @property
    def by(self) -> str:
        return day_of(self.item)

    def for_prompt(self) -> dict[str, Any]:
        return {"id": self.id, "kid": self.kid, "what": self.told[-1], "by": self.by, "who": self.item.who,
                "refs": self.item.refs or []}


@dataclass(frozen=True)
class Settled:
    """An earlier to-do a later Message showed done, cancelled or changed: it is never reminded of again."""
    kid: str | None
    by: str
    told: tuple[str, ...]

    def is_(self, kid: str | None, item: ActionItem) -> bool:
        return kid == self.kid and day_of(item) == self.by and bool(_wordings(item) & {_words(w) for w in self.told})


def day_of(item: ActionItem) -> str:
    """The day `item` is due as YYYY-MM-DD, or "" when it has none that can be read."""
    try:
        return date.fromisoformat(str(item.by or "")[:10]).isoformat()
    except ValueError:
        return ""


def comes_again(item: ActionItem, today: str, re_reminders: ReReminders) -> bool:
    """Whether tonight's Brief re-reminds `item`: due tomorrow, or with `daily` (#1054) due
    tomorrow or later. One without a readable due date is never re-reminded."""
    if not (due := day_of(item)):
        return False
    days_left = (date.fromisoformat(due) - date.fromisoformat(today)).days
    return days_left == 1 or (re_reminders == "daily" and days_left > 1)


def unprefixed(what: str, prefixes: Iterable[str] = PREFIXES) -> str:
    """An Action Item's words without a re-reminder's prefix, in whichever language it was written."""
    return next((what[len(p):] for p in prefixes if what.startswith(p)), what).strip()


def caller(cfg: Config, t: BriefText) -> Callable[[str | None], str | None]:
    """What tonight's Brief calls a Kid, or the whole Household, that an earlier one named, perhaps
    in another language."""
    household = {t.household.casefold(), *(x.household.casefold() for x in TEXT.values())}
    return lambda kid: t.household if kid and kid.casefold() in household else cfg.kid_called(kid)


def due(points: list[EarlierBrief], today: str, re_reminders: ReReminders, t: BriefText,
        called: Callable[[str | None], str | None]) -> list[Due]:
    """The to-dos of the earlier Briefs `points` (oldest first) to remind of tonight, each once
    however many evenings told it, in the order first told."""
    prefixes = _prefixes(t)
    found: list[Due] = []
    for day in points:
        tonight = [(called(section.kid), a) for section in day.kids for a in section.action_items
                   if comes_again(a, today, re_reminders)]
        known, new = list(found), []
        for kid, a in tonight:
            words = _wordings(a, prefixes)
            same = [d for d in found if d.kid == kid and d.by == day_of(a) and words & {_words(w) for w in d.told}]
            if not same:
                new.append((kid, a))
                continue
            _tell_again(same[0], a, prefixes)
            known = [d for d in known if d not in same]
            for other in same[1:]:  # two wordings a later Brief told as one
                same[0].told[:0] = [w for w in other.told if w not in same[0].told]
                found.remove(other)
        # A Brief from before #1435 doesn't say which to-do its re-reminder is of when it changed the words.
        for (kid, a), again in zip(new, _by_message(new, known, prefixes)):
            if again is not None:
                _tell_again(again, a, prefixes)
            else:
                found.append(Due("", kid, a, [unprefixed(a.what, prefixes)]))
    for n, d in enumerate(found, 1):
        d.id = f"r{n}"
    return found


def tonight(cfg: Config, points: list[EarlierBrief], today: str, t: BriefText) -> list[Due]:
    """`due` for the Household `cfg`."""
    return due(points, today, cfg.re_reminders, t, caller(cfg, t))


def complete(brief: Brief, reminders: list[Due], messages: Collection[str], t: BriefText) -> None:
    """Make `brief`, as the model wrote it, account for each of tonight's `reminders`, and note in
    `brief.settled` those that needn't come again. `messages` are the ids of tonight's Messages."""
    if not reminders:
        return
    prefixes, tonights = _prefixes(t), set(messages)
    by_id = {d.id: d for d in reminders}
    items = [(section.kid, a) for section in brief.kids for a in section.action_items]
    open_: set[str] = set()

    # Which reminders each Action Item is of: those it names, or else the one it has the words of.
    named: list[tuple[ActionItem, list[Due]]] = []
    rest: list[tuple[str | None, ActionItem]] = []
    for kid, a in items:
        of = [by_id[i] for i in dict.fromkeys(a.reminds or []) if i in by_id] or [
            d for d in reminders if d.kid == kid and d.by == day_of(a)
            and _words(unprefixed(a.what, prefixes)) in {_words(w) for w in d.told}]
        if of:
            named.append((a, of))
            open_.update(d.id for d in of)
        else:
            rest.append((kid, a))

    settled = {s.id: by_id[s.id] for s in brief.settling
               if s.id in by_id and s.id not in open_ and tonights & set(s.refs or [])}
    left = [d for d in reminders if d.id not in open_ and d.id not in settled]
    named += [(a, [d]) for (_, a), d in zip(rest, _by_message(rest, left, prefixes)) if d is not None]

    accounted: set[str] = set(settled)
    for a, of in named:
        if tonights & set(a.refs or []):
            # A Message of tonight asks for it again, perhaps by another day: then the old one is over.
            settled.update({d.id: d for d in of if d.by != day_of(a)})
        else:
            # The same to-do as it was, so with its own day, Messages and prefix. One Action Item has
            # one day, so it can't stand for reminders due on different ones.
            first = next((d for d in of if d.by == day_of(a)), of[0])
            of = [d for d in of if d.by == first.by]
            a.by = first.by
            if not set(a.refs or []) & {r for d in of for r in d.item.refs or []}:
                a.refs = list(dict.fromkeys(r for d in of for r in d.item.refs or []))
            if not a.what.startswith(prefixes):
                a.what = t.re_reminder + a.what
        a.repeats = list(dict.fromkeys(w for d in of for w in d.told))
        accounted.update(d.id for d in of)

    add(brief, [d for d in reminders if d.id not in accounted], t)
    brief.settled = [Settled(d.kid, d.by, tuple(d.told)) for d in settled.values()]


def add(brief: Brief, reminders: list[Due], t: BriefText) -> None:
    """Add `reminders` to `brief` as the latest Brief that told each has it."""
    for d in reminders:
        section = next((k for k in brief.kids if k.kid == d.kid), None)
        if section is None:
            brief.kids.append(section := KidSection(d.kid))
        section.action_items.append(replace(d.item, what=t.re_reminder + d.told[-1], by=d.by,
                                            repeats=list(d.told), reminds=None))
    if reminders:
        log.info("Added %d of tonight's reminders the model left out", len(reminders))


def without(brief: Brief, settled: Collection[Settled], called: Callable[[str | None], str | None]) -> Brief:
    """An earlier `brief` without the to-dos that a later evening `settled`."""
    if not settled:
        return brief
    return replace(brief, kids=[
        replace(k, action_items=[a for a in k.action_items if not any(s.is_(called(k.kid), a) for s in settled)])
        for k in brief.kids])


def _prefixes(t: BriefText) -> tuple[str, ...]:
    return tuple(sorted({t.re_reminder, *PREFIXES}, key=len, reverse=True))


def _words(text: str) -> str:
    return " ".join(text.casefold().split())


def _wordings(item: ActionItem, prefixes: Iterable[str] = PREFIXES) -> set[str]:
    """The words `item` has, and those of the earlier to-dos it repeats."""
    return {_words(w) for w in (unprefixed(item.what, prefixes), *(item.repeats or []))}


def _tell_again(d: Due, item: ActionItem, prefixes: Iterable[str]) -> None:
    now = unprefixed(item.what, prefixes)
    d.told = [w for w in dict.fromkeys([*d.told, *(item.repeats or [])]) if w != now] + [now]
    # A re-reminder the model wrote without its Messages keeps those it had.
    d.item = item if item.refs else replace(item, refs=d.item.refs, ref_sources=d.item.ref_sources,
                                            ref_links=d.item.ref_links)


def _by_message(items: list[tuple[str | None, ActionItem]], reminders: list[Due],
                prefixes: tuple[str, ...]) -> list[Due | None]:
    """The reminder each of the re-reminded `items` is of, by its Kid, day and Messages, if it has
    any. One letter may ask for several things by the same day, so only when there are as many of
    the one as of the other: which is which then makes no difference, since all are told."""
    def candidates(kid: str | None, a: ActionItem) -> tuple[int, ...]:
        if not a.what.startswith(prefixes):
            return ()
        return tuple(n for n, d in enumerate(reminders) if d.kid == kid and d.by == day_of(a)
                     and (not d.item.refs or not a.refs or set(d.item.refs) & set(a.refs)))

    wanted = [candidates(kid, a) for kid, a in items]
    out: list[Due | None] = [None] * len(items)
    for group in set(filter(None, wanted)):
        alike = [n for n, w in enumerate(wanted) if w == group]
        if len(alike) == len(group):
            for n, d in zip(alike, group):
                out[n] = reminders[d]
    return out
