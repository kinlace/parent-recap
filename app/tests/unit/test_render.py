"""The evening run's render core on its own: each golden night's Brief, as written, in; the mails
and iMessages each Recipient gets out, compared to the same golden files the end-to-end nights
make. The Briefs are the nights' model replies (nights.py) with the Sources their refs cite. Beside
them, single pieces of a Brief on their own: the events' order and .ics files, and the Don't Forget
block of re-reminders (#1053)."""
from __future__ import annotations

import copy
import dataclasses
import html
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from urllib.parse import parse_qs, urlsplit

from conftest import NOW, TZ, html_for_golden, ics_files_for_golden, ics_for_golden, without_unread_note
from fake_system import LINUX
from nights import ENGLISH_REPLY, normal_night

from family_brief import brief_text, recent_weeks, render, update, week_ahead
from family_brief.brief import Brief, PersonalNote, parse
from family_brief.brief_text import TEXT, BriefText, recommend_link, video_help
from family_brief.actions import ics as ics_action
from family_brief.collectors.base import CalendarEvent, Message
from family_brief.summarize import extract_calendar_events

DATE = "2026-09-27"
STAMP = NOW.astimezone(timezone.utc)
PARENT, PARTNER = "parent@example.com", "partner@example.com"
COVERAGE = {"gmail": {"count": 2, "error": None}, "myclub": {"count": 1, "error": None},
            "wilma": {"count": 1, "error": None}, "whatsapp": {"count": 2, "error": None}}


def written(reply: dict, sources: dict[str, str]) -> Brief:
    """`reply` as the run hands it on: each Action Item and event with the Sources its refs cite,
    each Action Item with the links to its emails,
    and, since the golden nights are a Sunday's, the Week Ahead made from it (ADR 0053)."""
    brief = parse(copy.deepcopy(reply))
    for kid in brief.kids:
        for a in kid.action_items:
            a.source = sorted({sources[r] for r in a.refs or []})
            a.ref_links = {r: f"https://mail.google.com/mail/u/0/#search/rfc822msgid:{r}@mail.gmail.com"
                           for r in a.refs or [] if sources[r] == "gmail"}
    for ev in brief.events:
        assert ev.refs
        ev.external_id, ev.source = ev.refs[0], sources[ev.refs[0]]
    events = lambda b: extract_calendar_events(b, TZ, "")  # noqa: E731
    brief.week = week_ahead.items(week_ahead.week_after(date.fromisoformat(DATE)), [], brief, events(brief), [],
                                  kid_called=lambda kid: kid, household=[t.household for t in TEXT.values()],
                                  reminders=[], model_events=events)
    return brief


def the_normal_night(language: str) -> tuple[dict, dict[str, str]]:
    """The normal night's reply in `language`, and the Source of each Message it may cite."""
    night = SimpleNamespace(config={})
    normal_night(night, language)
    sources = {m.external_id: m.source for got in night.sources.values() for m in got if isinstance(m, Message)}
    return night.model_reply, sources


def brief_of(brief: Brief, t: BriefText, **more) -> render.Night:
    """Tonight's Night for `brief`, its model-written events attached as .ics, as in ics mode, from
    Parent Recap's own address, which says to write to the setup parent (ADR 0032)."""
    events = extract_calendar_events(brief, TZ, t.untitled)
    created = [{"title": e.title, "start": e.start_iso(), "kid": e.kid, "location": e.location,
                "description": e.description} for e in events]  # as the run lists them
    return render.Night(**{"date": DATE, "tz": TZ, "t": t, "assistant": "Claude", "brief": brief,
                           "coverage": COVERAGE, "created": created, "ics_events": events, "stamp": STAMP,
                           "write_to": PARENT, **more})


def mails(out: list[render.Outgoing]) -> list[render.Mail]:
    assert all(isinstance(o, render.Mail) for o in out)
    return out  # type: ignore[return-value]


def check(golden, name: str, mail: render.Mail, ics: bool = False) -> None:
    golden(f"{name}.txt", mail.text)
    golden(f"{name}.html", html_for_golden(mail.html))
    if ics:
        golden(f"{name}.ics", ics_files_for_golden(mail.attachments))


@pytest.mark.parametrize("language", ["en", "zh", "fi"])
def test_normal_night(golden, language):
    reply, sources = the_normal_night(language)
    t = TEXT[language]
    night = brief_of(written(reply, sources), t)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT, PARTNER], night.brief)], []))

    assert (mail.subject, mail.to) == ("Parent Recap · 2026-09-27", [PARENT, PARTNER])
    check(golden, f"normal_night.{language}", mail, ics=True)


HELD_BACK = [
    render.HeldBack("gmail", "Koulupsykologi Laine", "Leon koulunkäynti",
                    "https://mail.google.com/mail/u/0/#search/rfc822msgid:selvitys-12@kilo.example.fi"),
    render.HeldBack("wilma", "Opettaja Virtanen", "Välituntitilanne",
                    "https://espoo.inschool.fi/!7731905/messages/812"),
    render.HeldBack("whatsapp", "李妈妈", "3B parents", None, group_first=True),
]


@pytest.mark.parametrize("language", ["en", "zh", "fi"])
def test_held_back_night(golden, language):
    reply, sources = the_normal_night(language)
    t = TEXT[language]
    coverage = {**COVERAGE, "gmail": {"count": 3, "error": None}, "wilma": {"count": 2, "error": None},
                "whatsapp": {"count": 3, "error": None}}
    night = brief_of(written(reply, sources), t, coverage=coverage, held_back=HELD_BACK)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT, PARTNER], night.brief)], []))

    check(golden, f"held_back.{language}", mail)


# A night's Personal Notes (#1226), as personal_notes.complete leaves them: the model's summary of
# a message to the Household about Mia, the program's line for one the model left out, and one held
# back from the AI, which says so.
WILMA_LINK = "https://espoo.inschool.fi/!7731905/messages/{}"
SUMMARY = {"en": "The teacher says Mia has worked very well in maths this autumn and helps others in group work.",
           "zh": "老师说米娅这学期数学学得很好，小组活动时也常帮助同学。",
           "fi": "Opettaja kertoo, että Mia on tehnyt syksyllä hienoa työtä matematiikassa ja auttaa muita ryhmätöissä."}


