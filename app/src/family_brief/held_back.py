"""Messages that look sensitive are held back from the AI (ADR 0013).

The words are in sensitive_words.yaml: one file with lists in Finnish, Swedish, English and Chinese
that a native speaker can review, which also says how an entry matches and what the lists aim at.
The check runs on the Mac and never goes through the AI. sensitive() says whether a text looks
sensitive and in which category, match() also says which entry matched and where, and hold_back()
splits a night's messages into those that may go to the AI and those held back, which the Brief
lists itself. A message its Source gave only as a stub, such as eVaka's sensitive one, is held back
whatever its words, and with the AI filter off too.

A message sent to everyone is never held back, whatever words it has: the word lists can't tell a
notice to the whole school from a message about one child, but the Sources can, each in its record
(`sources`). One whose record can't tell is checked. match_message() holds that rule, so the
evening run and ai-filter-report both follow it.

A Hosted Household's archive keeps a Held-back Message only as as_listed() gives it, without its
body and marked as held back (#1133, ADR 0057), so it is held back again when read from there.

The module knows nothing of the Brief, so other tools can check text with it too."""
from __future__ import annotations

import functools
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from . import ai_filter, sources
from .collectors.base import Message

log = logging.getLogger(__name__)

WORDS = Path(__file__).with_name("sensitive_words.yaml")
# Words about what happened count wherever they stand.
ANYWHERE = ("health", "support", "bullying", "welfare")
# The staff and services a newsletter lists with their phone numbers, email addresses or links count
# only on a line without one.
STAFF = "staff"
CATEGORIES = (*ANYWHERE, STAFF)
_NOT = "not"


@dataclass(frozen=True)
class Match:
    """Where a text looks sensitive: its category, the entry of sensitive_words.yaml that matched,
    and where the matched text starts and ends in that text. For a message, `field` says which of
    the texts fields() gives it is in."""
    category: str
    entry: str
    start: int
    end: int
    field: str | None = None


@dataclass(frozen=True)
class _List:
    """One pattern for a list, and its entries in the order of the pattern's groups: each entry is a
    group of its own, so a match's lastindex says which one matched."""
    pattern: re.Pattern[str]
    entries: list[str]


def _pattern(entries: Iterable[str]) -> _List | None:
    """One pattern for the list's `entries`, or None for an empty list. An entry is a stem that
    counts anywhere in a word, or stems in a row, each starting a word of its own after the one
    before. A word may list its forms with |, and one ending in . must end there."""
    def word(text: str) -> str:
        whole = text.endswith(".")
        forms = "(?:" + "|".join(map(re.escape, text.removesuffix(".").split("|"))) + ")"
        return forms + (r"(?!\w)" if whole else "")

    def entry(text: str) -> str:
        return r"\w*\s+".join(map(word, text.split()))
    entries = [e for e in entries if str(e).strip()]
    if not entries:
        return None
    return _List(re.compile("|".join(f"({entry(e)})" for e in entries), re.IGNORECASE), entries)


@functools.cache
def _lists() -> tuple[dict[str, _List], _List | None]:
    """Each category's pattern over every language, and the pattern of what is taken out first."""
    data = yaml.safe_load(WORDS.read_text(encoding="utf-8"))
    entries: dict[str, list[str]] = {key: [] for key in (*CATEGORIES, _NOT)}
    for language, lists in data.items():
        for key, words in (lists or {}).items():
            if key not in entries:
                raise ValueError(f"{WORDS.name}: {language} has a list {key!r}, which isn't one of "
                                 f"{', '.join(entries)}")
            entries[key] += [str(w) for w in words or []]
    patterns = {c: p for c in CATEGORIES if (p := _pattern(entries[c])) is not None}
    return patterns, _pattern(entries[_NOT])


def _contact_line(line: str) -> bool:
    """Whether `line` has a phone number, an email address or a link, as the AI filter finds them."""
    return ai_filter.mask(line)[0] != line


def _without_contacts(text: str) -> str:
    """`text`'s lines without those with a phone number, an email address or a link."""
    return "\n".join(line for line in text.splitlines() if not _contact_line(line))


def match(text: str | None) -> Match | None:
    """Where `text` looks sensitive, or None when it has no sensitive words: the first category in
    the order health, support, bullying, welfare and staff with a match, its first match in `text`
    and the entry that made it."""
    if not text:
        return None
    patterns, skip = _lists()
    checked = skip.pattern.sub(" ", text) if skip is not None else text
    for c in ANYWHERE:
        if c in patterns and (m := patterns[c].pattern.search(checked)):
            return _found(c, patterns[c], m, _where_taken_out(skip, text))
    if STAFF in patterns and (m := patterns[STAFF].pattern.search(_without_contacts(checked))):
        where = _where_taken_out(skip, text)
        return _found(STAFF, patterns[STAFF], m, [where[i] for i in _where_without_contacts(checked)])
    return None


# Where each character of the text a list was checked against stands in the text before: worked out
# only for a match, so the check itself stays as fast as it was.
def _where_taken_out(skip: _List | None, text: str) -> list[int]:
    """For each character of skip.pattern.sub(" ", text), where it stands in `text`."""
    where, last = [], 0
    for m in skip.pattern.finditer(text) if skip is not None else ():
        where += [*range(last, m.start()), m.start()]
        last = m.end()
    return where + list(range(last, len(text)))


