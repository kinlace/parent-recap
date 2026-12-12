"""Invite Links with seats (#864, ADR 0059): one link that signs up a set number of Households,
each its own, driven over HTTP as several families' phones drive it at once; the closed page a
full or expired one shows; the seats the store keeps and `signup status` lists; and the invite
command's `--seats`.

The service, its fakes and its helpers are `test_signup`'s. Assertions are on the pages, on what
each Household's user was left with, on the store and on what the maintainers' commands print.
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from family_brief.config import Config
from family_brief.signup import status
from family_brief.signup.invites import Recipient, Store
from setup_page import Response, pause
from test_signup import (NOON, REFRESH, Held, SignUp, _not_found, request, said, sign_in, signup,
                         submit, text, wilma_cli)  # noqa: F401

pytestmark = pytest.mark.posix  # the fake wilma CLI is a script on a shell-script Node

TOKEN = re.compile(r'<input type="hidden" name="s" value="([A-Za-z0-9_-]+)">')
NO_REBOOT = Path(__file__).with_name("no-such-reboot-required")


def seated(s: SignUp, seats: int, days: int = 14, note: str = "public",
           language: str = "fi") -> str:
    return s.store.mint([], language, s.clock.now, days, note, seats).code


def first_step(s: SignUp, code: str, family: str, address: str) -> str:
    """A family's first post: its own sign-up's token, which the MyClub step carries."""
    r = sign_in(s, code, name=family, r0=address)
    assert r.status == 200 and 'name="step" value="myclub"' in text(r), text(r)
    return TOKEN.search(text(r))[1]


def ended(s: SignUp, code: str, token: str) -> Response:
    """The family's steps, asked again as its browser does, until they say how they ended."""
    deadline = time.monotonic() + 60
    while True:
        r = request(s.url, f"/join/{code}?s={token}")
        if REFRESH not in text(r):
            return r
        assert time.monotonic() < deadline, text(r)
        pause(0.05)


def myclub_step(s: SignUp, code: str, token: str) -> Response:
    """The family's MyClub step, with no link for either Kid."""
    return request(s.url, f"/join/{code}", "POST",
                   {"lang": "en", "step": "myclub", "m0": "", "m1": "", "s": token})


def finish(s: SignUp, code: str, token: str) -> Response:
    """The family's MyClub step, then its steps until they end."""
    r = myclub_step(s, code, token)
    assert (r.status, r.headers.get("location")) == (303, f"/join/{code}?s={token}"), text(r)
    return ended(s, code, token)


def closed(r: Response, language: str = "fi") -> None:
    assert r.status == 410, text(r)
    assert said(language, "closed_title") in text(r)
    assert "hello@parentrecap.com" in text(r)


def recipients_of(s: SignUp) -> set[str]:
    return {Config.load(u.home / ".family" / "config.yaml").email.to[0].address
            for u in s.host.users.values()}


# ── Signing up through a link with seats

def test_a_link_with_seats_signs_up_that_many_households_each_its_own_then_closes(signup):
    code = seated(signup, 2)
    # Both families are between their steps at once: neither's answers are the other's.
    first = first_step(signup, code, "Family A", "a@example.com")
    second = first_step(signup, code, "Family B", "b@example.com")
    assert first != second

    assert finish(signup, code, first).status == 200
    assert finish(signup, code, second).status == 200

    assert sorted(h.note for h in signup.store.households()) == ["public · Family A",
                                                                 "public · Family B"]
    assert recipients_of(signup) == {"a@example.com", "b@example.com"}
    assert signup.store.find(code).used == 2
    # The third family finds it closed, at its page and at its post, and nothing is made.
    closed(request(signup.url, f"/join/{code}"))
    closed(sign_in(signup, code, name="Family C", r0="c@example.com", lang="en"), "en")
    assert len(signup.host.users) == 2 and len(signup.store.households()) == 2


