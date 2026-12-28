"""`parent-recap signup signin`: what the sign-up service runs as a Hosted Household's own user for
the page that replaces one of its Wilma, Eepos or eVaka sign-ins (signup/signin.py, ADR 0067). One
fixed command: what it is asked comes as JSON on stdin, a password among it, and it answers with one
line of JSON, which never holds a secret.

  {"do": "show"}

gives the Household's Recipients, each with its language, and its sign-ins: each one's id, Source,
place (`at`, for the check, and `place`, as the page shows it) and Kids, and its username only when
nothing else tells it from another.

  {"do": "replace", "id": "wilma-1a2b…", "by": "parent@example.com", "username": "…",
   "password": "…", "shows": [{"studentNumber": "1001", "name": "Mia Virtanen"}], "devices": {}}

puts the sign-in the service just checked, which showed the students `shows`, in place of that one,
when `by` still gets the Household's Brief and the students are the Kids the old one had. Its
password goes to the secrets store, encrypted (ADR 0061), and then its entry in the config takes the
old one's place, everything else in the config as it was. If the config can't be written, the
password goes back to what it was, so the old sign-in works until the new one is there whole. The
password of an old sign-in under another username is deleted last.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, Union

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from .. import setup_save, sources, wilma_hosted
from ..config import Config
from ..setup_report import outcome
from ..system import secrets

# Eepos's and eVaka's code is in their folders (ADR 0051), reached through their records.
eepos, evaka = sources.EEPOS.code("collector"), sources.EVAKA.code("collector")

log = logging.getLogger("family_brief.signup")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Show(_Strict):
    do: Literal["show"]


class Replace(_Strict):
    do: Literal["replace"]
    id: str
    by: str
    username: str = Field(pattern=r"\S")
    password: str = Field(pattern=r"^[^\r\n]+$")
    shows: list[dict[str, Any]]
    devices: dict[str, str] = {}


ASKED: TypeAdapter[Show | Replace] = TypeAdapter(
    Annotated[Union[Show, Replace], Field(discriminator="do")])


@dataclass
class Held:
    """One of the Household's sign-ins, whichever its Source."""
    source: str  # wilma, eepos or evaka: also its section of the config
    index: int  # in that section's `signins`
    signin: Any
    at: dict[str, str]  # where it signs in, as signup/signin.py's check needs it
    place: str  # the same, as the page shows it
    kids: list[str]
    secret: Callable[[str], str]  # the name of the secret that holds a username's password there

    @property
    def id(self) -> str:
        return f"{self.source}-" + self.secret(self.signin.username).rpartition("-")[2]


def held(cfg: Config) -> list[Held]:
    """The sign-ins the page may replace: only a Hosted Household's, whose Wilma ones are in its
    config (ADR 0061)."""
    if not cfg.hosted:
        return []
    out = [Held("wilma", i, s, {"url": s.tenant_url, "name": s.tenant_name}, s.tenant_name,
                [k.name for k in s.students],
                lambda username, url=s.tenant_url: wilma_hosted.password_name(url, username))
           for i, s in enumerate(cfg.wilma.signins if cfg.wilma.enabled else [])]
    out += [Held("eepos", i, s, {"school": s.school}, eepos.address(s.school), _named(s.kids),
                 lambda username, school=s.school: eepos.secret_name(school, username))
            for i, s in enumerate(cfg.eepos.signins)]
    out += [Held("evaka", i, s, {"city": s.city}, evaka.host_of(s.city), _named(s.kids),
                 lambda username, city=s.city: evaka.secret_name(city, username))
            for i, s in enumerate(cfg.evaka.signins)]
    return out


def _named(kids: dict[str, str]) -> list[str]:
    return list(dict.fromkeys(kids.values()))


def show(cfg: Config) -> dict[str, Any]:
    signins = held(cfg)
    looks = [(h.source, h.place, h.kids) for h in signins]
    return outcome("shown", recipients=_recipients(cfg), signins=[
        {"id": h.id, "source": h.source, "at": h.at, "place": h.place, "kids": h.kids,
         **({"username": h.signin.username} if looks.count(look) > 1 else {})}
        for h, look in zip(signins, looks)])


def _recipients(cfg: Config) -> list[dict[str, str]]:
    return [{"address": r.address, "language": cfg.language_of(r)} for r in cfg.email.to]


