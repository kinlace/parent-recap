"""How the calendar links Source is read: each iCal link a guardian pasted, downloaded each
evening, and saving them in the config. A link carries a personal token, so everything here names
a link by its `name` and its host, never its address."""
from __future__ import annotations

import hashlib
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from icalendar import Calendar

from .... import ical_feed
from ....collectors.base import CalendarEvent, Collected
from ....config import Config
from ....state import State

log = logging.getLogger(__name__)

SECTION = "calendar_links"
# The feed is read again in full each night, as MyClub's is, so a cancelled event simply stops
# appearing, and none is marked seen.


def download(url: str, name: str = "the calendar link") -> str:
    """The calendar at one of the Household's links, as iCal text."""
    return ical_feed.download(url, f"calendar link {name}")


def collect(cfg: Config, state: State, kid_terms: list[str]) -> Collected:
    """The upcoming events of every calendar link, to add to the calendar; the Source has no
    Messages. An event in two of the links, by its UID, is one, and so is each occurrence of a
    recurring one. A link that fails is logged by name and the others are still read."""
    events: list[CalendarEvent] = []
    now = datetime.now(timezone.utc)
    seen: set[tuple] = set()
    kids = {k.name.casefold(): k.name for k in cfg.kids}
    for link in cfg.calendar_links.links:
        try:
            text = download(link.url, link.name)
        except Exception as e:  # a FetchError: names only the host and the HTTP status
            log.error("Calendar link %s fetch failed: %s", link.name, e)
            continue
        try:
            cal = Calendar.from_ical(text)
        except Exception as e:  # its type only: the message can quote the feed
            log.error("Calendar link %s parse failed: %s", link.name, type(e).__name__)
            continue
        kid = kids.get((link.kid or "").casefold())
        if link.kid and kid is None:
            log.warning("Calendar link %s is for a Kid that isn't in the config, so its events "
                        "have no Kid", link.name)
        n = 0
        for feed in ical_feed.upcoming(cal, now, cfg.timezone, f"Calendar link {link.name}"):
            summary = feed.summary or "(event)"
            title_lc = summary.lower()
            if any(bl.lower() in title_lc for bl in cfg.calendar_links.blocklist):
                log.info("Calendar link %s: skip blocklisted event: %s", link.name, summary)
                continue
            ext_id = feed.uid or hashlib.sha1(
                f"calendar_link|{link.name}|{summary}|{(feed.known_start or feed.start).isoformat()}"
                .encode("utf-8")).hexdigest()[:16]
            if not ical_feed.add_if_new(seen, ext_id, feed):
                continue
            events.append(CalendarEvent(
                source="calendar_link", external_id=ext_id, title=f"📅 {summary}",
                start=feed.start, end=feed.end, location=feed.location,
                description=feed.description, kid=kid, all_day=feed.all_day,
                known_start=feed.known_start))
            n += 1
        log.info("Calendar link %s: %d upcoming events (next %dd)", link.name, n,
                 ical_feed.LOOKAHEAD_DAYS)
    return Collected(events=events)


def save_links(config_path: Path, links: list[dict[str, Any]]) -> None:
    """Set the Household's calendar links in the config file, leaving every other line and
    comment as it is: each link is a `name`, a `url` and a `kid` when it has one. The section's
    own `blocklist` is kept; with no links and no blocklist the section is removed. Used by
    `setup calendar-link` and the setup page, so a link never goes through the agent chat."""
    links = [{k: v for k, v in link.items() if v is not None} for link in links]  # no empty `kid`
    text = config_path.read_text(encoding="utf-8")
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{config_path} isn't a mapping")
    old = data.get(SECTION)
    section = dict(old) if isinstance(old, dict) else {}
    section["links"] = links
    if not links:
        section.pop("links")
    block = (yaml.safe_dump({SECTION: section}, allow_unicode=True, sort_keys=False)
             if section else "")

    root = yaml.compose(text)
    if root is not None and not isinstance(root, yaml.MappingNode):
        raise ValueError(f"{config_path} isn't a mapping")
    if root is not None and root.flow_style:
        raise ValueError(f"{config_path} is written on one line; put each key on its own line")
    key, value = next(((k, v) for k, v in getattr(root, "value", []) if k.value == SECTION),
                      (None, None))
    if key is None:
        new = text + ("" if not text or text.endswith("\n") else "\n") + block
    else:
        start = text.rfind("\n", 0, key.start_mark.index) + 1
        end = value.end_mark.index
        # What follows the section's last line, comments and blank lines, belongs to the next key.
        while end > start:
            line_start = text.rfind("\n", 0, end - 1) + 1
            if text[line_start:end].strip() and not text[line_start:end].lstrip().startswith("#"):
                break
            end = line_start
        new = text[:start] + block + text[end:]
    saved = (yaml.safe_load(new) or {}).get(SECTION)
    if (saved or {}).get("links", []) != links:
        raise ValueError(f"couldn't place the links in {config_path}")
    config_path.chmod(0o600)  # before a link goes in
    tmp = config_path.with_name(config_path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(new)
    os.chmod(tmp, 0o600)
    tmp.replace(config_path)
