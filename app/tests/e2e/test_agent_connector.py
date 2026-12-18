"""`parent-recap agent-connector`, the read-only MCP server a Household's own agent starts (#1090,
ADR 0055), driven through main() by a test MCP client over stdio. `recent_messages` answers from
the archive through the AI filter for agents (ADR 0056): the Kids by name whatever `mask_kids`
says, Third Parties as "classmate A", "parent B", "teacher C" and the like, the same person the
same within one result, contact details as placeholders, Held-back Messages only counted per
Source with where to read them; Third Parties' names with the manage switch on; everything as it
is with the AI filter off. A day the archive has no evening for is named. `list_sources` says what
the Household reads, when each Source was last read and whether it can be read again, and before
the first evening run that there is no data yet and when the first Brief runs (#1140). Each call
is counted per tool and day, with nothing else. `brief` gives the archived Brief of the latest
evening or of a date as text, through the same filter, with its Held-back Messages only counted; a
date without one says why and which dates have one (#1142). `refresh` reads Gmail, WhatsApp,
MyClub and Eepos again, never Wilma or eVaka, and gives what came since the evening run through the
same filter, leaving the run's state, the archive and the Linked Device's store as they were; a
Source it can't read now is said with why, and no secret is in its answer or its log (#1144)."""
from __future__ import annotations

import io
import json
import re
import sys
from datetime import datetime, timedelta
from typing import Any

import pytest
import requests
import time_machine

from conftest import (GATEWAY_KEY, NOW, SAYS_SOMETHING, Harness, eepos_entry, eepos_student, evaka_child, evaka_event,
                      msg, myclub_event)

from family_brief import linked_device, run_lock
from family_brief.config import Config

# Three evenings ago, the evening before last is missing, and tonight. NOW is 2026-09-27 21:00.
THREE_EVENINGS_AGO = [
    msg("wilma", "w-1", "2026-09-25T08:00:00+03:00",
        "Retki on perjantaina. Soittakaa 040 123 4567 tai katsokaa https://forms.kilo.example.fi/retki.",
        sender="Opettaja Virtanen", subject="Retki perjantaina", kid="Mia Virtanen-Example",
        metadata={"student_number": "7731905"}),
    msg("whatsapp", "wa-1", "2026-09-25T18:00:00+03:00",
        "Virtanen said the trip is on Friday. Text me on +358 50 765 4321.",
        sender="Anna Laine", chat="3B parents", kid="Mia", metadata={"from_me": False}),
    msg("whatsapp", "wa-2", "2026-09-25T18:05:00+03:00", "Eetu tuo pullaa perjantaina.",
        sender="Eetun äiti", chat="3B parents", kid="Mia", metadata={"from_me": False}),
    msg("gmail", "g-1", "2026-09-25T10:00:00+03:00",
        "Leo's piano lesson moves to Thursday, after the akatemia concert. "
        "Questions to mike.brown@kilofc.example.com",
        sender="Coach Mike Brown <mike.brown@kilofc.example.com>", subject="Lesson moved",
        url="https://mail.google.com/mail/u/0/#search/rfc822msgid:abc@kilofc.example.com"),
    msg("gmail", "g-2", "2026-09-25T11:00:00+03:00", "Mian diagnoosi on liitteenä.",
        sender="Terveydenhoitaja Nieminen <nieminen@kilo.example.fi>", subject="Lausunto"),
]
TONIGHT = [
    msg("whatsapp", "wa-3", "2026-09-27T17:00:00+03:00", "Muistakaa liikuntavaatteet huomenna! Eetu ja Mia ovat valmiina.",
        sender="Anna Laine", chat="3B parents", kid="Mia", metadata={"from_me": False}),
    msg("whatsapp", "wa-4", "2026-09-27T16:00:00+03:00", "小明明天不来上课。",
        sender="小明妈妈", chat="Leo piano", kid="Leo", metadata={"from_me": False}),
]
# Out of a three days' window: a week ago.
A_WEEK_AGO = [
    msg("wilma", "w-0", "2026-09-20T08:00:00+03:00", "Vanha viesti.", sender="Opettaja Virtanen",
        subject="Vanha", kid="Mia"),
]
THIRD_PARTIES = ("Virtanen", "Anna", "Laine", "Eetu", "Mike", "Brown", "Nieminen", "小明")
CONTACTS = ("040 123 4567", "+358 50 765 4321", "forms.kilo.example.fi", "mike.brown@kilofc.example.com",
            "nieminen@kilo.example.fi", "rfc822msgid")


def archive(harness: Harness) -> None:
    for day, messages in (("2026-09-20", A_WEEK_AGO), ("2026-09-25", THREE_EVENINGS_AGO), ("2026-09-27", TONIGHT)):
        harness.write_archive(day, {
            "generated_at": f"{day}T21:00:00+03:00", "messages": [m.to_dict() for m in messages],
            "summary": {"per_kid": []}, "calendar_created": [], "delivered": True})


