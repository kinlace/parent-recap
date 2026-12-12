"""The public Invite Link and the cap (#1176, ADR 0059): one lasting link anyone may have, which
`signup invite --public` mints once and then prints again; sign-up through any link refused once
the Households hosted reach the cap, the Demo Household not counted and those being made counted;
and what `signup status` says of both.

The service, its fakes and its helpers are `test_signup`'s and `test_signup_seats`'s. Assertions
are on the pages, on the store and on what the maintainers' commands print.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from family_brief.signup import status
from family_brief.signup.invites import FOREVER, HouseholdRecord, Recipient, Store, setting
from test_signup import (NOON, REFRESH, Held, SignUp, request, said, sign_in, signup, submit,  # noqa: F401
                         text, wilma_cli)
from test_signup_seats import NO_REBOOT, ended, finish, first_step, myclub_step

pytestmark = pytest.mark.posix  # the fake wilma CLI is a script on a shell-script Node


def public(s: SignUp) -> str:
    return s.store.public(s.clock.now)[0].code


def full(r, language: str = "en") -> None:
    """The closed page the cap shows: for now, with the maintainers' address."""
    assert r.status == 503, text(r)
    assert said(language, "full_title") in text(r) and "hello@parentrecap.com" in text(r)
    assert 'name="step"' not in text(r)


def listed(s: SignUp, user: str, demo: bool = False) -> None:
    s.store.add_household(HouseholdRecord(user, "21:00", NOON.isoformat(), demo=demo))


# ── The public link

def test_the_public_link_signs_up_households_each_its_own_and_never_expires(signup):
    code = public(signup)
    first = first_step(signup, code, "Family A", "a@example.com")
    second = first_step(signup, code, "Family B", "b@example.com")

    assert finish(signup, code, first).status == 200
    assert finish(signup, code, second).status == 200

    assert sorted(h.note for h in signup.store.households()) == ["public · Family A",
                                                                 "public · Family B"]
    signup.clock.now += timedelta(days=3650)
    invite = signup.store.valid(code, signup.clock.now)
    assert invite is not None and invite.public and invite.used == 2


def test_there_is_one_public_link_at_a_time(tmp_path):
    store = Store(tmp_path)
    first, minted = store.public(NOON)
    again, minted_again = store.public(NOON + timedelta(days=400), "en", "other")

    assert (minted, minted_again) == (True, False)
    assert again == first and first.expires == FOREVER and first.recipients == []
    assert [i.code for i in store.invites(NOON)] == [first.code]


def test_the_invite_command_prints_the_same_public_link_each_time(harness, monkeypatch, tmp_path,
                                                                  capsys):
    monkeypatch.setenv("SIGNUP_STORE", str(tmp_path / "store"))
    printed = []
    for _ in range(2):
        assert harness.cli("signup", "invite", "--public", "--url", "https://g.example") == 0
        out, err = capsys.readouterr()
        printed.append((out.strip(), err))

    (link, minted), (again, open_already) = printed
    assert link == again and link.startswith("https://g.example/join/")
    assert "Minted the public link" in minted and "open already" in open_already
    invite = Store(tmp_path / "store").valid(link.rsplit("/", 1)[1], datetime.now(timezone.utc))
    assert invite is not None and invite.public and invite.note == "public"


@pytest.mark.parametrize("args", [["--seats", "5"], ["--days", "3"],
                                  ["--recipient", "parent@example.com"]])
def test_the_public_link_takes_no_seats_days_or_recipients(harness, monkeypatch, tmp_path, capsys,
                                                           args):
    monkeypatch.setenv("SIGNUP_STORE", str(tmp_path / "store"))

    assert harness.cli("signup", "invite", "--public", "--url", "https://g.example", *args) == 2

    assert "Nothing was minted" in capsys.readouterr().err
    assert not (tmp_path / "store" / "invites").exists()


# ── The cap

