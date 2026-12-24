"""The days the title of a school message or news item gives, and whether two titles are about the
same matter: what the first Brief's Recent Weeks picks older items by (ADR 0066)."""
from __future__ import annotations

import re
from datetime import date, timedelta

_FLAGS = re.IGNORECASE
_MONTHS = {name: n for n, names in enumerate((
    "tammikuu january januari jan", "helmikuu february februari feb", "maaliskuu march mars mar",
    "huhtikuu april apr", "toukokuu may maj", "kesäkuu june juni jun", "heinäkuu july juli jul",
    "elokuu august augusti aug", "syyskuu september sep sept", "lokakuu october oktober oct okt",
    "marraskuu november nov", "joulukuu december dec"), 1) for name in names.split()}
_MONTH = "(?P<{0}>" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")(?:n|ta|ssa)?\b\.?"
_TO = r"\s*[-–—]\s*"
_YEAR = r"(?:\.\s?(?P<{0}>\d{{4}})(?!\d)|\.(?P<{0}s>\d{{2}})(?![\d.:]))?"
_NTH = r"(?:\.|st|nd|rd|th)?"
# "klo 9.10-10.00", "at 18:15" and any 18:15 are times, not days.
_TIME = re.compile(r"\b(?:klo|kello|kl|at)\b\.?\s*\d{1,2}(?:[.:]\d{2})?(?:" + _TO + r"\d{1,2}(?:[.:]\d{2})?)?(?!\d)"
                   r"|\b\d{1,2}:\d{2}\b", _FLAGS)
_DAYS = re.compile(
    r"(?<![\d.])(?:"
    # 21.12.–6.1.2027
    r"(?P<d1>\d{1,2})\.(?P<m1>\d{1,2})" + _YEAR.format("y1") + r"\.?" + _TO
    + r"(?P<d2>\d{1,2})\.(?P<m2>\d{1,2})(?!\d)" + _YEAR.format("y2")
    # 8.–15.1.2027
    + r"|(?P<d3>\d{1,2})\.?" + _TO + r"(?P<d4>\d{1,2})\.(?P<m4>\d{1,2})(?!\d)" + _YEAR.format("y4")
    # 26.1.2027
    + r"|(?P<d5>\d{1,2})\.(?P<m5>\d{1,2})(?!\d)" + _YEAR.format("y5")
    # 8.–15. tammikuuta 2027, 8 January
    + r"|(?P<d6>\d{1,2})" + _NTH + "(?:" + _TO + r"(?P<d7>\d{1,2})" + _NTH + r")?\s+(?:of\s+)?"
    + _MONTH.format("n6") + r"(?:\s+(?P<y6>\d{4}))?"
    # tammikuun 8., January 8–15, 2027
    + r"|\b" + _MONTH.format("n8") + r"\s+(?P<d8>\d{1,2})(?!\d)" + _NTH
    + "(?:" + _TO + r"(?P<d9>\d{1,2})(?!\d)" + _NTH + r")?(?:,?\s+(?P<y8>\d{4}))?"
    + ")", _FLAGS)
# A day without its year is placed near when its title was sent, as schools write about what's
# coming; one that can't be placed so is left out rather than guessed.
_BEFORE, _AFTER = timedelta(days=60), timedelta(days=300)


def _day(day: str, month: int, year: int | None, sent: date | None, earliest: date | None = None) -> date | None:
    if year is None and sent is None:
        return None
    for y in [year] if year else (sent.year - 1, sent.year, sent.year + 1):
        try:
            found = date(y, month, int(day))
        except ValueError:
            continue
        if year or (earliest or sent - _BEFORE) <= found <= sent + _AFTER:
            return found
    return None


def _year(m: re.Match[str], name: str) -> int | None:
    if m[name]:
        return int(m[name])
    return 2000 + int(m[f"{name}s"]) if m[f"{name}s"] else None


def _span(m: re.Match[str], sent: date | None) -> tuple[date, date] | None:
    """The first and last day `m` gives, or None when one doesn't exist or can't be placed."""
    if m["d1"]:
        ends, starts = _year(m, "y2"), _year(m, "y1")
        (d1, m1), (d2, m2) = (m["d1"], int(m["m1"])), (m["d2"], int(m["m2"]))
        if starts is None and ends is not None:
            starts = ends - ((m1, int(d1)) > (m2, int(d2)))
        first = _day(d1, m1, starts, sent)
        last = _day(d2, m2, ends, sent or first, first) if first else None
    else:
        if m["d3"]:
            d1, d2, month, year = m["d3"], m["d4"], int(m["m4"]), _year(m, "y4")
        elif m["d5"]:
            d1, d2, month, year = m["d5"], m["d5"], int(m["m5"]), _year(m, "y5")
        else:
            d1, d2, name, y = ("d6", "d7", "n6", "y6") if m["d6"] else ("d8", "d9", "n8", "y8")
            d1, d2, month, year = m[d1], m[d2] or m[d1], _MONTHS[m[name].lower()], int(m[y]) if m[y] else None
        first, last = _day(d1, month, year, sent), _day(d2, month, year, sent)
    return (first, last) if first and last and first <= last else None


def days(title: str, sent: date | None) -> list[tuple[date, date]]:
    """The days `title`, sent on `sent`, gives, each from its first to its last. A 9.10 with no dot
    after it may as well be ten past nine, so beside another day it isn't one."""
    text = _TIME.sub(" ", title)
    found = [(span, bool(m["d5"]) and m[0].endswith((".05", ".10")) and text[m.end():m.end() + 1] != ".")
             for m in _DAYS.finditer(text) if (span := _span(m, sent))]
    return [span for span, maybe_a_time in found if not maybe_a_time] or [span for span, _ in found]


def _key(title: str) -> set[str]:
    """What a title is about, without its days: the stems of its words, and its numbers, so 3rd
    and 7th graders' applications stay apart."""
    rest = _DAYS.sub(" ", _TIME.sub(" ", title)).casefold()
    return {w if w.isdigit() else w[:5] for w in re.findall(r"\w+", rest)
            if (w.isdigit() or len(w) >= 4) and not w.startswith(("muist", "påminn", "remind"))}


def same_matter(a: str, a_days: list[tuple[date, date]], b: str, b_days: list[tuple[date, date]]) -> bool:
    """Whether the titles `a` and `b`, with the days each gives, are about one matter, such as a trip
    and its reminder."""
    if a_days and b_days and a_days != b_days:
        return False
    ka, kb = _key(a), _key(b)
    return ka == kb or (min(len(ka), len(kb)) >= 2 and (ka <= kb or kb <= ka))
