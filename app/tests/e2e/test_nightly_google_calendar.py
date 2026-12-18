"""The nightly `parent-recap run` in Google Calendar mode, end to end. Assertions are only on what
leaves the system: the email (text, HTML, attachments), the model command line, and persisted state."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import time_machine

from conftest import NOW, TZ, msg, myclub_event, without_unread_note

from family_brief import sources
from family_brief.gateway import GatewayError
from family_brief.collectors.base import CalendarEvent, Collected
from nights import archived_summary, caught_up_last_night, normal_night


# ── Google Calendar mode

def test_google_mode_writes_events_and_links_them(harness):
    normal_night(harness)
    harness.config["google_calendar"] = {"mode": "google", "invite_attendees": ["partner@example.com"]}
    harness.calendar.existing = [{"id": "x1", "summary": "Mia dentist",
                                  "start": {"dateTime": "2026-09-29T08:00:00+03:00"},
                                  "end": {"dateTime": "2026-09-29T09:00:00+03:00"}}]
    harness.authorize_google_calendar()

    assert harness.run() == 0

    # Two model events plus the MyClub match, each inviting the partner.
    titles = [e["summary"] for e in harness.calendar.inserted]
    assert titles == ["3B 远足 Nuuksio", "钢琴课（改期）", "⚽ FC Kilo P2017 vs HJK"]
    assert all(e["attendees"] == [{"email": "partner@example.com"}] for e in harness.calendar.inserted)
    assert harness.calendar.inserted[0]["start"] == {"dateTime": "2026-10-01T09:00:00+03:00",
                                                     "timeZone": "Europe/Helsinki"}
    assert harness.model_payload()["upcoming_calendar_events"][0]["summary"] == "Kid A dentist"

    [email] = harness.sent
    assert email.attachments == []
    assert '<a href="https://calendar.google.com/event?eid=gev1">3B 远足 Nuuksio</a>' in email.html
    assert sorted(v["google_event_id"] for v in harness.state()["created_event_hashes"].values()) \
        == ["gev1", "gev2", "gev3"]


def test_a_parents_own_appointment_reaches_the_ai_as_a_busy_block(harness):
    google_mode(harness)
    harness.calendar.existing = [
        {"id": "p1", "summary": "Dr. Salo, back pain", "location": "Kilo Health Centre",
         "start": {"dateTime": "2026-09-29T08:00:00+03:00"},
         "end": {"dateTime": "2026-09-29T09:00:00+03:00"}},
        {"id": "p2", "summary": "Work trip Tampere", "location": "Tampere",
         "start": {"date": "2026-10-01"}, "end": {"date": "2026-10-03"}},
    ]

    assert harness.run() == 0

    snapshot = harness.model_payload()["upcoming_calendar_events"]
    assert [{k: v for k, v in e.items() if k != "id"} for e in snapshot] == [
        {"summary": "busy", "start": "2026-09-29T08:00:00+03:00", "end": "2026-09-29T09:00:00+03:00"},
        {"summary": "busy", "start": "2026-10-01", "end": "2026-10-03"},
    ]
    sent = harness.model_prompt() + harness.model_calls[-1].system_prompt
    for private in ("Salo", "back pain", "Kilo Health Centre", "Work trip", "Tampere"):
        assert private not in sent


def test_an_event_naming_a_kid_keeps_its_title_and_location(harness):
    google_mode(harness)
    harness.calendar.existing = [
        {"id": "k1", "summary": "MIA swimming", "location": "Leppävaara pool",
         "start": {"dateTime": "2026-09-29T17:00:00+03:00"},
         "end": {"dateTime": "2026-09-29T18:00:00+03:00"}},
        {"id": "k2", "summary": "小狮 理发", "location": "Kilo barber",  # Leo's alias
         "start": {"dateTime": "2026-09-30T15:00:00+03:00"},
         "end": {"dateTime": "2026-09-30T15:30:00+03:00"}},
    ]

    assert harness.run() == 0

    assert harness.model_payload()["upcoming_calendar_events"] == [
        {"id": "k1", "summary": "Kid A swimming", "start": "2026-09-29T17:00:00+03:00",
         "end": "2026-09-29T18:00:00+03:00", "location": "Leppävaara pool"},
        {"id": "k2", "summary": "Kid B 理发", "start": "2026-09-30T15:00:00+03:00",
         "end": "2026-09-30T15:30:00+03:00", "location": "Kilo barber"},
    ]


def test_events_parent_recap_added_keep_their_title_and_location(harness):
    google_mode(harness)

    def added(source: str) -> dict:
        return {"private": {"family_brief": "1", "family_brief_hash": f"h-{source}",
                            "source": source, "external_id": f"{source}-1", "kid": "Mia"}}

    harness.calendar.existing = [
        {"id": "fb1", "summary": "3B 远足 Nuuksio", "location": "Nuuksio",
         "start": {"dateTime": "2026-10-01T09:00:00+03:00"},
         "end": {"dateTime": "2026-10-01T14:00:00+03:00"}, "extendedProperties": added("gmail")},
        {"id": "fb2", "summary": "⚽ FC Kilo P2017 training", "location": "Leppävaara field",
         "start": {"dateTime": "2026-10-02T17:00:00+03:00"},
         "end": {"dateTime": "2026-10-02T18:30:00+03:00"}, "extendedProperties": added("myclub")},
    ]

    assert harness.run() == 0

    assert harness.model_payload()["upcoming_calendar_events"] == [
        {"id": "fb1", "summary": "3B 远足 Nuuksio", "start": "2026-10-01T09:00:00+03:00",
         "end": "2026-10-01T14:00:00+03:00", "location": "Nuuksio", "kid": "Kid A", "added_by_parent_recap": True},
        {"id": "fb2", "summary": "⚽ FC Kilo P2017 training", "start": "2026-10-02T17:00:00+03:00",
         "end": "2026-10-02T18:30:00+03:00", "location": "Leppävaara field", "kid": "Kid A",
         "added_by_parent_recap": True},
    ]
    # Only then is the model told it can move or cancel them (ADR 0064).
    assert "cancelled_calendar_events" in harness.model_calls[-1].system_prompt


def test_the_model_sees_the_events_parent_recap_added_weeks_ahead(harness):
    # On 1.10. a weekly letter said Wednesday 28.10. is a short day, and the Brief added it. On
    # 8.10. the next letter says it again: the model must see the event three weeks off, or it adds
    # a second one (#1285). A parent's own event as far off stays out, as before.
    google_mode(harness)
    short_day = {"id": "fb1", "summary": "Short school day (ends 12:00)",
                 "start": {"date": "2026-10-28"}, "end": {"date": "2026-10-29"},
                 "extendedProperties": {"private": {"family_brief": "1", "family_brief_hash": "h-1",
                                                    "source": "wilma", "external_id": "w-1", "kid": "Mia"}}}
    harness.calendar.existing = [
        {"id": "p1", "summary": "busy-tomorrow", "start": {"dateTime": "2026-10-09T08:00:00+03:00"},
         "end": {"dateTime": "2026-10-09T09:00:00+03:00"}},
        {"id": "p2", "summary": "Work trip", "start": {"date": "2026-10-28"}, "end": {"date": "2026-10-29"}},
        short_day,
        {**short_day, "id": "fb2", "start": {"date": "2026-11-20"}, "end": {"date": "2026-11-21"}},
    ]
    harness.sources["gmail"] = [msg("gmail", "1401", "2026-10-08T09:00:00+03:00",
                                    "Ke 28.10. lyhyt päivä, koulu päättyy klo 12.00.",
                                    sender="opettaja@kilo.example.fi", subject="Viikkoviesti vko 41")]

    with time_machine.travel(datetime(2026, 10, 8, 21, 0, tzinfo=ZoneInfo(TZ)), tick=False):
        assert harness.run() == 0

    snapshot = harness.model_payload()["upcoming_calendar_events"]
    assert [(e["summary"], e["start"]) for e in snapshot] == [
        ("busy", "2026-10-09T08:00:00+03:00"), ("Short school day (ends 12:00)", "2026-10-28")]
    assert snapshot[1]["added_by_parent_recap"] is True


def test_the_model_is_told_how_to_move_an_event_only_when_parent_recap_added_one(harness):
    google_mode(harness)
    harness.calendar.existing = [{"id": "k1", "summary": "MIA swimming",
                                  "start": {"dateTime": "2026-09-29T17:00:00+03:00"},
                                  "end": {"dateTime": "2026-09-29T18:00:00+03:00"}}]

    assert harness.run() == 0

    assert "added_by_parent_recap" not in harness.model_prompt()
    assert "cancelled_calendar_events" not in harness.model_calls[-1].system_prompt


# ── An event Parent Recap added, moved or cancelled (ADR 0064)

WRITTEN = "Bus leaves 8.30.\n\n[Parent Recap • gmail • Mia]"


def _trip_added(event_id: str = "fb1", description: str = WRITTEN) -> dict:
    """The trip as Parent Recap wrote it on an earlier evening, at 8:30, with its description as
    `description` has it now (a parent may have changed it)."""
    return {"id": event_id, "summary": "3B retki Nuuksio", "location": "Nuuksio", "description": description,
            "start": {"dateTime": "2026-10-01T08:30:00+03:00"},
            "end": {"dateTime": "2026-10-01T14:00:00+03:00"},
            "attendees": [{"email": "partner@example.com"}],
            "extendedProperties": {"private": {
                "family_brief": "1", "family_brief_hash": "h-old", "source": "gmail", "external_id": "0901",
                "kid": "Mia", "family_brief_description": hashlib.sha1(WRITTEN.encode()).hexdigest()[:20]}}}


def _moved_trip(harness, **change) -> None:
    """Tonight's model moves the trip to 9:00, as the 1101 Message says, with `change` on its event."""
    trip = harness.model_reply["calendar_events"][0]
    assert trip["refs"] == ["1101"]
    trip.update(start="2026-10-01T09:00:00", end="2026-10-01T14:00:00", **change)


