"""An evening run stopped partway, as by a computer shut down, at each step where it leaves something
behind (#1400): after the Sources are read, after the model answers, after the email is sent but
before the state is saved, and after that but before the archive is written. The next run, an hour
later or the next evening, loses no message, and the state and the archive still load. Between the
email and the state it sends the same items again: a repeated item is better than a lost one."""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
import time_machine

from conftest import NOW, SAYS_SOMETHING, msg
from nights import NORMAL_NIGHT_IDS, caught_up_last_night, normal_night, payload_message_ids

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
    if saved:  # the parents have the first Brief, so only what is new since comes
        assert payload_message_ids(harness) == ["1301"]
        assert email.calendar() is None
    else:  # all of it comes, again when the first Brief had gone out
        assert payload_message_ids(harness) == sorted([*NORMAL_NIGHT_IDS, "1301"])
        assert b"FC Kilo P2017 vs HJK" in email.calendar()
    seen = {i for ids in harness.state()["seen_message_ids"].values() for i in ids}
    assert seen == {*NORMAL_NIGHT_IDS, "1301"}
    [raw] = harness.archive_dir.glob("*.raw.json")
    assert sorted(m["external_id"] for m in json.loads(raw.read_text(encoding="utf-8"))["messages"]) \
        == payload_message_ids(harness)
