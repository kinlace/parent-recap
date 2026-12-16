"""The hosted Agent Connector's `open` for Wilma messages and news items (#1254, ADR 0063), driven
through main() by a test MCP client over stdio with the wilma CLI faked at the process boundary
(fake_sources.py). `open` takes a ref from recent_messages, upcoming or refresh and gives the whole
Wilma item through the AI filter for agents (ADR 0056). A message's text comes from the archive
only, and Wilma is never asked to read one, since Wilma marks a message read whenever its text is
read: one that came after the last evening run is said to be still unread, with refresh as the
parent's choice. A news item, which has no read state, is read from Wilma now, as a Live Read
within live_reads.py's limits. Other Sources' refs, a printout's and a missing one are told
plainly. NOW is Sunday 2026-09-27 21:00. All names, Wilmas and passwords are made up."""
from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
import time_machine

from conftest import NOW, msg
from test_agent_connector import Client, client  # noqa: F401 (fixture)
from test_agent_connector_school_record import session_saved
from test_wilma_hosted import one
from test_wilma_source import FIRST, MIA

from family_brief import run_lock, setup_wilma
from family_brief.agent_connector import reference
from family_brief.collectors import wilma as wilma_source
from family_brief.config import Config

# The tag the Household's one Wilma gives its items' ids, as the evening run and refresh make them.
SCOPE = wilma_source._scope(setup_wilma.normalized(FIRST["url"]))
MIA_NUMBER = MIA["studentNumber"]
LONG = " ".join(["Retkellä syödään eväät metsässä, ja paluu koululle on noin kello 14."] * 40)

ARCHIVED_MESSAGE = msg(
    "wilma", f"message:{SCOPE}:301", "2026-09-26T09:00:00+03:00",
    f"Hei! Perjantaina mennään retkelle Nuuksioon. Soittakaa tarvittaessa 040 123 4567. {LONG}",
    sender="Opettaja Saarinen", subject="Retki perjantaina", kid="Mia", chat="message",
    metadata={"wilma_kind": "message", "raw_id": 301, "student_number": MIA_NUMBER, "addressee_count": 30})
SENSITIVE_MESSAGE = msg(
    "wilma", f"message:{SCOPE}:302", "2026-09-26T10:00:00+03:00",
    "Mian kiusaamisesta välitunnilla: soitetaan huomenna.", sender="Rehtori Laine",
    subject="Välituntitilanne", kid="Mia", chat="message",
    metadata={"wilma_kind": "message", "raw_id": 302, "student_number": MIA_NUMBER, "addressee_count": 3})
ARCHIVED_NEWS = msg(
    "wilma", f"news:{SCOPE}:77", "2026-09-26T00:00:00+03:00", "Syysloma alkaa maanantaina.",
    sender="Rehtori Laine", subject="Syysloma", kid="Mia", chat="news",
    metadata={"wilma_kind": "news", "raw_id": 77, "student_number": MIA_NUMBER})
GMAIL = msg("gmail", "g-9", "2026-09-26T12:00:00+03:00", "Piano moves to Thursday.",
            sender="Coach <coach@example.com>", subject="Piano")

# What Wilma has now: the news item as it reads now, whole, and what came after the evening run.
NEWS_NOW = msg("wilma", "news:77", "2026-09-26T00:00:00+03:00",
               f"Syysloma alkaa maanantaina 12.10. Koulu jatkuu maanantaina 19.10. {LONG}",
               sender="Rehtori Laine", subject="Syysloma", kid="Mia", chat="news",
               metadata={"student_number": MIA_NUMBER})
NEW_NEWS = msg("wilma", "news:78", "2026-09-27T00:00:00+03:00", "Kuvauspäivä on tiistaina.",
               sender="Rehtori Laine", subject="Kuvauspäivä", kid="Mia", chat="news",
               metadata={"student_number": MIA_NUMBER})
