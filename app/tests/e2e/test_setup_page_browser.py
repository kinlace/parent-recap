"""The setup page in a real browser (ADR 0024): Chromium, driven by Playwright, clicks and types as
a family does, from the language to Finish, skipping a Source, and a Gmail sign-in that fails, and
each step as the page shows it on Windows and on a Mac. Each test checks what the page shows: its
visible text and which buttons it offers. These are the page script's tests: none reads its source.

Only the browser is real. Behind the page's server everything is the harness's fakes, with the
fake wilma CLI's town list, Gmail's IMAP server and MyClub's calendar from the HTTP tests. The
page as Windows shows it is the Mac's server with the system it names changed on its way to the
page. Without Playwright or its Chromium, or where no port can be listened on, these tests skip and
say why; `-m "e2e and not browser"` runs the rest of the layer."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from collections.abc import Callable
from typing import Any, Iterator
from urllib.parse import urlparse

import pytest
import yaml

try:
    from playwright.sync_api import Error as PlaywrightError, expect, sync_playwright
except ImportError:  # the browser fixture skips the tests and says why
    sync_playwright = None

import fake_node
from conftest import CLASS_GROUP, PIANO_GROUP, eepos_student, evaka_child
from fake_sources import EEPOS_PASSWORD, EVAKA_PASSWORD
from family_brief import (failure, gateway, ical_feed, linked_device, ops, setup_connect, setup_gmail,
                          setup_wilma, update)
from family_brief.config import Config
from family_brief.llm import claude as claude_backend
from family_brief.sources.fi.evaka import collector as evaka
from fake_system import MACOS
from setup_page import (CAN_LISTEN, PAGE_DIR, at_finish, at_the_check_step, config_file,
                        more_progress, progress_file, save_progress, to_do_again, wait_for)
from setup_page import ai, clock, health, page, schedule  # noqa: F401
from test_setup_ai import GATEWAY_KEY
from test_setup_ai import codex  # noqa: F401
from test_setup_first_brief import at_the_first_brief
from test_setup_gmail import TYPED
from test_setup_myclub import LINK as MYCLUB_LINK, STEPS as MYCLUB_STEPS
from test_setup_page_windows import Web, school_mail
from test_setup_status import install_program
from test_setup_page_newest_first import started_again, stopped_to_start_again  # noqa: F401
from test_update import github, mac  # noqa: F401  the fixtures
from test_setup_whatsapp import CLASS, FOOTBALL, SCANNED, at_the_whatsapp_step
from test_setup_whatsapp import phone  # noqa: F401
from test_setup_wilma import timed_out, wilma_cli  # noqa: F401

pytestmark = pytest.mark.browser

PARENT = "parent@example.com"
TEXTS = json.loads((PAGE_DIR / "text.json").read_text(encoding="utf-8"))
SYSTEM = "windows" if sys.platform == "win32" else "macos"
# Health check, the first Brief and Finish each poll every two seconds, and the steps behind them
# take a few more on a CI runner.
SLOW_MS = 30_000


def text(key: str, *, system: str = SYSTEM, language: str = "en", **values: Any) -> str:
    """The page's text for `key` in `language`, as the page fills it in on `system`."""
    table = TEXTS[language]
    shown = (system == "windows" and table.get(f"{key}.windows")) or table[key]
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), shown)


class Chromium:
    """Headless Chromium, one for the whole run while it lives. Should it die partway (#828: on a
    Mac with no display session it can), the next tab it can't open is opened in a fresh one, so
    the dead browser costs only the test it died in. Its `is_connected()` can still say yes until
    a call to it fails, so the failed call is what launches the fresh one."""

    def __init__(self, launch: Callable[[], Any]) -> None:
        self.launch = launch
        self.browser = launch()

    def new_context(self, **options: Any) -> Any:
        try:
            return self.browser.new_context(**options)
        except PlaywrightError:
            self.close()
            self.browser = self.launch()
            return self.browser.new_context(**options)

    def close(self) -> None:
        try:
            self.browser.close()
        except PlaywrightError:
            pass  # it had died already


@pytest.fixture(scope="module")
def chromium() -> Iterator[Chromium]:
    """Headless Chromium, one for this file, or launched again once it dies. Module scope, not
    session: Playwright's sync API marks the main thread as running an event loop until it stops,
    so a session-wide one broke every later test that calls asyncio.run()."""
    if not CAN_LISTEN:
        pytest.skip("no port can be listened on here (a sandbox), and the browser needs one")
    if sync_playwright is None:
        pytest.skip("Playwright isn't installed: install the test packages as tests/README.md says")
    expect.set_options(timeout=SLOW_MS)
    playwright = sync_playwright().start()
    try:
        launched = Chromium(playwright.chromium.launch)
    except PlaywrightError as e:
        playwright.stop()
        pytest.skip(f"Playwright has no Chromium (python -m playwright install --only-shell "
                    f"chromium): {str(e).splitlines()[0]}")
    yield launched
    launched.close()
    playwright.stop()


@pytest.fixture
def family(harness, wilma_cli, monkeypatch):  # noqa: F811
    """A Mac the install line has just put Parent Recap on, in a family whose school doesn't use
    Wilma: Gmail takes only the App Password and lists the school's senders, MyClub's calendar
    link opens, and the first Brief has the school's mail to say. Setup picked English, for the
    tests that start further on."""
    install_program(harness)
    for var in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "TMUX"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(ical_feed.requests, "get", Web().get)
    school_mail(harness)
    school = harness.source_fakes["eepos"].school("emo")  # where Mia takes piano lessons
    school.accounts[PARENT] = EEPOS_PASSWORD
    school.students = [eepos_student(11, "Mia", "Virtanen"), eepos_student(13, "Olli", "Virtanen")]
    city = harness.source_fakes["evaka"].city("espoo")  # where Mia's little brother is in daycare
    city.accounts[PARENT] = EVAKA_PASSWORD
    city.children = [evaka_child("1a2b3c4d-0000-4000-8000-000000000012", "Leo", "Virtanen")]
    harness.config["summary_language"] = "en"
    return harness


@pytest.fixture
def tab(chromium, family, page):  # noqa: F811
    """The setup page, opened in a browser tab as the install line opens it. Once the test is done,
    nothing the page ran has thrown, so every text it showed exists, and it asked nothing of any
    address but its own server's."""
    context = chromium.new_context(locale="en-US")
    opened = context.new_page()
    thrown: list[str] = []
    elsewhere: list[str] = []
    own = urlparse(page.url).netloc
    opened.on("pageerror", lambda e: thrown.append(str(e)))

    def asked(request: Any) -> None:
        if request.url.startswith("http") and urlparse(request.url).netloc != own:
            elsewhere.append(request.url)
    opened.on("request", asked)
    opened.goto(page.url)
    yield opened
    context.close()
    assert not thrown
    assert not elsewhere


State = dict[str, Any]


def as_on(tab, system: str, change: Callable[[State], State] = lambda state: state) -> None:
    """The page loaded again as it is on `system`: the server's state says that system, and the
    AIs its page installs there, with `change` made to it, each time the page reads it."""
    installs = ["claude", "codex"] if system == "windows" else ["codex"]

    def handle(route) -> None:
        route.fulfill(json=change({**route.fetch().json(), "system": system, "installs": installs}))
    tab.route(re.compile(r"/api/state$"), handle)
    tab.reload()


# ── The steps, as a family takes them


def button(tab, key: str, *, system: str = SYSTEM, **values: Any):
    """The button showing `key`'s text, among those the page shows."""
    return tab.get_by_role("button", name=text(key, system=system, **values), exact=True)


def heading(tab, key: str):
    return tab.get_by_role("heading", name=text(key))


def in_english(tab) -> None:
    tab.get_by_role("radio", name="English").check()
    button(tab, "continue").click()
    expect(heading(tab, "welcome.title")).to_be_visible()


def in_english_with_the_gateway(tab, brief_to: str | None = PARENT) -> None:
    """The language, then Welcome with the Gateway Key's AI and the Brief only for the parent,
    then Connect's first step, who gets the Brief: `brief_to`, or left to the test with None."""
    in_english(tab)
    tab.get_by_role("radio", name=text("welcome.ai.gateway")).check()
    expect(tab.get_by_text(text("ai.gateway.ready"))).to_be_visible()
    # Welcome offers to add a partner first, whose address it then needs.
    tab.get_by_role("radio", name=text("welcome.partner.only-me")).check()
    expect(button(tab, "continue")).to_be_enabled()
    button(tab, "continue").click()
    expect(heading(tab, "connect.title")).to_be_visible()
    if brief_to is not None:
        brief_goes_to(tab, brief_to)


def skip(tab, source: str):
    """The "Skip <Source> for now" link the page shows."""
    return button(tab, "source.skip", source=text(f"source.{source}"))


def without_wilma_in_espoo(tab) -> None:
    """Wilma's step for a school without it: a town picked, then Wilma skipped, which only skips
    it (#481): the town is for finding the family's Wilma."""
    town = tab.get_by_label(text("wilma.search"))
    expect(town).to_be_enabled()  # once the town list is ready
    town.fill("Espoo")
    # Each entry's name beside its radio button, where a long one wraps, with its town.
    expect(tab.locator("#wilma-towns label .name")).to_have_count(4)
    # The town's own Wilma says all its schools use it, so nobody looks for their school (#688).
    expect(tab.locator("#wilma-towns label").first).to_contain_text(text("wilma.town-wide"))
    expect(tab.locator("#wilma-towns .town-wide")).to_have_count(2)
    # Each with its address, which tells the two apart, and how to match it to the parent's (#1072).
    expect(tab.locator("#wilma-towns .address")).to_have_text([
        "esbosv.inschool.fi", "espoo.inschool.fi", "espoonsteiner.inschool.fi",
        "omnia.inschool.fi"])
    expect(tab.locator("#wilma-address")).to_have_text(text("wilma.address"))
    tab.get_by_role("radio", name=re.compile("^Espoon kaupunki")).check()
    skip(tab, "wilma").click()
    expect(source_listed(tab, "wilma", "skipped")).to_be_visible()


def recipient(tab, i: int = 0, within: str = "#recipients"):
    """The address field of the `i`th row of who gets the Brief, on Connect's step or at Finish."""
    return tab.locator(within).get_by_label(text("recipients.address"), exact=True).nth(i)


def recipient_language(tab, i: int, within: str = "#recipients"):
    return tab.locator(within).get_by_label(text("recipients.language"), exact=True).nth(i)


def brief_goes_to(tab, address: str = PARENT) -> None:
    """Connect's first step: who gets the Brief, which Parent Recap sends (ADR 0032), saved with
    no key asked for, as for a Household on the gateway; then the Source list (#708)."""
    recipient(tab).fill(address)
    button(tab, "recipients.save").click()
    expect(tab.get_by_text(text("recipients.to", addresses=address))).to_be_visible()


def connect_gmail_at_last(tab) -> None:
    """Gmail's step, last on the list (#708): Connect Gmail, beside its Skip, shows the App
    Password's steps, and the Skip moves beside Save (#808)."""
    expect(tab.get_by_text(text("gmail.explain"))).to_be_visible()
    expect(skip(tab, "gmail")).to_be_visible()
    expect(tab.locator("#gmail-start").get_by_role("button", name=text(
        "source.skip", source=text("source.gmail")))).to_be_visible()
    expect(tab.get_by_label(text("gmail.password"))).to_be_hidden()
    button(tab, "gmail.connect").click()
    expect(tab.get_by_label(text("gmail.password"))).to_be_visible()
    gmail_skip_beside_save(tab)


def gmail_skip_beside_save(tab) -> None:
    """Gmail's one Skip, once connecting: in the form's actions beside Save, not above (#808)."""
    expect(skip(tab, "gmail")).to_have_count(1)
    expect(tab.locator("#gmail-form .actions").get_by_role("button", name=text(
        "source.skip", source=text("source.gmail")))).to_be_visible()
    expect(tab.locator("#gmail-start")).to_be_hidden()


def sign_in_to_gmail(tab, password: str) -> None:
    """Gmail's step: the parent's address and an App Password, tested and saved."""
    tab.get_by_label(text("gmail.address")).fill(PARENT)
    tab.get_by_label(text("gmail.password")).fill(password)
    button(tab, "gmail.save").click()


def source_listed(tab, source: str, status: str, language: str = "en"):
    """The Source's entry in Connect's list, named with the status it shows."""
    name = text("sources.button", language=language,
                source=text(f"source.{source}", language=language),
                status=text(f"status.{status}", language=language))
    return tab.get_by_role("button", name=name, exact=True)


def connect_up_to_myclub(tab) -> None:
    """Who gets the Brief, then without Wilma, then the Gateway Key, then WhatsApp skipped, which
    comes after the AI sign-in on every system (ADR 0027)."""
    in_english_with_the_gateway(tab)
    without_wilma_in_espoo(tab)
    tab.get_by_label(text("gateway.key"), exact=True).fill(GATEWAY_KEY)
    button(tab, "gateway.save").click()
    expect(tab.get_by_text(text("connect.handoff", done=text("source.ai"),
                                next=text("source.whatsapp")))).to_be_visible()
    expect(source_listed(tab, "ai", "done")).to_be_visible()
    expect(tab.get_by_text(text("whatsapp.step.link"))).to_be_visible()
    skip(tab, "whatsapp").click()
    expect(source_listed(tab, "whatsapp", "skipped")).to_be_visible()
    expect(tab.get_by_label(text("myclub.add.name"))).to_be_visible()


def skip_calendar_links(tab) -> None:
    """The calendar links' step, after MyClub's, skipped: no team or club app has a link to add."""
    expect(tab.get_by_label(text("calendar_link.name"))).to_be_visible()
    skip(tab, "calendar_link").click()
    expect(source_listed(tab, "calendar_link", "skipped")).to_be_visible()


def skip_eepos_and_evaka(tab) -> None:
    """The calendar links', Eepos's and eVaka's steps, after MyClub's, skipped: no team app, no Kid
    takes lessons or is in daycare."""
    skip_calendar_links(tab)
    expect(tab.get_by_label(text("eepos.school"), exact=True)).to_be_visible()
    skip(tab, "eepos").click()
    expect(tab.get_by_label(text("evaka.city"), exact=True)).to_be_visible()
    skip(tab, "evaka").click()
    expect(source_listed(tab, "evaka", "skipped")).to_be_visible()


def at_the_ai_step(tab, harness, name: str, system: str) -> None:
    """Connect's AI step for the AI `name`, as the page shows it on `system`."""
    in_english_with_the_gateway(tab)
    save_progress(harness, {**json.loads(progress_file(harness).read_text()), "source": "ai",
                            "sources": {"wilma": "done", "gmail": "done"}})
    as_on(tab, system, lambda state: {**state, "welcome": {**state["welcome"], "ai": name}})
    expect(heading(tab, "connect.title")).to_be_visible()


# ── The tests


def test_a_browser_that_died_mid_run_is_launched_again_for_the_next_test():
    """#828: Chromium closed partway through a run cost every later test, not just its own. Its
    browsers here are stand-ins, since what is tested is only when a fresh one is launched."""
    if sync_playwright is None:
        pytest.skip("Playwright isn't installed: install the test packages as tests/README.md says")

    class Browser:
        alive = True

        def new_context(self, **options: Any) -> dict[str, Any]:
            if not self.alive:
                raise PlaywrightError("Browser.new_context: Target page, context or browser "
                                      "has been closed")
            return options

        def close(self) -> None:
            if not self.alive:
                raise PlaywrightError("Browser.close: Target closed")

    launched: list[Browser] = []

    def launch() -> Browser:
        launched.append(Browser())
        return launched[-1]

    chromium = Chromium(launch)
    assert chromium.new_context(locale="en-US") == {"locale": "en-US"}
    launched[0].alive = False  # it crashed during that test
    assert chromium.new_context(locale="en-US") == {"locale": "en-US"}
    assert chromium.new_context(locale="fi-FI") == {"locale": "fi-FI"}
    assert len(launched) == 2  # one fresh browser, kept for the tests after
    chromium.close()


