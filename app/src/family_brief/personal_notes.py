"""Personal Notes: a message to this Household about one of its Kids, not to a whole class, gets a
section of its own at the top of the Brief, per Kid, and is never left out of it (#1226).

The program decides which messages are personal, never the model: a Source whose record can tell
from who a message went to says so (Wilma and eVaka, by the addressee count that also says which
messages went to everyone, ADR 0013). A Source that can't tell, or a message whose addressees it
doesn't give, has none, and its messages are handled as before. The payload marks a personal
message with `metadata.personal`, and the prompt asks the model for a fuller summary of each in
`personal_notes`.

complete() is the program's safety net after the reply: a note that cites no personal message is
an ordinary Notice; each other gets the sender, Source and link of the message it is about; a
personal message no note cites gets a line the program writes itself (sender, subject, link); and
a personal message held back from the AI is listed here, marked as sensitive, rather than under
the Held-back Messages."""
from __future__ import annotations

import logging
from collections.abc import Callable

from . import citations, held_back, sources
from .brief import Brief, KidSection, Notice, PersonalNote
from .collectors.base import Message

log = logging.getLogger(__name__)

# How the payload marks a personal message for the model.
MARK = "personal"


def personal(message: Message) -> bool:
    """Whether `message` went to this Household about one of its Kids, as its Source's record says.
    A message of a Source that can't tell, or of no Source, is not."""
    source = sources.named(message.source)
    return bool(source and source.personal(message))


def _about(note: PersonalNote, m: Message) -> None:
    note.sender = held_back.sender_name(m.sender) or None
    note.source = m.source
    note.link = held_back.link(m)


def _program_line(m: Message, kid_called: Callable[[str | None], str | None], held: bool) -> PersonalNote:
    """The line the program writes for a personal message: its sender, subject (none for one held
    back) and link."""
    note = PersonalNote(kid_called(m.kid_hint), "" if held else (m.subject or "").strip(),
                        refs=[m.external_id], by_program=True, held_back=held)
    _about(note, m)
    return note


def _as_notice(brief: Brief, note: PersonalNote) -> None:
    """A note the model wrote about no personal message, as an ordinary Notice under its Kid."""
    log.warning("A personal note cites no personal message, so it is an ordinary notice: %r", note.refs)
    section = next((k for k in brief.kids if k.kid == note.kid), None)
    if section is None:
        section = KidSection(note.kid)
        brief.kids.append(section)
    section.notices.append(Notice(note.text, refs=note.refs))


def complete(brief: Brief, to_the_ai: list[Message], held: list[Message],
             kid_called: Callable[[str | None], str | None]) -> list[Message]:
    """Tonight's Personal Notes made whole in `brief`, from the messages that went to the AI and
    those `held` back from it, each Kid's together; returns the held-back messages the Brief still
    lists under the Held-back Messages, those that aren't personal."""
    about = {m.external_id: m for m in to_the_ai if personal(m)}
    notes: list[PersonalNote] = []
    for note in brief.personal:
        if note.by_program:  # already completed, as one read from the archive
            notes.append(note)
            continue
        cited = [about[r] for r in note.refs or [] if r in about]
        if not cited:
            _as_notice(brief, note)
            continue
        _about(note, cited[0])
        # A link only the model's text has would reach the parents unchecked (#89).
        note.text = citations.keep_links(note.text, "\n".join(m.body or "" for m in cited))
        notes.append(note)
    told = {r for n in notes for r in n.refs or []}
    for m in about.values():
        if m.external_id not in told:
            log.warning("The model left out personal message %s; the Brief lists it itself", m.external_id)
            notes.append(_program_line(m, kid_called, held=False))
    listed = []
    for m in held:
        if personal(m):
            notes.append(_program_line(m, kid_called, held=True))
        else:
            listed.append(m)
    kids = list(dict.fromkeys(n.kid for n in notes))
    brief.personal = sorted(notes, key=lambda n: kids.index(n.kid))
    return listed
