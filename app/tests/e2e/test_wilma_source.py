"""The Wilma Source reads what the pinned wilma CLI (2.x) prints, run for real against a fake CLI on
Parent Recap's own Node: a message's text, its sender and how many people it is addressed to, news with
their text, and the CLI's errors. From 2.0 the CLI signs in with every profile in its config, so a
Household can have two Wilmas, whose ids are unique only within each, and an item one Wilma lists
for two Kids is read once, hinted for both (#1315). A CLI kept from before 2.0,
when an update couldn't install the new one, is still read. Each upcoming exam goes into the
calendar once, and a moved one replaces itself there (ADR 0040). An exam, a lesson note and
homework each reach the Brief once under their Kid, cited with a verified Source and counted in
the coverage line (#5). A school day whose hours differ
from the usual ones shows them beside each other, unless the model gave them (ADR 0054). All
names, Wilmas and messages are made up."""
from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import time_machine

import fake_sources
from conftest import NOW, without_unread_note
from nights import archived_summary, caught_up_last_night
from test_source_failures import (one_new_message, payload_ids, seen,  # noqa: F401 (autouse)
                                  the_model_says_something)

from family_brief import ops, setup_wilma
from family_brief.brief_text import TEXT
from family_brief.collectors import wilma
from family_brief.collectors.base import Message

STUDENT = {"studentNumber": "7731905", "name": "Virtanen Mia"}
# Every guardian of a class, as Wilma names them: the guardian, then the pupil and the class.
CLASS = [f"Huoltaja{n} Kuvitteellinen (Oppilas{n} Kuvitteellinen, 3B)" for n in range(1, 35)]


def listed(*messages: dict[str, Any]) -> dict[str, Any]:
    """`messages list` as the wilma CLI 2.x prints it."""
    return {"students": [{"student": STUDENT, "messages": [
        {"wilmaId": 0, "subject": "", "sentAt": "2026-09-27T09:00:00+03:00",
         "senderName": "Opettaja Saarinen", "folder": "inbox", "unread": True, "replyCount": 0, **m}
        for m in messages]}]}


def read(wilma_id: int, content: str, addressees: Any = None, **more: Any) -> dict[str, Any]:
    """`messages read` as the wilma CLI 2.x prints it: the message with its addressees, which the
    CLI calls recipients, and its replies."""
    return {"student": STUDENT, "message": {
        "wilmaId": wilma_id, "subject": "", "sentAt": "2026-09-27T09:00:00+03:00", "folder": "inbox",
        "senderName": "Opettaja Saarinen", "content": content, "recipients": addressees,
        "replies": [], **more}}


def failed(code: str, message: str, status: int = 1) -> tuple[int, dict[str, Any]]:
    """An error as the wilma CLI 2.x prints it with --json: on stdout, with its exit status."""
    return status, {"status": "error", "code": code, "message": message}


@pytest.fixture
def cli(harness) -> fake_sources.Wilma:
    """The wilma CLI on Parent Recap's own Node, which the tests here have print what 2.x prints, in
    its `answers` (fake_sources.py), for a household already running nightly."""
    one_new_message(harness, "wilma")
    caught_up_last_night(harness)
    fake = harness.source_fakes["wilma"]
    fake.set_up()  # installed, for the tests that run its commands outside the evening run
    return fake


def archived(harness) -> list[dict[str, Any]]:
    """Tonight's Wilma messages as the archive keeps them, with the names the AI saw as placeholders."""
    raw = json.loads((harness.archive_dir / "2026-09-27.raw.json").read_text())
    return [m for m in raw["messages"] if m["source"] == "wilma"]


def test_a_message_s_text_sender_and_how_many_it_is_addressed_to_come_from_the_new_json(harness, cli):
    cli.answers = {
        ("messages", "list"): listed({"wilmaId": 813, "subject": "Huoltajakysely"},
                                     {"wilmaId": 814, "subject": "Retki"}),
        ("messages", "read", "813"): read(813, "Kysely on auki 9.10. asti.", CLASS + CLASS[:3]),
        ("messages", "read", "814"): read(814, "Retki torstaina.", ["Huoltaja Kuvitteellinen (Mia Virtanen, 3B)"]),
    }

    assert harness.run() == 0

    survey, trip = archived(harness)
    assert (survey["body"], survey["metadata"]["addressee_count"]) == ("Kysely on auki 9.10. asti.", 34)
    assert (trip["body"], trip["metadata"]["addressee_count"]) == ("Retki torstaina.", 1)
    assert [c[:3] for c in cli.ran if c[1] == "read"] == [["messages", "read", "813"],
                                                          ["messages", "read", "814"]]
    assert all(c[3:] == ["--student", "7731905"] for c in cli.ran if c[1] == "read")
    # Only the count is kept: the guardians are Third Parties (ADR 0013).
    archive = "".join(p.read_text() for p in harness.archive_dir.glob("*.raw.json"))
    for name in ("Kuvitteellinen", "Oppilas1"):
        assert name not in harness.model_prompt() and name not in archive


