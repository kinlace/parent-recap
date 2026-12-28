"""The evening run's pure core: tonight's Brief, its coverage, Held-back list and each language's
text in, the mails and iMessages that go out to each Recipient out. Nothing here reads or writes
anything; run.py gathers what goes in and sends what comes out."""
from __future__ import annotations

import html as _h
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Callable, Literal, Union
from zoneinfo import ZoneInfo

from . import recent_weeks, week_ahead, weekdays, wilma_egress
from . import sources as source_registry
from .actions import ics as ics_action
from .brief import ActionItem, Brief, PersonalNote
from .brief_text import (MAINTAINERS, PRODUCT_NAME, SIGNIN_PAGE, TEXT, BriefText, recommend_link, reviewed_language,
                         settings_help, video_help)
from .collectors.base import UNREADABLE_MESSAGE, CalendarEvent, failed_sign_in
from .utils.dates import to_local

if TYPE_CHECKING:  # update.py's note is plain data; the module itself reaches the network
    from .update import BriefNote


@dataclass(frozen=True)
class Mail:
    """One email, to the Recipients who read one language."""
    to: list[str]
    subject: str
    text: str
    html: str
    attachments: list[tuple[str, bytes, str]] = field(default_factory=list)


@dataclass(frozen=True)
class IMessage:
    """The plain-text Brief, in the Brief's language, to every iMessage Recipient."""
    to: list[str]
    text: str


Outgoing = Union[Mail, IMessage]

_HTML_PAGE = "<html><body style='font-family:-apple-system,Helvetica,Arial;font-size:14px'>"


# ── What the Brief says about its Sources

def source_name(source: str, t: BriefText) -> str:
    """What the Brief calls `source` in its language: a Source by its label, or the Google
    Calendar a conflict Notice cites (citations.py)."""
    return "Calendar" if source == "calendar" else source_registry.label_of(source, t.code)


# A host name, an address or a path in an error: a word with a dot or a slash inside it.
_ADDRESS = re.compile(r"\S*[./]\S+")


def problem(err: str) -> Literal["unreadable", "pairing", "permission", "login", "unreachable",
                                 "other"]:
    """What kind of error a Source reported, for what the Brief, or the Agent Connector's refresh,
    says about it."""
    if err.startswith(UNREADABLE_MESSAGE):
        return "unreadable"
    if wilma_egress.UNREACHABLE in err:  # the hosted server's way to Wilma was down (ADR 0046)
        return "unreachable"
    if err == source_registry.NEEDS_PAIRING:
        return "pairing"
    low = err.lower()
    if "operation not permitted" in low or "permission" in low:
        return "permission"
    # A "login" in an address says where, not what: login.socialschools.eu can also time out (#1406).
    if "authenticationfailed" in low or "invalid credentials" in low or "login" in _ADDRESS.sub(" ", low):
        return "login"
    return "other"


def _short_reason(err: str, t: BriefText) -> str:
    if failed := failed_sign_in(err):  # one sign-in of several, such as one of two Wilmas
        place, why = failed
        return f"{place}: {_short_reason(why, t)}"
    return {"unreadable": t.message_unreadable,  # without the Message's id and the error, which are for the log
            "pairing": t.needs_pairing,
            "permission": t.permission_denied,
            "login": t.login_failed,
            "unreachable": t.unreachable}.get(problem(err)) or err.splitlines()[0][:60]


def _coverage_note(coverage: dict[str, dict], t: BriefText, hosted: bool) -> str:
    """One line saying what was read tonight, plus a warning for any source that failed, and for
    a Hosted Household which Sources it can't have, so their absence isn't taken for quiet."""
    if not coverage:
        return ""
    read, missed = [], []
    for source, c in coverage.items():
        name = source_name(source, t)
        counts_events = source_registry.named(source).counts_events
        counted = (t.events if counts_events else t.messages)(c["count"])
        if c.get("messages"):  # a Source that counts its events, with Messages tonight too
            counted = t.sources_sep.join((t.messages_with_events(c["messages"]), counted))
        read.append(f"{name} {counted}")
        if c["error"] and c.get("since"):  # a Source not read since then, in the Household's time
            missed.append(t.not_read_since.format(source=name, when=t.at(datetime.fromisoformat(c["since"])),
                                                  reason=_short_reason(c["error"], t)))
        elif c["error"]:
            missed.append((t.partly_read if c["count"] or c.get("messages") else t.not_read)
                          .format(source=name, reason=_short_reason(c["error"], t)))
        elif c.get("not_connected_since"):  # a Linked Device a day or more without a connection (#1139)
            missed.append(t.not_connected_since.format(
                source=name, when=t.at(datetime.fromisoformat(c["not_connected_since"]))))
    note = t.read_tonight.format(counts=" · ".join(read))
    if missed:
        note += "\n" + t.may_be_incomplete.format(missed=t.missed_sep.join(missed))
    if hosted:  # a night with other news says too where a refused sign-in is replaced (ADR 0067)
        note += "".join("\n" + _replace_sign_in(s, t) for s, c in coverage.items()
                        if c["error"] and _replaceable(s, c["error"]))
    if hosted and (not_read := [s.name for s in source_registry.not_hosted() if s.name not in coverage]):
        note += "\n" + t.not_hosted(len(not_read), sources=_listed([source_name(s, t) for s in not_read], t))
    return note


def _listed(names: list[str], t: BriefText) -> str:
    """`names` as a list in prose: "A, B and C", not "A and B and C" as `sources_sep` alone gives."""
    if len(names) < 3:
        return t.sources_sep.join(names)
    return t.sources_sep.join((t.missed_sep.join(names[:-1]), names[-1]))


def nothing_read_text(coverage: dict[str, dict], t: BriefText, assistant: str, hosted: bool) -> str:
    """The short Brief of a night when no Source could be read: each Source's problem and its fix."""
    lines = [t.nothing_read]
    for source, c in coverage.items():
        lines.append(t.source_problem.format(
            source=source_name(source, t), reason=_short_reason(c["error"], t).rstrip(".。 "),
            fix=_fix(source, c["error"], t, assistant, hosted, lasting=False)))
    return "\n".join(lines)