def personal(language: str) -> list[PersonalNote]:
    return [
        PersonalNote("Mia", SUMMARY[language], refs=["message:4411"], sender="Mattila Olli", source="wilma",
                     link=WILMA_LINK.format(4411)),
        PersonalNote("Mia", "Retkipäivän lupalappu", refs=["message:4412"], sender="Laine Maija", source="wilma",
                     link=WILMA_LINK.format(4412), by_program=True),
        PersonalNote("Leo", "", refs=["message:6630"], sender="Koskinen Pia", source="wilma",
                     link=WILMA_LINK.format(6630), by_program=True, held_back=True),
    ]


@pytest.mark.parametrize("language", ["en", "zh", "fi"])
def test_personal_notes_night(golden, language):
    reply, sources = the_normal_night(language)
    t = TEXT[language]
    brief = written(reply, sources)
    brief.personal = personal(language)
    night = brief_of(brief, t, held_back=HELD_BACK[:1])

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT, PARTNER], night.brief)], []))

    # First of all, above the Held-back Messages, each with who wrote it and where to read it.
    assert mail.text.index(t.personal_notes) < mail.text.index(t.held_back) < mail.text.index(t.action_items)
    assert f"• Mia · Wilma · Mattila Olli\n  {SUMMARY[language]}\n  {WILMA_LINK.format(4411)}" in mail.text
    assert f"• Leo · Wilma · Koskinen Pia\n  {t.personal_held_back.format(assistant='Claude')}" in mail.text
    assert f'<a href="{WILMA_LINK.format(6630)}">' in mail.html
    check(golden, f"personal_notes.{language}", mail)


RECENT = {"en": ("Apply to the music class for next year", "Parents' evening at 18 in the canteen"),
          "zh": ("申请明年的音乐班", "18点在食堂开家长会"),
          "fi": ("Haku ensi vuoden musiikkiluokalle", "Vanhempainilta klo 18 ruokalassa")}


@pytest.mark.parametrize("language", ["en", "zh", "fi"])
def test_first_brief_with_recent_weeks(golden, language):
    t = TEXT[language]
    apply, evening = RECENT[language]
    link = WILMA_LINK.format
    recent = recent_weeks.RecentWeeks(
        [recent_weeks.Entry(apply, "Mia", date(2026, 9, 14), link(4301), signup=True),
         recent_weeks.Entry(apply + " <2>", None, date(2026, 9, 15), None, date(2026, 10, 9), signup=True),
         *(recent_weeks.Entry(evening, "Leo", date(2026, 9, 10), link(4310 + n), date(2026, 10, 6))
           for n in range(recent_weeks.SHOWN))],
        [recent_weeks.OneKid("Leo", date(2026, 9, 18), link(4320))])
    night = brief_of(Brief(recent_weeks=recent), t, created=[], ics_events=[])

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    assert not render.nothing_to_show(night)
    assert t.recent_weeks_note in mail.text
    assert mail.text.index(t.recent_weeks_no_deadline) < mail.text.index(evening)
    assert t.week_more.format(n=2) in mail.text
    check(golden, f"recent_weeks.{language}", mail)


def test_a_personal_note_alone_is_something_to_send():
    night = brief_of(Brief(personal=personal("en")[2:]), TEXT["en"], created=[], ics_events=[])

    assert not render.nothing_to_show(night)


# The coverage of a night the Linked Device needed a new pairing, since a time or not
NEEDS_PAIRING = {"count": 0, "error": "needs a new pairing", "since": "2026-09-25T14:05:00+03:00"}


@pytest.mark.parametrize("language, line", [
    ("en", "⚠️ WhatsApp not read since Fri 25 Sep 14:05 (needs a new pairing). Today's Brief may be "
           "incomplete."),
    ("zh", "⚠️ WhatsApp 自 9月25日 周五 14:05 起没读到（需要重新关联设备），今天的日报可能缺这一块。"),
    ("fi", "⚠️ WhatsApp on jäänyt lukematta pe 25.9. klo 14.05 lähtien (laite on linkitettävä uudelleen). "
           "Tämänpäiväisesta koosteesta voi puuttua jotain."),
])
def test_a_linked_device_that_needs_a_new_pairing_is_not_read_since_then(language, line):
    reply, sources = the_normal_night(language)
    t = TEXT[language]
    night = brief_of(written(reply, sources), t, coverage={**COVERAGE, "whatsapp": NEEDS_PAIRING})

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    assert without_unread_note(mail.text).endswith("\n" + line)


@pytest.mark.parametrize("language, lines", [
    ("en", "📥 Read today: MyClub 1 event · Wilma 2 messages\n"
           "WhatsApp, Calendar links and Gmail aren't read in the hosted version."),
    ("zh", "📥 今天读取：MyClub 1 个日程 · Wilma 2 条\n托管版不读取 WhatsApp，日历链接 和 Gmail。"),
    ("fi", "📥 Luettu tänään: MyClub 1 tapahtuma · Wilma 2 viestiä\n"
           "WhatsApp, Kalenterilinkit ja Gmail eivät ole mukana ylläpidetyssä versiossa."),
])
def test_a_hosted_household_s_coverage_line_names_every_source_it_can_t_have(system, language,
                                                                              lines):
    system.profile = LINUX
    reply, sources = the_normal_night(language)
    t = TEXT[language]
    coverage = {"myclub": {"count": 1, "error": None}, "wilma": {"count": 2, "error": None}}
    night = brief_of(written(reply, sources), t, coverage=coverage, hosted=True)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    assert without_unread_note(mail.text).endswith("\n" + lines)
    assert html.escape(lines.splitlines()[-1]) in mail.html


