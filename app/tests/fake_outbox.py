"""Where the Brief goes out: the email it is sent as by the gateway's Brief relay (ADR 0028, ADR
0032), with the send-only keys it makes on request and the Recipients who confirmed (ADR 0033), or
by Gmail's SMTP server (ADR 0034), iMessage, and the Google Calendar API. Each records what it is given, or fails as the test says."""
from __future__ import annotations

import base64
import copy
import email
import email.policy
import json
import smtplib
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

import pytest
import requests

from fake_model import _response
from family_brief import gateway as api
from family_brief.actions import calendar as calendar_action


@dataclass
class SentEmail:
    subject: str
    text: str
    html: str | None
    to: list[str]
    attachments: list[tuple[str, bytes, str]]
    via: str = "gateway"          # or "gmail", the Household's own (ADR 0034)
    from_addr: str | None = None  # the Gmail it went from; the gateway's relay picks its own

    def attachment(self, suffix: str) -> tuple[str, bytes, str] | None:
        return next((a for a in self.attachments if a[0].endswith(suffix)), None)

    def calendar(self) -> bytes | None:
        """Every .ics on the mail, one after another (one per event, #1034), or None."""
        files = [a[1] for a in self.attachments if a[0].endswith(".ics")]
        return b"".join(files) if files else None


@dataclass
class Report:
    """A Run Report the gateway took: the headers it came with and its bytes."""
    headers: dict[str, str]
    raw: bytes

    def json(self) -> dict[str, Any]:
        return json.loads(self.raw)


@dataclass
class FakeCalendarService:
    """Stands in for googleapiclient's Calendar v3 service: events().list/insert/patch/delete(...).execute()."""
    existing: list[dict] = field(default_factory=list)
    inserted: list[dict] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    error: Exception | None = None
    fail_after: int = 0  # inserts that succeed before `error` is raised
    delete_error: Exception | None = None

    def events(self) -> "FakeCalendarService":
        return self

    def list(self, **kw: Any) -> "_Call":
        """The events matching `privateExtendedProperty`, or with none given the existing ones, in the
        window `timeMin`–`timeMax` when given (as Google's: ending after the one, starting before the
        other)."""
        def in_window(e: dict) -> bool:
            def at(when: dict) -> datetime:
                if "dateTime" in when:
                    return datetime.fromisoformat(when["dateTime"])
                return datetime.fromisoformat(when["date"]).replace(tzinfo=ZoneInfo("Europe/Helsinki"))
            return (("timeMin" not in kw or at(e["end"]) > datetime.fromisoformat(kw["timeMin"]))
                    and ("timeMax" not in kw or at(e["start"]) < datetime.fromisoformat(kw["timeMax"])))

        def run() -> dict:
            if "privateExtendedProperty" in kw:
                key, value = kw["privateExtendedProperty"].split("=", 1)
                events = [e for e in [*self.existing, *self.inserted]
                          if e.get("extendedProperties", {}).get("private", {}).get(key) == value]
            else:
                events = self.existing
            return {"items": [e for e in events if in_window(e)]}
        return _Call(run)

    def patch(self, calendarId: str, eventId: str, body: dict, sendUpdates: str) -> "_Call":
        """Changes the fields `body` gives of the event `eventId`, inserted or existing, as Google's
        patch does: into a field that is an object, `body`'s object is merged, and null clears."""
        def merge(into: dict, change: dict) -> None:
            for key, value in change.items():
                if value is None:
                    into.pop(key, None)
                elif isinstance(value, dict) and isinstance(into.get(key), dict):
                    merge(into[key], value)
                else:
                    into[key] = value

        def run() -> dict:
            ev = next((e for e in [*self.inserted, *self.existing] if e["id"] == eventId), None)
            if ev is None:
                raise RuntimeError(f"<HttpError 404 \"Not Found\": {eventId}>")
            merge(ev, body)
            return ev
        return _Call(run)

    def get(self, calendarId: str, eventId: str) -> "_Call":
        """The event `eventId`, inserted or existing."""
        def run() -> dict:
            ev = next((e for e in [*self.inserted, *self.existing] if e["id"] == eventId), None)
            if ev is None:
                raise RuntimeError(f"<HttpError 404 \"Not Found\": {eventId}>")
            return copy.deepcopy(ev)
        return _Call(run)

    def delete(self, calendarId: str, eventId: str, sendUpdates: str) -> "_Call":
        """Removes the event `eventId`, inserted or existing. `delete_error` fails every delete."""
        def run() -> dict:
            if self.delete_error is not None:
                raise self.delete_error
            for events in (self.inserted, self.existing):
                if any(e["id"] == eventId for e in events):
                    events[:] = [e for e in events if e["id"] != eventId]
                    self.deleted.append(eventId)
                    return {}
            raise RuntimeError(f"<HttpError 410 \"Resource has been deleted\": {eventId}>")
        return _Call(run)

    def insert(self, calendarId: str, body: dict, sendUpdates: str) -> "_Call":
        def run() -> dict:
            if self.error and len(self.inserted) >= self.fail_after:
                raise self.error
            ev = {**body, "id": f"gev{len(self.inserted) + 1}",
                  "htmlLink": f"https://calendar.google.com/event?eid=gev{len(self.inserted) + 1}"}
            self.inserted.append(ev)
            return ev
        return _Call(run)