@pytest.mark.parametrize("addressees, count", [
    (None, None),             # Wilma hides who it went to
    ([], None),
    (["", "  "], None),
    (["Virtanen  Maija", "virtanen maija", "Saarinen Leo"], 2),  # one name twice is one person
], ids=["hidden", "empty", "blank", "repeated"])
def test_addressees_wilma_hides_count_as_none(harness, cli, addressees, count):
    cli.answers = {("messages", "list"): listed({"wilmaId": 815, "subject": "Viesti"}),
                   ("messages", "read"): read(815, "Tervehdys.", addressees)}

    assert harness.run() == 0

    [m] = archived(harness)
    assert m["metadata"]["addressee_count"] == count


def test_a_message_to_every_guardian_reaches_the_ai_and_one_to_the_household_is_held_back(harness, cli):
    cli.answers = {
        ("messages", "list"): listed({"wilmaId": 813, "subject": "Huoltajakysely"},
                                     {"wilmaId": 812, "subject": "Välituntitilanne"}),
        ("messages", "read", "813"): read(813, "Kiusaamiseen puututaan aina. Vastatkaa kyselyyn.", CLASS),
        ("messages", "read", "812"): read(812, "Miaa on kiusattu välitunneilla.",
                                          ["Huoltaja Kuvitteellinen (Mia Virtanen, 3B)",
                                           "Toinen Kuvitteellinen (Mia Virtanen, 3B)"]),
    }

    assert harness.run() == 0

    assert payload_ids(harness, "wilma") == ["message:813"]
    assert "Miaa on kiusattu" not in harness.model_prompt()
    [email] = harness.sent
    # To the Household's two guardians alone, so it is with the Personal Notes, as sensitive (#1226).
    t = TEXT[harness.config["summary_language"]]
    personal = email.text.split(f"\n{t.personal_notes}\n", 1)[1].split("\n\n", 1)[0]
    assert t.personal_held_back.format(assistant="Claude") in personal
    assert t.held_back not in email.text


def test_news_text_comes_from_the_new_json_and_pinned_news_without_a_date_are_left(harness, cli):
    # From 2.0 the CLI also lists the news pinned to Wilma's page, which have no date and stay
    # there all year: they aren't new tonight, so they are marked seen without being read.
    cli.answers = {
        ("news", "list"): {"students": [{"student": STUDENT, "news": [
            {"wilmaId": 41, "title": "Poliisin tiedote", "published": "2026-09-27T00:00:00+03:00",
             "author": "Rehtori Saarinen", "pinned": False},
            {"wilmaId": 7, "title": "Lukuvuositiedote", "published": None, "pinned": True},
        ]}]},
        ("news", "read", "41"): {"student": STUDENT, "news": {
            "wilmaId": 41, "title": "Poliisin tiedote", "author": "Rehtori Saarinen",
            "published": "2026-09-27T00:00:00+03:00", "content": "Poliisi valvoo liikennettä.",
            "resources": []}},
    }

    assert harness.run() == 0

    [news] = archived(harness)
    assert (news["external_id"], news["sender"], news["body"]) == \
        ("news:41", "Rehtori Saarinen", "Poliisi valvoo liikennettä.")
    assert "addressee_count" not in news["metadata"]
    assert not any(c[:3] == ["news", "read", "7"] for c in cli.ran)
    assert seen(harness, "wilma") == ["news:41", "news:7"]


def test_a_message_the_cli_gives_no_time_for_is_left_as_one_before_2_0_dated_the_epoch(harness, cli):
    cli.answers = {("messages", "list"): listed({"wilmaId": 816, "subject": "?", "sentAt": None},
                                                {"wilmaId": 817, "subject": "Retki"})}

    assert harness.run() == 0

    assert payload_ids(harness, "wilma") == ["message:817"]
    assert seen(harness, "wilma") == ["message:816", "message:817"]


