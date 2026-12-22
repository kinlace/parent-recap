"""The iCal download MyClub and the calendar links share, and how the calendar links are written to
the config: a link goes to `requests` as it was saved, its brackets included, an error names only
the host and the HTTP status, and the config keeps every other line and comment and stays
owner-only."""
from __future__ import annotations

import stat
import sys
from urllib.parse import unquote
from datetime import datetime, timedelta, timezone

import pytest
import requests
import yaml
from icalendar import Calendar

from family_brief import ical_feed
from family_brief.sources.shared.calendar_link import collector
from family_brief.sources.shared.calendar_link.config import MAX_LINKS, CalendarLinksConfig

NIMENHUUTO = ("https://team.example.nimenhuuto.com/calendar/ical"
              "?auth[user_id]=77&auth[ver]=2&auth[signature]=s3cr3t")


class Answer:
    status_code, text = 200, "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"


def test_requests_keeps_a_bracketed_query_s_keys_and_values():
    # It writes each bracket as %5B or %5D, which a server decodes to the same key.
    prepared = requests.Request("GET", NIMENHUUTO).prepare()

    assert unquote(prepared.url) == NIMENHUUTO


def test_download_gives_requests_the_link_unchanged_and_a_webcal_link_over_https(monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(ical_feed.requests, "get", lambda url, **_k: asked.append(url) or Answer())

    ical_feed.download(NIMENHUUTO)
    ical_feed.download(NIMENHUUTO.replace("https://", "webcal://"))

    assert asked == [NIMENHUUTO, NIMENHUUTO]


@pytest.mark.parametrize("failure", [requests.ConnectionError(f"refused: {NIMENHUUTO}"), 404])
def test_a_failed_download_names_the_host_and_the_status_only(monkeypatch, failure):
    def get(url, **_k):
        if isinstance(failure, Exception):
            raise failure
        answer = Answer()
        answer.status_code = failure
        return answer
    monkeypatch.setattr(ical_feed.requests, "get", get)

    with pytest.raises(ical_feed.FetchError) as error:
        ical_feed.download(NIMENHUUTO, "calendar link Football")

    assert "team.example.nimenhuuto.com" in str(error.value)
    assert "s3cr3t" not in str(error.value) and "auth" not in str(error.value)
    if isinstance(failure, Exception):  # the exception that quotes the link isn't chained
        assert error.value.__cause__ is None and error.value.__suppress_context__


def test_the_events_that_start_from_six_hours_ago_to_fourteen_days_ahead_are_upcoming():
    now = datetime(2026, 9, 27, 21, 0, tzinfo=timezone.utc)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0"]
    for uid, start in [("a", now - timedelta(hours=7)), ("b", now - timedelta(hours=5)),
                       ("c", now + timedelta(days=14)), ("d", now + timedelta(days=15))]:
        lines += ["BEGIN:VEVENT", f"UID:{uid}", "SUMMARY: Practice ", f"DTSTART:{start:%Y%m%dT%H%M%SZ}",
                  "END:VEVENT"]
    lines += ["BEGIN:VEVENT", "UID:no-start", "END:VEVENT", "END:VCALENDAR", ""]

    found = list(ical_feed.upcoming(Calendar.from_ical("\r\n".join(lines)), now, "Europe/Helsinki"))

    assert [e.uid for e in found] == ["b", "c"]
    assert found[0].summary == "Practice" and found[0].end is None and found[0].location is None


# ── The calendar links in the config

def links(*names: str) -> list[dict[str, str]]:
    return [{"name": n, "url": f"https://{n.lower()}.example.fi/ical/{n}"} for n in names]


def test_links_are_written_into_a_config_that_keeps_its_comments_and_is_owner_only(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("# The family\nkids:\n  - name: Mia  # the eldest\ntimezone: Europe/Helsinki\n", encoding="utf-8")
    config.chmod(0o644)

    collector.save_links(config, links("Football"))

    text = config.read_text(encoding="utf-8")
    assert text.startswith("# The family\nkids:\n  - name: Mia  # the eldest\ntimezone: Europe/Helsinki\n")
    assert yaml.safe_load(text)["calendar_links"] == {"links": links("Football")}
    if sys.platform != "win32":  # Windows has no owner-only mode
        assert stat.S_IMODE(config.stat().st_mode) == 0o600


def test_links_replace_the_section_in_place_and_keep_its_blocklist_and_what_follows(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("kids: []\ncalendar_links:\n  links:\n    - name: Old\n      url: https://old.example.fi/x\n"
                      "  blocklist: [sponsor]\n\n# Mail next\ngmail:\n  username: a@example.com\n", encoding="utf-8")

    collector.save_links(config, links("Football", "Choir"))

    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    assert data["calendar_links"] == {"links": links("Football", "Choir"), "blocklist": ["sponsor"]}
    assert data["gmail"] == {"username": "a@example.com"}
    assert "# Mail next" in config.read_text(encoding="utf-8")


def test_the_last_link_removed_takes_the_section_out_unless_it_has_a_blocklist(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("kids: []\ncalendar_links:\n  links:\n    - name: Old\n      url: https://old.example.fi/x\n", encoding="utf-8")

    collector.save_links(config, [])

    assert yaml.safe_load(config.read_text(encoding="utf-8")) == {"kids": []}

    config.write_text("kids: []\ncalendar_links:\n  links:\n    - name: Old\n      url: https://old.example.fi/x\n"
                      "  blocklist: [sponsor]\n", encoding="utf-8")

    collector.save_links(config, [])

    assert yaml.safe_load(config.read_text(encoding="utf-8")) == {"kids": [], "calendar_links": {"blocklist": ["sponsor"]}}


def test_at_most_ten_links_each_with_a_name_of_its_own_and_a_web_address():
    CalendarLinksConfig(links=links(*[f"Team{i}" for i in range(MAX_LINKS)]))
    for bad in (links(*[f"Team{i}" for i in range(MAX_LINKS + 1)]), links("Football", "football"),
                [{"name": "Football", "url": "ftp://x.example.fi/c"}],
                [{"name": " ", "url": "https://x.example.fi/c"}]):
        with pytest.raises(ValueError):
            CalendarLinksConfig(links=bad)


def test_a_link_is_not_in_the_model_s_repr():
    shown = repr(CalendarLinksConfig(links=links("Football")))

    assert "example.fi/ical" not in shown
