"""The hosted Agent Connector's grants (ADR 0058): which agent a Hosted Household connected, and
the tokens it holds, in one JSON file in the service's state.

A grant is one connection: its Household, the client (its id and the name it gives), the resource
its tokens are for, the Recipient's address that confirmed it with a mailed code, when it was made
and when a token of it was last used. A token is stored only as its SHA-256, with its grant, its
kind and when it expires, so the file holds no value an agent could use.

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
import json
import os
import secrets
import tempfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # Windows: the service and `admin` run on the Linux gateway only
    fcntl = None  # type: ignore[assignment]

ACCESS, REFRESH = "access", "refresh"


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


class Grants:
    """The grants file at `path`. A missing file has no grants; only `grant` creates it."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    # ── Made and used by the service

    def grant(self, household: str, client_id: str, client_name: str, resource: str,
              address: str, now: datetime) -> str:
        """A new grant's id."""
        with self._change(create=True) as data:
            grant_id = _new_id(data["grants"])
            data["grants"][grant_id] = {
                "household": household, "client_id": client_id, "client_name": client_name,
                "resource": resource, "address": address, "created": _stamp(now),
                "last_used": None}
        return grant_id

    def issue(self, grant_id: str, kind: str, lifetime: timedelta, now: datetime) -> str:
        """A new token of `kind` for the grant, valid for `lifetime`; only its hash is kept."""
        token = secrets.token_urlsafe(32)
        with self._change() as data:
            if grant_id not in data["grants"]:
                raise KeyError(grant_id)
            data["tokens"][_hash(token)] = {"grant": grant_id, "kind": kind,
                                            "expires": _stamp(now + lifetime)}
        return token

    def bearer(self, token: str, now: datetime, kind: str = ACCESS) -> Grant | None:
        """The grant of an unexpired token of `kind`, noted as used now; None for any other
        token, a revoked grant's among them."""
        if not self.path.exists():
            return None
        with self._change() as data:
            held = data["tokens"].get(_hash(token))
            if (not isinstance(held, dict) or held.get("kind") != kind
                    or _time(held.get("expires")) is None or _time(held["expires"]) <= now):
                return None
            entry = data["grants"].get(held.get("grant"))
            if entry is None:
                return None
            entry["last_used"] = _stamp(now)
            return _grant(held["grant"], entry)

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
            for gid in gone:
                del data["grants"][gid]
            for token in [t for t, held in data["tokens"].items()
                          if not isinstance(held, dict) or held.get("grant") in gone]:
                del data["tokens"][token]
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
            owner, mode = None, 0o600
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


def _new_id(taken: dict[str, Any]) -> str:
    while True:
        grant_id = f"g-{secrets.token_hex(4)}"
        if grant_id not in taken:
            return grant_id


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
                 last_used=_time(entry.get("last_used")))
