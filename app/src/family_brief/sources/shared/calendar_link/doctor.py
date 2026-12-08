"""What `doctor` checks of the calendar links, which the record hooks in as `check` (ADR 0022):
each link downloaded once. The result names a link by its name and says why one fails with the
host and the HTTP status only, never the link."""
from __future__ import annotations

import shlex
from typing import TYPE_CHECKING

from ....ops import FAIL, OK, WARN
from . import collector

if TYPE_CHECKING:
    from ....config import Config
    from ...record import Add


def check(cfg: Config, add: Add, config: str | None = None) -> None:
    kids = {k.name.casefold() for k in cfg.kids}
    for link in cfg.calendar_links.links:
        fix = (f"save a new one with parent-recap setup calendar-link --name {shlex.quote(link.name)}, "
               f"or remove it with parent-recap setup calendar-link --remove {shlex.quote(link.name)}")
        try:
            text = collector.download(link.url, link.name)
        except Exception as e:  # a FetchError: names only the host and the HTTP status
            add(FAIL, "calendar_link", f"the link doesn't open: {e} ({fix})", subject=link.name)
            continue
        if "BEGIN:VCALENDAR" not in text:
            add(FAIL, "calendar_link", f"the link opens a web page, not a calendar ({fix})",
                subject=link.name)
            continue
        n = text.count("BEGIN:VEVENT")
        if n == 0:
            # Some apps answer a wrong or expired link with HTTP 200 and an empty calendar.
            add(WARN, "calendar_link", f"the link opens, but its calendar is empty, so the link may "
                f"be wrong or expired ({fix})", subject=link.name)
            continue
        if link.kid and link.kid.casefold() not in kids:
            add(WARN, "calendar_link", f"{n} events, but its Kid isn't one of the Kids in the "
                "config, so its events have no Kid", subject=link.name)
            continue
        add(OK, "calendar_link", f"{n} events", subject=link.name)
