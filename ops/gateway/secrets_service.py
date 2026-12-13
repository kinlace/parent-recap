#!/usr/bin/env python3
"""The decrypt service (ADR 0061, #1229): the only process on the gateway that talks to OCI Vault.

A Hosted Household's secrets are stored encrypted with one key in OCI Vault. This service, root's,
listens on a Unix socket (parent-recap-secrets.socket, which systemd opens and hands over as file
descriptor 3), learns who is calling from SO_PEERCRED, and encrypts or decrypts only for that
caller's own Household: the label `ph-XXXXXXXX` of its user. It calls Vault as the VM's instance
principal; the Households' users can't reach the metadata endpoint themselves (gateway-setup.sh).

One request per connection, one JSON line each way:

  {"op": "ping"}                      -> {"ok": true}            (any caller; no Vault call)
  {"op": "encrypt", "plaintext": B64} -> {"ok": true, "token": "pr1:ph-XXXXXXXX:CIPHERTEXT"}
  {"op": "decrypt", "token": TOKEN}   -> {"ok": true, "plaintext": B64}

The token names its Household. Vault is given the label as the associated data of both calls and
refuses a ciphertext asked for under another label (400 InvalidParameter, tested on the key
2026-12-13). This service checks first anyway: decrypt refuses a token whose label isn't the
caller's before asking Vault anything. A caller that isn't a Household's user is refused every op but ping.

It never logs a plaintext or a ciphertext, nor anything of a request but who asked and what for,
and no exception's message, which the OCI SDK fills with the request's details.

KEY_ID and CRYPTO_ENDPOINT come from /etc/parent-recap-secrets/vault.env, root's alone.
"""
from __future__ import annotations

import base64
import binascii
import grp
import json
import logging
import os
import pwd
import re
import socket
import struct
import sys
import threading
from collections.abc import Callable
from typing import Protocol

log = logging.getLogger("parent-recap-secrets")

LABEL = re.compile(r"ph-[0-9a-f]{8}")
HOUSEHOLDS_GROUP = "parent-recap-households"  # as household-user puts each Household's user in it
TOKEN = re.compile(r"pr1:(?P<label>ph-[0-9a-f]{8}):(?P<ciphertext>[A-Za-z0-9+/=_-]+)")
# 4096 characters is OCI's limit for the associated data; this is far under it and a request's.
MAX_REQUEST = 64 * 1024
MAX_PLAINTEXT = 16 * 1024
TIMEOUT = 10  # seconds a caller has to send its request
EX_CONFIG = 78  # a setting is missing, which restarting won't fix


class Refused(Exception):
    """A request the service won't carry out; its message is the reason said to the caller."""


class VaultDown(Exception):
    """Vault didn't answer, or answered with an error."""


class Vault(Protocol):
    def encrypt(self, plaintext: bytes, context: dict[str, str]) -> str: ...

    def decrypt(self, ciphertext: str, context: dict[str, str]) -> bytes: ...


# ── Who is calling

def peer_uid(conn: socket.socket) -> int:
    """The uid of the process on the other end, as the kernel recorded it when it connected."""
    creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    _pid, uid, _gid = struct.unpack("3i", creds)  # struct ucred, unix(7): pid, uid, gid
    return uid


def household_of(uid: int) -> str | None:
    """The label of the Household whose user has `uid`, or None when it isn't a Household's: a
    user named ph-XXXXXXXX that is also a member of the Households' group, as household-user
    makes each one."""
    try:
        user = pwd.getpwuid(uid)
        group = grp.getgrnam(HOUSEHOLDS_GROUP)
    except KeyError:
        return None
    if not LABEL.fullmatch(user.pw_name):
        return None
    if user.pw_gid != group.gr_gid and user.pw_name not in group.gr_mem:
        return None
    return user.pw_name


# ── Requests

def context(label: str) -> dict[str, str]:
    """The associated data of every Encrypt and Decrypt: the Household's label."""
    return {"household": label}


def handle(request: object, label: str | None, vault: Vault) -> dict:
    """The answer to one request from the Household `label` (None: not a Household's user)."""
    if not isinstance(request, dict):
        raise Refused("bad request")
    op = request.get("op")
    if op == "ping":
        return {"ok": True}
    if op not in ("encrypt", "decrypt"):
        raise Refused("bad request")
    if label is None:
        raise Refused("refused")
    if op == "encrypt":
        plaintext = _bytes(request.get("plaintext"))
        if not 0 < len(plaintext) <= MAX_PLAINTEXT:
            raise Refused("bad request")
        ciphertext = vault.encrypt(plaintext, context(label))
        return {"ok": True, "token": f"pr1:{label}:{ciphertext}"}
    token = request.get("token")
    found = TOKEN.fullmatch(token) if isinstance(token, str) else None
    if found is None:
        raise Refused("bad request")
    # The service's own check, before Vault is asked: a Household gets only its own secrets.
    if found["label"] != label:
        raise Refused("refused")
    plaintext = vault.decrypt(found["ciphertext"], context(label))
    return {"ok": True, "plaintext": base64.b64encode(plaintext).decode()}


