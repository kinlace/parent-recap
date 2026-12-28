"""An evening run stopped partway, as by a computer shut down, at each step where it leaves something
behind (#1400): after the Sources are read, after the model answers, after the email is sent but
before the state is saved, and after that but before the archive is written. The next run, an hour
later or the next evening, loses no message, and the state and the archive still load. After the
email it sends the same items again: a repeated item is better than a lost one. So it does when the
archive can't be written, as on a full disk (#1402): an evening's Messages count as seen only once
its archive, which the next evenings' reminders come from, is written."""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import time_machine

from conftest import NOW, SAYS_SOMETHING, msg
from nights import NORMAL_NIGHT_IDS, archived_summary, caught_up_last_night, normal_night, payload_message_ids

from family_brief.actions import archive
from family_brief.state import State


class Stopped(BaseException):
    """The run ends here. No `except Exception` of the program's goes on after it, as none does
    after a real stop."""


def stop(*_a: Any, **_k: Any) -> None:
    raise Stopped


def when_the_model_is_asked(h: Any, mp: pytest.MonkeyPatch) -> None:
    mp.setattr(h.model.backend, "replies", stop)


def when_the_email_goes_out(h: Any, mp: pytest.MonkeyPatch) -> None:
    mp.setattr(h.outbox, "email_error", Stopped())


def when_the_state_is_saved(h: Any, mp: pytest.MonkeyPatch) -> None:
    mp.setattr(State, "save", stop)


def when_the_archive_is_written(h: Any, mp: pytest.MonkeyPatch) -> None:
    mp.setattr(archive, "write", stop)


NEW = msg("gmail", "1301", "2026-09-27T21:30:00+03:00", "Vanhempainilta on 8.10.",
          sender="office@kilo.example.fi", subject="Vanhempainilta")


@pytest.mark.parametrize("hours", [1, 24], ids=["an-hour-later", "the-next-evening"])
@pytest.mark.parametrize("stopped, mails, saved", [
    (when_the_model_is_asked, 0, False), (when_the_email_goes_out, 0, False),
    (when_the_state_is_saved, 1, False), (when_the_archive_is_written, 1, True),
], ids=["sources-read", "model-answered", "email-sent", "state-saved"])
def test_the_run_after_one_stopped_partway_loses_nothing(harness, hours: float, mails: int, saved: bool,
                                                        stopped: Callable[[Any, pytest.MonkeyPatch], None]):
    normal_night(harness, "en")
    harness.config["google_calendar"] = {"mode": "ics", "ics_include_myclub": True}
    harness.model_reply = SAYS_SOMETHING
    caught_up_last_night(harness)
    before = harness.state_path.read_bytes()
    with pytest.MonkeyPatch.context() as mp:
        stopped(harness, mp)
        with pytest.raises(Stopped):
            harness.run()
    assert len(harness.sent) == mails
    assert payload_message_ids(harness) == NORMAL_NIGHT_IDS  # the run had read them all
    assert (harness.state_path.read_bytes() != before) == saved
    assert not list(harness.archive_dir.glob("*.raw.json"))

    harness.sources["gmail"].append(NEW)
    with time_machine.travel(NOW + timedelta(hours=hours), tick=False):
        assert harness.run() == 0

    email = harness.sent[-1]
    assert len(harness.sent) == mails + 1
    # All of it comes, again when the first Brief had gone out.
    assert payload_message_ids(harness) == sorted([*NORMAL_NIGHT_IDS, "1301"])
    if saved:  # the state says the first Brief's events went out with it
        assert email.calendar() is None
    else:
        assert b"FC Kilo P2017 vs HJK" in email.calendar()
    seen = {i for ids in harness.state()["seen_message_ids"].values() for i in ids}
    assert seen == {*NORMAL_NIGHT_IDS, "1301"}
    [raw] = harness.archive_dir.glob("*.raw.json")
    assert sorted(m["external_id"] for m in json.loads(raw.read_text(encoding="utf-8"))["messages"]) \
        == payload_message_ids(harness)


# ── The archive isn't written

SLIP = "Sign the retki permission slip in Wilma"  # due on Tuesday, told on Sunday


def disk_full(*_a: Any, **_k: Any) -> None:
    raise OSError("disk full")


def run_without_archive(h: Any, *args: str, fails: Callable[..., None] = disk_full) -> None:
    """Sunday's run, which sends its Brief and then ends as `fails` does, with no archive."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(archive, "write", fails)
        with pytest.raises((OSError, Stopped)):
            h.run(*args)
    assert len(h.sent) == 1
    assert not list(h.archive_dir.glob("*.raw.json"))


def run_on_monday(h: Any) -> None:
    """The next evening's run, which asks the model again."""
    asked = len(h.model_calls)
    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert h.run() == 0
    assert len(h.model_calls) == asked + 1


