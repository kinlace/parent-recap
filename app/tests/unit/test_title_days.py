"""The days a school title gives, which the first Brief's Recent Weeks picks older items by (ADR
0066). Every title is made up."""
from __future__ import annotations

from datetime import date

import pytest

from family_brief.title_days import days

SENT = date(2026, 12, 10)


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
