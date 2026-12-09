"""`parent-recap agent-connector`, the Agent Connector (#1090, #1140): a parent's own agent starts it and
talks MCP to it over stdio. Here a test MCP client sends its requests on stdin and reads the replies
on stdout, through main(), as the agent would: what tools it lists, and what `list_sources` tells
the agent before and after the evening run. Every answer has `as_of`; no secret appears in any
answer or log line; each call is counted per tool and day, with nothing else. The tests that run no
evening run also run on Windows' CI (`windows_too`)."""
from __future__ import annotations

import io
import json
import logging
import sys
from typing import Any

import pytest

from conftest import GATEWAY_KEY, Harness

AGENT = {"name": "test-agent", "version": "1.0"}


class Client:
    """A test MCP client: the requests one session of an agent sends, then the replies."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self._id = 0

    def request(self, method: str, params: dict[str, Any] | None = None) -> int:
        self._id += 1
        self.send({"jsonrpc": "2.0", "id": self._id, "method": method, **({"params": params} if params else {})})
        return self._id

    def notify(self, method: str) -> None:
        self.send({"jsonrpc": "2.0", "method": method})

    def send(self, message: Any) -> None:
        self.lines.append(message if isinstance(message, str) else json.dumps(message))

    def initialize(self) -> int:
        rid = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": AGENT})
        self.notify("notifications/initialized")
        return rid

    def call(self, tool: str, arguments: dict[str, Any] | None = None) -> int:
        return self.request("tools/call", {"name": tool, "arguments": arguments or {}})

    def run(self, harness: Harness, capsys: pytest.CaptureFixture[str]) -> dict[int | None, dict[str, Any]]:
        """Start the Agent Connector as the agent does, send every request, close stdin, and read
        each reply by its id. Nothing but replies is written to stdout."""
        capsys.readouterr()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(sys, "stdin", io.StringIO("".join(line + "\n" for line in self.lines)))
            assert harness.cli("agent-connector") == 0
        out = capsys.readouterr().out
        replies = [json.loads(line) for line in out.splitlines()]
        assert all(r["jsonrpc"] == "2.0" for r in replies)
        return {r["id"]: r for r in replies}


def answer(reply: dict[str, Any]) -> dict[str, Any]:
    """A tool's answer, as the agent reads it: the structured content, the same as its text."""
    result = reply["result"]
    assert result["isError"] is False
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]


