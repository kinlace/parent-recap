"""The sign-up service's own store (ADR 0031): the Invite Links the maintainers mint, and the
Hosted Households made from them, in an owner-only folder of the service's user.

An Invite Link is a random code with what the maintainers prefill: the Recipients and their
languages (RECIPIENT_LANGUAGES), and the page's language (PAGE_LANGUAGES). It works until it expires, a set number of days after it was
minted, or until a Household is created from it, which retires it: its file goes, and with it the
Recipients' addresses. A link that fails, such as for a wrong Wilma password, stays good.

A link may have seats (#864, ADR 0059): one per Household it signs up, each made as from a
one-seat link. It carries no Recipients, since each family types its own, and is good until it
expires or its last seat is used; its file then stays, with the seats used, so the page can say
the link is closed. A seat is used under a lock when a Household starts being made from the link,
so two families can't both take the last one, and given back when making it fails.

The public Invite Link (#1176, ADR 0059) is a link with seats that anyone may have: it never
expires on its own and has no seats of its own, so the cap alone stops it. Only one is open at a
time. The cap is on the Households hosted, the Demo Household not counted, whatever link they
came through: HOSTED_CAP in the sign-up service's environment, CAP unless it says otherwise; the
maintainers are mailed once when the count reaches HOSTED_ALERT (`admin signed-up`).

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
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..brief_text import Language

DAYS = 30  # how long a link works unless the maintainers give another number of days
CODE = re.compile(r"[A-Za-z0-9_-]{32}")  # token_urlsafe(24)'s
LANGUAGES: tuple[Language, ...] = ("fi", "en", "zh")  # the reviewed ones
# The best-effort languages a Recipient may also pick (docs/config.md, "Reviewed and best-effort
# languages"): common ones among families in Finland (#1094). Kurdish is Sorani (ckb) and
# Kurmanji (kmr), which are written differently.
BEST_EFFORT: tuple[Language, ...] = ("ar", "so", "ru", "uk", "et", "tr", "fa", "ckb", "kmr",
                                     "vi", "sq", "sv", "es")
RECIPIENT_LANGUAGES: tuple[Language, ...] = LANGUAGES + BEST_EFFORT
# The page is in each of them (#1339): the reviewed ones as we checked them, the best-effort ones
# as AI translated them, which their pages say.
PAGE_LANGUAGES: tuple[Language, ...] = RECIPIENT_LANGUAGES
# Around each check and use of a link's seats: the service is one process (#864).
_SEATS = threading.Lock()
# How many Households the server hosts, the Demo Household not counted, before sign-up through any
# link stops, and the count whose sign-up mails the maintainers (#1176, ADR 0059), unless
# HOSTED_CAP and HOSTED_ALERT say otherwise. ops/gateway/admin keeps its own copy, as it can't
# import this.
CAP, ALERT = 25, 20
# The public link's expiry: it never expires on its own.
FOREVER = datetime(9999, 12, 31, tzinfo=timezone.utc)
PUBLIC_NOTE = "public"


def setting(environ: Mapping[str, str], name: str, default: int) -> int:
    """A count the environment sets, such as HOSTED_CAP; `default` when it's unset or empty.
    ValueError for anything but a whole number of at least 0."""
    given = (environ.get(name) or "").strip()
    if not given:
        return default
    if not given.isdigit():
        raise ValueError(f"{name} is {given!r}, not a whole number of at least 0")
    return int(given)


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
    public: bool = False  # the public link (#1176): no seats of its own, only the cap

    @property
    def shared(self) -> bool:
        """Whether many families share it, each signing up its own Household: a link with seats
        or the public one."""
        return self.public or self.seats > 1

    def to_json(self) -> dict[str, Any]:
        return {"expires": self.expires.isoformat(), "language": self.language,
                "recipients": [{"address": r.address, "language": r.language}
                               for r in self.recipients],
                **({"note": self.note} if self.note else {}),
                **({"seats": self.seats, "used": self.used} if self.seats > 1 else {}),
                **({"public": True, "used": self.used} if self.public else {})}

    def open(self, now: datetime) -> bool:
        """Whether it still signs a Household up: not expired, and a seat left, which the public
        link always has: the cap stops it."""
        return now < self.expires and (self.public or self.used < self.seats)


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

    def public(self, now: datetime, language: Language = "fi",
               note: str = PUBLIC_NOTE) -> tuple[Invite, bool]:
        """The public Invite Link (#1176): the open one, or a new one when none is, and whether
        it was minted just now. It never expires on its own and carries no Recipients."""
        with _SEATS:
            found = next((i for i in self.invites(now) if i.public), None)
            if found is not None:
                return found, False
            invite = Invite(secrets.token_urlsafe(24), FOREVER, [], language,
                            " ".join(note.split()) or PUBLIC_NOTE, public=True)
            self._write(self._invites / f"{invite.code}.json",
                        json.dumps(invite.to_json(), indent=2))
            return invite, True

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
                          max(used, 0), raw.get("public") is True)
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
        changed = replace(invite, used=used)
        self._write(self._invites / f"{invite.code}.json", json.dumps(changed.to_json(), indent=2))

    def retire(self, code: str) -> None:
        if CODE.fullmatch(code):
            (self._invites / f"{code}.json").unlink(missing_ok=True)

    def hosted(self) -> int:
        """How many Households are listed, the Demo Household not counted (#1176)."""
        return sum(not h.demo for h in self.households())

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