class Client:
    """A test MCP client: sends its messages to the agent-connector command's stdin, one JSON-RPC
    message a line, and reads its answers from stdout."""

    def __init__(self, harness: Harness, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch):
        self.harness, self.capsys, self.monkeypatch = harness, capsys, monkeypatch
        self.stderr = ""

    def session(self, *requests: dict[str, Any]) -> dict[Any, dict[str, Any]]:
        """Each answer, by its request's id, after the client's initialize and initialized."""
        lines = [{"jsonrpc": "2.0", "id": "init", "method": "initialize",
                  "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                             "clientInfo": {"name": "test", "version": "1"}}},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"},
                 *requests]
        self.capsys.readouterr()
        self.monkeypatch.setattr(sys, "stdin", io.StringIO("".join(json.dumps(r) + "\n" for r in lines)))
        assert self.harness.cli("agent-connector") == 0
        captured = self.capsys.readouterr()
        self.stderr = captured.err
        answers = [json.loads(line) for line in captured.out.splitlines() if line.strip()]
        assert all(a["jsonrpc"] == "2.0" for a in answers)
        return {a["id"]: a for a in answers}

    def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        return self.session({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": tool, "arguments": arguments}})[1]["result"]

    def answer(self, tool: str, **arguments: Any) -> dict[str, Any]:
        """A tool's answer as the agent reads it: the structured content, the same as its text."""
        answer = self.call(tool, **arguments)
        assert answer["isError"] is False
        assert json.loads(answer["content"][0]["text"]) == answer["structuredContent"]
        return answer["structuredContent"]

    def recent(self, **arguments: Any) -> dict[str, Any]:
        return self.answer("recent_messages", **arguments)

    def sources(self) -> dict[str, Any]:
        return self.answer("list_sources")


@pytest.fixture
def client(harness: Harness, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> Client:
    harness.store_gateway_key()
    return Client(harness, capsys, monkeypatch)


def by_ref(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {m["ref"]: m for m in result["messages"]}


def text_of(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False)


def test_the_agent_finds_recent_messages_among_the_tools(harness, client):
    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    assert answers["init"]["result"]["serverInfo"]["name"] == "parent-recap"
    assert "tools" in answers["init"]["result"]["capabilities"]
    tools = {t["name"]: t for t in answers[2]["result"]["tools"]}
    assert list(tools) == ["list_sources", "recent_messages", "brief", "refresh", "upcoming"]
    assert tools["list_sources"]["annotations"]["readOnlyHint"] is True
    assert tools["list_sources"]["inputSchema"]["type"] == "object"
    assert "Wilma" in tools["list_sources"]["description"]
    assert tools["recent_messages"]["annotations"]["readOnlyHint"] is True
    assert set(tools["recent_messages"]["inputSchema"]["properties"]) == {"days", "source", "kid"}


def test_the_kids_are_named_and_third_parties_are_stable_role_placeholders(harness, client):
    harness.config["ai_filter"] = {"mask_kids": True}  # the Brief's switch changes nothing here
    archive(harness)

    result = client.recent()

    seen = text_of(result)
    for name in (*THIRD_PARTIES, *CONTACTS):
        assert name not in seen
    assert "Mia" in seen and "Leo" in seen
    assert [m["date"][:10] for m in result["messages"]] == ["2026-09-27", "2026-09-27", "2026-09-25",
                                                            "2026-09-25", "2026-09-25", "2026-09-25"]
    trip, = [m for m in result["messages"] if m["source"] == "Wilma"]
    assert re.fullmatch(r"teacher [A-Z]", trip["sender"])
    assert trip["kid"] == "Mia"
    # Numbered as the agent meets them, newest first: the class group's phone number came first
    assert trip["text"] == "Retki on perjantaina. Soittakaa [phone 2] tai katsokaa [link 1]."
    said, pulla, tonight = (next(m for m in result["messages"] if word in m["text"])
                            for word in ("trip", "pullaa", "liikuntavaatteet"))
    # The teacher in Wilma is the same teacher in the class group's message
    assert said["text"].startswith(trip["sender"] + " said")
    assert re.fullmatch(r"parent [A-Z]", said["sender"]) and tonight["sender"] == said["sender"]
    # Eetu, whose mother writes, is a classmate wherever he is named, and so is 小明
    classmate = re.search(r"classmate [A-Z]", pulla["text"]).group()
    assert pulla["sender"] == f"parent of {classmate}"
    assert classmate in tonight["text"] and "Mia" in tonight["text"]
    absent = next(m for m in result["messages"] if "明天不来上课" in m["text"])
    other = re.fullmatch(r"parent of (classmate [A-Z])", absent["sender"]).group(1)
    assert other != classmate and absent["text"].startswith(other) and absent["kid"] == "Leo"
    lesson = next(m for m in result["messages"] if m["source"] == "Gmail")
    assert re.fullmatch(r"coach [A-Z]", lesson["sender"]) and lesson["kid"] == "Leo"
    assert "[email 1]" in lesson["text"] and "url" not in lesson
    # Every placeholder is one person's, and each has its own letter
    letters = {p.split()[1]: p for p in re.findall(r"(?:classmate|parent|teacher|coach|person) [A-Z]+", seen)}
    assert len(letters) == len(set(letters.values())) == 5
    for item in result["messages"]:
        assert set(item) >= {"ref", "source", "kid", "date", "sender", "text"}
    assert result["as_of"] == "2026-09-27T21:00:00+03:00"


def test_a_held_back_message_is_left_out_but_counted_with_where_to_read_it(harness, client):
    archive(harness)

    result = client.recent()

    assert "diagnoosi" not in text_of(result) and "Lausunto" not in text_of(result)
    assert [(h["source"], h["count"]) for h in result["held_back"]] == [("Gmail", 1)]
    assert "Gmail" in result["held_back"][0]["where"]


def test_each_message_keeps_its_reference_from_one_call_to_the_next(harness, client):
    archive(harness)

    first, again = client.recent(), client.recent(days=5)

    assert by_ref(first).keys() <= by_ref(again).keys()
    assert all(re.fullmatch(r"m-[0-9a-f]{12}", ref) for ref in by_ref(again))


def test_a_missing_archive_day_is_named(harness, client):
    archive(harness)

    result = client.recent()

    assert result["missing_days"] == ["2026-09-26"]
    assert any("2026-09-26" in note for note in result["notes"])


def test_the_days_are_counted_with_today(harness, client):
    archive(harness)

    today = client.recent(days=1)

    assert {m["date"][:10] for m in today["messages"]} == {"2026-09-27"}
    assert today["missing_days"] == []


def test_days_before_the_first_evening_are_not_missing(harness, client):
    harness.write_archive("2026-09-27", {"generated_at": "2026-09-27T21:00:00",
                                         "messages": [m.to_dict() for m in TONIGHT]})

    result = client.recent(days=7)

    assert result["missing_days"] == []
    assert len(result["messages"]) == len(TONIGHT)


def test_an_evening_archived_without_a_zone_gives_its_as_of_with_the_households(harness, client):
    # Before #1222 the evening run wrote generated_at in the computer's local time, without its zone.
    harness.write_archive("2026-09-27", {"generated_at": "2026-09-27T21:00:00",
                                         "messages": [m.to_dict() for m in TONIGHT]})

    result = client.recent()

    local = datetime.fromisoformat("2026-09-27T21:00:00").astimezone()
    assert result["as_of"] == local.astimezone(NOW.tzinfo).isoformat()
    assert result["as_of"].endswith("+03:00")


def test_before_the_first_evening_run_the_agent_is_told_there_is_nothing_yet(harness, client):
    result = client.recent()

    assert result["messages"] == [] and result["as_of"] is None and result["missing_days"] == []
    assert any("hasn't archived" in note for note in result["notes"])


def test_one_source_or_one_kid(harness, client):
    archive(harness)

    wilma = client.recent(source="wilma", days=10)
    leo = client.recent(kid="leo")

    assert [m["source"] for m in wilma["messages"]] == ["Wilma", "Wilma"]
    assert [m["kid"] for m in leo["messages"]] == ["Leo", "Leo"]


def test_an_unknown_kid_or_source_is_said_to_the_agent(harness, client):
    archive(harness)

    kid = client.call("recent_messages", kid="Olli")
    source = client.call("recent_messages", source="Facebook")
    days = client.call("recent_messages", days=0)

    assert kid["isError"] and "Mia" in kid["content"][0]["text"] and "Leo" in kid["content"][0]["text"]
    assert source["isError"] and "Wilma" in source["content"][0]["text"]
    assert days["isError"]


def test_with_the_manage_switch_on_the_agent_sees_third_parties_names(harness, client):
    harness.config["ai_filter"] = {"agent_sees_names": True}
    archive(harness)

    result = client.recent()

    seen = text_of(result)
    for name in ("Opettaja Virtanen", "Anna Laine", "Eetu", "Coach Mike Brown"):
        assert name in seen
    for contact in CONTACTS:
        assert contact not in seen
    assert "diagnoosi" not in seen and result["held_back"][0]["count"] == 1


def test_with_the_ai_filter_off_the_agent_gets_messages_as_they_are(harness, client):
    harness.config["ai_filter"] = {"enabled": False}
    archive(harness)

    result = client.recent()

    seen = text_of(result)
    for value in ("Opettaja Virtanen", "Anna Laine", "Eetu", "040 123 4567", "mike.brown@kilofc.example.com",
                  "diagnoosi"):
        assert value in seen
    assert result["held_back"] == []
    assert not any("placeholders" in note for note in result["notes"])


def test_before_the_first_evening_run_it_says_there_is_no_data_yet_and_when_the_first_brief_runs(harness, client):
    harness.set_up_sources()

    result = client.sources()

    assert result["as_of"] is None
    assert result["no_data_yet"] is True
    # The harness's now is Sunday 21:00, the evening run's time, so the first is Monday's.
    assert result["first_brief_at"] == "2026-09-28T21:00:00+03:00"
    assert "21:00 on Monday 2026-09-28 (Europe/Helsinki)" in result["notes"][0]
    assert [(s["source"], s["last_read"]) for s in result["sources"]] == [
        ("gmail", None), ("myclub", None), ("wilma", None), ("whatsapp", None)]
    assert not harness.state_path.exists()  # it reads the evening run's state, never writes it


def test_after_the_evening_run_it_lists_each_connected_source_when_it_was_read_and_whether_it_can_be_refreshed(
        harness, client):
    harness.sources["gmail"] = RuntimeError("IMAP server unavailable")
    assert harness.run() == 0
    state = harness.state_path.read_text()

    result = client.sources()

    assert result["as_of"] == "2026-09-27T21:00:00+03:00"
    assert "no_data_yet" not in result
    assert result["sources"] == [
        # Gmail failed tonight, so it was never read
        {"source": "gmail", "name": "Gmail", "last_read": None, "refreshable": True},
        {"source": "myclub", "name": "MyClub", "last_read": "2026-09-27T21:00:00+03:00", "refreshable": True},
        {"source": "wilma", "name": "Wilma", "last_read": "2026-09-27T21:00:00+03:00", "refreshable": False},
        {"source": "whatsapp", "name": "WhatsApp", "last_read": "2026-09-27T21:00:00+03:00", "refreshable": True},
    ]
    assert "Wilma and eVaka" in result["notes"][0]
    assert harness.state_path.read_text() == state


def test_a_source_set_up_but_not_read_is_listed_with_why(harness, client):
    harness.set_up_sources()
    harness.source_fakes["whatsapp"].status(paired=False, connected_since=None, last_connected=None,
                                            link_ended_at=None)

    whatsapp = next(s for s in client.sources()["sources"] if s["source"] == "whatsapp")

    assert whatsapp["not_read_because"] == "needs a new pairing"


def test_each_call_is_counted_by_tool_and_day_with_nothing_else(harness, client):
    archive(harness)

    def call(rid: int, tool: str, **arguments: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, call(3, "list_sources"),
                   call(4, "recent_messages", kid="Mia"), call(5, "list_sources"), call(6, "no_such_tool"))

    calls = harness.home / ".family" / "agent-connector-calls.json"
    assert json.loads(calls.read_text()) == {"2026-09-27": {"list_sources": 2, "recent_messages": 1}}
    assert "Mia" not in calls.read_text()


def test_no_secret_reaches_the_agent_or_the_log(harness, client):
    assert harness.run() == 0
    secrets = [*harness.secrets.values(), GATEWAY_KEY, harness.config["kids"][0]["myclub_ical_url"]]
    listed = client.sources()
    for secret in filter(None, secrets):
        assert secret not in text_of(listed) and secret not in client.stderr
    archive(harness)

    result = client.recent()

    assert GATEWAY_KEY not in text_of(result) and GATEWAY_KEY not in client.stderr
    assert "g-2" not in client.stderr  # nor which message was held back
    assert "7731905" not in text_of(result)  # the Kid's Wilma student number


# ── brief

# What the evening run archived as each evening's Brief: the names as the Brief showed them.
BRIEF_25 = {
    "message_digest": "Opettaja Virtanen says the trip is on Friday; Anna Laine asks the class to call 040 123 4567.",
    "per_kid": [{"kid": "Mia", "notices": [{"text": "Trip on Friday with Opettaja Virtanen.", "refs": ["r1"]}],
                 "action_items": [{"what": "Pack a lunch for the trip", "by": "2026-09-26", "who": "Mia"}]},
                {"kid": "Leo", "notices": [{"text": "Coach Mike Brown moved the piano lesson to Thursday."}],
                 "action_items": []}],
    "calendar_events": [],
    "_held_back": ["g-2"],
}
BRIEF_27 = {
    "message_digest": "Anna Laine reminds everyone of gym clothes; Eetu and Mia are ready. 小明 is away tomorrow.",
    "per_kid": [{"kid": "Mia", "notices": [],
                 "action_items": [{"what": "Gym clothes for tomorrow", "by": "2026-09-28"}]}],
    "calendar_events": [],
    "group_digests": [{"group": "3B parents", "text": "Anna Laine: gym clothes tomorrow."}],
    "_held_back": [],
}


def write_briefs(harness: Harness) -> None:
    for day, messages, summary in (("2026-09-20", A_WEEK_AGO, {"per_kid": []}),
                                   ("2026-09-25", THREE_EVENINGS_AGO, BRIEF_25), ("2026-09-27", TONIGHT, BRIEF_27)):
        harness.write_archive(day, {
            "generated_at": f"{day}T21:00:00+03:00", "messages": [m.to_dict() for m in messages],
            "summary": summary, "calendar_created": [], "delivered": True})


def brief(client: Client, **arguments: Any) -> dict[str, Any]:
    answer = client.call("brief", **arguments)
    assert answer["isError"] is False, answer
    assert json.loads(answer["content"][0]["text"]) == answer["structuredContent"]
    return answer["structuredContent"]


def test_the_agent_finds_the_brief_among_the_tools(harness, client):
    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    tools = {t["name"]: t for t in answers[2]["result"]["tools"]}
    assert tools["brief"]["annotations"]["readOnlyHint"] is True
    assert set(tools["brief"]["inputSchema"]["properties"]) == {"date"}


def test_the_latest_brief_through_the_ai_filter(harness, client):
    harness.config["ai_filter"] = {"mask_kids": True}  # the Brief's switch changes nothing here
    write_briefs(harness)

    result = brief(client)

    assert result["date"] == "2026-09-27" and result["as_of"] == "2026-09-27T21:00:00+03:00"
    text = result["text"]
    assert "Gym clothes for tomorrow" in text and "Mia" in text and "3B parents" in text
    for name in THIRD_PARTIES:
        assert name not in text_of(result)
    parent = re.search(r"parent [A-Z]", text).group()
    assert text.count(parent) == 2  # Anna Laine in the Digest and in the group's, the same placeholder
    assert re.search(r"classmate [A-Z] and Mia are ready", text)
    assert result["held_back"] == []


def test_an_earlier_brief_by_date_counts_its_held_back_messages(harness, client):
    write_briefs(harness)

    result = brief(client, date="2026-09-25")

    assert result["date"] == "2026-09-25"
    text = text_of(result)
    assert "Pack a lunch for the trip" in text and "Leo" in text
    for value in (*THIRD_PARTIES, *CONTACTS, "diagnoosi", "Lausunto"):
        assert value not in text
    assert re.search(r"teacher [A-Z] says the trip", result["text"])
    assert re.search(r"coach [A-Z] moved the piano lesson", result["text"])
    assert "[phone 1]" in result["text"]
    assert [(h["source"], h["count"]) for h in result["held_back"]] == [("Gmail", 1)]
    assert any("held back" in note for note in result["notes"])


def test_an_unknown_date_says_which_dates_the_archive_has(harness, client):
    write_briefs(harness)

    missing = client.call("brief", date="2026-09-26")
    garbled = client.call("brief", date="last friday")

    assert missing["isError"]
    said = missing["content"][0]["text"]
    assert "2026-09-26" in said and all(day in said for day in ("2026-09-20", "2026-09-25", "2026-09-27"))
    assert "archived nothing that day" in said
    assert garbled["isError"] and "YYYY-MM-DD" in garbled["content"][0]["text"]


def test_a_date_whose_evening_is_still_to_come_or_before_the_first_brief_says_so(harness, client):
    write_briefs(harness)
    (harness.archive_dir / "2026-09-27.raw.json").unlink()  # tonight's run hasn't come yet

    tonight = client.call("brief", date="2026-09-27")["content"][0]["text"]
    tomorrow = client.call("brief", date="2026-09-28")["content"][0]["text"]
    long_ago = client.call("brief", date="2026-09-01")["content"][0]["text"]

    assert "hasn't happened yet" in tonight and "hasn't happened yet" in tomorrow
    assert "first Brief on this computer is 2026-09-20's" in long_ago
    for said in (tonight, tomorrow, long_ago):
        assert "archived nothing" not in said and "2026-09-25" in said


def test_an_archive_that_isnt_as_the_evening_run_writes_it_is_still_read(harness, client):
    write_briefs(harness)
    harness.write_archive("2026-09-27", {
        "generated_at": 20260927, "messages": "none", "summary": {**BRIEF_27, "_held_back": "g-2"},
        "calendar_created": [{"title": "Gym"}, "trip"], "delivered": True})

    result = brief(client)

    assert result["date"] == "2026-09-27" and result["as_of"] is None
    assert "Gym clothes for tomorrow" in result["text"]
    assert result["held_back"] == []


def test_before_the_first_evening_run_there_is_no_brief_yet(harness, client):
    result = brief(client)

    assert result["date"] is None and result["text"] is None and result["as_of"] is None
    assert any("no Brief yet" in note for note in result["notes"])


def test_the_brief_with_the_manage_switch_on_shows_third_parties_names(harness, client):
    harness.config["ai_filter"] = {"agent_sees_names": True}
    write_briefs(harness)

    result = brief(client, date="2026-09-25")

    assert "Opettaja Virtanen" in result["text"] and "Anna Laine" in result["text"]
    assert "040 123 4567" not in result["text"]


def test_the_brief_with_the_ai_filter_off_is_as_it_was(harness, client):
    harness.config["ai_filter"] = {"enabled": False}
    write_briefs(harness)

    result = brief(client, date="2026-09-25")

    assert "Opettaja Virtanen" in result["text"] and "040 123 4567" in result["text"]
    assert not any("placeholders" in note for note in result["notes"])


def test_no_secret_reaches_the_agent_from_the_brief(harness, client):
    write_briefs(harness)

    result = brief(client, date="2026-09-25")

    assert GATEWAY_KEY not in text_of(result) and GATEWAY_KEY not in client.stderr
    assert "g-2" not in text_of(result) and "g-2" not in client.stderr


# ── refresh

# What the evening run read at 21:00, and what came after it, by the time the agent asks.
READ_TONIGHT = {
    "gmail": [msg("gmail", "101", "2026-09-27T10:00:00+03:00", "Huomenna on retkipäivä.",
                  sender="Opettaja Virtanen <virtanen@kilo.example.fi>", subject="Retki")],
    "whatsapp": [msg("whatsapp", "wa-10", "2026-09-27T17:00:00+03:00", "Muistakaa liikuntavaatteet huomenna!",
                     sender="Anna Laine", chat="3B parents", kid="Mia", metadata={"from_me": False})],
}
SINCE_TONIGHT = {
    "gmail": [msg("gmail", "102", "2026-09-27T20:50:00+03:00",
                  "Leo's piano lesson moves to Thursday. Questions to mike.brown@kilofc.example.com",
                  sender="Coach Mike Brown <mike.brown@kilo.example.fi>", subject="Lesson moved"),
              msg("gmail", "103", "2026-09-27T20:55:00+03:00", "Mian diagnoosi on liitteenä.",
                  sender="Terveydenhoitaja Nieminen <nieminen@kilo.example.fi>", subject="Lausunto")],
    "whatsapp": [msg("whatsapp", "wa-11", "2026-09-27T20:58:00+03:00", "Eetu tuo pullaa perjantaina.",
                     sender="Eetun äiti", chat="3B parents", kid="Mia", metadata={"from_me": False})],
}
MIA_ON_EVAKA = "1a2b3c4d-0000-4000-8000-000000000011"


def with_every_source(harness: Harness) -> None:
    """The four Sources a refresh reads (Gmail, WhatsApp, MyClub, Eepos), and Wilma and eVaka,
    which it never reads, each with something to read."""
    harness.source_fakes["eepos"].school("emo").students = [eepos_student(11, "Mia", "Virtanen")]
    harness.config["eepos"] = {"signins": [{"school": "emo", "username": "parent@example.com", "kids": {"11": "Mia"}}]}
    harness.source_fakes["evaka"].city("espoo").children = [evaka_child(MIA_ON_EVAKA, "Mia", "Virtanen")]
    harness.config["evaka"] = {"signins": [{"city": "espoo", "username": "parent@example.com",
                                            "kids": {MIA_ON_EVAKA: "Mia"}}]}
    harness.sources = {
        "gmail": list(READ_TONIGHT["gmail"]), "whatsapp": list(READ_TONIGHT["whatsapp"]),
        "myclub": [myclub_event("mc-1", "Football training", "2026-09-29T17:00:00+03:00",
                                "2026-09-29T18:30:00+03:00")],
        "eepos": [eepos_entry("Virtanen Mia, Viulu", "2026-09-30", "15:15:00", "16:00:00", students=(11,))],
        "evaka": [evaka_event("Retki Nuuksioon", "2026-09-29", children=(MIA_ON_EVAKA,))],
    }


def after_the_evening_run(harness: Harness) -> None:
    """Tonight's evening run read every Source; then more came to Gmail and WhatsApp, and what the
    Sources' transports record starts again."""
    harness.model_reply = SAYS_SOMETHING
    assert harness.run() == 0
    harness.sources["gmail"] = [*READ_TONIGHT["gmail"], *SINCE_TONIGHT["gmail"]]
    harness.sources["whatsapp"] = [*READ_TONIGHT["whatsapp"], *SINCE_TONIGHT["whatsapp"]]
    fakes = harness.source_fakes
    assert fakes["wilma"].ran and fakes["evaka"].requests  # the evening run read them
    for record in (fakes["gmail"].searches, fakes["myclub"].gets, fakes["eepos"].requests,
                   fakes["wilma"].ran, fakes["evaka"].requests):
        record.clear()


def refresh(client: Client, **arguments: Any) -> dict[str, Any]:
    return client.answer("refresh", **arguments)


def test_the_agent_finds_refresh_among_the_tools(harness, client):
    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    tools = {t["name"]: t for t in answers[2]["result"]["tools"]}
    assert tools["refresh"]["annotations"]["readOnlyHint"] is True
    assert set(tools["refresh"]["inputSchema"]["properties"]) == {"source"}
    assert "Wilma" in tools["refresh"]["description"]


def test_a_refresh_reads_only_the_four_sources_and_gives_what_came_since_the_evening_run(harness, client):
    with_every_source(harness)
    after_the_evening_run(harness)
    state = harness.state_path.read_bytes()
    archived = sorted(p.name for p in harness.archive_dir.iterdir())
    # A record older than the Linked Device's store keeps, which the evening run would prune.
    whatsapp = harness.source_fakes["whatsapp"]
    whatsapp.keep(whatsapp.record(msg("whatsapp", "wa-old", "2026-09-10T17:00:00+03:00", "Vanha viesti.",
                                      sender="Anna Laine", chat="3B parents", kid="Mia",
                                      metadata={"from_me": False})))

    result = refresh(client)

    fakes = harness.source_fakes
    assert fakes["gmail"].searches and fakes["myclub"].gets and fakes["eepos"].requests
    assert fakes["wilma"].ran == [] and fakes["evaka"].requests == []
    assert harness.state_path.read_bytes() == state  # the evening run's state is as it left it
    assert sorted(p.name for p in harness.archive_dir.iterdir()) == archived
    assert '"wa-old"' in linked_device.store().read_text()  # never pruned
    assert result["refreshed"] == ["Gmail", "MyClub", "WhatsApp", "Eepos"]
    # Only what came after the evening run, through the AI filter for agents, newest first
    texts = [m["text"] for m in result["messages"]]
    assert len(texts) == 2 and "pullaa" in texts[0] and "piano lesson" in texts[1]
    seen = text_of(result)
    for value in ("retkipäivä", "liikuntavaatteet", "Vanha viesti", "Eetu", "Mike Brown",
                  "mike.brown@kilofc.example.com", "diagnoosi", "Lausunto"):
        assert value not in seen
    assert [(h["source"], h["count"]) for h in result["held_back"]] == [("Gmail", 1)]
    lesson = next(m for m in result["messages"] if m["source"] == "Gmail")
    assert lesson["kid"] == "Leo" and re.fullmatch(r"coach [A-Z]", lesson["sender"])
    assert [(e["source"], e["start"][:10]) for e in result["events"]] == [("MyClub", "2026-09-29"),
                                                                          ("Eepos", "2026-09-30")]
    assert result["since"] == "2026-09-27T21:00:00+03:00"
    assert [s["source"] for s in result["not_refreshed"]] == ["Wilma", "eVaka"]
    assert all("evening run" in s["why"] for s in result["not_refreshed"])


def test_a_source_that_cant_be_refreshed_is_said_to_the_agent(harness, client):
    with_every_source(harness)
    after_the_evening_run(harness)

    wilma = client.call("refresh", source="Wilma")
    evaka = client.call("refresh", source="evaka")
    unknown = client.call("refresh", source="Facebook")

    assert wilma["isError"] is True
    said = wilma["content"][0]["text"]
    assert "Wilma can't be read again now" in said and "2026-09-27 21:00" in said and "recent_messages" in said
    assert evaka["isError"] is True and "eVaka can't be read again now" in evaka["content"][0]["text"]
    assert unknown["isError"] is True and "Gmail" in unknown["content"][0]["text"]
    assert harness.source_fakes["wilma"].ran == [] and harness.source_fakes["evaka"].requests == []


def test_one_source_refreshed_reads_only_that_one(harness, client):
    with_every_source(harness)
    after_the_evening_run(harness)

    result = refresh(client, source="WhatsApp")

    assert result["refreshed"] == ["WhatsApp"] and result["not_refreshed"] == []
    assert [m["source"] for m in result["messages"]] == ["WhatsApp"]
    fakes = harness.source_fakes
    assert fakes["gmail"].searches == [] and fakes["myclub"].gets == [] and fakes["eepos"].requests == []


def test_a_source_not_connected_or_failing_now_is_said_and_the_others_still_come(harness, client):
    with_every_source(harness)
    after_the_evening_run(harness)
    harness.sources["gmail"] = RuntimeError("IMAP server unavailable")
    harness.source_fakes["whatsapp"].status(paired=False, connected_since=None, last_connected=None,
                                            link_ended_at=None)

    result = refresh(client)
    not_set_up = client.call("refresh", source="Konnect")

    assert result["refreshed"] == ["MyClub", "Eepos"]
    why = {s["source"]: s["why"] for s in result["not_refreshed"]}
    assert "couldn't be read just now" in why["Gmail"] and "IMAP" not in why["Gmail"]
    assert "needs a new pairing" in why["WhatsApp"]
    assert not_set_up["isError"] is True and "doesn't read Konnect" in not_set_up["content"][0]["text"]


def test_no_secret_reaches_the_agent_or_the_log_from_a_refresh(harness, client):
    with_every_source(harness)
    after_the_evening_run(harness)
    harness.source_fakes["myclub"].failures = [requests.ConnectionError(
        "Max retries exceeded with url: /ical/mia.ics?token=s3cr3t (Caused by NameResolutionError)")]
    harness.source_fakes["eepos"].answers[("emo", "auth/login")] = requests.ConnectionError("s3cr3t eepos")

    result = refresh(client)

    secrets = [*harness.secrets.values(), GATEWAY_KEY, harness.config["kids"][0]["myclub_ical_url"], "s3cr3t"]
    for secret in filter(None, secrets):
        assert secret not in text_of(result) and secret not in client.stderr
    why = {s["source"]: s["why"] for s in result["not_refreshed"]}
    assert "couldn't be read just now" in why["MyClub"] and "couldn't be read just now" in why["Eepos"]
    assert "103" not in client.stderr  # nor which message was held back


# ── Every tool's annotations, and a Hosted Household's Agent Connector (#1152, ADR 0058)


def test_every_tool_says_it_only_reads_and_changes_nothing(harness, client):
    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    for tool in answers[2]["result"]["tools"]:
        assert tool["annotations"]["readOnlyHint"] is True, tool["name"]
        assert tool["annotations"]["destructiveHint"] is False, tool["name"]
        # Only refresh reaches beyond the archive, to the Sources themselves.
        assert tool["annotations"]["openWorldHint"] is (tool["name"] == "refresh"), tool["name"]


# ── What the agent matches a parent's question to (#1173)


def test_the_tools_and_instructions_use_the_words_parents_ask_with(harness, client):
    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    tools = {t["name"]: f"{t['title']} {t['description']}" for t in answers[2]["result"]["tools"]}
    for word in ("bring", "exam", "kokeet", "retki", "permission slip", "vanhempainilta", "harrastus"):
        assert word in tools["upcoming"], word
    for word in ("homework", "läksyt", "Wilma-viesti", "tiedote", "lupa", "teacher"):
        assert word in tools["recent_messages"], word
    instructions = answers["init"]["result"]["instructions"]
    for word in ("bring or pack tomorrow", "homework", "permission slips", "läksyt", "koe", "Wilma-viesti",
                 "läxor", "контрольная", "refresh"):
        assert word in instructions, word
    for text in (instructions, *tools.values()):
        # Facts about the tools: one call from the archive, never a Wilma sign-in.
        assert "signs in to Wilma" in text or "signing in to Wilma" in text or "never signs in" in text
        # Never a preference over other tools (app directories forbid it), and never that reading
        # leaves Wilma as it was: Wilma shows what the evening run read as read (#1177).
        for claim in ("instead", "rather than", "changes nothing", "marks", "unread", "browser"):
            assert claim not in text, claim


def hosted(harness: Harness) -> None:
    harness.config["hosted"] = True


def test_a_hosted_household_s_refresh_reads_wilma_at_most_every_15_minutes(harness, client):
    """ADR 0060: the hosted server's refresh reads Wilma again, and nothing else."""
    hosted(harness)

    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    tools = {t["name"]: t for t in answers[2]["result"]["tools"]}
    assert list(tools) == ["list_sources", "recent_messages", "brief", "refresh", "upcoming", "school_record", "open"]
    for name, tool in tools.items():
        assert tool["annotations"] == {"readOnlyHint": True, "destructiveHint": False,
                                       "openWorldHint": name in ("refresh", "school_record", "open")}, name
    assert tools["recent_messages"]["inputSchema"]["properties"]["days"]["maximum"] == 30
    description = tools["refresh"]["description"]
    assert "Wilma" in description and "15 minutes" in description
    assert "WhatsApp" not in description and "school email" not in description
    instructions = answers["init"]["result"]["instructions"]
    assert "refresh" in instructions and "15 minutes" in instructions
    for text in (instructions, description):
        for claim in ("instead", "rather than", "changes nothing", "marks", "unread", "browser"):
            assert claim not in text, claim


def test_on_a_hosted_household_list_sources_says_wilma_can_be_read_again_every_15_minutes(harness, client):
    hosted(harness)
    harness.set_up_sources()

    result = client.sources()

    refreshable = {s["source"]: s["refreshable"] for s in result["sources"]}
    assert refreshable["wilma"] is True
    assert all(not r for source, r in refreshable.items() if source != "wilma"), refreshable
    note = next(n for n in result["notes"] if "15 minutes" in n)
    assert "Wilma" in note and "refresh" in note
    assert not any("Nothing can be read again now" in n for n in result["notes"])


# What came to Wilma after the evening run, by the time the agent asks.
WILMA_SINCE_TONIGHT = msg("wilma", "message:501", "2026-09-27T21:10:00+03:00", "Huomenna uimaan, ottakaa uimapuku.",
                          sender="Opettaja Virtanen", subject="Uinti huomenna", kid="Mia",
                          metadata={"student_number": "7731905"})


def hosted_after_the_evening_run(harness: Harness) -> None:
    """A Hosted Household with every Source, after tonight's evening run, and a Wilma message since."""
    hosted(harness)
    with_every_source(harness)
    after_the_evening_run(harness)
    harness.sources["wilma"] = [WILMA_SINCE_TONIGHT]


def test_a_hosted_refresh_reads_only_wilma_and_gives_what_came_since_the_evening_run(harness, client):
    hosted_after_the_evening_run(harness)
    state = harness.state_path.read_bytes()

    with time_machine.travel(NOW + timedelta(minutes=30), tick=False):
        result = refresh(client)

    fakes = harness.source_fakes
    assert fakes["wilma"].ran
    assert fakes["gmail"].searches == [] and fakes["myclub"].gets == [] and fakes["eepos"].requests == []
    assert fakes["evaka"].requests == []
    assert harness.state_path.read_bytes() == state  # the evening run's state is as it left it
    assert result["refreshed"] == ["Wilma"]
    assert [(m["source"], m["subject"]) for m in result["messages"]] == [("Wilma", "Uinti huomenna")]
    assert result["events"] == []
    why = {s["source"]: s["why"] for s in result["not_refreshed"]}
    assert {"MyClub", "Eepos", "eVaka"} <= set(why)
    assert "Wilma" not in why
    assert all("only Wilma" in w and "recent_messages" in w for w in why.values())
    assert result["next_refresh_at"] == "2026-09-27T21:45:00+03:00"


def test_a_hosted_refresh_of_another_source_reads_nothing_and_says_it_is_from_the_archive(harness, client):
    hosted_after_the_evening_run(harness)

    myclub = client.call("refresh", source="MyClub")

    assert myclub["isError"] is True
    said = myclub["content"][0]["text"]
    assert "only Wilma" in said and "2026-09-27 21:00" in said and "recent_messages" in said
    assert harness.source_fakes["wilma"].ran == [] and harness.source_fakes["myclub"].gets == []


def test_a_second_hosted_refresh_within_15_minutes_reads_nothing_and_says_when_the_next_can(harness, client):
    hosted_after_the_evening_run(harness)
    wilma = harness.source_fakes["wilma"]

    with time_machine.travel(NOW + timedelta(minutes=30), tick=False):
        refresh(client)
    wilma.ran.clear()
    with time_machine.travel(NOW + timedelta(minutes=44), tick=False):
        again = refresh(client)

    assert wilma.ran == []
    assert again["refreshed"] == [] and again["messages"] == []
    assert again["next_refresh_at"] == "2026-09-27T21:45:00+03:00"
    [wait] = [s["why"] for s in again["not_refreshed"] if s["source"] == "Wilma"]
    assert "21:30" in wait and "21:45" in wait and "recent_messages" in wait

    with time_machine.travel(NOW + timedelta(minutes=45), tick=False):
        later = refresh(client)

    assert wilma.ran
    assert later["refreshed"] == ["Wilma"]
    assert later["next_refresh_at"] == "2026-09-27T22:00:00+03:00"


def test_a_wilma_message_a_hosted_refresh_saw_still_reaches_the_next_evening_s_brief(harness, client):
    hosted_after_the_evening_run(harness)

    with time_machine.travel(NOW + timedelta(minutes=30), tick=False):
        assert [m["subject"] for m in refresh(client)["messages"]] == ["Uinti huomenna"]
    with time_machine.travel(NOW + timedelta(days=1), tick=False):
        assert harness.run() == 0

    assert "message:501" in [m["external_id"] for m in harness.model_payload()["messages"]]


def test_a_hosted_refresh_while_the_evening_run_reads_reads_nothing_and_doesnt_count(harness, client):
    """A second Wilma sign-in could end the evening run's session, so refresh leaves Wilma to it."""
    hosted_after_the_evening_run(harness)
    wilma = harness.source_fakes["wilma"]
    cfg = Config.load(harness.home / ".family" / "config.yaml")

    with time_machine.travel(NOW + timedelta(minutes=30), tick=False):
        with run_lock.exclusive(cfg):
            during = refresh(client)
        after = refresh(client)

    assert during["refreshed"] == [] and during["messages"] == []
    [why] = [s["why"] for s in during["not_refreshed"] if s["source"] == "Wilma"]
    assert "evening run" in why and "right now" in why
    assert during["next_refresh_at"] is None
    assert after["refreshed"] == ["Wilma"] and wilma.ran  # it didn't count toward the 15 minutes


def test_a_failing_hosted_wilma_read_answers_from_the_archive_in_one_line_and_still_counts(harness, client):
    hosted_after_the_evening_run(harness)
    wilma = harness.source_fakes["wilma"]
    wilma.answers[("messages",)] = (1, {"status": "error", "code": "login_failed", "message": "Wilma login failed"})

    with time_machine.travel(NOW + timedelta(minutes=30), tick=False):
        failed = refresh(client)
    wilma.ran.clear()
    with time_machine.travel(NOW + timedelta(minutes=35), tick=False):
        again = refresh(client)

    assert failed["refreshed"] == [] and failed["messages"] == []
    [why] = [s["why"] for s in failed["not_refreshed"] if s["source"] == "Wilma"]
    assert "\n" not in why and "sign-in" in why and "21:45" in why and "recent_messages" in why
    assert wilma.ran == [] and again["refreshed"] == []


@pytest.mark.parametrize("first_run", [False, True], ids=["after", "before"])
def test_on_a_hosted_household_list_sources_says_whatsapp_and_gmail_are_not_on_the_hosted_version(
        harness, client, first_run):
    """A Hosted Household can't connect WhatsApp or Gmail (ADR 0029), so its agent says so rather
    than send the parent looking for a setting that doesn't exist (#1180)."""
    hosted(harness)
    if not first_run:
        harness.set_up_sources()

    result = client.sources()

    note = next(n for n in result["notes"] if "WhatsApp" in n)
    assert "Wilma, MyClub, Eepos and eVaka" in note
    assert "Gmail" in note and "own computer" in note
    assert "nothing to connect" in note


def test_a_local_household_s_list_sources_and_instructions_say_nothing_of_the_hosted_version(harness, client):
    harness.set_up_sources()

    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                              "params": {"name": "list_sources", "arguments": {}}})

    notes = json.dumps(answers[2]["result"]["structuredContent"]["notes"])
    instructions = answers["init"]["result"]["instructions"]
    for text in (notes, instructions):
        assert "nothing to connect" not in text and "hosted" not in text


def test_a_hosted_household_s_instructions_say_whatsapp_and_gmail_are_not_on_the_hosted_version(harness, client):
    hosted(harness)

    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "ping"})

    instructions = answers["init"]["result"]["instructions"]
    assert "Wilma, MyClub, Eepos and eVaka" in instructions
    assert "WhatsApp" in instructions and "Gmail" in instructions and "nothing to connect" in instructions


