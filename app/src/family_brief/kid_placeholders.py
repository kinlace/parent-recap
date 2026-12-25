"""Each Kid as Kid A, Kid B, in the Household's Kid order (ADR 0013): for Weekend Picks' model,
which never sees a Kid's name, and for the evening Brief's model calls while the AI filter's
mask_kids switch is on (#268)."""
from __future__ import annotations

import re
from collections.abc import Callable, Collection
from typing import Any

from .ai_filter import _OF_A_PERSON, _UPPER, inflected, name_stems, namesakes
from .config import Kid

# For the model's instructions, wherever a payload has the Kids as their placeholders (#268).
INSTRUCTION = ("Each kid is a placeholder such as Kid A, in kid_profiles and wherever a message names them, and "
               "the program puts their names back. Call each kid by their placeholder exactly as written, in "
               "every language: never translate it or guess a name. In Finnish, a case ending goes after a "
               "kid's placeholder with a colon, as in Kid A:lle")

_LATIN = "A-Za-zÀ-ÖØ-öø-ÿ"
# Finnish case endings a Kid's name may carry in a parent's own text (Mian, Mialle).
_FINNISH_ENDINGS = ("n", "a", "ä", "ta", "tä", "na", "nä", "ksi", "lla", "llä", "lta", "ltä", "lle",
                    "ssa", "ssä", "sta", "stä", "kin")
_CLITICS = "(?:kin|kaan|kään)"
# A placeholder, with the Finnish case ending `mask` wrote after a colon (Kid A:lle), if any.
_PLACEHOLDER = re.compile(r"(?<![A-Za-z])Kid ([A-Z])(?::([A-Za-zäöÄÖ]+))?(?![A-Za-z])")


class KidPlaceholders:
    """Each Kid as Kid A, Kid B (in the Household's Kid order), and back. Every name, everyday
    name and alias of a Kid becomes their placeholder, and the Recipient sees the everyday name
    wherever the model wrote one."""

    def __init__(self, kids: list[Kid]):
        self.kids = kids[:26]
        by_term: dict[str, tuple[str, str]] = {}  # each term once, for the first Kid it names
        for i, kid in enumerate(self.kids):
            first = kid.name.split()[0] if len(kid.name.split()) > 1 else None
            for term in (kid.name, first, kid.everyday_name, *kid.aliases):
                if term and term.strip():
                    by_term.setdefault(term.strip().casefold(), (term.strip(), self.placeholder(i)))
        terms = sorted(by_term.values(), key=lambda tp: len(tp[0]), reverse=True)  # full name first
        self._placeholders: list[str] = []  # by match group: the placeholder its form stands for
        alternatives = []
        for term, placeholder in terms:
            for stem, endings in self._forms(term):
                alternatives.append(self._form_pattern(len(self._placeholders), term, stem, endings))
                self._placeholders.append(placeholder)
        self._whole_names = [_whole_name(kid) for kid in self.kids]
        self._pattern = re.compile("|".join(alternatives), re.IGNORECASE) if alternatives else None

    @staticmethod
    def placeholder(i: int) -> str:
        return f"Kid {chr(ord('A') + i)}"

    @staticmethod
    def _forms(term: str) -> list[tuple[str, str]]:
        """The stems a term stands in text with, each with the Finnish endings it takes: the term
        itself with any or none, and for a Latin name the stems its last word changes to (Pekka as
        Pekan, Elias as Eliaksen), which always take one."""
        if not re.match(f"[{_LATIN}]", term[-1]):
            return [(term, "")]
        last = term.split()[-1]
        changed = [(term[:len(term) - len(last)] + stem, endings)
                   for stem, endings in (name_stems(last) if len(last) >= 3 else [])]
        return [(term, f"(?:{'|'.join(_FINNISH_ENDINGS)})?"), *changed]

    @staticmethod
    def _form_pattern(j: int, term: str, stem: str, endings: str) -> str:
        """One form of the term on its own, not inside a longer Latin word: the stem as group j,
        then its ending and a clitic, if any."""
        latin = re.compile(f"[{_LATIN}]")
        before = f"(?<![{_LATIN}])" if latin.match(term[0]) else ""
        after = f"{endings}{_CLITICS}?(?![{_LATIN}])" if latin.match(term[-1]) else ""
        return f"{before}(?P<f{j}>{re.escape(stem)}){after}"

    def mask(self, text: str) -> str:
        """`text` with every Kid's name or alias as their placeholder, an inflected one as `Kid A:lle`."""
        if not self._pattern:
            return text
        for i, whole_name in enumerate(self._whole_names):
            text = _with_whole_names(text, whole_name, self.placeholder(i))
        def one(m: re.Match) -> str:
            ending = m.group()[len(m.group(m.lastgroup)):]
            return self._placeholders[int(m.lastgroup[1:])] + (f":{ending}" if ending else "")
        return self._pattern.sub(one, text)

    def mask_all(self, value: Any, keep: Collection[str] = ()) -> Any:
        """`value` with `mask` applied to every string in it, except under the `keep` keys."""
        return _walk(value, self.mask, keep)

    def restore_all(self, value: Any) -> Any:
        """`value` with `restore` applied to every string in it."""
        return _walk(value, self.restore)

    def restore(self, text: str) -> str:
        """`text` with each Kid's placeholder as the name the Brief calls them by. A Finnish case
        ending joins a name that ends in a vowel (Kid A:lle as Mialle, Pekalle) and keeps its colon
        after other consonants, where the right form would need the name's own stem. The ending
        follows the name's vowel harmony (Kid A:lta as Mimiltä)."""
        def one(m: re.Match) -> str:
            i = ord(m.group(1)) - ord("A")
            if i >= len(self.kids):
                return m.group()
            return inflected(self.kids[i].called(), m.group(2) or "")
        return _PLACEHOLDER.sub(one, text)


