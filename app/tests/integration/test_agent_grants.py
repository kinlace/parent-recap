"""The hosted Agent Connector's grants file (ADR 0058, #1154): a token reads only while its grant
stands and it hasn't expired, the file holds no token's value, and a revocation by `admin` keeps
the file's mode so the service's user still reads it."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta

import pytest

from family_brief.agent_grants import ACCESS, REFRESH, Grants

NOW = datetime.fromisoformat("2026-12-10T08:00:00+00:00")
HOUR = timedelta(hours=1)


def granted(tmp_path, household="ph-0123abcd", address="parent@example.com"):
    grants = Grants(tmp_path / "agents" / "grants.json")
    grant = grants.grant(household, "https://chatgpt.com/oauth/client.json", "ChatGPT",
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