@pytest.mark.parametrize("fails", [disk_full, stop], ids=["disk-full", "killed"])
@pytest.mark.parametrize("first_evening", [False, True], ids=["running-nightly", "first-evening"])
def test_an_action_item_whose_archive_was_not_written_is_told_again_on_the_eve_of_its_day(harness, fails, first_evening):
    normal_night(harness, "en")
    if not first_evening:
        caught_up_last_night(harness)
    run_without_archive(harness, fails=fails)

    run_on_monday(harness)

    assert len(harness.sent) == 2
    assert payload_message_ids(harness) == NORMAL_NIGHT_IDS
    assert SLIP in harness.sent[-1].text
    assert SLIP in json.dumps(archived_summary(harness, "2026-09-28"))


def test_the_messages_of_an_evening_whose_archive_is_written_are_not_read_again(harness):
    normal_night(harness, "en")
    caught_up_last_night(harness)
    assert harness.run() == 0

    run_on_monday(harness)

    assert payload_message_ids(harness) == []  # the slip comes from the archive


@pytest.mark.parametrize("args, days_behind", [((), 5), (("--lookback-hours", "120"), 1)],
                         ids=["missed-evenings", "lookback-given"])
def test_the_next_evening_reads_back_as_far_as_the_one_without_an_archive_did(harness, args, days_behind):
    normal_night(harness, "en")
    harness.state_path.parent.mkdir(parents=True, exist_ok=True)
    harness.state_path.write_text(json.dumps({"caught_up_at": (NOW - timedelta(days=days_behind)).isoformat()}))
    harness.sources["gmail"].append(
        msg("gmail", "1001", "2026-09-23T08:00:00+03:00", "The swimming form is due on 29.9.",
            sender="office@kilo.example.fi", subject="Uinti"))
    run_without_archive(harness, *args)
    assert payload_message_ids(harness) == sorted([*NORMAL_NIGHT_IDS, "1001"])

    run_on_monday(harness)

    assert payload_message_ids(harness) == sorted([*NORMAL_NIGHT_IDS, "1001"])


def test_a_source_that_failed_on_the_evening_without_an_archive_stays_behind(harness):
    normal_night(harness, "en")
    caught_up_last_night(harness)
    wilma, harness.sources["wilma"] = harness.sources["wilma"], RuntimeError("Wilma is down")
    run_without_archive(harness)
    harness.sources["wilma"] = wilma

    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert harness.run("--sources", "gmail") == 0  # by hand, so Wilma isn't read
    with time_machine.travel(NOW + timedelta(days=2), tick=False):
        assert harness.run() == 0

    assert "message:55" in payload_message_ids(harness)


def test_a_message_seen_before_the_evening_without_an_archive_stays_seen(harness):
    # The state as version 0.31.0 saved it.
    normal_night(harness, "en")
    last_night = (NOW - timedelta(days=1)).isoformat()
    harness.state_path.parent.mkdir(parents=True, exist_ok=True)
    harness.state_path.write_text(json.dumps({
        "last_run_at": last_night, "caught_up_at": last_night, "seen_message_ids": {"gmail": {"1102": last_night}},
        "created_event_hashes": {}, "failing_sources": {}, "brief_delivered_at": {"parent@example.com": last_night},
        "source_caught_up_at": {}}))
    run_without_archive(harness)

    run_on_monday(harness)

    assert payload_message_ids(harness) == [i for i in NORMAL_NIGHT_IDS if i != "1102"]


def test_the_calendar_events_of_an_evening_without_an_archive_are_not_created_again(harness):
    normal_night(harness, "en")
    caught_up_last_night(harness)
    harness.config["google_calendar"] = {"mode": "google", "invite_attendees": ["partner@example.com"]}
    harness.authorize_google_calendar()
    run_without_archive(harness)
    assert len(harness.calendar.inserted) == 3
    created = harness.state()["created_event_hashes"]
    assert len(created) == 3

    run_on_monday(harness)

    assert payload_message_ids(harness) == NORMAL_NIGHT_IDS
    assert len(harness.calendar.inserted) == 3
    assert harness.state()["created_event_hashes"] == created
    assert harness.sent[-1].calendar() is None


@pytest.mark.parametrize("cut", [".raw.json", ".md"])
def test_an_archive_write_cut_off_halfway_leaves_no_part_of_the_evening(harness, cut):
    normal_night(harness, "en")
    caught_up_last_night(harness)
    whole = Path.write_text

    def cut_off(path: Path, text: str, *a: Any, **k: Any) -> int:
        if cut not in path.name:
            return whole(path, text, *a, **k)
        whole(path, text[:len(text) // 2], *a, **k)
        raise OSError("disk full")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "write_text", cut_off)
        with pytest.raises(OSError, match="disk full"):
            harness.run()

    assert not list(harness.archive_dir.glob("2026-*"))
    last_run = json.loads(harness.state_path.with_name("last-run.json").read_text(encoding="utf-8"))
    assert last_run["exit"] == 1

    run_on_monday(harness)

    assert SLIP in harness.sent[-1].text
