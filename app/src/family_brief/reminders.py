"""The earlier to-dos tonight's Brief reminds of, and the check that each one is in it (#1435).

The program works out which are due: on the evening before the due date (#1051), or every evening
until then with `re_reminders: daily` (#1054). The model accounts for each: still open, an Action
Item that `reminds` of it, or settled, citing the Message of tonight that shows it done, cancelled
or changed. One it accounts for in neither way the program adds itself, in the words of the latest
Brief that told it: a reminder too many is better than one lost.

The model may settle an earlier to-do that isn't due for a reminder yet as well. What was settled is
kept (actions/archive.py), so it doesn't come back on a later evening, whose model no longer sees
that Message."""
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
    """An earlier to-do due tomorrow or later, and whether tonight's Brief reminds of it (`now`).
    `item` is as the latest Brief that told it has it, and `told` every wording it was told in,
    without a re-reminder's prefix."""
    id: str
    kid: str | None
    item: ActionItem
    told: list[str]
    now: bool = True
    only_today: bool = False  # told first by a Brief already sent today, so it isn't reminded of today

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
    in another language. One it named nobody for is the Household's."""
    household = {t.household.casefold(), *(x.household.casefold() for x in TEXT.values())}
    return lambda kid: t.household if not kid or kid.casefold() in household else cfg.kid_called(kid)


def still_open(points: list[EarlierBrief], today: str, re_reminders: ReReminders, t: BriefText,
               called: Callable[[str | None], str | None]) -> list[Due]:
    """The to-dos of the earlier Briefs `points` (oldest first) due tomorrow or later, each once
    however many evenings told it: those to remind of tonight first, each in the order first told."""
    prefixes = _prefixes(t)
    found: list[Due] = []
    for day in points:
        known, new = list(found), []
        tonight: dict[int, str] = {}  # the words this evening told each to-do in
        for section in day.kids:
            for a in section.action_items:
                if not comes_again(a, today, "daily"):
                    continue
                kid, words, own = called(section.kid), _wordings(a, prefixes), _words(unprefixed(a.what, prefixes))
                # Two Action Items of one evening are two to-dos, though both say they repeat one:
                # the model may have told its parts apart.
                same = [d for d in found if d.kid == kid and d.by == day_of(a) and tonight.get(id(d), own) == own
                        and words & {_words(w) for w in d.told}]
                if not same:
                    new.append((kid, a))
                    continue
                _tell_again(same[0], a, prefixes)
                tonight[id(same[0])] = own
                known = [d for d in known if d not in same]
                same[0].only_today = all(d.only_today for d in same)
                for other in same[1:]:  # two wordings a later Brief told as one
                    same[0].told[:0] = [w for w in other.told if w not in same[0].told]
                    found.remove(other)
        # A Brief from before #1435 doesn't say which to-do its re-reminder is of when it changed the words.
        added: dict[tuple[str | None, str, str], Due] = {}
        for (kid, a), again in zip(new, _by_message(new, known, prefixes)):
            what = unprefixed(a.what, prefixes)
            if again is not None:
                _tell_again(again, a, prefixes)
            elif (key := (kid, day_of(a), _words(what))) not in added:
                added[key] = Due("", kid, a, [what], only_today=day.date == today)
        found += added.values()
    for d in found:
        d.now = comes_again(d.item, today, re_reminders) and not d.only_today
    found.sort(key=lambda d: not d.now)
    for n, d in enumerate(found, 1):
        d.id = f"r{n}"
    return found


def of_household(cfg: Config, points: list[EarlierBrief], today: str, t: BriefText) -> list[Due]:
    """`still_open` for the Household `cfg`."""
    return still_open(points, today, cfg.re_reminders, t, caller(cfg, t))