def list_sources(harness: Harness, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    client = Client()
    client.initialize()
    rid = client.call("list_sources")
    return answer(client.run(harness, capsys)[rid])


@pytest.mark.windows_too  # the protocol and the count file, also on a PC
def test_the_agent_starts_it_and_sees_its_one_read_only_tool(harness, capsys):
    client = Client()
    init, listed = client.initialize(), client.request("tools/list")

    replies = client.run(harness, capsys)

    assert len(replies) == 2  # the notification gets no reply
    hello = replies[init]["result"]
    assert hello["protocolVersion"] == "2025-06-18"
    assert hello["capabilities"] == {"tools": {"listChanged": False}}
    assert hello["serverInfo"]["name"] == "parent-recap"
    assert "as_of" in hello["instructions"]
    tools = replies[listed]["result"]["tools"]
    assert [t["name"] for t in tools] == ["list_sources"]
    assert tools[0]["annotations"]["readOnlyHint"] is True
    assert tools[0]["inputSchema"]["type"] == "object"
    assert "Wilma" in tools[0]["description"]


@pytest.mark.windows_too  # the protocol and the count file, also on a PC
def test_before_the_first_evening_run_it_says_there_is_no_data_yet_and_when_the_first_brief_runs(harness, capsys):
    harness.set_up_sources()

    sources = list_sources(harness, capsys)

    assert sources["as_of"] is None
    assert sources["no_data_yet"] is True
    # The harness's now is Sunday 21:00, the evening run's time, so the first is Monday's.
    assert sources["first_brief_at"] == "2026-09-28T21:00:00+03:00"
    assert "21:00 on Monday 2026-09-28 (Europe/Helsinki)" in sources["message"]
    assert [(s["source"], s["last_read"]) for s in sources["sources"]] == [
        ("gmail", None), ("myclub", None), ("wilma", None), ("whatsapp", None)]
    assert not harness.state_path.exists()  # it reads the evening run's state, never writes it


def test_after_the_evening_run_it_lists_each_connected_source_when_it_was_read_and_whether_it_can_be_refreshed(
        harness, capsys):
    harness.sources["gmail"] = RuntimeError("IMAP server unavailable")
    assert harness.run() == 0
    state = harness.state_path.read_text()

    sources = list_sources(harness, capsys)

    assert sources["as_of"] == "2026-09-27T21:00:00+03:00"
    assert "no_data_yet" not in sources
    assert sources["sources"] == [
        # Gmail failed tonight, so it was never read
        {"source": "gmail", "name": "Gmail", "last_read": None, "refreshable": True},
        {"source": "myclub", "name": "MyClub", "last_read": "2026-09-27T21:00:00+03:00", "refreshable": True},
        {"source": "wilma", "name": "Wilma", "last_read": "2026-09-27T21:00:00+03:00", "refreshable": False},
        {"source": "whatsapp", "name": "WhatsApp", "last_read": "2026-09-27T21:00:00+03:00", "refreshable": True},
    ]
    assert "Wilma and eVaka" in sources["refresh_note"]
    assert harness.state_path.read_text() == state


def test_a_source_set_up_but_not_read_is_listed_with_why(harness, capsys):
    harness.set_up_sources()
    harness.source_fakes["whatsapp"].status(paired=False, connected_since=None, last_connected=None,
                                            link_ended_at=None)

    whatsapp = next(s for s in list_sources(harness, capsys)["sources"] if s["source"] == "whatsapp")

    assert whatsapp["not_read_because"] == "needs a new pairing"


def test_no_secret_reaches_the_agent_or_the_log(harness, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    assert harness.run() == 0
    secrets = [*harness.secrets.values(), GATEWAY_KEY, harness.config["kids"][0]["myclub_ical_url"]]
    client = Client()
    client.initialize()
    client.request("tools/list")
    client.call("list_sources")
    client.call("list_sources", {"anything": "a made-up argument"})
    capsys.readouterr()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sys, "stdin", io.StringIO("".join(line + "\n" for line in client.lines)))
        assert harness.cli("agent-connector") == 0
    seen = capsys.readouterr()

    for secret in filter(None, secrets):
        assert secret not in seen.out
        assert secret not in seen.err
        assert secret not in caplog.text
    assert "a made-up argument" not in caplog.text


@pytest.mark.windows_too  # the protocol and the count file, also on a PC
def test_each_call_is_counted_by_tool_and_day_with_nothing_else(harness, capsys):
    harness.set_up_sources()
    client = Client()
    client.initialize()
    client.request("tools/list")
    client.call("list_sources", {"kid": "Mia"})
    client.call("list_sources")
    client.call("no_such_tool")
    client.run(harness, capsys)

    calls = harness.home / ".family" / "agent-connector-calls.json"
    assert json.loads(calls.read_text()) == {"2026-09-27": {"list_sources": 2}}
    assert "Mia" not in calls.read_text()


@pytest.mark.windows_too  # the protocol and the count file, also on a PC
def test_what_is_not_a_tool_call_gets_a_json_rpc_error(harness, capsys):
    client = Client()
    client.initialize()
    unknown = client.request("resources/list")
    no_tool = client.call("send_message")
    ping = client.request("ping")
    client.send("{not json")

    replies = client.run(harness, capsys)

    assert replies[unknown]["error"]["code"] == -32601
    assert replies[no_tool]["error"]["code"] == -32602
    assert replies[ping]["result"] == {}
    assert replies[None]["error"]["code"] == -32700
