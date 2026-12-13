"""The Linux adapter of `secrets`: one file per secret in `~/.family/secrets`, the Household's
config folder, which only its own user may read. A server has no Keychain or Credential
Manager, and libsecret needs a desktop session and a daemon the evening job's user doesn't have
(ADR 0061).

On a family's own Linux machine the files hold the secret itself and get the protection of a file
only its owner can read, as the wilma CLI's own sign-in has, no more: whoever reads the disk as
root reads them too. On a Hosted Household's user (`hosted()`) a file holds only a token the
server's decrypt service gave for the secret (ADR 0061, #1230): `put` asks the service to encrypt,
`get` asks it to decrypt, so a copy of a backup or snapshot holds none. Each secret is written whole
to a new file and then moved into place, so a run cut off halfway leaves the old secret, never half
of a new one."""
from __future__ import annotations

import contextlib
import getpass
import json
import os
import re
import socket
from base64 import b64decode, b64encode
from pathlib import Path

from .secrets_error import SecretsError

SOCKET = "/run/parent-recap-secrets.sock"  # ops/gateway/parent-recap-secrets.socket
HOUSEHOLDS_GROUP = "parent-recap-households"  # as `household-user` puts each Household's user in it
TIMEOUT = 15  # seconds the service has to answer: Vault is a call over the internet
TOKEN = re.compile(r"pr1:ph-[0-9a-f]{8}:[A-Za-z0-9+/=_-]+")
DELETING_ASKS = ""  # a file is deleted without asking


def hosted() -> bool:
    """Whether this process runs as a Hosted Household's user: named `ph-XXXXXXXX` and in the
    Households' group, the test the decrypt service itself applies to a caller. The user, not the
    config's `hosted`, so that a secret is never written plain on the server for want of a config
    (ADR 0061)."""
    try:  # Unix only: this module is imported on Windows too, through `secrets`' tests
        import grp
        import pwd
    except ImportError:
        return False
    try:
        user = pwd.getpwuid(os.geteuid())
        group = grp.getgrnam(HOUSEHOLDS_GROUP)
    except KeyError:
        return False
    return bool(re.fullmatch(r"ph-[0-9a-f]{8}", user.pw_name)) and (
        user.pw_gid == group.gr_gid or user.pw_name in group.gr_mem)


STORE = "encrypted file" if hosted() else "owner-only file"  # the store's name for messages


def _folder() -> Path:
    return Path.home() / ".family" / "secrets"


def _path(key: str) -> Path:
    # The names are Parent Recap's own; one that would leave the folder is a bug, not a secret.
    if not re.fullmatch(r"[A-Za-z0-9_.@+-]+", key) or key.strip(".") == "":
        raise ValueError(f"not a secret's name: {key!r}")
    return _folder() / key


# ── The decrypt service

def _connect() -> socket.socket:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(TIMEOUT)
        s.connect(SOCKET)
    except OSError:
        s.close()
        raise
    return s


def _ask(request: dict) -> dict:
    """The service's answer to one request, or SecretsError when it, or Vault behind it, doesn't
    give one. Its message never carries a plaintext or a token."""
    try:
        with _connect() as s:
            s.sendall(json.dumps(request).encode() + b"\n")
            data = b""
            while b"\n" not in data:
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
        answer = json.loads(data.split(b"\n", 1)[0])
    except (OSError, ValueError):  # no socket, no answer in time, or not JSON
        raise SecretsError("the secrets service on this server didn't answer") from None
    if not isinstance(answer, dict):
        raise SecretsError("the secrets service gave an answer that isn't one")
    if answer.get("ok") is not True:
        why = answer.get("error")
        if why == "vault unavailable":
            raise SecretsError("the secrets service couldn't reach OCI Vault")
        raise SecretsError(f"the secrets service refused the request ({str(why)[:40]})")
    return answer


def _encrypt(value: str) -> str:
    token = _ask({"op": "encrypt", "plaintext": b64encode(value.encode()).decode()}).get("token")
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise SecretsError("the secrets service gave back no token")
    return token


