"""Registers the Agent Connector, `parent-recap agent-connector` (ADR 0055), with the family's own
AI agents, so their agent can ask about the Kids' school and club life without any setup of its
own: Codex in its config.toml, and Claude Desktop in claude_desktop_config.json, each only when it
is on this computer. Claude Code gets it from the plugin's own MCP declaration (`mcpServers` in
`.claude-plugin/plugin.json`) and needs nothing here.

Every install and update registers it again, so an update brings it to a family that installed
before it existed, and the entry runs the program through `app`, which every version runs from.
It merges into the agent's config and changes nothing else in it: in Codex's a marked block of its
own at the end of the file, in Claude Desktop's one entry under `mcpServers`. An entry named
`parent-recap` that isn't ours is left as it is. Each file goes into setup's record, and uninstall
(`registered`, `unregister`) takes out exactly what was added, and the file itself only when
nothing else is left in it. A Hosted Household's server gets nothing: its families' agents aren't
on it.

It never fails the install: an agent it couldn't register is said, and the next install tries
again. Until this version has the `agent-connector` command, nothing is registered, so no agent
is given a server that can't start.

install.sh (on a Mac) and app/windows_install.py call it as
`python -m family_brief.agent_registration install <install folder>`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from . import install_record
from .system import profile, profile_macos, profile_windows

NAME = "parent-recap"
ARGS = ("-m", "family_brief", "agent-connector")
KIND = "agent-connector"
# The systems a family's own agents run on, by their profiles: the entry runs the venv's Python, on
# Windows never pip's parent-recap.exe, which Defender can block (#591).
PROFILES = {p.system: p for p in (profile_macos.PROFILE, profile_windows.PROFILE)}
CODEX, CLAUDE_DESKTOP = "Codex", "Claude Desktop"
# Codex's block: its first and last lines say whose it is, so uninstall finds exactly it.
BEGIN = "# Parent Recap's Agent Connector: added by Parent Recap's install, removed by its uninstall."
END = "# End of Parent Recap's Agent Connector."
CHECK_SECONDS = 60


@dataclass(frozen=True)
class Place:
    agent: str   # CODEX or CLAUDE_DESKTOP
    config: Path  # the agent's config file, which may not be there yet

    @property
    def folder(self) -> Path:
        return self.config.parent


def places(system: str, home: Path, env: Mapping[str, str]) -> list[Place]:
    """Where the agents keep their MCP servers on `system` ("macos", "windows"), for the home folder
    `home` and the environment `env`, whether or not they're there. Linux, where only the hosted
    version runs, has none."""
    if system not in PROFILES:
        return []
    found = [Place(CODEX, Path(env.get("CODEX_HOME") or home / ".codex") / "config.toml")]
    if system == "macos":
        desktop = [home / "Library" / "Application Support" / "Claude"]
    else:
        desktop = [Path(env["APPDATA"]) / "Claude"] if env.get("APPDATA") else []
        # The Microsoft Store's Claude keeps its files in its package's own copy of %APPDATA%.
        if env.get("LOCALAPPDATA"):
            packages = Path(env["LOCALAPPDATA"]) / "Packages"
            desktop += sorted(p / "LocalCache" / "Roaming" / "Claude" for p in packages.glob("Claude_*"))
    found += [Place(CLAUDE_DESKTOP, d / "claude_desktop_config.json") for d in desktop]
    return found


def entry(target: Path, system: str) -> dict[str, object]:
    """The server's entry for the install in `target`: the venv's Python through `app`."""
    return {"command": str(_python(target, system)), "args": list(ARGS)}


def _python(target: Path, system: str) -> Path:
    return target / "app" / ".venv" / PROFILES[system].python


def install(target: Path, system: str, home: Path, env: Mapping[str, str],
            ready: Callable[[], bool]) -> int:
    """Registers the Agent Connector with each agent that is here. `ready` says whether the program
    has the command; it's asked only when there is an agent to register with."""
    present = [p for p in places(system, home, env) if p.folder.is_dir()]
    if not present or not ready():
        return 0
    server = entry(target, system)
    for place in present:
        try:
            _add(place, server)
        except Left as e:
            print(f"The Agent Connector wasn't added to {place.agent}: {e}", file=sys.stderr)
        except OSError as e:
            print(f"The Agent Connector wasn't added to {place.agent}: it couldn't change {place.config}: {e}",
                  file=sys.stderr)
    return 0


def registered(place: Place) -> bool:
    """Whether the agent's config at `place` has the Agent Connector this install added."""
    try:
        text = _read(place.config)
    except OSError:
        return False
    if place.agent == CODEX:
        return _codex_block(text) is not None
    try:
        servers = json.loads(text).get("mcpServers")
    except (ValueError, AttributeError):
        return False
    return isinstance(servers, dict) and _ours(servers.get(NAME))


def unregister(place: Place) -> None:
    """Takes the Agent Connector out of the agent's config at `place`, and nothing else; the file
    itself goes only when nothing else is left in it."""
    text = _read(place.config)
    if place.agent == CODEX:
        block = _codex_block(text)
        if block is None:
            return
        rest = text[:block[0]] + text[block[1]:]
        left = rest.strip()
    else:
        data = json.loads(text)
        servers = data.get("mcpServers")
        if not (isinstance(servers, dict) and _ours(servers.get(NAME))):
            return
        del servers[NAME]
        if not servers:
            del data["mcpServers"]
        rest, left = _json(data), data
    if left:
        _write(place.config, rest)
    else:
        place.config.unlink()


