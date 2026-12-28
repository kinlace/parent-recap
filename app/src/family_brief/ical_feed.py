"""Reading an iCal subscription link, which MyClub and the calendar links Source share: the
download, which never lets the link out in an error, and the upcoming events of the feed read,
each occurrence of a recurring one on its own.
The link's path and query carry a personal token, so everything here names the host and the HTTP
status only."""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any, TypeVar
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from dateutil.rrule import rrulestr
from dateutil.tz import resolve_imaginary
from icalendar import Calendar, Event
from icalendar.prop import vRecur

from .collectors.base import retry_once_on_timeout

log = logging.getLogger(__name__)

T = TypeVar("T")

LOOKAHEAD_DAYS = 14
LOOKBACK_HOURS = 6  # an event that started this long ago is still shown
# A rule with more dates than this around the window isn't a family's event (an hourly one has
# fewer). It counts as one that can't be read, so it can't flood the Brief and the calendar.
MAX_OCCURRENCES = 500
# How many dates a rule with a COUNT is counted through at most: over 250 years of days.
MAX_COUNTED = 100_000
# How far one step of a rule goes. Months and years aren't here: they differ in length, and an
# event has had few of them.
STEPS = {"SECONDLY": timedelta(seconds=1), "MINUTELY": timedelta(minutes=1),
         "HOURLY": timedelta(hours=1), "DAILY": timedelta(days=1), "WEEKLY": timedelta(weeks=1)}

# The parts of a rule that can leave an hourly or more frequent one without a date for years, or
# for ever (February 30). No calendar app writes the two together.
SELDOM = ("BYMONTH", "BYMONTHDAY", "BYYEARDAY", "BYWEEKNO", "BYSETPOS")


class FetchError(Exception):
    """A failed download of an iCal link. It names only the host and the HTTP status, since the
    link's path and query carry a personal token (requests puts them in its errors)."""


def normalize_url(url: str) -> str:
    """The link to download: a webcal:// link is fetched over https://."""
    if url.startswith("webcal://"):
        return "https://" + url[len("webcal://"):]
    return url


def download(url: str, what: str = "the calendar link") -> str:
    """The calendar at `url` (webcal:// or https://), as iCal text. `what` names the Source in
    the log and in an error with no host to name. The link goes to `requests` as it is. A query such
    as `auth[user_id]=1&auth[signature]=x` goes out with each bracket written %5B or %5D, as
    requests and urllib3 always write it, which a server decodes to the same keys."""
    url = normalize_url(url)
    host = urlsplit(url).hostname or what
    try:
        r = retry_once_on_timeout(lambda: requests.get(url, timeout=30),
                                  (requests.Timeout,), f"{what} {host}")
    except Exception as e:
        raise FetchError(f"{host}: {type(e).__name__}") from None
    if r.status_code >= 400:
        raise FetchError(f"{host} answered HTTP {r.status_code}")
    return r.text


def _as_utc(value: date, home: tzinfo) -> datetime:
    """The moment in UTC of a feed's `value`: a day is its midnight in `home`, and a time with no
    zone is one there. A time a daylight saving change skips has the offset from before it (RFC
    5545, 3.3.5), also in a zone the feed defines itself, which would give the one from after."""
    if not isinstance(value, datetime):
        value = datetime.combine(value, time(0))
    value = value if value.tzinfo else value.replace(tzinfo=home)
    return resolve_imaginary(value).astimezone(timezone.utc)


@dataclass(frozen=True)
class FeedEvent:
    """One event of a feed, or one occurrence of a recurring one. Its times are in UTC, except an
    all-day one's: as in a CalendarEvent, `start` is the Household's local midnight of its first
    day and `end` that of its last, or None when it has one day. `summary` can be empty."""
    uid: str
    summary: str
    start: datetime
    end: datetime | None
    location: str | None
    description: str
    # The start the rule gives this occurrence, which it keeps when it is moved. None when the
    # event doesn't recur.
    occurrence: datetime | None = None
    all_day: bool = False
    # The start a calendar knows it by when that isn't `start`, as in a CalendarEvent.
    known_start: datetime | None = None


