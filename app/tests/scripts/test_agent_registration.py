"""The install registers the Agent Connector with the family's agents (#1145), and uninstall takes
exactly that back out.

Runs `agent_registration`, the step install.sh and windows_install.py run, against agents' configs
in a temporary home: Codex's config.toml and Claude Desktop's claude_desktop_config.json, in the
places each keeps them on a Mac and on a Windows PC. Whether the program has the command is given.
Claude Code's comes with the plugin (`.claude-plugin/plugin.json`).
"""
from __future__ import annotations

import json
import tomllib
from pathlib import Path, PureWindowsPath

import pytest

from family_brief import agent_registration as reg
from family_brief import install_record

ROOT = Path(__file__).resolve().parents[3]
ARGS = ["-m", "family_brief", "agent-connector"]
CODEX_CONFIG = """\
model = "gpt-5"

[mcp_servers.calendar]
command = "npx"
args = ["-y", "some-calendar"]

[profiles.work]
model = "o3"
"""
DESKTOP_CONFIG = {"mcpServers": {"files": {"command": "npx", "args": ["-y", "files"]}},
                  "globalShortcut": "Alt+Space"}


def ready() -> bool:
    return True


def mac_places(home: Path) -> tuple[Path, Path]:
    return home / ".codex" / "config.toml", home / "Library" / "Application Support" / "Claude" / \
        "claude_desktop_config.json"


def windows_env(home: Path) -> dict[str, str]:
    return {"APPDATA": str(home / "AppData" / "Roaming"), "LOCALAPPDATA": str(home / "AppData" / "Local")}


def with_agents(codex: Path, desktop: Path) -> None:
    """Codex and Claude Desktop as a family uses them: each with a server of its own."""
    codex.parent.mkdir(parents=True)
    codex.write_text(CODEX_CONFIG)
    desktop.parent.mkdir(parents=True)
    desktop.write_text(json.dumps(DESKTOP_CONFIG, indent=2))


def install(home: Path, system: str = "macos", env: dict[str, str] | None = None,
            target: Path | None = None) -> int:
    return reg.install(target or home / "ParentRecap", system, home, env or {}, ready)


def uninstall(home: Path, system: str = "macos", env: dict[str, str] | None = None) -> list[str]:
    """What uninstall does with them: every place with ours, unregistered. Returns the agents."""
    found = [p for p in dict.fromkeys([*reg.places(system, home, env or {}), *reg.recorded()])
             if reg.registered(p)]
    for place in found:
        reg.unregister(place)
    return [p.agent for p in found]


# --- On a Mac ------------------------------------------------------------------------------------

def test_on_a_mac_adds_the_agent_connector_to_codex_and_claude_desktop_keeping_their_servers(home):
    codex, desktop = mac_places(home)
    with_agents(codex, desktop)

    assert install(home) == 0

    python = str(home / "ParentRecap" / "app" / ".venv" / "bin" / "python")
    toml = tomllib.loads(codex.read_text())
    assert toml["mcp_servers"]["parent-recap"] == {"command": python, "args": ARGS}
    assert toml["mcp_servers"]["calendar"] == {"command": "npx", "args": ["-y", "some-calendar"]}
    assert toml["model"] == "gpt-5" and toml["profiles"] == {"work": {"model": "o3"}}
    assert codex.read_text().startswith(CODEX_CONFIG)  # what was there, as it was written
    data = json.loads(desktop.read_text())
    assert data["mcpServers"] == {**DESKTOP_CONFIG["mcpServers"], "parent-recap": {"command": python, "args": ARGS}}
    assert data["globalShortcut"] == "Alt+Space"
    assert install_record.entries("agent-connector") == [str(codex), str(desktop)]


def test_an_update_registers_it_once(home):
    codex, desktop = mac_places(home)
    with_agents(codex, desktop)

    install(home)
    first = codex.read_text(), desktop.read_text()
    install(home)

    assert (codex.read_text(), desktop.read_text()) == first
    assert codex.read_text().count("[mcp_servers.parent-recap]") == 1


def test_an_update_moves_an_entry_to_where_the_program_now_is(home):
    codex, desktop = mac_places(home)
    with_agents(codex, desktop)
    install(home, target=home / "Old")

    install(home)

    python = str(home / "ParentRecap" / "app" / ".venv" / "bin" / "python")
    assert tomllib.loads(codex.read_text())["mcp_servers"]["parent-recap"]["command"] == python
    assert json.loads(desktop.read_text())["mcpServers"]["parent-recap"]["command"] == python
    assert "Old" not in codex.read_text()


def test_an_agent_that_isn_t_on_the_mac_gets_nothing(home):
    codex, desktop = mac_places(home)

    install(home)

    assert not codex.parent.exists() and not desktop.parent.exists()
    assert install_record.entries("agent-connector") == []