@pytest.mark.parametrize("language, line", [
    ("en", "WhatsApp and Calendar links aren't read in the hosted version."),
    ("zh", "托管版不读取 WhatsApp 和 日历链接。"),
    ("fi", "WhatsApp ja Kalenterilinkit eivät ole mukana ylläpidetyssä versiossa."),
])
def test_a_source_a_hosted_household_read_tonight_is_not_named_as_unread(system, language, line):
    system.profile = LINUX
    reply, sources = the_normal_night(language)
    t = TEXT[language]
    # The maintainers set up Eepos and eVaka by hand for a Hosted Household, as its sign-up can't
    # yet (#755, #768).
    coverage = {"gmail": {"count": 1, "error": None}, "wilma": {"count": 2, "error": None},
                "eepos": {"count": 3, "error": None}, "evaka": {"count": 4, "error": None}}
    night = brief_of(written(reply, sources), t, coverage=coverage, hosted=True)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    assert without_unread_note(mail.text).endswith("\n" + line)


def test_a_family_s_own_computer_names_no_source_as_unread_in_the_hosted_version():
    reply, sources = the_normal_night("en")
    t = TEXT["en"]
    coverage = {"myclub": {"count": 1, "error": None}, "wilma": {"count": 2, "error": None}}
    night = brief_of(written(reply, sources), t, coverage=coverage)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    assert without_unread_note(mail.text).endswith("📥 Read today: MyClub 1 event · Wilma 2 messages")


def test_one_never_paired_since_an_unknown_time_is_not_read_for_that_reason():
    reply, sources = the_normal_night("en")
    t = TEXT["en"]
    night = brief_of(written(reply, sources), t, coverage={**COVERAGE, "whatsapp": {**NEEDS_PAIRING, "since": None}})

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    assert without_unread_note(mail.text).endswith(
        "\n⚠️ WhatsApp not read (needs a new pairing). Today's Brief may be incomplete.")


def test_a_night_nothing_could_be_read_says_to_pair_again():
    t = TEXT["en"]

    [mail] = mails(render.nothing_read({**NOTHING_READ, "whatsapp": NEEDS_PAIRING}, DATE, "Claude", t,
                                       [(t, [PARENT])], None, []))

    assert mail.text.endswith("\n• WhatsApp: needs a new pairing. Tell Claude “pair WhatsApp again” to fix it."
                              "\n\nParent Recap, running on your own computer\nChange settings: "
                              "https://github.com/kinlace/parent-recap/blob/stable/README.md#change-settings"
                              f"\nRecommend to other parents: {recommend_link(t)}")


def fallback(t: BriefText) -> Brief:
    """The rule-based Brief the run writes when the model fails: the normal night's Messages."""
    def at(month: int, day: int, hour: int, minute: int) -> str:
        return t.message_time.format(month=month, day=day, hour=hour, minute=minute)

    def group(kid: str, source: str, *lines: str) -> list[str]:
        return [f"**{kid} · {source}**{t.fallback_count.format(count=t.messages(len(lines)))}",
                *(f"  • {line}" for line in lines), ""]
    digest = [t.fallback_header, "",
              *group("Leo", "whatsapp", f"{at(9, 27, 18, 2)} Anna (piano): Piano lesson moves to Wednesday 17:30 this week"),
              *group("Mia", "whatsapp", f"{at(9, 27, 19, 45)} Parent rep: Remember reissuvihko signatures 🙏"),
              *group("Mia", "wilma", f"{at(9, 27, 12, 0)} Opettaja Virtanen: Koe 5.10."),
              *group(t.unsorted, "gmail", f"{at(9, 27, 8, 15)} teacher.3b@kilo.example.fi: Retki Nuuksioon to 1.10.",
                     f"{at(9, 27, 10, 40)} office@kilo.example.fi: Valokuvaus ke 30.9.")]
    return Brief("\n".join(digest))


@pytest.mark.parametrize("language", ["en", "zh", "fi"])
def test_night_the_model_failed(golden, language):
    t = TEXT[language]
    night = brief_of(fallback(t), t, model_wrote=False)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT, PARTNER], night.brief)], []))

    check(golden, f"model_failed.{language}", mail)
    assert not mail.attachments


@pytest.mark.parametrize("language", ["en", "zh", "fi"])
def test_night_the_computer_slept_through(golden, language):
    reply, sources = the_normal_night(language)
    t = TEXT[language]
    night = brief_of(written(reply, sources), t, slept=True)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT, PARTNER], night.brief)], []))

    check(golden, f"slept.{language}", mail)
    assert mail.text.split("\n")[2] == t.slept  # under the heading, before the Brief


def test_a_note_that_the_computer_slept_alone_is_nothing_to_send():
    t = TEXT["en"]

    assert render.nothing_to_show(brief_of(Brief(), t, slept=True))


def test_a_catch_up_that_also_slept_says_both_the_catch_up_first():
    reply, sources = the_normal_night("en")
    t = TEXT["en"]
    night = brief_of(written(reply, sources), t, slept=True, caught_up=True)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    assert mail.text.split("\n")[2:4] == [t.caught_up, t.slept]
    assert t.caught_up in mail.html


def test_a_note_that_the_brief_catches_up_alone_is_nothing_to_send():
    assert render.nothing_to_show(brief_of(Brief(), TEXT["en"], caught_up=True))


def test_a_note_of_the_evening_s_update_alone_is_nothing_to_send():
    # The next Brief that is sent says it (#916).
    note = update.BriefNote(updated="0.20.0", first=True, failed="0.21.0", running="0.20.0")
    assert render.nothing_to_show(brief_of(Brief(), TEXT["en"], update=note))


NOTHING_READ = {
    "gmail": {"count": 0, "error": "b'[AUTHENTICATIONFAILED] Invalid credentials (Failure)'"},
    "myclub": {"count": 0, "error": "MyClub fetch failed for Mia: example.myclub.fi: OSError"},
    "wilma": {"count": 0, "error": "wilma: request timed out"},
    "whatsapp": {"count": 0, "error": "[Errno 1] Operation not permitted"},
}


@pytest.mark.parametrize("language", ["en", "zh", "fi"])
def test_night_no_source_could_be_read(golden, language):
    t = TEXT[language]

    [mail] = mails(render.nothing_read(NOTHING_READ, DATE, "Claude", t, [(t, [PARENT, PARTNER])], PARENT, []))

    assert (mail.subject, mail.to) == ("Parent Recap · 2026-09-27", [PARENT, PARTNER])
    check(golden, f"nothing_read.{language}", mail)