def complete(brief: Brief, to_dos: list[Due], messages: Collection[str], t: BriefText,
             called: Callable[[str | None], str | None]) -> None:
    """Make `brief`, as the model wrote it, account for each of the `to_dos` it is to remind of
    tonight, and note in `brief.settled` those of them all that needn't come again. `messages` are
    the ids of tonight's Messages, and `called` names a Kid as the `to_dos` do."""
    if not to_dos:
        return
    prefixes, tonights = _prefixes(t), set(messages)
    items = [(section, called(section.kid), a) for section in brief.kids for a in section.action_items]
    _cite_what_changed(brief, [a for *_, a in items], to_dos, tonights)
    named = [_named(kid, a, to_dos, prefixes, called(None)) for _, kid, a in items]

    # A re-reminder that names none is of the one with its Messages.
    taken = {d.id for of in named for d in of} | {s.id for s in brief.settling}
    rest = [n for n, of in enumerate(named) if not of]
    left = [d for d in to_dos if d.id not in taken]
    for n, d in zip(rest, _by_message([items[n][1:] for n in rest], left, prefixes)):
        named[n] = [d] if d is not None else []

    accounted: set[str] = set()
    settled: dict[str, Due] = {}
    asked_again: dict[str, list[str]] = {}  # tonight's Messages that ask again for one told elsewhere
    for (section, kid, a), of in zip(items, named):
        if not of:
            continue
        cited, on = [r for r in a.refs or [] if r in tonights], day_of(a)
        if cited and on and all(d.by != on for d in of):
            # Tonight's Message moved it: the old one is over. Reminders due on different days can't
            # all be the one that moved, so then none is. Nor is another Kid's of other Messages.
            of = [d for d in of if d.kid == kid or _shares_message(a, d)]
            if len({d.by for d in of}) == 1:
                settled.update({d.id: d for d in of})
                a.what = unprefixed(a.what, prefixes)
            continue
        # The same to-do as it was, so with its own Kid and day. One Action Item has one of each, so
        # it can't stand for the reminders of others: the program adds those.
        by = on if any(d.by == on for d in of) else of[0].by
        of = [d for d in of if d.by == by]
        own = [d for d in of if d.kid == kid]
        if not own and cited and not any(_shares_message(a, d) for d in of):
            continue  # what tonight's Message asks, though in the words of another's reminder
        for d in of:
            if d not in own:
                asked_again.setdefault(d.id, []).extend(cited)
        if not own or not cited and not any(d.now for d in own) and any(_akin(a, d, prefixes) for d in own):
            # Under another Kid than it is of, or one that isn't due for a reminder and nobody asked for.
            section.action_items = [x for x in section.action_items if x is not a]
            continue
        a.by = by
        a.repeats = list(dict.fromkeys(w for d in own for w in d.told))
        if not cited:
            if not set(a.refs or []) & {r for d in own for r in d.item.refs or []}:
                a.refs = list(dict.fromkeys(r for d in own for r in d.item.refs or []))
            if not a.what.startswith(prefixes):
                a.what = t.re_reminder + a.what
        accounted.update(d.id for d in own)
        # Written both as a reminder and for tonight's Message.
        twin = next((x for x in section.action_items if x is not a and day_of(x) == by and x.repeats == a.repeats
                     and _words(unprefixed(x.what, prefixes)) == _words(unprefixed(a.what, prefixes))), None)
        if twin is not None:
            twin.refs = list(dict.fromkeys([*(twin.refs or []), *(a.refs or [])]))
            section.action_items = [x for x in section.action_items if x is not a]

    # One the model both tells and settles is open. One it calls changed is settled only when the
    # Brief tells what tonight's Message asks for instead.
    told_from = {r for k in brief.kids for a in k.action_items for r in a.refs or []}
    by_id = {d.id: d for d in to_dos}
    for s in brief.settling:
        shown_by = tonights & set(s.refs or [])
        if s.id in by_id and s.id not in accounted and shown_by and (s.why != "changed" or shown_by & told_from):
            settled[s.id] = by_id[s.id]
            asked_again.pop(s.id, None)

    missing = [d for d in to_dos if d.id not in accounted and d.id not in settled
               and (d.now or asked_again.get(d.id))]
    add(brief, [replace(d, item=replace(d.item, refs=list(dict.fromkeys([*(d.item.refs or []), *asked_again[d.id]]))))
                if asked_again.get(d.id) else d for d in missing], t, called)
    if missing:
        log.info("Added %d of tonight's reminders the model left out", len(missing))
    brief.settled = [Settled(d.kid, d.by, tuple(d.told)) for d in settled.values()]


