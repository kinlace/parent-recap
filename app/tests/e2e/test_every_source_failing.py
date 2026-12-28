"""One failure table for every Source in the registry (#1400): it times out on both tries, its sign-in
is refused, its connection drops after some items were read, or its answer can't be parsed. Every
Source is connected, one of them fails two evenings in a row, and the next evening it works again.
Whatever the Source and the failure, the others' news still reaches the Brief, which names the
failed Source; a quiet night follows #1343's rule; and nothing unread is lost, or given away as
seen. No password, token or private link reaches the log or the Brief.

CASES has each Source's news and how its fake (fake_sources.py) fails. A new Source needs an entry
there: its tests here fail until it has one, saying what to add. What only one Source does when it
fails is in test_source_failures.py and that Source's own file."""
from __future__ import annotations

import imaplib
import json
import logging
import re
import shutil
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
import requests
import time_machine

from conftest import (NOW, SAYS_SOMETHING, calendar_link_event, eepos_entry, evaka_event, evaka_thread,
                      konnect_conversation, konnect_planned, local_message, msg, myclub_event,
                      socialschools_event, socialschools_post)
from fake_sources import (APP_PASSWORD, EEPOS_PASSWORD, EVAKA_PASSWORD, KONNECT_PASSWORD,
                          SOCIALSCHOOLS_PASSWORD)
from test_calendar_link_source import CHOIR, FOOTBALL, TOKEN
from test_eepos_source import with_eepos
from test_evaka_source import LEO as EVAKA_LEO, MIA as EVAKA_MIA, with_evaka
from test_konnect_source import LEO as KONNECT_LEO, with_konnect
from test_socialschools_source import USERNAME as SOCIALSCHOOLS_USERNAME, with_socialschools

from family_brief import linked_device, sources as registry
from family_brief.sources.fi.eepos import collector as eepos
from family_brief.sources.fi.evaka import collector as evaka
from family_brief.sources.nl.konnect import collector as konnect
from family_brief.sources.nl.socialschools import collector as socialschools

# ── The table's rows: the failures

TIMES_OUT = "times-out"
REFUSED = "sign-in-refused"
DROPS = "drops-partway"
UNPARSEABLE = "unparseable"
KINDS = {TIMES_OUT: "it times out, also on the retry", REFUSED: "its sign-in is refused",
         DROPS: "its connection drops after some items were read", UNPARSEABLE: "its answer can't be parsed"}

HTML = "<!doctype html><html><body>Service unavailable</body></html>"
CUT_OFF_ICAL = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:myclub-710\r\nSUMMARY:Foot"
NEW_PASSWORD = "changed-since"  # what the service, or the store, has instead of the other's


# Breaks a Source's fake, given the harness, through the MonkeyPatch, whose undoing mends it.
Breaks = Callable[[Any, pytest.MonkeyPatch], None]


@dataclass(frozen=True)
class Fails:
    """How a Source fails: what `breaks` it, and the Brief then says it was not read, or only
    `partly`, one of each evening's two news, for a reason that starts `reason`."""
    breaks: Breaks
    reason: str
    partly: bool = False


# ── Its columns: the Sources

@dataclass(frozen=True)
class News:
    """One item a Source has new on an evening, 0 to 3. Each evening has two, a and b, read in
    that order where they are read apart, so a connection can drop between them."""
    evening: int
    part: str

    def text(self, source: str) -> str:
        return f"News {self.part}{self.evening} from {source}"

    @property
    def number(self) -> int:
        """An id no other item of its Source has."""
        return 700 + 10 * self.evening + (self.part == "b")

    @property
    def at(self) -> datetime:
        """When a message of it was sent: three hours before its evening's run."""
        return NOW + timedelta(days=self.evening - 1, hours=-3)

    def event(self, hours: float = 0) -> datetime:
        """When an event of it is: after the coming week, which a Sunday's Week Ahead lists again."""
        return datetime(2026, 10, 6, 12, tzinfo=timezone.utc) + timedelta(
            days=self.evening, hours=hours + 2 * (self.part == "b"))


