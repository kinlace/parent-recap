"""The sign-up service's `/signin` page over HTTP, on which a Hosted Household replaces its Wilma,
Eepos or eVaka sign-in itself (ADR 0067, #1360): the address and the mailed code, the sign-ins to
pick from, the check, `signup signin` run as the Household's user on the fake household host, and
the mails that say a sign-in was replaced. Wilma is the fake CLI, Eepos and eVaka the fake portals;
every name, address and password is made up."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
from collections.abc import Callable
from datetime import timedelta
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

import pytest
import yaml

from family_brief import brief_text, email_code, gateway, wilma_hosted
from family_brief.config import Config
from family_brief.signup import _signin_page, page, replace, server
from family_brief.signup.host import PROGRAM, HostError
from family_brief.signup.invites import PAGE_LANGUAGES, HouseholdRecord
from family_brief.signup.signin import (SIGN_INS, SIGN_INS_PER_HOUSEHOLD, SIGN_INS_SECONDS, Households,
                                        SigninPage)
from family_brief.sources.fi.eepos import collector as eepos
from family_brief.sources.fi.evaka import collector as evaka
from family_brief.system import secrets
from family_brief.system.secrets_error import SecretsError
from conftest import eepos_entry, evaka_child, evaka_event
from setup_page import Response, _Connection
from test_agent_oauth import FakeMail
from test_setup_wilma import ESPOO, TAMPERE, WILMA_STUDENTS
from test_setup_wilma import wilma_cli  # noqa: F401
from test_signup import ELLA_ID, MIA_ID, emo, espoo, said, signup, text  # noqa: F401

pytestmark = pytest.mark.posix  # the fake wilma CLI is a script on a shell-script Node

VIRTANEN, LAINE = "ph-1a2b3c4d", "ph-5e6f7a8b"
PARENT, PARTNER, STRANGER = "parent@example.com", "partner@example.com", "stranger@example.com"
OLD, NEW = "Vanha-salasana-1", "Uusi-salasana-2"
USERNAME, OTHER_USERNAME = "mia.parent", "leo.parent"  # the Household's Wilma one, the other parent's
EMAIL = "guardian@example.com"  # its username at Eepos and eVaka
OTHER_EMAIL = "other.guardian@example.com"
KIDS = ["Mia Virtanen", "Leo Virtanen"]
SOURCES = ["wilma", "eepos", "evaka"]


def wilma_signin(url: str = ESPOO, username: str = USERNAME, name: str = "Espoon kaupunki") -> dict:
    return {"tenant_url": url, "tenant_name": name, "username": username,
            "students": [{"student_number": s["studentNumber"], "name": s["name"]} for s in WILMA_STUDENTS]}


WILMA = {"enabled": True, "signins": [wilma_signin()]}
EEPOS = {"signins": [{"school": "emo", "username": EMAIL, "kids": {"11": "Mia Virtanen", "12": "Leo Virtanen"}}]}
EVAKA = {"signins": [{"city": "espoo", "username": EMAIL, "kids": {MIA_ID: "Mia Virtanen"}}]}
ALL = {"wilma": WILMA, "eepos": EEPOS, "evaka": EVAKA}


def secret_of(source: str, username: str) -> str:
    return {"wilma": lambda: wilma_hosted.password_name(ESPOO, username),
            "eepos": lambda: eepos.secret_name("emo", username),
            "evaka": lambda: evaka.secret_name("espoo", username)}[source]()


class Family:
    """The page served beside the sign-up, its mails, and the Households it finds."""

    def __init__(self, s: Any, harness: Any, wilma_cli: Any) -> None:  # noqa: F811
        self.s, self.harness, self.wilma_cli, self.mail = s, harness, wilma_cli, FakeMail()
        # What the page doesn't wait for, run at once, or kept in `later` for a test to run.
        self.later: list[Callable[[], None]] | None = None
        self.page = SigninPage(Households(s.store, s.host, clock=self.seconds), s.host, self.mail,
                               now=s.clock, clock=self.seconds, spawn=self.spawn)
        s.server.httpd.signin = self.page

    def spawn(self, work: Callable[[], None]) -> None:
        self.later.append(work) if self.later is not None else work()

    def seconds(self) -> float:
        return self.s.clock.now.timestamp()

    def wait(self, **time: int) -> None:
        self.s.clock.now += timedelta(**time)

    # ── The Households

    def household(self, name: str = VIRTANEN, to: list[Any] | None = None, demo: bool = False,
                  **sources: Any) -> None:
        home = self.s.host.create_user(name)
        user = self.s.host.users[name]
        user.secrets[gateway.ACCOUNT] = self.s.host.mint_key(name)
        user.secrets.on_hosted_household = True
        config = {k: v for k, v in self.harness.config.items() if k not in ("gmail", "whatsapp", "wilma")}
        for source, section in sources.items():
            for signin in section["signins"]:
                user.secrets[self.secret(source, signin)] = OLD
        config |= {"hosted": True, "kids": [{"name": k} for k in KIDS],
                   "email": {**config["email"], "to": to or [{"address": PARENT, "language": "fi"},
                                                            {"address": PARTNER, "language": "zh"}]},
                   **json.loads(json.dumps(sources))}
        (home / ".family").mkdir()
        self.path(name).write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
        self.s.store.add_household(HouseholdRecord(name, "21:00", "2026-10-30", demo=demo))

    @staticmethod
    def secret(source: str, signin: dict[str, Any]) -> str:
        if source == "wilma":
            return wilma_hosted.password_name(signin["tenant_url"], signin["username"])
        return (eepos.secret_name(signin["school"], signin["username"]) if source == "eepos"
                else evaka.secret_name(signin["city"], signin["username"]))

    def path(self, name: str = VIRTANEN) -> Path:
        return self.s.host.users[name].home / ".family" / "config.yaml"

    def config(self) -> dict[str, Any]:
        return yaml.safe_load(self.path().read_text())

    @property
    def secrets(self) -> Any:
        return self.s.host.users[VIRTANEN].secrets

    def accepts(self, source: str, username: str, password: str = NEW,
                students: list[dict[str, Any]] | None = None) -> None:
        """The Source's password for `username` is `password` from now on, and no other works."""
        if source == "wilma":
            self.wilma_cli.accounts[f"{ESPOO}|{username}"] = password
            if students is not None:
                self.wilma_cli.students_of[f"{ESPOO}|{username}"] = students
            self.wilma_cli.install()
        elif source == "eepos":
            self.harness.source_fakes["eepos"].school("emo").accounts[username] = password
        else:
            self.harness.source_fakes["evaka"].city("espoo").accounts[username] = password

    # ── What the browser sends

    def request(self, method: str = "GET", path: str = "/signin", fields: dict[str, str] | None = None,
                accept: str = "en", caller: str = "203.0.113.7") -> Response:
        parts = urlsplit(self.s.url)
        conn = _Connection(parts.hostname, parts.port, timeout=60)
        headers = {"Host": "gateway.example", "Accept-Language": accept, "X-Forwarded-For": caller}
        if fields is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            conn.request(method, path, urlencode(fields).encode() if fields is not None else None, headers=headers)
            r = conn.getresponse()
            return Response(r.status, {k.lower(): v for k, v in r.getheaders()}, r.read())
        finally:
            conn.close()

    def post(self, **fields: str) -> str:
        return text(self.request("POST", fields=fields))

    def ask(self, address: str = PARENT, lang: str = "en") -> str:
        """The page once an address is given: the code's form."""
        return self.post(lang=lang, address=address)

    def confirmed(self, address: str = PARENT, lang: str = "en") -> tuple[str, str]:
        """The flow's id and its page with the sign-ins, once the mailed code is typed."""
        flow = flow_of(self.ask(address, lang))
        return flow, self.post(flow=flow, code=self.mail.codes(address)[-1])

    def replace(self, flow: str, username: str, password: str = NEW, signin: int = 0) -> str:
        return self.post(flow=flow, signin=str(signin), username=username, password=password)

    @property
    def notices(self) -> list[dict[str, Any]]:
        return [m for m in self.mail.sent if not m["counted"]]