def test_a_family_goes_from_the_language_to_finish_in_the_browser(tab):
    connect_up_to_myclub(tab)
    tab.get_by_label(text("myclub.add.name")).fill("Mia")
    button(tab, "myclub.add").click()
    expect(tab.get_by_text(text("myclub.added"))).to_be_visible()
    expect(tab.get_by_role("radio", name=re.compile("^Mia"))).to_be_checked()
    tab.locator("#myclub-link").fill(MYCLUB_LINK)
    button(tab, "myclub.save").click()
    expect(tab.get_by_text(text("myclub.saved"))).to_be_visible()
    expect(tab.get_by_text(text("connect.handoff", done=text("source.myclub"),
                                next=text("source.calendar_link")))).to_be_visible()
    skip_calendar_links(tab)
    # Eepos's sign-in, typed into the page (#791): a wrong password is said to be wrong.
    tab.get_by_label(text("eepos.school"), exact=True).fill("emo")
    tab.get_by_label(text("eepos.username")).fill(PARENT)
    tab.get_by_label(text("eepos.password")).fill("typo")
    button(tab, "eepos.save").click()
    expect(tab.get_by_text(text("eepos.wrong-password"))).to_be_visible()
    expect(tab.get_by_label(text("eepos.password"))).to_have_value("")
    tab.get_by_label(text("eepos.password")).fill(EEPOS_PASSWORD)
    button(tab, "eepos.save").click()
    expect(tab.get_by_text(text("eepos.saved", events=0))).to_be_visible()
    # Each student with the Kid it is, and one who is none of the Kids said so, not guessed.
    expect(tab.locator("#source-kids li")).to_have_text([
        text("eepos.found.kid", name="Mia Virtanen", kid="Mia"),
        f"{text('eepos.found.none', name='Olli Virtanen')} {text('eepos.add.as')}"])
    expect(tab.locator("#eepos-signin-list li")).to_have_text([
        f"emo.eepos.fi ({PARENT}): Mia {text('eepos.remove')}"])
    # Without Wilma, Olli is added as a Kid by his first name, and the school lists him at once (#796).
    expect(tab.get_by_label(text("eepos.add.as.name", name="Olli Virtanen"))).to_have_value("Olli")
    button(tab, "eepos.add.as").click()
    expect(tab.locator("#source-kids li")).to_have_text([
        text("eepos.found.kid", name="Mia Virtanen", kid="Mia"),
        text("eepos.found.kid", name="Olli Virtanen", kid="Olli")])
    expect(tab.locator("#eepos-signin-list li")).to_have_text([
        f"emo.eepos.fi ({PARENT}): Mia, Olli {text('eepos.remove')}"])
    expect(skip(tab, "eepos")).to_be_hidden()
    button(tab, "continue").click()
    expect(tab.get_by_text(text("connect.handoff", done=text("source.eepos"),
                                next=text("source.evaka")))).to_be_visible()
    skip(tab, "evaka").click()
    # Gmail comes last (#708).
    connect_gmail_at_last(tab)
    sign_in_to_gmail(tab, TYPED)
    expect(tab.get_by_text(text("gmail.saved"))).to_be_visible()
    for source in ("ai", "myclub", "eepos", "gmail"):
        expect(source_listed(tab, source, "done")).to_be_visible()
    expect(tab.get_by_text(text("connect.done"))).to_be_visible()
    button(tab, "continue").click()

    # Working reads Gmail's senders, then the check page lists what was found.
    expect(heading(tab, "check.title")).to_be_visible()
    expect(tab.get_by_role("checkbox", name=re.compile("^Mia"))).to_be_checked()
    # Without Wilma, no town is saved, so the family ticks the city's school mail itself (#481).
    school = tab.get_by_role("checkbox", name=re.compile(r"^edu\.espoo\.fi"))
    expect(school).not_to_be_checked()
    school.check()
    # #362: Finish says the evening confirmed here, not the one the page loaded with.
    tab.get_by_label(text("check.evening.label")).fill("16:05")
    button(tab, "check.confirm").click()

    expect(heading(tab, "brief.title")).to_be_visible()
    expect(tab.get_by_text(text("brief.made"))).to_be_visible()
    button(tab, "brief.send").click()
    expect(tab.get_by_text(text("brief.send.sent", to=PARENT))).to_be_visible()
    # The evening Brief turns itself on now, and the page says why macOS's dialog opens (#733).
    expect(tab.get_by_text(text("brief.turning-on"))).to_be_visible()
    button(tab, "brief.done").click()

    # Nothing to press: the last step says it's on, and when.
    expect(heading(tab, "finish.title")).to_be_visible()
    expect(tab.get_by_text(text("finish.done"))).to_be_visible()
    expect(tab.get_by_text(text("finish.on", evening="16:05"))).to_be_visible()
    expect(tab.get_by_text(text("finish.closed"))).to_be_visible()
    expect(button(tab, "finish.start")).to_be_hidden()
    expect(button(tab, "finish.again")).to_be_hidden()
    expect(button(tab, "connect.back")).to_be_hidden()


def test_a_family_that_reads_no_mail_skips_gmail_and_setup_finishes_without_it(tab, family):
    # ADR 0032: a Hotmail family, whose Brief comes from Parent Recap's own address.
    hotmail = "parent@hotmail.com"
    in_english_with_the_gateway(tab, brief_to=None)
    # Who gets the Brief is Connect's first step, before any Source and naming none (#708).
    expect(heading(tab, "recipients.title")).to_be_visible()
    expect(tab.get_by_text(text("recipients.explain"))).to_be_visible()
    expect(tab.get_by_text(text("recipients.unread"))).to_be_visible()
    expect(source_listed(tab, "wilma", "to-do")).to_be_hidden()
    expect(tab.get_by_label(text("wilma.username"))).to_be_hidden()
    expect(tab.get_by_label(text("gmail.password"))).to_be_hidden()
    expect(tab.get_by_role("button", name=re.compile(r"^Skip "))).to_have_count(0)
    expect(tab.get_by_text(text("recipients.junk"))).to_be_hidden()
    expect(tab.get_by_text(text("connect.nl"))).to_be_hidden()
    # A page loaded again before they're saved comes back to this step.
    tab.reload()
    expect(heading(tab, "recipients.title")).to_be_visible()
    expect(source_listed(tab, "wilma", "to-do")).to_be_hidden()
    recipient(tab).fill(hotmail)
    expect(tab.get_by_text(text("recipients.junk"))).to_be_visible()

    button(tab, "recipients.save").click()

    expect(tab.get_by_text(text("recipients.to", addresses=hotmail))).to_be_visible()
    expect(heading(tab, "recipients.title")).to_be_hidden()
    expect(source_listed(tab, "wilma", "to-do")).to_be_visible()
    # #1078: under the Source list, how a family in the Netherlands adds its two Sources.
    expect(tab.get_by_text(text("connect.nl"))).to_be_visible()
    without_wilma_in_espoo(tab)
    tab.get_by_label(text("gateway.key"), exact=True).fill(GATEWAY_KEY)
    button(tab, "gateway.save").click()
    expect(source_listed(tab, "ai", "done")).to_be_visible()
    skip(tab, "whatsapp").click()
    tab.get_by_label(text("myclub.add.name")).fill("Mia")
    button(tab, "myclub.add").click()
    expect(tab.get_by_role("radio", name=re.compile("^Mia"))).to_be_checked()
    tab.locator("#myclub-link").fill(MYCLUB_LINK)
    button(tab, "myclub.save").click()
    skip_eepos_and_evaka(tab)
    expect(tab.get_by_text(text("gmail.explain"))).to_be_visible()
    # Loaded again, the page is back at Gmail, the step reached, not at who gets the Brief.
    tab.reload()
    expect(source_listed(tab, "myclub", "done")).to_be_visible()
    expect(heading(tab, "recipients.title")).to_be_hidden()
    # Gmail, last, says what it reads, with Connect and Skip side by side and no App Password.
    expect(tab.get_by_text(text("gmail.explain"))).to_be_visible()
    expect(button(tab, "gmail.connect")).to_be_visible()
    expect(tab.get_by_label(text("gmail.password"))).to_be_hidden()
    expect(tab.get_by_text(text("gmail.open"))).to_be_hidden()
    for language in ("fi", "zh", "en"):
        tab.locator("#language-switch").select_option(language)
        for key, values in (("gmail.connect", {}), ("source.skip", {"source": "Gmail"})):
            expect(tab.get_by_role("button", name=text(key, language=language, **values),
                                   exact=True)).to_be_visible()
    skip(tab, "gmail").click()
    expect(source_listed(tab, "gmail", "skipped")).to_be_visible()
    expect(tab.get_by_text(text("connect.done"))).to_be_visible()
    button(tab, "continue").click()

    # No Gmail, so no senders to tick.
    expect(heading(tab, "check.title")).to_be_visible()
    expect(tab.get_by_text(text("check.senders"), exact=True)).to_be_hidden()
    button(tab, "check.confirm").click()

    expect(tab.get_by_text(text("brief.made"))).to_be_visible()
    button(tab, "brief.send").click()
    expect(tab.get_by_text(text("brief.send.sent", to=hotmail))).to_be_visible()
    expect(tab.get_by_text(text("brief.junk"))).to_be_visible()
    assert [e.to for e in family.sent] == [[hotmail]]
    button(tab, "brief.done").click()

    # The evening Brief turned itself on with the first Brief (#733): nothing to press.
    expect(tab.get_by_text(text("finish.done"))).to_be_visible()
    expect(tab.get_by_text(text("finish.on", evening="21:00"))).to_be_visible()
    assert Config.load(config_file(family)).gmail.username is None


def test_gmail_opened_again_after_it_was_skipped_is_only_read(tab, family):
    in_english_with_the_gateway(tab, "parent@hotmail.com")
    source_listed(tab, "gmail", "to-do").click()
    skip(tab, "gmail").click()
    expect(source_listed(tab, "gmail", "skipped")).to_be_visible()

    source_listed(tab, "gmail", "skipped").click()

    # Who gets the Brief stays as saved, and can be changed from the list.
    expect(tab.get_by_text(text("recipients.to", addresses="parent@hotmail.com"))).to_be_visible()
    connect_gmail_at_last(tab)
    sign_in_to_gmail(tab, TYPED)
    expect(source_listed(tab, "gmail", "done")).to_be_visible()
    cfg = Config.load(config_file(family))
    assert cfg.gmail.username == PARENT
    assert [t.address for t in cfg.email.to] == ["parent@hotmail.com"]


def test_who_gets_the_brief_can_be_changed_from_the_source_list(tab, family):
    in_english_with_the_gateway(tab, "parent@hotmail.com")

    button(tab, "recipients.change").click()

    # Their own step again, with the Source list out of the way.
    expect(source_listed(tab, "wilma", "to-do")).to_be_hidden()
    expect(tab.get_by_label(text("wilma.username"))).to_be_hidden()
    address = recipient(tab)
    expect(address).to_have_value("parent@hotmail.com")
    brief_goes_to(tab, "parent@gmail.com")
    assert [t.address for t in Config.load(config_file(family)).email.to] == ["parent@gmail.com"]
    expect(tab.get_by_label(text("wilma.username"))).to_be_visible()
    # The Brief's own address is the likeliest Gmail to read, suggested only on Gmail's step.
    source_listed(tab, "gmail", "to-do").click()
    connect_gmail_at_last(tab)
    expect(tab.get_by_label(text("gmail.address"))).to_have_value("parent@gmail.com")


def test_after_only_me_on_welcome_who_gets_the_brief_adds_as_many_as_the_gateway_binds(tab, family):
    # #638, #699: Welcome said "Only me", and anyone else's address goes in on Connect's step for
    # who gets the Brief, in rows added one by one.
    in_english_with_the_gateway(tab, brief_to=None)
    rows = tab.locator("#recipients-rows .recipient")
    expect(rows).to_have_count(1)
    expect(button(tab, "recipients.remove")).to_be_hidden()  # at least one

    button(tab, "recipients.add").click()
    button(tab, "recipients.add").click()

    expect(rows).to_have_count(3)
    expect(recipient(tab, 2)).to_be_focused()
    expect(button(tab, "recipients.remove")).to_have_count(3)
    recipient(tab, 0).fill("parent@hotmail.com")
    recipient(tab, 1).fill("partner@gmail.com")
    recipient_language(tab, 1).select_option("fi")
    recipient(tab, 2).fill("grandma@example.fi")
    recipient_language(tab, 2).select_option("zh")
    button(tab, "recipients.save").click()
    expect(tab.get_by_text(text("recipients.to", addresses="parent@hotmail.com, "
                                "partner@gmail.com, grandma@example.fi"))).to_be_visible()
    to = Config.load(config_file(family)).email.to
    assert [(t.address, t.language) for t in to] == [
        ("parent@hotmail.com", None), ("partner@gmail.com", "fi"), ("grandma@example.fi", "zh")]

    # Up to the most the gateway binds a key to (ADR 0033), and no more.
    button(tab, "recipients.change").click()
    for _ in range(3):
        button(tab, "recipients.add").click()
    expect(rows).to_have_count(6)
    expect(button(tab, "recipients.add")).to_be_hidden()
    button(tab, "recipients.remove").last.click()
    expect(button(tab, "recipients.add")).to_be_visible()


def test_a_row_added_by_mistake_may_be_left_empty(tab, family):
    in_english_with_the_gateway(tab, brief_to=None)
    button(tab, "recipients.add").click()

    brief_goes_to(tab, "parent@hotmail.com")

    assert [t.address for t in Config.load(config_file(family)).email.to] == ["parent@hotmail.com"]


def test_welcome_s_partner_is_the_second_row_and_the_first_may_be_removed(tab, family):
    # #699: the setup parent's own address isn't forced in first.
    in_english(tab)
    tab.get_by_role("radio", name=text("welcome.ai.gateway")).check()
    tab.get_by_role("radio", name=text("welcome.partner.add")).check()
    tab.get_by_label(text("welcome.partner.address")).fill("partner@gmail.com")
    tab.get_by_label(text("welcome.partner.language")).select_option("fi")
    button(tab, "continue").click()
    expect(heading(tab, "connect.title")).to_be_visible()
    expect(recipient(tab, 0)).to_have_value("")
    expect(recipient(tab, 1)).to_have_value("partner@gmail.com")
    expect(recipient_language(tab, 1)).to_have_value("fi")

    button(tab, "recipients.remove").first.click()

    expect(tab.locator("#recipients-rows .recipient")).to_have_count(1)
    expect(button(tab, "recipients.remove")).to_be_hidden()
    button(tab, "recipients.save").click()
    expect(tab.get_by_text(text("recipients.to", addresses="partner@gmail.com"))).to_be_visible()
    to = Config.load(config_file(family)).email.to
    assert [(t.address, t.language) for t in to] == [("partner@gmail.com", "fi")]


def asked_and_closed(where, question: str, answer: str, *, system: str = SYSTEM) -> None:
    """A collapsed question at `where`: its question shown, its answer folded away (#823)."""
    expect(where.get_by_text(text(question, system=system), exact=True)).to_be_visible()
    expect(where.get_by_text(text(answer, system=system), exact=True)).to_be_hidden()