def utc(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# The b items of the evenings a Source fails on, where its connection drops.
WHERE_IT_DROPS = [News(1, "b"), News(2, "b")]


@dataclass(frozen=True)
class Case:
    """A Source in the table. `connect` puts it in the config, with what is at the service whatever
    the evening. `serve` has the service give the News listed, all so far. `failures` says for each
    of KINDS how it Fails, or, in words, why that can't happen to it. `private` is what may be in
    neither the log nor the Brief: its password, the tokens it was given, its links' secret part."""
    connect: Callable[[Any], None]
    serve: Callable[[Any, list[News]], None]
    failures: dict[str, Fails | str]
    private: Callable[[Any], Iterable[str]]


def answers(source: str, key: Any, answer: Any) -> Breaks:
    """Breaks `source` by what its fake answers at `key` instead."""
    return lambda h, mp: mp.setitem(h.source_fakes[source].answers, key, answer)


def password_changed(name: str) -> Breaks:
    """Breaks a Source by the password under `name`, which isn't the service's any more."""
    return lambda h, mp: mp.setitem(h.secrets, name, NEW_PASSWORD)


def gmail(connection: Callable[[], Any]) -> Breaks:
    """Breaks each of Gmail's next connections."""
    return lambda h, mp: mp.setattr(h.source_fakes["gmail"], "connections", [connection() for _ in range(20)])


def serve_gmail(h: Any, news: list[News]) -> None:
    h.sources["gmail"] = [msg("gmail", str(n.number), n.at.isoformat(), n.text("gmail"),
                              sender="teacher.3b@kilo.example.fi", subject="Viesti") for n in news]


# MyClub's and the calendar links' feeds: the a items are at the first link, the b ones at the second.

MYCLUB_LINKS = ["https://example.myclub.fi/ical/mia-football.ics", "https://uimaseura.myclub.fi/ical/mia-swim.ics"]


def feeds(source: str, *downloads: Any) -> Breaks:
    """Breaks the Source's downloads: each does the next of `downloads`, over and over."""
    return lambda h, mp: mp.setattr(h.source_fakes[source], "failures", list(downloads) * 10)


def naming_the_link(error: type[Exception], link: str) -> Exception:
    """`error` as requests raises it, with the link's path and query in it."""
    host, _, path = link.split("://", 1)[1].partition("/")
    return error(f"HTTPSConnectionPool(host='{host}', port=443): Max retries exceeded with url: /{path}")


def connect_myclub(h: Any) -> None:
    h.config["kids"][0]["myclub_ical_url"] = MYCLUB_LINKS
    h.config["google_calendar"]["ics_include_myclub"] = True  # else the Brief never lists its events


def serve_feeds(source: str, links: list[str], event: Callable[..., Any]) -> Callable[[Any, list[News]], None]:
    def serve(h: Any, news: list[News]) -> None:
        h.sources[source] = [event(f"{source}-{n.number}", n.text(source), n.event().isoformat(),
                                   n.event(1).isoformat()) for n in news]
        h.source_fakes[source].feeds = {
            link: [f"{source}-{n.number}" for n in news if n.part == part] for link, part in zip(links, "ab")}
    return serve


def connect_calendar_links(h: Any) -> None:
    h.config["calendar_links"] = {"links": [{"name": "Football", "url": FOOTBALL, "kid": "Mia"},
                                            {"name": "Choir", "url": CHOIR, "kid": "Leo"}]}
    h.config["google_calendar"]["ics_include_calendar_links"] = True


def serve_wilma(h: Any, news: list[News]) -> None:
    h.sources["wilma"] = [msg("wilma", f"message:{n.number}", n.at.isoformat(), n.text("wilma"),
                              sender="Opettaja Virtanen", subject="Viesti", kid="Mia") for n in news]


def wilma_drops(h: Any, mp: pytest.MonkeyPatch) -> None:
    for n in WHERE_IT_DROPS:  # the lists are read, and the messages before it
        answers("wilma", ("messages", "read", str(n.number)),
                (1, {"status": "error", "code": "network", "message": "fetch failed"}))(h, mp)


def serve_whatsapp(h: Any, news: list[News]) -> None:
    h.sources["whatsapp"] = [msg("whatsapp", f"3EB0{n.number}", n.at.isoformat(), n.text("whatsapp"),
                                 sender="Äiti", chat="Leo piano", kid="Leo") for n in news]


def whatsapp_link_ends(h: Any, mp: pytest.MonkeyPatch) -> None:
    ended = h.home / "ended-link.json"
    ended.write_text(json.dumps({"paired": False, "connected_since": None, "last_connected": utc(NOW),
                                 "link_ended_at": utc(NOW)}))
    mp.setattr(linked_device, "status_file", lambda: ended)


def whatsapp_line_half_written(h: Any, mp: pytest.MonkeyPatch) -> None:
    """The store read while its last line is being written, up to the middle of a letter."""
    store = h.home / "half-written.jsonl"

    def keep(*records: dict[str, Any]) -> None:
        lines = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records).encode()
        store.write_bytes(lines[:lines.rindex("Ä".encode()) + 1])
    mp.setattr(linked_device, "store", lambda: store)
    mp.setattr(h.source_fakes["whatsapp"], "keep", keep)


