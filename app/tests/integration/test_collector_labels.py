"""Labels the Sources add to Messages are model input, so they are English whatever the Brief's
language; the summarize prompt explains them (see summarize._build_prompt). Also when a Wilma exam
is told, and the calendar event it is every evening (ADR 0040), and that the timetable is told
only on the evening before its school day (#1051)."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
import time_machine

from conftest import NOW
from family_brief.collectors import wilma
from family_brief.config import Config
from family_brief.state import State


def _timetable(cli, day):
    cli.set_up()
    cli.answers[("schedule", "list")] = {"students": [
        {"student": {"name": "Virtanen Aino"}, "lessons": [
            {"date": day, "start": "08:15", "end": "09:45", "subject": "Liikunta", "room": "ulkokenttä"}]}]}


@time_machine.travel(NOW, tick=False)
def test_wilma_timetable_is_headed_with_its_date(sources):
    _timetable(sources.fakes["wilma"], "2026-09-28")

    [msg] = wilma.collect(Config.model_validate(sources.config), State(sources.home / "state.json"), []).messages

    assert msg.subject == "Timetable for the next school day (from 2026-09-28)"
    assert msg.body.splitlines()[:3] == [
        "[2026-09-28 Mon · tomorrow]", "— Virtanen Aino —", "  08:15–09:45  Liikunta  @ ulkokenttä"]


@pytest.mark.parametrize("evening, told", [
    ("Friday", False),
    ("Saturday", False),
    ("Sunday", True),
])
def test_mondays_timetable_comes_only_on_sunday_evening(sources, evening, told):
    """#1051: Friday's and Saturday's Briefs say nothing about Monday's lessons; Sunday's does."""
    _timetable(sources.fakes["wilma"], "2026-09-28")
    night = NOW - timedelta(days={"Friday": 2, "Saturday": 1, "Sunday": 0}[evening])

    with time_machine.travel(night, tick=False):
        messages = wilma.collect(Config.model_validate(sources.config), State(sources.home / "state.json"), []).messages

    assert [m.metadata["first_date"] for m in messages] == (["2026-09-28"] if told else [])


@pytest.mark.parametrize("days_before, told", [(4, False), (2, False), (1, True)])
def test_after_a_holiday_the_timetable_comes_on_the_evening_before_school_starts_again(sources, days_before, told):
    """#1051: no school until Thursday: the timetable waits for Wednesday evening."""
    _timetable(sources.fakes["wilma"], "2026-10-01")
    night = datetime(2026, 10, 1, 21, 0, tzinfo=NOW.tzinfo) - timedelta(days=days_before)

    with time_machine.travel(night, tick=False):
        messages = wilma.collect(Config.model_validate(sources.config), State(sources.home / "state.json"), []).messages

    assert [m.metadata["first_date"] for m in messages] == (["2026-10-01"] if told else [])


EXAM = {"examId": 1027029, "date": "2026-09-29", "name": "Murtoluvut", "subject": "Matematiikka",
        "topic": "Koealue jakso 3: s. 62-103", "teacher": "Mattila Olli", "time": None}


def _exams(cli, *exams):
    cli.answers[("exams",)] = {"students": [
        {"student": {"studentNumber": "1001", "name": "Virtanen Aino"}, "exams": list(exams)}]}


def _collect(sources):
    """One evening's Wilma Messages, with what it told kept, as a run keeps it."""
    state = State(sources.home / "state.json")
    messages = wilma.collect(Config.model_validate(sources.config), state, []).messages
    state.save()
    return messages


def test_a_wilma_exam_in_the_next_four_weeks_reaches_the_brief_with_what_to_study(sources):
    """#5, #773: an upcoming exam's date, subject, name and topic, headed like the timetable."""
    cli = sources.fakes["wilma"]
    cli.set_up()
    _exams(cli, EXAM, {**EXAM, "examId": 2, "date": "2026-10-26"})  # the second, beyond four weeks

    with time_machine.travel(NOW, tick=False):  # a Sunday evening
        [msg] = [m for m in _collect(sources) if m.chat_name == "exams"]

    assert msg.subject == "Exam: Matematiikka – Murtoluvut"
    assert msg.kid_hint == "Virtanen Aino"
    assert msg.body.splitlines() == [
        "[2026-09-29 Tue · day after tomorrow]", "Subject: Matematiikka", "Exam: Murtoluvut",
        "What to study: Koealue jakso 3: s. 62-103", "Teacher: Mattila Olli"]


def test_a_wilma_exam_comes_again_only_the_evening_before_it(sources):
    cli = sources.fakes["wilma"]
    cli.set_up()
    _exams(cli, EXAM)
    exams = lambda: [m for m in _collect(sources) if m.chat_name == "exams"]  # noqa: E731

    with time_machine.travel(NOW, tick=False):
        assert len(exams()) == 1
    with time_machine.travel(NOW + timedelta(hours=1), tick=False):
        assert exams() == []  # once told, not again the same evening
    with time_machine.travel(NOW + timedelta(days=1), tick=False):  # Monday: Tuesday's exam
        [reminder] = exams()
        assert reminder.body.splitlines()[0] == "[2026-09-29 Tue · tomorrow]"
        assert "Reminder" in reminder.body.splitlines()[-1]
        assert exams() == []


