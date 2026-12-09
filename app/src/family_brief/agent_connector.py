"""`parent-recap agent-connector`: the Agent Connector, a read-only MCP server a Household's own AI
agent starts over stdio (#1090, ADR 0055). It answers from the archive the evening run writes and
writes nothing to it, through the AI filter for agents (agent_filter.py, ADR 0056).

The program speaks the small part of MCP an agent's client needs itself, newline-delimited JSON-RPC
2.0 on stdin and stdout: `initialize`, `ping`, `tools/list` and `tools/call`. Logs go to stderr, so
stdout carries only the protocol.

Tools:
- `list_sources`: the Sources the Household reads, when each was last read and whether it can be
  read again now (#1140).
- `recent_messages`: the messages of the last few days, optionally of one Source or one Kid.

Each call of a tool is counted per day (agent_connector_calls.py), by the tool's name only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import IO, Any
from zoneinfo import ZoneInfo

from . import __version__, agent_connector_calls, held_back, sources
from .agent_filter import AgentFilter
from .collectors.base import Message
from .config import Config
from .state import State

log = logging.getLogger(__name__)

NAME = "parent-recap"
PROTOCOL_VERSION = "2025-06-18"
DEFAULT_DAYS = 3
MAX_DAYS = 31


class ToolError(Exception):
    """A tool call the agent should correct, said to it in plain words."""


# ── The archive


@dataclass(frozen=True)
class _Evening:
    day: str
    generated_at: str | None
    messages: list[dict[str, Any]]


def _evenings(cfg: Config, first: date, last: date) -> list[_Evening]:
    """The archived evenings from `first` to `last`, oldest first. One that can't be read is skipped."""
    out = []
    day = first
    while day <= last:
        path = cfg.archive.resolved_dir() / f"{day.isoformat()}.raw.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            out.append(_Evening(day.isoformat(), data.get("generated_at"),
                                [m for m in data.get("messages") or [] if isinstance(m, dict)]))
        day += timedelta(days=1)
    return out


def _first_archived(cfg: Config) -> date | None:
    """The day of the oldest evening in the archive, or None with none yet."""
    days = []
    try:
        for path in cfg.archive.resolved_dir().glob("*.raw.json"):
            try:
                days.append(date.fromisoformat(path.name.removesuffix(".raw.json")))
            except ValueError:
                continue
    except OSError:
        return None
    return min(days, default=None)


def _missing_days(cfg: Config, first: date, yesterday: date) -> list[str]:
    """The days from `first` to `yesterday` the archive has no evening's file for, since its first
    one. Today's run may not have come yet, so today is never missing."""
    since = _first_archived(cfg)
    if since is None:
        return []
    out, day = [], max(first, since)
    while day <= yesterday:
        if not (cfg.archive.resolved_dir() / f"{day.isoformat()}.raw.json").exists():
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


# ── list_sources


def list_sources(cfg: Config, now: datetime) -> dict[str, Any]:
    """The Sources the Household connected, and those it set up that aren't read with why: when the
    evening run last read each, and whether it can be read again on a parent's request (ADR 0055).
    From the evening run's state, which it only reads. Before the first evening run it says there
    is no data yet and when the first Brief runs."""
    state = State(cfg.resolved_state_path())
    tz = ZoneInfo(cfg.timezone)
    as_of = state.last_run_at
    unread = sources.unread(cfg, state)
    listed = []
    for source in sources.available():
        if not source.connected(cfg) and source.name not in unread:
            continue
        item: dict[str, Any] = {
            "source": source.name, "name": source.label(),
            "last_read": _iso(state.caught_up_at(source.name) if as_of else None, tz),
            "refreshable": source.refreshable,
        }
        if source.name in unread:
            item["not_read_because"] = unread[source.name].reason
        listed.append(item)
    result: dict[str, Any] = {"as_of": _iso(as_of, tz), "sources": listed}
    if as_of is None:
        first = _first_brief_at(cfg, now.astimezone(tz))
        result["no_data_yet"] = True
        result["first_brief_at"] = first.isoformat()
        result["notes"] = [
            "There is no data yet: Parent Recap's first evening run hasn't happened. The first Brief "
            f"runs at {first:%H:%M} on {first:%A %Y-%m-%d} ({cfg.timezone}); after it, these Sources "
            "can be asked about."]
    else:
        result["notes"] = [
            "A Source with refreshable true can be read again when the parent asks for fresh news; "
            "the others (such as Wilma and eVaka) are only as new as their last_read time, from the "
            "last evening run."]
    return result