def serve_eepos(h: Any, news: list[News]) -> None:
    """Each a is a lesson and each b a cancelled one, which is a Message."""
    h.sources["eepos"] = [eepos_entry(n.text("eepos"), n.event().date().isoformat(), students=(12,),
                                      canceled=n.part == "b") for n in news]


def connect_evaka(h: Any) -> None:
    with_evaka(h)
    # No reservations to make, whose deadline would be news of its own.
    h.source_fakes["evaka"].city("espoo").fixed_schedule = {EVAKA_MIA, EVAKA_LEO}


def serve_evaka(h: Any, news: list[News]) -> None:
    h.sources["evaka"] = [evaka_event(n.text("evaka"), n.event().date().isoformat(), children=(EVAKA_LEO,))
                          for n in news if n.part == "a"]
    h.source_fakes["evaka"].city("espoo").threads = [
        evaka_thread("Tiedote", n.text("evaka"), utc(n.at), children=(EVAKA_LEO,)) for n in news if n.part == "b"]


def serve_socialschools(h: Any, news: list[News]) -> None:
    h.sources["socialschools"] = [
        socialschools_event(n.number, n.text("socialschools"), utc(n.event()), utc(n.event(1))) if n.part == "a"
        else socialschools_post(n.number, "Nieuws", f"<p>{n.text('socialschools')}</p>", utc(n.at)) for n in news]


def serve_konnect(h: Any, news: list[News]) -> None:
    portal = h.source_fakes["konnect"].portal("mijnbso")
    h.sources["konnect"] = [{**konnect_planned(KONNECT_LEO, n.event().isoformat(), n.event(1).isoformat()),
                             "extraInfo": n.text("konnect")} for n in news if n.part == "a"]
    portal.conversations = [konnect_conversation("Bericht", f"<p>{n.text('konnect')}</p>", n.at.isoformat(),
                                                 children=(portal.children[1],)) for n in news if n.part == "b"]


def serve_local_files(h: Any, news: list[News]) -> None:
    h.sources["local_files"] = [local_message(n.at.isoformat(), n.text("local_files"), chat="Dance class")
                                for n in news]


def folder_goes(h: Any, mp: pytest.MonkeyPatch) -> None:
    """The folder is gone, as one on a drive that was unplugged; mended, it is made again."""
    fake = h.source_fakes["local_files"]
    shutil.rmtree(fake.folder())
    mp.setattr(fake, "made", False)
    mp.setattr(fake, "write", lambda *_a: None)


