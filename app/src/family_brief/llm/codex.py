"""Codex: `codex exec`, signed in with a ChatGPT account."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .. import tools
from ..config import LLMConfig
from ..system import profile
from . import parse, retry
from .backend import Finding, LLMReply

log = logging.getLogger(__name__)

# The desktop apps that ship codex, in the order they're tried, in /Applications or ~/Applications.
CODEX_APPS = ("Codex.app", "ChatGPT.app")
# Where codex sits inside one of them: the ChatGPT app keeps its Codex in codex-cli/bin since
# its own Codex arrived (#203); the older place is kept for older versions of both apps.
CODEX_IN_APP = ("Contents/Resources/codex-cli/bin/codex", "Contents/Resources/codex")
CODEX_BUNDLED = tuple(os.path.join(folder, app, inside)
                      for app in CODEX_APPS
                      for folder in ("/Applications", os.path.expanduser("~/Applications"))
                      for inside in CODEX_IN_APP)
# How long doctor waits for `codex login status`.
STATUS_SECONDS = 20
# The sign-in, in Codex's home.
AUTH = "auth.json"
# What a run's own Codex home links to in the family's: the sign-in, the lock Codex holds while it
# saves a renewed one, the id that says it's the same installation, not a new one every evening, and
# the .env Codex reads its environment from, where a family behind a proxy names it.
LINKED = (AUTH, "auth.lock", "installation_id", ".env")
# Keeps the sign-in in the linked file, whatever a computer's managed config or a later Codex's
# default says: the system's store files it under the home's path, so one renewed into the store
# from a temporary home would be lost, and the family's own Codex signed out.
IN_FILE = ("-c", 'cli_auth_credentials_store="file"')


def missing() -> str:
    """What to do when codex isn't found, on this system: the setup page installs the Codex CLI
    with OpenAI's own installer, and a Mac's Codex or ChatGPT desktop app brings one too, which
    is found first."""
    system = profile.current()
    return (f"install the Codex CLI on the setup page, or in {system.terminal} with "
            f"{system.install_lines['codex']}"
            + (", or install the Codex or ChatGPT desktop app and sign in" if system.codex_apps else ""))


def find_at(codex_path: str | None) -> str | None:
    """The codex binary to run, or the config's llm.codex_path when it leads to one. The Codex
    and ChatGPT desktop apps each ship one that updates with the app, so prefer those over
    whatever npm or brew put on PATH."""
    candidates = [os.path.expanduser(codex_path)] if codex_path else []
    candidates += CODEX_BUNDLED
    for c in candidates:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return tools.find("codex")


def _signed_out(codex: str) -> bool:
    """Whether `codex login status` says signed out, which it reads wherever Codex keeps the
    sign-in: its auth.json, or the system's own store if the family chose that. A check that
    doesn't run leaves it to the test call. Only the exit code is read: the output names the
    account."""
    try:
        proc = subprocess.run([codex, "login", "status"], capture_output=True, text=True, encoding="utf-8",
                              timeout=STATUS_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode != 0


def _family_home() -> Path:
    """Where the family's own Codex keeps its sign-in, AGENTS.md and skills."""
    return Path(os.path.abspath(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))


@contextmanager
def _own_home() -> Iterator[tuple[dict[str, str], tuple[str, ...]]]:
    """The environment and extra arguments for a run with a Codex home of its own, so the family's
    AGENTS.md, which no flag or setting leaves out, isn't in it (#1372). The sign-in is a link to the
    family's, never a copy: OpenAI takes each refresh token once, so a renewal left in a copy would
    sign the family's own Codex out. Codex saves a renewed sign-in through the link.

    The family's own home is used as it is when its sign-in isn't in a file, since the system's
    store files it under the home's path, and when the link can't be made: Windows lets only an
    administrator or a PC in developer mode make one. A hard link is no way round that, because
    Codex won't save a renewed sign-in to one."""
    env = dict(os.environ)
    auth = _family_home() / AUTH
    try:
        before = auth.stat().st_mtime_ns
    except OSError:
        yield env, ()
        return
    own = Path(tempfile.mkdtemp(prefix="parent-recap-codex-home-"))
    args: tuple[str, ...] = ()
    try:
        for name in LINKED:
            os.symlink(auth.with_name(name), own / name)
        env["CODEX_HOME"] = str(own)
        args = IN_FILE
    except OSError as e:
        log.info("codex: can't link to its sign-in (%s), so it also reads the family's AGENTS.md", e)
    try:
        yield env, args
    finally:
        _keep_renewed(own / AUTH, auth, before)
    # Not after a call that was stopped: npm's codex is a wrapper, and the program it started may
    # still be renewing the sign-in, which needs the link. The system clears its temporary folder.
    shutil.rmtree(own, ignore_errors=True)


