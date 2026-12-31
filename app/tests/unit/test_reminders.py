"""The earlier to-dos tonight's Brief reminds of, and the check that each is in it (reminders.py,
#1435): which are due, each once however many evenings told it, and what happens to those the model
reminds of, settles, changes or leaves out."""
from __future__ import annotations

import pytest

from conftest import default_config
from family_brief.actions import archive
from family_brief.brief import ActionItem, Brief, EarlierBrief, KidSection, parse
from family_brief.brief_text import TEXT
from family_brief.config import Config
from family_brief.reminders import Due, Settled, complete, due

EN = TEXT["en"]
TODAY = "2026-10-06"
TONIGHT = {"m-1", "m-2"}


def _item(what: str, by: str | None = "2026-10-08", refs: list[str] | None = None, **more) -> ActionItem:
    refs = ["letter"] if refs is None else refs
    return ActionItem(what, by=by, who="Either", refs=refs, ref_sources={r: ["wilma"] for r in refs}, **more)


def _night(day: str, *items: ActionItem, kid: str = "Mia") -> EarlierBrief:
    return EarlierBrief(day, [KidSection(kid, [], list(items))])


def _due(*nights: EarlierBrief, how: str = "daily") -> list[Due]:
    return due(list(nights), TODAY, how, EN, lambda kid: kid)


def _reply(*items: dict, settled: tuple[dict, ...] = (), kid: str = "Mia") -> Brief:
    return parse({"per_kid": [{"kid": kid, "notices": [], "action_items": list(items)}], "calendar_events": [],
                  "message_digest": "", "settled_reminders": list(settled)})


def _told(brief: Brief) -> list[tuple[str | None, str, str | None]]:
    return [(k.kid, a.what, a.by) for k in brief.kids for a in k.action_items]


# ── Which are due

@pytest.mark.parametrize("how, expected", [("once", ["tomorrow"]), ("daily", ["tomorrow", "later"])])
def test_what_is_due_is_the_households_choice(how, expected):
    night = _night("2026-10-05", _item("past", "2026-10-05"), _item("today", "2026-10-06"),
                   _item("tomorrow", "2026-10-07"), _item("later", "2026-10-20"), _item("undated", None),
                   _item("unreadable", "this week"))

    assert [d.told for d in _due(night, how=how)] == [[w] for w in expected]


def test_a_to_do_told_on_several_evenings_is_due_once_in_its_latest_words():
    reminders = _due(_night("2026-10-03", _item("Sign the slip"), _item("Order photos", "2026-10-13")),
                     _night("2026-10-04", _item("(Reminder) Sign the permission slip", repeats=["Sign the slip"])),
                     _night("2026-10-05", _item("（再提醒）Sign the permission slip")))

    assert [(d.id, d.told) for d in reminders] == [
        ("r1", ["Sign the slip", "Sign the permission slip"]), ("r2", ["Order photos"])]


def test_a_brief_from_before_that_changed_the_words_is_matched_by_its_message():
    reminders = _due(_night("2026-10-04", _item("Sign the slip")),
                     _night("2026-10-05", _item("(Reminder) Return the signed slip")))

    assert [d.told for d in reminders] == [["Sign the slip", "Return the signed slip"]]


def test_two_to_dos_of_one_letter_stay_two():
    letter = _night("2026-10-04", _item("Sign the slip"), _item("Pay 8 euros"))

    assert len(_due(letter)) == 2
    # Reworded, both: which is which makes no difference.
    assert len(_due(letter, _night("2026-10-05", _item("(Reminder) Return the slip"),
                                   _item("(Reminder) Pay the fee")))) == 2
    # Only one came again, in other words: nobody can tell which, so none is lost.
    assert {"Sign the slip", "Pay 8 euros"} <= {
        w for d in _due(letter, _night("2026-10-05", _item("(Reminder) Return the fee"))) for w in d.told}


def test_the_same_words_for_another_kid_or_day_are_another_to_do():
    assert len(_due(_night("2026-10-04", _item("Bring boots")), _night("2026-10-05", _item("Bring boots"), kid="Leo"),
                    _night("2026-10-05", _item("Bring boots", "2026-10-09")))) == 3


# ── What the model made of them

SLIP_AND_PHOTOS = _night("2026-10-05", _item("Sign the slip"), _item("Order photos", "2026-10-13", ["mail"]))


