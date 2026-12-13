"""The evening run reads WhatsApp from the Linked Device's message store (ADR 0027): the picked
groups' messages reach the Brief once, the store is pruned, the picked groups' ids are written for
the always-running job, and a link that needs a new pairing, or hasn't connected for a day (#1139), is
in the coverage line. A group marked for a digest gets a few lines of its other talk in the Brief
(#841). The Linked Device is faked as the files it leaves (fake_sources.WhatsApp)."""
from __future__ import annotations

import json
import stat
from datetime import timedelta
from pathlib import Path

import pytest
import time_machine

from conftest import CLASS_GROUP, NOW, PIANO_GROUP, SAYS_SOMETHING, msg, without_unread_note
from fake_system import LINUX
from nights import archived_summary, caught_up_last_night, payload_message_ids

from family_brief import linked_device

TONIGHT = [
    msg("whatsapp", "3EB0A1", "2026-09-27T18:02:00+03:00", "Piano moves to Wednesday 17:30",
        sender="Anna (piano)", chat="Leo piano", kid="Leo"),
    msg("whatsapp", "3EB0A2", "2026-09-27T19:45:00+03:00", "Remember reissuvihko signatures",
        sender="Parent rep", chat="3B parents", kid="Mia"),
    msg("whatsapp", "3EB0A3", "2026-09-27T20:10:00+03:00", "[image]", sender="me", chat="3B parents",
        kid="Mia"),
]


@pytest.fixture
def whatsapp_only(harness):
    """A Household whose WhatsApp has its groups picked and nothing else to read tonight, whose
    model has something to say."""
    harness.sources = {"whatsapp": list(TONIGHT)}
    harness.model_reply = SAYS_SOMETHING
    harness.config["summary_language"] = "en"
    return harness.source_fakes["whatsapp"]


def whatsapp_archived(harness) -> list[dict]:
    """Tonight's WhatsApp Messages as the archive keeps them: the model sees them with placeholders."""
    raw = json.loads((harness.archive_dir / "2026-09-27.raw.json").read_text())
    return [m for m in raw["messages"] if m["source"] == "whatsapp"]


def store_ids() -> list[str]:
    """The ids of the records in the store, as it is on disk."""
    return [json.loads(line)["id"] for line in linked_device.store().read_text().splitlines()]


def one_gmail_message(harness) -> None:
    harness.sources["gmail"] = [msg("gmail", "1001", "2026-09-27T18:00:00+03:00", "Retki huomenna",
                                    sender="teacher@kilo.example.fi", subject="Retki")]


def coverage_line(harness) -> str:
    [email] = harness.sent
    return without_unread_note(email.text).rsplit("\n\n", 1)[1]


def test_the_picked_groups_messages_reach_the_brief_once(harness, whatsapp_only):
    assert harness.run() == 0

    assert [(m["external_id"], m["chat_name"], m["kid_hint"], m["sender"]) for m in whatsapp_archived(harness)] == [
        ("3EB0A1", "Leo piano", "Leo", "Anna (piano)"),
        ("3EB0A2", "3B parents", "Mia", "Parent rep"),
        ("3EB0A3", "3B parents", "Mia", "me")]
    assert payload_message_ids(harness) == ["3EB0A1", "3EB0A2", "3EB0A3"]
    assert coverage_line(harness).endswith("WhatsApp 3 messages")

    # A reconnect hands the same messages over again: the next run has nothing new.
    with time_machine.travel(NOW + timedelta(hours=1), tick=False):
        assert harness.run() == 0

    assert len(harness.model_calls) == 1 and len(harness.sent) == 1
    assert store_ids() == [m.external_id for m in TONIGHT] * 2  # stored twice, read once


def test_a_group_no_longer_picked_is_not_read(harness, whatsapp_only):
    harness.config["whatsapp"]["chats"] = [c for c in harness.config["whatsapp"]["chats"]
                                           if c["id"] == CLASS_GROUP]

    assert harness.run() == 0

    assert payload_message_ids(harness) == ["3EB0A2", "3EB0A3"]
    assert json.loads(linked_device.picked_file().read_text()) == {"groups": [CLASS_GROUP]}


def test_a_group_renamed_on_whatsapp_but_picked_by_id_reaches_the_brief_under_its_new_name(harness, whatsapp_only):
    whatsapp_only.group_ids["3B parents 2026–27"] = CLASS_GROUP
    harness.sources["whatsapp"] = [msg("whatsapp", "3EB0B1", "2026-09-27T19:00:00+03:00",
                                       "New term, new group name", sender="Parent rep",
                                       chat="3B parents 2026–27", kid="Mia")]

    assert harness.run() == 0

    [m] = whatsapp_archived(harness)
    assert (m["chat_name"], m["kid_hint"]) == ("3B parents 2026–27", "Mia")


