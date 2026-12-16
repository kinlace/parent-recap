"""The Agent Relay's resident process on the Mac (ADR 0062, #1264): `parent-recap agent-relay`,
which launchd starts at the family's login and again whenever it stops short (jobs.install_relay).

It keeps the Mac's one outbound connection to the gateway open (agent_relay.py), under the
Household's Gateway Key and to the gateway its config names, and on it serves the Agent Connector
at the Household's own address (relay_connector.py), with the certificate it gets and renews
itself (relay_certificate.py). The gateway's OAuth issuer, which the Mac's metadata names, is the
gateway it connects to.

The connection comes back by itself:
- when it closes, as when the gateway restarts, it is opened again at once, and after each failed
  try the wait doubles from FIRST_RETRY up to LONGEST_RETRY, with some jitter so a gateway's
  computers don't all come back in step; a connection that held for STEADY starts the waits over;
- when it goes silent, as when Wi-Fi drops under it and nothing closes it, the Mac pings the
  gateway every PING_EVERY and drops a connection that heard nothing for DEAD_AFTER;
- when the Mac wakes from a sleep (slept.py), it drops the connection and tries again at once,
  also in the middle of a wait, without waiting for the silence;
- a gateway that says the key connected too often (RelayLimited, #1267) is tried again no sooner
  than it says;
- a Gateway Key the gateway refuses (wrong, or turned off) is tried again only every
  REFUSED_RETRY, as is a key the Keychain won't give without asking the family.

It ends, which launchd takes as done until the next login (jobs.RELAY_DONE), when there is
nothing to keep: no config, no Gateway Key, or a gateway address that isn't https. It ends with
RESTART, after which launchd starts it again, once an update or `switch-back` pointed `app` at
another version, so it runs the version installed. SIGTERM, as launchd sends when the job is
removed, closes the connection and ends it.

It keeps its connection's state for doctor (relay_link.py, #1266): whether it is connected and
since when, why not, and how many agents' grants stand, as the gateway last sent them. Times and
counts only.

It never touches the evening run: it is its own process, takes no run lock, and each agent's call
is answered as `parent-recap agent-connector` answers it, whose refresh leaves the Sources alone
while a run is going (ADR 0055). It logs when it connects, drops and waits, never a key, a token
or what an agent asked. Nothing installs or starts it unless the family turns the relay on in
`manage` (#1265); it is off by default and Mac only.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import ipaddress
import logging
import random
import signal
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import agent_relay, gateway, relay_connector, relay_link, slept, versions
from .config import Config
from .relay_certificate import LETS_ENCRYPT, Keeper
from .system import jobs

log = logging.getLogger(__name__)

TICK = 5.0  # how often the connection, the clocks and the version are looked at
PING_EVERY = 30.0  # as the gateway pings
DEAD_AFTER = 90.0  # silence after which the connection counts as lost, as at the gateway
FIRST_RETRY = 1.0
LONGEST_RETRY = 60.0
JITTER = 0.25  # up to this share of a wait is added at random
STEADY = 60.0  # a connection that held this long starts the waits over
REFUSED_RETRY = 900.0  # a refused Gateway Key, or one the Keychain won't give now
CERTIFICATE_RETRY = 3600.0  # after the certificate keeper failed in a way it didn't expect
RESTART = 75  # EX_TEMPFAIL: launchd starts it again, with the version `app` points at
ACME_DIRECTORY = LETS_ENCRYPT
WOKE = "the Mac woke from sleep"


@dataclass(frozen=True)
class Target:
    """Where to connect, and with what: read anew for each try."""
    gateway_url: str
    key: str


class Done(Exception):
    """Nothing to keep: the process ends with jobs.RELAY_DONE."""


class NotYet(Exception):
    """Can't connect for now, for a reason waiting may fix: tried again after REFUSED_RETRY."""


def secure_enough(url: str) -> bool:
    """Whether the Gateway Key may go to `url`: https, or http only to this computer (a test's)."""
    parts = urlsplit(url)
    if parts.scheme == "https":
        return bool(parts.hostname)
    if parts.scheme != "http":
        return False
    host = parts.hostname or ""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def issuer(url: str) -> str:
    """The gateway's OAuth issuer, the origin of the gateway the Mac connects to."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _backoff(failures: int) -> float:
    wait = min(FIRST_RETRY * 2 ** (failures - 1), LONGEST_RETRY)
    return wait + wait * JITTER * random.random()


def _version() -> str:
    """The version's folder this code runs from, as `app` points at it now: another once an
    update or `switch-back` switched (versions.py). Any path outside the versions' layout, as a
    developer's checkout, never changes."""
    return str(versions.stable(Path(__file__)).resolve())


