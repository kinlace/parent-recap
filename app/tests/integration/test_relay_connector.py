"""The Mac's endpoint for its relay address (relay_connector.py, #1263) on its own, over real TLS on
127.0.0.1, with the token check and the Agent Connector faked: the HTTP it takes and refuses
(405, 404, 413, 411, 415, a batch, bad JSON), a kept-alive connection, one call at a time with 429
for another, a call past its time and one that fails told to the agent as the tool's error, and
nothing of a token, a tool's arguments or an answer in the log. The whole path, with the real
gateway, sign-in and Agent Connector, is test_agent_relay_connector.py's."""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from family_brief import relay_connector
from test_agent_relay_connector import certificate

HOST = "k3f9x2abcd12.relay.example"
GOOD = "prt1.good.token"
ISSUER = "https://gateway.example"


class FakeAccess:
    """relay_tokens.Access: takes GOOD only, once ready."""

    def __init__(self) -> None:
        self.ready = True
        self.checked: list[str] = []

    def check(self, token: str) -> Any:
        self.checked.append(token)
        return object() if token == GOOD else None


class Agent:
    """An endpoint, and an agent's TLS client to it."""

    def __init__(self, tmp_path: Path, answer: Callable[[dict[str, Any]], Any], **kw: Any) -> None:
        server_ctx, self.client_ctx = certificate(HOST, tmp_path)
        self.access = FakeAccess()
        self.endpoint = relay_connector.Endpoint(HOST, self.access, ISSUER, server_ctx, answer, **kw)

    async def start(self) -> None:
        self.address = await self.endpoint.start()

    async def open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        return await asyncio.open_connection(*self.address, ssl=self.client_ctx, server_hostname=HOST)

    async def send(self, raw: bytes) -> tuple[int, dict[str, str], bytes]:
        reader, writer = await self.open()
        writer.write(raw)
        await writer.drain()
        got = await asyncio.wait_for(reader.read(), 10)
        writer.close()
        return parse(got)

    async def post(self, body: Any, token: str = GOOD, kind: str = "application/json") -> tuple[int, dict[str, str], bytes]:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        return await self.send(request("POST", "/mcp", data, {"Authorization": f"Bearer {token}", "Content-Type": kind}))


def request(method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None,
            close: bool = True) -> bytes:
    head = {"Host": HOST, "Content-Length": str(len(body)), **({"Connection": "close"} if close else {}),
            **(headers or {})}
    return (f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in head.items()) + "\r\n").encode() + body


def parse(raw: bytes) -> tuple[int, dict[str, str], bytes]:
    top, _, body = raw.partition(b"\r\n\r\n")
    lines = top.decode("latin-1").split("\r\n")
    return (int(lines[0].split(" ")[1]),
            {n.strip().lower(): v.strip() for n, _, v in (line.partition(":") for line in lines[1:])}, body)


def echo(request: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request["id"], "result": {"method": request["method"]}}


def run(agent: Agent, scenario: Callable[[], Any]) -> None:
    async def whole() -> None:
        await agent.start()
        try:
            await scenario()
        finally:
            await agent.endpoint.stop()
    asyncio.run(asyncio.wait_for(whole(), 30))


PING = {"jsonrpc": "2.0", "id": 1, "method": "ping"}


def test_only_a_post_to_mcp_and_the_metadata_are_served(tmp_path):
    agent = Agent(tmp_path, echo)

    async def scenario() -> None:
        for method in ("GET", "DELETE"):
            status, headers, _ = await agent.send(request(method, "/mcp"))
            assert status == 405 and headers["allow"] == "POST"
        assert (await agent.send(request("POST", "/.well-known/oauth-protected-resource")))[0] == 405
        assert (await agent.send(request("GET", "/.well-known/oauth-authorization-server")))[0] == 404
        assert (await agent.send(request("GET", "/")))[0] == 404
        status, headers, body = await agent.send(request("GET", "/.well-known/oauth-protected-resource?x=1"))
        assert status == 200 and json.loads(body)["authorization_servers"] == [ISSUER]
        assert headers["cache-control"] == "no-store"

    run(agent, scenario)


