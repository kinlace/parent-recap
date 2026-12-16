"""The Agent Relay's access tokens (ADR 0062, #1262): for a relay Household, the gateway's sign-in
issues an access token it signed, bound to that Household's own address, and the Household's
computer checks each one itself, with the gateway's public key, without asking the gateway.

A token is `prt1.<claims>.<signature>`: the claims are JSON, base64url, and the signature is an
SSH signature (`ssh-keygen -Y sign`, under NAMESPACE) of `prt1.<claims>`, the binary blob inside
its armour, base64url. The key is an Ed25519 SSH key the gateway's agents service holds; the
system's own ssh-keygen signs and checks, as for a release's signature (ADR 0047), so neither side
installs anything. The claims:

    {"iss": the gateway, "aud": "https://<relay hostname>/mcp", "scope": "read",
     "gid": the grant's id, "gen": the grant's number in its Household, "iat": …, "exp": …}

No address and no name: a token says which grant it is, not whose.

Revocation: refresh tokens stay on the gateway, which deletes them with their grant. The gateway
also sends the computer, over its relay connection, its Household's grants as they stand (`Grants
snapshot`): the ids of the grants that stand and the number of the last grant made. A token
is taken only while its grant is in the latest snapshot, or is newer than it (its `gen` is above
the snapshot's), so a revoked grant stops working on the computer as soon as the snapshot without
it arrives, and a computer that reconnects after missing one gets the current one first. Without
a snapshot or a key, no token is taken.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .system import profile

PREFIX = "prt1"
# The signatures' own namespace: a signature the key made for anything else isn't a token's.
NAMESPACE = "agent-token@parentrecap.com"
PRINCIPAL = "gateway"
SCOPE = "read"
# One line of an Ed25519 public key, as ssh-keygen writes it, without a comment: nothing else may
# reach the allowed signers file.
PUBLIC_KEY = re.compile(r"ssh-ed25519 [A-Za-z0-9+/]{68}")
# A computer's clock may run a little behind the gateway's.
SKEW_SECONDS = 300
MAX_TOKEN = 4096
MAX_CACHED = 1000
SECONDS = 10


class SigningError(RuntimeError):
    """The gateway's key couldn't sign a token."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]*", text):
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _armour(blob: bytes) -> str:
    body = base64.b64encode(blob).decode("ascii")
    lines = [body[i:i + 70] for i in range(0, len(body), 70)]
    return "-----BEGIN SSH SIGNATURE-----\n" + "\n".join(lines) + "\n-----END SSH SIGNATURE-----\n"


def _unarmour(text: str) -> bytes:
    lines = [line.strip() for line in text.strip().splitlines()]
    if len(lines) < 3 or lines[0] != "-----BEGIN SSH SIGNATURE-----" or lines[-1] != "-----END SSH SIGNATURE-----":
        raise SigningError("ssh-keygen wrote no signature")
    return base64.b64decode("".join(lines[1:-1]))