def test_a_moved_event_parent_recap_added_is_moved_not_added_twice(harness):
    google_mode(harness)
    harness.calendar.existing = [_trip_added()]
    _moved_trip(harness, replaces="fb1")

    assert harness.run() == 0

    [trip] = harness.calendar.existing
    assert trip["start"] == {"dateTime": "2026-10-01T09:00:00+03:00", "timeZone": "Europe/Helsinki"}
    assert trip["summary"] == harness.model_reply["calendar_events"][0]["title"]
    assert trip["attendees"] == [{"email": "partner@example.com"}]  # its invitations stay
    private = trip["extendedProperties"]["private"]
    assert (private["family_brief"], private["external_id"]) == ("1", "1101")
    assert [e["summary"] for e in harness.calendar.inserted] == ["钢琴课（改期）", "⚽ FC Kilo P2017 vs HJK"]
    # Listed in the Brief at its new time, and kept so a rerun doesn't write it again.
    [email] = harness.sent
    assert "3B 远足 Nuuksio" in email.html
    assert "fb1" in {v["google_event_id"] for v in harness.state()["created_event_hashes"].values()}
    assert archived_summary(harness)["calendar_events"][0]["replaces"] == "fb1"

    harness.calendar.existing.clear()
    assert harness.run() == 0
    assert len(harness.calendar.inserted) == 2


