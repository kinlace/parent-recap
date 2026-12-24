"""The hosted Agent Connector's service (#1152, ADR 0058), driven over HTTP as an MCP client such
as ChatGPT drives it: a POST to /mcp with one JSON-RPC message and a bearer token, answered with
JSON. For tools/list and each tools/call it runs exactly `parent-recap agent-connector` as the
token's Household, through the household host's fake (whose users run the real program
in-process, as their own sudoers line lets the service's user), and gives back its answer: that
Household's, never another's. A request without a token that reads a Household gets 401; a
GET to /mcp 405. One call at a time per Household, at most four at once on the server, each a
short wait and then 429; a call that runs past 30 seconds, or a refresh past 90, is said to the agent.

The token comes from the grants file the sign-in issues tokens into (test_agent_oauth.py does the
whole sign-in); here the test writes it there itself.
"""
from __future__ import annotations

import json
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
import yaml

from conftest import NOW, msg
from family_brief.agent_connector import HOSTED_INSTRUCTIONS
from family_brief.agent_grants import ACCESS, Grants
from family_brief.agent_service import AgentServer, HostError, Service, TimedOut, from_grants
from family_brief.signup.host import PROGRAM
from fake_household_host import AGENTS, FakeHouseholdHost
from setup_page import CAN_LISTEN, Response, _Connection, _PairedServer, wait_for

pytestmark = pytest.mark.posix  # the service runs on the Linux gateway, as Households' users

VIRTANEN, LAINE = "ph-0123abcd", "ph-89abcdef"
CLIENT = "https://chatgpt.com/oauth/client.json"
RESOURCE = "https://gateway.example/mcp"
HOUR = timedelta(hours=1)
JSON = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


def evening(day: str, *messages) -> dict[str, Any]:
    return {"generated_at": f"{day}T21:00:00", "messages": [m.to_dict() for m in messages],
            "summary": {"per_kid": []}, "calendar_created": [], "delivered": True}


class Hosted:
    """The service serving in the background, with its grants file and its household host."""

    def __init__(self, tmp: Path, host: Any = None, **limits: Any) -> None:
        shared = tmp / "shared"
        (shared / "app" / ".venv" / "bin").mkdir(parents=True)
        self.host = host or FakeHouseholdHost(tmp / "home", shared, service=AGENTS)
        self.grants = Grants(tmp / "agents" / "grants.json")
        self.server = AgentServer(Service(from_grants(self.grants), self.host, RESOURCE,
                                          "https://gateway.example/.well-known/oauth-protected-resource", **limits),
                                  0, listener=None if CAN_LISTEN else _PairedServer)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.server.stop()
        self.thread.join(5)

    def household(self, name: str, config: dict[str, Any], evenings: dict[str, dict[str, Any]]) -> None:
        """A Hosted Household as `signup household` leaves one, with its archive."""
        home = self.host.create_user(name)
        (home / ".family").mkdir()
        (home / ".family" / "config.yaml").write_text(
            yaml.safe_dump({**config, "hosted": True}, allow_unicode=True, sort_keys=False))
        (home / "ParentRecap").mkdir()
        for day, data in evenings.items():
            (home / "ParentRecap" / f"{day}.raw.json").write_text(json.dumps(data, ensure_ascii=False))

    def token(self, household: str) -> str:
        """An access token of a new grant of `household`, as the sign-in will issue one."""
        grant = self.grants.grant(household, CLIENT, "ChatGPT", RESOURCE, "parent@example.com", NOW)
        return self.grants.issue(grant, ACCESS, HOUR, NOW)

    def request(self, method: str = "POST", path: str = "/mcp", body: Any = None, token: str | None = None,
                headers: dict[str, str] | None = None) -> Response:
        parts = urlparse(self.server.url)
        conn = _Connection(parts.hostname, parts.port, timeout=60)
        sent = {"Host": "gateway.example", **JSON, **(headers or {}),
                **({"Authorization": f"Bearer {token}"} if token else {})}
        try:
            conn.request(method, path, json.dumps(body).encode() if body is not None else None, headers=sent)
            r = conn.getresponse()
            return Response(r.status, {k.lower(): v for k, v in r.getheaders()}, r.read())
        finally:
            conn.close()

    def rpc(self, token: str | None, method: str, params: dict[str, Any] | None = None, rid: Any = 1) -> Response:
        return self.request(body={"jsonrpc": "2.0", "id": rid, "method": method,
                                  **({"params": params} if params is not None else {})}, token=token)

    def call(self, token: str, tool: str, **arguments: Any) -> dict[str, Any]:
        r = self.rpc(token, "tools/call", {"name": tool, "arguments": arguments})
        assert r.status == 200, r.body
        return r.json()["result"]


@pytest.fixture
def hosted(harness, tmp_path):
    h = Hosted(tmp_path)
    yield h
    h.stop()