def _replaceable(source: str, err: str) -> bool:
    """Whether `err` is a refused sign-in a Hosted Household can replace itself (ADR 0067)."""
    return source in ("wilma", "eepos", "evaka") and problem(err) == "login"


def _replace_sign_in(source: str, t: BriefText) -> str:
    return t.hosted_fix_login.format(source=source_name(source, t), link=SIGNIN_PAGE)


def _fix(source: str, err: str, t: BriefText, assistant: str, hosted: bool, lasting: bool) -> str:
    """What the parents can do about a Source's error, one that is `lasting` or a first one. A
    Hosted Household has no `assistant` to tell: it writes to the maintainers (#1359), or replaces
    a refused sign-in on a page of its own (ADR 0067)."""
    if hosted and _replaceable(source, err):
        return _replace_sign_in(source, t)
    if hosted:
        fixes = {}
        other = t.hosted_fix_failing if lasting else t.hosted_fix_other
    else:
        fixes = {"login": t.fix_login, "permission": t.fix_permission, "pairing": t.fix_pairing}
        other = t.fix_failing if lasting else t.fix_other
    fix = {**fixes, "unreachable": t.fix_unreachable}.get(problem(err), other)
    return fix.format(assistant=assistant, source=source_name(source, t), address=MAINTAINERS)


def still_failing_text(failing: dict[str, dict], t: BriefText, assistant: str, hosted: bool) -> str:
    """The short Brief of a quiet night when a Source keeps failing: each of the `failing` ones,
    since when, as the coverage line says it, and its fix. Each is its coverage with a `since`."""
    lines = [t.still_failing]
    for source, c in failing.items():
        # One Message that couldn't be read leaves the rest of its Source read, though it gave none.
        partly = c["count"] or c.get("messages") or problem(c["error"]) == "unreadable"
        what = (t.partly_read_since if partly else t.not_read_since).format(
            source=source_name(source, t), when=t.at(datetime.fromisoformat(c["since"])),
            reason=_short_reason(c["error"], t).rstrip(".。 "))
        lines.append(t.failing_source.format(
            problem=what, fix=_fix(source, c["error"], t, assistant, hosted, lasting=True)))
    return "\n".join(lines)


def nothing_read(coverage: dict[str, dict], date_str: str, assistant: str, t: BriefText,
                 readers: list[tuple[BriefText, list[str]]], write_to: str | None,
                 imessage_to: list[str], hosted: bool = False) -> list[Outgoing]:
    """What goes out on a night when no Source could be read: a mail to the Recipients of each
    language among the `readers` saying so in it, and the iMessage in the Brief's language `t`.
    Each mail says which version sent it, the hosted one if `hosted`, and what that family can do."""
    return _short_brief(lambda t: nothing_read_text(coverage, t, assistant, hosted), date_str, t, readers, write_to,
                        imessage_to, hosted)


def still_failing(failing: dict[str, dict], date_str: str, assistant: str, t: BriefText,
                  readers: list[tuple[BriefText, list[str]]], write_to: str | None,
                  imessage_to: list[str], hosted: bool = False) -> list[Outgoing]:
    """What goes out on a quiet night when a Source keeps failing, sent as `nothing_read` is."""
    return _short_brief(lambda t: still_failing_text(failing, t, assistant, hosted), date_str, t, readers, write_to,
                        imessage_to, hosted)


def _short_brief(says: Callable[[BriefText], str], date_str: str, t: BriefText,
                 readers: list[tuple[BriefText, list[str]]], write_to: str | None,
                 imessage_to: list[str], hosted: bool) -> list[Outgoing]:
    """A Brief of only the header and what it `says` about the Sources, in each language."""
    def whole(t: BriefText) -> str:
        return f"👨‍👩‍👧‍👦 {PRODUCT_NAME} {_header_date(date_str, t)}\n\n" + says(t)
    out: list[Outgoing] = []
    for reader_t, to in readers:
        note = _linked(says(reader_t), "#a33")
        end = EndNote(reader_t, hosted, unread_sender(reader_t, write_to, hosted))
        out.append(Mail(to=to, subject=f"{PRODUCT_NAME} · {date_str}", text=_with_note(whole(reader_t), end.text()),
                        html=_HTML_PAGE
                        + f"<h2>👨‍👩‍👧‍👦 {PRODUCT_NAME} · {_h.escape(_header_date(date_str, reader_t))}</h2>"
                          f"<p style='color:#a33'>{note}</p>" + end.html() + "</body></html>"))
    if imessage_to:
        out.append(IMessage(imessage_to, whole(t)))
    return out


# ── The pieces of a Brief

def _action_items(brief: Brief) -> list[tuple[str, ActionItem]]:
    """Every Action Item in the Brief, each with its Kid."""
    return [(k.kid or "", a) for k in brief.kids for a in k.action_items]


def _split_action_items(brief: Brief, date_str: str,
                        t: BriefText) -> tuple[list[tuple[str, ActionItem]], list[tuple[str, str | None]]]:
    """Tonight's new Action Items, which the Action Items list, apart from the re-reminders, which
    the Don't Forget block at the end of the Brief lists one short line each: the weekday it is due
    (its date, when that is a week or more away), its Kid and what to do, without the prefix (#1053),
    with the link to its Message, if any.
    A re-reminder is known by the prefix the model starts it with, in `t`'s language or a reviewed
    one (a failed translation's version keeps the original's), longest first. One whose due date
    can't be read gets tomorrow's weekday, the day a re-reminder is due by default, and one without
    a due date says so."""
    prefixes = sorted({t.re_reminder, *(x.re_reminder for x in TEXT.values())}, key=len, reverse=True)
    tomorrow = date.fromisoformat(date_str) + timedelta(days=1)
    new, reminders = [], []
    for kid, a in _action_items(brief):
        prefix = next((p for p in prefixes if a.what.startswith(p)), None)
        if prefix is None:
            new.append((kid, a))
            continue
        try:
            due = date.fromisoformat((a.by or "")[:10])
        except ValueError:
            due = tomorrow
        # Tomorrow and the 5 days after it each have a weekday no other day in the week ahead has,
        # so the weekday is enough; one further off, which re_reminders: daily brings (#1054), says
        # its date, so a Monday a week away doesn't read as tomorrow.
        days_after_tomorrow = (due - tomorrow).days
        day = t.weekdays[due.weekday()] if days_after_tomorrow <= 5 else t.on(due)
        reminders.append((t.dont_forget_item.format(day=day if a.by else t.no_date, kid=kid or t.household,
                                                    what=a.what.removeprefix(prefix).strip()), a.link))
    return new, reminders