def test_one_the_model_leaves_out_is_added_as_the_earlier_brief_told_it():
    brief = _reply({"what": "(Reminder) Sign the slip", "by": "2026-10-08", "refs": ["letter"], "reminds": ["r1"]})

    complete(brief, _due(SLIP_AND_PHOTOS), TONIGHT, EN)

    assert _told(brief) == [("Mia", "(Reminder) Sign the slip", "2026-10-08"),
                            ("Mia", "(Reminder) Order photos", "2026-10-13")]
    added = brief.kids[0].action_items[1]
    assert (added.who, added.refs, added.ref_sources) == ("Either", ["mail"], {"mail": ["wilma"]})
    assert brief.settled == []


def test_a_kid_the_model_left_out_gets_a_section():
    brief = _reply({"what": "Bring skates", "by": "2026-10-07", "refs": ["m-1"]}, kid="Leo")

    complete(brief, _due(_night("2026-10-05", _item("Sign the slip"))), TONIGHT, EN)

    assert _told(brief) == [("Leo", "Bring skates", "2026-10-07"), ("Mia", "(Reminder) Sign the slip", "2026-10-08")]


@pytest.mark.parametrize("item", [
    {"what": "(Reminder) Return the slip", "by": "2026-10-08", "refs": ["letter"], "reminds": ["r1"]},
    {"what": "(Reminder) Return the slip", "by": "2026-10-08", "refs": ["letter"], "reminds": "r1"},
    {"what": "(Reminder) Return the slip", "by": None, "refs": [], "reminds": ["r1"]},
    {"what": "Return the slip", "by": "2026-10-09", "refs": ["made-up"], "reminds": ["r1", "r9"]},
    {"what": "(Reminder) Return the slip", "by": "2026-10-08", "refs": ["letter"]},
    {"what": "(Reminder) Return the slip", "by": "2026-10-08", "refs": []},
])
def test_one_the_model_reminds_of_comes_once_with_its_own_day_and_message(item):
    brief = _reply(item)

    complete(brief, _due(_night("2026-10-05", _item("Sign the slip"))), TONIGHT, EN)

    assert _told(brief) == [("Mia", "(Reminder) Return the slip", "2026-10-08")]
    [again] = brief.kids[0].action_items
    assert again.repeats == ["Sign the slip"]
    assert again.refs == (item["refs"] if item["refs"] == ["letter"] or "reminds" not in item and not item["refs"]
                          else ["letter"]) or again.refs == ["letter"]


def test_one_a_message_of_tonight_shows_done_doesnt_come_and_is_noted():
    brief = _reply(settled=({"id": "r1", "refs": ["m-1"]},))

    complete(brief, _due(_night("2026-10-05", _item("Sign the slip"))), TONIGHT, EN)

    assert _told(brief) == []
    assert brief.settled == [Settled("Mia", "2026-10-08", ("Sign the slip",))]


@pytest.mark.parametrize("refs", [[], ["letter"], ["made-up"], None])
def test_one_settled_by_no_message_of_tonight_still_comes(refs):
    brief = _reply(settled=({"id": "r1", "refs": refs},))

    complete(brief, _due(_night("2026-10-05", _item("Sign the slip"))), TONIGHT, EN)

    assert _told(brief) == [("Mia", "(Reminder) Sign the slip", "2026-10-08")]
    assert brief.settled == []


def test_one_both_settled_and_reminded_of_is_open():
    brief = _reply({"what": "(Reminder) Sign the slip", "by": "2026-10-08", "refs": ["letter"], "reminds": ["r1"]},
                   settled=({"id": "r1", "refs": ["m-1"]},))

    complete(brief, _due(_night("2026-10-05", _item("Sign the slip"))), TONIGHT, EN)

    assert len(_told(brief)) == 1 and brief.settled == []


@pytest.mark.parametrize("more, settled", [({}, ({"id": "r1", "refs": ["m-1"]},)), ({"reminds": ["r1"]}, ())])
def test_one_moved_tonight_comes_only_by_its_new_day(more, settled):
    brief = _reply({"what": "Sign the slip", "by": "2026-10-15", "refs": ["m-1"], **more}, settled=settled)

    complete(brief, _due(_night("2026-10-05", _item("Sign the slip"))), TONIGHT, EN)

    assert _told(brief) == [("Mia", "Sign the slip", "2026-10-15")]
    assert brief.settled == [Settled("Mia", "2026-10-08", ("Sign the slip",))]


