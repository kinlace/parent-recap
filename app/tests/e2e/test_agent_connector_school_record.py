"""The hosted Agent Connector's `school_record` (#1251, #1253, ADR 0063), driven through main() by a
test MCP client over stdio with the wilma CLI faked at the process boundary (fake_sources.py): a
Hosted Household's Kids' grades and lesson notes of the last days, their gradebooks and the
printouts Wilma lists, each with a ref, read from Wilma now, through the AI filter for agents (ADR
0056): the Kids by name, teachers as placeholders, a lesson note, gradebook row or printout that
looks sensitive held back and only counted. A Live Read continues the Household's saved Wilma session and
needs a sign-in only when there is none, at most once every 15 minutes, counting refresh's; at most
20 Live Reads in any 15 minutes, one at a time, none while the evening run holds the run lock, and
each refusal says when it can be tried again. Nothing read is kept, and nothing of it is logged.
NOW is Sunday 2026-09-27 21:00. All names, Wilmas and passwords are made up."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

import pytest
import time_machine

from conftest import NOW
from test_agent_connector import Client, client, hosted_after_the_evening_run, refresh  # noqa: F401 (fixture)
from test_wilma_hosted import keys_of, one, sessions_file
from test_wilma_source import FIRST, LEO, MIA

from family_brief import live_reads, run_lock
from family_brief.config import Config

TEACHER = "Opettaja Saarinen"
MIA_GRADE = {"date": "2026-09-24", "subject": "Matematiikka", "name": "Kertolasku", "grade": "9",
             "verbalGrade": None, "info": None, "teacher": TEACHER, "seen": True}
LEO_GRADE = {"date": "2026-09-22", "subject": "Englanti", "name": "Sanakoe", "grade": "8½",
             "verbalGrade": None, "info": None, "teacher": "Opettaja Mäkelä", "seen": False}
WAITING = {"date": "2026-09-25", "subject": "Historia", "name": "Kappaleet 1–3", "grade": None,
           "verbalGrade": None, "info": None, "teacher": TEACHER, "seen": False}
LONG_AGO = {"date": "2026-08-20", "subject": "Biologia", "name": "Kasvit", "grade": "7",
            "verbalGrade": None, "info": None, "teacher": TEACHER, "seen": True}
LATE = {"date": "2026-09-25", "start": "08:15", "end": "09:00", "subject": "Matematiikka",
        "typeLabel": "Myöhästyminen", "teacher": TEACHER, "note": "Tuli 10 minuuttia myöhässä."}
FORGOT = {"date": "2026-09-23", "start": "10:00", "end": "10:45", "subject": "Englanti",
          "typeLabel": "Kotitehtävä tekemättä", "teacher": "Opettaja Mäkelä", "note": ""}
SENSITIVE = {"date": "2026-09-24", "start": "12:00", "end": "12:45", "subject": "Liikunta",
             "typeLabel": "Huomautus", "teacher": TEACHER, "note": "Kiusasi luokkatoveria välitunnilla."}


def students(kind: str, *blocks: tuple[dict, list[dict]]) -> dict[str, Any]:
    """`wilma grades` or `wilma notes` as the CLI (2.5.0) prints them."""
    return {"from": "2026-09-14", "to": "2026-09-27",
            "students": [{"student": student, kind: items} for student, items in blocks]}


GRADES = students("grades", (MIA, [MIA_GRADE, WAITING, LONG_AGO]), (LEO, [LEO_GRADE]))
NOTES = students("notes", (MIA, [LATE, SENSITIVE]), (LEO, [FORGOT]))


def row(name: str, grade: str | None = None, *children: dict, code: str | None = None,
        credits: str | None = None, day: str | None = None) -> dict[str, Any]:
    """One row of `wilma gradebook` (wilma-client's GradebookEntry)."""
    return {"name": name, "code": code, "grade": grade, "credits": credits, "date": day, "children": list(children)}


MATHS = row("Matematiikka", "9",
            row("Matematiikka, perusopetus", None,
                row("Luvut ja laskutoimitukset", "9", code="MA_7.1", credits="1 vvt", day="2026-05-29"),
                row("Kesken", None, code="MA_8.1")))
ART = row("Kuvataide", None)  # nothing graded yet
SUPPORT = row("Erityisopetus", "S")
GRADEBOOK = {"students": [{"student": MIA, "gradebook": [MATHS, ART, SUPPORT]},
                          {"student": LEO, "gradebook": [row("Englanti", "8")]}]}
REPORT_CARD = {"id": "24719", "title": "Lukuvuositodistus 2025–2026", "path": "/!1001/printouts/24719.pdf"}
ABSENCES = {"id": "24720", "title": "Poissaoloraportti", "path": "/!1001/printouts/24720.pdf"}
PLAN = {"id": "24721", "title": "Oppimissuunnitelma", "path": "/!1001/printouts/24721.pdf"}
LEO_CARD = {"id": "24719", "title": "Lukuvuositodistus 2025–2026", "path": "/!2001/printouts/24719.pdf"}
PRINTOUTS = {"students": [{"student": MIA, "printouts": [REPORT_CARD, ABSENCES, PLAN]},
                          {"student": LEO, "printouts": [LEO_CARD]}]}


def session_saved(at: datetime) -> None:
    """The wilma CLI's sessions file with the Household's session, saved (signed in) at `at`."""
    v2, _ = keys_of(FIRST["url"], "huoltaja", "salasana-1")
    file = sessions_file()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({v2: {"state": "s", "savedAt": int(at.timestamp() * 1000), "by": "cli"}}))


