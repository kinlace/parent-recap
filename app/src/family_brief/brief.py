"""The Brief as the model writes it, typed: the Digest, a section per Kid with its Notices and
Action Items, the calendar events, a short digest of each WhatsApp group the parents asked for, and
the Personal Notes, which the program completes (personal_notes). Beside it, the night's run notes: what the program
found out around the Brief (the model's error, what was read, the Held-back Messages, a reply
cut off, the citation counts).

`parse` reads the model's reply (the Brief's and its translation's), and `from_archive` and
`to_archive` the `summary` of an archive's raw JSON, whose keys are those the Brief had when it
was a dict, the run notes under underscored keys, so archives from before still read. Only here
are a Brief's keys spelled out, besides the schema the prompt shows the model."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterator, Union

if TYPE_CHECKING:
    from .recent_weeks import RecentWeeks
    from .reminders import Settled
    from .school_hours import SchoolHours
    from .week_ahead import WeekItem

log = logging.getLogger(__name__)


# ── The Brief

@dataclass(kw_only=True)
class _Refs:
    # The ids of the inputs the model cites; None in a Brief archived before citations.
    refs: list[str] | None = None
    # Each ref that resolved, with the Sources it came from (citations.resolve).
    ref_sources: dict[str, list[str]] | None = None


@dataclass(kw_only=True)
class _Entry(_Refs):
    """What citations.resolve derives for a Notice or Action Item: the Sources its refs came
    from, whether any did, and whether it is a re-reminder of an item from before citations."""
    source: list[str] | None = None
    verified: bool | None = None
    legacy: bool = False


@dataclass
class Notice(_Entry):
    text: str


@dataclass
class ActionItem(_Entry):
    what: str
    by: str | None = None  # None when the message gave no date (#1361)
    who: str | None = None
    # The link to read each cited Message that has one at its Source (citations.resolve).
    ref_links: dict[str, str] | None = None
    # The ids of tonight's reminders it is, as the model names them (#1435): not archived.
    reminds: list[str] | None = None
    # What a re-reminder's to-do was called in the earlier Briefs (reminders.complete), so a later
    # evening knows it is the same one though the model changed the words.
    repeats: list[str] | None = None

    @property
    def link(self) -> str | None:
        """Where a parent reads the Message it comes from: the first ref with a link."""
        links = self.ref_links or {}
        return next((links[r] for r in self.refs or [] if r in links), None)


Entry = Union[Notice, ActionItem]


@dataclass
class KidSection:
    kid: str | None
    notices: list[Notice] = field(default_factory=list)
    action_items: list[ActionItem] = field(default_factory=list)


@dataclass
class Event(_Refs):
    """A calendar event the model found in tonight's Messages. citations.resolve gives it the
    `external_id` and `source` of the earliest Message it cites."""
    title: str | None = None
    start: str | None = None
    end: str | None = None
    location: str | None = None
    description: str | None = None
    kid: str | None = None
    # The id of the calendar event Parent Recap added earlier that this one moves (ADR 0064), as
    # upcoming_calendar_events gives it; citations.resolve drops any other.
    replaces: str | None = None
    external_id: str | None = None
    source: str | None = None


@dataclass
class Cancellation(_Refs):
    """A calendar event Parent Recap added earlier that tonight's Messages cancel (ADR 0064): its id
    as upcoming_calendar_events gives it, and the Kid it is for, which must be the event's (#1316)."""
    id: str
    kid: str | None = None


@dataclass
class Settling(_Refs):
    """An earlier to-do that the model says needn't come again (#1435): its id, `why` (done, cancelled
    or changed), and in `refs` the Message of tonight that shows it."""
    id: str
    why: str | None = None


@dataclass
class GroupDigest:
    """A few lines on what a WhatsApp group talked about tonight beyond the Kids' items, for a
    group the parents marked for one (#841). `group` is the group's name as the payload has it."""
    group: str
    text: str


