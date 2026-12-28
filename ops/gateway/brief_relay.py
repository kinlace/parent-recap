"""Sends a Household's Brief from Parent Recap's own address (ADR 0028, #525), and makes send-only
Gateway Keys on request, bound to Recipients who confirmed by email (ADR 0033, #618).

The program posts the Brief to POST /v1/brief with its Gateway Key in `x-api-key`, as its model
calls do. The key must be an active Bifrost virtual key, looked up on Bifrost's admin API on
localhost, so revoking a key in Bifrost stops both. Each key may send DAILY_CAP messages a UTC
day, to at most MAX_RECIPIENTS each, so a leaked key can't use up Email Delivery's 100 a day for
everyone or become a spam relay. The message goes to OCI Email Delivery over SMTP and nothing
of it is kept: the log has the key's name, the number of recipients, the size and the outcome.

A key made on request (POST /v1/brief/key) has no model behind it, and the relay sends with it
only to the addresses bound to it that confirmed, through the link each was mailed. Which
addresses are bound to which key, and whether they confirmed, is the one thing kept
(STATE_DIRECTORY/bindings.json), with per-day counts that rate-limit the requests. Keys made by
hand aren't in that file and send as before.

`print_keys`, `print_cost`, `new_key` and `switch_key` are the maintainers' `admin keys`,
`admin cost`, `admin key new` and `admin key off|on` (ops/gateway/admin): they list the Gateway
Keys with their use and spend, give the month's spend, make a key, and turn one off or on, on
Bifrost's admin API. For a key's last use the relay keeps one thing more: the date each key last
sent a Brief (STATE_DIRECTORY/last-sent.json, #742).

Everything the relay sends counts against Email Delivery's 100 a day for the whole tenancy; once a
UTC day's count passes QUOTA_WARN_AT, the relay logs a warning for the maintainers (#627). The
nightly check (`admin check --mail`, #745) sends through `Mailer` too, so its mail is counted.

It also takes a Household's Run Report (POST /v1/report, ADR 0048, #922): only the fields and fixed
keys the program names, under its Gateway Key or a random id, kept REPORT_DAYS days (`Reports`).
`admin reports` (#924) lists them (`print_reports`). And a Problem Report a parent chose to send
from Parent Recap Check (POST /v1/problem, #925), kept as long (`Problems`); `admin problems`
lists them and shows one (`print_problems`).

Python's standard library only, so it runs on the host's own python3 with nothing to install.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import json
import logging
import os
import hashlib
import html as html_escape
import re
import secrets
import smtplib
import ssl
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

FROM_ADDR = "brief@parentrecap.com"
FROM = f"Parent Recap <{FROM_ADDR}>"
# Messages per Gateway Key per UTC day: the Brief, Weekend Picks and a retry. With MAX_RECIPIENTS,
# one key can send at most 40 of the tenancy's 100 a day (README "Sending the Brief").
DAILY_CAP = 4
# A key made on request's (ADR 0033): the Brief and Weekend Picks in two languages on a Friday.
# Its own constant, so the two can be tuned apart.
ON_REQUEST_DAILY_CAP = 4
MAX_RECIPIENTS = 10
MAX_ATTACHMENTS = 20  # the Brief has one .ics per event, up to the app's ics.MAX_FILES
MAX_REQUEST_BYTES = 2_000_000
# The unit doesn't restart on this exit: a missing setting won't appear by trying again.
EX_CONFIG = 78
# Bifrost's virtual-key list returns at most 100 keys a page.
PAGE = 100
# Bifrost's request log (GET /api/logs) returns at most 1000 requests a page, and keeps
# `log_retention_days` of them (config.json): how far back `admin keys` looks for a key's last use.
LOG_PAGE = 1000
LOG_DAYS = 90
# Each key's last send date, in STATE_DIRECTORY (`LastSent`).
LAST_SENT = "last-sent.json"
# What a key that writes the Brief may call, and its daily budget (README "Create a Gateway Key").
AI_KEY = {"provider_configs": [{"provider": "anthropic", "weight": 1,
                                "allowed_models": ["parent-recap"], "key_ids": ["*"]}],
          "budgets": [{"max_limit": 0.10, "reset_duration": "1d"}]}
# A key's label is written to Bifrost's request log and the relay's journal, so it stays short and
# neutral: no names, nothing a log line could be split on.
LABEL = re.compile(r"[a-z0-9][a-z0-9-]{0,39}", re.ASCII)

# Strict on purpose: no display names, no commas, nothing a header could be split on, and ASCII
# only, as Email Delivery's SMTP takes no internationalized addresses.
ADDRESS = re.compile(r"[!#-'*+./0-9=?A-Z^-~-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", re.ASCII)
# Anything like an address in free text, such as a key's description set by hand, for `admin
# keys` to leave out (#781): loose on purpose, so a non-ASCII or dotless address goes too.
IN_TEXT_ADDRESS = re.compile(r"[^\s,;<>()\[\]\"']+@[^\s,;<>()\[\]\"']+")
MIME_TYPE = re.compile(r"([a-z0-9][a-z0-9.+-]*)/([a-z0-9][a-z0-9.+-]*)")
FILENAME = re.compile(r"[^/\\\x00-\x1f\x7f]{1,100}")

log = logging.getLogger("brief-relay")


class Refused(Exception):
    """A request the relay answers with an error: `status` and a short reason for the program,
    and anything else the answer carries in `extra`."""

    def __init__(self, status: int, reason: str, **extra: Any) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.extra = extra


# ── The Gateway Key

@dataclass(frozen=True)
class Key:
    id: str
    name: str


class Bifrost:
    """The Gateway Keys, as Bifrost's admin API lists its virtual keys."""

    def __init__(self, base: str, user: str, password: str,
                 fetch: Callable[..., dict] | None = None) -> None:
        self.base = base.rstrip("/")
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        self.fetch = fetch or self._call

    def _call(self, path: str, body: dict | None = None, method: str | None = None) -> dict:
        """GET `path`, or POST `body` to it as JSON (or `method`, such as PUT)."""
        headers = {"Authorization": self.auth}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers,
                                         method=method)
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)

    def create(self, name: str, description: str) -> tuple[Key, str]:
        """A new active send-only key: no provider behind it, so Bifrost refuses its model calls
        (README "Create a send-only Gateway Key"). Returns it and its value."""
        try:
            made = self.fetch("/api/governance/virtual-keys",
                              {"name": name, "description": description, "is_active": True})
            k = made["virtual_key"]
            value = k["value"]
            if not isinstance(value, str) or not value:
                raise ValueError
            return Key(str(k["id"]), str(k.get("name") or name)), value
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("bifrost admin API: %s", e.__class__.__name__)
            raise Refused(503, "the gateway couldn't make a key; try again later") from None

    def key(self, value: str) -> Key | None:
        """The active key whose value this is, else None. Bifrost can't search by value, so the
        list is read page by page; a pilot has tens of keys."""
        try:
            for k in self.listed():
                if k.get("value") == value:
                    return Key(str(k["id"]), str(k.get("name") or k["id"])) \
                        if k.get("is_active") is True else None
            return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("bifrost admin API: %s", e.__class__.__name__)
            raise Refused(503, "the gateway couldn't check the key; try again later") from None

    def listed(self) -> Iterator[dict]:
        """Every virtual key as the admin API lists it, page by page."""
        offset = 0
        while True:
            page = self.fetch(f"/api/governance/virtual-keys?limit={PAGE}&offset={offset}")
            keys = page.get("virtual_keys") or []
            yield from keys
            offset += len(keys)
            if not keys or offset >= int(page.get("total_count") or 0):
                return


# ── The daily cap

class DailyCap:
    """Messages sent per key on the current UTC day, kept in a file so a restart doesn't reset it."""

    def __init__(self, path: Path, limit: int,
                 today: Callable[[], str] = lambda: datetime.now(UTC).date().isoformat(),
                 on_request_limit: int | None = None):
        self.path = path
        self.limit = limit
        # A key made on request's own cap (ADR 0033), else the same.
        self.on_request_limit = limit if on_request_limit is None else on_request_limit
        self.today = today
        self.lock = threading.Lock()

    def _read(self) -> dict[str, int]:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return state.get("sent", {}) if state.get("day") == self.today() else {}

    def _write(self, sent: dict[str, int]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"day": self.today(), "sent": sent}), encoding="utf-8")
        tmp.replace(self.path)

    def take(self, key: Key, on_request: bool = False) -> bool:
        """Counts one message for `key`, or returns False if today's are used up: the cap of a
        key made `on_request`, else the cap of one made by hand."""
        with self.lock:
            sent = self._read()
            if sent.get(key.id, 0) >= (self.on_request_limit if on_request else self.limit):
                return False
            sent[key.id] = sent.get(key.id, 0) + 1
            self._write(sent)
            return True

    def give_back(self, key: Key) -> None:
        """Uncounts a message Email Delivery didn't take, so a retry isn't held against the key."""
        with self.lock:
            sent = self._read()
            if sent.get(key.id, 0) > 0:
                sent[key.id] -= 1
                self._write(sent)


# ── The last send date

class LastSent:
    """The UTC day each key last sent a Brief, kept in a file so a restart doesn't lose it: half of
    `admin keys`' "last used", Bifrost's request log being the other (#742). A key's id and a date,
    never an address or anything of the message."""

    def __init__(self, path: Path,
                 today: Callable[[], str] = lambda: datetime.now(UTC).date().isoformat()) -> None:
        self.path = path
        self.today = today
        self.lock = threading.Lock()

    def read(self) -> dict[str, str]:
        try:
            dates = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): v for k, v in dates.items() if isinstance(v, str)} \
            if isinstance(dates, dict) else {}

    def mark(self, key: Key) -> None:
        """Keeps today as `key`'s last send date; written once a day a key at most."""
        with self.lock:
            dates = self.read()
            if dates.get(key.id) == self.today():
                return
            dates[key.id] = self.today()
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(dates), encoding="utf-8")
            tmp.replace(self.path)


# ── Email Delivery's quota

# The tenancy's messages a day (its `max-emails-day` quota in `oci-quota.json`); Email Delivery
# counts each Recipient of a message as one (README "Email Delivery's quota" links Oracle's page
# that says so). Past QUOTA_WARN_AT the maintainers are warned, once a day (README
# "Email Delivery's quota"): confirmations take at most MAILS_PER_DAY, which leaves 70 for Briefs.
QUOTA_PER_DAY = 100
QUOTA_WARN_AT = 70


class Quota:
    """Messages Email Delivery took on the current UTC day, sitewide, kept in a file so a restart
    neither resets the count nor warns again."""

    def __init__(self, path: Path, warn_at: int = QUOTA_WARN_AT,
                 today: Callable[[], str] = lambda: datetime.now(UTC).date().isoformat()) -> None:
        self.path = path
        self.warn_at = warn_at
        self.today = today
        self.lock = threading.Lock()

    def add(self, sent: int) -> None:
        """Counts `sent` messages, and logs the warning when they take the day past the mark."""
        with self.lock:
            try:
                state = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
            if not isinstance(state, dict) or state.get("day") != self.today():
                state = {"day": self.today(), "sent": 0, "warned": False}
            state["sent"] += sent
            warn = state["sent"] > self.warn_at and not state["warned"]
            state["warned"] = state["warned"] or warn
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            tmp.replace(self.path)
        if warn:
            log.warning("quota day=%s sent=%d of %d: past %d, see ops/gateway/README.md "
                        "\"Email Delivery's quota\"", state["day"], state["sent"], QUOTA_PER_DAY,
                        self.warn_at)


# ── The request

def _text(body: dict, field: str, required: bool = True, one_line: bool = False) -> str | None:
    value = body.get(field)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise Refused(400, f"`{field}` must be a non-empty string")
    if one_line and ("\r" in value or "\n" in value):
        raise Refused(400, f"`{field}` must be one line")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise Refused(400, f"`{field}` isn't valid text") from None
    return value