def test_a_password_wilma_turns_down_is_said_as_a_failed_login(harness, cli):
    cli.answers = {("messages", "list"): failed(
        "login_failed", "Wilma didn't accept the saved login (has the password changed?).")}

    assert harness.run() == 0

    [email] = harness.sent
    assert "Wilma 没读到（登录失败）" in email.text
    with pytest.raises(wilma.WilmaError) as e:
        wilma._run(["messages", "list"])
    assert e.value.code == "login_failed" and e.value.wrong_password


@pytest.mark.parametrize("code", ["network", "wilma_error", "mfa_required", "not_logged_in"])
def test_other_failures_are_not_a_wrong_password(harness, cli, code):
    cli.answers = {("kids", "list"): failed(code, "Something else went wrong.", 3)}

    with pytest.raises(wilma.WilmaError) as e:
        wilma.list_kids()

    assert e.value.code == code and not e.value.wrong_password
    assert f"wilma kids list failed: {code}: Something else went wrong." == str(e.value)


def test_a_sign_in_that_does_not_answer_beside_one_that_does_says_wilma_was_partly_read(harness, cli):
    # From 2.0 the CLI reads every sign-in its config has, and lists those that failed.
    answer = listed({"wilmaId": 818, "subject": "Retki"})
    answer["problems"] = [{"wilma": "Kuvitteellinen koulu", "message": "Wilma login failed"}]
    cli.answers = {("messages", "list"): answer, ("messages", "read"): read(818, "Retki torstaina.")}

    assert harness.run() == 0

    assert payload_ids(harness, "wilma") == ["message:818"]
    [email] = harness.sent
    assert "Wilma 部分没读到（Kuvitteellinen koulu: 登录失败）" in email.text


def test_a_wilma_cli_kept_from_before_2_0_is_still_read(harness, cli):
    # As the CLI 1.6.2 printed it, for a Household whose update couldn't install the new one.
    cli.answers = {
        ("messages", "list"): {"students": [{"student": {**STUDENT, "href": "/!7731905/"}, "items": [
            {"wilmaId": 819, "subject": "Retki", "sentAt": "2026-09-27T06:00:00.000Z",
             "folder": "inbox", "senderName": "Opettaja Saarinen", "fetchedAt": "2026-09-27T18:00:00.000Z"},
            {"wilmaId": 820, "subject": "?", "sentAt": "1970-01-01T00:00:00.000Z", "folder": "inbox"}]}]},
        ("messages", "read"): {"wilmaId": 819, "subject": "Retki", "senderName": "Opettaja Saarinen",
                               "content": "Retki torstaina.", "fetchedAt": "2026-09-27T18:00:00.000Z"},
    }

    assert harness.run() == 0

    [m] = archived(harness)
    assert (m["external_id"], m["sender"], m["body"]) == ("message:819", "Opettaja Saarinen", "Retki torstaina.")
    assert m["metadata"]["addressee_count"] is None  # so it is checked, as before


# ── Two Wilmas, as the CLI reads every profile in its config from 2.0

FIRST = {"url": "https://kuvitteellinen.inschool.fi", "name": "Kuvitteellisen kaupungin koulut"}
OTHER = {"url": "https://toinen.inschool.fi", "name": "Toisen kaupungin koulut"}
MIA = {"studentNumber": "1001", "name": "Mia"}
LEO = {"studentNumber": "2001", "name": "Leo"}
STALE = {"studentNumber": "3001", "name": "Ville Vanha"}


def signed_in(*profiles: tuple[dict, str, dict]) -> None:
    """The CLI's config with a profile for each (Wilma, username, student) in turn, the last
    signed in with last, as the CLI's commands then read them: that one first."""
    for tenant, username, student in profiles:
        setup_wilma.write_profile(setup_wilma.config_path(), tenant, username, "salasana-1", [student])


def item(wilma_id: int, subject: str) -> dict[str, Any]:
    return {"wilmaId": wilma_id, "subject": subject, "sentAt": "2026-09-27T09:00:00+03:00",
            "senderName": "Opettaja Saarinen"}