def flow_of(html: str) -> str:
    return re.search(r'name="flow" value="([^"]+)"', html)[1]


def offered(html: str) -> list[str]:
    """Each sign-in the page offers, as a parent reads it."""
    return [" ".join(unescape(re.sub(r"<[^>]+>", "", row)).split())
            for row in re.findall(r'<label><input type="radio".*?</label>', html, re.S)]


@pytest.fixture
def family(signup, harness, wilma_cli, emo, espoo) -> Family:  # noqa: F811
    f = Family(signup, harness, wilma_cli)
    # Eepos lists the Kids alone; eVaka lists Ella too, who is none of them.
    school, city = emo.school("emo"), espoo.city("espoo")
    school.students = school.students[:2]
    city.children = [c for c in city.children if c["id"] != ELLA_ID]
    for source, username in (("wilma", USERNAME), ("eepos", EMAIL), ("evaka", EMAIL)):
        f.accepts(source, username)
    return f


# ── A sign-in replaced

@pytest.mark.parametrize("source, username", [("wilma", USERNAME), ("eepos", EMAIL), ("evaka", EMAIL)])
def test_a_new_password_takes_the_old_one_s_place_and_nothing_else_changes(
        family, harness, caplog, capsys, source, username):
    caplog.set_level(logging.DEBUG)
    family.household(**ALL)
    before, kept = family.config(), dict(family.secrets)
    flow, form = family.confirmed()

    done = family.replace(flow, username, signin=SOURCES.index(source))

    name = page.CONNECTS[source]
    assert said("en", "signin_done_title") in done and said("en", "signin_done", source=name) in done
    assert family.config() == before
    assert dict(family.secrets) == kept | {secret_of(source, username): NEW}
    # Every Recipient is mailed once, in their own language, from which address, and no secret.
    assert [m["to"] for m in family.notices] == [PARENT, PARTNER]
    for mail, language in zip(family.notices, ("fi", "zh")):
        t = page.TEXT[language]
        assert mail["subject"] == t["signin_mail_subject"].format(source=name)
        assert name in mail["text"] and PARENT in mail["text"] and brief_text.MAINTAINERS in mail["text"]
        assert NEW not in mail["text"] and username not in mail["text"] and "{" not in mail["text"]
    # The password: in no log, output, page, command line or file.
    printed = "".join(capsys.readouterr())
    assert NEW not in caplog.text + printed + form + done + family.path().read_text()
    assert not any(NEW in arg for cmd in [*family.s.host.commands, *harness.commands] for arg in cmd)
    home = family.path().parents[1]
    assert not any(NEW.encode() in f.read_bytes() for f in home.rglob("*") if f.is_file())
    # Nor is who asked, or a username, in a log line of the service's.
    assert PARENT not in caplog.text and username not in caplog.text
    assert f"{VIRTANEN}'s {source} sign-in was replaced" in caplog.text