def _first_brief_at(cfg: Config, now: datetime) -> datetime:
    """The evening run's next time after `now`, in the Household's zone."""
    at = now.replace(hour=cfg.schedule.daily_hour, minute=cfg.schedule.daily_minute, second=0, microsecond=0)
    return at if at > now else at + timedelta(days=1)


def _iso(at: datetime | None, tz: ZoneInfo) -> str | None:
    return at.astimezone(tz).isoformat(timespec="seconds") if at else None


# ── recent_messages


def reference(source: str, external_id: str) -> str:
    """A message's stable reference: the same for it in every result, and without its own id,
    which may hold an email address."""
    return "m-" + hashlib.sha256(f"{source}\0{external_id}".encode()).hexdigest()[:12]


def _kid_of(cfg: Config, m: Message) -> str | None:
    """The Kid a message is about, by the name the Brief calls them: its Source's hint, or else the
    one Kid whose names, class or activities its chat, subject or text gives."""
    hint = (m.kid_hint or "").strip().casefold()
    if hint:
        for k in cfg.kids:  # Wilma gives the Kid's full name, WhatsApp the one the config has
            terms = [t.casefold() for t in k.match_terms()]
            if hint in terms or hint.split()[0] in terms:
                return k.called()
    text = " ".join(x for x in (m.chat_name, m.subject, m.body) if x)
    found = [k.called() for k in cfg.kids
             if any(t and re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text, re.IGNORECASE)
                    for t in (*k.match_terms(), k.class_name))]  # Mia, never akatemia; 3B, never 13B
    return found[0] if len(found) == 1 else None


def _kid_named(cfg: Config, wanted: str) -> str:
    called = cfg.kid_called(wanted)
    if called is None or called not in {k.called() for k in cfg.kids}:
        raise ToolError(f"No Kid is called {wanted!r}. The Kids are: "
                        + ", ".join(k.called() for k in cfg.kids) + ".")
    return called


def _source_named(wanted: str) -> str:
    folded = wanted.strip().casefold()
    for s in sources.ALL:
        if folded == s.name or folded in (label.casefold() for label in s.labels.values()):
            return s.name
    raise ToolError(f"No Source is called {wanted!r}. The Sources are: "
                    + ", ".join(s.label() for s in sources.ALL) + ".")


