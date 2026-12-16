"""The Agent Relay as doctor shows it (ADR 0062, #1266): the switch, the Mac's connection to the
gateway, the certificate's expiry and how many agents are connected, each with what to do when
it's wrong.

The resident process (relay_process.py) keeps its connection's state in ~/.family/relay/
connection.json (`Link`): whether it is connected, since when, when it last was, why not, and how
many agents' grants stand, as the gateway last sent them (relay_tokens.py). Counts and times only:
nothing an agent asked or was answered, no token and no grant's id. The certificate's state is the
certificate keeper's (relay_certificate.py); doctor says its error by its kind, never in the
certificate authority's own words.
"""
from __future__ import annotations

import datetime
import json
import os
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from . import relay_certificate
from .config import Config

FILE = "connection.json"
# Why the Mac isn't connected, as the resident process says it (relay_process.py).
UNREACHABLE, REFUSED, LIMITED, KEYCHAIN, DROPPED, STOPPED, NOTHING = (
    "unreachable", "refused", "limited", "keychain", "dropped", "stopped", "nothing-to-keep")
# Days before its expiry at which a certificate that couldn't be renewed is worth a warning; it
# renews 30 days before.
RENEW_WARNING_DAYS = 30

_TIMES = ("since", "last_connected")


@dataclass(frozen=True)
class Link:
    """The Mac's connection to the gateway, as the resident process last kept it."""
    host: str | None = None
    connected: bool = False
    since: datetime.datetime | None = None  # connected since, or not connected since
    last_connected: datetime.datetime | None = None
    agents: int | None = None  # standing grants, as the gateway last said; None before it said
    reason: str | None = None  # why not connected

    def to_json(self) -> str:
        data = asdict(self)
        for name in _TIMES:
            data[name] = data[name].isoformat() if data[name] else None
        return json.dumps(data, indent=2) + "\n"

    @classmethod
    def from_json(cls, text: str) -> Link:
        data = json.loads(text)
        for name in _TIMES:
            data[name] = datetime.datetime.fromisoformat(data[name]) if data.get(name) else None
        return cls(**{k: data.get(k) for k in cls.__dataclass_fields__ if k in data})

    def changed(self, **changes: Any) -> Link:
        return replace(self, **changes)


def path(where: Path | None = None) -> Path:
    return (where or relay_certificate.folder()) / FILE


