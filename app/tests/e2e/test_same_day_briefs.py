"""Two Briefs on one day, end to end (#1414): a Household signs up in the afternoon and gets its
first Brief, and that evening's run sends another. Later evenings re-remind the Action Items of
both, and the Agent Connector, on the family's computer and hosted, and the AI filter's report
show the day once with everything in it. The pinned "now" is Sunday 2026-09-27 21:00 in Helsinki."""
from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import time_machine

from conftest import NOW, msg
from test_agent_connector import client  # noqa: F401 - a fixture
from test_agent_service import VIRTANEN, hosted  # noqa: F401 - a fixture
from test_ai_filter_report import counts, report

DAY = "2026-09-27"
SLIP, BOOTS = "Sign the trip slip", "Bring rubber boots"
FIRST = ("--first-brief", "--lookback-hours", "72")


def reply(what: str, ref: str, by: str, digest: str) -> dict[str, Any]:
    return {"per_kid": [{"kid": "Mia", "notices": [], "action_items": [{"what": what, "by": by, "refs": [ref]}]}],
            "calendar_events": [], "message_digest": digest}


def sign_up_day(h: Any, second_reaches_them: bool = True) -> None:
    """The first Brief at 16:00, and the evening's at 21:00 with a message that came in between."""
    h.config["summary_language"] = "en"
    h.sources = {"wilma": [msg("wilma", "message:1", "2026-09-27T10:00:00+03:00", "The slip is due on Wednesday.",
                               sender="Opettaja Virtanen", subject="Retki", kid="Mia")]}
    h.model_reply = reply(SLIP, "message:1", "2026-09-30", "- The trip is on Thursday")
    with time_machine.travel(NOW - timedelta(hours=5), tick=False):
        assert h.run(*FIRST) == 0
    h.sources["wilma"].append(msg("wilma", "message:2", "2026-09-27T19:00:00+03:00", "Boots on Wednesday, please.",
                                  sender="Opettaja Laine", subject="Saappaat", kid="Mia"))
    h.model_reply = reply(BOOTS, "message:2", "2026-09-30", "- Boots are needed")
    if not second_reaches_them:
        h.email_error = OSError("the relay is down")
    h.run()
    h.email_error = None


def on(h: Any, days: int) -> int:
    with time_machine.travel(NOW + timedelta(days=days), tick=False):
        return h.run()


def told_to_the_model(h: Any) -> list[tuple[str, str]]:
    return [(night["date"], a["what"]) for night in h.model_payload()["earlier_briefs"]
            for kid in night["per_kid"] for a in kid["action_items"]]


def test_the_action_items_of_both_are_re_reminded_on_the_eve_of_their_day(harness):
    sign_up_day(harness)
    assert len(harness.sent) == 2
    asked = len(harness.model_calls)

    assert on(harness, 2) == 0  # Tuesday, with nothing new

    assert len(harness.model_calls) == asked + 1
    assert told_to_the_model(harness) == [(DAY, SLIP), (DAY, BOOTS)]


def test_the_second_briefs_messages_come_again_when_it_reached_nobody(harness):
    sign_up_day(harness, second_reaches_them=False)
    assert len(harness.sent) == 1

    assert on(harness, 1) == 0

    assert [m["external_id"] for m in harness.model_payload()["messages"]] == ["message:2"]
    assert told_to_the_model(harness) == [(DAY, SLIP)]


def the_day_once(recent: dict[str, Any], brief: dict[str, Any], upcoming: dict[str, Any]) -> None:
    """What an agent is told of the day: each Message, the whole Brief and each Action Item, once."""
    assert sorted(m["subject"] for m in recent["messages"]) == ["Retki", "Saappaat"]
    assert brief["date"] == DAY and brief["as_of"] == f"{DAY}T21:00:00+03:00"
    for text in (SLIP, BOOTS, "The trip is on Thursday", "Boots are needed", "### Mia"):
        assert brief["text"].count(text) == 1, text
    [mia] = upcoming["kids"]
    assert sorted(i["text"] for i in mia["items"] if i["kind"] == "due") == [BOOTS, SLIP]


def test_the_agent_connector_sees_the_day_once(harness, client):  # noqa: F811
    sign_up_day(harness)

    the_day_once(client.recent(days=1), client.answer("brief"), client.answer("upcoming"))


def test_the_hosted_agent_service_sees_the_day_once(harness, hosted):  # noqa: F811
    harness.config["hosted"] = True
    sign_up_day(harness)
    data = json.loads((harness.archive_dir / f"{DAY}.raw.json").read_text(encoding="utf-8"))
    hosted.household(VIRTANEN, harness.config, {DAY: data})
    token = hosted.token(VIRTANEN)

    the_day_once(*(hosted.call(token, tool)["structuredContent"] for tool in ("recent_messages", "brief", "upcoming")))


def test_the_ai_filter_report_counts_the_day_once(harness, capsys):
    sign_up_day(harness)
    capsys.readouterr()

    found = counts(report(harness, capsys))

    assert (found["Evenings read"], found["Messages read"]) == (1, 2)