def block(student: dict, wilma_name: str, *items: dict, kind: str = "messages") -> dict[str, Any]:
    """A student's items, labelled with their Wilma, as the CLI does with several sign-ins."""
    return {"student": {**student, "wilma": wilma_name}, kind: list(items)}


def test_two_wilmas_items_with_one_id_are_both_read_each_linked_to_its_own_wilma(harness, cli):
    signed_in((OTHER, "huoltaja.toinen", LEO), (FIRST, "huoltaja", MIA))
    cli.answers = {
        ("messages", "list"): {"students": [block(MIA, FIRST["name"], item(812, "Retki")),
                                            block(LEO, OTHER["name"], item(812, "Uimakoulu"))]},
        ("messages", "read", "812", "--student", "1001"): read(812, "Retki torstaina."),
        ("messages", "read", "812", "--student", "2001"): read(812, "Uimakoulu alkaa."),
    }

    assert harness.run() == 0

    trip, swim = archived(harness)
    assert (trip["body"], swim["body"]) == ("Retki torstaina.", "Uimakoulu alkaa.")
    assert trip["external_id"] != swim["external_id"]
    assert [wilma.link(Message.from_dict(m)) for m in (trip, swim)] == \
        [f"{FIRST['url']}/!1001/messages/812", f"{OTHER['url']}/!2001/messages/812"]
    assert "inschool.fi" not in harness.model_prompt()  # the model gets neither address
    # A run two hours later, with both still in its lookback, reads neither again.
    cli.ran.clear()
    with time_machine.travel(NOW + timedelta(hours=2), tick=False):
        assert harness.run() == 0
    assert not any(c[1] == "read" for c in cli.ran)


def test_a_notice_one_wilma_lists_for_two_kids_is_read_once_and_hinted_for_both(harness, cli):
    # #1315: one Wilma serves every school in the city, so a city-wide notice reaches two Kids at
    # two schools. It is read once and its hint names both; one only Mia got stays hers.
    signed_in((FIRST, "huoltaja", MIA), (FIRST, "huoltaja", LEO))
    cli.answers = {
        ("messages", "list"): {"students": [block(MIA, FIRST["name"], item(812, "Lakko"), item(813, "Retki")),
                                            block(LEO, FIRST["name"], item(812, "Lakko"))]},
        ("messages", "read", "812", "--student", "1001"): read(812, "Opetus on lakon vuoksi keskeytetty."),
        ("messages", "read", "813", "--student", "1001"): read(813, "Retki torstaina."),
    }

    assert harness.run() == 0

    strike, trip = archived(harness)
    assert (strike["kid_hint"], trip["kid_hint"]) == ("Mia, Leo", "Mia")
    assert [c[2:5:2] for c in cli.ran if c[1] == "read"] == [["812", "1001"], ["813", "1001"]]
    hints = {m["external_id"]: m["kid_hint"] for m in harness.model_payload()["messages"]}
    assert (hints[strike["external_id"]], hints[trip["external_id"]]) == ("Kid A, Kid B", "Kid A")


def test_items_seen_before_the_update_are_not_read_again(harness, cli):
    # 1.6.2 read only the Wilma signed in with last, and kept ids without their Wilma.
    signed_in((OTHER, "huoltaja.toinen", LEO), (FIRST, "huoltaja", MIA))
    state = harness.state()
    state["seen_message_ids"] = {"wilma": {"message:812": "2026-09-26T18:00:00+00:00",
                                           "news:41": "2026-09-26T18:00:00+00:00"}}
    harness.state_path.write_text(json.dumps(state))
    cli.answers = {
        ("messages", "list"): {"students": [
            block(MIA, FIRST["name"], item(812, "Retki"), item(813, "Kysely")),
            block(LEO, OTHER["name"], item(812, "Uimakoulu"))]},
        ("news", "list"): {"students": [block(MIA, FIRST["name"], {
            "wilmaId": 41, "title": "Tiedote", "published": "2026-09-27T00:00:00+03:00"}, kind="news")]},
        ("messages", "read"): read(0, "Tervehdys."),
    }

    assert harness.run() == 0

    assert [c[2:5:2] for c in cli.ran if c[1] == "read"] == [["813", "1001"], ["812", "2001"]]