def message(body: Any, stop_url: str) -> tuple[EmailMessage, list[str]]:
    """The email for a request's JSON body, and its Recipients, or Refused(400) saying what's wrong.

    {"to": [address, ...], "subject": str, "text": str, "html": str (optional),
     "attachments": [{"filename": str, "content_type": "type/subtype", "data": base64}] (optional)}
    """
    if not isinstance(body, dict):
        raise Refused(400, "the body must be a JSON object")
    to = body.get("to")
    if not isinstance(to, list) or not to:
        raise Refused(400, "`to` must be a list of addresses")
    if len(to) > MAX_RECIPIENTS:
        raise Refused(400, f"at most {MAX_RECIPIENTS} recipients")
    if not all(isinstance(a, str) and ADDRESS.fullmatch(a) for a in to):
        raise Refused(400, "`to` has an address that isn't a plain name@domain")
    subject = _text(body, "subject", one_line=True)
    text = _text(body, "text")
    html = _text(body, "html", required=False)
    attachments = body.get("attachments") or []
    if not isinstance(attachments, list) or len(attachments) > MAX_ATTACHMENTS:
        raise Refused(400, f"`attachments` must be a list of at most {MAX_ATTACHMENTS}")

    msg = EmailMessage()
    msg["From"] = FROM
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg["Date"] = formatdate(usegmt=True)
    msg["Message-ID"] = make_msgid(domain=FROM_ADDR.split("@")[1])
    # Email Delivery adds its own tracking List-Unsubscribe unless there is an HTTPS one; the page
    # says how a Household turns the Brief off, which is in its own config, not here.
    msg["List-Unsubscribe"] = f"<{stop_url}>"
    msg.set_content(text)
    if html is not None:
        msg.add_alternative(html, subtype="html")
    for a in attachments:
        if not isinstance(a, dict):
            raise Refused(400, "each attachment must be an object")
        filename, mime, data = a.get("filename"), a.get("content_type"), a.get("data")
        if not isinstance(filename, str) or not FILENAME.fullmatch(filename):
            raise Refused(400, "an attachment's `filename` is missing or not a plain file name")
        if not isinstance(mime, str) or not (m := MIME_TYPE.fullmatch(mime.lower())):
            raise Refused(400, "an attachment's `content_type` must be type/subtype")
        try:
            payload = base64.b64decode(data, validate=True) if isinstance(data, str) else None
        except (binascii.Error, ValueError):
            payload = None
        if payload is None:
            raise Refused(400, "an attachment's `data` must be base64")
        # A text/calendar part makes Gmail try an event card, which shows one invitation, not a
        # Brief's several events, and says "Unable to load event" above the Brief (#1034). As a
        # plain application/ics file it is offered to the calendar app instead. Installs from
        # before the fix still send text/calendar.
        maintype, subtype = ("application", "ics") if m[0] == "text/calendar" else (m[1], m[2])
        msg.add_attachment(payload, maintype=maintype, subtype=subtype, filename=filename)
    return msg, to


# ── Keys made on request (ADR 0033)

# A key made on request may be bound to this many addresses.
MAX_BOUND = 6
# Per UTC day: keys one caller (by IP address) may ask for, keys made for everyone, confirmation
# emails one address may get, and confirmation emails sent in all. Together they keep the
# confirmation mail, the only mail sent before a Recipient says yes, to 30 of the tenancy's 100.
KEYS_PER_CALLER = 3
KEYS_PER_DAY = 20
MAILS_PER_ADDRESS = 3
MAILS_PER_DAY = 30
LANGUAGE = re.compile(r"[a-z]{2,3}(-[a-z0-9]{1,8})*", re.ASCII)
TOKEN = re.compile(r"[A-Za-z0-9_-]{20,64}", re.ASCII)


def _hashed(value: str) -> str:
    """What the day's counts keep of a caller's IP address or an email address."""
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def recipients_in(body: Any) -> list[dict[str, str]]:
    """The `recipients` of a key request or a binding, each {"address", "language"} with the
    address in lower case, the setup parent first; or Refused(400) saying what's wrong."""
    if not isinstance(body, dict):
        raise Refused(400, "the body must be a JSON object")
    given = body.get("recipients")
    if not isinstance(given, list) or not given:
        raise Refused(400, "`recipients` must be a list of {address, language}")
    if len(given) > MAX_BOUND:
        raise Refused(400, f"at most {MAX_BOUND} recipients")
    out: list[dict[str, str]] = []
    for r in given:
        address = r.get("address") if isinstance(r, dict) else None
        language = r.get("language") if isinstance(r, dict) else None
        if not isinstance(address, str) or not ADDRESS.fullmatch(address):
            raise Refused(400, "a recipient's `address` isn't a plain name@domain")
        language = language.lower() if isinstance(language, str) else ""
        if not LANGUAGE.fullmatch(language):
            raise Refused(400, "a recipient's `language` isn't a language code")
        if any(o["address"] == address.lower() for o in out):
            raise Refused(400, "the same address is given twice")
        out.append({"address": address.lower(), "language": language})
    return out


