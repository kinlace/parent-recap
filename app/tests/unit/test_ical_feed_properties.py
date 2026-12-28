"""Rules that hold for any calendar `ical_feed.upcoming` reads, on calendars Hypothesis makes up
(#1399): all-day, zoned, UTC and floating events, one-off and recurring, with removed, cancelled,
moved and added occurrences, read in five Household timezones around daylight saving changes,
midnight, New Year and February 29. The dates to expect come from counting day by day (`_days`).

A failure prints the smallest calendar found that breaks the rule, as the feed and as the test's
`case=Case(...)`. To run just that one again, put `@example(case=Case(...))` above the test (from
hypothesis import example). The same pytest command on the same commit makes up the same calendars;
another one can differ a little, since Hypothesis also tries constants of the modules it has loaded.

The generated clock times are never ones a daylight saving change skips or repeats: those, and the
key cases in each timezone, are in the tables at the end. All events are made up."""
from __future__ import annotations

import datetime
from collections.abc import Iterator
from dataclasses import dataclass, replace
from zoneinfo import ZoneInfo

import pytest
from hypothesis import HealthCheck, given, note, settings, strategies as st
from icalendar import Calendar

from family_brief import ical_feed

HOMES = ("Europe/Helsinki", "Europe/Amsterdam", "America/New_York", "Asia/Karachi", "UTC")
ALL_DAY, FLOATING = "all-day", "floating"
KINDS = (ALL_DAY, FLOATING, *HOMES)
WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
DAY = datetime.timedelta(days=1)

# Each zone's days of a daylight saving change in 2026.
CHANGES = {"Europe/Helsinki": (datetime.date(2026, 3, 29), datetime.date(2026, 10, 25)),
           "Europe/Amsterdam": (datetime.date(2026, 3, 29), datetime.date(2026, 10, 25)),
           "America/New_York": (datetime.date(2026, 3, 8), datetime.date(2026, 11, 1))}
# The days of `now`: ordinary ones, then before and on each change, New Year and February 29.
TODAYS = (datetime.date(2026, 9, 15), datetime.date(2026, 12, 15),
          *sorted({day - n * DAY for days in CHANGES.values() for day in days for n in (0, 1, 10)}),
          datetime.date(2026, 12, 31), datetime.date(2027, 1, 1), datetime.date(2028, 2, 20),
          datetime.date(2028, 2, 28), datetime.date(2028, 2, 29))
# The Household's clock at `now`, just before and after midnight among them.
HOURS = (datetime.time(21), datetime.time(0), datetime.time(0, 1), datetime.time(12), datetime.time(23, 59))
# When events start. No change skips or repeats these, nor any of them with a length below added.
STARTS = (datetime.time(17), datetime.time(8, 15), datetime.time(0), datetime.time(0, 30), datetime.time(23, 30))
LENGTHS = (None, datetime.timedelta(minutes=20), DAY, DAY + datetime.timedelta(minutes=20), 3 * DAY)

# The same calendars on each run and on a slow runner: no random seed, no failures remembered
# from the last run, and no check that goes by the clock.
SAME_EACH_RUN = settings(derandomize=True, database=None, deadline=None, max_examples=200,
                         suppress_health_check=[HealthCheck.too_slow])


@dataclass(frozen=True)
class Event:
    """An event as the test makes it up. `start` is on its own clock, midnight for an all-day one.
    Occurrences are named by how many days after `start` the feed's rule puts them."""
    kind: str  # ALL_DAY, FLOATING or its timezone
    start: datetime.datetime
    lasts: datetime.timedelta | None = None
    by_duration: bool = False  # DURATION instead of DTEND
    freq: str | None = None  # "DAILY" or "WEEKLY"
    interval: int = 1
    weekdays: tuple[int, ...] = ()  # besides that of `start`, when weekly
    count: int | None = None
    until: datetime.datetime | None = None
    added: tuple[int, ...] = ()  # RDATE
    removed: tuple[int, ...] = ()  # EXDATE
    cancelled: tuple[int, ...] = ()
    moved: tuple[tuple[int, datetime.datetime], ...] = ()  # each with its new start
    changes_in_utc: bool = False  # EXDATE and RECURRENCE-ID give a zoned event's times in UTC