def _first_names(kid: Kid) -> set[str]:
    """What `kid` is called by alone, in Latin letters: the first name and the aliases."""
    return {term.strip() for term in (kid.everyday_name or kid.name.split()[0], *kid.aliases)
            if re.fullmatch(f"[{_LATIN}-]+", term.strip())}


def namesakes_of(kid: Kid, text: str | None, *, is_name: bool = False) -> list[str]:
    """The others `text` calls by one of `kid`'s first names and another surname's initial (Eevi S
    beside the Kid Eevi Harjanlehto), as display names (ai_filter.namesakes). None for a Kid whose
    surname the setup doesn't give: the initial may be their own. Each part of a double surname
    has an initial of the Kid's own."""
    first_names = _first_names(kid)
    own = {part[0].upper() for term in kid.match_terms() if len(term.split()) > 1
           for word in term.split() if word not in first_names for part in word.split("-") if part}
    return [n for first in sorted(first_names) for n in namesakes(text, first, own, is_name=is_name)] if own else []


# A Finnish surname in -nen as text has it: Korhonen, Korhosen, Korhoselle.
_NEN = (rf"(?P<stem>[{_UPPER}][{_LATIN}-]{{1,40}}?)"
        rf"(?:nen|se(?:n|ll[aä]|lt[aä]|lle|ksi|n[aä])){_CLITICS}?(?![{_LATIN}-])")
_NOT_A_SURNAME = frozenset("""ennen toinen huominen eilinen viimeinen ensimmäinen 
    edellinen jokainen kolmonen hänen onnellinen iloinen suomalainen
    punainen sininen keltainen valkoinen""".split())


def _own_words(kid: Kid) -> set[str]:
    """Every word of the names `kid` goes by, and each part of a double one, casefolded."""
    return {part.casefold() for term in kid.match_terms() for word in term.split() for part in (word, *word.split("-"))}


def _surname(kid: Kid) -> list[str]:
    """The words of `kid`'s surname: what the full name has before the first name, as Wilma writes
    it, or else its last word. A second name is none: Maria may as well be another child's."""
    words, first_names = kid.name.split(), _first_names(kid)
    first = next((i for i, word in enumerate(words) if word in first_names), None)
    return [] if len(words) < 2 or first is None else words[:first] or words[-1:]


# The endings a surname has after a first name, where it is a person's: not those that say where
# (Aino Lahdessa may be in Lahti).
_OF_A_NAME = "(?:n|a|ä|ta|tä|lla|llä|lta|ltä|lle)"


