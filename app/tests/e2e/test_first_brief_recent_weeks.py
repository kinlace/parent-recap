"""Recent Weeks in a Household's first Brief (#1362, ADR 0066), through the hosted sign-up's run and
the setup page: Wilma's older messages and news by title, never opened, once, with the titles
translated by a call of their own through the AI filter, and no failure there stopping or holding up
the Brief. All names and titles are made up."""
from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest

from family_brief import recent_weeks, setup_wilma
from family_brief.actions import email as email_action
from family_brief.brief_text import TEXT
from conftest import msg
from setup_page import clock, page  # noqa: F401
from test_setup_first_brief import at_the_first_brief, brief_made, make_brief, send_it_to_me

FIRST = ("--first-brief", "--lookback-hours", "72")
EN, ZH, FI = TEXT["en"], TEXT["zh"], TEXT["fi"]
WILMA = {"url": "https://kuvitteellinen.inschool.fi", "name": "Kuvitteellisen kaupungin koulut"}
TEACHER = "Saarinen Leena (SaaLee)"


def old(n: int, title: str, when: str = "2026-09-15", *, kind: str = "message", sender: str = TEACHER, kid: str = "Mia"):
    return msg("wilma", f"{kind}:{n}", f"{when}T09:00:00+03:00", "The text nobody opened", sender=sender,
               subject=title, kid=kid, metadata={"student_number": "7731905"})


OLDER = [old(1, "Retki 14.10.2026"), old(2, "Terveiset Leena Saariselta ja kerhoon ilmoittautuminen"),
         old(3, "Luistelupäivä 6.10.", kind="news"), old(4, "Viikkoviesti", "2026-09-20", kid="Leo"),
         old(5, "Mian keskustelu 1.10.")]
WORDS = {"Retki 14.10.2026": "Trip 14 Oct 2026", "Luistelupäivä 6.10.": "Skating day 6 Oct",
         "Viikkoviesti": "Weekly letter"}


def model(translate=lambda title: WORDS.get(title, title), brief: str = "- Something new tonight"):
    """The model: the titles' call by its payload, whichever call comes first, and any other the Brief's."""
    def reply(prompt: str) -> Any:
        try:
            asked = json.loads(prompt)
        except ValueError:
            asked = {}
        if set(asked) != {"titles"}:
            return {"per_kid": [], "calendar_events": [], "message_digest": brief}
        return {"titles": [translate(t) for t in asked["titles"]]}
    return reply


@pytest.fixture
def first(harness):
    """A hosted-like Household on its first evening, with older titles in Wilma and one new message."""
    harness.config |= {"summary_language": "en", "whatsapp": {"enabled": False}, "gmail": {}}
    harness.config["email"]["to"] = ["parent@example.com"]
    harness.sources["wilma"] = [*OLDER, old(9, "Uutta tänään", "2026-09-27")]
    harness.model_reply = model()
    setup_wilma.write_profile(setup_wilma.config_path(), WILMA, "huoltaja", "salasana-1",
                              [{"studentNumber": "7731905", "name": "Mia"}])
    return harness


def opened(harness) -> list[str]:
    return [c[2] for c in harness.source_fakes["wilma"].ran if c[1:2] == ["read"]]


def titles_calls(harness) -> list[Any]:
    return [c for c in harness.model_calls if c.prompt.startswith('{\n  "titles"')]


def test_the_first_brief_lists_older_titles_and_opens_none(first):
    assert first.run(*FIRST) == 0

    [email] = first.sent
    section = email.text[email.text.index(EN.recent_weeks):]
    order = [EN.recent_weeks_note, EN.recent_weeks_sign_up, EN.recent_weeks_sign_up_note, "ilmoittautuminen · Mia",
             EN.recent_weeks_dated, "Tue 6 Oct · Skating day 6 Oct · Mia", "Luistelupäivä 6.10. · sent Tue 15 Sep",
             "Wed 14 Oct · Trip 14 Oct 2026 · Mia", EN.recent_weeks_more, "Weekly letter · Leo",
             EN.recent_weeks_about_a_kid.format(kid="Mia")]
    places = [section.index(x) for x in order]
    assert places == sorted(places)
    assert "/!7731905/messages/1" in email.text and '/!7731905/news/3">open it</a>' in email.html
    assert "The text nobody opened" not in email.text
    assert opened(first) == ["9"]  # only tonight's
    # What tonight's Brief already covers isn't in the section.
    assert "Uutta" not in section