def test_what_isnt_one_json_rpc_message_of_a_known_size_is_refused(tmp_path):
    agent = Agent(tmp_path, echo)

    async def scenario() -> None:
        assert (await agent.post(PING, kind="text/plain"))[0] == 415
        assert (await agent.post(b"{not json"))[0] == 400
        assert (await agent.post([PING, PING]))[0] == 400
        assert (await agent.post({"jsonrpc": "1.0", "id": 1, "method": "ping"}))[0] == 400
        assert (await agent.post({"jsonrpc": "2.0", "id": 1, "result": {}}))[0] == 202
        status, _, body = await agent.post({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})
        assert status == 200 and json.loads(body)["error"]["code"] == -32601
        too_big = request("POST", "/mcp", b"", {"Content-Length": str(relay_connector.MAX_BODY + 1),
                                               "Authorization": f"Bearer {GOOD}"})
        assert (await agent.send(too_big))[0] == 413
        chunked = request("POST", "/mcp", b"0\r\n\r\n", {"Transfer-Encoding": "chunked"})
        assert (await agent.send(chunked))[0] == 411
        assert (await agent.send(b"nonsense\r\n\r\n"))[0] == 400
        # The token is checked before anything else is read.
        assert (await agent.post(b"{not json", token="wrong"))[0] == 401

    run(agent, scenario)


def test_one_connection_carries_one_request_after_another(tmp_path):
    agent = Agent(tmp_path, echo)

    async def scenario() -> None:
        reader, writer = await agent.open()
        for rid in (1, 2, 3):
            body = json.dumps({"jsonrpc": "2.0", "id": rid, "method": "tools/list"}).encode()
            writer.write(request("POST", "/mcp", body, {"Authorization": f"Bearer {GOOD}",
                                                        "Content-Type": "application/json"}, close=False))
            await writer.drain()
            head = await reader.readuntil(b"\r\n\r\n")
            status, headers, _ = parse(head)
            answer = json.loads(await reader.readexactly(int(headers["content-length"])))
            assert status == 200 and answer == {"jsonrpc": "2.0", "id": rid, "result": {"method": "tools/list"}}
        writer.close()

    run(agent, scenario)


def test_one_call_at_a_time_another_gets_429_and_a_slow_or_failing_call_is_the_tools_error(tmp_path):
    release = threading.Event()

    def answer(request: dict[str, Any]) -> dict[str, Any]:
        name = request["params"]["name"]
        if name == "hold":
            release.wait(10)
        if name == "fail":
            raise RuntimeError("the archive can't be read")
        return echo(request)

    agent = Agent(tmp_path, answer, call_seconds=0.5, wait_seconds=0.2)

    def call(rid: int, name: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": name, "arguments": {}}}

    async def scenario() -> None:
        held = asyncio.create_task(agent.post(call(1, "hold")))
        await asyncio.sleep(0.1)
        status, headers, body = await agent.post(call(2, "other"))
        assert status == 429 and headers["retry-after"] == "1" and json.loads(body)["id"] == 2
        status, _, body = await held  # past its 0.5 seconds
        result = json.loads(body)["result"]
        assert status == 200 and result["isError"] is True and "didn't answer within" in result["content"][0]["text"]
        assert "computer is on" in result["content"][0]["text"]  # not the timeout of a computer that is off (#1356)
        release.set()
        await asyncio.sleep(0.1)

        status, _, body = await agent.post(call(3, "fail"))
        result = json.loads(body)["result"]
        assert status == 200 and result["isError"] is True and "doctor" in result["content"][0]["text"]
        assert (await agent.post(call(4, "other")))[0] == 200

    run(agent, scenario)


def test_nothing_of_a_token_a_tools_arguments_or_an_answer_is_logged(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)

    def answer(request: dict[str, Any]) -> dict[str, Any]:
        if request["params"]["arguments"].get("kid") == "Mia":
            raise ValueError("Mia's gym clothes")
        return {"jsonrpc": "2.0", "id": request["id"], "result": {"text": "Leo's piano lesson"}}

    agent = Agent(tmp_path, answer)

    async def scenario() -> None:
        for kid in ("Mia", "Leo"):
            await agent.post({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "upcoming", "arguments": {"kid": kid}}})
        await agent.post(PING, token="prt1.secret-token")

    run(agent, scenario)
    for secret in ("Mia", "Leo", "gym clothes", "piano", "prt1.", "upcoming"):
        assert secret not in caplog.text
    assert "couldn't answer" in caplog.text

