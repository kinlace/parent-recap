"""The model's citations checked against what the program supplied (citations), on Briefs parsed
from the model's reply."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import pytest

from family_brief.brief import Brief, Citations, EarlierBrief, parse
from family_brief.citations import keep_links, resolve
from family_brief.collectors.base import Message


def msg(source: str, ext_id: str, minute: int = 0, body: str = "", subject: str | None = None,
        url: str | None = None, metadata: dict | None = None) -> Message:
    return Message(source=source, external_id=ext_id, timestamp=datetime(2026, 9, 27, 18, minute, tzinfo=timezone.utc),
                   subject=subject, body=body, url=url, metadata=metadata or {})


MESSAGES = [msg("wilma", "w-55"), msg("whatsapp", "wa-2"), msg("gmail", "g-101")]


def brief(notices: list | None = None, action_items: list | None = None, events: list | None = None) -> Brief:
    return parse({"per_kid": [{"kid": "Mia", "notices": notices or [], "action_items": action_items or []}],
                  "calendar_events": events or []})


def earlier(*action_items: object, kid: str = "Leo") -> list[EarlierBrief]:
    return [EarlierBrief.from_json({"date": "2026-09-26", "per_kid": [{"kid": kid, "action_items": list(action_items)}]})]


# ── Notices and Action Items

def test_each_entry_gets_the_sources_of_its_resolving_refs():
    b = brief(notices=[{"text": "koe", "refs": ["w-55"]}, {"text": "made up", "refs": ["w-999"]}],
              action_items=[{"what": "sign", "refs": ["wa-2", "g-101", "nope"]}, {"what": "uncited"},
                            {"what": "odd refs", "refs": "w-55"}])

    counts = resolve(b, MESSAGES, [], [], [])

    entries = list(b.entries())
    assert [(e.source, e.verified) for e in entries] == \
        [(["wilma"], True), ([], False), (["gmail", "whatsapp"], True), ([], False), ([], False)]
    assert entries[2].ref_sources == {"wa-2": ["whatsapp"], "g-101": ["gmail"]}
    assert [e.refs for e in entries][3:] == [[], []]  # stored even when empty
    assert counts == Citations(entries=5, unverified=3, legacy=0)


def test_calendar_events_and_queued_events_can_be_cited():
    b = brief(notices=[{"text": "clash", "refs": ["x1", "g-101"]}, {"text": "match", "refs": ["mc-1"]},
                       {"text": "queued without a source", "refs": ["q-1"]}])

    resolve(b, MESSAGES, [{"id": "x1"}, {"id": None}],
            [{"external_id": "mc-1", "source": "myclub"}, {"external_id": "q-1"}], [])

    assert [e.source for e in b.entries()] == [["calendar", "gmail"], ["myclub"], ["calendar"]]


# ── Moving and cancelling an event Parent Recap added (ADR 0064)

SNAPSHOT = [{"id": "fb1", "start": "2026-10-01T08:30:00+03:00", "added_by_parent_recap": True},
            {"id": "fb2", "start": "2026-10-02", "added_by_parent_recap": True},
            {"id": "k1", "start": "2026-10-01T08:30:00+03:00"}]


def test_only_an_event_parent_recap_added_is_moved_and_each_once():
    b = parse({"calendar_events": [
        {"title": "trip", "start": "2026-10-01T09:00", "refs": ["g-101"], "replaces": "fb1"},
        {"title": "again", "start": "2026-10-01T10:00", "refs": ["g-101"], "replaces": "fb1"},
        {"title": "theirs", "start": "2026-10-02T09:00", "refs": ["g-101"], "replaces": "k1"},
        {"title": "made up", "start": "2026-10-03T09:00", "refs": ["g-101"], "replaces": "nope"},
    ]})

    resolve(b, MESSAGES, SNAPSHOT, [], [])

    assert [ev.replaces for ev in b.events] == ["fb1", None, None, None]


def test_only_a_cancellation_of_an_event_parent_recap_added_citing_tonights_messages_is_kept():
    b = parse({"calendar_events": [{"title": "trip", "start": "2026-10-01T09:00", "refs": ["g-101"],
                                    "replaces": "fb1"}],
               "cancelled_calendar_events": [
                   {"id": "fb1", "refs": ["g-101"]},           # moved already
                   {"id": "fb2", "refs": ["fb2"]},             # cites no message
                   {"id": "k1", "refs": ["g-101"]},            # not Parent Recap's
                   {"id": "fb2", "refs": ["wa-2", "fb2"]},
                   {"id": "fb2", "refs": ["wa-2"]},            # twice
                   {"refs": ["wa-2"]},                         # no id
               ]})

    resolve(b, MESSAGES, SNAPSHOT, [], [])

    assert [(c.id, c.ref_sources) for c in b.cancelled] == [("fb2", {"wa-2": ["whatsapp"]})]


# One evening has Mia's forest trip and Leo's swimming, both added by Parent Recap (#1316).
KIDS_SNAPSHOT = [
    {"id": "trip", "start": "2026-10-01T08:30:00+03:00", "kid": "Mia", "added_by_parent_recap": True},
    {"id": "swim", "start": "2026-10-01T17:00:00+03:00", "kid": "Leo", "added_by_parent_recap": True},
    {"id": "all", "start": "2026-10-03", "added_by_parent_recap": True},
]


def test_a_move_is_kept_only_for_the_same_kid_and_a_day_near_the_old_one():
    b = parse({"calendar_events": [
        {"kid": "Mia", "title": "trip", "start": "2026-10-01T09:00", "refs": ["g-101"], "replaces": "swim"},
        {"kid": "Mia", "title": "trip", "start": "2026-10-16T09:00", "refs": ["g-101"], "replaces": "trip"},
        {"kid": "Leo", "title": "all", "start": "2026-10-17", "refs": ["g-101"], "replaces": "all"},  # no Kid: any
        {"kid": "Leo", "title": "swim", "start": "2026-10-02T17:00", "refs": ["g-101"], "replaces": "swim"},
    ]})

    resolve(b, MESSAGES, KIDS_SNAPSHOT, [], [])

    # Another Kid's, and 15 days off, are added as new events; 14 days off is still a move.
    assert [ev.replaces for ev in b.events] == [None, None, "all", "swim"]
    assert b.left == ["swim", "trip"]


def test_a_cancellation_is_kept_only_for_the_same_kid_near_the_message():
    b = parse({"cancelled_calendar_events": [
        {"id": "trip", "kid": "Leo", "refs": ["g-101"]},     # another Kid's
        {"id": "far", "refs": ["g-101"]},                     # more than 14 days after the message
        {"id": "swim", "kid": "Leo", "refs": ["g-101"]},
        {"id": "all", "refs": ["g-101"]},
    ]})
    far = {"id": "far", "start": "2026-10-12", "added_by_parent_recap": True}

    resolve(b, MESSAGES, [*KIDS_SNAPSHOT, far], [], [])

    assert [c.id for c in b.cancelled] == ["swim", "all"]
    assert b.left == ["trip", "far"]


def test_a_night_cancels_at_most_three_events_and_leaves_the_rest():
    snapshot = [{"id": f"fb{i}", "start": f"2026-10-0{i}", "added_by_parent_recap": True} for i in range(1, 6)]
    b = parse({"cancelled_calendar_events": [{"id": f"fb{i}", "refs": ["g-101"]} for i in range(1, 6)]})

    resolve(b, MESSAGES, snapshot, [], [])

    assert [c.id for c in b.cancelled] == ["fb1", "fb2", "fb3"]
    assert b.left == ["fb4", "fb5"]


EARLIER = earlier(
    {"what": "books", "by": "2026-09-28", "refs": ["g-90"], "ref_sources": {"g-90": ["gmail"]}},
    {"what": "fee", "by": "2026-09-28", "refs": ["g-404", "wa-7"], "ref_sources": {"wa-7": ["whatsapp"]}},
    {"what": "odd", "refs": [], "ref_sources": ["not", "a", "dict"]},
)


def test_a_re_reminder_borrows_only_the_refs_that_resolved_back_then():
    b = brief(action_items=[{"what": "（再提醒）books", "refs": ["g-90"]},
                            {"what": "（再提醒）fee", "refs": ["g-404"]},
                            {"what": "(Reminder) both", "refs": ["g-404", "wa-7"]}])

    counts = resolve(b, [], [], [], EARLIER)

    assert [(e.source, e.verified) for e in b.entries()] == \
        [(["gmail"], True), ([], False), (["whatsapp"], True)]
    assert counts == Citations(entries=3, unverified=1, legacy=0)


@pytest.mark.parametrize("old_item", [{"what": "books"}, "books"], ids=["without refs", "a bare string"])
def test_an_unverified_re_reminder_is_legacy_while_old_shape_briefs_are_fed_in(old_item):
    b = brief(action_items=[{"what": "（再提醒）books", "by": "2026-09-28", "refs": []}, {"what": "new bag", "refs": []},
                            {"what": "Muistutus ei", "refs": []}])

    counts = resolve(b, [], [], [], earlier(old_item))

    assert [(e.verified, e.legacy) for e in b.entries()] == [(False, True), (False, False), (False, False)]
    assert counts == Citations(entries=3, unverified=2, legacy=1)


def test_a_re_reminder_of_an_uncited_new_shape_item_is_not_legacy():
    b = brief(action_items=[{"what": "（再提醒）fee", "by": "2026-09-28", "refs": []}])

    counts = resolve(b, [], [], [], earlier({"what": "fee", "refs": []}))

    assert counts == Citations(entries=1, unverified=1, legacy=0)


# ── The link to an Action Item's Message, and one without a date (#1361)

GMAIL_LINK = "https://mail.google.com/mail/u/0/#search/rfc822msgid:retki@kilo.example.fi"
WILMA_LINK = "https://espoo.inschool.fi/!7731905/messages/812"
LINKED = [
    msg("gmail", "g-1", url=GMAIL_LINK), msg("whatsapp", "wa-1"), msg("gmail", "g-2", url="javascript:alert(1)"),
    msg("wilma", "w-1", metadata={"wilma_kind": "message", "raw_id": 812, "student_number": "7731905",
                                  "wilma_url": "https://espoo.inschool.fi"})]


def action_items(b: Brief) -> list:
    return [a for kid in b.kids for a in kid.action_items]


def test_an_action_item_links_to_the_first_message_it_cites_whose_source_has_a_link():
    b = brief(action_items=[
        {"what": "sign", "refs": ["wa-1", "w-1", "g-1"]}, {"what": "pay", "refs": ["g-1"]},
        {"what": "bring", "refs": ["wa-1"]}, {"what": "odd", "refs": ["g-2", "nope"]}, {"what": "uncited"},
        # A link the model writes itself is never read.
        {"what": "steered", "refs": ["wa-1"], "link": "https://evil.example", "ref_links": {"wa-1": "https://evil.example"}},
    ])

    resolve(b, LINKED, [], [], [])

    assert [a.link for a in action_items(b)] == [WILMA_LINK, GMAIL_LINK, None, None, None, None]


def test_a_re_reminder_keeps_the_link_its_earlier_item_had():
    b = brief(action_items=[{"what": "（再提醒）books", "by": "2026-09-28", "refs": ["wa-9", "g-90"]},
                            {"what": "fee", "by": "2026-09-28", "refs": ["wa-9"]}])

    resolve(b, [], [], [], earlier({"what": "books", "by": "2026-09-28", "refs": ["wa-9", "g-90"],
                                    "ref_links": {"g-90": GMAIL_LINK}}))

    assert [a.link for a in action_items(b)] == [GMAIL_LINK, None]


def test_an_action_item_without_a_date_is_told_once():
    before = earlier({"what": "bring spare clothes", "refs": ["w-9"]},
                     {"what": "return the slip", "by": "2026-09-28", "refs": ["w-8"]}, kid="Mia")
    b = brief(action_items=[
        {"what": "(Reminder) bring spare clothes", "refs": ["w-9"]},   # as it was
        {"what": "pack spare clothes", "refs": ["w-9"]},               # in other words
        {"what": "bring spare clothes", "refs": ["w-9", "w-1"]},       # a message tonight asks again
        {"what": "bring spare clothes", "by": "2026-09-30", "refs": ["w-9"]},
        {"what": "(Reminder) return the slip", "refs": ["w-8"]},       # the model lost its date
        {"what": "something new", "refs": []},
    ])

    counts = resolve(b, LINKED, [], [], before)

    assert [(a.what, a.by) for a in action_items(b)] == [
        ("bring spare clothes", None), ("bring spare clothes", "2026-09-30"),
        ("(Reminder) return the slip", "2026-09-28"), ("something new", None)]
    assert counts.entries == 4


@pytest.mark.parametrize("kid, item", [
    ("Mia", {"what": "bring spare clothes", "refs": ["w-9"]}),  # the same letter's other request
    ("Mia", {"what": "return the slip", "refs": ["w-8"]}),      # the same words about another letter
    ("Leo", {"what": "return the slip", "refs": ["w-9"]}),      # the other Kid's
], ids=["other words", "other message", "other kid"])
def test_a_to_do_without_a_date_never_gets_another_ones(kid, item):
    before = earlier({"what": "return the slip", "by": "2026-09-28", "refs": ["w-9"]}, kid="Mia")
    b = parse({"per_kid": [{"kid": kid, "notices": [], "action_items": [item]}]})

    resolve(b, [], [], [], before)

    assert [(a.what, a.by) for a in action_items(b)] == [(item["what"], None)]


# ── Calendar events

def test_an_event_citing_none_of_tonights_messages_is_dropped(caplog):
    b = brief(events=[{"title": "Payment meeting", "start": "2026-10-01T18:00", "refs": ["w-invented"]},
                      {"title": "No refs", "start": "2026-10-01T18:00"},
                      {"title": "Odd refs", "start": "2026-10-01T18:00", "refs": "w-55"}])

    with caplog.at_level(logging.WARNING):
        resolve(b, MESSAGES, [], [], [])

    assert b.events == []
    assert sum("no message it cites" in r.getMessage() for r in caplog.records) == 3


def test_an_event_takes_its_identity_from_the_earliest_message_it_cites():
    messages = [msg("gmail", "g-100", minute=30), msg("wilma", "w-55", minute=10), msg("whatsapp", "w-55", minute=10)]
    b = brief(events=[{"title": "Koe", "start": "2026-10-05T09:00", "refs": ["g-100", "w-55", "x"],
                       "source": "gmail", "external_id": "made-up"}])

    resolve(b, messages, [], [], [])

    [ev] = b.events
    assert (ev.source, ev.external_id) == ("whatsapp", "w-55")  # same time: by Source name
    assert ev.ref_sources == {"g-100": ["gmail"], "w-55": ["whatsapp", "wilma"]}


def test_an_event_keeps_only_the_links_its_cited_messages_have():
    messages = [msg("gmail", "g-101", body="Route map: https://kilo.example.fi/retki/map.", subject="Retki"),
                msg("whatsapp", "wa-3", body="Pay at https://pay-kilo.example.com/login")]
    b = brief(events=[{"title": "Retki www.pay-kilo.example.com", "location": "Nuuksio (see pay-kilo.example.com)",
                       "description": "Map: https://kilo.example.fi/retki/map. Pay: https://pay-kilo.example.com/login",
                       "kid": None, "refs": ["g-101"]}])

    resolve(b, messages, [], [], [])

    [ev] = b.events
    assert (ev.title, ev.location) == ("Retki ", "Nuuksio (see )")
    assert ev.description == "Map: https://kilo.example.fi/retki/map. Pay: "
    assert ev.kid is None


# ── Links

@pytest.mark.parametrize("text, allowed, kept", [
    ("See https://Kilo.example.fi/map.", "see https://kilo.example.fi/map", "See https://Kilo.example.fi/map."),
    ("Mail mailto:opettaja@koulu.fi today", "Write to MAILTO:opettaja@koulu.fi","Mail mailto:opettaja@koulu.fi today"),
    ("Mail mailto:x@evil.fi today", "", "Mail  today"),
    ("Pay at www.pay.example.com!", "", "Pay at !"),               # the trailing punctuation stays
    ("Eväät.Sadevaatteet, lupa.pdf", "", "Eväät.Sadevaatteet, lupa.pdf"),  # only looks like a domain
])
def test_keep_links_drops_links_the_allowed_text_lacks(text, allowed, kept):
    assert keep_links(text, allowed) == kept