CASES: dict[str, Case] = {
    "gmail": Case(lambda h: None, serve_gmail, {  # in the harness's config already
        TIMES_OUT: Fails(gmail(lambda: TimeoutError("timed out")), "timed out"),
        REFUSED: Fails(lambda h, mp: mp.setattr(h.source_fakes["gmail"], "password", NEW_PASSWORD), "login failed"),
        DROPS: Fails(gmail(lambda: {str(n.number): imaplib.IMAP4.abort("socket error: EOF")
                                    for n in WHERE_IT_DROPS}), "socket error: EOF"),
        UNPARSEABLE: Fails(gmail(lambda: {str(n.number): b"" for n in WHERE_IT_DROPS}),
                           "a message couldn't be read", partly=True),
    }, lambda h: [APP_PASSWORD]),
    "myclub": Case(connect_myclub, serve_feeds("myclub", MYCLUB_LINKS, myclub_event), {
        TIMES_OUT: Fails(feeds("myclub", naming_the_link(requests.ConnectTimeout, MYCLUB_LINKS[0])),
                         "MyClub fetch failed for Mia (link 1): example.myclub.fi"),
        # A MyClub link is its own sign-in: a revoked one is refused.
        REFUSED: Fails(feeds("myclub", 403), "MyClub fetch failed for Mia (link 1): example.myclub.fi"),
        DROPS: Fails(feeds("myclub", None, naming_the_link(requests.ConnectionError, MYCLUB_LINKS[1])),
                     "MyClub fetch failed for Mia (link 2): uimaseura.myclub.fi", partly=True),
        UNPARSEABLE: Fails(feeds("myclub", CUT_OFF_ICAL), "MyClub iCal parse failed for Mia (link 1): ValueError"),
    }, lambda h: ["/ical/", "mia-football", "mia-swim"]),
    "calendar_link": Case(connect_calendar_links, serve_feeds("calendar_link", [FOOTBALL, CHOIR], calendar_link_event), {
        TIMES_OUT: Fails(feeds("calendar_link", naming_the_link(requests.ConnectTimeout, FOOTBALL)),
                         "Calendar link Football fetch failed: team.example.nimenhuuto"),
        # As MyClub's, a calendar link is its own sign-in.
        REFUSED: Fails(feeds("calendar_link", 403), "Calendar link Football fetch failed: team.example.nimenhuuto"),
        DROPS: Fails(feeds("calendar_link", None, naming_the_link(requests.ConnectionError, CHOIR)),
                     "Calendar link Choir fetch failed: choir.example.fi", partly=True),
        UNPARSEABLE: Fails(feeds("calendar_link", HTML), "Calendar link Football parse failed: ValueError"),
    }, lambda h: [TOKEN, "auth[", "/ical"]),
    "wilma": Case(lambda h: None, serve_wilma, {
        # () is the start of every command.
        TIMES_OUT: Fails(answers("wilma", (), subprocess.TimeoutExpired(["wilma"], 60)),
                         "wilma messages list --all-students --limit 30 timed out"),
        REFUSED: Fails(answers("wilma", (), (1, {"status": "error", "code": "login_failed",
                                                 "message": "Wilma didn't accept the saved login."})),
                       "login failed"),
        DROPS: Fails(wilma_drops, "a message couldn't be read", partly=True),
        UNPARSEABLE: Fails(answers("wilma", (), b'{"students": [{"student": {"studentNumber": "77'),
                           "wilma JSON parse failed"),
    }, lambda h: []),  # the wilma CLI keeps the password, which the program never has
    "whatsapp": Case(lambda h: None, serve_whatsapp, {
        TIMES_OUT: "the evening run reads the Linked Device's store on the computer's own disk, not WhatsApp",
        REFUSED: Fails(whatsapp_link_ends, "needs a new pairing"),
        DROPS: "the evening run has no connection to WhatsApp to lose: the Linked Device has, and a day "
               "without one is said in the Brief (test_nightly_whatsapp.py)",
        UNPARSEABLE: Fails(whatsapp_line_half_written, "'utf-8' codec can't decode"),
    }, lambda h: []),  # its pairing's keys are the Linked Device's own, which the run never reads
    "eepos": Case(with_eepos, serve_eepos, {
        TIMES_OUT: Fails(answers("eepos", ("emo", eepos.SIGN_IN), requests.ReadTimeout("read timed out")),
                         "emo.eepos.fi didn't answer (ReadTimeout)"),
        REFUSED: Fails(password_changed(eepos.secret_name("emo", "parent@example.com")), "login failed"),
        # After the sign-in and the students: the whole calendar is one answer.
        DROPS: Fails(answers("eepos", ("emo", "calendar-events/all-by-date-range"),
                             requests.ConnectionError("Connection aborted.")),
                     "emo.eepos.fi didn't answer (ConnectionError)"),
        UNPARSEABLE: Fails(answers("eepos", ("emo", "calendar-events/all-by-date-range"), (200, HTML)),
                           "emo.eepos.fi's calendar wasn't JSON"),
    }, lambda h: [EEPOS_PASSWORD, *h.source_fakes["eepos"]._cookies]),
    "evaka": Case(connect_evaka, serve_evaka, {
        TIMES_OUT: Fails(answers("evaka", ("espoo", evaka.SIGN_IN), requests.ReadTimeout("read timed out")),
                         "espoonvarhaiskasvatus.fi didn't answer (ReadTimeout)"),
        REFUSED: Fails(password_changed(evaka.secret_name("espoo", "parent@example.com")), "login failed"),
        DROPS: Fails(answers("evaka", ("espoo", "messages/received"), requests.ConnectionError("Connection aborted.")),
                     "espoonvarhaiskasvatus.fi didn't answer (ConnectionError)", partly=True),
        UNPARSEABLE: Fails(answers("evaka", ("espoo", "calendar-events"), (200, HTML)),
                           "espoonvarhaiskasvatus.fi's calendar wasn't JSON"),
    }, lambda h: [EVAKA_PASSWORD, *h.source_fakes["evaka"]._sessions]),
    "socialschools": Case(with_socialschools, serve_socialschools, {
        # Its API. Its sign-in page timing out has a test of its own below.
        TIMES_OUT: Fails(answers("socialschools", "useraccounts/current", requests.ReadTimeout("read timed out")),
                         "api.socialschools.eu didn't answer (ReadTimeout)"),
        REFUSED: Fails(password_changed(socialschools.secret_name(SOCIALSCHOOLS_USERNAME)), "login failed"),
        DROPS: Fails(answers("socialschools", "communityposts", requests.ConnectionError("Connection aborted.")),
                     "api.socialschools.eu didn't answer (ConnectionError)", partly=True),
        UNPARSEABLE: Fails(answers("socialschools", "useraccounts/current", (200, '{"userProfileId": 4242, "ro')),
                           "api.socialschools.eu's account wasn't JSON"),
    }, lambda h: [SOCIALSCHOOLS_PASSWORD, *h.source_fakes["socialschools"].tokens,
                  *h.source_fakes["socialschools"].refresh_tokens]),
    "konnect": Case(with_konnect, serve_konnect, {
        TIMES_OUT: Fails(answers("konnect", ("mijnbso", konnect.SIGN_IN), requests.ReadTimeout("read timed out")),
                         "mijnbso.ouderportaal.nl didn't answer (ReadTimeout)"),
        REFUSED: Fails(password_changed(konnect.secret_name("mijnbso", "parent@example.nl")), "login failed"),
        DROPS: Fails(answers("konnect", ("mijnbso", konnect.DATA + "logbook/overview"),
                             requests.ConnectionError("Connection aborted.")),
                     "mijnbso.ouderportaal.nl didn't answer (ConnectionError)", partly=True),
        UNPARSEABLE: Fails(answers("konnect", ("mijnbso", konnect.DATA + "children/"), (200, HTML)),
                           "mijnbso.ouderportaal.nl's list of children wasn't JSON"),
    }, lambda h: [KONNECT_PASSWORD, *h.source_fakes["konnect"]._tokens]),
    "local_files": Case(lambda h: h.config.update(local_files={"enabled": True}), serve_local_files, {
        TIMES_OUT: "it reads files on the computer's own disk, with no time limit",
        REFUSED: "a folder has no sign-in",
        DROPS: Fails(folder_goes, "the folder ~/ParentRecap/inbox does not exist"),
        UNPARSEABLE: "a file that can't be parsed is skipped and doctor names it, not the Brief (ADR 0044; "
                     "test_local_files_source.py): the Source itself was read",
    }, lambda h: []),
}


