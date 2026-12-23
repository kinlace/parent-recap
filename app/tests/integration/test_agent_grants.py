"""The hosted Agent Connector's grants file (ADR 0058, #1154): a token reads only while its grant
stands and it hasn't expired, the file holds no token's value, and a revocation by `admin` keeps
the file's mode so the service's user still reads it."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta

import pytest

from family_brief.agent_grants import ACCESS, CODE, REFRESH, Grants, Refused

NOW = datetime.fromisoformat("2026-12-10T08:00:00+00:00")
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
CHATGPT = "https://chatgpt.com/oauth/client.json"


def granted(tmp_path, household="ph-0123abcd", address="parent@example.com"):
    grants = Grants(tmp_path / "agents" / "grants.json")
    grant = grants.grant(household, CHATGPT, "ChatGPT",
                         "https://gateway.example/mcp", address, NOW)
    return grants, grant


def test_a_token_reads_its_grant_until_it_expires(tmp_path):
    grants, grant = granted(tmp_path)
    token = grants.issue(grant, ACCESS, HOUR, NOW)

    assert grants.bearer(token, NOW + timedelta(minutes=59)).household == "ph-0123abcd"
    assert grants.bearer(token, NOW + HOUR) is None
    assert grants.bearer("not-a-token", NOW) is None


def test_a_refresh_token_is_no_access_token(tmp_path):
    grants, grant = granted(tmp_path)
    refresh = grants.issue(grant, REFRESH, 30 * 24 * HOUR, NOW)

    assert grants.bearer(refresh, NOW) is None
    assert grants.bearer(refresh, NOW, kind=REFRESH) is not None


def test_the_file_holds_no_token_s_value(tmp_path):
    grants, grant = granted(tmp_path)
    token = grants.issue(grant, ACCESS, HOUR, NOW)

    assert token not in grants.path.read_text()


def test_use_is_noted_on_its_grant(tmp_path):
    grants, grant = granted(tmp_path)
    token = grants.issue(grant, ACCESS, HOUR, NOW)
    grants.bearer(token, NOW + timedelta(minutes=5))

    [listed] = grants.list()
    assert listed.id == grant and listed.last_used == NOW + timedelta(minutes=5)


def test_a_revoked_grant_s_tokens_are_gone(tmp_path):
    grants, grant = granted(tmp_path)
    token = grants.issue(grant, ACCESS, HOUR, NOW)

    assert grants.revoke("ph-0123abcd", grant)

    assert grants.bearer(token, NOW) is None and grants.list() == []
    assert "tokens\": {}" in grants.path.read_text()


def test_without_a_file_there_is_nothing_to_list_or_revoke_and_no_file_is_made(tmp_path):
    grants = Grants(tmp_path / "agents" / "grants.json")

    assert grants.list() == [] and grants.revoke_household("ph-0123abcd") == 0
    assert grants.bearer("token", NOW) is None
    assert not grants.path.exists() and not grants.path.parent.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="file modes and the lock are the Linux "
                    "gateway's")
def test_a_revocation_keeps_the_file_s_mode(tmp_path):
    grants, grant = granted(tmp_path)
    os.chmod(grants.path, 0o640)

    grants.revoke_household("ph-0123abcd")

    assert grants.path.stat().st_mode & 0o777 == 0o640


def test_a_revocation_is_kept_by_the_service_s_next_change(tmp_path):
    # `admin` and the service each open the file anew: neither writes back what it read before.
    service, grant = granted(tmp_path)
    token = service.issue(grant, ACCESS, HOUR, NOW)
    Grants(service.path).revoke_household("ph-0123abcd")

    service.grant("ph-89abcdef", "c", "Claude", "r", "other@example.com", NOW)

    assert service.bearer(token, NOW) is None
    assert [g.household for g in service.list()] == ["ph-89abcdef"]


# ── The sign-in's (#1153)


def test_a_single_use_token_is_redeemed_once_and_its_reuse_revokes_the_grant(tmp_path):
    grants, grant = granted(tmp_path)
    access = grants.issue(grant, ACCESS, HOUR, NOW)
    refresh = grants.issue(grant, REFRESH, 30 * 24 * HOUR, NOW)

    first = grants.redeem(refresh, REFRESH, NOW + HOUR)
    again = grants.redeem(refresh, REFRESH, NOW + 2 * HOUR)

    assert not isinstance(first, Refused) and first[0].id == grant
    assert again == Refused("used", grant, CHATGPT)
    assert grants.redeem(refresh, REFRESH, NOW + 2 * HOUR) == Refused("unknown")  # gone with its grant
    assert grants.list() == [] and grants.bearer(access, NOW) is None


def test_a_code_keeps_what_its_exchange_checks(tmp_path):
    grants, grant = granted(tmp_path)
    code = grants.issue(grant, CODE, 5 * MINUTE, NOW, challenge="abc", redirect_uri="https://x.example/cb")

    assert grants.redeem(code, CODE, NOW + 5 * MINUTE) == Refused("expired", grant, CHATGPT)
    code = grants.issue(grant, CODE, 5 * MINUTE, NOW, challenge="abc", redirect_uri="https://x.example/cb")
    _, held = grants.redeem(code, CODE, NOW)
    assert held["challenge"] == "abc" and held["redirect_uri"] == "https://x.example/cb"
    assert grants.redeem(code, REFRESH, NOW) == Refused("unknown")  # of another kind


def test_no_token_outlives_its_grant_s_30_days_and_an_expired_grant_is_deleted(tmp_path):
    grants, grant = granted(tmp_path)
    refresh = grants.issue(grant, REFRESH, 40 * DAY, NOW + 29 * DAY)

    assert grants.redeem(refresh, REFRESH, NOW + 30 * DAY) == Refused("expired", grant, CHATGPT)
    grants.grant("ph-89abcdef", "c", "Claude", "r", "other@example.com", NOW + 30 * DAY)
    assert [g.household for g in grants.list()] == ["ph-89abcdef"]
    assert grants.list()[0].expires == NOW + 60 * DAY


def test_a_registered_client_is_kept_with_its_name_and_redirect_uris(tmp_path):
    grants = Grants(tmp_path / "agents" / "grants.json")

    client_id = grants.register("Claude", ["https://claude.ai/api/mcp/auth_callback"], NOW)

    assert grants.client(client_id) == {"client_name": "Claude",
                                        "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
                                        "created": "2026-12-10T08:00:00Z"}
    assert grants.client("other") is None and grants.clients() == 1


# ── A relay Household's grants (ADR 0062, #1262)

RELAY = "k3f9x2abcd12.relay.example"


def test_each_grant_is_numbered_in_its_household_and_the_standing_ones_are_listed_by_household(tmp_path):
    grants = Grants(tmp_path / "agents" / "grants.json")
    first = grants.grant(RELAY, "c-1", "ChatGPT", f"https://{RELAY}/mcp", "parent@example.com", NOW)
    hosted = grants.grant("ph-0123abcd", "c-1", "ChatGPT", "https://gateway.example/mcp", "p@example.com", NOW)
    second = grants.grant(RELAY, "c-2", "Muse", f"https://{RELAY}/mcp", "parent@example.com", NOW)

    assert {g.id: g.serial for g in grants.list(RELAY)} == {first: 1, second: 2}
    assert grants.list("ph-0123abcd")[0].serial == 1
    assert grants.standing(NOW) == {RELAY: (2, sorted([first, second])), "ph-0123abcd": (1, [hosted])}

    grants.revoke(RELAY, first)
    assert grants.standing(NOW)[RELAY] == (2, [second])
    # Numbers aren't reused once a grant is gone, and a Household keeps its number with none left.
    third = grants.grant(RELAY, "c-3", "Claude", f"https://{RELAY}/mcp", "parent@example.com", NOW)
    assert grants.standing(NOW)[RELAY] == (3, sorted([second, third]))
    assert grants.revoke_household(RELAY) == 2
    assert grants.standing(NOW)[RELAY] == (3, [])
    # Past their 30 days, grants no longer stand.
    assert grants.standing(NOW + 31 * DAY)["ph-0123abcd"] == (1, [])
    assert Grants(tmp_path / "none.json").standing(NOW) == {}