def _bytes(value: object) -> bytes:
    if not isinstance(value, str):
        raise Refused("bad request")
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise Refused("bad request") from None


def serve_one(conn: socket.socket, vault: Vault,
              peer: Callable[[socket.socket], int] = peer_uid,
              household: Callable[[int], str | None] = household_of) -> None:
    """Reads the request on `conn`, answers it and closes. Logs who asked, what for and how it
    went, nothing of the request or the answer."""
    with conn:
        conn.settimeout(TIMEOUT)
        op, label = "?", None
        try:
            uid = peer(conn)
            label = household(uid)
            raw = _read_line(conn)
            request = json.loads(raw)
            op = request.get("op", "?") if isinstance(request, dict) else "?"
            answer = handle(request, label, vault)
            outcome = "ok"
        except Refused as e:
            answer, outcome = {"ok": False, "error": str(e)}, str(e)
        except VaultDown:
            answer, outcome = {"ok": False, "error": "vault unavailable"}, "vault unavailable"
        except (ValueError, OSError):
            answer, outcome = {"ok": False, "error": "bad request"}, "bad request"
        if op != "ping" or outcome != "ok":
            log.info("%s %s: %s", label or "not a Household", op, outcome)
        try:
            conn.sendall(json.dumps(answer).encode() + b"\n")
        except OSError:
            pass


def _read_line(conn: socket.socket) -> bytes:
    data = b""
    while b"\n" not in data:
        chunk = conn.recv(4096)
        if not chunk:
            break
        data += chunk
        if len(data) > MAX_REQUEST:
            raise Refused("bad request")
    return data.split(b"\n", 1)[0]


def serve(listener: socket.socket, vault: Vault, stop: threading.Event | None = None,
          **who: Callable) -> None:
    """Takes connections until `stop` is set, each on its own thread so a slow caller waits alone."""
    listener.settimeout(1)
    while not (stop and stop.is_set()):
        try:
            conn, _ = listener.accept()
        except TimeoutError:
            continue
        threading.Thread(target=serve_one, args=(conn, vault), kwargs=who, daemon=True).start()


# ── Vault

class OciVault:
    """Encrypt and Decrypt with the one key, as the VM's instance principal. The SDK is imported
    here, so that what doesn't call OCI needs no SDK."""

    def __init__(self, key_id: str, crypto_endpoint: str) -> None:
        import oci

        self._oci = oci
        self.key_id = key_id
        signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
        self._client = oci.key_management.KmsCryptoClient({}, crypto_endpoint, signer=signer)

    def encrypt(self, plaintext: bytes, context: dict[str, str]) -> str:
        details = self._oci.key_management.models.EncryptDataDetails(
            key_id=self.key_id, plaintext=base64.b64encode(plaintext).decode(),
            associated_data=context)
        try:
            return self._client.encrypt(details).data.ciphertext
        except Exception as e:
            raise VaultDown(type(e).__name__) from None

    def decrypt(self, ciphertext: str, context: dict[str, str]) -> bytes:
        details = self._oci.key_management.models.DecryptDataDetails(
            key_id=self.key_id, ciphertext=ciphertext, associated_data=context)
        try:
            return base64.b64decode(self._client.decrypt(details).data.plaintext)
        except Exception as e:
            raise VaultDown(type(e).__name__) from None


def listener_from_systemd() -> socket.socket:
    """The socket parent-recap-secrets.socket opened: file descriptor 3 (sd_listen_fds(3))."""
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        sys.exit("run by parent-recap-secrets.socket, which hands over the socket")
    return socket.socket(fileno=3)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    key_id = os.environ.get("KEY_ID", "").strip()
    endpoint = os.environ.get("CRYPTO_ENDPOINT", "").strip()
    if not key_id or not endpoint.startswith("https://"):
        print("KEY_ID and CRYPTO_ENDPOINT (https://...) are missing from "
              "/etc/parent-recap-secrets/vault.env: README \"The hosted secrets service\"",
              file=sys.stderr)
        return EX_CONFIG
    serve(listener_from_systemd(), OciVault(key_id, endpoint))
    return 0


if __name__ == "__main__":
    sys.exit(main())