def add_if_new(seen: set[tuple], ext_id: str, event: FeedEvent) -> bool:
    """Adds `event`, whose id is `ext_id`, to `seen`, and says whether it was new. An event that
    doesn't recur is known by its id alone, and an occurrence by the start its rule gives it, so
    one that only one of two feeds has moved is still one. Two that share an id and a start are
    one too."""
    keys = {(ext_id, "occurrence", event.occurrence), (ext_id, "start", event.start)}
    new = not keys & seen
    if new:
        seen |= keys
    return new


def upcoming(cal: Calendar, now: datetime, tz: str, name: str = "A calendar") -> Iterator[FeedEvent]:
    """The events of `cal` that start from LOOKBACK_HOURS ago to LOOKAHEAD_DAYS ahead of `now`, and
    the all-day ones that began earlier and whose last day isn't over: each occurrence of a
    recurring one on its own, and none that is cancelled. A day, or a time with no zone, is one in
    `tz`, the Household's timezone. What can't be read is logged under the feed's `name`, without
    quoting the feed, and the rest is still given."""
    home = ZoneInfo(tz)
    today = datetime.combine(now.astimezone(home), time(0), home)
    first, last = now - timedelta(hours=LOOKBACK_HOURS), now + timedelta(days=LOOKAHEAD_DAYS)
    # An occurrence that was changed is a VEVENT of its own, with the UID of the recurring one.
    by_uid: dict[str | int, list[Event]] = {}
    for n, comp in enumerate(cal.walk("VEVENT")):
        by_uid.setdefault(str(comp.get("UID", "")) or n, []).append(comp)
    for comps in by_uid.values():
        for event in _events(comps, first, last, home, name):
            running = event.all_day and (event.end or event.start) >= today
            if (running or first <= event.start) and event.start <= last:
                yield event


def _events(comps: list[Event], first: datetime, last: datetime, home: tzinfo,
            name: str) -> Iterator[FeedEvent]:
    """The events of the VEVENTs `comps`, which share a UID: the whole ones, by their rules, and
    the changed occurrences (those with a RECURRENCE-ID) in place of the ones they change."""
    whole: list[Event] = []
    changed: dict[datetime, tuple[date, Event]] = {}
    for comp in comps:
        if "RECURRENCE-ID" not in comp:
            whole.append(comp)
            continue
        found = _read(name, "RECURRENCE-ID", lambda: [
            (_as_utc(value, home), value) for line in _lines(comp, "RECURRENCE-ID")
            for value in _values(line)])
        if not found:
            continue
        if any(line.params.get("RANGE") for line in _lines(comp, "RECURRENCE-ID")):
            log.warning("%s: a change to an occurrence and all after it is read as a change to "
                        "that one only", name)
        key, original = found[0]
        if key not in changed or _revision(comp) >= _revision(changed[key][1]):
            changed[key] = original, comp
    # A feed can still list the event as it was before it was cancelled.
    cancelled = max((_revision(comp) for comp in whole if _cancelled(comp)), default=0)
    on = [comp for comp in whole if not _cancelled(comp) and _revision(comp) >= cancelled]
    if whole and not on:
        return
    replaced = [original for original, _ in changed.values()]
    for comp in on:
        yield from _read(name, "dates", lambda: _whole(comp, replaced, first, last, home, name))
    for key, (_, comp) in changed.items():
        if not _cancelled(comp):
            yield from _read(name, "dates", lambda: _single(comp, key, home, name))