@pytest.mark.parametrize("error", [
    "login.socialschools.eu didn't answer (ReadTimeout)",
    "login.socialschools.eu didn't answer (ConnectionError)",
    "login.socialschools.eu answered HTTP 503",
    "a sign-in didn't work at login.example.nl: login.example.nl didn't answer (ReadTimeout) "
    "[the sign-in as login@example.nl]",
    "HTTPSConnectionPool(host='login.example.fi', port=443): Max retries exceeded with url: /auth/login?next=/",
    "GET https://example.fi/login timed out",
    "https://example.fi/auth/login_failed: HTTP 500",
    "my-login.example.fi: OSError",
])
def test_login_in_a_host_name_or_a_url_is_not_a_refused_password(error):
    assert render.problem(error) == "other"


@pytest.mark.parametrize("error", [
    "b'[AUTHENTICATIONFAILED] Invalid credentials (Failure)'",
    "login failed at login.socialschools.eu",
    "login failed at login.socialschools.eu: no password in the Keychain",
    "a sign-in didn't work at espoo.eepos.fi: login failed at espoo.eepos.fi [the sign-in as parent@example.com]",
    "wilma messages list failed: login_failed: Wilma didn't accept the saved login (has the password changed?).",
    "Wilma login failed",
    "wilma messages list failed: not_logged_in: No saved Wilma login. Run `wilma login`, or set WILMA_TENANT.",
])
def test_a_failed_login_is_told_as_one_whatever_host_it_names(error):
    assert render.problem(error) == "login"


STILL_FAILING = {  # each kind of line: a login, one Message, a part of a Source, a pairing
    "gmail": {**NOTHING_READ["gmail"], "since": "2026-09-26T21:00:00+03:00"},
    "wilma": {"count": 0, "error": "a message couldn't be read: wilma 77 (KeyError)",
              "since": "2026-09-25T21:00:00+03:00"},
    "evaka": {"count": 2, "error": "messages: HTTP 500", "since": "2026-09-24T21:00:00+03:00"},
    "whatsapp": {"count": 0, "error": "needs a new pairing", "since": "2026-09-23T08:30:00+03:00"},
}


@pytest.mark.parametrize("language", ["en", "zh", "fi"])
def test_quiet_night_a_source_keeps_failing(golden, language):
    t = TEXT[language]

    [mail] = mails(render.still_failing(STILL_FAILING, DATE, "Claude", t, [(t, [PARENT, PARTNER])], PARENT, []))

    assert (mail.subject, mail.to) == ("Parent Recap · 2026-09-27", [PARENT, PARTNER])
    check(golden, f"still_failing.{language}", mail)


HOSTED_FIXES = {  # in each language: a login on a first night and one that lasts, then any other error on each
    "en": ("• Wilma: login failed. If you changed your Wilma password, give Parent Recap the new one here: "
           "https://gateway.parentrecap.com/signin",
           "• MyClub: MyClub fetch failed for Mia: example.myclub.fi: OSError. This may fix itself. If it "
           "happens again, write to hello@parentrecap.com.",
           "• eVaka only partly read since Thu 24 Sep 21:00 (macOS permission denied). Write to "
           "hello@parentrecap.com and we'll find out why."),
    "zh": ("• Wilma：登录失败。如果你改过 Wilma 的密码，请在这里填上新密码：https://gateway.parentrecap.com/signin",
           "• MyClub：MyClub fetch failed for Mia: example.myclub.fi: OSError。可能会自己恢复。如果再次出现，"
           "请写信给 hello@parentrecap.com。",
           "• eVaka 自 9月24日 周四 21:00 起只读到一部分（macOS 权限被拒绝）。请写信给 hello@parentrecap.com，"
           "我们来查原因。"),
    "fi": ("• Wilma: kirjautuminen epäonnistui. Jos olet vaihtanut salasanasi (Wilma), anna uusi Parent "
           "Recapille täällä: https://gateway.parentrecap.com/signin",
           "• MyClub: MyClub fetch failed for Mia: example.myclub.fi: OSError. Tämä voi korjaantua itsestään. "
           "Jos ongelma toistuu, kirjoita osoitteeseen hello@parentrecap.com.",
           "• eVaka on luettu vain osittain to 24.9. klo 21.00 lähtien (macOS ei antanut käyttöoikeutta). "
           "Kirjoita osoitteeseen hello@parentrecap.com, niin selvitämme syyn."),
}


@pytest.mark.parametrize("language", ["en", "zh", "fi"])
def test_a_hosted_household_s_short_briefs_send_it_to_the_maintainers_not_an_assistant(language):
    t = TEXT[language]
    login, other, lasting = HOSTED_FIXES[language]
    unread = {"wilma": {"count": 0, "error": "wilma login failed"}, "myclub": NOTHING_READ["myclub"]}
    failing = {"wilma": {**unread["wilma"], "since": "2026-09-23T21:00:00+03:00"},
               "evaka": {"count": 2, "error": "Permission denied", "since": "2026-09-24T21:00:00+03:00"}}
    readers = [(t, [PARENT])]

    [first] = mails(render.nothing_read(unread, DATE, "Claude", t, readers, PARENT, [], hosted=True))
    [again] = mails(render.still_failing(failing, DATE, "Claude", t, readers, PARENT, [], hosted=True))

    assert f"\n{login}\n{other}\n" in first.text
    assert f"\n{lasting}\n" in again.text and t.hosted_fix_login.format(
        source="Wilma", link=SIGNIN) in again.text
    for mail in (first, again):
        assert SIGNIN_LINK in mail.html
        for body in (mail.text, mail.html):
            assert "Claude" not in body and PARENT not in body


SIGNIN = "https://gateway.parentrecap.com/signin"  # the page that replaces a sign-in (ADR 0067)
SIGNIN_LINK = f'<a href="{SIGNIN}"'
REFUSED = {  # each Source whose refused sign-in a Hosted Household replaces itself, as it is refused
    "wilma": "wilma messages list failed: login_failed: Wilma didn't accept the saved login",
    "eepos": "a sign-in didn't work at emo.eepos.fi: login failed at emo.eepos.fi",
    "evaka": "login failed at espoonvarhaiskasvatus.fi",
}


