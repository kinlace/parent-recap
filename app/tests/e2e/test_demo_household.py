"""The Demo Household (#1155, ADR 0058): its evening job, `parent-recap run` on its config, writes
its fixture archive dated from today instead of running the evening run, reading no Source,
calling no model and sending nothing; and for whatever day that is, the Agent Connector's four
tools answer from it, through the same test MCP client over stdio as test_agent_connector.py:
recent messages, upcoming exams and events, a Brief, and the Sources it is made of. Each gives how
fresh its data is as the same evening, with its zone, and refresh's not_refreshed says why each
Source isn't read (#1222). Its Live Reads, school_record and open, answer from the same made-up
data, dated from the day they are asked, and never run the wilma CLI (#1256)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import time_machine

from test_agent_connector import Client, client, text_of  # noqa: F401 (fixture)

from family_brief.agent_connector import reference
from family_brief.agent_grants import DEMO_ADDRESS
from family_brief.demo import hosted

ZONE = ZoneInfo("Europe/Helsinki")
# A Sunday, a Friday, a Monday at a month's turn, New Year's Eve, a leap day and a day of
# daylight saving time's end, each just after the job's time.
DAYS = ["2026-09-27", "2026-10-02", "2026-11-30", "2026-12-31", "2028-02-29", "2026-10-25"]


def run_job(harness, day: str) -> datetime:
    """The Demo Household's evening job on `day`, at its time; then noon that day."""
    harness.config = hosted.config()
    at = datetime.fromisoformat(f"{day}T00:05:00").replace(tzinfo=ZONE)
    with time_machine.travel(at, tick=False):
        assert harness.cli("run") == 0
    return at.replace(hour=12)


@pytest.mark.parametrize("day", DAYS)
def test_for_any_today_the_four_tools_answer_from_its_archive(harness, client, day):
    noon = run_job(harness, day)

    with time_machine.travel(noon, tick=False):
        sources = client.sources()
        recent = client.recent()
        upcoming = client.answer("upcoming")
        brief = client.answer("brief")
        refreshed = client.answer("refresh")

    today = noon.date()
    # refresh reads no Source for it, and says so (ADR 0060).
    assert refreshed["refreshed"] == [] and refreshed["messages"] == []
    assert any("Demo Household" in note for note in refreshed["notes"])
    # Its Sources, read just now, and none can be read again: it is hosted.
    assert [(s["name"], s["refreshable"]) for s in sources["sources"]] == [("MyClub", False), ("Wilma", False)]
    assert "no_data_yet" not in sources
    # Recent messages, from the teachers and the class, with the one held back only counted.
    assert recent["messages"], recent
    assert {m["source"] for m in recent["messages"]} == {"Wilma"}
    assert any(m["kid"] == "Emma" for m in recent["messages"]) and any(m["kid"] == "Leo" for m in recent["messages"])
    assert [(h["source"], h["count"]) for h in recent["held_back"]] == [("Wilma", 1)]
    assert "therapy" not in text_of(recent)
    assert recent["missing_days"] == []
    # Upcoming: each Kid's exam in the coming week and their MyClub events.
    items = {k["kid"]: k["items"] for k in upcoming["kids"]}
    assert set(items) >= {"Emma", "Leo"}
    for kid in ("Emma", "Leo"):
        kinds = {(i["kind"], i["source"]) for i in items[kid]}
        assert ("exam", "Wilma") in kinds and ("event", "MyClub") in kinds, items[kid]
        for item in items[kid]:
            assert today <= datetime.fromisoformat(item["date"]).date() <= today + timedelta(days=6)
    assert upcoming["missing_days"] == []
    # The Brief of last evening, in English.
    assert brief["date"] == (today - timedelta(days=1)).isoformat()
    assert "Science Centre" in brief["text"]
    assert [(h["source"], h["count"]) for h in brief["held_back"]] == [("Wilma", 1)]


def test_every_answer_says_how_fresh_its_data_is_alike(harness, client):
    # #1222: its job runs at 00:05, but its newest evening is last night's at 21:00.
    noon = run_job(harness, "2026-12-13")

    with time_machine.travel(noon, tick=False):
        sources = client.sources()
        recent = client.recent()
        upcoming = client.answer("upcoming")
        brief = client.answer("brief")
        refreshed = client.answer("refresh")
        wilma = client.call("refresh", source="Wilma")

    evening = "2026-12-12T21:00:00+02:00"
    assert sources["as_of"] == recent["as_of"] == upcoming["as_of"] == brief["as_of"] == evening
    assert {s["last_read"] for s in sources["sources"]} == {evening}
    assert refreshed["as_of"] == noon.isoformat() and refreshed["since"] == evening
    # Nothing is read again, and not_refreshed says why for each of its Sources, as its notes say.
    assert refreshed["refreshed"] == []
    assert sorted(n["source"] for n in refreshed["not_refreshed"]) == ["MyClub", "Wilma"]
    for n in refreshed["not_refreshed"]:
        assert "Demo Household" in n["why"] and "2026-12-12 21:00" in n["why"], n
    assert any("not_refreshed says why" in note for note in refreshed["notes"])
    assert wilma["isError"] is True and "Demo Household" in text_of(wilma)