NEW_MESSAGE = msg("wilma", "message:601", "2026-09-27T20:30:00+03:00", "Huomenna uimaan, ottakaa uimapuku.",
                  sender="Opettaja Saarinen", subject="Uinti huomenna", kid="Mia", chat="message",
                  metadata={"student_number": MIA_NUMBER, "addressee_count": 30})


def ref_of(m: Any) -> str:
    """The ref recent_messages, upcoming and refresh give the Wilma item `m`, as the evening run and
    refresh id it on this Household's one Wilma."""
    kind, _, wilma_id = m.external_id.rpartition(":")
    return reference(m.source, f"{kind.split(':')[0]}:{SCOPE}:{wilma_id}")


@pytest.fixture
def wilma(harness):
    """A Hosted Household with one Wilma sign-in for Mia, its session saved half an hour ago, an
    evening archived last night, and Wilma now giving the news item and what came since."""
    harness.config["hosted"] = True
    one(harness)
    harness.set_up_sources()
    harness.write_archive("2026-09-26", {
        "generated_at": "2026-09-26T21:00:00+03:00",
        "messages": [m.to_dict() for m in (ARCHIVED_MESSAGE, SENSITIVE_MESSAGE, ARCHIVED_NEWS, GMAIL)],
        "summary": {"per_kid": []}, "calendar_created": [], "delivered": True})
    harness.sources["wilma"] = [NEWS_NOW, NEW_NEWS, NEW_MESSAGE]
    session_saved(NOW - timedelta(minutes=30))
    return harness.source_fakes["wilma"]


def opened(client: Client, ref: Any) -> dict[str, Any]:
    with time_machine.travel(NOW, tick=False):
        return client.answer("open", ref=ref)


def refused(client: Client, **arguments: Any) -> str:
    with time_machine.travel(NOW, tick=False):
        answer = client.call("open", **arguments)
    assert answer["isError"] is True
    said = answer["content"][0]["text"]
    assert "\n" not in said
    return said


def read_a_message(ran: list[list[str]]) -> bool:
    """Whether the faked CLI was asked for a message's text, which marks it read in Wilma."""
    return any(args[:2] == ["messages", "read"] for args in ran)


# ── The tool

def test_a_hosted_household_s_agent_finds_open_after_school_record(harness, client):
    harness.config["hosted"] = True

    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    tools = {t["name"]: t for t in answers[2]["result"]["tools"]}
    assert list(tools)[-2:] == ["school_record", "open"]
    tool = tools["open"]
    assert tool["annotations"] == {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}
    assert tool["inputSchema"]["required"] == ["ref"] and set(tool["inputSchema"]["properties"]) == {"ref"}
    for words in ("ref", "recent_messages", "upcoming", "Wilma-viesti", "tiedote", "news", "never marks"):
        assert words in tool["description"], words
    assert "open" in answers["init"]["result"]["instructions"]


@pytest.mark.parametrize("household", ["local", "demo"])
def test_open_is_a_hosted_household_s_only(harness, client, household):
    if household == "demo":
        harness.config.update(hosted=True, demo=True)

    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                             {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                              "params": {"name": "open", "arguments": {"ref": "m-000000000000"}}})

    assert "open" not in [t["name"] for t in answers[2]["result"]["tools"]]
    assert answers[3]["result"]["isError"] is True


# ── A Wilma message: from the archive only

def test_an_archived_message_opens_in_full_from_the_archive_without_reaching_wilma(harness, client, wilma):
    result = opened(client, ref_of(ARCHIVED_MESSAGE))

    assert wilma.ran == []  # neither read nor listed: the archive has it
    assert result["opened"] is True and result["read_from"] == "archive"
    assert result["as_of"] == "2026-09-26T21:00:00+03:00"
    assert (result["ref"], result["source"], result["kind"], result["kid"]) == (
        ref_of(ARCHIVED_MESSAGE), "Wilma", "message", "Mia")
    assert result["subject"] == "Retki perjantaina" and result["date"] == "2026-09-26T09:00+03:00"
    assert result["text"].endswith(LONG) and "Nuuksioon" in result["text"]
    # Through the AI filter: the teacher as a placeholder, the phone number masked.
    assert result["sender"] == "teacher A"
    text = json.dumps(result, ensure_ascii=False)
    assert "Saarinen" not in text and "040 123 4567" not in text
    assert any("archive" in n for n in result["notes"])
    assert "Nuuksioon" not in client.stderr