class Bindings:
    """Which addresses are bound to each key made on request, and which of them confirmed, with
    the day's counts that rate-limit asking for keys and mailing confirmations. One JSON file in
    the relay's state directory, so a restart keeps it:

    {"keys": {"<Bifrost key id>": {"name": "on-request-…", "made": "2026-10-30",
              "recipients": [{"address": "…", "language": "fi", "token": "…",
                              "confirmed": "2026-10-30T19:02:11Z" | null}]}},
     "day": "2026-10-30", "callers": {"<hash>": 1}, "addresses": {"<hash>": 1},
     "keys_made": 1, "mails": 2}
    """

    def __init__(self, path: Path,
                 today: Callable[[], str] = lambda: datetime.now(UTC).date().isoformat(),
                 now: Callable[[], str] = lambda: datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 token: Callable[[], str] = lambda: secrets.token_urlsafe(24)) -> None:
        self.path = path
        self.today, self.now, self.token = today, now, token
        self.lock = threading.Lock()

    def _read(self) -> dict:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        state.setdefault("keys", {})
        if state.get("day") != self.today():
            state.update(day=self.today(), callers={}, addresses={}, keys_made=0, mails=0)
        return state

    def _write(self, state: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def bound(self, key: Key) -> list[dict] | None:
        """The addresses bound to `key`, or None for a key made by hand, which has none."""
        with self.lock:
            entry = self._read()["keys"].get(key.id)
        return None if entry is None else entry["recipients"]

    def reserve_key(self, caller: str, addresses: list[str]) -> None:
        """Counts a key request from `caller` that will mail each of `addresses`, or raises
        Refused(429) without counting anything when that is over a day's limit."""
        with self.lock:
            state = self._read()
            who = _hashed(caller)
            if state["callers"].get(who, 0) >= KEYS_PER_CALLER or state["keys_made"] >= KEYS_PER_DAY:
                raise Refused(429, "too many keys asked for today; try again tomorrow")
            if state["mails"] + len(addresses) > MAILS_PER_DAY or any(
                    state["addresses"].get(_hashed(a), 0) >= MAILS_PER_ADDRESS for a in addresses):
                raise Refused(429, "too many confirmation emails today; try again tomorrow")
            state["callers"][who] = state["callers"].get(who, 0) + 1
            state["keys_made"] += 1
            for a in addresses:
                state["addresses"][_hashed(a)] = state["addresses"].get(_hashed(a), 0) + 1
            state["mails"] += len(addresses)
            self._write(state)

    def take_mail(self, address: str) -> bool:
        """Counts one confirmation email to `address`, or False when that is over a day's limit."""
        with self.lock:
            state = self._read()
            h = _hashed(address)
            if state["mails"] >= MAILS_PER_DAY or state["addresses"].get(h, 0) >= MAILS_PER_ADDRESS:
                return False
            state["addresses"][h] = state["addresses"].get(h, 0) + 1
            state["mails"] += 1
            self._write(state)
            return True

    def take_counted_mail(self) -> bool:
        """Counts one sign-in code the hosted Agent Connector mails (#1153) in the day's
        confirmation mails, or False when they are used up. Its limits per address are the
        agents service's own, by the hour."""
        with self.lock:
            state = self._read()
            if state["mails"] >= MAILS_PER_DAY:
                return False
            state["mails"] += 1
            self._write(state)
            return True

    def add(self, key: Key, recipients: list[dict[str, str]]) -> list[dict]:
        """Binds a new key to `recipients`, none confirmed yet."""
        entries = [{**r, "token": self.token(), "confirmed": None} for r in recipients]
        with self.lock:
            state = self._read()
            state["keys"][key.id] = {"name": key.name, "made": self.today(), "recipients": entries}
            self._write(state)
        return entries

    def rebind(self, key: Key, recipients: list[dict[str, str]]) -> tuple[list[dict], list[dict]]:
        """Binds `key` to exactly `recipients`: an address already bound keeps whether it
        confirmed, a new one waits for its confirmation, and one left out is unbound. Returns the
        new list and the entries new to it."""
        with self.lock:
            state = self._read()
            entry = state["keys"][key.id]
            before = {r["address"]: r for r in entry["recipients"]}
            entries, new = [], []
            for r in recipients:
                kept = before.get(r["address"])
                if kept is None:
                    kept = {**r, "token": self.token(), "confirmed": None}
                    new.append(kept)
                else:
                    kept = {**kept, "language": r["language"]}
                entries.append(kept)
            entry["recipients"] = entries
            self._write(state)
        return entries, new

    def find(self, token: str) -> tuple[str, dict] | None:
        """The key's name and the bound address a confirmation link's token is for, else None."""
        with self.lock:
            for entry in self._read()["keys"].values():
                for r in entry["recipients"]:
                    if secrets.compare_digest(r["token"], token):
                        return entry["name"], r
        return None

    def confirm(self, token: str) -> tuple[str, dict] | None:
        """Marks the address of `token` confirmed, as `find` finds it."""
        with self.lock:
            state = self._read()
            for entry in state["keys"].values():
                for r in entry["recipients"]:
                    if secrets.compare_digest(r["token"], token):
                        if not r["confirmed"]:
                            r["confirmed"] = self.now()
                            self._write(state)
                        return entry["name"], r
        return None


# What a confirmation email and page say, by language; any other language gets English. {who} is
# the setup parent's address, {address} the Recipient's.
CONFIRM_TEXT: dict[str, dict[str, str]] = {
    "en": {
        "subject": "Confirm that you want the Parent Recap Brief",
        "body": "{who} set up Parent Recap to send the evening Brief to this address ({address}).\n\n"
                "To get it, open this link and press Confirm:\n{link}\n\n"
                "If you don't know about this, ignore this email. Nothing more will be sent to you.\n\n"
                "Nobody reads this address, so please don't reply.\n",
        "title": "Confirm the Parent Recap Brief",
        "ask": "Press Confirm to get the evening Brief from Parent Recap at {address}.",
        "button": "Confirm",
        "done": "Confirmed. The evening Brief now comes to {address}. You can close this page.",
        "gone": "This link doesn't work any more. Ask the person who set up Parent Recap to send "
                "a new confirmation email.",
    },
    "fi": {
        "subject": "Vahvista, että haluat Parent Recapin koosteen",
        "body": "{who} otti Parent Recapin käyttöön ja haluaa iltakoosteen tähän osoitteeseen "
                "({address}).\n\n"
                "Jos haluat koosteen, avaa tämä linkki ja paina Vahvista:\n{link}\n\n"
                "Jos et tiedä asiasta, voit jättää tämän viestin huomiotta. Sinulle ei lähetetä "
                "enempää.\n\n"
                "Tätä osoitetta ei lueta, joten älä vastaa tähän viestiin.\n",
        "title": "Vahvista Parent Recapin kooste",
        "ask": "Paina Vahvista, niin Parent Recapin iltakooste tulee osoitteeseen {address}.",
        "button": "Vahvista",
        "done": "Vahvistettu. Iltakooste tulee nyt osoitteeseen {address}. Voit sulkea tämän sivun.",
        "gone": "Tämä linkki ei enää toimi. Pyydä Parent Recapin asentanutta henkilöä lähettämään "
                "uusi vahvistusviesti.",
    },
    "zh": {
        "subject": "请确认接收 Parent Recap 日报",
        "body": "{who} 设置了 Parent Recap，想把每晚的日报发到这个地址（{address}）。\n\n"
                "如果你想收到日报，请打开下面的链接，然后点「确认」：\n{link}\n\n"
                "如果你不知道这件事，忽略这封邮件就好，我们不会再给你发任何邮件。\n\n"
                "这个地址没有人看，请不要回复。\n",
        "title": "确认接收 Parent Recap 日报",
        "ask": "点「确认」后，Parent Recap 每晚的日报就会发到 {address}。",
        "button": "确认",
        "done": "已确认。每晚的日报会发到 {address}。现在可以关掉这个页面了。",
        "gone": "这个链接已经失效了。请让设置 Parent Recap 的人重新发一封确认邮件。",
    },
}


def confirm_text(language: str) -> dict[str, str]:
    return CONFIRM_TEXT.get(language.split("-")[0], CONFIRM_TEXT["en"])


def confirmation(recipient: dict, who: str, link: str, stop_url: str) -> EmailMessage:
    """The email that asks `recipient` to confirm, in their language, from the Brief's address."""
    t = confirm_text(recipient["language"])
    msg = EmailMessage()
    msg["From"] = FROM
    msg["To"] = recipient["address"]
    msg["Subject"] = t["subject"]
    msg["Date"] = formatdate(usegmt=True)
    msg["Message-ID"] = make_msgid(domain=FROM_ADDR.split("@")[1])
    msg["List-Unsubscribe"] = f"<{stop_url}>"
    msg.set_content(t["body"].format(who=who, address=recipient["address"], link=link))
    return msg


def confirm_page(language: str, *texts: str, button: str | None = None) -> str:
    """The small page a confirmation link opens: its `texts`, and a Confirm button that posts
    back."""
    t = confirm_text(language)
    lang = language.split("-")[0] if language.split("-")[0] in CONFIRM_TEXT else "en"
    form = (f'<form method="post"><button type="submit">{html_escape.escape(button)}</button></form>'
            if button else "")
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>{html_escape.escape(t["title"], quote=False)}</title>
<style>
  body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 36rem; margin: 2rem auto; padding: 0 16px; color: #12161b; background: #fff; }}
  @media (prefers-color-scheme: dark) {{ body {{ color: #e8ebef; background: #0d1014; }} }}
  button {{ font: inherit; padding: .5rem 1.25rem; border-radius: 6px; border: 0; background: #1f6feb; color: #fff; cursor: pointer; }}
</style>
</head>
<body>
<h1>{html_escape.escape(t["title"], quote=False)}</h1>
{"".join(f"<p>{html_escape.escape(text, quote=False)}</p>" for text in texts)}
{form}
</body>
</html>
"""


# ── Email Delivery

SMTP_HOST = "smtp.email.eu-stockholm-1.oci.oraclecloud.com"


class Mailer:
    """OCI Email Delivery over SMTP with implicit TLS (port 465), AUTH PLAIN. Every message the
    relay sends goes through here, so the day's `quota` is counted here."""

    def __init__(self, host: str, port: int, user: str, password: str, quota: Quota,
                 smtp: Callable[..., Any] = smtplib.SMTP_SSL) -> None:
        self.host, self.port, self.user, self.password = host, port, user, password
        self.quota, self.smtp = quota, smtp

    def send(self, msg: EmailMessage, to: list[str]) -> int:
        """Hands `msg` over, returning how many Recipients Email Delivery refused (0 normally),
        or raises Refused(502) with a reason that names no address."""
        try:
            with self.smtp(self.host, self.port, timeout=30,
                           context=ssl.create_default_context()) as s:
                s.login(self.user, self.password)
                refused = s.send_message(msg, from_addr=FROM_ADDR, to_addrs=to)
        except smtplib.SMTPAuthenticationError:
            raise Refused(502, "email delivery refused the gateway's login") from None
        except smtplib.SMTPRecipientsRefused:
            raise Refused(502, "email delivery refused every recipient") from None
        except smtplib.SMTPResponseException as e:
            raise Refused(502, f"email delivery answered {e.smtp_code}") from None
        except (smtplib.SMTPException, OSError) as e:
            raise Refused(502, f"couldn't reach email delivery ({e.__class__.__name__})") from None
        try:
            self.quota.add(len(to) - len(refused or {}))
        except OSError as e:
            # The message is sent: a count that couldn't be written mustn't make it look failed,
            # or the program would send it again.
            log.warning("quota count not written (%s)", e.__class__.__name__)
        return len(refused or {})


# ── The Run Report (ADR 0048)

# How long a Run Report is kept, in UTC days: one taken on day D is deleted on day D + REPORT_DAYS.
REPORT_DAYS = 30
# A Run Report is a few hundred bytes; this leaves room and no more.
MAX_REPORT_BYTES = 16_384
# Per UTC day: reports taken under one Gateway Key; reports without a key from one caller (by IP
# address), as for key requests; and such reports taken from everyone. An evening run, a catch-up
# and a few by hand fit under the first two; the last bounds what callers who change address can
# make the gateway keep. A refused report doesn't count, as nothing of it is kept.
REPORTS_PER_KEY = 10
REPORTS_PER_CALLER = 10
REPORTS_PER_DAY = 1000
# The random id a Household without a Gateway Key reports under: 32 hex digits its program made,
# which name nobody.
REPORT_ID = re.compile(r"[0-9a-f]{32}", re.ASCII)

# What a Run Report may hold: the same list as the program's (app/src/family_brief/last_run.py,
# FIELDS and the keys it names), which test_report_relay.py checks this against. A field or a value
# that isn't here is refused, so a later program can't send more without this list changing too.
REPORT_CAUSES = frozenset({"wilma-egress", "needs-pairing", "nothing-read", "unknown"})
REPORT_STARTED = ("schedule", "catch-up", "by-hand")
REPORT_SYSTEMS = ("macos", "windows", "linux")
REPORT_AI_RESULTS = ("ok", "busy", "timed-out", "failed")
REPORT_BACKENDS = ("claude", "codex", "gateway")
REPORT_UPDATES = ("none", "updated", "failed", "switched-back", "waiting-for-family")
REPORT_SOURCES = ("gmail", "myclub", "calendar_link", "wilma", "whatsapp", "eepos", "evaka",
                  "socialschools", "konnect", "local_files")
# The Sources read through a Linked Device, whose result may also say how many whole hours it has
# been without a connection (#1130), and that field's name.
REPORT_NOT_CONNECTED = frozenset({"whatsapp"})
REPORT_NOT_CONNECTED_HOURS = "not_connected_hours"
_R_VERSION = re.compile(r"[0-9]+(\.[0-9]+)*([.+-][0-9A-Za-z.]+)?|unknown")
_R_SYSTEM_VERSION = re.compile(r"[0-9][0-9A-Za-z.+_-]{0,39}|unknown")
_R_TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,99}")
_R_WHERE = re.compile(r"[a-z_][a-z0-9_]*(/[a-z_][a-z0-9_]*)*\.py:[0-9]{1,6}")


def _r_whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _r_time(value: object) -> bool:
    if not isinstance(value, str) or len(value) > 40:
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def _r_matches(pattern: re.Pattern[str]) -> Callable[[object], bool]:
    return lambda value: isinstance(value, str) and pattern.fullmatch(value) is not None


def _r_one_of(allowed: tuple[str, ...] | frozenset[str]) -> Callable[[object], bool]:
    return lambda value: isinstance(value, str) and value in allowed


def _r_object(required: dict[str, Callable[[object], bool]],
              optional: dict[str, Callable[[object], bool]] | None = None) -> Callable[[object], bool]:
    """An object with each of `required`'s fields, perhaps `optional`'s, and nothing else."""
    optional = optional or {}

    def check(value: object) -> bool:
        if not isinstance(value, dict) or not set(required) <= set(value) <= set(required) | set(optional):
            return False
        return all({**required, **optional}[k](v) for k, v in value.items())
    return check


def _r_source_result(name: str, value: object) -> bool:
    extra = ({REPORT_NOT_CONNECTED_HOURS: lambda v: _r_whole(v) and v >= 0}
             if name in REPORT_NOT_CONNECTED else None)
    return (_r_object({"read": _r_whole}, extra)(value)
            or _r_object({"failed": _r_one_of(REPORT_CAUSES)}, extra)(value))


_R_BRIEF = (_r_object({"outcome": _r_one_of(("sent", "nothing-to-tell"))}),
            _r_object({"outcome": _r_one_of(("failed",)), "cause": _r_one_of(REPORT_CAUSES)}))

REPORT_FIELDS: dict[str, Callable[[object], bool]] = {
    "version": _r_matches(_R_VERSION),
    "system": _r_one_of(REPORT_SYSTEMS),
    "system_version": _r_matches(_R_SYSTEM_VERSION),
    "at": _r_time,
    "started": _r_one_of(REPORT_STARTED),
    "exit": _r_whole,
    "seconds": _r_whole,
    "peak_mb": _r_whole,
    "causes": lambda v: isinstance(v, list) and all(_r_one_of(REPORT_CAUSES)(c) for c in v),
    "sources": lambda v: isinstance(v, dict) and all(
        name in REPORT_SOURCES and _r_source_result(name, result)
        for name, result in v.items()),
    "ai": _r_object({"backend": _r_one_of(REPORT_BACKENDS), "result": _r_one_of(REPORT_AI_RESULTS)}),
    "brief": lambda v: any(ok(v) for ok in _R_BRIEF),
    "exception": _r_object({"type": _r_matches(_R_TYPE)}, {"at": _r_matches(_R_WHERE)}),
    "update": _r_one_of(REPORT_UPDATES),
}


def report_ok(report: object) -> bool:
    """Whether `report` is an object of REPORT_FIELDS' fields alone, each with a value it allows,
    with at least when the run ended and its exit code."""
    return (isinstance(report, dict) and {"at", "exit"} <= set(report)
            and all(k in REPORT_FIELDS and REPORT_FIELDS[k](v) for k, v in report.items()))


class Reports:
    """The Run Reports taken, kept REPORT_DAYS days, with the day's counts that limit them. Each
    report is one line, with when it came, in `<root>/<UTC day>/<file>.jsonl`, `file` being
    `key-<the key's Bifrost id>` or `id-<its id>`; a day's folder is deleted once it is
    REPORT_DAYS days old. The counts are in `counts`: per key by its Bifrost id, per caller only
    as a truncated SHA-256 of its IP address."""

    def __init__(self, root: Path, counts: Path,
                 today: Callable[[], str] = lambda: datetime.now(UTC).date().isoformat(),
                 now: Callable[[], str] = lambda: datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 ) -> None:
        self.root, self.counts, self.today, self.now = root, counts, today, now
        self.lock = threading.Lock()

    def take(self, key: Key | None, caller: str) -> bool:
        """Counts a report under `key`, or without one from `caller`, or returns False when that
        is over a day's limit."""
        with self.lock:
            try:
                state = json.loads(self.counts.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
            if not isinstance(state, dict) or state.get("day") != self.today():
                state = {"day": self.today(), "keys": {}, "callers": {}, "taken": 0}
            if key is not None:
                if state["keys"].get(key.id, 0) >= REPORTS_PER_KEY:
                    return False
                state["keys"][key.id] = state["keys"].get(key.id, 0) + 1
            else:
                h = _hashed(caller)
                if state["callers"].get(h, 0) >= REPORTS_PER_CALLER or state["taken"] >= REPORTS_PER_DAY:
                    return False
                state["callers"][h] = state["callers"].get(h, 0) + 1
                state["taken"] += 1
            tmp = self.counts.with_suffix(".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            tmp.replace(self.counts)
            return True

    def keep(self, who: str, report: dict) -> None:
        """Keeps `report` under `who`, today, and deletes what is past its days."""
        line = json.dumps({"received": self.now(), "report": report}, separators=(",", ":"))
        with self.lock:
            day = self.root / self.today()
            day.mkdir(parents=True, exist_ok=True)
            with (day / f"{who}.jsonl").open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        try:
            self.prune()
        except OSError as e:
            # The report is kept: the hourly prune tries again.
            log.warning("reports not pruned (%s)", e.__class__.__name__)

    def prune(self) -> list[str]:
        """Deletes each day's reports REPORT_DAYS days old or older; the days deleted."""
        with self.lock:
            return _delete_old_days(self.root, self.today())


def _delete_old_days(root: Path, today: str) -> list[str]:
    """Deletes each day's folder under `root` REPORT_DAYS days old or older; the days deleted."""
    last = date.fromisoformat(today) - timedelta(days=REPORT_DAYS)
    gone = []
    try:
        days = list(root.iterdir())
    except FileNotFoundError:
        return []
    for d in days:
        try:
            old = date.fromisoformat(d.name) <= last
        except ValueError:
            continue  # not a day's folder: not the relay's to delete
        if old and d.is_dir():
            for f in d.iterdir():
                f.unlink()
            d.rmdir()
            gone.append(d.name)
    return gone


# ── The Problem Report (ADR 0048, #925)

# A Problem Report is what a parent chose to send from Parent Recap Check: doctor's output, the
# version and system, the last lines of the program's own logs and one line they wrote. Unlike a
# Run Report it can hold free text, which the parent read before saying yes, so the relay checks
# its shape and size, not its words, and never logs them. Kept REPORT_DAYS days, as Run Reports.
MAX_PROBLEM_BYTES = 65_536
# Per UTC day: Problem Reports under one Gateway Key; without a key from one caller (by IP
# address); and those without a key from everyone. A parent sends one, perhaps again after a fix.
PROBLEMS_PER_KEY = 5
PROBLEMS_PER_CALLER = 5
PROBLEMS_PER_DAY = 100
# The logs a Problem Report may hold lines of, as the program names them (problem_report.LOGS).
PROBLEM_LOGS = ("run", "update", "install")
MAX_NOTE = 300
PROBLEM_ID = re.compile(r"p-[0-9a-f]{8}", re.ASCII)


def _p_text(value: object) -> bool:
    return isinstance(value, str)


def _p_note(value: object) -> bool:
    return isinstance(value, str) and len(value) <= MAX_NOTE and "\n" not in value and "\r" not in value


def _p_logs(value: object) -> bool:
    return isinstance(value, dict) and all(
        name in PROBLEM_LOGS and isinstance(lines, list) and all(isinstance(x, str) for x in lines)
        for name, lines in value.items())


PROBLEM_FIELDS: dict[str, Callable[[object], bool]] = {
    "version": _r_matches(_R_VERSION),
    "system": _r_one_of(REPORT_SYSTEMS),
    "system_version": _r_matches(_R_SYSTEM_VERSION),
    "doctor": _p_text,
    "logs": _p_logs,
    "note": _p_note,
}


def problem_ok(problem: object) -> bool:
    """Whether `problem` is an object of PROBLEM_FIELDS' fields alone, each of the shape it
    allows, with at least the version, the system and doctor's output."""
    return (isinstance(problem, dict) and {"version", "system", "doctor"} <= set(problem)
            and all(k in PROBLEM_FIELDS and PROBLEM_FIELDS[k](v) for k, v in problem.items()))


class Problems:
    """The Problem Reports taken, kept REPORT_DAYS days, with the day's counts that limit them.
    Each is a file `<root>/<UTC day>/<its id>.json`, with when it came and what it is kept under
    (`key-<the key's Bifrost id>` or `id-<its report id>`); a day's folder is deleted once it is
    REPORT_DAYS days old. The counts are in `counts`: per key by its Bifrost id, per caller only as
    a truncated SHA-256 of its IP address."""

    def __init__(self, root: Path, counts: Path,
                 today: Callable[[], str] = lambda: datetime.now(UTC).date().isoformat(),
                 now: Callable[[], str] = lambda: datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 new_id: Callable[[], str] = lambda: f"p-{secrets.token_hex(4)}") -> None:
        self.root, self.counts, self.today, self.now, self.new_id = root, counts, today, now, new_id
        self.lock = threading.Lock()

    def take(self, key: Key | None, caller: str) -> bool:
        """Counts a Problem Report under `key`, or without one from `caller`, or returns False
        when that is over a day's limit."""
        with self.lock:
            try:
                state = json.loads(self.counts.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
            if not isinstance(state, dict) or state.get("day") != self.today():
                state = {"day": self.today(), "keys": {}, "callers": {}, "taken": 0}
            if key is not None:
                if state["keys"].get(key.id, 0) >= PROBLEMS_PER_KEY:
                    return False
                state["keys"][key.id] = state["keys"].get(key.id, 0) + 1
            else:
                h = _hashed(caller)
                if state["callers"].get(h, 0) >= PROBLEMS_PER_CALLER or state["taken"] >= PROBLEMS_PER_DAY:
                    return False
                state["callers"][h] = state["callers"].get(h, 0) + 1
                state["taken"] += 1
            tmp = self.counts.with_suffix(".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            tmp.replace(self.counts)
            return True

    def keep(self, who: str, problem: dict) -> str:
        """Keeps `problem` under `who`, today, deletes what is past its days, and returns its id."""
        with self.lock:
            day = self.root / self.today()
            day.mkdir(parents=True, exist_ok=True)
            pid = next(i for i in iter(self.new_id, None) if not (day / f"{i}.json").exists())
            entry = {"id": pid, "received": self.now(), "from": who, "problem": problem}
            (day / f"{pid}.json").write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        try:
            self.prune()
        except OSError as e:
            log.warning("problem reports not pruned (%s)", e.__class__.__name__)
        return pid

    def prune(self) -> list[str]:
        """Deletes each day's Problem Reports REPORT_DAYS days old or older; the days deleted."""
        with self.lock:
            return _delete_old_days(self.root, self.today())


def _who(prefix: str, value: str) -> str:
    """A file name for what a report is kept under: the key's id or the report's id as it is when
    it is plain, else hashed."""
    plain = re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value, re.ASCII)
    return f"{prefix}-{value if plain else _hashed(value)}"


# ── The relay

class Relay:
    def __init__(self, keys: Bifrost, cap: DailyCap, mailer: Mailer, stop_url: str,
                 bindings: Bindings, confirm_url: str, last_sent: LastSent | None = None,
                 reports: Reports | None = None, problems: Problems | None = None,
                 agents_key: str = "") -> None:
        self.keys, self.cap, self.mailer, self.stop_url = keys, cap, mailer, stop_url
        self.bindings, self.confirm_url, self.last_sent = bindings, confirm_url, last_sent
        self.reports, self.problems = reports, problems
        self.agents_key = agents_key

    def agents_mail(self, key_value: str | None, raw: bytes) -> tuple[int, dict]:
        """POST /v1/agents/mail, on localhost only (Caddy doesn't route it): one plain-text
        message the hosted Agent Connector's sign-in (#1153) or the page that replaces a Hosted
        Household's Source sign-in (ADR 0067) sends, under the key their services share with the
        relay (AGENTS_MAIL_KEY), so no other local user can send through it.

        {"to": address, "subject": str, "text": str, "counted": bool}

        A `counted` one, a sign-in code, takes one of the day's confirmation mails
        (MAILS_PER_DAY), or gets 429. Nothing of it is logged but the outcome."""
        try:
            if not self.agents_key:
                raise Refused(404, "not found")
            if not key_value or not secrets.compare_digest(key_value.encode(), self.agents_key.encode()):
                raise Refused(401, "missing or wrong key")
            body = self._body(raw)
            if not isinstance(body, dict):
                raise Refused(400, "the body must be a JSON object")
            to, counted = body.get("to"), body.get("counted")
            if not isinstance(to, str) or not ADDRESS.fullmatch(to):
                raise Refused(400, "`to` must be one plain name@domain")
            if not isinstance(counted, bool):
                raise Refused(400, "`counted` must be true or false")
            subject = _text(body, "subject", one_line=True)
            text = _text(body, "text")
            msg = EmailMessage()
            msg["From"], msg["To"], msg["Subject"] = FROM, to, subject
            msg["Date"] = formatdate(usegmt=True)
            msg["Message-ID"] = make_msgid(domain=FROM_ADDR.split("@")[1])
            msg.set_content(text)
            if counted and not self.bindings.take_counted_mail():
                raise Refused(429, "too many confirmation emails today; try again tomorrow")
            try:
                refused = self.mailer.send(msg, [to])
            except Refused:
                raise
            except Exception as e:
                raise Refused(500, f"the relay failed ({e.__class__.__name__})") from None
        except Refused as e:
            log.info("agents-mail outcome=%s %s", e.status, e.reason)
            return e.status, {"error": e.reason}
        log.info("agents-mail counted=%s outcome=%s", counted, "refused" if refused else "sent")
        return 200, {"sent": not refused}

    def agents_recipients(self, key_value: str | None, raw: bytes) -> tuple[int, dict]:
        """POST /v1/agents/recipients, on localhost only (Caddy doesn't route it), under the same
        shared key as /v1/agents/mail: the addresses bound to the Gateway Key `key_id` (Bifrost's
        id) that confirmed, each with its language. The hosted Agent Connector's sign-in mails a
        relay Household's code only to one of them (ADR 0062, #1262). A key made by hand is bound
        to none, so none are given.

        {"key_id": str} -> {"recipients": [{"address": str, "language": str}]}"""
        try:
            if not self.agents_key:
                raise Refused(404, "not found")
            if not key_value or not secrets.compare_digest(key_value.encode(), self.agents_key.encode()):
                raise Refused(401, "missing or wrong key")
            body = self._body(raw)
            key_id = body.get("key_id") if isinstance(body, dict) else None
            if not isinstance(key_id, str) or not 0 < len(key_id) <= 100:
                raise Refused(400, "`key_id` must be a key's id")
            bound = self.bindings.bound(Key(key_id, key_id)) or []
        except Refused as e:
            log.info("agents-recipients outcome=%s %s", e.status, e.reason)
            return e.status, {"error": e.reason}
        confirmed = [{"address": r["address"], "language": r["language"]} for r in bound if r.get("confirmed")]
        log.info("agents-recipients confirmed=%d", len(confirmed))
        return 200, {"recipients": confirmed}

    def problem(self, key_value: str | None, report_id: str | None, caller: str,
                raw: bytes) -> tuple[int, dict]:
        """POST /v1/problem: keeps a Problem Report a parent chose to send (#925), under its
        Gateway Key (`x-api-key`), or, without one, as an install that failed has none, under the
        report id its program made (`x-report-id`), limited per key or per caller. One over
        MAX_PROBLEM_BYTES, or not of PROBLEM_FIELDS' shape, is refused. Its words are never
        logged: only who sent it, its size and the outcome."""
        who = "-"
        key = None
        pid = None
        try:
            try:
                if self.problems is None:
                    raise Refused(404, "not found")
                if key_value:
                    key = self._key(key_value)
                    who, kept_as = f"key={key.name}", _who("key", key.id)
                elif report_id and REPORT_ID.fullmatch(report_id):
                    who, kept_as = f"id={report_id}", _who("id", report_id)
                else:
                    raise Refused(401, "a Gateway Key or a report id is needed")
                if len(raw) > MAX_PROBLEM_BYTES:
                    raise Refused(413, f"the Problem Report is over {MAX_PROBLEM_BYTES} bytes")
                try:
                    problem = json.loads(raw)
                except (ValueError, RecursionError):
                    raise Refused(400, "the Problem Report isn't JSON") from None
                if not problem_ok(problem):
                    raise Refused(400, "the Problem Report has a field the gateway doesn't take")
                if not self.problems.take(key, caller):
                    raise Refused(429, "too many Problem Reports today; try again tomorrow")
                pid = self.problems.keep(kept_as, problem)
            except Refused:
                raise
            except Exception as e:
                raise Refused(500, f"the relay failed ({e.__class__.__name__})") from None
        except Refused as e:
            log.info("problem %s bytes=%d outcome=%s %s", who, len(raw), e.status, e.reason)
            return e.status, {"error": e.reason}
        log.info("problem %s bytes=%d outcome=taken as=%s", who, len(raw), pid)
        return 200, {"taken": True}

    def report(self, key_value: str | None, report_id: str | None, caller: str,
               raw: bytes) -> tuple[int, dict]:
        """POST /v1/report: keeps a Run Report under its Gateway Key (`x-api-key`), or, without
        one, under the random id its program made (`x-report-id`), limited per key or per caller.
        A report with a field or value REPORT_FIELDS doesn't allow is refused, and nothing of it is
        kept or logged. The answer says only whether it was taken (ADR 0048)."""
        who = "-"
        key = None
        try:
            try:
                if self.reports is None:
                    raise Refused(404, "not found")
                if key_value:
                    key = self._key(key_value)
                    who, kept_as = f"key={key.name}", _who("key", key.id)
                elif report_id and REPORT_ID.fullmatch(report_id):
                    who, kept_as = f"id={report_id}", _who("id", report_id)
                else:
                    raise Refused(401, "a Gateway Key or a report id is needed")
                if len(raw) > MAX_REPORT_BYTES:
                    raise Refused(413, f"the report is over {MAX_REPORT_BYTES} bytes")
                try:
                    report = json.loads(raw)
                except (ValueError, RecursionError):
                    raise Refused(400, "the report isn't JSON") from None
                if not report_ok(report):
                    # Which field, or what is in it, isn't said or logged: it may be free text.
                    raise Refused(400, "the report has a field or a value the gateway doesn't take")
                if not self.reports.take(key, caller):
                    raise Refused(429, "too many reports today; try again tomorrow")
                self.reports.keep(kept_as, report)
            except Refused:
                raise
            except Exception as e:
                raise Refused(500, f"the relay failed ({e.__class__.__name__})") from None
        except Refused as e:
            log.info("report %s bytes=%d outcome=%s %s", who, len(raw), e.status, e.reason)
            return e.status, {"error": e.reason}
        log.info("report %s bytes=%d outcome=taken", who, len(raw))
        return 200, {"taken": True}

    def handle(self, key_value: str | None, raw: bytes) -> tuple[int, dict]:
        """The status and JSON answer for one POST /v1/brief. A key made on request sends only to
        its confirmed addresses: the others are left out and named in `unconfirmed`, and with
        none confirmed it gets 403."""
        key = None
        recipients = 0
        counted = False
        unconfirmed: list[str] = []
        try:
            try:
                key = self._key(key_value)
                body = self._body(raw)
                msg, to = message(body, self.stop_url)
                bound = self.bindings.bound(key)
                if bound is not None:
                    confirmed = {r["address"] for r in bound if r["confirmed"]}
                    unconfirmed = [a for a in to if a.lower() not in confirmed]
                    to = [a for a in to if a.lower() in confirmed]
                    if not to:
                        raise Refused(403, "recipient not confirmed", unconfirmed=unconfirmed)
                    if unconfirmed:
                        msg, to = message({**body, "to": to}, self.stop_url)
                recipients = len(to)
                if not self.cap.take(key, on_request=bound is not None):
                    raise Refused(429, "this key has sent all the Briefs it may send today")
                counted = True
                refused = self.mailer.send(msg, to)
            except Refused:
                raise
            except Exception as e:
                # Only the class: an exception's text can quote the message.
                raise Refused(500, f"the relay failed ({e.__class__.__name__})") from None
        except Refused as e:
            if counted:
                self.cap.give_back(key)
            self._log(key, recipients, raw, f"{e.status} {e.reason}")
            return e.status, {"error": e.reason, **e.extra}
        if self.last_sent is not None:
            try:
                self.last_sent.mark(key)
            except OSError:
                # The Brief is sent: a date that couldn't be written mustn't make it look failed,
                # or the program would send it again. `admin keys` shows an older date, no more.
                pass
        self._log(key, recipients, raw, "sent" + (f", {refused} refused" if refused else "")
                  + (f", {len(unconfirmed)} unconfirmed left out" if unconfirmed else ""))
        return 200, {"sent": recipients - refused, "refused": refused,
                     **({"unconfirmed": unconfirmed} if unconfirmed else {})}

    def _key(self, key_value: str | None) -> Key:
        key = self.keys.key(key_value) if key_value else None
        if key is None:
            raise Refused(401, "missing, unknown or revoked Gateway Key")
        return key

    @staticmethod
    def _body(raw: bytes) -> Any:
        if len(raw) > MAX_REQUEST_BYTES:
            raise Refused(413, f"the request is over {MAX_REQUEST_BYTES} bytes")
        try:
            return json.loads(raw)
        except (ValueError, RecursionError):
            raise Refused(400, "the body isn't JSON") from None

    # ── Keys made on request

    def request_key(self, caller: str, raw: bytes) -> tuple[int, dict]:
        """POST /v1/brief/key: makes a send-only key bound to the given Recipients, none of them
        confirmed, and mails each a confirmation link. Rate-limited by caller and by address."""
        key = None
        recipients: list[dict[str, str]] = []
        try:
            try:
                recipients = recipients_in(self._body(raw))
                self.bindings.reserve_key(caller, [r["address"] for r in recipients])
                key, value = self.keys.create(f"on-request-{secrets.token_hex(4)}",
                                              f"made on request {self.bindings.today()}")
                entries = self.bindings.add(key, recipients)
                mailed = self._mail(entries, entries, counted=True)
            except Refused:
                raise
            except Exception as e:
                raise Refused(500, f"the relay failed ({e.__class__.__name__})") from None
        except Refused as e:
            self._log_event("key-request", key, len(recipients), f"{e.status} {e.reason}")
            return e.status, {"error": e.reason, **e.extra}
        self._log_event("key-request", key, len(recipients), f"made, {len(mailed)} mailed")
        return 200, {"key": value, **self._statuses(entries, mailed)}

    def rebind(self, key_value: str | None, raw: bytes) -> tuple[int, dict]:
        """POST /v1/brief/recipients: binds the key to these Recipients, mailing a confirmation
        link to each new one, and with `resend` to each still unconfirmed. Answers whether each
        confirmed. A key made by hand isn't bound, so all of its are."""
        key = None
        recipients: list[dict[str, str]] = []
        try:
            try:
                key = self._key(key_value)
                body = self._body(raw)
                recipients = recipients_in(body)
                if self.bindings.bound(key) is None:
                    self._log_event("bind", key, len(recipients), "made by hand")
                    return 200, {"recipients": [{"address": r["address"], "confirmed": True}
                                                for r in recipients], "mailed": []}
                entries, new = self.bindings.rebind(key, recipients)
                waiting = [e for e in entries if not e["confirmed"]]
                to_mail = waiting if body.get("resend") is True else new
                mailed = self._mail(entries, to_mail)
                if to_mail and not mailed and body.get("resend") is True:
                    raise Refused(429, "too many confirmation emails today; try again tomorrow",
                                  **self._statuses(entries, mailed))
            except Refused:
                raise
            except Exception as e:
                raise Refused(500, f"the relay failed ({e.__class__.__name__})") from None
        except Refused as e:
            self._log_event("bind", key, len(recipients), f"{e.status} {e.reason}")
            return e.status, {"error": e.reason, **e.extra}
        self._log_event("bind", key, len(recipients), f"{len(new)} new, {len(mailed)} mailed")
        return 200, self._statuses(entries, mailed)

    def confirm(self, query: str, post: bool) -> tuple[int, str]:
        """GET or POST /brief/confirm?t=<token>: the page a confirmation link opens. A GET only
        asks, so a mail scanner that opens the link confirms nothing; the page's button posts."""
        token = (parse_qs(query).get("t") or [""])[0]
        found = (self.bindings.confirm if post else self.bindings.find)(token) \
            if TOKEN.fullmatch(token) else None
        if found is None:
            self._log_event("confirm", None, 0, "unknown link")
            return 404, confirm_page("en", *(CONFIRM_TEXT[lang]["gone"] for lang in ("en", "fi", "zh")))
        name, r = found
        t = confirm_text(r["language"])
        if post:
            self._log_event("confirm", Key(name, name), 1, "confirmed")
            return 200, confirm_page(r["language"], t["done"].format(address=r["address"]))
        return 200, confirm_page(r["language"], t["ask"].format(address=r["address"]),
                                 button=t["button"])

    def _mail(self, entries: list[dict], to_mail: list[dict], counted: bool = False) -> list[str]:
        """Mails each of `to_mail` its confirmation link, within the day's limits unless they
        were `counted` already; the addresses it was handed over for. The setup parent, first of
        `entries`, is who asked."""
        who = entries[0]["address"]
        mailed = []
        for r in to_mail:
            if not counted and not self.bindings.take_mail(r["address"]):
                continue
            link = f"{self.confirm_url}?t={r['token']}"
            try:
                self.mailer.send(confirmation(r, who, link, self.stop_url), [r["address"]])
            except Refused as e:
                log.info("confirmation outcome=%s %s", e.status, e.reason)
                continue
            mailed.append(r["address"])
        return mailed

    @staticmethod
    def _statuses(entries: list[dict], mailed: list[str]) -> dict:
        return {"recipients": [{"address": e["address"], "confirmed": bool(e["confirmed"])}
                               for e in entries], "mailed": mailed}

    @staticmethod
    def _log(key: Key | None, recipients: int, raw: bytes, outcome: str) -> None:
        log.info("brief key=%s recipients=%d bytes=%d outcome=%s",
                 key.name if key else "-", recipients, len(raw), outcome)

    @staticmethod
    def _log_event(event: str, key: Key | None, recipients: int, outcome: str) -> None:
        log.info("%s key=%s recipients=%d outcome=%s", event, key.name if key else "-",
                 recipients, outcome)


# ── HTTP

def handler(relay: Relay) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "brief-relay"
        sys_version = ""
        # A client that stops sending mid-request doesn't hold a thread for ever.
        timeout = 30

        def _answer(self, status: int, body: dict) -> None:
            self._send(status, json.dumps(body).encode(), "application/json")

        def _send(self, status: int, data: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _page(self, status: int, page: str) -> None:
            self._send(status, page.encode(), "text/html; charset=utf-8")

        def do_GET(self) -> None:
            path = urlsplit(self.path)
            # Only for gateway-setup.sh's check on localhost; Caddy doesn't route it.
            if self.path == "/health":
                self._answer(200, {"status": "ok"})
            elif path.path == "/brief/confirm":
                self._page(*relay.confirm(path.query, post=False))
            else:
                self._answer(404, {"error": "not found"})

        def _read(self) -> bytes | None:
            if self.headers.get("Content-Length") is None:
                self._answer(411, {"error": "Content-Length is required"})
                return None
            try:
                length = int(self.headers["Content-Length"])
            except ValueError:
                length = -1
            if length < 0:
                self._answer(400, {"error": "bad Content-Length"})
                return None
            # A body over the limit isn't read: the key is checked on what's there, then 413.
            return self.rfile.read(min(length, MAX_REQUEST_BYTES + 1))

        def _caller(self) -> str:
            # Caddy sets X-Forwarded-For to the client's address; the last one is the one it saw.
            forwarded = self.headers.get("X-Forwarded-For") or self.client_address[0]
            return forwarded.split(",")[-1].strip()

        def do_POST(self) -> None:
            path = urlsplit(self.path)
            if path.path == "/brief/confirm":
                # The page's own form: its body says nothing, the link's token is in the query.
                length = self.headers.get("Content-Length")
                if length and length.isdigit():
                    self.rfile.read(min(int(length), 1024))
                return self._page(*relay.confirm(path.query, post=True))
            routes = {"/v1/brief": lambda raw: relay.handle(self.headers.get("x-api-key"), raw),
                      "/v1/brief/key": lambda raw: relay.request_key(self._caller(), raw),
                      "/v1/brief/recipients":
                          lambda raw: relay.rebind(self.headers.get("x-api-key"), raw),
                      "/v1/report": lambda raw: relay.report(
                          self.headers.get("x-api-key"), self.headers.get("x-report-id"),
                          self._caller(), raw),
                      "/v1/problem": lambda raw: relay.problem(
                          self.headers.get("x-api-key"), self.headers.get("x-report-id"),
                          self._caller(), raw),
                      # Localhost only: Caddy doesn't route it (#1153).
                      "/v1/agents/mail": lambda raw: relay.agents_mail(
                          self.headers.get("x-agents-key"), raw),
                      # Localhost only too: a relay Household's confirmed Recipients (#1262).
                      "/v1/agents/recipients": lambda raw: relay.agents_recipients(
                          self.headers.get("x-agents-key"), raw)}
            if self.path not in routes:
                return self._answer(404, {"error": "not found"})
            raw = self._read()
            if raw is not None:
                self._answer(*routes[self.path](raw))

        def log_message(self, *_args: Any) -> None:
            # The relay logs each request itself, without the client's address.
            pass

    return Handler


class JournalFormatter(logging.Formatter):
    """Marks a warning or error with journald's priority prefix, so `journalctl -p warning` lists
    it; other lines stay as they are, at journald's default."""

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        if record.levelno >= logging.ERROR:
            return f"<3>{line}"
        return f"<4>{line}" if record.levelno >= logging.WARNING else line


def _prune_hourly(reports: Reports, problems: Problems, every: float = 3600) -> None:
    """Deletes the Run Reports and Problem Reports past their days now and each hour after, so
    they go on time on a day none comes."""
    for what, kept in (("reports", reports), ("problem reports", problems)):
        try:
            gone = kept.prune()
            if gone:
                log.info("%s deleted days=%s", what, ",".join(gone))
        except OSError as e:
            log.warning("%s not pruned (%s)", what, e.__class__.__name__)
    timer = threading.Timer(every, _prune_hourly, (reports, problems, every))
    timer.daemon = True
    timer.start()


def main() -> None:
    stderr = logging.StreamHandler(sys.stderr)
    stderr.setFormatter(JournalFormatter("%(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[stderr])
    env = os.environ
    state = Path(env.get("STATE_DIRECTORY", "/var/lib/brief-relay"))
    admin = Bifrost(env.get("BIFROST_URL", "http://127.0.0.1:8080"),
                    env.get("BIFROST_ADMIN_USERNAME", ""), env.get("BIFROST_ADMIN_PASSWORD", ""))
    missing = [v for v in ("BRIEF_SMTP_USERNAME", "BRIEF_SMTP_PASSWORD", "BIFROST_ADMIN_USERNAME",
                           "BIFROST_ADMIN_PASSWORD", "GATEWAY_HOST") if not env.get(v)]
    if missing:
        print(f"brief-relay: {', '.join(missing)} not set (see ops/gateway/README.md)",
              file=sys.stderr)
        sys.exit(EX_CONFIG)
    reports = Reports(state / "reports", state / "report-counts.json")
    problems = Problems(state / "problems", state / "problem-counts.json")
    relay = Relay(
        keys=admin,
        cap=DailyCap(state / "sent.json", limit=DAILY_CAP, on_request_limit=ON_REQUEST_DAILY_CAP),
        mailer=Mailer(env.get("BRIEF_SMTP_HOST", SMTP_HOST),
                      465, env["BRIEF_SMTP_USERNAME"], env["BRIEF_SMTP_PASSWORD"],
                      quota=Quota(state / "quota.json")),
        stop_url=f"https://{env['GATEWAY_HOST']}/brief/stop",
        bindings=Bindings(state / "bindings.json"),
        confirm_url=f"https://{env['GATEWAY_HOST']}/brief/confirm",
        last_sent=LastSent(state / LAST_SENT),
        reports=reports, problems=problems,
        # The key the hosted Agent Connector's service and the sign-up service mail their codes
        # with (#1153, ADR 0067), from the file gateway-setup.sh writes for the three; without it
        # /v1/agents/mail answers 404.
        agents_key=env.get("AGENTS_MAIL_KEY", ""))
    _prune_hourly(reports, problems)
    port = int(env.get("BRIEF_RELAY_PORT", "8081"))
    server = ThreadingHTTPServer(("127.0.0.1", port), handler(relay))
    log.info("brief-relay listening on 127.0.0.1:%d", port)
    server.serve_forever()


TIMESTAMP = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)?", re.ASCII)


def _utc_day(value: Any) -> date | None:
    """The UTC day of an RFC 3339 time as Bifrost writes it (to the nanosecond, in any zone)."""
    m = TIMESTAMP.match(value) if isinstance(value, str) else None
    if m is None:
        return None
    zone = m.group(2) or "Z"
    when = datetime.fromisoformat(m.group(1) + ("+00:00" if zone == "Z" else zone))
    return when.astimezone(UTC).date()


@dataclass
class Use:
    """A key's use in Bifrost's request log: its last model call's day, and what it cost today
    and over the last 30 days."""
    last_call: date | None = None
    today: float = 0.0
    days_30: float = 0.0


class Logged(NamedTuple):
    """One request in Bifrost's request log: its key's id, its UTC day, whether it was taken (not
    refused or failed), and its cost."""
    key_id: str
    day: date
    taken: bool
    cost: float


def request_log(keys: Bifrost, since: date) -> Iterator[Logged]:
    """Each request in Bifrost's request log from the start of UTC day `since`, page by page.
    Nothing else of a request is read, and its text isn't stored (README "What it keeps"). Oldest
    first, so a request logged while it reads is added at the end, not counted twice."""
    start = f"{since.isoformat()}T00:00:00Z"
    offset = 0
    while True:
        page = keys.fetch(f"/api/logs?start_time={start}&sort_by=timestamp&order=asc"
                          f"&limit={LOG_PAGE}&offset={offset}")
        logs = page.get("logs") or []
        for e in logs:
            day = _utc_day(e.get("timestamp"))
            if day is None or day < since:
                continue
            key_id = e.get("virtual_key_id") or (e.get("virtual_key") or {}).get("id") or ""
            yield Logged(str(key_id), day, e.get("status") != "error", float(e.get("cost") or 0))
        offset += len(logs)
        total = (page.get("pagination") or {}).get("total_count")
        # Without a total, an empty page ends it: a page shorter than asked may be Bifrost's limit.
        if not logs or (total is not None and offset >= int(total)):
            return


def _why(e: Exception) -> str:
    """What went wrong with an admin API call, for the maintainer; never a request's body."""
    return f"Bifrost answered {e.code}" if isinstance(e, urllib.error.HTTPError) else str(e)


def _listed(keys: Bifrost) -> list[dict]:
    """Every virtual key, or exits saying why Bifrost's admin API didn't list them."""
    try:
        return list(keys.listed())
    except (OSError, ValueError, TypeError, AttributeError) as e:
        sys.exit(f"couldn't read the Gateway Keys from Bifrost's admin API: {_why(e)}")


def _one_line(text: Any) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in str(text or "")).split())


def _masked(text: str) -> str:
    """`text` with each email in it as <address>, for output that is pasted into a chat (#781)."""
    return IN_TEXT_ADDRESS.sub("<address>", text)


# Who holds a key made on request until a maintainer names it (`admin key name`): only when it
# was made, which `admin reports` doesn't show as a holder.
UNNAMED = re.compile(r"made on request \d{4}-\d\d-\d\d", re.ASCII)


def print_keys(keys: Bifrost, state: Path, today: str, find: str | None = None,
               addresses: bool = False) -> list[str]:
    """`admin keys`: every Gateway Key, one line each, for the maintainers (README "See every
    key"): its name and id, who holds it, what it can do, whether it is on, when it was made and
    last used, and its spend today and over the last 30 days. A key made on request is followed by
    how many addresses are bound to it and how many of them confirmed. Never a key's value.

    Its output is pasted into a chat (#781), so it prints no address: an email in who holds a key
    is printed as <address>. With `addresses` (`admin keys --addresses`, and `admin find`), who
    holds it is printed as it is, and a key made on request is followed by each of its addresses
    and whether it confirmed. With `find` (`admin find`), only the keys whose description (who
    holds it) or bound addresses hold that text, ignoring case. Returns the names of the keys
    printed.

    "Last used" is the later of its last model call in Bifrost's request log (which keeps 90 days)
    and the last Brief the relay sent with it (`LastSent`). Days are UTC days."""
    day = date.fromisoformat(today)
    try:
        bound = json.loads((state / "bindings.json").read_text(encoding="utf-8")).get("keys") or {}
    except FileNotFoundError:
        bound = {}  # no key made on request yet
    except (OSError, ValueError, AttributeError) as e:
        print(f"couldn't read {state / 'bindings.json'} ({type(e).__name__}): the addresses "
              "bound to keys made on request are left out", file=sys.stderr)
        bound = {}
    sent = LastSent(state / LAST_SENT).read()
    listed = _listed(keys)
    use: dict[str, Use] | None = {}
    try:
        for r in request_log(keys, day - timedelta(days=LOG_DAYS)):
            u = use.setdefault(r.key_id, Use())
            if r.taken and (u.last_call is None or r.day > u.last_call):
                u.last_call = r.day
            if r.day == day:
                u.today += r.cost
            if r.day > day - timedelta(days=30):
                u.days_30 += r.cost
    except (OSError, ValueError, TypeError, AttributeError) as e:
        print(f"couldn't read Bifrost's request log ({_why(e)}): last use and spend are ?",
              file=sys.stderr)
        use = None
    want = (find or "").strip().lower()
    printed = []
    for k in listed:
        key_id = str(k.get("id"))
        entry = bound.get(key_id)
        if find is not None and not _holds(k, entry, want):
            continue
        # What a key can do is what Bifrost holds for it, not its name: with a provider it
        # writes the Brief too (README "Create a Gateway Key"), without one it only sends.
        kind = "writes+sends" if k.get("provider_configs") else "sends only"
        on = "on" if k.get("is_active") is True else "off"
        holder = _one_line(k.get("description"))
        if not addresses:
            holder = _masked(holder)
        made = _utc_day(k.get("created_at")) or (entry or {}).get("made") or "-"
        budgets = k.get("budgets") or ([k["budget"]] if k.get("budget") else [])
        limit = "".join(f" of ${b['max_limit']:.2f}" for b in budgets[:1]
                        if isinstance(b.get("max_limit"), (int, float)))
        if use is None:
            last, spend = "?", f"today ?{limit}  30 days ?"
        else:
            u = use.get(key_id) or Use()
            dates = [d for d in (u.last_call and u.last_call.isoformat(), sent.get(key_id)) if d]
            last = max(dates) if dates else "never"
            spend = f"today ${u.today:.2f}{limit}  30 days ${u.days_30:.2f}"
        print(f"{k.get('name') or key_id}  id={key_id}  {holder + '  ' if holder else ''}{kind}  "
              f"{on}  made {made}  last used {last}  {spend}")
        printed.append(str(k.get("name") or key_id))
        recipients = (entry or {}).get("recipients", [])
        if not addresses:
            if entry is not None:
                n = len(recipients)
                print(f"  {n} address{'' if n == 1 else 'es'}, "
                      f"{sum(1 for r in recipients if r['confirmed'])} confirmed")
            continue
        for r in recipients:
            print(f"  {r['address']} ({r['language']}): "
                  f"{'confirmed ' + r['confirmed'] if r['confirmed'] else 'not confirmed'}")
    return printed


def _holds(key: dict, entry: dict | None, want: str) -> bool:
    """Whether `want`, lowercased, is in the key's description or an address bound to it."""
    texts = [_one_line(key.get("description")),
             *(str(r.get("address") or "") for r in (entry or {}).get("recipients", [])
               if isinstance(r, dict))]
    return bool(want) and any(want in t.lower() for t in texts)


def print_cost(keys: Bifrost, today: str) -> None:
    """`admin cost`: this UTC month's spend per Gateway Key and in all, from Bifrost's request log,
    for the maintainers (README "Check spend"). A key since deleted is shown by its id, so the
    total is the log's. What is billed is the Anthropic Console's figure, which it says."""
    first = date.fromisoformat(today).replace(day=1)
    listed = _listed(keys)
    spent: dict[str, float] = {}
    try:
        for r in request_log(keys, first):
            spent[r.key_id] = spent.get(r.key_id, 0.0) + r.cost
    except (OSError, ValueError, TypeError, AttributeError) as e:
        sys.exit(f"couldn't read Bifrost's request log: {_why(e)}")
    print(f"Spend in {first:%Y-%m} (UTC) by Gateway Key, from Bifrost's request log:")
    names = {str(k.get("id")): k.get("name") or str(k.get("id")) for k in listed}
    for key_id, name in names.items():
        print(f"  {name}  id={key_id}  ${spent.get(key_id, 0.0):.2f}")
    for key_id in sorted(set(spent) - set(names)):
        what = f"id={key_id} (no longer a key)" if key_id else "(no key)"
        print(f"  {what}  ${spent[key_id]:.2f}")
    print(f"  total  ${sum(spent.values()):.2f}")
    print("These are Bifrost's own figures. What is billed is the Anthropic Console's, for the "
          "gateway's workspace, which also enforces its monthly limit.")


# A Household whose last Run Report came longer ago than this is marked by `admin reports`: its
# evening run didn't report, so its computer was off, asleep or signed out, or the job never
# started (ADR 0048).
REPORT_STALE = timedelta(days=1)
# A Linked Device's Source whose result says it was without a connection longer than this is marked
# by `admin reports` beside its count, and two such reports in a row by the nightly check (#1130).
# A laptop asleep overnight stays under it.
NOT_CONNECTED_MARKED = timedelta(hours=24)
# The zone `admin reports` gives times in: the Households' and the maintainers'.
REPORT_ZONE = "Europe/Helsinki"


@dataclass
class Kept:
    """A Run Report as the relay kept it: when it came, and the report."""
    received: datetime
    report: dict


def kept_reports(root: Path) -> dict[str, list[Kept]]:
    """Every Run Report kept under `root` (`Reports`), by what it is kept under (`key-<id>` or
    `id-<id>`), oldest run first. A line that isn't a report REPORT_FIELDS allows is skipped, so
    nothing else in the files can be printed."""
    kept: dict[str, list[Kept]] = {}
    try:
        days = sorted(root.iterdir())
    except FileNotFoundError:
        return {}
    for d in days:
        try:
            date.fromisoformat(d.name)
        except ValueError:
            continue
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.jsonl")):
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    entry = json.loads(line)
                    received = datetime.fromisoformat(entry["received"])
                    report = entry["report"]
                except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                    continue
                if received.tzinfo is not None and report_ok(report):
                    kept.setdefault(f.stem, []).append(Kept(received, report))
    for runs in kept.values():
        runs.sort(key=lambda k: (_ran_at(k), k.received))
    return kept


def _ran_at(k: Kept) -> datetime:
    """When the run ended, as its report says (report_ok checked it has a zone)."""
    return datetime.fromisoformat(k.report["at"]).astimezone(UTC)


class Named(NamedTuple):
    """How `admin reports` names a Household: `name`, its Gateway Key's name, which `admin
    reports KEY-OR-ID` finds it by, and `label`, what it prints."""
    name: str
    label: str


def _report_names(keys: Bifrost, kept: dict[str, list[Kept]],
                  holders: bool = False) -> dict[str, Named]:
    """The name `admin reports` gives each Household it holds reports of: its Gateway Key's name,
    as `admin keys` prints it, with its id when another key has that name too, and with
    `holders` who holds the key after it (#1082), any address in it as <address>; a key since
    deleted by its id; one without a key by its report id. A key made on request no maintainer
    named yet (`admin key name`) has no holder shown."""
    try:
        listed = list(keys.listed())
    except (OSError, ValueError, TypeError, AttributeError) as e:
        print(f"couldn't read the Gateway Keys from Bifrost's admin API ({_why(e)}): Households "
              "with a key are named by its id", file=sys.stderr)
        listed = None
    named = {_who("key", str(k.get("id"))): (_one_line(k.get("name") or k.get("id")),
                                            _one_line(k.get("id")),
                                            _one_line(k.get("description")))
             for k in listed or ()}
    taken = [name for name, _, _ in named.values()]
    names = {}
    for who in kept:
        kind, _, value = who.partition("-")
        if who in named:
            name, key_id, holder = named[who]
            label = name if taken.count(name) == 1 else f"{name} (id={key_id})"
            if holders and holder and not UNNAMED.fullmatch(holder):
                label += f" ({_masked(holder)})"
            names[who] = Named(name, label)
        elif kind == "id":
            names[who] = Named(f"id={value}", f"id={value}")
        else:
            label = f"key-id={value}" + ("" if listed is None else " (no longer a key)")
            names[who] = Named(label, label)
    return names


def _report_text(r: dict) -> tuple[list[str], list[str]]:
    """What a line says of a run, in two parts for the detail's own fields to go between: its
    version, system and exit; then the Brief and any failure."""
    system = " ".join(str(r[k]) for k in ("system", "system_version") if k in r)
    brief = r.get("brief")
    if not brief:
        brief_text = "brief -"
    elif "cause" in brief:
        brief_text = f"brief {brief['outcome']}={brief['cause']}"
    else:
        brief_text = f"brief {brief['outcome']}"
    failed = [f"{name}={result['failed']}{_not_connected_suffix(result)}"
              for name, result in (r.get("sources") or {}).items() if "failed" in result]
    ai = r.get("ai")
    if ai and ai["result"] != "ok":
        failed.append(f"ai={ai['result']}")
    failed += [f"cause={c}" for c in r.get("causes") or ()
               if not any(f.endswith(f"={c}") for f in failed)]
    exc = r.get("exception")
    outcome = [brief_text]
    if failed:
        outcome.append("failed: " + ", ".join(failed))
    if exc:
        outcome.append(f"exception {exc['type']}" + (f" at {exc['at']}" if "at" in exc else ""))
    if r.get("update", "none") != "none":  # how the program's last update went (ADR 0047)
        outcome.append(f"update {r['update']}")
    return [r.get("version", "?"), system or "?", f"exit {r['exit']}"], outcome


def not_connected_long(result: dict) -> bool:
    """Whether a Source's result says its Linked Device was without a connection over
    NOT_CONNECTED_MARKED (#1130)."""
    hours = result.get(REPORT_NOT_CONNECTED_HOURS)
    return _r_whole(hours) and timedelta(hours=hours) > NOT_CONNECTED_MARKED


def _not_connected_suffix(result: dict) -> str:
    """What a line adds after a Source's count or failure when its Linked Device was without a
    connection over NOT_CONNECTED_MARKED, else nothing."""
    if not not_connected_long(result):
        return ""
    return f" (not connected {_ago(timedelta(hours=result[REPORT_NOT_CONNECTED_HOURS]))})"


def _read_text(r: dict, marked_only: bool = False) -> list[str]:
    """Each Source that read, as `name=count`, any long time without a connection after it; with
    `marked_only`, only those with one."""
    return [f"{name}={result['read']}{_not_connected_suffix(result)}"
            for name, result in (r.get("sources") or {}).items()
            if "read" in result and (not marked_only or not_connected_long(result))]


def not_connected_households(keys: Bifrost, state: Path) -> list[str]:
    """The nightly check's (#1130): each Household whose last two Run Reports both say a Linked
    Device was without a connection over NOT_CONNECTED_MARKED, by the label `admin reports` gives
    it, sorted. Two runs in a row, so one evening after a long sleep isn't one: a run's report
    kept twice, as one sent again after its answer was lost, counts once. Bifrost is asked for the
    keys' names only when there is such a Household."""
    def marked(k: Kept) -> bool:
        return any(not_connected_long(result) for result in (k.report.get("sources") or {}).values())

    def last_two(runs: list[Kept]) -> list[Kept]:
        by_run = {k.report["at"]: k for k in runs}  # oldest first, so the later copy stays
        return list(by_run.values())[-2:]
    kept = {who: runs for who, runs in kept_reports(state / "reports").items()
            if len(two := last_two(runs)) == 2 and all(marked(k) for k in two)}
    if not kept:
        return []
    named = _report_names(keys, kept, holders=True)
    return sorted(named[who].label for who in kept)


def _run_failed(r: dict) -> bool:
    return r["exit"] != 0 or (r.get("brief") or {}).get("outcome") == "failed"


def _ago(delta: timedelta) -> str:
    hours = int(delta.total_seconds() // 3600)
    return f"{hours} h" if hours < 48 else f"{hours // 24} days"


def print_reports(keys: Bifrost, state: Path, now: datetime, which: str | None = None) -> None:
    """`admin reports [KEY-OR-ID]`: the Households' Run Reports (ADR 0048, #924), for the
    maintainers. Without `which`, each Household that reported in the last REPORT_DAYS days, one
    line each: its last run's time, version, system, exit, a Linked Device's count when it was
    without a connection over NOT_CONNECTED_MARKED (#1130), the Brief's outcome, any Source or AI
    failure by key and how the last update went unless that is none, marked ⚠️ and listed first
    when its last report came over REPORT_STALE ago, else ❌ when that run failed, else ✅. With `which`, a Gateway Key's name or id or a report's
    id, that Household's runs, one line each, oldest first.

    A Household with a key is named by the key's name and who holds it (`_report_names`, #1082).
    It prints only a report's fixed words and numbers (report_ok), a key's name and who holds it
    with any address in it as <address>, never a key's value or an address, so its output can be
    pasted back as it is."""
    zone = ZoneInfo(REPORT_ZONE)
    kept = kept_reports(state / "reports")
    named = _report_names(keys, kept, holders=True)
    names = {who: n.label for who, n in named.items()}

    def local(when: datetime) -> str:
        return when.astimezone(zone).strftime("%Y-%m-%d %H:%M")

    if which is None:
        if not kept:
            print(f"No Run Report kept: no Household has sent one in the last {REPORT_DAYS} days.")
            return
        rows = []
        for who, runs in kept.items():
            # The report that came last, as staleness is counted from it, not the computer's clock.
            last = max(runs, key=lambda k: k.received)
            last_came = last.received
            stale = now - last_came > REPORT_STALE
            mark = "⚠️" if stale else "❌" if _run_failed(last.report) else "✅"
            came = f"  no report for {_ago(now - last_came)}" if stale else ""
            run, outcome = _report_text(last.report)
            rows.append((not stale, names[who], f"{mark} {names[who]}  last {local(_ran_at(last))}"
                         f"{came}  " + "  ".join(
                             [*run, *_read_text(last.report, marked_only=True), *outcome])))
        print(f"Each Household's last Run Report (times in {REPORT_ZONE}); ⚠️ none came in the "
              "last day:")
        for _, _, row in sorted(rows):
            print(row)
        return
    found = [who for who, n in named.items() if n.name == which] or \
        [who for who in (_who("key", which), _who("id", which)) if who in kept]
    if len(found) > 1:
        sys.exit(f"{len(found)} Households' Gateway Keys are named {which}: give one's id")
    runs = kept.get(found[0]) if found else None
    if not runs:
        sys.exit(f"no Run Report kept for {which} in the last {REPORT_DAYS} days (sudo admin "
                 "reports lists the Households that sent one)")
    print(f"{names[found[0]]}: {len(runs)} Run Report{'' if len(runs) == 1 else 's'} in the last "
          f"{REPORT_DAYS} days (times in {REPORT_ZONE}):")
    for k in runs:
        r = k.report
        read = _read_text(r)
        ai = r.get("ai")
        extra = [r.get("started", "?"),
                 *(f"{r[f]} {unit}" for f, unit in (("seconds", "s"), ("peak_mb", "MB")) if f in r),
                 *([f"ai {ai['backend']} {ai['result']}"] if ai else []),
                 *(["read " + ", ".join(read)] if read else [])]
        run, outcome = _report_text(r)
        print("  ".join([local(_ran_at(k)), *run, *extra, *outcome]))


@dataclass
class KeptProblem:
    """A Problem Report as the relay kept it."""
    id: str
    received: datetime
    who: str
    problem: dict


def kept_problems(root: Path) -> list[KeptProblem]:
    """Every Problem Report kept under `root` (`Problems`), the oldest first. A file that isn't one
    the relay kept is skipped."""
    kept = []
    try:
        days = sorted(root.iterdir())
    except FileNotFoundError:
        return []
    for d in days:
        try:
            date.fromisoformat(d.name)
        except ValueError:
            continue
        if not d.is_dir():
            continue
        for f in d.glob("p-*.json"):
            try:
                entry = json.loads(f.read_text(encoding="utf-8", errors="replace"))
                received = datetime.fromisoformat(entry["received"])
                pid, who, problem = entry["id"], entry["from"], entry["problem"]
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                continue
            if (received.tzinfo is not None and isinstance(pid, str) and PROBLEM_ID.fullmatch(pid)
                    and isinstance(who, str) and problem_ok(problem)):
                kept.append(KeptProblem(pid, received, who, problem))
    return sorted(kept, key=lambda p: (p.received, p.id))


def _printable(text: str) -> str:
    """`text` with anything a terminal would act on, such as an escape sequence, as a space."""
    return "".join(c if c.isprintable() else " " for c in text)


def print_problems(keys: Bifrost, state: Path, which: str | None = None) -> None:
    """`admin problems [ID]`: the Problem Reports parents sent from Parent Recap Check (#925), for
    the maintainers. Without `which`, each one kept, one line each, the oldest first: its id, when
    it came, whom from (as `admin reports` names a Household), the version and system, how many of
    doctor's checks failed, and whether the parent wrote a line; none of its words. With `which`,
    an id, that one whole: the parent's line, doctor's output and the log lines. Those are free
    text a parent read and chose to send, which can hold addresses and names: read it on the
    server, never paste it."""
    zone = ZoneInfo(REPORT_ZONE)
    kept = kept_problems(state / "problems")
    names = {who: n.label for who, n in _report_names(keys, {p.who: [] for p in kept}).items()}

    def local(when: datetime) -> str:
        return when.astimezone(zone).strftime("%Y-%m-%d %H:%M")

    def about(p: KeptProblem) -> str:
        r = p.problem
        system = " ".join(str(r[k]) for k in ("system", "system_version") if k in r)
        return f"{local(p.received)}  {names[p.who]}  {r['version']}  {system}"

    if which is None:
        if not kept:
            print(f"No Problem Report kept: none was sent in the last {REPORT_DAYS} days.")
            return
        print(f"The Problem Reports of the last {REPORT_DAYS} days (times in {REPORT_ZONE}); "
              "sudo admin problems ID shows one, to read on the server only:")
        for p in kept:
            failed = sum(1 for line in p.problem["doctor"].splitlines() if line.startswith("❌"))
            note = "a line from the parent" if p.problem.get("note") else "no line from the parent"
            print(f"{p.id}  {about(p)}  {failed} check{'' if failed == 1 else 's'} failed  {note}")
        return
    found = [p for p in kept if p.id == which]
    if not found:
        sys.exit(f"no Problem Report {which} kept in the last {REPORT_DAYS} days (sudo admin "
                 "problems lists them)")
    p = found[0]
    print(f"Problem Report {p.id}: {about(p)} (time in {REPORT_ZONE})")
    print("Free text a parent chose to send: read it here, never paste it.")
    print(f"\nWhat went wrong, in their words: {_one_line(p.problem.get('note')) or '(nothing)'}")
    print("\ndoctor:")
    for line in p.problem["doctor"].splitlines():
        print(f"  {_printable(line)}")
    for name in PROBLEM_LOGS:
        lines = (p.problem.get("logs") or {}).get(name)
        if lines is None:
            continue
        print(f"\nThe last lines of the {name} log:" if lines else f"\nThe {name} log: no lines")
        for line in lines:
            print(f"  {_printable(line)}")



def new_key(keys: Bifrost, args: list[str], today: str,
            ask: Callable[[str], str] | None = None) -> None:
    """`admin key new <label> "<who holds it>" [--send-only]`: makes a Gateway Key for a
    Household on its own computer and prints its name and value, for the maintainers (README
    "Create a Gateway Key"). Exits with Bifrost's reply when no key was made.

    It asks for the holder's email on the terminal (`ask`), never on the command line, which sudo
    writes to the journal; Enter, or no terminal to ask on, skips it. The email is kept only in
    the key's description, after who holds it, so `admin find` finds the key by it (#758)."""
    parser = argparse.ArgumentParser(prog="sudo admin key new")
    parser.add_argument("label", help="a neutral label, such as pilot-a; it goes into the logs")
    parser.add_argument("holder", help="who holds the key; only the admin API shows it")
    parser.add_argument("--send-only", action="store_true",
                        help="a key that only sends the Brief, for a Household's own Claude Code "
                             "or Codex")
    a = parser.parse_args(args)
    if not LABEL.fullmatch(a.label):
        parser.error("the label is up to 40 lowercase letters, digits and dashes, such as pilot-a")
    holder = a.holder.strip()
    if not holder or not holder.isprintable():
        parser.error("say who holds the key, on one line")
    email = _holder_email(ask)
    if email:
        holder = f"{holder}, {email}"
    if a.send_only:
        body = {"name": f"send-{a.label}",
                "description": f"{holder}, own Claude Code or Codex, {today}", "is_active": True}
    else:
        body = {"name": f"ai-{a.label}", "description": f"{holder}, gateway AI, {today}",
                "is_active": True, **AI_KEY}
    try:
        reply = keys.fetch("/api/governance/virtual-keys", body)
    except urllib.error.HTTPError as e:
        sys.exit(f"no key made: Bifrost answered {e.code}: "
                 f"{e.read().decode('utf-8', errors='replace').strip()}")
    except (OSError, ValueError) as e:
        sys.exit(f"no key made: Bifrost's admin API: {e}")
    k = reply.get("virtual_key") if isinstance(reply, dict) else None
    value = k.get("value") if isinstance(k, dict) else None
    if not isinstance(value, str) or not value:
        sys.exit(f"no key made: Bifrost answered {json.dumps(reply)}")
    print(f"{k.get('name') or body['name']}  {value}")


def _holder_email(ask: Callable[[str], str] | None) -> str | None:
    """The holder's email, asked for until it is a plain name@domain or Enter skips it; None
    without a terminal to ask on."""
    if ask is None:
        if not sys.stdin.isatty():
            return None

        def ask(prompt: str) -> str:
            # On stderr: stdout carries the key's value, and may be sent to a file.
            print(prompt, end="", file=sys.stderr, flush=True)
            return input()
    while True:
        try:
            answer = ask("The holder's email, so admin find finds the key by it "
                         "(Enter skips): ").strip()
        except EOFError:
            return None
        if not answer:
            return None
        if ADDRESS.fullmatch(answer):
            return answer
        print("that isn't a plain name@domain address; try again, or Enter to skip",
              file=sys.stderr)


def _one_key(keys: Bifrost, ref: str) -> dict:
    """The one Gateway Key with id or name `ref`, or exits saying why nothing changed: Bifrost
    didn't list the keys, no key is so, or two keys share that name (with their ids)."""
    try:
        listed = list(keys.listed())
    except urllib.error.HTTPError as e:
        sys.exit(f"nothing changed: Bifrost answered {e.code} to the key list")
    except (OSError, ValueError) as e:
        sys.exit(f"nothing changed: Bifrost's admin API: {e}")
    found = [k for k in listed if str(k.get("id")) == ref] or \
            [k for k in listed if k.get("name") == ref]
    if not found:
        sys.exit(f"no Gateway Key is named {ref} or has that id; nothing changed "
                 "(sudo admin keys lists them)")
    if len(found) > 1:
        ids = ", ".join(str(k.get("id")) for k in found)
        sys.exit(f"{len(found)} Gateway Keys are named {ref}: give one's id ({ids}); "
                 "nothing changed")
    return found[0]


def switch_key(keys: Bifrost, ref: str, on: bool) -> None:
    """`admin key off|on <name or id>`: turns one Gateway Key off or back on, on Bifrost's admin
    API, and says what it changed (README "Runbook"). A key off gets 401 from the relay and is
    refused by Bifrost, so it can neither write nor send the Brief. An unknown key, or a name two
    keys share, is refused and nothing is changed. Never a key's value."""
    state = "on" if on else "off"
    k = _one_key(keys, ref)
    name = f"{k.get('name') or k.get('id')} (id={k.get('id')})"
    if (k.get("is_active") is True) == on:
        print(f"{name} was already {state}; nothing changed")
        return
    try:
        keys.fetch(f"/api/governance/virtual-keys/{k.get('id')}", {"is_active": on},
                   method="PUT")
    except urllib.error.HTTPError as e:
        sys.exit(f"nothing changed: Bifrost answered {e.code} to turning {name} {state}")
    except (OSError, ValueError) as e:
        sys.exit(f"Bifrost's admin API: {e}; run sudo admin keys to see whether {name} is "
                 f"{state}")
    print(f"{name} is now {state}" +
          ("" if on else ": it can neither write nor send the Brief"))


def name_key(keys: Bifrost, ref: str, holder: str) -> None:
    """`admin key name <name or id> "<who holds it>"` (#1082): sets who holds one Gateway Key, its
    description on Bifrost's admin API, which `admin keys` and `admin reports` show, and says what
    it changed, with any address in it as <address> so the line can be pasted. Mostly for a key
    made on request, whose description says only when it was made. An unknown key, or a name two
    keys share, is refused and nothing is changed. Never a key's value."""
    if not holder.strip() or not holder.isprintable():
        sys.exit("say who holds the key, on one line; nothing changed")
    holder = _one_line(holder)
    k = _one_key(keys, ref)
    name = f"{k.get('name') or k.get('id')} (id={k.get('id')})"
    was = _one_line(k.get("description"))
    if was == holder:
        print(f"{name} was already held by {_masked(holder)}; nothing changed")
        return
    try:
        keys.fetch(f"/api/governance/virtual-keys/{k.get('id')}", {"description": holder},
                   method="PUT")
    except urllib.error.HTTPError as e:
        sys.exit(f"nothing changed: Bifrost answered {e.code} to naming who holds {name}")
    except (OSError, ValueError) as e:
        sys.exit(f"Bifrost's admin API: {e}; run sudo admin keys to see who holds {name}")
    print(f"{name} is now held by {_masked(holder)}" +
          (f" (was: {_masked(was)})" if was else ""))


if __name__ == "__main__":
    main()
