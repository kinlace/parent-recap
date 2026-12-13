"""Saving, listing and removing calendar links with `parent-recap setup calendar-link`: the link goes
from macOS's dialog (or a hidden Terminal prompt) to one download and the owner-only config, and
nowhere else (ADR 0005). A link carries a personal token, so it's a secret like the others. The
outside edges are faked: the dialog, Terminal's hidden prompt and the team app's server. The
assistant reads only the command's one-line JSON result, so assertions are on that result, on the
config file, and on every place a link must never reach.

The setup page's Calendar links step is at the end, driven with HTTP calls as the page makes them
(`setup_page.py`), against the same fake server."""
from __future__ import annotations

import getpass
import json
import logging
import stat
import sys
from pathlib import Path
from typing import Any

import pytest
import requests
import yaml

from family_brief import ical_feed
from family_brief.config import Config
from setup_page import PAGE_DIR, call, one_line, progress_file, save_progress, source, statuses
from setup_page import clock, page  # noqa: F401

TOKEN = "s3cr3t-t0ken"
LINK = ("webcal://team.example.nimenhuuto.com/calendar/ical"
        f"?auth[user_id]=77&auth[ver]=2&auth[signature]={TOKEN}")
CHOIR = f"https://choir.example.fi/ical/{TOKEN}.ics"
CALENDAR = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
            "BEGIN:VEVENT\r\nUID:nh-1\r\nSUMMARY:Practice\r\nDTSTART:20261005T150000Z\r\nEND:VEVENT\r\n"
            "BEGIN:VEVENT\r\nUID:nh-2\r\nSUMMARY:Match\r\nDTSTART:20261010T080000Z\r\nEND:VEVENT\r\n"
            "END:VCALENDAR\r\n")


class Response:
    def __init__(self, status: int, text: str) -> None:
        self.status_code, self.text = status, text


class TeamApp:
    """The team app's server: answers each download with `status` and `text`, or raises `error`."""

    def __init__(self) -> None:
        self.status, self.text = 200, CALENDAR
        self.error: Exception | None = None
        self.downloads: list[str] = []

    def get(self, url: str, **_k: Any) -> Response:
        self.downloads.append(url)
        if self.error:
            raise self.error
        return Response(self.status, self.text)


@pytest.fixture
def server(harness, monkeypatch) -> TeamApp:
    s = TeamApp()
    monkeypatch.setattr(ical_feed.requests, "get", s.get)
    return s


@pytest.fixture
def terminal(monkeypatch) -> dict[str, Any]:
    """Terminal's hidden prompt: `value` is what the family types, or an exception to raise."""
    t: dict[str, Any] = {"value": "", "prompts": []}

    def fake(prompt: str = "") -> str:
        t["prompts"].append(prompt)
        if isinstance(t["value"], BaseException):
            raise t["value"]
        return t["value"]
    monkeypatch.setattr(getpass, "getpass", fake)
    return t


def config_file(harness) -> Path:
    return harness.home / ".family" / "config.yaml"


def saved(harness) -> list[dict[str, str]]:
    return (yaml.safe_load(config_file(harness).read_text(encoding="utf-8")).get("calendar_links") or {}).get("links", [])


def keep(harness) -> None:
    """What the command saved stays in the config the harness writes before the next command."""
    harness.config["calendar_links"] = yaml.safe_load(config_file(harness).read_text(encoding="utf-8")).get("calendar_links")


def result(capsys) -> tuple[dict[str, Any], str]:
    out, err = capsys.readouterr()
    lines = out.strip().splitlines()
    assert len(lines) == 1, f"expected one JSON line, got: {out!r}"
    return json.loads(lines[0]), out + err


def assert_never_leaked(harness, printed: str, caplog, secret: str = TOKEN) -> None:
    assert secret not in printed and "auth[" not in printed
    assert secret not in caplog.text
    assert not any(secret in arg for cmd in harness.commands for arg in cmd)


