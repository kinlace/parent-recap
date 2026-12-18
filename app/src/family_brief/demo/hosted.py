"""The Demo Household (ADR 0058, #1155): a Hosted Household with made-up Kids and no Source, kept
for ChatGPT's app reviewers, our own end-to-end tests and videos to use the hosted Agent Connector
without a real family.

`signup demo` makes it, through `signup household` run as its own user with `{"demo": true}`,
which calls `create`: its config, marked `hosted` and `demo`, has the two Kids of hosted.yaml, one
Recipient, DEMO_ADDRESS, which no Brief is ever sent to, the gateway as its AI with no Gateway Key,
and no Source; its archive is written at once, and its evening job is installed at JOB_AT, just
after midnight. That job, `parent-recap run` as every Household's is, writes the archive again
instead of running the evening run (`write`): hosted.yaml's evenings, dated from today, each as
the evening run archives one, and nothing else of the archive's, so it always has the last week's
evenings and what is coming up in the next. No Source is read, no model is called and nothing is
sent. The run's state says the archive's Sources, Wilma and MyClub, were read just now, so
`list_sources` names them.

Its Live Reads (ADR 0063, #1256) answer from hosted.yaml too, as its refresh does, and read no
Wilma: `school_record` gives what `school_record` here makes up, dated from the day it is asked,
and `open` gives a printout's or a news item's attachment's text from `printout` and `news_file`;
its messages and news items open from its archive.

Only the Demo Household may sign in to the hosted Agent Connector with a password
(agent_oauth.py), which `sudo admin demo password` sets.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from .. import held_back
from ..actions import archive
from ..agent_grants import DEMO_ADDRESS
from ..brief import from_archive
from ..collectors.base import Message
from ..collectors.wilma import Download, SchoolRecord
from ..config import Config
from ..state import State
from . import day

log = logging.getLogger(__name__)

ARCHIVE = Path(__file__).with_name("hosted.yaml")
# The Sources its archive is made of, which list_sources names (agent_connector.py).
SOURCES = ("wilma", "myclub")
# When its job writes the archive: just after midnight, so the archive is dated from the day.
JOB_AT = "00:05"
EVENING = time(21, 0)  # when each of its evenings was archived
_EN_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_EN_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_DAY = re.compile(r"\{(en|iso):([+-]?\d+w?)\}")
_DATED = re.compile(r"\d{4}-\d{2}-\d{2}\.(raw\.json|md)")


def config(address: str = DEMO_ADDRESS) -> dict[str, Any]:
    """The Demo Household's config, as `create` writes it."""
    data = yaml.safe_load(ARCHIVE.read_text(encoding="utf-8"))
    hour, minute = JOB_AT.split(":")
    return {"timezone": "Europe/Helsinki", "summary_language": "en", "city": "Espoo", "hosted": True,
            "demo": True, "kids": data["kids"],
            "email": {"enabled": True, "to": [{"address": address, "language": "en"}]},
            "llm": {"backend": "gateway"}, "wilma": {"enabled": False}, "whatsapp": {"enabled": False},
            "imessage": {"enabled": False}, "google_calendar": {"mode": "ics"},
            "updates": {"enabled": False}, "run_report": {"enabled": False},
            "schedule": {"daily_hour": int(hour), "daily_minute": int(minute)}}


def _written(today: date, text: str) -> str:
    """`text` with each {en:+2w} as an English message writes that day and each {iso:+2w} as a
    date."""
    def one(m: re.Match[str]) -> str:
        d = day(today, m[2])
        if m[1] == "iso":
            return d.isoformat()
        return f"{_EN_WEEKDAYS[d.weekday()]} {d.day} {_EN_MONTHS[d.month - 1]}"
    return _DAY.sub(one, text)


def _filled(today: date, value: Any) -> Any:
    """`value` with each text in it written for `today`."""
    if isinstance(value, str):
        return _written(today, value).strip()
    if isinstance(value, list):
        return [_filled(today, v) for v in value]
    if isinstance(value, dict):
        return {k: _filled(today, v) for k, v in value.items()}
    return value


def _at(today: date, item: dict[str, Any], zone: ZoneInfo) -> datetime:
    return datetime.combine(day(today, item["day"]), time.fromisoformat(item.get("time") or "00:00"), zone)


