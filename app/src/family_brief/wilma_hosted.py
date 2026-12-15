"""Wilma on a Hosted Household (ADR 0061, #1231): no profile with a password in the wilma CLI's own
config, which every backup and snapshot would hold, but the sign-in's address, username and Kids in
the Household's config (`WilmaSignin`) and its password, with its two-step key if it has one, in the
secrets store, encrypted by the server's decrypt service. Each CLI call gets them in its own
environment, `WILMA_TENANT`, `WILMA_USERNAME`, `WILMA_PASSWORD` and `WILMA_TOTP_SECRET`, which win
over any saved config, and which give the CLI exactly one account per process, so a Household with
two sign-ins runs it once per sign-in (collectors/wilma.py).

The CLI saves the session of such a login under two keys in `wilmai-sessions.json` beside its
config, and one of them holds a fast, unsalted hash of the password:

- v1, `sessionKeyV1`: SHA-256 of "<address>\\n<username in lower case>\\n<password>".
- v2, `sessionKeyV2`: SHA-256 of "wilmai-session-v2\\n<address>\\n<username in lower case>", which
  holds nothing of the password and with which the next call finds the session.

https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/dist/session-keys.js (the keys, `fileLoginKeys`, which
every file and environment login uses, and `keychainLoginKeys`, which saves v2 alone),
https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/dist/agent-data.js (`saveUnder` saves every key of a
login on each save),
https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/dist/session-store.js (the file and its writes), and
https://unpkg.com/@wilm-ai/wilma-cli@2.5.0/dist/credentials.js (`resolveAccount`: the environment
login, its address as `resolveTenant` gives it). So `Reading.scrub` removes the v1 keys from the
file after each call. The CLI writes v1 again on its next save, so a backup taken while a call runs
can still hold one; upstream could stop that with an environment login that saves v2 alone
(docs/spikes/1134-hosted-wilma-password-encryption.md). Pinned with `setup_wilma.WILMA_CLI_VERSION`:
a new CLI version means checking these files again.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import yaml

from .config import Config, WilmaSignin, WilmaStudent
from .system import secrets

log = logging.getLogger(__name__)

ENV_VARS = ("WILMA_TENANT", "WILMA_USERNAME", "WILMA_PASSWORD", "WILMA_TOTP_SECRET")
# The codes a WilmaError gets when the password can't be had, which doctor explains (ops.py).
SECRET_MISSING = "hosted_secret_missing"
SECRET_UNREADABLE = "hosted_secret_unreadable"


def password_name(url: str, username: str) -> str:
    """The name of the secret that holds the password of the sign-in as `username` at the Wilma
    `url`. A username may be an email address, which no store's name may have."""
    return "wilma-password-" + _digest(url, username)


def totp_name(url: str, username: str) -> str:
    """The name of the secret that holds that sign-in's two-step key."""
    return "wilma-totp-" + _digest(url, username)


def _digest(url: str, username: str) -> str:
    from . import setup_wilma
    key = f"{setup_wilma.normalized(url)}\n{username.strip().casefold()}"
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def v1_keys(url: str, username: str, password: str) -> set[str]:
    """The v1 keys the CLI may have saved a login's session under: with the address as the
    Household's config has it, and as the CLI normalizes it (`normalizeTenantUrl` in
    tenant-search.js), each without one slash at its end (`address` in session-keys.js)."""
    from . import setup_wilma
    addresses = {a[:-1] if a.endswith("/") else a for a in (url, setup_wilma.normalized(url))}
    return {hashlib.sha256(f"{a}\n{username.lower()}\n{password}".encode()).hexdigest()
            for a in addresses}


def v2_keys(url: str, username: str) -> set[str]:
    """The v2 keys the CLI saves a login's session under, which hold nothing of the password: with
    the address as `v1_keys` takes it."""
    from . import setup_wilma
    addresses = {a[:-1] if a.endswith("/") else a for a in (url, setup_wilma.normalized(url))}
    return {hashlib.sha256(f"wilmai-session-v2\n{a}\n{username.lower()}".encode()).hexdigest()
            for a in addresses}


# How old a saved session the CLI still tries (SESSION_TTL_MS in session-store.js): an older one it
# doesn't, and signs in again.
SESSION_TTL = timedelta(hours=6)


