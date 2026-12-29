"""An evening's archive when its day already has one (#1414): a second Brief on one day, as on the
day a Household signs up, adds to the first one's archive, so what later evenings read (the
Action Items to re-remind, the Week Ahead's items, the AI filter's people) has both. Each Message
and each point is there once, a Brief that reached nobody adds only its Messages, and a file that
can't be read never stops tonight's."""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from conftest import default_config, msg
from family_brief import agent_connector, week_ahead
from family_brief.actions import archive
from family_brief.brief import (ActionItem, Brief, Citations, Event, GroupDigest, KidSection, Notice, PersonalNote,
                                RunNotes, to_archive)
from family_brief.collectors.base import Message
from family_brief.config import Config

DAY = "2026-10-10"
TODAY = "2026-10-11"  # the evening after
SLIP = ActionItem("Sign the slip", by="2026-10-12", refs=["m-1"])
BOOTS = ActionItem("Bring boots", by="2026-10-12", refs=["m-2"])


@pytest.fixture
def cfg(tmp_path) -> Config:
    return Config.model_validate({**default_config(), "summary_language": "en", "archive": {"dir": str(tmp_path)}})


def message(ext_id: str, sender: str = "Opettaja Virtanen", **more) -> Message:
    return msg("wilma", ext_id, "2026-10-10T12:00:00+03:00", f"Text of {ext_id}", sender=sender,
               subject=f"Subject {ext_id}", **more)


def brief(*todos: ActionItem, notices: tuple[Notice, ...] = (), kid: str = "Mia", **more) -> Brief:
    return Brief(kids=[KidSection(kid, list(notices), list(todos))], **more)


def write(cfg: Config, messages: list[Message], of: Brief, *, notes: RunNotes | None = None,
          created: list[dict] | None = None, delivered: bool = True) -> dict:
    """Archives a Brief of DAY; returns what the day's file then has."""
    archive.write(cfg, DAY, messages, of, notes or RunNotes(), created or [], delivered)
    return raw(cfg)


def raw(cfg: Config) -> dict:
    return json.loads(path(cfg).read_text(encoding="utf-8"))


def path(cfg: Config) -> Path:
    return cfg.archive.resolved_dir() / f"{DAY}.raw.json"


def ids(data: dict) -> list[str]:
    return [m["external_id"] for m in data["messages"]]


def to_dos(cfg: Config) -> list[str]:
    """The Action Items the next evening's Brief is given to re-remind."""
    return [a.what for night in archive.recent_points(cfg, TODAY) for k in night.kids for a in k.action_items]


def test_both_briefs_points_are_there_the_next_evening(cfg):
    write(cfg, [message("m-1")], brief(SLIP, notices=(Notice("Photos on Friday", refs=["m-1"]),)))
    write(cfg, [message("m-2")], brief(BOOTS))

    [night] = archive.recent_points(cfg, TODAY)
    assert night.date == DAY
    [mia] = night.kids  # one section a Kid
    assert [n.text for n in mia.notices] == ["Photos on Friday"]
    assert [a.what for a in mia.action_items] == ["Sign the slip", "Bring boots"]
    assert archive.has_re_reminder([night], TODAY)


def test_a_third_brief_adds_to_both(cfg):
    write(cfg, [message("m-1")], brief(SLIP))
    write(cfg, [message("m-2")], brief(BOOTS))
    data = write(cfg, [message("m-3")], brief(ActionItem("Pay the trip", by="2026-10-14", refs=["m-3"]), kid="Leo"))

    assert to_dos(cfg) == ["Sign the slip", "Bring boots", "Pay the trip"]
    assert ids(data) == ["m-1", "m-2", "m-3"]


def test_the_people_of_both_briefs_messages_are_masked(cfg):
    write(cfg, [message("m-1", sender="Opettaja Virtanen")], brief(SLIP))
    write(cfg, [message("m-2", sender="Anna Laine")], brief(BOOTS))

    [points], [night] = archive.recent_points(cfg, TODAY), archive.earlier_nights(cfg, TODAY)
    assert points.third_parties == night.third_parties == ["Opettaja Virtanen", "Anna Laine"]


def test_the_week_ahead_reads_both_briefs(cfg):
    trip = Event(title="Trip", start="2026-10-14", refs=["m-1"], external_id="m-1", source="wilma")
    play = Event(title="School play", start="2026-10-15", refs=["m-2"], external_id="m-2", source="wilma")
    write(cfg, [message("m-1")], brief(SLIP, events=[trip]))
    write(cfg, [message("m-2")], brief(BOOTS, events=[play]))

    [night] = archive.earlier_nights(cfg, TODAY)
    assert [e.title for e in night.brief.events] == ["School play", "Trip"]  # the newest first
    assert [a.what for k in night.brief.kids for a in k.action_items] == ["Sign the slip", "Bring boots"]


