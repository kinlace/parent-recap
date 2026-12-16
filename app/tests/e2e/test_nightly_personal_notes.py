"""The nightly `parent-recap run`'s Personal Notes, end to end (#1226): a Wilma message to the
Household about one of its Kids, which the program marks personal by its addressee count, gets a
section of its own at the top of the Brief, from the model's summary, or from the program's own
line when the model left it out, and one held back from the AI is listed there instead of under
the Held-back Messages. Assertions are only on what leaves the system: the email, the model's
prompt and the archive."""
from __future__ import annotations

import copy

from conftest import msg
from family_brief.brief_text import TEXT

from nights import archived_summary, normal_night
from test_nightly_held_back import WILMA_TAG, WILMA_TENANT, signed_in_to_wilma

PRAISE_ID = f"message:{WILMA_TAG}:4411"  # as the Wilma Source makes it, once signed in to WILMA_TENANT
PRAISE_LINK = f"{WILMA_TENANT}/!7731905/messages/4411"
SENSITIVE_LINK = f"{WILMA_TENANT}/!7731905/messages/6630"
EN = TEXT["en"]


def wilma_message(raw_id: str, body: str, subject: str, addressees: int | None, sender: str) -> object:
    return msg("wilma", f"message:{WILMA_TAG}:{raw_id}", "2026-09-27T15:20:00+03:00", body, sender=sender, subject=subject,
               kid="Mia", metadata={"student_number": "7731905", "addressee_count": addressees})


PRAISE = ("Mia on tehnyt syksyllä hienoa työtä matematiikassa ja auttaa muita ryhmätöissä.",
          "Mian matematiikka", "Mattila Olli")
SUMMARY = "The maths teacher says Mia has worked very well this autumn and helps others in group work."


def personal_night(h, *, told: bool) -> None:
    """The normal night in English with a Wilma message to Mia's guardians alone (2 addressees),
    which the model's reply tells as a Personal Note when `told`."""
    normal_night(h, "en")
    signed_in_to_wilma(h)
    body, subject, sender = PRAISE
    h.sources["wilma"].append(wilma_message("4411", body, subject, 2, sender))
    if told:
        h.model_reply["personal_notes"] = [{"kid": "Mia", "text": SUMMARY, "refs": [PRAISE_ID]}]


def section(text: str, heading: str) -> str:
    return text.split(f"\n{heading}\n", 1)[1].split("\n\n", 1)[0]


def test_a_personal_message_is_marked_for_the_model_and_its_summary_heads_the_brief(harness):
    personal_night(harness, told=True)

    assert harness.run() == 0

    payload = {m["external_id"]: m for m in harness.model_payload(0)["messages"]}
    # Only it: the normal night's Wilma message gives no addressee count, so it is as before.
    assert [i for i, m in payload.items() if (m.get("metadata") or {}).get("personal")] == [PRAISE_ID]
    assert payload[PRAISE_ID]["metadata"]["personal"] is True
    assert '"personal_notes"' in harness.model_calls[0].system_prompt
    [email] = harness.sent
    assert section(email.text, EN.personal_notes) == f"• Mia · Wilma · Mattila Olli\n  {SUMMARY}\n  {PRAISE_LINK}"
    assert email.text.index(EN.personal_notes) < email.text.index("**Mia**")  # at the top
    assert f'<a href="{PRAISE_LINK}">' in email.html
    [note] = archived_summary(harness)["personal_notes"]
    assert (note["kid"], note["text"], note["refs"], note["link"]) == ("Mia", SUMMARY, [PRAISE_ID], PRAISE_LINK)
    # The evening's .md, which the Agent Connector reads the Brief from, has it too, first.
    md = (harness.archive_dir / "2026-09-27.md").read_text()
    assert f"## {EN.personal_notes}\n\n- **Mia · wilma · Mattila Olli** {SUMMARY} {PRAISE_LINK}" in md


def test_a_night_without_a_personal_message_asks_for_none(harness):
    normal_night(harness, "en")

    assert harness.run() == 0

    assert "personal_notes" not in harness.model_calls[0].system_prompt
    [email] = harness.sent
    assert EN.personal_notes not in email.text


def test_the_program_lists_a_personal_message_the_model_left_out(harness):
    personal_night(harness, told=False)

    assert harness.run() == 0

    [email] = harness.sent
    assert section(email.text, EN.personal_notes) == f"• Mia · Wilma · Mattila Olli\n  Mian matematiikka\n  {PRAISE_LINK}"


def test_a_held_back_personal_message_is_listed_with_the_personal_notes_not_the_held_back_ones(harness):
    normal_night(harness, "en")
    signed_in_to_wilma(harness)
    harness.sources["wilma"].append(wilma_message(
        "6630", "Miaa on kiusattu välitunneilla. Soitattehan minulle.", "Välituntitilanne", 2, "Laine Maija"))

    assert harness.run() == 0

    assert "kiusattu" not in harness.model_prompt() and f"message:{WILMA_TAG}:6630" not in harness.model_prompt()
    [email] = harness.sent
    assert section(email.text, EN.personal_notes) == \
        f"• Mia · Wilma · Laine Maija\n  {EN.personal_held_back.format(assistant='Claude')}\n  {SENSITIVE_LINK}"
    assert EN.held_back not in email.text
    assert "kiusattu" not in email.text and "Välituntitilanne" not in email.text


def test_a_personal_note_is_translated_for_a_recipient_who_reads_another_language(harness):
    personal_night(harness, told=True)
    harness.config["email"]["to"] = ["parent@example.com", {"address": "partner@example.com", "language": "fi"}]
    finnish = "Matematiikan opettaja kertoo, että Mia on tehnyt hienoa työtä ja auttaa muita."
    translated = copy.deepcopy(harness.model_reply)
    translated["personal_notes"] = [{"kid": "Mia", "text": finnish, "refs": [PRAISE_ID]}]
    harness.model_reply = [harness.model_reply, translated]

    assert harness.run() == 0

    assert '"personal_notes"' in harness.model_calls[1].prompt
    en, fi = harness.sent
    assert SUMMARY in section(en.text, EN.personal_notes)
    assert section(fi.text, TEXT["fi"].personal_notes) == f"• Mia · Wilma · Mattila Olli\n  {finnish}\n  {PRAISE_LINK}"
