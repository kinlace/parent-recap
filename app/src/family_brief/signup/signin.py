"""The sign-up service's page at `/signin`, on which a Hosted Household replaces the Wilma, Eepos or
eVaka sign-in it already has (ADR 0067, #1360): the family changed its password, so its Brief no
longer reads that Source, and a Hosted Household has no `manage`.

The first form asks for an address that gets the Household's Brief and answers the same whether or
not it gets one; a 6-digit code is mailed to it only when it gets exactly one Household's Brief
(email_code.py, as when an agent is connected, ADR 0058). The code opens the form with the
Household's own sign-ins to pick from, and a username and password. The service signs in with them
at once, as at sign-up, and only a sign-in that works is handed to `signup signin`, run as the
Household's user (replace.py), which puts it in the old one's place if it shows the same Kids, and
otherwise leaves the old one as it was. Then every Recipient is mailed, in their own language, which
Source's sign-in was replaced and from which address.

Guessing passwords, or getting a family's account locked, is what the limits are for: SIGN_INS a
confirmed code, SIGN_INS_PER_HOUSEHOLD a day a Household, one at a time for a Household, and
PAGES_PER_IP pages an hour from one address.

A password is in memory only while it is checked and handed over on stdin: never in a page, a log, a
mail or a command line. The service logs the Household's label, the Source and how it ended, never
who asked or a username.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import re
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape
from http import HTTPStatus
from pathlib import Path
from typing import Any

from .. import setup_wilma
from ..agent_grants import DEMO_ADDRESSES
from ..agent_service import CALL_SECONDS, Directory
from ..brief_text import MAINTAINERS
from ..config import Config, Kid
from ..email_code import (PAGES_PER_IP, CallerHash, Codes, Flow, Flows, Mailer, Window, is_address,
                          refused)
from . import page
from .host import PROGRAM, HostError, HouseholdHost
from .invites import PAGE_LANGUAGES, Store
from .server import SIGNIN as PATH
from .server import EeposSignin, EvakaSignin, _last_json, eepos, evaka, setup_eepos, setup_evaka

log = logging.getLogger("family_brief.signup")

SIGN_INS = 5  # tried with one confirmed code
SIGN_INS_PER_HOUSEHOLD = 10  # tried for one Household in SIGN_INS_SECONDS, whoever asks
SIGN_INS_SECONDS = 24 * 3600
# `signup signin` replacing: a file and up to three calls to the decrypt service, with room to
# spare, as a command that is given up on may still go on and replace the sign-in unsaid.
REPLACE_SECONDS = 120
COMMAND = [PROGRAM, "signup", "signin"]


@dataclass(kw_only=True)
class _Flow(Flow):
    language: str
    signins: list[dict[str, Any]] | None = None  # the Household's, once the code is right
    tried: int = 0  # sign-ins
    done: str | None = None  # the Source replaced


@dataclass
class _Checked:
    """A sign-in that worked: the students it shows, as `signup signin` takes them, and the device
    cookies eVaka set."""
    shows: list[dict[str, Any]]
    devices: dict[str, str] = field(default_factory=dict)


class Households(Directory):
    """Which Hosted Households' Brief an address gets, asked of each with `signup signin`, which is
    all the sign-up service's user may run for it. The Demo Household isn't one: it has no
    sign-in to replace, and its addresses are no one's mailbox (#1155)."""

    def __init__(self, store: Store, host: HouseholdHost, **kwargs: Any) -> None:
        super().__init__(lambda: [h.user for h in store.households() if not h.demo], host, **kwargs)

    def find(self, address: str) -> list[tuple[str, str]]:
        return [] if address.strip().lower() in DEMO_ADDRESSES else super().find(address)

    def _recipients(self, household: str) -> Any:
        return self.shown(household)["recipients"]

    def shown(self, household: str) -> dict[str, Any]:
        """The Household's Recipients and sign-ins as they are now."""
        _, out = self.host.run_as(household, COMMAND, json.dumps({"do": "show"}), CALL_SECONDS)
        said = _last_json(out)
        if said.get("result") != "shown":
            raise HostError(f"signup signin said {said.get('result')}")
        return said


