"""The recent weeks in a Household's first Brief (#1362, ADR 0066): what still matters from the
school's news and older message titles, once, with no older message ever opened."""
from __future__ import annotations

import json

import pytest

from conftest import msg

FIRST = ("--first-brief", "--lookback-hours", "72")
CLASS_TITLE, OWN_TITLE = "Ilmoittautuminen kerhoihin", "Mian lukeminen"


def payload_of(prompt: str) -> dict:
    return json.loads(prompt[prompt.index("{"):])


def entry(ref: str, kind: str, text: str, date: str | None = None) -> dict:
    return {"ref": ref, "kind": kind, "text": text, "date": date}


def weeks_reply(*more: dict) -> dict:
    return {"entries": [
        entry("news:71", "event", "Parents' evening at 18 in the canteen", "2026-10-08"),
        entry("message:61", "signup", "Sign-up for the clubs"),
        entry("news:71", "signup", "Optional subjects for next year", "2026-10-16"),
        *more]}


@pytest.fixture
def weeks(harness):
    """A quiet three days (NOW is Sunday 27 September 2026, 21:00) after ordinary term weeks."""
    harness.config["summary_language"] = "en"
    harness.config["email"]["to"] = ["parent@example.com"]
    harness.sources = {"wilma": [
        msg("wilma", "message:61", "2026-09-15T12:00:00+03:00", "SECRET BODY of the clubs",
            sender="Rehtori Laine", subject=CLASS_TITLE, kid="Mia"),
        msg("wilma", "message:62", "2026-09-10T12:00:00+03:00", "SECRET BODY about Mia",
            sender="Opettaja Virtanen", subject=OWN_TITLE, kid="Mia"),
        msg("wilma", "news:71", "2026-09-14T00:00:00+03:00", "Vanhempainilta 8.10. klo 18 ruokalassa.",
            sender="Rehtori Laine", subject="Syksyn tiedote", kid="Mia"),
        msg("wilma", "message:63", "2026-08-20T12:00:00+03:00", "SECRET BODY, too old",
            sender="Rehtori Laine", subject="Viikkotiedote elokuu", kid="Mia"),
    ]}
    harness.model_reply = weeks_reply()
    return harness


def reads(harness) -> list[list[str]]:
    return [a for a in harness.source_fakes["wilma"].ran if a[1:2] == ["read"]]


def test_a_quiet_first_brief_has_what_still_matters_from_recent_weeks(weeks):
    assert weeks.run(*FIRST) == 0

    [sent] = weeks.sent
    text = sent.text
    # Sign-ups first, by their deadline and then without one, then the events.
    assert text.index("Optional subjects") < text.index("Sign-up for the clubs") < text.index("Parents' evening")
    assert "Mia · Optional subjects for next year · by Fri 16 Oct · sent Mon 14 Sep" in text
    assert "Mia · Sign-up for the clubs · deadline not known, check the original · sent Tue 15 Sep" in text
    assert "Mia · Parents' evening at 18 in the canteen · Thu 8 Oct · sent Mon 14 Sep" in text
    assert "Older messages were not opened" in text and "From recent weeks" in sent.html


def test_no_older_message_is_opened_and_a_personal_one_keeps_its_title(weeks):
    assert weeks.run(*FIRST) == 0

    assert [a[:3] for a in reads(weeks)] == [["news", "read", "71"]]
    [call] = weeks.model_calls
    payload = payload_of(call.prompt)
    assert [t["title"] for t in payload["titles"]] == [CLASS_TITLE]  # the one from August is too old
    assert payload["news"][0]["text"].startswith("Vanhempainilta")
    everything = call.prompt + weeks.sent[0].text + weeks.sent[0].html
    assert OWN_TITLE not in everything and "SECRET" not in everything
    assert "Mia · a message that may be about one child only · sent Thu 10 Sep" in weeks.sent[0].text