def test_welcome_answers_which_browser_and_what_the_partner_s_address_is_for_folded(tab, family):
    # #823: a tester thought the browser's Google account and her second address mattered.
    in_english(tab)
    asked_and_closed(tab.locator("#welcome-form"), "welcome.browser.more", "welcome.browser")
    tab.get_by_role("radio", name=text("welcome.partner.only-me")).check()
    expect(tab.get_by_text(text("welcome.partner.why.more"))).to_be_hidden()  # with the field

    tab.get_by_role("radio", name=text("welcome.partner.add")).check()

    partner = tab.locator("#partner-details")
    asked_and_closed(partner, "welcome.partner.why.more", "welcome.partner.why")
    partner.get_by_text(text("welcome.partner.why.more"), exact=True).click()
    expect(partner.get_by_text(text("welcome.partner.why"), exact=True)).to_be_visible()


def test_recipients_added_in_the_chat_are_rows_the_page_changes(tab, family):
    in_english_with_the_gateway(tab, "parent@hotmail.com")
    # A second and third added in the chat (manage), or by hand.
    saved = yaml.safe_load(config_file(family).read_text())
    saved["email"]["to"] += [{"address": "partner@gmail.com", "language": "fi"},
                             "grandma@example.fi"]
    config_file(family).write_text(yaml.safe_dump(saved, allow_unicode=True, sort_keys=False))
    tab.reload()
    expect(tab.get_by_text(text("recipients.to", addresses="parent@hotmail.com, "
                                "partner@gmail.com, grandma@example.fi"))).to_be_visible()

    button(tab, "recipients.change").click()
    expect(tab.locator("#recipients-rows .recipient")).to_have_count(3)
    recipient(tab, 1).fill("partner@outlook.com")
    button(tab, "recipients.save").click()

    expect(tab.get_by_text(text("recipients.to", addresses="parent@hotmail.com, "
                                "partner@outlook.com, grandma@example.fi"))).to_be_visible()
    to = Config.load(config_file(family)).email.to
    assert [(t.address, t.language) for t in to] == [
        ("parent@hotmail.com", None), ("partner@outlook.com", "fi"), ("grandma@example.fi", None)]


def test_with_the_gateway_as_the_ai_no_key_is_asked_for_sending(tab):
    in_english_with_the_gateway(tab, brief_to=None)

    expect(tab.get_by_text(text("recipients.unread"))).to_be_visible()
    expect(tab.locator("#recipients").get_by_label(text("recipients.key"))).to_be_hidden()
    expect(button(tab, "recipients.save")).to_be_visible()


@pytest.mark.macos
def test_with_codex_parent_recap_gets_a_key_for_sending_and_setup_finishes(tab, family,
                                                                                codex):
    # #565: a Household whose AI is its own Codex, which gets a Gateway Key for sending alone
    # from the gateway (#618).
    hotmail = "parent@hotmail.com"
    # Codex answers doctor's test call, made through the model as the Brief is, as it's asked to.
    brief = family.model_reply
    family.model_reply = lambda prompt: {"ok": True} if '{"ok": true}' in prompt else brief
    in_english(tab)
    tab.get_by_role("radio", name=text("welcome.ai.codex")).check()
    expect(tab.get_by_text(text("ai.codex.ready"))).to_be_visible()
    tab.get_by_role("radio", name=text("welcome.partner.only-me")).check()
    button(tab, "continue").click()
    expect(heading(tab, "connect.title")).to_be_visible()

    expect(tab.get_by_text(text("recipients.unread"))).to_be_visible()
    recipient(tab).fill(hotmail)
    # A key from the team can be pasted in the fold; one the relay doesn't know is said as the
    # gateway AI's field says it, and not kept.
    expect(tab.get_by_text(text("recipients.key.explain"))).to_be_hidden()
    tab.get_by_text(text("recipients.key.have")).click()
    expect(tab.get_by_text(text("recipients.key.explain"))).to_be_visible()
    key = tab.locator("#recipients").get_by_label(text("recipients.key"), exact=True)
    family.relay_answer = (401, {"error": "missing, unknown or revoked Gateway Key"})
    key.fill(GATEWAY_KEY)
    button(tab, "recipients.save").click()
    expect(tab.get_by_text(text("gateway.rejected"))).to_be_visible()
    expect(key).to_have_value("")
    expect(recipient(tab)).to_be_visible()  # still who gets the Brief
    # Without one, saving gets a send-only key from the gateway, which mails a link (ADR 0033).
    family.relay_answer = (200, {"sent": 1, "refused": 0})
    button(tab, "recipients.save").click()
    expect(tab.get_by_text(text("recipients.to", addresses=hotmail))).to_be_visible()
    expect(tab.get_by_text(text("gmail.confirm.sent", addresses=hotmail))).to_be_visible()
    assert family.confirmations == [(hotmail, "en")]
    button(tab, "gmail.confirm.resend").click()
    expect(tab.get_by_text(text("gmail.confirm.resent", addresses=hotmail))).to_be_visible()
    assert family.confirmations == [(hotmail, "en")] * 2
    family.confirm(hotmail)
    without_wilma_in_espoo(tab)
    # Codex's own sign-in, unchanged: it's signed in already, which its step checks at once.
    expect(source_listed(tab, "ai", "done")).to_be_visible()
    skip(tab, "whatsapp").click()
    tab.get_by_label(text("myclub.add.name")).fill("Mia")
    button(tab, "myclub.add").click()
    expect(tab.get_by_role("radio", name=re.compile("^Mia"))).to_be_checked()
    tab.locator("#myclub-link").fill(MYCLUB_LINK)
    button(tab, "myclub.save").click()
    skip_eepos_and_evaka(tab)
    skip(tab, "gmail").click()
    expect(source_listed(tab, "gmail", "skipped")).to_be_visible()
    expect(tab.get_by_text(text("connect.done"))).to_be_visible()
    button(tab, "continue").click()

    expect(heading(tab, "check.title")).to_be_visible()
    button(tab, "check.confirm").click()
    expect(tab.get_by_text(text("brief.made"))).to_be_visible()
    button(tab, "brief.send").click()
    expect(tab.get_by_text(text("brief.send.sent", to=hotmail))).to_be_visible()
    assert [e.to for e in family.sent] == [[hotmail]]
    button(tab, "brief.done").click()

    # The evening Brief turned itself on with the first Brief (#733): nothing to press.
    expect(tab.get_by_text(text("finish.done"))).to_be_visible()
    expect(tab.get_by_text(text("finish.on", evening="21:00"))).to_be_visible()
    cfg = Config.load(config_file(family))
    assert (cfg.llm.backend, cfg.gmail.username) == ("codex", None)
    assert family.secrets[gateway.ACCOUNT] == next(iter(family.made_keys))
    assert family.model.reached and "gateway.parentrecap.com" not in family.model.reached


def test_a_kid_in_two_clubs_gets_a_link_from_each_and_one_can_be_removed(tab, family):
    """MyClub's step opened again: a Kid with a link adds another club's beside it and stays on
    the step for more, and removes one by its place in the list (#810)."""
    swim = "webcal://uimaseura.myclub.fi/ical/mia-swim"
    connect_up_to_myclub(tab)
    tab.get_by_label(text("myclub.add.name")).fill("Mia")
    button(tab, "myclub.add").click()
    tab.locator("#myclub-link").fill(MYCLUB_LINK)
    button(tab, "myclub.save").click()
    expect(tab.get_by_label(text("calendar_link.name"))).to_be_visible()

    source_listed(tab, "myclub", "done").click()
    expect(tab.get_by_role("radio", name=re.compile("^Mia"))).to_be_checked()
    expect(tab.get_by_text(text("myclub.links.item", n=1))).to_be_visible()
    tab.get_by_label(text("myclub.link.another")).fill(swim)
    button(tab, "myclub.save").click()

    expect(tab.get_by_text(text("myclub.saved"))).to_be_visible()
    expect(tab.get_by_text(text("myclub.kid.links", count=2))).to_be_visible()
    expect(tab.get_by_text(text("myclub.links.item", n=2))).to_be_visible()
    assert yaml.safe_load(config_file(family).read_text())["kids"][0]["myclub_ical_url"] \
        == [MYCLUB_LINK, swim]
    tab.get_by_label(text("myclub.link.another")).fill(swim)
    button(tab, "myclub.save").click()
    expect(tab.get_by_text(text("myclub.already-saved"))).to_be_visible()

    tab.get_by_role("button", name=text("myclub.remove")).first.click()

    expect(tab.get_by_text(text("myclub.removed"))).to_be_visible()
    expect(tab.get_by_text(text("myclub.links.item", n=2))).to_be_hidden()
    expect(tab.get_by_text(text("myclub.kid.linked"))).to_be_visible()
    assert yaml.safe_load(config_file(family).read_text())["kids"][0]["myclub_ical_url"] == swim
    tab.locator("#myclub-continue").click()
    expect(tab.get_by_label(text("calendar_link.name"))).to_be_visible()


@pytest.fixture
def team_app(family, monkeypatch):
    """A team app's calendar server for the calendar links' step, beside the rest of the web."""
    from test_setup_calendar_link import TeamApp
    app, web = TeamApp(), ical_feed.requests.get
    monkeypatch.setattr(ical_feed.requests, "get",
                        lambda url, **k: app.get(url, **k) if "nimenhuuto" in url else web(url, **k))
    return app


def test_a_calendar_link_is_saved_under_its_name_for_a_kid_listed_and_removed(tab, family, team_app):
    from test_setup_calendar_link import LINK, TOKEN
    connect_up_to_myclub(tab)
    tab.get_by_label(text("myclub.add.name")).fill("Mia")
    button(tab, "myclub.add").click()
    expect(tab.get_by_text(text("myclub.added"))).to_be_visible()
    skip(tab, "myclub").click()
    expect(tab.get_by_label(text("calendar_link.name"))).to_be_visible()
    assert tab.locator("#calendar-link-url").get_attribute("type") == "password"

    tab.locator("#calendar-link-name").fill("Football")
    tab.locator("#calendar-link-kid").select_option(label="Mia")
    tab.locator("#calendar-link-url").fill(LINK)
    button(tab, "calendar_link.save").click()

    expect(tab.get_by_text(text("calendar_link.saved"))).to_be_visible()
    expect(tab.locator("#calendar-link-list li")).to_have_text([
        f"{text('calendar_link.item.kid', name='Football', kid='Mia')} {text('calendar_link.remove')}"])
    expect(source_listed(tab, "calendar_link", "done")).to_be_visible()
    assert TOKEN not in tab.content()
    assert yaml.safe_load(config_file(family).read_text())["calendar_links"]["links"] == [
        {"name": "Football", "url": LINK, "kid": "Mia"}]
    assert team_app.downloads == [LINK.replace("webcal://", "https://")]

    tab.locator("#calendar-link-list").get_by_role("button", name=text("calendar_link.remove")).click()

    expect(tab.get_by_text(text("calendar_link.removed"))).to_be_visible()
    expect(tab.locator("#calendar-link-list li")).to_have_count(0)
    assert "calendar_links" not in yaml.safe_load(config_file(family).read_text())


# ── Each Recipient's confirmation as it happens (#712): the page asks every few seconds, and
# asking mails nobody.

PARTNER = "partner@example.com"
# The page asks every five seconds: a few rounds of it.
ASKING_MS = 12_000


def bound_key(family, *addresses: str) -> None:
    """A Gateway Key the gateway made on request (ADR 0033), bound to `addresses`, none of whom
    has confirmed yet."""
    key = "sk-bf-made-on-request-712"
    family.made_keys[key] = [{"address": a, "language": "en"} for a in addresses]
    family.secrets[gateway.ACCOUNT] = key


def asked_no_more(tab, family) -> None:
    """The page has stopped asking the gateway who confirmed."""
    asked = len(family.binds)
    tab.wait_for_timeout(ASKING_MS)
    assert len(family.binds) == asked


@pytest.mark.macos
def test_who_gets_the_brief_shows_each_recipient_confirm_by_itself_and_never_holds_setup_back(
        tab, family, codex):  # noqa: F811
    in_english(tab)
    tab.get_by_role("radio", name=text("welcome.ai.codex")).check()
    expect(tab.get_by_text(text("ai.codex.ready"))).to_be_visible()
    tab.get_by_role("radio", name=text("welcome.partner.only-me")).check()
    button(tab, "continue").click()
    expect(heading(tab, "connect.title")).to_be_visible()
    recipient(tab).fill(PARENT)
    button(tab, "recipients.add").click()
    recipient(tab, 1).fill(PARTNER)

    button(tab, "recipients.save").click()

    # Under who gets the Brief, above the Source list (#708).
    waiting = tab.locator("#recipients-confirmed-list li")
    expect(waiting).to_have_text([text("recipients.confirm.waiting", address=PARENT),
                                  text("recipients.confirm.waiting", address=PARTNER)])
    expect(tab.get_by_text(text("recipients.confirm.later"))).to_be_visible()
    # Nothing waits for it: the first Source's step goes on at once, and the list stays current.
    without_wilma_in_espoo(tab)
    expect(source_listed(tab, "wilma", "skipped")).to_be_visible()
    family.confirm(PARTNER)
    expect(waiting).to_have_text([text("recipients.confirm.waiting", address=PARENT),
                                  text("recipients.confirm.done", address=PARTNER)])
    family.confirm(PARENT)
    expect(waiting).to_have_text([text("recipients.confirm.done", address=PARENT),
                                  text("recipients.confirm.done", address=PARTNER)])
    expect(tab.get_by_text(text("gmail.confirm.confirmed"))).to_be_visible()
    expect(tab.get_by_text(text("recipients.confirm.later"))).to_be_hidden()
    # Once everyone has, the page stops asking; asking mailed nobody.
    asked_no_more(tab, family)
    assert family.confirmations == [(PARENT, "en"), (PARTNER, "en")]
    assert all(b["resend"] is False for b in family.binds)


def test_with_the_gateway_as_the_ai_who_gets_the_brief_shows_no_confirmation(tab, family):
    # That the page asks the gateway nothing is test_send_key_on_request.py's.
    in_english_with_the_gateway(tab)
    skip(tab, "wilma").click()

    expect(tab.locator("#recipients-confirmed")).to_be_hidden()
    expect(tab.locator("#recipients-confirm")).to_be_hidden()
    assert family.key_requests == []


def test_the_first_brief_reminds_the_parent_to_confirm_until_they_have(tab, family):
    at_the_first_brief(family)
    bound_key(family, PARENT, PARTNER)
    tab.reload()
    reminder = tab.get_by_text(text("brief.confirm.reminder", to=PARENT))

    # Before "Send it to me" is pressed, and above it.
    expect(reminder).to_be_visible()
    expect(tab.get_by_text(text("brief.made"))).to_be_visible()
    assert tab.locator("#brief-reminder ~ #brief-actions").count() == 1
    tab.locator("#brief-reminder").get_by_role("button", name=text("gmail.confirm.resend")).click()
    expect(tab.get_by_text(text("gmail.confirm.resent", addresses=f"{PARENT}, {PARTNER}"))).to_be_visible()
    family.confirm(PARENT)
    expect(reminder).to_be_hidden()
    button(tab, "brief.send").click()
    expect(tab.get_by_text(text("brief.send.sent", to=PARENT))).to_be_visible()
    # The partner's confirmation doesn't matter here: the page asks no more.
    asked_no_more(tab, family)


