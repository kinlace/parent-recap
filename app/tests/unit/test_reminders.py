"""The earlier to-dos tonight's Brief reminds of, and the check that each is in it (reminders.py,
#1435): which are due, each once however many evenings told it, and what happens to those the model
reminds of, settles, changes or leaves out."""
from __future__ import annotations

from dataclasses import replace

import pytest

from conftest import default_config
from family_brief import same_day
from family_brief.actions import archive
from family_brief.brief import ActionItem, Brief, EarlierBrief, KidSection, RunNotes, parse
from family_brief.brief_text import TEXT
from family_brief.config import Config
from family_brief.reminders import Due, Settled, complete, still_open, without

EN = TEXT["en"]
TODAY = "2026-10-06"
TONIGHT = {"m-1", "m-2"}


def _item(what: str, by: str | None = "2026-10-08", refs: list[str] | None = None, **more) -> ActionItem:
    refs = ["letter"] if refs is None else refs
    return ActionItem(what, by=by, who="Either", refs=refs, ref_sources={r: ["wilma"] for r in refs}, **more)


def _night(day: str, *items: ActionItem, kid: str = "Mia") -> EarlierBrief:
    return EarlierBrief(day, [KidSection(kid, [], list(items))])


def _called(kid: str | None) -> str | None:
    return kid or EN.household


def _open(*nights: EarlierBrief, how: str = "daily") -> list[Due]:
    return still_open(list(nights), TODAY, how, EN, _called)


def _complete(brief: Brief, to_dos: list[Due]) -> Brief:
    complete(brief, to_dos, TONIGHT, EN, _called)
    return brief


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

    assert [d.told for d in _open(night, how=how) if d.now] == [[w] for w in expected]
    assert {d.told[0] for d in _open(night, how=how)} == {"tomorrow", "later"}  # what may be settled


def test_a_to_do_told_on_several_evenings_is_due_once_in_its_latest_words():
    reminders = _open(_night("2026-10-03", _item("Sign the slip"), _item("Order photos", "2026-10-13")),
                     _night("2026-10-04", _item("(Reminder) Sign the permission slip", repeats=["Sign the slip"])),
                     _night("2026-10-05", _item("（再提醒）Sign the permission slip")))

    assert [(d.id, d.told) for d in reminders] == [
        ("r1", ["Sign the slip", "Sign the permission slip"]), ("r2", ["Order photos"])]


def test_a_brief_from_before_that_changed_the_words_is_matched_by_its_message():
    reminders = _open(_night("2026-10-04", _item("Sign the slip")),
                     _night("2026-10-05", _item("(Reminder) Return the signed slip")))

    assert [d.told for d in reminders] == [["Sign the slip", "Return the signed slip"]]


def test_two_to_dos_of_one_letter_stay_two():
    letter = _night("2026-10-04", _item("Sign the slip"), _item("Pay 8 euros"))

    assert len(_open(letter)) == 2
    # Reworded, both: which is which makes no difference.
    assert len(_open(letter, _night("2026-10-05", _item("(Reminder) Return the slip"),
                                   _item("(Reminder) Pay the fee")))) == 2
    # Only one came again, in other words: nobody can tell which, so none is lost.
    assert {"Sign the slip", "Pay 8 euros"} <= {
        w for d in _open(letter, _night("2026-10-05", _item("(Reminder) Return the fee"))) for w in d.told}


def test_the_same_words_for_another_kid_or_day_are_another_to_do():
    assert len(_open(_night("2026-10-04", _item("Bring boots")), _night("2026-10-05", _item("Bring boots"), kid="Leo"),
                    _night("2026-10-05", _item("Bring boots", "2026-10-09")))) == 3


# ── What the model made of them

SLIP_AND_PHOTOS = _night("2026-10-05", _item("Sign the slip"), _item("Order photos", "2026-10-13", ["mail"]))


def test_one_the_model_leaves_out_is_added_as_the_earlier_brief_told_it():
    brief = _reply({"what": "(Reminder) Sign the slip", "by": "2026-10-08", "refs": ["letter"], "reminds": ["r1"]})

    _complete(brief, _open(SLIP_AND_PHOTOS))

    assert _told(brief) == [("Mia", "(Reminder) Sign the slip", "2026-10-08"),
                            ("Mia", "(Reminder) Order photos", "2026-10-13")]
    added = brief.kids[0].action_items[1]
    assert (added.who, added.refs, added.ref_sources) == ("Either", ["mail"], {"mail": ["wilma"]})
    assert brief.settled == []