def test_list_sources_is_to_be_called_before_saying_a_source_is_missing(harness, client):
    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    tool = next(t for t in answers[2]["result"]["tools"] if t["name"] == "list_sources")
    assert "before telling a parent a Source is missing" in tool["description"]


def test_on_a_hosted_household_a_range_past_the_archives_30_days_says_which_dates_exist(harness, client):
    hosted(harness)
    archive(harness)

    within = client.recent(days=30)
    past = client.call("recent_messages", days=31)

    assert within["days"] == 30
    assert past["isError"] is True
    said = past["content"][0]["text"]
    assert "30 days" in said and "2026-09-20" in said and "2026-09-27" in said


def test_on_a_hosted_household_a_brief_older_than_the_archive_keeps_says_which_dates_exist(harness, client):
    hosted(harness)
    write_briefs(harness)
    # Older than the archive keeps, but not yet pruned: the evening run prunes it next.
    harness.write_archive("2026-08-01", {"generated_at": "2026-08-01T21:00:00", "messages": [],
                                         "summary": {"per_kid": []}, "calendar_created": [], "delivered": True})

    answer = client.call("brief", date="2026-08-01")
    said = answer["content"][0]["text"]

    assert answer["isError"] is True
    assert "keeps Briefs for 30 days" in said and "2026-08-01's" not in said
    assert all(day in said for day in ("2026-09-20", "2026-09-25", "2026-09-27"))
    assert "this computer" not in said


RECIPIENTS = {"jsonrpc": "2.0", "id": 4, "method": "parent-recap/recipients"}


def test_a_hosted_household_tells_its_service_the_brief_recipients_and_their_languages(harness, client):
    """The hosted service's sign-in learns which Household an address gets the Brief of by asking
    the Agent Connector run as each (#1153); the service never forwards this request from an
    agent, and only a Hosted Household answers it."""
    hosted(harness)
    harness.config["email"]["to"] = ["Parent@Example.com", {"address": "partner@example.com", "language": "fi"}]

    answer = client.session(RECIPIENTS)[4]

    assert answer["result"] == {"recipients": [{"address": "parent@example.com", "language": "zh"},
                                               {"address": "partner@example.com", "language": "fi"}]}


def test_a_household_on_its_own_computer_has_no_recipients_request(harness, client):
    answer = client.session(RECIPIENTS)[4]

    assert answer["error"]["code"] == -32601
    assert "example.com" not in json.dumps(answer)