def _whole_name(kid: Kid) -> re.Pattern[str] | None:
    """`kid`'s first name with their own surname right after or before it (Aino Virtasen, Virtasen
    Ainolle, Virtanen, Aino), or with its initial where that is a person's (Aino V:n), as one name,
    so that no surname or initial stays beside the placeholder (#1382). The surname is written with a
    capital, and whichever comes first has no other case ending, as in a name: Ainon Rannalle isn't
    one. Groups: `after` the surname's ending, `first` the first name with its own."""
    if not kid.everyday_name:  # Virtanen Aino or Aino Virtanen: which word is the surname isn't known
        return None
    surname = " ".join(_surname(kid))
    if len(surname) < 3 or not re.match(f"[{_LATIN}]", surname):
        return None
    firsts = "|".join(map(re.escape, sorted(_first_names(kid), key=len, reverse=True)))
    *lead, last = surname.split()
    start = "".join(re.escape(w) + r"[ \u00a0]+" for w in lead)
    forms = [rf"{start}{re.escape(last)}(?P<after0>{_OF_A_NAME})?",
             *(rf"{start}{re.escape(stem)}(?P<after{i}>{_OF_A_NAME})" for i, (stem, _) in enumerate(name_stems(last), 1))]
    genitive = [re.escape(surname), *(rf"{start}{re.escape(stem)}n" for stem, _ in name_stems(last))]
    second = [w for w in kid.name.split() if w not in (*_first_names(kid), *_surname(kid))]
    wilma = (rf"{re.escape(surname)}[ \u00a0]+(?:{firsts})(?:[ \u00a0]+(?:{'|'.join(map(re.escape, second))}))+(?![{_LATIN}-])|"
             if second else "")
    middle = "".join(f"(?: {re.escape(w)})?" for w in second)
    initials = "".join(sorted({part[0].upper() for w in _surname(kid) for part in w.split("-") if part}))
    edge = rf"(?<![{_LATIN}-])"
    return re.compile(
        rf"{edge}{wilma}{edge}(?:{firsts}){middle}[ \u00a0]+(?:{'|'.join(forms)})(?![{_LATIN}-])"
        rf"|{edge}(?<!⟧ )(?:{'|'.join(genitive)})[ \u00a0]+(?=(?P<first>{'|'.join(_written(f) for f in _first_names(kid))}))"
        rf"|(?<![{_LATIN}-])(?<![{_LATIN}⟧] ){re.escape(surname)},[ \u00a0]+(?=(?P<listed>(?:{firsts})(?![{_LATIN}-])))"
        rf"|{edge}(?i:{firsts})[ \u00a0]+(?P<initial>[{initials}]{_OF_A_PERSON}"
        rf"|[{initials.lower()}](?=:(?:n|ll[aä]|lt[aä]|lle)(?![{_LATIN}])))")


def _with_whole_names(text: str, pattern: re.Pattern[str] | None, placeholder: str) -> str:
    """`text` with each whole name `pattern` finds as `placeholder`, or without the surname before a
    first name, which the terms then find with its own case ending."""
    def one(m: re.Match[str]) -> str:
        if m.group("first") or m.group("listed"):
            return ""
        ending = next((e for k, e in m.groupdict().items() if k.startswith("after") and e), "")
        return placeholder + (f":{ending}" if ending else "")
    return pattern.sub(one, text) if pattern else text


def surnames_beside(kid: Kid, text: str | None) -> list[str]:
    """The surnames in -nen that `text` has right after `kid`'s first name, or in the genitive right
    before it within a sentence (Eevi Korhosen pipo, onko Korhosen Eevin pipo), but not the Kid's own,
    for the AI filter to mask (#1382). Only the surname is someone else's: Eevi Korhosen kyydissä is
    the Kid in Korhonen's car, so the first name stays the Kid's."""
    own, found = _own_words(kid), {}
    for first in sorted(_first_names(kid)):
        after = rf"(?<![{_LATIN}-]){re.escape(first)}[ \u00a0]+{_NEN}"
        before = rf"(?<=[a-zäöå,] )(?P<stem>[{_UPPER}][{_LATIN}-]{{1,40}}?)sen[ \u00a0]+(?={_written(first)})"
        for m in [*re.finditer(after, text or ""), *re.finditer(before, text or "")]:
            surname = m["stem"] + "nen"
            if surname.casefold() not in _NOT_A_SURNAME and not own & {surname.casefold(),
                                                                      *surname.casefold().split("-")}:
                found[surname] = True
    return list(found)


