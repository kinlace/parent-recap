"""The Agent Connector's `upcoming` (#1143), driven through main() by a test MCP client over stdio:
the events, exams, Changed School Hours and Action Items due in the next days, per Kid, gathered
from the archive as the Week Ahead gathers them (ADR 0053), through the AI filter for agents (ADR
0056). Each item has its date, Source and a stable ref; what a Brief that never reached the parents
told is left out; the same thing told on several evenings is listed once. NOW is Sunday 2026-09-27
21:00."""
from __future__ import annotations

import json
import re
from typing import Any

from conftest import GATEWAY_KEY, msg
from test_agent_connector import Client, client, text_of  # noqa: F401 (fixture)

from family_brief.agent_connector import reference

TEACHER = "Maija Laine"
EXAM = "exam:kilo:123"

# A week ago: a reply to the teacher due on Friday, a history exam the model found on Thursday, a
# to-do already past and one too far ahead for a week.
A_WEEK_AGO = {
    "generated_at": "2026-09-20T21:00:00",
    "messages": [msg("gmail", "801", "2026-09-20T09:00:00+03:00", "Retki ja historian koe.",
                     sender=f"Opettaja {TEACHER} <maija.laine@kilo.example.fi>", subject="Retki").to_dict()],
    "summary": {
        "per_kid": [{"kid": "Mia", "notices": [], "action_items": [
            {"what": f"Reply to {TEACHER} about the trip", "by": "2026-10-02", "refs": ["801"],
             "ref_sources": {"801": ["gmail"]}, "source": ["gmail"]},
            {"what": "Bring the library book", "by": "2026-09-22", "refs": ["801"]},
            {"what": "Sign up for the autumn camp", "by": "2026-10-20", "refs": ["801"]}]}],
        "calendar_events": [{"kid": "Mia", "title": "Historia exam", "start": "2026-10-01",
                             "refs": ["801"], "source": "gmail", "external_id": "801"}],
        "message_digest": "",
    },
    "calendar_created": [],
    "delivered": True,
}
# Never reached the parents: what it told is left out.
NOT_DELIVERED = {
    "generated_at": "2026-09-24T21:00:00", "messages": [],
    "summary": {"per_kid": [{"kid": "Leo", "notices": [], "action_items": [
        {"what": "Pay the class trip", "by": "2026-09-29"}]}], "message_digest": ""},
    "calendar_created": [], "delivered": False,
}
# Wilma's exam, as a Message and as the event the Brief listed; MyClub's training; a Held-back
# Message.
THREE_EVENINGS_AGO = {
    "generated_at": "2026-09-25T21:00:00",
    "messages": [
        msg("wilma", EXAM, "2026-09-25T17:00:00+03:00", "[2026-09-30 Wed · in 5 days]\nSubject: Matematiikka\nTime: 08:30",
            subject="Exam: Matematiikka – Kertolasku", chat="exams", kid="Mia Virtanen-Example",
            metadata={"wilma_kind": "exam", "exam_date": "2026-09-30", "student_number": "7731905"}).to_dict(),
        msg("gmail", "g-2", "2026-09-25T11:00:00+03:00", "Mian diagnoosi on liitteenä.",
            sender="Terveydenhoitaja Nieminen <nieminen@kilo.example.fi>", subject="Lausunto").to_dict(),
    ],
    "summary": {"per_kid": [], "message_digest": ""},
    "calendar_created": [
        {"title": "Koe: Matematiikka – Kertolasku", "start": "2026-09-30", "kid": "Mia",
         "source": "wilma", "external_id": f"{EXAM}:ab12cd34"},
        {"title": "Jalkapallotreenit", "start": "2026-09-29T17:30:00+03:00", "kid": "Leo",
         "source": "myclub", "external_id": "myclub-55", "location": "Kilo kenttä"},
    ],
    "delivered": True,
}
# Tonight: Monday's changed school hours from Wilma's timetable, and the model's piano concert,
# which names the coach who wrote.
TONIGHT = {
    "generated_at": "2026-09-27T21:00:00+03:00",
    "messages": [
        msg("wilma", "schedule:20260927", "2026-09-27T17:00:00+03:00", "[2026-09-28 Mon · tomorrow]",
            subject="Timetable for the next school day (from 2026-09-28)", chat="schedule",
            metadata={"wilma_kind": "schedule_next_school_day", "first_date": "2026-09-28",
                      "school_hours": [{"kid": "Mia", "date": "2026-09-28", "start": "08:15", "end": "12:00",
                                        "usual_start": "08:15", "usual_end": "14:00"}]}).to_dict(),
        msg("gmail", "g-1", "2026-09-27T10:00:00+03:00", "The concert is on Thursday at 18.",
            sender="Coach Mike Brown <mike.brown@kilofc.example.com>", subject="Concert").to_dict(),
    ],
    "summary": {"per_kid": [], "message_digest": "",
                "calendar_events": [{"kid": "Leo", "title": "Piano concert with Mike Brown",
                                     "start": "2026-10-01T18:00:00+03:00", "refs": ["g-1"],
                                     "source": "gmail", "external_id": "g-1"}]},
    "calendar_created": [],
    "delivered": True,
}