def test_an_all_day_event_moved_to_a_time_keeps_only_the_time(harness):
    google_mode(harness)
    trip = _trip_added()
    trip.update(start={"date": "2026-10-01"}, end={"date": "2026-10-02"})
    harness.calendar.existing = [trip]
    _moved_trip(harness, replaces="fb1")

    assert harness.run() == 0

    assert harness.calendar.existing[0]["start"] == {"dateTime": "2026-10-01T09:00:00+03:00",
                                                     "timeZone": "Europe/Helsinki"}
    assert harness.calendar.existing[0]["end"] == {"dateTime": "2026-10-01T14:00:00+03:00",
                                                   "timeZone": "Europe/Helsinki"}


def test_an_event_parent_recap_did_not_add_is_never_moved(harness):
    google_mode(harness)
    own = {"id": "k1", "summary": "MIA trip", "start": {"dateTime": "2026-10-01T08:30:00+03:00"},
           "end": {"dateTime": "2026-10-01T14:00:00+03:00"}}
    harness.calendar.existing = [dict(own)]
    _moved_trip(harness, replaces="k1")

    assert harness.run() == 0

    assert harness.calendar.existing == [own]
    assert harness.calendar.inserted[0]["start"]["dateTime"] == "2026-10-01T09:00:00+03:00"


