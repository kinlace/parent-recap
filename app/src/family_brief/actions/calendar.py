from __future__ import annotations

import hashlib
import logging
import os
from datetime import timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from .. import google_packages, sources
from ..brief_text import PRODUCT_NAME
from ..collectors.base import ADDED_BY_PARENT_RECAP, CalendarEvent
from ..config import Config
from ..state import State

if TYPE_CHECKING:
    from google.oauth2.credentials import Credentials

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
CREDS_PATH = os.path.expanduser("~/.family/calendar_credentials.json")
TOKEN_PATH = os.path.expanduser("~/.family/calendar_token.json")
# How far ahead the model sees the events Parent Recap added, beyond the calendar's next days: a
# weekly letter often tells a day again two or three weeks on (#1285).
OWN_EVENTS_AHEAD_DAYS = 28


def event_hash(ev: CalendarEvent) -> str:
    """What makes two events the same one. Not the title: an undelivered night is summarized
    again, and the model may word it differently. The kid is in it so one message can give an
    event for each of two kids."""
    start = (ev.known_start or ev.start).astimezone(timezone.utc).isoformat()
    return _hash(f"{ev.source}|{ev.external_id}|{start}|{ev.kid or ''}")


def calendar_uid(ev: CalendarEvent) -> str:
    """What a calendar knows the event by: its hash, or for one that keeps its id when it moves,
    such as a Wilma exam (ADR 0040), a hash without its start, so the moved one replaces it."""
    if ev.same_when_moved:
        return _hash(f"{ev.source}|{ev.external_id}|moves|{ev.kid or ''}")
    return event_hash(ev)


def _legacy_event_hash(ev: CalendarEvent) -> str:
    """The hash before 0.4.0, which had the title in it and, for a Source whose record says so
    (MyClub), the start in UTC."""
    source = sources.named(ev.source)
    start = ev.known_start or ev.start
    if source and source.utc_hash_before_0_4:
        start = start.astimezone(timezone.utc)
    return _hash(f"{ev.source}|{ev.external_id}|{start.isoformat()}|{ev.title}")


def _hash(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]


def already_created(state: State, ev: CalendarEvent) -> bool:
    # The legacy check keeps an upgrade from writing (and inviting to) every upcoming event again;
    # it can go once state from before 0.4.0 has been pruned.
    return state.has_created_event(event_hash(ev)) or state.has_created_event(_legacy_event_hash(ev))


class CalendarNotConfigured(RuntimeError):
    pass


def load_credentials() -> Credentials:
    # Google's packages are the `google` extra, imported only once google mode is in use.
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    if Path(TOKEN_PATH).exists():
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
        if creds.valid:
            return creds
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            Path(TOKEN_PATH).write_text(creds.to_json(), encoding="utf-8")
            os.chmod(TOKEN_PATH, 0o600)
            return creds
    raise CalendarNotConfigured(
        f"Google Calendar OAuth token not found at {TOKEN_PATH}. "
        "Run: python scripts/setup_google_calendar.py"
    )


def is_configured() -> bool:
    """Authorized, with Google's packages installed to use the authorization."""
    return Path(TOKEN_PATH).exists() and google_packages.installed()


def _build_service():
    from googleapiclient.discovery import build
    return build("calendar", "v3", credentials=load_credentials(), cache_discovery=False)


def get_upcoming_events(cfg: Config, days: int, own_days: int = 0) -> list[dict]:
    """The calendar's events in the next `days` days, and after them those Parent Recap added in
    the next `own_days`, as the model sees them: to leave out events already there, even one a
    later message announces again weeks ahead (#1285), and to notice clashes.

    Only Kid-related events keep their title and location (ADR 0013): those Parent Recap added,
    the MyClub ones among them, and those whose title names a Kid. Any other event, such as a
    parent's own appointment, is a busy block with its times only. Its id is a hash, since an
    invitation's event id can carry the sender's UID, and a conflict Notice can still cite it.
    Those Parent Recap added are marked, so the model can move or cancel them (ADR 0064)."""
    from datetime import datetime, timedelta, timezone
    service = _build_service()
    now = datetime.now(timezone.utc)

    def listed(until: int, **only: str) -> list[dict]:
        return service.events().list(
            calendarId=cfg.google_calendar.calendar_id,
            timeMin=now.isoformat(),
            timeMax=(now + timedelta(days=until)).isoformat(),
            singleEvents=True,
            orderBy="startTime",
            maxResults=250,
            **only,
        ).execute().get("items", [])

    items = listed(days)
    if own_days > days:
        seen = {e.get("id") for e in items}
        items += [e for e in listed(own_days, privateExtendedProperty="family_brief=1") if e.get("id") not in seen]
    # An empty alias would match every title and send the whole calendar.
    kid_terms = [term.casefold() for k in cfg.kids for term in k.match_terms() if term.strip()]
    snapshot = []
    for e in items:
        times = {
            "start": e.get("start", {}).get("dateTime") or e.get("start", {}).get("date"),
            "end": e.get("end", {}).get("dateTime") or e.get("end", {}).get("date"),
        }
        private = e.get("extendedProperties", {}).get("private", {})
        added = private.get("family_brief") == "1"
        names_a_kid = any(term in (e.get("summary") or "").casefold() for term in kid_terms)
        if added:  # with its Kid, which a move or cancellation of it must be for (#1316)
            snapshot.append({"id": e.get("id"), "summary": e.get("summary"), **times, "location": e.get("location"),
                             **({"kid": cfg.kid_called(kid)} if (kid := private.get("kid")) else {}),
                             ADDED_BY_PARENT_RECAP: True})
        elif names_a_kid:
            snapshot.append({"id": e.get("id"), "summary": e.get("summary"), **times,
                             "location": e.get("location")})
        else:
            snapshot.append({"id": _hash(e.get("id") or ""), "summary": "busy", **times})
    return snapshot