def two_households(hosted: Hosted, harness) -> tuple[str, str]:
    hosted.household(VIRTANEN, harness.config, {"2026-09-27": evening("2026-09-27", msg(
        "wilma", "w-1", "2026-09-27T08:00:00+03:00", "Retki on perjantaina.", sender="Opettaja",
        subject="Retki perjantaina", kid="Mia"))})
    hosted.household(LAINE, harness.config, {"2026-09-26": evening("2026-09-26", msg(
        "wilma", "w-9", "2026-09-26T08:00:00+03:00", "Uimakoulu alkaa maanantaina.", sender="Opettaja",
        subject="Uimakoulu", kid="Mia"))})
    return hosted.token(VIRTANEN), hosted.token(LAINE)


def test_an_mcp_client_gets_its_households_tools_and_answers_run_as_that_household(harness, hosted):
    virtanen, laine = two_households(hosted, harness)

    init = hosted.rpc(virtanen, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                               "clientInfo": {"name": "openai-mcp", "version": "1"}})
    initialized = hosted.request(body={"jsonrpc": "2.0", "method": "notifications/initialized"}, token=virtanen)
    listed = hosted.rpc(virtanen, "tools/list", rid=2)
    recent = hosted.call(virtanen, "recent_messages", days=7)
    theirs = hosted.call(laine, "recent_messages", days=7)

    assert init.status == 200 and init.headers["content-type"] == "application/json"
    assert init.json()["result"]["protocolVersion"] == "2025-06-18"
    assert init.json()["result"]["serverInfo"]["name"] == "parent-recap"
    # The service answers initialize itself, with a Hosted Household's instructions (#1173).
    assert init.json()["result"]["instructions"] == HOSTED_INSTRUCTIONS
    assert initialized.status == 202 and initialized.body == b""
    tools = {t["name"]: t for t in listed.json()["result"]["tools"]}
    assert listed.json()["id"] == 2
    # A Hosted Household's: its refresh reads Wilma only (ADR 0060), and its Live Reads read Wilma now
    # (ADR 0063).
    assert list(tools) == ["list_sources", "recent_messages", "brief", "refresh", "upcoming", "school_record", "open"]
    for name, tool in tools.items():
        assert tool["annotations"] == {"readOnlyHint": True, "destructiveHint": False,
                                       "openWorldHint": name in ("refresh", "school_record", "open")}, name
        assert "asleep" not in tool["description"], name  # only the Agent Relay's connector says so (#1356)
    assert recent["isError"] is False
    assert [m["subject"] for m in recent["structuredContent"]["messages"]] == ["Retki perjantaina"]
    assert "Uimakoulu" not in json.dumps(recent)
    assert [m["subject"] for m in theirs["structuredContent"]["messages"]] == ["Uimakoulu"]
    assert "Retki" not in json.dumps(theirs)
    # Exactly the Agent Connector, as the token's Household, for tools/list and each call only.
    assert hosted.host.commands == [[VIRTANEN, PROGRAM, "agent-connector"]] * 2 + [[LAINE, PROGRAM, "agent-connector"]]
    # The Agent Connector counted each call in the Household's own home, by tool only.
    counted = hosted.host.users[VIRTANEN].home / ".family" / "agent-connector-calls.json"
    assert json.loads(counted.read_text()) == {"2026-09-27": {"recent_messages": 1}}


def test_a_request_without_a_token_that_reads_a_household_gets_401(harness, hosted):
    virtanen, _ = two_households(hosted, harness)
    expired = hosted.grants.issue(hosted.grants.grant(VIRTANEN, CLIENT, "ChatGPT", RESOURCE, "p@example.com",
                                                      NOW - 2 * HOUR), ACCESS, HOUR, NOW - 2 * HOUR)
    revoked = hosted.token(LAINE)
    hosted.grants.revoke_household(LAINE)

    for token in (None, "not-a-token", expired, revoked):
        r = hosted.rpc(token, "tools/list")
        assert r.status == 401, token
        assert r.headers["www-authenticate"].startswith("Bearer")
    assert hosted.request(body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                          headers={"Authorization": f"Basic {virtanen}"}).status == 401
    assert hosted.host.commands == []


def test_get_on_mcp_is_405_and_anything_else_is_404(harness, hosted):
    virtanen, _ = two_households(hosted, harness)

    stream = hosted.request("GET", token=virtanen, headers={"Accept": "text/event-stream"})
    ended = hosted.request("DELETE", token=virtanen)

    assert stream.status == 405 and stream.headers["allow"] == "POST"
    assert ended.status == 405
    for path in ("/", "/join/abc", "/mcp/x"):
        assert hosted.request("GET", path).status == 404, path
    assert hosted.request(path="/other", body={}, token=virtanen).status == 404