class SigninPage:
    """`spawn` runs what a page doesn't wait for: finding the address and mailing it, so that how
    long the page takes says nothing either, and the Recipients' mails."""

    def __init__(self, households: Households, host: HouseholdHost, mailer: Mailer,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 clock: Callable[[], float] = time.monotonic,
                 spawn: Callable[[Callable[[], None]], None] | None = None) -> None:
        self.households, self.host, self.mailer = households, host, mailer
        self.spawn = spawn or (lambda work: threading.Thread(target=work, daemon=True).start())
        self._flows: Flows[_Flow] = Flows(now)
        self._codes = Codes(mailer, now, clock)
        self._caller = CallerHash()
        self._pages = Window(PAGES_PER_IP, 3600, clock)
        self._tried = Window(SIGN_INS_PER_HOUSEHOLD, SIGN_INS_SECONDS, clock)
        self._turns: dict[str, threading.Lock] = {}
        self._turns_lock = threading.Lock()

    # ---------------------------------------------------------------- requests

    def show(self, asked: str | None, accept: str, caller: str) -> tuple[HTTPStatus, str]:
        """The first form, in the language `asked` for, else the browser's."""
        language = _language(asked, accept)
        if not self._pages.take(self._caller(caller)):
            return self._busy(language)
        return HTTPStatus.OK, _address_form(language)

    def post(self, fields: dict[str, str], accept: str, caller: str) -> tuple[HTTPStatus, str]:
        language = _language(fields.get("lang"), accept)
        if not self._pages.take(self._caller(caller)):
            return self._busy(language)
        if "flow" not in fields:
            # In lower case, so an address written in several ways gets the codes of one.
            return self._address(language, fields.get("address", "").strip().lower())
        flow_id = fields["flow"]
        flow = self._flows.get(flow_id)
        if flow is None:
            return HTTPStatus.OK, _address_form(language, "signin_expired")
        if not flow.confirmed:
            left = self._codes.confirm(flow, fields.get("code", ""))
            if left == 0:
                self._flows.end(flow_id)
                return HTTPStatus.OK, _address_form(flow.language, "signin_expired")
            if left is not None:
                return HTTPStatus.OK, _code_form(flow, flow_id, left)
        return self._sign_in(flow, flow_id, fields)

    @staticmethod
    def _busy(language: str) -> tuple[HTTPStatus, str]:
        return HTTPStatus.TOO_MANY_REQUESTS, _said(language, "signin_title", "signin_busy")

    def _address(self, language: str, address: str) -> tuple[HTTPStatus, str]:
        """The code's form, whether or not the address gets a Brief."""
        if not is_address(address):
            return HTTPStatus.OK, _address_form(language, "signin_not_an_address")
        flow = _Flow(started=self._flows.now(), address=address, language=language)
        flow_id = self._flows.keep(flow)
        if flow_id is None:
            return self._busy(language)
        self.spawn(lambda: self._codes.mail(flow, address, self.households.find(address),
                                            _code_mail))
        return HTTPStatus.OK, _code_form(flow, flow_id)

    # ---------------------------------------------------------------- the sign-in

    def _sign_in(self, flow: _Flow, flow_id: str,
                 fields: dict[str, str]) -> tuple[HTTPStatus, str]:
        """The form with the Household's sign-ins, or, once it is filled in, how it went. One at a
        time for a Household, so a form sent twice replaces, and mails, once."""
        assert flow.household is not None  # the code is only mailed for one
        with self._turn(flow.household):
            if flow.done:
                return HTTPStatus.OK, _done(flow)
            typed = fields.get("username", "").strip()

            def again(error: str | None, picked: int | None = None) -> tuple[HTTPStatus, str]:
                return HTTPStatus.OK, _signin_form(flow, flow_id, error, picked, typed)
            if flow.signins is None:
                try:
                    flow.signins = self.households.shown(flow.household)["signins"]
                except Exception as e:  # noqa: BLE001 - whatever it was, the parent hears
                    log.error("%s's sign-ins couldn't be read: %s", flow.household, _named(e))
                    return HTTPStatus.INTERNAL_SERVER_ERROR, _said(flow.language, "signin_title",
                                                                   "signin_failed")
            if not flow.signins or "username" not in fields:
                return again(None)
            picked = _index(fields.get("signin", ""), len(flow.signins))
            password = fields.get("password", "")
            if picked is None or not typed or not password or re.search(r"[\r\n]", password):
                return again("signin_fields", picked)
            if flow.tried >= SIGN_INS or refused(flow.household, self._tried) is not None:
                log.info("A sign-in for %s wasn't tried: too many", flow.household)
                return again("signin_too_many", picked)
            flow.tried += 1
            result = self._replace(flow, flow.signins[picked], typed, password)
            if result == "expired":  # its sign-ins or Recipients changed under the page
                self._flows.end(flow_id)
                return HTTPStatus.OK, _address_form(flow.language, "signin_expired")
            return again(f"signin_{result}", picked) if result else (HTTPStatus.OK, _done(flow))

    def _turn(self, household: str) -> threading.Lock:
        with self._turns_lock:
            return self._turns.setdefault(household, threading.Lock())

    def _replace(self, flow: _Flow, signin: dict[str, Any], username: str,
                 password: str) -> str | None:
        """Checks the sign-in and has it put in `signin`'s place: None once it is, else why not."""
        household, source = str(flow.household), str(signin["source"])
        try:
            checked = _check(signin, username, password)
            if isinstance(checked, str):
                log.info("%s's %s sign-in wasn't replaced: %s", household, source, checked)
                return checked
            _, out = self.host.run_as(household, COMMAND, json.dumps({
                "do": "replace", "id": signin["id"], "by": flow.address, "username": username,
                "password": password, "shows": checked.shows, "devices": checked.devices}),
                REPLACE_SECONDS)
        except Exception as e:  # noqa: BLE001 - whatever it was, the parent hears
            log.error("%s's %s sign-in wasn't replaced: %s", household, source, _named(e))
            return "failed"
        said = _last_json(out)
        result = said.get("result")
        if result != "replaced":
            why = {"other-kids": "other_kids", "in-use": "in_use", "gone": "expired",
                   "not-a-recipient": "expired"}.get(str(result), "failed")
            log.log(logging.ERROR if why == "failed" else logging.INFO,
                    "%s's %s sign-in wasn't replaced: %s", household, source,
                    ": ".join(str(x) for x in (result, said.get("reason")) if x))
            return why
        flow.done = source
        log.info("%s's %s sign-in was replaced", household, source)
        self.spawn(lambda: self._tell(household, said.get("recipients") or [], signin,
                                      str(flow.address)))
        return None

    def _tell(self, household: str, recipients: list[dict[str, str]], signin: dict[str, Any],
              by: str) -> None:
        """Mails every Recipient, once each, that the sign-in was replaced, and from which address."""
        names = {"source": page.CONNECTS[signin["source"]], "place": signin["place"], "address": by,
                 "maintainers": MAINTAINERS}
        to = {r["address"].strip().lower(): r for r in recipients}
        for r in to.values():
            t = _text(r.get("language", ""))
            if not self.mailer.send(r["address"], t["signin_mail_subject"].format(**names),
                                    t["signin_mail_body"].format(**names), counted=False):
                log.error("A Recipient of %s wasn't mailed of the replaced sign-in", household)


