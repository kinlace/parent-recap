"""The Eepos Source: the calendar of a music or art school on Eepos, read through its guardian
portal's own JSON API (ADR 0038).

Each school is its own address, `<school>.eepos.fi`, with a session of its own, so a Household
with Kids at two Eepos schools has two Eepos sign-ins. Eepos has no calendar feed for guardians and
no documented API: the portal's AngularJS app signs in with `POST portal/api/auth/login`, a JSON
body of `{username, password}`, and then reads JSON over the session's cookie, every answer
prefixed with Angular's `)]}',` guard. Each query parameter is JSON, so a date goes as
`"2026-11-05"`, quotes and all, as the portal's own script sends it.

The evening run signs in to each with the username in the config and the password in the system's
secret store (`system/secrets`), reads the guardian's students, only their ids and names, and the
calendar of the next LOOKAHEAD_DAYS days: lessons, events such as concerts, and holidays. Each
becomes a calendar event in the Household's time zone, for the Kid its student is, or for the
Household when it names none or several. A cancelled lesson isn't an event: it is a Message that
says what was cancelled and when, for the same Kid or the Household, with an id that is the same
each night, so it is told once (#1214). A moved lesson shows at its new time only.

Nothing else of the students' answer is kept: it also has their addresses, phone numbers, birth
dates and the start of their henkilötunnus, which the collector never reads past the names.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import requests

from ....collectors.base import CalendarEvent, Collected, Message, retry_once_on_timeout, sign_in_failed
from ....system import secrets

if TYPE_CHECKING:
    from ....config import Config, Kid
    from ....state import State
    from .config import EeposSignin

log = logging.getLogger(__name__)

LOOKAHEAD_DAYS = 14
DOMAIN = "eepos.fi"
XSSI_PREFIX = ")]}',"  # Angular's guard, before every JSON answer
TIMEOUT = 30
SIGN_IN = "auth/login"
# The secret a sign-in's password waits under while `setup eepos` checks it, so a password typed
# wrong never takes the place of one that works.
TYPED = "eepos-signin-typed"


class EeposError(Exception):
    """Eepos couldn't be read at one school. The message is short, for the Brief's coverage line:
    it names the school's address and what went wrong, never the username or the password."""


class WrongPassword(EeposError):
    """Eepos refused the username and password. The message has "login failed" in it, which the
    Brief says as a failed login, as of any Source."""


class Changed(EeposError):
    """Eepos answered, but not as its portal did when this was written: its API has moved."""


@dataclass(frozen=True)
class Student:
    """One of the guardian's students on Eepos: its id and names, all that is read of it."""
    id: str
    first_name: str
    last_name: str
    nickname: str

    def names(self) -> list[str]:
        """The names a Kid in the config may be given as: the first name, the nickname, and the
        full name either way round, as Eepos writes it in a lesson's title ("Zhao Harry, Piano")."""
        full = [f"{self.first_name} {self.last_name}", f"{self.last_name} {self.first_name}"] \
            if self.first_name and self.last_name else []
        return [n for n in (self.first_name, self.nickname, *full) if n]

    def called(self) -> str:
        return " ".join(n for n in (self.first_name, self.last_name) if n) or self.nickname or self.id

    def first(self) -> str:
        """The one name the student goes by, as a Kid may be added under it: the first word of
        the first name, else the nickname."""
        return (self.first_name.split() or [self.nickname or self.called()])[0]


def _host(text: str) -> str:
    """The host of an address or a link typed or pasted, or the text itself when it has none."""
    return re.sub(r"^[a-z]+://", "", text.strip().lower()).split("/", 1)[0]


def school_of(text: str) -> str | None:
    """The school's own part of its Eepos address, `emo` for emo.eepos.fi, from that part, the
    address or a link into it; None when it isn't one."""
    host = _host(text)
    school = host[:-len(DOMAIN) - 1] if host.endswith("." + DOMAIN) else host
    return school if re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", school) else None


def is_website(text: str) -> bool:
    """Whether `text` is the address of a site that isn't an Eepos school's, such as the school's
    own website (www.espoonkuvis.fi), given where its Eepos address was asked for (#822)."""
    host = _host(text)
    return (not host.endswith("." + DOMAIN)
            and re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host) is not None)


def address(school: str) -> str:
    return f"{school}.{DOMAIN}"


def secret_name(school: str, username: str) -> str:
    """The name of the secret that holds the password of the sign-in as `username` at `school`.
    A username may be an email address, which no store's name may have."""
    key = f"{school}/{username.strip().casefold()}"
    return "eepos-signin-" + hashlib.sha256(key.encode()).hexdigest()[:16]