def test_records_past_the_longest_lookback_and_a_margin_are_pruned(harness, whatsapp_only):
    # The longest lookback is a week, as far as one widened after missed nights reaches back.
    week_and_a_day = NOW - timedelta(days=8)
    old = [whatsapp_only.record(msg("whatsapp", f"OLD{n}", (week_and_a_day - timedelta(minutes=n)).isoformat(),
                                    "Last week's news", sender="Parent rep", chat="3B parents", kid="Mia"))
           for n in (1, 2)]
    kept = whatsapp_only.record(msg("whatsapp", "KEPT", (week_and_a_day + timedelta(minutes=5)).isoformat(),
                                    "A week ago", sender="Parent rep", chat="3B parents", kid="Mia"))
    whatsapp_only.keep(*old, kept)

    assert harness.run() == 0

    assert store_ids() == ["KEPT", "3EB0A1", "3EB0A2", "3EB0A3"]


# ── Group digests (#841)

CLASS_TALK = "- Parents plan a class party before the winter break\n- Some worry the homework load grew"
WITH_DIGESTS = {**SAYS_SOMETHING, "group_digests": [
    {"group": "3B parents", "text": CLASS_TALK},
    {"group": "Leo piano", "text": "- Not asked for"}]}


def digest_ids(harness) -> list[str]:
    """The Messages the model is told come from a group that wants a digest."""
    return [m["external_id"] for m in harness.model_payload()["messages"] if m["metadata"].get("digest")]


def test_a_group_marked_for_a_digest_gets_a_few_lines_of_its_other_talk_in_the_brief(harness, whatsapp_only):
    harness.config["whatsapp"]["chats"][0]["digest"] = True  # 3B parents
    harness.model_reply = WITH_DIGESTS

    assert harness.run() == 0

    assert "group_digests" in harness.model_calls[0].system_prompt
    assert "never translate or retell the messages one by one" in harness.model_calls[0].system_prompt
    assert digest_ids(harness) == ["3EB0A2", "3EB0A3"]
    [email] = harness.sent
    assert f"💬 3B parents\n{CLASS_TALK}" in email.text
    assert ("<h3>💬 3B parents</h3><ul><li>Parents plan a class party before the winter break</li>"
            "<li>Some worry the homework load grew</li></ul>") in email.html
    # A digest of a group not marked is dropped, whatever the model wrote.
    assert "Not asked for" not in email.text and "Leo piano" not in email.html
    assert archived_summary(harness)["group_digests"] == [{"group": "3B parents", "text": CLASS_TALK}]


def test_without_a_group_marked_the_prompt_and_the_brief_are_as_before(harness, whatsapp_only):
    harness.model_reply = WITH_DIGESTS

    assert harness.run() == 0

    assert "group_digests" not in harness.model_calls[0].system_prompt
    assert digest_ids(harness) == []
    [email] = harness.sent
    assert "💬" not in email.text and "💬" not in email.html
    assert "group_digests" not in archived_summary(harness)


def test_a_marked_group_without_messages_tonight_gets_no_digest(harness, whatsapp_only):
    harness.config["whatsapp"]["chats"][0]["digest"] = True  # 3B parents, quiet tonight
    harness.sources["whatsapp"] = TONIGHT[:1]  # only Leo's piano group spoke
    harness.model_reply = WITH_DIGESTS

    assert harness.run() == 0

    assert "group_digests" not in harness.model_calls[0].system_prompt
    [email] = harness.sent
    assert "💬" not in email.text


def test_a_group_digest_names_none_of_the_people_the_ai_filter_masks(harness, whatsapp_only):
    harness.config["whatsapp"]["chats"][0]["digest"] = True
    harness.sources["whatsapp"].append(msg("whatsapp", "3EB0A4", "2026-09-27T20:30:00+03:00",
                                           "We could hold the party at our place", sender="Maija Virtanen",
                                           chat="3B parents", kid="Mia"))
    harness.model_reply = {**SAYS_SOMETHING, "group_digests": [
        {"group": "3B parents", "text": "- Maija Virtanen offered her home for the party; Maijalle kiitos\n- Mia's class"}]}

    assert harness.run() == 0

    [email] = harness.sent
    # The whole word goes, case ending and all: nothing is glued onto the Brief language's word.
    assert "- someone offered her home for the party; someone kiitos\n- Mia's class" in email.text