def _decrypt(token: str) -> str:
    plaintext = _ask({"op": "decrypt", "token": token}).get("plaintext")
    try:
        return b64decode(plaintext, validate=True).decode()
    except (TypeError, ValueError):
        raise SecretsError("the secrets service gave back no secret") from None


# ── The files

def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").rstrip("\n") or None
    except FileNotFoundError:
        return None
    except OSError as e:
        raise SecretsError(f"{path.name} couldn't be read from {path}: {e.strerror}",
                           code=e.errno)


def get(key: str) -> str | None:
    value = _read(_path(key))
    # A file on a Hosted Household that holds no token is one `encrypt_plain` hasn't reached yet:
    # read as it is, so the evening between a deploy and the migration still runs.
    return _decrypt(value) if value and hosted() and TOKEN.fullmatch(value) else value


def put(key: str, value: str) -> None:
    if "\n" in value or "\r" in value:
        raise ValueError("a secret on one line only")
    _write(key, _encrypt(value) if hosted() else value)


def _write(key: str, content: str) -> None:
    """Replaces the file of `key` with `content`, the secret or its token."""
    path = _path(key)
    incoming = path.with_name(f".{key}.incoming")
    try:
        for folder in (path.parent.parent, path.parent):  # the config folder, then its own
            folder.mkdir(mode=0o700, exist_ok=True)
        path.parent.chmod(0o700)  # also a folder an older install left open to others
        incoming.unlink(missing_ok=True)
        fd = os.open(incoming, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with open(fd, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), 0o600)  # whatever the umask
            f.write(content + "\n")
            f.flush()
            os.fsync(f.fileno())  # on disk before it replaces the old one
        os.replace(incoming, path)
    except OSError as e:
        with contextlib.suppress(OSError):
            incoming.unlink(missing_ok=True)
        raise SecretsError(f"{key} couldn't be stored in {path}: {e.strerror}", code=e.errno)


def put_typed(key: str) -> None:
    try:
        value = getpass.getpass(f"Paste or type {key} (hidden input): ").strip()
    except (KeyboardInterrupt, EOFError, OSError):
        value = ""
    if not value:
        raise SecretsError(f"{key} wasn't stored")
    put(key, value)


def has(key: str) -> bool:
    return _path(key).is_file()


def delete(key: str) -> None:
    try:
        _path(key).unlink(missing_ok=True)
    except OSError as e:
        raise SecretsError(f"{key} couldn't be deleted. Delete the file yourself: {_path(key)}",
                           code=e.errno)


def where(key: str) -> str:
    return str(_path(key))


def reachable() -> bool:
    return True  # a file in the user's own home needs no session


# ── The one-off migration (#1230)

def encrypt_plain() -> tuple[int, int]:
    """On a Hosted Household's user, encrypts each secret still kept as plain text, replacing its
    file with the token, and removes a `.incoming` file a cut-off plain write left. Returns how
    many it encrypted and how many were already encrypted. Safe to run again. Raises SecretsError
    at the first secret the service doesn't encrypt, leaving that file as it was."""
    if not hosted():
        raise SecretsError("this user isn't a Hosted Household's: its secrets stay plain files")
    folder = _folder()
    try:
        files = sorted(folder.iterdir()) if folder.is_dir() else []
    except OSError as e:
        raise SecretsError(f"{folder} couldn't be read: {e.strerror}", code=e.errno)
    done = already = 0
    for path in files:
        if path.name.startswith(".") and path.name.endswith(".incoming"):
            with contextlib.suppress(OSError):
                path.unlink()
            continue
        if path.name.startswith(".") or not path.is_file() \
                or not re.fullmatch(r"[A-Za-z0-9_.@+-]+", path.name):  # not one of ours
            continue
        value = _read(path)
        if value is None:
            continue
        if TOKEN.fullmatch(value):
            already += 1
            continue
        _write(path.name, _encrypt(value))
        done += 1
    return done, already