def test_a_closed_password_window_leaves_the_evening_brief_on_and_finish_offers_the_wake_up(
        tab, family, health):  # noqa: F811
    # #733: the evening Brief turns itself on once the first Brief is sent, on a Mac with its
    # wake-up through macOS's dialog, which the parent closes.
    family.system = MACOS
    at_the_first_brief(family)
    family.wake.dialog = "cancel"
    tab.reload()
    expect(tab.get_by_text(text("brief.made", system="macos"))).to_be_visible()
    button(tab, "brief.send", system="macos").click()
    expect(tab.get_by_text(text("brief.turning-on", system="macos"))).to_be_visible()
    button(tab, "brief.done", system="macos").click()

    expect(heading(tab, "finish.title")).to_be_visible()
    expect(tab.get_by_text(text("finish.wake.cancelled", system="macos"))).to_be_visible()
    expect(tab.get_by_text(text("finish.on", system="macos", evening="21:00"))).to_be_visible()
    expect(button(tab, "finish.start", system="macos")).to_be_hidden()
    family.wake.dialog = "allow"
    button(tab, "finish.set-wake", system="macos").click()

    expect(tab.locator("#finish-status")).to_have_attribute("data-result", "finish.done")
    expect(button(tab, "finish.set-wake", system="macos")).to_be_hidden()


def test_finish_names_each_recipient_who_won_t_get_tonight_s_brief(tab, family, health):  # noqa: F811
    at_finish(family)
    bound_key(family, PARENT, PARTNER)
    family.confirm(PARENT)
    tab.reload()
    partner = tab.get_by_text(text("finish.unconfirmed", address=PARTNER))

    expect(partner).to_be_visible()
    expect(tab.get_by_text(text("finish.unconfirmed", address=PARENT))).to_be_hidden()
    family.confirm(PARTNER)
    expect(partner).to_be_hidden()
    asked_no_more(tab, family)


def test_finish_names_nobody_while_the_brief_goes_from_the_family_s_gmail(tab, family, health):  # noqa: F811
    # ADR 0034: nobody confirms anything for the Household's own Gmail.
    family.config["email"]["from_gmail"] = True
    at_finish(family)
    family.secrets["gmail-imap-parent@example.com"] = "abcdefghijklmnop"
    bound_key(family, PARENT, PARTNER)
    tab.reload()

    expect(tab.get_by_text(text("finish.sending.current.gmail", address=PARENT))).to_be_visible()
    expect(tab.locator("#finish-unconfirmed")).to_be_hidden()
    # Back on the gateway, the partner who hasn't confirmed is named, by itself.
    button(tab, "finish.sending.off").click()
    expect(tab.get_by_text(text("finish.unconfirmed", address=PARTNER))).to_be_visible()


def test_loading_the_page_logs_no_error_in_the_console(tab):
    # Such as a refused /favicon.ico, which the browser asks for at the root, outside the code.
    errors: list[str] = []
    tab.on("console", lambda message: message.type == "error" and errors.append(message.text))
    tab.reload()
    expect(tab.get_by_role("radio", name="English")).to_be_visible()
    tab.wait_for_load_state("networkidle")
    assert not errors


def test_the_steps_are_in_the_order_the_server_sends_them(tab, monkeypatch):
    offered = setup_connect.sources()
    reordered = [offered[0], "myclub", *[s for s in offered[1:] if s != "myclub"]]
    assert reordered != offered
    monkeypatch.setattr(setup_connect, "sources", lambda: reordered)
    tab.reload()

    in_english_with_the_gateway(tab)

    expect(tab.locator("#sources li button > span:first-child")).to_have_text(
        [text(f"source.{s}") for s in reordered])
    without_wilma_in_espoo(tab)
    # Without Wilma, MyClub's step is next, not the AI sign-in.
    expect(tab.get_by_label(text("myclub.add.name"))).to_be_visible()
    expect(skip(tab, "myclub")).to_be_visible()
    expect(tab.get_by_label(text("gateway.key"), exact=True)).to_be_hidden()


def test_a_skipped_source_is_listed_as_skipped_and_can_be_opened_again(tab):
    connect_up_to_myclub(tab)

    skip(tab, "myclub").click()

    expect(source_listed(tab, "myclub", "skipped")).to_be_visible()
    expect(tab.get_by_label(text("myclub.add.name"))).to_be_hidden()
    skip_eepos_and_evaka(tab)
    skip(tab, "gmail").click()
    expect(tab.get_by_text(text("connect.done"))).to_be_visible()
    expect(button(tab, "continue")).to_be_enabled()

    source_listed(tab, "myclub", "skipped").click()

    expect(source_listed(tab, "myclub", "to-do")).to_be_visible()
    expect(tab.get_by_label(text("myclub.add.name"))).to_be_visible()
    expect(skip(tab, "myclub")).to_be_visible()
    expect(tab.get_by_text(text("connect.done"))).to_be_hidden()


def test_evaka_s_city_is_picked_from_the_list_and_a_city_added_is_removed_again(tab, family):
    connect_up_to_myclub(tab)
    skip(tab, "myclub").click()
    skip_calendar_links(tab)
    skip(tab, "eepos").click()
    city = tab.get_by_label(text("evaka.city"), exact=True)
    expect(city).to_be_visible()
    # Another city is given by its eVaka's address, in a field of its own.
    expect(tab.get_by_label(text("evaka.host"))).to_be_hidden()
    city.select_option(label=text("evaka.city.other"))
    expect(tab.get_by_label(text("evaka.host"))).to_be_visible()
    city.select_option(label="Espoo")
    expect(tab.get_by_label(text("evaka.host"))).to_be_hidden()
    tab.get_by_label(text("evaka.username")).fill(PARENT)
    tab.get_by_label(text("evaka.password")).fill(EVAKA_PASSWORD)

    button(tab, "evaka.save").click()

    expect(tab.locator("#source-kids li")).to_have_text([
        f"{text('evaka.found.none', name='Leo Virtanen')} {text('evaka.add.as')}"])
    expect(tab.locator("#evaka-signin-list li")).to_have_text([f"Espoo ({PARENT}) {text('evaka.remove')}"])
    # Without Wilma or a Kid from MyClub, a Kid is added by name too (#796).
    tab.get_by_role("textbox", name=text("evaka.add.name")).fill("Leo")
    button(tab, "evaka.add").click()
    expect(tab.get_by_text(text("evaka.added"))).to_be_visible()
    tab.get_by_role("textbox", name=text("evaka.add.name")).fill("leo")
    button(tab, "evaka.add").click()
    expect(tab.get_by_text(text("evaka.kid-exists"))).to_be_visible()
    assert [k["name"] for k in yaml.safe_load(config_file(family).read_text())["kids"]] == ["Leo"]
    expect(source_listed(tab, "evaka", "done")).to_be_visible()
    assert family.secrets[evaka.secret_name("espoo", PARENT)] == EVAKA_PASSWORD

    button(tab, "evaka.remove").click()

    expect(tab.get_by_text(text("evaka.removed"))).to_be_visible()
    expect(tab.locator("#evaka-signins")).to_be_hidden()
    expect(source_listed(tab, "evaka", "to-do")).to_be_visible()
    expect(skip(tab, "evaka")).to_be_visible()
    assert evaka.secret_name("espoo", PARENT) not in family.secrets


def test_myclub_s_link_is_shown_on_its_own_page_in_each_language_and_at_phone_width(tab):
    connect_up_to_myclub(tab)

    for language in ("en", "fi", "zh"):
        tab.locator("#language-switch").select_option(language)
        where = tab.locator("#source-myclub summary")
        expect(where).to_have_text(text("myclub.where", language=language))
        if not tab.locator("#source-myclub details").evaluate("d => d.open"):
            where.click()
        picture = tab.get_by_role("img", name=text("myclub.picture.alt", language=language))
        expect(picture).to_be_visible()
        assert picture.evaluate("img => img.complete && img.naturalWidth") > 0  # served, decoded
        expect(tab.locator("#source-myclub details ol li")).to_have_text(
            [text(f"myclub.picture.{s}", language=language) for s in MYCLUB_STEPS])
        for note in ("sign-in", "language", "one-link"):
            expect(tab.get_by_text(text(f"myclub.picture.{note}", language=language))).to_be_visible()

    # On a phone the picture shrinks to the screen.
    tab.set_viewport_size({"width": 375, "height": 812})
    picture = tab.locator("#source-myclub .screenshot img").bounding_box()
    assert picture["x"] >= 0 and picture["x"] + picture["width"] <= 375
    assert tab.evaluate("document.documentElement.scrollWidth") <= 375


def test_the_check_page_links_back_to_connect_s_list_while_a_source_is_skipped(tab):
    connect_up_to_myclub(tab)
    skip(tab, "myclub").click()
    skip_eepos_and_evaka(tab)
    skip(tab, "gmail").click()
    button(tab, "continue").click()
    expect(heading(tab, "check.title")).to_be_visible()

    button(tab, "connect.back").click()

    expect(heading(tab, "connect.title")).to_be_visible()
    expect(source_listed(tab, "myclub", "skipped")).to_be_visible()


def test_each_source_a_family_can_do_without_offers_skip_beside_its_main_button(tab):
    # #491: Wilma, WhatsApp, MyClub, Eepos, eVaka and Gmail each say "Skip <Source> for now" beside the step's
    # main button. Who gets the Brief, Connect's first step (#708), and the AI sign-in can't be
    # skipped.
    in_english_with_the_gateway(tab, brief_to=None)
    expect(recipient(tab)).to_be_visible()
    expect(tab.get_by_role("button", name=re.compile(r"^Skip "))).to_have_count(0)
    brief_goes_to(tab)
    actions = tab.locator("#wilma-form .actions")
    expect(actions.get_by_role("button", name=text("wilma.sign-in"))).to_be_visible()
    expect(actions.get_by_role("button", name=text("source.skip", source="Wilma"))).to_be_visible()

    skip(tab, "wilma").click()

    expect(source_listed(tab, "wilma", "skipped")).to_be_visible()
    expect(tab.get_by_label(text("gateway.key"), exact=True)).to_be_visible()
    expect(tab.get_by_role("button", name=re.compile(r"^Skip "))).to_have_count(0)
    tab.get_by_label(text("gateway.key"), exact=True).fill(GATEWAY_KEY)
    button(tab, "gateway.save").click()
    expect(source_listed(tab, "ai", "done")).to_be_visible()
    # Without the WhatsApp library installed here, the step says so beside its Skip.
    expect(tab.get_by_text(text("whatsapp.no-library"))).to_be_visible()
    skip(tab, "whatsapp").click()
    expect(source_listed(tab, "whatsapp", "skipped")).to_be_visible()
    # Without Wilma's Kids, MyClub first asks for them, with Skip beside Add the Kid.
    kid_form = tab.locator("#myclub-kid-form .actions")
    expect(kid_form.get_by_role("button", name=text("myclub.add"))).to_be_visible()
    expect(kid_form.get_by_role("button", name=text("source.skip", source="MyClub"))).to_be_visible()
    expect(tab.get_by_role("button", name=re.compile(r"^Skip "))).to_have_count(1)
    skip(tab, "myclub").click()
    actions = tab.locator("#calendar-link-form .actions")
    expect(actions.get_by_role("button", name=text("calendar_link.save"))).to_be_visible()
    expect(actions.get_by_role("button", name=text("source.skip", source=text("source.calendar_link")))
           ).to_be_visible()
    expect(tab.get_by_role("button", name=re.compile(r"^Skip "))).to_have_count(1)
    skip(tab, "calendar_link").click()
    for name in ("eepos", "evaka"):  # #791
        actions = tab.locator(f"#{name}-form .actions")
        expect(actions.get_by_role("button", name=text(f"{name}.save"))).to_be_visible()
        expect(actions.get_by_role("button", name=text("source.skip", source=text(f"source.{name}")))
               ).to_be_visible()
        expect(tab.get_by_role("button", name=re.compile(r"^Skip "))).to_have_count(1)
        skip(tab, name).click()
    # Gmail's Connect and Skip side by side, the same kind of button (#708).
    actions = tab.locator("#source-gmail > .actions")
    connect = actions.get_by_role("button", name=text("gmail.connect"))
    skip_gmail = actions.get_by_role("button", name=text("source.skip", source="Gmail"))
    expect(connect).to_be_visible()
    expect(skip_gmail).to_be_visible()
    assert connect.get_attribute("class") == skip_gmail.get_attribute("class")
    expect(tab.get_by_role("button", name=re.compile(r"^Skip "))).to_have_count(1)
    connect.click()
    expect(button(tab, "gmail.save")).to_be_visible()
    # Then the Skip is beside Save, and no longer above the form (#808).
    expect(skip_gmail).to_be_hidden()
    form = tab.locator("#gmail-form .actions")
    expect(form.get_by_role("button", name=text("source.skip", source="Gmail"))).to_be_visible()
    expect(tab.get_by_role("button", name=re.compile(r"^Skip "))).to_have_count(1)
    sign_in_to_gmail(tab, TYPED)
    expect(source_listed(tab, "gmail", "done")).to_be_visible()
    expect(tab.get_by_role("button", name=re.compile(r"^Skip "))).to_have_count(0)


def sign_in_to_wilma(tab, town: str, entry: str, username: str, password: str) -> None:
    """Wilma's step: the town's Wilma picked from the list, then the guardian's login."""
    search = tab.get_by_label(text("wilma.search"))
    expect(search).to_be_enabled()  # once the town list is ready
    search.fill(town)
    tab.get_by_role("radio", name=re.compile(f"^{entry}")).check()
    tab.get_by_label(text("wilma.username")).fill(username)
    tab.get_by_label(text("wilma.password")).fill(password)
    button(tab, "wilma.sign-in").click()


def test_a_family_adds_a_second_wilma_and_removes_it(tab, family, wilma_cli):  # noqa: F811
    # #647: Kids at schools in two towns, each on its town's Wilma.
    espoo, helsinki = "https://espoo.inschool.fi", "https://helsinki.inschool.fi"
    wilma_cli.accounts = {f"{espoo}|mia.parent": "Salasana-1", f"{helsinki}|leo.parent": "Salasana-2"}
    wilma_cli.students_of = {f"{espoo}|mia.parent": [{"studentNumber": "1001", "name": "Mia Virtanen"}],
                             f"{helsinki}|leo.parent": [{"studentNumber": "2001", "name": "Leo Virtanen"}]}
    wilma_cli.install()
    in_english_with_the_gateway(tab)
    signins = tab.locator("#wilma-signin-list li")
    sign_in_to_wilma(tab, "Espoo", "Espoon kaupunki", "mia.parent", "Salasana-1")
    expect(source_listed(tab, "wilma", "done")).to_be_visible()

    # Opened again from the list, the step lists the Wilma with its Kids, and offers another.
    source_listed(tab, "wilma", "done").click()
    expect(signins).to_have_count(1)
    expect(signins.first).to_contain_text("mia.parent")
    expect(signins.first).to_contain_text("Mia Virtanen")
    expect(button(tab, "wilma.sign-in")).to_be_hidden()
    expect(button(tab, "wilma.remove")).to_have_count(0)  # the only one is skipped, not removed
    button(tab, "wilma.add").click()
    sign_in_to_wilma(tab, "Helsinki", "Helsingin kaupunki", "leo.parent", "Salasana-2")
    expect(tab.get_by_text(text("wilma.signed-in"))).to_be_visible()
    assert [k.name for k in Config.load(config_file(family)).kids] == ["Mia Virtanen", "Leo Virtanen"]

    source_listed(tab, "wilma", "done").click()
    expect(signins).to_have_count(2)
    signins.filter(has_text="leo.parent").get_by_role("button", name=text("wilma.remove")).click()

    expect(tab.get_by_text(text("wilma.removed"))).to_be_visible()
    expect(signins).to_have_count(1)
    expect(signins.first).to_contain_text("mia.parent")
    assert [k.name for k in Config.load(config_file(family)).kids] == ["Mia Virtanen"]