@pytest.mark.parametrize("language", list(TEXT))
def test_a_hosted_household_s_brief_links_each_refused_sign_in_to_the_page_in_every_language(language):
    reply, sources = the_normal_night("en")
    coverage = COVERAGE | {s: {"count": 0, "error": e} for s, e in REFUSED.items()}
    t = TEXT[language]
    night = brief_of(written(reply, sources), t, coverage=coverage, hosted=True)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    for source in ("Wilma", "Eepos", "eVaka"):
        assert f"\n{t.hosted_fix_login.format(source=source, link=SIGNIN)}\n" in mail.text
    assert mail.html.count(SIGNIN_LINK) == 3


@pytest.mark.parametrize("hosted, source, error", [
    (False, "wilma", REFUSED["wilma"]),  # a Household on its own computer signs in again there
    (True, "wilma", "wilma: request timed out"),  # not refused
    (True, "gmail", NOTHING_READ["gmail"]["error"]),  # not one the page replaces
])
def test_no_other_brief_links_to_the_page_that_replaces_a_sign_in(hosted, source, error):
    reply, sources = the_normal_night("en")
    coverage, t = COVERAGE | {source: {"count": 0, "error": error}}, TEXT["en"]
    night = brief_of(written(reply, sources), t, coverage=coverage, hosted=hosted)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))
    [short] = mails(render.nothing_read({source: coverage[source]}, DATE, "Claude", t, [(t, [PARENT])],
                                        PARENT, [], hosted=hosted))

    for m in (mail, short):
        assert SIGNIN not in m.text and SIGNIN not in m.html


@pytest.mark.parametrize("language", ["en", "zh", "fi"])
def test_a_hosted_household_s_calendar_warning_sends_it_to_the_maintainers(language):
    reply, sources = the_normal_night(language)
    t = TEXT[language]
    night = brief_of(written(reply, sources), t, calendar_problem=("expired", ""), hosted=True)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    assert t.calendar_expired + t.hosted_fix_failing.format(address="hello@parentrecap.com") in mail.text
    assert t.reauth.format(assistant="Claude").strip() not in mail.text


HOSTED_CUT_OFF = {
    "en": "⚠️ Claude's reply today was cut off, so this Brief may be missing some items. Check today's "
          "messages where they came from. If this happens again, write to hello@parentrecap.com.",
    "zh": "⚠️ 今天 Claude 的回复不完整，这份日报可能漏了几条。请到原处查看今天的消息。如果再次出现，"
          "请写信给 hello@parentrecap.com。",
    "fi": "⚠️ Claude-avustajan vastaus jäi tänään kesken, joten koosteesta voi puuttua joitakin kohtia. "
          "Tarkista tämänpäiväiset viestit alkuperäisestä lähteestä. Jos ongelma toistuu, kirjoita osoitteeseen "
          "hello@parentrecap.com.",
}


@pytest.mark.parametrize("language", ["en", "zh", "fi"])
def test_a_hosted_household_s_cut_off_brief_does_not_name_the_archive(language):
    reply, sources = the_normal_night(language)
    t = TEXT[language]
    night = brief_of(written(reply, sources), t, incomplete=True, hosted=True)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))
    first = render.preview(night)

    note, local = HOSTED_CUT_OFF[language], t.reply_incomplete.format(assistant="Claude")
    for text in (mail.text, first["text"], night.text()):
        assert text.split("\n")[2] == note and local not in text
    for page in (mail.html, first["html"]):
        assert f"<p style='color:#a33'>{html.escape(note)}</p>" in page and html.escape(local) not in page


def test_night_no_source_could_be_read_reaches_imessage_in_the_brief_language():
    zh, en = TEXT["zh"], TEXT["en"]

    out = render.nothing_read(NOTHING_READ, DATE, "Claude", zh, [(en, [PARTNER])], PARENT, ["+358401234567"])

    [mail, imessage] = out
    assert mail.to == [PARTNER] and "No Source could be read today" in mail.text
    assert imessage == render.IMessage(["+358401234567"], imessage.text)
    assert "今天所有信息源都没读到" in imessage.text


def test_night_in_two_languages(golden):
    reply, sources = the_normal_night("zh")
    zh, en = TEXT["zh"], TEXT["en"]
    night = brief_of(written(reply, sources), zh)
    translated = written(ENGLISH_REPLY, sources)
    events = {(e.title, e.start_iso()): te for e, te in
              zip(night.ics_events, extract_calendar_events(translated, TZ, en.untitled))}

    first, partner = mails(render.brief(night, [render.Version(zh, [PARENT], night.brief),
                                                render.Version(en, [PARTNER], translated, events)], []))

    assert (first.to, partner.to) == ([PARENT], [PARTNER])
    check(golden, "normal_night.zh", first, ics=True)
    check(golden, "two_languages.en", partner, ics=True)


def test_night_its_translation_failed(golden):
    reply, sources = the_normal_night("zh")
    zh = TEXT["zh"]
    night = brief_of(written(reply, sources), zh)
    failed = render.Version(zh, [PARTNER], night.brief, translation_note=TEXT["en"].translation_failed)

    first, partner = mails(render.brief(night, [render.Version(zh, [PARENT], night.brief), failed], []))

    check(golden, "normal_night.zh", first)
    check(golden, "failed_translation.en", partner)
    golden("normal_night.zh.ics", ics_files_for_golden(partner.attachments))


def every_kind(t: BriefText, hosted: bool) -> dict[str, tuple[str, str]]:
    """Each kind of Brief, by name, as its first Recipient gets it, text and HTML: the normal one,
    the fallback list, the nothing-read one and the first one, from setup."""
    reply, sources = the_normal_night("en")
    normal = brief_of(written(reply, sources), t, hosted=hosted)
    failed = brief_of(fallback(t), t, model_wrote=False, hosted=hosted)
    [normal_mail] = mails(render.brief(normal, [render.Version(t, [PARENT], normal.brief)], []))
    [failed_mail] = mails(render.brief(failed, [render.Version(t, [PARENT], failed.brief)], []))
    [nothing] = mails(render.nothing_read(NOTHING_READ, DATE, "Claude", t, [(t, [PARENT])], PARENT, [],
                                          hosted))
    first = render.preview(normal)
    return {"normal": (normal_mail.text, normal_mail.html), "fallback": (failed_mail.text, failed_mail.html),
            "nothing read": (nothing.text, nothing.html), "first": (first["text"], first["html"])}


