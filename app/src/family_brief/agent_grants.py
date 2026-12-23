"""The hosted Agent Connector's grants (ADR 0058): which agent a Hosted Household connected, and
the tokens it holds, in one JSON file in the service's state.

A grant is one connection: its Household, the client (its id and the name it gives), the resource
its tokens are for, the Recipient's address that confirmed it with a mailed code, when it was made,
when it expires (30 days later) and when a token of it was last used. A token, the sign-in's
authorization code and the link that disconnects the grant among them (#1153), is stored only as
its SHA-256, with its grant, its kind, when it expires and, for a code, the PKCE challenge and
redirect URI its exchange checks, so the file holds no value an agent could use.

Each grant also has its number in its Household, one more than the last one made there (the file
keeps each Household's last number, so a number isn't used twice), which a relay Household's
computer compares with the latest grants the gateway sent it (relay_tokens.py, ADR 0062).

It also keeps which Household is the Demo Household and the password of each of its reviewer
addresses (#1155, #1242), as a salted PBKDF2 hash only, which `sudo admin demo password` sets and
the sign-in checks.

The service reads and writes it; `sudo admin agents` (ops/gateway/admin) lists and revokes grants
in it as root, and so do `admin remove` and `admin household … recipients`. Each change holds an
exclusive lock on the file's folder while it reads and writes the file, so a revocation by `admin`
is never written over by the service, and the file is replaced whole, keeping its owner and mode,
so the service's user can still read it after root changed it. Revoking a grant deletes it with
every token of it: a revoked token is no token at all.

Python's standard library only: `admin` loads this file from the shared program as it is, with the
host's python3.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

try:
    import fcntl
except ImportError:  # Windows: the service and `admin` run on the Linux gateway only
    fcntl = None  # type: ignore[assignment]

ACCESS, REFRESH = "access", "refresh"
# The sign-in's (#1153): an authorization code, and the link in the mail saying an agent was
# connected, which revokes that grant. Both are kept hashed, as the others are.
CODE, DISCONNECT = "code", "disconnect"
# Used once: a second use of one revokes its grant (OAuth 2.1's refresh token rotation).
SINGLE_USE = frozenset({CODE, REFRESH})
# How long a grant lasts from its code: then its parent types a new one (ADR 0058).
GRANT_DAYS = 30
# The Demo Household's one Recipient (#1155), which no Brief or code is ever mailed to: the address
# its reviewers type on the authorize page, which then asks for its password.
DEMO_ADDRESS = "demo@parentrecap.com"
# A second reviewer address on the Demo Household (#1242), with a password of its own: an app
# directory may want two test users (Muse does). Only these addresses can ever have a password,
# so none is ever asked of a family.
REVIEW_ADDRESS = "review@parentrecap.com"
DEMO_ADDRESSES = (DEMO_ADDRESS, REVIEW_ADDRESS)
# The Demo Household's password is kept as PBKDF2-HMAC-SHA256 with this many iterations
# (OWASP's 2023 advice), a random salt of its own, and the count kept with it.
PASSWORD_ITERATIONS = 600_000
MIN_PASSWORD = 12


@dataclass(frozen=True)
class Grant:
    id: str
    household: str
    client_id: str
    client_name: str
    resource: str
    address: str
    created: datetime
    last_used: datetime | None
    expires: datetime | None = None  # None in a grant made before grants expired
    serial: int = 0  # its number in its Household; 0 in a grant made before grants were numbered


@dataclass(frozen=True)
class Refused:
    """Why a single-use token wasn't redeemed: it was "used" before, has "expired", or is
    "unknown", as every token of a grant that is gone is. With the grant it was of and the client
    it was issued to, unless it is unknown."""
    why: Literal["used", "expired", "unknown"]
    grant_id: str = ""
    client_id: str = ""


class Grants:
    """The grants file at `path`. A missing file has no grants; only `grant` and `register`
    create it.

    A grant lasts GRANT_DAYS from when it was made, and no token of it longer; one past that is
    deleted, with its tokens, the next time a grant is made. A token past its time is deleted
    then too. A token of a SINGLE_USE kind is marked used when redeemed, and a second redemption
    revokes its grant. The clients that registered themselves (Dynamic Client Registration) are
    kept in the same file, with their name and redirect URIs."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    # ── Made and used by the service

    def grant(self, household: str, client_id: str, client_name: str, resource: str,
              address: str, now: datetime) -> str:
        """A new grant's id."""
        with self._change(create=True) as data:
            _prune(data, now)
            grant_id = _new_id(data["grants"])
            serials = data.setdefault("serials", {})
            serial = serials[household] = int(serials.get(household) or 0) + 1
            data["grants"][grant_id] = {
                "household": household, "client_id": client_id, "client_name": client_name,
                "resource": resource, "address": address, "created": _stamp(now),
                "expires": _stamp(now + timedelta(days=GRANT_DAYS)), "last_used": None,
                "serial": serial}
        return grant_id

    def standing(self, now: datetime) -> dict[str, tuple[int, list[str]]]:
        """For each Household that has had a grant: the number of its last grant made, and the
        ids of its grants that stand now, what a relay Household's computer is sent (ADR 0062). A
        Household whose grants are all gone keeps its number, so a computer told it has none
        takes no token of them."""
        if not self.path.exists():
            return {}
        data = self._read()
        serials = data.get("serials")
        standing: dict[str, tuple[int, list[str]]] = {
            household: (int(n), []) for household, n in (serials if isinstance(serials, dict) else {}).items()
            if isinstance(n, int)}
        for gid, entry in data["grants"].items():
            household = entry.get("household") if isinstance(entry, dict) else None
            if household in standing and ((ends := _time(entry.get("expires"))) is None or ends > now):
                standing[household][1].append(gid)
        return {household: (n, sorted(ids)) for household, (n, ids) in standing.items()}

    def issue(self, grant_id: str, kind: str, lifetime: timedelta, now: datetime, **kept: str) -> str:
        """A new token of `kind` for the grant, valid for `lifetime` but not past the grant; only
        its hash is kept, with `kept`, such as a code's PKCE challenge."""
        token = secrets.token_urlsafe(32)
        with self._change() as data:
            entry = data["grants"].get(grant_id)
            if entry is None:
                raise KeyError(grant_id)
            expires = now + lifetime
            ends = _time(entry.get("expires"))
            if ends is not None:
                expires = min(expires, ends)
            data["tokens"][_hash(token)] = {**kept, "grant": grant_id, "kind": kind,
                                            "expires": _stamp(expires)}
        return token

    def bearer(self, token: str, now: datetime, kind: str = ACCESS) -> Grant | None:
        """The grant of an unexpired token of `kind`, noted as used now; None for any other
        token, a revoked grant's among them."""
        if not self.path.exists():
            return None
        with self._change() as data:
            found = _held(data, token, kind, now)
            if found is None:
                return None
            grant_id, _held_entry, entry = found
            entry["last_used"] = _stamp(now)
            return _grant(grant_id, entry)

    def redeem(self, token: str, kind: str, now: datetime) -> tuple[Grant, dict[str, Any]] | Refused:
        """The grant of an unexpired, unused token of a SINGLE_USE `kind`, and what was kept with
        it, the token now used; why not for any other. A used one revokes its grant."""
        if not self.path.exists():
            return Refused("unknown")
        with self._change() as data:
            found = _held(data, token, kind, now)
            if found is None:
                held = data["tokens"].get(_hash(token))
                if not isinstance(held, dict) or held.get("kind") != kind:
                    return Refused("unknown")
                gid, used = held.get("grant"), bool(held.get("used"))
                entry = data["grants"].get(gid)
                if used:
                    _delete(data, {gid})
                if not isinstance(entry, dict):
                    return Refused("unknown")
                return Refused("used" if used else "expired", str(gid), str(entry.get("client_id", "")))
            grant_id, held, entry = found
            held["used"] = True
            entry["last_used"] = _stamp(now)
            return _grant(grant_id, entry), dict(held)

    def peek(self, token: str, kind: str, now: datetime) -> tuple[Grant, dict[str, Any]] | None:
        """The grant of an unexpired token of `kind`, and what was kept with it, changing nothing."""
        if not self.path.exists():
            return None
        found = _held(self._read(), token, kind, now)
        return None if found is None else (_grant(found[0], found[2]), dict(found[1]))

    # ── Clients that registered themselves

    def register(self, name: str, redirect_uris: list[str], now: datetime) -> str:
        """A new client's id."""
        with self._change(create=True) as data:
            clients = data.setdefault("clients", {})
            while (client_id := f"c-{secrets.token_hex(8)}") in clients:
                pass
            clients[client_id] = {"client_name": name, "redirect_uris": list(redirect_uris),
                                  "created": _stamp(now)}
        return client_id

    def client(self, client_id: str) -> dict[str, Any] | None:
        found = self._read().get("clients", {}).get(client_id) if self.path.exists() else None
        return found if isinstance(found, dict) else None

    def clients(self) -> int:
        """How many clients registered themselves."""
        found = self._read().get("clients", {}) if self.path.exists() else {}
        return len(found) if isinstance(found, dict) else 0

    # ── The Demo Household's passwords (#1155, #1242)

    def set_demo(self, household: str, password: str, address: str = DEMO_ADDRESS) -> None:
        """Makes `household` the Demo Household, the only one whose agent signs in with a
        password, and sets the password of its reviewer `address`, kept only hashed; the grants
        that address confirmed with an earlier one are revoked. The other address's password is
        kept, unless the Demo Household was another Household."""
        if address not in DEMO_ADDRESSES:
            raise ValueError(f"only {' and '.join(DEMO_ADDRESSES)} sign in with a password")
        if len(password) < MIN_PASSWORD:
            raise ValueError(f"the password must be at least {MIN_PASSWORD} characters")
        salt = secrets.token_bytes(16)
        digest = _pbkdf2(password, salt, PASSWORD_ITERATIONS)
        with self._change(create=True) as data:
            found = _demo(data)
            passwords = found[1] if found and found[0] == household else {}
            passwords[address] = f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"
            data["demo"] = {"household": household, "passwords": passwords}
            _delete(data, {gid for gid, entry in data["grants"].items()
                           if isinstance(entry, dict) and entry.get("household") == household
                           and entry.get("address") == address})

    def demo(self, address: str) -> str | None:
        """The Demo Household, when `address` is one of its reviewer addresses with a password."""
        found = _demo(self._read()) if self.path.exists() else None
        return found[0] if found and address in found[1] else None

    def demo_password(self, address: str, password: str) -> str | None:
        """The Demo Household, when `password` is its reviewer `address`'s password; None for any
        other."""
        found = _demo(self._read()) if self.path.exists() else None
        if not found or address not in found[1]:
            return None
        kind, _, rest = found[1][address].partition("$")
        iterations, _, rest = rest.partition("$")
        salt, _, digest = rest.partition("$")
        try:
            right = kind == "pbkdf2_sha256" and hmac.compare_digest(
                _pbkdf2(password, bytes.fromhex(salt), int(iterations)), bytes.fromhex(digest))
        except ValueError:
            return None
        return found[0] if right else None

    def forget_demo(self, household: str) -> bool:
        """Whether `household` was the Demo Household, whose passwords are now gone."""
        if not self.path.exists():
            return False
        with self._change() as data:
            found = _demo(data)
            if not (found and found[0] == household):
                return False
            del data["demo"]
        return True

    # ── Listed and revoked by `admin`

    def list(self, household: str | None = None) -> list[Grant]:
        """Every grant, or the Household's, oldest first."""
        data = self._read()
        grants = [_grant(grant_id, entry) for grant_id, entry in data["grants"].items()
                  if household is None or entry.get("household") == household]
        return sorted(grants, key=lambda g: (g.household, g.created, g.id))

    def revoke(self, household: str, grant_id: str) -> bool:
        """Whether the Household had that grant, now revoked."""
        return bool(self._revoke(lambda gid, entry: gid == grant_id
                                 and entry.get("household") == household))

    def revoke_household(self, household: str) -> int:
        """How many grants of the Household were revoked: all of them."""
        return self._revoke(lambda _gid, entry: entry.get("household") == household)

    def revoke_unless_confirmed_by(self, household: str, addresses: Iterable[str]) -> int:
        """How many of the Household's grants were revoked because the address that confirmed
        them is none of `addresses`, its Recipients now."""
        kept = {a.strip().lower() for a in addresses}
        return self._revoke(lambda _gid, entry: entry.get("household") == household
                            and str(entry.get("address", "")).strip().lower() not in kept)

    def _revoke(self, revoked: Callable[[str, dict[str, Any]], bool]) -> int:
        if not self.path.exists():
            return 0
        with self._change() as data:
            gone = {gid for gid, entry in data["grants"].items() if revoked(gid, entry)}
            _delete(data, gone)
        return len(gone)

    # ── The file

    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        if not isinstance(data, dict):
            raise ValueError(f"{self.path} holds no grants")
        grants, tokens = data.get("grants") or {}, data.get("tokens") or {}
        if not isinstance(grants, dict) or not isinstance(tokens, dict):
            raise ValueError(f"{self.path} holds no grants")
        return {**data, "grants": grants, "tokens": tokens}

    @contextmanager
    def _change(self, create: bool = False) -> Iterator[dict[str, Any]]:
        """The file's data, written back whole when the block ends without an error, with the
        folder locked throughout."""
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._locked():
            data = self._read()
            before = json.dumps(data, sort_keys=True)
            yield data
            if json.dumps(data, sort_keys=True) != before:
                self._write(data)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        if fcntl is None:
            yield
            return
        folder = os.open(self.path.parent, os.O_RDONLY)
        try:
            fcntl.flock(folder, fcntl.LOCK_EX)
            yield
        finally:
            os.close(folder)  # closing it lets the lock go

    def _write(self, data: dict[str, Any]) -> None:
        try:
            st = os.stat(self.path)
            owner, mode = (st.st_uid, st.st_gid), st.st_mode & 0o777
        except FileNotFoundError:
            # A file root makes, as `admin demo password` may before any grant, is the
            # folder's owner's, the service's, as the service would have made it.
            st = os.stat(self.path.parent)
            owner, mode = (st.st_uid, st.st_gid), 0o600
        fd, tmp = tempfile.mkstemp(prefix=".grants-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1, sort_keys=True)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, mode)
            if owner is not None and hasattr(os, "chown") and owner != (os.geteuid(),
                                                                        os.getegid()):
                os.chown(tmp, *owner)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def _held(data: dict[str, Any], token: str, kind: str, now: datetime
          ) -> tuple[str, dict[str, Any], dict[str, Any]] | None:
    """The grant's id, the token's entry and the grant's entry of an unexpired, unused token of
    `kind` whose grant stands and hasn't expired."""
    held = data["tokens"].get(_hash(token))
    if (not isinstance(held, dict) or held.get("kind") != kind or held.get("used")
            or (expires := _time(held.get("expires"))) is None or expires <= now):
        return None
    entry = data["grants"].get(held.get("grant"))
    if not isinstance(entry, dict):
        return None
    ends = _time(entry.get("expires"))
    if ends is not None and ends <= now:
        return None
    return held["grant"], held, entry


def _delete(data: dict[str, Any], gone: set[Any]) -> None:
    """Deletes the grants `gone` with every token of them."""
    for gid in gone:
        data["grants"].pop(gid, None)
    for token in [t for t, held in data["tokens"].items()
                  if not isinstance(held, dict) or held.get("grant") in gone]:
        del data["tokens"][token]


def _prune(data: dict[str, Any], now: datetime) -> None:
    """Deletes the grants past their time, with their tokens, and every token past its own."""
    _delete(data, {gid for gid, entry in data["grants"].items()
                   if isinstance(entry, dict) and (ends := _time(entry.get("expires"))) is not None
                   and ends <= now})
    for token in [t for t, held in data["tokens"].items()
                  if not isinstance(held, dict)
                  or (expires := _time(held.get("expires"))) is None or expires <= now]:
        del data["tokens"][token]


def _new_id(taken: dict[str, Any]) -> str:
    while True:
        grant_id = f"g-{secrets.token_hex(4)}"
        if grant_id not in taken:
            return grant_id


def _pbkdf2(password: str, salt: bytes, iterations: int) -> bytes:
    if not 1 <= iterations <= 10_000_000:
        raise ValueError("not a password's iteration count")
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def _demo(data: dict[str, Any]) -> tuple[str, dict[str, str]] | None:
    """The Demo Household and its reviewer addresses' password hashes, from the file's `demo`.
    A file written before #1242 kept one address and its password beside the Household."""
    found = data.get("demo")
    if not (isinstance(found, dict) and isinstance(found.get("household"), str)):
        return None
    passwords = found.get("passwords")
    if not isinstance(passwords, dict):
        passwords = {found.get("address"): found.get("password")}
    return found["household"], {a: h for a, h in passwords.items()
                                if a in DEMO_ADDRESSES and isinstance(h, str)}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _stamp(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _grant(grant_id: str, entry: dict[str, Any]) -> Grant:
    return Grant(id=grant_id, household=str(entry.get("household", "")),
                 client_id=str(entry.get("client_id", "")),
                 client_name=str(entry.get("client_name", "")),
                 resource=str(entry.get("resource", "")),
                 address=str(entry.get("address", "")),
                 created=_time(entry.get("created")) or datetime.min.replace(tzinfo=UTC),
                 last_used=_time(entry.get("last_used")),
                 expires=_time(entry.get("expires")),
                 serial=int(entry.get("serial") or 0))
