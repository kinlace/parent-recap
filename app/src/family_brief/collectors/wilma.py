from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator
from zoneinfo import ZoneInfo

from .. import own_node, school_hours, wilma_egress, wilma_hosted
from ..config import KIDS_APART, Config, Kid
from ..state import State
from ..system import secrets
from .base import CalendarEvent, Collected, Message, retry_once_on_timeout, sign_in_failed, unreadable

log = logging.getLogger(__name__)

MAX_BODY_CHARS = 8000
NOT_INSTALLED = "the wilma CLI isn't installed (connect Wilma again: parent-recap setup wilma)"
# Whether a reading of Wilma is in progress (`signed_in`), whose commands share the CLI's session.
_reading: ContextVar[bool] = ContextVar("wilma_reading", default=False)
# The Hosted Household's sign-ins during that reading, whose passwords each command gets in its
# environment (ADR 0061, `wilma_hosted`); None on a family's own computer.
_hosted: ContextVar[wilma_hosted.Reading | None] = ContextVar("wilma_hosted", default=None)


class WilmaError(Exception):
    """A `wilma` command that didn't give JSON back, with why in its message. `code` is the CLI's
    own name for what went wrong, which it gives from 2.0 on, such as login_failed."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code

    @property
    def wrong_password(self) -> bool:
        """Whether Wilma turned the username and password down, and nothing else went wrong. The
        CLI before 2.0 said only "Wilma login failed". Never when Wilma turned the sign-in away
        before checking the password (#856), which the family can only try again later."""
        if wilma_egress.blocked(str(self), self.code):
            return False
        return self.code == "login_failed" or "Wilma login failed" in str(self)


@contextmanager
def signed_in(cfg: Config | None = None) -> Iterator[None]:
    """A reading of Wilma, whose commands carry on with the one Wilma session the CLI keeps beside
    its own config. On a family's own computer it starts by making setup's sign-ins ready for the
    CLI (`setup_wilma.prepare`): one from 0.11 to 0.15 moved into its config, and the passwords into
    the keychain (#849). On a Hosted Household whose sign-ins are in its config, the CLI has no
    profile: each command gets one sign-in in its environment (`wilma_hosted`, ADR 0061). Inside
    another reading, that one."""
    if _reading.get():
        yield
        return
    hosted = wilma_hosted.reading(cfg)
    if hosted is None:
        from .. import setup_wilma  # it reads this module's Kid list, so it is imported only here
        try:
            setup_wilma.prepare()
        except Exception as e:  # noqa: BLE001 - the CLI still reads what its config has
            log.warning("The Wilma sign-ins weren't made ready for the wilma CLI: %s", e)
    token, kept = _reading.set(True), _hosted.set(hosted)
    try:
        yield
    finally:
        _reading.reset(token)
        _hosted.reset(kept)


def _run(args: list[str], config: Path | None = None) -> Any:
    """`wilma <args> --json` on Parent Recap's own Node (ADR 0011), as JSON. `config` is a config
    file of its own for the CLI to read, such as a sign-in's checked alone; without one, the CLI's
    own, in the reading in progress (`signed_in`), or one of its own. On a Hosted Household, once
    per sign-in with its password in the environment, the answers put together."""
    command = own_node.wilma()
    if command is None:
        raise WilmaError(NOT_INSTALLED)
    if config is None and not _reading.get():
        with signed_in():
            return _run(args)
    hosted = _hosted.get() if config is None else None
    if hosted is not None:
        return _run_hosted(command, args, hosted)
    return _call(command, args, own_node.wilma_env(config))


def _call(command: list[str], args: list[str], env: dict[str, str]) -> Any:
    """One `wilma <args> --json` in the environment `env`, as JSON."""
    try:
        proc = retry_once_on_timeout(
            lambda: subprocess.run([*command, *args, "--json"], capture_output=True, text=True, encoding="utf-8",
                                   timeout=60, env=env),
            (subprocess.TimeoutExpired,), f"wilma {' '.join(args)}")
    except FileNotFoundError:
        raise WilmaError(NOT_INSTALLED) from None
    except subprocess.TimeoutExpired:
        raise WilmaError(f"wilma {' '.join(args)} timed out") from None
    if proc.returncode != 0:
        raise _failed(args, proc)
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        raise WilmaError(f"wilma JSON parse failed: {e}; head: {proc.stdout[:200]}") from None


def _run_hosted(command: list[str], args: list[str], reading: wilma_hosted.Reading) -> Any:
    """`_run` on a Hosted Household: the CLI takes one account per process from its environment, so
    a command that lists runs once for each sign-in and the answers are put together as the CLI
    puts those of several profiles together, a sign-in that failed while another answered listed
    under `problems`. A command about one student (`--student`) runs for the sign-ins that have
    that student, first to answer wins. Raises the first sign-in's WilmaError when none answered."""
    signins = reading.signins
    one = args[args.index("--student") + 1] if "--student" in args[:-1] else None
    candidates = [s for s in signins if any(k.student_number == one for k in s.students)] or signins
    answered: list[tuple[Any, Any]] = []
    failed: list[tuple[Any, WilmaError]] = []
    for signin in candidates:
        try:
            with reading.environment(signin, own_node.wilma_env()) as env:
                answered.append((signin, _call(command, args, env)))
        except secrets.SecretsError as e:
            failed.append((signin, WilmaError(
                f"the Wilma password couldn't be read ({e})",
                wilma_hosted.SECRET_UNREADABLE)))
        except LookupError as e:
            failed.append((signin, WilmaError(str(e), wilma_hosted.SECRET_MISSING)))
        except WilmaError as e:
            failed.append((signin, e))
        if answered and one:
            break
    if not answered:
        raise failed[0][1]
    return _put_together(answered, failed, labelled=len(signins) > 1 and not one)


def _put_together(answered: list[tuple[Any, Any]], failed: list[tuple[Any, WilmaError]],
                  labelled: bool) -> Any:
    """The answers of the sign-ins that gave one, as one: their students after each other, each
    labelled with its Wilma's name when there are several sign-ins, as the CLI labels them, and
    each failed sign-in under `problems`. A lone answer is as the CLI gave it."""
    if not labelled and not failed:
        return answered[0][1]
    out: dict[str, Any] = {}
    students: list[Any] = []
    problems: list[Any] = []
    for signin, data in answered:
        if not isinstance(data, dict):
            continue
        for key, value in data.items():
            if key not in ("students", "problems"):
                out.setdefault(key, value)
        for entry in data.get("students") or []:
            if labelled and isinstance(entry, dict):
                target = entry["student"] if isinstance(entry.get("student"), dict) else entry
                target.setdefault("wilma", signin.tenant_name)
            students.append(entry)
        problems.extend(data.get("problems") or [])
    problems.extend({"wilma": signin.tenant_name, "code": e.code, "message": str(e)}
                    for signin, e in failed)
    return {**out, "students": students, **({"problems": problems} if problems else {})}


def _failed(args: list[str], proc: subprocess.CompletedProcess) -> WilmaError:
    """Why `wilma <args> --json` failed. The CLI says it on stdout, as {"status": "error", "code":
    ..., "message": ...}, with a code of its own from 2.0 on. Anything else goes to stderr."""
    try:
        said = json.loads(proc.stdout)
    except ValueError:
        said = None
    code = message = None
    if isinstance(said, dict) and said.get("status") == "error":
        code = said["code"] if isinstance(said.get("code"), str) else None
        message = said["message"] if isinstance(said.get("message"), str) else None
    reason = message or proc.stderr.strip() or proc.stdout.strip()
    if code:
        reason = f"{code}: {reason}"
    # Wilma turning the server away while the Finnish egress was down says so (ADR 0046).
    reason = wilma_egress.explain(reason[:200], code)
    return WilmaError(f"wilma {' '.join(args)} failed: {reason}", code)


def _run_or_log(args: list[str]) -> Any:
    """`_run`, or None after logging why, which the Brief's coverage line then shows."""
    try:
        return _run(args)
    except WilmaError as e:
        log.error("%s", e)
        return None


def _parse_ts(v: Any) -> datetime | None:
    """A time the CLI gives, or None when it doesn't know it: from 2.0 it says null, and before
    that it gave the epoch."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        dt = datetime.fromtimestamp(v, tz=timezone.utc)
    elif isinstance(v, str):
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    else:
        return None
    return dt if dt.timestamp() > 0 else None


def _text(item: dict, key: str) -> Any:
    """The field `key` of an item the CLI printed, or None when it is missing or empty."""
    v = item.get(key)
    return None if v == "" else v


def listed_students(data: Any) -> list[dict]:
    """The students `wilma kids list` prints: `{"students": [{studentNumber, name, wilma?,
    role?}]}` in the pinned CLI (its `studentList`)."""
    listed = data.get("students") if isinstance(data, dict) else None
    return [s for s in listed or [] if isinstance(s, dict)]


def list_kids(config: Path | None = None) -> list[dict[str, Any]]:
    """Each Kid in Wilma as their full name, school and class, from `wilma kids list`. The pinned
    CLI gives only the name, so school and class are None unless it gives them as `school` and
    `className`. From 2.0 it lists the Kids of every sign-in its config has, so `config`, a config
    file of its own, checks one sign-in alone. Raises WilmaError when the CLI isn't signed in."""
    return [{"name": s.get("name"), "school": _text(s, "school"), "class": _text(s, "className")}
            for s in listed_students(_run(["kids", "list"], config))]


# What a student's block lists its items under: `items` in wilma CLI 1.x, and from 2.0 what the
# command lists.
_ITEMS = ("items", "messages", "news", "lessons", "exams", "notes", "homework", "grades", "gradebook", "printouts")


def _walk_students(payload: Any) -> list[tuple[dict, list[dict]]]:
    """Parse `{students: [{student: {...}, items: [...]}]}` shape, whose items are `messages`,
    `news`, `lessons`, `exams`, `notes` or `homework` from wilma CLI 2.0. Returns [(student_info,
    items), ...]."""
    if not isinstance(payload, dict):
        return []
    out: list[tuple[dict, list[dict]]] = []
    for block in payload.get("students", []) or []:
        if not isinstance(block, dict):
            continue
        student = block.get("student") or {}
        items = next((block[k] for k in _ITEMS if isinstance(block.get(k), list)), [])
        out.append((student, items))
    return out


class _Wilmas:
    """The Wilmas the CLI's sign-ins are for (`setup_wilma.signins`). From 2.0 the CLI signs in with
    every one of them, labels each student with their Wilma when there are several, and a message
    or news id is unique only within one Wilma."""

    def __init__(self, kids: set[str]) -> None:
        from .. import setup_wilma  # it reads this module's Kid list, so it is imported only here
        self._setup = setup_wilma
        hosted = _hosted.get()
        self.profiles = wilma_hosted.profiles(hosted.signins) if hosted else setup_wilma.signins()
        last = None if hosted else setup_wilma.last_signin_id()
        first = next((p for p in self.profiles if p.get("id") == last),
                     self.profiles[0] if len(self.profiles) == 1 else None)
        # The Wilma the CLI's commands sign in to first: before 2.0, the only one.
        self.first = self._address(first)
        self.kids = kids

    def _address(self, profile: dict | None) -> str | None:
        url = profile.get("tenantUrl") if profile else None
        return self._setup.normalized(url) if isinstance(url, str) and url else None

    def named(self, label: Any) -> list[dict]:
        """The sign-ins the CLI calls `label`: the Wilma's name, or its address."""
        return [p for p in self.profiles
                if isinstance(label, str) and label in (p.get("tenantName"), p.get("tenantUrl"))]

    def of(self, student: dict) -> str | None:
        """The address of the Wilma `student`'s items come from, or None when it isn't known."""
        label = student.get("wilma")
        if label is None:
            return self.first
        addresses = {self._address(p) for p in self.named(label)} - {None}
        return addresses.pop() if len(addresses) == 1 else None

    def log_problems(self, payload: dict) -> None:
        """Logs each sign-in that didn't answer while others did, which the CLI lists from 2.0 on,
        by its username and Wilma. One the Household's Brief depends on is an error, so the Brief
        says Wilma was partly read, and which Wilma didn't answer. One for none of the Kids, such
        as one left from an earlier use of the CLI, is only a warning, and doctor names it."""
        for problem in payload.get("problems") or []:
            if not isinstance(problem, dict):
                continue
            signins = self.named(problem.get("wilma"))
            who = ", ".join(f"{p.get('username')} at {p.get('tenantName') or p.get('tenantUrl')}"
                            for p in signins) or str(problem.get("wilma"))
            if not signins or any(self._setup.for_the_household(p, self.kids) for p in signins):
                code = problem.get("code") if isinstance(problem.get("code"), str) else None
                why = wilma_egress.explain(str(problem.get("message")), code)
                log.error("%s", sign_in_failed(str(problem.get("wilma") or "Wilma"), why, who))
            else:
                log.warning("wilma: %s (the sign-in as %s, for none of the Kids, so the Brief "
                            "doesn't say so)", problem.get("message"), who)


def _scope(address: str | None) -> str | None:
    """A short tag for the Wilma at `address`, which the Source's ids carry so that two Wilmas'
    items with the same id stay apart. A tag, not the address, since the model sees the ids."""
    return hashlib.sha256(address.encode()).hexdigest()[:8] if address else None


def _item(detail: Any) -> dict:
    """The message or news item `messages read` or `news read` gives: the whole answer in wilma
    CLI 1.x, and its `message` or `news` from 2.0."""
    if not isinstance(detail, dict):
        return {}
    return next((detail[k] for k in ("message", "news") if isinstance(detail.get(k), dict)), detail)


def _addressees(item: dict) -> int | None:
    """How many people a Wilma message is addressed to, by the different names the CLI gives as
    its `recipients`, or None when it gives none: wilma CLI 1.x doesn't, and Wilma may hide them.
    Only the count is kept, since the names are Third Parties' (ADR 0013)."""
    names = item.get("recipients")
    if not isinstance(names, list):
        return None
    different = {" ".join(n.split()).casefold() for n in names if isinstance(n, str) and n.strip()}
    return len(different) or None


# What the pinned CLI calls a listed item's subject, time and sender, by its kind: wilma-client's
# Message and NewsItem. Neither list carries the body (`content`), so each new item is read.
_FIELDS = {"message": ("subject", "sentAt", "senderName"), "news": ("title", "published", "author")}


def _also_for(m: Message, student: str | None) -> None:
    """Name `student` too in the kid_hint of `m`, an item Wilma lists for several students."""
    kids = m.kid_hint.split(KIDS_APART) if m.kid_hint else []
    if student and student not in kids:
        m.kid_hint = KIDS_APART.join([*kids, student])


def _collect_list(state: State, source_tag: str,
                   list_cmd: list[str],
                   read_cmd_prefix: list[str] | None,
                   cutoff: datetime | None = None,
                   wilmas: _Wilmas | None = None) -> list[Message]:
    """Pull a list (messages|news) per student and fetch bodies. Each item's id carries its Wilma's
    tag when that is known. An id seen without one, as before 2.0, when the CLI read only the first
    Wilma, still counts as seen for that Wilma's items. An item one Wilma lists for several students,
    such as a city-wide notice where every school of the city shares one Wilma, is read once and
    its kid_hint names each of them (#1315)."""
    payload = _run_or_log(list_cmd)
    if payload is None:
        return []
    wilmas = wilmas or _Wilmas(set())
    wilmas.log_problems(payload)

    subject_key, time_key, sender_key = _FIELDS[source_tag]
    results: list[Message] = []
    tonight: dict[str, Message] = {}  # by its id, each item read in this call
    total = 0
    for student, items in _walk_students(payload):
        student_name = student.get("name")
        student_number = student.get("studentNumber")
        address = wilmas.of(student)
        scope = _scope(address)
        for it in items:
            total += 1
            wilma_id = it.get("wilmaId") if isinstance(it, dict) else None
            if not wilma_id:
                continue
            before = f"{source_tag}:{wilma_id}"
            dedup_key = f"{source_tag}:{scope}:{wilma_id}" if scope else before
            if (read := tonight.get(dedup_key)) is not None:
                _also_for(read, student_name)
                continue
            if state.has_seen_message("wilma", dedup_key) or (
                    address == wilmas.first and state.has_seen_message("wilma", before)):
                continue

            subject = _text(it, subject_key) or ""
            ts = _parse_ts(it.get(time_key))
            if cutoff and (ts is None or ts < cutoff):
                # Too old for tonight, or with no date: from 2.0 the CLI also lists the news
                # pinned to Wilma's page, which have none and stay there all year.
                state.mark_message_seen("wilma", dedup_key)
                continue
            sender = _text(it, sender_key) or ""

            body, addressees = "", None
            if read_cmd_prefix and student_number:
                try:
                    detail = _item(_run([*read_cmd_prefix, str(wilma_id), "--student",
                                         str(student_number)]))
                except WilmaError as e:
                    # Left unseen, so a later run reads it again rather than passing on no body.
                    log.error("%s", unreadable("wilma", dedup_key, e))
                    continue
                body = _text(detail, "content") or ""
                addressees = _addressees(detail)
                if not sender:
                    sender = _text(detail, sender_key) or ""

            metadata = {"wilma_kind": source_tag, "raw_id": wilma_id,
                        "student_number": student_number, "wilma_url": address}
            if source_tag == "message":
                metadata["addressee_count"] = addressees  # sent_to_everyone reads it
            results.append(tonight.setdefault(dedup_key, Message(
                source="wilma",
                external_id=dedup_key,
                timestamp=ts or datetime.now(timezone.utc),
                sender=str(sender) if sender else None,
                subject=str(subject),
                body=str(body)[:MAX_BODY_CHARS],
                chat_name=source_tag,
                kid_hint=student_name,
                metadata=metadata,
            )))
            state.mark_message_seen("wilma", dedup_key)

    log.info("wilma %s: %d items total, %d new", " ".join(list_cmd), total, len(results))
    return results


# Model input, so English whatever the Brief's language; the summarize prompt explains the header.
_WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


# How much of the timetable the one `schedule` call reads, around today: two weeks back and two
# ahead, 28 days within the CLI's 31, so each weekday has three other days to say its usual
# school hours from (ADR 0054). The model gets only the next school day's lessons.
SCHEDULE_DAYS_BACK = 14
SCHEDULE_DAYS_AHEAD = 13


def _collect_schedule(state: State, wilmas: _Wilmas | None = None, kids: list[Kid] | None = None) -> list[Message]:
    """The next school day's timetable as one Message, only on the evening before it (#1051): the
    first day after today with lessons, when that is tomorrow. On a Friday or Saturday, or before a
    holiday, there is none, so a weekend's Briefs don't each repeat Monday's hours; Sunday's tells
    them. Under each Kid's lessons it gives their usual hours on that weekday, and the metadata
    holds the hours that differ from them, which the Brief shows in the program's words (ADR 0054)."""
    from datetime import date as _date, datetime as _dt
    today = _dt.now().astimezone().date()
    payload = _run_or_log(["schedule", "list", "--all-students",
                           "--from", (today - timedelta(days=SCHEDULE_DAYS_BACK)).isoformat(),
                           "--to", (today + timedelta(days=SCHEDULE_DAYS_AHEAD)).isoformat()])
    if payload is None:
        return []
    if isinstance(payload, dict):
        (wilmas or _Wilmas(set())).log_problems(payload)
    now = datetime.now(timezone.utc)
    sched_ext_id = f"schedule:{now.strftime('%Y%m%d')}"
    if state.has_seen_message("wilma", sched_ext_id):
        return []

    # Each student's lessons, by their date; then the first day after today any of them has.
    students: list[tuple[str, list[dict]]] = []
    for student, items in _walk_students(payload):
        lessons = [it for it in items if isinstance(it, dict)]
        students.append((student.get("name") or "?", lessons))
    # Each lesson as wilma-client's ScheduleLesson: date, start, end, subject and room.
    dates = {str(_text(it, "date") or "") for _, lessons in students for it in lessons}
    ahead = sorted(d for d in dates if _is_after(d, today))
    if not ahead:
        return []
    day = _date.fromisoformat(ahead[0])
    if day != today + timedelta(days=1):
        return []

    lines = [f"[{day.isoformat()} {_WEEKDAYS[day.weekday()]} · tomorrow]"]
    changed: list[dict] = []
    for student_name, lessons in students:
        on_day = [it for it in lessons if str(_text(it, "date") or "") == day.isoformat()]
        if not on_day:
            continue
        lines.append(f"— {student_name} —")
        for it in on_day:
            start = _text(it, "start") or ""
            end = _text(it, "end") or ""
            subj = _text(it, "subject") or ""
            loc = _text(it, "room") or ""
            lines.append(f"  {start}{'–' + end if end else ''}  {subj}" + (f"  @ {loc}" if loc else ""))
        hours = school_hours.day_hours((_text(it, "date") or "", _text(it, "start"), _text(it, "end"))
                                       for it in lessons)
        if normally := school_hours.usual(hours, day):
            lines.append(f"  Usual hours on {_WEEKDAY_NAMES[day.weekday()]}s: {normally[0]}–{normally[1]}")
        if differs := school_hours.changed(_kid_of(student_name, kids or []), hours, day):
            changed.append(differs.to_dict())
    lines.append("")

    state.mark_message_seen("wilma", sched_ext_id)
    metadata: dict[str, Any] = {"wilma_kind": "schedule_next_school_day", "first_date": day.isoformat()}
    if changed:
        metadata[school_hours.KEY] = changed
    return [Message(
        source="wilma",
        external_id=sched_ext_id,
        timestamp=now,
        subject=f"Timetable for the next school day (from {day.isoformat()})",
        body="\n".join(lines)[:MAX_BODY_CHARS],
        chat_name="schedule",
        metadata=metadata,
    )]


def _is_after(iso: str, today: Any) -> bool:
    from datetime import date as _date
    try:
        return _date.fromisoformat(iso) > today
    except ValueError:
        return False


# How far ahead an exam reaches the Brief and the calendar: four weeks, as teachers add them (#773).
EXAM_DAYS_AHEAD = 28


def _collect_exams(state: State, wilmas: _Wilmas | None = None, kids: list[Kid] | None = None,
                   tz: str | None = None) -> tuple[list[Message], list[CalendarEvent]]:
    """Each upcoming exam in Wilma's exam list within EXAM_DAYS_AHEAD days, as a Message and a
    calendar event (ADR 0040). The Message comes twice at most: the first evening it is seen, and
    again the evening before the school day it falls on, unless a Hosted Household's Brief told it
    first that same day (#1410), so a Brief cites it like any other Wilma item; its header carries
    the date, as the timetable's does. The event comes every evening, so the .ics and Google
    Calendar take it the first evening, as Eepos's events. It is known by its exam id, not its date,
    so a moved exam replaces itself in the calendar. Its day and time are in `tz`, the Household's
    zone."""
    payload = _run_or_log(["exams", "--limit", "30"])
    if payload is None:
        return [], []
    wilmas = wilmas or _Wilmas(set())
    if isinstance(payload, dict):
        wilmas.log_problems(payload)
    from datetime import date as _date, datetime as _dt
    today = _dt.now().astimezone().date()
    next_school_day = next(today + timedelta(days=n) for n in range(1, 8)
                           if (today + timedelta(days=n)).weekday() < 5)
    zone = ZoneInfo(tz) if tz else _dt.now().astimezone().tzinfo
    results: list[Message] = []
    events: list[CalendarEvent] = []
    for student, items in _walk_students(payload):
        scope = _scope(wilmas.of(student))
        for it in items:  # wilma-client's UpcomingExam
            if not isinstance(it, dict):
                continue
            try:
                day = _date.fromisoformat(str(_text(it, "date") or ""))
            except ValueError:
                continue
            days_ahead = (day - today).days
            if not 0 < days_ahead <= EXAM_DAYS_AHEAD:
                continue
            subject = _text(it, "subject") or ""
            name = _text(it, "name") or ""
            topic = _text(it, "topic")
            exam_id = _text(it, "examId") or f"{day}:{subject}:{name}"
            first_key = f"exam:{scope}:{exam_id}" if scope else f"exam:{exam_id}"
            # Two Kids in one class share an exam id, so the event's id has the student too.
            event = _exam_event(first_key, student, day, _text(it, "time"),
                                f"Koe: {subject}" + (f" – {name}" if name else ""), topic, kids or [], zone)
            events.append(event)
            eve_key = f"{first_key}:eve"
            if not state.has_seen_message("wilma", first_key):
                key, reminder = first_key, False
            elif (day == next_school_day and not state.has_seen_message("wilma", eve_key)
                  and not _told_today(state, first_key, today)):
                key, reminder = eve_key, True
            else:
                continue
            rel = {1: "tomorrow", 2: "day after tomorrow"}.get(days_ahead, f"in {days_ahead} days")
            lines = [f"[{day.isoformat()} {_WEEKDAYS[day.weekday()]} · {rel}]"]
            for label, value in (("Subject", subject), ("Exam", name),
                                 ("Time", _text(it, "time")),
                                 ("What to study", topic),
                                 ("Teacher", _text(it, "teacher"))):
                if value:
                    lines.append(f"{label}: {value}")
            if reminder:
                lines.append("(Reminder: this exam was in an earlier Brief; it is on the next school day.)")
            results.append(Message(
                source="wilma",
                external_id=key,
                timestamp=datetime.now(timezone.utc),
                subject=f"Exam: {subject}" + (f" – {name}" if name else ""),
                body="\n".join(lines)[:MAX_BODY_CHARS],
                chat_name="exams",
                kid_hint=student.get("name"),
                metadata={"wilma_kind": "exam", "raw_id": exam_id,
                          "student_number": student.get("studentNumber"),
                          "wilma_url": wilmas.of(student), "exam_date": day.isoformat(),
                          "reminder": reminder,
                          # the event in already_queued_for_calendar, which the model doesn't add again
                          "calendar_event": event.external_id},
            ))
            state.mark_message_seen("wilma", key)
    log.info("wilma exams: %d to tell, %d in the calendar", len(results), len(events))
    return results, events


def _told_today(state: State, first_key: str, today: date) -> bool:
    """Whether a Hosted Household's Brief sent earlier `today` told the exam for the first time, so
    it needs no reminder the same day (#1410)."""
    first = state.seen_at("wilma", first_key)
    return (state.told_on(today) is not None and first is not None
            and first.astimezone().date() == today)


def _exam_event(key: str, student: dict, day: Any, start: Any, title: str, topic: Any,
                kids: list[Kid], zone: Any) -> CalendarEvent:
    """The exam `key` as a calendar event in `zone`: all day, or from its start time ("08:30")
    when Wilma gives one, for the Kid the student is."""
    from datetime import time as _time
    try:
        at = _time.fromisoformat(str(start)) if start else None
    except ValueError:
        at = None
    # A tag for the student, not their number, which the model never gets (ADR 0013).
    number = student.get("studentNumber")
    tag = hashlib.sha256(str(number).encode()).hexdigest()[:8] if number else None
    return CalendarEvent(
        source="wilma", external_id=f"{key}:{tag}" if tag else key, title=title,
        start=datetime.combine(day, at or _time(0), zone), description=str(topic or ""),
        kid=_kid_of(student.get("name"), kids), all_day=at is None, same_when_moved=True)


def _kid_of(name: Any, kids: list[Kid]) -> str | None:
    """The Kid the Wilma student `name` ("Virtanen Mia") is, by the name the Brief calls them:
    the one whose name, everyday name or an alias is the student's name or one word of it. The
    student's own name when no Kid, or more than one, is."""
    if not isinstance(name, str) or not name.strip():
        return None
    words = {name.casefold(), *(w.casefold() for w in name.split())}
    found = [k for k in kids if words & {t.casefold() for t in k.match_terms()}]
    return found[0].called() if len(found) == 1 else name


# How many days back lesson notes and homework are read at least: teachers often record a lesson
# the next day (#697).
NOTE_DAYS_BACK = 2


def _lessons_since(today: date) -> date:
    """The first day whose lessons' notes and homework the evening reads: NOTE_DAYS_BACK days
    back, and on a Monday back to Friday, so a Friday lesson the teacher records on Monday still
    reaches Monday's Brief (#5)."""
    previous_school_day = next(today - timedelta(days=n) for n in range(1, 8)
                               if (today - timedelta(days=n)).weekday() < 5)
    return min(today - timedelta(days=NOTE_DAYS_BACK), previous_school_day)


def _collect_notes(state: State, wilmas: _Wilmas | None = None) -> list[Message]:
    """Each lesson note (merkintä) teachers recorded since the previous school day, and at least
    in the last NOTE_DAYS_BACK days, such as an absence, lateness, missing books or praise, as a
    Message of its own, once. A note is known by its date, lesson, subject, kind and first words,
    so one recorded the day after its lesson still reaches the next Brief, and none comes twice."""
    from datetime import date as _date, datetime as _dt
    today = _dt.now().astimezone().date()
    since = _lessons_since(today)
    payload = _run_or_log(["notes", "--from", since.isoformat(), "--to", today.isoformat()])
    if payload is None:
        return []
    wilmas = wilmas or _Wilmas(set())
    if isinstance(payload, dict):
        wilmas.log_problems(payload)
    results: list[Message] = []
    for student, items in _walk_students(payload):
        scope = _scope(wilmas.of(student))
        for it in items:  # wilma-client's LessonNote
            if not isinstance(it, dict):
                continue
            try:
                day = _date.fromisoformat(str(_text(it, "date") or ""))
            except ValueError:
                continue
            if not since <= day <= today:
                continue
            start = str(_text(it, "start") or "")
            subject = str(_text(it, "subject") or "")
            kind = str(_text(it, "typeLabel") or "")
            text = " ".join(str(_text(it, "note") or "").split())
            fingerprint = "|".join((str(student.get("studentNumber") or student.get("name") or ""),
                                    day.isoformat(), start, subject, kind, text[:60]))
            note_id = hashlib.sha1(fingerprint.encode()).hexdigest()[:12]
            key = f"note:{scope}:{note_id}" if scope else f"note:{note_id}"
            if state.has_seen_message("wilma", key):
                continue
            end = _text(it, "end")
            lesson = f"{start}–{end}" if start and end else start
            teacher = _text(it, "teacher")
            lines = [_past_header(day, today)]
            for label, value in (("Lesson", lesson), ("Subject", subject), ("Kind", kind),
                                 ("Teacher", teacher)):
                if value:
                    lines.append(f"{label}: {value}")
            lines.append(f"Note: {text}" if text else
                         "Note: (no text in Wilma; the note is on Wilma's attendance page)")
            results.append(Message(
                source="wilma",
                external_id=key,
                timestamp=datetime.now(timezone.utc),
                sender=str(teacher) if teacher else None,
                subject=f"Lesson note: {subject}" + (f" – {kind}" if kind else ""),
                body="\n".join(lines)[:MAX_BODY_CHARS],
                chat_name="notes",
                kid_hint=student.get("name"),
                metadata={"wilma_kind": "note", "raw_id": note_id,
                          "student_number": student.get("studentNumber"),
                          "wilma_url": wilmas.of(student), "note_date": day.isoformat()},
            ))
            state.mark_message_seen("wilma", key)
    log.info("wilma lesson notes: %d to tell", len(results))
    return results


def _past_header(day: date, today: date) -> str:
    """The header of a lesson's note or homework: the lesson's date, and how long ago it was."""
    ago = (today - day).days
    rel = {0: "today", 1: "yesterday"}.get(ago, f"{ago} days ago")
    return f"[{day.isoformat()} {_WEEKDAYS[day.weekday()]} · {rel}]"


@dataclass(frozen=True)
class SchoolRecord:
    """What Wilma gives now of the Kids' school record for a span of days, each item with the
    student it is of: the exams of those days as wilma-client's ExamGrade (date, subject, name,
    grade, verbalGrade, info, teacher), the lesson notes as its LessonNote (date, start, end,
    subject, typeLabel, teacher, note), the whole gradebook's top rows as its GradebookEntry (name,
    code, grade, credits, date, children) and the printouts Wilma lists as its Printout (id,
    title, path). `gradebook` and `printouts` are None when Wilma couldn't give them while it gave
    the grades and lesson notes. `problems` counts the sign-ins that didn't answer while another
    did."""
    grades: list[tuple[dict, dict]]
    notes: list[tuple[dict, dict]]
    problems: int
    gradebook: list[tuple[dict, dict]] | None = None
    printouts: list[tuple[dict, dict]] | None = None


def school_record(cfg: Config, first: date, last: date) -> SchoolRecord:
    """A Live Read of the Kids' grades and lesson notes from `first` to `last`, their gradebooks
    and the printouts Wilma lists (ADR 0063), in one reading of Wilma, which continues its saved
    session. Nothing is marked seen, kept or logged of what it reads, and no printout is
    downloaded. Raises WilmaError when Wilma can't be read; a gradebook or printouts page Wilma
    doesn't give, as a school may turn it off, leaves the rest."""
    span = ["--from", first.isoformat(), "--to", last.isoformat()]
    with signed_in(cfg):
        grades = _run(["grades", *span])
        notes = _run(["notes", *span])
        gradebook, printouts = _run_or_none(["gradebook"]), _run_or_none(["printouts"])

    def items(payload: Any) -> list[tuple[dict, dict]]:
        return [(student, it) for student, listed in _walk_students(payload) for it in listed
                if isinstance(it, dict)]

    problems = max((len(p.get("problems") or []) for p in (grades, notes, gradebook, printouts)
                    if isinstance(p, dict)), default=0)
    return SchoolRecord(items(grades), items(notes), problems,
                        None if gradebook is None else items(gradebook),
                        None if printouts is None else items(printouts))


@dataclass(frozen=True)
class Listed:
    """A Wilma message or news item as Wilma lists it now: its kind (message or news), its id as the
    evening run gives it, the student it is listed under and the item, wilma-client's Message or
    NewsItem, without its text."""
    kind: str
    key: str
    student: dict
    item: dict


def listed(cfg: Config, wanted: Callable[[str], bool]) -> Listed | None:
    """A Live Read (ADR 0063): the Wilma message or news item whose id `wanted` takes, among those
    Wilma lists now as the evening run lists them, or None. It only lists: a message's text is
    never read, as Wilma marks a message read whenever its text is read. Raises WilmaError when
    Wilma can't be read."""
    with signed_in(cfg):
        wilmas = _Wilmas(set())
        for kind, command in (("message", ["messages", "list", "--all-students", "--limit", "30"]),
                              ("news", ["news", "list", "--all-students", "--limit", "20"])):
            for student, items in _walk_students(_run(command)):
                scope = _scope(wilmas.of(student))
                for it in items:
                    wilma_id = it.get("wilmaId") if isinstance(it, dict) else None
                    if not wilma_id:
                        continue
                    for key in ([f"{kind}:{scope}:{wilma_id}"] if scope else []) + [f"{kind}:{wilma_id}"]:
                        if wanted(key):
                            return Listed(kind, key, student, it)
    return None


# How many messages and news items the first Brief's recent weeks list per student (#1362): more
# than those weeks bring.
OLDER_LIMIT = "100"


def older(cfg: Config, since: datetime, before: datetime, known: set[str], most_news: int,
          news_seconds: float, news_that: Callable[[Message], bool]) -> list[Message]:
    """The messages and news Wilma lists from `since` until `before`, the newest first, without
    those whose id is in `known`: what the first Brief's recent weeks are made from (#1362). A
    message is only listed, so its body is empty: opening it would mark it read in Wilma. A news
    item, which has no read state, comes with its text: the `most_news` newest of those `news_that`
    holds for as listed, as many as can be read in `news_seconds`. One listed for several students is given once, its kid_hint
    naming each. Nothing is marked seen. Raises WilmaError when the messages can't be listed."""
    with signed_in(cfg):
        wilmas = _Wilmas(set())
        lists = {"message": _run(["messages", "list", "--all-students", "--limit", OLDER_LIMIT]),
                 "news": _run_or_none(["news", "list", "--all-students", "--limit", OLDER_LIMIT])}
        found: dict[str, Message] = {}
        for kind, payload in lists.items():
            subject_key, time_key, sender_key = _FIELDS[kind]
            for student, items in _walk_students(payload):
                address, name = wilmas.of(student), student.get("name")
                scope = _scope(address)
                for it in items:
                    wilma_id = it.get("wilmaId") if isinstance(it, dict) else None
                    ts = _parse_ts(it.get(time_key)) if wilma_id else None
                    if ts is None or not since <= ts < before:
                        continue
                    key = f"{kind}:{scope}:{wilma_id}" if scope else f"{kind}:{wilma_id}"
                    if key in known:
                        continue
                    if (m := found.get(key)) is not None:
                        _also_for(m, name)
                        continue
                    found[key] = Message(
                        source="wilma", external_id=key, timestamp=ts, sender=str(_text(it, sender_key) or "") or None,
                        subject=str(_text(it, subject_key) or ""), body="", chat_name=kind, kid_hint=name,
                        metadata={"wilma_kind": kind, "raw_id": wilma_id,
                                  "student_number": student.get("studentNumber"), "wilma_url": address})
        out: list[Message] = []
        news, until = 0, time.monotonic() + news_seconds
        for m in sorted(found.values(), key=lambda m: m.timestamp, reverse=True):
            if m.metadata["wilma_kind"] == "news":
                if not news_that(m) or news >= most_news or time.monotonic() > until:
                    continue
                news += 1
                detail = _run_or_none(["news", "read", str(m.metadata["raw_id"]), "--student",
                                       str(m.metadata["student_number"])])
                if detail is None:
                    continue
                m.body = str(_text(_item(detail), "content") or "")[:MAX_BODY_CHARS]
            out.append(m)
    return out


def news_item(cfg: Config, key: str, wilma_id: Any, student: dict, fallback: datetime) -> Message:
    """A Live Read (ADR 0063) of one Wilma news item, whole, as a Message the way the evening run
    makes it but with all of its text, under the id `key`. A news item has no read state in Wilma,
    so reading it changes nothing there. `fallback` is its time when Wilma gives none. Nothing read
    is kept or logged. Raises WilmaError when Wilma can't be read."""
    with signed_in(cfg):
        detail = _item(_run(["news", "read", str(wilma_id), "--student", str(student.get("studentNumber"))]))
    subject_key, time_key, sender_key = _FIELDS["news"]
    return Message(source="wilma", external_id=key, timestamp=_parse_ts(detail.get(time_key)) or fallback,
                   sender=str(_text(detail, sender_key) or "") or None, subject=str(_text(detail, subject_key) or ""),
                   body=str(_text(detail, "content") or ""), chat_name="news", kid_hint=student.get("name"),
                   metadata={"wilma_kind": "news", "raw_id": wilma_id,
                             "student_number": student.get("studentNumber"),
                             "files": wilma_files(detail.get("resources"))})


_RESOURCE_ID = re.compile(r"resource-(\d{1,3})")


def wilma_files(resources: Any) -> list[dict[str, Any]]:
    """The files on Wilma a news item links, as `wilma news read` gives its resources: each as its
    number (Wilma's resource-<n>) and label. A link to another site isn't one: it stays in the
    text, and the wilma CLI would fetch it from that site."""
    out = []
    for r in resources if isinstance(resources, list) else []:
        found = _RESOURCE_ID.fullmatch(str(r.get("id"))) if isinstance(r, dict) else None
        if found and r.get("authContext") == "wilma":
            out.append({"number": int(found.group(1)), "label": str(r.get("label") or r.get("fileName") or "")})
    return out


def printouts(cfg: Config) -> list[tuple[dict, dict]]:
    """A Live Read (ADR 0063): the printouts Wilma lists now, each with the student it is of, as
    wilma-client's Printout (id, title, path). Raises WilmaError when Wilma can't be read."""
    with signed_in(cfg):
        listed = _run(["printouts"])
    return [(student, it) for student, items in _walk_students(listed) for it in items if isinstance(it, dict)]


@dataclass(frozen=True)
class Download:
    """A file the wilma CLI downloaded: its label, its content type as Wilma gave it, its size, and
    its bytes when it is at most the size asked for. A link that answered with a web page instead
    of a file is `web_page`, with no file."""
    label: str
    content_type: str | None = None
    size: int = 0
    data: bytes | None = None
    web_page: bool = False


def download_printout(cfg: Config, printout_id: Any, student_number: Any, folder: Path, most: int) -> Download:
    """A Live Read (ADR 0063) of one printout's file (Tulosteet), through `download`."""
    return download(cfg, ["printouts", str(printout_id)], student_number, folder, most)


def download_news_file(cfg: Config, news_id: Any, number: int, student_number: Any, folder: Path,
                       most: int) -> Download:
    """A Live Read (ADR 0063) of the file `number` of a news item, through `download`. A news item
    has no read state in Wilma, so this changes nothing there."""
    return download(cfg, ["news", str(news_id), "download", f"resource-{number}"], student_number, folder, most)


def download(cfg: Config, command: list[str], student_number: Any, folder: Path, most: int) -> Download:
    """The file `wilma <command>` downloads for the student, which the CLI saves in `folder`, an
    empty folder the caller removes: read back into memory when it is at most `most` bytes. The
    CLI only saves a download to a file. Nothing read is logged. Raises WilmaError when Wilma can't
    give it."""
    with signed_in(cfg):
        said = _item(_run([*command, "--student", str(student_number), "--output", str(folder)]))
    label = str(said.get("label") or "")
    if said.get("status") == "not_a_file":
        return Download(label, web_page=True)
    path = Path(str(said.get("path") or ""))
    if said.get("status") != "downloaded" or not path.is_absolute() or path.parent.resolve() != folder.resolve():
        raise WilmaError(f"wilma {' '.join(command)} gave no file in the folder it was given")
    size = path.stat().st_size
    content_type = said.get("contentType") if isinstance(said.get("contentType"), str) else None
    return Download(label, content_type, size, path.read_bytes() if size <= most else None)


def _run_or_none(args: list[str]) -> Any:
    """`_run`, or None when Wilma couldn't give it, which is logged without what it read."""
    try:
        return _run(args)
    except WilmaError as e:
        log.warning("wilma %s couldn't be read: %s", args[0], e)
        return None


# How many of the newest homework the evening asks Wilma for: more than two Kids' lessons give in
# the few days it reads (_lessons_since).
HOMEWORK_LIMIT = 30


def _collect_homework(state: State, wilmas: _Wilmas | None = None) -> list[Message]:
    """Each homework a teacher entered for a lesson since the previous school day, as lesson notes
    (_lessons_since), as a Message of its own, once. Wilma gives homework no id, so it is known by
    its lesson's date, subject and first words, and homework entered the day after its lesson
    still reaches the next Brief."""
    from datetime import date as _date, datetime as _dt
    today = _dt.now().astimezone().date()
    since = _lessons_since(today)
    payload = _run_or_log(["homework", "--limit", str(HOMEWORK_LIMIT)])
    if payload is None:
        return []
    wilmas = wilmas or _Wilmas(set())
    if isinstance(payload, dict):
        wilmas.log_problems(payload)
    results: list[Message] = []
    for student, items in _walk_students(payload):
        scope = _scope(wilmas.of(student))
        for it in items:  # wilma-client's HomeworkItem
            if not isinstance(it, dict):
                continue
            try:
                day = _date.fromisoformat(str(_text(it, "date") or ""))
            except ValueError:
                continue
            text = " ".join(str(_text(it, "homework") or "").split())
            if not (since <= day <= today and text):
                continue
            subject = str(_text(it, "subject") or "")
            fingerprint = "|".join((str(student.get("studentNumber") or student.get("name") or ""),
                                    day.isoformat(), subject, text[:60]))
            homework_id = hashlib.sha1(fingerprint.encode()).hexdigest()[:12]
            key = f"homework:{scope}:{homework_id}" if scope else f"homework:{homework_id}"
            if state.has_seen_message("wilma", key):
                continue
            teacher = _text(it, "teacher")
            lines = [_past_header(day, today)]
            for label, value in (("Subject", subject), ("Teacher", teacher)):
                if value:
                    lines.append(f"{label}: {value}")
            lines.append(f"Homework: {text}")
            results.append(Message(
                source="wilma",
                external_id=key,
                timestamp=datetime.now(timezone.utc),
                sender=str(teacher) if teacher else None,
                subject=f"Homework: {subject}" if subject else "Homework",
                body="\n".join(lines)[:MAX_BODY_CHARS],
                chat_name="homework",
                kid_hint=student.get("name"),
                metadata={"wilma_kind": "homework", "raw_id": homework_id,
                          "student_number": student.get("studentNumber"),
                          "wilma_url": wilmas.of(student), "lesson_date": day.isoformat()},
            ))
            state.mark_message_seen("wilma", key)
    log.info("wilma homework: %d to tell", len(results))
    return results


# How many people a Wilma message must be addressed to, by the names Wilma lists, to count as sent
# to everyone (ADR 0013). A message about one child goes to its guardians (usually two, rarely
# four), its teachers and the school's student welfare staff (principal, school social worker,
# psychologist and nurse): about 10 at most, and about 12 for two children. One to the guardians of
# a teaching group names 15 or more even for a small group of 10 pupils, and a class of 20 to 25
# pupils has 30 to 45. A list Wilma hides, or a group's name in place of its people, gives fewer.
EVERYONE_MIN_ADDRESSEES = 15


def sent_to_everyone(m: Message) -> bool:
    """Whether the Wilma item `m` went to everyone, so it is never held back (ADR 0013): an
    announcement from the news list, or a message with EVERYONE_MIN_ADDRESSEES addressees or more.
    A message to fewer, or whose addressees Wilma hides or the wilma CLI doesn't give (before 2.0),
    is checked."""
    kind, count = m.metadata.get("wilma_kind"), m.metadata.get("addressee_count")
    return kind == "news" or (kind == "message" and isinstance(count, int) and
                              not isinstance(count, bool) and count >= EVERYONE_MIN_ADDRESSEES)


def personal(m: Message) -> bool:
    """Whether the Wilma item `m` is a message to this Household about one of its Kids, not to a
    whole class (#1226): a message, not news, to fewer than EVERYONE_MIN_ADDRESSEES people, the line
    sent_to_everyone draws. One whose addressees Wilma hides or the wilma CLI doesn't give is not:
    nothing tells."""
    kind, count = m.metadata.get("wilma_kind"), m.metadata.get("addressee_count")
    return (kind == "message" and isinstance(count, int) and not isinstance(count, bool)
            and 0 < count < EVERYONE_MIN_ADDRESSEES)


def link(m: Message) -> str | None:
    """Where the family reads the Wilma message or news item `m` in Wilma: its page under the
    Kid's role (the role a path starting /!<student number> picks, as the CLI's own requests do), on
    the Wilma it came from, or for one read before that was kept, the Wilma the CLI signed in to
    last. None for the timetable, or when that Wilma isn't known."""
    from .. import setup_wilma  # it reads this module's Kid list, so it is imported only here

    kind = {"message": "messages", "news": "news"}.get(str(m.metadata.get("wilma_kind")))
    raw_id = m.metadata.get("raw_id")
    tenant = m.metadata.get("wilma_url")
    if not tenant:
        profile = setup_wilma.signin(setup_wilma.last_signin_id() or "")
        tenant = profile.get("tenantUrl") if profile else None
    if not (kind and raw_id and isinstance(tenant, str) and tenant.startswith("https://")):
        return None
    student = m.metadata.get("student_number")
    role = f"/!{student}" if student else ""
    return f"{tenant.rstrip('/')}{role}/{kind}/{raw_id}"


def collect(cfg: Config, state: State, kid_terms: list[str]) -> Collected:
    with signed_in(cfg):  # one Wilma session for the evening's commands
        return _collect(cfg, state)


def _collect(cfg: Config, state: State) -> Collected:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=cfg.wilma.lookback_hours)
    wilmas = _Wilmas({k.name.casefold() for k in cfg.kids})
    msgs = _collect_list(
        state, "message",
        list_cmd=["messages", "list", "--all-students", "--limit", "30"],
        read_cmd_prefix=["messages", "read"],
        cutoff=cutoff,
        wilmas=wilmas,
    )
    news = _collect_list(
        state, "news",
        list_cmd=["news", "list", "--all-students", "--limit", "20"],
        read_cmd_prefix=["news", "read"],
        # News only has a publication date (midnight), so allow an extra day or an item
        # posted after last night's run would already look too old tonight.
        cutoff=cutoff - timedelta(days=1),
        wilmas=wilmas,
    )
    schedule = _collect_schedule(state, wilmas, cfg.kids)
    exams, exam_events = _collect_exams(state, wilmas, cfg.kids, cfg.timezone)
    notes = _collect_notes(state, wilmas)
    homework = _collect_homework(state, wilmas)
    return Collected(messages=[*msgs, *news, *schedule, *exams, *notes, *homework], events=exam_events)