def test_an_agent_without_a_config_yet_gets_one_with_only_the_agent_connector(home):
    codex, desktop = mac_places(home)
    codex.parent.mkdir(parents=True)
    desktop.parent.mkdir(parents=True)

    install(home)

    assert list(tomllib.loads(codex.read_text())["mcp_servers"]) == ["parent-recap"]
    assert list(json.loads(desktop.read_text())) == ["mcpServers"]


def test_codex_s_own_folder_from_codex_home(home):
    codex = home / "elsewhere" / "config.toml"
    codex.parent.mkdir(parents=True)

    install(home, env={"CODEX_HOME": str(codex.parent)})

    assert "parent-recap" in tomllib.loads(codex.read_text())["mcp_servers"]


def test_until_the_program_has_the_command_nothing_is_registered(home):
    codex, desktop = mac_places(home)
    with_agents(codex, desktop)

    assert reg.install(home / "ParentRecap", "macos", home, {}, lambda: False) == 0

    assert codex.read_text() == CODEX_CONFIG
    assert json.loads(desktop.read_text()) == DESKTOP_CONFIG


def test_a_hosted_household_s_server_gets_nothing(home):
    codex, desktop = mac_places(home)
    with_agents(codex, desktop)

    assert reg.places("linux", home, {}) == []
    assert install(home, system="linux") == 0

    assert codex.read_text() == CODEX_CONFIG


# --- What isn't ours stays as it is ---------------------------------------------------------------

def test_a_server_named_parent_recap_the_family_added_stays_as_it_is(home, capsys):
    codex, desktop = mac_places(home)
    with_agents(codex, desktop)
    own_toml = CODEX_CONFIG + '\n[mcp_servers.parent-recap]\ncommand = "my-own"\n'
    codex.write_text(own_toml)
    own_json = {"mcpServers": {"parent-recap": {"command": "my-own"}}}
    desktop.write_text(json.dumps(own_json))

    assert install(home) == 0

    assert codex.read_text() == own_toml
    assert json.loads(desktop.read_text()) == own_json
    err = capsys.readouterr().err
    assert "wasn't added to Codex" in err and "wasn't added to Claude Desktop" in err
    assert uninstall(home) == []
    assert codex.read_text() == own_toml and json.loads(desktop.read_text()) == own_json


@pytest.mark.parametrize("text", [
    'mcp_servers = { calendar = { command = "npx" } }\n',  # an inline table takes no more servers
    "model = \n",                                          # not TOML
])
def test_a_codex_config_it_can_t_add_to_without_changing_it_is_left_as_it_is(home, capsys, text):
    codex, desktop = mac_places(home)
    with_agents(codex, desktop)
    codex.write_text(text)

    assert install(home) == 0

    assert codex.read_text() == text
    assert "wasn't added to Codex" in capsys.readouterr().err
    assert "parent-recap" in json.loads(desktop.read_text())["mcpServers"]  # the other agent still gets it


@pytest.mark.parametrize("text", ["{not json", "[]", '{"mcpServers": []}'])
def test_a_claude_desktop_config_it_can_t_read_as_one_is_left_as_it_is(home, capsys, text):
    codex, desktop = mac_places(home)
    with_agents(codex, desktop)
    desktop.write_text(text)

    assert install(home) == 0

    assert desktop.read_text() == text
    assert "wasn't added to Claude Desktop" in capsys.readouterr().err


def test_a_codex_config_without_a_last_newline_or_with_windows_line_endings_keeps_them(home):
    codex, _ = mac_places(home)
    codex.parent.mkdir(parents=True)
    text = 'model = "gpt-5"\r\napproval_policy = "never"'
    codex.write_bytes(text.encode())

    install(home)

    written = codex.read_bytes().decode()
    assert written.startswith(text + "\r\n")
    assert "\n" not in written.replace("\r\n", "")
    uninstall(home)
    assert codex.read_bytes().decode() == text + "\r\n"


@pytest.mark.posix
def test_a_config_keeps_its_permissions(home):
    codex, desktop = mac_places(home)
    with_agents(codex, desktop)
    codex.chmod(0o600)
    desktop.chmod(0o644)

    install(home)

    assert codex.stat().st_mode & 0o777 == 0o600
    assert desktop.stat().st_mode & 0o777 == 0o644


# --- Uninstall -----------------------------------------------------------------------------------

def test_uninstall_removes_only_the_agent_connector(home):
    codex, desktop = mac_places(home)
    with_agents(codex, desktop)
    install(home)

    assert uninstall(home) == ["Codex", "Claude Desktop"]

    assert codex.read_text() == CODEX_CONFIG
    assert json.loads(desktop.read_text()) == DESKTOP_CONFIG


def test_uninstall_removes_a_config_that_held_only_the_agent_connector(home):
    codex, desktop = mac_places(home)
    codex.parent.mkdir(parents=True)
    desktop.parent.mkdir(parents=True)
    install(home)

    uninstall(home)

    assert not codex.exists() and not desktop.exists()
    assert codex.parent.is_dir() and desktop.parent.is_dir()  # the agents' own folders stay