def _action_meta(kid: str, a: ActionItem, t: BriefText) -> str:
    """What the Brief says after an Action Item: its Kid, due date or that the message gave none,
    assignee and Sources."""
    by = _due(a.by or "", t)
    source = " · ".join(source_name(s, t) for s in a.source or [])
    return " · ".join(x for x in [f"({kid})" if kid else "", t.due.format(date=by) if by else t.no_date,
                                  a.who or "", source] if x)


def _link_text(link: str | None) -> str:
    """The end of an Action Item's line in the plain-text Brief: the link to its Message, if any."""
    return f" · {link}" if link else ""


def _link_html(link: str | None, t: BriefText) -> str:
    return f' · <a href="{_h.escape(link)}">{_h.escape(t.held_back_open)}</a>' if link else ""


@dataclass(frozen=True)
class HeldBack:
    """A Held-back Message as the Brief lists it, without the AI (ADR 0013): its Source, sender and
    subject (for a Source whose messages have none, such as WhatsApp, its group, listed first), and
    the link to read it at its Source."""
    source: str
    sender: str
    subject: str | None
    link: str | None
    group_first: bool = False

    def label(self, t: BriefText) -> str:
        subject = self.subject or t.no_subject
        about = [subject, self.sender] if self.group_first else [self.sender, subject]
        return " · ".join(x for x in [self.source_label(t), *about] if x)

    def source_label(self, t: BriefText) -> str:
        return source_name(self.source, t)


def _held_back_lines(held: list[HeldBack], t: BriefText, assistant: str) -> list[str]:
    """The plain-text Brief's list of Held-back Messages, or nothing on a night without one."""
    if not held:
        return []
    return [t.held_back, t.held_back_note.format(assistant=assistant),
            *(f"• {h.label(t)} · {h.link or t.held_back_read_in.format(source=h.source_label(t))}" for h in held)]


def _personal_head(n: PersonalNote, t: BriefText) -> str:
    """A Personal Note's first line: its Kid, Source and sender."""
    return " · ".join(x for x in (n.kid, source_name(n.source, t) if n.source else None, n.sender) if x)


def _personal_text(n: PersonalNote, t: BriefText, assistant: str) -> str:
    """What a Personal Note says: the model's summary, or for the program's line the message's
    subject, or for one held back, that it was."""
    if n.held_back:
        return t.personal_held_back.format(assistant=assistant)
    return n.text or (t.no_subject if n.by_program else "")


def _personal_lines(brief: Brief, t: BriefText, assistant: str) -> list[str]:
    """The plain-text Brief's Personal Notes, each Kid's together, or nothing on a night without one."""
    if not brief.personal:
        return []
    lines = [t.personal_notes]
    for n in brief.personal:
        where = n.link or (t.held_back_read_in.format(source=source_name(n.source, t)) if n.source else "")
        lines += [f"• {_personal_head(n, t)}",
                  *(f"  {line}" for line in _personal_text(n, t, assistant).splitlines() if line.strip()),
                  *([f"  {where}"] if where else [])]
    return lines


def _personal_html(brief: Brief, t: BriefText, assistant: str) -> str:
    if not brief.personal:
        return ""
    parts = [f"<h3>{_h.escape(t.personal_notes)}</h3><ul>"]
    for n in brief.personal:
        where = (f'<a href="{_h.escape(n.link)}">{_h.escape(t.held_back_open)}</a>' if n.link
                 else _h.escape(t.held_back_read_in.format(source=source_name(n.source, t))) if n.source else "")
        text = _h.escape(_personal_text(n, t, assistant)).replace("\n", "<br>")
        parts.append(f"<li><b>{_h.escape(_personal_head(n, t))}</b><br>{text}"
                     + (f"<br>{where}" if where else "") + "</li>")
    parts.append("</ul>")
    return "".join(parts)


def _with_checked_weekdays(brief: Brief, created: list[dict], date_str: str,
                           t: BriefText) -> tuple[Brief, list[dict]]:
    """The Brief and its listed events with every weekday the model wrote beside a date made that
    date's own (#1303): the weekday never comes from the model. Every free text the Brief shows,
    the Week Ahead's from earlier Briefs too; the program's own lines already have the right one."""
    tonight = date.fromisoformat(date_str)
    fix = lambda text: weekdays.fixed(text, t.code, tonight) if text else text  # noqa: E731
    kids = [replace(k, notices=[replace(n, text=fix(n.text)) for n in k.notices],
                    action_items=[replace(a, what=fix(a.what)) for a in k.action_items])
            for k in brief.kids]
    brief = replace(brief, digest=fix(brief.digest), kids=kids,
                    groups=[replace(g, text=fix(g.text)) for g in brief.groups],
                    personal=[replace(n, text=fix(n.text)) for n in brief.personal],
                    week=[replace(i, text=fix(i.text), detail=fix(i.detail)) for i in brief.week],
                    recent_weeks=brief.recent_weeks and replace(
                        brief.recent_weeks, entries=[replace(e, text=fix(e.text)) for e in brief.recent_weeks.entries]))
    listed = [{k: fix(v) if k in ("title", "description", "location") and isinstance(v, str) else v
               for k, v in ev.items()} for ev in created]
    return brief, listed


def _header_date(date_str: str, t: BriefText) -> str:
    """Tonight's date at the top of the Brief; the subject keeps it as YYYY-MM-DD, so threads sort."""
    return t.on(date.fromisoformat(date_str))


def _due(by: str, t: BriefText) -> str:
    """An Action Item's due date as the language writes it, or as the model wrote it if it isn't one."""
    try:
        return t.on(date.fromisoformat(by[:10]))  # the date alone, as the archive reads it
    except ValueError:
        return by


