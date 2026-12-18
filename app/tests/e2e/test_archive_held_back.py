"""What a Household's archive keeps of a Held-back Message (#1133, ADR 0057): on a Hosted Household
only what the Brief shows of it, its Source, sender, subject (a chat's name, for WhatsApp), time and
link, never its body, and what an older version archived is stripped after the evening run; on a
family's own computer the whole message, as before. The pinned "now" is Sunday 2026-09-27 21:00 in
Helsinki. Assertions are on the archive's files and on what leaves the system."""
from __future__ import annotations

import json

from conftest import msg
from nights import NORMAL_NIGHT_IDS, payload_message_ids
from test_nightly_held_back import (HELD_BACK_BODIES, SELVITYS_LINK, WILMA_TAG, WILMA_TENANT, held_back_night,
                                    signed_in_to_wilma)

TONIGHT = "2026-09-27"
EARLIER = "2026-09-25"
WILMA_812 = f"message:{WILMA_TAG}:812"  # its id once the family has signed in to Wilma
HELD_IDS = ["1103", WILMA_812, "1:3"]
# What a Hosted Household's archive keeps of each of held_back_night's Held-back Messages.
KEPT = {
    "1103": {"source": "gmail", "external_id": "1103", "timestamp": "2026-09-27T08:00:00+00:00",
             "sender": "Koulupsykologi Laine <psykologi@kilo.example.fi>", "subject": "Leon koulunkäynti",
             "url": SELVITYS_LINK, "metadata": {"held_back": True}},
    WILMA_812: {"source": "wilma", "external_id": WILMA_812, "timestamp": "2026-09-27T10:00:00+00:00",
                    "sender": "Opettaja Virtanen", "subject": "Välituntitilanne",
                    "url": f"{WILMA_TENANT}/!7731905/messages/812", "metadata": {"held_back": True}},
    "1:3": {"source": "whatsapp", "external_id": "1:3", "timestamp": "2026-09-27T17:10:00+00:00",
            "sender": "李妈妈", "chat_name": "3B parents", "metadata": {"held_back": True}},
}


def raw(h, day: str = TONIGHT) -> dict:
    return json.loads((h.archive_dir / f"{day}.raw.json").read_text(encoding="utf-8"))


def by_id(data: dict) -> dict[str, dict]:
    return {m["external_id"]: m for m in data["messages"]}


def hosted_night(h) -> None:
    held_back_night(h, "en")
    signed_in_to_wilma(h)
    h.config["hosted"] = True


def an_evening_an_older_version_archived(h) -> str:
    """EARLIER's raw messages as a version before #1133 archived them on the server: the Held-back
    Messages whole, beside one that went to the AI. Returns that one's body."""
    held = [
        msg("gmail", "1201", "2026-09-25T11:00:00+03:00", "Leon pedagoginen selvitys on valmis.",
            sender="Koulupsykologi Laine <psykologi@kilo.example.fi>", subject="Leon koulunkäynti",
            url=SELVITYS_LINK),
        msg("wilma", "message:801", "2026-09-25T13:00:00+03:00", "Miaa on kiusattu välitunneilla.",
            sender="Opettaja Virtanen", subject="Välituntitilanne", kid="Mia",
            metadata={"student_number": "7731905", "wilma_kind": "message", "raw_id": 801,
                      "wilma_url": WILMA_TENANT}),
        msg("whatsapp", "1:801", "2026-09-25T20:10:00+03:00", "米娅最近在学校被欺负了",
            sender="李妈妈", chat="3B parents", kid="Mia", metadata={"from_me": False}),
    ]
    other = msg("wilma", "message:802", "2026-09-25T14:00:00+03:00", "Retki Nuuksioon perjantaina.",
                sender="Opettaja Virtanen", subject="Retki", kid="Mia")
    h.write_archive(EARLIER, {
        "generated_at": f"{EARLIER}T21:00:00", "messages": [m.to_dict() for m in [*held, other]],
        "summary": {"per_kid": [], "_held_back": ["1201", "message:801", "1:801"]},
        "calendar_created": [], "delivered": True})
    return other.body


def test_a_hosted_household_s_archive_keeps_a_held_back_message_only_as_the_brief_shows_it(harness):
    hosted_night(harness)

    assert harness.run() == 0

    data = raw(harness)
    archived = by_id(data)
    others = [i for i in archived if i not in HELD_IDS]
    assert len(others) == len(NORMAL_NIGHT_IDS) and len(archived) == len(others) + len(HELD_IDS)
    assert {i: archived[i] for i in HELD_IDS} == KEPT
    text = (harness.archive_dir / f"{TONIGHT}.raw.json").read_text(encoding="utf-8")
    for body in HELD_BACK_BODIES:
        assert body not in text
    assert data["summary"]["_held_back"] == HELD_IDS
    # The others are archived whole, as before.
    assert all(archived[i]["body"] and "held_back" not in archived[i]["metadata"] for i in others)
    assert "Välituntitilanne" in (harness.archive_dir / f"{TONIGHT}.md").read_text(encoding="utf-8")