def case_of(source: str) -> Case:
    """The Source's entry in the table, whole, or a failure that says what to add."""
    case = CASES.get(source)
    if case is None:
        pytest.fail(f"The Source {source!r} is in the registry but not in this table. Add CASES[{source!r}] to "
                    f"{__name__}.py: how to connect it, its news for each evening, what of it is private, and "
                    f"for each of {', '.join(KINDS)} how its fake fails (Fails) or why that can't happen to it.")
    if missing := [f"{kind} ({what})" for kind, what in KINDS.items() if not case.failures.get(kind)]:
        pytest.fail(f"CASES[{source!r}].failures in {__name__}.py doesn't say what happens when "
                    f"{'; '.join(missing)}. Add how its fake fails (Fails), or in words why that can't happen to it.")
    return case


# ── The evenings

class Evenings:
    """A Household with every Source of the table connected, over evenings 0 to 3. `news` is what
    each Source has had so far."""

    def __init__(self, h: Any) -> None:
        self.h = h
        self.news: dict[str, list[News]] = {name: [] for name in CASES}
        h.config["summary_language"] = "en"
        h.model_reply = SAYS_SOMETHING  # so an evening with something new sends its Brief
        for case in CASES.values():
            case.connect(h)

    def run(self, n: int, new: dict[str, str]) -> tuple[list[Any], str]:
        """Evening `n`, on which each Source in `new` has the parts named, a, b or both: its mails
        and what the family was given, the messages the Brief was made from and the events in its
        .ics, which lists an event once."""
        for source, parts in new.items():
            self.news[source] += [News(n, part) for part in parts]
        for source, case in CASES.items():
            case.serve(self.h, self.news[source])
        mails, calls = len(self.h.sent), len(self.h.model_calls)
        with time_machine.travel(NOW + timedelta(days=n - 1), tick=False):
            assert self.h.run() == 0
        sent = self.h.sent[mails:]
        messages = [json.dumps(self.h.model_payload(i)["messages"], ensure_ascii=False)
                    for i in range(calls, len(self.h.model_calls))]
        events = [(mail.calendar() or b"").replace(b"\r\n ", b"").decode() for mail in sent]
        return sent, "\n".join(messages + events)

    def not_in(self, given: str, *sources: str, evening: int | None = None) -> list[str]:
        """The news of `sources`, of one evening or all, that isn't in what the family was `given`."""
        return [n.text(s) for s in sources for n in self.news[s]
                if evening in (None, n.evening) and n.text(s) not in given]

    def seen_but_not_given(self, source: str) -> set[str]:
        """The message ids the state has as seen of `source` that no evening's Brief was made from.
        An event has no such id: one wrongly marked as told is missing from the .ics once the
        Source works again."""
        given = {m["external_id"] for path in self.h.archive_dir.glob("*.raw.json")
                 for m in json.loads(path.read_text(encoding="utf-8"))["messages"] if m["source"] == source}
        return set(self.h.state()["seen_message_ids"].get(source, {})) - given


