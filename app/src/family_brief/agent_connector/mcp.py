"""The part of MCP the Agent Connector speaks: JSON-RPC 2.0 over stdio, one message per line, with
`initialize`, `ping`, `tools/list` and `tools/call` (#1090). The official MCP Python SDK would bring
a web server stack (Starlette, uvicorn, an HTTP client, JWT and cryptography) into every family's
install for a stdio server that needs none of it, so the program speaks this subset itself.

Everything on stdout is protocol; the program's log goes to stderr, as MCP asks of a stdio server."""
from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import IO, Any

log = logging.getLogger(__name__)

# The MCP versions this subset answers, newest first. A client asking for another gets the newest,
# and decides itself whether it can go on (MCP's version negotiation).
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602


@dataclass(frozen=True)
class Tool:
    """One tool an agent can call: its name, what it tells the agent, its arguments' JSON Schema,
    and what answers a call, given the arguments. The answer is a JSON object."""
    name: str
    description: str
    run: Callable[[Mapping[str, Any]], dict[str, Any]]
    input_schema: Mapping[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}, "additionalProperties": False})

    def listed(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "inputSchema": dict(self.input_schema),
                # Every tool only reads what the family's own computer holds.
                "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}}


class ToolFailed(Exception):
    """A call that can't be answered, with words for the agent: the result says so as an error."""


@dataclass
class Server:
    name: str
    version: str
    instructions: str
    tools: list[Tool]
    called: Callable[[str], None] = lambda name: None  # each call of a tool this server has

    def serve(self, lines: Iterable[str], out: IO[str]) -> None:
        """Answer each request in `lines` on `out` until the client closes stdin."""
        for line in lines:
            if not line.strip():
                continue
            reply = self.handle(line)
            if reply is not None:
                out.write(json.dumps(reply, ensure_ascii=False) + "\n")
                out.flush()

    def handle(self, line: str) -> dict[str, Any] | None:
        """The reply to one line, or None for a notification, which gets none."""
        try:
            message = json.loads(line)
        except ValueError:
            return _error(None, PARSE_ERROR, "Parse error")
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            # A reply from the client (the server asks it nothing) or a batch: neither needs an answer.
            if isinstance(message, dict) and "method" not in message and ("result" in message or "error" in message):
                return None
            return _error(message.get("id") if isinstance(message, dict) else None, INVALID_REQUEST, "Invalid Request")
        if "id" not in message:
            return None  # notifications/initialized, notifications/cancelled and the like
        rid, method, params = message["id"], message["method"], message.get("params") or {}
        if not isinstance(params, dict):
            return _error(rid, INVALID_PARAMS, "params must be an object")
        if method == "initialize":
            return _result(rid, self._initialize(params))
        if method == "ping":
            return _result(rid, {})
        if method == "tools/list":
            return _result(rid, {"tools": [t.listed() for t in self.tools]})
        if method == "tools/call":
            return self._call(rid, params)
        return _error(rid, METHOD_NOT_FOUND, f"Method not found: {method}")

    def _initialize(self, params: Mapping[str, Any]) -> dict[str, Any]:
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": self.name, "version": self.version},
                "instructions": self.instructions}

    def _call(self, rid: Any, params: Mapping[str, Any]) -> dict[str, Any]:
        name, arguments = params.get("name"), params.get("arguments") or {}
        tool = next((t for t in self.tools if t.name == name), None)
        if tool is None:
            return _error(rid, INVALID_PARAMS, "Unknown tool")
        if not isinstance(arguments, dict):
            return _error(rid, INVALID_PARAMS, "arguments must be an object")
        self.called(tool.name)
        try:
            answer = tool.run(arguments)
        except ToolFailed as e:
            return _result(rid, {"content": [{"type": "text", "text": str(e)}], "isError": True})
        except Exception as e:  # the agent hears that it failed; the log names the kind, never the text
            log.error("Agent Connector: %s failed (%s)", tool.name, type(e).__name__)
            return _result(rid, {"content": [{"type": "text", "text": f"{tool.name} failed. Run "
                                              "`parent-recap doctor` to see what is wrong."}],
                                 "isError": True})
        return _result(rid, {"content": [{"type": "text", "text": json.dumps(answer, ensure_ascii=False, indent=2)}],
                             "structuredContent": answer, "isError": False})


def _result(rid: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}