def read(where: Path | None = None) -> Link:
    """The connection as last kept, or an empty Link when nothing was."""
    try:
        return Link.from_json(path(where).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return Link()


def write(link: Link, where: Path | None = None) -> None:
    """Keeps `link`, readable by this Mac account only, replacing the file whole."""
    target = path(where)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = target.with_name(f".{FILE}.new")
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(link.to_json())
    os.replace(temporary, target)


def now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


# ── doctor

OFF_AGAIN = "parent-recap setup relay off"
ON_AGAIN = "parent-recap setup relay on --agreed"


def check(cfg: Config, add) -> None:
    """doctor's lines: the switch, and while it's on, the connection, the certificate and the
    agents. `add` is doctor's (ops.health_checks)."""
    from . import relay_switch
    from .ops import FAIL, OK, WARN
    if not relay_switch.is_on():
        if relay_switch.held():
            add(WARN, "relay", "off, but the gateway may still hold this Mac's address and its agents' "
                "connections, because turning it off couldn't reach the gateway. Check that the Mac is "
                f"online, then run {OFF_AGAIN} again (or ask your agent in manage to turn it off)")
        else:
            add(OK, "relay", "off. To ask Parent Recap from a cloud agent such as ChatGPT or Muse, ask "
                "your agent in manage to turn the Agent Relay on")
        return
    link, certificate = read(), relay_certificate.read_status()
    host = link.host or certificate.host
    add(OK, "relay", f"on, at {relay_switch.address(host)}" if host else "on; this Mac has no address yet")
    _connection(cfg, link, add, OK, WARN, FAIL)
    _certificate(cfg, certificate, add, OK, WARN, FAIL)
    _agents(link, host, add, OK)


def _connection(cfg: Config, link: Link, add, OK: str, WARN: str, FAIL: str) -> None:
    from .system import jobs
    log = _log(cfg)
    if not jobs.relay_status().running:
        add(FAIL, "relay-connection", "its process isn't running, so no agent can reach this Mac"
            + (" (it stopped: there's no Gateway Key or no https gateway in the config)"
               if link.reason == NOTHING else "")
            + f". Run {OFF_AGAIN}, then {ON_AGAIN} (or ask your agent in manage to turn the relay off "
            f"and on again). If it stops again, the last lines of {log} say why")
        return
    if link.connected:
        add(OK, "relay-connection", f"connected to the gateway since {_local(link.since)}")
        return
    if link.reason is None or link.since is None:
        add(WARN, "relay-connection", "connecting to the gateway; run parent-recap doctor again in a "
            "minute")
        return
    since = f"not connected to the gateway since {_local(link.since)}, so no agent can reach this Mac"
    if link.reason == REFUSED:
        add(FAIL, "relay-connection", f"{since}: the gateway refuses this Household's Gateway Key. Do "
            "what doctor's Gateway Key line says; the relay tries again by itself every 15 minutes")
    elif link.reason == KEYCHAIN:
        add(WARN, "relay-connection", f"{since}: the Keychain hasn't given it the Gateway Key yet. Log "
            "in to the Mac; the relay tries again by itself")
    elif link.reason == LIMITED:
        add(WARN, "relay-connection", f"{since}: the gateway asked it to connect less often. It tries "
            f"again by itself; if this stays, the last lines of {log} say why")
    else:
        add(WARN, "relay-connection", f"{since}: it can't reach the gateway. Check that the Mac is "
            f"online; it keeps trying by itself. If this stays, the last lines of {log} say why")


def _certificate(cfg: Config, status: relay_certificate.Status, add, OK: str, WARN: str, FAIL: str) -> None:
    now_ = now()
    what = _what_to_do(cfg, status)
    if status.expires is not None and status.expires > now_:
        valid = f"valid until {_local(status.expires, date_only=True)}"
        if status.kind is None:
            add(OK, "relay-certificate", f"{valid}; the Mac renews it by itself")
        else:
            soon = status.expires - now_ < datetime.timedelta(days=RENEW_WARNING_DAYS)
            add(WARN, "relay-certificate", f"{valid}, but renewing it failed{_again(status)}: {what}"
                + (". Once it expires agents can't connect" if soon else ""))
        return
    if status.expires is not None:
        add(FAIL, "relay-certificate", f"expired on {_local(status.expires, date_only=True)}, so agents "
            f"can't connect{_again(status)}: {what}")
    elif status.kind is not None:
        add(FAIL, "relay-certificate", f"no certificate yet, so agents can't connect{_again(status)}: "
            f"{what}")
    else:
        add(WARN, "relay-certificate", "not yet: the Mac gets it by itself once it's connected, in a "
            "few minutes")


def _again(status: relay_certificate.Status) -> str:
    return f" (it tries again by itself at {_local(status.next_try)})" if status.next_try else ""


def _what_to_do(cfg: Config, status: relay_certificate.Status) -> str:
    """What to do about the certificate keeper's failure, by its kind."""
    kind = status.kind
    if kind == "unavailable":
        return f"the package it needs isn't installed. Run {ON_AGAIN}, which installs it"
    if kind == "challenge":
        return ("Let's Encrypt couldn't reach this Mac through the gateway. Check the connection line; "
                "it tries again by itself")
    if kind == "rate_limited":
        return "Let's Encrypt asked this Mac to wait. It tries again by itself"
    if kind == "unreachable":
        return ("this Mac couldn't reach Let's Encrypt. Check that the Mac is online; it tries again "
                "by itself")
    return (f"Let's Encrypt refused it. The last lines of {_log(cfg)} say why; if it stays, tell the "
            "Parent Recap team")


def _agents(link: Link, host: str | None, add, OK: str) -> None:
    from . import relay_switch
    if link.agents is None:
        add(OK, "relay-agents", "not known yet: the gateway says once this Mac is connected")
        return
    said = "" if link.connected else ", as the gateway last said"
    if link.agents == 0:
        where = f" {relay_switch.address(host)}" if host else " the address above"
        add(OK, "relay-agents", f"no agent connected yet{said}. Add{where} to your agent as a custom "
            "connector")
        return
    count = f"{link.agents} agent{'s' if link.agents != 1 else ''} connected"
    add(OK, "relay-agents", f"{count}{said}. One you don't know: disconnect it with the link in its "
        "connection email, or turn the relay off, which disconnects them all")


def _local(when: datetime.datetime | None, date_only: bool = False) -> str:
    if when is None:
        return "an unknown time"
    return when.astimezone().strftime("%Y-%m-%d" if date_only else "%Y-%m-%d %H:%M")


def _log(cfg: Config) -> Path:
    from .system import jobs
    return cfg.archive.resolved_dir() / "logs" / f"{jobs.RELAY}-stderr.log"
