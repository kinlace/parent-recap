"""Parent Recap's own Node, and the wilma CLI installed with it (ADR 0011).

`install.sh` (`install.ps1` on Windows) unpacks a pinned Node into a versioned folder in
`runtime/`, next to the pinned Python. The setup page installs the pinned wilma CLI (ADR 0008)
with that Node's npm into `wilma/`, not into the computer's global npm prefix, and the install
puts the Linked Device's Baileys tree into `baileys/` the same way (`baileys_install`), both
staged by `install_staged`. The CLI always runs on that Node, so a Node the computer has, or
having none, changes nothing, and nothing outside Parent Recap's folder can update either of them.

Both are the tree a lockfile in the release pins, which `npm ci` puts in `<folder>/node_modules`
on every system (`npm_ci`); the CLI runs from its package's own script there. Until #975 the CLI
was a global install into `wilma/` (`npm install -g --prefix`), and one installed that way is
still found: `bin/wilma` with the package in `lib/node_modules`, or on Windows the package in
`node_modules` with only `.cmd` wrappers beside it.

Node lays its own files out differently on Windows: `node.exe` at the top of Node's folder with
npm beside it in `node_modules`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

from . import failure, install_record, versions
from .system import profile

WILMA_PACKAGE = "@wilm-ai/wilma-cli"
# What tells Wilma who is asking, and whom to write to when something of ours misbehaves (#1436).
USER_AGENT = "ParentRecap/{version} (contact: hello@parentrecap.com)"
IDENTIFY = Path(__file__).parent / "wilma_cli" / "user_agent.mjs"  # what puts it in the CLI's requests
NPM_FILES = ("package.json", "package-lock.json")  # what `npm ci` installs a tree from


def home() -> Path:
    """Parent Recap's own folder: the one the install put the running program in. A Hosted
    Household runs the server's shared copy (ADR 0035), which its user's record doesn't name,
    so the program's own folder comes first. Run from elsewhere, as from a checkout, it's the
    one setup's record names; only installs from before the record, all on macOS, have none."""
    if (running := running_from()) is not None:
        return running
    programs = install_record.entries("program")
    return Path(programs[-1]).parent if programs else Path.home() / "ParentRecap"


def running_from() -> Path | None:
    """The folder the install put the running program in, from its venv (`<folder>/app/.venv`
    beside `<folder>/runtime`, or a version's `<folder>/versions/<version>/.venv` that `app`
    leads to, ADR 0047), or None when it runs from anywhere else."""
    venv = versions.stable(Path(sys.prefix))
    folder = venv.parent.parent
    if venv.name == ".venv" and venv.parent.name == "app" and (folder / "runtime").is_dir():
        return folder
    return None


def _program(folder: Path) -> Path:
    """The `node` in a folder Node was unpacked into."""
    return folder / profile.current().node


def _folder() -> Path | None:
    """The folder the pinned Node was unpacked into, or None when it isn't there. A newly pinned
    Node is unpacked before the old one is removed, so the newest one counts."""
    found = [folder for folder in (home() / "runtime").glob("node-v*")
             if (program := _program(folder)).is_file() and os.access(program, os.X_OK)]
    return max(found, key=lambda f: [int(n) for n in re.findall(r"\d+", f.name)], default=None)


def node() -> Path | None:
    """The pinned Node, or None when it isn't there."""
    folder = _folder()
    return _program(folder) if folder else None


def modules(prefix: Path) -> Path:
    """The folder npm puts packages in, in a Node folder or for `npm install -g --prefix`."""
    return prefix / profile.current().node_modules


def npm() -> list[str] | None:
    """The command that runs the npm that comes with the pinned Node, on that Node."""
    folder = _folder()
    if folder is None:
        return None
    cli = modules(folder) / "npm" / "bin" / "npm-cli.js"
    return [str(_program(folder)), str(cli)] if cli.is_file() else None


