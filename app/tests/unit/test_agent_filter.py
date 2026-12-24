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


# ── What got through to the agent in a parent's own archive (2026-12-23), with made-up values

from family_brief.agent_filter import AgentFilter  # noqa: E402
from family_brief.config import Config  # noqa: E402

KIDS = Config(kids=[{"name": "Harry Zhao", "everyday_name": "Harry"}, {"name": "Mia"}])

EXAM = {"source": "wilma", "sender": None, "subject": "Exam: Music",
        "body": "[2026-12-04 Fri · in 3 days]\nSubject: Music\nExam: Rhythm\nTeacher: Ilmari Esimerkki"}
BAKE_SALE = {"source": "whatsapp", "sender": "Anna Vanhempi", "chat_name": "5B parents",
             "body": "Maksutiedot/Payment info:\nMobilePay: 1234AB\nPankkitili/bank transfer:\nEsimerkkipankki\n"
                     "FI21 1234 5600 0007 85\nSaaja/receiver: Kaisa Malli-Testinen"}


def test_a_wilma_exams_teacher_is_a_placeholder_though_they_sent_nothing_else():
    agent = AgentFilter(KIDS, [EXAM])

    text = agent.text(EXAM["body"])

    assert "Esimerkki" not in text and "Ilmari" not in text
    assert text.endswith("Teacher: teacher A")


def test_a_payees_name_and_bank_account_are_placeholders_in_the_message_and_the_brief():
    agent = AgentFilter(KIDS, [BAKE_SALE])
    brief = ("- [ ] If Harry wants a pastry: pay by MobilePay 1234AB or to Esimerkkipankki FI21 1234 5600 0007 85 "
             "(payee Kaisa Malli-Testinen)")

    for text in (agent.text(BAKE_SALE["body"]), agent.text(brief)):
        assert "Malli-Testinen" not in text and "Kaisa" not in text
        assert "FI21" not in text and "0007 85" not in text
        assert "[bank account 1]" in text
    assert "Harry" in agent.text(brief)


@pytest.mark.parametrize("header", [
    "⚠️ 今日 LLM 总结失败，以下是原始消息清单（详见 ~/FamilyBrief 归档）：",
    "⚠️ Tonight's Digest could not be written (all of them are in the archive in /Users/someone/ParentRecap):",
    r"(the archive is in C:\Users\someone\ParentRecap)",
    "(in /Users/Kaisa someone/ParentRecap/2026-10-25.html)",
    r"(in C:\Users\Kaisa someone\ParentRecap\2026-10-25.html)",
    r"(in c:\users\someone\ParentRecap)",
    "(in /home/someone/Parent Recap/ParentRecap/2026-10-25.html)",
])
def test_a_folder_on_the_familys_computer_in_an_archived_brief_is_not_shown(header):
    text = AgentFilter(KIDS, []).text(header)

    assert "FamilyBrief" not in text and "someone" not in text and "ParentRecap" not in text
    assert "[a folder on the family's computer]" in text


def test_a_tilde_that_is_no_folder_stays():
    assert AgentFilter(KIDS, []).text("about ~20 € each") == "about ~20 € each"


# ── A child's name before a family word (#1365, option C)

def test_a_child_named_before_a_family_word_is_a_classmate_wherever_the_batch_names_them():
    posts = [{"source": "whatsapp", "sender": "Anna Vanhempi", "chat_name": "5B parents",
              "body": "Eetun äiti tuo pullaa, 小明妈妈 tuo mehua"},
             {"source": "whatsapp", "sender": "Kaisa", "chat_name": "5B parents",
              "body": "Eetu ja 小明 voivat tulla klo 17, Harry myös"}]
    agent = AgentFilter(KIDS, posts)

    texts = [agent.text(p["body"]) for p in posts]

    assert texts == ["classmate A:n äiti tuo pullaa, classmate B妈妈 tuo mehua",
                     "classmate A ja classmate B voivat tulla klo 17, Harry myös"]


def test_another_child_with_a_kids_first_name_and_an_initial_is_a_classmate():
    post = {"source": "whatsapp", "sender": "Kati (Harry S:n äiti)", "chat_name": "5B parents",
            "body": "Harry S:n pipo on hukassa, Harry myös etsii"}
    agent = AgentFilter(KIDS, [post])

    assert agent.text(post["body"]) == "classmate A:n pipo on hukassa, Harry myös etsii"


def test_a_child_named_without_a_family_word_still_gets_through():
    post = {"source": "whatsapp", "sender": "Anna Vanhempi", "chat_name": "5B parents",
            "body": "Eetu forgot his hat at Harry's"}

    assert AgentFilter(KIDS, [post]).text(post["body"]) == "Eetu forgot his hat at Harry's"
