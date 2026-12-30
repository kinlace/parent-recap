"""The hosted version's status on its own: when a Household's run is overdue, what its line
says, and that only check keys and statuses are taken from what a Household's `signup health`
says; and the line for a script on how a day's evening run ended (#1429), one for each outcome."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from family_brief import last_run
from family_brief.signup.status import CAUSES, Status, _checks, evening_line, line, overdue

HELSINKI = ZoneInfo("Europe/Helsinki")


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 10, day, hour, minute, tzinfo=HELSINKI)


@pytest.mark.parametrize("since, now, late", [
    (at(29, 21, 4), at(30, 12), False),   # last night's run ended
    (at(29, 21, 4), at(30, 21, 30), False),  # tonight's may still be going
    (at(29, 21, 4), at(30, 22, 1), True),   # tonight's should have ended an hour ago
    (at(28, 21, 4), at(30, 12), True),    # last night's never ended
    (at(30, 21, 50), at(30, 23), False),  # tonight's ended late
    (at(30, 3), at(30, 12), False),       # installed this morning, its first evening to come
    (None, at(30, 12), True),
])
def test_a_run_is_overdue_once_its_evening_and_an_hour_have_gone_by(since, now, late):
    assert overdue(since, 21, 0, "Europe/Helsinki", now.astimezone(timezone.utc)) is late


@pytest.mark.parametrize("signed_up, now, late", [
    (at(30, 17), at(30, 23), False),  # after its hour: its first Brief's run is the day's
    (at(30, 15), at(30, 16, 30), False),  # before it: the day's run may still be going
    (at(30, 15), at(30, 23), True),   # and that one never ended
])
def test_a_run_in_the_afternoon_is_overdue_by_the_nightly_check_too(signed_up, now, late):
    """The sign-up hands out slots from 16:00 (#1410); its first Brief is the last run it knows."""
    assert overdue(signed_up, 16, 5, "Europe/Helsinki", now.astimezone(timezone.utc)) is late


def test_the_evening_is_the_household_s_own_timezone_s():
    # At 20:30 UTC, 22:30 in Helsinki, Helsinki's 21:00 (19:00 UTC) is over an hour ago, but
    # UTC's 21:00 is still to come: a run that ended at 21:30 UTC the day before is late only
    # for Helsinki.
    since = datetime(2026, 10, 29, 21, 30, tzinfo=timezone.utc)
    now = datetime(2026, 10, 30, 20, 30, tzinfo=timezone.utc)
    assert overdue(since, 21, 0, "Europe/Helsinki", now)
    assert not overdue(since, 21, 0, "UTC", now)


def test_only_check_keys_and_statuses_are_taken_each_key_at_its_worst():
    said = [["config", "ok"], ["language", "ok"], ["language", "warn"], ["myclub", "fail"],
            ["myclub", "ok"], ["Mia Virtanen", "ok"], ["wilma", "signed in, students: Mia"],
            ["parent@example.com", "fail"], ["wilma", "ok"], "gmail", ["a", "b", "c"], [1, "ok"]]

    assert _checks(said) == {"config": "ok", "language": "warn", "myclub": "fail", "wilma": "ok"}
    assert _checks("not a list") == {}


def test_a_household_s_line():
    ran = datetime(2026, 10, 30, 18, 4, tzinfo=timezone.utc)
    checks = {"config": "ok", "wilma": "fail", "schedule": "warn"}

    assert line(Status("ph-0123abcd", "21:05", ran, 0, False, checks)) == (
        "✅ ph-0123abcd  21:05  last run 2026-10-30 18:04 UTC, ok\n"
        "   doctor: ✅ config  ❌ wilma  ⚠️ schedule")
    assert line(Status("ph-0123abcd", "21:05", ran, 0, False, checks, 7, 180)).startswith(
        "✅ ph-0123abcd  21:05  last run 2026-10-30 18:04 UTC, ok, 7 s, 180 MB\n")
    assert line(Status("ph-0123abcd", "21:05", ran, 0, False, checks, seconds=7)).startswith(
        "✅ ph-0123abcd  21:05  last run 2026-10-30 18:04 UTC, ok, 7 s\n")  # Windows: no peak
    assert line(Status("ph-0123abcd", "21:05", ran, 1, True, {})).splitlines() == [
        "❌ ph-0123abcd  21:05  last run 2026-10-30 18:04 UTC, failed (exit 1), overdue",
        "   doctor: (no checks)"]
    assert line(Status("ph-0123abcd", "21:05", None, None, True, checks)).startswith(
        "⚠️ ph-0123abcd  21:05  no run yet, overdue\n")
    assert line(Status("ph-0123abcd", "21:05", unknown="sudo couldn't be run")) == \
        "❓ ph-0123abcd  21:05  status unknown: sudo couldn't be run"


def test_a_household_s_note_is_beside_its_user():
    ran = datetime(2026, 10, 30, 18, 4, tzinfo=timezone.utc)

    assert line(Status("ph-0123abcd", "21:05", ran, 0, note="赵晗博, test family")).startswith(
        "✅ ph-0123abcd (赵晗博, test family)  21:05  last run 2026-10-30 18:04 UTC, ok\n")
    assert line(Status("ph-0123abcd", "21:05", unknown="sudo couldn't be run",
                       note="赵晗博")) == \
        "❓ ph-0123abcd (赵晗博)  21:05  status unknown: sudo couldn't be run"


def test_a_cause_the_household_named_marks_it_and_is_said_on_a_line_of_its_own():
    """A Household whose Wilma couldn't be read because the Finnish egress didn't answer (ADR
    0046) is marked, so the nightly check's mail has it, with the cause named."""
    ran = datetime(2026, 10, 30, 18, 4, tzinfo=timezone.utc)

    assert line(Status("ph-0123abcd", "21:05", ran, 0, checks={"wilma": "ok"},
                       causes=("wilma-egress",))).splitlines() == [
        "⚠️ ph-0123abcd  21:05  last run 2026-10-30 18:04 UTC, ok",
        "   doctor: ✅ wilma",
        "   cause: wilma: Finnish egress unreachable"]


SENT, QUIET = {"outcome": "sent"}, {"outcome": "nothing-to-tell"}
NOTHING_READ = {"outcome": "failed", "cause": "nothing-read"}


@pytest.mark.parametrize("last, exit, brief, outcome", [
    (at(30, 21, 6), 0, SENT, "sent"),
    (at(30, 21, 6), 1, SENT, "sent"),  # a later step failed: the Brief is out
    (at(30, 21, 6), 0, QUIET, "nothing-to-tell"),
    (at(30, 21, 6), 1, QUIET, "failed cause=unknown"),
    (at(30, 21, 6), 0, NOTHING_READ, "failed cause=nothing-read"),
    (at(30, 21, 6), 1, {}, "failed cause=unknown"),  # stopped on an exception before its Brief
    (at(30, 21, 6), 0, {}, "unknown"),  # a report from before it held the outcome
    (None, None, {}, "no-run"),
    (at(29, 21, 6), 0, SENT, "no-run"),  # the evening before's
    (at(29, 21, 6), 1, {}, "no-run"),
    (at(30, 10, 2), 0, SENT, "no-run"),  # the morning's deploy check, not the evening run
    (at(30, 23, 50), 0, SENT, "sent"),  # a late one, still the same day
    (at(31, 0, 10), 0, SENT, "unknown"),  # the next day's in Helsinki, 22:10 UTC the same day
])
def test_an_evening_s_outcome(last, exit, brief, outcome):
    s = Status("ph-0123abcd", "21:05", last and last.astimezone(timezone.utc), exit, brief=brief,
               note="Virtanen", causes=("wilma-egress",))
    assert evening_line(s, at(30, 0).date()) == \
        f"household-day date=2026-10-30 household=ph-0123abcd outcome={outcome}"


@pytest.mark.parametrize("delivered, last, brief, outcome", [
    # A second run that evening found nothing new, or crashed: the first one's Brief is out.
    (at(30, 21, 6), at(30, 22, 20), QUIET, "sent"),
    (at(30, 21, 6), at(30, 22, 20), {}, "sent"),
    (at(30, 21, 6), at(31, 10, 2), QUIET, "sent"),  # checked late, after the next morning's
    (at(29, 21, 6), at(30, 21, 6), QUIET, "nothing-to-tell"),  # the evening before's Brief
    (at(30, 10, 2), at(30, 10, 2), SENT, "no-run"),  # the morning's, not the evening's
    (at(31, 10, 2), at(31, 10, 2), SENT, "unknown"),
])
def test_a_brief_delivered_that_evening_is_sent_whatever_ran_since(delivered, last, brief, outcome):
    s = Status("ph-0123abcd", "21:05", last, 0, brief=brief, delivered=delivered)
    assert evening_line(s, at(30, 0).date()).endswith(f" outcome={outcome}")


@pytest.mark.parametrize("s", [
    Status("ph-0123abcd", "21:05", unknown="sudo couldn't be run", note="Virtanen"),
    Status("ph-0123abcd", "21:05", unreadable=True, note="Virtanen"),
    Status("ph-0123abcd", "", at(30, 21, 6), 0, brief=SENT)])
def test_an_evening_that_couldn_t_be_read_is_unknown(s):
    assert evening_line(s, at(30, 0).date()) == \
        "household-day date=2026-10-30 household=ph-0123abcd outcome=unknown"


@pytest.mark.parametrize("given", [
    "sent", ["sent"], {"outcome": "Mia Virtanen"}, {"outcome": "failed", "cause": "Mia"},
    {"outcome": "sent", "note": "Mia"}, None])
def test_only_a_brief_s_listed_words_are_taken(given):
    assert last_run.brief(given) == {}
    assert last_run.brief(NOTHING_READ) == NOTHING_READ


def test_only_cause_keys_are_taken():
    assert last_run.causes(["wilma-egress", "wilma-egress", "Mia Virtanen", 3, "gmail"]) == \
        ("wilma-egress", "gmail")
    assert last_run.causes("wilma-egress") == ()
    assert set(CAUSES) == {"wilma-egress"}  # and `status` keeps only these
