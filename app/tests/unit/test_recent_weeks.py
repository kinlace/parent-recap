"""The rules of the Recent Weeks (ADR 0066): which older message titles say themselves that the
message went to many, tried on made-up titles of ordinary term weeks, when a title has a date, and
when a first Brief that took long goes without the section."""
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
    "Ilmoittaudu uintikilpailuun", "Veckobrev 40", "Föräldramöte", "Parents' evening",
])
def test_a_title_only_many_get_is_shown(title):
    assert recent_weeks.sent_widely(CFG, titled(title))


@pytest.mark.parametrize("title", [
    "", "Hei", "Kuulumisia", "Matematiikka", "Tapaaminen", "Mian retki", "Mimmin vanhempainilta",
    "Sofian kerho", "Virtasen perheen kysely", "Leon leiri", "Re: Vanhempainilta", "VS: 3B retki",
    "Poissaolo retkipäivänä 3B", "Maksamaton retkimaksu", "3B kiusaaminen", "Koulupsykologin tiedote",
    "mian retki", "MIAN RETKI", "Ainon retki", "aino-maijan retki", "Jälki-istunto 1 h", "3B",
    "Huomautus 3B", "Tappelu välitunnilla 4B", "Tappelu retkellä", "Haku kesken päivän", "Haku kesken koulupäivän",
])
def test_any_other_title_may_be_about_one_kid(title):
    assert not recent_weeks.sent_widely(CFG, titled(title))


@pytest.mark.parametrize("title, there", [
    ("Vanhempainilta 8.10. klo 18", True), ("Vanhempainilta to 08.10.2026", True), ("Leirikoulu 8.-9.10.", True),
    ("Vanhempainilta 8. lokakuuta", True), ("Parents' evening October 8", True), ("Föräldramöte 8 oktober", True),
    ("Vanhempainilta klo 8", False), ("Vanhempainilta 18.10.", False), ("Vanhempainilta 8.11.", False),
    ("Viikkoviesti vko 8", False),
])
def test_a_title_has_a_date_only_with_its_day_and_month(title, there):
    assert recent_weeks._in_title(date(2026, 10, 8), title) is there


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