def _named(e: Exception) -> str:
    """An exception for the log: in full only when it is the household host's, whose words are
    ours, as another's may quote what was typed."""
    return str(e) if isinstance(e, HostError) else type(e).__name__


# ---------------------------------------------------------------- signing in to check

def _check(signin: dict[str, Any], username: str, password: str) -> _Checked | str:
    """Signs in where `signin` does, as the sign-up checks a sign-in: what it shows, or why it won't
    do, as the end of a text's key."""
    kids = [Kid(name=k) for k in signin["kids"]]
    if signin["source"] == "wilma":
        said, students = setup_wilma.check(signin["at"], username, password)
        if said["result"] == "signed-in":
            return _Checked([{"studentNumber": s.get("studentNumber"), "name": s.get("name")}
                             for s in students or []])
        return {"wrong-password": "wrong_password", "no-kids": "other_kids"}.get(
            said["result"], "no_answer")
    if signin["source"] == "eepos":
        try:
            read = setup_eepos.check(Config(kids=kids), EeposSignin(
                school=signin["at"]["school"], username=username), password)
        except eepos.WrongPassword:
            return "wrong_password"
        except eepos.EeposError as e:  # names the school's address, never the username or password
            log.warning("Eepos couldn't be read to replace a sign-in: %s", e)
            return "no_answer"
        return _Checked([dataclasses.asdict(s) for s, _ in read["students"]])
    city = signin["at"]["city"]
    # eVaka's device cookie waits in a folder of its own for the Household, as at sign-up.
    with tempfile.TemporaryDirectory(prefix="evaka-check-") as folder:
        state = Path(folder) / "state.json"
        try:
            read = setup_evaka.check(Config(kids=kids, state_path=str(state)),
                                     EvakaSignin(city=city, username=username), password)
        except evaka.WrongPassword:
            return "wrong_password"
        except evaka.EvakaError as e:  # names the city's host, never the username or password
            log.warning("eVaka couldn't be read to replace a sign-in: %s", e)
            return "no_answer"
        devices = evaka._devices(state.with_name(evaka.DEVICES)).get(evaka.host_of(city), {})
    return _Checked([dataclasses.asdict(c) for c, _ in read["children"]], devices)