def test_what_the_first_brief_covers_is_not_in_it_again(weeks):
    weeks.sources["wilma"] += [
        msg("wilma", "message:64", "2026-09-26T12:00:00+03:00", "Bring boots", sender="Opettaja Virtanen",
            subject="Retki 1.10.", kid="Mia"),
        # News reaches back a day more, so the Brief itself has this one.
        msg("wilma", "news:72", "2026-09-24T00:00:00+03:00", "Kirjasto on auki.", sender="Rehtori Laine",
            subject="Kirjasto", kid="Mia")]
    weeks.model_reply = [{"per_kid": [], "calendar_events": [], "message_digest": "Bring boots"}, weeks_reply()]

    assert weeks.run(*FIRST) == 0

    payload = payload_of(weeks.model_calls[1].prompt)
    assert [i["id"].rsplit(":", 1)[1] for i in payload["titles"] + payload["news"]] == ["61", "71"]
    assert "Bring boots" in weeks.sent[0].text and "From recent weeks" in weeks.sent[0].text


@pytest.mark.parametrize("dropped", [
    entry("news:99", "signup", "Made up"), entry("news:71", "event", "Long gone", "2026-09-20"),
    entry("news:71", "event", "Some day"), entry("message:61", "event", "Clubs start", "2026-10-05"),
    entry("message:61", "signup", ""), "not an object",
], ids=["cites nothing", "past", "no date", "a date the title lacks", "no text", "malformed"])
def test_with_fewer_than_three_entries_that_hold_it_is_left_out(weeks, dropped):
    weeks.model_reply = {"entries": [*weeks_reply()["entries"][:2], dropped]}

    assert weeks.run(*FIRST) == 0

    assert "From recent weeks" not in weeks.sent[0].text
    assert "one child only" not in weeks.sent[0].text


def test_it_comes_once_and_never_in_an_evening_brief(weeks):
    assert weeks.run(*FIRST) == 0
    calls = len(weeks.model_calls)

    assert weeks.run(*FIRST) == 0
    assert "From recent weeks" not in weeks.sent[1].text
    assert weeks.run() == 0
    assert len(weeks.model_calls) == calls


def test_an_evening_run_of_a_new_household_has_none(weeks):
    assert weeks.run() == 0
    assert weeks.sent == [] and weeks.model_calls == []


def test_the_setup_page_s_first_brief_has_it(weeks, capsys):
    assert weeks.run("--preview", "--lookback-hours", "72") == 0

    made = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith('{"preview"')]
    assert [m["preview"] for m in made][-2:] == ["writing", "made"]
    assert "From recent weeks" in made[-1]["html"]
    assert weeks.sent == [] and not weeks.state_path.exists()


def test_a_failure_leaves_the_first_brief_as_it_was(weeks):
    weeks.model_reply = RuntimeError("the model is down")

    assert weeks.run(*FIRST) == 0

    assert len(weeks.sent) == 1 and "From recent weeks" not in weeks.sent[0].text


def test_a_run_that_already_took_long_skips_it(weeks, monkeypatch):
    from datetime import timedelta

    from family_brief import recent_weeks
    monkeypatch.setattr(recent_weeks, "START_WITHIN", timedelta(seconds=-1))

    assert weeks.run(*FIRST) == 0

    assert weeks.model_calls == [] and len(weeks.sent) == 1


@pytest.mark.parametrize("texts", [["班级俱乐部报名", "选修课", "家长会"], ["one"]], ids=["whole", "cut short"])
def test_another_language_gets_it_translated_or_as_written(weeks, texts):
    weeks.config["email"]["to"] = ["parent@example.com", {"address": "partner@example.com", "language": "zh"}]
    weeks.model_reply = [weeks_reply(), {"per_kid": [], "calendar_events": [], "message_digest": "",
                                         "recent_weeks": [{"text": x} for x in texts]}]

    assert weeks.run(*FIRST) == 0

    chinese = next(m for m in weeks.sent if m.to == ["partner@example.com"]).text
    assert "近几周回顾" in chinese
    assert ("家长会" in chinese) == (len(texts) == 3) and ("Parents' evening" in chinese) == (len(texts) == 1)
    assert [e["text"] for e in payload_of(weeks.model_calls[1].prompt)["recent_weeks"]][0].startswith("Optional")