def _whole(comp: Event, replaced: list[date], first: datetime, last: datetime, home: tzinfo,
           name: str) -> list[FeedEvent]:
    """The event `comp`, or its occurrences around `first` to `last` when it recurs, without those
    whose original start is in `replaced`."""
    if "DTSTART" not in comp:
        return []
    clock = _Clock.of(comp["DTSTART"].dt, home)
    begin = clock.wall(comp["DTSTART"].dt)
    if "RRULE" not in comp and "RDATE" not in comp:
        return [] if clock.is_any(begin, replaced) else _single(comp, None, home, name)
    end = _end(comp, home, name)
    length = None if end is None else clock.wall(end) - begin
    # A day more on each side, since these are local times.
    since, until = clock.wall(first) - timedelta(days=1), clock.wall(last) + timedelta(days=1)
    if clock.all_day and length:  # one that began before the window can still be running
        since -= max(length, timedelta(0))
    lengths = {begin: length}  # each start; the event's own is one, whatever the rule says
    for rule in _lines(comp, "RRULE"):
        starts = _read(name, "RRULE", lambda: _by_rule(rule, begin, clock, since, until))
        lengths.update(dict.fromkeys(starts, length))
    for line in _lines(comp, "RDATE"):
        lengths.update(_read(name, "RDATE", lambda: [_by_date(v, clock, length) for v in _values(line)]))
    removed = list(replaced)
    for line in _lines(comp, "EXDATE"):
        removed += _read(name, "EXDATE", lambda: _values(line))
    return [_event(comp, clock.value(start), None if lasts is None else clock.value(start + lasts),
                   _as_utc(clock.value(start), home), home)
            for start, lasts in sorted(lengths.items(), key=lambda item: item[0])
            if since <= start <= until and not clock.is_any(start, removed)]


def _by_rule(rule: vRecur, begin: datetime, clock: _Clock, since: datetime,
             until: datetime) -> list[datetime]:
    """The local starts from `since` to `until` that `rule` gives an event that began at `begin`.
    Raises when the rule can't be read or gives more dates than a family's event has."""
    freq, interval = str(rule["FREQ"][0]).upper(), int(rule.get("INTERVAL", [1])[0])
    if interval < 1:  # dateutil would never get past the first date
        raise ValueError("no interval")
    if freq in ("SECONDLY", "MINUTELY", "HOURLY") and any(part in rule for part in SELDOM):
        # dateutil could step through thousands of years for a date that never comes.
        raise ValueError("a frequent rule for few days")
    if "UNTIL" in rule:
        stop = rule["UNTIL"][0]
        through_the_day = not clock.all_day and not isinstance(stop, datetime)
        until = min(until, datetime.combine(stop, time.max) if through_the_day else clock.wall(stop))
    if begin > until:
        return []
    if freq in STEPS and "COUNT" not in rule and begin < since:
        # Whole steps ahead, so an old or a very frequent rule isn't walked from its first date.
        step = STEPS[freq] * interval
        begin += (since - begin) // step * step
    # Without UNTIL, applied here: dateutil wants it in the same kind of time as the start.
    text = vRecur({k: v for k, v in rule.items() if k.upper() != "UNTIL"}).to_ical().decode()
    starts: list[datetime] = []
    for n, start in enumerate(rrulestr(text, dtstart=begin)):
        if start > until:
            break
        if start >= since:
            starts.append(start)
        if n >= MAX_COUNTED or len(starts) > MAX_OCCURRENCES:
            raise ValueError("too many dates")
    return starts


def _by_date(value: Any, clock: _Clock, length: timedelta | None) -> tuple[datetime, timedelta | None]:
    """The local start an RDATE's `value` adds, and how long it lasts: a period says so itself."""
    if not isinstance(value, tuple):
        return clock.wall(value), length
    start, stop = clock.wall(value[0]), value[1]
    return start, stop if isinstance(stop, timedelta) else clock.wall(stop) - start


@dataclass(frozen=True)
class _Clock:
    """The local time a recurring event starts in, which its rule counts in, so an occurrence
    keeps its time of day over a daylight saving change. `zone` is None when the feed gives none,
    and the time is then one in `home`."""
    all_day: bool
    zone: tzinfo | None
    home: tzinfo

    @classmethod
    def of(cls, start: date, home: tzinfo) -> _Clock:
        zone = start.tzinfo if isinstance(start, datetime) else None
        return cls(not isinstance(start, datetime), zone, home)

    def wall(self, value: date) -> datetime:
        """`value` as this clock shows it, with no zone. An all-day event has only the day."""
        if self.all_day or not isinstance(value, datetime):
            return datetime(value.year, value.month, value.day)
        return value.astimezone(self.zone or self.home).replace(tzinfo=None) if value.tzinfo else value

    def value(self, wall: datetime) -> date:
        """The local `wall` as the feed gives the event's own start: a day, or a time in its zone,
        if it has one."""
        return wall.date() if self.all_day else wall.replace(tzinfo=self.zone)

    def is_any(self, start: datetime, values: list[Any]) -> bool:
        """Whether the occurrence at the local `start` is one of `values`; a date is any that day.
        A time in this clock's zone, or in none, is compared as the clock shows it, and an all-day
        event's by its day. A time in another zone, such as UTC, is compared by its moment, since
        the clock never shows a `start` that a daylight saving change skips."""
        def is_it(value: Any) -> bool:
            if not isinstance(value, datetime):
                return value == start.date()
            if self.all_day or value.tzinfo in (None, self.zone or self.home):
                return self.wall(value) == start
            return _as_utc(value, self.home) == _as_utc(self.value(start), self.home)
        return any(is_it(v) for v in values)


