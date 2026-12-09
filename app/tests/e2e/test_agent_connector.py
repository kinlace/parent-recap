"""`parent-recap agent-connector`, the read-only MCP server a Household's own agent starts (#1090,
ADR 0055), driven through main() by a test MCP client over stdio. `recent_messages` answers from
the archive through the AI filter for agents (ADR 0056): the Kids by name whatever `mask_kids`
says, Third Parties as "classmate A", "parent B", "teacher C" and the like, the same person the
same within one result, contact details as placeholders, Held-back Messages only counted per
Source with where to read them; Third Parties' names with the manage switch on; everything as it
is with the AI filter off. A day the archive has no evening for is named. `list_sources` says what
the Household reads, when each Source was last read and whether it can be read again, and before
the first evening run that there is no data yet and when the first Brief runs (#1140). Each call
is counted per tool and day, with nothing else."""
from __future__ import annotations

import io
import json
import re
import sys
from typing import Any

import pytest

from conftest import GATEWAY_KEY, Harness, msg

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
            "generated_at": f"{day}T21:00:00", "messages": [m.to_dict() for m in messages],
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
    assert list(tools) == ["list_sources", "recent_messages"]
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
    assert result["as_of"] == "2026-09-27T21:00:00"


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