def test_on_a_family_s_own_computer_a_held_back_message_is_archived_whole(harness):
    held_back_night(harness, "en")

    assert harness.run() == 0

    data = raw(harness)
    # With the Household's zone, as the Agent Connector's as_of gives it (#1222).
    assert data["generated_at"] == "2026-09-27T21:00:00+03:00"
    archived = by_id(data)
    assert "pedagoginen selvitys on valmis" in archived["1103"]["body"]
    assert "kiusattu" in archived["message:812"]["body"]
    assert archived["1:3"]["body"] and "held_back" not in archived["1:3"]["metadata"]


def test_held_back_bodies_an_older_version_archived_on_the_server_are_stripped_once(harness):
    hosted_night(harness)
    other_body = an_evening_an_older_version_archived(harness)
    before = by_id(raw(harness, EARLIER))
    # ai-filter-report --held-back's list, had it been run on the server: it quotes their text.
    (harness.archive_dir / "held-back-list.txt").write_text("… Miaa on kiusattu …\n", encoding="utf-8")

    assert harness.run() == 0

    assert not (harness.archive_dir / "held-back-list.txt").exists()
    path = harness.archive_dir / f"{EARLIER}.raw.json"
    archived = by_id(raw(harness, EARLIER))
    assert archived == {
        "1201": {"source": "gmail", "external_id": "1201", "timestamp": "2026-09-25T08:00:00+00:00",
                 "sender": "Koulupsykologi Laine <psykologi@kilo.example.fi>", "subject": "Leon koulunkäynti",
                 "url": SELVITYS_LINK, "metadata": {"held_back": True}},
        "message:801": {"source": "wilma", "external_id": "message:801", "timestamp": "2026-09-25T10:00:00+00:00",
                        "sender": "Opettaja Virtanen", "subject": "Välituntitilanne",
                        "url": f"{WILMA_TENANT}/!7731905/messages/801", "metadata": {"held_back": True}},
        "1:801": {"source": "whatsapp", "external_id": "1:801", "timestamp": "2026-09-25T17:10:00+00:00",
                  "sender": "李妈妈", "chat_name": "3B parents", "metadata": {"held_back": True}},
        "message:802": before["message:802"]}
    assert archived["message:802"]["body"] == other_body
    assert raw(harness, EARLIER)["summary"]["_held_back"] == ["1201", "message:801", "1:801"]
    for body in ("pedagoginen selvitys", "kiusattu", "被欺负了"):
        assert body not in path.read_text(encoding="utf-8")

    # Again, as the next evening would: nothing more to strip, so the file stays as it is.
    stripped, written = path.read_bytes(), path.stat().st_mtime_ns
    assert harness.run() == 0
    assert (path.read_bytes(), path.stat().st_mtime_ns) == (stripped, written)


def test_on_a_family_s_own_computer_an_older_evening_keeps_its_held_back_bodies(harness):
    held_back_night(harness, "en")
    an_evening_an_older_version_archived(harness)
    before = (harness.archive_dir / f"{EARLIER}.raw.json").read_bytes()
    (harness.archive_dir / "held-back-list.txt").write_text("A list\n", encoding="utf-8")

    assert harness.run() == 0

    assert (harness.archive_dir / f"{EARLIER}.raw.json").read_bytes() == before
    assert (harness.archive_dir / "held-back-list.txt").exists()


def test_a_dry_run_strips_nothing(harness):
    hosted_night(harness)
    an_evening_an_older_version_archived(harness)
    before = (harness.archive_dir / f"{EARLIER}.raw.json").read_bytes()

    assert harness.run("--dry-run") == 0

    assert (harness.archive_dir / f"{EARLIER}.raw.json").read_bytes() == before


def test_summarizing_a_stripped_evening_by_hand_still_holds_its_held_back_messages_back(harness):
    hosted_night(harness)
    assert harness.run() == 0
    others = [i for i in by_id(raw(harness)) if i not in HELD_IDS]

    assert harness.cli("summarize", "--input", str(harness.archive_dir / f"{TONIGHT}.raw.json")) == 0

    # Without their bodies, their words no longer look sensitive: the archive's mark holds them back.
    assert sorted(payload_message_ids(harness)) == sorted(others)
    assert "Leon koulunkäynti" not in harness.model_prompt()
