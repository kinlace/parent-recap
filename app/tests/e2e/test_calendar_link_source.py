"""The calendar links Source in the evening run and in `doctor`: any iCal or webcal link a family
saved, read each night against the fake feeds (fake_sources.py), so the real collector runs.
Assertions are on what leaves the system: the events queued for the calendar, the .ics, the
coverage line, the log and what doctor prints. A link carries a personal token, so none of them
may ever show a link or its query."""
from __future__ import annotations

import json
import logging
from datetime import timedelta

import pytest
import requests

from conftest import NOW, SAYS_SOMETHING, calendar_link_event, msg

TOKEN = "t0k3n-s3cr3t"
# A Nimenhuuto-style link: the personal part is in bracketed query keys.
FOOTBALL = ("webcal://team.example.nimenhuuto.com/calendar/ical"
            f"?auth[user_id]=77&auth[ver]=2&auth[signature]={TOKEN}")
CHOIR = f"https://choir.example.fi/ical/{TOKEN}.ics"


def at(days: float = 0, hours: float = 0) -> str:
    return (NOW + timedelta(days=days, hours=hours)).isoformat()


def event(ext_id: str, title: str, *, days: float = 2, kid: str | None = None):
    return calendar_link_event(ext_id, title, at(days), at(days, 1.5), kid)


@pytest.fixture(autouse=True)
def a_night_with_something_new(harness):
    """So a night sends its Brief, which the coverage line is read from."""
    harness.model_reply = SAYS_SOMETHING
    harness.sources["gmail"] = [msg("gmail", "9001", "2026-09-27T18:00:00+03:00", "Piano moves",
                                    sender="anna.piano@kilo.example.fi", subject="Piano")]


def save(harness, *links: tuple[str, str, str | None], ics: bool = True) -> None:
    """The links in the config, each (name, address, Kid), and their events in the .ics."""
    harness.config["calendar_links"] = {"links": [
        {"name": name, "url": url, **({"kid": kid} if kid else {})} for name, url, kid in links]}
    harness.config["google_calendar"] = {"mode": "ics", "ics_include_calendar_links": ics}


def queued(harness) -> list[tuple[str, str | None]]:
    """The events queued for the calendar, with their Kid as the model sees them: Mia is Kid A."""
    return sorted((e["title"], e["kid"]) for e in harness.model_payload()["already_queued_for_calendar"])


def feed(harness):
    return harness.source_fakes["calendar_link"]


def test_a_feed_s_events_within_the_window_become_the_kid_s_calendar_events(harness):
    harness.config["summary_language"] = "en"
    save(harness, ("Football", FOOTBALL, "Mia"))
    harness.sources["calendar_link"] = [
        event("nh-1", "Practice"),
        event("nh-2", "Match", days=13),
        event("nh-3", "Just started", days=-3 / 24),   # three hours ago: still shown
        event("nh-4", "Long over", days=-8 / 24),      # started eight hours ago
        event("nh-5", "Next month", days=20),          # past the 14 days
    ]

    assert harness.run() == 0

    assert queued(harness) == [("📅 Just started", "Kid A"), ("📅 Match", "Kid A"),
                               ("📅 Practice", "Kid A")]
    [email] = harness.sent
    ics = email.calendar().decode()
    assert "Practice" in ics and "Match" in ics and "Long over" not in ics and "Next month" not in ics
    assert "Ice hall" in ics
    coverage = json.loads((harness.archive_dir / "2026-09-27.raw.json").read_text(encoding="utf-8"))["summary"]["_coverage"]
    assert coverage["calendar_link"] == {"count": 3, "error": None}
    assert "Calendar links 3 events" in email.text


def test_a_link_with_no_kid_gives_events_with_no_kid(harness):
    save(harness, ("Parents' board", CHOIR, None))
    harness.sources["calendar_link"] = [event("pb-1", "Autumn meeting")]

    assert harness.run() == 0

    assert queued(harness) == [("📅 Autumn meeting", None)]


def test_a_link_for_a_kid_who_is_not_in_the_config_gives_events_with_no_kid(harness, caplog):
    save(harness, ("Football", FOOTBALL, "Nobody"))
    harness.sources["calendar_link"] = [event("nh-1", "Practice")]

    assert harness.run() == 0

    assert queued(harness) == [("📅 Practice", None)]
    assert "Calendar link Football is for a Kid that isn't in the config" in caplog.text