@pytest.mark.parametrize("link", ["public", "one-seat"])
def test_at_the_cap_any_link_shows_the_closed_page_and_makes_nothing(signup, link):
    signup.server.service.cap = 2
    listed(signup, "ph-00000001")
    listed(signup, "ph-00000002")
    code = public(signup) if link == "public" else signup.invite(Recipient("p@example.com", "fi"))

    full(request(signup.url, f"/join/{code}"), "fi")
    full(sign_in(signup, code))
    assert signup.host.users == {} and len(signup.store.households()) == 2
    # A one-seat link stays good for when there is room.
    signup.store.remove_household("ph-00000002")
    assert request(signup.url, f"/join/{code}").status == 200


def test_the_demo_household_is_not_counted(signup):
    signup.server.service.cap = 1
    listed(signup, "ph-0de00000", demo=True)
    code = public(signup)

    assert finish(signup, code, first_step(signup, code, "Family A", "a@example.com")).status == 200

    assert signup.store.hosted() == 1
    full(request(signup.url, f"/join/{code}?lang=en"))


def test_a_household_being_made_counts_toward_the_cap(signup, monkeypatch):
    signup.server.service.cap = 1
    code = public(signup)
    held = Held(signup.host, monkeypatch)
    first = first_step(signup, code, "Family A", "a@example.com")
    assert myclub_step(signup, code, first).status == 303

    # Not listed yet, but its place is taken.
    assert signup.store.households() == []
    full(sign_in(signup, code, name="Family B", r0="b@example.com"))
    held.end(10)
    assert ended(signup, code, first).status == 200
    assert signup.store.hosted() == 1 and len(signup.host.users) == 1


def test_the_last_place_goes_to_the_first_family_to_finish(signup):
    signup.server.service.cap = 1
    code = public(signup)
    tokens = [first_step(signup, code, f"Family {n}", f"{n}@example.com") for n in "AB"]

    assert finish(signup, code, tokens[0]).status == 200
    full(myclub_step(signup, code, tokens[1]))

    assert len(signup.host.users) == 1 and signup.store.find(code).used == 1


def test_a_household_that_isn_t_made_gives_its_place_back(signup):
    signup.server.service.cap = 1
    code = public(signup)
    signup.host.fails = "create_user"

    assert finish(signup, code, first_step(signup, code, "Family A", "a@example.com")).status == 500

    signup.host.fails = None
    assert finish(signup, code, first_step(signup, code, "Family A", "a@example.com")).status == 200
    assert signup.store.hosted() == 1


def test_a_cap_of_zero_pauses_sign_up(signup):
    signup.server.service.cap = 0
    full(submit(signup, signup.invite(Recipient("p@example.com", "fi"))))
    assert signup.host.users == {}


@pytest.mark.parametrize("given, expected", [(None, 25), ("", 25), (" 40 ", 40), ("0", 0)])
def test_the_cap_is_read_from_the_environment(given, expected):
    environ = {} if given is None else {"HOSTED_CAP": given}
    assert setting(environ, "HOSTED_CAP", 25) == expected


@pytest.mark.parametrize("given", ["-1", "twenty", "2.5"])
def test_a_cap_that_isn_t_a_count_is_refused(given):
    with pytest.raises(ValueError, match="HOSTED_CAP"):
        setting({"HOSTED_CAP": given}, "HOSTED_CAP", 25)


def test_the_service_won_t_start_with_a_cap_that_isn_t_a_count(harness, monkeypatch, caplog):
    monkeypatch.setenv("HOSTED_CAP", "lots")
    monkeypatch.setenv("BIFROST_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("BIFROST_ADMIN_PASSWORD", "secret")

    assert harness.cli("signup", "serve", "--port", "0") == 78

    assert "HOSTED_CAP is 'lots'" in caplog.text


# ── The maintainers' status

def test_status_counts_the_households_of_the_cap_and_lists_the_public_link(signup, capsys):
    code = public(signup)
    assert finish(signup, code, first_step(signup, code, "Family A", "a@example.com")).status == 200
    listed(signup, "ph-0de00000", demo=True)
    capsys.readouterr()

    status.report(signup.store, signup.host, reboot_required=NO_REBOOT, now=signup.clock.now,
                  cap=25)

    out = capsys.readouterr().out
    assert "\n1 of 25 Households: " in out
    tail = out.split("\nOpen Invite Links:\n", 1)[1].splitlines()
    assert tail == ["- public: the public link, 1 signed up, no expiry"]
    assert code not in out
    assert REFRESH not in out