def test_a_wilma_kept_from_before_while_wilma_is_to_do_goes_on_to_check(tab, family, wilma_cli):  # noqa: F811
    # #1023: with a Wilma signed in to and Wilma to do, the step showed the Wilma and "Add
    # another Wilma" only, with no way on.
    espoo = "https://espoo.inschool.fi"
    wilma_cli.accounts = {f"{espoo}|mia.parent": "Salasana-1"}
    wilma_cli.students_of = {f"{espoo}|mia.parent": [{"studentNumber": "1001", "name": "Mia Virtanen"}]}
    wilma_cli.install()
    in_english_with_the_gateway(tab)
    sign_in_to_wilma(tab, "Espoo", "Espoon kaupunki", "mia.parent", "Salasana-1")
    expect(source_listed(tab, "wilma", "done")).to_be_visible()
    tab.get_by_label(text("gateway.key"), exact=True).fill(GATEWAY_KEY)
    button(tab, "gateway.save").click()
    expect(source_listed(tab, "ai", "done")).to_be_visible()
    for name in ("whatsapp", "myclub", "calendar_link", "eepos", "evaka", "gmail"):
        skip(tab, name).click()
        expect(source_listed(tab, name, "skipped")).to_be_visible()
    to_do_again(family, "wilma")

    tab.reload()

    expect(source_listed(tab, "wilma", "to-do")).to_be_visible()
    expect(tab.locator("#wilma-signin-list li")).to_have_count(1)
    expect(button(tab, "wilma.sign-in")).to_be_hidden()
    expect(tab.get_by_text(text("connect.done"))).to_be_hidden()
    button(tab, "continue").click()
    expect(source_listed(tab, "wilma", "done")).to_be_visible()
    expect(tab.get_by_text(text("connect.done"))).to_be_visible()
    button(tab, "continue").click()
    expect(heading(tab, "check.title")).to_be_visible()
    assert json.loads(progress_file(family).read_text())["sources"]["wilma"] == "done"
    assert Config.load(config_file(family)).wilma.enabled is True


@pytest.mark.parametrize("name", ["eepos", "evaka"])
def test_an_eepos_or_evaka_sign_in_kept_while_its_step_is_to_do_goes_on_with_continue(tab, family,
                                                                                    name):
    # #1023, for the other Sources whose step lists sign-ins: Continue, not Skip, which would
    # remove the sign-ins kept.
    connect_up_to_myclub(tab)
    skip(tab, "myclub").click()
    skip_calendar_links(tab)
    if name == "eepos":
        type_the_eepos_sign_in(tab)
    else:
        skip(tab, "eepos").click()
        tab.get_by_label(text("evaka.city"), exact=True).select_option(label="Espoo")
        tab.get_by_label(text("evaka.username")).fill(PARENT)
        tab.get_by_label(text("evaka.password")).fill(EVAKA_PASSWORD)
        button(tab, "evaka.save").click()
    expect(tab.locator(f"#{name}-signin-list li")).to_have_count(1)
    expect(source_listed(tab, name, "done")).to_be_visible()
    to_do_again(family, name)

    tab.reload()

    expect(source_listed(tab, name, "to-do")).to_be_visible()
    expect(tab.locator(f"#{name}-signin-list li")).to_have_count(1)
    expect(skip(tab, name)).to_be_hidden()
    button(tab, "continue").click()
    expect(source_listed(tab, name, "done")).to_be_visible()
    if name == "eepos":
        expect(tab.get_by_label(text("evaka.city"), exact=True)).to_be_visible()
    else:
        expect(tab.get_by_text(text("gmail.explain"))).to_be_visible()


def test_skipping_wilma_with_a_town_picked_saves_no_city(tab, family):
    in_english_with_the_gateway(tab)

    without_wilma_in_espoo(tab)

    expect(tab.get_by_label(text("gateway.key"), exact=True)).to_be_visible()
    progress = json.loads(progress_file(family).read_text())
    assert progress["sources"]["wilma"] == "skipped"
    cfg = Config.load(config_file(family))
    assert cfg.city is None and not cfg.wilma.enabled


def test_the_app_passwords_button_asks_for_the_gmail_address_first(tab, family):
    # #501: the page opens in the family's Gmail, so the address comes before the button.
    in_english_with_the_gateway(tab)
    source_listed(tab, "gmail", "to-do").click()
    connect_gmail_at_last(tab)
    address = tab.get_by_label(text("gmail.address"))
    expect(tab.get_by_text(text("gmail.account"))).to_be_visible()
    # #528: where the first outside tester got stuck, said before the parent goes to Google, in
    # a fold that is open at first (#1078), so the 2-Step Verification button shows.
    expect(tab.get_by_text(text("gmail.before"))).to_be_visible()
    expect(tab.get_by_text(text("gmail.before.reset"))).to_be_visible()
    tab.get_by_text(text("gmail.before")).click()
    expect(tab.get_by_text(text("gmail.before.reset"))).to_be_hidden()
    address.fill("")

    button(tab, "gmail.open").click()

    expect(tab.get_by_text(text("gmail.no-address"))).to_be_visible()
    expect(address).to_have_attribute("aria-invalid", "")
    expect(address).to_be_focused()
    assert family.desktop.opened == []

    address.fill(PARENT)
    button(tab, "gmail.open").click()

    wait_for(lambda: family.desktop.opened == [
        "https://myaccount.google.com/apppasswords?authuser=parent%40example.com"])
    expect(address).not_to_have_attribute("aria-invalid", "")
    expect(tab.get_by_text(text("gmail.no-address"))).to_be_hidden()


def test_an_app_password_gmail_rejects_shows_why_and_the_way_to_fix_it(tab):
    in_english_with_the_gateway(tab)
    without_wilma_in_espoo(tab)
    source_listed(tab, "gmail", "to-do").click()
    connect_gmail_at_last(tab)

    sign_in_to_gmail(tab, "zyxw vuts rqpo nmlk")  # an App Password, but not this address's

    expect(tab.get_by_text(text("gmail.rejected"))).to_be_visible()
    # #491: right under the field Gmail turned down, in red, and the field marked.
    status = tab.locator("#gmail-form .slot > #source-status")
    expect(status).to_have_class(re.compile(r"\bfail\b"))
    expect(status).to_have_attribute("role", "alert")
    expect(tab.get_by_label(text("gmail.password"))).to_have_attribute("aria-invalid", "")
    expect(tab.locator("#gmail-form").get_by_role(
        "button", name=text("gmail.two-step"), exact=True)).to_be_visible()
    # Gmail can be skipped, for a family whose school mail doesn't come there (ADR 0032).
    expect(skip(tab, "gmail")).to_be_visible()
    expect(source_listed(tab, "gmail", "to-do")).to_be_visible()
    expect(button(tab, "gmail.save")).to_be_enabled()
    expect(tab.get_by_label(text("gmail.password"))).to_have_value("")


def test_the_google_password_opens_the_fold_with_the_2_step_verification_button(tab, family):
    # #802: a tester whose account couldn't make App Passwords typed their Google password, and
    # never found the 2-Step Verification button in the closed fold.
    in_english_with_the_gateway(tab)
    without_wilma_in_espoo(tab)
    source_listed(tab, "gmail", "to-do").click()
    connect_gmail_at_last(tab)
    fold = tab.locator("#gmail-unavailable")
    two_step = fold.get_by_role("button", name=text("gmail.two-step"), exact=True)
    expect(two_step).to_be_hidden()

    sign_in_to_gmail(tab, "MyGooglePassword1")

    expect(tab.get_by_text(text("gmail.not-an-app-password"))).to_be_visible()
    expect(fold).to_have_attribute("open", "")
    expect(tab.get_by_text(text("gmail.unavailable.two-step"))).to_be_visible()
    expect(two_step).to_be_visible()
    # #808: the way out is beside Save, near the message, the only Skip shown.
    gmail_skip_beside_save(tab)

    two_step.click()

    wait_for(lambda: family.desktop.opened == [setup_gmail.TWO_STEP_URL])

    skip(tab, "gmail").click()

    expect(source_listed(tab, "gmail", "skipped")).to_be_visible()
    assert json.loads(progress_file(family).read_text())["sources"]["gmail"] == "skipped"


def test_the_gmail_step_shows_the_2_step_verification_button_beside_its_precondition(tab, family):
    # #1078: a parent whose 2-Step Verification is off can turn it on before Google's App
    # Passwords page turns them away, with no fold to open first.
    in_english_with_the_gateway(tab)
    without_wilma_in_espoo(tab)
    source_listed(tab, "gmail", "to-do").click()
    connect_gmail_at_last(tab)
    precondition = tab.locator("#gmail-before li").filter(
        has_text=text("gmail.before.two-step"))
    two_step = precondition.get_by_role("button", name=text("gmail.two-step"), exact=True)
    expect(two_step).to_be_visible()
    # The fold Google's own error points to keeps its button, still closed.
    expect(tab.locator("#gmail-unavailable").get_by_role(
        "button", name=text("gmail.two-step"), exact=True)).to_be_hidden()

    two_step.click()

    wait_for(lambda: family.desktop.opened == [setup_gmail.TWO_STEP_URL])


def test_each_language_is_offered_by_its_own_name_and_the_list_follows_a_switch(tab):
    for name in ("Suomi", "English", "中文"):
        expect(tab.get_by_role("radio", name=name, exact=True)).to_be_visible()
    in_english_with_the_gateway(tab)
    expect(source_listed(tab, "wilma", "to-do")).to_be_visible()

    tab.locator("#language-switch").select_option("fi")

    expect(source_listed(tab, "wilma", "to-do", language="fi")).to_be_visible()
    expect(source_listed(tab, "wilma", "to-do")).to_be_hidden()


def test_the_town_box_says_why_it_waits_right_under_it_while_the_wilma_cli_installs(
        tab, monkeypatch):
    go = threading.Event()
    run = subprocess.run  # the fake wilma CLI's

    def held(cmd: list[str], *a: Any, **k: Any) -> Any:
        if fake_node.is_npm(cmd):
            assert go.wait(SLOW_MS / 1000)
        return run(cmd, *a, **k)
    monkeypatch.setattr(subprocess, "run", held)
    town = tab.get_by_label(text("wilma.search"))
    wait = tab.locator("#wilma-search-wait")
    try:
        in_english_with_the_gateway(tab)
        expect(town).to_be_disabled()
        expect(wait).to_have_text(text("wilma.ready.installing"))
        expect(wait).to_have_class(re.compile(r"\bbusy\b"))
        # Said once, under the box: nothing else says it meanwhile.
        expect(tab.locator("#source-status")).to_be_hidden()
        # A town picked too early is said right under the box.
        button(tab, "wilma.sign-in").click()
        expect(tab.locator("#wilma-town-slot #source-message")).to_be_hidden()  # fields first
        tab.get_by_label(text("wilma.username")).fill("parent")
        tab.get_by_label(text("wilma.password")).fill("secret")
        button(tab, "wilma.sign-in").click()
        expect(tab.locator("#wilma-town-slot #source-message")).to_have_text(text("wilma.pick-town"))
    finally:
        go.set()
    expect(town).to_be_enabled()
    expect(wait).to_be_hidden()


def test_a_wilma_program_that_doesn_t_install_offers_to_skip_wilma_and_go_on(
        tab, wilma_cli):  # noqa: F811
    # #491: a macOS tester got stuck here. The box under the town says so, in red, with Skip and
    # Try again, in place of the sign-in that can't work, and Skip moves Connect on.
    wilma_cli.npm_works = False

    in_english_with_the_gateway(tab)

    status = tab.locator("#wilma-town-slot > #source-status")
    expect(status).to_be_visible()
    expect(status).to_have_class(re.compile(r"\bfail\b"))
    expect(status.locator("#source-message")).to_have_text(text("wilma.ready.install-failed"))
    expect(tab.locator("#wilma-search-wait")).to_be_hidden()
    expect(tab.get_by_label(text("wilma.search"))).to_be_disabled()
    expect(tab.get_by_label(text("wilma.username"))).to_be_hidden()
    expect(status.get_by_role("button", name=text("wilma.again"))).to_be_visible()
    skip_wilma = status.get_by_role("button", name=text("source.skip", source="Wilma"))
    expect(skip_wilma).to_be_visible()

    skip_wilma.click()

    expect(source_listed(tab, "wilma", "skipped")).to_be_visible()
    expect(tab.get_by_label(text("gateway.key"), exact=True)).to_be_visible()
    expect(status).to_be_hidden()


def test_a_wilma_cli_that_doesn_t_install_shows_why_under_the_message(tab, wilma_cli):  # noqa: F811
    wilma_cli.npm_works = False

    in_english_with_the_gateway(tab)

    # In a small block of its own under the message, as npm said it, for a photo to carry, folded
    # as the details for the Parent Recap team.
    message = tab.locator("#source-message")
    reason = tab.locator("#source-reason")
    expect(message).to_have_text(text("wilma.ready.install-failed"))
    expect(reason).to_be_hidden()
    tab.locator("#source-status").get_by_text(text("fail.details")).click()
    expect(reason).to_have_text("npm ended with exit code 1:\nnpm error code E404")
    expect(reason).to_have_css("white-space", "pre-wrap")
    assert "mono" in reason.evaluate("e => getComputedStyle(e).fontFamily").lower()

    # Trying again shows only the new reason, and none once it installs.
    wilma_cli.npm_works = True
    wilma_cli.npm = timed_out
    button(tab, "wilma.again").click()
    expect(reason).to_have_text(
        f"npm didn't finish within {setup_wilma.INSTALL_SECONDS} seconds.")
    wilma_cli.npm = None
    button(tab, "wilma.again").click()
    expect(tab.get_by_label(text("wilma.search"))).to_be_enabled()
    expect(reason).to_be_hidden()
    expect(reason).to_have_text("")


@pytest.mark.parametrize("on", ["macos", "windows"])
def test_the_wilma_step_offers_the_passwords_app_only_on_a_mac(tab, on):
    as_on(tab, on)
    in_english_with_the_gateway(tab)

    expect(tab.get_by_label(text("wilma.username"))).to_be_visible()
    tab.get_by_text(text("wilma.more", system=on)).click()  # folded under the step
    passwords = button(tab, "wilma.passwords", system=on)
    if on == "macos":
        expect(passwords).to_be_visible()
    else:
        expect(passwords).to_be_hidden()


@pytest.mark.parametrize("on", ["macos", "windows"])
def test_a_page_whose_window_was_closed_says_so_without_a_click(tab, page, on):  # noqa: F811
    """#601: the family is reading Welcome, its AI ready, so the page sends nothing, when its
    Terminal or PowerShell window is closed. The page says so on its own, and offers nothing that
    can't work any more."""
    as_on(tab, on)
    in_english(tab)
    gateway_ai = tab.get_by_role("radio", name=text("welcome.ai.gateway"))
    gateway_ai.check()
    expect(tab.get_by_text(text("ai.gateway.ready"))).to_be_visible()
    page.stop()

    expect(tab.get_by_text(text("error.closed", system=on))).to_be_visible()
    expect(button(tab, "continue")).to_be_disabled()
    expect(gateway_ai).to_be_disabled()


def test_on_windows_the_page_offers_only_the_server_s_ais_in_windows_words_without_a_chat(tab):
    as_on(tab, "windows", lambda state: {**state, "ais": ["claude", "gateway"]})
    in_english(tab)

    expect(tab.get_by_text(text("welcome.intro", system="windows"))).to_be_visible()
    def choice(name: str):
        return tab.get_by_role("radio", name=text(f"welcome.ai.{name}", system="windows"))
    choice("claude").check()
    expect(choice("gateway")).to_be_visible()
    expect(choice("codex")).to_be_hidden()
    # The chat skills set up a Mac.
    expect(button(tab, "chat.continue", system="windows")).to_be_hidden()