def test_a_kid_the_model_left_out_gets_a_section():
    brief = _reply({"what": "Bring skates", "by": "2026-10-07", "refs": ["m-1"]}, kid="Leo")

    _complete(brief, _open(_night("2026-10-05", _item("Sign the slip"))))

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

    _complete(brief, _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == [("Mia", "(Reminder) Return the slip", "2026-10-08")]
    [again] = brief.kids[0].action_items
    assert again.repeats == ["Sign the slip"]
    assert again.refs == (item["refs"] if item["refs"] == ["letter"] or "reminds" not in item and not item["refs"]
                          else ["letter"]) or again.refs == ["letter"]


def test_one_a_message_of_tonight_shows_done_doesnt_come_and_is_noted():
    brief = _reply(settled=({"id": "r1", "refs": ["m-1"]},))

    _complete(brief, _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == []
    assert brief.settled == [Settled("Mia", "2026-10-08", ("Sign the slip",))]


def test_a_settling_message_named_as_a_lone_text_counts():
    brief = _complete(_reply(settled=({"id": "r1", "refs": "m-1"},)), _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == [] and len(brief.settled) == 1


@pytest.mark.parametrize("refs", [[], ["letter"], ["made-up"], None])
def test_one_settled_by_no_message_of_tonight_still_comes(refs):
    brief = _reply(settled=({"id": "r1", "refs": refs},))

    _complete(brief, _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == [("Mia", "(Reminder) Sign the slip", "2026-10-08")]
    assert brief.settled == []


def test_one_both_settled_and_reminded_of_is_open():
    brief = _reply({"what": "(Reminder) Sign the slip", "by": "2026-10-08", "refs": ["letter"], "reminds": ["r1"]},
                   settled=({"id": "r1", "refs": ["m-1"]},))

    _complete(brief, _open(_night("2026-10-05", _item("Sign the slip"))))

    assert len(_told(brief)) == 1 and brief.settled == []


@pytest.mark.parametrize("more, settled", [({}, ({"id": "r1", "refs": ["m-1"]},)), ({"reminds": ["r1"]}, ())])
def test_one_moved_tonight_comes_only_by_its_new_day(more, settled):
    brief = _reply({"what": "Sign the slip", "by": "2026-10-15", "refs": ["m-1"], **more}, settled=settled)

    _complete(brief, _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == [("Mia", "Sign the slip", "2026-10-15")]
    assert brief.settled == [Settled("Mia", "2026-10-08", ("Sign the slip",))]


def test_one_a_message_asks_for_again_comes_once():
    brief = _reply({"what": "Sign the slip", "by": "2026-10-08", "refs": ["m-1", "letter"]})

    _complete(brief, _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == [("Mia", "Sign the slip", "2026-10-08")]
    assert brief.settled == []


def test_one_action_item_cant_stand_for_reminders_due_on_other_days():
    brief = _reply({"what": "(Reminder) Slip and photos", "by": "2026-10-08", "refs": ["letter"],
                    "reminds": ["r1", "r2"]})

    _complete(brief, _open(SLIP_AND_PHOTOS))

    assert _told(brief)[1:] == [("Mia", "(Reminder) Order photos", "2026-10-13")]


# What the independent review of #1435 showed.

def test_in_once_mode_a_to_do_settled_days_ahead_is_noted_and_an_open_one_isnt_told():
    to_dos = _open(_night("2026-10-05", _item("Sign the slip"), _item("Order photos", "2026-10-13", ["mail"])), how="once")
    assert not any(d.now for d in to_dos)

    brief = _complete(_reply(settled=({"id": "r1", "why": "done", "refs": ["m-1"]},)), to_dos)

    assert _told(brief) == []
    assert brief.settled == [Settled("Mia", "2026-10-08", ("Sign the slip",))]


def test_one_not_due_for_a_reminder_that_no_message_asks_for_isnt_told():
    brief = _complete(_reply({"what": "Sign the slip", "by": "2026-10-08", "refs": ["letter"]},
                             {"what": "Bring skates", "by": "2026-10-08", "refs": ["m-1"]}),
                      _open(_night("2026-10-05", _item("Sign the slip")), how="once"))

    assert _told(brief) == [("Mia", "Bring skates", "2026-10-08")]


def test_one_not_due_for_a_reminder_asked_for_again_is_told_as_the_same_to_do():
    first = _night("2026-10-04", _item("Sign the slip"))
    brief = _complete(_reply({"what": "Hand in the missing slip", "by": None, "refs": ["m-1"], "reminds": ["r1"]}),
                      _open(first, how="once"))

    assert _told(brief) == [("Mia", "Hand in the missing slip", "2026-10-08")] and brief.settled == []
    assert [d.told for d in _open(first, EarlierBrief("2026-10-05", brief.kids))] == [
        ["Sign the slip", "Hand in the missing slip"]]


@pytest.mark.parametrize("by", [None, "8.10.2026", "Thursday"])
def test_one_asked_for_again_without_a_date_keeps_its_day_and_stays_open(by):
    brief = _complete(_reply({"what": "(Reminder) Sign the slip", "by": by, "refs": ["letter", "m-1"], "reminds": ["r1"]}),
                      _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == [("Mia", "(Reminder) Sign the slip", "2026-10-08")] and brief.settled == []


def test_one_told_as_two_stays_two_on_later_evenings():
    letter = _night("2026-10-03", _item("Return the slip and pay 8 euros"))
    brief = _complete(_reply({"what": "(Reminder) Return the slip", "by": "2026-10-08", "refs": ["letter"], "reminds": ["r1"]},
                             {"what": "(Reminder) Pay 8 euros", "by": "2026-10-08", "refs": ["letter"], "reminds": ["r1"]}),
                      _open(letter))
    again = _open(letter, EarlierBrief("2026-10-04", brief.kids))

    assert [d.told[-1] for d in again] == ["Return the slip", "Pay 8 euros"]
    # Settling the one leaves the other, also when told again since.
    later = EarlierBrief("2026-10-05", _complete(_reply(), again).kids)
    assert [d.told[-1] for d in _open(letter, EarlierBrief("2026-10-04", brief.kids), later)] == [
        "Return the slip", "Pay 8 euros"]
    slip = [Settled("Mia", d.by, tuple(d.told)) for d in again[:1]]
    left = [EarlierBrief(n.date, without(Brief(kids=n.kids), slip, EN, _called).kids)
            for n in (letter, EarlierBrief("2026-10-04", brief.kids), later)]
    assert [d.told[-1] for d in _open(*left)] == ["Pay 8 euros"]


def test_an_action_items_own_words_count_more_than_the_id_it_names():
    to_dos = _open(_night("2026-10-05", _item("Sign the slip"), _item("Pay 8 euros"), _item("Order photos", "2026-10-13", ["mail"])))
    brief = _complete(_reply(*({"what": f"(Reminder) {what}", "by": by, "refs": refs, "reminds": ["r1"]} for what, by, refs in (
        ("Sign the slip", "2026-10-08", ["letter"]), ("Pay 8 euros", "2026-10-08", ["letter"]),
        ("Order photos", "2026-10-13", ["mail"])))), to_dos)

    assert _told(brief) == [("Mia", "(Reminder) Sign the slip", "2026-10-08"), ("Mia", "(Reminder) Pay 8 euros", "2026-10-08"),
                            ("Mia", "(Reminder) Order photos", "2026-10-13")]
    assert [a.repeats for a in brief.kids[0].action_items] == [["Sign the slip"], ["Pay 8 euros"], ["Order photos"]]


def test_an_id_of_another_kids_to_do_that_nothing_else_agrees_with_is_ignored():
    brief = _complete(_reply({"what": "Bring skates", "by": "2026-10-07", "refs": ["m-1"], "reminds": ["r1"]}, kid="Leo"),
                      _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == [("Leo", "Bring skates", "2026-10-07"), ("Mia", "(Reminder) Sign the slip", "2026-10-08")]
    assert brief.settled == []


@pytest.mark.parametrize("kid", ["Leo", None, "Household"])
@pytest.mark.parametrize("refs", [["letter"], ["letter", "m-1"]])
def test_reminders_told_under_another_label_go_back_under_their_own_kids(kid, refs):
    both = [_night("2026-10-05", _item("Sign the slip")), _night("2026-10-05", _item("Sign the slip"), kid="Leo")]
    brief = _complete(_reply({"what": "(Reminder) Sign both slips", "by": "2026-10-08", "refs": refs, "reminds": ["r1", "r2"]},
                             kid=kid), _open(*both))

    assert sorted((k, by) for k, _, by in _told(brief)) == [("Leo", "2026-10-08"), ("Mia", "2026-10-08")]
    assert brief.settled == []
    assert len(_open(*both, EarlierBrief("2026-10-05", brief.kids))) == 2


def test_a_household_to_do_the_model_names_nobody_for_stays_one():
    night = _night("2026-10-04", _item("Sign the slip"), kid="Household")
    brief = _complete(_reply({"what": "(Reminder) Sign the slip", "by": "2026-10-08", "refs": ["letter"]}, kid=None), _open(night))

    assert len(_told(brief)) == 1
    assert len(_open(night, EarlierBrief("2026-10-05", brief.kids))) == 1


def test_a_message_that_moved_one_doesnt_settle_another_named_with_it():
    brief = _complete(_reply({"what": "(Reminder) Slip and photos", "by": "2026-10-08", "refs": ["letter", "mail", "m-1"],
                              "reminds": ["r1", "r2"]}), _open(SLIP_AND_PHOTOS))

    assert _told(brief)[1:] == [("Mia", "(Reminder) Order photos", "2026-10-13")] and brief.settled == []


def test_one_moved_for_two_kids_at_once_is_over_for_both():
    brief = _complete(_reply({"what": "Sign both slips", "by": "2026-10-15", "refs": ["letter", "m-1"], "reminds": ["r1", "r2"]},
                             kid="Household"),
                      _open(_night("2026-10-05", _item("Sign the slip")), _night("2026-10-05", _item("Sign the slip"), kid="Leo")))

    assert _told(brief) == [("Household", "Sign both slips", "2026-10-15")]
    assert {s.kid for s in brief.settled} == {"Mia", "Leo"}


@pytest.mark.parametrize("instead, settled", [((), 0), (({"what": "Sign the slip", "by": "2026-10-15", "refs": ["m-1"]},), 1)])
def test_a_changed_one_is_settled_only_when_the_brief_tells_what_changed(instead, settled):
    brief = _complete(_reply(*instead, settled=({"id": "r1", "why": "changed", "refs": ["m-1"]},)),
                      _open(_night("2026-10-05", _item("Sign the slip"))))

    assert len(brief.settled) == settled and len(_told(brief)) == 1


@pytest.mark.parametrize("by", ["2026-10-15", "2026-10-08", None])
def test_another_kids_own_to_do_in_the_same_words_doesnt_touch_this_kids(by):
    # Each Kid's teacher asks for a slip; the model names Mia's id on Leo's.
    brief = _complete(_reply({"what": "Sign the slip", "by": by, "refs": ["m-1"], "reminds": ["r1"]}, kid="Leo"),
                      _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == [("Leo", "Sign the slip", by), ("Mia", "(Reminder) Sign the slip", "2026-10-08")]
    assert brief.settled == []


def test_what_tonights_message_asks_the_whole_household_stays_beside_one_kids_reminder():
    brief = _complete(_reply({"what": "Sign the slip", "by": "2026-10-08", "refs": ["m-1"], "reminds": ["r1"]}, kid="Household"),
                      _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == [("Household", "Sign the slip", "2026-10-08"), ("Mia", "(Reminder) Sign the slip", "2026-10-08")]


def test_one_told_as_a_reminder_and_again_for_tonights_message_comes_once():
    brief = _complete(_reply({"what": "(Reminder) Sign the slip", "by": "2026-10-08", "refs": ["letter"], "reminds": ["r1"]},
                             {"what": "Sign the slip", "by": "2026-10-08", "refs": ["m-1"]}),
                      _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == [("Mia", "(Reminder) Sign the slip", "2026-10-08")]
    assert brief.kids[0].action_items[0].refs == ["letter", "m-1"]


@pytest.mark.parametrize("how", ["once", "daily"])
def test_one_that_changed_keeps_its_new_day_though_it_cites_only_the_old_message(how):
    brief = _complete(_reply({"what": "Sign the slip", "by": "2026-10-15", "refs": ["letter"], "reminds": ["r1"]},
                             settled=({"id": "r1", "why": "changed", "refs": ["m-1"]},)),
                      _open(_night("2026-10-05", _item("Sign the slip")), how=how))

    assert _told(brief) == [("Mia", "Sign the slip", "2026-10-15")] and len(brief.settled) == 1


def test_another_items_wrong_id_doesnt_settle_a_changed_one_whose_new_day_isnt_told():
    brief = _complete(_reply({"what": "Bring boots", "by": "2026-10-15", "refs": ["m-2"], "reminds": ["r1"]}, kid="Leo",
                             settled=({"id": "r1", "why": "changed", "refs": ["m-1"]},)),
                      _open(_night("2026-10-05", _item("Sign the slip"))))

    assert _told(brief) == [("Leo", "Bring boots", "2026-10-15"), ("Mia", "(Reminder) Sign the slip", "2026-10-08")]
    assert brief.settled == [] and brief.kids[0].action_items[0].refs == ["m-2"]


def test_one_first_told_by_a_brief_already_sent_today_may_be_settled_but_isnt_reminded_of():
    [old, new] = _open(_night("2026-10-05", _item("Sign the slip", "2026-10-07")),
                       _night(TODAY, _item("(Reminder) Return the slip", "2026-10-07", repeats=["Sign the slip"]),
                              _item("Bring skates", "2026-10-07", ["club"])))

    assert (old.told, old.now) == (["Sign the slip", "Return the slip"], True)
    assert (new.told, new.now) == (["Bring skates"], False)


def test_two_to_dos_told_as_one_come_once():
    to_dos = _open(_night("2026-10-04", _item("Sign the slip")), _night("2026-10-05", _item("Return the signed slip", refs=["m-9"])))
    brief = _complete(_reply({"what": "(Reminder) Return the signed slip", "by": "2026-10-08", "refs": ["m-9"],
                              "reminds": ["r1", "r2"]}), to_dos)

    assert _told(brief) == [("Mia", "(Reminder) Return the signed slip", "2026-10-08")]


def test_one_told_twice_in_the_same_words_in_one_brief_is_one():
    assert len(_open(_night("2026-10-05", _item("Sign the slip"), _item("Sign the slip")))) == 1


def test_an_evening_with_nothing_due_leaves_the_brief_as_it_is():
    brief = _reply({"what": "Bring skates", "by": "2026-10-07", "refs": ["m-1"]},
                   settled=({"id": "r1", "refs": ["m-1"]},))

    _complete(brief, [])

    assert _told(brief) == [("Mia", "Bring skates", "2026-10-07")] and brief.settled == []


# ── What the archive keeps of the settled ones

def _config(tmp_path, **more) -> Config:
    return Config.model_validate({**default_config(), "archive": {"dir": str(tmp_path)}, "re_reminders": "daily",
                                  "summary_language": "en", **more})


def _archive(cfg: Config, day: str, *items: ActionItem) -> None:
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
    archive.write_settled(cfg, "2026-10-04", [Settled("Mia", "2026-10-08", ("Sign the slip",))])
    _archive(cfg, "2026-10-04", _item("(Reminder) Sign the permission slip", repeats=["Sign the slip"]))
    _archive(cfg, "2026-10-05", _item("Sign the slip"))  # the teacher asked for it again

    assert _earlier(cfg) == [("2026-10-03", ["Order photos"]),
                             ("2026-10-04", ["(Reminder) Sign the permission slip"]), ("2026-10-05", ["Sign the slip"])]


def test_only_that_kids_to_do_of_that_day_is_settled(tmp_path):
    cfg = _config(tmp_path)
    _archive(cfg, "2026-10-04", _item("Sign the slip"), _item("Sign the slip", "2026-10-09"))
    archive.write_settled(cfg, "2026-10-05", [Settled("Leo", "2026-10-08", ("Sign the slip",))])
    archive.write_settled(cfg, "2026-10-05", [Settled("Mia", "2026-10-09", ("Sign the slip",))])

    assert [a.by for d in archive.recent_points(cfg, TODAY) for k in d.kids for a in k.action_items] == ["2026-10-08"]


def test_a_days_second_brief_takes_what_it_settled_out_of_the_days_first(tmp_path):
    cfg = _config(tmp_path)
    _archive(cfg, "2026-10-04", _item("Sign the slip"))
    _archive(cfg, "2026-10-05", _item("(Reminder) Return the slip", repeats=["Sign the slip"]), _item("Bring skates"))
    settled = [Settled("Mia", "2026-10-08", ("Sign the slip", "Return the slip"))]
    archive.write_settled(cfg, "2026-10-05", settled)
    archive.write(cfg, "2026-10-05", [], Brief(settled=settled), RunNotes(), [])

    assert _earlier(cfg) == [("2026-10-05", ["Bring skates"])]


def test_a_days_second_brief_settles_only_the_part_that_is_done(tmp_path):
    cfg = _config(tmp_path)
    _archive(cfg, "2026-10-04", _item("Return the slip and pay"))
    _archive(cfg, "2026-10-05", *(_item(f"(Reminder) {part}", repeats=["Return the slip and pay"])
                                  for part in ("Return the slip", "Pay 8 euros")))
    to_dos = still_open(archive.recent_points(cfg, "2026-10-05"), "2026-10-05", "daily", EN, _called)
    assert [d.told[-1] for d in to_dos] == ["Return the slip", "Pay 8 euros"]

    archive.write_settled(cfg, "2026-10-05", [Settled("Mia", d.by, tuple(d.told)) for d in to_dos[:1]])

    assert [d.told[-1] for d in still_open(archive.recent_points(cfg, TODAY), TODAY, "daily", EN, _called)] == ["Pay 8 euros"]


def test_a_day_with_two_briefs_keeps_a_reminder_they_worded_differently_once(tmp_path):
    cfg = _config(tmp_path)
    _archive(cfg, "2026-10-04", _item("Sign the slip"))
    _archive(cfg, "2026-10-05", _item("(Reminder) Return the slip", repeats=["Sign the slip"]))
    _archive(cfg, "2026-10-05", _item("(Reminder) Give the slip to the teacher", repeats=["Sign the slip", "Return the slip"]))

    [to_do] = still_open(archive.recent_points(cfg, TODAY), TODAY, "daily", EN, _called)

    assert to_do.told[-1] == "Give the slip to the teacher"


def test_a_day_with_two_briefs_in_a_language_without_a_reviewed_table_keeps_a_reworded_reminder_once():
    def evening(*items: ActionItem) -> same_day.Evening:
        return same_day.Evening([], Brief(kids=[KidSection("Mia", [], list(items))]), RunNotes(), [], True)

    joined = same_day.join(evening(_item("(Påminnelse) Lämna lappen")),
                           evening(_item("(Påminnelse) Ge läraren lappen", repeats=["Lämna lappen"])),
                           ("(Påminnelse) ",))

    assert _told(joined.brief) == [("Mia", "(Påminnelse) Ge läraren lappen", "2026-10-08")]


def test_a_settled_household_to_do_stays_away_when_the_briefs_language_changes(tmp_path):
    cfg = _config(tmp_path)
    archive.write(cfg, "2026-10-04", [], Brief(kids=[KidSection("Household", [], [_item("Sign the slip")])]), RunNotes(), [])
    archive.write_settled(cfg, "2026-10-05", [Settled("Household", "2026-10-08", ("Sign the slip",))])

    for language in ("en", "zh", "fi"):
        assert _earlier(_config(tmp_path, summary_language=language)) == []


def test_a_prefix_in_a_language_without_a_reviewed_table_is_known():
    swedish = replace(EN, re_reminder="(Påminnelse) ")
    brief = Brief(kids=[KidSection("Mia", [], [_item("Lämna lappen"), _item("(Påminnelse) Lämna lappen")])])

    left = without(brief, [Settled("Mia", "2026-10-08", ("Lämna lappen",))], swedish, _called)

    assert _told(left) == []


def test_the_words_a_re_reminder_repeats_are_archived(tmp_path):
    cfg = _config(tmp_path)
    _archive(cfg, "2026-10-04", _item("Sign the slip"))
    _archive(cfg, "2026-10-05", _item("(Reminder) Return it", refs=[], repeats=["Sign the slip"]))

    points = archive.recent_points(cfg, TODAY)

    assert [d.told for d in still_open(points, TODAY, "daily", EN, _called)] == [["Sign the slip", "Return it"]]
    assert "repeats" not in str(points[-1].for_prompt())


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