@dataclass(frozen=True)
class Case:
    events: tuple[Event, ...]
    now: datetime.datetime  # on the Household's clock
    home: str = "Europe/Helsinki"


@dataclass(frozen=True)
class Shown:
    """An event as a family should see it, on the event's own clock. An all-day one ends on its
    last day."""
    title: str
    start: datetime.datetime
    end: datetime.datetime | None
    all_day: bool


# ── What to expect, counted without `ical_feed` or `dateutil`

def _days(event: Event, through: datetime.date) -> Iterator[int]:
    """Counts the days from the event's start `through` a day, and gives those its rule falls on."""
    counted = 0
    for n in range((through - event.start.date()).days + 1):
        start = event.start + n * DAY
        if (event.until and start > event.until) or counted == event.count:
            return
        if event.freq is None:
            on = n == 0
        elif event.freq == "DAILY":
            on = n % event.interval == 0
        else:
            weeks = (event.start.weekday() + n) // 7  # since the Monday of the first week
            on = weeks % event.interval == 0 and start.weekday() in (event.start.weekday(), *event.weekdays)
        if on:
            counted += 1
            yield n


def _zone(kind: str, home: str) -> ZoneInfo:
    """Where the clock of an event of this `kind` is, read by a Household in `home`."""
    return ZoneInfo(home if kind in (ALL_DAY, FLOATING) else kind)


def _instant(event: Event, clock: datetime.datetime, home: str) -> datetime.datetime:
    return clock.replace(tzinfo=_zone(event.kind, home)).astimezone(datetime.timezone.utc)


def _now(case: Case) -> datetime.datetime:
    return case.now.replace(tzinfo=ZoneInfo(case.home)).astimezone(datetime.timezone.utc)


def _expected(case: Case) -> list[Shown]:
    """What a family should see of the case's events, in the order `_given` gives them."""
    now, found = _now(case), []
    for i, event in enumerate(case.events):
        changed = {*event.removed, *event.cancelled, *(n for n, _ in event.moved)}
        # Two days more, since another timezone can be a day ahead.
        through = (case.now + (ical_feed.LOOKAHEAD_DAYS + 2) * DAY).date()
        starts = [(f"event {i}", event.start + n * DAY)
                  for n in {*_days(event, through), *event.added} - changed]
        starts += [(f"event {i} moved from day {n}", start) for n, start in event.moved]
        for title, start in starts:
            end = None if event.lasts is None else start + event.lasts
            begins = _instant(event, start, case.home)
            if event.kind == ALL_DAY:
                end = end - DAY if end and end - DAY > start else None
                in_time = (end or start).date() >= case.now.date()
            else:
                in_time = begins >= now - datetime.timedelta(hours=ical_feed.LOOKBACK_HOURS)
            if in_time and begins <= now + ical_feed.LOOKAHEAD_DAYS * DAY:
                found.append(Shown(title, start, end, event.kind == ALL_DAY))
    return sorted(found, key=repr)


# ── The calendar as a feed writes it, and what `upcoming` gives of it

def _time(name: str, event: Event, *clocks: datetime.datetime, in_utc: bool = False) -> str:
    """The line `name` with each of `clocks`, written as the event's kind of time is."""
    if event.kind == ALL_DAY:
        return f"{name};VALUE=DATE:" + ",".join(f"{c:%Y%m%d}" for c in clocks)
    if event.kind == FLOATING:
        return f"{name}:" + ",".join(f"{c:%Y%m%dT%H%M%S}" for c in clocks)
    if event.kind == "UTC" or in_utc:
        return f"{name}:" + ",".join(f"{_instant(event, c, event.kind):%Y%m%dT%H%M%SZ}" for c in clocks)
    return f"{name};TZID={event.kind}:" + ",".join(f"{c:%Y%m%dT%H%M%S}" for c in clocks)


