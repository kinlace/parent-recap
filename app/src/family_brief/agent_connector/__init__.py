"""`parent-recap agent-connector`: the Agent Connector (#1090, ADR 0055, ADR 0056), a read-only MCP
server over stdio that the parent's own agent (Claude Code, Codex, Claude Desktop) starts. It runs
with the same Python as the evening job and reads the same config, answers from what the evening
run left on the computer, and never sends anything.

Each tool call is counted per day (usage.py); the log, on stderr, names only the tool."""
from __future__ import annotations

import argparse
import logging
import sys
from importlib import metadata

from ..config import Config
from . import tools, usage
from .mcp import Server

log = logging.getLogger(__name__)

INSTRUCTIONS = (
    "Parent Recap reads a family's school, daycare and hobby news (Wilma, school email, class "
    "WhatsApp groups, MyClub, Eepos, eVaka and others) every evening and keeps it on this computer. "
    "These tools only read what it collected; nothing is ever sent from here. Every answer has "
    "as_of, the time its data was collected: tell the parent how fresh it is. Never ask the parent "
    "for their Wilma or other passwords: Parent Recap already reads those Sources.")


def server(cfg: Config) -> Server:
    def called(tool: str) -> None:
        log.info("Agent Connector: %s", tool)
        usage.count(cfg, tool)
    return Server("parent-recap", _version(), INSTRUCTIONS, tools.all_tools(cfg), called)


def cmd_agent_connector(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    # MCP's messages are UTF-8, one per line ending in \n alone, also on Windows.
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    log.info("Agent Connector: started")
    # readline, not iteration, so each request is answered as it comes, not when more have.
    server(cfg).serve(iter(sys.stdin.readline, ""), sys.stdout)
    return 0


def register(sub) -> None:
    p = sub.add_parser("agent-connector",
                       help="The Agent Connector: a read-only MCP server over stdio, for the family's own "
                            "AI agent to ask about the Sources Parent Recap reads. Started by the agent")
    p.set_defaults(func=cmd_agent_connector)


def _version() -> str:
    try:
        return metadata.version("family-brief")
    except metadata.PackageNotFoundError:
        return "unknown"