def test_a_moved_event_gone_from_the_calendar_is_added_instead(harness):
    google_mode(harness)
    harness.calendar.existing = [_trip_added()]
    _moved_trip(harness, replaces="fb1")
    real_list = harness.calendar.list

    def list_then_delete(**kw):  # a parent deletes it while the model writes
        call = real_list(**kw)
        if "privateExtendedProperty" in kw:
            return call
        items = call.execute()["items"][:]
        harness.calendar.existing.clear()
        return type(call)(lambda: {"items": items})

    harness.calendar.list = list_then_delete

    assert harness.run() == 0

    assert harness.calendar.inserted[0]["start"]["dateTime"] == "2026-10-01T09:00:00+03:00"
    assert len(harness.calendar.inserted) == 3
    # The move failed, so the Brief says the old event may still be there (#1316).
    assert LEFT in harness.sent[0].text


def test_a_cancelled_event_parent_recap_added_is_removed(harness):
    google_mode(harness)
    own = {"id": "k1", "summary": "MIA trip", "start": {"dateTime": "2026-10-02T08:30:00+03:00"},
           "end": {"dateTime": "2026-10-02T14:00:00+03:00"}}
    harness.calendar.existing = [_trip_added("fb1"), dict(own)]
    harness.model_reply["calendar_events"].pop(0)
    harness.model_reply["cancelled_calendar_events"] = [
        {"id": "fb1", "kid": "Mia", "refs": ["1101"]},
        {"id": "k1", "kid": "Mia", "refs": ["1101"]},       # not Parent Recap's
        {"id": "fb1", "kid": "Mia", "refs": ["1101"]},       # twice
    ]

    assert harness.run() == 0

    assert harness.calendar.deleted == ["fb1"]
    assert harness.calendar.existing == [own]
    assert archived_summary(harness)["cancelled_calendar_events"] == [
        {"id": "fb1", "kid": "Mia", "refs": ["1101"], "ref_sources": {"1101": ["gmail"]}}]
    assert "may still be in" not in harness.sent[0].text


def test_a_cancellation_citing_no_message_tonight_removes_nothing(harness):
    google_mode(harness)
    harness.calendar.existing = [_trip_added()]
    harness.model_reply["cancelled_calendar_events"] = [{"id": "fb1", "refs": ["fb1"]}]

    assert harness.run() == 0

    assert harness.calendar.deleted == []


def test_a_dry_run_moves_and_removes_nothing(harness):
    google_mode(harness)
    harness.calendar.existing = [_trip_added("fb1"), _trip_added("fb2")]
    _moved_trip(harness, replaces="fb1")
    harness.model_reply["cancelled_calendar_events"] = [{"id": "fb2", "refs": ["1101"]}]

    assert harness.run("--dry-run") == 0

    assert harness.calendar.deleted == []
    assert harness.calendar.existing[0]["start"]["dateTime"] == "2026-10-01T08:30:00+03:00"


# ── Guards on moving and cancelling (#1316)

LEFT = "Parent Recap 没有改动它之前加入的这些事件，日历里可能还是原来的样子：3B retki Nuuksio (10月1日 周四 08:30)。请在日历里核对。"


