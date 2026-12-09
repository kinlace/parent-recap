"""How often the Household's agent called each Agent Connector tool, per day (#1090, kinlace/growth#17):
`agent-connector-calls.json` beside state.json, `{"2026-12-09": {"list_sources": 3}}`. Only the
day, a tool's name and a number, never a call's arguments or what it answered. It stays on the
family's computer."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Config

log = logging.getLogger(__name__)

FILE = "agent-connector-calls.json"


def path(cfg: Config) -> Path:
    return cfg.resolved_state_path().parent / FILE


def read(cfg: Config) -> dict[str, dict[str, int]]:
    """The counts by day and tool; none when the file is missing or unreadable."""
    try:
        data = json.loads(path(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {day: {tool: n for tool, n in tools.items() if isinstance(n, int)}
            for day, tools in data.items() if isinstance(tools, dict)}


def summary(cfg: Config, now: datetime, days: int = 7) -> str:
    """doctor's line on the calls of the last `days` days, today's among them, and each tool's
    count, most called first."""
    today = now.astimezone(ZoneInfo(cfg.timezone)).date()
    first = (today - timedelta(days=days - 1)).isoformat()
    counts = read(cfg)
    tools: dict[str, int] = {}
    for day, by_tool in counts.items():
        if first <= day <= today.isoformat():
            for tool, n in by_tool.items():
                tools[tool] = tools.get(tool, 0) + n
    total = sum(tools.values())
    if not total:
        return (f"your AI agent hasn't called it in the last {days} days "
                "(Parent Recap adds it to Claude Code, Claude Desktop and Codex)")
    today_n = sum(counts.get(today.isoformat(), {}).values())
    each = ", ".join(f"{tool} {n}" for tool, n in
                     sorted(tools.items(), key=lambda item: (-item[1], item[0])))
    times = "once" if total == 1 else f"{total} times"
    return (f"your AI agent called it {times} in the last {days} days, {today_n} of them today "
            f"({each})")


def count(cfg: Config, tool: str, now: datetime) -> None:
    """One more call of `tool` on `now`'s day in the Household's time zone. A count that can't be
    written is left out: the agent still gets its answer."""
    day = now.astimezone(ZoneInfo(cfg.timezone)).date().isoformat()
    counts = read(cfg)
    counts.setdefault(day, {})[tool] = counts.get(day, {}).get(tool, 0) + 1
    target = path(cfg)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f"{FILE}.{os.getpid()}.partial")
        partial.write_text(json.dumps(counts, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(partial, target)  # whole, so another agent's call never reads half of it
    except OSError as e:
        log.warning("Agent Connector: couldn't count a call (%s)", type(e).__name__)