def test_uninstall_keeps_what_the_family_added_after_the_install(home):
    codex, desktop = mac_places(home)
    with_agents(codex, desktop)
    install(home)
    with codex.open("a") as f:
        f.write('\n[mcp_servers.notes]\ncommand = "notes"\n')
    data = json.loads(desktop.read_text())
    data["mcpServers"]["notes"] = {"command": "notes"}
    desktop.write_text(json.dumps(data))

    uninstall(home)

    assert set(tomllib.loads(codex.read_text())["mcp_servers"]) == {"calendar", "notes"}
    assert set(json.loads(desktop.read_text())["mcpServers"]) == {"files", "notes"}


def test_uninstall_finds_a_config_in_setup_s_record_too(home):
    codex = home / "elsewhere" / "config.toml"
    codex.parent.mkdir(parents=True)
    install(home, env={"CODEX_HOME": str(codex.parent)})

    assert uninstall(home) == ["Codex"]  # without CODEX_HOME now

    assert not codex.exists()


# --- On a Windows PC -----------------------------------------------------------------------------

def test_on_windows_claude_desktop_s_config_is_in_appdata_and_in_the_store_app_s_own_copy(home):
    env = windows_env(home)
    roaming = home / "AppData" / "Roaming" / "Claude"
    store = home / "AppData" / "Local" / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Roaming" / "Claude"
    codex = home / ".codex" / "config.toml"
    for folder in (roaming, store, codex.parent):
        folder.mkdir(parents=True)
    (roaming / "claude_desktop_config.json").write_text(json.dumps(DESKTOP_CONFIG))

    assert install(home, "windows", env) == 0

    python = str(home / "ParentRecap" / "app" / ".venv" / "Scripts" / "python.exe")
    for folder in (roaming, store):
        assert json.loads((folder / "claude_desktop_config.json").read_text())["mcpServers"]["parent-recap"] == \
            {"command": python, "args": ARGS}
    assert tomllib.loads(codex.read_text())["mcp_servers"]["parent-recap"]["command"] == python
    assert not (home / "Library").exists()

    assert uninstall(home, "windows", env) == ["Codex", "Claude Desktop", "Claude Desktop"]
    assert json.loads((roaming / "claude_desktop_config.json").read_text()) == DESKTOP_CONFIG
    assert not (store / "claude_desktop_config.json").exists()


def test_on_windows_the_program_s_path_reads_back_as_written(home):
    # Backslashes and a home folder's own letters, through TOML and JSON alike.
    env = windows_env(home)
    codex, desktop = home / ".codex" / "config.toml", home / "AppData" / "Roaming" / "Claude" / \
        "claude_desktop_config.json"
    with_agents(codex, desktop)
    target = PureWindowsPath(r"C:\Users\Äiti O'Neill\AppData\Local\ParentRecap")

    install(home, "windows", env, target=target)  # type: ignore[arg-type]

    python = r"C:\Users\Äiti O'Neill\AppData\Local\ParentRecap\app\.venv\Scripts\python.exe"
    assert tomllib.loads(codex.read_text(encoding="utf-8"))["mcp_servers"]["parent-recap"]["command"] == python
    assert json.loads(desktop.read_text(encoding="utf-8"))["mcpServers"]["parent-recap"]["command"] == python


def test_on_windows_without_appdata_only_codex_is_looked_for(home):
    assert [p.agent for p in reg.places("windows", home, {})] == ["Codex"]


# --- How the install runs it ---------------------------------------------------------------------

def test_install_sh_registers_it_on_a_mac_only_after_settings_and_check():
    script = (ROOT / "install.sh").read_text()
    step = 'if [ "$OS" = macos ]; then\n  "$APP/.venv/bin/python" -m family_brief.agent_registration install "$TARGET"\nfi'
    assert step in script
    assert script.index("family_brief.program_entries install") < script.index(step)


@pytest.mark.posix
def test_the_command_is_there_when_the_program_s_help_for_it_works(tmp_path):
    python = tmp_path / "python"
    python.write_text('#!/bin/sh\n[ "$*" = "-m family_brief agent-connector --help" ]\n')
    python.chmod(0o755)
    older = tmp_path / "older"
    older.write_text("#!/bin/sh\necho \"invalid choice: 'agent-connector'\" >&2\nexit 2\n")
    older.chmod(0o755)

    assert reg.has_command(python)
    assert not reg.has_command(older)
    assert not reg.has_command(tmp_path / "missing")


def test_claude_code_gets_it_from_the_plugin_s_mcp_declaration():
    manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())

    assert manifest["mcpServers"]["parent-recap"]["args"] == ["agent-connector"]
    # The command install.sh puts in ~/ParentRecap/bin, by its full path: Claude Code started from
    # the Dock or an editor has no Terminal's PATH.
    assert manifest["mcpServers"]["parent-recap"]["command"] == "${HOME}/ParentRecap/bin/parent-recap"


def test_without_install_and_a_folder_it_says_how_it_is_run(capsys):
    assert reg.main([]) == 2
    assert "agent_registration install <install folder>" in capsys.readouterr().err