def test_a_wilma_exam_four_weeks_ahead_is_told_the_first_evening_and_again_the_evening_before(sources):
    """#773: as soon as the teacher adds it, not only within the coming week."""
    cli = sources.fakes["wilma"]
    cli.set_up()
    _exams(cli, {**EXAM, "date": "2026-10-23"})  # a Friday, 26 days ahead
    exams = lambda: [m for m in _collect(sources) if m.chat_name == "exams"]  # noqa: E731

    with time_machine.travel(NOW, tick=False):
        [first] = exams()
    assert first.body.splitlines()[0] == "[2026-10-23 Fri · in 26 days]"
    for days in (1, 7, 24):
        with time_machine.travel(NOW + timedelta(days=days), tick=False):
            assert exams() == []
    with time_machine.travel(NOW + timedelta(days=25), tick=False):  # Thursday evening
        [reminder] = exams()
    assert reminder.metadata["reminder"]


def _events(sources):
    """One evening's Wilma calendar events."""
    state = State(sources.home / "state.json")
    events = wilma.collect(Config.model_validate(sources.config), state, []).events
    state.save()
    return events


@time_machine.travel(NOW, tick=False)
def test_each_upcoming_wilma_exam_is_an_all_day_calendar_event_for_its_kid(sources):
    """#773: every exam in Wilma's exam list within four weeks goes into the calendar by itself,
    each evening, so the .ics takes it the first evening it is seen, as Eepos's events."""
    cli = sources.fakes["wilma"]
    cli.set_up()
    cli.answers[("exams",)] = {"students": [
        {"student": {"studentNumber": "1001", "name": "Virtanen Mia"}, "exams": [
            EXAM, {**EXAM, "examId": 2, "date": "2026-10-23", "topic": None},
            {**EXAM, "examId": 3, "date": "2026-10-26"}]},  # beyond four weeks
        {"student": {"studentNumber": "1002", "name": "Virtanen Leo"}, "exams": [
            {**EXAM, "examId": 4, "subject": "Englanti", "name": "", "time": "08:30"}]}]}

    maths, later, english = _events(sources)

    assert (maths.source, maths.title, maths.kid, maths.description) == \
        ("wilma", "Koe: Matematiikka – Murtoluvut", "Mia", "Koealue jakso 3: s. 62-103")
    assert maths.all_day and maths.start.date().isoformat() == "2026-09-29" and maths.end is None
    assert (later.start.date().isoformat(), later.description) == ("2026-10-23", "")
    # One with a start time is at that time, in the Household's zone.
    assert (english.title, english.kid, english.all_day) == ("Koe: Englanti", "Leo", False)
    assert english.start.isoformat() == "2026-09-29T08:30:00+03:00"
    # Every evening, not only the first: the .ics leaves out those it already took.
    assert len(_events(sources)) == 3


@time_machine.travel(NOW, tick=False)
def test_a_moved_wilma_exam_keeps_its_id(sources):
    """#773: a calendar knows the exam by its id, not its date, so the moved one replaces it."""
    cli = sources.fakes["wilma"]
    cli.set_up()
    _exams(cli, EXAM)
    [before] = _events(sources)
    _exams(cli, {**EXAM, "date": "2026-10-01"})
    [after] = _events(sources)

    assert after.same_when_moved and after.external_id == before.external_id
    assert after.start != before.start


NOTE = {"date": "2026-09-25", "start": "09:00", "end": "09:45", "subject": "Englanti",
        "typeLabel": "Selvittämätön poissaolo", "teacher": "Korhonen Liisa", "note": ""}


def _notes(cli, *notes):
    cli.answers[("notes",)] = {"from": "2026-09-25", "to": "2026-09-27", "students": [
        {"student": {"studentNumber": "1001", "name": "Virtanen Aino"}, "notes": list(notes)}]}


def test_a_wilma_lesson_note_reaches_the_brief_headed_with_its_lesson(sources):
    """#697: a lesson note's date, lesson, subject, kind, teacher and words, under its Kid."""
    cli = sources.fakes["wilma"]
    cli.set_up()
    _notes(cli, {**NOTE, "typeLabel": "Unohtanut kirjan", "note": "Kirja jäi kotiin."},
           {**NOTE, "date": "2026-09-20"})  # the second, older than the lookback

    with time_machine.travel(NOW, tick=False):  # a Sunday evening
        [msg] = [m for m in _collect(sources) if m.chat_name == "notes"]

    assert msg.subject == "Lesson note: Englanti – Unohtanut kirjan"
    assert (msg.kid_hint, msg.sender) == ("Virtanen Aino", "Korhonen Liisa")
    assert msg.metadata["wilma_kind"] == "note"
    assert msg.body.splitlines() == [
        "[2026-09-25 Fri · 2 days ago]", "Lesson: 09:00–09:45", "Subject: Englanti",
        "Kind: Unohtanut kirjan", "Teacher: Korhonen Liisa", "Note: Kirja jäi kotiin."]
    assert ["notes", "--from", "2026-09-25", "--to", "2026-09-27"] in [r[:5] for r in cli.ran]


