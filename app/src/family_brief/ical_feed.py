"""Reading an iCal subscription link, which MyClub and the calendar links Source share: the
download, which never lets the link out in an error, and the upcoming events of the feed read.
The link's path and query carry a personal token, so everything here names the host and the HTTP
status only."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import requests
from icalendar import Calendar

from .collectors.base import retry_once_on_timeout

LOOKAHEAD_DAYS = 14
LOOKBACK_HOURS = 6  # an event that started this long ago is still shown


class FetchError(Exception):
    """A failed download of an iCal link. It names only the host and the HTTP status, since the
    link's path and query carry a personal token (requests puts them in its errors)."""


def normalize_url(url: str) -> str:
    """The link to download: a webcal:// link is fetched over https://."""
    if url.startswith("webcal://"):
        return "https://" + url[len("webcal://"):]
    return url


def download(url: str, what: str = "the calendar link") -> str:
    """The calendar at `url` (webcal:// or https://), as iCal text. `what` names the Source in
    the log and in an error with no host to name. The link goes to `requests` as it is. A query such
    as `auth[user_id]=1&auth[signature]=x` goes out with each bracket written %5B or %5D, as
    requests and urllib3 always write it, which a server decodes to the same keys."""
    url = normalize_url(url)
    host = urlsplit(url).hostname or what
    try:
        r = retry_once_on_timeout(lambda: requests.get(url, timeout=30),
                                  (requests.Timeout,), f"{what} {host}")
    except Exception as e:
        raise FetchError(f"{host}: {type(e).__name__}") from None
    if r.status_code >= 400:
        raise FetchError(f"{host} answered HTTP {r.status_code}")
    return r.text


def as_utc(dt) -> datetime:
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    # date (not datetime) — treat as midnight UTC
    return datetime.combine(dt, datetime.min.time()).replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class FeedEvent:
    """One VEVENT of a feed, its times in UTC. `summary` can be empty."""
    uid: str
    summary: str
    start: datetime
    end: datetime | None
    location: str | None
    description: str


def upcoming(cal: Calendar, now: datetime) -> Iterator[FeedEvent]:
    """The events of `cal` that start from LOOKBACK_HOURS ago to LOOKAHEAD_DAYS ahead of `now`."""
    horizon = now + timedelta(days=LOOKAHEAD_DAYS)
    for comp in cal.walk("VEVENT"):
        dtstart = comp.get("DTSTART")
        if not dtstart:
            continue
        start = as_utc(dtstart.dt)
        if start < now - timedelta(hours=LOOKBACK_HOURS) or start > horizon:
            continue
        dtend = comp.get("DTEND")
        yield FeedEvent(
            uid=str(comp.get("UID", "")),
            summary=str(comp.get("SUMMARY", "")).strip(),
            start=start,
            end=as_utc(dtend.dt) if dtend else None,
            location=str(comp.get("LOCATION", "")).strip() or None,
            description=str(comp.get("DESCRIPTION", "")).strip())