def session_saved_at(url: str, username: str, now: datetime, path: Path | None = None) -> datetime | None:
    """When the CLI saved the session of the login it continues, which it saves only when it signs
    in (`onLogin` in wilma-client, `rememberSession` in agent-data.js): so when it last signed in. None
    when it has no session it would try at `now`, so its next command signs in."""
    try:
        saved = json.loads((path or sessions_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict):
        return None
    times = [entry["savedAt"] for key in v2_keys(url, username)
             if isinstance(entry := saved.get(key), dict) and isinstance(entry.get("state"), str)
             and isinstance(entry.get("savedAt"), (int, float)) and not isinstance(entry["savedAt"], bool)]
    if not times:
        return None
    at = datetime.fromtimestamp(max(times) / 1000, tz=timezone.utc)
    return at if now - at <= SESSION_TTL else None


def sessions_path() -> Path:
    """The CLI's sessions file, beside its config, found the way it finds them."""
    from . import setup_wilma
    return setup_wilma.config_path().with_name(setup_wilma.SESSIONS)


def scrub(url: str, username: str, password: str, path: Path | None = None) -> int:
    """Removes the v1 session keys of the login from the CLI's sessions file, so it holds nothing
    derived from the password, keeping the session under its v2 key. Written in one step, as the CLI
    writes it, and not at all when there's nothing to remove. Returns how many keys it removed.
    Never raises: a file it can't read or write is logged, with no key in the line."""
    path = path or sessions_path()
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return 0
    except (OSError, ValueError):
        log.warning("The wilma CLI's sessions file couldn't be read to remove the password's hash")
        return 0
    v1 = v1_keys(url, username, password)
    if not isinstance(saved, dict) or not (gone := v1 & saved.keys()):
        return 0
    for key in gone:
        del saved[key]
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(saved, separators=(",", ":"), ensure_ascii=False))
        tmp.replace(path)
    except OSError as e:
        log.warning("The wilma CLI's sessions file couldn't be rewritten without the password's "
                    "hash: %s", e.strerror)
        tmp.unlink(missing_ok=True)
        return 0
    return len(gone)


class Reading:
    """The sign-ins of a Hosted Household for one reading of Wilma. Each one's password is asked
    of the secrets service once, when the first call needs it, and kept in memory until the
    reading ends, so a reading is one call to the service, not one per CLI command."""

    def __init__(self, signins: list[WilmaSignin]) -> None:
        self.signins = signins
        self._had: dict[str, tuple[str, str | None] | Exception] = {}

    def secrets_of(self, signin: WilmaSignin) -> tuple[str, str | None]:
        """The sign-in's password and two-step key. Raises secrets.SecretsError when the store
        can't give them, and LookupError when it has no password; a failure is kept too, so a
        service that is down is asked once for the whole reading, not for each command."""
        key = f"{signin.tenant_url}\n{signin.username}"
        if key not in self._had:
            try:
                password = secrets.get(password_name(signin.tenant_url, signin.username))
                if not password:
                    raise LookupError("the Wilma password is no longer stored")
                totp_key = totp_name(signin.tenant_url, signin.username)
                self._had[key] = (password, secrets.get(totp_key) if secrets.has(totp_key) else None)
            except (secrets.SecretsError, LookupError) as e:
                self._had[key] = e
        had = self._had[key]
        if isinstance(had, Exception):
            raise had
        return had

    @contextmanager
    def environment(self, signin: WilmaSignin, base: dict[str, str]) -> Iterator[dict[str, str]]:
        """`base`, the wilma CLI's environment, with this sign-in's `WILMA_*` for one call; the
        CLI's sessions file is scrubbed of the password's hash when the call is over, however it
        ended."""
        password, totp = self.secrets_of(signin)
        env = {k: v for k, v in base.items() if k not in ENV_VARS}
        env.update(WILMA_TENANT=signin.tenant_url, WILMA_USERNAME=signin.username,
                   WILMA_PASSWORD=password)
        if totp:
            env["WILMA_TOTP_SECRET"] = totp
        try:
            yield env
        finally:
            scrub(signin.tenant_url, signin.username, password)


def reading(cfg: Config | None = None) -> Reading | None:
    """A Hosted Household's reading of Wilma, or None when this isn't one, or its config has no
    sign-in yet: one signed up before #1231 still has its profile in the CLI's config until
    `signup encrypt-secrets` moves it, and reads from there."""
    if not secrets.hosted():
        return None
    try:
        cfg = cfg or Config.load()
    except (OSError, ValueError, yaml.YAMLError):
        return None
    return Reading(cfg.wilma.signins) if cfg.wilma.signins else None


def profiles(signins: list[WilmaSignin]) -> list[dict[str, Any]]:
    """The sign-ins as the wilma CLI's profiles look, which the rest of the program reads Wilma's
    sign-ins as (`setup_wilma.signins`), without a password."""
    return [{"id": f"{s.tenant_url}|{s.username}", "tenantUrl": s.tenant_url,
             "tenantName": s.tenant_name, "username": s.username,
             "students": [{"studentNumber": k.student_number, "name": k.name} for k in s.students]}
            for s in signins]


