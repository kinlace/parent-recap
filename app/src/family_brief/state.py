from __future__ import annotations

import copy
import json
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import whole_file

# How long after the parents were told that a Source keeps failing they are told again (#1343).
FAILING_TOLD_EVERY = timedelta(days=7)


class State:
    """Persistent state across runs: last-run and caught-up timestamps, seen message IDs,
    created event hashes, and the Sources that keep failing."""

    def __init__(self, path: Path):
        self.path = path
        self._data: dict[str, Any] = {
            "last_run_at": None,
            "caught_up_at": None,
            "seen_message_ids": {},
            "created_event_hashes": {},
        }
        if path.exists():
            try:
                self._data.update(json.loads(path.read_text(encoding="utf-8")))
            except json.JSONDecodeError:
                pass
        self._loaded_seen = copy.deepcopy(self._data["seen_message_ids"])

    @property
    def last_run_at(self) -> datetime | None:
        v = self._data.get("last_run_at")
        return datetime.fromisoformat(v) if v else None

    def mark_run_now(self) -> None:
        self._data["last_run_at"] = datetime.now(timezone.utc).isoformat()

    @property
    def scheduled_at(self) -> datetime | None:
        """When the evening job was last installed, so a first evening missed before any run can be
        told from one still to come."""
        v = self._data.get("scheduled_at")
        return datetime.fromisoformat(v) if v else None

    def mark_scheduled_now(self) -> None:
        self._data["scheduled_at"] = datetime.now(timezone.utc).isoformat()

    def caught_up_at(self, source: str) -> datetime | None:
        """When a run last left nothing of `source` undelivered: its Brief went out, or there was
        nothing new, and that Source was read without errors."""
        v = self._caught_up_iso(source)
        return datetime.fromisoformat(v) if v else None

    def _caught_up_iso(self, source: str) -> str | None:
        # A Source without its own time was caught up with the rest (and in state from before 0.4.0).
        return self._data.get("source_caught_up_at", {}).get(source, self._data.get("caught_up_at"))

    def mark_caught_up_now(self, read: Iterable[str] = (), behind: Iterable[str] = ()) -> None:
        """Caught up now, except for the `behind` Sources, which failed or were partly read: they
        keep the time they were last caught up, so the next run's lookback reaches back to it. A
        Source that fell behind earlier stays behind until a run `read` it again."""
        read = set(read)
        pinned = {s: v for s, v in self._data.get("source_caught_up_at", {}).items() if s not in read}
        pinned.update({s: self._caught_up_iso(s) for s in behind})
        self._data["source_caught_up_at"] = pinned
        self._data["caught_up_at"] = datetime.now(timezone.utc).isoformat()

    def note_failing(self, failed: Iterable[str], evening: date, at: datetime) -> None:
        """Remembers which Sources `failed` in the run that started `at`: a new one with `evening`
        as its first, one that failed before as it was. One not among them is forgotten, so a later
        failure starts anew (#1343)."""
        before = self._data.get("failing_sources", {})
        self._data["failing_sources"] = {
            s: before.get(s) or {"since": at.isoformat(), "evening": evening.isoformat()} for s in failed}

    def failing_since(self, source: str) -> datetime:
        """When the first of the runs in a row that couldn't read `source` started."""
        return datetime.fromisoformat(self._data["failing_sources"][source]["since"])

    def failing_to_tell(self, evening: date) -> list[str]:
        """The failing Sources to tell the parents about if `evening` is quiet: those that failed
        on an earlier evening too, and that they weren't told of in the week before."""
        def due(f: dict[str, str]) -> bool:
            told = f.get("told")
            return evening > date.fromisoformat(f["evening"]) and (
                told is None or evening - date.fromisoformat(told) >= FAILING_TOLD_EVERY)
        return [s for s, f in self._data.get("failing_sources", {}).items() if due(f)]

    def mark_failing_told(self, sources: Iterable[str], evening: date) -> None:
        for source in sources:
            self._data["failing_sources"][source]["told"] = evening.isoformat()

    def delivered_at(self, address: str) -> datetime | None:
        """When a Brief last went out to `address`."""
        v = self._data.get("brief_delivered_at", {}).get(address.lower())
        return datetime.fromisoformat(v) if v else None

    def mark_delivered_now(self, addresses: Iterable[str]) -> None:
        delivered = self._data.setdefault("brief_delivered_at", {})
        for address in addresses:
            delivered[address.lower()] = datetime.now(timezone.utc).isoformat()

    def last_delivered(self) -> datetime | None:
        """When a Brief last went out to anyone."""
        return max(map(datetime.fromisoformat, self._data.get("brief_delivered_at", {}).values()), default=None)

    def ever_delivered(self) -> bool:
        """Whether a Brief ever went out to anyone."""
        return bool(self._data.get("brief_delivered_at"))

    def told_on(self, day: date) -> set[str] | None:
        """What a Hosted Household's Brief already sent on `day` told (#1410): the hashes of the
        next day's events the model wrote from. None when none went out that day. `day` is when
        its run started, as its archive is dated, even when it went out after midnight."""
        told = self._data.get("brief_told") or {}
        return set(told["tomorrow"]) if told.get("day") == day.isoformat() else None

    def mark_told(self, day: date, tomorrow: Iterable[str]) -> None:
        self._data["brief_told"] = {"day": day.isoformat(),
                                    "tomorrow": sorted({*tomorrow, *(self.told_on(day) or ())})}

    def forget_new_seen_messages(self, source: str | None = None) -> None:
        """Undo the seen marks made since loading, for one Source or all of them, so the next run
        collects those Messages again."""
        if source is None:
            self._data["seen_message_ids"] = copy.deepcopy(self._loaded_seen)
        else:
            self._data["seen_message_ids"][source] = copy.deepcopy(self._loaded_seen.get(source, {}))

    def has_seen_message(self, source: str, msg_id: str) -> bool:
        return msg_id in self._data["seen_message_ids"].get(source, {})

    def seen_at(self, source: str, msg_id: str) -> datetime | None:
        """When a run first collected the Message a Brief then told."""
        v = self._data["seen_message_ids"].get(source, {}).get(msg_id)
        return datetime.fromisoformat(v) if v else None

    def mark_message_seen(self, source: str, msg_id: str) -> None:
        bucket = self._data["seen_message_ids"].setdefault(source, {})
        bucket[msg_id] = datetime.now(timezone.utc).isoformat()

    def has_created_event(self, event_hash: str) -> bool:
        return event_hash in self._data["created_event_hashes"]

    def created_event_id(self, event_hash: str) -> str | None:
        """The Google id the event with `event_hash` was written under ("ics" for one sent as .ics)."""
        return (self._data["created_event_hashes"].get(event_hash) or {}).get("google_event_id")

    def mark_event_created(self, event_hash: str, google_event_id: str) -> None:
        self._data["created_event_hashes"][event_hash] = {
            "google_event_id": google_event_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

    def _prune(self, keep_days: int = 45) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)
        for source, bucket in list(self._data["seen_message_ids"].items()):
            self._data["seen_message_ids"][source] = {
                mid: ts for mid, ts in bucket.items()
                if datetime.fromisoformat(ts) > cutoff
            }
        self._data["created_event_hashes"] = {
            h: v for h, v in self._data["created_event_hashes"].items()
            if datetime.fromisoformat(v["created_at"]) > cutoff
        }

    def save_before_archive(self, read_back_to: Mapping[str, datetime], behind: Iterable[str]) -> None:
        """Save all but the seen marks made since loading, which stay in memory for a later save(),
        so a run that gets no further has the next one collect those Messages again.
        `read_back_to` is how far back each Source that gave some was read: the next lookback
        reaches there too, though the Source was caught up since, or never. The `behind` Sources
        keep the time they were last caught up, as in mark_caught_up_now."""
        marked = self._data
        self._data = {**marked, "seen_message_ids": copy.deepcopy(self._loaded_seen)}
        pinned = {**marked.get("source_caught_up_at", {}), **{s: self._caught_up_iso(s) for s in behind}}
        for source, at in read_back_to.items():
            caught_up_at = self.caught_up_at(source)
            pinned[source] = (min(at, caught_up_at) if caught_up_at else at).isoformat()
        self._data["source_caught_up_at"] = pinned
        try:
            self.save()
        finally:
            self._data = marked

    def save(self) -> None:
        self._prune()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # A whole file in place of the old one, so a reader never gets half of it and reads no
        # state at all: the setup page checks it while turning on the evening Brief saves it.
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent,
                                         prefix=f"{self.path.name}.", suffix=".partial",
                                         delete=False) as f:
            f.write(json.dumps(self._data, indent=2, ensure_ascii=False))
        try:
            whole_file.put(Path(f.name), self.path)
        except PermissionError:
            os.unlink(f.name)
            raise
