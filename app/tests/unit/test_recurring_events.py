"""The recurring events of an iCal feed, as `ical_feed.upcoming` gives them: each occurrence in the
window on its own, without the removed and cancelled ones and with the moved ones where they were
moved to, at the same local time over a daylight saving change. A rule that can't be read, or that
never ends, costs no other event, and the log never quotes the feed. All events are made up."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

import pytest
from icalendar import Calendar

from family_brief import ical_feed
from family_brief.actions.calendar import event_hash
from family_brief.collectors.base import CalendarEvent

NOW = datetime(2026, 12, 15, 19, 0, tzinfo=timezone.utc)  # a Tuesday, 21:00 in Helsinki
# Every Thursday since September, 17:00 to 18:30. In the window: December 17 and 24.
TRAINING = ("UID:training", "SUMMARY:Training", "DTSTART;TZID=Europe/Helsinki:20260903T170000",
            "DTEND;TZID=Europe/Helsinki:20260903T183000")
WEEKLY = (*TRAINING, "RRULE:FREQ=WEEKLY")
MATCH = ("UID:match", "SUMMARY:Match", "DTSTART:20261219T100000Z", "DTEND:20261219T110000Z")


def utc(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=timezone.utc)


def feed(*events: tuple[str, ...]) -> Calendar:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0"]
    for event in events:
        lines += ["BEGIN:VEVENT", *event, "END:VEVENT"]
    return Calendar.from_ical("\r\n".join([*lines, "END:VCALENDAR", ""]))


def upcoming(*events: tuple[str, ...], now: datetime = NOW) -> list[ical_feed.FeedEvent]:
    return list(ical_feed.upcoming(feed(*events), now, "Europe/Helsinki", "Calendar link Football"))


def starts(*events: tuple[str, ...], now: datetime = NOW) -> list[datetime]:
    return [e.start for e in upcoming(*events, now=now)]


def test_a_weekly_event_that_began_months_ago_gives_each_occurrence_in_the_window():
    found = upcoming(WEEKLY)

    assert [(e.start, e.end) for e in found] == [(utc(12, 17, 15), utc(12, 17, 16, 30)),
                                                 (utc(12, 24, 15), utc(12, 24, 16, 30))]
    assert {(e.uid, e.summary) for e in found} == {("training", "Training")}


def test_an_occurrence_s_end_comes_from_a_duration_too():
    event = (*TRAINING[:3], "DURATION:PT45M", "RRULE:FREQ=WEEKLY")

    assert [e.end for e in upcoming(event)] == [utc(12, 17, 15, 45), utc(12, 24, 15, 45)]


@pytest.mark.parametrize("exdate", ["EXDATE;TZID=Europe/Helsinki:20261217T170000",
                                    "EXDATE:20261210T150000Z,20261217T150000Z",
                                    "EXDATE;VALUE=DATE:20261217"], ids=["local", "utc", "date"])
def test_an_occurrence_removed_with_exdate_is_not_given(exdate):
    assert starts((*WEEKLY, exdate)) == [utc(12, 24, 15)]


@pytest.mark.parametrize("original", ["RECURRENCE-ID;TZID=Europe/Helsinki:20261217T170000",
                                      "RECURRENCE-ID:20261217T150000Z"], ids=["local", "utc"])
def test_a_moved_occurrence_is_given_once_at_its_new_time(original):
    moved = ("UID:training", "SUMMARY:Training, other hall", original,
             "DTSTART;TZID=Europe/Helsinki:20261218T180000", "DTEND;TZID=Europe/Helsinki:20261218T190000")

    for order in ((WEEKLY, moved), (moved, WEEKLY)):
        assert sorted((e.start, e.end, e.summary) for e in upcoming(*order)) == [
            (utc(12, 18, 16), utc(12, 18, 17), "Training, other hall"),
            (utc(12, 24, 15), utc(12, 24, 16, 30), "Training")]


def test_an_occurrence_moved_out_of_the_window_is_gone_and_one_moved_in_is_there():
    out = ("UID:training", "RECURRENCE-ID:20261217T150000Z", "DTSTART:20270115T150000Z")
    into = ("UID:training", "RECURRENCE-ID:20270121T150000Z", "DTSTART:20261220T150000Z")

    assert sorted(starts(WEEKLY, out, into)) == [utc(12, 20, 15), utc(12, 24, 15)]


def test_an_occurrence_moved_twice_is_given_at_the_newer_time():
    first, second = [("UID:training", "RECURRENCE-ID:20261217T150000Z", f"SEQUENCE:{n}",
                      f"DTSTART:202612{day}T150000Z") for n, day in ((1, 18), (2, 19))]

    for order in ((WEEKLY, first, second), (WEEKLY, second, first)):
        assert sorted(starts(*order)) == [utc(12, 19, 15), utc(12, 24, 15)]


def test_a_cancelled_event_is_not_given():
    assert starts((*WEEKLY, "STATUS:CANCELLED"), (*MATCH, "STATUS:cancelled")) == []
    assert starts((*WEEKLY, "STATUS:CONFIRMED")) == [utc(12, 17, 15), utc(12, 24, 15)]


def test_an_event_listed_again_as_cancelled_is_not_given():
    cancelled = (*WEEKLY, "SEQUENCE:1", "STATUS:CANCELLED")

    assert starts(WEEKLY, cancelled) == starts(cancelled, WEEKLY) == []
    assert starts(cancelled, (*WEEKLY, "SEQUENCE:2")) == [utc(12, 17, 15), utc(12, 24, 15)]  # on again


def test_a_cancelled_occurrence_is_not_given():
    cancelled = ("UID:training", "RECURRENCE-ID:20261217T150000Z", "DTSTART:20261217T150000Z",
                 "STATUS:CANCELLED")

    assert starts(WEEKLY, cancelled) == [utc(12, 24, 15)]


def test_an_event_keeps_its_local_time_over_a_daylight_saving_change():
    # Helsinki leaves summer time on October 25, 2026.
    assert starts(WEEKLY, now=utc(10, 20, 19)) == [utc(10, 22, 14), utc(10, 29, 15)]


def test_a_rule_s_end_and_count_are_kept():
    assert starts((*TRAINING, "RRULE:FREQ=WEEKLY;UNTIL=20261217T150000Z")) == [utc(12, 17, 15)]
    assert starts((*TRAINING, "RRULE:FREQ=WEEKLY;UNTIL=20261217")) == [utc(12, 17, 15)]
    assert starts((*TRAINING, "RRULE:FREQ=WEEKLY;UNTIL=20261216T220000Z")) == []
    assert starts((*TRAINING, "RRULE:FREQ=WEEKLY;COUNT=16")) == [utc(12, 17, 15)]  # the 16th Thursday


def test_a_rule_keeps_its_rhythm_from_the_first_date():
    # Every second week from September 3: December 10 and 24, not 17.
    assert starts((*TRAINING, "RRULE:FREQ=WEEKLY;INTERVAL=2")) == [utc(12, 24, 15)]
    assert starts((*TRAINING, "RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH")) == [
        utc(12, 22, 15), utc(12, 24, 15)]
    assert starts((*TRAINING, "RRULE:FREQ=MONTHLY;BYDAY=3TH")) == [utc(12, 17, 15)]


def test_dates_added_with_rdate_are_given():
    added = ("RDATE;TZID=Europe/Helsinki:20261218T170000", "RDATE;VALUE=PERIOD:20261219T080000Z/PT30M")

    assert [(e.start, e.end) for e in upcoming((*TRAINING, *added))] == [
        (utc(12, 18, 15), utc(12, 18, 16, 30)), (utc(12, 19, 8), utc(12, 19, 8, 30))]


def test_an_all_day_event_recurs_by_its_day():
    event = ("UID:pool", "DTSTART;VALUE=DATE:20260904", "DTEND;VALUE=DATE:20260905", "RRULE:FREQ=WEEKLY",
             "EXDATE;VALUE=DATE:20261225")

    # Midnight in Helsinki, as an all-day event that doesn't recur is given.
    assert [(e.start, e.end, e.all_day) for e in upcoming(event)] == [(utc(12, 17, 22), None, True)]


def test_events_without_a_uid_are_each_their_own():
    assert sorted(starts(WEEKLY[1:], MATCH[1:])) == [utc(12, 17, 15), utc(12, 19, 10), utc(12, 24, 15)]


# ── The calendar's identity of an event

def as_calendar_event(e: ical_feed.FeedEvent) -> CalendarEvent:
    return CalendarEvent("calendar_link", e.uid, e.summary, e.start, e.end, kid="Mia")


def test_an_event_that_does_not_recur_keeps_its_hash():
    [match] = upcoming(MATCH)

    # What 0.29.0 gave this event. Another one here would write it to a family's calendar again.
    assert event_hash(as_calendar_event(match)) == "5c49b5b5569fa3eaad13"
    assert match == ical_feed.FeedEvent("match", "Match", utc(12, 19, 10), utc(12, 19, 11), None, "")


def test_each_occurrence_has_a_hash_of_its_own():
    assert len({event_hash(as_calendar_event(e)) for e in upcoming(WEEKLY)}) == 2


# ── What can't be read, and rules that never end

@pytest.mark.parametrize("rule", [
    "RRULE:FREQ=SECRETLY", "RRULE:secret", "RRULE:FREQ=WEEKLY;UNTIL=secret", "RRULE:FREQ=WEEKLY;INTERVAL=0",
    "RRULE:FREQ=WEEKLY;BYDAY=XX", "RRULE:FREQ=WEEKLY;SECRET=1", "RRULE:FREQ=SECONDLY",
    "RRULE:FREQ=HOURLY;BYSETPOS=5", "RRULE:FREQ=MINUTELY;BYHOUR=17;BYMONTH=2;BYMONTHDAY=30",
"RRULE:FREQ=SECONDLY;COUNT=999999999", "RDATE:secret"])
def test_a_recurrence_that_can_t_be_read_is_logged_and_the_other_events_are_given(caplog, rule):
    began = time.monotonic()

    assert starts((*TRAINING, rule), MATCH) == [utc(12, 19, 10)]

    assert time.monotonic() - began < 10
    [record] = caplog.records
    assert record.levelno == logging.WARNING and "Calendar link Football" in record.getMessage()
    for quoted in ("secret", "SECRET", "raining", "20260903", rule.partition(":")[2]):
        assert quoted not in caplog.text


def test_an_event_whose_rule_can_t_be_read_still_has_its_first_date():
    event = ("UID:new", "DTSTART:20261217T150000Z", "RRULE:FREQ=SECRETLY")

    assert starts(event) == [utc(12, 17, 15)]


def test_one_exdate_that_can_t_be_read_leaves_the_others(caplog):
    assert starts((*WEEKLY, "EXDATE:secret", "EXDATE:20261217T150000Z")) == [utc(12, 24, 15)]
    assert "EXDATE couldn't be read" in caplog.text and "secret" not in caplog.text


@pytest.mark.parametrize("end", ["DTEND:secret", "DTEND:", "DURATION:secret", "DURATION:1H"])
def test_an_event_whose_end_can_t_be_read_is_given_without_one(caplog, end):
    single = ("UID:single", "DTSTART:20261216T150000Z", end)

    assert [(e.start, e.end) for e in upcoming(single, (*TRAINING[:3], end, "RRULE:FREQ=WEEKLY"))] == [
        (utc(12, 16, 15), None), (utc(12, 17, 15), None), (utc(12, 24, 15), None)]
    assert "couldn't be read" in caplog.text and "secret" not in caplog.text


@pytest.mark.parametrize("broken", [("UID:x", "DTSTART:secret"),
                                    ("UID:x", "RECURRENCE-ID:20261217T150000Z", "DTSTART:secret"),
                                    ("UID:x", "RECURRENCE-ID:secret", "DTSTART:20261217T150000Z")])
def test_an_event_with_a_broken_time_costs_no_other_event(caplog, broken):
    assert starts(broken, MATCH) == [utc(12, 19, 10)]
    assert "couldn't be read" in caplog.text and "secret" not in caplog.text


def test_an_old_and_frequent_rule_gives_only_the_window():
    began = time.monotonic()
    event = ("UID:hourly", "DTSTART:19700101T003000Z", "RRULE:FREQ=HOURLY")

    found = starts(event)

    assert found[0] == utc(12, 15, 13, 30) and found[-1] == utc(12, 29, 18, 30)
    assert len(found) == 14 * 24 + 6
    assert time.monotonic() - began < 5


def test_a_rule_that_never_has_a_date_ends():
    event = ("UID:never", "DTSTART:20260101T100000Z", "RRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30")

    assert starts(event, MATCH) == [utc(12, 19, 10)]