@pytest.mark.parametrize("second_on", [DAY, TODAY])  # on one day as on two evenings
def test_an_event_the_second_brief_gives_a_time_is_coming_up_with_it(cfg, second_on):
    for day, ref, start in ((DAY, "m-1", "2026-10-14"), (second_on, "m-2", "2026-10-14T08:15:00+03:00")):
        trip = Event(title="Class trip", start=start, kid="Mia", refs=[ref], external_id=ref, source="wilma")
        archive.write(cfg, day, [message(ref)], brief(events=[trip]), RunNotes(), [
            {"title": "Class trip", "start": start, "kid": "Mia", "source": "wilma", "external_id": ref}])

    week = week_ahead.household_items(cfg, [date(2026, 10, 14)], [], Brief(), [],
                                      archive.earlier_nights(cfg, "2026-10-12"))
    assert [(i.text, i.time) for i in week] == [("Class trip", "08:15")]
    noon = datetime(2026, 10, 12, 12, tzinfo=ZoneInfo("Europe/Helsinki"))
    [mia] = agent_connector.upcoming(cfg, noon)["kids"]
    assert [(i["text"], i.get("time")) for i in mia["items"]] == [("Class trip", "08:15")]


@pytest.mark.parametrize("line", [{"text": "", "held_back": True}, {"text": "Hei"}])
def test_personal_notes_about_two_messages_both_stay(cfg, line):
    # The program's own lines: one held back has no words, and two subjects can be the same (#1226).
    for ref, sender in (("m-1", "Nurse Aalto"), ("m-2", "Curator Berg")):
        data = write(cfg, [message(ref)], Brief(personal=[
            PersonalNote("Mia", refs=[ref], sender=sender, source="wilma", by_program=True, **line)]))

    assert [n["sender"] for n in data["summary"]["personal_notes"]] == ["Nurse Aalto", "Curator Berg"]
    text = path(cfg).with_name(f"{DAY}.md").read_text(encoding="utf-8")
    assert "Nurse Aalto" in text and "Curator Berg" in text


# ── A Brief that reached nobody

def test_an_undelivered_second_brief_leaves_the_firsts_points_and_adds_only_its_messages(cfg):
    write(cfg, [message("m-1")], brief(SLIP, digest="First"))
    data = write(cfg, [message("m-2")], brief(BOOTS, digest="Second"), delivered=False)

    assert data["delivered"] is True
    assert to_dos(cfg) == ["Sign the slip"]  # the boots are told with their Message the next evening
    assert ids(data) == ["m-1", "m-2"]
    assert data["summary"]["message_digest"] == "First"


def test_an_undelivered_first_briefs_points_dont_count_once_the_second_is_delivered(cfg):
    # Its Messages came round again, all but that of a Source that failed the second time.
    write(cfg, [message("m-1"), message("m-2")], brief(SLIP, BOOTS), delivered=False)
    data = write(cfg, [message("m-1")], brief(SLIP))

    assert data["delivered"] is True
    assert to_dos(cfg) == ["Sign the slip"]
    assert sorted(ids(data)) == ["m-1", "m-2"]


def test_two_undelivered_briefs_leave_the_day_undelivered(cfg):
    write(cfg, [message("m-1")], brief(SLIP), delivered=False)
    data = write(cfg, [message("m-1"), message("m-2")], brief(SLIP, BOOTS), delivered=False)

    assert data["delivered"] is False
    assert to_dos(cfg) == []
    assert ids(data) == ["m-1", "m-2"]


def test_a_first_brief_without_messages_keeps_its_digest_after_one_that_reached_nobody(cfg):
    write(cfg, [], brief(ActionItem("Return the book", by="2026-10-12", refs=["m-0"]), digest="First"))
    write(cfg, [message("m-1")], brief(SLIP, digest="Second"), delivered=False)
    data = write(cfg, [message("m-1")], brief(SLIP, digest="Third"))

    assert data["summary"]["message_digest"] == "First\n\nThird"
    assert to_dos(cfg) == ["Return the book", "Sign the slip"]


# ── The same Messages told again, as after a run stopped between its archive and its state

def test_the_same_brief_again_changes_nothing_but_its_time(cfg):
    of = brief(SLIP, notices=(Notice("Photos on Friday", refs=["m-1"]),), digest="**Mia**\n- Photos",
               groups=[GroupDigest("3B parents", "Talk about the trip")],
               personal=[PersonalNote("Mia", "She did well", refs=["m-1"], sender="Virtanen", source="wilma")],
               events=[Event(title="Trip", start="2026-10-14", refs=["m-1"], external_id="m-1", source="wilma")])
    created = [{"title": "Trip", "start": "2026-10-14", "kid": "Mia", "source": "wilma", "external_id": "m-1"}]
    first = write(cfg, [message("m-1")], of, created=created)
    text = path(cfg).with_name(f"{DAY}.md").read_text(encoding="utf-8")

    again = write(cfg, [message("m-1")], of, created=created)

    assert {**again, "generated_at": None} == {**first, "generated_at": None}
    assert path(cfg).with_name(f"{DAY}.md").read_text(encoding="utf-8") == text