def archive(harness) -> None:
    for day, evening in (("2026-09-20", A_WEEK_AGO), ("2026-09-24", NOT_DELIVERED),
                         ("2026-09-25", THREE_EVENINGS_AGO), ("2026-09-27", TONIGHT)):
        harness.write_archive(day, evening)


def upcoming(client: Client, **arguments: Any) -> dict[str, Any]:
    answer = client.call("upcoming", **arguments)
    assert answer["isError"] is False, answer
    return answer["structuredContent"]


def kid_items(result: dict[str, Any], kid: str | None) -> list[dict[str, Any]]:
    return next(k["items"] for k in result["kids"] if k["kid"] == kid)


def test_the_agent_finds_upcoming_among_the_tools(client):
    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    tools = {t["name"]: t for t in answers[2]["result"]["tools"]}
    assert tools["upcoming"]["annotations"]["readOnlyHint"] is True
    assert set(tools["upcoming"]["inputSchema"]["properties"]) == {"days", "kid"}


def test_the_coming_week_per_kid_with_dates_sources_and_refs(harness, client):
    archive(harness)

    result = upcoming(client)

    assert (result["from"], result["to"], result["days"]) == ("2026-09-27", "2026-10-03", 7)
    assert [k["kid"] for k in result["kids"]] == ["Mia", "Leo"]
    mia = kid_items(result, "Mia")
    assert [(i["date"], i["kind"], i["source"]) for i in mia] == [
        ("2026-09-28", "school_hours", "Wilma"),
        ("2026-09-30", "exam", "Wilma"),         # the Message and the listed event, once
        ("2026-10-01", "event", "Gmail"),
        ("2026-10-02", "due", "Gmail"),
    ]
    hours, exam, history, reply = mia
    assert hours["text"] == "School 08:15–12:00 (normally 08:15–14:00)"
    assert hours["ref"] == reference("wilma", "schedule:20260927")
    assert "Matematiikka" in exam["text"] and exam["time"] == "08:30"
    assert exam["ref"] == reference("wilma", EXAM)  # its Message's, not the listed event's
    assert history["ref"] == reference("gmail", "801")  # the same ref recent_messages gives it
    assert re.fullmatch(r"Reply to teacher [A-Z] about the trip", reply["text"])
    leo = kid_items(result, "Leo")
    assert [(i["date"], i.get("time"), i["kind"], i["source"]) for i in leo] == [
        ("2026-09-29", "17:30", "event", "MyClub"),
        ("2026-10-01", "18:00", "event", "Gmail"),
    ]
    assert re.fullmatch(r"Piano concert with coach [A-Z]", leo[1]["text"])
    for kid in result["kids"]:
        for item in kid["items"]:
            assert set(item) >= {"ref", "kind", "date", "source", "text"}
            assert re.fullmatch(r"[mu]-[0-9a-f]{12}", item["ref"])
    assert result["as_of"] == "2026-09-27T21:00:00+03:00"


def test_past_far_and_undelivered_items_are_left_out(harness, client):
    archive(harness)

    seen = text_of(upcoming(client))

    for text in ("library book", "autumn camp", "Pay the class trip"):
        assert text not in seen


def test_a_to_do_a_later_evenings_message_settled_is_left_out(harness, client):
    archive(harness)
    (harness.archive_dir / "2026-09-26.settled.json").write_text(json.dumps(
        [{"kid": "Mia", "by": "2026-10-02", "what": [f"Reply to {TEACHER} about the trip"]}]))

    assert [i["kind"] for i in kid_items(upcoming(client), "Mia")] == ["school_hours", "exam", "event"]