@pytest.fixture
def wilma(harness):
    """A Hosted Household with one Wilma sign-in, whose Kids Mia and Leo Wilma knows, with its
    session saved half an hour ago, and the wilma CLI printing their grades and lesson notes."""
    harness.config["hosted"] = True
    one(harness)
    harness.config["wilma"]["signins"][0]["students"].append(
        {"student_number": LEO["studentNumber"], "name": LEO["name"]})
    harness.set_up_sources()
    fake = harness.source_fakes["wilma"]
    fake.answers = {("grades",): GRADES, ("notes",): NOTES, ("gradebook",): GRADEBOOK, ("printouts",): PRINTOUTS}
    session_saved(NOW - timedelta(minutes=30))
    return fake


def school_record(client: Client, **arguments: Any) -> dict[str, Any]:
    return client.answer("school_record", **arguments)


def refused(client: Client, **arguments: Any) -> str:
    answer = client.call("school_record", **arguments)
    assert answer["isError"] is True
    return answer["content"][0]["text"]


def by_kid(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {k["kid"]: k for k in result["kids"]}


# ── The tool

def test_a_hosted_household_s_agent_finds_school_record_reading_wilma_now(harness, client):
    harness.config["hosted"] = True

    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    tools = {t["name"]: t for t in answers[2]["result"]["tools"]}
    assert list(tools) == ["list_sources", "recent_messages", "brief", "refresh", "upcoming", "school_record", "open"]
    tool = tools["school_record"]
    assert tool["annotations"] == {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}
    assert set(tool["inputSchema"]["properties"]) == {"kid", "days"}
    assert tool["inputSchema"]["properties"]["days"]["default"] == 14
    for words in ("grade", "lesson notes", "absen", "Wilma", "gradebook", "report card", "printouts", "ref"):
        assert words in tool["description"], words
    assert "school_record" in answers["init"]["result"]["instructions"]


@pytest.mark.parametrize("household", ["local", "demo"])
def test_school_record_is_a_hosted_household_s_only(harness, client, household):
    """The local Agent Connector keeps ADR 0055; the Demo Household's answers come with #1256. The
    hosted service gives every Hosted Household the same instructions, the Demo Household's too."""
    if household == "demo":
        harness.config.update(hosted=True, demo=True)

    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                             {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                              "params": {"name": "school_record", "arguments": {}}})

    assert "school_record" not in [t["name"] for t in answers[2]["result"]["tools"]]
    assert answers[3]["result"]["isError"] is True
    if household == "local":
        assert "school_record" not in answers["init"]["result"]["instructions"]


# ── What it reads