def _where_without_contacts(text: str) -> list[int]:
    """For each character of _without_contacts(text), where it stands in `text`."""
    where, at, first = [], 0, True
    for line, whole in zip(text.splitlines(), text.splitlines(keepends=True)):
        if not _contact_line(line):
            if not first:
                where.append(at)  # the newline that joins it to the line before
            where += range(at, at + len(line))
            first = False
        at += len(whole)
    return where


def _found(category: str, found: _List, m: re.Match[str], where: list[int]) -> Match:
    """The Match of `m`, a match of `found` in a text whose characters stand at `where` in the
    original. A match starts and ends with an entry's own letters, never with what was taken out."""
    return Match(category, found.entries[m.lastindex - 1], where[m.start()], where[m.end() - 1] + 1)


def sensitive(text: str | None) -> str | None:
    """The category of `text`'s sensitive words (health, support, bullying, welfare or staff, the
    first in that order), or None when it has none."""
    found = match(text)
    return found.category if found else None


_ADDRESS = re.compile(r"<[^<>]*>")

def sent_to_everyone(message: Message) -> bool:
    """Whether `message` went to everyone, so it is never held back, as its Source's record says. A
    message of a Source that can't tell, or of no Source, is checked."""
    source = sources.named(message.source)
    return bool(source and source.sent_to_everyone(message))


def fields(message: Message) -> dict[str, str]:
    """The texts of a message the check reads: its subject, its body and its sender. The sender's
    name counts, as in Koulupsykologi Laine <laine@school.fi>, and its address doesn't. Of the body,
    the part its Source's record says counts, such as a Wilma notification email's outside its
    announcements."""
    source = sources.named(message.source)
    return {"subject": message.subject or "",
            "body": source.checked_body(message) if source else message.body or "",
            "sender": _ADDRESS.sub(" ", message.sender or "")}


def match_message(message: Message) -> Match | None:
    """Where a message looks sensitive, in the first of its subject, body and sender with sensitive
    words, or None, also for a message sent to everyone. The Match's start and end are in that text
    as fields() gives it."""
    if sent_to_everyone(message):
        return None
    return next((replace(found, field=name) for name, text in fields(message).items()
                 if (found := match(text))), None)


def category(message: Message) -> str | None:
    """The category of a message's sensitive words, in its subject, body or sender, or None."""
    found = match_message(message)
    return found.category if found else None


def withheld(message: Message) -> bool:
    """Whether the message's Source gave only a stub of it, such as eVaka's sensitive message, so it
    is held back whatever its words, and with the AI filter off too: a model could only guess."""
    source = sources.named(message.source)
    return bool(source and source.withheld(message))


# In a Message's metadata: a Hosted Household's archive keeps it without its body because it was
# held back (#1133), so it is held back again whatever words are left.
HELD_BACK_MARK = "held_back"


_TRAILING_ADDRESS = re.compile(r"\s*<[^<>]*>$")


def sender_name(sender: str | None) -> str:
    """A sender as the Brief names them: the name of `Name <address>`, or else the address."""
    sender = (sender or "").strip()
    return _TRAILING_ADDRESS.sub("", sender).strip().strip('"') or sender.strip("<>")


def link(message: Message) -> str | None:
    """Where the Brief links a Held-back Message to, as its Source's record gives it: only an
    https:// link, or None."""
    source = sources.named(message.source)
    found = source.held_back_link(message) if source else None
    return found if found and found.startswith("https://") else None


def as_listed(message: Message) -> dict[str, Any]:
    """A Held-back Message as a Hosted Household's archive keeps it (#1133, ADR 0057): only what
    the Brief shows of it, its Source, sender, subject (or, for a Source that lists by a group,
    such as WhatsApp, that group), time and link, with its id to tell it apart, and marked as held
    back. Never its body, nor anything else its Source gave, but whether it was the Household's own
    WhatsApp post, so the AI filter still leaves its sender's name as it is."""
    source = sources.named(message.source)
    group = source.group if source else None
    out: dict[str, Any] = {"source": message.source, "external_id": message.external_id,
                           "timestamp": message.timestamp.isoformat(), "sender": message.sender}
    if group:
        out["chat_name"] = group(message)
    else:
        out["subject"] = message.subject
    if (where := link(message)) is not None:
        out["url"] = where
    out["metadata"] = {HELD_BACK_MARK: True, **({"from_me": True} if message.metadata.get("from_me") else {})}
    return out


def kept_as_held_back(message: Message) -> bool:
    """Whether the archive kept `message` only as as_listed gives it, without its body."""
    return message.metadata.get(HELD_BACK_MARK) is True


def hold_back(messages: Iterable[Message], words: bool = True) -> tuple[list[Message], list[Message]]:
    """`messages` split into those that may go to the AI and those held back, each in its order:
    those their Source withheld, and with `words`, those that look sensitive."""
    to_the_ai: list[Message] = []
    held: list[Message] = []
    for m in messages:
        if withheld(m):
            held.append(m)
            log.info("Held back %s message %s from the AI: its Source gave only that it exists",
                     m.source, m.external_id)
            continue
        if kept_as_held_back(m):
            held.append(m)
            log.info("Held back %s message %s from the AI: the archive kept it as held back, without its text",
                     m.source, m.external_id)
            continue
        found = category(m) if words else None
        if found is None:
            to_the_ai.append(m)
        else:
            held.append(m)
            log.info("Held back %s message %s from the AI: it looked sensitive (%s)",
                     m.source, m.external_id, found)
    return to_the_ai, held