class Resident:
    """The process's work: `find` says where to connect and with which key, `keeper` keeps the
    certificate, and `config` is the Household's config, read again for each agent's call."""

    def __init__(self, find: Callable[[], Target], keeper: Keeper, config: Path | None) -> None:
        self.find, self.keeper, self.config = find, keeper, config
        self.host: str | None = None  # the Household's relay hostname, once the gateway gave it
        self.connection: agent_relay.Connection | None = None
        self.started = _version()
        kept = relay_link.read()
        # A process that just started isn't connected, whatever an earlier one last kept.
        self.link = kept.changed(connected=False, reason=None,
                                 since=relay_link.now() if kept.connected or kept.since is None else kept.since)
        self._keep_link()

    def _note(self, **changes: Any) -> None:
        """Keeps the connection's state for doctor, when it changed."""
        link = self.link.changed(**changes)
        if link != self.link:
            self.link = link
            self._keep_link()

    def _keep_link(self) -> None:
        try:
            relay_link.write(self.link)
        except OSError as e:  # doctor's view only: the connection carries on without it
            log.warning("The relay's state for doctor couldn't be kept (%s)", type(e).__name__)

    def _lost(self, reason: str) -> None:
        """Not connected, for `reason`: since now, unless it already wasn't."""
        if self.link.connected or self.link.since is None:
            self._note(connected=False, since=relay_link.now(), reason=reason)
        else:
            self._note(reason=reason)

    def _connected(self, host: str) -> None:
        at = relay_link.now()
        self._note(host=host, connected=True, since=at, last_connected=at, reason=None,
                   agents=self.link.agents if host == self.link.host else None)

    async def run(self) -> int:
        """Keeps the connection until there is nothing to keep (jobs.RELAY_DONE) or another
        version is installed (RESTART); cancelled, it closes the connection."""
        try:
            return await self._run()
        except asyncio.CancelledError:
            self._lost(relay_link.STOPPED)
            raise

    async def _run(self) -> int:
        failures = 0
        while True:
            if _version() != self.started:
                log.info("Another version of Parent Recap is installed; starting again with it")
                return RESTART
            try:
                target = self.find()
            except Done as e:
                log.info("The Agent Relay has nothing to keep: %s", e)
                self._lost(relay_link.NOTHING)
                return jobs.RELAY_DONE
            except NotYet as e:
                log.info("The Agent Relay waits: %s", e)
                self._lost(relay_link.KEYCHAIN)
                await self._pause(REFUSED_RETRY)
                continue
            try:
                connection = await agent_relay.open_connection(target.gateway_url, target.key)
            except agent_relay.RelayRefused:
                self._lost(relay_link.REFUSED)
                log.warning("The gateway refused the Gateway Key; trying again in %.0f minutes",
                            REFUSED_RETRY / 60)
                await self._pause(REFUSED_RETRY)
                continue
            except agent_relay.RelayLimited as e:  # connected too often: as long as the gateway says
                self._lost(relay_link.LIMITED)
                failures += 1
                await self._pause(max(float(e.retry_after), _backoff(failures)))
                continue
            except agent_relay.RelayError as e:
                self._lost(relay_link.UNREACHABLE)
                failures += 1
                if failures == 1:  # once per outage, not each try
                    log.info("The gateway can't be reached (%s); trying again", e)
                await self._pause(_backoff(failures))
                continue
            began = time.monotonic()
            log.info("Connected to the gateway as %s", connection.host)
            self._connected(connection.host)
            why = await self._keep(connection, issuer(target.gateway_url))
            self._lost(relay_link.DROPPED)
            if why == "version":
                return RESTART
            log.info("The connection to the gateway ended (%s); connecting again", why)
            if why == WOKE or time.monotonic() - began >= STEADY:
                failures = 0
            else:  # one that ends as soon as it's made is waited on as a failed try
                failures += 1
                await self._pause(_backoff(failures))

    async def _keep(self, connection: agent_relay.Connection, gateway_issuer: str) -> str:
        """Serves on `connection` until it ends; why it ended."""
        self.connection, self.host = connection, connection.host
        serving = asyncio.create_task(relay_connector.answer_agents(
            connection, gateway_issuer, self.keeper.context, self._config(), route=self.keeper.route))
        certificate = asyncio.create_task(self._certificate(connection.host))
        watching = asyncio.create_task(self._watch(connection))
        try:
            done, _ = await asyncio.wait({serving, watching}, return_when=asyncio.FIRST_COMPLETED)
            return watching.result() if watching in done else "closed"
        finally:
            connection.close()
            for task in (certificate, watching):
                task.cancel()
            await asyncio.gather(serving, certificate, watching, return_exceptions=True)
            self.connection = None

    def _config(self) -> Path:
        return self.config or Path.home() / ".family" / "config.yaml"

    async def _certificate(self, host: str) -> None:
        while True:
            try:
                await self.keeper.keep(host)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - the connection stays; the keeper tries again
                log.warning("The certificate keeper stopped (%s); trying again later", type(e).__name__)
                await asyncio.sleep(CERTIFICATE_RETRY)

    async def _watch(self, connection: agent_relay.Connection) -> str:
        """Returns once the connection should be dropped: the Mac slept, the gateway went silent,
        or another version is installed."""
        pinged = time.monotonic()
        while True:
            watch = slept.Watch()
            await asyncio.sleep(TICK)
            if watch.asleep():
                return WOKE
            now = time.monotonic()
            if connection.access.ready and len(connection.access.grants) != self.link.agents:
                self._note(agents=len(connection.access.grants))
            if now - connection.heard > DEAD_AFTER:
                return f"nothing heard for {DEAD_AFTER:.0f} seconds"
            if _version() != self.started:
                return "version"
            if now - pinged >= PING_EVERY:
                pinged = now
                with contextlib.suppress(TimeoutError, ConnectionError, OSError):
                    await asyncio.wait_for(connection.ping(), TICK)

    async def _pause(self, seconds: float) -> None:
        """Waits `seconds`, less if the Mac woke from sleep meanwhile."""
        end = time.monotonic() + seconds
        watch = slept.Watch()
        while (left := end - time.monotonic()) > 0:
            await asyncio.sleep(min(TICK, left))
            if watch.asleep():
                return