def _start(start: str, t: BriefText, tz: str) -> str:
    """An event's start as the language writes it, in the Household's timezone (which a start
    without an offset is already in, as on the calendar). An all-day event's is the date alone."""
    try:
        if len(start) == 10:
            return t.on(date.fromisoformat(start))
        moment = datetime.fromisoformat(start)
    except ValueError:
        return start[:16]
    return t.at(moment.replace(tzinfo=ZoneInfo(tz)) if moment.tzinfo is None else to_local(moment, tz))


def _in_date_order(created: list[dict], tz: str) -> list[dict]:
    """The listed events by their start in the Household's timezone `tz`, whatever Source gave them:
    a day's all-day events before its timed ones, and a start that can't be read last."""
    def when(ev: dict) -> tuple[datetime, bool]:
        start = str(ev.get("start") or "")
        try:
            moment = datetime.fromisoformat(start)
        except ValueError:
            return datetime.max, True
        local = moment if moment.tzinfo is None else to_local(moment, tz).replace(tzinfo=None)
        return local, len(start) > 10
    return sorted(created, key=when)


_HEADING = re.compile(r"#{2,3}\s+(?P<title>.+)"
                      r"|\*\*(?P<kid>[^*]+)\*\*(?P<note>\s*[(（][^()（）]*[)）])?")
_POINT = re.compile(r"\s*[-*•]\s+(\S.*)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")


def _digest_html(digest: str) -> str:
    """The Digest's small Markdown subset as HTML: `##`/`###` lines and lines that are only a
    `**Kid**`, perhaps with a note in brackets (the Fallback's count), become headings, `- `
    lines a list, `**bold**` stays bold. Every piece of text is escaped before any tag goes
    around it, so nothing in a Message can inject HTML."""
    def inline(text: str) -> str:
        return _BOLD.sub(r"<strong>\1</strong>", _h.escape(text.strip()))

    def title(heading: re.Match[str]) -> str:
        if heading["title"]:
            return _BOLD.sub(r"\1", _h.escape(heading["title"].strip()))
        return _h.escape(heading["kid"].strip() + (heading["note"] or ""))
    out: list[str] = []
    block = ""  # the open "p" or "ul", if any
    for line in digest.splitlines() + [""]:
        heading, point = _HEADING.fullmatch(line.strip()), _POINT.fullmatch(line)
        kind = "" if heading or not line.strip() else "ul" if point else "p"
        if block and block != kind:
            out.append(f"</{block}>")
        elif block == "p":
            out.append("<br>")
        if kind and block != kind:
            out.append(f"<{kind}>")
        block = kind
        if heading:
            out.append(f"<h4>{title(heading)}</h4>")
        elif point:
            out.append(f"<li>{inline(point[1])}</li>")
        elif kind:
            out.append(inline(line))
    return "".join(out)


def _shown_digest(brief: Brief, t: BriefText) -> str:
    """The Digest the Brief shows. When the model wrote Notices but no Digest, the Notices stand in
    for it, as the Digest's Markdown grouped by Kid, so a night whose only news is Notices doesn't
    send an empty Brief (#365). On other nights the Notices reach only the archive."""
    if brief.digest:
        return brief.digest
    sections = []
    for kid in brief.kids:
        notices = [f"- {n.text}" for n in kid.notices if n.text]
        if notices:
            sections.append("\n".join([f"**{kid.kid or t.household}**", *notices]))
    return "\n\n".join(sections)


def _group_heading(group: str) -> str:
    """A group digest's heading: the WhatsApp group's own name, the same in every language (#841)."""
    return f"💬 {group}"


def _week_item(item: week_ahead.WeekItem, t: BriefText) -> str:
    """One line of the Week Ahead: an Action Item after the Action Items' mark, an event after its
    time when it has one and with its detail, then its Kid."""
    if item.due:
        head = f"✅ {item.text}"
    else:
        hour, minute = (int(x) for x in item.time.split(":")) if item.time else (None, None)
        when = t.clock.format(hour=hour, minute=minute) + " " if item.time else ""
        head = when + " · ".join(x for x in (item.text, item.detail) if x)
    return head + (f" ({item.kid})" if item.kid else "")


def _school_lines(brief: Brief, t: BriefText) -> list[str]:
    """Each Kid's next school day whose hours differ from the usual ones, in the program's words
    (ADR 0054), or nothing."""
    def hours(start: str, end: str) -> str:
        return "–".join(t.school_time.format(hour=int(x[:2]), minute=int(x[3:])) for x in (start, end))
    return [t.school_hours.format(kid=h.kid or "", date=t.on(h.day), hours=hours(h.start, h.end),
                                  usual=hours(h.usual_start, h.usual_end)) for h in brief.school_hours]


def _week_lines(week: list[week_ahead.WeekItem], t: BriefText) -> list[str]:
    """The plain-text Week Ahead, or nothing when the Brief has none (ADR 0053)."""
    if not week:
        return []
    lines = [t.week_ahead_line]
    for day, shown, more in week_ahead.by_day(week):
        lines.append(t.on(day))
        lines += [f"• {_week_item(i, t)}{_link_text(i.link)}" for i in shown]
        if more:
            lines.append(f"• {t.week_more.format(n=more)}")
    return lines


def _week_html(week: list[week_ahead.WeekItem], t: BriefText) -> str:
    if not week:
        return ""
    parts = [f"<h3>{_h.escape(t.week_ahead)}</h3>"]
    for day, shown, more in week_ahead.by_day(week):
        parts.append(f"<h4>{_h.escape(t.on(day))}</h4><ul>")
        parts += [f"<li>{_h.escape(_week_item(i, t))}{_link_html(i.link, t)}</li>" for i in shown]
        if more:
            parts.append(f"<li style='color:#666'>{_h.escape(t.week_more.format(n=more))}</li>")
        parts.append("</ul>")
    return "".join(parts)