def _cite_what_changed(brief: Brief, items: list[ActionItem], to_dos: list[Due], tonights: set[str]) -> None:
    """An Action Item that names a to-do the model says changed, by another day, is what changed: it
    cites the Message that says so, when the model gave it only the old ones."""
    by_id = {d.id: d for d in to_dos}
    for s in brief.settling:
        shown_by = [r for r in s.refs or [] if r in tonights]
        if s.why != "changed" or s.id not in by_id or not shown_by:
            continue
        for a in items:
            if s.id in (a.reminds or []) and day_of(a) not in ("", by_id[s.id].by):
                a.refs = list(dict.fromkeys([*(a.refs or []), *shown_by]))


def _named(kid: str | None, a: ActionItem, to_dos: list[Due], prefixes: tuple[str, ...],
           household: str | None) -> list[Due]:
    """Which of the `to_dos` the model's Action Item `a` is: those it names, unless its own words,
    Kid and day are another's. An id of another Kid's counts only when a Message agrees: two Kids
    may each have the same to do. For one of the whole Household's, the same words are enough."""
    exact = [d for d in to_dos if d.kid == kid and d.by == day_of(a)
             and _words(unprefixed(a.what, prefixes)) in {_words(w) for w in d.told}]
    ids = [d for d in to_dos if d.id in (a.reminds or []) and (
        d.kid == kid or _shares_message(a, d) or household in (kid, d.kid) and _akin(a, d, prefixes))]
    return ids if all(d in ids for d in exact) else exact


def _shares_message(a: ActionItem, d: Due) -> bool:
    return bool(set(a.refs or []) & set(d.item.refs or []))


def _akin(a: ActionItem, d: Due, prefixes: tuple[str, ...]) -> bool:
    return (_shares_message(a, d)
            or _words(unprefixed(a.what, prefixes)) in {_words(w) for w in d.told})


def add(brief: Brief, reminders: list[Due], t: BriefText, called: Callable[[str | None], str | None]) -> None:
    """Add `reminders` to `brief` as the latest Brief that told each has it."""
    for d in reminders:
        section = next((k for k in brief.kids if called(k.kid) == d.kid), None)
        if section is None:
            brief.kids.append(section := KidSection(d.kid))
        section.action_items.append(replace(d.item, what=t.re_reminder + d.told[-1], by=d.by,
                                            repeats=list(d.told), reminds=None))


def without(brief: Brief, settled: Collection[Settled], t: BriefText, called: Callable[[str | None], str | None],
            same_evening: bool = False) -> Brief:
    """An earlier `brief` without the to-dos that a later evening `settled`, or a later Brief of the
    `same_evening`: that one doesn't know the words this one told them in, only those from before."""
    prefixes = _prefixes(t)
    over = {(called(s.kid), s.by, _words(w)) for s in settled for w in s.told}

    def is_over(kid: str | None, a: ActionItem) -> bool:
        words = _wordings(a, prefixes) if same_evening else {_words(unprefixed(a.what, prefixes))}
        return any((called(kid), day_of(a), w) in over for w in words)

    if not over:
        return brief
    return replace(brief, kids=[replace(k, action_items=[a for a in k.action_items if not is_over(k.kid, a)])
                                for k in brief.kids])


def _prefixes(t: BriefText) -> tuple[str, ...]:
    return tuple(sorted({t.re_reminder, *PREFIXES}, key=len, reverse=True))


def _words(text: str) -> str:
    return " ".join(text.casefold().split())


def _wordings(item: ActionItem, prefixes: Iterable[str]) -> set[str]:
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