@pytest.mark.macos
def test_continue_in_the_chat_is_offered_once_a_language_is_picked_but_not_for_the_gateway(tab):
    expect(button(tab, "chat.continue")).to_be_hidden()
    in_english(tab)

    tab.get_by_role("radio", name=text("welcome.ai.claude")).check()
    expect(button(tab, "chat.continue")).to_be_visible()
    tab.get_by_role("radio", name=text("welcome.ai.gateway")).check()
    expect(button(tab, "chat.continue")).to_be_hidden()


@pytest.mark.parametrize("on", ["macos", "windows"])
@pytest.mark.parametrize("name", ["claude", "codex"])
def test_welcome_offers_to_check_again_only_while_it_can_t_go_on(tab, ai, on, name):
    as_on(tab, on)
    in_english(tab)
    again = button(tab, "welcome.ai.again", system=on)
    go_on = button(tab, "continue", system=on)

    def picked_shows(result: str, command: str) -> None:
        tab.get_by_role("radio", name=text(f"welcome.ai.{name}", system=on)).check()
        expect(tab.locator("#ai-message")).to_have_text(
            text(f"ai.{name}.{result}", system=on, command=command))
        if on == "windows" or name == "codex":
            expect(again).to_be_hidden()
            expect(go_on).to_be_enabled()
        else:
            expect(again).to_be_visible()
            expect(go_on).to_be_disabled()

    # Not installed: where the AI's own step installs it (Codex on both systems, Claude Code on
    # Windows), Welcome goes on; on a Mac the family installs Claude Code first.
    # A Mac's server names the native installer's `claude` in full (#1076); Windows installs it.
    picked_shows("not-installed", "claude" if SYSTEM == "windows" else "~/.local/bin/claude")
    tab.get_by_role("radio", name=text("welcome.ai.gateway", system=on)).check()
    expect(tab.get_by_text(text("ai.gateway.ready", system=on))).to_be_visible()
    expect(again).to_be_hidden()
    expect(go_on).to_be_enabled()
    # Signed out: the same AIs' own steps sign in, Codex's with `codex login` on a Mac as on
    # Windows (#707); on a Mac Claude Code's sign-in needs it installed from Terminal (#475).
    tab.route(re.compile(r"/api/ai$"), lambda route: route.fulfill(
        json={"result": "signed-out", "sign_in": "~/'My Tools/claude'"}))
    picked_shows("signed-out", "~/'My Tools/claude'")


@pytest.mark.macos
def test_with_the_claude_app_welcome_says_claude_code_is_another_program_and_keeps_the_line(
        tab, harness, ai, monkeypatch):
    # #1059: the Claude app isn't Claude Code, and a parent who sees it in the Dock is told so.
    in_english(tab)
    claude = tab.get_by_role("radio", name=text("welcome.ai.claude"))
    claude.check()
    expect(tab.locator("#ai-message")).to_have_text(
        text("ai.claude.not-installed", command="~/.local/bin/claude"))
    tab.get_by_role("radio", name=text("welcome.ai.gateway")).check()

    monkeypatch.setattr(claude_backend, "DESKTOP_APPS", ("~/Applications/Claude.app",))
    (harness.home / "Applications" / "Claude.app").mkdir(parents=True)
    claude.check()

    expect(tab.locator("#ai-message")).to_have_text(
        text("ai.claude.not-installed.app", command="~/.local/bin/claude"))
    expect(tab.locator("#ai-install-line")).to_have_text(
        "curl -fsSL https://claude.ai/install.sh | bash")
    expect(button(tab, "continue")).to_be_disabled()


@pytest.mark.parametrize("on", ["macos", "windows"])
def test_chatgpt_s_step_installs_codex_and_offers_the_button_again_when_that_fails(
        tab, family, ai, on):
    """Install Codex on a Mac as on Windows (#473); OpenAI's installer itself isn't run here, the
    server's answers are played."""
    at_the_ai_step(tab, family, "codex", on)
    expect(tab.get_by_text(text("codex.not-installed", system=on))).to_be_visible()
    install = button(tab, "codex.install", system=on)
    expect(install).to_be_visible()
    expect(tab.locator("#codex-download")).to_have_count(0)  # the ChatGPT app's download, before
    tab.route(re.compile(r"/api/codex/install$"), lambda route: route.fulfill(json={"result": "installing"}))
    tab.route(re.compile(r"/api/codex$"), lambda route: route.fulfill(json={"result": "install-failed"}))

    with tab.expect_request(lambda r: r.method == "POST" and r.url.endswith("api/codex/install")):
        install.click()

    expect(tab.get_by_text(text("codex.installing", system=on))).to_be_visible()
    expect(install).to_be_hidden()
    # The next check says the install failed: the page says so and offers the button again.
    expect(tab.get_by_text(text("codex.install-failed", system=on))).to_be_visible()
    expect(install).to_be_visible()


def test_while_codex_installs_its_step_shows_a_bar_and_the_time_so_far_in_each_language(
        tab, family, ai):
    """A slow install shows how far it has got (#709): a moving bar until the installer prints a
    share, the time so far, and past the usual time that it's still working. The server's answers
    are played, each until the test moves on."""
    at_the_ai_step(tab, family, "codex", SYSTEM)
    started = {"result": "installing", "seconds": 0, "usual": 120, "limit": 600}
    answer = {"out": started}
    tab.route(re.compile(r"/api/codex/install$"), lambda route: route.fulfill(json=answer["out"]))
    tab.route(re.compile(r"/api/codex$"), lambda route: route.fulfill(json=answer["out"]))
    bar = tab.locator("#source-install-bar")
    slow = tab.locator("#source-install-slow")

    button(tab, "codex.install").click()

    expect(bar).to_be_visible()
    expect(bar).not_to_have_attribute("value", re.compile(".*"))  # the browser's moving bar
    expect(tab.get_by_text(text("install.under-a-minute", limit=10))).to_be_visible()
    expect(slow).to_be_hidden()
    answer["out"] = {**started, "seconds": 150, "percent": 45}  # the next check, a few seconds on
    expect(bar).to_have_js_property("value", 45)
    for language in ("en", "fi", "zh"):
        tab.locator("#language-switch").select_option(language)
        expect(tab.get_by_text(text("install.so-far", language=language, minutes=2,
                                    limit=10))).to_be_visible()
        expect(tab.get_by_text(text("install.slow", language=language))).to_be_visible()
    answer["out"] = {"result": "install-failed", "reason": "The Codex installer ended with exit "
                                                           "code 1."}
    expect(tab.get_by_text(text("codex.install-failed", language="zh"))).to_be_visible()
    expect(tab.locator("#source-install-progress")).to_be_hidden()


def test_while_chatgpt_s_sign_in_waits_the_step_offers_to_sign_in_again(tab, family, ai):
    """OpenAI's page can fail in the browser, or its tab be closed, while `codex login` waits on:
    the step offers a fresh sign-in (#705). The server's answers are played."""
    at_the_ai_step(tab, family, "codex", SYSTEM)
    tab.route(re.compile(r"/api/codex$"), lambda route: route.fulfill(json={"result": "waiting"}))
    tab.route(re.compile(r"/api/codex/login$"),
              lambda route: route.fulfill(json={"result": "waiting"}))

    for language in ("en", "fi", "zh"):
        tab.locator("#language-switch").select_option(language)
        expect(tab.get_by_text(text("codex.waiting", language=language))).to_be_visible()
        expect(tab.get_by_role("button", name=text("codex.login-again", language=language),
                               exact=True)).to_be_visible()

    tab.locator("#language-switch").select_option("en")
    with tab.expect_request(lambda r: r.method == "POST" and r.url.endswith("api/codex/login")):
        button(tab, "codex.login-again").click()
    expect(tab.get_by_text(text("codex.waiting"))).to_be_visible()
    expect(button(tab, "codex.login-again")).to_be_visible()


def at_chatgpt_s_waiting_sign_in(tab, family) -> None:
    """Connect's AI step with ChatGPT picked on Welcome, whose sign-in waits for good: OpenAI asks
    for a phone number the family can't give. Codex's own answers are played."""
    in_english_with_the_gateway(tab)
    data = yaml.safe_load(config_file(family).read_text())
    data["llm"] = {"backend": "codex"}
    config_file(family).write_text(yaml.safe_dump(data))
    save_progress(family, {**json.loads(progress_file(family).read_text()), "source": "ai",
                           "sources": {"wilma": "done", "gmail": "done"}})
    tab.route(re.compile(r"/api/codex$"), lambda route: route.fulfill(json={"result": "waiting"}))
    tab.reload()
    expect(tab.get_by_text(text("codex.waiting"))).to_be_visible()


@pytest.mark.parametrize("language", ["fi", "en", "zh"])
def test_a_family_stuck_on_chatgpt_s_sign_in_uses_the_gateway_instead(tab, family, language):
    """#706: Connect has no way back to Welcome, so its AI step offers Welcome's choices itself."""
    at_chatgpt_s_waiting_sign_in(tab, family)
    tab.locator("#language-switch").select_option(language)

    def said(key: str):
        return tab.get_by_text(text(key, language=language), exact=True)

    def pressed(key: str):
        return tab.get_by_role("button", name=text(key, language=language), exact=True)
    pressed("connect.ai.other").click()
    tab.get_by_role("radio", name=re.compile("^" + re.escape(
        text("welcome.ai.gateway", language=language)))).check()
    with tab.expect_request(lambda r: r.method == "POST" and r.url.endswith("api/connect/ai")):
        pressed("finish.ai.continue").click()

    key = tab.get_by_label(text("gateway.key", language=language), exact=True)
    expect(key).to_be_visible()
    expect(said("codex.waiting")).to_be_hidden()
    expect(pressed("codex.login-again")).to_be_hidden()
    assert Config.load(config_file(family)).llm.backend == "gateway"
    # A page loaded again on Connect shows the new AI's sign-in.
    tab.reload()
    expect(key).to_be_visible()
    expect(pressed("connect.ai.other")).to_be_visible()
    key.fill(GATEWAY_KEY)
    pressed("gateway.save").click()
    expect(source_listed(tab, "ai", "done", language)).to_be_visible()


def test_a_family_stuck_on_chatgpt_s_sign_in_can_pick_claude_instead(tab, family):
    at_chatgpt_s_waiting_sign_in(tab, family)

    button(tab, "connect.ai.other").click()
    # Welcome's choices, with the one picked there checked.
    expect(tab.get_by_role("radio", name=re.compile("^" + re.escape(
        text("welcome.ai.codex"))))).to_be_checked()
    tab.get_by_role("radio", name=re.compile("^" + re.escape(text("welcome.ai.claude")))).check()
    button(tab, "finish.ai.continue").click()

    expect(button(tab, "claude.start")).to_be_visible()
    expect(button(tab, "connect.ai.other")).to_be_visible()  # and back again, if Claude fails too
    expect(tab.get_by_text(text("codex.waiting"))).to_be_hidden()
    assert Config.load(config_file(family)).llm.backend == "claude"


@pytest.mark.parametrize("on, asks", [("macos", "api/claude"),
                                      ("windows", "api/claude/install")])
def test_claude_s_step_installs_claude_code_on_windows_and_signs_in_on_a_mac(
        tab, family, ai, on, asks):
    at_the_ai_step(tab, family, "claude", on)

    with tab.expect_request(lambda r: r.method == "POST" and r.url.endswith(asks)):
        button(tab, "claude.start", system=on).click()


def copying(tab) -> None:
    """Copy writes to the clipboard, which a headless browser keeps to itself: kept here instead."""
    tab.evaluate("() => { window.copied = []; navigator.clipboard.writeText = "
                 "(t) => { window.copied.push(t); return Promise.resolve(); }; }")


def assert_report(tab, family, said: str, step: str) -> None:
    """What Copy put on the clipboard: what failed, then the version, the system, the update
    state as doctor says it (#917), the step and when, as for a step that failed (#487)."""
    tab.wait_for_function("() => window.copied.length > 0")
    [report] = tab.evaluate("() => window.copied")
    about = failure.about()
    *lines, time = report.splitlines()
    assert lines == [said, "", f"Parent Recap {about['version']}", f"System: {about['os']}",
                     f"Updates: {update.status(str(config_file(family))).line()}",
                     f"Step: {step}"]
    assert re.fullmatch(r"Time: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", time)


@pytest.mark.parametrize("where", ["check", "finish"])
def test_a_failed_check_without_a_reason_folds_what_it_said_under_its_hint_with_copy(
        tab, family, health, schedule, where):
    # #500: a check that fails in a way doctor has no reason for says why too.
    said = "google mode, but the token couldn't be refreshed: invalid_grant"
    (at_the_check_step if where == "check" else at_finish)(family)
    health.results.append((ops.FAIL, "calendar", "Calendar", said))
    tab.reload()
    copying(tab)

    if where == "check":
        button(tab, "check.confirm").click()
        item = tab.locator("#health-checks > li").filter(has_text=text("health.check.calendar"))
    else:
        button(tab, "finish.start").click()
        item = tab.locator("#finish-checklist .checks > li").filter(
            has_text=text("health.check.calendar"))
    prefix = "health" if where == "check" else "finish"

    # The general hint first, then what doctor said, folded until it's opened.
    expect(item.locator("p.hint").first).to_have_text(text(f"{prefix}.fail.calendar"))
    reason = item.locator(".reason")
    expect(reason).to_be_hidden()
    item.get_by_text(text("fail.details")).click()
    expect(reason).to_have_text(said)
    item.get_by_role("button", name=text("copy"), exact=True).click()
    assert_report(tab, family, said, f"{prefix}.fail.calendar")
    # Skipping is the check page's, for a Source Connect's list offers; the calendar isn't one.
    expect(item.locator("xpath=./button")).to_have_count(0)


def test_a_failed_check_of_a_source_the_family_can_do_without_offers_skip_and_setup_goes_on(
        tab, family, monkeypatch):
    # #500: a Source a family can do without never holds setup up. Doctor checks Wilma only while
    # it's on, as it does for real.
    at_the_check_step(family)
    gmail_fails = True

    def checks(config: str, **_k: Any) -> list[ops.Check]:
        wilma = Config.load(config).wilma.enabled
        return [ops.Check(ops.OK, "config", "Config file", "2 kids"),
                ops.Check(ops.FAIL, "gmail", "Gmail", "IMAP login failed") if gmail_fails
                else ops.Check(ops.OK, "gmail", "Gmail", "signed in"),
                *([ops.Check(ops.FAIL, "wilma", "Wilma", "wilma kids list failed")] if wilma else [])]
    monkeypatch.setattr(ops, "health_checks", checks)
    tab.reload()
    button(tab, "check.confirm").click()

    checks_shown = tab.locator("#health-checks > li")
    wilma = checks_shown.filter(has_text=text("health.check.wilma"))
    gmail = checks_shown.filter(has_text=text("health.check.gmail"))
    expect(wilma.locator("p.hint").first).to_have_text(text("health.fail.wilma"))
    expect(gmail.locator("p.hint").first).to_have_text(text("health.fail.gmail"))
    expect(skip(tab, "wilma")).to_have_count(1)
    expect(skip(tab, "gmail")).to_have_count(1)  # Gmail too, which only reads (ADR 0032)

    gmail_fails = False  # the parent fixed Gmail, and Wilma's school doesn't use it after all
    wilma.get_by_role("button", name=text("source.skip", source="Wilma")).click()

    expect(heading(tab, "brief.title")).to_be_visible()
    assert json.loads(progress_file(family).read_text())["sources"]["wilma"] == "skipped"
    assert not Config.load(config_file(family)).wilma.enabled