def test_more_days_reach_further(harness, client):
    archive(harness)

    result = upcoming(client, days=30)

    assert "Sign up for the autumn camp" in text_of(result)
    assert result["to"] == "2026-10-26"


def test_the_refs_stay_the_same_from_one_call_to_the_next(harness, client):
    archive(harness)

    def refs(result: dict[str, Any]) -> list[str]:
        return [i["ref"] for k in result["kids"] for i in k["items"]]

    assert refs(upcoming(client)) == refs(upcoming(client))


def test_one_kid(harness, client):
    archive(harness)

    result = upcoming(client, kid="leo")

    assert [k["kid"] for k in result["kids"]] == ["Leo"]
    assert len(kid_items(result, "Leo")) == 2


def test_an_unknown_kid_or_a_bad_number_of_days_is_said_to_the_agent(harness, client):
    archive(harness)

    kid = client.call("upcoming", kid="Olli")
    days = client.call("upcoming", days=0)

    assert kid["isError"] and "Mia" in kid["content"][0]["text"]
    assert days["isError"]


def test_held_back_messages_are_counted_and_third_parties_masked(harness, client):
    archive(harness)

    result = upcoming(client)

    seen = text_of(result)
    for value in ("diagnoosi", "Lausunto", TEACHER, "Maija", "Mike", "Brown", "Nieminen", "7731905"):
        assert value not in seen
    assert [(h["source"], h["count"]) for h in result["held_back"]] == [("Gmail", 1)]
    assert any("held back" in note for note in result["notes"])


def test_with_the_manage_switch_on_or_the_filter_off_names_are_shown(harness, client):
    archive(harness)
    harness.config["ai_filter"] = {"agent_sees_names": True}
    names = text_of(upcoming(client))
    harness.config["ai_filter"] = {"enabled": False}
    off = upcoming(client)

    assert TEACHER in names and "Mike Brown" in names
    assert TEACHER in text_of(off) and off["held_back"] == []


def test_a_missing_archive_day_is_named(harness, client):
    archive(harness)

    result = upcoming(client)

    assert result["missing_days"] == ["2026-09-21", "2026-09-22", "2026-09-23", "2026-09-26"]


def test_before_the_first_evening_run_the_agent_is_told_there_is_nothing_yet(client):
    result = upcoming(client)

    assert result["kids"] == [] and result["as_of"] is None and result["missing_days"] == []
    assert any("hasn't archived" in note for note in result["notes"])


# ── Homework (#1252)


def homework(ext: str, kid: str, lesson: str, subject: str, text: str) -> dict[str, Any]:
    """A homework Message as the Wilma collector archives it: headed by its lesson's date."""
    return msg("wilma", ext, f"{lesson}T17:00:00+03:00",
               f"[{lesson} Fri · yesterday]\nSubject: {subject}\nTeacher: {TEACHER}\nHomework: {text}",
               sender=TEACHER, subject=f"Homework: {subject}", chat="homework", kid=kid,
               metadata={"wilma_kind": "homework", "raw_id": ext.rsplit(":", 1)[-1],
                         "student_number": "7731905", "lesson_date": lesson}).to_dict()


