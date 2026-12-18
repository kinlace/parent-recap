"""The weekday the model writes beside a date, checked against the date (#1303).

The model writes the Brief's text, and with it now and then a date with the wrong weekday beside it
("December 18, Thursday" for a Friday). The weekday never comes from the model: `fixed` finds each
date with a weekday next to it, in the forms English, Chinese and Finnish write them ("Thursday 18
December", "12月18日 周四", "torstaina 18.12."), and puts the date's own weekday in its place, in the
same form (full or short, capitalised or not, the same Finnish case). A date without its year is
the coming one, or one a few weeks past: a Brief speaks of what's coming, so a summer date read in
winter is next summer's (#1314). A weekday is left as written when its date can't be placed so: a
date without its year that is neither coming within ten months nor a few weeks past, a Finnish time
written like a date ("alkaa ke 8.10." at a sentence's end, ten past eight), a date that doesn't
exist, or no date beside it at all. Changing a right weekday into a wrong one is worse than not
checking."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from typing import Callable

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Day:
    """A date as the text writes it: its span, and its year if the text gives one."""
    start: int
    end: int
    month: int
    day: int
    year: int | None


@dataclass(frozen=True)
class _Weekday:
    """A weekday as the text writes it: its span, the day it names (0 = Monday) and how to write
    another day in the same form."""
    start: int
    end: int
    weekday: int
    write: Callable[[int], str]


@dataclass(frozen=True)
class _Language:
    """How a language writes its dates and weekdays: each found in a text."""
    dates: Callable[[str], list[_Day]]
    weekdays: Callable[[str], list[_Weekday]]
    # Which side of its date the language usually writes a weekday on, for a weekday with a date
    # on both sides the same distance away: before ("Thursday 18 December") or after ("12月18日 周四").
    weekday_first: bool


# What may stand between a date and its weekday: spaces, a comma, a bracket, and nothing else.
_BETWEEN = re.compile(r"[\s,，、(（)）]{0,3}")
# What joins the two ends of a range: "14.–18.12. ma–pe", "Mon-Fri", "周一至周五". A weekday or
# date at either end of one names the whole range, not the day beside it, so it is left as written.
_TO = r"\s*[-–—~～至到]\s*"
_DATE_RANGE_BEFORE = re.compile(r"[\d日号]\.?" + _TO + "$")
_DATE_RANGE_AFTER = re.compile(_TO + r"\d")


def _date_in_range(text: str, d: _Day) -> bool:
    return bool(_DATE_RANGE_BEFORE.search(text[:d.start]) or _DATE_RANGE_AFTER.match(text, d.end))


def _weekday_in_range(text: str, w: _Weekday, others: list[_Weekday]) -> bool:
    return any(re.fullmatch(_TO, text[o.end:w.start] if o.end <= w.start else text[w.end:o.start])
               for o in others if o is not w and (o.end <= w.start or o.start >= w.end))


def _iso(text: str) -> list[_Day]:
    return [_Day(m.start(), m.end(), int(m[2]), int(m[3]), int(m[1]))
            for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)]


def _cased(like: str, word: str) -> str:
    """`word` in the case `like` is written in."""
    if like.isupper() and len(like) > 1:
        return word.upper()
    if like[:1].isupper():
        return word[:1].upper() + word[1:]
    return word


# ── English

_EN_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
              "september", "october", "november", "december")
_EN_MONTH = r"(?P<{name}>(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)[a-z]*\.?)"
_EN_DAY = r"(?P<{name}>\d{{1,2}})(?:st|nd|rd|th)?"
_EN_YEAR = r"(?:,?\s+(?P<{name}>\d{{4}}))?"
# "18 December 2026", "18th of December", "December 18, 2026", "Dec. 18th"
_EN_DATE = re.compile(
    r"\b(?:" + _EN_DAY.format(name="d1") + r"(?:\s+of)?\s+" + _EN_MONTH.format(name="m1") + _EN_YEAR.format(name="y1")
    + r"|" + _EN_MONTH.format(name="m2") + r"\s+" + _EN_DAY.format(name="d2") + _EN_YEAR.format(name="y2")
    + r")(?![\w-])", re.IGNORECASE)
_EN_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_EN_WEEKDAY = re.compile(r"\b(?:Mon|Tues?|Wed|Thu(?:rs?)?|Fri|Sat|Sun)(?:day|nesday|urday)?\b\.?", re.IGNORECASE)


def _en_month(word: str) -> int | None:
    word = word.rstrip(".").lower()
    found = [i for i, name in enumerate(_EN_MONTHS) if name.startswith(word) and len(word) >= 3]
    return found[0] + 1 if len(found) == 1 else None


def _en_dates(text: str) -> list[_Day]:
    out = _iso(text)
    for m in _EN_DATE.finditer(text):
        month = _en_month(m["m1"] or m["m2"])
        if month is None:
            continue
        year = m["y1"] or m["y2"]
        out.append(_Day(m.start(), m.end(), month, int(m["d1"] or m["d2"]), int(year) if year else None))
    return out


def _en_weekdays(text: str) -> list[_Weekday]:
    out = []
    for m in _EN_WEEKDAY.finditer(text):
        word = m[0].rstrip(".")
        found = [i for i, name in enumerate(_EN_WEEKDAYS) if name.lower().startswith(word.lower()[:3])]
        full = word.lower() == _EN_WEEKDAYS[found[0]].lower()
        if not full and len(word) > 3 and not _EN_WEEKDAYS[found[0]].lower().startswith(word.lower()):
            continue  # "Satday": not a weekday
        if not full and word[0].islower():
            continue  # "sat", "sun", "wed": words before they are weekdays
        dot = "." if m[0].endswith(".") else ""

        def write(day: int, word: str = word, full: bool = full, dot: str = dot) -> str:
            name = _EN_WEEKDAYS[day] if full else _EN_WEEKDAYS[day][:3]
            return _cased(word, name) + dot
        out.append(_Weekday(m.start(), m.end(), found[0], write))
    return out


# ── Chinese

_ZH_DATE = re.compile(r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")
_ZH_WEEKDAY = re.compile(r"(周|星期|礼拜)([一二三四五六日天])")
_ZH_DAYS = "一二三四五六日"


def _zh_dates(text: str) -> list[_Day]:
    return _iso(text) + [_Day(m.start(), m.end(), int(m[2]), int(m[3]), int(m[1]) if m[1] else None)
                         for m in _ZH_DATE.finditer(text)]


def _zh_weekdays(text: str) -> list[_Weekday]:
    return [_Weekday(m.start(), m.end(), _ZH_DAYS.index(m[2]) if m[2] != "天" else 6,
                     lambda day, prefix=m[1]: prefix + _ZH_DAYS[day])
            for m in _ZH_WEEKDAY.finditer(text)]


# ── Finnish

_FI_MONTHS = ("tammi", "helmi", "maalis", "huhti", "touko", "kesä", "heinä", "elo", "syys", "loka",
              "marras", "joulu")
# "18.12.", "18.12.2026", "18. joulukuuta", "18. joulukuuta 2026"
_FI_DATE = re.compile(r"\b(\d{1,2})\.(?:(\d{1,2})\.(\d{4})?|\s*(" + "|".join(_FI_MONTHS)
                      + r")kuuta(?:\s+(\d{4}))?\b)", re.IGNORECASE)
# Each weekday in the cases a date stands beside: torstai, torstaina, torstaiksi, torstain, with
# keskiviikko's consonant gradation (keskiviikkona, keskiviikoksi, keskiviikon).
_FI_FORMS = [(stem, stem + "na", stem + "ksi", stem + "n") for stem in
             ("maanantai", "tiistai", "keskiviikko", "torstai", "perjantai", "lauantai", "sunnuntai")]
_FI_FORMS[2] = ("keskiviikko", "keskiviikkona", "keskiviikoksi", "keskiviikon")
_FI_SHORT = ("ma", "ti", "ke", "to", "pe", "la", "su")
_FI_WORDS = {form: (day, case) for day, forms in enumerate(_FI_FORMS) for case, form in enumerate(forms)}
_FI_WEEKDAY = re.compile(r"(?<![\w-])(" + "|".join(sorted(_FI_WORDS, key=len, reverse=True))
                         + r"|" + "|".join(_FI_SHORT) + r")(?![\w-])", re.IGNORECASE)


# What follows a sentence's last word: the end of the text, or a space and a new sentence or line.
_FI_SENTENCE_END = re.compile(r"$|\s*\n|\s+[A-ZÅÄÖ]")


def _fi_time(m: re.Match[str], text: str) -> bool:
    """Whether `m`, a date written d.mm. at a sentence's end, may as well be a time: an hour and
    minutes a clock is set to ("Koulu alkaa ke 8.10.", ten past eight), as a time is written
    without "klo"."""
    return (m[2] is not None and len(m[2]) == 2 and not m[3] and int(m[1]) <= 23
            and int(m[2]) % 5 == 0 and bool(_FI_SENTENCE_END.match(text, m.end())))


def _fi_dates(text: str) -> list[_Day]:
    out = _iso(text)
    for m in _FI_DATE.finditer(text):
        if _fi_time(m, text):
            continue
        month = int(m[2]) if m[2] else _FI_MONTHS.index(m[4].lower()) + 1
        year = m[3] or m[5]
        out.append(_Day(m.start(), m.end(), month, int(m[1]), int(year) if year else None))
    return out


def _fi_weekdays(text: str) -> list[_Weekday]:
    out = []
    for m in _FI_WEEKDAY.finditer(text):
        word = m[0].lower()
        if word in _FI_SHORT:
            out.append(_Weekday(m.start(), m.end(), _FI_SHORT.index(word),
                                lambda day, like=m[0]: _cased(like, _FI_SHORT[day])))
        else:
            weekday, case = _FI_WORDS[word]
            out.append(_Weekday(m.start(), m.end(), weekday,
                                lambda day, like=m[0], case=case: _cased(like, _FI_FORMS[day][case])))
    return out


_LANGUAGES = {"en": _Language(_en_dates, _en_weekdays, weekday_first=True),
              "zh": _Language(_zh_dates, _zh_weekdays, weekday_first=False),
              "fi": _Language(_fi_dates, _fi_weekdays, weekday_first=True)}


# How far back and ahead of tonight a date without its year is placed: a few weeks past, or the
# coming ten months. One in between (six weeks past, say, or eleven months ahead) can't be placed
# with confidence.
_PAST_DAYS = 28
_AHEAD_DAYS = 300


def _resolved(d: _Day, tonight: date) -> date | None:
    """`d` as a date: in its own year, or else the coming one or one a few weeks past (#1314);
    None when it doesn't exist or can't be placed so."""
    if d.year:
        try:
            return date(d.year, d.month, d.day)
        except ValueError:
            return None
    for year in (tonight.year - 1, tonight.year, tonight.year + 1):
        try:
            day = date(year, d.month, d.day)
        except ValueError:
            continue
        if -_PAST_DAYS <= (day - tonight).days <= _AHEAD_DAYS:
            return day
    return None


def _beside(w: _Weekday, dates: list[_Day], text: str, weekday_first: bool) -> _Day | None:
    """The date right next to weekday `w`, with nothing but `_BETWEEN` between them: the nearer
    one when there is one on each side, or else the one on the side the language writes it."""
    found = []
    for d in dates:
        gap = text[w.end:d.start] if d.start >= w.end else text[d.end:w.start] if d.end <= w.start else None
        if gap is not None and _BETWEEN.fullmatch(gap):
            found.append((len(gap), (d.start >= w.end) != weekday_first, d))
    return min(found, key=lambda f: f[:2])[2] if found else None


def fixed(text: str, language: str, tonight: date) -> str:
    """`text` in `language` (en, zh or fi; any other is read as English) with the weekday beside
    each date made the date's own. `tonight` places a date written without its year."""
    lang = _LANGUAGES.get(language, _LANGUAGES["en"])
    dates = lang.dates(text)
    if not dates:
        return text
    out, last = [], 0
    found = lang.weekdays(text)
    for w in found:
        d = _beside(w, dates, text, lang.weekday_first)
        if d is None or _weekday_in_range(text, w, found) or _date_in_range(text, d):
            continue
        day = _resolved(d, tonight)
        if day is None or day.weekday() == w.weekday:
            continue
        log.info("The Brief gave %s the weekday %r; it is %s", day.isoformat(), text[w.start:w.end],
                 w.write(day.weekday()))
        out += [text[last:w.start], w.write(day.weekday())]
        last = w.end
    return "".join(out) + text[last:]