def test_the_one_wilma_a_single_sign_in_reads_is_its_own(harness, cli):
    # With one sign-in the CLI labels no student: their items come from that sign-in's Wilma.
    signed_in((FIRST, "huoltaja", MIA))
    cli.answers = {("messages", "list"): listed({"wilmaId": 812, "subject": "Retki"}),
                   ("messages", "read"): read(812, "Retki torstaina.")}

    assert harness.run() == 0

    [m] = archived(harness)
    assert wilma.link(Message.from_dict(m)) == f"{FIRST['url']}/!7731905/messages/812"


def test_the_sign_in_is_read_where_the_cli_keeps_it_on_every_system(harness, cli):
    # The pinned CLI's getConfigPath: the home folder's .config, also on Windows, where Node's
    # homedir() is %USERPROFILE%. The profile is as the CLI's own sign-in saves it.
    profile_id = f"{FIRST['url']}|huoltaja"
    config = harness.home / ".config" / "wilmai" / "config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"profiles": [{
        "id": profile_id, "tenantUrl": FIRST["url"], "tenantName": FIRST["name"],
        "username": "huoltaja", "passwordObfuscated": setup_wilma.obfuscate("salasana-1"),
        "totpSecretObfuscated": None, "students": [MIA], "lastStudentNumber": MIA["studentNumber"],
        "lastStudentName": MIA["name"], "lastUsedAt": "2026-09-01T18:00:00.000Z"}],
        "lastProfileId": profile_id}, indent=2) + "\n")
    cli.answers = {("messages", "list"): listed({"wilmaId": 812, "subject": "Retki"}),
                   ("messages", "read"): read(812, "Retki torstaina.")}

    assert harness.run() == 0

    [m] = archived(harness)
    assert wilma.link(Message.from_dict(m)) == f"{FIRST['url']}/!7731905/messages/812"


@pytest.mark.parametrize("failing, in_the_brief", [
    ((OTHER, "vanha.huoltaja", STALE), False),  # left from an earlier use of the CLI
    ((OTHER, "huoltaja.toinen", LEO), True),    # Leo's Wilma
], ids=["for none of the Kids", "for a Kid"])
def test_a_sign_in_for_none_of_the_kids_that_fails_stays_out_of_the_brief(harness, cli, caplog,
                                                                          failing, in_the_brief):
    signed_in(failing, (FIRST, "huoltaja", MIA))
    answer = {"students": [block(MIA, FIRST["name"], item(818, "Retki"))],
              "problems": [{"wilma": OTHER["name"], "message": "Wilma login failed"}]}
    cli.answers = {("messages", "list"): answer, ("messages", "read"): read(818, "Retki torstaina.")}

    assert harness.run() == 0

    [email] = harness.sent
    # The Brief names the Wilma that didn't answer, never the username signed in with there.
    assert (f"Wilma 部分没读到（{OTHER['name']}: 登录失败）" in email.text) is in_the_brief
    assert failing[1] not in email.text
    assert f"the sign-in as {failing[1]} at {OTHER['name']}" in caplog.text


def test_doctor_names_a_sign_in_setup_didnt_make_for_none_of_the_kids(harness, cli, capsys,
                                                                       monkeypatch):
    del harness.config["kids"][0]["myclub_ical_url"]  # no network in tests
    signed_in((OTHER, "vanha.huoltaja", STALE), (OTHER, "huoltaja.toinen", LEO), (FIRST, "huoltaja", MIA))
    cli.answers = {("kids", "list"): {"students": [{**MIA, "wilma": FIRST["name"]},
                                                   {**LEO, "wilma": OTHER["name"]}]}}

    harness.cli("doctor", "--skip-llm")

    lines = [l for l in capsys.readouterr().out.splitlines() if "Wilma:" in l]
    assert lines[0].startswith(ops.OK)
    [stale] = [l for l in lines[1:] if "vanha.huoltaja" in l]
    assert stale.startswith(ops.WARN.strip()) and "vanha.huoltaja at Toisen kaupungin koulut" in stale
    assert "wilma accounts remove vanha.huoltaja" in stale
    assert "salasana" not in stale