ENGLISH = "homework:kilo:aa11"   # Friday's, due when the Brief's Action Item for it says: Tuesday
MATHS = "homework:kilo:bb22"     # Leo's, due "torstaiksi": Thursday
ESSAY = "homework:kilo:cc33"     # due on the date it names, past a week
OLD = "homework:kilo:dd44"       # due last week
READING = "homework:kilo:ee55"   # Leo's Friday's, naming chapters only: due the next school day, Monday
# Saturday's evening: the homework the evening run read, and the Brief's Action Item for the
# English one, which is listed once, as homework, by the Action Item's day.
HOMEWORK_EVENING = {
    "generated_at": "2026-09-26T21:00:00",
    "messages": [
        homework(ENGLISH, "Mia Virtanen-Example", "2026-09-25", "Englanti", "Kirja s. 24–25, tehtävät 3 ja 4."),
        homework(MATHS, "Leo Virtanen-Example", "2026-09-24", "Matematiikka", "Tehtävät 5–7 torstaiksi."),
        homework(ESSAY, "Mia Virtanen-Example", "2026-09-25", "Äidinkieli", "Kirjoita essee, palautus 15.10."),
        homework(READING, "Leo Virtanen-Example", "2026-09-25", "Ympäristöoppi", "Lue kpl 12.1."),
    ],
    "summary": {"per_kid": [{"kid": "Mia", "notices": [], "action_items": [
        {"what": "English homework: book pp. 24–25, exercises 3 and 4", "by": "2026-09-29",
         "refs": [ENGLISH], "ref_sources": {ENGLISH: ["wilma"]}, "source": ["wilma"]}]}],
        "message_digest": ""},
    "calendar_created": [],
    "delivered": True,
}
OLD_EVENING = {
    "generated_at": "2026-09-18T21:00:00",
    "messages": [homework(OLD, "Mia Virtanen-Example", "2026-09-17", "Englanti", "Sanat kpl 3.")],
    "summary": {"per_kid": [], "message_digest": ""}, "calendar_created": [], "delivered": True,
}


def archive_with_homework(harness) -> None:
    archive(harness)
    harness.write_archive("2026-09-26", HOMEWORK_EVENING)
    harness.write_archive("2026-09-18", OLD_EVENING)


def homework_items(result: dict[str, Any], kid: str | None) -> list[dict[str, Any]]:
    return [i for i in kid_items(result, kid) if i["kind"] == "homework"]


def test_homework_is_listed_per_kid_by_its_due_date_with_its_subject_and_ref(harness, client):
    archive_with_homework(harness)

    result = upcoming(client)

    [english] = homework_items(result, "Mia")
    assert english == {"ref": reference("wilma", ENGLISH), "kind": "homework", "date": "2026-09-29",
                       "given": "2026-09-25", "source": "Wilma", "subject": "Englanti",
                       "text": "Kirja s. 24–25, tehtävät 3 ja 4."}
    reading, maths = homework_items(result, "Leo")
    assert (reading["date"], reading["subject"]) == ("2026-09-28", "Ympäristöoppi")  # chapters aren't dates
    assert (maths["date"], maths["subject"], maths["ref"]) == ("2026-10-01", "Matematiikka",
                                                               reference("wilma", MATHS))
    # The Brief's Action Item for the English homework isn't listed beside it.
    assert "English homework" not in text_of(result)
    # By date among the Kid's other items.
    assert [i["date"] for i in kid_items(result, "Mia")] == sorted(i["date"] for i in kid_items(result, "Mia"))
    assert any("homework" in note and "given" in note for note in result["notes"])


def test_homework_due_past_the_window_or_already_due_is_left_out(harness, client):
    archive_with_homework(harness)

    week = text_of(upcoming(client))
    month = upcoming(client, days=30)

    assert "essee" not in week and "Sanat" not in week
    [essay] = [i for i in homework_items(month, "Mia") if i["subject"] == "Äidinkieli"]
    assert essay["date"] == "2026-10-15"
    assert "Sanat" not in text_of(month)


def test_one_kid_s_homework(harness, client):
    archive_with_homework(harness)

    result = upcoming(client, kid="Leo")

    assert [k["kid"] for k in result["kids"]] == ["Leo"]
    assert [i["subject"] for i in homework_items(result, "Leo")] == ["Ympäristöoppi", "Matematiikka"]
    assert "Englanti" not in text_of(result)


def test_homework_reaches_a_hosted_household_s_agent_too_with_the_teacher_masked(harness, client):
    archive_with_homework(harness)
    harness.config["hosted"] = True

    result = upcoming(client)

    assert [i["subject"] for i in homework_items(result, "Mia")] == ["Englanti"]
    assert TEACHER not in text_of(result) and "7731905" not in text_of(result)


def test_the_description_mentions_homework(client):
    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    tool = next(t for t in answers[2]["result"]["tools"] if t["name"] == "upcoming")
    assert "homework" in tool["description"] and "läksyt" in tool["description"]
    assert "homework" in tool["description"].split("each with its kind")[1]


def test_no_secret_reaches_the_agent_or_the_log(harness, client):
    archive(harness)

    result = upcoming(client)

    assert GATEWAY_KEY not in text_of(result) and GATEWAY_KEY not in client.stderr