@pytest.mark.parametrize("source, old, new", [
    ("wilma", USERNAME, OTHER_USERNAME), ("eepos", EMAIL, OTHER_EMAIL), ("evaka", EMAIL, OTHER_EMAIL)])
def test_the_other_parent_s_username_is_taken_when_it_shows_the_same_kids_and_the_old_secret_goes(
        family, source, old, new):
    family.household(**ALL)
    if source == "wilma":
        family.secrets[wilma_hosted.totp_name(ESPOO, old)] = "JBSWY3DPEHPK3PXP"
    before, kept = family.config(), dict(family.secrets)
    family.accepts(source, new)
    flow, _ = family.confirmed()

    done = family.replace(flow, new, signin=SOURCES.index(source))

    assert said("en", "signin_done_title") in done
    before[source]["signins"][0]["username"] = new
    assert family.config() == before
    gone = {secret_of(source, old), wilma_hosted.totp_name(ESPOO, old)} if source == "wilma" \
        else {secret_of(source, old)}
    assert dict(family.secrets) == {k: v for k, v in kept.items() if k not in gone} | {secret_of(source, new): NEW}


def test_the_next_evening_s_run_reads_each_source_with_the_new_sign_in(family, harness, monkeypatch):
    family.household(**ALL)
    harness.sources["eepos"] = [eepos_entry("Virtanen Mia, Piano", "2026-09-28", students=(11,))]
    harness.sources["evaka"] = [evaka_event("Retki Nuuksioon", "2026-09-28", children=(MIA_ID,))]
    for source, username in (("wilma", OTHER_USERNAME), ("eepos", OTHER_EMAIL), ("evaka", EMAIL)):
        family.accepts(source, username)
        flow, _ = family.confirmed()
        assert said("en", "signin_done_title") in family.replace(flow, username, signin=SOURCES.index(source))
    cli, others = harness.source_fakes["wilma"], subprocess.run  # the CLI that reads Messages
    monkeypatch.setattr(subprocess, "run", lambda cmd, *a, **k: cli.run(cmd, **k) or others(cmd, *a, **k))
    asked = {source: len(harness.source_fakes[source].requests) for source in ("eepos", "evaka")}

    code, out = family.s.host.run_own(VIRTANEN, [PROGRAM, "run"])

    assert code == 0, out
    assert cli.envs and {(e["WILMA_TENANT"], e["WILMA_USERNAME"], e["WILMA_PASSWORD"]) for e in cli.envs} == {
        (ESPOO, OTHER_USERNAME, NEW)}
    for source, path, username in (("eepos", "auth/login", OTHER_EMAIL), ("evaka", evaka.SIGN_IN, EMAIL)):
        logins = [r["body"] for r in harness.source_fakes[source].requests[asked[source]:] if r["path"] == path]
        assert logins and all((b["username"], b["password"]) == (username, NEW) for b in logins)
    assert harness.sent and all(brief_text.SIGNIN_PAGE not in m.text for m in harness.sent)