def _recent_entry(e: recent_weeks.Entry, t: BriefText) -> str:
    """One entry of the recent weeks: its Kid, its text, its day or, for a sign-up, its deadline or
    that it isn't known, and when it was sent."""
    when = t.on(e.day) if e.day else ""
    if e.signup:
        when = t.due.format(date=when) if when else t.recent_weeks_no_deadline
    return " · ".join(x for x in (e.kid, e.text, when, t.recent_weeks_sent.format(date=t.on(e.sent))) if x)


def _recent_one_kid(o: recent_weeks.OneKid, t: BriefText) -> str:
    return " · ".join(x for x in (o.kid, t.recent_weeks_one_kid, t.recent_weeks_sent.format(date=t.on(o.sent))) if x)


def _recent_items(recent: recent_weeks.RecentWeeks, t: BriefText) -> list[tuple[str, str | None]]:
    """The recent weeks' lines in order, each with its link: the entries, then the messages that may
    be about one Kid, each kind with how many more there are."""
    out: list[tuple[str, str | None]] = []
    for lines, shown in (([(_recent_entry(e, t), e.link) for e in recent.entries], recent_weeks.SHOWN),
                         ([(_recent_one_kid(o, t), o.link) for o in recent.one_kid], recent_weeks.SHOWN_ONE_KID)):
        out += lines[:shown]
        if len(lines) > shown:
            out.append((t.week_more.format(n=len(lines) - shown), None))
    return out


def _recent_lines(recent: recent_weeks.RecentWeeks | None, t: BriefText) -> list[str]:
    """The plain-text recent weeks, or nothing when the Brief has none (ADR 0066)."""
    if recent is None:
        return []
    return [t.recent_weeks, t.recent_weeks_note,
            *(f"• {line}" + (f" · {link}" if link else "") for line, link in _recent_items(recent, t))]


def _recent_html(recent: recent_weeks.RecentWeeks | None, t: BriefText) -> str:
    if recent is None:
        return ""
    parts = [f"<h3>{_h.escape(t.recent_weeks)}</h3><p style='color:#666'>{_h.escape(t.recent_weeks_note)}</p><ul>"]
    for line, link in _recent_items(recent, t):
        where = f' · <a href="{_h.escape(link)}">{_h.escape(t.held_back_open)}</a>' if link else ""
        parts.append(f"<li>{_h.escape(line)}{where}</li>")
    parts.append("</ul>")
    return "".join(parts)


# A link in the notes of the Brief, made one in its HTML.
_LINK = re.compile(r"https://[^\s<]+")


def _linked(note: str, color: str) -> str:
    """The lines of a note in HTML, each link in it one, in the note's `color`."""
    return _LINK.sub(lambda m: f'<a href="{m[0]}" style=\'color:{color}\'>{m[0]}</a>',
                     _h.escape(note)).replace("\n", "<br>")


def _daily_brief_html(brief: Brief, calendar_created: list[dict],
                      date_str: str, t: BriefText, tz: str, note: str = "", ics_attached: bool = False,
                      coverage: str = "", footer: str = "", top_note: str = "",
                      held_back: list[HeldBack] | None = None, assistant: str = "",
                      end_html: str = "") -> str:
    """Simple HTML rendering of the Brief, safe for Gmail. `top_note` holds the warnings shown
    above the Digest (see _top_note), and `held_back` the Held-back Messages, which were not sent
    to the `assistant`. `end_html` is the Brief's last lines, already HTML (EndNote.html)."""
    brief, calendar_created = _with_checked_weekdays(brief, calendar_created, date_str, t)
    parts = [f"<h2>👨‍👩‍👧‍👦 {PRODUCT_NAME} · {_h.escape(_header_date(date_str, t))}</h2>"]
    if top_note:
        parts.append(f"<p style='color:#a33'>{_linked(top_note, '#a33')}</p>")
    # A message to the Household about one of its Kids comes first of all (#1226).
    parts.append(_personal_html(brief, t, assistant))
    # Held-back Messages come next: the Brief has only their titles, and Wilma already shows
    # them as read, so further down a parent could miss the messages that matter most (#1177).
    if held_back:
        parts.append(f"<h3>{_h.escape(t.held_back)}</h3><p style='color:#666'>"
                     f"{_h.escape(t.held_back_note.format(assistant=assistant))}</p><ul>")
        for h in held_back:
            where = (f'<a href="{_h.escape(h.link)}">{_h.escape(t.held_back_open)}</a>' if h.link
                     else _h.escape(t.held_back_read_in.format(source=h.source_label(t))))
            parts.append(f"<li>{_h.escape(h.label(t))} · {where}</li>")
        parts.append("</ul>")
    digest = _shown_digest(brief, t)
    if digest:
        parts.append(_digest_html(digest))
    if school := _school_lines(brief, t):
        parts.append("<p>" + "<br>".join(_h.escape(line) for line in school) + "</p>")
    for g in brief.groups:
        parts.append(f"<h3>{_h.escape(_group_heading(g.group))}</h3>" + _digest_html(g.text))
    all_actions, reminders = _split_action_items(brief, date_str, t)
    if all_actions:
        parts.append(f"<h3>{t.action_items}</h3><ul>")
        for kid, a in all_actions:
            what = _h.escape(a.what)
            meta = _h.escape(_action_meta(kid, a, t))
            parts.append(f"<li>{what}<small style='color:#666'> {meta}{_link_html(a.link, t)}</small></li>")
        parts.append("</ul>")
    if calendar_created:
        # After a mid-run Google failure the list mixes written events with attached ones.
        mixed = any(ev.get("google_event_id") for ev in calendar_created)
        ics_hint = t.ics_hint_mixed if mixed else t.ics_hint
        parts.append(f"<h3>{t.new_events}</h3>" + (
            f"<p style='color:#666'>{ics_hint}</p>" if ics_attached else "") + "<ul>")
        for ev in _in_date_order(calendar_created, tz):
            title = _h.escape(str(ev.get("title", "")))
            start = _h.escape(_start(str(ev.get("start", "")), t, tz))
            kid = _h.escape(str(ev.get("kid") or ""))
            link = ev.get("htmlLink") or ""
            head = f'<a href="{_h.escape(link)}">{title}</a>' if link else title
            about = _h.escape(_place_and_details(ev))
            parts.append(f"<li>{head} — {start} {('('+kid+')') if kid else ''}"
                         + (f"<br><small style='color:#666'>{about}</small>" if about else "") + "</li>")
        parts.append("</ul>")
    parts.append(_week_html(brief.week, t))
    parts.append(_recent_html(brief.recent_weeks, t))
    if reminders:
        parts.append(f"<h3>{_h.escape(t.dont_forget)}</h3><ul>"
                     + "".join(f"<li>{_h.escape(line)}{_link_html(link, t)}</li>" for line, link in reminders)
                     + "</ul>")
    if note:
        parts.append(f"<p style='color:#a33'>{'<br>'.join(_h.escape(line) for line in note.splitlines())}</p>")
    if coverage:
        parts.append(f"<p style='color:#888;font-size:12px'>{_linked(coverage, '#888')}</p>")
    if footer:
        parts.append(_small(footer))
    parts.append(end_html)
    return _HTML_PAGE + "".join(parts) + "</body></html>"


