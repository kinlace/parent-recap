"""Which older message titles the recent weeks may show (ADR 0066): only those that say themselves
that the message went to many, tried on made-up titles of ordinary term weeks."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from family_brief import recent_weeks
from family_brief.collectors.base import Message
from family_brief.config import Config

CFG = Config.model_validate({"kids": [{"name": "Mia", "everyday_name": "Mimmi"}, {"name": "Leo"}]})


def titled(subject: str) -> Message:
    return Message(source="wilma", external_id="message:1", timestamp=datetime(2026, 9, 1, tzinfo=timezone.utc),
                   subject=subject, body="", kid_hint="Virtanen Mia Sofia", metadata={"wilma_kind": "message"})


@pytest.mark.parametrize("title", [
    "Viikkoviesti vko 40", "Kuukausitiedote", "Vanhempainilta 8.10. klo 18", "Ilmoittautuminen kerhoihin",
    "Haku painotettuun opetukseen", "Valinnaisainevalinnat", "3B retki Nuuksioon", "7.lk koeviikko",
    "9-luokkalaisten TET", "Arviointikeskustelut", "Veckobrev 40", "Föräldramöte", "Parents' evening",
])
def test_a_title_only_many_get_is_shown(title):
    assert recent_weeks.sent_widely(CFG, titled(title))


@pytest.mark.parametrize("title", [
    "", "Hei", "Kuulumisia", "Matematiikka", "Tapaaminen", "Mian retki", "Mimmin vanhempainilta",
    "Sofian kerho", "Virtasen perheen kysely", "Leon leiri", "Re: Vanhempainilta", "VS: 3B retki",
    "Poissaolo retkipäivänä 3B", "Maksamaton retkimaksu", "3B kiusaaminen", "Koulupsykologin tiedote",
])
def test_any_other_title_may_be_about_one_kid(title):
    assert not recent_weeks.sent_widely(CFG, titled(title))
