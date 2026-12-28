"""A Recipient's address confirmed by a 6-digit code mailed to it (ADR 0058), as both pages that
ask for one do it: the hosted Agent Connector's sign-in (agent_oauth.py) and the sign-up service's
page that replaces a Source sign-in (signup/signin.py, ADR 0067). Each page answers the same whether
or not the address is known, and only then is the code mailed, if at all.

A code works 10 minutes and takes 5 tries; an address gets at most 3 an hour from each service, and
each is one of the confirmation mails' MAILS_PER_DAY, which the Brief relay counts as it sends it
(`RelayMail`). What is under way is kept in memory only (`Flows`), at most 30 minutes, the code as
its hash.

Python's standard library only.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Generic, TypeVar

log = logging.getLogger("family_brief.email_code")

CODE_LIFETIME = timedelta(minutes=10)
TRIES = 5
MAILS_PER_ADDRESS_HOUR = 3
FLOW_LIFETIME = timedelta(minutes=30)  # one under way, from its first page
MAX_FLOWS = 500
PAGES_PER_IP = 30  # an hour: each GET and POST of the pages, which a parent's browser uses
RELAY_MAIL = "http://127.0.0.1:8081/v1/agents/mail"  # the Brief relay's, on localhost (#1153)

ADDRESS = re.compile(r"[^\s@<>,;\"']+@[^\s@<>,;\"']+\.[^\s@<>,;\"']+")
SIX_DIGITS = re.compile(r"[0-9]{6}")


def is_address(text: str) -> bool:
    return len(text) <= 254 and ADDRESS.fullmatch(text) is not None


def hashed(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# ── Mail, through the Brief relay


class Mailer:
    """Sends one plain-text mail; `counted` ones take one of the day's confirmation mails. True
    when it was handed over."""

    def send(self, to: str, subject: str, text: str, counted: bool) -> bool:  # pragma: no cover
        raise NotImplementedError


class RelayMail(Mailer):
    """The Brief relay's POST /v1/agents/mail on localhost, under the key the services share."""

    def __init__(self, url: str, key: str) -> None:
        self.url, self.key = url, key

    def send(self, to: str, subject: str, text: str, counted: bool) -> bool:
        body = json.dumps({"to": to, "subject": subject, "text": text, "counted": counted}).encode()
        request = urllib.request.Request(self.url, body, {"Content-Type": "application/json",
                                                          "x-agents-key": self.key})
        try:
            with urllib.request.urlopen(request, timeout=40) as r:
                return bool(json.loads(r.read()).get("sent"))
        except urllib.error.HTTPError as e:
            log.warning("The Brief relay didn't send a sign-in mail: %s", e.code)
        except (OSError, ValueError) as e:
            log.warning("The Brief relay couldn't be reached for a sign-in mail: %s", type(e).__name__)
        return False


# ── Limits kept in memory