class _Smtp:
    """One connection to Gmail's SMTP server, as smtplib.SMTP_SSL's methods answer."""

    def __init__(self, outbox: FakeOutbox, address: tuple[str, int]) -> None:
        assert address == ("smtp.gmail.com", 465), address
        self.outbox = outbox

    def __enter__(self) -> _Smtp:
        return self

    def __exit__(self, *_a: Any) -> None:
        pass

    def close(self) -> None:
        pass

    def login(self, _user: str, password: str) -> None:
        self.outbox.gmail_logins += 1
        if self.outbox.email_error:
            raise self.outbox.email_error
        if self.outbox.gmail_password is not None and password != self.outbox.gmail_password:
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")

    def sendmail(self, from_addr: str, to: list[str], raw: str) -> dict:
        self.outbox.gmail_received(from_addr, to, raw)
        return {}


@dataclass
class _Call:
    fn: Callable[[], dict]

    def execute(self) -> dict:
        return self.fn()


class FakeOutbox:
    """The email sent (`sent`), the iMessages (`imessages`: recipient and text) and the Google
    Calendar (`calendar`), which the family authorizes in `home` (authorize_google_calendar).
    The gateway's relay records the Gateway Key each request had (`relay_keys`) and answers
    `relay_answer`, a status and JSON body, after taking the email when that is 200 (doctor's
    empty request then gets the 400 a known key gets).

    It also makes send-only keys on request (ADR 0033) as ops/gateway/brief_relay.py does: each
    request's Recipients are in `key_requests`, the keys made in `made_keys` with the addresses
    bound to each, and the confirmation emails in `confirmations` (address, language). An
    address is confirmed by `confirm(address)`; until then a made key sends only to the others,
    and to none 403. `key_answer`, when set, is the status and body the key request gets
    instead, or an exception it raises. Any other key, such as the harness's, was made by hand:
    it isn't bound and sends to anyone.

    Gmail's SMTP server sends what a Household that sends from its own Gmail hands it (ADR
    0034), into `sent` too, `via` "gmail": it takes any App Password, or only `gmail_password`
    when that is set, as a revoked one is refused. `gmail_logins` counts its sign-ins.

    The gateway takes each Run Report (ADR 0048) into `reports`, with the headers it came with,
    and answers `report_answer`: a status, or an exception it raises; a key in `revoked_keys`
    gets 401. A Problem Report (#925) goes into `problems` the same way, answered with
    `problem_answer`."""

    def __init__(self, home: Path, mp: pytest.MonkeyPatch) -> None:
        self.sent: list[SentEmail] = []
        self.email_error: Exception | None = None
        self.relay_keys: list[str] = []
        self.relay_answer: tuple[int, dict[str, Any]] = (200, {"sent": 1, "refused": 0})
        self.imessages: list[tuple[str, str]] = []  # (recipient, text) actually sent
        self.imessage_error: str | None = None      # stderr of a failing osascript
        self.calendar = FakeCalendarService()
        self.key_requests: list[list[dict[str, str]]] = []
        self.made_keys: dict[str, list[dict[str, str]]] = {}
        self.confirmed: set[str] = set()
        self.confirmations: list[tuple[str, str]] = []
        self.binds: list[dict[str, Any]] = []
        self.key_answer: tuple[int, dict[str, Any]] | Exception | None = None
        self.gmail_password: str | None = None
        self.gmail_logins = 0
        self.reports: list[Report] = []
        self.report_answer: int | Exception = 200
        self.revoked_keys: set[str] = set()
        self.problems: list[Report] = []
        self.problem_answer: int | Exception = 200
        mp.setattr(smtplib, "SMTP_SSL", lambda host, port, timeout=None: _Smtp(self, (host, port)))
        mp.setattr(api, "post_brief", self._relay)
        mp.setattr(api, "post_report", self._take_report)
        mp.setattr(api, "post_problem", self._take_problem)
        real_post = api._post
        mp.setattr(api, "_post", lambda url, path, body, timeout, headers:
                   self._key_desk(path, body, headers) if path in ("/v1/brief/key", "/v1/brief/recipients")
                   else real_post(url, path, body, timeout, headers))
        mp.setattr(calendar_action, "TOKEN_PATH", str(home / ".family" / "calendar_token.json"))
        mp.setattr(calendar_action, "_build_service", lambda: self.calendar)

    def _relay(self, url: str, key: str, body: dict[str, Any], timeout: float = 0) -> requests.Response:
        if self.email_error:
            raise self.email_error
        self.relay_keys.append(key)
        status, answer = self.relay_answer
        if status == 200 and not body:  # doctor's check: the relay takes the key, then the empty request is bad
            return _response(400, {"error": "`to` must be a list of addresses"})
        if status == 200 and key in self.made_keys:
            bound = {r["address"] for r in self.made_keys[key]} & self.confirmed
            unconfirmed = [a for a in body["to"] if a.lower() not in bound]
            to = [a for a in body["to"] if a.lower() in bound]
            if not to:
                return _response(403, {"error": "recipient not confirmed", "unconfirmed": unconfirmed})
            if unconfirmed:
                body = {**body, "to": to}
                answer = {"sent": len(to), "refused": 0, "unconfirmed": unconfirmed}
        if status == 200:
            self.sent.append(SentEmail(body["subject"], body["text"], body.get("html"), list(body["to"]),
                                       [(a["filename"], base64.b64decode(a["data"]), a["content_type"])
                                        for a in body.get("attachments", [])]))
        return _response(status, answer)

    def _take_report(self, url: str, headers: dict[str, str], raw: bytes,
                     timeout: float = 0) -> requests.Response:
        if isinstance(self.report_answer, Exception):
            raise self.report_answer
        if headers.get("x-api-key") in self.revoked_keys:
            return _response(401, {"error": "unknown or revoked key"})
        if self.report_answer == 200:
            self.reports.append(Report(dict(headers), raw))
            return _response(200, {"taken": True})
        return _response(self.report_answer, {"error": "not taken"})

    def _take_problem(self, url: str, headers: dict[str, str], raw: bytes,
                      timeout: float = 0) -> requests.Response:
        if isinstance(self.problem_answer, Exception):
            raise self.problem_answer
        if headers.get("x-api-key") in self.revoked_keys:
            return _response(401, {"error": "unknown or revoked key"})
        if self.problem_answer == 200:
            self.problems.append(Report(dict(headers), raw))
            return _response(200, {"taken": True})
        return _response(self.problem_answer, {"error": "not taken"})

    def confirm(self, *addresses: str) -> None:
        """The Recipients press the link in their confirmation email."""
        self.confirmed.update(addresses)

    def _key_desk(self, path: str, body: dict[str, Any], headers: dict[str, str]) -> requests.Response:
        if self.email_error:
            raise self.email_error
        recipients = body["recipients"]
        if path == "/v1/brief/key":
            self.key_requests.append(recipients)
            if isinstance(self.key_answer, Exception):
                raise self.key_answer
            if self.key_answer is not None:
                return _response(*self.key_answer)
            key = f"sk-bf-made-on-request-{len(self.made_keys)}"
            self.made_keys[key] = recipients
            mailed = [r["address"] for r in recipients]
            self.confirmations += [(r["address"], r["language"]) for r in recipients]
            return _response(200, {"key": key, **self._statuses(recipients, mailed)})
        key = headers.get("x-api-key", "")
        self.binds.append({"key": key, **body})
        if key not in self.made_keys:  # made by hand: not bound
            return _response(200, {"recipients": [{"address": r["address"], "confirmed": True}
                                                  for r in recipients], "mailed": []})
        before = {r["address"] for r in self.made_keys[key]}
        self.made_keys[key] = recipients
        waiting = [r for r in recipients if r["address"] not in self.confirmed]
        mail = waiting if body.get("resend") else [r for r in recipients if r["address"] not in before]
        self.confirmations += [(r["address"], r["language"]) for r in mail]
        return _response(200, self._statuses(recipients, [r["address"] for r in mail]))

    def _statuses(self, recipients: list[dict[str, str]], mailed: list[str]) -> dict[str, Any]:
        return {"recipients": [{"address": r["address"], "confirmed": r["address"] in self.confirmed}
                               for r in recipients], "mailed": mailed}

    def gmail_received(self, from_addr: str, to: list[str], raw: str) -> None:
        """Gmail's SMTP server takes a message, parsed back as a mail client reads it."""
        msg = email.message_from_string(raw, policy=email.policy.default)
        body = {p.get_content_type(): p.get_content() for p in msg.walk()
                if p.get_content_maintype() == "text" and not p.get_filename()}
        attachments = [(p.get_filename(), p.get_payload(decode=True), p.get_content_type())
                       for p in msg.walk() if p.get_filename()]
        self.sent.append(SentEmail(str(msg["Subject"]), body.get("text/plain", ""),
                                   body.get("text/html"), list(to), attachments, via="gmail",
                                   from_addr=from_addr))

    def authorize_google_calendar(self) -> None:
        token = Path(calendar_action.TOKEN_PATH)
        token.parent.mkdir(parents=True, exist_ok=True)
        token.write_text("{}")

    def osascript(self, cmd: list[str], prog: str, **_k: Any) -> subprocess.CompletedProcess | None:
        """iMessage through Messages.app, which has no interface of its own (ADR 0020)."""
        if prog != "osascript":
            return None
        if self.imessage_error is not None:
            return subprocess.CompletedProcess(cmd, 1, "", self.imessage_error)
        script = cmd[cmd.index("-e") + 1]
        to = script.split('to buddy "', 1)[1].split('"', 1)[0]
        self.imessages.append((to, script.split('send "', 1)[1].rsplit('" to buddy', 1)[0]))
        return subprocess.CompletedProcess(cmd, 0, "", "")
