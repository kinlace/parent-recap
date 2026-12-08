"""The calendar links Source's record in the registry of Sources (ADR 0022), which
`family_brief.sources` lists.

Any iCal or webcal subscription link a guardian pastes, from a team app or a club's calendar
(Nimenhuuto, laget.se, Holdsport, SpielerPlus, TeamSnap, Vklass and others), each with a name the
family gives it and, when it is about one Kid, that Kid. It is read fresh each night, as MyClub's
feed is; MyClub keeps its own Source. Its events go into the .ics only when asked, as MyClub's do.
A Hosted Household doesn't have it yet."""
from __future__ import annotations

from ...record import Source, _in

_HERE = __package__.partition(".")[2]  # sources.shared.calendar_link, as `_in` names it

CALENDAR_LINK = Source(
    "calendar_link", {"en": "Calendar links", "fi": "Kalenterilinkit", "zh": "日历链接"},
    lambda cfg: bool(cfg.calendar_links.links),
    skippable=True, connect_rank=5, collect=_in(f"{_HERE}.collector", "collect"),
    counts_events=True, hosted=False,
    check=_in(f"{_HERE}.doctor", "check"), check_items={"calendar_link": "Calendar link ({})"},
    notes=_in(f"{_HERE}.uninstall", "notes"), account=False,
    in_ics=lambda cfg: cfg.google_calendar.ics_include_calendar_links,
    part="shared/calendar_link")