def find(config: Path | None) -> Callable[[], Target]:
    """Where the Household's Mac connects: its config's gateway, with its Gateway Key."""
    def target() -> Target:
        try:
            cfg = Config.load(config)
        except FileNotFoundError:
            raise Done("there's no config") from None
        url = cfg.llm.gateway_url
        if not secure_enough(url):
            raise Done("the config's gateway address isn't https")
        try:
            key = gateway.key()
        except gateway.NoKey as e:
            if e.missing:
                raise Done("there's no Gateway Key") from None
            raise NotYet(str(e)) from None
        return Target(url, key)
    return target


def install(cfg: Config) -> None:
    """Installs the resident job, which starts it now and at each login (ADR 0062), its log in
    the evening jobs' log folder: for `manage` once the family turned the relay on (#1265). Mac
    only: elsewhere it raises RuntimeError."""
    log_dir = cfg.archive.resolved_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    jobs.install_relay([str(versions.stable(Path(sys.executable))), "-m", "family_brief", "agent-relay"],
                       log_dir)


def remove() -> None:
    """Stops and removes the resident job, which closes the connection."""
    jobs.remove_relay()


async def _main(config: Path | None) -> int:
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    for stop in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(stop, task.cancel)
    try:
        return await Resident(find(config), Keeper(directory=ACME_DIRECTORY), config).run()
    except asyncio.CancelledError:
        log.info("Stopped; the connection to the gateway is closed")
        return jobs.RELAY_DONE
    finally:
        for stop in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(stop)


def cmd_agent_relay(args: argparse.Namespace) -> int:
    return asyncio.run(_main(Path(args.config).expanduser() if args.config else None))


def register(sub: Any) -> None:
    p = sub.add_parser("agent-relay", help="The Agent Relay's resident process on a Mac (ADR 0062): keeps the "
                       "connection to the gateway and serves the Agent Connector at the Household's address. "
                       "launchd runs it once the relay is turned on")
    p.set_defaults(func=cmd_agent_relay)