def test_one_a_message_asks_for_again_comes_once():
    brief = _reply({"what": "Sign the slip", "by": "2026-10-08", "refs": ["m-1", "letter"]})

    complete(brief, _due(_night("2026-10-05", _item("Sign the slip"))), TONIGHT, EN)

    assert _told(brief) == [("Mia", "Sign the slip", "2026-10-08")]
    assert brief.settled == []


def test_one_action_item_cant_stand_for_reminders_due_on_other_days():
    brief = _reply({"what": "(Reminder) Slip and photos", "by": "2026-10-08", "refs": ["letter"],
                    "reminds": ["r1", "r2"]})

    complete(brief, _due(SLIP_AND_PHOTOS), TONIGHT, EN)

    assert _told(brief)[1:] == [("Mia", "(Reminder) Order photos", "2026-10-13")]


def test_an_evening_with_nothing_due_leaves_the_brief_as_it_is():
    brief = _reply({"what": "Bring skates", "by": "2026-10-07", "refs": ["m-1"]},
                   settled=({"id": "r1", "refs": ["m-1"]},))

    complete(brief, [], TONIGHT, EN)

    assert _told(brief) == [("Mia", "Bring skates", "2026-10-07")] and brief.settled == []


# ── What the archive keeps of the settled ones

def _config(tmp_path, **more) -> Config:
    return Config.model_validate({**default_config(), "archive": {"dir": str(tmp_path)}, "re_reminders": "daily",
                                  "summary_language": "en", **more})


def _archive(cfg: Config, day: str, *items: ActionItem) -> None:
    from family_brief.brief import RunNotes
    archive.write(cfg, day, [], Brief(kids=[KidSection("Mia", [], list(items))]), RunNotes(), [])


def _earlier(cfg: Config) -> list[tuple[str, list[str]]]:
    points = [(d.date, [a.what for k in d.kids for a in k.action_items]) for d in archive.recent_points(cfg, TODAY)]
    nights = [(n.date, [a.what for k in n.brief.kids for a in k.action_items])
              for n in archive.earlier_nights(cfg, TODAY)]
    assert points == [n for n in nights if n[1]]
    return points


def test_a_settled_to_do_is_gone_from_the_evenings_before_and_not_from_later_ones(tmp_path):
    cfg = _config(tmp_path)
    _archive(cfg, "2026-10-03", _item("Sign the slip"), _item("Order photos", "2026-10-13"))
    _archive(cfg, "2026-10-04", _item("(Reminder) Sign the permission slip", repeats=["Sign the slip"]))
    archive.write_settled(cfg, "2026-10-04", [Settled("Mia", "2026-10-08", ("Sign the slip",))])
    _archive(cfg, "2026-10-05", _item("Sign the slip"))  # the teacher asked for it again

    assert _earlier(cfg) == [("2026-10-03", ["Order photos"]),
                             ("2026-10-04", ["(Reminder) Sign the permission slip"]), ("2026-10-05", ["Sign the slip"])]


def test_only_that_kids_to_do_of_that_day_is_settled(tmp_path):
    cfg = _config(tmp_path)
    _archive(cfg, "2026-10-04", _item("Sign the slip"), _item("Sign the slip", "2026-10-09"))
    archive.write_settled(cfg, "2026-10-05", [Settled("Leo", "2026-10-08", ("Sign the slip",))])
    archive.write_settled(cfg, "2026-10-05", [Settled("Mia", "2026-10-09", ("Sign the slip",))])

    assert [a.by for d in archive.recent_points(cfg, TODAY) for k in d.kids for a in k.action_items] == ["2026-10-08"]


def test_a_damaged_or_unwritable_file_of_settled_to_dos_costs_only_that(tmp_path, monkeypatch):
    cfg = _config(tmp_path)
    _archive(cfg, "2026-10-04", _item("Sign the slip"))
    for damaged in ("{not json", "[1]", '{"a": 1}', "null"):
        (cfg.archive.resolved_dir() / "2026-10-05.settled.json").write_text(damaged)
        assert _earlier(cfg) == [("2026-10-04", ["Sign the slip"])]

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(archive, "_write_whole", full)
    archive.write_settled(cfg, "2026-10-05", [Settled("Mia", "2026-10-08", ("Sign the slip",))])


def test_a_hosted_households_old_settled_to_dos_are_deleted(tmp_path):
    cfg = _config(tmp_path, hosted=True)
    archive.write_settled(cfg, "2020-01-01", [Settled("Mia", "2020-01-02", ("Sign the slip",))])

    archive.prune(cfg)

    assert not list(cfg.archive.resolved_dir().glob("*.settled.json"))