@dataclass
class PersonalNote(_Refs):
    """A message to this Household about one of its Kids, in the section at the top of the Brief
    (#1226): the model's fuller summary of it, or, for one the model left out or never saw, a line
    the program writes itself. personal_notes.complete gives each the sender, Source and link of
    the message it is about; `by_program` marks the program's line, whose `text` is the message's
    subject, and `held_back` one about a Held-back Message, which has no text."""
    kid: str | None
    text: str
    sender: str | None = None
    source: str | None = None
    link: str | None = None
    by_program: bool = False
    held_back: bool = False


@dataclass
class Brief:
    digest: str = ""
    kids: list[KidSection] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    groups: list[GroupDigest] = field(default_factory=list)
    personal: list[PersonalNote] = field(default_factory=list)
    # The events Parent Recap added that tonight's Messages cancel, which it removes (ADR 0064).
    cancelled: list[Cancellation] = field(default_factory=list)
    # The ids of the events Parent Recap added that tonight's Messages move or cancel but the
    # program leaves as they are (#1316), so the Brief says they may still be in the calendar:
    # never the model's to write, and not archived.
    left: list[str] = field(default_factory=list)
    # The earlier to-dos the model says tonight's Messages settle, and those of them the program agrees
    # with (reminders.complete), which the archive keeps in a file of its own (#1435).
    settling: list[Settling] = field(default_factory=list)
    settled: list[Settled] = field(default_factory=list)
    # The Week Ahead, which the program adds to Sunday's Brief from what it already has (ADR 0053):
    # never the model's to write, and not archived, since the archive is what it is made from.
    week: list[WeekItem] = field(default_factory=list)
    # The Kids' school hours on the next school day that differ from their usual ones, which the
    # program adds from Wilma's timetable when the model didn't give them (ADR 0054): never the
    # model's to write, and not archived, as the Week Ahead.
    school_hours: list[SchoolHours] = field(default_factory=list)
    # What still matters from the weeks before, which the program adds to a Household's first Brief
    # only (ADR 0066): made by a model call of its own, and not archived.
    recent_weeks: RecentWeeks | None = None

    def model_notes(self) -> list[PersonalNote]:
        """The Personal Notes the model wrote, which a translation translates."""
        return [n for n in self.personal if not n.by_program]

    def entries(self) -> Iterator[Entry]:
        """Every Notice and Action Item, Kid by Kid."""
        for kid in self.kids:
            yield from kid.notices
            yield from kid.action_items


# ── The run notes

@dataclass
class Citations:
    """How many of the Brief's Notices and Action Items there are, and how many cite nothing
    tonight's inputs have, apart from the legacy re-reminders (citations.resolve)."""
    entries: int = 0
    unverified: int = 0
    legacy: int = 0


@dataclass
class RunNotes:
    error: str | None = None  # why the model failed, when the Brief is the rule-based fallback
    coverage: dict[str, dict] | None = None  # what each Source read, kept for later checks
    held_back: list[str] | None = None  # the external ids of the Messages the AI never saw
    incomplete: bool = False  # the model's reply looked cut off, so the Brief says so
    citations: Citations | None = None


# ── An earlier night's Brief

@dataclass
class EarlierBrief:
    """An earlier night's Kid sections that have something in them, which tonight's Brief stays
    consistent with, and the people that night's Messages came from (for the AI filter, not
    for the model)."""
    date: str
    kids: list[KidSection]
    third_parties: list[str] = field(default_factory=list)

    @classmethod
    def from_json(cls, day: dict[str, Any]) -> EarlierBrief:
        """As an eval case writes it: `{date, per_kid, third_parties}`."""
        return cls(str(day.get("date")), _kids(day.get("per_kid"), archived=True),
                   list(day.get("third_parties") or []))

    def for_prompt(self) -> dict[str, Any]:
        """As the model sees it: without what the program derived or the night's people."""
        return {"date": self.date,
                "per_kid": [{"kid": k.kid, **_kid_lists(k, derived=False)} for k in self.kids]}


# ── Reading the model's reply

_TOP_LEVEL = ("per_kid", "calendar_events", "message_digest")


def parse(reply: Any) -> Brief:
    """The model's reply in the schema's shape, so the rest of the night can trust it: lists
    where the schema has lists, text where it has text, and no entry that isn't an object or has
    nothing to say. What the program derives is left to citations.resolve."""
    return _brief(reply if isinstance(reply, dict) else {}, archived=False)