def says(text: str, source: str, failed: Fails, since: str | None = None) -> bool:
    """Whether the Brief's `text` says `source` failed as `failed` does, and since when if given."""
    read = "(?:only )?partly read" if failed.partly else "not read"
    when = f" since {re.escape(since)}" if since else "(?: since [^(]+)?"
    return bool(re.search(rf"{registry.label_of(source)} {read}{when} \({re.escape(failed.reason)}", text))


def assert_nothing_private(h: Any, case: Case, caplog: pytest.LogCaptureFixture) -> None:
    out = {"the log": caplog.text, "a Brief": "\n".join(f"{m.subject}\n{m.text}\n{m.html}" for m in h.sent)}
    for private in (NEW_PASSWORD, *case.private(h)):
        for where, text in out.items():
            assert private not in text, f"{private!r} is in {where}"


@pytest.fixture
def evenings(harness, caplog) -> Evenings:
    caplog.set_level(logging.INFO)
    return Evenings(harness)


every_failure = pytest.mark.parametrize("source, kind", [
    pytest.param(s.name, kind, id=f"{s.name}-{kind}") for s in registry.ALL for kind in KINDS])


def failure_of(source: str, kind: str) -> tuple[Case, Fails]:
    """The Source's case and how it fails, or the test skipped with why it can't."""
    case = case_of(source)
    failed = case.failures[kind]
    if isinstance(failed, str):
        pytest.skip(f"{source}, {KINDS[kind]}: {failed}")
    return case, failed


