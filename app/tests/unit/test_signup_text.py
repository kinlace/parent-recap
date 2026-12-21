"""The sign-up page's text in each of its languages (#1339): every key the English has, with the
same placeholders, and in a best-effort language the line that says AI translated it."""
from __future__ import annotations

import string

import pytest

from family_brief.signup import page
from family_brief.signup.invites import BEST_EFFORT, LANGUAGES, PAGE_LANGUAGES, RECIPIENT_LANGUAGES


def fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name is not None}


def test_the_page_is_in_every_language_a_recipient_may_pick():
    assert PAGE_LANGUAGES == RECIPIENT_LANGUAGES == LANGUAGES + BEST_EFFORT
    assert set(page.TEXT) == set(PAGE_LANGUAGES) == set(page.NAMES) == set(page.CONNECTING)
    assert set(page.RTL) <= set(BEST_EFFORT)


@pytest.mark.parametrize("language", PAGE_LANGUAGES)
def test_each_language_has_every_key_with_the_english_placeholders(language):
    english, text = page.TEXT["en"], page.TEXT[language]
    extra = {"ai_note"} if language in BEST_EFFORT else set()
    assert set(text) == set(english) | extra
    for key, said in english.items():
        assert fields(text[key]) == fields(said), key
        assert text[key].strip(), key


@pytest.mark.parametrize("language", BEST_EFFORT)
def test_a_best_effort_language_never_leaves_the_english_word_brief(language):
    """Each says its own word for the Brief, as the page's reviewed languages do."""
    assert not [key for key, said in page.TEXT[language].items() if "Brief" in said]