def test_doctor_names_each_of_two_wilmas_and_the_one_whose_sign_in_fails(harness, cli, capsys):
    # The CLI's Kid list answers with the Kids of the sign-ins that work and says nothing of the
    # others, so doctor signs in with each alone.
    del harness.config["kids"][0]["myclub_ical_url"]  # no network in tests
    signed_in((OTHER, "huoltaja.toinen", LEO), (FIRST, "huoltaja", MIA))

    def kids_list(args: list[str]) -> Any:
        alone = json.loads(Path(cli.config).read_text())["profiles"] if cli.config else []
        if [p["username"] for p in alone] == ["huoltaja.toinen"]:
            return failed("login_failed", "Wilma didn't accept the saved login (has the password "
                          "changed?).")
        return {"students": [{**MIA, "wilma": FIRST["name"]}]}
    cli.answers = {("kids", "list"): kids_list}

    harness.cli("doctor", "--skip-llm")

    lines = [l for l in capsys.readouterr().out.splitlines() if "Wilma:" in l]
    [first] = [l for l in lines if "huoltaja at Kuvitteellisen" in l]
    [other] = [l for l in lines if "huoltaja.toinen at Toisen kaupungin koulut" in l]
    assert first.startswith(ops.OK) and "works" in first
    assert other.startswith(ops.FAIL.strip()) and "login_failed" in other
    assert "setup wilma" in other
    assert all("salasana" not in l for l in lines)


# ── Exams in the calendar (#773, ADR 0040)

EXAM = {"examId": 5512, "date": "2026-10-22", "name": "Luvut 3–5", "subject": "Historia",
        "topic": "Kirjan luvut 3–5", "teacher": "Laine Maija", "time": None}


def exams(*items: dict[str, Any]) -> dict[str, Any]:
    """`exams` as the wilma CLI 2.x prints it: the student's upcoming exams."""
    return {"students": [{"student": STUDENT, "exams": list(items)}]}


def vevents(harness, night: int = -1) -> list[str]:
    ics = harness.sent[night].calendar()
    return ics.decode().replace("\r\n", "\n").split("BEGIN:VEVENT")[1:]


def field_of(vevent: str, name: str) -> str:
    return next(line.split(":", 1)[1] for line in vevent.splitlines() if line.split(";")[0].split(":")[0] == name)


def test_an_exam_weeks_ahead_goes_into_the_ics_the_first_evening_it_is_seen(harness, cli):
    cli.answers = {("exams",): exams(EXAM)}

    assert harness.run() == 0

    [exam] = vevents(harness)
    assert "SUMMARY:Koe: Historia – Luvut 3–5" in exam and "DTSTART;VALUE=DATE:20261022" in exam
    assert "[Parent Recap · Mia]" in exam
    # The model tells it from its message and is told it is already in the calendar.
    [queued] = harness.model_payload()["already_queued_for_calendar"]
    assert (queued["source"], queued["start"]) == ("wilma", "2026-10-22")
    [message] = [m for m in harness.model_payload()["messages"] if m["chat_name"] == "exams"]
    assert message["metadata"]["calendar_event"] == queued["external_id"]
    assert STUDENT["studentNumber"] not in harness.model_prompt()  # the model never gets it
    assert "Koe: Historia – Luvut 3–5" in harness.sent[0].text  # listed under the new events
    # The next evening it isn't sent again.
    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert harness.run() == 0
    assert all(email.attachment(".ics") is None for email in harness.sent[1:])


def test_a_moved_exam_replaces_itself_in_the_calendar(harness, cli):
    cli.answers = {("exams",): exams(EXAM)}
    assert harness.run() == 0
    cli.answers = {("exams",): exams({**EXAM, "date": "2026-10-23"})}

    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert harness.run() == 0

    [before], [after] = vevents(harness, 0), vevents(harness, 1)
    assert "DTSTART;VALUE=DATE:20261023" in after
    # The same UID with a later SEQUENCE, so a calendar app updates the entry.
    assert field_of(after, "UID") == field_of(before, "UID")
    assert int(field_of(after, "SEQUENCE")) > int(field_of(before, "SEQUENCE"))


def test_the_model_s_own_entry_for_an_exam_is_left_out_of_the_ics(harness, cli):
    cli.answers = {("exams",): exams(EXAM)}
    harness.model_reply = {
        "per_kid": [], "message_digest": "- Mia: history exam on Thu 22 Oct",
        "calendar_events": [{"kid": "Mia", "title": "History exam", "start": "2026-10-22",
                             "refs": ["exam:5512"]}]}

    assert harness.run() == 0

    [exam] = vevents(harness)
    assert "SUMMARY:Koe: Historia – Luvut 3–5" in exam
    assert "exam:5512" in payload_ids(harness, "wilma")