# How much of an event's details the list shows under it: the first line, cut at this length.
DETAILS_CHARS = 120


def _place_and_details(ev: dict) -> str:
    """The line under a listed event: its place and the first line of its details, as the Source
    or the model gave them, or nothing when it has neither."""
    details = next((line.strip() for line in str(ev.get("description") or "").splitlines()
                    if line.strip()), "")
    if len(details) > DETAILS_CHARS:
        details = details[:DETAILS_CHARS].rstrip() + "…"
    return " · ".join(x for x in (str(ev.get("location") or "").strip(), details) if x)


def _small(text: str) -> str:
    """Footer lines, each its own paragraph, or nothing for none."""
    return "".join(f"<p style='color:#888;font-size:12px'>{_h.escape(line)}</p>" for line in text.splitlines())


def _format_imessage_body(brief: Brief, calendar_created: list[dict], date_str: str,
                          t: BriefText, tz: str, top_note: str = "",
                          held_back: list[str] | None = None, assistant: str = "") -> str:
    brief, calendar_created = _with_checked_weekdays(brief, calendar_created, date_str, t)
    parts = [f"👨‍👩‍👧‍👦 {PRODUCT_NAME} {_header_date(date_str, t)}"]
    if top_note:
        parts += ["", top_note]
    if personal := _personal_lines(brief, t, assistant):  # first of all, as in the HTML Brief (#1226)
        parts += ["", *personal]
    if held_back:  # next, as in the HTML Brief (#1177)
        parts += ["", *held_back]
    digest = _shown_digest(brief, t)
    if digest:
        parts += ["", digest]
    if school := _school_lines(brief, t):
        parts += ["", *school]
    for g in brief.groups:
        parts += ["", _group_heading(g.group), g.text]
    actions, reminders = _split_action_items(brief, date_str, t)
    if actions:
        parts += ["", t.action_items]
        parts += [f"• {a.what} {_action_meta(kid, a, t)}{_link_text(a.link)}" for kid, a in actions]
    if calendar_created:
        parts += ["", t.new_events_line]
        for ev in _in_date_order(calendar_created, tz)[:10]:
            tag = f" ({ev['kid']})" if ev.get("kid") else ""
            parts.append(f"• {ev['title']} — {_start(ev['start'], t, tz)}{tag}")
            if about := _place_and_details(ev):
                parts.append(f"   {about}")
    if week := _week_lines(brief.week, t):
        parts += ["", *week]
    if recent := _recent_lines(brief.recent_weeks, t):
        parts += ["", *recent]
    if reminders:
        parts += ["", t.dont_forget_line, *(f"• {line}{_link_text(link)}" for line, link in reminders)]
    return "\n".join(parts)


def _top_note(incomplete: bool, t: BriefText, assistant: str, hosted: bool, translation_note: str = "",
              slept: bool = False, caught_up: bool = False, update: BriefNote | None = None,
              demo: bool = False, unconfirmed: tuple[str, ...] = ()) -> str:
    """The notes at the top of the Brief: first, that it is a demo made from made-up messages
    (#1029); it catches up an evening the computer was off at; the evening's update installed a
    new version or failed (#916); the computer slept during the run, so it came late; its
    translation failed; the model's reply was cut off; or a Recipient hasn't confirmed their
    address, so the gateway doesn't send them the Brief yet (#1183). A `hosted` Household's cut-off
    note doesn't name the archive, which it can't open (#1367)."""
    says = t.hosted_reply_incomplete if hosted else t.reply_incomplete
    cut_off = says.format(assistant=assistant, address=MAINTAINERS) if incomplete else ""
    waiting = t.unconfirmed.format(addresses=", ".join(unconfirmed)) if unconfirmed else ""
    notes = (t.demo if demo else "", t.caught_up if caught_up else "", _update_note(update, t),
             t.slept if slept else "", translation_note, cut_off, waiting)
    return "\n".join(note for note in notes if note)


def _update_note(note: BriefNote | None, t: BriefText) -> str:
    """What the evening's update did, in the program's own words: the version it updated to, with
    a link to what changed and, the first time, that Parent Recap updates itself and where to turn
    that off; the version whose update failed, and that the one before still runs; with updates
    turned off, that a newer version is out and how to get it (#917); or that a version waits for
    the family, what it will ask of them and how to start it (#918)."""
    if note is None:
        return ""
    lines = []
    if note.updated is not None:
        lines.append(t.updated.format(version=note.updated, link=note.link()))
        if note.first:
            lines.append(t.updates_itself)
    if note.failed is not None:
        lines.append(t.update_failed.format(version=note.failed, running=note.running))
    if note.available is not None:
        lines.append(t.update_available.format(version=note.available))
    if note.waiting is not None:
        # The release's own sentence, in a reviewed language or English; none leaves no gap.
        line = t.update_waiting.format(version=note.waiting, asks=note.asked(reviewed_language(t)))
        lines.append(" ".join(line.split()))
    return "\n".join(lines)


