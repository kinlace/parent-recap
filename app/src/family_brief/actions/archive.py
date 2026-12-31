from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .. import held_back, languages, reminders, same_day, whole_file
from ..brief import Brief, EarlierBrief, KidSection, RunNotes, from_archive, to_archive
from ..brief_text import PRODUCT_NAME, BriefText
from ..collectors.base import Message
from ..config import Config, ReReminders
from ..reminders import Settled
from ..summarize import third_parties
from ..week_ahead import NIGHTS_BACK, EarlierNight

log = logging.getLogger(__name__)

HELD_BACK_LIST = "held-back-list.txt"  # ai-filter-report --held-back's list, in the archive folder


def write(cfg: Config, date_str: str, messages: list[Message], brief: Brief, notes: RunNotes,
          calendar_created: list[dict], delivered: bool = True) -> Path:
    """Archives the Brief of `date_str` and its Messages, one evening a day: a second Brief that day,
    as on the day a Household signs up, is added to what the day's file has (same_day, #1414)."""
    out_dir = cfg.archive.resolved_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    md_path = out_dir / f"{date_str}.md"
    json_path = out_dir / f"{date_str}.raw.json"

    # A Hosted Household's archive keeps a Held-back Message only as the Brief lists it (ADR 0057).
    held = set(notes.held_back or []) if cfg.hosted else set()
    evening = _with_the_days_earlier(cfg, json_path, same_day.Evening(
        [held_back.as_listed(m) if m.external_id in held else m.to_dict() for m in messages],
        brief, notes, calendar_created, delivered))
    raw = json.dumps(
        {
            # With its zone, so the Agent Connector's as_of says it as every other time (#1222).
            "generated_at": datetime.now(ZoneInfo(cfg.timezone)).isoformat(timespec="seconds"),
            "messages": evening.messages,
            "summary": to_archive(evening.brief, evening.notes),
            "calendar_created": evening.created,
            "delivered": evening.delivered,
        },
        ensure_ascii=False, indent=2,
    )
    md = _render_markdown(languages.text(cfg, cfg.brief_language()), date_str, evening.brief, evening.created,
                          [Message.from_dict(m) for m in evening.messages])
    _write_whole({json_path: raw, md_path: md})
    return md_path


def _with_the_days_earlier(cfg: Config, path: Path, tonight: same_day.Evening) -> same_day.Evening:
    """`tonight` joined to the evening its day's file at `path` already has, or as it is when there
    is none, or none that can be read: a damaged file never stops tonight's."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        # JSON can hold half a character (a lone surrogate), which no file can be written with.
        data = json.loads(json.dumps(data, ensure_ascii=False).encode("utf-8", "replace"))
        return same_day.join(_archived_evening(data), tonight,
                             reminders.prefixes_of(languages.text(cfg, cfg.brief_language())))
    except FileNotFoundError:
        return tonight
    except Exception as e:  # noqa: BLE001 - tonight's Brief is archived without it
        log.warning("Couldn't read what %s already had, so it is written again without it: %s",
                    path.name, type(e).__name__)
        return tonight


def _archived_evening(data: dict[str, Any]) -> same_day.Evening:
    """An archived evening, whichever version wrote it, without the parts that aren't as any did."""
    brief, notes = from_archive(data.get("summary"))
    if not isinstance(notes.held_back, list):
        notes.held_back = None
    if not isinstance(notes.coverage, dict):
        notes.coverage = None
    messages, created = ([x for x in found if isinstance(x, dict)] if isinstance(found, list) else []
                         for found in (data.get("messages"), data.get("calendar_created")))
    return same_day.Evening([m for m in messages if _is_message(m)], brief, notes,
                            [c for c in created if c.get("title") and c.get("start")],
                            data.get("delivered") is not False)


def _is_message(data: dict[str, Any]) -> bool:
    try:
        Message.from_dict(data)
    except (KeyError, TypeError, ValueError):
        return False
    return True


def _write_whole(texts: dict[Path, str]) -> None:
    """Writes each file's text, all of them beside their places first, so a full disk or a run that
    stops leaves no half evening under its own name (#1402)."""
    partials = {path: path.with_name(f"{path.name}.partial") for path in texts}
    try:
        for path, text in texts.items():
            partials[path].write_text(text, encoding="utf-8")
        for path, partial in partials.items():
            whole_file.put(partial, path)
    except BaseException:
        for partial in partials.values():
            partial.unlink(missing_ok=True)
        raise


def brief_markdown(cfg: Config, date_str: str, brief: Brief, calendar_created: list[dict]) -> str:
    """An evening's Brief as its `.md` file has it, without the list of the evening's messages."""
    return _render_markdown(languages.text(cfg, cfg.brief_language()), date_str, brief, calendar_created, [])