def test_the_events_stay_out_of_the_ics_unless_asked(harness):
    save(harness, ("Football", FOOTBALL, "Mia"), ics=False)
    harness.sources["calendar_link"] = [event("nh-1", "Practice")]

    assert harness.run() == 0

    [email] = harness.sent
    assert email.calendar() is None or b"Practice" not in email.calendar()


def test_a_blocklisted_title_is_dropped_whatever_its_case(harness):
    save(harness, ("Football", FOOTBALL, "Mia"))
    harness.config["calendar_links"]["blocklist"] = ["sponsor"]
    harness.sources["calendar_link"] = [event("nh-1", "Practice"), event("nh-2", "SPONSOR evening")]

    assert harness.run() == 0

    assert queued(harness) == [("📅 Practice", "Kid A")]


def test_an_event_with_the_same_uid_in_two_links_is_one_event(harness):
    save(harness, ("Football", FOOTBALL, "Mia"), ("Choir", CHOIR, "Leo"))
    harness.sources["calendar_link"] = [event("shared-1", "Joint evening"), event("nh-1", "Practice"),
                                        event("ch-1", "Rehearsal")]
    feed(harness).feeds = {FOOTBALL: ["shared-1", "nh-1"], CHOIR: ["shared-1", "ch-1"]}

    assert harness.run() == 0

    assert len(feed(harness).gets) == 2
    # The first link's Kid has it, as the first link read gave it.
    assert queued(harness) == [("📅 Joint evening", "Kid A"), ("📅 Practice", "Kid A"),
                               ("📅 Rehearsal", "Kid B")]


def test_the_link_is_requested_exactly_as_it_was_saved_bracketed_query_and_all(harness):
    save(harness, ("Football", FOOTBALL, "Mia"))
    harness.sources["calendar_link"] = [event("nh-1", "Practice")]

    assert harness.run() == 0

    assert feed(harness).gets == [FOOTBALL.replace("webcal://", "https://")]


@pytest.mark.parametrize("failure", [404, requests.ConnectionError(
    f"HTTPSConnectionPool(host='team.example.nimenhuuto.com', port=443): Max retries exceeded with "
    f"url: /calendar/ical?auth[user_id]=77&auth[signature]={TOKEN} (Caused by NewConnectionError('x'))")],
    ids=["404", "refused"])
def test_one_broken_link_leaves_the_other_s_events_and_never_shows_a_link(harness, caplog, failure):
    save(harness, ("Football", FOOTBALL, "Mia"), ("Choir", CHOIR, "Leo"))
    harness.sources["calendar_link"] = [event("ch-1", "Rehearsal")]
    feed(harness).feeds = {FOOTBALL: [], CHOIR: ["ch-1"]}
    feed(harness).failures = [failure]  # the first link, read first
    caplog.set_level(logging.INFO)

    assert harness.run() == 0

    assert queued(harness) == [("📅 Rehearsal", "Kid B")]
    assert "Calendar link Football fetch failed: team.example.nimenhuuto.com" in caplog.text
    archived = (harness.archive_dir / "2026-09-27.raw.json").read_text(encoding="utf-8")
    error = json.loads(archived)["summary"]["_coverage"]["calendar_link"]["error"]
    assert "Football" in error and "team.example.nimenhuuto.com" in error
    for text in (archived, caplog.text, harness.sent[0].text):
        assert TOKEN not in text and "auth[" not in text and "/ical/" not in text


def test_a_feed_timing_out_once_is_fetched_again(harness):
    save(harness, ("Football", FOOTBALL, "Mia"))
    harness.sources["calendar_link"] = [event("nh-1", "Practice")]
    feed(harness).failures = [requests.ConnectTimeout("connect timed out")]

    assert harness.run() == 0

    assert len(feed(harness).gets) == 2
    assert queued(harness) == [("📅 Practice", "Kid A")]


# ── doctor

