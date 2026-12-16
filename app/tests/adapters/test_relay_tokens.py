"""The Agent Relay's access tokens (family_brief/relay_tokens.py, ADR 0062, #1262), signed by the
gateway's key and checked by the computer, both through the system's own ssh-keygen: a token reads
only the Household whose address is its audience, only with scope read, only until it expires, and
only while the latest snapshot the gateway sent has its grant, or is older than it. Each test makes
its own keys; no private key is in the repo."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from family_brief.relay_tokens import Access, Signer, SigningError, _b64, _unb64, snapshot
from family_brief.system import profile

pytestmark = pytest.mark.posix  # the gateway's Linux and the Mac

HOST = "https://k3f9x2abcd12.relay.example/mcp"
OTHER = "https://zz9x2abcd999.relay.example/mcp"
NOW = 1_800_000_000


def make_signer(folder: Path, name: str = "token-key") -> Signer:
    key = folder / name
    subprocess.run([str(profile.current().ssh_keygen), "-q", "-t", "ed25519", "-N", "", "-C", "",
                    "-f", str(key)], check=True)
    return Signer(key)


def claims(**changed: object) -> dict[str, object]:
    return {"iss": "https://gateway.example", "aud": HOST, "scope": "read", "gid": "g-1", "gen": 1,
            "iat": NOW, "exp": NOW + 3600, **changed}


class Clock:
    def __init__(self) -> None:
        self.at = float(NOW)

    def __call__(self) -> float:
        return self.at


@pytest.fixture
def signer(tmp_path: Path) -> Signer:
    return make_signer(tmp_path)


def access(signer: Signer, audience: str = HOST, grants: list[str] | None = None, serial: int = 1,
           clock: Clock | None = None) -> Access:
    a = Access(audience, clock=clock or Clock())
    assert a.update(snapshot(signer.public_key, serial, ["g-1"] if grants is None else grants))
    return a


def test_a_signed_token_reads_its_households_address_with_scope_read_until_it_expires(signer):
    clock = Clock()
    token = signer.sign(claims())
    a = access(signer, clock=clock)

    got = a.check(token)
    assert got is not None and got.grant == "g-1" and got.audience == HOST
    clock.at = NOW + 3599
    assert a.check(token) is not None
    clock.at = NOW + 3600
    assert a.check(token) is None


def test_another_address_another_scope_or_a_token_from_the_future_reads_nothing(signer):
    a = access(signer)
    assert a.check(signer.sign(claims(aud=OTHER))) is None
    assert access(signer, audience=OTHER).check(signer.sign(claims())) is None
    assert a.check(signer.sign(claims(scope="write"))) is None
    assert a.check(signer.sign(claims(iat=NOW + 3600, exp=NOW + 7200))) is None
    # A few minutes ahead is a clock that runs behind.
    assert a.check(signer.sign(claims(iat=NOW + 120))) is not None


def test_a_changed_token_or_another_keys_signature_reads_nothing(signer, tmp_path):
    a = access(signer)
    token = signer.sign(claims())
    prefix, payload, signature = token.split(".")
    widened = _b64(json.dumps({**json.loads(_unb64(payload)), "aud": OTHER}).encode())
    stranger = make_signer(tmp_path, "stranger").sign(claims())

    for forged in (f"{prefix}.{widened}.{signature}", f"{prefix}.{payload}.{signature[:-4]}AAAA",
                   f"prt0.{payload}.{signature}", stranger, token + ".", "", "x" * 5000):
        assert a.check(forged) is None, forged
    assert a.check(token) is not None


def test_no_token_is_taken_before_the_gateway_sent_its_key_and_grants(signer):
    assert Access(HOST).check(signer.sign(claims())) is None
    assert not Access(HOST).ready


def test_a_grant_missing_from_the_latest_snapshot_is_refused_and_a_newer_one_is_taken(signer):
    a = access(signer, grants=["g-1", "g-2"], serial=2)
    first, second = signer.sign(claims()), signer.sign(claims(gid="g-2", gen=2))
    newer = signer.sign(claims(gid="g-3", gen=3))  # made after the gateway sent its snapshot
    assert a.check(first) and a.check(second) and a.check(newer)

    a.update(snapshot(signer.public_key, 3, ["g-2", "g-3"]))  # g-1 revoked

    assert a.check(first) is None
    assert a.check(second) is not None and a.check(newer) is not None
    a.update(snapshot(signer.public_key, 3, []))
    assert a.check(second) is None and a.check(newer) is None


def test_a_new_key_from_the_gateway_refuses_the_old_keys_tokens(signer, tmp_path):
    a = access(signer)
    token = signer.sign(claims())
    assert a.check(token) is not None
    rotated = make_signer(tmp_path, "rotated")

    assert a.update(snapshot(rotated.public_key, 1, ["g-1"]))

    assert a.check(token) is None
    assert a.check(rotated.sign(claims())) is not None


@pytest.mark.parametrize("sent", [
    None, [], {"serial": 1, "grants": []},
    {"key": "ssh-ed25519 AAAA\nsomeone namespaces=\"*\" ssh-rsa AAAA", "serial": 1, "grants": []},
    {"key": "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ", "serial": 1, "grants": []},
    {"key": None, "serial": -1, "grants": "g-1"},
])
def test_a_snapshot_that_isnt_one_changes_nothing(signer, sent):
    a = access(signer)
    key = a.key
    assert a.update(sent) is False
    assert a.key == key and a.grants == {"g-1"}


def test_a_missing_key_file_fails_to_sign(signer, tmp_path):
    (tmp_path / "token-key").unlink()
    with pytest.raises(SigningError):
        signer.sign(claims())