def test_evaka_s_check_and_the_evening_runs_are_one_device_to_the_city(family, espoo):  # noqa: F811
    family.household(evaka=EVAKA)
    flow, _ = family.confirmed()

    family.replace(flow, EMAIL)

    kept = json.loads((family.path().parent / evaka.DEVICES).read_text())["espoonvarhaiskasvatus.fi"]
    assert len(kept) == 1
    assert [r["devices"] for r in espoo.requests if r["path"] == evaka.SIGN_IN] == [{}]


# ── What the page offers

def test_only_the_household_s_own_sign_ins_are_offered_and_only_the_picked_one_is_replaced(family):
    family.household(wilma={"enabled": True, "signins": [
        wilma_signin(), wilma_signin(TAMPERE, name="Tampereen kaupunki"),
        wilma_signin(username=OTHER_USERNAME)]}, eepos=EEPOS)
    before, kept = family.config(), dict(family.secrets)
    flow, form = family.confirmed()

    # The two that look the same are told apart by their usernames, and only they.
    kids = "Mia Virtanen, Leo Virtanen"
    assert offered(form) == [f"Wilma – Espoon kaupunki – {USERNAME} {kids}", f"Wilma – Tampereen kaupunki {kids}",
                             f"Wilma – Espoon kaupunki – {OTHER_USERNAME} {kids}", f"Eepos – emo.eepos.fi {kids}"]
    assert " checked" not in form
    family.accepts("wilma", OTHER_USERNAME)
    assert said("en", "signin_done_title") in family.replace(flow, OTHER_USERNAME, signin=2)

    assert family.config() == before
    assert dict(family.secrets) == kept | {secret_of("wilma", OTHER_USERNAME): NEW}


def test_one_that_is_already_beside_the_picked_one_doesn_t_take_its_place(family):
    family.household(wilma={"enabled": True, "signins": [wilma_signin(), wilma_signin(username=OTHER_USERNAME)]})
    before, kept = family.config(), dict(family.secrets)
    family.accepts("wilma", OTHER_USERNAME)
    flow, _ = family.confirmed()

    assert said("en", "signin_in_use", source="Wilma") in family.replace(flow, OTHER_USERNAME)

    assert (family.config(), dict(family.secrets), family.notices) == (before, kept, [])


def test_a_household_with_none_of_them_is_told_to_write_to_the_maintainers(family):
    family.household()

    _, html = family.confirmed()

    assert said("en", "signin_none", address=brief_text.MAINTAINERS) in html and "<form" not in html


