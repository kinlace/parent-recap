"""The weekday the model writes beside a date, made the date's own (#1303): each form English,
Chinese and Finnish write a date and its weekday in, and what is left as written."""
from __future__ import annotations

from datetime import date

import pytest

from family_brief.weekdays import fixed

TONIGHT = date(2026, 12, 16)  # a Wednesday; 18 December 2026 is a Friday


@pytest.mark.parametrize("language, written, right", [
    # English: either order, full or short, with a year or an ordinal, in brackets
    ("en", "December 18, Thursday", "December 18, Friday"),
    ("en", "Thursday 18 December", "Friday 18 December"),
    ("en", "Thursday, December 18th", "Friday, December 18th"),
    ("en", "Thu 18 Dec", "Fri 18 Dec"),
    ("en", "Thurs. 18 Dec.", "Fri. 18 Dec."),
    ("en", "18th of December (Thursday)", "18th of December (Friday)"),
    ("en", "THURSDAY 18 DECEMBER", "FRIDAY 18 DECEMBER"),
    ("en", "on Monday, 18 December 2027", "on Saturday, 18 December 2027"),
    ("en", "2026-12-18 (Thu)", "2026-12-18 (Fri)"),
    ("en", "Mon 5 Jan and Sun 18 Dec", "Tue 5 Jan and Fri 18 Dec"),
    ("en", "Futsal — Thursday 18 December", "Futsal — Friday 18 December"),  # a dash, not a range
    # Chinese
    ("zh", "12月18日 周四", "12月18日 周五"),
    ("zh", "12月18日（星期四）", "12月18日（星期五）"),
    ("zh", "周四，12月18号", "周五，12月18号"),
    ("zh", "2027年12月18日礼拜天", "2027年12月18日礼拜六"),
    ("zh", "12月20日周六", "12月20日周日"),
    # Finnish: the case it is written in, and its short form
    ("fi", "18.12. torstai", "18.12. perjantai"),
    ("fi", "torstaina 18.12.", "perjantaina 18.12."),
    ("fi", "Torstaina 18.12.2026", "Perjantaina 18.12.2026"),
    ("fi", "to 18.12.", "pe 18.12."),
    ("fi", "maanantaiksi 16.12.", "keskiviikoksi 16.12."),
    ("fi", "keskiviikkona 18. joulukuuta", "perjantaina 18. joulukuuta"),
])
def test_the_weekday_beside_a_date_is_the_date_s_own(language, written, right):
    assert fixed(written, language, TONIGHT) == right


@pytest.mark.parametrize("language, written", [
    ("en", "December 18, Friday"),
    ("en", "Futsal on Thursday; the club wrote on 18 December"),  # not beside each other
    ("en", "Thursday 31 February"),  # no such date
    ("en", "Thursday at 18:00"),  # no date
    ("en", "up to 18.12. Thursday"),  # a Finnish date in an English Brief
    ("zh", "12月18日 周五"),
    ("zh", "12月20日周天"),  # Sunday, as 周天 writes it
    ("fi", "pe 18.12."),
    ("fi", "to klo 18.30."),  # a time, not a date
    # a range's ends name the whole range, not the day beside them
    ("en", "14–18 December, Mon–Fri"),
    ("en", "Mon-Thu 18 December"),
    ("en", "December 18-19, Thursday"),
    ("zh", "12月14日-12月18日 周一至周五"),
    ("fi", "14.–18.12. ma–pe"),
    # an English short form in lower case is a word
    ("en", "18 December, sun expected"),
])
def test_what_is_left_as_written(language, written):
    assert fixed(written, language, TONIGHT) == written


def test_a_date_without_its_year_is_the_coming_one_or_a_recent_one():
    # In late December, 2 January is next month's: Saturday 2 January 2027, not Friday 2 January 2026.
    assert fixed("Friday 2 January", "en", TONIGHT) == "Saturday 2 January"
    # In early January, 30 December is last month's: Wednesday 30 December 2026.
    assert fixed("Thursday 30 December", "en", date(2027, 1, 3)) == "Wednesday 30 December"


@pytest.mark.parametrize("language, written, tonight", [
    # A summer date read in December or January is next summer's, not last summer's (#1314):
    # Monday 5 July 2027, Wednesday 11 August 2027, Saturday 3 July 2027.
    ("en", "Camp Mon 5 July", date(2026, 12, 16)),
    ("en", "Camp Monday, 5 July", date(2027, 1, 10)),
    ("fi", "Syyslukukausi alkaa ke 11.8.", date(2027, 1, 10)),
    ("fi", "leiri maanantaina 5.7.", date(2026, 12, 16)),
    ("zh", "7月3日 周六 夏令营", date(2026, 12, 16)),
    ("zh", "8月11日（星期三）开学", date(2027, 1, 10)),
])
def test_a_summer_date_read_in_winter_is_next_summer_s(language, written, tonight):
    assert fixed(written, language, tonight) == written


@pytest.mark.parametrize("language, written, right, tonight", [
    ("en", "Camp Sun 5 July", "Camp Mon 5 July", date(2026, 12, 16)),
    ("fi", "Syyslukukausi alkaa ti 11.8.", "Syyslukukausi alkaa ke 11.8.", date(2027, 1, 10)),
    ("zh", "7月3日 周五 夏令营", "7月3日 周六 夏令营", date(2026, 12, 16)),
])
def test_a_wrong_weekday_beside_next_summer_s_date_is_made_right(language, written, right, tonight):
    assert fixed(written, language, tonight) == right


@pytest.mark.parametrize("language, written", [
    # Six weeks ago or ten months ahead: not placed with confidence, so left as written.
    ("en", "the club wrote on Monday 4 November"),
    ("fi", "maanantaina 4.11."),
    ("zh", "11月4日 周一"),
])
def test_a_date_neither_coming_nor_recent_is_left_as_written(language, written):
    assert fixed(written, language, TONIGHT) == written


def test_a_finnish_time_at_the_end_of_a_sentence_is_not_a_date():
    # 8.10. is ten past eight here, not 8 October (a Friday in 2027).
    assert fixed("Koulu alkaa ke 8.10.", "fi", date(2027, 1, 10)) == "Koulu alkaa ke 8.10."
    assert fixed("Koulu alkaa ke 8.10. Muista eväät.", "fi", date(2027, 1, 10)) == "Koulu alkaa ke 8.10. Muista eväät."
    # In the middle of a sentence it is a date: Friday 8 October 2027.
    assert fixed("ke 8.10. on retkipäivä", "fi", date(2027, 1, 10)) == "pe 8.10. on retkipäivä"


def test_a_language_without_its_own_forms_is_read_as_english():
    assert fixed("Thursday 18 December", "sv", TONIGHT) == "Friday 18 December"