def replace(path: Path, cfg: Config, asked: Replace) -> dict[str, Any]:
    if asked.by.strip().lower() not in [r.address.strip().lower() for r in cfg.email.to]:
        return outcome("not-a-recipient")
    signins = held(cfg)
    old = next((h for h in signins if h.id == asked.id), None)
    if old is None:
        return outcome("gone")
    username = asked.username.strip()
    was, name = old.secret(old.signin.username), old.secret(username)
    if name != was and any(h.source == old.source and h.secret(h.signin.username) == name
                           for h in signins):
        return outcome("in-use")
    new = _with_the_same_kids(old, cfg, username, name == was, asked.shows)
    if new is None:
        return outcome("other-kids")

    before = None
    if name == was:
        try:
            before = secrets.get(name)
        except secrets.SecretsError as e:  # nothing to put back: the new one replaces it all the same
            log.warning("The %s password there was couldn't be read: %s", old.source, e)
    try:
        secrets.put(name, asked.password)
    except (secrets.SecretsError, ValueError) as e:
        return outcome("not-stored", reason=str(e)[:300])
    try:
        _write(path, old, new)
    except (OSError, ValueError, yaml.YAMLError) as e:  # the config's, never the password
        _put_back(name, before, keep=name == was)
        return outcome("not-saved", reason=type(e).__name__)

    if name != was:
        _forget(old)
    if old.source == "evaka" and asked.devices:
        _keep_devices(cfg, old.signin.city, asked.devices)
    return outcome("replaced", recipients=_recipients(cfg))


def _with_the_same_kids(old: Held, cfg: Config, username: str, same: bool,
                        shows: list[dict[str, Any]]) -> Any:
    """The sign-in as `username` in the old one's place, or None when the students it shows aren't
    the old one's Kids (ADR 0067). Wilma's are compared by name; Eepos's and eVaka's as the Kids
    they are. When the old one recorded none, or a student is none of the Kids, only the `same`
    username can be told to show the same."""
    if old.source == "wilma":
        new = wilma_hosted.signin_of(old.at, username, shows)
        if old.kids and _names(k.name for k in new.students) != _names(old.kids):
            return None
        return new if old.kids or same else None
    kind, source = (eepos.Student, eepos) if old.source == "eepos" else (evaka.Child, evaka)
    matched = source.kids_of(old.signin, [kind(**s) for s in shows], cfg.kids)
    kids = {i: kid for i, kid in matched.items() if kid}
    if set(kids.values()) != set(old.kids):
        return None
    if not same and (not old.kids or len(kids) < len(matched)):
        return None
    return old.signin.model_copy(update={"username": username, "kids": kids})


def _names(names: Any) -> list[str]:
    return sorted(" ".join(n.split()).casefold() for n in names)


def _write(path: Path, old: Held, new: Any) -> None:
    """The config with `new` in `old`'s place, written in one step as `setup save` writes it."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data[old.source]["signins"][old.index] = new.model_dump()
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    Config.model_validate(yaml.safe_load(text))
    setup_save._write_private(path, text)


def _put_back(name: str, before: str | None, keep: bool) -> None:
    """The secret as it was before a sign-in that couldn't be saved: its old password, or none
    under a username that had none. `keep` leaves one that couldn't be read before."""
    try:
        if before is not None:
            secrets.put(name, before)
        elif not keep:
            secrets.delete(name)
    except (secrets.SecretsError, ValueError) as e:
        log.error("The secret of a sign-in that wasn't saved couldn't be put back: %s", e)


def _forget(old: Held) -> None:
    names = [old.secret(old.signin.username)]
    if old.source == "wilma":
        names.append(wilma_hosted.totp_name(old.signin.tenant_url, old.signin.username))
    for name in names:
        try:
            if secrets.has(name):
                secrets.delete(name)
        except (secrets.SecretsError, OSError) as e:  # the new sign-in is there and works
            log.error("The replaced %s sign-in's secret couldn't be deleted: %s", old.source, e)


def _keep_devices(cfg: Config, city: str, devices: dict[str, str]) -> None:
    """The device cookies the check got, beside the ones the evening runs have: a city that mails
    about a new device mails once."""
    try:
        path, host = evaka.devices_path(cfg), evaka.host_of(city)
        evaka._keep_devices(path, host, {**evaka._devices(path).get(host, {}), **devices})
    except OSError as e:  # the next evening gets one of its own
        log.warning("eVaka's device cookie wasn't kept: %s", e.strerror)


def cmd_signin(args: argparse.Namespace) -> int:
    path = Path(os.path.expanduser(args.config or "~/.family/config.yaml"))
    try:
        asked = ASKED.validate_json(sys.stdin.read())
    except ValidationError:  # not its words, which quote what was typed
        return _print(outcome("invalid"))
    try:
        cfg = Config.load(path)
    except Exception as e:  # noqa: BLE001 - its message can quote a value
        return _print(outcome("bad-config", reason=type(e).__name__))
    return _print(show(cfg) if isinstance(asked, Show) else replace(path, cfg, asked))


def _print(out: dict[str, Any]) -> int:
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["result"] in ("shown", "replaced") else 1


def register(steps: Any) -> None:
    p = steps.add_parser("signin", help="Show this user's Hosted Household's Wilma, Eepos and eVaka "
                         "sign-ins, or replace one, as the JSON on stdin asks (the sign-up "
                         "service's page runs it)")
    p.set_defaults(func=cmd_signin)