class Signer:
    """The gateway's: signs tokens with the private key at `key_file`, whose public key is beside
    it (`<key_file>.pub`, as ssh-keygen makes them)."""

    def __init__(self, key_file: Path, ssh_keygen: Path | None = None) -> None:
        self.key_file, self.ssh_keygen = Path(key_file), ssh_keygen or profile.current().ssh_keygen
        line = self.key_file.with_name(self.key_file.name + ".pub").read_text(encoding="ascii").split()
        public = " ".join(line[:2])
        if not PUBLIC_KEY.fullmatch(public):
            raise ValueError(f"{self.key_file}.pub isn't an Ed25519 public key")
        self.public_key = public

    def sign(self, claims: dict[str, Any]) -> str:
        signed = f"{PREFIX}.{_b64(json.dumps(claims, separators=(',', ':'), sort_keys=True).encode())}"
        try:
            done = subprocess.run([str(self.ssh_keygen), "-q", "-Y", "sign", "-f", str(self.key_file),
                                   "-n", NAMESPACE], input=signed.encode("ascii"), capture_output=True,
                                  timeout=SECONDS, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise SigningError(f"ssh-keygen couldn't sign ({e.__class__.__name__})") from None
        if done.returncode != 0:
            raise SigningError(f"ssh-keygen couldn't sign (exit {done.returncode})")
        return f"{signed}.{_b64(_unarmour(done.stdout.decode('ascii', 'replace')))}"


def _signature_holds(signed: str, blob: bytes, public_key: str, ssh_keygen: Path) -> bool:
    """Whether `blob` is the gateway key's signature of `signed` under NAMESPACE."""
    with tempfile.TemporaryDirectory(prefix="relay-token-") as folder:
        signers, signature = Path(folder) / "signers", Path(folder) / "signature"
        signers.write_text(f'{PRINCIPAL} namespaces="{NAMESPACE}" {public_key}\n', encoding="ascii")
        signature.write_text(_armour(blob), encoding="ascii")
        try:
            done = subprocess.run([str(ssh_keygen), "-Y", "verify", "-f", str(signers), "-I", PRINCIPAL,
                                   "-n", NAMESPACE, "-s", str(signature)], input=signed.encode("ascii"),
                                  capture_output=True, timeout=SECONDS, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return False
    return done.returncode == 0


@dataclass(frozen=True)
class Claims:
    grant: str
    generation: int
    audience: str
    expires: int


def snapshot(public_key: str, serial: int, grants: list[str]) -> dict[str, Any]:
    """What the gateway sends a computer: its key, and its Household's grants as they stand."""
    return {"key": public_key, "serial": serial, "grants": sorted(grants)}


class Access:
    """The computer's: whether an agent's bearer token reads this Household, its relay address
    being `audience` (`https://<relay hostname>/mcp`). `update` takes each snapshot the gateway
    sends over the connection."""

    def __init__(self, audience: str, ssh_keygen: Path | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.audience, self.clock = audience, clock
        self.ssh_keygen = ssh_keygen or profile.current().ssh_keygen
        self.key: str | None = None
        self.serial = 0
        self.grants: frozenset[str] = frozenset()
        self._verified: dict[str, Claims] = {}  # by the token's SHA-256, for the key it was checked with
        self._lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return self.key is not None

    def update(self, sent: Any) -> bool:
        """Takes a snapshot from the gateway; False, changing nothing, for one that isn't one."""
        if not isinstance(sent, dict):
            return False
        key, serial, grants = sent.get("key"), sent.get("serial"), sent.get("grants")
        if (not isinstance(key, str) or not PUBLIC_KEY.fullmatch(key) or isinstance(serial, bool)
                or not isinstance(serial, int) or serial < 0 or not isinstance(grants, list)
                or not all(isinstance(g, str) for g in grants)):
            return False
        with self._lock:
            if key != self.key:
                self._verified.clear()
            self.key, self.serial, self.grants = key, serial, frozenset(grants)
        return True

    def check(self, token: str) -> Claims | None:
        """The claims of a token that reads this Household now: signed by the gateway's key, for
        this address, with scope read, unexpired, and of a grant that stands. Else None."""
        with self._lock:
            key, serial, grants = self.key, self.serial, self.grants
        if key is None or len(token) > MAX_TOKEN:
            return None
        digest = hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()
        with self._lock:
            claims = self._verified.get(digest)
        if claims is None:
            claims = self._verify(token, key)
            if claims is None:
                return None
            with self._lock:
                if self.key == key:
                    if len(self._verified) >= MAX_CACHED:
                        self._verified.clear()
                    self._verified[digest] = claims
        now = self.clock()
        if claims.expires <= now:
            return None
        if claims.grant not in grants and claims.generation <= serial:
            return None  # revoked, or past its 30 days
        return claims

    def _verify(self, token: str, key: str) -> Claims | None:
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != PREFIX:
            return None
        try:
            payload = json.loads(_unb64(parts[1]))
            blob = _unb64(parts[2])
        except (ValueError, binascii.Error, UnicodeDecodeError):
            return None
        if not isinstance(payload, dict):
            return None
        grant, generation = payload.get("gid"), payload.get("gen")
        issued, expires = payload.get("iat"), payload.get("exp")
        scope = payload.get("scope")
        if (payload.get("aud") != self.audience or not isinstance(scope, str) or SCOPE not in scope.split()
                or not isinstance(grant, str) or not grant
                or not all(isinstance(n, int) and not isinstance(n, bool) for n in (generation, issued, expires))):
            return None
        if issued > self.clock() + SKEW_SECONDS or expires <= self.clock():
            return None
        if not _signature_holds(f"{parts[0]}.{parts[1]}", blob, key, self.ssh_keygen):
            return None
        return Claims(grant, generation, self.audience, expires)