def add(harness, name: str, link: str, *args: str, kid: str | None = "Mia") -> int:
    harness.dialog.typed = link
    return harness.cli("setup", "calendar-link", "--name", name, *(["--kid", kid] if kid else []), *args)


# ── adding a link

def test_a_link_pasted_in_the_dialog_is_downloaded_and_saved_under_its_name(harness, server, capsys,
                                                                            caplog):
    caplog.set_level(logging.DEBUG)

    assert add(harness, "Football", f"  {LINK}\n") == 0

    res, printed = result(capsys)
    assert res == {"result": "saved", "name": "Football", "events": 2}
    assert len(harness.dialog.shown) == 1 and "Football" in harness.dialog.shown[0]
    # The bracketed query goes to the download as it was saved, over https.
    assert server.downloads == [LINK.replace("webcal://", "https://")]
    assert saved(harness) == [{"name": "Football", "url": LINK, "kid": "Mia"}]
    if sys.platform != "win32":  # Windows has no owner-only mode
        assert stat.S_IMODE(config_file(harness).stat().st_mode) == 0o600
    assert Config.load(config_file(harness)).calendar_links.links[0].kid == "Mia"
    assert_never_leaked(harness, printed, caplog)


def test_a_link_for_no_kid_is_saved_without_one(harness, server, capsys):
    assert add(harness, "Parents' board", CHOIR, kid=None) == 0

    assert saved(harness) == [{"name": "Parents' board", "url": CHOIR}]


def test_a_second_link_is_saved_beside_the_first_and_the_same_name_gets_the_new_link(harness, server,
                                                                                    capsys):
    assert add(harness, "Football", LINK) == 0
    keep(harness)
    assert add(harness, "Choir", CHOIR, kid="Leo") == 0
    assert [(l["name"], l["kid"]) for l in saved(harness)] == [("Football", "Mia"), ("Choir", "Leo")]
    keep(harness)
    capsys.readouterr()
    new = "https://team.example.nimenhuuto.com/calendar/ical?auth[signature]=new"

    assert add(harness, "football", new) == 0

    assert [(l["name"], l["url"]) for l in saved(harness)] == [("football", new), ("Choir", CHOIR)]