@pytest.mark.parametrize("language", PAGE_LANGUAGES)
def test_the_whole_page_is_in_every_language_of_the_sign_up_page(family, language):
    family.household(eepos=EEPOS)

    first = text(family.request(path=f"/signin?lang={language}", accept="en"))
    code = family.ask(lang=language)
    flow = flow_of(code)
    form = family.post(flow=flow, code=family.mail.codes(PARENT)[-1])
    wrong = family.replace(flow, EMAIL, "wrong")
    done = family.replace(flow, EMAIL)

    assert text(family.request(accept=f"{language}-XX,en;q=0.5")) == first
    for html, key, values in ((first, "signin_ask", {}), (code, "signin_code_ask", {"address": PARENT}),
                              (form, "signin_hint", {}), (wrong, "signin_wrong_password", {"source": "Eepos"}),
                              (done, "signin_done", {"source": "Eepos"})):
        assert said(language, key, **values) in html and f'lang="{language}"' in html
        # For a phone, and it loads nothing from anywhere else.
        assert 'name="viewport"' in html and "<script" not in html and "http" not in html.replace(
            "http-equiv", "")


def test_a_language_the_page_isn_t_in_is_english(family):
    assert said("en", "signin_ask") in text(family.request(path="/signin?lang=xx", accept="ja, *;q=0.1"))


# ── The address and the code

def test_a_known_and_an_unknown_address_get_the_same_answer_and_only_the_known_one_a_code(family):
    family.household(**ALL)
    family.later = []

    known, unknown = family.ask(f" {PARENT.upper()} "), family.ask(STRANGER)

    def same(html: str, address: str) -> str:
        return html.replace(flow_of(html), "FLOW").replace(address, "ADDRESS")
    assert same(known, PARENT) == same(unknown, STRANGER)
    # Found and mailed after the page is answered, so how long it takes says nothing either.
    assert family.mail.sent == [] and family.s.host.commands == []
    for work in family.later:
        work()
    [mail] = family.mail.sent
    assert mail["to"] == PARENT and mail["counted"]
    assert mail["subject"] == page.TEXT["fi"]["signin_code_subject"]  # the Recipient's own language


def test_a_stranger_who_guesses_gets_no_further_than_a_parent_who_mistypes(family):
    family.household(**ALL)

    known, unknown = flow_of(family.ask()), flow_of(family.ask(STRANGER))

    for left in (4, 3, 2, 1):
        for flow in (known, unknown):
            assert said("en", "signin_wrong_code", left=str(left)) in family.post(flow=flow, code="abc")
    for flow in (known, unknown):
        assert said("en", "signin_expired") in family.post(flow=flow, code="abc")
        # Over: the right code no longer works either.
        assert said("en", "signin_expired") in family.post(flow=flow, code=family.mail.codes(PARENT)[0])


def test_an_address_that_gets_two_households_briefs_is_mailed_none(family):
    family.household(**ALL)
    family.household(LAINE, to=[PARENT], **ALL)

    assert said("en", "signin_code_ask", address=PARENT) in family.ask()

    assert family.mail.sent == []


def test_the_demo_household_s_addresses_are_mailed_nothing(family):
    family.household(demo=True, **ALL)

    family.ask()

    assert family.mail.sent == [] and family.s.host.commands == []


def test_a_code_works_ten_minutes(family):
    family.household(**ALL)
    late, early = flow_of(family.ask()), flow_of(family.ask())
    old, new = family.mail.codes(PARENT)

    family.wait(minutes=9)
    assert offered(family.post(flow=early, code=new))
    family.wait(minutes=1)
    assert said("en", "signin_wrong_code", left="4") in family.post(flow=late, code=old)


def test_an_address_gets_three_codes_an_hour_however_it_is_written(family):
    family.household(**ALL)

    for written in (PARENT, PARENT.upper(), PARENT.title(), f" {PARENT} ", PARENT.capitalize()):
        assert said("en", "signin_code_ask", address=PARENT) in family.ask(written)
    assert len(family.mail.codes(PARENT)) == 3
    family.wait(hours=1)
    family.ask()

    assert len(family.mail.codes(PARENT)) == 4


def test_no_code_goes_out_once_the_day_s_confirmation_mails_are_used_up(family):
    family.household(**ALL)
    family.mail.day_used_up = True

    flow = flow_of(family.ask())

    assert family.mail.sent == []
    assert said("en", "signin_wrong_code", left="4") in family.post(flow=flow, code="000000")


def test_what_is_no_address_is_said(family):
    assert said("en", "signin_not_an_address") in family.ask("Mia Virtanen")


