"""How long the evening run keeps a Household's archive (#1132, ADR 0057): on a Hosted Household,
the Briefs, raw messages, Weekend Picks and log lines older than `archive.keep_days` (30 by
default) are deleted after the run; on a family's own computer nothing is. The pinned "now" is
Sunday 2026-09-27 21:00 in Helsinki. Assertions are on the files left and on the Brief sent."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import timedelta

import pytest
from pydantic import ValidationError

from conftest import NOW
from nights import caught_up_last_night, normal_night
from test_nightly_week_ahead import earlier_brief, week_part

KEPT_DAY = "2026-08-28"   # 30 days before tonight: kept
GONE_DAY = "2026-08-27"   # 31 days before: deleted
# Lines as the program's logging writes them (__main__), and one an older version wrote, undated.
UNDATED = b"21:00:01 INFO family_brief.run | Archive written to /home/x/2026-08-19.md\n"
OLD_LINE = b"2026-08-20 21:00:01 INFO family_brief.run | Archive written to /home/x/2026-08-20.md\n"
OLD_TRACE = b"Traceback (most recent call last):\n  File \"run.py\", line 1\n"
NEW_LINE = b"2026-09-26 21:00:02 INFO family_brief.run | Archive written to /home/x/2026-09-26.md\n"


def an_old_archive(h) -> None:
    """Two evenings' Briefs and Weekend Picks, one on each side of 30 days, and the logs."""
    archive = h.archive_dir
    archive.mkdir(parents=True, exist_ok=True)
    for day in (KEPT_DAY, GONE_DAY):
        h.write_archive(day, {"summary": {"per_kid": []}, "messages": []})
        (archive / f"{day}.md").write_text("# Brief\n")
    weekend = archive / "weekend_events"
    weekend.mkdir()
    for saturday in ("2026-08-29", "2026-08-22"):
        (weekend / f"{saturday}.json").write_text("{}")
        (weekend / f"{saturday}.md").write_text("# Picks\n")
    logs = archive / "logs"
    logs.mkdir()
    (logs / "run-stderr.log").write_bytes(UNDATED + OLD_LINE + OLD_TRACE + NEW_LINE)
    (logs / "weekend-events-stderr.log").write_bytes(OLD_LINE)
    aged(logs / "weekend-events-stderr.log", 35)
    # Written to since, but with no line of its own since: emptied, as a job may write to it now.
    (logs / "run-now-stderr.log").write_bytes(OLD_LINE + OLD_TRACE)
    for name, days_ago in (("summarize_failed.txt", 31), ("run-stdout.log", 29)):
        path = logs / name
        path.write_text("raw\n")
        aged(path, days_ago)
    # Not the archive: the program a Household made before the shared one keeps beside it.
    (archive / "app").mkdir()
    (archive / "app" / "2026-01-01.md").write_text("not a Brief\n")
    aged(archive / "app" / "2026-01-01.md", 300)


def aged(path, days: int) -> None:
    at = (NOW - timedelta(days=days)).timestamp()
    os.utime(path, (at, at))


def hosted(h) -> None:
    normal_night(h, "en")
    h.config["hosted"] = True


def left(h) -> set[str]:
    """The files left of an_old_archive's and the night's, without the fake Sources' own."""
    files = {p.relative_to(h.archive_dir).as_posix() for p in h.archive_dir.rglob("*") if p.is_file()}
    return {f for f in files if "/" not in f or f.split("/")[0] in ("weekend_events", "logs", "app")}


def test_a_hosted_household_s_archive_older_than_30_days_is_deleted_after_the_run(harness):
    hosted(harness)
    an_old_archive(harness)

    assert harness.run() == 0

    assert len(harness.sent) == 1
    assert left(harness) == {
        f"{KEPT_DAY}.md", f"{KEPT_DAY}.raw.json", "2026-09-27.md", "2026-09-27.raw.json",
        "weekend_events/2026-08-29.json", "weekend_events/2026-08-29.md",
        "logs/run-stderr.log", "logs/run-stdout.log", "logs/run-now-stderr.log", "app/2026-01-01.md"}
    # The old lines go, with the traceback under them and an older version's undated ones before
    # them; the newer ones stay.
    assert (harness.archive_dir / "logs" / "run-stderr.log").read_bytes() == NEW_LINE
    assert (harness.archive_dir / "logs" / "run-now-stderr.log").read_bytes() == b""


def test_what_a_run_killed_while_writing_its_archive_left_goes_with_its_day(harness):
    hosted(harness)
    an_old_archive(harness)
    for day in (KEPT_DAY, GONE_DAY):
        (harness.archive_dir / f"{day}.raw.json.partial").write_text('{"messages": [')

    assert harness.run() == 0

    assert [p.name for p in harness.archive_dir.glob("*.partial")] == [f"{KEPT_DAY}.raw.json.partial"]


def test_the_program_s_log_lines_carry_their_date():
    # The evening job's log is one file it appends to every night: only a dated line can go.
    said = subprocess.run(
        [sys.executable, "-c", "import logging, family_brief.__main__; logging.getLogger('family_brief.run').info('x')"],
        capture_output=True, text=True, check=True).stderr
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d INFO family_brief\.run \| x\n", said), said


def test_on_a_family_s_own_computer_nothing_is_deleted(harness):
    normal_night(harness, "en")
    an_old_archive(harness)
    before = left(harness)

    assert harness.run() == 0

    assert len(harness.sent) == 1
    assert left(harness) == before | {"2026-09-27.md", "2026-09-27.raw.json"}
    assert (harness.archive_dir / "logs" / "run-stderr.log").read_bytes() == UNDATED + OLD_LINE + OLD_TRACE + NEW_LINE


def test_the_setting_changes_the_number_of_days(harness):
    hosted(harness)
    harness.config["archive"]["keep_days"] = 7
    an_old_archive(harness)
    for day in ("2026-09-20", "2026-09-19"):  # 7 and 8 days before tonight
        harness.write_archive(day, {"summary": {"per_kid": []}, "messages": []})

    assert harness.run() == 0

    assert {p for p in left(harness) if p.endswith(".raw.json")} == {"2026-09-20.raw.json", "2026-09-27.raw.json"}
    assert not (harness.archive_dir / "weekend_events" / "2026-08-29.json").exists()
    assert (harness.archive_dir / "logs" / "run-stderr.log").read_bytes() == NEW_LINE


@pytest.mark.parametrize("days", [0, -1])
def test_a_setting_below_one_day_is_refused(harness, days):
    hosted(harness)
    harness.config["archive"]["keep_days"] = days
    an_old_archive(harness)
    before = left(harness)

    with pytest.raises(ValidationError, match="keep_days"):
        harness.run()

    assert left(harness) == before


def test_a_dry_run_deletes_nothing(harness):
    hosted(harness)
    an_old_archive(harness)
    before = left(harness)

    assert harness.run("--dry-run") == 0

    assert left(harness) == before


def test_the_week_ahead_still_reads_four_weeks_back_on_a_hosted_household(harness):
    # The Week Ahead reaches 28 evenings back (ADR 0053), inside the 30 days kept.
    harness.config["summary_language"] = "zh"
    harness.config["hosted"] = True
    caught_up_last_night(harness)
    harness.write_archive("2026-08-30", earlier_brief())

    assert harness.run() == 0

    [email] = harness.sent
    assert "远足的事" in week_part(email.text, "🗓️ 下周安排:")
    assert (harness.archive_dir / "2026-08-30.raw.json").exists()