def test_in_google_mode_a_moved_exam_is_moved_not_written_again(harness, cli):
    harness.config["google_calendar"] = {"mode": "google"}
    harness.authorize_google_calendar()
    cli.answers = {("exams",): exams(EXAM)}
    assert harness.run() == 0
    cli.answers = {("exams",): exams({**EXAM, "date": "2026-10-23"})}

    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert harness.run() == 0

    [exam] = harness.calendar.inserted
    assert (exam["summary"], exam["start"], exam["end"]) == \
        ("Koe: Historia – Luvut 3–5", {"date": "2026-10-23"}, {"date": "2026-10-24"})


# ── Exams, homework and the last school days' lesson notes in the Brief (#5)

ABSENCE = {"date": "2026-09-25", "start": "09:00", "end": "09:45", "subject": "Englanti",
           "typeLabel": "Selvittämätön poissaolo", "typeClass": "at-tp1", "teacher": "Korhonen Liisa",
           "note": None}
PRAISE = {**ABSENCE, "start": "10:00", "end": "10:45", "subject": "Matematiikka",
          "typeLabel": "Positiivinen palaute", "typeClass": "at-tp9", "note": "Erinomaista työskentelyä!"}
HOMEWORK = {"date": "2026-09-25", "subject": "Englanti", "subjectCode": "EN", "teacher": "Korhonen Liisa",
            "teacherCode": "KOR", "homework": "Kirja s. 24–25, tehtävät 3 ja 4."}


def school_items(cli) -> None:
    """Mia's upcoming exam, Friday's unexplained absence and praise, and Friday's homework, as the
    pinned CLI prints them."""
    cli.answers = {("exams",): exams(EXAM),
                   ("notes",): {"from": "2026-09-25", "to": "2026-09-27",
                                "students": [{"student": STUDENT, "notes": [ABSENCE, PRAISE]}]},
                   ("homework",): {"students": [{"student": STUDENT, "homework": [HOMEWORK]}]}}


def told_by_the_rules(prompt: str) -> dict[str, Any]:
    """The model's reply when it follows the prompt's rules for Wilma's school items: the exam and
    the absence under Mia, the homework as her action item, the praise left out. It cites each by
    the id the payload gives it."""
    ids = {kind: sorted(set(re.findall(rf'"({kind}:[\w:]+)"', prompt)))
           for kind in ("exam", "note", "homework")}
    praise, = [i for i in ids["note"] if PRAISE["typeLabel"] in prompt.split(f'"{i}"', 1)[1].split("}", 1)[0]]
    [absence] = [i for i in ids["note"] if i != praise]
    return {"per_kid": [{"kid": "Mia",
                         "notices": [{"text": "History exam on Thu 22 Oct: chapters 3–5", "refs": ids["exam"]},
                                     {"text": "Unexplained absence from English on Fri 25 Sep, 9:00–9:45",
                                      "refs": [absence]}],
                         "action_items": [{"what": "English homework: book pp. 24–25, exercises 3 and 4",
                                           "who": "Mia", "refs": ids["homework"]}]}],
            "calendar_events": [],
            "message_digest": "**Mia**\n- History exam on Thu 22 Oct\n- Unexplained absence from English on Fri"}


def test_an_exam_an_absence_and_homework_are_told_under_their_kid_with_a_verified_source_and_praise_is_not(
        harness, cli, golden):
    """The model's reply follows the prompt's rules (told_by_the_rules); whether a real model
    leaves praise out is scored by the eval case wilma-lesson-notes-praise-left-out."""
    harness.config["summary_language"] = "en"
    school_items(cli)
    harness.model_reply = told_by_the_rules

    assert harness.run() == 0

    # Each reaches the model as a Message of its own, under Mia's student name.
    told = [m for m in harness.model_payload()["messages"] if m["chat_name"] in ("exams", "notes", "homework")]
    assert sorted(m["chat_name"] for m in told) == ["exams", "homework", "notes", "notes"]
    assert {m["kid_hint"] for m in told} == {"Virtanen Kid A"}
    [mia] = archived_summary(harness)["per_kid"]
    assert [(n["source"], n["verified"]) for n in mia["notices"]] == [(["wilma"], True)] * 2
    assert [(a["source"], a["verified"]) for a in mia["action_items"]] == [(["wilma"], True)]
    [email] = harness.sent
    assert "Erinomaista" not in email.text and "praise" not in email.text.casefold()
    golden("wilma_school_items.en.txt", without_unread_note(email.text))