def test_a_message_naming_a_kid_reaches_neither_the_ai_nor_the_brief_and_people_go_as_placeholders(first):
    assert first.run(*FIRST) == 0

    [call_] = titles_calls(first)
    assert "keskustelu 1.10" not in "".join(c.prompt for c in first.model_calls) + first.sent[0].text
    assert "Saari" not in call_.prompt and "⟦N1⟧" in call_.prompt
    assert "Leena Saariselta" in first.sent[0].text  # and are put back
    # The Brief's own prompt has none of the older titles.
    [brief_call] = [c for c in first.model_calls if c is not call_]
    assert "Luistelupäivä" not in brief_call.prompt


def test_a_title_that_looks_sensitive_is_listed_without_the_ai(first):
    first.sources["wilma"] = [*OLDER, old(6, "Kiusaamiskysely, vastaus 9.10. mennessä")]

    assert first.run(*FIRST) == 0

    assert "Fri 9 Oct · Kiusaamiskysely, vastaus 9.10. mennessä" in first.sent[0].text
    assert "Kiusaamis" not in "".join(c.prompt for c in first.model_calls)


def test_it_is_in_the_first_brief_only(first):
    assert first.run(*FIRST) == 0
    for args in (FIRST, ()):  # the first run made again, then an evening
        first.sources["wilma"] = [*OLDER, old(10 + len(args), "Uutta taas", "2026-09-27")]
        assert first.run(*args) == 0

    assert [EN.recent_weeks in m.text for m in first.sent] == [True, False, False]
    assert len(titles_calls(first)) == 1


def test_a_first_brief_that_didn_t_go_out_has_it_again_the_next_time(first, monkeypatch):
    def refuses(*_a: Any, **_k: Any) -> None:
        raise OSError("no route to the gateway")
    with monkeypatch.context() as down:
        down.setattr(email_action, "send", refuses)
        assert first.run(*FIRST) == 1
    assert first.sent == []

    assert first.run(*FIRST) == 0

    assert EN.recent_weeks in first.sent[0].text


def test_an_evening_run_never_has_it(first):
    # Nor does it for a family whose first Brief never went out.
    assert first.run() == 0

    assert EN.recent_weeks not in first.sent[0].text and titles_calls(first) == []


def test_the_first_brief_set_up_in_a_chat_has_it_even_with_nothing_else_to_say(first):
    first.sources["wilma"] = OLDER
    assert first.run("--dry-run", "--lookback-hours", "72") == 0
    assert first.sent == []

    assert first.run("--lookback-hours", "72") == 0

    assert EN.recent_weeks in first.sent[0].text


def test_with_too_little_to_list_there_is_no_section_and_no_call(first):
    first.sources["wilma"] = OLDER[:2]

    assert first.run(*FIRST) == 0

    assert EN.recent_weeks not in first.sent[0].text and first.model_calls == []


@pytest.mark.parametrize("said", [
    RuntimeError("the model is down"),
    {"titles": ["one too few"]},
    "not JSON at all",
], ids=["fails", "wrong length", "not JSON"])
def test_titles_that_can_t_be_translated_stay_as_wilma_lists_them(first, said):
    brief = model()

    def reply(prompt: str) -> Any:
        return said if prompt.startswith('{\n  "titles"') else brief(prompt)
    first.model_reply = reply

    assert first.run(*FIRST) == 0

    text = first.sent[0].text
    assert "Something new tonight" in text and "Tue 6 Oct · Luistelupäivä 6.10. · Mia" in text