def test_a_move_writes_a_new_description_only_over_the_one_parent_recap_wrote(harness):
    google_mode(harness)
    harness.calendar.existing = [_trip_added("fb1"), _trip_added("fb2", "Bus leaves 8.30. Bring 20 € cash!")]
    harness.calendar.existing[1]["start"]["dateTime"] = "2026-10-02T08:30:00+03:00"
    harness.calendar.existing[1]["extendedProperties"]["private"]["family_brief_uid"] = "exam-uid"
    _moved_trip(harness, replaces="fb1")
    second = {**harness.model_reply["calendar_events"][0], "start": "2026-10-02T09:00:00", "replaces": "fb2"}
    harness.model_reply["calendar_events"].append(second)

    assert harness.run() == 0

    untouched, edited = harness.calendar.existing
    assert untouched["start"]["dateTime"] == edited["start"]["dateTime"].replace("02T", "01T") \
        == "2026-10-01T09:00:00+03:00"
    assert "Bus leaves 8.30" not in untouched["description"]
    assert edited["description"] == "Bus leaves 8.30. Bring 20 € cash!"  # the parent's, kept
    assert edited["summary"] == second["title"]
    # A moved exam's uid goes, so the exam path never finds this event again (ADR 0040).
    assert edited["extendedProperties"]["private"]["family_brief_uid"] == ""

    # Moved once more: the parent's description is still theirs.
    harness.model_reply["calendar_events"] = [{**second, "start": "2026-10-02T10:00:00", "refs": ["1101"]}]
    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert harness.run() == 0
    assert harness.calendar.existing[1]["description"] == "Bus leaves 8.30. Bring 20 € cash!"


def test_another_kids_event_is_not_moved_and_the_brief_says_it_stays(harness):
    google_mode(harness)
    swimming = _trip_added()
    swimming["extendedProperties"]["private"]["kid"] = "Leo"
    harness.calendar.existing = [swimming]
    _moved_trip(harness, replaces="fb1")  # Mia's trip, as the model wrote it

    assert harness.run() == 0

    assert harness.calendar.existing[0]["start"]["dateTime"] == "2026-10-01T08:30:00+03:00"
    assert harness.calendar.inserted[0]["start"]["dateTime"] == "2026-10-01T09:00:00+03:00"
    [email] = harness.sent
    assert LEFT in email.text and LEFT in email.html


def test_a_cancelled_event_a_parent_changed_is_left_and_the_brief_says_so(harness):
    google_mode(harness)
    harness.calendar.existing = [_trip_added(description="Bus leaves 8.30. Bring 20 € cash!")]
    harness.model_reply["cancelled_calendar_events"] = [{"id": "fb1", "kid": "Mia", "refs": ["1101"]}]

    assert harness.run() == 0

    assert harness.calendar.deleted == []
    assert LEFT in harness.sent[0].text


def test_a_failed_removal_is_told_in_the_brief(harness):
    google_mode(harness)
    harness.calendar.existing = [_trip_added()]
    harness.calendar.delete_error = RuntimeError("HttpError 503: backendError")
    harness.model_reply["cancelled_calendar_events"] = [{"id": "fb1", "kid": "Mia", "refs": ["1101"]}]

    assert harness.run() == 0

    assert len(harness.calendar.existing) == 1
    assert LEFT in harness.sent[0].text


def test_when_google_fails_and_events_go_as_ics_no_event_is_removed(harness):
    google_mode(harness, error=RuntimeError("HttpError 503: backendError"))
    harness.calendar.existing = [_trip_added()]
    harness.model_reply["cancelled_calendar_events"] = [{"id": "fb1", "kid": "Mia", "refs": ["1101"]}]

    assert harness.run() == 0

    assert harness.calendar.deleted == [] and len(harness.calendar.existing) == 1
    [email] = harness.sent
    assert {mime for *_, mime in email.attachments} == {"application/ics"}
    assert LEFT in email.text


def test_with_kids_masked_the_ids_of_a_move_and_a_cancellation_go_back_unchanged(harness):
    # A Google id is base32hex, so it can hold a Kid's name; the mask must leave it alone.
    google_mode(harness)
    harness.config["ai_filter"] = {"mask_kids": True}
    trip, other = _trip_added("mia0leo1"), _trip_added("leo2mia")
    other["start"]["dateTime"] = "2026-10-02T08:30:00+03:00"
    harness.calendar.existing = [trip, other]
    _moved_trip(harness, replaces="mia0leo1")
    harness.model_reply["cancelled_calendar_events"] = [{"id": "leo2mia", "kid": "Mia", "refs": ["1101"]}]

    assert harness.run() == 0

    assert [e["id"] for e in harness.model_payload()["upcoming_calendar_events"]] == ["mia0leo1", "leo2mia"]
    assert harness.calendar.deleted == ["leo2mia"]
    assert harness.calendar.existing[0]["start"]["dateTime"] == "2026-10-01T09:00:00+03:00"


