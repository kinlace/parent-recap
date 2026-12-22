"""Days and times with no zone through the two Sources that read iCal feeds, the calendar links and
MyClub: a date is an all-day event on that day in the Household's timezone, to its last day, and a
time with no zone is one there. Neither is written again when 0.30.0, which read both as UTC, has
written it."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
import requests
import time_machine
from icalendar import Calendar

from family_brief import ical_feed
from family_brief.actions import calendar as calendar_action
from family_brief.actions import ics
from family_brief.collectors.base import CalendarEvent
from family_brief.config import Config
from family_brief.sources.fi.myclub import collector as myclub
from family_brief.sources.shared.calendar_link import collector as calendar_link
from family_brief.state import State

NOW = datetime(2026, 12, 15, 19, 0, tzinfo=timezone.utc)  # a Tuesday, 21:00 in Helsinki
LINK = "https://one.example.fi/ical/t0k3n"
HELSINKI, NEW_YORK = "Europe/Helsinki", "America/New_York"
FRIDAY = date(2026, 12, 18)


@pytest.fixture(autouse=True)
def at_now():
    with time_machine.travel(NOW, tick=False):
        yield


@pytest.fixture(params=[calendar_link, myclub], ids=["calendar_link", "myclub"])
def collect(request, tmp_path, monkeypatch):
    """Reads a feed of `vevents`, each the lines of one, with the Source's collector, for a
    Household in `tz`. The events are as the evening run has them."""
    def events(*vevents: tuple[str, ...], tz: str = HELSINKI) -> list[CalendarEvent]:
        lines = [line for event in vevents for line in ("BEGIN:VEVENT", *event, "END:VEVENT")]

        def get(url, **_k):
            answer = requests.Response()
            answer.status_code, answer.encoding = 200, "utf-8"
            answer._content = "\r\n".join(["BEGIN:VCALENDAR", *lines, "END:VCALENDAR", ""]).encode()
            return answer
        monkeypatch.setattr(ical_feed.requests, "get", get)
        links = ({"kids": [{"name": "Mia"}], "calendar_links": {"links": [{"name": "One", "url": LINK}]}}
                 if request.param is calendar_link else
                 {"kids": [{"name": "Mia", "myclub_ical_url": LINK}]})
        cfg = Config.model_validate({**links, "timezone": tz})
        found = request.param.collect(cfg, State(tmp_path / "state.json"), []).events
        return [e.in_zone(tz) for e in found]
    return events


def days(event: CalendarEvent) -> tuple[date, date]:
    """An all-day event's first and last day, which must begin at local midnights."""
    assert event.all_day
    assert all((t.hour, t.minute) == (0, 0) for t in (event.start, event.end) if t)
    return event.start.date(), event.day_after_last() - timedelta(days=1)


@pytest.mark.parametrize("tz", [HELSINKI, NEW_YORK])
def test_a_date_is_an_all_day_event_on_that_day_in_the_household_s_timezone(collect, tz):
    [event] = collect(("UID:t", "DTSTART;VALUE=DATE:20261218", "DTEND;VALUE=DATE:20261219"), tz=tz)

    assert days(event) == (FRIDAY, FRIDAY)
    assert event.start == datetime(2026, 12, 18, tzinfo=ZoneInfo(tz))
    assert event.end is None


def test_an_all_day_event_has_the_feed_s_dates_in_the_ics(collect):
    events = collect(("UID:t", "DTSTART;VALUE=DATE:20261218", "DTEND;VALUE=DATE:20261221"))

    [vevent] = Calendar.from_ical(ics.build(events, HELSINKI, NOW)).walk("VEVENT")
    assert (vevent["DTSTART"].dt, vevent["DTEND"].dt) == (FRIDAY, date(2026, 12, 21))


@pytest.mark.parametrize("first, after, given", [
    (18, 21, True), (10, 20, True),
    (14, 16, True),    # its last day is today, still running at 21:00
    (14, 15, False)])  # it ended yesterday
def test_an_event_of_several_days_ends_on_its_last_and_is_given_until_then(collect, first, after, given):
    events = collect(("UID:t", f"DTSTART;VALUE=DATE:202612{first}", f"DTEND;VALUE=DATE:202612{after}"))

    expected = [(date(2026, 12, first), date(2026, 12, after - 1))] if given else []
    assert [days(e) for e in events] == expected