def test_the_page_shows_a_family_only_its_own_steps(signup, monkeypatch):
    code = seated(signup, 3)
    held = Held(signup.host, monkeypatch)
    first = first_step(signup, code, "Family A", "a@example.com")
    assert myclub_step(signup, code, first).status == 303

    # Another family opening the link gets the form, not the first one's steps.
    r = request(signup.url, f"/join/{code}")
    assert r.status == 200 and 'name="name"' in text(r) and REFRESH not in text(r)
    assert REFRESH in text(request(signup.url, f"/join/{code}?s={first}"))
    # Posting the MyClub step again goes back to the steps and starts nothing.
    again = myclub_step(signup, code, first)
    assert (again.status, again.headers["location"]) == (303, f"/join/{code}?s={first}")
    held.end(10)
    assert ended(signup, code, first).status == 200
    assert len(signup.host.users) == 1


def test_an_expired_link_with_seats_shows_the_closed_page_in_its_language(signup):
    code = seated(signup, 5, days=7, language="zh")
    signup.clock.now += timedelta(days=7)

    closed(request(signup.url, f"/join/{code}"), "zh")
    closed(request(signup.url, f"/join/{code}?lang=en"), "en")
    closed(submit(signup, code, lang="en"), "en")
    assert signup.host.users == {}


def test_a_one_seat_link_used_or_expired_still_gets_the_bare_404(signup):
    used = signup.invite(Recipient("parent@example.com", "fi"))
    assert submit(signup, used).status == 200
    expired = signup.invite(Recipient("parent@example.com", "fi"), days=1)
    signup.clock.now += timedelta(days=1)

    for code in (used, expired, "b" * 32):
        _not_found(request(signup.url, f"/join/{code}"))
        _not_found(sign_in(signup, code))


def test_two_families_on_the_last_seat_only_one_gets_it(signup):
    code = seated(signup, 2)
    assert signup.store.take_seat(code, signup.clock.now)  # one Household's already
    tokens = [first_step(signup, code, f"Family {n}", f"{n}@example.com") for n in "AB"]
    start = threading.Barrier(2)

    def post(token: str) -> Response:
        start.wait()
        return myclub_step(signup, code, token)
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(post, tokens))

    assert sorted(r.status for r in answers) == [303, 410]
    [won] = [t for t, r in zip(tokens, answers) if r.status == 303]
    assert ended(signup, code, won).status == 200
    assert len(signup.host.users) == 1 and signup.store.find(code).used == 2


def test_a_seat_is_taken_by_one_thread_only(tmp_path):
    store = Store(tmp_path)
    code = store.mint([], "fi", NOON, seats=3).code
    start = threading.Barrier(12)

    def take(_: int) -> bool:
        start.wait()
        return store.take_seat(code, NOON)
    with ThreadPoolExecutor(12) as pool:
        taken = list(pool.map(take, range(12)))

    assert taken.count(True) == 3 and store.find(code).used == 3
    assert store.valid(code, NOON) is None


def test_a_wrong_wilma_password_uses_no_seat(signup):
    code = seated(signup, 2)

    r = sign_in(signup, code, password="wrong-salasana")

    assert r.status == 200 and said("en", "wrong-password") in text(r)
    assert signup.store.find(code).used == 0


@pytest.mark.parametrize("step", ["create_user", "jobs", "first_brief"])
def test_a_household_that_isn_t_made_gives_its_seat_back(signup, harness, step):
    code = seated(signup, 2)
    if step == "first_brief":
        harness.relay_answer = (502, {"error": "Email Delivery refused the message"})
    else:
        signup.host.fails = step
    token = first_step(signup, code, "Family A", "a@example.com")

    assert finish(signup, code, token).status == 500

    assert signup.host.users == {} and signup.store.households() == []
    assert signup.store.find(code).used == 0
    signup.host.fails, harness.relay_answer = None, (200, {"sent": 1})
    assert finish(signup, code, first_step(signup, code, "Family A", "a@example.com")).status == 200
    assert signup.store.find(code).used == 1


