"""Every answer of the hosted Agent Connector gives its times in the Household's time zone, with
its offset, whatever zone the clock it is given is in (#1222, #1317): a caller may pass
`datetime.now(UTC)`, as the hosted service's sign-in does for its own times, and an agent
comparing two answers' as_of must not see +00:00 in one and +03:00 in the next. Driven through main() by the test MCP client over stdio,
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
from test_agent_connector import client  # noqa: F401 (fixture)
from test_agent_connector_open import ARCHIVED_MESSAGE, NEW_MESSAGE, NEW_NEWS, NEWS_NOW, ref_of
from test_agent_connector_open_files import CARD_REF, LETTER_REF, NEWS_REF, files  # noqa: F401 (fixture)
from test_agent_connector_school_record import GRADEBOOK, GRADES, NOTES

from family_brief import agent_connector

OFFSET = "+03:00"  # Helsinki's, in summer time
A_TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d")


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
    return [value] if isinstance(value, str) and A_TIMESTAMP.match(value) else []


# Each call, and whether it reads Wilma now, so that its as_of is now; the others give what last
# night's evening run archived, and that evening as their as_of.
CALLS = [
    ("list_sources", {}, False),
    ("recent_messages", {"days": 3}, False),
    ("brief", {}, False),
    ("upcoming", {}, False),
    ("school_record", {}, True),
    ("open", {"ref": ref_of(ARCHIVED_MESSAGE)}, False),  # from the archive
    ("open", {"ref": NEWS_REF}, True),  # a news item
    ("open", {"ref": ref_of(NEW_MESSAGE)}, True),  # a message since the evening run, not read
    ("open", {"ref": LETTER_REF}, True),  # a news item's file
    ("open", {"ref": CARD_REF}, True),  # a printout
    ("refresh", {}, True),
]
EVENING = "2026-09-26T21:00:00+03:00"


def test_every_tool_gives_as_of_in_the_household_s_zone_from_a_utc_clock(client, household):
    for tool, arguments, read_now in CALLS:
        with time_machine.travel(NOW, tick=False):
            answer = client.call(tool, **arguments)
        assert answer["isError"] is False, (tool, arguments, answer)
        result = answer["structuredContent"]

        assert result["as_of"] == (NOW.isoformat() if read_now else EVENING), (tool, arguments, result["as_of"])
        for at in times_in(result):
            assert at.endswith(OFFSET), (tool, arguments, at)