def recent_messages(cfg: Config, now: datetime, days: int = DEFAULT_DAYS, source: str | None = None,
                    kid: str | None = None) -> dict[str, Any]:
    """The archived messages of the last `days` days, newest first, through the AI filter for
    agents, with the Held-back Messages only counted per Source and the days the archive misses."""
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= MAX_DAYS:
        raise ToolError(f"days must be a whole number from 1 to {MAX_DAYS}.")
    want_source = _source_named(source) if source else None
    want_kid = _kid_named(cfg, kid) if kid else None
    tz = ZoneInfo(cfg.timezone)
    now = now.astimezone(tz)
    first = now.date() - timedelta(days=days - 1)  # the days counted, today included
    since = datetime.combine(first, datetime.min.time(), tz)
    # A message is archived on the evening it was read: its own day's, or a later one.
    evenings = _evenings(cfg, first, now.date())

    seen: set[tuple[str, str]] = set()
    picked: list[Message] = []
    kids: dict[tuple[str, str], str | None] = {}
    for evening in evenings:
        for raw in evening.messages:
            try:
                m = Message.from_dict(raw)
            except (KeyError, TypeError, ValueError):
                continue
            key = (m.source, m.external_id)
            if key in seen or m.timestamp < since:
                continue
            if want_source and m.source != want_source:
                continue
            kids[key] = _kid_of(cfg, m)
            if want_kid and kids[key] not in (want_kid, None):
                continue  # a message about no one Kid, such as the whole school's, stays
            seen.add(key)
            picked.append(m)

    shown, held = held_back.hold_back(picked, words=cfg.ai_filter.enabled)
    shown.sort(key=lambda m: m.timestamp, reverse=True)
    agent = AgentFilter(cfg, [m.to_dict() for m in shown])
    items = [_item(agent, m, kids[m.source, m.external_id], tz) for m in shown]

    result: dict[str, Any] = {
        "as_of": max((e.generated_at for e in evenings if e.generated_at), default=None),
        "days": days,
        "messages": items,
        "held_back": _held_back(held),
        "missing_days": _missing_days(cfg, first, now.date() - timedelta(days=1)),
    }
    notes = []
    if result["as_of"] is None:
        notes.append("The archive has no evening in these days: the evening run hasn't archived "
                     "any messages from them.")
    if result["missing_days"]:
        notes.append("The archive has no evening for " + ", ".join(result["missing_days"])
                     + ": the evening run archived nothing that day (a quiet evening, or the computer was "
                       "off or the run failed). Messages from such a day usually come in the next evening's.")
    if held:
        notes.append("Some messages were held back because they look sensitive (health, special support, "
                     "bullying, child welfare); they are counted in held_back with where to read them.")
    if cfg.ai_filter.enabled:
        notes.append(("" if cfg.ai_filter.agent_sees_names else
                      "Other people are shown as placeholders such as \"classmate A\" or \"teacher B\", the "
                      "same person with the same placeholder throughout this result. ")
                     + "Phone numbers, email addresses and links are shown as [phone 1], [email 1] and [link 1].")
    result["notes"] = notes
    return result


def _item(agent: AgentFilter, m: Message, kid: str | None, tz: ZoneInfo) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ref": reference(m.source, m.external_id),
        "source": sources.label_of(m.source),
        "kid": kid,
        "date": m.timestamp.astimezone(tz).isoformat(timespec="minutes"),
        "sender": agent.sender(m.sender),
        "chat": agent.text(m.chat_name),
        "subject": agent.text(m.subject),
        "text": agent.text(m.body),
    }
    if not agent.enabled and m.url:
        out["url"] = m.url
    return {k: v for k, v in out.items() if v is not None or k in ("kid", "sender")}


def _held_back(held: list[Message]) -> list[dict[str, Any]]:
    """The Held-back Messages counted per Source, with where the parent reads them."""
    return [{"source": sources.label_of(name), "count": count,
             "where": f"Read them in {sources.label_of(name)} itself, or in the evening Brief, which lists them."}
            for name, count in Counter(m.source for m in held).items()]


# ── The tools as the agent sees them

_SOURCE_LABELS = ", ".join(s.label() for s in sources.ALL)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_sources",
        "title": "What Parent Recap reads, and how fresh it is",
        "description": (
            "The places Parent Recap reads this family's school and hobby news from (its Sources, such as "
            "Wilma, school email, WhatsApp class groups, MyClub, Eepos, eVaka), when each was last read, and "
            "whether it can be read again now. Use it to see what you can answer about and how fresh it is "
            "before answering questions about the kids' school, daycare or clubs. as_of says when the data "
            "was collected."),
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "recent_messages",
        "title": "Recent school and club messages",
        "description": (
            "What the kids' school, daycare, clubs and class groups said in the last few days: the messages "
            "Parent Recap collected for this family (Wilma, school email, WhatsApp class groups, MyClub and "
            "others), newest first. Use it for questions such as \"what did the class group say about "
            "Friday?\" or \"did the teacher write anything this week?\". Each message has its Source, Kid, "
            "date, sender and a stable ref. The kids appear by their names; other people as placeholders such "
            "as \"classmate A\" or \"teacher B\". Sensitive messages are only counted, with where to read "
            "them. as_of says when the data was collected."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "minimum": 1, "maximum": MAX_DAYS, "default": DEFAULT_DAYS,
                         "description": "How many days back, counting today."},
                "source": {"type": "string", "description": f"Only this Source, such as {_SOURCE_LABELS}."},
                "kid": {"type": "string", "description": "Only messages about this Kid, by name. Messages "
                        "about no one Kid, such as a notice to the whole school, are kept too."},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
]