def recorded() -> list[Place]:
    """The configs setup's record has the Agent Connector added to."""
    return [Place(CODEX if p.endswith(".toml") else CLAUDE_DESKTOP, Path(p))
            for p in install_record.entries(KIND)]


# ---------------------------------------------------------------- one agent's config

class Left(Exception):
    """An agent's config left as it is, and why."""


def _add(place: Place, server: dict[str, object]) -> None:
    """Adds or updates the Agent Connector in the agent's config at `place`, and records the file.
    Raises Left when it leaves the config as it is."""
    try:
        text = _read(place.config)
    except FileNotFoundError:
        text = ""
    new = _add_codex(text, server) if place.agent == CODEX else _add_desktop(text, server)
    install_record.add(KIND, str(place.config))
    if new != text:
        _write(place.config, new)


def _add_codex(text: str, server: dict[str, object]) -> str:
    """Codex's config with our block at its end, in place of the one there. Raises Left when it
    can't be done without changing something else."""
    block = _codex_block(text)
    rest = text if block is None else text[:block[0]] + text[block[1]:]
    try:
        before = tomllib.loads(rest)
    except tomllib.TOMLDecodeError:
        raise Left("its config.toml isn't valid TOML, so it was left as it is.")
    if NAME in (before.get("mcp_servers") or {}):
        raise Left(f"it already has an MCP server named {NAME}, which was left as it is.")
    newline = "\r\n" if "\r\n" in rest else "\n"
    lines = [BEGIN, f"[mcp_servers.{NAME}]",
             # A JSON string is a TOML basic string too, with a Windows path's backslashes escaped.
             f"command = {json.dumps(server['command'], ensure_ascii=False)}",
             f"args = {json.dumps(server['args'])}", END]
    lead = newline if rest and not rest.endswith("\n") else ""
    new = rest + lead + (newline if rest.strip() else "") + newline.join(lines) + newline
    # What was there reads as before, with ours beside it, or nothing is written: an inline
    # `mcp_servers = {...}` table, say, can't take another server this way.
    try:
        after = tomllib.loads(new)
        ours = after["mcp_servers"].pop(NAME)
        if not after["mcp_servers"] and "mcp_servers" not in before:
            del after["mcp_servers"]
    except (tomllib.TOMLDecodeError, KeyError, TypeError, AttributeError):
        ours, after = None, None
    if ours != server or after != before:
        raise Left("its config.toml couldn't take the server without changing something else, so it was left as it is.")
    return new


def _add_desktop(text: str, server: dict[str, object]) -> str:
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        raise Left("its claude_desktop_config.json isn't valid JSON, so it was left as it is.")
    if not isinstance(data, dict):
        raise Left("its claude_desktop_config.json isn't what Claude Desktop writes, so it was left as it is.")
    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise Left("its mcpServers isn't a list of servers, so it was left as it is.")
    if NAME in servers and not _ours(servers[NAME]):
        raise Left(f"it already has an MCP server named {NAME}, which was left as it is.")
    if servers.get(NAME) == server:
        return text
    servers[NAME] = server
    return _json(data)


def _ours(server: object) -> bool:
    """Whether a Claude Desktop entry is the one an install wrote: Parent Recap's Python, running
    the Agent Connector."""
    return isinstance(server, dict) and server.get("args") == list(ARGS)


def _codex_block(text: str) -> tuple[int, int] | None:
    """Where our block is in Codex's config, from its first line to the end of its last, with the
    blank line the install put before it."""
    start = text.find(BEGIN)
    if start == -1:
        return None
    end = text.find(END, start)
    if end == -1:
        return None
    end += len(END)
    for ending in ("\r\n", "\n"):
        if text.startswith(ending, end):
            end += len(ending)
            break
    for blank in ("\r\n", "\n"):
        if text[:start].endswith(blank * 2):
            start -= len(blank)
            break
    return start, end


def _read(config: Path) -> str:
    """The agent's config as it is written, its line endings too."""
    with config.open(encoding="utf-8", newline="") as f:
        return f.read()


def _json(data: object) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def _write(config: Path, text: str) -> None:
    """Writes the agent's config in one step, with the file's own permissions: a new name renamed
    over it, so an agent reading it never sees half of it."""
    config.parent.mkdir(parents=True, exist_ok=True)
    mode = config.stat().st_mode & 0o777 if config.exists() else 0o600
    fd, tmp = tempfile.mkstemp(dir=config.parent, prefix=config.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.chmod(tmp, mode)
        Path(tmp).replace(config)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def has_command(python: Path) -> bool:
    """Whether the program `python` runs has the `agent-connector` command."""
    try:
        return subprocess.run([str(python), *ARGS, "--help"], capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=CHECK_SECONDS).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "install":
        print("Usage: python -m family_brief.agent_registration install <install folder>", file=sys.stderr)
        return 2
    system = profile.current().system
    target = Path(argv[1])
    return install(target, system, Path.home(), os.environ, lambda: has_command(_python(target, system)))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