def _written(term: str) -> str:
    """A pattern for `term` wherever `KidPlaceholders.mask` would find it, so with Finnish endings
    too, or with a Swedish genitive's s. Its groups have no names, so it can stand in another one."""
    forms = enumerate(KidPlaceholders._forms(term))
    found = "|".join(KidPlaceholders._form_pattern(j, term, *form) for j, form in forms)
    swedish = rf"|(?<![{_LATIN}]){re.escape(term)}s(?![{_LATIN}])" if re.match(f"[{_LATIN}]", term) else ""
    return "(?:" + re.sub(r"\(\?P<f\d+>", "(?:", found) + swedish + ")"


# Forms of common first names that, in small letters, are mostly ordinary words: ainoa retki (Aino).
_ORDINARY_WORDS = frozenset(["ainoa", "toivo", "toivon", "toivoa", "onni", "onnen", "onnea", "kai", "meri",
                             "meren", "merta", "satu", "sadun", "satua", "tuuli", "tuulen", "tuulta"])


def first_name_alone(kid: Kid, text: str | None, first: str) -> bool:
    """Whether `text` calls a child by `kid`'s first name `first` and nothing in it says which one:
    the Kid's own surname or its initial (Harjanlehdon Eevi, eevi h:n), or another child of that name
    side by side with the Kid (Eevi ja Eevi S:kin). Eevi S:n pipo calls no child by it alone, but
    Eevi S:n pipo ja lisäksi Eevin lapaset does: the mittens may be either's."""
    text = re.sub(r"[ \u00a0]+", " ", text or "")
    surnames = {part for term in kid.match_terms() if len(term.split()) > 1 for word in term.split()
                if word not in _first_names(kid) for part in (word, *word.split("-")) if part}
    name, called = rf"(?<![{_LATIN}])(?i:{re.escape(first)})", _written(first)
    initials = "".join(sorted({c for surname in surnames for c in (surname[0].upper(), surname[0].lower())}))
    own = [rf"{name} (?:[{initials.upper()}](?![{_LATIN}])|[{initials}]:)"] if initials else []
    for surname in surnames:
        own += [f"(?i:{_written(surname)},? {called})", f"{name} (?i:{_written(surname)})"]
    if any(re.search(pattern, text) for pattern in own):
        return False
    other = "\0"
    text = re.sub(rf"{name} (?:[{_UPPER}][{_LATIN}-]*|[{_LATIN}](?=:))", other, text)
    joined = "(?:,| ja| sekä| och| and| &| \\+) "
    if re.search(rf"(?i:{called}){joined}{other}|{other}(?::[{_LATIN}]+)?{joined}(?i:{called})", text):
        return False
    return any(m.group() not in _ORDINARY_WORDS for m in re.finditer(f"(?i:{called})", text))


def shares_surname(kid: Kid, sender: str) -> bool:
    """Whether a sender's display name ends in `kid`'s surname, or in a part of a double one (Pekka
    Virtanen for the Kid Virtanen-Salo Mia), as the Kid's other parent's often does."""
    if not (surname := _surname(kid)):
        return False
    parts = {part.casefold() for word in surname for part in (word, *word.split("-")) if len(part) > 1}
    called = re.sub(r"[(\[].*", "", sender).split()
    return len(called) > 1 and bool(parts & {called[-1].casefold(), *called[-1].casefold().split("-")})


def _walk(value: Any, text: Callable[[str], str], keep: Collection[str] = ()) -> Any:
    if isinstance(value, str):
        return text(value)
    if isinstance(value, list):
        return [_walk(v, text, keep) for v in value]
    if isinstance(value, dict):
        return {k: v if k in keep else _walk(v, text, keep) for k, v in value.items()}
    return value