@pytest.mark.parametrize("language, hosted, line", [
    ("en", False, "Parent Recap, running on your own computer"),
    ("zh", False, "Parent Recap，在你家的电脑上运行"),
    ("fi", False, "Parent Recap, joka toimii omalla tietokoneellasi"),
    ("en", True, "Parent Recap hosted version, running on the parentrecap.com server"),
    ("zh", True, "Parent Recap 托管版，在 parentrecap.com 的服务器上运行"),
    ("fi", True, "Parent Recapin ylläpidetty versio, joka toimii parentrecap.com-palvelimella"),
])
def test_every_kind_of_brief_ends_saying_which_version_sent_it(language, hosted, line):
    t = TEXT[language]
    other = t.runs_on_own_computer if hosted else t.runs_hosted

    for kind, (text, page) in every_kind(t, hosted).items():
        end = text.rsplit("\n\n", 1)[1]
        assert end.startswith(line + "\n"), kind
        whom = (t.hosted_unread_sender.format(address="hello@parentrecap.com") if hosted
                else t.unread_sender.format(address=PARENT))
        assert end.endswith("\n" + whom), kind
        assert f"<p style='color:#888;font-size:12px'>{html.escape(line)}</p>" in page, kind
        assert other not in text and html.escape(other) not in page, kind


@pytest.mark.parametrize("language, label, readme", [
    ("en", "Change settings", "README.md"),
    ("zh", "修改设置", "README.zh-CN.md"),
    ("fi", "Muuta asetuksia", "README.fi.md"),
])
def test_a_brief_from_the_family_computer_links_how_to_change_settings_in_its_language(language, label, readme):
    t = TEXT[language]
    url = f"https://github.com/kinlace/parent-recap/blob/stable/{readme}#change-settings"

    for kind, (text, page) in every_kind(t, hosted=False).items():
        end = text.rsplit("\n\n", 1)[1].splitlines()
        assert end[:2] == [t.runs_on_own_computer, f"{label}: {url}"], kind
        assert (f"<p style='color:#888;font-size:12px'><a href=\"{url}\" style='color:#888;"
                f"text-decoration:underline'>{html.escape(label)}</a></p>") in page, kind


def test_a_hosted_brief_has_no_settings_link():
    for language, t in TEXT.items():
        for kind, (text, page) in every_kind(t, hosted=True).items():
            assert "#change-settings" not in text and "#change-settings" not in page, (language, kind)
            assert t.change_settings not in text and t.change_settings not in page, (language, kind)


VIDEO_ZH = "https://parentrecap.com/ask-your-ai/zh/?utm_source=brief&utm_medium=email"


def test_a_chinese_brief_from_the_family_computer_links_the_video_after_the_settings_link():
    t = TEXT["zh"]

    for kind, (text, page) in every_kind(t, hosted=False).items():
        end = text.rsplit("\n\n", 1)[1].splitlines()
        assert end[1].startswith(f"{t.change_settings}: "), kind
        assert end[2] == f"看看怎么改（视频）: {VIDEO_ZH}", kind
        assert (f"<p style='color:#888;font-size:12px'><a href=\"{html.escape(VIDEO_ZH)}\" style='color:#888;"
                f"text-decoration:underline'>看看怎么改（视频）</a></p>") in page, kind


@pytest.mark.parametrize("language", ["en", "fi"])
def test_a_brief_in_a_language_without_its_video_has_no_video_link(language):
    t = TEXT[language]

    for kind, (text, page) in every_kind(t, hosted=False).items():
        assert "ask-your-ai" not in text and "ask-your-ai" not in page, kind
        assert t.change_video not in text and t.change_video not in page, kind


def test_a_hosted_brief_has_no_video_link():
    for language, t in TEXT.items():
        for kind, (text, page) in every_kind(t, hosted=True).items():
            assert "ask-your-ai" not in text and "ask-your-ai" not in page, (language, kind)
            assert t.change_video not in text and t.change_video not in page, (language, kind)


def test_a_brief_in_an_unreviewed_language_has_no_video_link_even_once_english_has_one(monkeypatch):
    monkeypatch.setitem(brief_text._CHANGE_VIDEO, "en", "https://parentrecap.com/ask-your-ai/en/")
    t = dataclasses.replace(TEXT["en"], language_name="Svenska", change_video="Så ändrar du (video)")

    text, page = every_kind(t, hosted=False)["normal"]

    assert "ask-your-ai" not in text and "ask-your-ai" not in page


@pytest.mark.parametrize("language, label, message", [
    ("en", "Recommend to other parents",
     "I've been using a free little tool that turns Wilma, school emails and the parents' group chats into "
     "one short summary every evening, in the language you choose. What the kids need to bring, hand in or "
     "sign up for is clear at a glance, and it saves me a lot of hassle. You could try it too: "
     "https://parentrecap.com"),
    ("zh", "推荐给其他家长",
     "我最近在用一个免费小工具，每晚把 Wilma、学校邮件和家长群的消息整理成一封中文日报，孩子要带什么、交什么、"
     "有什么活动一眼就清楚，省了不少事。你也可以试试：https://parentrecap.com"),
    ("fi", "Suosittele muille vanhemmille",
     "Olen käyttänyt ilmaista pientä työkalua, joka kokoaa joka ilta Wilman, koulun sähköpostit ja vanhempien "
     "WhatsApp-ryhmien viestit yhdeksi lyhyeksi koosteeksi haluamallasi kielellä. Siitä näkee yhdellä "
     "silmäyksellä, mitä lapsen pitää ottaa mukaan tai palauttaa ja mitä tapahtumia on tulossa. Säästää "
     "paljon vaivaa! Kokeile sinäkin: https://parentrecap.com"),
])
@pytest.mark.parametrize("hosted", [False, True])
def test_every_brief_links_a_whatsapp_recommendation_in_its_language(language, label, message, hosted):
    t = TEXT[language]

    for kind, (text, page) in every_kind(t, hosted).items():
        end = text.rsplit("\n\n", 1)[1].splitlines()
        [line] = [line for line in end if line.startswith(f"{label}: ")]
        url = line.removeprefix(f"{label}: ")
        assert url.startswith("https://wa.me/?text="), kind
        query = urlsplit(url).query
        assert parse_qs(query) == {"text": [message]}, kind
        assert " " not in url and "&" not in query, kind  # the whole message is one encoded value
        # after the version line, the settings link and, in Chinese, the video link
        assert end.index(line) == (1 if hosted else 2 + (video_help(t) is not None)), kind
        assert (f"<p style='color:#888;font-size:12px'><a href=\"{html.escape(url)}\" style='color:#888;"
                f"text-decoration:underline'>{html.escape(label)}</a></p>") in page, kind