def test_a_clash_with_a_busy_block_is_cited_without_the_events_own_id(harness):
    google_mode(harness)
    # An invitation's event id can be its UID in base32hex, here appt-77@dental.example.
    google_id = "_c5o70t1d6srk0p35dpq62r1ecls62rbgdhig"
    harness.calendar.existing = [{"id": google_id, "summary": "Dentist",
                                  "start": {"dateTime": "2026-10-01T09:00:00+03:00"},
                                  "end": {"dateTime": "2026-10-01T10:00:00+03:00"}}]

    def clash(prompt: str) -> dict:
        [busy] = json.loads(prompt[prompt.index("\n{") + 1:])["upcoming_calendar_events"]
        return {"per_kid": [{"kid": "Mia", "action_items": [], "notices": [
            {"text": "The trip on Thu 1 Oct clashes with something in the calendar at 9:00",
             "refs": [busy["id"], "1101"]}]}],
            "calendar_events": [], "message_digest": ""}

    harness.model_reply = clash

    assert harness.run() == 0

    assert google_id not in harness.model_prompt()
    [mia] = archived_summary(harness)["per_kid"]
    assert [n["source"] for n in mia["notices"]] == [["calendar", "gmail"]]


def test_google_mode_undelivered_night_reworded_is_not_written_twice(harness):
    google_mode(harness)
    harness.email_error = GatewayError("couldn't reach the gateway at gateway.parentrecap.com (ConnectionError)")
    assert harness.run() == 0
    assert len(harness.calendar.inserted) == 3

    # The same Messages come round again, and this time the model words the titles differently.
    harness.email_error = None
    for ev in harness.model_reply["calendar_events"]:
        ev["title"] += "（再次）"
    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert harness.run() == 0
    assert len(harness.calendar.inserted) == 3


def test_google_mode_upgrade_does_not_rewrite_events_from_before_0_4_0(harness):
    google_mode(harness)
    # Tonight's three events as written before 0.4.0, whose hashes had the title in them (and a
    # MyClub start in UTC).
    old_hashes = [hashlib.sha1(key.encode()).hexdigest()[:20] for key in (
        "gmail|1101|2026-10-01T09:00:00+03:00|3B 远足 Nuuksio",
        "whatsapp|2:1|2026-09-30T17:30:00+03:00|钢琴课（改期）",
        "myclub|mc-1|2026-10-03T07:00:00+00:00|⚽ FC Kilo P2017 vs HJK")]
    harness.state_path.parent.mkdir(parents=True, exist_ok=True)
    harness.state_path.write_text(json.dumps({"created_event_hashes": {
        h: {"google_event_id": "old", "created_at": "2026-09-26T18:00:00+00:00"} for h in old_hashes}}))

    assert harness.run() == 0

    assert harness.calendar.inserted == []


def test_google_mode_writes_one_event_per_kid_from_the_same_message(harness):
    google_mode(harness)
    meeting = {"title": "Parents' evening", "start": "2026-10-06T18:00:00", "refs": ["1102"]}
    harness.model_reply["calendar_events"] = [{**meeting, "kid": "Mia"}, {**meeting, "kid": "Leo"}]

    assert harness.run() == 0

    assert [e["summary"] for e in harness.calendar.inserted] \
        == ["Parents' evening", "Parents' evening", "⚽ FC Kilo P2017 vs HJK"]


@pytest.mark.parametrize("mode", ["google", "ics"])
def test_myclub_times_are_shown_in_local_time(harness, mode):
    # The MyClub feed gives times in UTC; a winter match at 10:00 in Helsinki is 08:00 UTC. The
    # feed is read a week before it, after the clocks went back.
    google_mode(harness)
    harness.config["google_calendar"] = {"mode": mode, "ics_include_myclub": True}
    harness.sources["gmail"] = [msg("gmail", "1301", "2026-11-01T09:00:00+02:00", "Kuvauspäivä siirtyy.",
                                    sender="office@kilo.example.fi", subject="Kuvauspäivä")]
    harness.sources["myclub"] = [myclub_event("mc-2", "FC Kilo P2017 vs PK-35", "2026-11-07T08:00:00+00:00",
                                              "2026-11-07T09:30:00+00:00")]

    with time_machine.travel(datetime(2026, 11, 1, 21, 0, tzinfo=ZoneInfo(TZ)), tick=False):
        assert harness.run() == 0

    [queued] = harness.model_payload()["already_queued_for_calendar"]
    assert (queued["start"], queued["end"]) == ("2026-11-07T10:00:00+02:00", "2026-11-07T11:30:00+02:00")
    [email] = harness.sent
    assert "FC Kilo P2017 vs PK-35 — 11月7日 周六 10:00" in email.text
    assert "11月7日 周六 10:00" in email.html