def test_a_message_told_again_in_other_words_gives_its_points_once(cfg):
    write(cfg, [message("m-1")], brief(SLIP, digest="Sign it", groups=[GroupDigest("3B parents", "The trip")]))
    data = write(cfg, [message("m-1"), message("m-2")],
                 brief(ActionItem("Sign the permission slip", by="2026-10-12", refs=["m-1"]), BOOTS,
                       digest="Sign it, and boots", groups=[GroupDigest("3B parents", "Trip talk")]))

    assert to_dos(cfg) == ["Sign the permission slip", "Bring boots"]
    assert data["summary"]["message_digest"] == "Sign it, and boots"
    assert [g["text"] for g in data["summary"]["group_digests"]] == ["Trip talk"]


def test_a_message_told_again_loses_no_action_item_the_second_telling_left_out(cfg):
    pay = ActionItem("Pay the trip", by="2026-10-12", refs=["m-1"])
    write(cfg, [message("m-1")], brief(SLIP, pay, ActionItem("Order photos", by="2026-10-20", refs=["m-1"])))
    write(cfg, [message("m-1")], brief(ActionItem("Sign the permission slip", by="2026-10-12", refs=["m-1"])))

    assert to_dos(cfg) == ["Sign the slip", "Pay the trip", "Order photos"]


def test_a_retelling_the_model_failed_on_keeps_the_first_briefs_words(cfg):
    write(cfg, [message("m-1")], brief(SLIP, digest="Sign it"))
    data = write(cfg, [message("m-1")], Brief(digest="The raw list"), notes=RunNotes(error="busy"))

    assert to_dos(cfg) == ["Sign the slip"]
    assert data["summary"]["message_digest"] == "Sign it\n\nThe raw list"


# ── What a person and the run's checks read

def test_the_markdown_has_both_briefs_and_all_their_messages(cfg):
    write(cfg, [message("m-1")], brief(SLIP, digest="First of the day"),
          created=[{"title": "Trip", "start": "2026-10-14", "kid": "Mia"}])
    write(cfg, [message("m-2")], brief(BOOTS, digest="And the evening's"),
          created=[{"title": "Play", "start": "2026-10-15", "kid": "Mia"}])

    text = path(cfg).with_name(f"{DAY}.md").read_text(encoding="utf-8")
    for once in (f"· {DAY}", "First of the day", "And the evening's", "### Mia", "Sign the slip", "Bring boots",
                 "**Trip**", "**Play**", "Subject m-1", "Subject m-2"):
        assert text.count(once) == 1, once


def test_the_run_notes_are_those_of_both(cfg):
    write(cfg, [message("m-1")], brief(SLIP), notes=RunNotes(
        coverage={"wilma": {"count": 1, "error": None}, "myclub": {"count": 0, "error": None}}, held_back=["m-1"],
        citations=Citations(entries=1)))
    summary = write(cfg, [message("m-2")], brief(BOOTS), notes=RunNotes(
        coverage={"wilma": {"count": 2, "error": None}}, held_back=["m-2"], incomplete=True,
        citations=Citations(entries=2, unverified=1)))["summary"]

    assert summary["_held_back"] == ["m-1", "m-2"]
    assert summary["_coverage"] == {"wilma": {"count": 2, "error": None}, "myclub": {"count": 0, "error": None}}
    assert summary["_citations"] == {"entries": 3, "unverified": 1, "legacy": 0}
    assert summary["_incomplete"] is True


# ── Held-back Messages on a Hosted Household (ADR 0057)

@pytest.mark.parametrize("delivered", [True, False])
def test_a_hosted_household_keeps_neither_briefs_held_back_text(cfg, delivered):
    cfg = cfg.model_copy(update={"hosted": True})
    write(cfg, [message("m-1"), message("m-3")], brief(BOOTS), notes=RunNotes(held_back=["m-1"]))
    data = write(cfg, [message("m-2")], Brief(), notes=RunNotes(held_back=["m-2"]), delivered=delivered)

    text = path(cfg).read_text(encoding="utf-8")
    assert "Text of m-1" not in text and "Text of m-2" not in text and "Text of m-3" in text
    assert data["summary"]["_held_back"] == ["m-1", "m-2"]
    assert {m["external_id"]: m["metadata"].get("held_back") for m in data["messages"]} == \
        {"m-1": True, "m-3": None, "m-2": True}
    before = path(cfg).read_bytes()
    assert archive.strip_held_back(cfg) == 0 and path(cfg).read_bytes() == before


