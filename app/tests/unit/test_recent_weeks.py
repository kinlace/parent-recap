"""Recent Weeks on its own (ADR 0066): the days a Wilma title gives, and which older titles the first
Brief lists, merges and leaves out. The order the lists stand in, and what the Brief shows of each,
are in e2e/test_first_brief_recent_weeks.py. Every title is made up."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from family_brief.collectors.base import UNDATED, Message
from family_brief.config import Config
from family_brief.recent_weeks import RecentWeeks, days, pick

TODAY = date(2026, 12, 23)
SENT = date(2026, 12, 10)
CFG = Config.model_validate({"timezone": "Europe/Helsinki", "kids": [
    {"name": "Virtanen Mia", "everyday_name": "Mia"}, {"name": "Virtanen Leo", "everyday_name": "Leo"}]})


def d(text: str) -> date:
    return date.fromisoformat(text)


@pytest.mark.parametrize("title, first, last", [
    ("Retki 26.1.", "2027-01-26", "2027-01-26"),
    ("Retki 26.1.2027 klo 9.10", "2027-01-26", "2027-01-26"),
    ("Retki 26.1. 2027", "2027-01-26", "2027-01-26"),
    ("Retki 26.1.27", "2027-01-26", "2027-01-26"),
    ("Retki 26.1. 18.00-20.00", "2027-01-26", "2027-01-26"),
    ("Haku 8.–15.1.", "2027-01-08", "2027-01-15"),
    ("Haku 8.1. - 15.1.2027", "2027-01-08", "2027-01-15"),
    ("Loma 21.12.–6.1.", "2026-12-21", "2027-01-06"),
    ("Loma 21.12.-6.1.2027", "2026-12-21", "2027-01-06"),
    ("Näytelmä 8. tammikuuta", "2027-01-08", "2027-01-08"),
    ("Näytelmä tammikuun 8. päivä", "2027-01-08", "2027-01-08"),
    ("Föräldramöte 8 januari", "2027-01-08", "2027-01-08"),
    ("Open day 8th of January", "2027-01-08", "2027-01-08"),
    ("Open days January 8-9, 2027", "2027-01-08", "2027-01-09"),
    # Sent four days after it: this year's, not next year's.
    ("Kuvia itsenäisyysjuhlasta 6.12.", "2026-12-06", "2026-12-06"),
])
def test_the_days_a_title_gives(title, first, last):
    assert days(title, SENT) == [(d(first), d(last))]


def test_a_title_can_give_several_days():
    assert days("Tapaamiset 4.1 ja 5.1", SENT) == [(d("2027-01-04"),) * 2, (d("2027-01-05"),) * 2]


@pytest.mark.parametrize("title", [
    "Haku 7. luokalle", "Haku 7.-9. lk", "Koulu alkaa klo 9.10", "Koulu alkaa kello 8.10-9.12", "Alkaa 18:15",
    "Kokous 18.15", "Kevät 2027", "Retki 31.2.", "January 2027",
    "Syysjuhla 9.10.",  # neither recently past nor within ten months of when it was sent
])
def test_no_day_is_made_up(title):
    assert days(title, SENT) == []


def test_a_day_without_its_year_in_an_undated_title_is_left_out():
    assert days("Retki 26.1.", None) == []
    assert days("Retki 26.1.2027", None) == [(d("2027-01-26"),) * 2]


def test_a_time_beside_a_day_is_not_a_second_day():
    assert days("Retki 26.1. 9.10", SENT) == [(d("2027-01-26"),) * 2]


# ── Picking

def listed(title: str, ago: int | None = 10, *, kind: str = "message", sender: str = "Saarinen Leena (SaaLee)",
           kid: str = "Virtanen Mia") -> Message:
    at = datetime(2026, 12, 23, 9, tzinfo=timezone.utc) - timedelta(days=ago or 0)
    return Message("wilma", f"{kind}:{title}:{ago}", at, sender=sender, subject=title, chat_name=kind, kid_hint=kid,
                   metadata={"wilma_kind": kind, "raw_id": 1, "student_number": "7", "wilma_url": "https://w.example",
                             **({UNDATED: True} if ago is None else {})})


# Three matters, so that the section is made and what a test adds is in it or not.
THREE = [listed("Retki 26.1."), listed("Luistelupäivä 12.1."), listed("Teatteri 14.1.")]


def section(*older: Message) -> RecentWeeks:
    made = pick([*THREE, *older], CFG, TODAY)
    assert made is not None
    return made


def titles(made: RecentWeeks) -> set[str]:
    return set(made.titles()) - {m.subject for m in THREE}


def test_fewer_than_three_matters_make_no_section():
    letters = [listed("Viikkoviesti", 5), listed("Lukuvuoden 2026-2027 loma-ajat", 100), listed("Mian asiat")]
    assert pick([*THREE[:2], *letters], CFG, TODAY) is None
    # A reminder of a matter is that matter again, not a third one.
    assert pick([*THREE[:2], listed("Muistutus: Retki 26.1.", 5)], CFG, TODAY) is None
    assert pick(THREE, CFG, TODAY) is not None


@pytest.mark.parametrize("title, ago, kind", [
    ("Konsertti 8.1.", 70, "message"),               # a day to come, however old the message
    ("Näyttely 1.12.-10.1.", 25, "message"),         # a range not over yet
    ("Konsertti 8.1.", 28, "news"),
    ("Kerhoon ilmoittautuminen", 28, "message"),
    ("Kerhohaku avoinna", 5, "news"),
    ("Bokning av tider", 5, "message"),
    ("Assessment discussion", 5, "message"),
    ("Viikkoviesti", 10, "message"),
    ("Kuukausitiedote", 31, "news"),
    ("Lukuvuoden 2026–2027 loma-ajat", None, "news"),  # pinned to Wilma's page, with no date
    ("Koulujen loma-ajat", 120, "news"),
])
def test_a_title_that_may_still_matter_is_listed(title, ago, kind):
    assert titles(section(listed(title, ago, kind=kind))) == {title}


@pytest.mark.parametrize("title, ago, kind", [
    ("Konsertti 11.12.", 20, "message"),             # over
    ("Kerhoon ilmoittautuminen 11.12. mennessä", 20, "message"),
    ("Kerhoon ilmoittautuminen", 29, "message"),
    ("Haku päättynyt", 5, "message"),
    ("Hakea lapsi klo 12", 5, "message"),
    ("Kiitos syksystä", 5, "message"),
    ("Konsertti 8.1.", 29, "news"),
    ("Konsertti 8.1.2027", None, "news"),
    ("Viikkoviesti", 11, "message"),
    ("Lukuvuoden 2025–2026 loma-ajat", None, "news"),
    ("Koulujen loma-ajat", 200, "news"),             # last school year's
    ("", 5, "message"),
])
def test_a_title_that_no_longer_matters_is_left_out(title, ago, kind):
    assert titles(section(listed(title, ago, kind=kind))) == set()


def test_only_the_latest_letter_of_a_kid_and_the_latest_school_year_notice_are_listed():
    made = section(listed("Viikkoviesti 50", 9), listed("Viikkoviesti 51", 5),
                   listed("Viikkoviesti 1A", 6, kid="Virtanen Leo"),
                   listed("Koulujen loma-ajat", 90, kind="news"), listed("Koulujen loma-ajat, korjattu", 80, kind="news"))
    assert [(e.title, e.kid) for e in made.more] == [
        ("Viikkoviesti 51", "Mia"), ("Viikkoviesti 1A", "Leo"), ("Koulujen loma-ajat, korjattu", "Mia")]


def test_one_matter_is_listed_once_for_each_of_its_kids_and_two_alike_stay_apart():
    made = section(listed("Haku 3. luokalle", 9), listed("Muistutus: haku 3. luokalle", 5, kid="Virtanen Leo"),
                   listed("Haku 7. luokalle", 6), listed("Vanhempainilta 12.1."), listed("Vanhempainilta 19.1."))
    assert [(e.title, e.kid) for e in made.sign_up] == [
        ("Muistutus: haku 3. luokalle", "Leo, Mia"), ("Haku 7. luokalle", "Mia")]
    assert {"Vanhempainilta 12.1.", "Vanhempainilta 19.1."} <= {e.title for e in made.dated}


def test_a_message_that_names_a_kid_is_only_counted_as_there():
    made = section(listed("Mian tapaaminen 14.1."), listed("Leolle varattu aika", 29))
    [entry] = made.about_a_kid
    assert (entry.title, entry.kid, entry.sent) == ("", "Mia", d("2026-12-13"))
    assert titles(made) == set()


def test_the_household_s_own_messages_are_left_out():
    # Wilma names a guardian with their child and the child's class.
    made = section(listed("Mian poissaolo", sender="Virtanen Maija (Virtanen Mia, 3B)"),
                   listed("Loma-anomus 8.1.", sender="Virtanen Maija (Virtanen Mia, 3B)"))
    assert made.about_a_kid == [] and titles(made) == set()
    # A teacher who shares the Kid's surname is a teacher.
    assert titles(section(listed("Konsertti 8.1.", sender="Virtanen Liisa (VirLii)"))) == {"Konsertti 8.1."}
