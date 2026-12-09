"""Registers the Agent Connector, `parent-recap agent-connector` (ADR 0055), with the family's own
AI agents, so their agent can ask about the Kids' school and club life without any setup of its
own: Codex in its config.toml, Claude Desktop in claude_desktop_config.json, and Claude Code as a
user-scope server through its own `claude mcp` commands, each only when it is on this computer.
Claude Code's is added by the install rather than declared by the plugin: a plugin's declaration
can't wait for the command, and on Windows has no path that reaches the program.

Every install and update registers it again, so an update brings it to a family that installed
before it existed, and the entry runs the program through `app`, which every version runs from.
It merges into the agent's config and changes nothing else in it: in Codex's a marked block of its
own at the end of the file, in Claude Desktop's one entry under `mcpServers`, in Claude Code one
server. An entry named `parent-recap` that isn't ours is left as it is. Each file, and Claude Code,
goes into setup's record, and uninstall (`registered`, `unregister`, `claude_code_registered`)
takes out exactly what was added, and a file itself only when nothing else is left in it. A
Hosted Household's server gets nothing: its families' agents aren't on it.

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

from . import install_record, llm
from .system import profile, profile_macos, profile_windows

NAME = "parent-recap"
ARGS = ("-m", "family_brief", "agent-connector")
KIND = "agent-connector"
# The systems a family's own agents run on, by their profiles: the entry runs the venv's Python, on
# Windows never pip's parent-recap.exe, which Defender can block (#591).
PROFILES = {p.system: p for p in (profile_macos.PROFILE, profile_windows.PROFILE)}
CODEX, CLAUDE_DESKTOP, CLAUDE_CODE = "Codex", "Claude Desktop", "Claude Code"
# Claude Code in setup's record, where the other agents are their config files.
CLAUDE_CODE_RECORD = "claude-code"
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
    # Codex: ~/.codex/config.toml, under CODEX_HOME when it's set, with a [mcp_servers.<name>] table
    # per server (https://learn.chatgpt.com/docs/config-file/config-basic,
    # https://learn.chatgpt.com/codex/config-file/environment-variables,
    # https://learn.chatgpt.com/docs/extend/mcp).
    found = [Place(CODEX, Path(env.get("CODEX_HOME") or home / ".codex") / "config.toml")]
    # Claude Desktop: claude_desktop_config.json in ~/Library/Application Support/Claude on a Mac
    # and in %APPDATA%\Claude on Windows
    # (https://modelcontextprotocol.io/docs/develop/connect-local-servers).
    if system == "macos":
        desktop = [home / "Library" / "Application Support" / "Claude"]
    else:
        desktop = [Path(env["APPDATA"]) / "Claude"] if env.get("APPDATA") else []
    found += [Place(CLAUDE_DESKTOP, d / "claude_desktop_config.json") for d in desktop]
    return found


def entry(target: Path, system: str) -> dict[str, object]:
    """The server's entry for the install in `target`: the venv's Python through `app`."""
    return {"command": str(_python(target, system)), "args": list(ARGS)}


def _python(target: Path, system: str) -> Path:
    return target / "app" / ".venv" / PROFILES[system].python


class ClaudeCode:
    """Claude Code's own commands for its MCP servers, run with its program: `claude mcp add
    --scope user`, which keeps the server in ~/.claude.json for every project, `claude mcp get` and
    `claude mcp remove --scope user` (https://code.claude.com/docs/en/mcp). Claude Code rewrites
    that file itself, so it's never edited here."""

    def __init__(self, program: str, env: Mapping[str, str] | None = None):
        self.program, self.env = program, env

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(self.env) if self.env is not None else llm.named("claude").program_env()
        return subprocess.run([self.program, "mcp", *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, timeout=CHECK_SECONDS, env=env)

    def get(self) -> str | None:
        """What Claude Code says of its server named `parent-recap`, or None without one."""
        r = self._run("get", NAME)
        return r.stdout if r.returncode == 0 else None

    def add(self, server: dict[str, object]) -> None:
        r = self._run("add", "--scope", "user", NAME, "--", str(server["command"]), *map(str, server["args"]))
        if r.returncode != 0:
            raise Left(f"claude mcp add failed: {(r.stderr or r.stdout).strip()}")

    def remove(self) -> None:
        r = self._run("remove", NAME, "--scope", "user")
        if r.returncode != 0:
            raise OSError(f"claude mcp remove failed: {(r.stderr or r.stdout).strip()}")


def install(target: Path, system: str, home: Path, env: Mapping[str, str],
            ready: Callable[[], bool], claude: ClaudeCode | None = None) -> int:
    """Registers the Agent Connector with each agent that is here, Claude Code when `claude` is
    its program. `ready` says whether the program has the command; it's asked only when there is
    an agent to register with."""
    present = [p for p in places(system, home, env) if p.folder.is_dir()]
    if system not in PROFILES:
        claude = None
    if not (present or claude) or not ready():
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
    if claude is not None:
        try:
            _add_claude_code(claude, server)
        except (Left, OSError, subprocess.SubprocessError) as e:
            print(f"The Agent Connector wasn't added to {CLAUDE_CODE}: {e}", file=sys.stderr)
    return 0


def _add_claude_code(claude: ClaudeCode, server: dict[str, object]) -> None:
    """Adds the server to Claude Code, or adds it again where an install added it before, so it
    runs this install's program."""
    said = claude.get()
    if said is not None:
        if not _claude_code_ours(said):
            raise Left(f"it already has an MCP server named {NAME}, which was left as it is.")
        claude.remove()
    install_record.add(KIND, CLAUDE_CODE_RECORD)
    claude.add(server)


def _claude_code_ours(said: str) -> bool:
    """Whether what `claude mcp get` says is of the server an install added: Parent Recap's Python
    running the Agent Connector."""
    return "family_brief" in said and "agent-connector" in said


def claude_code_registered() -> ClaudeCode | None:
    """Claude Code, when setup's record has the Agent Connector added to it and it still has it."""
    if CLAUDE_CODE_RECORD not in install_record.entries(KIND):
        return None
    program = llm.named("claude").program()
    if program is None:
        return None
    claude = ClaudeCode(program)
    try:
        said = claude.get()
    except (OSError, subprocess.SubprocessError):
        return None
    return claude if said is not None and _claude_code_ours(said) else None


def registered(place: Place) -> bool:
    """Whether the agent's config at `place` has the Agent Connector this install added."""
    try:
        text = _read(place.config)
    except (OSError, UnicodeDecodeError):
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
            for p in install_record.entries(KIND) if p != CLAUDE_CODE_RECORD]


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
    except UnicodeDecodeError:
        raise Left("its config isn't UTF-8 text, so it was left as it is.")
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
    program = llm.named("claude").program() if system in PROFILES else None
    return install(target, system, Path.home(), os.environ, lambda: has_command(_python(target, system)),
                   ClaudeCode(program) if program else None)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