def test_a_link_with_seats_holds_only_so_many_sign_ups_between_their_steps(signup, monkeypatch):
    from family_brief.signup import server
    monkeypatch.setattr(server, "MAX_PENDING", 2)
    code = seated(signup, 5)
    first = first_step(signup, code, "Family A", "a@example.com")
    first_step(signup, code, "Family B", "b@example.com")

    r = sign_in(signup, code, name="Family C", r0="c@example.com")

    assert r.status == 503 and said("en", "failed") in text(r)
    # Those waiting still sign up, and make room.
    assert finish(signup, code, first).status == 200
    first_step(signup, code, "Family C", "c@example.com")


def test_a_one_seat_link_s_file_is_as_before_and_one_with_seats_keeps_its_count(tmp_path):
    store = Store(tmp_path)
    one = store.mint([Recipient("parent@example.com", "fi")], "fi", NOON)
    many = store.mint([], "en", NOON, note="public", seats=25)

    assert "seats" not in json.loads((tmp_path / "invites" / f"{one.code}.json").read_text())
    assert store.take_seat(many.code, NOON)
    saved = json.loads((tmp_path / "invites" / f"{many.code}.json").read_text())
    assert (saved["seats"], saved["used"], saved["recipients"]) == (25, 1, [])
    store.give_back_seat(many.code)
    assert store.find(many.code).used == 0


# ── Minting a link with seats

def test_mint_refuses_seats_with_recipients_or_none(tmp_path):
    store = Store(tmp_path)
    with pytest.raises(ValueError, match="no Recipients"):
        store.mint([Recipient("parent@example.com", "fi")], "fi", NOON, seats=2)
    with pytest.raises(ValueError):
        store.mint([], "fi", NOON, seats=0)
    assert not (tmp_path / "invites").exists()


def test_the_invite_command_mints_a_link_with_seats(harness, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("SIGNUP_STORE", str(tmp_path / "store"))

    assert harness.cli("signup", "invite", "--url", "https://g.example", "--seats", "25",
                       "--note", "public", "--language", "en") == 0

    out, err = capsys.readouterr()
    invite = Store(tmp_path / "store").valid(out.strip().rsplit("/", 1)[1],
                                             datetime.now(timezone.utc))
    assert invite is not None and (invite.seats, invite.used, invite.note) == (25, 0, "public")
    assert "It works for 25 Households, until " in err


@pytest.mark.parametrize("args", [["--seats", "2", "--recipient", "parent@example.com"],
                                  ["--seats", "0"]])
def test_the_invite_command_refuses_seats_it_can_t_mint(harness, monkeypatch, tmp_path, capsys,
                                                        args):
    monkeypatch.setenv("SIGNUP_STORE", str(tmp_path / "store"))

    assert harness.cli("signup", "invite", "--url", "https://g.example", *args) == 2

    assert "Nothing was minted" in capsys.readouterr().err
    assert not (tmp_path / "store" / "invites").exists()


# ── The maintainers' status

def test_status_lists_each_open_link_by_its_note_with_its_seats_and_expiry(signup, capsys):
    code = seated(signup, 3, days=10, note="public")
    signup.invite(Recipient("parent@example.com", "fi"), days=5, note="via Zhao #3")
    signup.invite(Recipient("other@example.com", "fi"), days=1)
    assert finish(signup, code, first_step(signup, code, "Family A", "a@example.com")).status == 200
    full = seated(signup, 2, note="full")
    for _ in range(2):
        signup.store.take_seat(full, signup.clock.now)
    capsys.readouterr()

    status.report(signup.store, signup.host, reboot_required=NO_REBOOT, now=signup.clock.now)

    out = capsys.readouterr().out
    [user] = signup.host.users
    assert f"{user} (public · Family A)" in out
    tail = out.split("\nOpen Invite Links:\n", 1)[1].splitlines()
    assert tail == [
        "- (no note): 0 of 1 seat used, until 2026-10-31 10:00 UTC",
        "- via Zhao #3: 0 of 1 seat used, until 2026-11-04 10:00 UTC",
        "- public: 1 of 3 seats used, until 2026-11-09 10:00 UTC",
    ]
    assert code not in out  # the code signs a Household up: never printed