@every_failure
def test_the_others_news_still_comes_and_the_failed_source_s_when_it_works_again(evenings, harness, caplog,
                                                                                source, kind):
    case, failed = failure_of(source, kind)
    everyone, others = dict.fromkeys(CASES, "ab"), [s for s in CASES if s != source]
    _, given = evenings.run(0, everyone)
    assert evenings.not_in(given, *CASES) == []

    with pytest.MonkeyPatch.context() as mp:
        failed.breaks(harness, mp)
        for evening in (1, 2):
            [email], tonight = evenings.run(evening, everyone)

            assert evenings.not_in(tonight, *others, evening=evening) == []
            assert len(evenings.not_in(tonight, source, evening=evening)) == (1 if failed.partly else 2)
            assert says(email.text, source, failed), email.text
            assert failed.partly or f"{registry.label_of(source)} 0 " in email.text  # counted as nothing read
            assert email.text.count(" read (") + email.text.count(" read since ") == 1  # no other Source
            assert evenings.seen_but_not_given(source) == set()
            given += tonight
    unread = evenings.not_in(given, source)
    assert kind != TIMES_OUT or "trying once more" in caplog.text

    [email], tonight = evenings.run(3, everyone)

    assert [text for text in unread if text not in tonight] == []
    assert evenings.not_in(tonight, *CASES, evening=3) == []
    assert "⚠️" not in email.text
    assert_nothing_private(harness, case, caplog)


@every_failure
def test_on_quiet_nights_the_second_evening_tells_it_and_its_news_comes_when_it_works_again(
        evenings, harness, caplog, source, kind):
    case, failed = failure_of(source, kind)
    evenings.run(0, dict.fromkeys(CASES, "ab"))

    with pytest.MonkeyPatch.context() as mp:
        failed.breaks(harness, mp)
        first, _ = evenings.run(1, {source: "b"})  # where the connection drops; what it still reads isn't new
        assert first == []
        second, _ = evenings.run(2, {})
        assert len(second) == 1, f"no short Brief said on the second quiet evening that {source} can't be read"
        [short] = second

        assert says(short.text, source, failed, since="Sun 27 Sep 21:00"), short.text
        assert short.text.count("\n• ") == 1  # no other Source
        assert evenings.seen_but_not_given(source) == set()

    [_], tonight = evenings.run(3, {})

    assert evenings.not_in(tonight, source, evening=1) == []
    assert_nothing_private(harness, case, caplog)


@pytest.mark.parametrize("error", [requests.ReadTimeout, requests.ConnectionError])
def test_social_schools_sign_in_page_timing_out_is_not_told_as_a_refused_password(evenings, harness, error):
    # Its host name, login.socialschools.eu, was once taken for a failed login (#1406).
    evenings.run(0, dict.fromkeys(CASES, "ab"))
    fails = Fails(answers("socialschools", socialschools.AUTHORIZE, error("no answer")),
                  f"login.socialschools.eu didn't answer ({error.__name__})")
    with pytest.MonkeyPatch.context() as mp:
        fails.breaks(harness, mp)
        first, _ = evenings.run(1, {})
        [short], _ = evenings.run(2, {})  # the short Brief, which says what to do about it

    assert first == []
    assert says(short.text, "socialschools", fails), short.text
    assert "login failed" not in short.text and "re-authorize" not in short.text


# ── Known bugs the table found, each to be fixed in an issue of its own
# The run that found them couldn't open issues, so a reason without a number gives the title its issue is to have.

@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "linked_device.records fails on the whole store when one line stops in the middle of a letter, and nothing "
    "ever prunes that line. Found in #1400; its issue: \"One WhatsApp line cut in the middle of a letter stops "
    "WhatsApp for good\""))
def test_whatsapp_s_later_messages_come_though_the_linked_device_was_stopped_writing_one(evenings):
    evenings.run(0, dict.fromkeys(CASES, "ab"))
    with linked_device.store().open("ab") as store:
        store.write('{"id": "3EB0799", "sender": "Ä'.encode()[:-1])

    _, given = evenings.run(1, {"whatsapp": "ab"})  # the first shares the stopped line, so it may be lost

    assert News(1, "b").text("whatsapp") in given


# ── A Source added without its place in the table

def test_a_source_without_a_case_fails_saying_what_to_add():
    with pytest.raises(pytest.fail.Exception, match=r"Add CASES\['schoolapp'\] .*times-out, sign-in-refused"):
        case_of("schoolapp")


def test_a_case_without_one_of_the_failures_fails_saying_which(monkeypatch):
    gmail_case = CASES["gmail"]
    without = {kind: f for kind, f in gmail_case.failures.items() if kind != DROPS}
    monkeypatch.setitem(CASES, "gmail", Case(gmail_case.connect, gmail_case.serve, without, gmail_case.private))
    with pytest.raises(pytest.fail.Exception, match="drops-partway .its connection drops after some items"):
        case_of("gmail")