def sync_attendees(cfg: Config) -> dict[str, int]:
    """Patch all Family-Brief-tagged events in upcoming 120 days to match the attendee list.

    Adds any missing emails from cfg.google_calendar.invite_attendees. Does not remove
    anyone (safer). Returns {"scanned": N, "patched": M}.
    """
    from datetime import datetime, timedelta, timezone
    service = _build_service()
    calendar_id = cfg.google_calendar.calendar_id
    wanted = set(cfg.google_calendar.invite_attendees)
    now = datetime.now(timezone.utc)
    scanned = patched = 0
    page_token = None
    while True:
        resp = service.events().list(
            calendarId=calendar_id,
            privateExtendedProperty="family_brief=1",
            timeMin=now.isoformat(),
            timeMax=(now + timedelta(days=120)).isoformat(),
            singleEvents=True,
            pageToken=page_token,
        ).execute()
        for ev in resp.get("items", []):
            scanned += 1
            existing = {a.get("email") for a in ev.get("attendees", []) if a.get("email")}
            missing = wanted - existing
            if not missing:
                continue
            new_attendees = list(ev.get("attendees", []))
            for email in missing:
                new_attendees.append({"email": email})
            service.events().patch(
                calendarId=calendar_id,
                eventId=ev["id"],
                body={"attendees": new_attendees},
                sendUpdates=cfg.google_calendar.send_updates,
            ).execute()
            patched += 1
            log.info("Patched attendees on: %s", ev.get("summary"))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return {"scanned": scanned, "patched": patched}


def _description_hash(description: str | None) -> str:
    """What Parent Recap keeps of an event's description as it wrote it, to tell whether a parent
    has changed it since (#1316)."""
    return _hash(description or "")


def _unedited(event: dict) -> bool:
    """Whether the event Parent Recap added still has the description it wrote. One written before
    it kept that (#1316) counts as edited: nothing tells otherwise."""
    private = event.get("extendedProperties", {}).get("private", {})
    return private.get("family_brief_description") == _description_hash(event.get("description"))


def _move(cfg: Config, service, ev: CalendarEvent, body: dict) -> dict | None:
    """The event Parent Recap added that `ev` replaces (ADR 0064), changed to be `ev` as `body` has
    it, or None when it can't be, so `ev` is added as a new one. Its attendees and reminders stay,
    and so does its description when a parent has changed it (#1316); its exam uid goes, unless
    `ev` has one (ADR 0040)."""
    calendar_id = cfg.google_calendar.calendar_id
    # An empty value, not a null: it matches no uid or description, however Google merges a patch.
    private = {"family_brief_uid": "", **body["extendedProperties"]["private"]}
    fields = {"summary": body["summary"], "description": body["description"]}
    # A patch merges into the event's start and end, so the kind of time it had (a date, or a time
    # in a zone) is cleared when the moved one has the other.
    cleared = {"date": None, "dateTime": None, "timeZone": None}
    fields.update(start={**cleared, **body["start"]}, end={**cleared, **body["end"]})
    try:
        old = service.events().get(calendarId=calendar_id, eventId=ev.replaces).execute()
        if not _unedited(old):
            log.info("Moving the event %s keeps its description, which a parent changed", ev.replaces)
            del fields["description"]
            private["family_brief_description"] = ""
        return service.events().patch(
            calendarId=calendar_id, eventId=ev.replaces,
            body={**fields, "location": ev.location or "", "extendedProperties": {"private": private}},
            sendUpdates=cfg.google_calendar.send_updates,
        ).execute()
    except Exception as e:  # noqa: BLE001 - such as an event deleted since tonight's snapshot
        log.warning("Couldn't move the event %s to %s, so it is added as a new one: %s", ev.replaces,
                    ev.start_iso(), e)
        return None