@pytest.mark.parametrize("language, digest, shown", [
    ("zh", "- Maija Virtanen 提议在家里办聚会，Maijalle 表示感谢", "- 有人 提议在家里办聚会，有人 表示感谢"),
    ("fi", "- Maija Virtanen tarjosi kotiaan juhliin; kiitos Maijalle ja Virtanen:lle", "- joku tarjosi kotiaan juhliin; kiitos joku ja joku"),
])
def test_a_group_digest_says_its_languages_own_word_for_a_masked_name(harness, whatsapp_only, language, digest, shown):
    harness.config["summary_language"] = language
    harness.config["whatsapp"]["chats"][0]["digest"] = True
    harness.sources["whatsapp"].append(msg("whatsapp", "3EB0A4", "2026-09-27T20:30:00+03:00",
                                           "We could hold the party at our place", sender="Maija Virtanen",
                                           chat="3B parents", kid="Mia"))
    harness.model_reply = {**SAYS_SOMETHING, "group_digests": [{"group": "3B parents", "text": digest}]}

    assert harness.run() == 0

    [email] = harness.sent
    assert f"💬 3B parents\n{shown}\n" in email.text


def test_a_marked_groups_held_back_message_stays_held_back(harness, whatsapp_only):
    harness.config["whatsapp"]["chats"][0]["digest"] = True
    harness.sources["whatsapp"].append(msg("whatsapp", "3EB0A4", "2026-09-27T20:30:00+03:00",
                                           "Two older boys keep bullying a kid on the bus.",
                                           sender="Parent rep", chat="3B parents", kid="Mia"))
    harness.model_reply = WITH_DIGESTS

    assert harness.run() == 0

    assert digest_ids(harness) == ["3EB0A2", "3EB0A3"]  # not the held-back one
    [email] = harness.sent
    assert "💬 3B parents" in email.text
    assert "3EB0A4" in archived_summary(harness)["_held_back"]


# Each language's wording of it is test_render.py's.
@pytest.mark.parametrize("paired", [True, False], ids=["paired", "needs-pairing"])
def test_the_hosted_version_never_reads_whatsapp_and_says_so(harness, whatsapp_only, paired):
    harness.system = LINUX  # ADR 0029
    harness.config["hosted"] = True
    one_gmail_message(harness)  # which the sign-up doesn't set up, but a hand-made config can
    if not paired:  # which elsewhere is a Source not read since then
        harness.source_fakes["whatsapp"].status(paired=False, connected_since=None,
                                                last_connected="2026-09-26T05:30:00.000Z",
                                                link_ended_at="2026-09-26T05:30:00.000Z")

    assert harness.run() == 0

    assert payload_message_ids(harness) == ["1001"]
    assert whatsapp_archived(harness) == []
    assert coverage_line(harness) == (
        "📥 Read tonight: Gmail 1 message · MyClub 0 events · Wilma 0 messages\n"
        "WhatsApp and Calendar links aren't read in the hosted version.")
    assert "whatsapp" not in harness.lookback_hours


def test_a_link_whatsapp_ended_is_not_read_since_then(harness):
    harness.config["summary_language"] = "en"
    harness.model_reply = SAYS_SOMETHING
    one_gmail_message(harness)
    harness.sources["whatsapp"] = list(TONIGHT)
    harness.source_fakes["whatsapp"].status(paired=False, connected_since=None,
                                            last_connected="2026-09-26T05:30:00.000Z",
                                            link_ended_at="2026-09-26T05:30:00.000Z")

    assert harness.run() == 0

    assert payload_message_ids(harness) == ["1001"]
    coverage = json.loads((harness.archive_dir / "2026-09-27.raw.json").read_text())["summary"]["_coverage"]
    assert coverage["whatsapp"] == {"count": 0, "error": "needs a new pairing", "since": "2026-09-26T08:30:00+03:00"}
    assert "WhatsApp not read since Sat 26 Sep 08:30" in coverage_line(harness)
    assert "whatsapp" not in harness.lookback_hours  # never read


def test_groups_picked_without_a_pairing_are_not_read_since_whatsapp_last_was(harness):
    # As a Household that read WhatsApp for Mac's database has it, the night after the update.
    caught_up_last_night(harness)
    harness.config["summary_language"] = "en"
    harness.model_reply = SAYS_SOMETHING
    one_gmail_message(harness)
    for chat in harness.config["whatsapp"]["chats"]:
        del chat["id"]

    assert harness.run() == 0

    assert coverage_line(harness).endswith(
        "\n⚠️ WhatsApp not read since Sat 26 Sep 21:00 (needs a new pairing). Tonight's Brief may be incomplete.")
    # Still behind, so the first run after the pairing reaches back to then.
    assert harness.state()["source_caught_up_at"]["whatsapp"] == (NOW - timedelta(days=1)).isoformat()


# ── A paired link that hasn't connected for a day or more (#1139)

def not_connected_for(harness, hours: int | None) -> None:
    """The Linked Device paired and not connected now, last connected `hours` ago, or never since
    it was paired with None."""
    last = None if hours is None else (NOW - timedelta(hours=hours)).isoformat()
    harness.source_fakes["whatsapp"].status(paired=True, connected_since=None, last_connected=last,
                                            link_ended_at=None)


