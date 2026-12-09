"""The AI filter for agents' naming on its own (ADR 0056): what a Third Party is called in an Agent
Connector result. The Agent Connector's use of it is in e2e/test_agent_connector.py."""
from __future__ import annotations

import pytest

from family_brief.agent_filter import letters, role_of, role_placeholder


@pytest.mark.parametrize("index, expected", [
    (0, "A"), (1, "B"), (25, "Z"), (26, "AA"), (27, "AB"), (51, "AZ"), (52, "BA"), (701, "ZZ"), (702, "AAA"),
])
def test_placeholders_are_lettered_as_a_spreadsheet_names_its_columns(index, expected):
    assert letters(index) == expected


@pytest.mark.parametrize("role, index, expected", [
    ("classmate", 0, "classmate A"),
    ("parent", 1, "parent B"),
    ("teacher", 2, "teacher C"),
    ("coach", 3, "coach D"),
    ("person", 4, "person E"),
    ("person", 26, "person AA"),
])
def test_a_placeholder_says_who_the_person_is_and_their_letter(role, index, expected):
    assert role_placeholder(role, index) == expected


@pytest.mark.parametrize("display, source, expected", [
    # A word beside the name says it, in any Source
    ("Opettaja Virtanen", "wilma", "teacher"),
    ("Rehtori Saarinen", "gmail", "teacher"),
    ("Principal Jane Smith <jane.smith@kilo.example.fi>", "gmail", "teacher"),
    ("李老师", "whatsapp", "teacher"),
    ("Coach Mike Brown <mike.brown@kilofc.example.com>", "gmail", "coach"),
    ("Valmentaja Pekka", "whatsapp", "coach"),
    ("王教练", "gmail", "coach"),
    ("Huoltaja Laine", "wilma", "parent"),
    ("Tom's mum", "gmail", "parent"),
    ("小明妈妈", "gmail", "parent"),
    # Or else where the Source's senders usually are
    ("Maija Mäkinen", "wilma", "teacher"),
    ("Anna", "whatsapp", "parent"),
    ("Sarah Jones", "myclub", "coach"),
    ("Maija Mäkinen <maija.makinen@kilo.example.fi>", "gmail", "person"),
    ("Someone", None, "person"),
    # A role word inside a longer word is no role
    ("Opettajainhuone Info", "gmail", "person"),
])
def test_a_senders_role_comes_from_the_words_beside_the_name_or_else_the_source(display, source, expected):
    assert role_of(display, source) == expected