def _call(cfg: Config, now: Callable[[], datetime], name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name not in {t["name"] for t in TOOLS}:
        raise ToolError(f"No tool is called {name!r}.")
    agent_connector_calls.count(cfg, name, now())  # the tool's name only, never its arguments
    if name == "list_sources":
        return list_sources(cfg, now())
    if name == "recent_messages":
        return recent_messages(cfg, now(), days=arguments.get("days", DEFAULT_DAYS),
                               source=arguments.get("source"), kid=arguments.get("kid"))
    raise ToolError(f"No tool is called {name!r}.")


# ── The protocol


def handle(cfg: Config, request: Any, now: Callable[[], datetime]) -> dict[str, Any] | None:
    """The answer to one JSON-RPC message, or None for a notification."""
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
        return _error(request.get("id") if isinstance(request, dict) else None, -32600, "Invalid Request")
    method, params, rid = request["method"], request.get("params") or {}, request.get("id")
    if "id" not in request:
        return None  # notifications/initialized and the like
    if method == "initialize":
        asked = params.get("protocolVersion") if isinstance(params, dict) else None
        return _result(rid, {
            "protocolVersion": asked if isinstance(asked, str) else PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": NAME, "title": "Parent Recap", "version": __version__},
            "instructions": ("Parent Recap's Agent Connector: read-only answers about this family's kids' "
                             "school and club life from what Parent Recap collected. It never sends anything."),
        })
    if method == "ping":
        return _result(rid, {})
    if method == "tools/list":
        return _result(rid, {"tools": TOOLS})
    if method == "tools/call":
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return _error(rid, -32602, "tools/call needs a tool name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _error(rid, -32602, "arguments must be an object")
        try:
            out = _call(cfg, now, params["name"], arguments)
        except ToolError as e:
            return _result(rid, {"content": [{"type": "text", "text": str(e)}], "isError": True})
        except Exception as e:  # noqa: BLE001 - the agent is told, and the server keeps serving
            log.warning("The Agent Connector's %s failed: %s", params["name"], type(e).__name__)
            return _result(rid, {"content": [{"type": "text", "text": "Parent Recap couldn't answer this; "
                                              "try again, or run `parent-recap doctor`."}], "isError": True})
        return _result(rid, {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                             "structuredContent": out, "isError": False})
    return _error(rid, -32601, f"Method not found: {method}")


def _result(rid: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def serve(cfg: Config, stdin: IO[str], stdout: IO[str], now: Callable[[], datetime] | None = None) -> int:
    """Answers the agent's messages, one JSON-RPC message a line, until it closes stdin."""
    clock = now or (lambda: datetime.now(ZoneInfo(cfg.timezone)))
    for line in stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except ValueError:
            answer: dict[str, Any] | None = _error(None, -32700, "Parse error")
        else:
            answer = handle(cfg, request, clock)
        if answer is not None:
            stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


def cmd_agent_connector(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    # The program's logging goes to stderr, as stdout is the protocol's, and only warnings: the
    # agent's client keeps stderr in its own logs, and the evening run's lines name messages' ids.
    root = logging.getLogger()
    level = root.level
    root.setLevel(logging.WARNING)
    try:
        return serve(cfg, sys.stdin, sys.stdout)
    finally:
        root.setLevel(level)


def register(sub: Any) -> None:
    p = sub.add_parser("agent-connector", help="The Agent Connector: a read-only MCP server over stdio that "
                       "the family's own AI agent starts, answering from the archive")
    p.set_defaults(func=cmd_agent_connector)