# ---------------------------------------------------------------- the pages

def _language(asked: str | None, accept: str) -> str:
    """The language `asked` for, else the first of an Accept-Language header's the page has, else
    English."""
    for part in [asked or "", *accept.split(",")]:
        code = part.split(";")[0].strip().split("-")[0].lower()
        if code in PAGE_LANGUAGES:
            return code
    return "en"


def _text(language: str) -> dict[str, str]:
    return page.TEXT.get(language) or page.TEXT["en"]


def _code_mail(language: str) -> tuple[str, str]:
    t = _text(language)
    return t["signin_code_subject"], t["signin_code_body"]


def _index(given: str, count: int) -> int | None:
    return int(given) if re.fullmatch(r"[0-9]{1,3}", given) and int(given) < count else None


def _alert(said: str) -> str:
    return f'<p class="error" role="alert">{escape(said)}</p>' if said else ""


def _said(language: str, title: str, key: str, **values: str) -> str:
    t = _text(language)
    return page._page(language, t[title], f"<p>{escape(t[key].format(**values))}</p>",
                      languages=False)


def _done(flow: _Flow) -> str:
    return _said(flow.language, "signin_done_title", "signin_done",
                 source=page.CONNECTS[str(flow.done)])


def _address_form(language: str, error: str | None = None) -> str:
    t = _text(language)
    return page._page(language, t["signin_title"], f"""
{_alert(t[error]) if error else ''}
<p>{escape(t['signin_ask'])}</p>
<form method="post" action="{PATH}">
<input type="hidden" name="lang" value="{language}">
<label for="address">{escape(t['address'])}</label>
<input id="address" name="address" type="email" autocomplete="email" dir="ltr" required>
<button type="submit">{escape(t['signin_send'])}</button>
</form>""")


def _hidden(flow: _Flow, flow_id: str) -> str:
    return (f'<input type="hidden" name="lang" value="{flow.language}">\n'
            f'<input type="hidden" name="flow" value="{escape(flow_id)}">')


def _code_form(flow: _Flow, flow_id: str, left: int | None = None) -> str:
    t = _text(flow.language)
    wrong = t["signin_wrong_code"].format(left=left) if left is not None else ""
    return page._page(flow.language, t["signin_title"], f"""
{_alert(wrong)}
<p>{escape(t['signin_code_ask'].format(address=flow.address))}</p>
<form method="post" action="{PATH}">
{_hidden(flow, flow_id)}
<label for="code">{escape(t['signin_code'])}</label>
<input id="code" name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="10"
 dir="ltr" required>
<button type="submit">{escape(t['submit'])}</button>
</form>""", languages=False)


def _signin_form(flow: _Flow, flow_id: str, error: str | None, picked: int | None,
                 username: str) -> str:
    """The Household's sign-ins to pick from, and the new username and password; the username typed
    is shown back, the password never."""
    t = _text(flow.language)
    signins = flow.signins or []
    if not signins:
        return _said(flow.language, "signin_title", "signin_none", address=MAINTAINERS)
    if len(signins) == 1:
        picked = 0
    source = page.CONNECTS[signins[picked]["source"]] if picked is not None else ""
    rows = "".join(f"""<label><input type="radio" name="signin" value="{i}" required\
{' checked' if i == picked else ''}>
<span>{escape(_called(s))}
<span class="address">{escape(", ".join(s["kids"]))}</span></span></label>
""" for i, s in enumerate(signins))
    why = t[error].format(source=source, address=MAINTAINERS) if error else ""
    return page._page(flow.language, t["signin_title"], f"""
{_alert(why)}
<form method="post" action="{PATH}" autocomplete="off">
{_hidden(flow, flow_id)}
<fieldset class="sites"><legend>{escape(t['signin_pick'])}</legend>
{rows}</fieldset>
<label for="username">{escape(t['signin_username'])}</label>
<input id="username" name="username" autocomplete="off" autocapitalize="none" spellcheck="false"
 dir="ltr" value="{escape(username)}" required>
<label for="password">{escape(t['signin_password'])}</label>
<input id="password" name="password" type="password" autocomplete="off" required>
<p class="hint">{escape(t['signin_hint'])}</p>
<button type="submit">{escape(t['signin_replace'])}</button>
</form>""", languages=False)


def _called(signin: dict[str, Any]) -> str:
    """A sign-in as the page names it: its Source and place, and its username when the Household has
    another that looks the same."""
    return " – ".join(x for x in (page.CONNECTS[signin["source"]], signin["place"],
                                  signin.get("username")) if x)
