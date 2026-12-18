"""Every answer of the hosted Agent Connector gives its times in the Household's time zone, with
its offset, whatever zone the clock it is given is in (#1222, #1317): a caller such as the hosted
service may pass `datetime.now(UTC)`, and an agent comparing two answers' as_of must not see
+00:00 in one and +03:00 in the next. Driven through main() by the test MCP client over stdio,
with the server's clock swapped for a UTC one and the wilma CLI faked at the process boundary
(fake_sources.py). NOW is Sunday 2026-09-27 21:00 in Helsinki, 18:00 UTC."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

import pytest
import time_machine

from conftest import NOW
from test_agent_connector import Client, client  # noqa: F401 (fixture)
from test_agent_connector_open import ARCHIVED_MESSAGE, NEW_MESSAGE, NEW_NEWS, NEWS_NOW, ref_of
from test_agent_connector_open_files import CARD_REF, LETTER_REF, NEWS_REF, files  # noqa: F401 (fixture)
from test_agent_connector_school_record import GRADEBOOK, GRADES, NOTES

from family_brief import agent_connector

OFFSET = "+03:00"  # Helsinki's, in summer time
A_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d")


@pytest.fixture
def utc_clock(monkeypatch):
    """The Agent Connector's server, given a clock in UTC instead of the Household's zone."""
    serve = agent_connector.serve

    def in_utc(cfg, stdin, stdout, now=None):
        return serve(cfg, stdin, stdout, lambda: datetime.now(UTC))

    monkeypatch.setattr(agent_connector, "serve", in_utc)


@pytest.fixture
def household(harness, files, utc_clock):
    """A Hosted Household after last night's evening run, which the state gives in UTC, with Wilma
    now giving the news item and its files, a message since the evening run, the Kids' school
    record and their printouts."""
    harness.state_path.parent.mkdir(parents=True, exist_ok=True)
    harness.state_path.write_text(json.dumps({"last_run_at": "2026-09-26T18:00:00+00:00",
                                              "caught_up_at": "2026-09-26T18:00:00+00:00"}))
    harness.sources["wilma"] = [NEWS_NOW, NEW_NEWS, NEW_MESSAGE]
    files.answers.update({("grades",): GRADES, ("notes",): NOTES, ("gradebook",): GRADEBOOK})
    return files


def times_in(value: Any) -> list[str]:
    """Every string in an answer that gives a time of day: an as_of, a last_read, a message's date."""
    if isinstance(value, dict):
        return [t for v in value.values() for t in times_in(v)]
    if isinstance(value, list):
        return [t for v in value for t in times_in(v)]
    return [value] if isinstance(value, str) and A_TIME.match(value) else []


CALLS = [
    ("list_sources", {}),
    ("recent_messages", {"days": 3}),
    ("brief", {}),
    ("upcoming", {}),
    ("school_record", {}),
    ("open", {"ref": ref_of(ARCHIVED_MESSAGE)}),  # from the archive
    ("open", {"ref": NEWS_REF}),  # a news item, read from Wilma now
    ("open", {"ref": ref_of(NEW_MESSAGE)}),  # a message since the evening run, not read
    ("open", {"ref": LETTER_REF}),  # a news item's file
    ("open", {"ref": CARD_REF}),  # a printout
    ("refresh", {}),
]


def test_every_tool_gives_as_of_in_the_household_s_zone_from_a_utc_clock(harness, client, household):
    answers = []
    for tool, arguments in CALLS:
        with time_machine.travel(NOW, tick=False):
            answer = client.call(tool, **arguments)
        assert answer["isError"] is False, (tool, arguments, answer)
        answers.append((tool, arguments, answer["structuredContent"]))

    for tool, arguments, result in answers:
        assert result["as_of"], (tool, arguments, result)
        assert result["as_of"].endswith(OFFSET), (tool, arguments, result["as_of"])
        for at in times_in(result):
            assert at.endswith(OFFSET), (tool, arguments, at)
    # Those read now say it is now; the others, the evening run that archived what they give.
    read_now = [r["as_of"] for t, a, r in answers if t in ("school_record", "open", "refresh")
                and a.get("ref") != ref_of(ARCHIVED_MESSAGE)]
    assert read_now == [NOW.isoformat()] * 6