def _brief_text(brief: Brief, created: list[dict], date_str: str, t: BriefText, tz: str,
                coverage: str, calendar_note: str, top_note: str = "",
                held_back: list[HeldBack] | None = None, assistant: str = "") -> str:
    """The plain-text Brief: the email's text part, and the iMessage. `held_back` are the
    Held-back Messages, which were not sent to the `assistant`."""
    body = _format_imessage_body(brief, created, date_str, t, tz, top_note,
                                 _held_back_lines(held_back or [], t, assistant), assistant)
    for note in (coverage, calendar_note):
        if note:
            body += "\n\n" + note
    return body


# Why Google Calendar did not take tonight's events, and the error when it says more.
CalendarProblem = tuple[Literal["not_authorized", "expired", "write_failed"], str]


def _calendar_note(problem: CalendarProblem | None, ics_fallback: bool, t: BriefText,
                   assistant: str, left: list[dict], tz: str, hosted: bool) -> str:
    """The warning when Google Calendar did not take tonight's events, and the one naming the
    events Parent Recap added that tonight's Messages move or cancel but it `left` as they were
    (#1316), each as the calendar snapshot has it."""
    notes = [_problem_note(problem, ics_fallback, t, assistant, hosted)]
    if left:
        events = "; ".join(f"{e.get('summary') or t.untitled} ({_start(str(e.get('start') or ''), t, tz)})"
                           for e in left)
        notes.append(t.calendar_left.format(events=events))
    return "\n".join(note for note in notes if note)


def _problem_note(problem: CalendarProblem | None, ics_fallback: bool, t: BriefText, assistant: str,
                  hosted: bool) -> str:
    if problem is None:
        return ""
    kind, error = problem
    reauth = (t.hosted_fix_failing.format(address=MAINTAINERS) + " " if hosted  # it has no assistant (#1359)
              else t.reauth.format(assistant=assistant))
    note = {"not_authorized": t.calendar_not_authorized + reauth,
            "expired": t.calendar_expired + reauth,
            "write_failed": t.calendar_write_failed.format(error=error)}[kind]
    if ics_fallback:
        note += t.ics_fallback
    # English sentences end with a space for the next one; the last needs none.
    return note.rstrip()


# ── Tonight's Brief

@dataclass(frozen=True)
class Night:
    """Tonight's Brief as written, in the Brief's language `t`, and what the run found around it:
    what was read (`coverage`), the Held-back Messages, the calendar events listed (`created`)
    and those attached as .ics, why Google Calendar did not take them, and whether the model's
    reply looked cut off (`incomplete`). The model wrote the Brief unless it failed or wasn't
    asked (`model_wrote`); then the Brief doesn't credit the `assistant`."""
    date: str
    tz: str
    t: BriefText
    assistant: str
    brief: Brief
    coverage: dict[str, dict]
    stamp: datetime  # when the .ics is made
    created: list[dict] = field(default_factory=list)
    held_back: list[HeldBack] = field(default_factory=list)
    calendar_problem: CalendarProblem | None = None
    ics_events: list[CalendarEvent] = field(default_factory=list)
    # The events Parent Recap added that tonight's Messages move or cancel but which stay as they
    # were (#1316), as the calendar snapshot has them.
    calendar_left: list[dict] = field(default_factory=list)
    model_wrote: bool = True
    incomplete: bool = False
    # Where a Recipient writes instead of replying, when the Brief comes from an address nobody
    # reads (the gateway's, ADR 0028); None when the Household's own Gmail sends it.
    write_to: str | None = None
    hosted: bool = False  # a Hosted Household's, which the footer says, or the family's own computer's
    # The computer went to sleep during the run, so the Brief was finished when it woke (#887). It
    # alone doesn't make a quiet night's Brief worth sending.
    slept: bool = False
    # The scheduler started the run late, for an evening the computer was off at, so the Brief
    # catches it up (#894). Nor does this alone make a quiet night's Brief worth sending.
    caught_up: bool = False
    # What the evening's update did since the last Brief, on the family's own Mac (#916). Nor does
    # this alone make a quiet night's Brief worth sending: the next Brief sent says it.
    update: BriefNote | None = None
    # The demo's Brief, made from the made-up Household's messages (#1029), which it says first.
    demo: bool = False
    # The Brief's Recipients who haven't confirmed their address, so the gateway sends them nothing
    # (ADR 0033); the Brief the others get says so (#1183). Nor does this alone make a quiet
    # night's Brief worth sending.
    unconfirmed: tuple[str, ...] = ()

    @property
    def subject(self) -> str:
        return f"{PRODUCT_NAME} · {self.date}"

    def text(self) -> str:
        """The plain-text Brief in the Brief's language: the iMessage, and what a dry run logs."""
        return _brief_text(self.brief, self.created, self.date, self.t, self.tz,
                           _coverage_note(self.coverage, self.t, self.hosted),
                           _calendar_note(self.calendar_problem, bool(self.ics_events), self.t, self.assistant,
                                          self.calendar_left, self.tz, self.hosted),
                           _top_note(self.incomplete, self.t, self.assistant, self.hosted, slept=self.slept,
                                     caught_up=self.caught_up, update=self.update, demo=self.demo,
                                     unconfirmed=self.unconfirmed),
                           self.held_back, self.assistant)


@dataclass(frozen=True)
class Version:
    """Tonight's Brief as the Recipients who read one language get it."""
    t: BriefText
    to: list[str]
    brief: Brief
    # Tonight's model-written calendar events in this language, by the original's (title, start).
    events: dict[tuple[str, str], CalendarEvent] = field(default_factory=dict)
    translation_note: str = ""  # at the top of the original when the translation failed

    def translated_event(self, ev: CalendarEvent) -> CalendarEvent:
        return self.events.get((ev.title, ev.start_iso()), ev)

    def translated_list(self, created: list[dict]) -> list[dict]:
        """Tonight's new calendar events as this version lists them, Google links and all."""
        out = []
        for c in created:
            ev = self.events.get((c["title"], c["start"]))
            out.append({**c, "title": ev.title, "kid": ev.kid, "description": ev.description}
                       if ev else c)
        return out