def _render_markdown(t: BriefText, date_str: str, brief: Brief,
                     calendar_created: list[dict], messages: list[Message]) -> str:
    lines: list[str] = [f"# {PRODUCT_NAME} · {date_str}", ""]

    if brief.personal:  # first, as in the Brief (#1226); one held back keeps only its sender and link
        lines += [f"## {t.personal_notes}", ""]
        for n in brief.personal:
            head = " · ".join(x for x in (n.kid, n.source, n.sender) if x)
            text = "🔒" if n.held_back else n.text or t.no_subject
            lines.append(f"- **{head}** {text}" + (f" {n.link}" if n.link else ""))
        lines.append("")

    if brief.digest:
        lines += [t.archive_digest, "", brief.digest, ""]

    for kid in brief.kids:
        lines.append(f"### {kid.kid or '(unknown)'}")
        if kid.notices:
            lines.append(t.archive_notices)
            lines += [f"- {n.text}" for n in kid.notices]
            lines.append("")
        if kid.action_items:
            lines.append(t.archive_action_items)
            for a in kid.action_items:
                when_who = ", ".join(x for x in (t.due.format(date=a.by) if a.by else t.no_date, a.who or "") if x)
                lines.append(f"- [ ] {a.what}  _({when_who})_")
            lines.append("")

    for g in brief.groups:
        lines += [f"### 💬 {g.group}", "", g.text, ""]

    if calendar_created:
        lines += [t.archive_new_events, ""]
        for ev in calendar_created:
            lines.append(f"- **{ev['title']}** @ {ev['start']}" + (f" — {ev['kid']}" if ev.get('kid') else ""))
        lines.append("")

    if messages:
        lines += [t.archive_messages, ""]
        for m in messages:
            lines.append(f"- `{m.source}` {m.timestamp.isoformat()} "
                         f"**{m.subject or m.chat_name or ''}** "
                         f"<{m.sender or ''}>")
        lines.append("")

    return "\n".join(lines)


def recent_points(cfg: Config, today: str, days: int = 3) -> list[EarlierBrief]:
    """Notices and to-dos from the previous few nights' briefs, oldest first. Tonight's summary
    uses them to stay consistent with what it already said and to re-remind a to-do on the
    evening before it is due (#1051). An older night, back as far as the Week Ahead reads, gives
    only its to-dos not yet due, so one told a week ahead still comes again on its eve, or with
    `re_reminders: daily` (#1054) every evening, and tonight's Messages can settle it (#1435). It
    also gives its notices that name tomorrow's date (#1272): a day's special school hours, told
    weeks ahead, then still beat the timetable on the evening before.
    Briefs that were never delivered are skipped: the parents were not told, and their Messages
    come round again tonight. Archives from before the flag count as delivered. A to-do that a
    later evening's Messages settled is left out (#1435). The last may be of today: the to-dos of a
    Brief already sent today, which tonight's Messages can settle too; the model isn't told its
    points otherwise. Each night's
    `third_parties` are the people its Messages came from, for the AI filter, not for the model."""
    base = date.fromisoformat(today)
    tomorrow = base + timedelta(days=1)
    recent = (base - timedelta(days=days)).isoformat()
    out: list[EarlierBrief] = []
    for day, brief, data in _delivered(cfg, today, max(days, NIGHTS_BACK), with_today=True):
        kids = brief.kids if recent <= day < today else [
            KidSection(k.kid, [n for n in k.notices if day < today and names_day(n.text, tomorrow)],
                       [a for a in k.action_items if reminders.comes_again(a, today, "daily")])
            for k in brief.kids]
        kids = [k for k in kids if k.notices or k.action_items]
        if kids:
            out.append(EarlierBrief(day, kids, third_parties(cfg, data.get("messages") or [])))
    return out


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def names_day(text: str, day: date) -> bool:
    """Whether `text` names `day` by its day and month, as the model writes a date in the Brief's
    languages: 2026-12-16, 16.12., 12月16日, 16 Dec, December 16th. A weekday alone or a range
    (14.–18.12.) doesn't name it."""
    d, m = day.day, day.month
    month = _MONTHS[m - 1]
    return any(re.search(p, text, re.IGNORECASE) for p in (
        rf"(?<!\d){day.isoformat()}(?!\d)",
        rf"(?<![\d.:–-])0?{d}\.\s?0?{m}\.(?:\d{{4}})?(?!\d)",
        rf"(?<!\d)0?{m}\s*月\s*0?{d}\s*[日号號]",
        rf"(?<!\d)0?{d}(?:st|nd|rd|th)?\.?\s+(?:of\s+)?{month}[a-z]*\b",
        rf"\b{month}[a-z]*\.?\s+0?{d}(?:st|nd|rd|th)?(?!\d)",
    ))