def secrets_of(cfg: Config) -> list[str]:
    """The secret store's names of the Household's Eepos passwords, for uninstall."""
    return [secret_name(s.school, s.username) for s in cfg.eepos.signins]


def _json(text: str, what: str, where: str) -> Any:
    """An answer of the portal without its `)]}',` guard, as JSON."""
    text = text.lstrip("\ufeff")
    if text.startswith(XSSI_PREFIX):
        text = text[len(XSSI_PREFIX):]
    try:
        return json.loads(text)
    except ValueError:
        raise Changed(f"{where}'s {what} wasn't JSON") from None


def _login_failed(text: str) -> bool:
    """Whether a sign-in's answer is the portal's `{"error": "loginFailed"}`."""
    try:
        answer = _json(text, "sign-in", "")
    except Changed:
        return False
    return isinstance(answer, dict) and answer.get("error") == "loginFailed"


class Portal:
    """One school's guardian portal, signed in to over a session of its own."""

    def __init__(self, school: str) -> None:
        self.school = school
        self.where = address(school)
        self.api = f"https://{self.where}/portal/api/"
        self.session = requests.Session()
        # As the portal's own script asks.
        self.session.headers.update({"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"})

    def __enter__(self) -> Portal:
        return self

    def __exit__(self, *_a: Any) -> None:
        self.session.close()

    def _call(self, method: str, path: str, what: str, **kwargs: Any) -> Any:
        def call() -> requests.Response:
            return self.session.request(method, self.api + path, timeout=TIMEOUT, **kwargs)
        try:
            r = retry_once_on_timeout(call, (requests.Timeout,), f"Eepos {self.where}")
        except requests.RequestException as e:
            raise EeposError(f"{self.where} didn't answer ({type(e).__name__})") from None
        if path == SIGN_IN and r.status_code == 400 and _login_failed(r.text):
            # What the portal answers a wrong username or password (tried 2026-11-04).
            raise WrongPassword(f"login failed at {self.where}")
        if r.status_code in (401, 403):
            raise EeposError(f"{self.where} signed the session out (HTTP {r.status_code})")
        if r.status_code == 404:
            raise Changed(f"{self.where} has no {what} where it was (HTTP 404)")
        if r.status_code >= 400:
            raise EeposError(f"{self.where} answered HTTP {r.status_code}")
        return _json(r.text, what, self.where)

    def sign_in(self, username: str, password: str) -> None:
        """Signs in as a guardian. Raises WrongPassword when Eepos refuses them."""
        answer = self._call("POST", SIGN_IN, "sign-in",
                            json={"username": username, "password": password})
        if not (isinstance(answer, dict) and answer.get("success") is True):
            raise Changed(f"{self.where}'s sign-in answered in a way it didn't before")

    def students(self) -> list[Student]:
        """The guardian's students, by their ids and names only."""
        answer = self._call("GET", "guardian/students", "list of students")
        if not isinstance(answer, list):
            raise Changed(f"{self.where}'s list of students isn't a list")
        out = []
        for item in answer:
            person = item.get("person") if isinstance(item, dict) else None
            if not isinstance(person, dict) or item.get("id") is None:
                raise Changed(f"{self.where}'s list of students has no names")
            out.append(Student(str(item["id"]), _text(person.get("firstname")),
                               _text(person.get("lastname")), _text(person.get("nickname"))))
        return out

    def calendar(self, start: date, end: date) -> list[dict[str, Any]]:
        """The calendar's entries from `start` to `end`, both days in, as the portal gives them."""
        answer = self._call("GET", "calendar-events/all-by-date-range", "calendar",
                            params={"startDate": json.dumps(start.isoformat()),
                                    "endDate": json.dumps(end.isoformat())})
        if not isinstance(answer, list) or not all(isinstance(e, dict) for e in answer):
            raise Changed(f"{self.where}'s calendar isn't a list of entries")
        return answer