def run_npm(npm: list[str], args: list[str], seconds: int,
            cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Runs `npm` with `args`, its output captured, ended after `seconds`."""
    # npm's cache in a temporary folder, so nothing is left outside Parent Recap's.
    with tempfile.TemporaryDirectory(prefix="parent-recap-npm-") as cache:
        # npm runs package scripts with the `node` its PATH finds: this one, not the computer's.
        env = {**os.environ, "npm_config_cache": cache, "npm_config_update_notifier": "false",
               "PATH": os.pathsep.join([str(Path(npm[0]).parent), os.environ.get("PATH", "")])}
        return subprocess.run([*npm, *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=seconds, stdin=subprocess.DEVNULL,
                              env=env, cwd=cwd)


def npm_ci(npm: list[str], pinned: Path, staging: Path, seconds: int) -> str | None:
    """Has `npm` install into `staging` exactly the tree the `package.json` and
    `package-lock.json` in `pinned` name: each package the one the lockfile resolved, checked
    against its integrity hash, and no package's install script run. Returns why npm failed, as
    on a package that doesn't match its hash, or None."""
    for name in NPM_FILES:
        shutil.copyfile(pinned / name, staging / name)
    proc = run_npm(npm, ["ci", "--prefix", str(staging), "--ignore-scripts", "--no-audit",
                         "--no-fund"], seconds, cwd=staging)
    if proc.returncode != 0:
        return failure.exited("npm", proc.returncode, proc.stderr, proc.stdout)
    return None


def install_staged(folder: Path, install: Callable[[Path], str | None], what: str,
                   seconds: int) -> str | None:
    """Has `install` put what npm installs into a new folder next to `folder`, which takes
    `folder`'s place only once `install` has finished without a reason it failed, so an npm that
    fails, or is ended at the time limit `seconds`, changes nothing. Returns why it failed, which
    is also logged after `what`, or None once it's in place."""
    folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    for left in folder.parent.glob(f".{folder.name}-*"):  # by an install that was itself ended
        shutil.rmtree(left, ignore_errors=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{folder.name}-", dir=folder.parent))
    try:
        reason = install(staging)
        if reason is None:
            _replace(folder, staging)
    except subprocess.TimeoutExpired:
        reason = failure.timed_out("npm", seconds)
    except (OSError, subprocess.SubprocessError) as e:  # npm's, or the move after it
        reason = failure.raised(e, "The install")
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return failure.logged(what, reason) if reason else None


def _replace(folder: Path, new: Path) -> None:
    """Puts what npm installed in `new` in `folder`'s place, and removes what was there. npm
    links bin/ to the packages by relative paths, so they run from their new place."""
    old = new.with_name(new.name + "-old")
    if folder.exists():
        folder.rename(old)
    try:
        new.rename(folder)
    except OSError:
        if old.exists():
            old.rename(folder)
        raise
    shutil.rmtree(old, ignore_errors=True)


def wilma_folder() -> Path:
    """Where the setup page installs the wilma CLI: the folder `npm ci` runs in, and npm's
    prefix for a CLI from before #975."""
    return home() / "wilma"


def _locked(folder: Path) -> Path:
    """Where `npm ci` puts the wilma CLI's package in `folder`."""
    return folder / "node_modules" / WILMA_PACKAGE


def wilma_package(folder: Path | None = None) -> Path:
    """The wilma CLI's package in `folder` (Parent Recap's own unless given): where `npm ci`
    puts it, or else where a global install did."""
    folder = folder or wilma_folder()
    locked = _locked(folder)
    return locked if (locked / "package.json").is_file() else modules(folder) / WILMA_PACKAGE


def wilma_cli(folder: Path | None = None) -> Path | None:
    """The wilma CLI's script npm installed in `folder` (Parent Recap's own unless given), which
    Node runs, or None when it isn't there: the script its package names, or the `bin/wilma` a
    global install linked to it."""
    folder = folder or wilma_folder()
    package = wilma_package(folder)
    if package != _locked(folder) and profile.current().npm_links_programs:
        cli = folder / "bin" / "wilma"
        return cli if cli.is_file() else None
    try:
        bin_ = json.loads((package / "package.json").read_text(encoding="utf-8")).get("bin")
    except (OSError, ValueError, AttributeError):
        return None
    script = bin_.get("wilma") if isinstance(bin_, dict) else bin_
    if not isinstance(script, str):
        return None
    cli = package / script
    return cli if cli.is_file() else None


def wilma() -> list[str] | None:
    """The command that runs the installed wilma CLI on the pinned Node, or None without
    either."""
    program, cli = node(), wilma_cli()
    return [str(program), str(cli)] if program and cli else None


def _identified(env: dict[str, str]) -> dict[str, str]:
    """What has the CLI's requests to Wilma carry Parent Recap's own User-Agent instead of the
    browser's the CLI sends (#1436): Node loads `user_agent.mjs` before the CLI, beside what
    NODE_OPTIONS in `env` already asks for. Nothing without that file, since Node wouldn't start
    the CLI at all."""
    if not IDENTIFY.is_file():
        return {}
    options = [env.get("NODE_OPTIONS", ""), f"--import={IDENTIFY.resolve().as_uri()}"]
    return {"NODE_OPTIONS": " ".join(o for o in options if o),
            "PARENT_RECAP_USER_AGENT": USER_AGENT.format(version=failure.about()["version"])}


def wilma_env(config: Path | None = None) -> dict[str, str]:
    """The environment the wilma CLI runs in: without its daily check for a newer version on npm,
    since Parent Recap installs the version it pins (ADR 0008) and the CLI's advice to run
    `wilma update` would install another one, with a sign-in the CLI saves itself, as in the
    Terminal sign-in window, going straight to the keychain where there is one (#849), and with
    `config` as its config file when given. On the hosted server, through the Finnish egress
    when one is set and answers (ADR 0046): only this environment gets it, never the program's.
    Its requests to Wilma say they come from Parent Recap (`_identified`)."""
    from . import wilma_egress
    env = {**os.environ, "WILMAI_NO_UPDATE_CHECK": "1", "WILMAI_SECRET_STORE": "auto",
           **wilma_egress.env()}
    env.update(_identified(env))
    if config is not None:
        env["WILMAI_CONFIG_PATH"] = str(config)
    return env