def _times(event: Event, start: datetime.datetime) -> list[str]:
    lines = [_time("DTSTART", event, start)]
    if event.lasts is None:
        return lines
    if not event.by_duration:
        return [*lines, _time("DTEND", event, start + event.lasts)]
    minutes = event.lasts.seconds // 60
    return [*lines, f"DURATION:P{event.lasts.days}D" + (f"T{minutes}M" if minutes else "")]


def _rule(event: Event) -> str:
    rule = f"RRULE:FREQ={event.freq};INTERVAL={event.interval}"
    if event.weekdays:
        rule += ";BYDAY=" + ",".join(WEEKDAYS[d] for d in sorted({event.start.weekday(), *event.weekdays}))
    if event.count is not None:
        rule += f";COUNT={event.count}"
    if event.until:  # in UTC when the event has a zone (RFC 5545)
        rule += ";UNTIL=" + _time("", event, event.until, in_utc=True).rpartition(":")[2]
    return rule


def _vevents(i: int, event: Event) -> list[list[str]]:
    """The VEVENTs of the event: its own, and one for each occurrence moved or cancelled."""
    def original(name: str, n: int) -> str:
        return _time(name, event, event.start + n * DAY, in_utc=event.changes_in_utc)
    whole = [f"UID:{i}", f"SUMMARY:event {i}", *_times(event, event.start)]
    if event.freq:
        whole.append(_rule(event))
    if event.added:
        whole.append(_time("RDATE", event, *(event.start + n * DAY for n in event.added)))
    whole += [original("EXDATE", n) for n in event.removed]
    return [whole,
            *([f"UID:{i}", f"SUMMARY:event {i} moved from day {n}", original("RECURRENCE-ID", n),
               *_times(event, start)] for n, start in event.moved),
            *([f"UID:{i}", f"SUMMARY:event {i}", original("RECURRENCE-ID", n), "STATUS:CANCELLED",
               *_times(event, event.start + n * DAY)] for n in event.cancelled)]


def _feed(vevents: list[list[str]]) -> str:
    return "\n".join(["BEGIN:VCALENDAR", "VERSION:2.0",
                      *(line for v in vevents for line in ("BEGIN:VEVENT", *v, "END:VEVENT")),
                      "END:VCALENDAR", ""])


def _upcoming(text: str, now: datetime.datetime, home: str) -> list[ical_feed.FeedEvent]:
    return list(ical_feed.upcoming(Calendar.from_ical(text.replace("\n", "\r\n")), now, home, "Football"))


def _given(case: Case, broken: list[str] | None = None, at: int = 0) -> list[Shown]:
    """What `upcoming` gives of the case's events, each on its own clock, with the VEVENT `broken`
    in the feed too, at the place `at`."""
    vevents = [v for i, event in enumerate(case.events) for v in _vevents(i, event)]
    if broken:
        vevents.insert(at, ["UID:broken", *broken])
    text = _feed(vevents)
    note(f"{text}read in {case.home} at {_now(case)}")

    def shown(e: ical_feed.FeedEvent) -> Shown:
        kind = case.events[int(e.uid)].kind
        zone = _zone(kind, case.home)
        start, end = (t and t.astimezone(zone).replace(tzinfo=None) for t in (e.start, e.end))
        return Shown(e.summary, start, end, e.all_day)
    return sorted((shown(e) for e in _upcoming(text, _now(case), case.home) if e.uid != "broken"), key=repr)


# ── The calendars made up