def _text(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def kid_of(student: Student, kids: Iterable[Kid]) -> str | None:
    """The Kid `student` is, by name: one of the Kid's names, aliases or everyday name is one of
    the student's, or the first word of the Kid's name is its first name. None when no Kid, or
    more than one, is."""
    names = {n.casefold() for n in student.names()}
    first = student.first_name.casefold()
    found = [k.name for k in kids
             if names & {t.casefold() for t in k.match_terms()}
             or (first and [w.casefold() for w in k.name.split()[:1]] == [first])]
    return found[0] if len(found) == 1 else None


def kids_of(signin: EeposSignin, students: list[Student], kids: Iterable[Kid]) -> dict[str, str | None]:
    """Each of the sign-in's students, by id, as the Kid it is: the one its `kids` names, else the
    one its name matches."""
    kids = list(kids)
    known = {k.name for k in kids}
    return {s.id: (signin.kids.get(s.id) if signin.kids.get(s.id) in known else kid_of(s, kids))
            for s in students}


def _grouped(entries: list[dict[str, Any]], school: str, kids: Mapping[str, str | None],
             cancelled: bool) -> dict[tuple, tuple[dict[str, Any], set[str | None]]]:
    """The calendar's `entries` that are cancelled, or that aren't, with an entry that comes twice
    (a holiday on both Kids' calendars) as one, each with the Kids its students are (None for a
    student that is no Kid, or for an entry without students). Raises Changed for an entry without
    its day or title."""
    merged: dict[tuple, tuple[dict[str, Any], set[str | None]]] = {}
    for e in entries:
        day, title = e.get("date"), _text(e.get("title"))
        if not isinstance(day, str) or not title:
            raise Changed(f"{address(school)}'s calendar has an entry without its day or title")
        if bool(e.get("isCanceled")) != cancelled:
            continue
        # Not by its id: the same holiday comes once for each student, maybe under an id of each.
        key = (e.get("sourceRefType"), title, day, e.get("startTime"), e.get("endTime"))
        students = {str(r.get("refId")) for r in e.get("relatedRefs") or []
                    if isinstance(r, dict) and r.get("refType") == "student"}
        merged.setdefault(key, (e, set()))[1].update({kids.get(s) for s in students} or {None})
    return merged


# An entry's sourceRefType when it is a holiday, a day of which may be the last one read (#1318).
VACATION = "vacation"


def events(entries: list[dict[str, Any]], school: str, kids: Mapping[str, str | None],
           tz: str, last: date | None = None) -> list[CalendarEvent]:
    """The calendar's `entries` at `school` as calendar events, their times in `tz`: one for each
    entry but cancelled ones (see `cancellations`), an entry that comes twice (a holiday on both
    Kids' calendars) as one. Each goes to the Kid its students are, or to the Household when they
    are none, several, or not one of the Kids. An all-day one on `last`, the last day read, may go
    on past it when it is a vacation or ran the day before too: Eepos gives a holiday one entry a
    day (#1287), and a one-day event is just that day (#1318). Raises Changed for an entry without
    its day or title."""
    merged = _grouped(entries, school, kids, cancelled=False)
    out = [(key[0], _event(school, key, e, whose, ZoneInfo(tz))) for key, (e, whose) in merged.items()]
    if last is None:
        return [e for _, e in out]
    # Alike in what the model's periods (summarize.periods) are alike in, so one that ran the day
    # before is read as one period with that day.
    ran = {(e.title, e.kid, e.location, e.description, e.start.date()) for _, e in out if e.all_day}

    def may_go_on(kind: Any, e: CalendarEvent) -> bool:
        day_before = e.start.date() - timedelta(days=1)
        return e.all_day and e.start.date() >= last and (
            kind == VACATION or (e.title, e.kid, e.location, e.description, day_before) in ran)
    return [replace(e, open_end=True) if may_go_on(kind, e) else e for kind, e in out]


def cancellations(entries: list[dict[str, Any]], school: str, kids: Mapping[str, str | None],
                  tz: str) -> list[tuple[CalendarEvent, Message]]:
    """The calendar's cancelled `entries` at `school`, each as the event it would have been, for
    its time and Kid, and the Message that tells the family it was cancelled. The Message's id is
    the same each night for the same entry, so it is told once; it names the Kid as `events`
    does, or none for the Household. Raises Changed as `events` does."""
    merged = _grouped(entries, school, kids, cancelled=True)
    zone = ZoneInfo(tz)
    out = []
    for key, (e, whose) in merged.items():
        was = _event(school, key, e, whose, zone)
        out.append((was, Message(
            source="eepos", external_id=was.external_id.replace("eepos:", "eepos-cancelled:", 1),
            timestamp=datetime.now(timezone.utc), sender=address(school), subject=f"Cancelled: {was.title}",
            body=_cancelled_text(was), chat_name="cancelled lesson", kid_hint=was.kid,
            metadata={"eepos_school": school, "cancelled": True})))
    return out


def _cancelled_text(was: CalendarEvent) -> str:
    """What the model reads of a cancelled entry, in English: what, which day, from when, where."""
    when = f"{was.start:%A} {was.start.date().isoformat()}" + ("" if was.all_day else f" at {was.start:%H:%M}")
    where = f", in {was.location}" if was.location else ""
    return f"Cancelled at Eepos: {was.title}, {when}{where}."


def _event(school: str, key: tuple, entry: dict[str, Any], whose: set[str | None],
           zone: ZoneInfo) -> CalendarEvent:
    """One calendar entry, as `events` merged it, as a calendar event. One with no start, or
    from midnight to the day's last second, as the holidays come, is all day."""
    kind, title, day, start, end = key
    try:
        on, begins, ends = date.fromisoformat(day), _clock(start), _clock(end)
    except ValueError:
        raise Changed(f"{address(school)}'s calendar has a day or time it didn't have") from None
    all_day = bool(entry.get("isEntireDay")) or begins is None \
        or (begins == time(0) and ends in (None, time(23, 59, 59)))
    starts = datetime.combine(on, time(0) if all_day else begins, zone)
    ends_at = datetime.combine(on, ends, zone) if ends and not all_day else None
    return CalendarEvent(
        source="eepos",
        # The same each night, so the .ics and Google Calendar get it once (calendar.event_hash).
        external_id="eepos:" + hashlib.sha256(f"{school}|{kind}|{title}|{day}|{start}".encode()).hexdigest()[:16],
        title=title, start=starts, end=ends_at if ends_at and ends_at > starts else None,
        location=_text(entry.get("roomName")) or None, description=_text(entry.get("subTitle")),
        kid=whose.pop() if len(whose) == 1 else None, all_day=all_day)


def _clock(v: Any) -> time | None:
    """A time of day as the portal writes it, "15:15:00"; None for none."""
    if v in (None, ""):
        return None
    if not isinstance(v, str):
        raise ValueError(v)
    return time.fromisoformat(v)


def password_of(signin: EeposSignin) -> str:
    """The sign-in's password from the secret store. Raises WrongPassword when there is none."""
    try:
        password = secrets.get(secret_name(signin.school, signin.username))
    except secrets.SecretsError as e:
        raise EeposError(f"the password for {address(signin.school)} couldn't be read from the "
                         f"{secrets.STORE}: {e}") from None
    if not password:
        raise WrongPassword(f"login failed at {address(signin.school)}: no password in the {secrets.STORE}")
    return password


def today(tz: str) -> date:
    """Today in the Household's time zone `tz`, which a hosted server's own clock (UTC) isn't."""
    return datetime.now(ZoneInfo(tz)).date()


def read(cfg: Config, signin: EeposSignin,
         first: date) -> tuple[list[CalendarEvent], list[tuple[CalendarEvent, Message]]]:
    """The events of the sign-in's school from the day `first` to LOOKAHEAD_DAYS on, and its
    cancelled entries as `cancellations` gives them."""
    password = password_of(signin)
    with Portal(signin.school) as portal:
        portal.sign_in(signin.username, password)
        kids = kids_of(signin, portal.students(), cfg.kids)
        last = first + timedelta(days=LOOKAHEAD_DAYS)
        entries = portal.calendar(first, last)
    return (events(entries, signin.school, kids, cfg.timezone, last),
            cancellations(entries, signin.school, kids, cfg.timezone))


def collect(cfg: Config, state: State, kid_terms: list[str]) -> Collected:
    """The coming events of each Eepos sign-in, to add to the calendar, and a Message for each
    lesson it cancelled. The calendar gives every event again each night, so none is marked seen;
    a cancellation is, so it is told once. A sign-in
    that fails while another works is logged by its school, so the Brief says Eepos was partly
    read and where; when none works, Eepos wasn't read, with the first one's reason."""
    now = datetime.now(timezone.utc)
    on = today(cfg.timezone)
    out: list[CalendarEvent] = []
    messages: list[Message] = []
    failed: list[EeposError] = []
    for signin in cfg.eepos.signins:
        try:
            got, cancelled = read(cfg, signin, on)
        except EeposError as e:
            failed.append(e)
            if len(cfg.eepos.signins) > 1:
                log.error("%s", sign_in_failed(address(signin.school), str(e), signin.username))
            continue
        # Earlier today is gone by the evening, as for MyClub.
        got = [e for e in got if e.start >= now - timedelta(hours=6)]
        log.info("Eepos: %d events at %s (next %dd)", len(got), address(signin.school), LOOKAHEAD_DAYS)
        out += got
        # What is over by this evening isn't news; one cancelled for a day to come is.
        new = [m for was, m in cancelled if was.start >= now - timedelta(hours=6)
               and not state.has_seen_message("eepos", m.external_id)]
        for m in new:
            state.mark_message_seen("eepos", m.external_id)
        log.info("Eepos: %d new cancelled lessons at %s", len(new), address(signin.school))
        messages += new
    if failed and len(failed) == len(cfg.eepos.signins):
        raise failed[0]
    return Collected(messages=messages, events=out)