def test_it_gives_each_kid_s_grades_and_lesson_notes_of_the_last_14_days_from_wilma_now(harness, client, wilma):
    archived = sorted(p.name for p in harness.archive_dir.glob("*")) if harness.archive_dir.exists() else []

    with time_machine.travel(NOW, tick=False):
        result = school_record(client)

    assert [args[:5] for args in wilma.ran] == [["grades", "--from", "2026-09-14", "--to", "2026-09-27"],
                                                ["notes", "--from", "2026-09-14", "--to", "2026-09-27"],
                                                ["gradebook"], ["printouts"]]
    assert result["as_of"] == "2026-09-27T21:00:00+03:00"
    assert (result["from"], result["to"], result["days"]) == ("2026-09-14", "2026-09-27", 14)
    kids = by_kid(result)
    assert list(kids) == ["Mia", "Leo"]
    # Graded exams only, newest first; the one long ago is out of the span.
    assert kids["Mia"]["grades"] == [{"date": "2026-09-24", "subject": "Matematiikka", "exam": "Kertolasku",
                                      "grade": "9", "teacher": "teacher A"}]
    assert [g["grade"] for g in kids["Leo"]["grades"]] == ["8½"]
    assert kids["Mia"]["lesson_notes"] == [{"date": "2026-09-25", "lesson": "08:15–09:00", "subject": "Matematiikka",
                                            "kind": "Myöhästyminen", "teacher": "teacher A",
                                            "note": "Tuli 10 minuuttia myöhässä."}]
    [forgot] = kids["Leo"]["lesson_notes"]
    assert forgot["kind"] == "Kotitehtävä tekemättä" and "note" not in forgot
    # Teachers as placeholders, and the sensitive note only counted.
    text = json.dumps(result, ensure_ascii=False)
    assert "Saarinen" not in text and "Mäkelä" not in text and "Kiusasi" not in text and "Liikunta" not in text
    assert result["held_back"][0] == {"source": "Wilma", "count": 1,
                                      "where": "Read them in Wilma itself, on its lesson notes (Tuntimerkinnät)."}
    assert any("held back" in n for n in result["notes"])
    assert any("placeholders" in n for n in result["notes"])
    # Nothing read is kept.
    after = sorted(p.name for p in harness.archive_dir.glob("*")) if harness.archive_dir.exists() else []
    assert after == archived


def test_one_kid_and_a_span_of_days(harness, client, wilma):
    with time_machine.travel(NOW, tick=False):
        result = school_record(client, kid="leo", days=7)

    assert [args[1:5] for args in wilma.ran[:2]] == [["--from", "2026-09-21", "--to", "2026-09-27"]] * 2
    assert [k["kid"] for k in result["kids"]] == ["Leo"]
    assert [r["name"] for r in result["kids"][0]["gradebook"]] == ["Englanti"]
    assert [p["title"] for p in result["kids"][0]["printouts"]] == ["Lukuvuositodistus 2025–2026"]
    assert result["held_back"] == []
    assert client.call("school_record", kid="Ville")["isError"] is True
    assert client.call("school_record", days=0)["isError"] is True


def test_it_gives_each_kid_s_gradebook_and_the_printouts_wilma_lists_each_with_a_ref(harness, client, wilma):
    with time_machine.travel(NOW, tick=False):
        result = school_record(client, days=1)

    kids = by_kid(result)
    # The whole gradebook, whatever the span: the rows with a grade and the rows above them; a
    # subject with nothing graded yet is left out.
    assert kids["Mia"]["gradebook"] == [
        {"name": "Matematiikka", "grade": "9", "children": [
            {"name": "Matematiikka, perusopetus", "children": [
                {"name": "Luvut ja laskutoimitukset", "code": "MA_7.1", "grade": "9", "credits": "1 vvt",
                 "date": "2026-05-29"}]}]}]
    assert kids["Leo"]["gradebook"] == [{"name": "Englanti", "grade": "8"}]
    # Printouts by title, each with a ref that is stable, holds neither Wilma's id nor the
    # student number, and differs per Kid for the same printout.
    mia, leo = kids["Mia"]["printouts"], kids["Leo"]["printouts"]
    assert [p["title"] for p in mia] == ["Lukuvuositodistus 2025–2026", "Poissaoloraportti"]
    assert set(mia[0]) == {"title", "ref"}
    refs = [p["ref"] for p in [*mia, *leo]]
    assert len(set(refs)) == 3 and all(r.startswith("p-") for r in refs)
    assert not any("24719" in r or "1001" in r for r in refs)
    with time_machine.travel(NOW + timedelta(minutes=1), tick=False):
        again = school_record(client)
    assert [p["ref"] for k in again["kids"] for p in k["printouts"]] == refs
    # A gradebook row or a printout that looks sensitive is held back and only counted.
    text = json.dumps(result, ensure_ascii=False)
    assert "Erityisopetus" not in text and "Oppimissuunnitelma" not in text
    assert {h["where"]: h["count"] for h in result["held_back"]} == {
        "Read them in Wilma itself, on its gradebook (Suoritukset).": 1,
        "Read them in Wilma itself, on its printouts (Tulosteet).": 1}
    assert any("gradebook" in n and "printouts" in n for n in result["notes"])
    assert "Lukuvuositodistus" not in client.stderr and "Matematiikka" not in client.stderr


def test_with_the_ai_filter_off_nothing_of_the_gradebook_or_printouts_is_held_back(harness, client, wilma):
    harness.config["ai_filter"] = {"enabled": False}

    with time_machine.travel(NOW, tick=False):
        result = school_record(client, kid="Mia")

    [mia] = result["kids"]
    assert [r["name"] for r in mia["gradebook"]] == ["Matematiikka", "Erityisopetus"]
    assert [p["title"] for p in mia["printouts"]][-1] == "Oppimissuunnitelma"