class Window:
    """At most `limit` events per key in the last `seconds`."""

    def __init__(self, limit: int, seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit, self.seconds, self.clock = limit, seconds, clock
        self._seen: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def take(self, key: str) -> bool:
        """Counts one event for `key`, or False, counting nothing, when it is over the limit."""
        return refused(key, self) is None

    def full(self, key: str) -> bool:
        with self._lock:
            return len(self._kept(key)) >= self.limit

    def _add(self, key: str) -> None:
        with self._lock:
            self._seen[key] = [*self._kept(key), self.clock()]

    def _kept(self, key: str) -> list[float]:
        now = self.clock()
        if len(self._seen) > 10_000:  # forget whoever has no event in the window
            self._seen = {k: v for k, v in self._seen.items() if v and now - v[-1] < self.seconds}
        kept = [t for t in self._seen.get(key, []) if now - t < self.seconds]
        self._seen[key] = kept
        return kept


_counting = threading.Lock()


def refused(key: str, *windows: Window) -> Window | None:
    """Counts one event for `key` in each of `windows`; or, counting nothing, the first window
    that is over its limit."""
    with _counting:
        for w in windows:
            if w.full(key):
                return w
        for w in windows:
            w._add(key)
    return None


class CallerHash:
    """An IP address as a keyed hash that changes with each start, so none is stored anywhere."""

    def __init__(self) -> None:
        self._salt = secrets.token_bytes(32)

    def __call__(self, caller: str) -> str:
        return hmac.new(self._salt, caller.encode(), hashlib.sha256).hexdigest()


# ── An address being confirmed


@dataclass(kw_only=True)
class Flow:
    """What a page keeps of an address it asks a code for; each page's own adds what it needs."""
    started: datetime
    address: str | None = None
    household: str | None = None
    recipient_language: str = "en"
    code_hash: str | None = None
    code_expires: datetime | None = None
    tries: int = 0
    confirmed: bool = False


F = TypeVar("F", bound=Flow)


class Flows(Generic[F]):
    """The flows under way, each under an id that can't be guessed: MAX_FLOWS at once, each for
    FLOW_LIFETIME."""

    def __init__(self, now: Callable[[], datetime]) -> None:
        self.now = now
        self._flows: dict[str, F] = {}
        self._lock = threading.Lock()

    def keep(self, flow: F) -> str | None:
        with self._lock:
            now = self.now()
            for fid in [f for f, kept in self._flows.items() if now - kept.started >= FLOW_LIFETIME]:
                del self._flows[fid]
            if len(self._flows) >= MAX_FLOWS:
                return None
            flow_id = secrets.token_urlsafe(24)
            self._flows[flow_id] = flow
            return flow_id

    def get(self, flow_id: str) -> F | None:
        with self._lock:
            flow = self._flows.get(flow_id)
            if flow is not None and self.now() - flow.started >= FLOW_LIFETIME:
                del self._flows[flow_id]
                return None
            return flow

    def end(self, flow_id: str) -> bool:
        """Ends a flow; whether it was still under way."""
        with self._lock:
            return self._flows.pop(flow_id, None) is not None


class Codes:
    """Mails each flow its code, and compares what was typed with it."""

    def __init__(self, mailer: Mailer, now: Callable[[], datetime],
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.mailer, self.now = mailer, now
        self.mails = Window(MAILS_PER_ADDRESS_HOUR, 3600, clock)
        self._lock = threading.Lock()

    def mail(self, flow: Flow, address: str, found: list[tuple[str, str]],
             says: Callable[[str], tuple[str, str]]) -> None:
        """A code to `address` when it gets the Brief of exactly one Household, the one `found`
        gives with the Recipient's language, within its mails an hour. `says` gives the mail's
        subject, and its text with {code}, in a language."""
        if len(found) != 1 or not self.mails.take(hashed(address)):
            return
        household, language = found[0]
        code = f"{secrets.randbelow(10 ** 6):06d}"
        with self._lock:
            flow.household, flow.recipient_language = household, language
            flow.code_hash, flow.code_expires = hashed(code), self.now() + CODE_LIFETIME
        subject, text = says(language)
        if not self.mailer.send(address, subject, text.format(code=code), counted=True):
            with self._lock:
                flow.code_hash = None

    def confirm(self, flow: Flow, typed: str) -> int | None:
        """None when `typed` is the flow's code, which confirms it; else how many tries are left.
        Each try is counted, and refused once they are used up, before the code is compared, so
        posts sent at once get no more than TRIES between them."""
        code = typed.strip()
        with self._lock:
            flow.tries += 1
            if (flow.tries <= TRIES and flow.code_hash is not None and flow.code_expires is not None
                    and self.now() < flow.code_expires and SIX_DIGITS.fullmatch(code) is not None
                    and hmac.compare_digest(flow.code_hash, hashed(code))):
                flow.confirmed = True
                return None
            return max(0, TRIES - flow.tries)
