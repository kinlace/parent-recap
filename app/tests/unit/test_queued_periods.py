"""The Sources' events as the model reads them in `already_queued_for_calendar`: a run of Eepos's
all-day events with the same title on consecutive days is one period (#1287), and no other Source's (#1318)."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from conftest import eepos_entry
from family_brief.collectors.base import CalendarEvent
from family_brief.sources.fi.eepos import collector as eepos
from family_brief.summarize import periods

BREAK = [date(2026, 12, 23) + timedelta(days=n) for n in range(15)]  # 23.12.–6.1.


def evening(today: date) -> list[dict]:
    """What an evening queues of a music school's Christmas break, which Eepos gives one all-day
    entry a day, and of a lesson, as the model reads it."""
    last = today + timedelta(days=eepos.LOOKAHEAD_DAYS)
    entries = [eepos_entry("Joululoma", d.isoformat(), "00:00:00", "23:59:59", kind="vacation")
               for d in BREAK if today <= d <= last]
    entries.append(eepos_entry("Piano", (today + timedelta(days=1)).isoformat()))
    got = eepos.events(entries, "emo", {}, "Europe/Helsinki", last=last)
    return periods([e.in_zone("Europe/Helsinki").to_dict() for e in got])


def test_a_break_synced_a_day_each_evening_is_one_period_whose_end_may_go_on():
    evenings = [evening(date(2026, 12, d)) for d in (14, 15, 16)]

    for today, queued in zip((14, 15, 16), evenings):
        [holiday] = [e for e in queued if e["title"] == "Joululoma"]
        assert holiday["start"] == "2026-12-23"
        assert holiday["end"] == (date(2026, 12, today) + timedelta(days=14)).isoformat()
        assert holiday["may_continue_after_end"] is True
    # The id stays, so a notice about the break cites the same event each evening.
    assert len({e["external_id"] for q in evenings for e in q if e["title"] == "Joululoma"}) == 1


def test_a_break_whose_last_day_is_read_has_its_end():
    [holiday] = [e for e in evening(date(2026, 12, 24)) if e["title"] == "Joululoma"]

    assert (holiday["start"], holiday["end"]) == ("2026-12-24", "2027-01-06")
    assert "may_continue_after_end" not in holiday


def day(title: str, on: str, **kw) -> dict:
    """An all-day event on `on` as the model reads it, of Eepos unless `source` says otherwise."""
    return CalendarEvent(source=kw.pop("source", "eepos"), external_id=f"{title}{on}", title=title,
                         start=datetime.fromisoformat(on), all_day=True, **kw).to_dict()


def test_only_consecutive_all_day_events_alike_in_all_but_their_day_are_one():
    queued = [day("Loma", "2026-12-23"), day("Loma", "2026-12-25"), day("Loma", "2026-12-24", kid="Mia"),
              day("Kevätkonsertti", "2026-12-24")]

    assert periods(queued) == queued


def test_a_period_keeps_the_place_of_its_first_day_among_the_others():
    first, other, second = day("Loma", "2026-12-23"), day("Konsertti", "2026-12-20"), day("Loma", "2026-12-24")

    assert periods([first, other, second]) == [{**first, "end": "2026-12-24"}, other]


def test_timed_events_are_never_merged():
    lesson = {"source": "eepos", "external_id": "a", "title": "Piano", "start": "2026-12-23T15:15:00+02:00",
              "end": None, "location": None, "description": "", "kid": None}
    again = {**lesson, "external_id": "b", "start": "2026-12-24T15:15:00+02:00"}

    assert periods([lesson, again]) == [lesson, again]


def test_an_all_day_event_whose_end_has_a_time_is_left_as_it_is():
    odd = {**day("Loma", "2026-12-23"), "end": "2026-12-24T00:00:00+02:00"}

    assert periods([odd, day("Loma", "2026-12-24")]) == [odd, day("Loma", "2026-12-24")]


def test_all_day_events_of_another_source_are_never_merged():
    first = day("Matematiikan koe", "2026-12-15", source="wilma")
    second = day("Matematiikan koe", "2026-12-16", source="wilma")

    assert periods([first, second]) == [first, second]