def test_its_job_reads_no_source_calls_no_model_and_sends_nothing(harness):
    run_job(harness, "2026-09-27")

    assert harness.model_calls == [] and harness.sent == [] and harness.reports == []
    # A week of evenings, the last one yesterday's.
    assert sorted(p.name for p in harness.archive_dir.glob("*.raw.json")) == \
        [f"2026-09-{d}.raw.json" for d in range(20, 27)]


@pytest.mark.parametrize("flag", ["--dry-run", "--preview"])
def test_a_dry_run_writes_nothing(harness, flag):
    harness.config = hosted.config()
    assert harness.cli("run", flag) == 0
    assert not harness.archive_dir.exists() or not any(harness.archive_dir.glob("*.raw.json"))
    assert not harness.state_path.exists()


def test_each_day_its_archive_is_written_again_and_older_evenings_go(harness):
    run_job(harness, "2026-09-27")
    run_job(harness, "2026-10-05")

    week = [f"2026-{d}" for d in ("09-28", "09-29", "09-30", "10-01", "10-02", "10-03", "10-04")]
    assert sorted(p.name for p in harness.archive_dir.glob("2026-*")) == \
        sorted([f"{d}.raw.json" for d in week] + [f"{d}.md" for d in week])


def test_its_config_is_a_hosted_household_with_no_source_and_the_demo_address(harness):
    config = hosted.config()

    assert config["hosted"] is True and config["demo"] is True
    assert config["email"]["to"] == [{"address": DEMO_ADDRESS, "language": "en"}]
    assert config["wilma"]["enabled"] is False and config["whatsapp"]["enabled"] is False
    assert all(not k.get("myclub_ical_url") for k in config["kids"])
    # Its archive is all in English: no Finnish word of week.yaml's.
    text = json.dumps(hosted.evenings(datetime(2026, 9, 27, 0, 5, tzinfo=ZONE), "Europe/Helsinki"))
    for finnish in ("Hei", "huoltajat", "Opettaja", "koulu"):
        assert finnish not in text


# ── Its Live Reads (#1256): made up as its archive, and no Wilma read

# The made-up teachers, whom every answer gives as placeholders.
TEACHERS = ("Sarah Hill", "Tom Baker")


def wilma_ran(harness) -> list[list[str]]:
    return harness.source_fakes["wilma"].ran


def test_its_agent_gets_school_record_and_open(harness, client):
    run_job(harness, "2026-12-14")

    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    assert [t["name"] for t in answers[2]["result"]["tools"]][-2:] == ["school_record", "open"]
    assert "school_record" in answers["init"]["result"]["instructions"]


@pytest.mark.parametrize("day", DAYS)
def test_school_record_gives_each_kid_s_made_up_record_for_any_today(harness, client, day):
    noon = run_job(harness, day)

    with time_machine.travel(noon, tick=False):
        record = client.answer("school_record")

    today = noon.date()
    assert record["as_of"] == noon.isoformat() and record["to"] == today.isoformat()
    kids = {k["kid"]: k for k in record["kids"]}
    assert list(kids) == ["Emma", "Leo"]
    for kid in kids.values():
        assert kid["grades"] and kid["lesson_notes"] and kid["gradebook"] and kid["printouts"], kid
        for item in [*kid["grades"], *kid["lesson_notes"]]:
            assert today - timedelta(days=13) <= datetime.fromisoformat(item["date"]).date() <= today
            assert item["teacher"] not in TEACHERS
        for note in kid["lesson_notes"]:
            assert datetime.fromisoformat(note["date"]).weekday() < 5  # lessons are on weekdays
        assert all(p["ref"].startswith("p-") for p in kid["printouts"])
    assert {g["subject"] for g in kids["Emma"]["grades"]} >= {"Mathematics"}
    # A gradebook row without a grade is left out, one with a grade below it kept.
    assert "Visual arts" not in [r["name"] for r in kids["Emma"]["gradebook"]]
    maths = next(r for r in kids["Emma"]["gradebook"] if r["name"] == "Mathematics")
    assert maths["grade"] == "9" and maths["children"]
    # The lesson note about special education is held back and only counted.
    assert [(h["source"], h["count"]) for h in record["held_back"]] == [("Wilma", 1)]
    assert "special education" not in text_of(record).casefold()
    for name in TEACHERS:
        assert name not in text_of(record)
    assert any("Demo Household" in note for note in record["notes"])
    assert wilma_ran(harness) == []