@st.composite
def _events(draw: st.DrawFn, now: datetime.datetime, kinds: tuple[str, ...], recurs: bool, changed: bool) -> Event:
    """An event around `now`: one that recurs, without an end, when `recurs`, and has at least one
    occurrence removed, cancelled or moved when `changed`."""
    kind = draw(st.sampled_from(kinds))
    midnight = datetime.datetime.combine(now.date(), datetime.time(0))

    def clock(day: int) -> datetime.datetime:
        time = datetime.time(0) if kind == ALL_DAY else draw(st.sampled_from(STARTS))
        return datetime.datetime.combine((midnight + day * DAY).date(), time)
    since = draw(st.integers(0, 30) | st.integers(-15, 0) | st.sampled_from((90, 365, 1000)))  # days ago
    event = Event(kind, clock(-since), by_duration=draw(st.booleans()), changes_in_utc=draw(st.booleans()),
                  lasts=draw(st.sampled_from((None, DAY, 2 * DAY, 5 * DAY) if kind == ALL_DAY else LENGTHS)),
                  freq=draw(st.sampled_from(("WEEKLY", "DAILY") if recurs else (None, "WEEKLY", "DAILY"))))
    if event.freq:
        event = replace(event, interval=draw(st.integers(1, 3)))
    if event.freq == "WEEKLY":
        others = [d for d in range(7) if d != event.start.weekday()]
        event = replace(event, weekdays=tuple(draw(st.lists(st.sampled_from(others), unique=True, max_size=2))))
    if event.freq and not recurs:
        ends = draw(st.sampled_from((None, "COUNT", "UNTIL")))
        if ends == "COUNT":
            event = replace(event, count=draw(st.integers(1, 40)))
        elif ends == "UNTIL":  # exactly at an occurrence's time that day, or a minute before it
            until = event.start + max(1, since + draw(st.integers(-5, 20))) * DAY
            early = datetime.timedelta(minutes=0 if kind == ALL_DAY else draw(st.sampled_from((0, 1))))
            event = replace(event, until=until - early)
    around = range(max(1, since - 8), since + 20)
    if not recurs and around:
        event = replace(event, added=tuple(draw(st.lists(st.sampled_from(around), unique=True, max_size=2))))
    if not event.freq and not event.added:
        return event
    days = {n for n in _days(event, (midnight + 25 * DAY).date()) if n >= since - 8} | {*event.added}
    if not days:
        return event
    changes = draw(st.lists(st.sampled_from(sorted(days)), unique=True, min_size=int(changed), max_size=3))
    how = {n: draw(st.sampled_from(("removed", "cancelled", "moved"))) for n in changes}
    return replace(event, removed=tuple(n for n in changes if how[n] == "removed"),
                   cancelled=tuple(n for n in changes if how[n] == "cancelled"),
                   moved=tuple((n, clock(draw(st.integers(-8, 20)))) for n in changes if how[n] == "moved"))


@st.composite
def _cases(draw: st.DrawFn, kinds: tuple[str, ...] = KINDS, recurs: bool = False, changed: bool = False,
           todays: tuple[datetime.date, ...] = TODAYS, most: int = 3) -> Case:
    now = datetime.datetime.combine(draw(st.sampled_from(todays)), draw(st.sampled_from(HOURS)))
    events = draw(st.lists(_events(now, kinds, recurs, changed), min_size=1, max_size=most))
    return Case(tuple(events), now, draw(st.sampled_from(HOMES)))


@st.composite
def _over_a_change(draw: st.DrawFn) -> Case:
    """A recurring event in a zone whose clocks change in the days ahead."""
    zone = draw(st.sampled_from(tuple(CHANGES)))
    days = tuple(day - n * DAY for day in CHANGES[zone] for n in range(1, 13))
    return draw(_cases((zone,), recurs=True, todays=days, most=1))


# ── The rules

def _in_every_home(case: Case) -> list[Case]:
    return [replace(case, home=home) for home in HOMES]


@SAME_EACH_RUN
@given(case=_cases((ALL_DAY,), most=2))
def test_an_all_day_event_is_all_day_on_the_feed_s_dates_in_every_timezone(case):
    for there in _in_every_home(case):
        assert _given(there) == _expected(there)


@SAME_EACH_RUN
@given(case=_cases((FLOATING,), most=2))
def test_a_floating_time_is_the_same_clock_time_in_every_timezone(case):
    for there in _in_every_home(case):
        assert _given(there) == _expected(there)


@SAME_EACH_RUN
@given(case=_over_a_change())
def test_a_recurring_event_keeps_its_clock_time_over_a_daylight_saving_change(case):
    assert _given(case) == _expected(case)


@SAME_EACH_RUN
@given(case=_cases())
def test_every_occurrence_in_the_window_is_given_once(case):
    assert _given(case) == _expected(case)


