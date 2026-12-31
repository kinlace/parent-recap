"""The earlier Briefs' points tonight's Brief gets (archive.recent_points), and whether one of
their to-dos makes a quiet night worth a Brief (archive.has_re_reminder). An earlier to-do is
re-reminded only on the evening before it is due (#1051), however long ago it was first told,
unless the Household chose to be re-reminded every evening until then (#1054). An older night's
notice comes again when it names tomorrow's date (#1272)."""
from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from conftest import default_config
from family_brief.actions import archive
from family_brief.brief import ActionItem, Brief, KidSection, Notice, RunNotes, to_archive
from family_brief.config import Config

TODAY = "2026-10-11"  # a Sunday


def _config(tmp_path) -> Config:
    return Config.model_validate({**default_config(), "archive": {"dir": str(tmp_path)}})


def _night(cfg: Config, days_ago: int, *, notice: str = "", todos: tuple[tuple[str, str | None], ...] = (),
           delivered: bool = True) -> None:
    day = (date.fromisoformat(TODAY) - timedelta(days=days_ago)).isoformat()
    kid = KidSection("Mia", [Notice(notice)] if notice else [],
                     [ActionItem(what, by=by) for what, by in todos])
    (cfg.archive.resolved_dir() / f"{day}.raw.json").write_text(json.dumps(
        {"messages": [], "summary": to_archive(Brief(kids=[kid]), RunNotes()), "delivered": delivered}))


def _points(cfg: Config) -> list[tuple[str, list[str], list[str]]]:
    return [(day.date, [n.text for k in day.kids for n in k.notices],
             [a.what for k in day.kids for a in k.action_items])
            for day in archive.recent_points(cfg, TODAY)]


def test_the_last_three_nights_give_all_their_points(tmp_path):
    cfg = _config(tmp_path)
    _night(cfg, 3, notice="Class photo on Friday", todos=(("Pay the trip", "2026-10-20"),))
    _night(cfg, 1, todos=(("Bring boots", "2026-10-12"),))

    assert _points(cfg) == [("2026-10-08", ["Class photo on Friday"], ["Pay the trip"]),
                            ("2026-10-10", [], ["Bring boots"])]


def test_an_older_night_gives_only_its_to_dos_not_yet_due(tmp_path):
    cfg = _config(tmp_path)
    _night(cfg, 9, notice="Autumn break next week",
           todos=(("Sign the permission slip", "2026-10-12"), ("Order photos", "2026-10-20")))
    _night(cfg, 5, todos=(("Pay the fee", "2026-10-14"), ("Bring boots", "2026-10-11")))

    # Those due later too: a Message tonight may settle one (#1435), though it isn't re-reminded.
    assert _points(cfg) == [("2026-10-02", [], ["Sign the permission slip", "Order photos"]),
                            ("2026-10-06", [], ["Pay the fee"])]
    assert archive.has_re_reminder(archive.recent_points(cfg, TODAY), TODAY)


def test_an_older_night_that_was_never_delivered_gives_nothing(tmp_path):
    cfg = _config(tmp_path)
    _night(cfg, 9, todos=(("Sign the permission slip", "2026-10-12"),), delivered=False)

    assert _points(cfg) == []


def test_only_a_to_do_due_tomorrow_makes_a_quiet_night_worth_a_brief(tmp_path):
    cfg = _config(tmp_path)
    _night(cfg, 1, todos=(("Bring boots", "2026-10-11"), ("Pay the trip", "2026-10-13")))
    assert not archive.has_re_reminder(archive.recent_points(cfg, TODAY), TODAY)

    _night(cfg, 2, todos=(("Sign the slip", "2026-10-12"),))
    assert archive.has_re_reminder(archive.recent_points(cfg, TODAY), TODAY)


@pytest.mark.parametrize("re_reminders", ["once", "daily"])
def test_a_to_do_without_a_date_is_never_reminded_again(tmp_path, re_reminders):
    cfg = _config(tmp_path)
    cfg.re_reminders = re_reminders
    _night(cfg, 9, todos=(("Bring spare clothes", None),))
    _night(cfg, 1, todos=(("Bring old newspapers", None),))

    points = archive.recent_points(cfg, TODAY)

    assert [a.what for day in points for k in day.kids for a in k.action_items] == ["Bring old newspapers"]
    assert not archive.has_re_reminder(points, TODAY, re_reminders)


# ── With re_reminders: daily (#1054), every evening until the evening before it is due

def _daily(tmp_path) -> Config:
    return Config.model_validate({**default_config(), "archive": {"dir": str(tmp_path)}, "re_reminders": "daily"})


def test_re_reminders_are_once_unless_the_household_chose_daily(tmp_path):
    assert _config(tmp_path).re_reminders == "once"
    assert _daily(tmp_path).re_reminders == "daily"


def test_with_daily_an_older_night_gives_every_to_do_not_yet_due(tmp_path):
    cfg = _daily(tmp_path)
    _night(cfg, 9, notice="Autumn break next week",
           todos=(("Sign the permission slip", "2026-10-12"), ("Order photos", "2026-10-20"),
                  ("Bring boots", "2026-10-11"), ("No date", "")))

    assert _points(cfg) == [("2026-10-02", [], ["Sign the permission slip", "Order photos"])]


def test_with_daily_a_to_do_due_later_makes_a_quiet_night_worth_a_brief(tmp_path):
    cfg = _daily(tmp_path)
    _night(cfg, 1, todos=(("Bring boots", "2026-10-11"),))
    assert not archive.has_re_reminder(archive.recent_points(cfg, TODAY), TODAY, "daily")

    _night(cfg, 2, todos=(("Pay the trip", "2026-10-15"),))
    points = archive.recent_points(cfg, TODAY)
    assert archive.has_re_reminder(points, TODAY, "daily")
    assert not archive.has_re_reminder(points, TODAY, "once")


# ── An older night's notices that name tomorrow (#1272)

def test_an_older_night_gives_its_notices_that_name_tomorrow(tmp_path):
    # A day's special hours told two weeks ahead still reach the evening before that day.
    cfg = _config(tmp_path)
    _night(cfg, 14, notice="Theme week: Mon 12 Oct 9:00–14:00, Tue 13 Oct 9:00–13:00")
    _night(cfg, 10, notice="Class photo on Wed 14 Oct")

    assert _points(cfg) == [("2026-09-27", ["Theme week: Mon 12 Oct 9:00–14:00, Tue 13 Oct 9:00–13:00"], [])]


@pytest.mark.parametrize("text, named", [
    ("2026-10-12 short day", True),
    ("ma 12.10. koulua klo 9.00–14.00", True),
    ("12.10.2026 koulua", True),
    ("10月12日 周一 09:00–14:00", True),
    ("10 月 12 号上课", True),
    ("Mon 12 Oct 9:00–14:00", True),
    ("October 12th: short day", True),
    ("12th of October", True),
    ("Monday: usual hours", False),
    ("12.11. retki", False),
    ("koulua klo 12.10 alkaen", False),
    ("10.–12.10. teemaviikko", False),
    ("2026-10-120", False),
    ("10月2日 周五", False),
    ("Oct 1", False),
    ("112 Oct", False),
])
def test_a_notice_names_a_day_by_its_day_and_month(text, named):
    assert archive.names_day(text, date(2026, 10, 12)) is named