def _single(comp: Event, occurrence: datetime | None, home: tzinfo, name: str) -> list[FeedEvent]:
    """The VEVENT `comp` at its own start, if it has one."""
    if "DTSTART" not in comp:
        return []
    return [_event(comp, comp["DTSTART"].dt, _end(comp, home, name), occurrence, home)]


def _event(comp: Event, start: date, end: date | None, occurrence: datetime | None,
           home: tzinfo) -> FeedEvent:
    """The event `comp` from `start` to `end`, each a day or a time as the feed gives it."""
    all_day = not isinstance(start, datetime)
    begins, ends = _as_utc(start, home), None if end is None else _as_utc(end, home)
    if all_day:
        begins = datetime.combine(start, time(0), home)
        last = start if end is None else end - timedelta(days=1)  # `end` is the day after it
        ends = datetime.combine(last, time(0), home) if last > start else None
    return FeedEvent(
        uid=str(comp.get("UID", "")),
        summary=str(comp.get("SUMMARY", "")).strip(),
        start=begins,
        end=ends,
        location=str(comp.get("LOCATION", "")).strip() or None,
        description=str(comp.get("DESCRIPTION", "")).strip(),
        occurrence=occurrence,
        all_day=all_day,
        known_start=_as_utc(start, timezone.utc) if all_day or start.tzinfo is None else None)


def _end(comp: Event, home: tzinfo, name: str) -> date | None:
    """When `comp` ends, by its DTEND or its DURATION, or None when neither says so. An all-day
    event's is the day after its last, also when the feed gives a time."""
    if "DTEND" in comp:
        found = _read(name, "DTEND", lambda: [comp["DTEND"].dt])
    elif "DURATION" in comp:
        found = _read(name, "DURATION", lambda: [comp["DTSTART"].dt + comp["DURATION"].dt])
    else:
        found = []
    if not found:
        return None
    [end] = found
    if isinstance(end, datetime) and not isinstance(comp["DTSTART"].dt, datetime):
        last = (_as_utc(end, home) - timedelta(microseconds=1)).astimezone(home).date()
        return last + timedelta(days=1)
    return end


def _cancelled(comp: Event) -> bool:
    return str(comp.get("STATUS", "")).strip().upper() == "CANCELLED"


def _revision(comp: Event) -> int:
    """How often the event was changed when `comp` was written, so the highest is the newest."""
    try:
        return int(comp.get("SEQUENCE", 0))
    except (TypeError, ValueError):
        return 0


def _lines(comp: Event, prop: str) -> list[Any]:
    """Each line `prop` of `comp`: icalendar gives a list only when there are several."""
    found = comp.get(prop, [])
    return found if isinstance(found, list) else [found]


def _values(line: Any) -> list[Any]:
    """The dates, times and periods in one line. Raises when it can't be read."""
    return [value.dt for value in line.dts]


def _read(name: str, what: str, read: Callable[[], list[T]]) -> list[T]:
    """What `read` gives, or nothing when it fails, which is logged under the feed's `name` with
    the error's type only, since its message can quote the feed."""
    try:
        return read()
    except Exception as e:
        log.warning("%s: an event's %s couldn't be read (%s), so some of its dates may be missing "
                    "or wrong", name, what, type(e).__name__)
        return []
