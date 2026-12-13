"""WhatsApp, read from the Linked Device's message store (ADR 0027): the records follow kept of the
picked groups, one line of JSON each as `baileys/linked_device.mjs` describes them, whose text is
already a placeholder such as "[image]" for media without one. Each evening run first writes the
picked groups' ids for follow, and prunes the store once it has been read; the Agent Connector's
refresh only reads it."""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import linked_device
from ..config import Config
from ..sources import NEEDS_PAIRING, Unread
from ..state import State
from .base import Collected, Message

log = logging.getLogger(__name__)

MAX_BODY_CHARS = 4000


def connected(cfg: Config) -> bool:
    """Whether the Linked Device is paired, as its status file says, with groups picked."""
    return cfg.whatsapp.enabled and bool(cfg.whatsapp.picked_ids()) and linked_device.link().paired


NOT_CONNECTED_HOURS = 24  # from the second evening: one after a morning's disconnect is under a day


def not_connected_since(cfg: Config, now: datetime) -> datetime | None:
    """When the paired link last connected, while it has been without a connection for a day or
    more by `now`, so the Brief says its picked groups may be missing (#1139). None when WhatsApp
    isn't read from a paired link, the link ended, it is connected, or it never connected since
    it was paired, so there is no time to give."""
    if not connected(cfg):
        return None
    link = linked_device.link()
    hours = link.hours_not_connected(now)
    return link.last_connected if hours is not None and hours >= NOT_CONNECTED_HOURS else None


def unread(cfg: Config, state: State) -> Unread | None:
    """Why picked groups aren't read tonight: they need a new pairing. Since WhatsApp ended the
    link, or, with no pairing at all, as for groups picked when WhatsApp for Mac was read, since
    the last run that read WhatsApp."""
    if not cfg.whatsapp.enabled or not cfg.whatsapp.chats:
        return None
    link = linked_device.link()
    if link.paired and cfg.whatsapp.picked_ids():
        return None
    return Unread(NEEDS_PAIRING, link.ended_at or state.caught_up_at("whatsapp"))


def collect(cfg: Config, state: State, kid_terms: list[str]) -> Collected:
    from ..run import MAX_CATCH_UP_HOURS  # here: the run module imports most of the program

    linked_device.keep_picked(cfg)
    collected = read_store(cfg, state, kid_terms)
    # Never before a record the run could still read: a lookback widened after missed nights
    # reaches back at most MAX_CATCH_UP_HOURS.
    try:
        linked_device.prune(max(MAX_CATCH_UP_HOURS, cfg.whatsapp.lookback_hours))
    except OSError as e:  # tried again tomorrow
        log.warning("the Linked Device's message store couldn't be pruned: %s", e)
    return collected


def read_store(cfg: Config, state: State, kid_terms: list[str]) -> Collected:
    """The picked groups' Messages in the store, as `collect` gives them, and all of the Agent
    Connector's refresh reads (ADR 0055): it writes nothing to the Linked Device's folder and never prunes the store,
    and the seen marks it makes are in `state` only, which the caller never saves."""
    found = linked_device.picked_records(cfg, linked_device.records())
    return Collected(messages=to_messages(cfg, state, found))


def to_messages(cfg: Config, state: State, records: Iterable[Mapping[str, Any]]) -> list[Message]:
    """The records within the lookback as Messages, in time order, each given once: a record seen
    before, as after a reconnect hands the same message over again, is skipped, and each one given
    is marked seen. A record with no text is marked seen and not given. A Message is in its group
    as WhatsApp names it now, and its Kid is that of the group picked with its id."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=cfg.whatsapp.lookback_hours)).timestamp()
    picked = {c.id: c.name for c in cfg.whatsapp.chats if c.id}
    results: list[Message] = []
    for record in sorted(records, key=lambda r: r["timestamp"]):
        ext_id = str(record["id"])
        if record["timestamp"] < cutoff or state.has_seen_message("whatsapp", ext_id):
            continue
        body = (record.get("text") or "").strip()
        state.mark_message_seen("whatsapp", ext_id)
        if not body:
            continue
        group_id = record.get("group_id")
        chat_name = record.get("group_subject") or picked.get(group_id) or "(group)"
        results.append(Message(
            source="whatsapp",
            external_id=ext_id,
            timestamp=datetime.fromtimestamp(record["timestamp"], tz=timezone.utc),
            sender="me" if record.get("from_me") else record.get("sender") or "(group member)",
            chat_name=chat_name,
            body=body[:MAX_BODY_CHARS],
            kid_hint=cfg.whatsapp.kid_for(chat_name, group_id),
            metadata={"from_me": bool(record.get("from_me")),
                      # A group the parents want the general talk of summed up too (#841).
                      **({"digest": True} if (chat := cfg.whatsapp.chat_for(chat_name, group_id))
                         and chat.digest else {})},
        ))
    return results