@SAME_EACH_RUN
@given(case=_cases(recurs=True, changed=True, most=2))
def test_a_removed_or_cancelled_occurrence_is_not_given_and_a_moved_one_only_at_its_new_time(case):
    assert _given(case) == _expected(case)


# Each can't be read somewhere. They start before any `now`, or a rule wouldn't be read at all.
BROKEN = (["DTSTART:secret"], ["SUMMARY:no start"], ["DTSTART:20261299T990000Z"],
          ["DTSTART:20260101T150000Z", "RRULE:FREQ=SECRETLY"],
          ["DTSTART:20260101T150000Z", "RRULE:FREQ=WEEKLY;INTERVAL=0"],
          ["DTSTART:20260101T150000Z", "RRULE:FREQ=SECONDLY"],
          ["DTSTART:20260101T150000Z", "RRULE:FREQ=WEEKLY", "EXDATE:secret"],
          ["DTSTART:20260101T150000Z", "RDATE:secret"], ["DTSTART:20260101T150000Z", "DTEND:secret"],
          ["DTSTART;TZID=Nowhere/Secret:20260101T150000", "DURATION:secret"],
          ["DTSTART:20260101T150000Z", "RECURRENCE-ID:secret"])


@SAME_EACH_RUN
@given(case=_cases(), broken=st.sampled_from(BROKEN), at=st.integers(0, 5))
def test_an_event_that_can_t_be_read_changes_nothing_for_the_others(case, broken, at):
    assert _given(case, broken, at) == _given(case) == _expected(case)


# ── The key cases in each timezone, whatever is made up above

