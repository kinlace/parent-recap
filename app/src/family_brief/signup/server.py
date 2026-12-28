"""The sign-up service's HTTP side (ADR 0031): `GET /join/<code>` shows the page under a valid
Invite Link, `POST /join/<code>` signs the Household up, and anything else, a code that isn't
good any more included, gets the gateway's web server's usual 404, so the service says nothing
of which links exist. The one exception is a link with seats (#864), which many families share:
once it is full or expired it answers 410 with a page saying sign-up through it is closed and how
to reach the maintainers, since its code is no secret among those it was given to. Beside them,
`/signin` is the page on which a Hosted Household replaces a Source sign-in (signin.py, ADR 0067).

Sign-up through any link, the public one (#1176, ADR 0059) among them, stops once the Households
hosted, the Demo Household not counted and those being made counted, reach the service's cap
(HOSTED_CAP): the page, its first post and its second answer with the same closed page (503),
and nothing is made; a one-seat link stays good for when there is room. The second post checks
the cap and takes the seat under one lock, so two families can't both take the last place.

On a link with seats, each family's sign-up is told apart from the others' by a random sign-up id
of its own (`token` in the code; not the link, which is the code), which the first post hands
out: the second post carries it in a hidden field, and the page with the steps in its address
(`?s=`). The answers and the steps wait under it; on a one-seat link, under the code, as before.
At most MAX_PENDING sign-ups wait between their steps on one link, so a link anyone may have
can't fill the memory. A seat is taken when the second post starts the Household, so a family
never waits through the steps for a seat that is gone, and given back if it isn't made; a
service stopped while making one leaves its seat used.

Signing up takes two posts of the page. The first checks the Wilma sign-in before anything is
made, so a wrong password is said at once and the link stays good, and answers with MyClub
calendar link fields for each Kid Wilma listed, one per club (#810). The answers wait in memory
only, for the second, up to PENDING_MINUTES: the password is never written down or put back in a
page. The second post
checks each link given by downloading it once, so a link that doesn't open is said at once, and
an empty one leaves MyClub off for that Kid. It may also give an Eepos sign-in (#769), checked as
`setup eepos` checks one: signed in to, its students read and matched to the Kids by name, a
student who is none of them left to the whole Household, and an eVaka sign-in (#790), checked as
`setup evaka` checks one, its children matched the same way. A wrong password is said at once, and
the answers still wait; the Eepos and eVaka passwords, too, are never written down or put back in a
page. The device cookie eVaka sets on the check is handed to the Household, so its evening runs
sign in as the same device and a city that emails about new devices emails once.

A family without Wilma, such as at a private school, leaves the Wilma fields empty and gives the
Kids' names instead (#760): nothing is checked at the first post, and the second needs at least one
MyClub link, the Eepos sign-in or the eVaka sign-in, the only things its Brief would read. Then the
Household is made through the household host: its Linux user, its Gateway Key, `signup household`
run as it, by the server's shared copy of the program (ADR 0035), with the answers, the Wilma, Eepos
and eVaka sign-ins, the links and the key on its stdin, and its first Brief, made and sent to its Recipients by
`run --first-brief` as it, as the setup page's first Brief step makes one (ADR 0031). A step that
fails takes back the user with its files and jobs and the key, and the link stays good. Once made,
the Household is listed in the store, under its Invite Link's note joined with what the family
asked to be called on the first post (#814), its link retired, and the maintainers mailed through
the household host; a mail that can't go is logged and the Household stays made. A link with
seats isn't retired: the seat its Household took stays used. The page says its
first Brief was sent.

The Household is made in the background: the second post is answered at once with a redirect to
the link's own address, where the page shows the steps as each ends and asks again every few
seconds, until it shows how the sign-up ended. Which step it is on waits in memory only, nothing
secret in it, until the page has seen how it ended, or a day, so a phone asleep for a while still
finds it. Posting the form again meanwhile goes back to the steps and starts nothing.

Sign-ups go one at a time: each takes a minute or two, which ten Households can wait, and so two
never take the same evening slot or the same link. One waiting behind another says so.

The service logs one line per sign-up, saying how it ended, and nothing of the request: not its
address, which carries the code, nor its body, which carries the Wilma, Eepos and eVaka passwords.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import socketserver
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import parse_qs

from .. import failure, run_lock, setup_wilma, sources
from ..config import Config, Kid
from ..setup_server.first_brief import BRIEF_LOOKBACK_HOURS
from . import page
from .host import PROGRAM, HostError, HouseholdHost, user_name
from .invites import (CAP, PAGE_LANGUAGES, RECIPIENT_LANGUAGES, HouseholdRecord, Invite, Recipient,
                      Store)

if TYPE_CHECKING:
    from .signin import SigninPage

# MyClub's, Eepos's and eVaka's code is in their folders (ADR 0051); the sign-up's MyClub, Eepos
# and eVaka steps reach it through their records until the page is split by Source.
setup_myclub = sources.MYCLUB.code("setup")
eepos, setup_eepos = sources.EEPOS.code("collector"), sources.EEPOS.code("setup")
EeposSignin = sources.EEPOS.code("config").EeposSignin
evaka, setup_evaka = sources.EVAKA.code("collector"), sources.EVAKA.code("setup")
EvakaSignin = sources.EVAKA.code("config").EvakaSignin

log = logging.getLogger("family_brief.signup")

PREFIX = "/join/"
SIGNIN = "/signin"  # the page that replaces a Source sign-in (signin.py)
NOT_FOUND = b"Not found"  # as the Caddyfile's `respond "Not found" 404`
HEALTH = "/health"  # for gateway-setup.sh's check on localhost; Caddy doesn't route it
MAX_BODY = 16 * 1024
# The minutes of the hour a family picks (page.HOURS) that its evening job may start at, one slot
# each in turn, so ten runs don't all start at once on a server the gateway shares (ADR 0029).
SLOT_MINUTES = range(0, 60, 5)
HOUSEHOLD_SECONDS = 600  # `signup household` signs in to Wilma and installs the evening jobs
FIRST_BRIEF_SECONDS = 900  # as long as the setup page gives its first Brief
BUSY_PAUSE = 10  # seconds between tries of the first Brief while the evening run is going
PENDING_MINUTES = 30  # how long the checked answers wait for the MyClub step
MAX_PENDING = 50  # sign-ups one link may have between their two steps at once
RESULT_HOURS = 24  # how long how a sign-up ended waits for its page to see it
# Hotmail and Outlook.com, by their domains' first part: they may put a new sender in Junk.
JUNK_PRONE = ("hotmail", "outlook", "live", "msn")
TOKEN = re.compile(r"[A-Za-z0-9_-]{22}")  # a sign-up's on a link with seats: token_urlsafe(16)'s
EMAIL = re.compile(r"[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"']+")
HEADERS = {
    # The page's only style is its inline <style>, by its hash; no script at all.
    "Content-Security-Policy": "default-src 'none'; style-src 'sha256-"
    + base64.b64encode(hashlib.sha256(page.STYLE.encode()).digest()).decode()
    + "'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",  # the address carries the code
    "X-Content-Type-Options": "nosniff",
    "X-Robots-Tag": "noindex",
    "Cache-Control": "no-store",
}


@dataclass
class Service:
    store: Store
    host: HouseholdHost
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    cap: int = CAP  # Households hosted before sign-up stops (HOSTED_CAP, #1176)

    def __post_init__(self) -> None:
        self._lock = threading.Lock()
        # Around the cap's check with a place's taking, and a Household's listing with its place's
        # end: the Households being made count toward the cap until they're listed or given up.
        self._places = threading.Lock()
        self._making = 0
        self._towns: dict[str, tuple[dict[str, Any], str]] | None = None
        # Each link's checked answers, the Wilma password among them, until its MyClub step.
        self._pending: dict[str, _Pending] = {}
        # Each link's Household being made, until its page has seen how that ended.
        self._progress: dict[str, _Progress] = {}
        self._progress_lock = threading.Lock()  # the page reads _progress without _lock
        # The Households waiting to be made, in the order posted: the first is being made.
        self._turns = threading.Condition()
        self._queue: list[_Progress] = []

    # ---------------------------------------------------------------- the page

    def show(self, code: str, language: str | None,
             token: str = "") -> tuple[HTTPStatus, str | None]:
        """The link's page, or for the sign-up `token` stands for on a link with seats, its
        steps."""
        if (shown := self._shown(_key(code, token))) is not None:
            return shown
        invite = self.store.valid(code, self.now())
        if invite is None:
            return self._closed(code, language)
        language = language if language in PAGE_LANGUAGES else invite.language
        if self._full():
            return self._at_cap(language)
        return HTTPStatus.OK, self._form(language, page.Typed(recipients=invite.recipients))

    def _full(self) -> bool:
        """Whether the Households hosted and being made have reached the cap (#1176)."""
        return self.store.hosted() + self._making >= self.cap

    def _at_cap(self, language: str) -> tuple[HTTPStatus, str]:
        """The closed page, for any link, when the cap is reached: for now, nothing is made."""
        log.info("A sign-up wasn't taken: the cap of %d Households is reached", self.cap)
        return HTTPStatus.SERVICE_UNAVAILABLE, page.closed(language, full=True)

    def _closed(self, code: str, language: str | None) -> tuple[HTTPStatus, str | None]:
        """A link that doesn't sign up any more: the closed page for one with seats (#864), and
        for any other code, the bare 404 that says nothing of which exist."""
        invite = self.store.find(code)
        if invite is None or not invite.shared:
            return HTTPStatus.NOT_FOUND, None
        return HTTPStatus.GONE, page.closed(language if language in PAGE_LANGUAGES
                                            else invite.language)

    def _form(self, language: str, typed: page.Typed, error: str | None = None) -> str:
        """The first step's form, offering each town once, then each of its entries, which a
        Wilma's name typed finds, with the Wilma sites of the town typed listed to pick from
        (#1072)."""
        towns = [*dict.fromkeys(town for _, town in self.towns().values()), *self.towns()]
        picked = self._picked(typed.town, typed.wilma)
        return page.form(language, typed, towns, error, self._sites(typed.town),
                         picked[0]["url"] if picked else "")

    def _sites(self, typed: str) -> list[page.Site]:
        """The Wilma sites of the town `typed` (or of the town of the entry typed), in the town
        field's order: its own schools' first, then the other town-wide ones (#1072)."""
        towns = self.towns()
        town = towns[typed][1] if typed in towns else typed.strip()
        same = [(t, name) for t, name in towns.values() if name.casefold() == town.casefold()]
        if not same:
            return []
        town = same[0][1]  # as the list writes it
        listed = [t for t, _ in same]
        own = setup_wilma.own_schools_wilma(town, listed)
        sites = [page.Site(t["url"], t["name"], town,
                           t is own or bool(setup_wilma.TOWN_WILMA.search(t["name"])))
                 for t in listed]
        # Stable: the town field's order, its own schools' Wilma first, otherwise.
        return sorted(sites, key=lambda s: not s.town_wide)

    def towns(self) -> dict[str, tuple[dict[str, Any], str]]:
        """What the town field offers, each with the Wilma and the town it stands for: the town
        and its Wilma's name, since a town may have several. By town, each town's own schools'
        Wilma first, among the few suggestions an iPhone shows (#1064)."""
        if self._towns is None:
            listed = setup_wilma.tenants()
            if listed is None:
                return {}  # without the CLI's list, tried again on the next page
            by_town: dict[str, list[dict[str, Any]]] = {}
            for t in listed:
                for town in setup_wilma.towns_of(t):
                    by_town.setdefault(town, []).append(t)
            own = {town: setup_wilma.own_schools_wilma(town, ts) for town, ts in by_town.items()}
            self._towns = {f"{town} – {t['name']}": (t, town)
                           for town in sorted(by_town)
                           for t in sorted(by_town[town], key=lambda t: t is not own[town])}
        return self._towns

    def _picked(self, typed: str, wilma: str = "") -> tuple[dict[str, Any], str] | None:
        """The Wilma and town `typed` picks: the Wilma site `wilma` picked in the town's list
        (#1072), an entry of the list, or a town, for the town's only Wilma or else its own
        schools' one."""
        towns = self.towns()
        if wilma:
            site = next((s for s in self._sites(typed) if s.url == wilma), None)
            if site is not None:
                return next(v for v in towns.values()
                            if v[0]["url"] == site.url and v[1] == site.town)
        if typed in towns:
            return towns[typed]
        same = [v for v in towns.values() if v[1].casefold() == typed.strip().casefold()]
        if len(same) < 2:
            return same[0] if same else None
        town = same[0][1]
        own = setup_wilma.own_schools_wilma(town, [t for t, _ in same])
        return None if own is None else (own, town)

    # ---------------------------------------------------------------- signing up

    def _shown(self, code: str) -> tuple[HTTPStatus, str] | None:
        """The page while the link's Household is made, or how that ended, which is then gone;
        None when none is."""
        with self._progress_lock:
            now = self.now()
            self._progress = {c: p for c, p in self._progress.items()
                              if p.ended is None or p.ended > now - timedelta(hours=RESULT_HOURS)}
            progress = self._progress.get(code)
            if progress is None:
                return None
            if progress.page is None:
                return HTTPStatus.OK, page.progress(progress.language, progress.steps,
                                                    not progress.started, progress.names)
            del self._progress[code]
            return progress.page

    def sign_up(self, code: str, fields: dict[str, str]) -> tuple[HTTPStatus, str | None]:
        """The page's post: a page, or a redirect to the steps (SEE_OTHER) with what the link's
        own address takes after it, `?s=` and the sign-up's token on a link with seats."""
        token = fields.get("s", "") if TOKEN.fullmatch(fields.get("s", "")) else ""
        key = _key(code, token)
        with self._lock:
            with self._progress_lock:
                if key in self._progress:  # posted again: back to the steps
                    return HTTPStatus.SEE_OTHER, _after(token)
            now = self.now()
            invite = self.store.valid(code, now)
            if invite is None:
                self._pending.pop(key, None)
                return self._closed(code, fields.get("lang"))
            self._pending = {c: p for c, p in self._pending.items() if p.expires > now}
            language = fields.get("lang") if fields.get("lang") in PAGE_LANGUAGES else invite.language
            if self._full():  # said before the family types more; the second post checks again
                self._pending.pop(key, None)
                return self._at_cap(language)
            if fields.get("step") == "myclub":
                if key in self._pending:
                    return self._make(code, key, invite, fields)
                return HTTPStatus.OK, self._form(language, page.Typed(
                    recipients=invite.recipients), "expired")
            self._pending.pop(key, None)  # signing in again starts over
            # Each family's own on a link with seats, which many share (#864).
            token = secrets.token_urlsafe(16) if invite.shared else ""
            key = _key(code, token)
            typed = page.Typed(fields.get("town", "").strip(), fields.get("username", "").strip(),
                               _recipients(fields, language), _kids(fields), _name(fields),
                               fields.get("wilma", ""), fields.get("hour", page.DEFAULT_HOUR))
            password = fields.get("password", "")
            # "Show the Wilma sites": the form again, with the town's list or why there's none,
            # with no script on the page (#1072).
            if fields.get("find"):
                error = None if self._sites(typed.town) else "invalid-town"
                return HTTPStatus.OK, self._form(language, typed, error)

            def again(error: str, status: HTTPStatus = HTTPStatus.OK) -> tuple[HTTPStatus, str]:
                log.info("A sign-up wasn't taken: %s", error)
                return status, self._form(language, typed, error)
            without_wilma = not (typed.town or typed.username or password)
            if without_wilma and not typed.kids:
                return again("invalid-sign-in", HTTPStatus.BAD_REQUEST)
            picked = None if without_wilma else self._picked(typed.town, typed.wilma)
            if not without_wilma and picked is None:
                return again("invalid-town", HTTPStatus.BAD_REQUEST)
            if not without_wilma and (not typed.username or not password):
                return again("invalid-sign-in", HTTPStatus.BAD_REQUEST)
            if not typed.recipients or any(not EMAIL.fullmatch(r.address)
                                           for r in typed.recipients):
                return again("invalid-recipients", HTTPStatus.BAD_REQUEST)
            if typed.hour not in page.HOURS:
                return again("invalid-hour", HTTPStatus.BAD_REQUEST)
            # What the family asks to be called, for the maintainers only: never an address, as
            # `admin households` prints it (#814).
            if not typed.name or "@" in typed.name:
                return again("invalid-name", HTTPStatus.BAD_REQUEST)
            note = " · ".join(n for n in (invite.note, typed.name) if n)
            # A link anyone may have can't fill the memory with answers waiting (#864).
            if sum(k.startswith(code) for k in self._pending) >= MAX_PENDING:
                return again("failed", HTTPStatus.SERVICE_UNAVAILABLE)
            expires = now + timedelta(minutes=PENDING_MINUTES)
            recipients = [{"address": r.address, "language": r.language}
                          for r in typed.recipients]
            if picked is None:
                self._pending[key] = _Pending(language, expires, {
                    "language": language, "recipients": recipients,
                    "kids": [{"name": name} for name in typed.kids],
                }, note, token, typed.hour)
                return HTTPStatus.OK, page.myclub(language, typed.kids, wilma=False, token=token)
            tenant, town = picked
            checked, students = setup_wilma.check(tenant, typed.username, password)
            if checked["result"] in ("wrong-password", "no-kids"):
                return again(checked["result"])
            if checked["result"] != "signed-in":
                log.warning("Wilma couldn't be signed in to: %s",
                            checked.get("reason") or checked["result"])
                return again("sign-in-failed")

            self._pending[key] = _Pending(language, expires, {
                "language": language, "city": town, "recipients": recipients,
                "kids": [{"name": k["name"],
                          **({"school": k["school"]} if k.get("school") else {}),
                          **({"class_name": k["class"]} if k.get("class") else {})}
                         for k in checked["kids"]],
                "wilma": {"tenant": {"url": tenant["url"], "name": tenant["name"]},
                          "username": typed.username, "password": password,
                          "students": students},
            }, note, token, typed.hour)
            return HTTPStatus.OK, page.myclub(language, self._pending[key].kids(), token=token)

    def _make(self, code: str, key: str, invite: Invite,
              fields: dict[str, str]) -> tuple[HTTPStatus, str | None]:
        """The MyClub step: checks each link given, then, on a link with seats once it has
        taken one, has the Household made from the answers the first step checked, and sends
        the page to its steps."""
        pending = self._pending[key]
        language, kids, wilma = pending.language, pending.kids(), pending.wilma()
        typed = (fields.get("eepos_school", "").strip(), fields.get("eepos_username", "").strip())
        typed_evaka = (fields.get("evaka_city", "").strip(), fields.get("evaka_username", "").strip())

        def again(error: str, kid: str | None = None) -> tuple[HTTPStatus, str]:
            return HTTPStatus.OK, page.myclub(language, kids, error, kid, wilma, typed, typed_evaka,
                                              pending.token)
        # Each Kid's links, one per club (#810); an empty field leaves it out, and a Kid without
        # one has MyClub off. One link for two Kids would write every event twice, under both
        # names (#209).
        result, kid, checked = setup_myclub.check_links({kid: [
            fields.get(f"m{i}" + (f"_{n}" if n else ""), "") for n in range(page.MAX_CLUBS)]
            for i, kid in enumerate(kids)})
        if result != "checked":
            log.info("A sign-up's MyClub link wasn't taken: %s", result)
            return again(result, kid)
        links = {kid: urls for kid, urls in checked.items() if urls}
        error, signin = _eepos(kids, *typed, fields.get("eepos_password", ""))
        if error:
            return again(error)
        error, daycare = _evaka(kids, *typed_evaka, fields.get("evaka_password", ""))
        if error:
            return again(error)
        if not wilma and not links and signin is None and daycare is None:  # nothing to read
            log.info("A sign-up without Wilma gave no MyClub link, Eepos or eVaka sign-in")
            return again("need-myclub")
        del self._pending[key]
        seated = invite.shared
        with self._places:
            if self._full():  # the last place just went
                return self._at_cap(language)
            if seated and not self.store.take_seat(code, self.now()):  # its last seat just went
                log.info("A sign-up wasn't taken: the link is closed")
                return self._closed(code, language)
            self._making += 1
        if signin is not None:
            pending.answers["eepos"], pending.unmatched = signin
        if daycare is not None:
            pending.answers["evaka"], pending.evaka_unmatched = daycare
        progress = _Progress(language, page.steps(wilma, bool(links), signin is not None,
                                                  daycare is not None), placed=True)
        with self._progress_lock:
            self._progress[key] = progress
        threading.Thread(target=self._make_in_turn,
                         args=(code, pending, links, progress, seated),
                         name="household-maker", daemon=True).start()
        return HTTPStatus.SEE_OTHER, _after(pending.token)

    def _make_in_turn(self, code: str, pending: _Pending, links: dict[str, list[str]],
                      progress: _Progress, seated: bool = False) -> None:
        """Makes the Household once those posted before it are made; the page stops asking
        however that ends. A `seated` one that isn't made gives its link's seat back, whatever
        stopped it."""
        with self._turns:
            self._queue.append(progress)
            self._turns.wait_for(lambda: self._queue[0] is progress)
        progress.started = True
        try:
            self._make_household(code, pending, links, progress, seated)
        finally:
            if progress.page is None:  # stopped by what no step expects
                if seated and not progress.made:
                    self.store.give_back_seat(code)
                self._unplace(progress)
                progress.end(self.now(), HTTPStatus.INTERNAL_SERVER_ERROR,
                             page.failed(pending.language, steps=progress.names))
            with self._turns:
                self._queue.pop(0)
                self._turns.notify_all()

    def _make_household(self, code: str, pending: _Pending, links: dict[str, list[str]],
                        progress: _Progress, seated: bool = False) -> None:
        """Makes the Household, marking each step on `progress` as it ends, or takes back what
        was made. A one-seat link is retired by it; a `seated` one keeps the seat it took, or
        gets it back when it isn't made."""
        language, kids = pending.language, pending.kids()
        name = user_name()
        evening = _evening(self.store.households(), pending.hour)
        answers = {**pending.answers, "evening": evening, "myclub": links}
        try:
            self._create(name, answers, progress)
        except Exception as e:  # noqa: BLE001 - whatever it was, the family hears and it's undone
            log.error("Household %s wasn't created, and what was made is taken back: %s",
                      name, failure.raised(e, "Signing up"))
            self._take_back(name)
            if seated:  # before the page says so, so the seat is there when it does
                self.store.give_back_seat(code)
            self._unplace(progress)
            progress.end(self.now(), HTTPStatus.INTERNAL_SERVER_ERROR,
                         page.failed(language, progress.steps, progress.names))
            return
        with self._places:  # listed and no longer being made at once, so counted once
            self.store.add_household(HouseholdRecord(name, evening, self.now().isoformat(),
                                                     pending.note))
            progress.made = True
            self._unplace(progress, locked=True)
        if not seated:
            self.store.retire(code)
        log.info("Household %s created from an Invite Link, %s, with MyClub for %d of %d Kids%s; "
                 "its first Brief was sent, and the next come at %s", name,
                 "with Wilma" if pending.wilma() else "without Wilma", len(links), len(kids),
                 "".join(f" and {said}" for key, said in (("eepos", "Eepos"), ("evaka", "eVaka"))
                         if key in answers), evening)
        progress.end(self.now(), HTTPStatus.OK, page.done(language, evening, any(
            _junk_prone(r["address"]) for r in answers["recipients"]), progress.names,
            pending.unmatched, pending.evaka_unmatched))
        # After the page says it's done, so a slow mail never keeps the family waiting.
        try:
            self.host.tell_maintainers(name)
        except Exception as e:  # noqa: BLE001 - the Household is made all the same
            log.error("The maintainers weren't mailed of Household %s: %s", name,
                      failure.raised(e, "Mailing the maintainers"))

    def _create(self, name: str, answers: dict[str, Any], progress: _Progress) -> None:
        """Makes the Household, one of its steps after another, `progress.steps` of them ended."""
        self.host.create_user(name)
        key = self.host.mint_key(name)
        progress.steps += 1
        code, out = self.host.run_as(name, [PROGRAM, "signup", "household"],
                                     json.dumps({**answers, "gateway_key": key}),
                                     HOUSEHOLD_SECONDS)
        said = _last_json(out)
        if code != 0 or said.get("result") != "created":
            raise HostError(f"signup household said {said.get('result', code)}"
                            + (f": {said['reason']}" if said.get("reason") else ""))
        progress.steps += 1
        # Its output isn't quoted: the run's log can name a Recipient. The evening job just
        # installed may have started first, when its slot is now: then wait for it to end (#1410).
        wait_until = time.monotonic() + FIRST_BRIEF_SECONDS
        while True:
            code, _ = self.host.run_as(name, [PROGRAM, "run", "--first-brief", "--lookback-hours",
                                              str(BRIEF_LOOKBACK_HOURS)], "", FIRST_BRIEF_SECONDS)
            if code != run_lock.BUSY or time.monotonic() >= wait_until:
                break
            time.sleep(BUSY_PAUSE)
        if code != 0:
            raise HostError(f"the first Brief wasn't sent: run ended with {code}")
        progress.steps += 1

    def _unplace(self, progress: _Progress, locked: bool = False) -> None:
        """Ends the place `progress` held toward the cap while being made, once."""
        if not locked:
            with self._places:
                return self._unplace(progress, locked=True)
        if progress.placed:
            progress.placed, self._making = False, self._making - 1

    def _take_back(self, name: str) -> None:
        for undo in (self.host.revoke_key, self.host.remove_user):
            try:
                undo(name)
            except Exception as e:  # noqa: BLE001 - the other is still taken back
                log.error("%s couldn't be taken back for %s: %s", undo.__name__, name,
                          failure.raised(e, "Taking back"))


@dataclass
class _Pending:
    """A sign-up between its two steps: what the first checked, waiting for the MyClub links."""
    language: str
    expires: datetime
    answers: dict[str, Any]
    note: str = ""  # the Invite Link's with the family's name, for the Household's record
    token: str = ""  # which sign-up it is on a link with seats (#864); none on a one-seat link
    hour: str = page.DEFAULT_HOUR  # the one the family picked for its Brief (#1410)
    unmatched: list[str] = field(default_factory=list)  # Eepos students who are none of the Kids
    evaka_unmatched: list[str] = field(default_factory=list)  # eVaka children who are none of them

    def kids(self) -> list[str]:
        return [k["name"] for k in self.answers["kids"]]

    def wilma(self) -> bool:
        return "wilma" in self.answers


@dataclass
class _Progress:
    """A Household being made: how many of its steps have ended, and, once it has, the page
    that says how. Nothing secret, so the page may ask for it as often as it likes."""
    language: str
    names: tuple[str, ...] = page.STEPS  # its steps, which page.NO_WILMA_STEPS are without Wilma
    started: bool = False  # False while it waits its turn
    steps: int = 0  # of `names`
    page: tuple[HTTPStatus, str] | None = None
    ended: datetime | None = None
    made: bool = False  # once the Household is listed in the store
    placed: bool = False  # while it counts toward the cap as being made (#1176)

    def end(self, now: datetime, status: HTTPStatus, html: str) -> None:
        self.ended, self.page = now, (status, html)


def _key(code: str, token: str) -> str:
    """What a sign-up's answers and steps wait under: the code, with its token on a link with
    seats (#864); a token that isn't one of ours is left out."""
    return f"{code}?{token}" if TOKEN.fullmatch(token) else code


def _after(token: str) -> str:
    """What the link's own address takes after it for the sign-up `token` stands for."""
    return f"?s={token}" if token else ""


def _recipients(fields: dict[str, str], language: str) -> list[Recipient]:
    out = []
    for i in range(page.MAX_RECIPIENTS):
        address = fields.get(f"r{i}", "").strip()
        chosen = fields.get(f"r{i}_language")
        if address:
            out.append(Recipient(address, chosen if chosen in RECIPIENT_LANGUAGES else language))
    return out


def _kids(fields: dict[str, str]) -> list[str]:
    """The names a family without Wilma gave, each once, in the order given."""
    names = [" ".join(fields.get(f"k{i}", "").split())[:60] for i in range(page.MAX_KIDS)]
    return list(dict.fromkeys(n for n in names if n))


def _name(fields: dict[str, str]) -> str:
    """What the family asks to be called, on one line and at most page.MAX_NAME long."""
    return " ".join(fields.get("name", "").split())[:page.MAX_NAME].rstrip()


def _eepos(kids: list[str], school_typed: str, username: str,
           password: str) -> tuple[str | None, tuple[dict[str, Any], list[str]] | None]:
    """The Eepos sign-in the MyClub step gave, checked as `setup eepos` checks one: why it won't
    do, or its answer for `signup household`, the students matched to `kids` by id, with the names
    of those who are none of them. None for both when none was given."""
    if not (school_typed or username or password):
        return None, None
    if not (school_typed and username and password):
        return "eepos-incomplete", None
    school = eepos.school_of(school_typed)
    if school is None:
        return "eepos-school-website" if eepos.is_website(school_typed) else "eepos-not-a-school", None
    try:
        checked = setup_eepos.check(Config(kids=[Kid(name=k) for k in kids]),
                                    EeposSignin(school=school, username=username), password)
    except eepos.WrongPassword:
        log.info("A sign-up's Eepos sign-in wasn't taken: wrong-password")
        return "eepos-wrong-password", None
    except eepos.Changed as e:  # names the school's address, never the username or password
        log.warning("Eepos answered a sign-up in a way it didn't before: %s", e)
        return "eepos-changed", None
    except eepos.EeposError as e:
        log.warning("Eepos couldn't be read for a sign-up: %s", e)
        return "eepos-no-answer", None
    return None, ({"school": school, "username": username, "password": password,
                   "kids": {s.id: kid for s, kid in checked["students"] if kid}},
                  [s.called() for s, kid in checked["students"] if not kid])


def _evaka(kids: list[str], city_typed: str, username: str,
           password: str) -> tuple[str | None, tuple[dict[str, Any], list[str]] | None]:
    """The eVaka sign-in the MyClub step gave, checked as `setup evaka` checks one: why it won't
    do, or its answer for `signup household`, the children matched to `kids` by id and the device
    cookie the check got, with the names of the children who are none of them. None for both when
    none was given."""
    if not (city_typed or username or password):
        return None, None
    if not (city_typed and username and password):
        return "evaka-incomplete", None
    city = evaka.city_of(city_typed)
    if city is None:
        return "evaka-not-a-city", None
    # The check's device cookie goes in a folder of its own, for the Household to keep, never in
    # the service's home.
    with tempfile.TemporaryDirectory(prefix="evaka-check-") as folder:
        state = Path(folder) / "state.json"
        try:
            checked = setup_evaka.check(Config(kids=[Kid(name=k) for k in kids],
                                               state_path=str(state)),
                                        EvakaSignin(city=city, username=username), password)
        except evaka.WrongPassword:
            log.info("A sign-up's eVaka sign-in wasn't taken: wrong-password")
            return "evaka-wrong-password", None
        except evaka.Changed as e:  # names the city's host, never the username or password
            log.warning("eVaka answered a sign-up in a way it didn't before: %s", e)
            return "evaka-changed", None
        except evaka.EvakaError as e:
            log.warning("eVaka couldn't be read for a sign-up: %s", e)
            return "evaka-no-answer", None
        devices = evaka._devices(state.with_name(evaka.DEVICES)).get(evaka.host_of(city), {})
    return None, ({"city": city, "username": username, "password": password,
                   "kids": {c.id: kid for c, kid in checked["children"] if kid},
                   "devices": devices},
                  [c.called() for c, kid in checked["children"] if not kid])


def _evening(households: list[HouseholdRecord], hour: str) -> str:
    """The slot of `hour` fewest Households' Briefs come at, the earliest of those."""
    taken = [h.evening for h in households]
    # min() takes the first of equals, and the slots are in order.
    return min((f"{hour}:{minute:02d}" for minute in SLOT_MINUTES), key=taken.count)


def _junk_prone(address: str) -> bool:
    """Whether `address` is at Hotmail or Outlook.com (hotmail.fi, outlook.com, live.com, …)."""
    return address.rpartition("@")[2].lower().split(".")[0] in JUNK_PRONE


def _last_json(out: str) -> dict[str, Any]:
    for line in reversed(out.strip().splitlines()):
        try:
            said = json.loads(line)
        except ValueError:
            continue
        if isinstance(said, dict):
            return said
    return {}


# ---------------------------------------------------------------- HTTP

class SignupServer:
    def __init__(self, service: Service, port: int,
                 listener: type[ThreadingHTTPServer] | None = None,
                 signin: SigninPage | None = None) -> None:
        self.service = service
        self.httpd = (listener or _HTTPServer)(("127.0.0.1", port), _Handler)
        self.httpd.service = service  # type: ignore[attr-defined]
        self.httpd.signin = signin  # type: ignore[attr-defined]  # None: /signin isn't served
        self.port = self.httpd.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def serve_forever(self) -> None:
        self.httpd.serve_forever(poll_interval=0.1)

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:  # without the look-up of the host's name
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), int(port)