def test_the_config_keeps_its_other_lines_and_comments(harness, server):
    path = config_file(harness)
    harness.cli("doctor", "--skip-llm")  # writes the config
    path.write_text("# The family's config\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
    harness.config.clear()  # the harness would write it again: leave the file as it is
    harness.config["kids"] = yaml.safe_load(path.read_text(encoding="utf-8"))["kids"]

    text_before = path.read_text(encoding="utf-8")
    harness.dialog.typed = LINK
    import family_brief.__main__ as program
    from unittest import mock
    with mock.patch.object(sys, "argv", ["family-brief", "-c", str(path), "setup", "calendar-link",
                                         "--name", "Football"]):
        assert program.main() == 0

    after = path.read_text(encoding="utf-8")
    assert after.startswith(text_before.rstrip("\n").splitlines()[0] + "\n")
    assert "# The family's config" in after and "calendar_links:" in after


@pytest.mark.parametrize("typed", [
    "my-password",
    "ftp://team.example.nimenhuuto.com/s3cr3t-t0ken",
    "s3cr3t-t0ken",
])
def test_something_that_is_not_a_link_is_never_downloaded(harness, server, capsys, caplog, typed):
    caplog.set_level(logging.DEBUG)

    assert add(harness, "Football", typed) == 1

    res, printed = result(capsys)
    assert res["result"] == "not-a-link" and "webcal://" in res["next"]
    assert server.downloads == [] and saved(harness) == []
    assert_never_leaked(harness, printed, caplog, typed)


@pytest.mark.parametrize("status", [403, 404, 500])
def test_a_link_that_does_not_open_names_only_the_server_and_status(harness, server, capsys, caplog,
                                                                    status):
    caplog.set_level(logging.DEBUG)
    server.status, server.text = status, f"no calendar for {TOKEN}"

    assert add(harness, "Football", LINK) == 1

    res, printed = result(capsys)
    assert res["result"] == "link-failed"
    assert res["error"] == f"team.example.nimenhuuto.com answered HTTP {status}"
    assert "setup calendar-link --name Football --kid Mia" in res["next"]
    assert saved(harness) == []
    assert_never_leaked(harness, printed, caplog)


def test_a_link_that_cannot_be_reached_names_only_the_server(harness, server, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    server.error = requests.ConnectionError(
        "HTTPSConnectionPool(host='team.example.nimenhuuto.com', port=443): Max retries exceeded "
        f"with url: /calendar/ical?auth[user_id]=77&auth[signature]={TOKEN} (Caused by x)")

    assert add(harness, "Football", LINK) == 1

    res, printed = result(capsys)
    assert res["result"] == "link-failed" and res["error"] == "team.example.nimenhuuto.com: ConnectionError"
    assert_never_leaked(harness, printed, caplog)


def test_a_page_that_is_not_a_calendar_is_not_saved(harness, server, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    server.text = f"<html><body>Sign in {TOKEN}</body></html>"

    assert add(harness, "Football", LINK) == 1

    res, printed = result(capsys)
    assert res["result"] == "not-a-calendar" and saved(harness) == []
    assert_never_leaked(harness, printed, caplog)


def test_a_link_already_saved_under_another_name_is_not_saved_again(harness, server, capsys):
    assert add(harness, "Football", LINK) == 0
    keep(harness)
    capsys.readouterr()
    server.downloads.clear()

    assert add(harness, "Team", LINK.replace("webcal://", "https://")) == 1

    res, printed = result(capsys)
    assert res["result"] == "already-saved" and res["as"] == "Football"
    assert server.downloads == [] and [l["name"] for l in saved(harness)] == ["Football"]
    assert TOKEN not in printed


def test_at_most_ten_links_can_be_saved(harness, server, capsys):
    harness.config["calendar_links"] = {"links": [
        {"name": f"Team {i}", "url": f"https://team{i}.example.fi/ical/{i}"} for i in range(10)]}

    assert add(harness, "One more", CHOIR) == 1

    res, _ = result(capsys)
    assert res["result"] == "too-many" and "--remove" in res["next"]
    assert server.downloads == []


def test_closing_the_dialog_saves_nothing(harness, server, capsys):
    harness.dialog.button = "cancel"

    assert harness.cli("setup", "calendar-link", "--name", "Football") == 1

    assert result(capsys)[0]["result"] == "cancelled"
    assert server.downloads == [] and saved(harness) == []


def test_an_unknown_kid_is_reported_with_the_kids_there_are_before_asking(harness, server, capsys):
    assert harness.cli("setup", "calendar-link", "--name", "Football", "--kid", "Emma") == 1

    res, _ = result(capsys)
    assert res["result"] == "no-such-kid" and res["kids"] == ["Mia", "Leo"]
    assert harness.dialog.shown == []


def test_without_a_name_it_asks_for_one(harness, server, capsys):
    assert harness.cli("setup", "calendar-link") == 1

    res, _ = result(capsys)
    assert res["result"] == "no-name" and "--name" in res["next"] and harness.dialog.shown == []


def test_without_a_config_it_says_to_write_it_first(harness, server, monkeypatch, capsys, tmp_path):
    from family_brief.__main__ import main
    monkeypatch.setattr(sys, "argv", ["family-brief", "-c", str(tmp_path / "config.yaml"),
                                      "setup", "calendar-link", "--name", "Football"])

    assert main() == 1

    assert result(capsys)[0]["result"] == "no-config" and harness.dialog.shown == []


def test_a_config_that_does_not_load_is_reported_without_its_links(harness, server, capsys):
    harness.config["calendar_links"] = {"links": [{"name": "Football", "url": LINK}]}
    harness.config["kids"][1]["grade"] = {"not": "a grade"}

    assert harness.cli("setup", "calendar-link", "--name", "Choir") == 1

    res, printed = result(capsys)
    assert res["result"] == "bad-config" and "doctor" in res["next"]
    assert TOKEN not in printed and harness.dialog.shown == []


def test_over_ssh_it_asks_in_a_hidden_terminal_prompt(harness, server, terminal, monkeypatch, capsys,
                                                      caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.2 52000 10.0.0.1 22")
    terminal["value"] = LINK

    assert harness.cli("setup", "calendar-link", "--name", "Football") == 0

    res, printed = result(capsys)
    assert res["result"] == "saved" and harness.dialog.shown == [] and len(terminal["prompts"]) == 1
    assert saved(harness)[0]["url"] == LINK
    assert_never_leaked(harness, printed, caplog)


# ── listing and removing

def two_links(harness) -> None:
    harness.config["calendar_links"] = {"links": [
        {"name": "Football", "url": LINK, "kid": "Mia"}, {"name": "Choir", "url": CHOIR}],
        "blocklist": ["sponsor"]}


def test_the_list_has_each_link_s_name_and_kid_and_never_a_link(harness, capsys):
    two_links(harness)

    assert harness.cli("setup", "calendar-link", "--list") == 0

    res, printed = result(capsys)
    assert res == {"result": "read", "links": [{"name": "Football", "kid": "Mia"},
                                               {"name": "Choir", "kid": None}]}
    assert TOKEN not in printed and harness.dialog.shown == []


def test_a_link_is_removed_by_its_name_and_the_blocklist_stays(harness, capsys):
    two_links(harness)

    assert harness.cli("setup", "calendar-link", "--remove", "football") == 0

    res, printed = result(capsys)
    assert res == {"result": "removed", "name": "football"}
    assert saved(harness) == [{"name": "Choir", "url": CHOIR}]
    assert yaml.safe_load(config_file(harness).read_text(encoding="utf-8"))["calendar_links"]["blocklist"] == ["sponsor"]
    if sys.platform != "win32":  # Windows has no owner-only mode
        assert stat.S_IMODE(config_file(harness).stat().st_mode) == 0o600
    assert TOKEN not in printed


def test_a_link_that_makes_the_config_invalid_can_still_be_listed_and_removed(harness, capsys):
    harness.config["calendar_links"] = {"links": [
        {"name": f"Team {i}", "url": f"https://t{i}.example.fi/ical/{TOKEN}"} for i in range(11)]}

    assert harness.cli("setup", "calendar-link", "--list") == 0
    res, printed = result(capsys)
    assert len(res["links"]) == 11 and TOKEN not in printed

    assert harness.cli("setup", "calendar-link", "--remove", "Team 10") == 0

    assert result(capsys)[0]["result"] == "removed"
    assert len(saved(harness)) == 10
    Config.load(config_file(harness))  # valid again


def test_removing_a_name_nothing_has_says_so(harness, capsys):
    two_links(harness)

    assert harness.cli("setup", "calendar-link", "--remove", "Chess") == 1

    res, _ = result(capsys)
    assert res["result"] == "no-such-link" and "--list" in res["next"]
    assert len(saved(harness)) == 2


# ── setup save

def save_answers(harness, answers: dict[str, Any], monkeypatch, capsys) -> dict[str, Any]:
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps(answers)))
    harness.cli("setup", "save")
    return result(capsys)[0]


def test_turning_the_calendar_links_off_removes_the_links_and_keeps_the_blocklist(
        harness, monkeypatch, capsys):
    two_links(harness)

    out = save_answers(harness, {"sources": {"calendar_link": {"enabled": False}}}, monkeypatch, capsys)

    assert out["result"] == "saved"
    assert yaml.safe_load(config_file(harness).read_text(encoding="utf-8"))["calendar_links"] == {"blocklist": ["sponsor"]}


def test_a_link_is_never_an_answer(harness, monkeypatch, capsys):
    out = save_answers(harness, {"sources": {"calendar_link": {"enabled": True}}}, monkeypatch, capsys)
    assert out["result"] == "invalid-answers"

    out = save_answers(harness, {"calendar_links": {"links": [{"name": "A", "url": LINK}]}},
                       monkeypatch, capsys)
    assert out["result"] == "invalid-answers" and TOKEN not in json.dumps(out)


# ── Connect: the calendar links, on the setup page

PAGE_LINK, PAGE_TOKEN = LINK, TOKEN


def at_the_calendar_link_step(harness) -> None:
    config_file(harness).parent.mkdir(parents=True, exist_ok=True)
    config_file(harness).write_text(yaml.safe_dump(harness.config, allow_unicode=True), encoding="utf-8")
    save_progress(harness, {"phase": "connect", "source": "calendar_link", "sources": {
        "wilma": "done", "gmail": "done", "ai": "done", "whatsapp": "done", "myclub": "skipped"}})
    harness.source_fakes["whatsapp"].set_up()  # WhatsApp done: paired


def save_link(url: str, name: str = "Football", kid: str | None = "Mia", link: str = PAGE_LINK):
    return call(url, "api/calendar-link", method="POST", body={"name": name, "kid": kid, "link": link})


def test_the_links_saved_are_listed_by_name_and_kid_without_the_link(harness, page, server):
    two_links(harness)
    at_the_calendar_link_step(harness)

    r = call(page.url, "api/state")

    assert r.json()["calendar_links"] == {"links": [{"name": "Football", "kid": "Mia"},
                                                    {"name": "Choir", "kid": None}],
                                          "kids": ["Mia", "Leo"], "most": 10}
    assert PAGE_TOKEN.encode() not in r.body


def test_a_good_link_is_checked_saved_and_the_step_stays_until_continue(harness, page, server, caplog,
                                                                       capsys):
    caplog.set_level(logging.DEBUG)
    at_the_calendar_link_step(harness)

    r = save_link(page.url)

    assert r.status == 200
    out = r.json()
    assert out["result"] == "saved" and out["name"] == "Football" and out["events"] == 2
    assert out["links"] == [{"name": "Football", "kid": "Mia"}]
    assert server.downloads == [LINK.replace("webcal://", "https://")]
    assert saved(harness) == [{"name": "Football", "url": LINK, "kid": "Mia"}]
    # Done, but the parent may have more: setup stays until Continue.
    assert out["progress"]["sources"]["calendar_link"] == "done"
    assert out["progress"]["source"] == "calendar_link"
    printed = "".join(capsys.readouterr())
    for shown in [r.body.decode(), call(page.url, "api/state").body.decode(), printed, caplog.text,
                  progress_file(harness).read_text(encoding="utf-8"), *(a for c in harness.commands for a in c)]:
        assert PAGE_TOKEN not in shown

    r = call(page.url, "api/calendar-link/done", method="POST", body={})

    assert r.status == 200 and r.json()["progress"]["source"] == "eepos"


def test_a_link_without_a_kid_is_saved_without_one(harness, page, server):
    at_the_calendar_link_step(harness)

    assert save_link(page.url, "Board", None, CHOIR).json()["result"] == "saved"

    assert saved(harness) == [{"name": "Board", "url": CHOIR}]


@pytest.mark.parametrize("name, link, answer", [
    ("  ", PAGE_LINK, "no-name"),
    ("Football", "my-password", "not-a-link"),
])
def test_a_link_the_page_can_not_take_says_why_and_downloads_nothing(harness, page, server, name, link,
                                                                     answer):
    at_the_calendar_link_step(harness)

    r = save_link(page.url, name, "Mia", link)

    assert r.status == 200 and r.json() == {"result": answer}
    assert server.downloads == [] and saved(harness) == []


def test_a_name_already_saved_is_refused_and_so_is_a_link_twice(harness, page, server):
    at_the_calendar_link_step(harness)
    assert save_link(page.url).json()["result"] == "saved"

    assert save_link(page.url, "football", "Leo", CHOIR).json() == {"result": "name-exists"}
    assert save_link(page.url, "Team", "Leo", PAGE_LINK.replace("webcal://", "https://")).json() == \
        {"result": "already-saved"}
    assert [l["name"] for l in saved(harness)] == ["Football"]


def test_a_link_that_does_not_open_is_not_saved_and_names_nothing(harness, page, server):
    at_the_calendar_link_step(harness)
    server.status = 404

    r = save_link(page.url)

    assert r.json() == {"result": "link-failed"} and saved(harness) == []
    assert PAGE_TOKEN.encode() not in r.body


def test_a_kid_the_household_does_not_have_is_refused(harness, page, server):
    at_the_calendar_link_step(harness)

    r = save_link(page.url, "Football", "Ada")

    assert r.status == 400 and server.downloads == [] and saved(harness) == []


def test_the_eleventh_link_is_refused(harness, page, server):
    harness.config["calendar_links"] = {"links": [
        {"name": f"Team {i}", "url": f"https://team{i}.example.fi/ical/{i}"} for i in range(10)]}
    at_the_calendar_link_step(harness)

    assert save_link(page.url).json() == {"result": "too-many"}
    assert server.downloads == []


def test_a_link_is_removed_by_its_name(harness, page, server):
    two_links(harness)
    at_the_calendar_link_step(harness)

    r = call(page.url, "api/calendar-link/remove", method="POST", body={"name": "Football"})

    assert r.json() == {"result": "removed", "links": [{"name": "Choir", "kid": None}]}
    assert [l["name"] for l in saved(harness)] == ["Choir"]
    r = call(page.url, "api/calendar-link/remove", method="POST", body={"name": "Football"})
    assert r.json()["result"] == "no-such-link"


def test_removing_the_last_link_makes_the_step_to_do_again_and_continue_needs_a_link(harness, page,
                                                                                    server):
    at_the_calendar_link_step(harness)
    assert save_link(page.url).json()["progress"]["sources"]["calendar_link"] == "done"

    r = call(page.url, "api/calendar-link/remove", method="POST", body={"name": "Football"})

    assert r.json()["links"] == []
    assert r.json()["progress"]["sources"]["calendar_link"] == "to-do"
    assert statuses(page.url)["calendar_link"] == "to-do"
    assert call(page.url, "api/calendar-link/done", method="POST", body={}).status == 400


def test_continue_needs_a_link_saved_first(harness, page, server):
    at_the_calendar_link_step(harness)

    assert call(page.url, "api/calendar-link/done", method="POST", body={}).status == 400


def test_skipping_the_calendar_links_removes_them_and_moves_on(harness, page, server):
    two_links(harness)
    at_the_calendar_link_step(harness)

    out = source(page.url, "calendar_link", "skip").json()

    assert out["progress"]["sources"]["calendar_link"] == "skipped" and out["progress"]["source"] == "eepos"
    assert saved(harness) == []
    assert yaml.safe_load(config_file(harness).read_text(encoding="utf-8"))["calendar_links"] == {"blocklist": ["sponsor"]}
    assert server.downloads == [] and statuses(page.url)["calendar_link"] == "skipped"


def test_the_hosted_version_s_page_has_no_step_for_them(harness, page):
    from family_brief.system.profile_linux import PROFILE
    assert "calendar_link" in PROFILE.page_skips


def test_the_page_has_the_step_s_panel_texts_in_every_language():
    text = json.loads((PAGE_DIR / "text.json").read_text(encoding="utf-8"))
    markup = one_line((PAGE_DIR / "index.html").read_text(encoding="utf-8"))
    assert 'id="source-calendar_link"' in markup
    keys = {key for key in text["en"] if key.startswith(("calendar_link.", "source.calendar_link",
                                                            "working.calendar_link",
                                                            "health.check.calendar_link",
                                                            "health.fail.calendar_link",
                                                            "finish.fail.calendar_link"))}
    assert keys
    for language in ("fi", "zh"):
        assert keys <= set(text[language]), sorted(keys - set(text[language]))
    # The link's field is masked.
    assert 'id="calendar-link-url"' in markup and 'type="password" id="calendar-link-url"' in markup