def test_the_recommendation_carries_nothing_from_the_households_brief():
    for language, t in TEXT.items():
        for hosted in (False, True):
            for kind, (text, page) in every_kind(t, hosted).items():
                assert recommend_link(t) in text and html.escape(recommend_link(t)) in page, (language, kind)
        message = parse_qs(urlsplit(recommend_link(t)).query)["text"][0]
        for detail in ("Mia", "Leo", "Opettaja", "Virtanen", "piano", PARENT):
            assert detail not in message, (language, detail)


def test_a_brief_in_an_unreviewed_language_links_the_english_readme():
    t = dataclasses.replace(TEXT["en"], language_name="Svenska", change_settings="Ändra inställningar")

    text, page = every_kind(t, hosted=False)["normal"]

    url = "https://github.com/kinlace/parent-recap/blob/stable/README.md#change-settings"
    assert f"Ändra inställningar: {url}" in text and f'href="{url}"' in page


def test_the_imessage_is_the_plain_text_brief_in_the_brief_language(golden):
    reply, sources = the_normal_night("zh")
    night = brief_of(written(reply, sources), TEXT["zh"])

    [imessage] = render.brief(night, [], ["+358401234567"])

    assert isinstance(imessage, render.IMessage) and imessage.to == ["+358401234567"]
    # The email's text, but for its last line, which says the address it came from is unread.
    golden("normal_night.zh.imessage.txt", imessage.text)


def test_the_new_calendar_events_are_listed_by_start_whatever_source_gave_them():
    t = TEXT["en"]
    created = [  # as the run collects them: the model's first, then each Source's in its own order
        {"title": "Parents' evening", "start": "2026-10-02T18:00:00", "kid": "Leo"},
        {"title": "Daycare closed", "start": "2026-10-06", "kid": "Mia"},
        {"title": "Forest trip", "start": "2026-09-30T08:45:00+03:00", "kid": "Mia"},
        {"title": "Training", "start": "2026-09-30T14:30:00+00:00", "kid": "Leo"},  # 17:30 in Helsinki
        {"title": "Photo day", "start": "2026-09-30", "kid": "Mia"},
    ]
    night = brief_of(Brief(), t, created=created, ics_events=[])

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    order = ["Photo day", "Forest trip", "Training", "Parents' evening", "Daycare closed"]
    for listed in (mail.text, mail.html, night.text()):
        at = [listed.index(html.escape(title) if listed is mail.html else title) for title in order]
        assert at == sorted(at), listed


@pytest.mark.parametrize("count, last", [(7, 1), (ics_action.MAX_FILES, 1), (ics_action.MAX_FILES + 5, 6)])
def test_each_event_is_an_ics_file_of_its_own_so_gmail_lists_them_all(count, last):
    """Gmail shows a card for each .ics on a mail but only a file's first event, and a file of 7
    or more events breaks the card into "Unable to load event" (#1034). Past MAX_FILES, the rest
    share the last file, so a full week stays a mail's worth of attachments."""
    t = TEXT["zh"]
    start = datetime(2026, 9, 28, 16, 0)  # a wall-clock time in the family's timezone
    events = [CalendarEvent("myclub", f"e{i}", f"训练/{i}", start + timedelta(days=count - i))
              for i in range(count)]
    night = brief_of(Brief(), t, created=[], ics_events=events)
    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))
    files = [(name, payload.decode(), mime) for name, payload, mime in mail.attachments]
    assert len(files) == min(count, ics_action.MAX_FILES)
    assert {mime for *_, mime in files} == {"application/ics"}
    assert [ics.count("BEGIN:VEVENT") for _, ics, _ in files] == [1] * (len(files) - 1) + [last]
    # By start, named by day and title, with no slash to break a file name.
    assert files[0][0] == "2026-09-29 训练-" + str(count - 1) + ".ics"
    assert "SUMMARY:训练/" + str(count - 1) in files[0][1]


# ── Re-reminders (#1053)

def _with_reminders(t: BriefText) -> Brief:
    """A Kid with tonight's new Action Item and a re-reminder due tomorrow, Monday the 28th, and a
    Household re-reminder with a due date that can't be read, which is tomorrow's too."""
    return parse({"per_kid": [
        {"kid": "Mia", "action_items": [
            {"what": "Sign the retki permission slip", "by": "2026-09-29", "who": "Either"},
            {"what": f"{t.re_reminder}Floorball tournament: bring sportswear and indoor shoes",
             "by": "2026-09-28", "who": "Mom"}]},
        {"kid": t.household, "action_items": [{"what": f"{t.re_reminder}Pay the class fee", "by": "soon"}]},
    ], "message_digest": "**Mia**\n- A retki on Thursday"})


@pytest.mark.parametrize("language, heading, first, second", [
    ("en", "📌 Don't forget", "Mon: Mia, Floorball tournament: bring sportswear and indoor shoes",
     "Mon: Household, Pay the class fee"),
    ("zh", "📌 还记得", "周一：Mia，Floorball tournament: bring sportswear and indoor shoes",
     "周一：全家，Pay the class fee"),
    ("fi", "📌 Muista", "ma: Mia, Floorball tournament: bring sportswear and indoor shoes",
     "ma: Koko perhe, Pay the class fee"),
])
def test_re_reminders_come_in_one_short_block_at_the_end_apart_from_tonight_s_action_items(
        language, heading, first, second):
    t = TEXT[language]
    night = brief_of(_with_reminders(t), t, created=[], ics_events=[])

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    for body, title, line in ((mail.text, f"{heading}:", lambda x: f"• {x}"),
                              (mail.html, f"<h3>{html.escape(heading)}</h3>",
                               lambda x: f"<li>{html.escape(x)}</li>")):
        # Tonight's new Action Item stays under the Action Items; the re-reminders come only in the
        # block, one short line each, after everything else the Brief tells.
        assert body.index(t.action_items) < body.index("Sign the retki permission slip") < body.index(title)
        assert body.count("Floorball tournament") == 1 and body.count("Pay the class fee") == 1
        assert t.re_reminder.strip() not in body
        assert body.index(title) < body.index(line(first)) < body.index(line(second)) \
            < body.index(t.runs_on_own_computer)