def test_one_address_on_the_internet_gets_thirty_pages_an_hour(family):
    pages = [family.request() for _ in range(email_code.PAGES_PER_IP + 1)]

    assert [r.status for r in pages[-2:]] == [200, 429]
    assert said("en", "signin_busy") in text(pages[-1])
    assert family.request("POST", fields={"address": PARENT}).status == 429
    assert family.request(caller="198.51.100.4").status == 200


# ── A sign-in that won't do: said apart, and the old one works on

@pytest.fixture
def untouched(family):
    """The Household with one of each, and afterwards the same config, secrets and no mail."""
    family.household(**ALL)
    before, kept = family.path().read_bytes(), dict(family.secrets)
    yield family
    assert family.path().read_bytes() == before
    assert dict(family.secrets) == kept
    assert family.notices == []


@pytest.mark.parametrize("source, username", [("wilma", USERNAME), ("eepos", EMAIL), ("evaka", EMAIL)])
def test_a_wrong_password_is_said_and_can_be_mended(untouched, source, username):
    flow, _ = untouched.confirmed()

    html = untouched.replace(flow, username, "Väärä-salasana", signin=SOURCES.index(source))

    assert said("en", "signin_wrong_password", source=page.CONNECTS[source]) in html
    # The form is there again, as it was filled in but for the password.
    assert f'value="{username}"' in html and f'value="{SOURCES.index(source)}" required checked' in html
    assert "Väärä-salasana" not in html


@pytest.mark.parametrize("source, username", [("wilma", USERNAME), ("eepos", EMAIL), ("evaka", EMAIL)])
def test_a_site_that_doesn_t_answer_is_not_told_as_a_wrong_password(untouched, source, username):
    f = untouched
    f.wilma_cli.fails = ["network_error", "Wilma didn't answer."]
    f.wilma_cli.install()
    f.harness.source_fakes["eepos"].answers[("emo", "auth/login")] = (503, "Service Unavailable")
    f.harness.source_fakes["evaka"].answers[("espoo", evaka.SIGN_IN)] = (503, "Service Unavailable")
    flow, _ = f.confirmed()

    html = f.replace(flow, username, signin=SOURCES.index(source))

    assert said("en", "signin_no_answer", source=page.CONNECTS[source]) in html


@pytest.mark.parametrize("students", [
    WILMA_STUDENTS[:1],  # not all of the Kids
    [*WILMA_STUDENTS, {"studentNumber": "1003", "name": "Ella Virtanen"}],  # one more
    [{"studentNumber": "2001", "name": "Aino Laine"}],
    [],  # not a guardian's
])
def test_a_wilma_sign_in_with_other_kids_is_said(untouched, students):
    untouched.accepts("wilma", OTHER_USERNAME, students=students)
    flow, _ = untouched.confirmed()

    html = untouched.replace(flow, OTHER_USERNAME)

    assert said("en", "signin_other_kids", source="Wilma", address=brief_text.MAINTAINERS) in html


@pytest.mark.parametrize("source", ["eepos", "evaka"])
def test_an_eepos_or_evaka_sign_in_with_other_kids_is_said(untouched, emo, espoo, source):  # noqa: F811
    untouched.accepts(source, OTHER_EMAIL)
    emo.school("emo").students = emo.school("emo").students[1:]
    espoo.city("espoo").children = []
    flow, _ = untouched.confirmed()

    html = untouched.replace(flow, OTHER_EMAIL, signin=SOURCES.index(source))

    assert said("en", "signin_other_kids", source=page.CONNECTS[source], address=brief_text.MAINTAINERS) in html


def test_beside_a_child_who_is_none_of_the_kids_only_the_same_username_is_known_to_show_the_same(
        family, espoo):  # noqa: F811
    # Ella isn't in the config, so nothing says whether the old sign-in showed her too.
    espoo.city("espoo").children.append(evaka_child(ELLA_ID, "Ella", "Korhonen"))
    family.household(evaka=EVAKA)
    before = family.config()
    family.accepts("evaka", OTHER_EMAIL)
    flow, _ = family.confirmed()

    other = family.replace(flow, OTHER_EMAIL)
    assert said("en", "signin_other_kids", source="eVaka", address=brief_text.MAINTAINERS) in other
    assert said("en", "signin_done_title") in family.replace(flow, EMAIL)
    assert family.config() == before