def test_the_check_page_reveals_add_a_kid_on_a_click(tab, family, health):
    # #491: "Add a Kid" is a link until it's needed.
    at_the_check_step(family)
    tab.reload()
    expect(heading(tab, "check.title")).to_be_visible()
    field = tab.get_by_label(text("check.kid.add.name"))
    expect(field).to_be_hidden()

    button(tab, "check.kid.add.open").click()

    expect(field).to_be_visible()
    expect(field).to_be_focused()
    expect(button(tab, "check.kid.add.open")).to_be_hidden()
    field.fill("Ella")
    button(tab, "check.kid.add").click()
    expect(tab.get_by_role("checkbox", name="Ella")).to_be_checked()


@pytest.mark.macos
def test_continue_in_the_chat_is_one_line_at_the_bottom_of_the_step_shown(tab):
    in_english(tab)

    # The last thing in Welcome's card, after its Continue.
    line = tab.locator("#welcome > #chat:last-child")
    expect(line).to_be_visible()
    expect(line.locator("p").first).to_have_text(f'{text("chat.note")} {text("chat.continue")}')
    expect(line.get_by_role("button", name=text("chat.continue"))).to_be_visible()


def test_finish_offers_only_turn_it_on_and_no_failure_for_what_it_turns_on(tab, family, health):
    # #463: the evening job, not loaded before Turn it on, is no failure and no warning yet.
    at_finish(family)
    health.results.append((ops.WARN, "schedule", "Schedule", "not installed yet"))
    tab.reload()
    expect(heading(tab, "finish.title")).to_be_visible()

    # The nightly and the wake to-do say the same thing, so the hint is found by its key.
    expect(tab.locator('[data-text="finish.to-do.nightly"]')).to_be_visible()
    expect(tab.locator('[data-text="finish.to-do.nightly"]')).to_have_text(text("finish.to-do.nightly"))
    expect(button(tab, "finish.start")).to_be_visible()
    expect(button(tab, "finish.again")).to_be_hidden()
    expect(button(tab, "finish.stop")).to_be_hidden()
    checklist = tab.locator("#finish-checklist")
    expect(checklist.locator('li[data-status="fail"], li[data-status="warn"]')).to_have_count(0)
    expect(checklist.get_by_text(text("health.check.schedule"))).to_be_hidden()


def test_check_again_is_offered_only_once_turn_it_on_left_something_failing(tab, family, health):
    at_finish(family)
    health.results.append((ops.FAIL, "claude", "Claude", "call failed"))
    tab.reload()
    expect(button(tab, "finish.start")).to_be_visible()
    expect(button(tab, "finish.again")).to_be_hidden()

    button(tab, "finish.start").click()

    expect(tab.get_by_text(text("finish.not-done"))).to_be_visible()
    expect(tab.get_by_text(text("finish.fail.ai"))).to_be_visible()
    again = tab.locator("#finish-status").get_by_role("button", name=text("finish.again"))
    expect(again).to_be_visible()

    health.results.pop()  # the parent has fixed it
    again.click()

    expect(tab.locator("#finish-status")).to_have_attribute("data-result", "finish.done")
    expect(button(tab, "finish.again")).to_be_hidden()


def test_a_failed_step_shows_why_copy_says_where_and_trying_again_clears_it(
        tab, family, health, schedule):
    at_finish(family)
    schedule.load_fails = True
    tab.reload()
    copying(tab)

    button(tab, "finish.start").click()

    # The general message as it was, and under it why, in the block Wilma's install uses.
    status = tab.locator("#finish-status")
    expect(status.get_by_text(text("finish.install-failed"))).to_be_visible()
    reason = tab.locator("#finish-reason")
    said = "Turning on the evening Brief stopped: RuntimeError: the jobs couldn't be loaded"
    expect(reason).to_have_text(said)
    expect(reason).to_have_css("white-space", "pre-wrap")
    assert "mono" in reason.evaluate("e => getComputedStyle(e).fontFamily").lower()

    status.get_by_text(text("fail.details")).click()  # folded until opened
    status.get_by_role("button", name=text("copy"), exact=True).click()

    assert_report(tab, family, said, "finish.install-failed")

    # Turn it on again: the reason goes as it starts, and once it works nothing more is shown.
    schedule.load_fails = False
    button(tab, "finish.start").click()
    expect(status).to_have_attribute("data-result", "finish.done")
    expect(reason).to_be_hidden()
    expect(status.get_by_role("button", name=text("copy"), exact=True)).to_be_hidden()


# ── Finish: the program's own update (ADR 0047, #917). `mac` is test_update.py's Parent Recap
# installed from a release, which updates itself; it comes first, so the family's program is it.


def updates_switch(tab):
    return tab.get_by_role("checkbox", name=text("finish.updates.on"), exact=True)


@pytest.mark.posix
def test_finish_says_parent_recap_updates_itself_and_its_switch_turns_that_off(
        mac, github, tab, family, health):  # noqa: F811
    at_finish(family)
    tab.reload()
    version = update.status(str(config_file(family))).version

    expect(tab.get_by_text(text("finish.updates.version", version=version))).to_be_visible()
    expect(tab.get_by_text(text("finish.updates.about"))).to_be_visible()
    expect(tab.get_by_text(text("finish.updates.off-note"))).to_be_visible()
    expect(updates_switch(tab)).to_be_checked()
    expect(button(tab, "finish.updates.now")).to_be_hidden()  # nothing newer is out

    updates_switch(tab).uncheck()

    expect(tab.get_by_text(text("finish.updates.saved.off"))).to_be_visible()
    assert Config.load(config_file(family)).updates.enabled is False
    tab.reload()  # saved: a page opened later shows it off
    expect(updates_switch(tab)).not_to_be_checked()
    updates_switch(tab).check()
    expect(tab.get_by_text(text("finish.updates.saved.on"))).to_be_visible()
    assert Config.load(config_file(family)).updates.enabled is True
    assert github.requests == []


@pytest.mark.posix
def test_finish_shows_an_update_that_waits_for_the_family_with_what_it_asks_and_installs_it(
        mac, github, tab, family, health):  # noqa: F811
    from test_update import ASKS, needing_family
    at_finish(family)
    github.stable = "0.20.0"
    github.publish("0.20.0", needing_family("0.20.0"))
    # An evening's update read that the release needs the family, and left it for them (#918).
    assert update.update(str(config_file(family)), by_family=False).result == "needs-family"
    tab.reload()

    expect(tab.get_by_text(text("finish.updates.newer", version="0.20.0"))).to_be_visible()
    expect(tab.get_by_text(text("finish.updates.waiting"))).to_be_visible()
    expect(tab.locator("#finish-updates-asks")).to_have_text(ASKS["en"])
    expect(updates_switch(tab)).to_be_checked()
    # What it asks is the release's own sentence, in the page's language.
    tab.locator("#language-switch").select_option("fi")
    expect(tab.locator("#finish-updates-asks")).to_have_text(ASKS["fi"])
    tab.locator("#language-switch").select_option("en")
    expect(tab.locator("#finish-updates-asks")).to_have_text(ASKS["en"])

    button(tab, "finish.updates.now").click()

    status = tab.locator("#finish-updates-status")
    expect(status).to_have_attribute("data-result", "finish.updates.updated")
    expect(tab.get_by_text(text("finish.updates.version", version="0.20.0"))).to_be_visible()
    expect(tab.locator("#finish-updates-waiting")).to_be_hidden()
    assert mac.version() == "0.20.0"
    assert ["PARENT_RECAP_UPDATING" in env for env in mac.install_envs] == [False]


@pytest.mark.posix
def test_update_now_shows_a_failure_with_the_update_state_to_copy_and_then_the_new_version(
        mac, github, tab, family, health):  # noqa: F811
    family.config["updates"] = {"enabled": False}
    at_finish(family)
    github.stable = "0.20.0"
    github.publish("0.20.0", sig=b"not a signature")
    # An evening's look, with updates off, has found the release.
    assert update.look(str(config_file(family))).result == "available"
    tab.reload()
    copying(tab)
    expect(tab.get_by_text(text("finish.updates.newer", version="0.20.0"))).to_be_visible()
    expect(updates_switch(tab)).not_to_be_checked()

    button(tab, "finish.updates.now").click()

    status = tab.locator("#finish-updates-status")
    expect(status).to_have_attribute("data-result", "finish.updates.failed")
    expect(status.get_by_text(text("finish.updates.failed"))).to_be_visible()
    status.get_by_text(text("fail.details")).click()  # folded until opened
    expect(tab.locator("#finish-updates-reason")).to_contain_text("signature doesn't verify")
    status.get_by_role("button", name=text("copy"), exact=True).click()
    tab.wait_for_function("() => window.copied.length > 0")
    [report] = tab.evaluate("() => window.copied")
    [state] = [line for line in report.splitlines() if line.startswith("Updates: ")]
    assert "updates are off" in state and "0.20.0 refused" in state

    github.publish("0.20.0")  # the release as it should be
    button(tab, "finish.updates.now").click()

    expect(status).to_have_attribute("data-result", "finish.updates.updated")
    expect(status.get_by_text(text("finish.updates.updated", version="0.20.0"))).to_be_visible()
    expect(tab.get_by_text(text("finish.updates.version", version="0.20.0"))).to_be_visible()
    expect(button(tab, "finish.updates.now")).to_be_hidden()
    expect(tab.locator("#finish-updates-reason")).to_be_hidden()
    assert mac.version() == "0.20.0"


@pytest.mark.posix
def test_on_windows_finish_shows_the_update_sentence_the_switch_and_update_now_which_installs(
        mac, github, tab, family, health):  # noqa: F811
    """#995: a PC updates itself as a Mac does (ADR 0052), so its Finish has the same Updates,
    in the PC's words."""
    at_finish(family)
    github.stable = "0.20.0"
    github.publish("0.20.0")
    assert update.look(str(config_file(family))).result == "available"
    as_on(tab, "windows")

    expect(tab.get_by_text(text("finish.updates.about", system="windows"))).to_be_visible()
    expect(tab.get_by_text(text("finish.updates.off-note", system="windows"))).to_be_visible()
    expect(tab.get_by_text(text("finish.updates.newer", system="windows", version="0.20.0"))
           ).to_be_visible()
    switch = tab.get_by_role("checkbox", name=text("finish.updates.on", system="windows"),
                             exact=True)
    expect(switch).to_be_checked()
    switch.uncheck()
    expect(tab.get_by_text(text("finish.updates.saved.off", system="windows"))).to_be_visible()
    assert Config.load(config_file(family)).updates.enabled is False

    button(tab, "finish.updates.now", system="windows").click()

    status = tab.locator("#finish-updates-status")
    expect(status).to_have_attribute("data-result", "finish.updates.updated")
    expect(tab.get_by_text(text("finish.updates.version", system="windows", version="0.20.0"))
           ).to_be_visible()
    assert mac.version() == "0.20.0"
    # Nothing on it names the Mac's own things.
    shown = tab.locator("#finish-updates").inner_text()
    assert not re.search(r"Terminal|\bMac\b|macOS", shown), shown


@pytest.mark.posix
def test_finish_says_a_release_that_changes_nothing_the_family_uses_is_out_and_not_installed(
        mac, github, tab, family, health):  # noqa: F811
    from test_update_skips import KONNECT_ONLY, out_on_stable
    at_finish(family)
    version = update.status(str(config_file(family))).version  # the one `family` installed
    # Konnect alone changed since the version this family runs.
    out_on_stable(github, "0.20.0", {**dict.fromkeys(KONNECT_ONLY, version), "nl/konnect": "0.20.0"})
    # An evening's look found the release, and skipped it: this family has no Konnect (ADR 0051).
    assert update.update(str(config_file(family)), by_family=False).result == "skipped"
    tab.reload()

    line = tab.locator("#finish-updates-skipped")
    expect(line).to_have_text(text("finish.updates.skipped", skipped="0.20.0", version=version))
    # It is no update that waits: nothing to press, and nothing failed.
    expect(button(tab, "finish.updates.now")).to_be_hidden()
    expect(tab.locator("#finish-updates-waiting")).to_be_hidden()
    expect(tab.locator("#finish-updates-status")).to_be_hidden()
    assert mac.version() == version and mac.installs == []


def eepos_changed_since(github, family) -> str:  # noqa: F811
    """0.20.0 is out, and Eepos alone changed since the version this family runs, which is
    returned (ADR 0051)."""
    from test_update_skips import KONNECT_ONLY, out_on_stable
    version = update.status(str(config_file(family))).version
    out_on_stable(github, "0.20.0", {**dict.fromkeys(KONNECT_ONLY, version), "fi/eepos": "0.20.0"})
    return version


def type_the_eepos_sign_in(tab) -> None:
    tab.get_by_label(text("eepos.school"), exact=True).fill("emo")
    tab.get_by_label(text("eepos.username")).fill(PARENT)
    tab.get_by_label(text("eepos.password")).fill(EEPOS_PASSWORD)
    button(tab, "eepos.save").click()


# `github` first, so the Eepos fake, which passes on what isn't Eepos's, is in front of it.
@pytest.mark.posix
def test_adding_eepos_updates_parent_recap_first_and_then_adds_it_with_what_was_typed(
        github, mac, tab, family, page, started_again):  # noqa: F811
    from test_setup_eepos import at_the_eepos_step
    at_the_eepos_step(family)
    eepos_changed_since(github, family)
    tab.reload()

    type_the_eepos_sign_in(tab)

    # In place of signing in: the page says Parent Recap updates itself first, and waits.
    expect(tab.get_by_text(text("source.updating-first", source="Eepos"))).to_be_visible()
    wait_for(lambda: stopped_to_start_again(page), SLOW_MS / 1000)
    assert mac.version() == "0.20.0" and family.source_fakes["eepos"].requests == []
    # The installed version starts the page's program again at the same address; the page, which
    # didn't take its program for gone, sends the step again by itself.
    started_again(page)

    expect(tab.get_by_text(text("eepos.saved", events=0))).to_be_visible()
    expect(tab.locator("#eepos-signin-list li")).to_have_text([
        f"emo.eepos.fi ({PARENT}): Mia {text('eepos.remove')}"])
    expect(tab.get_by_text(text("error.closed"))).to_be_hidden()
    expect(tab.get_by_label(text("eepos.password"))).to_have_value("")
    assert len(mac.installs) == 1


@pytest.mark.posix
def test_adding_eepos_says_when_the_update_before_it_could_not_be_done(
        github, mac, tab, family, page):  # noqa: F811
    from test_setup_eepos import at_the_eepos_step
    at_the_eepos_step(family)
    version = eepos_changed_since(github, family)
    github.publish("0.20.0", sig=b"not a signature")
    tab.reload()

    type_the_eepos_sign_in(tab)

    status = tab.locator("#source-status")
    expect(status).to_have_attribute("data-result", "source.update-failed")
    expect(status.get_by_text(text("source.update-failed", source="Eepos"))).to_be_visible()
    status.get_by_text(text("fail.details")).click()  # folded until opened
    expect(tab.locator("#source-reason")).to_contain_text("signature doesn't verify")
    assert mac.version() == version and family.source_fakes["eepos"].requests == []
    assert "eepos" not in yaml.safe_load(config_file(family).read_text())


@pytest.mark.parametrize("on", ["macos", "windows"])
def test_where_parent_recap_doesn_t_update_itself_finish_shows_only_the_version(
        tab, family, health, on):
    # The server says so on Windows, for a Hosted Household, and here, where the program isn't an
    # installed release (test_setup_updates.py); the page then shows no sentence, switch or button.
    at_finish(family)
    as_on(tab, on)

    version = failure.about()["version"]
    expect(tab.get_by_text(text("finish.updates.version", version=version))).to_be_visible()
    expect(tab.get_by_text(text("finish.updates.about"))).to_be_hidden()
    expect(tab.get_by_text(text("finish.updates.off-note"))).to_be_hidden()
    expect(updates_switch(tab)).to_be_hidden()
    expect(button(tab, "finish.updates.now")).to_be_hidden()


