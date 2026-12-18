"""Personal Notes (#1226): which messages went to this Household about one of its Kids, as the
program decides from the Source's record (Wilma's and eVaka's addressee count, the line
sent_to_everyone draws), and the program's safety net after the model's reply: a note on a message
that isn't personal is an ordinary Notice, a personal message the model left out gets the program's
own line, and a personal message held back from the AI is listed with the Personal Notes, not
under the Held-back Messages. The Brief's section itself is in test_render.py, and the evening
run's in tests/e2e/test_nightly_personal_notes.py."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from conftest import evaka_sensitive_thread, evaka_thread
from family_brief import held_back, personal_notes, summarize
from family_brief.brief import Brief, KidSection, Notice, PersonalNote, from_archive, parse, to_archive, RunNotes
from family_brief.collectors import wilma as wilma_source
from family_brief.collectors.base import Message
from family_brief.eval.cases import BUNDLED, load_cases
from family_brief.sources.fi.evaka import collector as evaka

AT = datetime(2026, 10, 13, 12, 0, tzinfo=timezone.utc)
TENANT = "https://kilo.inschool.fi"
PRAISE = "Aino on tehnyt hienoa työtä matematiikassa."
BULLIED = "Ainoa on kiusattu välitunneilla."


def wilma(raw_id: str, kind: str = "message", addressees: object = 2, body: str = PRAISE,
          subject: str = "Ainon matematiikka") -> Message:
    metadata = {"wilma_kind": kind, "raw_id": raw_id, "student_number": "7731905", "wilma_url": TENANT}
    if kind == "message":
        metadata["addressee_count"] = addressees
    return Message(source="wilma", external_id=f"{kind}:{raw_id}", timestamp=AT, sender="Mattila Olli",
                   subject=subject, body=body, chat_name=kind, kid_hint="Virtanen Aino", metadata=metadata)


def kid_called(name: str | None) -> str | None:
    return {"Virtanen Aino": "Aino"}.get(name or "", name)


# ── Which messages are personal: the program decides, from the Source's record

@pytest.mark.parametrize("addressees, personal", [
    (wilma_source.EVERYONE_MIN_ADDRESSEES - 1, True),   # 14: the most that is still personal
    (wilma_source.EVERYONE_MIN_ADDRESSEES, False),      # 15: sent to everyone (ADR 0013)
    (2, True),                                           # the Household's two guardians
    (None, False),                                       # Wilma hides the list, or the CLI gives none
    (True, False), ("2", False), (0, False),             # not a count the Wilma Source writes
], ids=["14", "15", "household", "no-count", "bool", "text", "zero"])
def test_a_wilma_message_to_fewer_than_15_people_is_personal(addressees, personal):
    m = wilma("4411", addressees=addressees)

    assert personal_notes.personal(m) is personal
    assert not (personal and held_back.sent_to_everyone(m))  # the same line, from either side


def test_a_wilma_announcement_is_never_personal():
    assert not personal_notes.personal(wilma("880", kind="news"))


def evaka_message(thread: dict) -> Message:
    [m] = evaka.messages_of([thread], "espoo", {})
    return m


@pytest.mark.parametrize("recipients, sender_type, personal", [
    (evaka.EVERYONE_MIN_ADDRESSEES - 1, "PERSONAL", True),   # 14
    (evaka.EVERYONE_MIN_ADDRESSEES, "PERSONAL", False),      # 15
    (2, "GROUP", True),
    (2, "MUNICIPAL", False),  # the city's: eVaka hides who it went to
], ids=["14", "15", "household", "city"])
def test_an_evaka_message_to_fewer_than_15_guardians_not_from_the_city_is_personal(recipients, sender_type, personal):
    m = evaka_message(evaka_thread("Kuulumisia", PRAISE, "2026-10-13T10:00:00+03:00", recipients=recipients,
                                   sender_type=sender_type, kind="MESSAGE"))

    assert personal_notes.personal(m) is personal


def test_a_sensitive_evaka_stub_gives_no_count_so_is_not_personal():
    stub = evaka_message(evaka_sensitive_thread("Laine Maija", "2026-10-13T16:30:00+03:00"))

    assert not personal_notes.personal(stub)


def test_email_and_whatsapp_have_no_addressee_signal_so_are_never_personal():
    for source in ("gmail", "whatsapp"):
        m = Message(source=source, external_id="1", timestamp=AT, sender="Opettaja", body=PRAISE,
                    metadata={"addressee_count": 2})
        assert not personal_notes.personal(m)


# ── What the model sees

def test_the_payload_marks_a_personal_message_and_only_it():
    personal, everyone = wilma("4411"), wilma("4412", addressees=30)

    assert summarize._for_the_model(personal, kid_called)["metadata"]["personal"] is True
    assert "personal" not in summarize._for_the_model(everyone, kid_called)["metadata"]


def test_the_prompt_asks_for_personal_notes_only_on_a_night_with_a_personal_message():
    assert "personal_notes" in summarize.system_prompt("en", personal=True)
    assert "personal_notes" not in summarize.system_prompt("en")


def test_the_models_personal_notes_are_read_from_its_reply():
    brief = parse({"personal_notes": [{"kid": "Aino", "text": "Praise for maths.", "refs": ["message:4411"]},
                                      {"kid": "Aino", "text": "", "refs": ["message:4412"]}]})

    assert [(n.kid, n.text, n.refs) for n in brief.personal] == [("Aino", "Praise for maths.", ["message:4411"])]


# ── The program's safety net

def test_a_personal_note_the_model_wrote_gets_its_messages_sender_source_and_link():
    m = wilma("4411")
    brief = Brief(personal=[PersonalNote("Aino", "Aino has done great work in maths.", refs=["message:4411"])])

    assert personal_notes.complete(brief, [m], [], kid_called) == []

    [note] = brief.personal
    assert (note.sender, note.source, note.link) == ("Mattila Olli", "wilma", f"{TENANT}/!7731905/messages/4411")
    assert not note.by_program and not note.held_back


def test_the_program_adds_a_personal_message_the_model_left_out():
    m, other = wilma("4411"), wilma("4412", addressees=30, subject="Retkipäivä")
    brief = Brief(kids=[KidSection("Aino", [Notice("Forest trip on Friday.", refs=["message:4412"])])])

    personal_notes.complete(brief, [other, m], [], kid_called)

    [note] = brief.personal
    assert (note.kid, note.text, note.refs, note.sender, note.by_program, note.held_back) == \
        ("Aino", "Ainon matematiikka", ["message:4411"], "Mattila Olli", True, False)
    assert note.link == f"{TENANT}/!7731905/messages/4411"


def test_a_note_on_a_message_that_is_not_personal_is_an_ordinary_notice():
    everyone = wilma("4412", addressees=30)
    brief = Brief(personal=[PersonalNote("Aino", "Forest trip on Friday.", refs=["message:4412"])])

    personal_notes.complete(brief, [everyone], [], kid_called)

    assert brief.personal == []
    [section] = brief.kids
    assert (section.kid, [(n.text, n.refs) for n in section.notices]) == \
        ("Aino", [("Forest trip on Friday.", ["message:4412"])])


def test_a_held_back_personal_message_is_a_personal_note_not_a_held_back_one():
    sensitive, sensitive_to_everyone = wilma("6630", body=BULLIED, subject="Välituntitilanne"), \
        wilma("6631", addressees=None, body=BULLIED, subject="Välitunnit")
    to_the_ai, held = held_back.hold_back([sensitive, sensitive_to_everyone])
    assert held == [sensitive, sensitive_to_everyone]
    brief = Brief()

    listed = personal_notes.complete(brief, to_the_ai, held, kid_called)

    assert listed == [sensitive_to_everyone]  # no count, so not personal: still under Held-back Messages
    [note] = brief.personal
    assert (note.kid, note.text, note.sender, note.held_back, note.by_program) == \
        ("Aino", "", "Mattila Olli", True, True)
    assert note.link == f"{TENANT}/!7731905/messages/6630"


def test_a_link_only_the_models_text_has_is_dropped():
    m = wilma("4411")
    brief = Brief(personal=[PersonalNote("Aino", "Great work, see https://evil.example/x", refs=["message:4411"])])

    personal_notes.complete(brief, [m], [], kid_called)

    assert "evil.example" not in brief.personal[0].text


def test_each_kids_personal_notes_stand_together():
    eero = Message(source="wilma", external_id="message:2", timestamp=AT, sender="Koskinen Pia", subject="Eero",
                   body="x", kid_hint="Eero", metadata={"wilma_kind": "message", "addressee_count": 3})
    brief = Brief(personal=[PersonalNote("Aino", "One.", refs=["message:4411"])])

    personal_notes.complete(brief, [wilma("4411"), eero, wilma("4413")], [], kid_called)

    assert [(n.kid, n.refs) for n in brief.personal] == \
        [("Aino", ["message:4411"]), ("Aino", ["message:4413"]), ("Eero", ["message:2"])]


@pytest.mark.parametrize("case, to_the_model, held", [
    ("personal-note-alone", ["message:4411"], []),
    ("personal-note-among-class-messages", ["message:5521"], []),
    ("personal-note-held-back", [], ["message:6630"]),
])
def test_the_evals_personal_cases_are_the_nights_they_say(case, to_the_model, held):
    [night] = [c for c in load_cases(BUNDLED) if c.name == case]

    ai, held_back_ = summarize.for_the_ai(night.household, night.messages)

    assert [m.external_id for m in ai if personal_notes.personal(m)] == to_the_model
    assert [m.external_id for m in held_back_ if personal_notes.personal(m)] == held


def test_the_archive_keeps_the_personal_notes_as_they_were_completed():
    brief = Brief()
    personal_notes.complete(brief, [wilma("4411")], [wilma("6630", body=BULLIED)], kid_called)

    again, _ = from_archive(to_archive(brief, RunNotes()))

    assert again.personal == brief.personal
    # Read back from the archive, they are already complete, and stay as they are.
    personal_notes.complete(again, [], [], kid_called)
    assert again.personal == brief.personal