def unread_sender(t: BriefText, write_to: str | None, hosted: bool) -> str:
    """The footer line of a Brief sent from an address nobody reads, naming where to write: the
    setup parent, or for a Hosted Household, which signed up by itself, the maintainers (#1359)."""
    if not write_to:
        return ""
    return t.hosted_unread_sender.format(address=MAINTAINERS) if hosted else t.unread_sender.format(address=write_to)


@dataclass(frozen=True)
class EndNote:
    """The last lines of every Brief: which version sent it, the hosted one or the family's own
    computer's; from the family's own computer, the link to how to change a setting (#824), which a
    Hosted Household changes through the maintainers, and in a language with its video, the video of
    changing it by asking one's AI (#1061); the link that recommends Parent Recap to other
    parents on WhatsApp (#845); then the `sender` line, if any."""
    t: BriefText
    hosted: bool
    sender: str

    def text(self) -> str:
        links = "\n".join(f"{label}: {url}" for label, url in self._links)
        return "\n".join(line for line in (self._version, links, self.sender) if line)

    def html(self) -> str:
        links = "".join(
            f"<p style='color:#888;font-size:12px'><a href=\"{_h.escape(url)}\""
            f" style='color:#888;text-decoration:underline'>{_h.escape(label)}</a></p>"
            for label, url in self._links)
        return _small(self._version) + links + _small(self.sender)

    @property
    def _links(self) -> list[tuple[str, str]]:
        help_links = []
        if not self.hosted:
            help_links.append((self.t.change_settings, settings_help(self.t)))
            if video := video_help(self.t):
                help_links.append((self.t.change_video, video))
        return help_links + [(self.t.recommend, recommend_link(self.t))]

    @property
    def _version(self) -> str:
        return self.t.runs_hosted if self.hosted else self.t.runs_on_own_computer


# Hotmail and Outlook.com junk mail from Parent Recap's new address at first (#524). The setup
# page's script says so beside an address it matches too (JUNKS_AT_FIRST in page.js).
JUNKS_AT_FIRST = re.compile(r"@(hotmail|outlook|live|msn)\.[a-z.]+$", re.I)


def first_sender_note(t: BriefText, write_to: str | None, hosted: bool) -> str:
    """The footer of the first Brief, from setup: as every Brief's from the address nobody reads,
    and for a setup parent at Hotmail or Outlook.com, how to get the rest out of Junk."""
    note = unread_sender(t, write_to, hosted)
    if write_to and JUNKS_AT_FIRST.search(write_to.strip()):
        note = f"{note} {t.junk_at_first}"
    return note


def _with_note(text: str, note: str) -> str:
    return f"{text}\n\n{note}" if note else text


def mail(night: Night, v: Version) -> Mail:
    """Tonight's mail to the Recipients of version `v`."""
    t, assistant = v.t, night.assistant
    listed = v.translated_list(night.created)
    coverage_note = _coverage_note(night.coverage, t, night.hosted)
    calendar_note = _calendar_note(night.calendar_problem, bool(night.ics_events), t, assistant,
                                   night.calendar_left, night.tz, night.hosted)
    top_note = _top_note(night.incomplete, t, assistant, night.hosted, v.translation_note, night.slept,
                         night.caught_up, night.update, night.demo, night.unconfirmed)
    attachments = [(name, payload, ics_action.MIME_TYPE) for name, payload in
                   ics_action.files(night.ics_events, night.tz, night.stamp, v.translated_event)]
    end = EndNote(t, night.hosted, unread_sender(t, night.write_to, night.hosted))
    html = _daily_brief_html(v.brief, listed, night.date, t, night.tz, calendar_note,
                             ics_attached=bool(attachments), coverage=coverage_note,
                             footer=t.written_by.format(assistant=assistant) if night.model_wrote else "",
                             top_note=top_note,
                             held_back=night.held_back, assistant=assistant, end_html=end.html())
    return Mail(to=v.to, subject=night.subject,
                text=_with_note(_brief_text(v.brief, listed, night.date, t, night.tz, coverage_note,
                                            calendar_note, top_note, night.held_back, assistant), end.text()),
                html=html, attachments=attachments)


def imessage(night: Night, to: list[str]) -> IMessage:
    """Tonight's iMessage: the plain-text Brief in the Brief's language."""
    return IMessage(to, night.text())


def brief(night: Night, versions: list[Version], imessage_to: list[str]) -> list[Outgoing]:
    """What goes out tonight: a mail per version, each to the Recipients who read its language,
    and the plain-text Brief to the iMessage Recipients. The run makes each with mail() and
    imessage() as it sends it, so one that fails leaves the others to go out."""
    out: list[Outgoing] = [mail(night, v) for v in versions]
    if imessage_to:
        out.append(imessage(night, imessage_to))
    return out


def preview(night: Night) -> dict[str, str | None]:
    """The first Recipient's email as tonight's Brief would send it, for the setup page: its
    subject, text and HTML. It is the first Brief, which setup sends to the setup parent only."""
    t, assistant = night.t, night.assistant
    end = EndNote(t, night.hosted, first_sender_note(t, night.write_to, night.hosted))
    html = _daily_brief_html(night.brief, night.created, night.date, t, night.tz,
                             coverage=_coverage_note(night.coverage, t, night.hosted),
                             footer=t.written_by.format(assistant=assistant) if night.model_wrote else "",
                             top_note=_top_note(night.incomplete, t, assistant, night.hosted, slept=night.slept,
                                                caught_up=night.caught_up, update=night.update,
                                                demo=night.demo),
                             held_back=night.held_back,
                             assistant=assistant, end_html=end.html())
    return {"subject": night.subject, "text": _with_note(night.text(), end.text()), "html": html}


def nothing_to_show(night: Night) -> bool:
    """Whether tonight's Brief would have only its header and the notes under it: no Digest, or
    Notices standing in for one, no group digest, changed school hours, Action Items, events, Week
    Ahead, recent weeks, Personal Notes or Held-back Messages, and no warning."""
    return not (_shown_digest(night.brief, night.t) or night.brief.groups or _action_items(night.brief) or night.created
                or night.brief.week or night.brief.school_hours or night.brief.personal
                or night.brief.recent_weeks or night.held_back
                or _top_note(night.incomplete, night.t, night.assistant, night.hosted))