def test_finish_moves_connect_s_sign_ins_into_changing_the_ai(tab, family, health):
    at_finish(family)
    tab.reload()
    expect(heading(tab, "finish.title")).to_be_visible()

    button(tab, "finish.ai.open").click()
    tab.get_by_role("radio", name=text("welcome.ai.gateway")).check()
    button(tab, "finish.ai.continue").click()

    expect(tab.locator("#finish-ai-sign-in").get_by_label(text("gateway.key"), exact=True)).to_be_visible()


def test_finish_takes_the_key_for_sending_a_household_that_sent_from_gmail_has_none_of(
        tab, family, health):
    # ADR 0032: a Household on its own Claude Code that sent through its own Gmail before.
    at_finish(family)
    health.results.append(ops.Check(ops.FAIL, "gateway-sends", "Brief sending",
                                    "no Gateway Key in the Keychain", reason="no-key"))
    tab.reload()
    button(tab, "finish.start").click()
    expect(tab.get_by_text(text("finish.fail.gateway.no-key"))).to_be_visible()
    form = tab.locator("#finish-checklist #send-key-form")
    expect(form).to_be_visible()

    health.results.pop()  # doctor finds the key once it's stored
    form.get_by_label(text("recipients.key"), exact=True).fill(GATEWAY_KEY)
    form.get_by_role("button", name=text("gateway.save"), exact=True).click()

    expect(tab.locator("#finish-status")).to_have_attribute("data-result", "finish.done")
    assert family.secrets[gateway.ACCOUNT] == GATEWAY_KEY
    assert family.relay_keys == [GATEWAY_KEY] and family.sent == []


def test_finish_sends_the_brief_from_the_familys_gmail_and_back(tab, family, health):
    # ADR 0034: a Household on its own Claude Code that reads its Gmail, under "Later".
    at_finish(family)
    family.secrets["gmail-imap-parent@example.com"] = "abcdefghijklmnop"
    tab.reload()
    expect(tab.get_by_text(text("finish.sending.current.gateway"))).to_be_visible()

    button(tab, "finish.sending.on").click()

    expect(tab.get_by_text(text("finish.sending.saved.gmail"))).to_be_visible()
    expect(tab.get_by_text(text("finish.sending.current.gmail", address="parent@example.com"))).to_be_visible()
    assert Config.load(config_file(family)).email.from_gmail
    assert family.relay_keys == [] and family.key_requests == []

    button(tab, "finish.sending.off").click()

    expect(tab.get_by_text(text("finish.sending.saved.gateway"))).to_be_visible()
    # Back on the gateway, the Recipients confirm their address (ADR 0033), under the switch and,
    # for each who hasn't, at the top of Finish (#712).
    expect(tab.locator("#finish-sending-confirm").get_by_role(
        "button", name=text("gmail.confirm.resend"), exact=True)).to_be_visible()
    assert not Config.load(config_file(family)).email.from_gmail


# ── Finish: the Run Report (ADR 0048, #927)


def report_switch(tab):
    return tab.get_by_role("checkbox", name=text("finish.report.on"), exact=True)


def test_finish_says_what_the_run_report_is_and_its_switch_turns_it_off(tab, family, health):
    at_finish(family)
    tab.reload()

    expect(tab.get_by_text(text("finish.report.about"))).to_be_visible()
    link = tab.get_by_role("link", name=text("finish.report.more"), exact=True)
    expect(link).to_have_attribute("href", re.compile(r"/SECURITY\.md#the-run-report$"))
    expect(report_switch(tab)).to_be_checked()
    expect(tab.get_by_text(text("finish.report.ask"))).to_be_hidden()

    report_switch(tab).uncheck()

    expect(tab.get_by_text(text("finish.report.saved.off"))).to_be_visible()
    assert Config.load(config_file(family)).sends_run_report() is False
    tab.reload()  # saved: a page opened later shows it off
    expect(report_switch(tab)).not_to_be_checked()


def test_a_household_that_turns_own_gmail_sending_on_is_asked_and_says_yes(tab, family, health):
    at_finish(family)
    family.secrets["gmail-imap-parent@example.com"] = "abcdefghijklmnop"
    tab.reload()
    expect(report_switch(tab)).to_be_checked()

    button(tab, "finish.sending.on").click()

    expect(tab.get_by_text(text("finish.report.ask"))).to_be_visible()
    expect(report_switch(tab)).not_to_be_checked()
    assert Config.load(config_file(family)).sends_run_report() is False

    report_switch(tab).check()

    expect(tab.get_by_text(text("finish.report.saved.on"))).to_be_visible()
    expect(tab.get_by_text(text("finish.report.ask"))).to_be_hidden()
    config = Config.load(config_file(family))
    assert config.sends_from_gmail() and config.sends_run_report()


def test_a_household_that_said_only_me_adds_and_removes_a_recipient_at_finish(tab, family,
                                                                             health):
    # #699: under "Later", in the rows of Gmail's step; a new address gets its link (ADR 0033).
    family.config["email"]["to"] = [PARENT]
    at_finish(family)
    tab.reload()
    finish = "#finish-recipients"
    expect(tab.locator(finish).get_by_text(text("recipients.to", addresses=PARENT))).to_be_visible()
    expect(recipient(tab, 0, finish)).to_be_hidden()

    tab.locator(finish).get_by_role("button", name=text("recipients.change"), exact=True).click()
    expect(recipient(tab, 0, finish)).to_have_value(PARENT)
    tab.locator(finish).get_by_role("button", name=text("recipients.add"), exact=True).click()
    recipient(tab, 1, finish).fill("grandma@example.fi")
    recipient_language(tab, 1, finish).select_option("fi")
    tab.locator(finish).get_by_role("button", name=text("recipients.save"), exact=True).click()

    expect(tab.locator(finish).get_by_text(text("finish.recipients.saved"))).to_be_visible()
    expect(tab.locator(finish).get_by_text(text("recipients.to", addresses=f"{PARENT}, grandma@example.fi"))) \
        .to_be_visible()
    expect(tab.locator(finish).get_by_text(text(
        "gmail.confirm.sent", addresses=f"{PARENT}, grandma@example.fi"))).to_be_visible()
    to = Config.load(config_file(family)).email.to
    assert [(t.address, t.language) for t in to] == [(PARENT, None), ("grandma@example.fi", "fi")]
    assert family.key_requests == [[{"address": PARENT, "language": "en"},
                                    {"address": "grandma@example.fi", "language": "fi"}]]

    tab.locator(finish).get_by_role("button", name=text("recipients.change"), exact=True).click()
    tab.locator(finish).get_by_role("button", name=text("recipients.remove"), exact=True).first \
        .click()
    tab.locator(finish).get_by_role("button", name=text("recipients.save"), exact=True).click()

    expect(tab.locator(finish).get_by_text(text("recipients.to", addresses="grandma@example.fi"))).to_be_visible()
    assert [t.address for t in Config.load(config_file(family)).email.to] == ["grandma@example.fi"]


def test_finish_offers_no_gmail_sending_with_the_gateway_as_the_ai(tab, family, health):
    family.config["llm"]["backend"] = "gateway"
    at_finish(family)
    tab.reload()
    expect(heading(tab, "finish.title")).to_be_visible()

    expect(tab.locator("#finish-sending")).to_be_hidden()


# ── WhatsApp, paired as a Linked Device on the page (ADR 0027)


def qr_code(tab):
    return tab.get_by_role("img", name=text("whatsapp.code"))


@pytest.mark.parametrize("on", ["macos", "windows"])
def test_whatsapp_pairs_with_a_qr_code_and_its_groups_are_ticked_on_the_check_page(
        tab, family, phone, health, on):  # noqa: F811
    at_the_whatsapp_step(family)
    phone.plays([{"qr": "2@first"}, {"wait": "next"}, {"qr": "2@second"}, {"wait": "scan"},
                 *SCANNED])
    as_on(tab, on)

    for line in ("whatsapp.step.open", "whatsapp.step.link", "whatsapp.step.scan",
                 "whatsapp.terms"):
        expect(tab.get_by_text(text(line, system=on))).to_be_visible()
    expect(qr_code(tab)).to_be_visible()
    # #823: asked before scanning, answered there, folded.
    whatsapp = tab.locator("#source-whatsapp")
    asked_and_closed(whatsapp, "whatsapp.groups.more", "whatsapp.groups", system=on)
    asked_and_closed(whatsapp, "whatsapp.desktop.more", "whatsapp.desktop", system=on)
    expect(tab.get_by_text(text("whatsapp.qr", system=on))).to_be_visible()
    first = qr_code(tab).screenshot()
    phone.go("next")  # WhatsApp changes the code
    wait_for(lambda: qr_code(tab).screenshot() != first, 20)
    phone.go("scan")

    expect(tab.get_by_text(text("whatsapp.paired", system=on))).to_be_visible()
    expect(qr_code(tab)).to_be_hidden()
    expect(source_listed(tab, "whatsapp", "done")).to_be_visible()
    expect(tab.locator("#myclub-link")).to_be_visible()  # on to the next Source

    more_progress(family, phase="check", sources={"myclub": "skipped"}, gmail_senders=[])
    tab.reload()
    expect(heading(tab, "check.title")).to_be_visible()
    expect(tab.get_by_role("checkbox", name=re.compile("^Luokka 3B"))).to_be_checked()
    expect(tab.get_by_role("checkbox", name=re.compile("^Futis P2017"))).not_to_be_checked()
    button(tab, "check.confirm").click()

    expect(heading(tab, "brief.title")).to_be_visible()
    chats = Config.load(config_file(family)).whatsapp.chats
    assert [(c.name, c.id) for c in chats] == [("Luokka 3B", CLASS)]
    assert family.jobs.always_running


def test_a_code_that_ran_out_offers_a_new_one_without_an_error(tab, family, phone, page):  # noqa: F811
    at_the_whatsapp_step(family)
    page.context.timeouts.whatsapp_pair = 1
    phone.plays([{"qr": "2@first"}])
    tab.reload()

    expect(tab.get_by_text(text("whatsapp.timed-out"))).to_be_visible()
    expect(qr_code(tab)).to_be_hidden()
    expect(tab.get_by_role("alert")).to_have_count(0)  # no failure, in red
    page.context.timeouts.whatsapp_pair = 20
    phone.plays([{"qr": "2@fresh"}, {"wait": "scan"}, *SCANNED])
    button(tab, "whatsapp.again").click()

    expect(qr_code(tab)).to_be_visible()
    expect(button(tab, "whatsapp.again")).to_be_hidden()
    phone.go("scan")
    expect(tab.get_by_text(text("whatsapp.paired"))).to_be_visible()
    assert [g["id"] for g in json.loads(progress_file(family).read_text())["whatsapp_chats"]] == [
        FOOTBALL, CLASS]


def test_a_link_that_ended_is_paired_again_and_whatsapp_turned_off_at_finish(
        tab, family, phone, health):  # noqa: F811
    at_finish(family)
    family.source_fakes["whatsapp"].status(paired=False, connected_since=None,
                                           last_connected=None,
                                           link_ended_at="2026-09-26T05:30:00.000Z")
    phone.plays([{"qr": "2@again"}, {"wait": "scan"}, *SCANNED])
    tab.reload()

    expect(tab.get_by_text(text("whatsapp.kept"))).to_be_visible()
    expect(qr_code(tab)).to_be_visible()
    phone.go("scan")

    # The groups it keeps reading, by name, before going back (#548).
    expect(tab.get_by_text(text("whatsapp.repaired"))).to_be_visible()
    expect(tab.locator("#whatsapp-groups li")).to_have_text(["3B parents", "Leo piano"])
    expect(button(tab, "whatsapp.change")).to_be_visible()
    expect(tab.get_by_text(text("whatsapp.step.scan"))).to_be_hidden()
    button(tab, "continue").click()
    expect(heading(tab, "finish.title")).to_be_visible()  # back where the family was
    assert [c.id for c in Config.load(config_file(family)).whatsapp.chats] == [
        CLASS_GROUP, PIANO_GROUP]
    expect(tab.locator("#finish-whatsapp-groups li")).to_have_text(["3B parents", "Leo piano"])
    phone.plays([{"open": True}])  # the logout's socket
    button(tab, "finish.whatsapp.off").click()

    expect(tab.get_by_text(text("whatsapp.off"))).to_be_visible()
    expect(button(tab, "finish.whatsapp.off")).to_be_hidden()
    expect(tab.get_by_text(text("finish.whatsapp.groups"))).to_be_hidden()  # none is read now
    expect(tab.locator("#finish-back")).to_be_visible()  # to add it again
    assert not linked_device.folder().exists()
    assert not Config.load(config_file(family)).whatsapp.enabled


def test_finish_names_the_whatsapp_groups_and_changes_them_with_nothing_skipped(
        tab, family, health, page):  # noqa: F811
    at_finish(family)
    more_progress(family, sources={"myclub": "done", "calendar_link": "done", "eepos": "done",
                                   "evaka": "done"})  # none skipped
    tab.reload()

    expect(heading(tab, "finish.title")).to_be_visible()
    expect(tab.get_by_text(text("finish.whatsapp.groups"))).to_be_visible()
    expect(tab.locator("#finish-whatsapp-groups li")).to_have_text(["3B parents", "Leo piano"])
    expect(tab.locator("#finish-back")).to_be_hidden()
    # Finish checks the outcomes as it opens, which going back waits for.
    wait_for(lambda: page.context.runs.get("finish", {}).get("result") not in
             (None, "installing", "checking"), 20)
    button(tab, "whatsapp.change").click()

    expect(heading(tab, "check.title")).to_be_visible()
    expect(tab.get_by_role("checkbox", name=re.compile("^3B parents"))).to_be_checked()
    piano = tab.get_by_role("checkbox", name=re.compile("^Leo piano"))
    expect(piano).to_be_checked()
    piano.uncheck()
    # #841: under each ticked group, whether the Brief sums up its other talk too, off at first.
    digest = tab.get_by_role("checkbox", name=text("check.whatsapp.digest"))
    expect(digest).to_have_count(1)  # not under the piano group, unticked now
    expect(digest).not_to_be_checked()
    digest.check()
    button(tab, "check.confirm").click()
    expect(heading(tab, "brief.title")).to_be_visible()
    expect(tab.get_by_text(text("brief.made"))).to_be_visible()
    assert [(c.name, c.digest) for c in Config.load(config_file(family)).whatsapp.chats] == [
        ("3B parents", True)]
    button(tab, "brief.done").click()

    expect(heading(tab, "finish.title")).to_be_visible()  # without loading the page again
    expect(tab.locator("#finish-whatsapp-groups li")).to_have_text(["3B parents"])


def test_a_linked_whatsapp_opened_from_connect_s_list_goes_on_without_a_code(tab, family):
    at_the_whatsapp_step(family)
    more_progress(family, sources={"whatsapp": "done", "myclub": "skipped",
                                   "calendar_link": "skipped", "eepos": "skipped",
                                   "evaka": "skipped"})
    tab.reload()

    expect(tab.get_by_text(text("whatsapp.paired"))).to_be_visible()
    expect(tab.get_by_text(text("whatsapp.step.scan"))).to_be_hidden()
    expect(qr_code(tab)).to_be_hidden()
    expect(tab.locator("#connect-continue")).to_be_hidden()  # a Source is current
    tab.locator("#whatsapp-on").click()

    expect(tab.locator("#connect-continue")).to_be_visible()  # on to Check
    expect(source_listed(tab, "whatsapp", "done")).to_be_visible()