def _utc(text: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(text + "+00:00")


def _starts(home: str, now: str, *lines: str) -> list[datetime.datetime]:
    return [e.start for e in _upcoming(_feed([["UID:1", *lines]]), _utc(now), home)]


@pytest.mark.parametrize("home, first, last", [
    ("Europe/Helsinki", "2026-10-23 21:00", "2026-10-25 22:00"),
    ("Europe/Amsterdam", "2026-10-23 22:00", "2026-10-25 23:00"),
    ("America/New_York", "2026-10-24 04:00", "2026-10-26 04:00"),
    ("Asia/Karachi", "2026-10-23 19:00", "2026-10-25 19:00"),
    ("UTC", "2026-10-24 00:00", "2026-10-26 00:00")])
def test_an_all_day_event_s_days_in_each_timezone(home, first, last):
    # October 24 to 26. The clocks in Finland and the Netherlands change on the 25th.
    text = _feed([["UID:1", "DTSTART;VALUE=DATE:20261024", "DTEND;VALUE=DATE:20261027"]])

    for now in ("2026-10-20 19:00", "2026-10-26 12:00"):
        [event] = _upcoming(text, _utc(now), home)
        assert (event.start, event.end, event.all_day) == (_utc(first), _utc(last), True)
    assert _upcoming(text, _utc("2026-10-27 12:00"), home) == []


@pytest.mark.parametrize("home, summer, winter", [
    ("Europe/Helsinki", "14:00", "15:00"), ("Europe/Amsterdam", "15:00", "16:00"),
    ("America/New_York", "21:00", "22:00"), ("Asia/Karachi", "12:00", "12:00"), ("UTC", "17:00", "17:00")])
def test_a_floating_time_and_a_weekly_event_over_a_change_in_each_timezone(home, summer, winter):
    # New York's summer time runs from March 8 to November 1, and Europe's from March 29 to October 25.
    between = summer if home == "America/New_York" else winter
    zoned = f"DTSTART;TZID={home}:20260102T170000" if home != "UTC" else "DTSTART:20260102T170000Z"

    assert _starts(home, "2026-10-21 19:00", "DTSTART:20261023T170000") == [_utc(f"2026-10-23 {summer}")]
    for start in ("DTSTART:20260102T170000", zoned):
        for now, *expected in [
                ("2026-03-04 19:00", f"2026-03-06 {winter}", f"2026-03-13 {between}"),
                ("2026-03-25 19:00", f"2026-03-27 {between}", f"2026-04-03 {summer}"),
                ("2026-10-21 19:00", f"2026-10-23 {summer}", f"2026-10-30 {between}"),
                ("2026-10-28 19:00", f"2026-10-30 {between}", f"2026-11-06 {winter}")]:
            assert _starts(home, now, start, "RRULE:FREQ=WEEKLY") == [_utc(t) for t in expected]


# ── Clock times that a change skips or repeats

# The zone, the day before the change, its own day, the clock time and the three days' starts in UTC.
SKIPPED = [
    pytest.param("Europe/Helsinki", "20260328", "20260329", "033000",
                 ["2026-03-28 01:30", "2026-03-29 01:30", "2026-03-30 00:30"], id="helsinki-skipped"),
    pytest.param("Europe/Amsterdam", "20260328", "20260329", "023000",
                 ["2026-03-28 01:30", "2026-03-29 01:30", "2026-03-30 00:30"], id="amsterdam-skipped"),
    pytest.param("America/New_York", "20260307", "20260308", "023000",
                 ["2026-03-07 07:30", "2026-03-08 07:30", "2026-03-09 06:30"], id="new-york-skipped")]
REPEATED = [
    pytest.param("Europe/Helsinki", "20261024", "20261025", "033000",
                 ["2026-10-24 00:30", "2026-10-25 00:30", "2026-10-26 01:30"], id="helsinki-repeated"),
    pytest.param("Europe/Amsterdam", "20261024", "20261025", "023000",
                 ["2026-10-24 00:30", "2026-10-25 00:30", "2026-10-26 01:30"], id="amsterdam-repeated"),
    pytest.param("America/New_York", "20261031", "20261101", "013000",
                 ["2026-10-31 05:30", "2026-11-01 05:30", "2026-11-02 06:30"], id="new-york-repeated")]


@pytest.mark.parametrize("zone, before, day, clock, expected", SKIPPED + REPEATED)
def test_a_time_a_change_skips_is_an_hour_later_and_one_it_repeats_is_the_first(zone, before, day, clock, expected):
    # As RFC 5545 (3.3.5) reads such a time: with the offset from before the change, so a skipped
    # 03:30 is 04:30.
    for home, start in ((zone, f"DTSTART:{before}T{clock}"),
                        *((home, f"DTSTART;TZID={zone}:{before}T{clock}") for home in HOMES)):
        assert _starts(home, expected[0], start, "RRULE:FREQ=DAILY;COUNT=3") == [_utc(t) for t in expected]


def _without_the_day_of_the_change(zone: str, before: str, clock: str, change: str, original: str,
                                   floating: bool = False) -> list[datetime.datetime]:
    """What is given of three days' events whose second is removed or cancelled, by the feed's
    `original` time of it. They are in `zone`, or `floating` and read there."""
    start = "DTSTART" if floating else f"DTSTART;TZID={zone}"
    whole = ["UID:1", f"{start}:{before}T{clock}", "RRULE:FREQ=DAILY;COUNT=3"]
    vevents = ([[*whole, f"EXDATE{original}"]] if change == "removed" else
               [whole, ["UID:1", f"RECURRENCE-ID{original}", f"DTSTART{original}", "STATUS:CANCELLED"]])
    now = datetime.datetime.strptime(before, "%Y%m%d").replace(tzinfo=datetime.timezone.utc)
    return [e.start for e in _upcoming(_feed(vevents), now, zone)]


@pytest.mark.parametrize("change", ["removed", "cancelled"])
@pytest.mark.parametrize("zone, before, day, clock, expected", SKIPPED + REPEATED)
def test_an_occurrence_a_change_skips_or_repeats_can_be_taken_away(zone, before, day, clock, expected, change):
    found = _without_the_day_of_the_change(zone, before, clock, change, f";TZID={zone}:{day}T{clock}")

    assert found == [_utc(expected[0]), _utc(expected[2])]


@pytest.mark.parametrize("change", ["removed", "cancelled"])
@pytest.mark.parametrize("zone, before, day, clock, expected", SKIPPED + REPEATED)
def test_an_occurrence_a_change_skips_or_repeats_can_be_taken_away_by_its_utc_time(
        zone, before, day, clock, expected, change):
    found = _without_the_day_of_the_change(zone, before, clock, change, f":{_utc(expected[1]):%Y%m%dT%H%M%SZ}")

    assert found == [_utc(expected[0]), _utc(expected[2])]


@pytest.mark.parametrize("change", ["removed", "cancelled"])
@pytest.mark.parametrize("floating", [True, False], ids=["floating-event", "zoned-event"])
@pytest.mark.parametrize("zone, before, day, clock, expected", SKIPPED + REPEATED)
def test_an_occurrence_a_change_skips_or_repeats_can_be_taken_away_by_a_floating_time(
        zone, before, day, clock, expected, floating, change):
    found = _without_the_day_of_the_change(zone, before, clock, change, f":{day}T{clock}", floating)

    assert found == [_utc(expected[0]), _utc(expected[2])]


# Helsinki's clock under a name only the feed itself explains.
OWN_ZONE = """BEGIN:VTIMEZONE
TZID:Our school
BEGIN:STANDARD
DTSTART:16010101T040000
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10
TZOFFSETFROM:+0300
TZOFFSETTO:+0200
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:16010101T030000
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3
TZOFFSETFROM:+0200
TZOFFSETTO:+0300
END:DAYLIGHT
END:VTIMEZONE
"""


@pytest.mark.parametrize("before, day, expected", [
    pytest.param(param.values[1], param.values[2], param.values[4], id=param.id)
    for param in (SKIPPED[0], REPEATED[0])])
def test_a_time_a_change_skips_or_repeats_in_a_timezone_the_feed_defines(before, day, expected):
    def starts(*lines: str) -> list[datetime.datetime]:
        text = _feed([["UID:1", f"DTSTART;TZID=Our school:{before}T033000", "RRULE:FREQ=DAILY;COUNT=3", *lines]])
        text = text.replace("VERSION:2.0\n", "VERSION:2.0\n" + OWN_ZONE)
        return [e.start for e in _upcoming(text, _utc(expected[0]), "Europe/Helsinki")]
    assert starts() == [_utc(t) for t in expected]
    for original in (f";TZID=Our school:{day}T033000", f":{_utc(expected[1]):%Y%m%dT%H%M%SZ}"):
        assert starts(f"EXDATE{original}") == [_utc(expected[0]), _utc(expected[2])]


# Every hour from 02:30 to 05:30 in Helsinki, and what is left, in UTC. On March 29 its 03:30 is the
# same moment as its 04:30. On October 25 its 03:30 is the first of the two that day (00:30 UTC), so
# 01:30 UTC is none of them.
@pytest.mark.parametrize("day, original, expected", [
    ("20260329", ";TZID=Europe/Helsinki:20260329T033000", ["00:30", "01:30", "02:30"]),
    ("20260329", ";TZID=Europe/Helsinki:20260329T043000", ["00:30", "01:30", "02:30"]),
    ("20260329", ":20260329T013000Z", ["00:30", "02:30"]),
    ("20260329", ":20260329T023000Z", ["00:30", "01:30", "01:30"]),
    ("20261025", ";TZID=Europe/Helsinki:20261025T033000", ["23:30", "02:30", "03:30"]),
    ("20261025", ":20261025T003000Z", ["23:30", "02:30", "03:30"]),
    ("20261025", ":20261025T013000Z", ["23:30", "00:30", "02:30", "03:30"]),
    ("20261025", ":20261025T023000Z", ["23:30", "00:30", "03:30"])])
def test_taking_away_an_occurrence_near_a_change_leaves_those_at_other_times(day, original, expected):
    found = _starts("Europe/Helsinki", f"{day[:4]}-{day[4:6]}-{day[6:]} 00:00",
                    f"DTSTART;TZID=Europe/Helsinki:{day}T023000", "RRULE:FREQ=HOURLY;COUNT=4", f"EXDATE{original}")

    assert [f"{start:%H:%M}" for start in found] == expected