def looks_cut_off(reply: Any, repaired: bool) -> bool:
    """Whether a reply that needed json-repair lacks a top-level key, so was probably cut off."""
    reply = reply if isinstance(reply, dict) else {}
    missing = [k for k in _TOP_LEVEL if k not in reply
               and not (k == "message_digest" and "message_digest_cn" in reply)]
    if repaired and missing:
        log.warning("The model's reply looks cut off (no %s); the Brief will say so", ", ".join(missing))
    return repaired and bool(missing)


def _brief(data: dict[str, Any], archived: bool) -> Brief:
    # Archives from before the Brief had a language call the Digest message_digest_cn.
    digest = data.get("message_digest") or data.get("message_digest_cn")
    return Brief(_text(digest), _kids(data.get("per_kid"), archived),
                 [_event(ev, archived) for ev in _objects(data.get("calendar_events"), "calendar event")],
                 _groups(data.get("group_digests")), personal=_personal(data.get("personal_notes"), archived),
                 cancelled=_cancellations(data.get("cancelled_calendar_events"), archived),
                 settling=[] if archived else [
                     Settling(id_, _scalar(entry, "why"), refs=_strings(entry.get("refs"))) for entry in _objects(data.get("settled_reminders"), "settled reminder")
                     if (id_ := _scalar(entry, "id")) is not None])


def _cancellations(value: Any, archived: bool) -> list[Cancellation]:
    """The cancelled events, each with the id of the event; one with none is dropped."""
    out = []
    for entry in _objects(value, "cancelled calendar event"):
        if (id_ := _scalar(entry, "id")) is None:
            log.warning("Dropped a cancelled calendar event with no id: %r", entry)
            continue
        out.append(Cancellation(id_, _scalar(entry, "kid"), refs=_refs(entry),
                                ref_sources=_ref_sources(entry, archived)))
    return out


def _personal(value: Any, archived: bool) -> list[PersonalNote]:
    """The Personal Notes, each with some text and its refs; one the model wrote with no text is
    dropped, and the program writes its line instead. What the program derived is read only from
    the archive."""
    out = []
    for entry in _objects(value, "personal note"):
        by_program = archived and entry.get("by_program") is True
        text = _scalar(entry, "text")
        if text is None and not by_program:
            log.warning("Dropped a personal note with no text: %r", entry)
            continue
        derived: dict[str, Any] = {}
        if archived:
            derived = {"sender": _scalar(entry, "sender"), "source": _scalar(entry, "source"),
                       "link": _scalar(entry, "link"), "by_program": by_program,
                       "held_back": entry.get("held_back") is True}
        out.append(PersonalNote(_scalar(entry, "kid"), text or "", refs=_refs(entry), **derived))
    return out


def _groups(value: Any) -> list[GroupDigest]:
    """The group digests, each with its group's name and some text; one lacking either is dropped."""
    out = []
    for entry in _objects(value, "group digest"):
        group, text = _scalar(entry, "group"), _scalar(entry, "text")
        if group is None or text is None:
            log.warning("Dropped a group digest with no group or no text: %r", entry)
            continue
        out.append(GroupDigest(group, text))
    return out


def _as_list(value: Any) -> list[Any]:
    """A list where the schema has one: a lone entry stands for a list of it, null for none."""
    if isinstance(value, list):
        return value
    return [] if value is None else [value]


def _objects(value: Any, what: str) -> list[dict[str, Any]]:
    out = []
    for entry in _as_list(value):
        if isinstance(entry, dict):
            out.append(entry)
        else:
            log.warning("Skipped a %s that isn't an object: %r", what, entry)
    return out