def signin_of(tenant: dict[str, Any], username: str, students: Any = None) -> WilmaSignin:
    """The sign-in as the Household's config keeps it, from the tenant (`url`, `name`) and the
    Kids the CLI listed for it (`studentNumber`, `name`)."""
    from . import setup_wilma
    kids = [WilmaStudent(student_number=s["studentNumber"], name=s["name"])
            for s in students or [] if isinstance(s, dict)
            and isinstance(s.get("studentNumber"), str) and isinstance(s.get("name"), str)]
    return WilmaSignin(tenant_url=setup_wilma.normalized(tenant["url"]),
                       tenant_name=tenant["name"], username=username, students=kids)


def save(config: Path, signin: WilmaSignin, password: str, totp: str | None = None) -> None:
    """Stores the sign-in: its password, and its two-step key if it has one, in the secrets store,
    then the rest in the config's `wilma.signins`, in place of one for the same account. The
    secrets first, so a config never names a sign-in whose password isn't stored. Raises
    secrets.SecretsError, or OSError, ValueError or yaml.YAMLError for the config's."""
    from . import setup_save, setup_wilma
    secrets.put(password_name(signin.tenant_url, signin.username), password)
    if totp:
        secrets.put(totp_name(signin.tenant_url, signin.username), totp)
    data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    section = data["wilma"] if isinstance(data.get("wilma"), dict) else {}
    others = [s for s in section.get("signins") or []
              if not (isinstance(s, dict) and setup_wilma.same_account(
                  {"tenantUrl": s.get("tenant_url", ""), "username": s.get("username", "")},
                  {"tenantUrl": signin.tenant_url, "username": signin.username}))]
    data["wilma"] = {**section, "signins": [*others, signin.model_dump()]}
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    Config.model_validate(yaml.safe_load(text))
    setup_save._write_private(config, text)


def migrate(config: Path) -> tuple[int, int]:
    """The one-off of #1231, for the Hosted Household whose user runs it (`signup encrypt-secrets`):
    moves each Wilma sign-in the wilma CLI's config holds, with its password and two-step key, into
    `save`'s places, removes the profile, and so the password, from the CLI's config, and scrubs the
    v1 session keys, leaving the sessions under their v2 keys. Returns how many it moved and how
    many the config already had. Safe to run again. Raises secrets.SecretsError at the first it
    can't store, leaving that profile as it was. Prints and logs nothing of the password, the key
    or a hash.

    The order is what makes a run cut off halfway safe: the secrets and the config entry first, the
    CLI's profile after, so a run that stopped between them finds the profile again and stores it
    again, the same."""
    from . import setup_wilma
    if not secrets.hosted():
        raise secrets.SecretsError("this user isn't a Hosted Household's: its Wilma sign-in stays "
                                   "in the wilma CLI's config")
    before = {(s.tenant_url, s.username.casefold()) for s in Config.load(config).wilma.signins}
    cli = setup_wilma.config_path()
    moved: set[tuple[str, str]] = set()
    for profile in setup_wilma.profiles(cli):
        password = _revealed(profile.get("passwordObfuscated"))
        if not (isinstance(profile.get("tenantUrl"), str) and isinstance(profile.get("username"), str)
                and password):
            continue  # one that can't be read: not ours to move
        tenant = {"url": profile["tenantUrl"],
                  "name": profile.get("tenantName") or profile["tenantUrl"]}
        signin = signin_of(tenant, profile["username"], profile.get("students"))
        save(config, signin, password, _revealed(profile.get("totpSecretObfuscated")))
        _drop_profile(cli, profile.get("id"))
        scrub(profile["tenantUrl"], profile["username"], password)
        moved.add((signin.tenant_url, signin.username.casefold()))
    return len(moved), len(before - moved)


def _drop_profile(cli: Path, profile_id: Any) -> None:
    """Removes the profile from the CLI's config and nothing else, not even its sessions: unlike
    `setup_wilma.remove_profile`, which ends them too, since this one's moved, not ended."""
    from . import setup_wilma
    raw = setup_wilma._read(cli)
    raw["profiles"] = [p for p in raw["profiles"]
                       if not (isinstance(p, dict) and p.get("id") == profile_id)]
    if raw.get("lastProfileId") == profile_id:
        raw["lastProfileId"] = next((p["id"] for p in raw["profiles"] if isinstance(p, dict)
                                     and isinstance(p.get("id"), str)), None)
    setup_wilma._write_config(cli, raw)


def _revealed(obfuscated: Any) -> str | None:
    """What the CLI's Base64 of a secret holds, or None when it holds none."""
    import base64
    if not isinstance(obfuscated, str) or not obfuscated:
        return None
    try:
        text = base64.b64decode(obfuscated, validate=True).decode()
    except (ValueError, UnicodeDecodeError):
        return None
    from . import setup_wilma
    return text.removeprefix(setup_wilma.SALT) if text.startswith(setup_wilma.SALT) else None
