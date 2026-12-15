"""The limits of a Hosted Household's Live Reads (ADR 0063): its agent's reads of Wilma now, such as
`school_record`, through the wilma CLI on the Household's existing Wilma session.

- One at a time: a lock file beside the evening run's, held while the read lasts.
- None while the evening run holds the run lock, so the Brief never loses Wilma to a second session.
- At most MOST in any WINDOW, counted when a read starts.
- A sign-in at most once every SIGN_IN_EVERY: the CLI continues the saved session and signs in only
  when there is none it would try, or when Wilma ended it. A read with no saved session is let
  through only SIGN_IN_EVERY after the last sign-in: the last refresh's (ADR 0060), the last read
  that had to sign in, and the session the CLI saved, which it saves only when it signs in. A
  session Wilma ended before the CLI's own time for it is found only by the CLI, which then signs in
  again, and that sign-in counts for the next.

Each refusal says from when Wilma can be read again. What is kept, in a file beside the evening
run's state, is when the reads of the last WINDOW started and when one last had to sign in: no
content, no argument."""
from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator
from zoneinfo import ZoneInfo

from . import run_lock, wilma_hosted
from .config import Config

log = logging.getLogger(__name__)

LIVE_READS_FILE = "agent-connector-live-reads.json"
LOCK_FILE = "agent-connector-live-read.lock"
WINDOW = timedelta(minutes=15)
MOST = 20
SIGN_IN_EVERY = timedelta(minutes=15)
# When a refused read may be tried again, where nothing says exactly: another read ends within a
# minute or so, and the evening run's reading of Wilma within a few.
ANOTHER_READ = timedelta(minutes=1)
EVENING_RUN = timedelta(minutes=5)


class Refused(Exception):
    """A Live Read not made now: why, in words for the agent with `{at}` for the time, and from when
    it can be tried again."""

    def __init__(self, why: str, again_from: datetime) -> None:
        super().__init__(why)
        self.why, self.again_from = why, again_from

    def said(self, tz: ZoneInfo) -> str:
        return self.why.format(at=f"{self.again_from.astimezone(tz):%H:%M}")


def lock_path(cfg: Config) -> Path:
    return cfg.resolved_state_path().with_name(LOCK_FILE)


def _kept_path(cfg: Config) -> Path:
    return cfg.resolved_state_path().with_name(LIVE_READS_FILE)


@contextmanager
def one(cfg: Config, now: datetime, last_refresh: datetime | None) -> Iterator[None]:
    """One Live Read, for the block, within the limits; raises Refused, before anything is read,
    when the read would go past one. `last_refresh` is when the Household's refresh last read
    Wilma, which signed in or could have."""
    path = lock_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as lock:
        if not run_lock.lock_file(lock):
            raise Refused("Wilma is being read for this family by another request right now; it can be read "
                          "again from {at}.", now + ANOTHER_READ)
        if run_lock.is_busy(cfg):
            raise Refused("The evening run is reading Wilma right now, and a second reading could cost the "
                          "evening Brief its Wilma; it can be read again in a few minutes, from about {at}. "
                          "What the last evening run read is in recent_messages.", now + EVENING_RUN)
        reads, signed_in = _kept(cfg)
        reads = sorted(t for t in reads if timedelta(0) <= now - t < WINDOW)
        if len(reads) >= MOST:
            raise Refused(f"This family's agent has read Wilma {MOST} times in the last "
                          f"{_minutes(WINDOW)}, the most it may; Wilma can be read again from {{at}}.",
                          reads[-MOST] + WINDOW)
        saved = _sessions(cfg, now)
        if not saved or None in saved:
            last = max((t for t in (last_refresh, signed_in, *saved) if t is not None and t <= now), default=None)
            if last is not None and now - last < SIGN_IN_EVERY:
                raise Refused(f"Reading Wilma now would need Parent Recap to sign in to Wilma again, which it "
                              f"does at most once every {_minutes(SIGN_IN_EVERY)} for this family, as each "
                              "sign-in can sign the parent out of their own Wilma app; Wilma can be read again "
                              "from {at}.", last + SIGN_IN_EVERY)
            signed_in = now
        _keep(cfg, [*reads, now], signed_in, now)  # before reading, so a read that fails counts too
        yield


def _minutes(span: timedelta) -> str:
    return f"{int(span.total_seconds()) // 60} minutes"


def _sessions(cfg: Config, now: datetime) -> list[datetime | None]:
    """For each of the Household's Wilma sign-ins, when the CLI signed in to the session it would
    continue now, or None when it has none and would sign in."""
    from . import setup_wilma  # imported only here, as the Wilma collector imports it
    reading = wilma_hosted.reading(cfg)
    if reading is not None:
        logins = [(s.tenant_url, s.username) for s in reading.signins]
    else:  # one signed up before #1231, whose sign-in is still the CLI's own profile
        logins = [(p["tenantUrl"], p["username"]) for p in setup_wilma.signins()
                  if isinstance(p.get("tenantUrl"), str) and isinstance(p.get("username"), str)]
    return [wilma_hosted.session_saved_at(url, username, now) for url, username in logins]


def _kept(cfg: Config) -> tuple[list[datetime], datetime | None]:
    """When the kept reads started, and when one last had to sign in; nothing of either when the
    file is missing or can't be read."""
    try:
        data = json.loads(_kept_path(cfg).read_text(encoding="utf-8"))
        reads = [_at(t) for t in data.get("reads") or []]
        signed_in = _at(data["signed_in"]) if data.get("signed_in") else None
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return [], None
    return [t for t in reads if t is not None], signed_in


def _at(text: object) -> datetime | None:
    at = datetime.fromisoformat(text) if isinstance(text, str) else None
    return at if at is not None and at.tzinfo else None


def _keep(cfg: Config, reads: list[datetime], signed_in: datetime | None, now: datetime) -> None:
    """Keeps the reads and the last sign-in, whole, so another request never reads half of it. One
    that can't be kept reads nothing, or the limits wouldn't hold."""
    target = _kept_path(cfg)
    partial = target.with_name(f"{LIVE_READS_FILE}.{os.getpid()}.partial")
    try:
        partial.write_text(json.dumps({"reads": [t.isoformat() for t in reads],
                                       "signed_in": signed_in.isoformat() if signed_in else None}),
                           encoding="utf-8")
        os.replace(partial, target)
    except OSError as e:
        log.warning("Agent Connector: couldn't keep when Wilma was last read live (%s)", type(e).__name__)
        raise Refused("Parent Recap can't read Wilma just now; it can be tried again from {at}.",
                      now + ANOTHER_READ) from None