def _text(value: Any) -> str:
    """A text field as text: empty for null, and a list's or a dict's sections joined, a dict's
    under their keys (a Digest written as one section per Kid)."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return "\n\n".join(f"**{key}**\n{text}" for key, v in value.items() if (text := _text(v).strip()))
    if isinstance(value, list):
        parts = [text for v in value if (text := _text(v).strip())]
        return ("\n\n" if any("\n" in p for p in parts) else "\n").join(parts)
    return str(value)


def _scalar(entry: dict[str, Any], key: str) -> str | None:
    """`entry`'s `key` as text, or None when it has none (a null title reads as untitled, not
    "None")."""
    text = _text(entry.get(key))
    return text if text.strip() else None


def _refs(entry: dict[str, Any]) -> list[str] | None:
    refs = entry.get("refs")
    return [str(r) for r in refs] if isinstance(refs, list) else None


def _strings(value: Any) -> list[str] | None:
    """A list of texts, also when the model wrote a lone one, or None for none."""
    return [str(v) for v in _as_list(value) if isinstance(v, (str, int))] or None


def _ref_sources(entry: dict[str, Any], archived: bool) -> dict[str, list[str]] | None:
    value = entry.get("ref_sources") if archived else None
    return {str(r): list(s or []) for r, s in value.items()} if isinstance(value, dict) else None


def _ref_links(entry: Any) -> dict[str, str] | None:
    """An archived Action Item's links, which only the program writes: https:// ones."""
    value = entry.get("ref_links") if isinstance(entry, dict) else None
    return {str(r): link for r, link in value.items() if isinstance(link, str) and link.startswith("https://")} \
        if isinstance(value, dict) else None


def _kids(value: Any, archived: bool) -> list[KidSection]:
    """per_kid as Kid sections, also when the model wrote it as an object keyed by Kid."""
    if isinstance(value, dict) and not {"kid", "notices", "action_items"} & value.keys():
        value = [{"kid": kid, **entry} if isinstance(entry, dict) else entry for kid, entry in value.items()]
    return [KidSection(_scalar(k, "kid"),
                       [Notice(**f) for f in _items(k.get("notices"), "text", (), archived)],
                       [ActionItem(**f) for f in _items(k.get("action_items"), "what", ("by", "who"), archived)])
            for k in _objects(value, "per_kid entry")]


def _items(value: Any, text_key: str, keys: tuple[str, ...], archived: bool) -> list[dict[str, Any]]:
    """Notices' or Action Items' fields, each with its text. A bare string still makes an entry,
    though it cites nothing; one with no text, such as the last of a cut-off reply, is dropped."""
    out = []
    for item in _as_list(value):
        item = item if isinstance(item, dict) else {text_key: item}
        text = _scalar(item, text_key)
        if text is None:
            log.warning("Dropped an entry with no %s: %r", text_key, item)
            continue
        fields: dict[str, Any] = {text_key: text, **{k: _scalar(item, k) for k in keys},
                                  "refs": _refs(item), "ref_sources": _ref_sources(item, archived)}
        if archived:
            source = item.get("source")
            fields.update(source=list(source) if isinstance(source, list) else None,
                          verified=item["verified"] if isinstance(item.get("verified"), bool) else None,
                          legacy=item.get("legacy") is True)
            if text_key == "what":
                fields.update(ref_links=_ref_links(item), repeats=_strings(item.get("repeats")))
        elif text_key == "what":
            fields["reminds"] = _strings(item.get("reminds"))
        out.append(fields)
    return out


def _event(ev: dict[str, Any], archived: bool) -> Event:
    texts = {k: _scalar(ev, k) for k in ("kid", "title", "start", "end", "location", "description", "replaces")}
    derived = {"external_id": _scalar(ev, "external_id"), "source": _scalar(ev, "source")} if archived else {}
    return Event(**texts, refs=_refs(ev), ref_sources=_ref_sources(ev, archived), **derived)


# ── The Brief for its translation

def for_translation(brief: Brief, what: Callable[[str], str]) -> dict[str, Any]:
    """The Brief's text, and what has to come back as it is, in the shape `parse` reads the
    translation's reply in. Each Action Item goes as `what` gives it."""
    def event(ev: Event) -> dict[str, Any]:
        texts = {"kid": ev.kid, "title": ev.title, "start": ev.start, "description": ev.description}
        return {k: v for k, v in texts.items() if v}
    return {
        "message_digest": brief.digest,
        "per_kid": [{
            "kid": kid.kid,
            "notices": [{"text": n.text, "refs": n.refs or []} for n in kid.notices],
            "action_items": [{"what": what(a.what), "by": a.by, "refs": a.refs or []} for a in kid.action_items],
        } for kid in brief.kids],
        "calendar_events": [event(ev) for ev in brief.events],
        **({"group_digests": [{"group": g.group, "text": g.text} for g in brief.groups]} if brief.groups else {}),
        **({"personal_notes": [{"kid": n.kid, "text": n.text, "refs": n.refs or []} for n in notes]}
           if (notes := brief.model_notes()) else {}),
    }