def test_any_source_can_bring_events_beside_its_messages(harness, monkeypatch):
    # Collecting doesn't single out MyClub: a Source returning both has both reach the model,
    # its events in local time, and the coverage line counts the Messages of a Source that isn't
    # an event feed.
    normal_night(harness)
    del harness.sources["myclub"]

    def collect(cfg, state, kid_terms) -> Collected:
        return Collected(
            messages=[msg("schoolapp", "sa-1", "2026-09-27T09:00:00+03:00", "Matematiikan koe maanantaina.",
                          sender="Opettaja Virtanen")],
            events=[CalendarEvent(source="schoolapp", external_id="sa-exam", title="Matematiikan koe",
                                  start=datetime.fromisoformat("2026-10-05T06:00:00+00:00"),
                                  end=datetime.fromisoformat("2026-10-05T07:00:00+00:00"), kid="Mia")])
    monkeypatch.setattr(sources, "ALL", (*sources.ALL, sources.Source(
        "schoolapp", {"en": "SchoolApp"}, lambda cfg: True, skippable=True, connect_rank=9, collect=collect)))

    assert harness.run() == 0

    payload = harness.model_payload()
    assert "sa-1" in {m["external_id"] for m in payload["messages"]}
    [queued] = payload["already_queued_for_calendar"]
    assert (queued["title"], queued["start"]) == ("Matematiikan koe", "2026-10-05T09:00:00+03:00")
    archived = json.loads((harness.archive_dir / "2026-09-27.raw.json").read_text())
    assert archived["summary"]["_coverage"]["schoolapp"] == {"count": 1, "error": None}


ICS_FALLBACK = "这些新事件都附在邮件里，每个是一个 .ics 文件，点开就能加入日历。"
REAUTH = "跟 Claude 说「重新授权 Google Calendar」即可修复。"


def google_mode(h, *, authorized: bool = True, error: Exception | None = None) -> None:
    normal_night(h)
    h.config["google_calendar"] = {"mode": "google"}
    if authorized:
        h.authorize_google_calendar()
    h.calendar.error = error


def assert_ics_fallback(email, note: str) -> None:
    """The Brief warns, says the events are attached, and attaches them filtered as in .ics mode."""
    assert without_unread_note(email.text).endswith("\n\n" + note + ICS_FALLBACK)
    assert note + ICS_FALLBACK in email.html
    assert {mime for *_, mime in email.attachments} == {"application/ics"}
    ics = email.calendar().decode()
    # The two model events; MyClub stays out unless ics_include_myclub is set.
    assert ics.count("BEGIN:VEVENT") == 2
    assert "3B 远足 Nuuksio" in ics and "钢琴课（改期）" in ics and "FC Kilo" not in ics


def test_google_mode_expired_token_attaches_ics(harness):
    google_mode(harness, error=RuntimeError("invalid_grant: Token has been expired or revoked."))

    assert harness.run() == 0

    [email] = harness.sent
    assert_ics_fallback(email, "⚠️ Google Calendar 授权已过期，新事件没有写入日历。" + REAUTH)
    assert harness.calendar.inserted == []
    assert sorted(v["google_event_id"] for v in harness.state()["created_event_hashes"].values()) \
        == ["ics", "ics"]


def test_google_mode_write_error_attaches_ics(harness):
    google_mode(harness, error=RuntimeError("HttpError 503: backendError"))

    assert harness.run() == 0

    [email] = harness.sent
    assert_ics_fallback(email, "⚠️ Google Calendar 写入失败：HttpError 503: backendError。")
    assert len(harness.state()["created_event_hashes"]) == 2


