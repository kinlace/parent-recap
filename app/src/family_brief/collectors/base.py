from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Callable, TypeVar
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

T = TypeVar("T")


def retry_once_on_timeout(call: Callable[[], T], timeouts: tuple[type[BaseException], ...],
                          what: str, before_retry: Callable[[], None] | None = None) -> T:
    """`call()`, run once more if it times out: slow DNS or a network still waking up usually
    clears by then. A second timeout raises, so the Source reports it as not read. `what` names
    the call in the log line; `before_retry` undoes what the first try left half done."""
    try:
        return call()
    except timeouts as e:
        log.warning("%s timed out (%s); trying once more", what, type(e).__name__)
    if before_retry:
        before_retry()
    return call()


# How a Source's log line starts when it skips one Message it couldn't read, leaving it unseen for
# a later run. The first error a Source logs is the reason on the Brief's coverage line.
UNREADABLE_MESSAGE = "a message couldn't be read"


def unreadable(source: str, ext_id: str, error: Exception | str) -> str:
    """The error line for a skipped Message: which one and why, for the log only."""
    return f"{UNREADABLE_MESSAGE}: {source} {ext_id} ({error})"


# How a Source's log line starts when one of its sign-ins didn't answer while others did, such as
# one of a Household's two Wilmas: the Brief's coverage line names that one.
SIGN_IN_FAILED = "a sign-in didn't work at "


def sign_in_failed(place: str, why: str, who: str) -> str:
    """The error line for a sign-in that didn't answer: `place`, which the Brief names, such as
    the Wilma's name, then why, then `who` signed in there, which is for the log only."""
    return f"{SIGN_IN_FAILED}{place}: {why} [the sign-in as {who}]"


def failed_sign_in(error: str) -> tuple[str, str] | None:
    """The place and why of a `sign_in_failed` line, or None for any other error."""
    if not error.startswith(SIGN_IN_FAILED):
        return None
    place, _, rest = error[len(SIGN_IN_FAILED):].partition(": ")
    return place, rest.rsplit(" [the sign-in as ", 1)[0]


@dataclass
class Message:
    """Normalized message from any source."""
    source: str                      # gmail | wilma | whatsapp | myclub
    external_id: str                 # unique within source
    timestamp: datetime              # UTC
    sender: str | None = None
    recipient: str | None = None
    subject: str | None = None
    body: str = ""
    chat_name: str | None = None     # WhatsApp group / email thread / Wilma folder
    kid_hint: str | None = None      # which kid this likely refers to, if known
    url: str | None = None           # link back to original
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "external_id": self.external_id,
            "timestamp": self.timestamp.isoformat(),
            "sender": self.sender,
            "recipient": self.recipient,
            "subject": self.subject,
            "body": self.body,
            "chat_name": self.chat_name,
            "kid_hint": self.kid_hint,
            "url": self.url,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Message:
        """The Message that to_dict gave `data`, as the archive keeps it."""
        return cls(source=data["source"], external_id=data["external_id"],
                   timestamp=datetime.fromisoformat(data["timestamp"]), sender=data.get("sender"),
                   recipient=data.get("recipient"), subject=data.get("subject"), body=data.get("body") or "",
                   chat_name=data.get("chat_name"), kid_hint=data.get("kid_hint"), url=data.get("url"),
                   metadata=data.get("metadata") or {})


# In the metadata of a Message in Collected.older: its Source gives no date for it, so its timestamp
# says nothing.
UNDATED = "undated"

# The key, set to True, of an event's dict as the model reads it when the event may go on past its end.
OPEN_END = "may_continue_after_end"

# The key, set to True, of an event in the model's Google Calendar snapshot that Parent Recap
# added, which the model may move or cancel (ADR 0064).
ADDED_BY_PARENT_RECAP = "added_by_parent_recap"


@dataclass
class CalendarEvent:
    """Event discovered from a feed (e.g. MyClub iCal) to sync into Google Calendar."""
    source: str
    external_id: str
    title: str
    start: datetime
    end: datetime | None = None
    location: str | None = None
    description: str = ""
    kid: str | None = None
    # A day with no start time, such as an exam: `start` is that day's local midnight and `end`,
    # if any, the local midnight of its last day.
    all_day: bool = False
    # Its external_id stays when it moves to another day or time, as a Wilma exam's does: a
    # calendar knows it by that id rather than by its start, so the moved one replaces it.
    same_when_moved: bool = False
    # On the last day its Source reads ahead, so it may go on past it: a holiday Eepos gives one
    # day at a time (#1287). Only the model reads it; a calendar doesn't.
    open_end: bool = False
    # The Google id of the event Parent Recap added earlier that this one moves, which a calendar
    # write changes rather than adding this one beside it (ADR 0064). Only the model gives one.
    replaces: str | None = None
    # The start a calendar knows it by when that isn't `start`. Up to 0.30.0 a day, or a time with
    # no zone, of an iCal feed was read as UTC and written so; it stays known by that start, so it
    # isn't written again (#1345).
    known_start: datetime | None = None

    def in_zone(self, tz: str) -> CalendarEvent:
        """The same event with its times in `tz`, as the Brief shows them and the model reads them."""
        zone = ZoneInfo(tz)
        return replace(self, start=self.start.astimezone(zone),
                       end=self.end.astimezone(zone) if self.end else None)

    def start_iso(self) -> str:
        """The start as the Brief lists it: the date alone for an all-day event."""
        return self.start.date().isoformat() if self.all_day else self.start.isoformat()

    def day_after_last(self) -> date:
        """An all-day event's end as calendars store it: the day after its last day."""
        return (self.end or self.start).date() + timedelta(days=1)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "external_id": self.external_id,
            "title": self.title,
            "start": self.start_iso(),
            "end": (self.end.date().isoformat() if self.all_day else self.end.isoformat()) if self.end else None,
            "location": self.location,
            "description": self.description,
            "kid": self.kid,
            **({OPEN_END: True} if self.open_end else {}),
        }


@dataclass
class Collected:
    """What a Source's `collect(cfg, state, kid_terms)` read in one run: its Messages and the
    CalendarEvents of its feed, either list possibly empty. The feed's times are as it gives them;
    the run loop puts them in the family's zone."""
    messages: list[Message] = field(default_factory=list)
    events: list[CalendarEvent] = field(default_factory=list)
    # What the Source's lists had from before the lookback, never opened: Messages with no body, for
    # the first Brief's Recent Weeks (ADR 0066). Only Wilma gives them.
    older: list[Message] = field(default_factory=list)