def test_a_translation_that_adds_a_date_is_dropped(first):
    first.model_reply = model(lambda title: f"{WORDS.get(title, title)} by 30 Sep" if title.startswith("Luistelu")
                              else WORDS.get(title, title))

    assert first.run(*FIRST) == 0

    assert "30 Sep" not in first.sent[0].text
    assert "Luistelupäivä 6.10. · Mia" in first.sent[0].text and "Trip 14 Oct 2026" in first.sent[0].text


def test_a_translation_that_hangs_doesn_t_hold_up_the_brief(first, monkeypatch):
    monkeypatch.setattr(recent_weeks, "WAIT", 0.2)
    go, brief = threading.Event(), model()

    def reply(prompt: str) -> Any:
        if prompt.startswith('{\n  "titles"'):
            go.wait(30)
        return brief(prompt)
    first.model_reply = reply
    started = time.perf_counter()

    try:
        assert first.run(*FIRST) == 0
    finally:
        go.set()

    assert time.perf_counter() - started < 20
    assert "Luistelupäivä 6.10. · Mia" in first.sent[0].text


def test_a_section_that_can_t_be_made_leaves_the_brief_as_it_is(first, monkeypatch):
    def breaks(*_a: Any) -> None:
        raise ValueError("a title nobody thought of")
    monkeypatch.setattr(recent_weeks, "pick", breaks)

    assert first.run(*FIRST) == 0

    assert "Something new tonight" in first.sent[0].text and EN.recent_weeks not in first.sent[0].text


def test_a_brief_the_model_couldn_t_write_still_has_it(first):
    first.model_error = "the model is down"

    assert first.run(*FIRST) == 0

    assert EN.recent_weeks in first.sent[0].text and "Luistelupäivä 6.10." in first.sent[0].text


def test_each_recipient_reads_it_in_their_language(first):
    first.config["email"]["to"] = [{"address": "parent@example.com", "language": "zh"},
                                   {"address": "partner@example.com", "language": "fi"}]
    first.sources["wilma"] = OLDER  # a quiet week: nothing new for the Brief's own call
    into = {"Simplified Chinese": "滑冰日 10月6日", "Finnish": "Luistelupäivä 6.10."}

    calls = first.model_calls

    def reply(prompt: str) -> Any:
        language = next(v for k, v in into.items() if k in calls[-1].system_prompt)
        return {"titles": [language if t.startswith("Luistelu") else t for t in json.loads(prompt)["titles"]]}
    first.model_reply = reply

    assert first.run(*FIRST) == 0

    zh, fi = (next(m for m in first.sent if m.to == [a]) for a in ("parent@example.com", "partner@example.com"))
    assert ZH.recent_weeks in zh.text and "10月6日 周二 · 滑冰日 10月6日 · Mia" in zh.text
    assert "Luistelupäivä 6.10. · 9月15日 周二发" in zh.text
    assert FI.recent_weeks in fi.text and "ti 6.10. · Luistelupäivä 6.10. · Mia\n  lähetetty ti 15.9." in fi.text


def test_the_setup_page_s_brief_has_it_until_it_is_sent(harness, page):  # noqa: F811
    harness.config["summary_language"] = "en"
    at_the_first_brief(harness)
    harness.sources["wilma"] = OLDER
    harness.set_up_sources()
    harness.model_reply = model()

    make_brief(page.url)
    assert EN.recent_weeks in brief_made(page.url)["html"]
    make_brief(page.url)  # not sent yet, so made again with it
    assert EN.recent_weeks in brief_made(page.url)["html"]
    assert send_it_to_me(page.url).json()["result"] == "sent"
    assert EN.recent_weeks in harness.sent[0].text

    make_brief(page.url)
    assert EN.recent_weeks not in brief_made(page.url)["html"]
    assert harness.run() == 0
    assert all(EN.recent_weeks not in m.text for m in harness.sent[1:])