def test_the_coverage_line_counts_exams_homework_and_lesson_notes(harness, cli):
    harness.config["summary_language"] = "en"
    school_items(cli)
    harness.model_reply = told_by_the_rules

    assert harness.run() == 0

    # The test's own Gmail message, and Wilma's exam, two notes and homework.
    [email] = harness.sent
    assert "Wilma 4 messages" in email.text
    # Sent once: the next evening, which still reads Friday's notes and homework, has nothing new
    # to ask the model about.
    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert harness.run() == 0
    assert len(harness.model_calls) == 1


# ── A Kid's school hours when they differ from the usual ones (#1036, ADR 0054)

def timetable(short_day: str | None = None) -> dict[str, Any]:
    """`schedule list` over the four weeks the evening reads, as 2.x prints it: Mia's school days
    from 08:15 to 14:00, but `short_day` ends at 12:00."""
    from datetime import date
    lessons = []
    for n in range(28):
        day = (date(2026, 9, 13) + timedelta(days=n)).isoformat()
        if (date(2026, 9, 13) + timedelta(days=n)).weekday() < 5:
            lessons += [{"date": day, "start": "08:15", "end": "09:45", "subject": "Historia",
                         "teacher": "Laine Maija", "room": "204"},
                        {"date": day, "start": "10:00", "end": "12:00" if day == short_day else "14:00",
                         "subject": "Liikunta", "teacher": "Laine Maija", "room": "sali"}]
    return {"students": [{"student": STUDENT, "lessons": lessons}]}


def timetable_message(harness) -> dict[str, Any]:
    [message] = [m for m in harness.model_payload()["messages"] if m["chat_name"] == "schedule"]
    return message


@pytest.mark.parametrize("language", ["en", "zh"])
def test_a_school_day_that_ends_early_shows_the_usual_hours_beside_it(harness, cli, golden, language):
    harness.config["summary_language"] = language
    cli.answers = {("schedule", "list"): timetable("2026-09-28")}
    harness.model_reply = {"per_kid": [], "calendar_events": [],
                           "message_digest": "**Mia**\n- Liikunta in the sali tomorrow: bring PE clothes"}

    assert harness.run() == 0

    # One call reads two weeks back and two ahead.
    assert ["schedule", "list", "--all-students", "--from", "2026-09-13", "--to", "2026-10-10"] in cli.ran
    # The model gets only tomorrow's lessons, with Mia's usual Monday, and not the program's own
    # line; Mia as Kid A, through the same AI filter as the rest (ADR 0013).
    body = timetable_message(harness)["body"]
    assert body.splitlines() == ["[2026-09-28 Mon · tomorrow]", "— Virtanen Kid A —",
                                 "  08:15–09:45  Historia  @ 204", "  10:00–12:00  Liikunta  @ sali",
                                 "  Usual hours on Mondays: 08:15–14:00"]
    assert "school_hours" not in harness.model_prompt()
    [email] = harness.sent
    golden(f"school_hours.{language}.txt", email.text)
    line = {"en": "🕒 Mia, Mon 28 Sep: 8:15–12:00 (normally 8:15–14:00)",
            "zh": "🕒 Mia 9月28日 周一：8:15–12:00（平时 8:15–14:00）"}[language]
    assert line in email.text and line in email.html


def test_a_school_day_with_its_usual_hours_shows_none(harness, cli):
    cli.answers = {("schedule", "list"): timetable()}

    assert harness.run() == 0

    assert "Usual hours on Mondays: 08:15–14:00" in timetable_message(harness)["body"]
    assert "🕒" not in harness.sent[0].text


def test_a_message_about_the_day_s_hours_beats_the_timetable(harness, cli):
    """The school's message says Monday ends at 11:00; the model gives it with the usual hours,
    so the Brief doesn't also show the timetable's 12:00."""
    cli.answers = {("schedule", "list"): timetable("2026-09-28")}
    harness.model_reply = {"per_kid": [], "calendar_events": [],
                           "message_digest": "**Mia**\n- Mon 28 Sep: school ends at 11:00 (normally 8:15–14:00)"}

    assert harness.run() == 0

    assert "🕒" not in harness.sent[0].text
    assert "school ends at 11:00 (normally 8:15–14:00)" in harness.sent[0].text