def test_a_form_that_isn_t_filled_in_tries_no_sign_in(untouched, emo):  # noqa: F811
    flow, _ = untouched.confirmed()

    for fields in ({"signin": "1", "username": "", "password": NEW}, {"signin": "1", "username": EMAIL, "password": ""},
                   {"username": EMAIL, "password": NEW}, {"signin": "9", "username": EMAIL, "password": NEW},
                   {"signin": "1", "username": EMAIL, "password": "two\nlines"}):
        assert said("en", "signin_fields") in untouched.post(flow=flow, **fields)

    assert emo.requests == []


# ── A save that fails partway

@pytest.mark.parametrize("username", [USERNAME, OTHER_USERNAME])
def test_a_password_that_can_t_be_stored_leaves_the_old_sign_in(untouched, username):
    untouched.accepts("wilma", username)
    flow, _ = untouched.confirmed()
    untouched.secrets.refuses = SecretsError("the decrypt service didn't answer")

    assert said("en", "signin_failed") in untouched.replace(flow, username)


@pytest.mark.parametrize("username", [USERNAME, OTHER_USERNAME])
def test_a_config_that_can_t_be_written_puts_the_old_password_back(untouched, monkeypatch, username):
    untouched.accepts("wilma", username)
    flow, _ = untouched.confirmed()

    def full(path: Path, text: str) -> None:
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(replace.setup_save, "_write_private", full)

    assert said("en", "signin_failed") in untouched.replace(flow, username)


def test_an_old_secret_that_can_t_be_deleted_doesn_t_undo_the_new_sign_in(family, monkeypatch, caplog):
    family.household(wilma=WILMA)
    family.accepts("wilma", OTHER_USERNAME)
    flow, _ = family.confirmed()

    def refuses(name: str) -> None:
        raise SecretsError("refused")
    monkeypatch.setattr(family.secrets, "delete", refuses)

    assert said("en", "signin_done_title") in family.replace(flow, OTHER_USERNAME)
    assert family.config()["wilma"]["signins"][0]["username"] == OTHER_USERNAME
    assert family.secrets[secret_of("wilma", OTHER_USERNAME)] == NEW


def test_a_household_whose_program_doesn_t_answer_is_said_and_logged_without_what_was_typed(
        untouched, monkeypatch, caplog):
    flow, _ = untouched.confirmed()
    monkeypatch.setattr(untouched.s.host, "run_as",
                        lambda *a: (_ for _ in ()).throw(HostError("parent-recap didn't end in 60 s")))

    assert said("en", "signin_failed") in untouched.replace(flow, USERNAME)

    assert "parent-recap didn't end in 60 s" in caplog.text and NEW not in caplog.text


# ── Its limits, and once is once

def test_a_code_is_good_for_a_few_sign_ins_only(untouched, emo):  # noqa: F811
    flow, _ = untouched.confirmed()
    for _ in range(SIGN_INS):
        assert said("en", "signin_wrong_password", source="Eepos") in untouched.replace(flow, EMAIL, "x", signin=1)
    tried = len(emo.requests)

    assert said("en", "signin_too_many") in untouched.replace(flow, EMAIL, signin=1)

    assert len(emo.requests) == tried