def test_a_body_that_isnt_one_json_rpc_message_is_refused(harness, hosted):
    virtanen, _ = two_households(hosted, harness)

    batch = hosted.request(body=[{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}], token=virtanen)
    not_json = hosted.request(body=None, token=virtanen, headers={"Content-Type": "text/plain"})
    unknown = hosted.rpc(virtanen, "resources/list")

    assert batch.status == 400 and batch.json()["error"]["code"] == -32600
    assert not_json.status == 415
    assert unknown.status == 200 and unknown.json()["error"]["code"] == -32601
    assert hosted.host.commands == []


# ── Limits


class Waiting:
    """A household host whose commands wait until the test lets them end, each answering with no tools."""

    def __init__(self) -> None:
        self.go = threading.Event()
        self.running: list[str] = []
        self.timeouts: list[int] = []
        self.lock = threading.Lock()

    def run_as(self, name: str, argv: list[str], stdin: str, timeout: int) -> tuple[int, str]:
        with self.lock:
            self.running.append(name)
            self.timeouts.append(timeout)
        assert self.go.wait(30)
        rid = json.loads(stdin)["id"]
        return 0, json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"tools": []}}) + "\n"


def in_background(hosted: Hosted, token: str, answers: list[Response]) -> threading.Thread:
    t = threading.Thread(target=lambda: answers.append(hosted.rpc(token, "tools/list")), daemon=True)
    t.start()
    return t


@pytest.fixture
def waiting(harness, tmp_path):
    host = Waiting()
    h = Hosted(tmp_path, host=host, wait_seconds=0.2)
    yield h, host
    host.go.set()
    h.stop()


def test_one_call_at_a_time_per_household_another_gets_429_after_a_short_wait(waiting):
    hosted, host = waiting
    virtanen, laine = hosted.token(VIRTANEN), hosted.token(LAINE)
    answers: list[Response] = []
    first = in_background(hosted, virtanen, answers)
    wait_for(lambda: host.running == [VIRTANEN])

    again = hosted.rpc(virtanen, "tools/list")
    other = in_background(hosted, laine, answers)  # another Household's isn't held up
    wait_for(lambda: len(host.running) == 2)
    host.go.set()
    first.join(10), other.join(10)

    assert again.status == 429 and again.headers["retry-after"]
    assert "still being answered" in again.json()["error"]["message"]
    assert [a.status for a in answers] == [200, 200]
    assert host.running == [VIRTANEN, LAINE]
    assert hosted.rpc(virtanen, "tools/list").status == 200  # its turn again
    assert set(host.timeouts) == {30}  # 30 seconds a call


def test_at_most_four_calls_at_once_on_the_server(waiting):
    hosted, host = waiting
    tokens = [hosted.token(f"ph-0000000{n}") for n in range(5)]
    answers: list[Response] = []
    threads = [in_background(hosted, token, answers) for token in tokens[:4]]
    wait_for(lambda: len(host.running) == 4)

    fifth = hosted.rpc(tokens[4], "tools/list")
    host.go.set()
    for t in threads:
        t.join(10)

    assert fifth.status == 429 and "too many requests at once" in fifth.json()["error"]["message"]
    assert [a.status for a in answers] == [200] * 4
    assert hosted.rpc(tokens[4], "tools/list").status == 200


class Slow:
    """A household host whose command doesn't end in time, as the server's raises it."""

    def __init__(self) -> None:
        self.timeouts: list[int] = []
        self.fails = False  # True: the command couldn't be run at all

    def run_as(self, name: str, argv: list[str], stdin: str, timeout: int) -> tuple[int, str]:
        self.timeouts.append(timeout)
        if self.fails:
            raise HostError("sudo couldn't be run: No such file or directory")
        raise TimedOut(f"{name}'s command didn't end within {timeout} seconds")


def test_a_call_that_runs_past_30_seconds_is_said_to_the_agent(harness, tmp_path):
    host = Slow()
    hosted = Hosted(tmp_path, host=host)
    try:
        token = hosted.token(VIRTANEN)
        called = hosted.call(token, "upcoming")
        listed = hosted.rpc(token, "tools/list")
        refreshed = hosted.call(token, "refresh")
        read_live = hosted.call(token, "school_record")
        opened = hosted.call(token, "open", ref="m-0123456789ab")
        host.fails = True
        not_run = hosted.call(token, "upcoming")
    finally:
        hosted.stop()

    assert called["isError"] is True and "within 30 seconds" in called["content"][0]["text"]
    assert listed.status == 200 and "within 30 seconds" in listed.json()["error"]["message"]
    # A refresh signs in to Wilma and reads it, and a Live Read reads it, so they have longer (ADR 0060,
    # ADR 0063).
    assert refreshed["isError"] is True and "within 90 seconds" in refreshed["content"][0]["text"]
    assert read_live["isError"] is True and "within 90 seconds" in read_live["content"][0]["text"]
    assert opened["isError"] is True and "within 90 seconds" in opened["content"][0]["text"]
    assert host.timeouts == [30, 30, 90, 90, 90, 30]
    # A command that couldn't be run at all isn't said to have run out of time.
    assert not_run["isError"] is True and "couldn't answer" in not_run["content"][0]["text"]