def test_school_record_for_one_kid_and_fewer_days(harness, client):
    noon = run_job(harness, "2026-12-16")

    with time_machine.travel(noon, tick=False):
        leo = client.answer("school_record", kid="Leo", days=1)

    assert [k["kid"] for k in leo["kids"]] == ["Leo"]
    assert leo["kids"][0]["grades"] == [] and leo["kids"][0]["lesson_notes"] == []
    assert leo["kids"][0]["gradebook"] and leo["kids"][0]["printouts"]  # the whole gradebook, whatever the days
    assert wilma_ran(harness) == []


def test_open_gives_a_printout_by_its_school_record_ref(harness, client):
    noon = run_job(harness, "2026-12-14")

    with time_machine.travel(noon, tick=False):
        record = client.answer("school_record")
        card = next(p for k in record["kids"] if k["kid"] == "Emma" for p in k["printouts"])
        printout = client.answer("open", ref=card["ref"])
        again = client.answer("school_record")

    assert printout["opened"] is True and printout["kind"] == "printout" and printout["kid"] == "Emma"
    assert printout["title"] == card["title"]
    assert "Mathematics" in printout["text"] and "Maple Hill School" in printout["text"]
    assert any("Demo Household" in note for note in printout["notes"])
    # Each ref is the same in every answer.
    assert [p["ref"] for k in again["kids"] for p in k["printouts"]] == \
        [p["ref"] for k in record["kids"] for p in k["printouts"]]
    assert wilma_ran(harness) == []


def test_open_gives_a_news_item_whole_with_its_attachment_and_the_attachment_by_its_ref(harness, client):
    noon = run_job(harness, "2026-12-14")
    news_ref = reference("wilma", "demo-outdoor-day")

    with time_machine.travel(noon, tick=False):
        news = client.answer("open", ref=news_ref)
        letter = client.answer("open", ref=news["attachments"][0]["ref"])

    assert news["opened"] is True and news["kind"] == "news" and "outdoor day" in news["text"]
    assert news["attachments"] == [{"name": "Outdoor day plan.txt", "ref": f"{news_ref}/1"}]
    assert letter["opened"] is True and letter["kind"] == "attachment"
    assert letter["news_item"] == {"ref": news_ref, "subject": "Outdoor day for all classes"}
    assert "water bottle" in letter["text"] and "{en:" not in letter["text"]
    assert any("Demo Household" in note for note in letter["notes"])
    assert wilma_ran(harness) == []


def test_open_gives_a_message_from_its_archive_and_holds_the_sensitive_one_back(harness, client):
    noon = run_job(harness, "2026-12-14")

    with time_machine.travel(noon, tick=False):
        trip = client.answer("open", ref=reference("wilma", "demo-field-trip"))
        held = client.answer("open", ref=reference("wilma", "demo-held-back"))

    assert trip["opened"] is True and trip["kid"] == "Emma" and "Science Centre" in trip["text"]
    assert "Sarah" not in text_of(trip)
    assert held["opened"] is False and [(h["source"], h["count"]) for h in held["held_back"]] == [("Wilma", 1)]
    assert "therapy" not in text_of(held)
    assert wilma_ran(harness) == []


@pytest.mark.parametrize("ref", ["m-0123456789ab", "m-0123456789ab/1", "p-0123456789ab", "attachment-9"])
def test_a_ref_it_hasn_t_is_said_plainly_without_reading_wilma(harness, client, ref):
    noon = run_job(harness, "2026-12-14")
    if ref == "attachment-9":
        ref = f"{reference('wilma', 'demo-outdoor-day')}/9"

    with time_machine.travel(noon, tick=False):
        answer = client.call("open", ref=ref)

    assert answer["isError"] is True and "\n" not in text_of(answer)
    assert wilma_ran(harness) == []


def test_its_live_reads_are_made_up_in_english_too(harness):
    noon = datetime(2026, 12, 14, 12, 0, tzinfo=ZONE)
    record = hosted.school_record(noon, "Europe/Helsinki")

    text = json.dumps([record.grades, record.notes, record.gradebook, record.printouts])
    for finnish in ("Hei", "huoltajat", "Opettaja", "koulu", "Matematiikka"):
        assert finnish not in text
