"""A Source that keeps failing while the others have nothing new (#1343), end to end across nights:
quiet the first evening, a short Brief that names it from the second, then at most one a week until
the Source is read again. Assertions are only on what leaves the system: the email, the iMessage,
the persisted state and the Run Report."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
import time_machine

from conftest import NOW, msg

from family_brief.system import jobs

FAILED_LOGIN = RuntimeError("b'[AUTHENTICATIONFAILED] Invalid credentials (Failure)'")
OUT_OF_REACH = RuntimeError("socket error: EOF")


def evening(h, day: float, *args: str, **sources: object) -> list:
    """The mails of the run `day` days after NOW, with `sources` as what each gives; the rest have
    nothing new."""
    h.sources = dict(sources)
    before = len(h.sent)
    with time_machine.travel(NOW + timedelta(days=day), tick=False):
        assert h.run(*args) == 0
    return h.sent[before:]


def remembered(h) -> dict:
    return h.state().get("failing_sources", {})


def brief_outcome(h) -> str:
    return json.loads((h.home / ".family" / "last-run.json").read_text())["brief"]["outcome"]


@pytest.fixture
def harness(harness):
    harness.config["summary_language"] = "en"
    return harness


def test_the_first_evening_a_source_fails_sends_nothing(harness):
    assert evening(harness, 0, gmail=FAILED_LOGIN) == []


def test_the_second_evening_in_a_row_sends_a_short_brief_that_names_it_and_since_when(harness):
    evening(harness, 0, gmail=FAILED_LOGIN)

    [email] = evening(harness, 1, gmail=FAILED_LOGIN)

    assert email.subject == "Parent Recap · 2026-09-28"
    assert email.to == ["parent@example.com", "partner@example.com"]
    assert "• Gmail not read since Sun 27 Sep 21:00 (login failed). Tell Claude “re-authorize Gmail” to fix it." \
        in email.text
    assert email.text.count("\n• ") == 1  # no other Source
    assert harness.model_calls == []  # nothing to summarize


@pytest.mark.parametrize("first, second", [(0, 1 / 24), (0, 11 / 24), (-1 / 24, 0), (-13 / 24, 0)],
                         ids=["an hour later", "the next morning", "an hour before", "that morning"])
def test_a_run_by_hand_beside_the_evening_s_is_no_second_evening(harness, first, second):
    evening(harness, -1)
    evening(harness, first, gmail=FAILED_LOGIN)

    assert evening(harness, second, gmail=FAILED_LOGIN) == []
    assert len(evening(harness, 1, gmail=FAILED_LOGIN)) == 1


def test_an_evening_run_that_starts_just_after_midnight_is_the_evening_before_s(harness):
    harness.config["schedule"] = {"daily_hour": 23, "daily_minute": 55}
    ten_past_midnight = 190 / (24 * 60)
    assert evening(harness, ten_past_midnight, gmail=FAILED_LOGIN) == []

    # Monday's own run, at 23:55 on the date Sunday's started.
    assert len(evening(harness, 1 + 175 / (24 * 60), gmail=FAILED_LOGIN)) == 1


def test_a_catch_up_after_midnight_is_the_evening_it_catches_up(harness, monkeypatch):
    # Sunday's Brief made at 02:00 on Monday, then Monday's own: two evenings, though one date.
    monkeypatch.setenv(jobs.SCHEDULED, "1")
    evening(harness, -1)
    assert evening(harness, 5 / 24, gmail=FAILED_LOGIN) == []

    [email] = evening(harness, 1, gmail=FAILED_LOGIN)

    assert "Gmail not read since Mon 28 Sep 02:00" in email.text


def test_the_notice_comes_again_only_a_week_after_the_last(harness):
    told = [day for day in range(17) if evening(harness, day, gmail=FAILED_LOGIN)]

    assert told == [1, 8, 15]


def test_a_source_that_was_read_again_starts_from_the_first_rule(harness):
    evening(harness, 0, gmail=FAILED_LOGIN)
    assert evening(harness, 1, gmail=FAILED_LOGIN)
    assert evening(harness, 2) == []

    assert evening(harness, 3, gmail=FAILED_LOGIN) == []
    [email] = evening(harness, 4, gmail=FAILED_LOGIN)

    assert "Gmail not read since Wed 30 Sep 21:00" in email.text


def test_a_second_source_that_starts_failing_is_told_by_the_same_rule(harness):
    evening(harness, 0, gmail=FAILED_LOGIN)
    assert evening(harness, 1, gmail=FAILED_LOGIN)
    assert evening(harness, 2, gmail=FAILED_LOGIN, wilma=OUT_OF_REACH) == []

    [email] = evening(harness, 3, gmail=FAILED_LOGIN, wilma=OUT_OF_REACH)

    assert "Wilma not read since Tue 29 Sep 21:00" in email.text
    assert "Gmail" not in email.text  # told two evenings ago


def timetable(h, day: str) -> None:
    """Wilma's only news is the ordinary timetable of `day`, which the model has nothing to say on."""
    h.source_fakes["wilma"].answers[("schedule", "list")] = {"students": [{"student": {"name": "Mia"}, "lessons": [
        {"date": day, "start": "08:15", "end": "09:45", "subject": "Historia", "room": "204"}]}]}