def earlier_nights(cfg: Config, today: str, days: int = NIGHTS_BACK) -> list[EarlierNight]:
    """The Briefs of the `days` evenings before `today` that reached the parents, each with the
    people its Messages came from, for the Week Ahead (ADR 0053). A Brief never delivered is left
    out, as recent_points leaves it out."""
    return [EarlierNight(day, brief, third_parties(cfg, data.get("messages") or []))
            for day, brief, data in _delivered(cfg, today, days)]


def _delivered(cfg: Config, today: str, days: int, with_today: bool = False) -> list[tuple[str, Brief, dict[str, Any]]]:
    """The evenings of the `days` before `today`, and `with_today` today's own Brief if one was
    already sent, whose Brief reached the parents, oldest first: the
    day, its Brief without the to-dos a later evening settled, and what its file has."""
    base = date.fromisoformat(today)
    out = []
    for i in range(days, -1 if with_today else 0, -1):
        day = (base - timedelta(days=i)).isoformat()
        try:
            data = json.loads((cfg.archive.resolved_dir() / f"{day}.raw.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("delivered") is False:
            continue
        out.append((day, from_archive(data.get("summary"))[0], data))
    return [(day, brief, data) for (day, _, data), brief in zip(
        out, without_settled(cfg, [(day, brief) for day, brief, _ in out], today))]


def without_settled(cfg: Config, evenings: list[tuple[str, Brief]], today: str) -> list[Brief]:
    """The Briefs of the `evenings` (each with its day, oldest first) without the to-dos that a later
    evening's Messages, up to those of `today`, showed done, cancelled or changed (#1435)."""
    t = languages.text(cfg, cfg.brief_language())
    called = reminders.caller(cfg, t)
    settled: list[Settled] = []
    out: list[Brief] = []
    until = date.fromisoformat(today)
    for day, brief in reversed(evenings):
        while until > date.fromisoformat(day):  # every evening after it, one that sent no Brief too
            settled += _read_settled(cfg, until.isoformat())
            until -= timedelta(days=1)
        out.append(reminders.without(brief, settled, t, called))
    return out[::-1]


def write_settled(cfg: Config, date_str: str, settled: list[Settled]) -> None:
    """Keeps the earlier to-dos that the Messages of `date_str` settled, beside the evening's Brief: in
    a file of its own, since an evening with nothing else to tell sends and archives no Brief. A
    failed write never stops the run: the to-do may then come again. A Brief already sent that day
    loses them too, since it is only the days before that this file is read for."""
    if not settled:
        return
    path = _settled_path(cfg, date_str)
    known = dict.fromkeys([*_read_settled(cfg, date_str), *settled])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_whole({path: json.dumps([{"kid": s.kid, "by": s.by, "what": list(s.told)} for s in known],
                                       ensure_ascii=False, indent=2)})
    except OSError as e:
        log.warning("Couldn't keep which to-dos were settled tonight: %s", type(e).__name__)
    _settle_in_the_days_brief(cfg, cfg.archive.resolved_dir() / f"{date_str}.raw.json", settled)


def _settle_in_the_days_brief(cfg: Config, path: Path, settled: list[Settled]) -> None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        brief, notes = from_archive(data["summary"])
        t = languages.text(cfg, cfg.brief_language())
        left = reminders.without(brief, settled, t, reminders.caller(cfg, t))
        if left != brief:
            data["summary"] = to_archive(left, notes)
            _write_whole({path: json.dumps(data, ensure_ascii=False, indent=2)})
    except FileNotFoundError:
        return
    except Exception as e:  # noqa: BLE001 - as a damaged file never stops tonight's Brief
        log.warning("Couldn't take the settled to-dos out of %s: %s", path.name, type(e).__name__)


def _settled_path(cfg: Config, day: str) -> Path:
    return cfg.archive.resolved_dir() / f"{day}.settled.json"


def _read_settled(cfg: Config, day: str) -> list[Settled]:
    try:
        entries = json.loads(_settled_path(cfg, day).read_text(encoding="utf-8"))
        return [Settled(e["kid"], str(e["by"]), tuple(map(str, e["what"]))) for e in entries]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.warning("Couldn't read which to-dos were settled on %s: %s", day, type(e).__name__)
        return []


# An evening's Brief, its messages and the to-dos they settled, or a weekend's Picks, named by the
# day they are for, and what a run killed while writing them (_write_whole) left.
_DATED = re.compile(r"^(\d{4}-\d{2}-\d{2})\.(md|raw\.json|settled\.json|json)(?:\.partial)?$")
# A log line as the program's logging starts it (__main__); the lines after it without one, such as
# a traceback's, are its own.
_LOGGED_AT = re.compile(rb"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


def prune(cfg: Config) -> int:
    """Deletes what a Hosted Household's archive holds from more than `archive.keep_days` days ago
    (ADR 0057): each evening's Brief and messages and each weekend's Picks dated before then, the
    log lines written before then, and a log file not written to since. Only those: anything else
    in the folders, such as a program kept beside the archive, stays. A family's own computer keeps
    its archive, so there it deletes nothing. Returns how many files it deleted or shortened."""
    if not cfg.hosted:
        return 0
    today = datetime.now(ZoneInfo(cfg.timezone)).date()  # the Household's, as the archive is dated
    oldest_day = (today - timedelta(days=cfg.archive.keep_days)).isoformat()
    cutoff = datetime.now() - timedelta(days=cfg.archive.keep_days)  # the log lines' own clock
    pruned = 0
    for folder in dict.fromkeys((cfg.archive.resolved_dir(), cfg.weekend_events.resolved_dir())):
        for path in _files(folder):
            if (m := _DATED.match(path.name)) and m.group(1) < oldest_day:
                path.unlink()
                pruned += 1
    for path in _files(cfg.archive.resolved_dir() / "logs", recursive=True):
        pruned += _prune_log(path, cutoff)
    return pruned


def strip_held_back(cfg: Config) -> int:
    """Strips the Held-back Messages a Hosted Household's archive kept whole, as versions before
    #1133 did, to what the Brief listed of them (held_back.as_listed, ADR 0057): those each
    evening's summary names as held back. An evening with none left to strip stays as it is, so
    after the first run this changes nothing. A family's own computer keeps its messages whole.
    Returns how many evenings it rewrote. The list `ai-filter-report --held-back` wrote, which
    quotes the text around each one's sensitive word, goes too."""
    if not cfg.hosted:
        return 0
    (cfg.archive.resolved_dir() / HELD_BACK_LIST).unlink(missing_ok=True)
    stripped = 0
    for path in _files(cfg.archive.resolved_dir()):
        if (m := _DATED.match(path.name)) and m.group(2) == "raw.json":
            try:
                stripped += _strip_evening(path)
            except Exception as e:  # noqa: BLE001 - the other evenings are still stripped
                log.warning("Couldn't strip the held-back messages of %s: %s", path.name, e)
    return stripped


def _strip_evening(path: Path) -> bool:
    """Strips one evening's Held-back Messages kept whole, as strip_held_back says, and whether it
    rewrote the file. One it can't read is left as it is: none of its messages is known to be held
    back."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        held = set(data["summary"].get("_held_back") or [])
        messages = data["messages"]
    except (ValueError, TypeError, KeyError, AttributeError):
        return False
    whole = [i for i, m in enumerate(messages or []) if isinstance(m, dict) and m.get("external_id") in held
             and not held_back.kept_as_held_back(Message.from_dict(m))]
    if not whole:
        return False
    for i in whole:
        messages[i] = held_back.as_listed(Message.from_dict(messages[i]))
    temporary = path.with_name(f".{path.name}.stripping")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.chmod(path.stat().st_mode & 0o777)
    temporary.replace(path)  # never half an evening, should the run stop here
    return True


def _files(folder: Path, recursive: bool = False) -> list[Path]:
    """The plain files in `folder`, never through a link, so nothing outside it is touched."""
    if not folder.is_dir() or folder.is_symlink():
        return []
    found = folder.rglob("*") if recursive else folder.iterdir()
    return [p for p in found if p.is_file() and not p.is_symlink()]


def _prune_log(path: Path, cutoff: datetime) -> int:
    """Drops the lines of the log at `path` written before `cutoff`, or the file, when it has none
    since. A file whose lines carry no time, such as a model's reply kept to look into, goes by
    when it was last written. Shortened in place, so a job writing to it now goes on writing."""
    lines = path.read_bytes().splitlines(keepends=True)
    times = [(i, m.group(1).decode()) for i, line in enumerate(lines) if (m := _LOGGED_AT.match(line))]
    written_since = datetime.fromtimestamp(path.stat().st_mtime) >= cutoff
    if not times:
        recent = 0 if written_since else len(lines)
    else:
        recent = next((i for i, at in times if datetime.fromisoformat(at) >= cutoff), len(lines))
    if recent == len(lines) and not written_since:
        path.unlink()
        return 1
    if recent == 0:
        return 0
    with path.open("r+b") as f:
        f.write(b"".join(lines[recent:]))
        f.truncate()
    return 1


def has_re_reminder(points: list[EarlierBrief], today: str, re_reminders: ReReminders = "once") -> bool:
    """Whether tonight's Brief re-reminds an earlier to-do: one due tomorrow (#1051), or with
    `re_reminders` daily one due tomorrow or later (#1054), so a quiet night still sends a Brief."""
    return any(reminders.comes_again(item, today, re_reminders) for day in points if day.date < today
               for kid in day.kids for item in kid.action_items)
