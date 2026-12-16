"""The packages only the Agent Relay uses: the `relay` extra, `cryptography`, with which the Mac
makes the key and the request for its own certificate (relay_certificate.py, ADR 0062).

A default install leaves it out, as it does Google's packages (google_packages.py). Turning the
relay on in `manage` installs it into the running program's venv (`install`), at the version and
checksums in constraints.txt, as install.sh installs every package. Each update builds a new
venv, so install.sh adds the extra again while the relay is on, which the Agent Relay's installed
login item says (`wanted`): the relay keeps no other record of being on (relay_switch.py).

install.sh calls it as `python -m family_brief.relay_packages wanted`, which exits 0 while the
relay is on.
"""
from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

MODULES = ("cryptography",)
# What pyproject.toml's `relay` extra names, which install.sh installs by name.
PACKAGES = ("cryptography",)


def installed() -> bool:
    importlib.invalidate_caches()
    try:
        for name in MODULES:
            importlib.import_module(name)
    except ImportError:
        return False
    return True


def wanted() -> bool:
    """Whether the Agent Relay is on: its login item is installed (Mac only)."""
    from .system import jobs
    try:
        return jobs.relay_status().installed
    except Exception:  # noqa: BLE001 - a system that can't say has no relay to keep
        return False


def install() -> str | None:
    """Installs the extra into the venv this program runs from, prebuilt packages only, each at
    its pinned version and checked against its checksums; what went wrong, or None."""
    constraints = Path(__file__).resolve().parents[2] / "constraints.txt"
    if not constraints.is_file():
        return f"{constraints} is missing"
    done = subprocess.run([sys.executable, "-m", "pip", "install", "--only-binary", ":all:", "--require-hashes",
                           "-c", str(constraints), *PACKAGES], capture_output=True, text=True)
    if done.returncode != 0:
        lines = (done.stderr or done.stdout or "").strip().splitlines()
        return lines[-1] if lines else f"pip ended with {done.returncode}"
    if not installed():
        return "pip finished, but cryptography still can't be imported"
    return None


def main(argv: list[str]) -> int:
    if argv != ["wanted"]:
        print("Usage: python -m family_brief.relay_packages wanted", file=sys.stderr)
        return 2
    return 0 if wanted() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