def evenings(now: datetime, timezone: str) -> dict[str, dict[str, Any]]:
    """hosted.yaml's evenings as the archive keeps them, by their day, dated from `now`'s day in
    `timezone`, the Household's."""
    zone = ZoneInfo(timezone)
    today = now.astimezone(zone).date()
    data = yaml.safe_load(ARCHIVE.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for evening in data["evenings"]:
        on = day(today, -int(evening["evening"]))
        held: list[str] = []
        messages = []
        for m in evening.get("messages") or []:
            message = Message(source=m["source"], external_id=str(m["id"]), timestamp=_at(today, m, zone),
                              sender=m.get("sender"), subject=_filled(today, m.get("subject")),
                              body=_filled(today, m["body"]), chat_name=m.get("chat"), kid_hint=m.get("kid"),
                              metadata=_filled(today, {**(m.get("metadata") or {}), **_files(m)}))
            if m.get("held_back"):  # as a Hosted Household's archive keeps one (ADR 0057)
                held.append(message.external_id)
                messages.append(held_back.as_listed(message))
            else:
                messages.append(message.to_dict())
        created = [{"title": e["title"], "start": _at(today, e, zone).isoformat() if e.get("time")
                    else day(today, e["day"]).isoformat(), "kid": e.get("kid"), "source": e["source"],
                    "external_id": e["id"], **({"location": e["location"]} if e.get("location") else {})}
                   for e in evening.get("events") or []]
        brief = _filled(today, evening.get("brief") or {})
        summary = {"per_kid": [{**({"kid": k["kid"]} if k.get("kid") else {}),
                                "notices": [{"text": n} for n in k.get("notices") or []],
                                "action_items": k.get("action_items") or []} for k in brief.get("kids") or []],
                   "calendar_events": [], "message_digest": brief.get("digest") or "",
                   "_coverage": {s: {"count": sum(1 for m in messages if m["source"] == s)
                                     + sum(1 for c in created if c["source"] == s), "error": None}
                                 for s in SOURCES},
                   "_held_back": held}
        out[on.isoformat()] = {"generated_at": datetime.combine(on, EVENING, zone).isoformat(), "messages": messages,
                               "summary": summary, "calendar_created": created, "delivered": True}
    return out


def _files(m: dict[str, Any]) -> dict[str, Any]:
    """A news item's files on Wilma as the archive lists them: each by its number and label."""
    attached = m.get("attachments") or []
    return {"files": [{"number": n, "label": a["label"]} for n, a in enumerate(attached, 1)]} if attached else {}


def school_record(now: datetime, timezone: str) -> SchoolRecord:
    """What the Demo Household's school_record reads, made up (hosted.yaml): its Kids' graded exams
    and lesson notes dated from `now`'s day in `timezone`, their gradebooks and their printouts, as
    the wilma CLI gives them."""
    today = now.astimezone(ZoneInfo(timezone)).date()
    grades: list[tuple[dict, dict]] = []
    notes: list[tuple[dict, dict]] = []
    gradebook: list[tuple[dict, dict]] = []
    printouts: list[tuple[dict, dict]] = []
    for kid in yaml.safe_load(ARCHIVE.read_text(encoding="utf-8"))["school_record"]:
        student = {"name": kid["kid"], "studentNumber": kid["student_number"]}
        for listed, items in ((grades, kid.get("grades")), (notes, kid.get("notes"))):
            listed += [(student, {**_filled(today, {k: v for k, v in item.items() if k != "day"}),
                                  "date": day(today, item["day"]).isoformat()}) for item in items or []]
        gradebook += [(student, _filled(today, row)) for row in kid.get("gradebook") or []]
        printouts += [(student, {"id": p["id"], "title": p["title"]}) for p in kid.get("printouts") or []]
    return SchoolRecord(grades=grades, notes=notes, problems=0, gradebook=gradebook, printouts=printouts)


def printout(printout_id: Any, now: datetime, timezone: str) -> Download | None:
    """The Demo Household's printout `printout_id` as open reads it, or None when it has none."""
    data = yaml.safe_load(ARCHIVE.read_text(encoding="utf-8"))
    found = next((p for kid in data["school_record"] for p in kid.get("printouts") or []
                  if p["id"] == printout_id), None)
    return _download(f"{found['title']}.txt", found["text"], now, timezone) if found else None


def news_file(external_id: str, number: int, now: datetime, timezone: str) -> Download | None:
    """The file `number` of the Demo Household's news item `external_id` as open reads it, or None
    when it has none."""
    data = yaml.safe_load(ARCHIVE.read_text(encoding="utf-8"))
    for evening in data["evenings"]:
        for m in evening.get("messages") or []:
            attached = m.get("attachments") or []
            if str(m["id"]) == external_id and 1 <= number <= len(attached):
                return _download(attached[number - 1]["label"], attached[number - 1]["text"], now, timezone)
    return None


def _download(label: str, text: str, now: datetime, timezone: str) -> Download:
    data = _filled(now.astimezone(ZoneInfo(timezone)).date(), text).encode("utf-8")
    return Download(label=label, content_type="text/plain", size=len(data), data=data)


def write(cfg: Config, now: datetime) -> int:
    """The Demo Household's job: its archive written again, dated from `now`, every other evening
    of it deleted, and its state saying its Sources were read now."""
    folder = cfg.archive.resolved_dir()
    folder.mkdir(parents=True, exist_ok=True)
    wanted = evenings(now, cfg.timezone)
    for on, data in wanted.items():
        (folder / f"{on}.raw.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        brief, _ = from_archive(data["summary"])
        (folder / f"{on}.md").write_text(archive.brief_markdown(cfg, on, brief, data["calendar_created"]),
                                         encoding="utf-8")
    for path in folder.iterdir():
        if _DATED.fullmatch(path.name) and path.name.split(".")[0] not in wanted:
            path.unlink(missing_ok=True)
    state = State(cfg.resolved_state_path())
    state.mark_run_now()
    state.mark_caught_up_now(read=SOURCES)
    state.save()
    log.info("The Demo Household's archive was written for %d evenings up to %s", len(wanted), max(wanted))
    return 0


def create(config_path: Path) -> dict[str, Any]:
    """Makes this user's Household the Demo Household: its config, its archive and its job. What
    `signup household` prints."""
    from .. import ops
    from ..setup_report import outcome
    from ..setup_save import _write_private
    from ..system import jobs
    _write_private(config_path, yaml.safe_dump(config(), allow_unicode=True, sort_keys=False))
    cfg = Config.load(config_path)
    write(cfg, datetime.now(ZoneInfo(cfg.timezone)))
    try:
        ops.install_jobs(cfg)
    except jobs.NotStarted as e:
        return outcome("jobs-not-installed", reason=str(e))
    return outcome("created")