@pytest.mark.parametrize("language, line", [
    ("en", "⚠️ WhatsApp hasn't connected since Sat 26 Sep 15:00, so class group messages may be missing "
           "(update Parent Recap, or ask us through Parent Recap Check). Tonight's Brief may be incomplete."),
    ("zh", "⚠️ WhatsApp 自 9月26日 周六 15:00 起一直没连上，可能漏了班级群的消息（请更新 Parent Recap，"
           "或通过 Parent Recap Check 联系我们），今天的日报可能缺这一块。"),
    ("fi", "⚠️ WhatsApp ei ole saanut yhteyttä la 26.9. klo 15.00 jälkeen, joten luokan ryhmien viestejä voi "
           "puuttua (päivitä Parent Recap tai kysy meiltä Parent Recap Checkin kautta). "
           "Tämäniltaisesta koosteesta voi puuttua jotain."),
])
def test_a_link_a_day_without_a_connection_says_so_in_the_brief(harness, whatsapp_only, language, line):
    caught_up_last_night(harness)
    harness.config["summary_language"] = language
    not_connected_for(harness, 30)

    assert harness.run() == 0

    [email] = harness.sent
    assert coverage_line(harness).endswith("\n" + line)
    assert without_unread_note(email.text).count("⚠️") == 1
    # Behind, as a Source partly read is: the run after it connects again reaches back to then.
    assert harness.state()["source_caught_up_at"]["whatsapp"] == (NOW - timedelta(days=1)).isoformat()
    # Still read, so the Run Report keeps its count and the hours as before.
    report = json.loads(harness.state_path.with_name("last-run.json").read_text())
    assert report["sources"]["whatsapp"] == {"read": 3, "not_connected_hours": 30}


@pytest.mark.parametrize("hours", [5, 0, None], ids=["five-hours", "connected", "never-connected"])
def test_a_link_less_than_a_day_without_a_connection_says_nothing(harness, whatsapp_only, hours):
    if hours != 0:  # else the fake's own status: connected now
        not_connected_for(harness, hours)

    assert harness.run() == 0

    assert coverage_line(harness).endswith("WhatsApp 3 messages")


def test_a_link_whatsapp_ended_says_only_that_it_needs_a_new_pairing(harness):
    harness.config["summary_language"] = "en"
    harness.model_reply = SAYS_SOMETHING
    one_gmail_message(harness)
    harness.sources["whatsapp"] = list(TONIGHT)
    harness.source_fakes["whatsapp"].status(paired=False, connected_since=None,
                                            last_connected="2026-09-25T05:30:00.000Z",
                                            link_ended_at="2026-09-26T05:30:00.000Z")

    assert harness.run() == 0

    assert coverage_line(harness).endswith(
        "\n⚠️ WhatsApp not read since Sat 26 Sep 08:30 (needs a new pairing). Tonight's Brief may be incomplete.")
    assert "connected" not in coverage_line(harness)


@pytest.mark.parametrize("change", [{"enabled": False}, {"chats": []}], ids=["turned-off", "no-groups-picked"])
def test_whatsapp_not_read_says_nothing_of_its_link(harness, whatsapp_only, change):
    one_gmail_message(harness)
    harness.config["whatsapp"].update(change)
    not_connected_for(harness, 30)

    assert harness.run() == 0

    assert "connected" not in coverage_line(harness)


def _mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


@pytest.mark.macos
def test_the_linked_device_folder_is_owner_only_and_not_in_the_archive(harness, whatsapp_only):
    harness.config["archive"] = {"dir": "~/Documents/Briefs"}
    folder = linked_device.folder()
    whatsapp_only.keep()  # the store follow made, opened up some other way
    for p in (folder / "auth", folder / "auth" / "creds.json"):
        p.mkdir() if p.suffix == "" else p.write_text("{}")
    for p in (folder, folder / "auth"):
        p.chmod(0o755)
    for p in (linked_device.store(), folder / "auth" / "creds.json"):
        p.chmod(0o644)

    assert harness.run() == 0

    assert folder == harness.home / "ParentRecap" / "linked-device"
    assert not folder.is_relative_to(harness.home / "Documents")
    for p in (folder, folder / "auth"):
        assert _mode(p) == 0o700, p
    for p in (linked_device.store(), linked_device.status_file(), linked_device.picked_file(),
              folder / "auth" / "creds.json"):
        assert _mode(p) == 0o600, p
    assert json.loads(linked_device.picked_file().read_text()) == {"groups": [CLASS_GROUP, PIANO_GROUP]}
    assert sorted(p.name for p in (harness.home / "Documents" / "Briefs").iterdir()) == \
        ["2026-09-27.md", "2026-09-27.raw.json"]
