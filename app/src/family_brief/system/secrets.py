"""Reading, storing and deleting Parent Recap's secrets: the Gmail App Password, the Claude token,
the Gateway Key, the Eepos, eVaka and Konnect passwords, and setup's Wilma passwords from 0.11 to 0.15 until
they move to the wilma CLI's own keychain items (ADR 0020, #710, #849). Each system has its adapter: the Keychain on macOS, Credential
Manager on Windows, owner-only files on Linux, which on a Hosted Household hold only
a token of the server's decrypt service (ADR 0061, #1230)."""
from __future__ import annotations

from . import adapter
from .secrets_error import Reason, SecretsError  # noqa: F401  callers catch secrets.SecretsError

_adapter = adapter("secrets")

STORE: str = _adapter.STORE  # the store's name for messages


def get(name: str) -> str | None:
    """The secret stored under `name`, or None when there is none."""
    return _adapter.get(name)


def put(name: str, value: str) -> None:
    """Stores `value`, one line, under `name`, so the evening run can read it without asking the
    family."""
    _adapter.put(name, value)


def has(name: str) -> bool:
    """Whether a secret is stored under `name`, without reading it, so the family is never
    asked."""
    return _adapter.has(name)


def put_typed(name: str) -> None:
    """Stores under `name` a secret the family types at the store's own prompt in this terminal,
    so it never passes through Parent Recap. Read it back with `get` to check it."""
    _adapter.put_typed(name)


def delete(name: str) -> None:
    """Deletes the secret stored under `name`; one that isn't there is fine."""
    _adapter.delete(name)


def where(name: str) -> str:
    """Where the family finds the secret stored under `name` in the store's own app."""
    return _adapter.where(name)


def deleting_asks() -> str:
    """What the store asks the family when one of its secrets is deleted; empty when nothing."""
    return _adapter.DELETING_ASKS


def encrypt_plain() -> tuple[int, int]:
    """On a Hosted Household's Linux user only (ADR 0061, #1230): encrypts the secrets still kept
    as plain files. Returns how many it encrypted and how many were already."""
    if not hasattr(_adapter, "encrypt_plain"):
        raise SecretsError(f"the {STORE} keeps secrets as the system does: nothing to encrypt")
    return _adapter.encrypt_plain()


def hosted() -> bool:
    """Whether this process runs as a Hosted Household's Linux user, whose secrets the server's
    decrypt service encrypts (ADR 0061); False on every other system and user."""
    return bool(getattr(_adapter, "hosted", lambda: False)())


def reachable() -> bool:
    """Whether the store may be written from here: False in tmux or over SSH on macOS when a
    throwaway item can't be written there, as macOS shows no prompt. Windows says so only when a
    secret is written."""
    return _adapter.reachable()