def _keep_renewed(own: Path, auth: Path, before: int) -> None:
    """Puts a sign-in renewed in the run's own home, in place of the link, where the family's is.
    No Codex known does that (their own tests cover the link), but one that did would sign the
    family out. A sign-in the family changed or removed meanwhile, which `before` tells, is newer."""
    try:
        if own.is_symlink() or not own.is_file() or auth.stat().st_mtime_ns != before:
            return
        auth = auth.resolve()  # theirs may be a link too, to another disk
        handle, beside = tempfile.mkstemp(prefix=".auth-", dir=auth.parent)  # only the user reads it
        try:
            with os.fdopen(handle, "wb") as f:
                f.write(own.read_bytes())
            os.replace(beside, auth)
        except OSError:
            os.unlink(beside)
            raise
    except OSError as e:
        log.warning("codex: its renewed sign-in couldn't be kept (%s)", e)


class Codex:
    name = "codex"
    display_name = "Codex"
    probe_host = "chatgpt.com"

    def __init__(self, llm: LLMConfig) -> None:
        self._model = llm.model
        self._codex_path = llm.codex_path

    def program(self) -> str | None:
        return find_at(self._codex_path)

    def install_hint(self) -> str:
        return missing()

    def install_line(self) -> str | None:
        return profile.current().install_lines.get("codex")

    def program_env(self) -> dict[str, str]:
        return dict(os.environ)

    def test_token(self, token: str) -> str | None:
        return "Codex signs in with codex login, not a pasted token"

    def run(self, prompt: str, system_prompt: str, timeout: int, budget: int) -> LLMReply:
        codex = self.program()
        if not codex:
            raise RuntimeError(f"codex not found: {missing()}")
        # codex exec has no separate system prompt, so the instructions go first in one message.
        text = (f"{system_prompt}\n\n---\n\n{prompt}\n\n"
                "Output only the final JSON object. Don't run any commands, and don't read or write any files.")
        with tempfile.TemporaryDirectory(prefix="parent-recap-codex-") as work, _own_home() as (env, args):
            out = Path(work) / "last_message.txt"
            # Isolated run: empty working dir, read-only sandbox, no web search, no saved session, and
            # none of the user's config (their MCP servers and tools stay out), AGENTS.md (_own_home)
            # or skills: Codex finds those in ~/.agents too, so the list of them is off as well.
            # No shell, exec, apps or plugins either: the read-only sandbox still lets a command read
            # any file on the Mac, and approval_policy=never would run it without asking.
            cmd = [codex, "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
                   "--sandbox", "read-only", "-c", 'approval_policy="never"',
                   "-c", 'web_search="disabled"', "-c", "skills.include_instructions=false",
                   "--disable", "shell_tool", "--disable", "unified_exec",
                   "--disable", "apps", "--disable", "plugins", "--color", "never", *args,
                   "-C", work, "-o", str(out)]
            if self._model:
                cmd += ["-m", self._model]
            cmd.append("-")  # prompt on stdin: it is far too long for argv on busy days
            what = f"codex exec (prompt: {len(text.encode('utf-8'))} B)"
            ran = retry.run_with_retry(cmd, timeout, what, budget, input=text, env=env)
            proc = ran.proc
            result = out.read_text(encoding="utf-8") if out.exists() else ""
        if proc.returncode != 0 or not result.strip():
            retry.save_diagnostics("codex_cli_failed.txt", proc, f"{codex} exec ... - <{len(text)} chars on stdin>")
            raise RuntimeError(f"codex exec failed ({proc.returncode}). stderr tail={proc.stderr[-500:]!r}")
        # No token count: -o holds only the last message, and the "tokens used" line in stderr gave
        # 3–16 per night on Codex 0.145. The --json event stream carries real usage if we need it.
        data, repaired = parse.model_json(result)
        return LLMReply(data, result, None, repaired, ran.waited)

    def check(self) -> list[Finding]:
        codex = self.program()
        if not codex:
            return [Finding("fail", "codex", f"codex command not found: {missing()}, or set "
                            "llm.codex_path in the config")]
        system = profile.current()
        sign_in = (f"sign in again on the setup page, or run codex login in {system.terminal}"
                   + (", or in the Codex or ChatGPT app" if system.codex_apps else "")
                   + "; Codex keeps the sign-in in ~/.codex unless its own config says otherwise")
        if _signed_out(codex):
            return [Finding("fail", "codex", f"not signed in ({sign_in})")]
        try:
            data = self.run('Reply with only this JSON: {"ok": true}', "This is a connectivity test.",
                            timeout=120, budget=0).data
        except Exception as e:
            return [Finding("fail", "codex", f"call failed: {str(e)[:200]} (if you're signed out, "
                            f"{sign_in}. On ChatGPT Free or Go, the usage limit may be used up for "
                            "now: try again later)")]
        if data.get("ok") is True:
            return [Finding("ok", "codex", f"call succeeded ({codex})")]
        return [Finding("fail", "codex", f"reachable, but the reply has the wrong shape: {str(data)[:80]}")]