@pytest.mark.parametrize("end, last", [
    ((), 18), (("DURATION:P1D",), 18), (("DURATION:P3D",), 20), (("DURATION:P1W",), 24),
    (("DTEND;VALUE=DATE:20261218",), 18),  # as some feeds write one day
    (("DTEND:20261219T220000Z",), 19), (("DTEND;TZID=Europe/Helsinki:20261219T235959",), 19)])
def test_an_all_day_event_s_last_day_comes_from_whatever_end_it_has(collect, end, last):
    [event] = collect(("UID:t", "DTSTART;VALUE=DATE:20261218", *end))

    assert days(event) == (FRIDAY, date(2026, 12, last))

    [occurrence] = collect(("UID:t", "DTSTART;VALUE=DATE:20261218", *end, "RRULE:FREQ=MONTHLY"))

    assert days(occurrence) == days(event)


@pytest.mark.parametrize("tz", [HELSINKI, NEW_YORK])
def test_a_time_with_no_zone_is_one_in_the_household_s_timezone(collect, tz):
    [event] = collect(("UID:t", "DTSTART:20261218T170000", "DTEND:20261218T183000"), tz=tz)

    assert not event.all_day
    assert (event.start, event.end) == (datetime(2026, 12, 18, 17, 0, tzinfo=ZoneInfo(tz)),
                                        datetime(2026, 12, 18, 18, 30, tzinfo=ZoneInfo(tz)))


@pytest.mark.parametrize("start, end", [
    ("DTSTART:20261218T150000Z", "DTEND:20261218T163000Z"),
    ("DTSTART;TZID=Europe/Stockholm:20261218T160000", "DTEND;TZID=Europe/Stockholm:20261218T173000")])
def test_a_time_in_utc_or_in_a_zone_is_that_time(collect, start, end):
    [event] = collect(("UID:t", start, end))

    assert not event.all_day and event.known_start is None
    assert (event.start, event.end) == (datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc),
                                        datetime(2026, 12, 18, 16, 30, tzinfo=timezone.utc))


def test_the_occurrences_of_an_all_day_event_are_all_day(collect):
    weekly = ("UID:t", "DTSTART;VALUE=DATE:20260904", "DTEND;VALUE=DATE:20260906", "RRULE:FREQ=WEEKLY")
    moved = ("UID:t", "RECURRENCE-ID;VALUE=DATE:20261225", "DTSTART;VALUE=DATE:20261227")

    assert sorted(map(days, collect(weekly, moved))) == [
        (FRIDAY, date(2026, 12, 19)), (date(2026, 12, 27), date(2026, 12, 27))]


def test_a_running_occurrence_of_a_long_all_day_event_is_given(collect):
    events = collect(("UID:t", "DTSTART;VALUE=DATE:20261010", "DTEND;VALUE=DATE:20261020",
                      "RRULE:FREQ=MONTHLY"))

    assert [days(e) for e in events] == [(date(2026, 12, 10), date(2026, 12, 19))]


def test_a_recurring_time_with_no_zone_keeps_its_time_over_a_daylight_saving_change(collect):
    events = collect(("UID:t", "DTSTART:20260903T170000", "RRULE:FREQ=WEEKLY", "EXDATE:20261224T170000"))

    assert [e.start for e in events] == [datetime(2026, 12, 17, 17, 0, tzinfo=ZoneInfo(HELSINKI))]


# ── What 0.30.0 has written

@pytest.mark.parametrize("tz", [HELSINKI, NEW_YORK])
@pytest.mark.parametrize("uid", [("UID:t",), ()], ids=["uid", "no uid"])
@pytest.mark.parametrize("start, old", [
    ("DTSTART;VALUE=DATE:20261218", "DTSTART:20261218T000000Z"),
    ("DTSTART:20261218T170000", "DTSTART:20261218T170000Z")], ids=["all day", "no zone"])
def test_an_event_written_at_its_old_utc_start_is_not_written_again(collect, tmp_path, start, old, uid, tz):
    # 0.30.0 read `start` as `old`, and what makes an event at `old` the same one hasn't changed.
    [was] = collect((*uid, "SUMMARY:Match", old), tz=tz)
    assert was.known_start is None
    state = State(tmp_path / "written.json")
    state.mark_event_created(calendar_action.event_hash(was), "g-1")

    [event] = collect((*uid, "SUMMARY:Match", start), tz=tz)

    assert event.start != was.start
    assert calendar_action.already_created(state, event)
    # Google Calendar is asked for this too, and an .ics has it as its UID.
    assert calendar_action.calendar_uid(event) == calendar_action.calendar_uid(was)