def _written(state: State, h: str, ev: CalendarEvent, resp: dict, created: list[dict]) -> None:
    """Note `ev`, written to Google Calendar as `resp`, in the state under its hash `h`, and list it
    in `created` as the Brief shows it."""
    state.mark_event_created(h, resp["id"])
    created.append({"title": ev.title, "start": ev.start_iso(), "kid": ev.kid, "location": ev.location,
                    "description": ev.description, "source": ev.source, "external_id": ev.external_id,
                    "google_event_id": resp["id"], "htmlLink": resp.get("htmlLink")})


def remove_events(cfg: Config, ids: list[str]) -> list[str]:
    """Delete the events Parent Recap added that tonight's Messages cancel (ADR 0064), by their
    Google ids, giving those deleted. One that can't be is left, and the others still go. So is one
    whose description a parent has changed since Parent Recap wrote it (#1316)."""
    if not ids:
        return []
    service = _build_service()
    calendar_id = cfg.google_calendar.calendar_id
    removed = []
    for event_id in ids:
        try:
            if not _unedited(service.events().get(calendarId=calendar_id, eventId=event_id).execute()):
                log.warning("Left the cancelled event %s: a parent changed its description", event_id)
                continue
            service.events().delete(calendarId=calendar_id, eventId=event_id,
                                    sendUpdates=cfg.google_calendar.send_updates).execute()
        except Exception as e:  # noqa: BLE001 - such as one deleted since tonight's snapshot
            log.warning("Couldn't remove the cancelled event %s: %s", event_id, e)
            continue
        removed.append(event_id)
        log.info("Removed cancelled event %s", event_id)
    return removed


def create_events(cfg: Config, state: State, events: list[CalendarEvent],
                  created: list[dict]) -> None:
    """Insert events into Google Calendar with dedup via extendedProperties + local state.

    Appends each written event to the caller's `created` as it goes rather than returning a
    list, so the caller still has the events Google took when a later insert raises.
    """
    if not events:
        return
    service = _build_service()
    calendar_id = cfg.google_calendar.calendar_id

    for ev in events:
        h = event_hash(ev)
        if already_created(state, ev):
            log.info("Skip (local state) %s", ev.title)
            continue

        # Remote dedup via extendedProperties query
        existing = service.events().list(
            calendarId=calendar_id,
            privateExtendedProperty=f"family_brief_hash={h}",
            maxResults=1,
        ).execute().get("items", [])
        if existing:
            log.info("Skip (remote dup) %s", ev.title)
            state.mark_event_created(h, existing[0]["id"])
            continue

        if ev.all_day:
            start = {"date": ev.start.date().isoformat()}
            end = {"date": ev.day_after_last().isoformat()}
        else:
            start = {"dateTime": ev.start.isoformat(), "timeZone": cfg.timezone}
            end = {"dateTime": (ev.end or ev.start + timedelta(hours=1)).isoformat(), "timeZone": cfg.timezone}
        uid = calendar_uid(ev)
        if ev.same_when_moved:
            # Written before on another day or time: moved there, not written again (ADR 0040).
            moved = service.events().list(
                calendarId=calendar_id, privateExtendedProperty=f"family_brief_uid={uid}",
                maxResults=1,
            ).execute().get("items", [])
            if moved:
                resp = service.events().patch(
                    calendarId=calendar_id, eventId=moved[0]["id"],
                    body={"summary": ev.title, "start": start, "end": end,
                          "extendedProperties": {"private": {
                              **moved[0].get("extendedProperties", {}).get("private", {}),
                              "family_brief_hash": h}}},
                    sendUpdates=cfg.google_calendar.send_updates,
                ).execute()
                _written(state, h, ev, resp, created)
                log.info("Moved event: %s to %s", ev.title, ev.start_iso())
                continue
        description = (ev.description or "") + f"\n\n[{PRODUCT_NAME} • {ev.source}" \
            + (f" • {ev.kid}" if ev.kid else "") + "]"
        body = {
            "summary": ev.title,
            "description": description,
            "start": start,
            "end": end,
            "location": ev.location,
            "extendedProperties": {
                "private": {
                    "family_brief": "1",
                    "family_brief_hash": h,
                    "family_brief_description": _description_hash(description),
                    "source": ev.source,
                    "external_id": ev.external_id,
                    "kid": ev.kid or "",
                    **({"family_brief_uid": uid} if ev.same_when_moved else {}),
                }
            },
            "reminders": {"useDefault": True},
        }
        if cfg.google_calendar.invite_attendees:
            body["attendees"] = [{"email": e} for e in cfg.google_calendar.invite_attendees]
        body = {k: v for k, v in body.items() if v is not None}

        if ev.replaces and (resp := _move(cfg, service, ev, body)) is not None:
            _written(state, h, ev, resp, created)
            log.info("Moved event: %s to %s", ev.title, ev.start_iso())
            continue
        resp = service.events().insert(
            calendarId=calendar_id,
            body=body,
            sendUpdates=cfg.google_calendar.send_updates,
        ).execute()
        _written(state, h, ev, resp, created)
        log.info("Created event: %s @ %s", ev.title, ev.start_iso())