def test_held_back_text_an_older_version_kept_earlier_that_day_is_still_stripped(cfg):
    cfg = cfg.model_copy(update={"hosted": True})
    path(cfg).write_text(json.dumps({  # whole, as before #1133
        "messages": [message("m-1").to_dict()], "summary": {"per_kid": [], "_held_back": ["m-1"]},
        "calendar_created": [], "delivered": False}))
    write(cfg, [message("m-2")], brief(BOOTS))

    assert archive.strip_held_back(cfg) == 1
    assert "Text of m-1" not in path(cfg).read_text(encoding="utf-8")


# ── The day's earlier file isn't as this version writes it

def test_an_older_versions_file_is_added_to(cfg):
    path(cfg).write_text(json.dumps({  # from before `delivered`, the zone and the Brief's language
        "generated_at": f"{DAY}T15:00:00", "messages": [message("m-1").to_dict()], "calendar_created": [],
        "summary": {"per_kid": [{"kid": "Mia", "notices": [], "action_items": [
            {"what": "Sign the slip", "by": "2026-10-12"}]}], "calendar_events": [], "message_digest_cn": "摘要"}}))
    data = write(cfg, [message("m-2")], brief(BOOTS, digest="Evening"))

    assert to_dos(cfg) == ["Sign the slip", "Bring boots"]
    assert data["summary"]["message_digest"] == "摘要\n\nEvening"


@pytest.mark.parametrize("damaged", [b"", b'{"messages": [', b"[]", b"null", b"\xff\xfe\x00"])
def test_a_damaged_earlier_file_doesnt_stop_tonights(cfg, damaged):
    path(cfg).write_bytes(damaged)
    data = write(cfg, [message("m-2")], brief(BOOTS))

    assert to_dos(cfg) == ["Bring boots"] and ids(data) == ["m-2"]


@pytest.mark.parametrize("delivered", [True, False])
def test_half_a_character_in_the_earlier_file_doesnt_stop_tonights(cfg, delivered):
    garbled = {**message("m-1").to_dict(), "subject": "Trip \ud83d"}
    path(cfg).write_text(json.dumps({"messages": [garbled], "summary": to_archive(brief(SLIP), RunNotes()),
                                     "calendar_created": [], "delivered": delivered}))
    data = write(cfg, [message("m-2")], brief(BOOTS))

    assert ids(data) == ["m-1", "m-2"] and data["messages"][0]["subject"] == "Trip ?"
    assert to_dos(cfg) == (["Sign the slip"] if delivered else []) + ["Bring boots"]


def test_an_earlier_file_that_cant_be_opened_doesnt_stop_tonights(cfg, monkeypatch):
    write(cfg, [message("m-1")], brief(SLIP))
    read = Path.read_text
    with monkeypatch.context() as mp:
        def refused(p: Path, *a, **k) -> str:
            if p == path(cfg):
                raise PermissionError(13, "Permission denied")
            return read(p, *a, **k)
        mp.setattr(Path, "read_text", refused)
        archive.write(cfg, DAY, [message("m-2")], brief(BOOTS), RunNotes(), [], True)

    assert to_dos(cfg) == ["Bring boots"]


def test_what_can_be_read_of_a_partly_garbled_file_is_kept(cfg):
    path(cfg).write_text(json.dumps({
        "messages": ["none", {"source": "wilma"}, message("m-1").to_dict()], "calendar_created": [{"title": "Gym"}, "x"],
        "summary": {**to_archive(brief(SLIP), RunNotes()), "_held_back": "m-1", "_coverage": []}}))
    data = write(cfg, [message("m-2")], brief(BOOTS))

    assert to_dos(cfg) == ["Sign the slip", "Bring boots"]
    assert ids(data) == ["m-1", "m-2"] and data["calendar_created"] == []


def test_a_write_cut_off_leaves_the_days_earlier_brief_whole(cfg, monkeypatch):
    write(cfg, [message("m-1")], brief(SLIP))
    before = path(cfg).read_bytes()
    whole = Path.write_text

    def cut_off(p: Path, text: str, *a, **k) -> int:
        whole(p, text[:len(text) // 2], *a, **k)
        raise OSError("disk full")
    with monkeypatch.context() as mp:
        mp.setattr(Path, "write_text", cut_off)
        with pytest.raises(OSError, match="disk full"):
            archive.write(cfg, DAY, [message("m-2")], brief(BOOTS), RunNotes(), [], True)

    assert path(cfg).read_bytes() == before
    assert not list(path(cfg).parent.glob("*.partial"))
