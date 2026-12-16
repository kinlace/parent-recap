"""The Brief relay's mail for the hosted Agent Connector's sign-in (ops/gateway/brief_relay.py,
#1153): POST /v1/agents/mail on localhost, under the key the agents service shares with it
(AGENTS_MAIL_KEY), sends one plain-text message from brief@parentrecap.com. A sign-in code is
`counted`: it takes one of the confirmation mails' MAILS_PER_DAY, and past it gets 429; the mail
saying an agent was connected isn't, as it follows a code already counted.

And POST /v1/agents/recipients, the same way: the addresses bound to a Gateway Key that confirmed,
to which alone the sign-in mails a code for a relay Household (ADR 0062, #1262)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from test_brief_relay import (FakeBifrost, FakeSMTP, ask_key, br, day, link_in, make_relay,  # noqa: F401 - fixtures
                              open_link, smtp)

AGENTS_KEY = "agents-mail-key-0123456789abcdef"
CODE = {"to": "parent@example.com", "subject": "Your Parent Recap code: 123456",
        "text": "Type 123456 only if you just started connecting an agent yourself.", "counted": True}


def relay_with_key(tmp_path, day) -> Any:
    relay = make_relay(tmp_path, day, bifrost=FakeBifrost([]))
    relay.agents_key = AGENTS_KEY
    return relay


def mail(relay: Any, body: Any = CODE, key: str | None = AGENTS_KEY) -> tuple[int, dict]:
    return relay.agents_mail(key, json.dumps(body).encode())


def test_a_code_mail_is_sent_from_parent_recaps_address_as_plain_text(tmp_path, day):
    status, body = mail(relay_with_key(tmp_path, day))

    assert status == 200 and body == {"sent": True}
    (sender, to, msg), = FakeSMTP.sent
    assert sender == "brief@parentrecap.com" and to == ["parent@example.com"]
    assert msg["Subject"] == CODE["subject"] and msg["From"] == "Parent Recap <brief@parentrecap.com>"
    assert msg.get_content().strip() == CODE["text"]


@pytest.mark.parametrize("key", [None, "", "not-the-key"])
def test_without_the_shared_key_nothing_is_sent(tmp_path, day, key):
    assert mail(relay_with_key(tmp_path, day), key=key)[0] == 401
    assert FakeSMTP.sent == []


def test_a_relay_without_a_shared_key_has_no_such_endpoint(tmp_path, day):
    relay = make_relay(tmp_path, day, bifrost=FakeBifrost([]))
    assert mail(relay)[0] == 404
    assert mail(relay, key="")[0] == 404
    assert FakeSMTP.sent == []


@pytest.mark.parametrize("body", [
    {**CODE, "to": "a@example.com, b@example.com"},
    {**CODE, "to": ["parent@example.com"]},
    {**CODE, "subject": "two\nlines"},
    {**CODE, "text": ""},
    {**CODE, "counted": "yes"},
])
def test_a_malformed_mail_is_refused(tmp_path, day, body):
    assert mail(relay_with_key(tmp_path, day), body)[0] == 400
    assert FakeSMTP.sent == []


def test_codes_share_the_confirmation_mails_daily_total(tmp_path, day):
    relay = relay_with_key(tmp_path, day)
    one = [{"address": "setup@example.com", "language": "en"}]
    assert ask_key(relay, one)[0] == 200  # one confirmation mail

    statuses = [mail(relay, {**CODE, "to": f"p{n}@example.com"})[0] for n in range(br.MAILS_PER_DAY)]

    assert statuses == [200] * (br.MAILS_PER_DAY - 1) + [429]
    assert len(FakeSMTP.sent) == br.MAILS_PER_DAY
    # The mail saying an agent was connected follows a counted code, so it isn't refused.
    assert mail(relay, {**CODE, "counted": False})[0] == 200
    # And confirmations find the day's total used up.
    assert ask_key(relay, [{"address": "other@example.com", "language": "en"}],
                   caller="198.51.100.9")[0] == 429
    day[0] = "2026-10-29"
    assert mail(relay)[0] == 200


def test_the_route_is_served_on_localhost_but_not_by_caddy():
    routes = [line.strip() for line in (Path(br.__file__).parent / "Caddyfile").read_text().splitlines()
              if line.strip().startswith(("@", "handle "))]
    assert routes and not any("/v1/agents" in r or "/v1/*" in r for r in routes)


# ── A key's confirmed Recipients, for a relay Household's sign-in (#1262)


def recipients(relay: Any, key_id: Any, key: str | None = AGENTS_KEY) -> tuple[int, dict]:
    return relay.agents_recipients(key, json.dumps({"key_id": key_id}).encode())


def test_a_keys_confirmed_recipients_are_given_and_no_unconfirmed_one(tmp_path, day):
    relay = relay_with_key(tmp_path, day)
    assert ask_key(relay)[0] == 200  # parent@example.com (fi) and partner@example.fi (zh)
    key_id = next(iter(json.loads((tmp_path / "bindings.json").read_text())["keys"]))
    assert recipients(relay, key_id) == (200, {"recipients": []})

    fi = next(m for _, to, m in FakeSMTP.sent if to == ["parent@example.com"])
    open_link(relay, link_in(fi), post=True)

    assert recipients(relay, key_id) == (200, {"recipients": [{"address": "parent@example.com",
                                                                "language": "fi"}]})


def test_a_key_made_by_hand_or_unknown_has_no_recipients_to_sign_in_with(tmp_path, day):
    assert recipients(relay_with_key(tmp_path, day), "id-1") == (200, {"recipients": []})


@pytest.mark.parametrize("key", [None, "", "not-the-key"])
def test_without_the_shared_key_no_recipient_is_given(tmp_path, day, key):
    assert recipients(relay_with_key(tmp_path, day), "id-1", key=key)[0] == 401
    relay = make_relay(tmp_path, day, bifrost=FakeBifrost([]))
    assert recipients(relay, "id-1")[0] == 404


@pytest.mark.parametrize("key_id", [None, 1, "", "x" * 200])
def test_a_malformed_key_id_is_refused(tmp_path, day, key_id):
    assert recipients(relay_with_key(tmp_path, day), key_id)[0] == 400