def test_a_gradebook_or_printouts_wilma_cant_give_leaves_the_rest_of_the_answer(harness, client, wilma):
    wilma.answers[("gradebook",)] = (1, {"status": "error", "code": "http_error", "message": "404 Not Found"})
    wilma.answers[("printouts",)] = (1, {"status": "error", "code": "http_error", "message": "404 Not Found"})

    with time_machine.travel(NOW, tick=False):
        result = school_record(client)

    kids = by_kid(result)
    assert kids["Mia"]["grades"] and kids["Mia"]["gradebook"] == [] and kids["Mia"]["printouts"] == []
    assert any("gradebook" in n and "printouts" in n and "couldn't be read" in n for n in result["notes"])


def test_a_wilma_that_cant_be_read_now_is_said_in_one_line(harness, client, wilma):
    wilma.answers[("grades",)] = (1, {"status": "error", "code": "login_failed", "message": "Wilma login failed"})

    with time_machine.travel(NOW, tick=False):
        said = refused(client)

    assert "\n" not in said and "Wilma" in said and "sign-in" in said


def test_nothing_it_read_is_in_the_log(harness, client, wilma):
    with time_machine.travel(NOW, tick=False):
        school_record(client)

    for words in ("Saarinen", "Kertolasku", "myöhässä", "Kiusasi", "Matematiikka"):
        assert words not in client.stderr


# ── The limits

def test_it_continues_the_saved_session_even_right_after_a_refresh_signed_in(harness, client, wilma):
    hosted_after_the_evening_run(harness)
    wilma.answers.update({("grades",): GRADES, ("notes",): NOTES})

    with time_machine.travel(NOW + timedelta(minutes=30), tick=False):
        refresh(client)
        session_saved(NOW + timedelta(minutes=30))
        wilma.ran.clear()
        school_record(client)

    assert [args[0] for args in wilma.ran] == ["grades", "notes", "gradebook", "printouts"]


def test_without_a_saved_session_it_signs_in_at_most_once_every_15_minutes(harness, client, wilma):
    sessions_file().unlink()

    with time_machine.travel(NOW, tick=False):
        school_record(client)  # signs in
    wilma.ran.clear()
    with time_machine.travel(NOW + timedelta(minutes=10), tick=False):
        said = refused(client)  # Wilma ended that session, and none is saved

    assert wilma.ran == []
    assert "sign in" in said and "21:15" in said
    with time_machine.travel(NOW + timedelta(minutes=15), tick=False):
        school_record(client)
    assert wilma.ran


def test_without_a_saved_session_it_waits_15_minutes_after_a_refresh(harness, client, wilma):
    hosted_after_the_evening_run(harness)
    wilma.answers.update({("grades",): GRADES, ("notes",): NOTES})
    with time_machine.travel(NOW + timedelta(minutes=30), tick=False):
        refresh(client)
    sessions_file().unlink(missing_ok=True)
    wilma.ran.clear()

    with time_machine.travel(NOW + timedelta(minutes=35), tick=False):
        said = refused(client)

    assert wilma.ran == [] and "21:45" in said


def test_the_21st_live_read_in_15_minutes_is_refused_until_the_first_is_15_minutes_old(harness, client, wilma):
    for minute in range(20):
        with time_machine.travel(NOW + timedelta(minutes=minute // 2), tick=False):
            school_record(client)
    wilma.ran.clear()

    with time_machine.travel(NOW + timedelta(minutes=10), tick=False):
        said = refused(client)

    assert wilma.ran == []
    assert "20" in said and "15 minutes" in said and "21:15" in said
    with time_machine.travel(NOW + timedelta(minutes=15), tick=False):
        school_record(client)
    assert wilma.ran


def test_none_while_the_evening_run_reads_wilma_and_it_doesnt_count(harness, client, wilma):
    cfg = Config.model_validate(harness.config)

    with time_machine.travel(NOW, tick=False):
        with run_lock.exclusive(cfg):
            said = refused(client)
        school_record(client)

    assert "evening run" in said and "21:05" in said
    assert [args[0] for args in wilma.ran] == ["grades", "notes", "gradebook", "printouts"]


def test_one_at_a_time(harness, client, wilma):
    cfg = Config.model_validate(harness.config)
    path = live_reads.lock_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)

    with time_machine.travel(NOW, tick=False), path.open("a") as other:
        assert run_lock.lock_file(other)
        said = refused(client)

    assert wilma.ran == []
    assert "another" in said and "21:01" in said