# ── The archive's `summary`

def from_archive(summary: Any) -> tuple[Brief, RunNotes]:
    """An archive's `summary` as the Brief and run notes it was written from, whichever version
    wrote it."""
    data = summary if isinstance(summary, dict) else {}
    cites = data.get("_citations")
    return _brief(data, archived=True), RunNotes(
        error=data.get("_llm_error"), coverage=data.get("_coverage"), held_back=data.get("_held_back"),
        incomplete=data.get("_incomplete") is True,
        citations=Citations(**{k: int(cites.get(k) or 0) for k in ("entries", "unverified", "legacy")})
        if isinstance(cites, dict) else None)


def to_archive(brief: Brief, notes: RunNotes) -> dict[str, Any]:
    """The Brief and the night's run notes as the archive's `summary` keeps them."""
    out: dict[str, Any] = {
        "per_kid": [{**({"kid": k.kid} if k.kid is not None else {}), **_kid_lists(k, derived=True)}
                    for k in brief.kids],
        "calendar_events": [_event_json(ev) for ev in brief.events],
        "message_digest": brief.digest,
    }
    if brief.groups:
        out["group_digests"] = [{"group": g.group, "text": g.text} for g in brief.groups]
    if brief.personal:
        out["personal_notes"] = [_personal_json(n) for n in brief.personal]
    if brief.cancelled:
        out["cancelled_calendar_events"] = [
            {k: v for k, v in {"id": c.id, "kid": c.kid, "refs": c.refs, "ref_sources": c.ref_sources}.items()
             if v is not None}
            for c in brief.cancelled]
    if notes.incomplete:
        out["_incomplete"] = True
    if notes.citations is not None:
        c = notes.citations
        out["_citations"] = {"entries": c.entries, "unverified": c.unverified, "legacy": c.legacy}
    if notes.coverage is not None:
        out["_coverage"] = notes.coverage
    if notes.held_back is not None:
        out["_held_back"] = notes.held_back
    if notes.error is not None:
        out["_llm_error"] = notes.error
    return out


def _kid_lists(kid: KidSection, derived: bool) -> dict[str, Any]:
    return {"notices": [_entry_json({"text": n.text}, n, derived) for n in kid.notices],
            "action_items": [_entry_json({"what": a.what, "by": a.by, "who": a.who}, a, derived)
                             for a in kid.action_items]}


def _entry_json(texts: dict[str, Any], entry: Entry, derived: bool) -> dict[str, Any]:
    """An entry's JSON, without the fields it lacks, and with what the program derived when
    `derived`."""
    out = {**texts, "refs": entry.refs}
    if derived:
        out.update(ref_sources=entry.ref_sources, source=entry.source, verified=entry.verified,
                   legacy=entry.legacy or None,
                   ref_links=(entry.ref_links or None) if isinstance(entry, ActionItem) else None,
                   repeats=(entry.repeats or None) if isinstance(entry, ActionItem) else None)
    return {k: v for k, v in out.items() if v is not None}


def _personal_json(n: PersonalNote) -> dict[str, Any]:
    out = {"kid": n.kid, "text": n.text, "refs": n.refs, "sender": n.sender, "source": n.source,
           "link": n.link, "by_program": n.by_program or None, "held_back": n.held_back or None}
    return {k: v for k, v in out.items() if v is not None}


def _event_json(ev: Event) -> dict[str, Any]:
    out = {"kid": ev.kid, "title": ev.title, "start": ev.start, "end": ev.end, "location": ev.location,
           "description": ev.description, "replaces": ev.replaces, "refs": ev.refs, "ref_sources": ev.ref_sources,
           "external_id": ev.external_id, "source": ev.source}
    return {k: v for k, v in out.items() if v is not None}
