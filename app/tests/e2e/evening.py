"""A whole evening on the fakes, printed as the family gets it, for an agent to read before it hands
a change over (.claude/skills/verify/SKILL.md). From app/:

    python -m pytest -q -s tests/e2e/evening.py

Not a test: it asserts nothing, and its name keeps it out of the suite, so it runs only when asked
for by its path. A file of an agent's own beside it can call `show` for other evenings."""
from __future__ import annotations

import traceback
from datetime import timedelta

import time_machine

from conftest import NOW, ics_files_for_golden
from nights import normal_night


def show(h, *args: str, day: float = 0) -> None:
    """Runs the evening `day` days after NOW, with `args` for `parent-recap run`, and prints how it
    ended and what this run alone sent: each email with its .ics files, the iMessages, and Google
    Calendar as it is after the run. The model's prompts stay in `h.model_calls`. A run that
    raises is printed with its traceback, so that the next evening can still follow it."""
    mails, texts, calls = len(h.sent), len(h.imessages), len(h.model_calls)
    when = NOW + timedelta(days=day)
    print(f"\n━━━ parent-recap run {' '.join(args)} at {when:%a %Y-%m-%d %H:%M}")
    with time_machine.travel(when, tick=False):
        try:
            ended = f"exit {h.run(*args)}"
        except Exception:  # noqa: BLE001  whatever stops the run is what the agent came to see
            ended = f"RAISED\n{traceback.format_exc()}"
    print(f"{ended}; model calls: {len(h.model_calls) - calls}; emails: {len(h.sent) - mails}")
    for n, mail in enumerate(h.sent[mails:], mails + 1):
        print(f"\n── Email to {', '.join(mail.to)}\nSubject: {mail.subject}\n\n{mail.text}")
        if mail.html:
            page = h.home.parent / f"email-{n}.html"  # pytest keeps the folder after the run
            page.write_text(mail.html, encoding="utf-8")
            print(f"\n── The same email's HTML: {page}")
        if mail.calendar():
            print(f"\n── Its calendar entries\n{ics_files_for_golden(mail.attachments)}")
    for to, text in h.imessages[texts:]:
        print(f"\n── iMessage to {to}\n{text}")
    for event in h.calendar.inserted:
        print(f"\n── In Google Calendar: {event}")


def test_evening(harness):
    normal_night(harness, "en")
    show(harness)