def test_a_household_s_sign_ins_are_limited_whoever_asks_and_however_many_codes(untouched, emo):  # noqa: F811
    for address in (PARENT, PARTNER):
        flow, _ = untouched.confirmed(address)
        for _ in range(SIGN_INS_PER_HOUSEHOLD // 2):
            untouched.replace(flow, EMAIL, "x", signin=1)
    untouched.wait(hours=1)
    flow, _ = untouched.confirmed()
    tried = len(emo.requests)

    assert said("en", "signin_too_many") in untouched.replace(flow, EMAIL, signin=1)

    assert len(emo.requests) == tried
    untouched.wait(seconds=SIGN_INS_SECONDS)
    flow, _ = untouched.confirmed()
    assert said("en", "signin_wrong_password", source="Eepos") in untouched.replace(flow, EMAIL, "x", signin=1)


def test_a_form_sent_twice_replaces_and_mails_once(family, emo):  # noqa: F811
    family.household(eepos=EEPOS, to=[PARENT, PARTNER])
    flow, _ = family.confirmed()
    pages: list[str] = []
    twice = [threading.Thread(target=lambda: pages.append(family.replace(flow, EMAIL))) for _ in range(2)]

    for t in twice:
        t.start()
    for t in twice:
        t.join(30)

    assert [said("en", "signin_done_title") in html for html in pages] == [True, True]
    assert len([r for r in emo.requests if r["path"] == "auth/login"]) == 1
    assert [m["to"] for m in family.notices] == [PARENT, PARTNER]


def test_an_address_taken_off_the_brief_meanwhile_replaces_nothing(family):
    family.household(wilma=WILMA)
    flow, _ = family.confirmed()
    config = family.config()
    config["email"]["to"] = [PARTNER]
    family.path().write_text(yaml.safe_dump(config))

    assert said("en", "signin_expired") in family.replace(flow, USERNAME)

    assert family.secrets[secret_of("wilma", USERNAME)] == OLD and family.notices == []


# ── The command, and where the page is served

def test_the_command_says_what_the_household_has_and_no_secret(family):
    family.household(**ALL)

    code, out = family.s.host.run_as(VIRTANEN, [PROGRAM, "signup", "signin"], '{"do": "show"}', 20)

    shown = json.loads(out)
    assert code == 0 and shown["recipients"] == [{"address": PARENT, "language": "fi"},
                                                 {"address": PARTNER, "language": "zh"}]
    assert [s["source"] for s in shown["signins"]] == SOURCES
    assert OLD not in out and USERNAME not in out and EMAIL not in out


@pytest.mark.parametrize("asked", ["", "[]", '{"do": "remove"}', '{"do": "show", "path": "/etc/passwd"}',
                                   json.dumps({"do": "replace", "id": "x", "by": PARENT, "username": "u",
                                               "password": f"{NEW}\n", "shows": []})])
def test_the_command_does_nothing_else_and_doesn_t_quote_what_it_was_asked(untouched, asked):
    code, out = untouched.s.host.run_as(VIRTANEN, [PROGRAM, "signup", "signin"], asked, 20)

    assert (code, json.loads(out)) == (1, {"result": "invalid"})


def test_a_household_on_its_own_computer_has_none_to_replace_here(family):
    family.household(eepos=EEPOS)
    cfg = Config.load(family.path())

    assert len(replace.held(cfg)) == 1
    assert replace.held(cfg.model_copy(update={"hosted": False})) == []


def test_without_the_key_its_mails_go_under_the_page_isn_t_served_and_the_sign_up_is(
        signup, monkeypatch, caplog):  # noqa: F811
    monkeypatch.delenv("AGENTS_MAIL_KEY", raising=False)
    signup.server.httpd.signin = _signin_page(signup.host)

    assert "AGENTS_MAIL_KEY" in caplog.text
    f = Family.__new__(Family)
    f.s = signup
    assert f.request().status == f.request("POST", fields={"address": PARENT}).status == 404
    assert f.request(path=f"/join/{signup.invite()}").status == 200


def test_the_key_isn_t_left_for_the_programs_the_service_starts(signup, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AGENTS_MAIL_KEY", "a-key")

    assert _signin_page(signup.host).mailer.key == "a-key"

    assert "AGENTS_MAIL_KEY" not in os.environ


def test_the_brief_s_link_is_the_address_the_gateway_routes_to_the_sign_up_service():
    ops = Path(__file__).resolve().parents[3] / "ops" / "gateway"
    link = urlsplit(brief_text.SIGNIN_PAGE)

    assert link.path == server.SIGNIN
    routes = re.sub(r"\s+", " ", (ops / "Caddyfile").read_text())
    assert f"handle {link.path} {{ reverse_proxy 127.0.0.1:8082 }}" in routes
    assert "EnvironmentFile=-/etc/parent-recap-agents/mail.env" in (ops / "parent-recap-signup.service").read_text()


def test_the_page_reads_and_writes_secrets_only_as_the_household(family, monkeypatch):
    # The service's own user has no secrets store of a Household's to reach.
    family.household(wilma=WILMA)
    own = dict(secrets._adapter)
    flow, _ = family.confirmed()

    assert said("en", "signin_done_title") in family.replace(flow, USERNAME)

    assert dict(secrets._adapter) == own