def doctor_lines(harness, capsys) -> list[str]:
    harness.config["wilma"]["enabled"] = False
    harness.config["whatsapp"]["enabled"] = False
    harness.set_up_sources()
    harness.cli("doctor", "--skip-llm")
    return [line for line in capsys.readouterr().out.splitlines() if "Calendar link" in line]


def test_doctor_counts_each_link_s_events(harness, capsys):
    save(harness, ("Football", FOOTBALL, "Mia"), ("Choir", CHOIR, None))
    harness.sources["calendar_link"] = [event("nh-1", "Practice"), event("nh-2", "Match")]

    football, choir = doctor_lines(harness, capsys)

    assert "OK" in football or "✅" in football
    assert "Calendar link (Football)" in football and "2 events" in football
    assert "Calendar link (Choir)" in choir and "2 events" in choir


def test_doctor_warns_of_a_link_that_opens_to_an_empty_calendar(harness, capsys):
    save(harness, ("Football", FOOTBALL, "Mia"))
    harness.sources["calendar_link"] = []

    [line] = doctor_lines(harness, capsys)

    assert "Calendar link (Football)" in line and "calendar is empty" in line
    assert "wrong or expired" in line and "setup calendar-link --name Football" in line
    assert "2 events" not in line and TOKEN not in line and "auth[" not in line


def test_doctor_warns_of_a_link_whose_kid_is_not_in_the_config(harness, capsys):
    save(harness, ("Football", FOOTBALL, "Nobody"))
    harness.sources["calendar_link"] = [event("nh-1", "Practice")]

    [line] = doctor_lines(harness, capsys)

    assert "Calendar link (Football)" in line and "isn't one of the Kids" in line


@pytest.mark.parametrize("failure", [404, requests.ConnectionError(f"refused: /ical?auth[x]={TOKEN}")],
                         ids=["404", "refused"])
def test_doctor_names_a_failing_link_by_its_name_and_never_shows_the_link(harness, capsys, failure):
    save(harness, ("Football", FOOTBALL, "Mia"))
    feed(harness).failures = [failure, failure]

    [line] = doctor_lines(harness, capsys)

    assert "Calendar link (Football)" in line
    assert "team.example.nimenhuuto.com" in line
    assert "parent-recap setup calendar-link --name Football" in line
    assert "--remove Football" in line
    assert TOKEN not in line and "auth[" not in line
    if failure == 404:
        assert "404" in line


def test_doctor_says_nothing_of_the_source_without_links(harness, capsys):
    assert doctor_lines(harness, capsys) == []


# ── uninstall

def test_uninstall_says_the_links_stay_valid_in_the_team_apps_only_when_there_are_some(harness):
    from family_brief import sources
    from family_brief.config import Config

    assert sources.CALENDAR_LINK.notes(Config.model_validate(harness.config)) == []
    save(harness, ("Football", FOOTBALL, "Mia"))

    [note] = sources.CALENDAR_LINK.notes(Config.model_validate(harness.config))

    assert "personal token" in note and TOKEN not in note
    assert sources.CALENDAR_LINK.account is False  # not an account of the family's


# ── a config that doesn't validate never quotes a link

def bad_sections() -> dict:
    def link(name: str, url: str) -> dict:
        return {"name": name, "url": url}
    return {
        "not-a-web-address": {"links": [link("Football", f"http://x.example/c?auth[signature]={TOKEN}")]},
        "eleven": {"links": [link(f"Team {i}", f"https://t{i}.example/c?auth[signature]={TOKEN}")
                             for i in range(11)]},
        "same-name": {"links": [link("Football", f"https://a.example/c?auth[signature]={TOKEN}"),
                                link("football", f"https://b.example/c?auth[signature]={TOKEN}")]},
    }


@pytest.mark.parametrize("section", list(bad_sections()))
def test_a_calendar_links_section_that_does_not_validate_never_quotes_a_link(harness, capsys, section):
    from family_brief.config import Config
    harness.config["calendar_links"] = bad_sections()[section]

    with pytest.raises(ValueError) as error:
        Config.model_validate(harness.config)

    assert TOKEN not in str(error.value) and "auth[" not in str(error.value)
    harness.cli("doctor", "--skip-llm")
    out = capsys.readouterr()
    assert "couldn't read" in out.out
    assert TOKEN not in out.out + out.err and "auth[" not in out.out + out.err
