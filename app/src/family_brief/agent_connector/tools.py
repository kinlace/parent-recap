"""The Agent Connector's tools: what a parent's own agent can ask (#1090). Each answer is a JSON object
with `as_of`, when the evening run collected what it is about (None before the first one), and
nothing secret: no password, key, token or secret link from the config or the secret store.

Answers come from what the evening run left on the computer (ADR 0055): its state and its archive,
read and never written."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .. import sources
from ..config import Config
from ..state import State
from .mcp import Tool


def all_tools(cfg: Config) -> list[Tool]:
    return [Tool("list_sources", LIST_SOURCES, lambda args: list_sources(cfg))]


LIST_SOURCES = (
    "List the places Parent Recap reads the family's school and hobby news from (its Sources, such "
    "as Wilma, school email, class WhatsApp groups, MyClub, Eepos, eVaka), when each was last read, "
    "and whether it can be checked again now with refresh. Use it to see what you can answer about "
    "and how fresh it is before answering questions about the kids' school, daycare or clubs.")


def list_sources(cfg: Config) -> dict[str, Any]:
    state = State(cfg.resolved_state_path())
    zone = ZoneInfo(cfg.timezone)
    as_of = state.last_run_at
    unread = sources.unread(cfg, state)
    listed = []
    for source in sources.available():
        if not source.connected(cfg) and source.name not in unread:
            continue
        item: dict[str, Any] = {
            "source": source.name, "name": source.label(),
            "last_read": _iso(state.caught_up_at(source.name) if as_of else None, zone),
            "refreshable": source.refreshable,
        }
        if source.name in unread:
            item["not_read_because"] = unread[source.name].reason
        listed.append(item)
    answer: dict[str, Any] = {"as_of": _iso(as_of, zone), "sources": listed}
    if as_of is None:
        first = first_brief_at(cfg, datetime.now(zone))
        answer["no_data_yet"] = True
        answer["message"] = (
            "There is no data yet: Parent Recap's first evening run hasn't happened. The first Brief "
            f"runs at {first:%H:%M} on {first:%A %Y-%m-%d} ({cfg.timezone}); after it, these Sources "
            "can be asked about.")
        answer["first_brief_at"] = first.isoformat()
    else:
        answer["refresh_note"] = (
            "A Source with refreshable true can be read again when the parent asks for fresh news; "
            "the others (such as Wilma and eVaka) are only as new as their last_read time, from the "
            "last evening run.")
    return answer


def first_brief_at(cfg: Config, now: datetime) -> datetime:
    """The evening run's next time after `now`, in the Household's zone."""
    at = now.replace(hour=cfg.schedule.daily_hour, minute=cfg.schedule.daily_minute, second=0, microsecond=0)
    return at if at > now else at + timedelta(days=1)


def _iso(at: datetime | None, zone: ZoneInfo) -> str | None:
    return at.astimezone(zone).isoformat(timespec="seconds") if at else None
