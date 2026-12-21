"""A recurring event through the two Sources that read iCal feeds, the calendar links and MyClub:
each occurrence becomes a calendar event, and the same occurrence in two links or feeds is one,
also when only one of them has moved it."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
import requests
import time_machine

from family_brief import ical_feed
from family_brief.config import Config
from family_brief.sources.fi.myclub import collector as myclub
from family_brief.sources.shared.calendar_link import collector as calendar_link
from family_brief.state import State

NOW = datetime(2026, 12, 15, 19, 0, tzinfo=timezone.utc)
ONE, TWO = "https://one.example.fi/ical/t0k3n", "https://two.example.fi/ical/t0k3n"
WEEKLY = ("UID:training", "SUMMARY:Training", "DTSTART;TZID=Europe/Helsinki:20260903T170000",
          "DTEND;TZID=Europe/Helsinki:20260903T183000", "RRULE:FREQ=WEEKLY")
MOVED = ("UID:training", "SUMMARY:Training", "RECURRENCE-ID;TZID=Europe/Helsinki:20261217T170000",
         "DTSTART;TZID=Europe/Helsinki:20261218T170000", "DTEND;TZID=Europe/Helsinki:20261218T183000")
BROKEN = ("UID:broken", "SUMMARY:Broken", "DTSTART:20260903T150000Z", "RRULE:FREQ=SECRETLY")
DECEMBER_17, DECEMBER_18, DECEMBER_24 = (datetime(2026, 12, day, 15, 0, tzinfo=timezone.utc)
                                         for day in (17, 18, 24))


@pytest.fixture(autouse=True)
def at_now():
    with time_machine.travel(NOW, tick=False):
        yield


@pytest.fixture
def feeds(monkeypatch) -> dict[str, tuple]:
    """The VEVENTs at each link."""
    given: dict[str, tuple] = {}

    def get(url, **_k):
        answer = requests.Response()
        answer.status_code, answer.encoding = 200, "utf-8"
        lines = [line for event in given[url] for line in ("BEGIN:VEVENT", *event, "END:VEVENT")]
        answer._content = "\r\n".join(["BEGIN:VCALENDAR", *lines, "END:VCALENDAR", ""]).encode()
        return answer
    monkeypatch.setattr(ical_feed.requests, "get", get)
    return given


@pytest.fixture(params=[calendar_link, myclub], ids=["calendar_link", "myclub"])
def collect(request, tmp_path):
    """Reads the links ONE and TWO with the Source's collector."""
    config = ({"kids": [{"name": "Mia"}],
               "calendar_links": {"links": [{"name": "One", "url": ONE}, {"name": "Two", "url": TWO}]}}
              if request.param is calendar_link else
              {"kids": [{"name": "Mia", "myclub_ical_url": [ONE, TWO]}]})
    cfg = Config.model_validate(config)
    return lambda: request.param.collect(cfg, State(tmp_path / "state.json"), []).events


def test_each_occurrence_comes_once_though_two_feeds_have_it(feeds, collect):
    feeds.update({ONE: (WEEKLY,), TWO: (WEEKLY,)})

    events = collect()

    assert [e.start for e in events] == [DECEMBER_17, DECEMBER_24]
    assert {e.external_id for e in events} == {"training"}


@pytest.mark.parametrize("moved_in, expected", [(ONE, [DECEMBER_18, DECEMBER_24]),
                                                (TWO, [DECEMBER_17, DECEMBER_24])])
def test_an_occurrence_only_one_feed_has_moved_is_given_as_the_first_feed_has_it(
        feeds, collect, moved_in, expected):
    feeds.update({ONE: (WEEKLY,), TWO: (WEEKLY,), moved_in: (WEEKLY, MOVED)})

    assert sorted(e.start for e in collect()) == expected


def test_a_rule_that_can_t_be_read_is_logged_under_its_feed_and_the_rest_is_given(
        feeds, collect, caplog):
    feeds.update({ONE: (), TWO: (BROKEN, WEEKLY)})

    assert [e.start for e in collect()] == [DECEMBER_17, DECEMBER_24]

    assert "Calendar link Two: " in caplog.text or "MyClub for Mia (link 2): " in caplog.text
    assert "RRULE couldn't be read" in caplog.text
    assert "SECRETLY" not in caplog.text and "t0k3n" not in caplog.text