def test_an_archived_message_opens_while_the_evening_run_reads_wilma(harness, client, wilma):
    cfg = Config.model_validate(harness.config)

    with run_lock.exclusive(cfg):
        result = opened(client, ref_of(ARCHIVED_MESSAGE))

    assert result["opened"] is True and wilma.ran == []


def test_a_sensitive_archived_message_is_held_back_and_only_counted(harness, client, wilma):
    result = opened(client, ref_of(SENSITIVE_MESSAGE))

    assert result["opened"] is False and "text" not in result and "subject" not in result
    assert result["held_back"] == [{"source": "Wilma", "count": 1, "where": "Read them in Wilma itself, or in "
                                    "the evening Brief, which lists them."}]
    assert "kiusaamisesta" not in json.dumps(result, ensure_ascii=False)


def test_a_message_not_yet_archived_is_still_unread_and_left_to_the_parent(harness, client, wilma):
    result = opened(client, ref_of(NEW_MESSAGE))

    # Wilma's lists only, which mark nothing read; never the message itself.
    assert [args[:2] for args in wilma.ran] == [["messages", "list"]]
    assert not read_a_message(wilma.ran)
    assert result["opened"] is False and "text" not in result
    assert (result["kind"], result["kid"], result["date"]) == ("message", "Mia", "2026-09-27T20:30+03:00")
    said = " ".join(result["notes"])
    assert "still unread in Wilma" in said and "refresh" in said and "mark it read" in said
    assert "parent" in said
    assert "uimapuku" not in json.dumps(result, ensure_ascii=False)


def test_a_message_not_yet_archived_that_wilma_shows_as_read_says_refresh_gives_it(harness, client, wilma):
    listed = wilma.prints(["messages", "list"])
    for block in listed["students"]:
        for item in block["messages"]:
            item["unread"] = False  # the parent read it in Wilma, or a refresh did
    wilma.answers[("messages", "list")] = listed

    result = opened(client, ref_of(NEW_MESSAGE))

    assert not read_a_message(wilma.ran)
    assert result["opened"] is False
    said = " ".join(result["notes"])
    assert "already read in Wilma" in said and "refresh" in said and "still unread" not in said


# ── A news item: from Wilma now, a Live Read

def test_an_archived_news_item_is_read_whole_from_wilma_now(harness, client, wilma):
    archived = sorted(p.name for p in harness.archive_dir.glob("*.json"))

    result = opened(client, ref_of(ARCHIVED_NEWS))

    assert wilma.ran == [["news", "read", "77", "--student", MIA_NUMBER]]
    assert result["opened"] is True and result["read_from"] == "Wilma"
    assert result["as_of"] == "2026-09-27T21:00:00+03:00"
    assert result["kind"] == "news" and result["ref"] == ref_of(ARCHIVED_NEWS)
    assert result["text"].startswith("Syysloma alkaa maanantaina 12.10.") and result["text"].endswith(LONG)
    assert result["sender"] == "teacher A"  # a principal is staff, shown as a placeholder too
    assert "Laine" not in json.dumps(result, ensure_ascii=False)
    assert "Syysloma" not in client.stderr
    # Nothing read is kept: the archive is as it was.
    assert sorted(p.name for p in harness.archive_dir.glob("*.json")) == archived


def test_a_news_item_since_the_evening_run_is_found_in_wilma_s_list_and_read(harness, client, wilma):
    result = opened(client, ref_of(NEW_NEWS))

    assert [args[:3] for args in wilma.ran] == [["messages", "list", "--all-students"],
                                                ["news", "list", "--all-students"],
                                                ["news", "read", "78"]]
    assert result["opened"] is True and result["text"] == "Kuvauspäivä on tiistaina."


