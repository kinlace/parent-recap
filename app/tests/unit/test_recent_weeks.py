"""The rules of the Recent Weeks (ADR 0066): which older message titles say themselves that the
message went to many, tried on made-up titles of ordinary term weeks, which titles may still matter,
what counts as one matter or as the parents' own, and when a first Brief that took long goes without
the section. The days a title gives are in test_title_days.py."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from family_brief import recent_weeks
from family_brief.collectors.base import Message
from family_brief.config import Config

CFG = Config.model_validate({"kids": [{"name": "Mia", "everyday_name": "Mimmi"}, {"name": "Leo"},
                                      {"name": "Aino-Maija"}]})


def titled(subject: str) -> Message:
    return Message(source="wilma", external_id="message:1", timestamp=datetime(2026, 9, 1, tzinfo=timezone.utc),
                   subject=subject, body="", kid_hint="Virtanen Mia Sofia", metadata={"wilma_kind": "message"})


@pytest.mark.parametrize("title", [
    "Viikkoviesti vko 40", "Kuukausitiedote", "Vanhempainilta 8.10. klo 18", "Ilmoittautuminen kerhoihin",
    "Haku painotettuun opetukseen", "Haku musiikkiluokalle", "Valinnaisainevalinnat", "3B retki Nuuksioon",
    "7. luokkien koeviikko", "9-luokkalaisten TET", "Arviointikeskustelut", "Varaa aika arviointikeskusteluun",
    "Ilmoittaudu uintikilpailuun", "Hakeminen yläkouluun 8.–15.1.", "4.1. ja 5.1. terveystarkastusajat",
    "Syyskonsertti 8.10.", "Science Fair 30.4.", "Veckobrev 40", "Föräldramöte", "Parents' evening",
])
def test_a_title_only_many_get_is_shown(title):
    assert recent_weeks.sent_widely(CFG, titled(title))


@pytest.mark.parametrize("title", [
    "", "Hei", "Kuulumisia", "Matematiikka", "Tapaaminen", "Mian retki", "Mimmin vanhempainilta",
    "Sofian kerho", "Virtasen perheen kysely", "Leon leiri", "Re: Vanhempainilta", "VS: 3B retki",
    "Poissaolo retkipäivänä 3B", "Maksamaton retkimaksu", "3B kiusaaminen", "Koulupsykologin tiedote",
    "mian retki", "MIAN RETKI", "Ainon retki", "aino-maijan retki", "Jälki-istunto 1 h", "3B",
    "Huomautus 3B", "Tappelu välitunnilla 4B", "Tappelu retkellä", "Haku kesken päivän", "Haku kesken koulupäivän",
    "Terveystarkastusaika 8.10.", "Leikkaus 8.10.", "Assessment discussion 8.10.", "Vanhemmat koululle 8.10.",
])
def test_any_other_title_may_be_about_one_kid(title):
    assert not recent_weeks.sent_widely(CFG, titled(title))


TODAY, SENT = date(2026, 12, 23), date(2026, 12, 10)


@pytest.mark.parametrize("title", [
    "Konsertti 8.1.", "Näyttely 1.12.-10.1.", "Föräldramöte 8 januari", "Kerhoon ilmoittautuminen", "Kerhohaku avoinna",
    "Ilmoittaudu leirille 8.1. mennessä", "Valinnaisainevalinnat", "Bokning av tider", "Apply for a club",
])
def test_a_title_with_a_day_to_come_or_a_sign_up_may_still_matter(title):
    assert recent_weeks.may_matter(title, SENT, TODAY)


@pytest.mark.parametrize("title", [
    "Konsertti 15.12.", "Kerhoon ilmoittautuminen 15.12. mennessä", "Haku päättynyt", "Hakea lapsi klo 12",
    "Kiitos syksystä", "Viikkoviesti 50", "Joulukuun tiedote", "Kerhohaku on peruttu", "Juhla tänään klo 18.15", "",
])
def test_a_title_that_is_over_or_says_neither_does_not(title):
    assert not recent_weeks.may_matter(title, SENT, TODAY)


def test_a_day_to_come_may_have_been_told_long_ago_but_a_sign_up_without_one_not():
    long_ago = date(2026, 10, 1)
    assert recent_weeks.may_matter("Konsertti 8.1.", long_ago, TODAY)
    assert not recent_weeks.may_matter("Kerhoon ilmoittautuminen", long_ago, TODAY)


def test_one_matter_comes_once_for_each_of_its_kids():
    def item(title, kid, kind="message"):
        m = titled(title)
        m.external_id, m.kid_hint, m.metadata = f"{kind}:{title}", kid, {"wilma_kind": kind}
        return m

    kept = recent_weeks._one_per_matter([
        item("Muistutus: haku 3. luokalle", "Mia"), item("Haku 7. luokalle", "Mia"),
        item("Haku 3. luokalle", "Leo", "news"), item("Retki 8.10.", "Mia"), item("Retki 15.10.", "Mia")], CFG)

    assert {(m.subject, m.kid_hint) for m in kept} == {
        ("Haku 3. luokalle", "Leo, Mia"), ("Haku 7. luokalle", "Mia"), ("Retki 8.10.", "Mia"), ("Retki 15.10.", "Mia")}


@pytest.mark.parametrize("sender, own", [
    ("Virtanen Maija (Virtanen Mia, 3B)", True),  # how Wilma names a guardian
    ("Virtanen Liisa (VirLii)", False), ("Rehtori Laine", False), (None, False),
])
def test_what_a_guardian_wrote_is_the_household_s_own(sender, own):
    m = titled("Kerhoon ilmoittautuminen")
    m.sender = sender
    assert recent_weeks._own(CFG, m) is own


@pytest.mark.parametrize("minutes, listed", [(3, ["listed"]), (5, [])], ids=["late after the list", "late already"])
def test_a_first_brief_that_took_long_goes_without_it(monkeypatch, minutes, listed):
    calls = []

    def older(*args, **kwargs):
        calls.append("listed")
        monkeypatch.setattr(recent_weeks, "ASK_WITHIN", timedelta(0))  # as if the listing took long
        return [titled("Vanhempainilta 8.10.")]

    monkeypatch.setattr(recent_weeks.wilma, "older", older)
    monkeypatch.setattr(recent_weeks, "_ask", lambda *args: calls.append("asked"))

    assert recent_weeks.gather(CFG, datetime.now(timezone.utc) - timedelta(minutes=minutes), []) is None
    assert calls == listed
