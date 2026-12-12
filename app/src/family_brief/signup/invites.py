"""The sign-up service's own store (ADR 0031): the Invite Links the maintainers mint, and the
Hosted Households made from them, in an owner-only folder of the service's user.

An Invite Link is a random code with what the maintainers prefill: the Recipients and their
languages (RECIPIENT_LANGUAGES), and the page's language (LANGUAGES). It works until it expires, a set number of days after it was
minted, or until a Household is created from it, which retires it: its file goes, and with it the
Recipients' addresses. A link that fails, such as for a wrong Wilma password, stays good.

A link may have seats (#864, ADR 0059): one per Household it signs up, each made as from a
one-seat link. It carries no Recipients, since each family types its own, and is good until it
expires or its last seat is used; its file then stays, with the seats used, so the page can say
the link is closed. A seat is used under a lock when a Household starts being made from the link,
so two families can't both take the last one, and given back when making it fails.

The Households' list holds only what the service needs to place the next one's evening jobs: each
Household's user and the time its Brief comes, never the family's addresses or Kids; and its note,
so the maintainers can tell whose it is: the one they gave its Invite Link, if any, joined with
what the family asked to be called when signing up (#814), as `via Zhao 2026-11-06 #3 · Virtanens`.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..brief_text import Language

DAYS = 30  # how long a link works unless the maintainers give another number of days
CODE = re.compile(r"[A-Za-z0-9_-]{32}")  # token_urlsafe(24)'s
LANGUAGES: tuple[Language, ...] = ("fi", "en", "zh")  # the page's, which are the reviewed ones
# The best-effort languages a Recipient may also pick (docs/config.md, "Reviewed and best-effort
# languages"): common ones among families in Finland (#1094). Kurdish is Sorani (ckb) and
# Kurmanji (kmr), which are written differently.
BEST_EFFORT: tuple[Language, ...] = ("ar", "so", "ru", "uk", "et", "tr", "fa", "ckb", "kmr",
                                     "vi", "sq", "sv", "es")
RECIPIENT_LANGUAGES: tuple[Language, ...] = LANGUAGES + BEST_EFFORT
# Around each check and use of a link's seats: the service is one process (#864).
_SEATS = threading.Lock()


@dataclass(frozen=True)
class Recipient:
    address: str
    language: Language


@dataclass(frozen=True)
class Invite:
    code: str
    expires: datetime
    recipients: list[Recipient] = field(default_factory=list)
    language: Language = "fi"  # the page's until the family picks another
    note: str = ""  # the maintainers' own, which the family never sees
    seats: int = 1  # how many Households it signs up (#864)
    used: int = 0  # of them, by Households made or being made; counted only on a link with seats

    def to_json(self) -> dict[str, Any]:
        return {"expires": self.expires.isoformat(), "language": self.language,
                "recipients": [{"address": r.address, "language": r.language}
                               for r in self.recipients],
                **({"note": self.note} if self.note else {}),
                **({"seats": self.seats, "used": self.used} if self.seats > 1 else {})}

    def open(self, now: datetime) -> bool:
        """Whether it still signs a Household up: not expired, and a seat left."""
        return now < self.expires and self.used < self.seats


@dataclass(frozen=True)
class HouseholdRecord:
    user: str
    evening: str  # HH:MM, when its Brief comes
    created: str
    note: str = ""  # its Invite Link's note and the family's chosen name, such as whose it is
    # The Demo Household (#1155), left out of `admin households`' counts, the nightly check and
    # the deploy check
    demo: bool = False

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"user": self.user, "evening": self.evening, "created": self.created, "note": self.note}
        return {**out, "demo": True} if self.demo else out


class Store:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    @property
    def _invites(self) -> Path:
        return self.folder / "invites"

    @property
    def _households(self) -> Path:
        return self.folder / "households.json"

    def mint(self, recipients: list[Recipient], language: Language, now: datetime,
             days: int = DAYS, note: str = "", seats: int = 1) -> Invite:
        """A new Invite Link's, written to the store, good for `days` from `now` and `seats`
        Households, its note on one line, as status prints it. ValueError for no seat, or for
        Recipients on a link with more than one, where each family types its own."""
        if seats < 1:
            raise ValueError("A link has at least one seat.")
        if seats > 1 and recipients:
            raise ValueError("A link with more than one seat carries no Recipients: each family "
                             "types its own.")
        invite = Invite(secrets.token_urlsafe(24), now + timedelta(days=days), recipients, language,
                        " ".join(note.split()), seats)
        self._write(self._invites / f"{invite.code}.json", json.dumps(invite.to_json(), indent=2))
        return invite

    def find(self, code: str) -> Invite | None:
        """The Invite Link `code` as its file has it, open or not; None when there's none."""
        if not CODE.fullmatch(code):
            return None
        try:
            raw = json.loads((self._invites / f"{code}.json").read_text(encoding="utf-8"))
            seats, used = raw.get("seats", 1), raw.get("used", 0)
            if not (type(seats) is int and type(used) is int and seats >= 1):
                return None
            return Invite(code, datetime.fromisoformat(raw["expires"]),
                          [Recipient(r["address"], r["language"]) for r in raw["recipients"]],
                          raw.get("language") or "fi", str(raw.get("note") or ""), seats,
                          max(used, 0))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def valid(self, code: str, now: datetime) -> Invite | None:
        """The Invite Link `code`, unless it isn't one, has expired, has been retired or has no
        seat left."""
        invite = self.find(code)
        return invite if invite is not None and invite.open(now) else None

    def invites(self, now: datetime) -> list[Invite]:
        """Every open Invite Link, the soonest to expire first."""
        if not self._invites.is_dir():
            return []
        found = (self.valid(path.stem, now) for path in self._invites.glob("*.json"))
        return sorted((i for i in found if i is not None), key=lambda i: (i.expires, i.note))

    def take_seat(self, code: str, now: datetime) -> bool:
        """Uses one of the link's seats, if it's open, and says whether it did: under a lock, so
        of two sign-ups for the last seat only one gets it."""
        with _SEATS:
            invite = self.valid(code, now)
            if invite is None:
                return False
            self._seats(invite, invite.used + 1)
            return True

    def give_back_seat(self, code: str) -> None:
        """Gives back a seat take_seat used, for a Household that wasn't made after all."""
        with _SEATS:
            invite = self.find(code)
            if invite is not None and invite.used > 0:
                self._seats(invite, invite.used - 1)

    def _seats(self, invite: Invite, used: int) -> None:
        changed = Invite(invite.code, invite.expires, invite.recipients, invite.language,
                         invite.note, invite.seats, used)
        self._write(self._invites / f"{invite.code}.json", json.dumps(changed.to_json(), indent=2))

    def retire(self, code: str) -> None:
        if CODE.fullmatch(code):
            (self._invites / f"{code}.json").unlink(missing_ok=True)

    def households(self) -> list[HouseholdRecord]:
        try:
            raw = json.loads(self._households.read_text(encoding="utf-8"))
            return [HouseholdRecord(h["user"], h["evening"], h["created"], str(h.get("note") or ""),
                                    h.get("demo") is True)
                    for h in raw]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def add_household(self, household: HouseholdRecord) -> None:
        listed = [*self.households(), household]
        self._write(self._households, json.dumps([h.to_json() for h in listed], indent=2))

    def remove_household(self, user: str) -> bool:
        """Takes `user` off the list, and says whether it was on it."""
        listed = self.households()
        kept = [h for h in listed if h.user != user]
        if len(kept) == len(listed):
            return False
        self._write(self._households, json.dumps([h.to_json() for h in kept], indent=2))
        return True

    def _write(self, path: Path, text: str) -> None:
        """Owner-only, whatever the umask, in one step, so a reader never sees half of it."""
        for folder in dict.fromkeys((self.folder, path.parent)):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder.chmod(0o700)
        _write(path, text)


def _write(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(text + "\n")
    tmp.replace(path)