def test_a_wilma_lesson_note_without_text_points_to_wilma(sources):
    cli = sources.fakes["wilma"]
    cli.set_up()
    _notes(cli, NOTE)

    with time_machine.travel(NOW, tick=False):
        [msg] = [m for m in _collect(sources) if m.chat_name == "notes"]

    assert msg.body.splitlines()[-1] == "Note: (no text in Wilma; the note is on Wilma's attendance page)"


def test_a_wilma_lesson_note_recorded_the_next_day_reaches_the_next_brief_once(sources):
    """A teacher records Friday's lesson on Saturday: Friday evening's Brief can't have it,
    Saturday's has it, and Sunday's, which still reads Friday, doesn't repeat it."""
    cli = sources.fakes["wilma"]
    cli.set_up()
    notes = lambda: [m for m in _collect(sources) if m.chat_name == "notes"]  # noqa: E731

    _notes(cli)
    with time_machine.travel(NOW - timedelta(days=2), tick=False):  # Friday evening
        assert notes() == []
    _notes(cli, NOTE)
    with time_machine.travel(NOW - timedelta(days=1), tick=False):  # Saturday evening
        [msg] = notes()
        assert msg.body.splitlines()[0] == "[2026-09-25 Fri · yesterday]"
    with time_machine.travel(NOW, tick=False):  # Sunday evening
        assert notes() == []
    _notes(cli, NOTE, {**NOTE, "start": "10:00", "end": "10:45"})  # a second lesson's absence
    with time_machine.travel(NOW, tick=False):
        [msg] = notes()
        assert "Lesson: 10:00–10:45" in msg.body


# wilma-client's HomeworkItem: the homework a teacher entered for the lesson on `date`.
HOMEWORK = {"date": "2026-09-25", "subject": "Englanti", "subjectCode": "EN", "teacher": "Korhonen Liisa",
            "teacherCode": "KOR", "homework": "Kirja s. 24–25, tehtävät 3 ja 4."}


def _homework(cli, *items):
    cli.answers[("homework",)] = {"students": [
        {"student": {"studentNumber": "1001", "name": "Virtanen Aino"}, "homework": list(items)}]}


def test_wilma_homework_reaches_the_brief_headed_with_its_lesson(sources):
    """#5: homework from the last school days, under its Kid, with its subject and words."""
    cli = sources.fakes["wilma"]
    cli.set_up()
    _homework(cli, HOMEWORK, {**HOMEWORK, "date": "2026-09-20"},  # older than the lookback
              {**HOMEWORK, "date": "2026-09-24", "homework": " "})  # no words: nothing to do

    with time_machine.travel(NOW, tick=False):  # a Sunday evening
        [msg] = [m for m in _collect(sources) if m.chat_name == "homework"]

    assert msg.subject == "Homework: Englanti"
    assert (msg.kid_hint, msg.sender) == ("Virtanen Aino", "Korhonen Liisa")
    assert msg.metadata["wilma_kind"] == "homework"
    assert msg.body.splitlines() == [
        "[2026-09-25 Fri · 2 days ago]", "Subject: Englanti", "Teacher: Korhonen Liisa",
        "Homework: Kirja s. 24–25, tehtävät 3 ja 4."]
    assert ["homework", "--limit", "30"] in [r[:3] for r in cli.ran]


def test_a_friday_lesson_s_note_and_homework_recorded_on_monday_reach_monday_s_brief(sources):
    """#5: Monday evening reads back to Friday, the previous school day, not only two days."""
    cli = sources.fakes["wilma"]
    cli.set_up()
    _notes(cli, NOTE)  # Friday 25 Sep
    _homework(cli, HOMEWORK)

    with time_machine.travel(NOW + timedelta(days=1), tick=False):  # Monday evening
        told = [m for m in _collect(sources) if m.chat_name in ("notes", "homework")]

    assert [m.body.splitlines()[0] for m in told] == ["[2026-09-25 Fri · 3 days ago]"] * 2
    assert ["notes", "--from", "2026-09-25", "--to", "2026-09-28"] in [r[:5] for r in cli.ran]


def test_wilma_homework_sent_on_an_earlier_night_is_not_sent_again(sources):
    cli = sources.fakes["wilma"]
    cli.set_up()
    homework = lambda: [m for m in _collect(sources) if m.chat_name == "homework"]  # noqa: E731

    _homework(cli, HOMEWORK)
    with time_machine.travel(NOW - timedelta(days=1), tick=False):  # Saturday evening
        assert len(homework()) == 1
    _homework(cli, HOMEWORK, {**HOMEWORK, "subject": "Matematiikka", "homework": "s. 40"})
    with time_machine.travel(NOW, tick=False):  # Sunday evening: only the new one
        [msg] = homework()
    assert msg.subject == "Homework: Matematiikka"