def test_no_message_is_ever_read_from_wilma_whatever_is_opened(harness, client, wilma):
    for m in (ARCHIVED_MESSAGE, SENSITIVE_MESSAGE, ARCHIVED_NEWS, NEW_NEWS, NEW_MESSAGE):
        opened(client, ref_of(m))
    refused(client, ref="m-0123456789ab")

    assert wilma.ran and not read_a_message(wilma.ran)


def test_a_news_item_is_counted_as_a_live_read_and_the_21st_in_15_minutes_is_refused(harness, client, wilma):
    for minute in range(20):
        with time_machine.travel(NOW + timedelta(minutes=minute // 2), tick=False):
            client.answer("open", ref=ref_of(ARCHIVED_NEWS))
    wilma.ran.clear()

    with time_machine.travel(NOW + timedelta(minutes=10), tick=False):
        answer = client.call("open", ref=ref_of(ARCHIVED_NEWS))
        school = client.call("school_record")
        message = client.answer("open", ref=ref_of(ARCHIVED_MESSAGE))  # from the archive, no Live Read

    assert answer["isError"] is True and school["isError"] is True
    assert "20" in answer["content"][0]["text"] and "21:15" in answer["content"][0]["text"]
    assert wilma.ran == [] and message["opened"] is True


def test_no_news_item_is_read_while_the_evening_run_reads_wilma(harness, client, wilma):
    cfg = Config.model_validate(harness.config)

    with run_lock.exclusive(cfg):
        said = refused(client, ref=ref_of(ARCHIVED_NEWS))

    assert wilma.ran == [] and "evening run" in said and "21:05" in said


def test_a_news_item_wilma_cant_give_now_is_said_in_one_line(harness, client, wilma):
    wilma.answers[("news", "read")] = (1, {"status": "error", "code": "login_failed", "message": "Wilma login failed"})

    said = refused(client, ref=ref_of(ARCHIVED_NEWS))

    assert "Wilma" in said and "sign-in" in said and "recent_messages" in said


# ── Refs open doesn't open

def test_another_source_s_ref_says_only_wilma_items_open(harness, client, wilma):
    said = refused(client, ref=reference("gmail", "g-9"))

    assert "Only Wilma" in said and "Gmail" in said and "recent_messages" in said
    assert wilma.ran == []


def test_a_printout_s_ref_says_it_cant_be_opened_yet_and_where_it_is_in_wilma(harness, client, wilma):
    said = refused(client, ref="p-0123456789ab")

    assert "printout" in said and "Tulosteet" in said and wilma.ran == []


@pytest.mark.parametrize("ref", ["u-0123456789ab", "hello", "", 42, None])
def test_a_ref_that_isn_t_one_open_takes_is_said_without_reading_wilma(harness, client, wilma, ref):
    said = refused(client, ref=ref) if ref is not None else refused(client)

    assert "ref" in said and wilma.ran == []


def test_a_missing_ref_is_said_after_looking_at_what_wilma_lists_now(harness, client, wilma):
    said = refused(client, ref="m-0123456789ab")

    assert [args[:2] for args in wilma.ran] == [["messages", "list"], ["news", "list"]]
    assert "m-0123456789ab" in said and "recent_messages" in said


def test_a_ref_not_archived_on_a_household_without_wilma_reads_nothing(harness, client):
    harness.config["hosted"] = True
    harness.config["wilma"] = {"enabled": False}
    harness.write_archive("2026-09-26", {
        "generated_at": "2026-09-26T21:00:00+03:00", "messages": [GMAIL.to_dict()],
        "summary": {"per_kid": []}, "calendar_created": [], "delivered": True})

    said = refused(client, ref="m-0123456789ab")

    assert "m-0123456789ab" in said and "Wilma" in said