def test_an_evening_with_only_re_reminders_has_no_empty_action_items_heading():
    t = TEXT["en"]
    brief = _with_reminders(t)
    brief.kids[0].action_items.pop(0)
    night = brief_of(brief, t, created=[], ics_events=[])

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    assert t.action_items not in mail.text and t.action_items not in mail.html
    assert "📌 Don't forget:" in mail.text


def test_a_re_reminder_due_after_the_coming_week_says_its_date_not_only_its_weekday():
    # With re_reminders: daily (#1054) a to-do comes again long before its eve, and "Mon" alone
    # would read as tomorrow's on a Sunday.
    t = TEXT["en"]
    brief = parse({"per_kid": [{"kid": "Mia", "action_items": [
        {"what": f"{t.re_reminder}Order the class photos", "by": "2026-10-05"},
        {"what": f"{t.re_reminder}Return the library books", "by": "2026-10-03"}]}]})
    night = brief_of(brief, t, created=[], ics_events=[])

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    assert "• Mon 5 Oct: Mia, Order the class photos" in mail.text
    assert "• Sat: Mia, Return the library books" in mail.text


@pytest.mark.parametrize("language, dated, undated, reminder, opens", [
    ("en", "(Mia) · by Tue 29 Sep · Either · Wilma", "(Mia) · no date given · Wilma",
     "no date given: Mia, Return the books", "open it"),
    ("zh", "(Mia) · by 9月29日 周二 · Either · Wilma", "(Mia) · 消息没写日期 · Wilma",
     "消息没写日期：Mia，Return the books", "打开原文"),
    ("fi", "(Mia) · viimeistään ti 29.9. · Either · Wilma", "(Mia) · päivämäärää ei annettu · Wilma",
     "päivämäärää ei annettu: Mia, Return the books", "avaa viesti"),
])
def test_an_action_item_links_to_its_message_and_says_when_no_date_was_given(language, dated, undated, reminder,
                                                                             opens):
    t = TEXT[language]
    brief = parse({"per_kid": [{"kid": "Mia", "action_items": [
        {"what": "Sign the slip", "by": "2026-09-29", "who": "Either", "refs": ["w"]},
        {"what": "Bring spare clothes", "refs": ["other"]},
        {"what": f"{t.re_reminder}Return the books", "refs": ["w"]}]}]})
    link = "https://espoo.inschool.fi/!7731905/messages/812?a=1&b=2"
    for a in brief.kids[0].action_items:
        a.source, a.ref_links = ["wilma"], {"w": link}
    brief.week = [week_ahead.WeekItem(date(2026, 9, 29), "Mia", "Sign the slip", due=True, link=link)]
    night = brief_of(brief, t, created=[], ics_events=[])

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    for line in (f"• Sign the slip {dated} · {link}\n", f"• Bring spare clothes {undated}\n",
                 f"• {reminder} · {link}\n", f"• ✅ Sign the slip (Mia) · {link}\n"):
        assert line in mail.text
    anchor = f' · <a href="{html.escape(link)}">{opens}</a>'
    for item in (f"<li>Sign the slip<small style='color:#666'> {dated}{anchor}</small></li>",
                 f"<li>Bring spare clothes<small style='color:#666'> {undated}</small></li>",
                 f"<li>{reminder}{anchor}</li>", f"<li>✅ Sign the slip (Mia){anchor}</li>"):
        assert item in mail.html


def test_an_evening_with_no_re_reminders_has_no_block():
    reply, sources = the_normal_night("en")
    t = TEXT["en"]
    night = brief_of(written(reply, sources), t)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    assert "Don't forget" not in mail.text and "Don't forget" not in mail.html


@pytest.mark.parametrize("language, wrong, right", [
    ("en", "Futsal practice on December 18, Thursday is cancelled.",
     "Futsal practice on December 18, Friday is cancelled."),
    ("zh", "12月18日 周四的五人足球训练取消。", "12月18日 周五的五人足球训练取消。"),
    ("fi", "Futsalharjoitukset 18.12. torstai on peruttu.", "Futsalharjoitukset 18.12. perjantai on peruttu."),
])
def test_a_weekday_the_model_wrote_beside_a_date_is_the_date_s_own(language, wrong, right):
    # The #1244 real-data check: the Brief wrote Thursday for Friday 18 December 2026 (#1303).
    t = TEXT[language]
    brief = parse({"message_digest": wrong,
                   "per_kid": [{"kid": "Mia", "notices": [{"text": wrong}], "action_items": [{"what": wrong}]}],
                   "calendar_events": [{"title": wrong, "start": "2026-12-18", "description": wrong,
                                        "location": wrong}],
                   "group_digests": [{"group": "Futsal", "text": wrong}],
                   "personal_notes": [{"kid": "Mia", "text": wrong}]})
    # The Week Ahead repeats an earlier Brief's words as the model wrote them.
    brief.week = [week_ahead.WeekItem(date(2026, 9, 29), "Mia", wrong, time="17:00", detail=wrong)]
    night = brief_of(brief, t)

    [mail] = mails(render.brief(night, [render.Version(t, [PARENT], night.brief)], []))

    for body in (mail.text, html.unescape(mail.html), night.text()):
        assert wrong not in body
        # Digest, Action Item, the event's title, place and details, group, Personal Note, and the
        # Week Ahead's item and its detail
        assert body.count(right) == 9
    assert brief.digest == wrong  # the Brief as the model wrote it, which the archive keeps