def test_the_same_holds_when_the_model_finds_nothing_to_show(harness):
    timetable(harness, "2026-09-28")
    assert evening(harness, 0, gmail=FAILED_LOGIN) == []
    timetable(harness, "2026-09-29")
    [email] = evening(harness, 1, gmail=FAILED_LOGIN)
    timetable(harness, "2026-09-30")
    assert evening(harness, 2, gmail=FAILED_LOGIN) == []

    assert len(harness.model_calls) == 3
    assert "Gmail not read since Sun 27 Sep 21:00" in email.text


@pytest.mark.parametrize("args", [("--sources", "gmail,wilma"), ("--preview",), ("--dry-run",)],
                         ids=["selected Sources", "preview", "dry run"])
def test_a_run_that_is_not_the_evening_s_sends_no_notice_and_remembers_nothing(harness, args):
    evening(harness, 0, gmail=FAILED_LOGIN)
    before = remembered(harness)
    assert before

    assert evening(harness, 1, *args, gmail=FAILED_LOGIN) == []
    assert evening(harness, 1, *args) == []  # nor does one that read the Source reset it

    assert remembered(harness) == before
    assert len(evening(harness, 1, gmail=FAILED_LOGIN)) == 1


def test_a_night_with_a_brief_is_unchanged_and_counts_as_an_evening(harness):
    harness.model_reply = {"per_kid": [], "calendar_events": [], "message_digest": "**Mia**\n- Trip on Thursday"}
    message = msg("wilma", "message:501","2026-09-27T09:00:00+03:00", "Trip on Thursday", sender="Teacher", subject="Trip")
    [email] = evening(harness, 0, gmail=FAILED_LOGIN, wilma=[message])
    assert "Trip on Thursday" in email.text
    assert "⚠️ Gmail not read (login failed). Tonight's Brief may be incomplete." in email.text

    assert len(evening(harness, 1, gmail=FAILED_LOGIN)) == 1


def test_the_failed_source_s_lookback_still_widens(harness):
    evening(harness, -1)
    for day in range(3):
        evening(harness, day, gmail=FAILED_LOGIN)

    evening(harness, 3)

    assert harness.lookback_hours["gmail"] == [26, 26, 50, 74, 98]
    assert harness.lookback_hours["wilma"] == [26] * 5


def test_a_notice_nobody_got_is_sent_the_next_quiet_evening(harness, monkeypatch):
    from family_brief.actions import email as email_action

    def no_route(*_a, **_k):
        raise OSError("no route")

    evening(harness, 0, gmail=FAILED_LOGIN)
    with monkeypatch.context() as broken:
        broken.setattr(email_action, "send", no_route)
        assert evening(harness, 1, gmail=FAILED_LOGIN) == []
        assert brief_outcome(harness) == "failed"

    assert len(evening(harness, 2, gmail=FAILED_LOGIN)) == 1
    assert brief_outcome(harness) == "sent"


def test_the_notice_speaks_each_recipient_s_language_and_reaches_imessage(harness):
    harness.config["email"]["to"] = ["parent@example.com", {"address": "partner@example.com", "language": "zh"}]
    harness.config["imessage"] = {"enabled": True, "recipients": ["+358401234567"]}
    evening(harness, 0, gmail=FAILED_LOGIN)

    en, zh = evening(harness, 1, gmail=FAILED_LOGIN)

    assert "Gmail not read since" in en.text and "Gmail 自" in zh.text
    [(_, text)] = harness.imessages
    assert "Gmail not read since" in text


def test_a_linked_device_that_needs_pairing_counts_as_one_that_can_t_be_read(harness):
    for chat in harness.config["whatsapp"]["chats"]:  # picked, but never paired: no id
        del chat["id"]
    assert evening(harness, 0) == []

    [email] = evening(harness, 1)

    assert "• WhatsApp not read since Sun 27 Sep 21:00 (needs a new pairing). Tell Claude “pair WhatsApp again”" \
        in email.text


def test_state_from_an_earlier_version_still_loads(harness):
    last_night = (NOW - timedelta(days=1)).isoformat()
    harness.state_path.parent.mkdir(parents=True, exist_ok=True)
    harness.state_path.write_text(json.dumps({
        "last_run_at": last_night, "caught_up_at": last_night,
        "source_caught_up_at": {"gmail": (NOW - timedelta(days=3)).isoformat()},
        "seen_message_ids": {}, "created_event_hashes": {}}))

    assert evening(harness, 0, gmail=FAILED_LOGIN) == []

    assert harness.lookback_hours["gmail"] == [74]
    assert len(evening(harness, 1, gmail=FAILED_LOGIN)) == 1