class _Handler(BaseHTTPRequestHandler):
    server_version = "ParentRecap"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        pass  # a request's address carries the code

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def _handle(self, method: str) -> None:
        service: Service = self.server.service  # type: ignore[attr-defined]
        body = self._read_body()
        path, _, query = self.path.partition("?")
        code = path.removeprefix(PREFIX) if path.startswith(PREFIX) else ""
        status, html = HTTPStatus.NOT_FOUND, None
        if method == "GET" and path == HEALTH:
            return self._send(HTTPStatus.OK, b"ok", "text/plain; charset=utf-8")
        form = (body if self.headers.get_content_type() == "application/x-www-form-urlencoded"
                else None)
        asked = parse_qs(query)
        signin: SigninPage | None = self.server.signin  # type: ignore[attr-defined]
        if path == SIGNIN and signin is not None:
            accept = self.headers.get("Accept-Language") or ""
            # Caddy sets X-Forwarded-For; the last address is the one it saw. Kept only as a keyed
            # hash in memory, to count requests.
            caller = (self.headers.get("X-Forwarded-For")
                      or self.client_address[0]).split(",")[-1].strip()
            if method == "GET":
                status, html = signin.show(asked.get("lang", [None])[0], accept, caller)
            elif form is not None:
                status, html = signin.post(_fields(form), accept, caller)
        elif code and "/" not in code:
            if method == "GET":
                status, html = service.show(code, asked.get("lang", [None])[0],
                                            asked.get("s", [""])[0])
            elif form is not None:
                status, html = service.sign_up(code, _fields(form))
        if html is None:
            return self._send(HTTPStatus.NOT_FOUND, NOT_FOUND, "text/plain; charset=utf-8")
        if status == HTTPStatus.SEE_OTHER:  # to the link's own address, where the steps show
            return self._send(status, b"", "text/plain; charset=utf-8", PREFIX + code + html)
        self._send(status, html.encode(), "text/html; charset=utf-8")

    def _read_body(self) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if length < 0 or length > MAX_BODY:
            return None
        return self.rfile.read(length)

    def _send(self, status: HTTPStatus, body: bytes, kind: str, location: str = "") -> None:
        self.send_response(status)
        for name, value in {**HEADERS, "Content-Type": kind, "Content-Length": str(len(body)),
                            **({"Location": location} if location else {})}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


def _fields(body: bytes) -> dict[str, str]:
    try:
        parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True, max_num_fields=40)
    except (UnicodeDecodeError, ValueError):
        return {}
    return {k: v[0] for k, v in parsed.items()}