def test_google_mode_not_authorized_attaches_ics(harness):
    google_mode(harness, authorized=False)

    assert harness.run() == 0

    [email] = harness.sent
    assert_ics_fallback(email, "⚠️ Google Calendar 还没有授权，新事件没有写入日历。" + REAUTH)
    assert harness.calendar.inserted == []


def test_google_mode_notes_are_in_english(harness):
    google_mode(harness, error=RuntimeError("invalid_grant: Token has been expired or revoked."))
    normal_night(harness, "en")
    harness.calendar.fail_after = 1

    assert harness.run() == 0

    [email] = harness.sent
    note = ("⚠️ Google Calendar access has expired, so new events were not added to it. "
            "Tell Claude “re-authorize Google Calendar” to fix it. "
            "Each new event is attached to this email as an .ics file; open one to add it to your calendar.")
    # The last paragraph but the unread address's, which ends every Brief.
    assert without_unread_note(email.text).endswith("\n\n" + note)
    assert "📅 New calendar events:\n• Piano lesson (moved)" in email.text  # in date order
    assert ("<h3>📅 New calendar events</h3><p style='color:#666'>Linked events are in Google Calendar; "
            "each of the rest is attached as an .ics file. Open one to add it to your calendar.</p>") in email.html


def test_google_mode_partial_write_attaches_only_the_rest(harness):
    google_mode(harness, error=RuntimeError("invalid_grant: Token has been expired or revoked."))
    harness.calendar.fail_after = 1

    assert harness.run() == 0

    [email] = harness.sent
    payload = email.calendar()
    ics = payload.decode()
    assert ics.count("BEGIN:VEVENT") == 1 and "钢琴课（改期）" in ics
    # The event Google took before failing is still listed, linked, beside the attached one.
    assert "• 3B 远足 Nuuksio" in email.text and "• 钢琴课（改期）" in email.text
    assert '<a href="https://calendar.google.com/event?eid=gev1">3B 远足 Nuuksio</a>' in email.html
    assert "钢琴课（改期）</a>" not in email.html
    assert "带链接的已写入 Google 日历，其余每个事件都附在邮件里，是一个 .ics 文件" in email.html

    # Re-authorized: neither the written event nor the attached one is created again.
    harness.calendar.error = None
    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert harness.run() == 0
    assert [e["summary"] for e in harness.calendar.inserted] == ["3B 远足 Nuuksio", "⚽ FC Kilo P2017 vs HJK"]


def test_google_mode_fallback_includes_myclub_when_configured(harness):
    google_mode(harness, authorized=False)
    harness.config["google_calendar"]["ics_include_myclub"] = True

    assert harness.run() == 0

    payload = harness.sent[0].calendar()
    assert payload.count(b"BEGIN:VEVENT") == 3


def test_google_mode_fallback_retries_after_failed_email(harness):
    google_mode(harness, authorized=False)
    caught_up_last_night(harness)
    harness.email_error = GatewayError("couldn't reach the gateway at gateway.parentrecap.com (ConnectionError)")

    assert harness.run() == 0

    assert harness.state()["created_event_hashes"] == {}

    harness.email_error = None
    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert harness.run() == 0
    [email] = harness.sent
    payload = email.calendar()
    assert payload.count(b"BEGIN:VEVENT") == 2


def test_google_mode_does_not_recreate_events_sent_by_fallback(harness):
    google_mode(harness, error=RuntimeError("invalid_grant: Token has been expired or revoked."))
    assert harness.run() == 0

    # Still failing the next night: nothing new to attach, so no attachment sentence either.
    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert harness.run() == 0
    assert harness.sent[1].attachments == []
    assert ICS_FALLBACK not in harness.sent[1].text

    # Re-authorized: only the MyClub match, never delivered by the fallback, is written.
    harness.calendar.error = None
    with time_machine.travel(NOW + timedelta(days=2), tick=False):
        assert harness.run() == 0
    assert [e["summary"] for e in harness.calendar.inserted] == ["⚽ FC Kilo P2017 vs HJK"]
    assert harness.sent[2].attachments == []
