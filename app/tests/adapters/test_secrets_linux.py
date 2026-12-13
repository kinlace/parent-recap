"""The Linux adapter of `family_brief.system.secrets`: one owner-only file per secret under the
Household's config folder (ADR 0061). Callers' tests use fake_system.FakeSecrets instead.

Nothing is faked: the files are written for real, in the test's temporary home."""
from __future__ import annotations

import getpass
import logging
import stat
import subprocess
from pathlib import Path

import pytest

from family_brief.system import secrets, secrets_linux

pytestmark = pytest.mark.posix

NAME = "gateway-key"
SECRET = "sk-bf-fake-gateway-key-0123456789"


@pytest.fixture
def store(home: Path, monkeypatch) -> Path:
    """The Linux store in place of the harness's fake; returns the folder it keeps secrets in."""
    monkeypatch.setattr(secrets, "_adapter", secrets_linux)
    return home / ".family" / "secrets"


def test_a_stored_secret_is_read_back(store):
    secrets.put(NAME, SECRET)

    assert secrets.get(NAME) == SECRET
    assert secrets.has(NAME)


def test_each_secret_is_a_file_only_its_owner_may_read_in_the_config_folder(store):
    secrets.put(NAME, SECRET)

    path = Path(secrets.where(NAME))
    assert path == store / NAME
    assert path.read_text(encoding="utf-8").strip() == SECRET
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.stat().st_mode) == 0o700
    assert stat.S_IMODE(store.parent.stat().st_mode) == 0o700  # ~/.family, made here
    assert secrets.deleting_asks() == ""


def test_storing_again_replaces_the_secret_and_tightens_a_file_others_could_read(store):
    secrets.put(NAME, "first-value")
    (store / NAME).chmod(0o644)
    store.chmod(0o755)

    secrets.put(NAME, SECRET)

    assert secrets.get(NAME) == SECRET
    assert stat.S_IMODE((store / NAME).stat().st_mode) == 0o600
    assert stat.S_IMODE(store.stat().st_mode) == 0o700


def test_a_secret_that_was_never_stored_reads_as_none(store):
    assert secrets.get(NAME) is None
    assert not secrets.has(NAME)


def test_a_deleted_secret_is_gone_and_deleting_it_again_is_fine(store):
    secrets.put(NAME, SECRET)

    secrets.delete(NAME)
    secrets.delete(NAME)

    assert secrets.get(NAME) is None
    assert not (store / NAME).exists()


def test_a_secret_on_more_than_one_line_is_refused(store):
    with pytest.raises(ValueError):
        secrets.put(NAME, "one\ntwo")

    assert not secrets.has(NAME)


def test_a_name_that_would_leave_the_folder_is_refused(store):
    with pytest.raises(ValueError):
        secrets.put("../config.yaml", SECRET)


def test_the_store_can_be_written_from_here(store):
    assert secrets.reachable()


def test_a_secret_typed_at_the_hidden_prompt_is_stored(store, monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(getpass, "getpass", lambda text="": asked.append(text) or f" {SECRET} ")

    secrets.put_typed(NAME)

    assert secrets.get(NAME) == SECRET
    assert len(asked) == 1 and NAME in asked[0] and SECRET not in asked[0]


@pytest.mark.parametrize("typed", ["", KeyboardInterrupt, EOFError])
def test_nothing_typed_at_the_prompt_stores_nothing(store, monkeypatch, typed):
    def getpass_(text: str = "") -> str:
        if isinstance(typed, str):
            return typed
        raise typed()
    monkeypatch.setattr(getpass, "getpass", getpass_)

    with pytest.raises(secrets.SecretsError):
        secrets.put_typed(NAME)

    assert not secrets.has(NAME)


def test_a_store_that_cant_be_written_says_so_without_the_secret(store, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    store.parent.mkdir()
    store.write_text("not a folder")

    with pytest.raises(secrets.SecretsError) as refused:
        secrets.put(NAME, SECRET)

    printed = capsys.readouterr()
    assert refused.value.reason == "failed"
    assert SECRET not in printed.out + printed.err + caplog.text + str(refused.value)


def test_no_secret_goes_on_a_command_line(store, monkeypatch):
    started: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, *a, **k: started.append(cmd))

    secrets.put(NAME, SECRET)
    secrets.get(NAME)
    secrets.delete(NAME)

    assert started == []


# ── A Hosted Household's user: the decrypt service (ADR 0061, #1230)

import base64
import importlib.machinery
import importlib.util
import json
import socket
import sys
import threading

GATEWAY = Path(__file__).resolve().parents[3] / "ops" / "gateway"
LABEL = "ph-0123abcd"


def _load_service():
    loader = importlib.machinery.SourceFileLoader("secrets_service", str(GATEWAY / "secrets_service.py"))
    spec = importlib.util.spec_from_loader("secrets_service", loader)
    module = sys.modules["secrets_service"] = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


# The service is Linux's (it imports grp); this file is posix-only, but Windows still collects it.
svc = _load_service() if importlib.util.find_spec("grp") else None


class FakeVault:
    """OCI Vault as the service sees it: reverses the bytes, and can be down. No test calls OCI."""

    def __init__(self) -> None:
        self.down = False

    def encrypt(self, plaintext: bytes, context: dict[str, str]) -> str:
        if self.down:
            raise svc.VaultDown("ServiceError")
        return base64.b64encode(plaintext[::-1]).decode()

    def decrypt(self, ciphertext: str, context: dict[str, str]) -> bytes:
        if self.down:
            raise svc.VaultDown("ServiceError")
        return base64.b64decode(ciphertext)[::-1]


class FakeService:
    """The decrypt service itself (`secrets_service.serve_one`) over a fake Vault, as the Household
    `LABEL`. Each connection is a socket pair, one end served on a thread: the sandbox binds no
    socket file."""

    def __init__(self) -> None:
        self.vault = FakeVault()
        self.reachable = True

    def connect(self) -> socket.socket:
        if not self.reachable:
            raise FileNotFoundError(2, "No such file or directory")
        ours, theirs = socket.socketpair()
        threading.Thread(target=svc.serve_one, args=(theirs, self.vault),
                         kwargs=dict(peer=lambda conn: 0, household=lambda uid: LABEL),
                         daemon=True).start()
        return ours


@pytest.fixture
def hosted(store, monkeypatch):
    """The store as a Hosted Household's user sees it, with the service up; returns the service."""
    service = FakeService()
    monkeypatch.setattr(secrets_linux, "_connect", service.connect)
    monkeypatch.setattr(secrets_linux, "hosted", lambda: True)
    return service


def test_a_hosted_secret_is_stored_as_a_token_and_read_back(hosted, store):
    secrets.put(NAME, SECRET)

    stored = (store / NAME).read_text(encoding="utf-8")
    assert stored.startswith(f"pr1:{LABEL}:") and SECRET not in stored
    assert secrets.get(NAME) == SECRET
    assert secrets.has(NAME)
    assert stat.S_IMODE((store / NAME).stat().st_mode) == 0o600


def test_a_hosted_secret_with_the_service_down_raises_secrets_error_without_the_secret(
        hosted, store, caplog, capsys):
    secrets.put(NAME, SECRET)
    hosted.vault.down = True

    with pytest.raises(secrets.SecretsError) as refused:
        secrets.get(NAME)
    with pytest.raises(secrets.SecretsError):
        secrets.put("other", SECRET)

    shown = capsys.readouterr()
    assert "Vault" in str(refused.value)
    assert SECRET not in shown.out + shown.err + caplog.text + str(refused.value)
    assert not (store / "other").exists()  # nothing plain is left behind


def test_a_hosted_secret_with_no_socket_raises_secrets_error(hosted, store):
    secrets.put(NAME, SECRET)
    hosted.reachable = False

    with pytest.raises(secrets.SecretsError, match="didn't answer"):
        secrets.get(NAME)
    with pytest.raises(secrets.SecretsError, match="didn't answer"):
        secrets.put(NAME, SECRET)
    assert (store / NAME).read_text(encoding="utf-8").startswith("pr1:")  # the old token stays


def test_a_hosted_secret_that_isnt_there_reads_as_none_without_the_service(hosted, store):
    hosted.reachable = False

    assert secrets.get(NAME) is None


def test_the_stores_name_says_encrypted_only_for_a_hosted_household():
    assert secrets_linux.STORE in ("owner-only file", "encrypted file")
    assert not secrets_linux.hosted()  # this user is nobody's Household


def test_encrypt_plain_encrypts_every_plain_secret_and_leaves_no_plain_file(hosted, store, capsys):
    store.mkdir(parents=True)
    (store / "a").write_text("plain-a\n")
    (store / "b").write_text("plain-b\n")
    (store / ".c.incoming").write_text("plain-half\n")

    assert secrets_linux.encrypt_plain() == (2, 0)

    for name, value in (("a", "plain-a"), ("b", "plain-b")):
        assert value not in (store / name).read_text()
        assert secrets.get(name) == value
    assert sorted(p.name for p in store.iterdir()) == ["a", "b"]
    out = capsys.readouterr()
    assert "plain-" not in out.out + out.err


def test_encrypt_plain_is_safe_to_run_twice(hosted, store):
    store.mkdir(parents=True)
    (store / "a").write_text("plain-a\n")
    secrets.put("b", "plain-b")
    first = (store / "b").read_text()

    assert secrets_linux.encrypt_plain() == (1, 1)
    again = (store / "a").read_text()
    assert secrets_linux.encrypt_plain() == (0, 2)

    assert (store / "a").read_text() == again and (store / "b").read_text() == first
    assert secrets.get("a") == "plain-a"


def test_encrypt_plain_with_the_service_down_leaves_the_plain_file_and_says_so(hosted, store):
    store.mkdir(parents=True)
    (store / "a").write_text("plain-a\n")
    hosted.vault.down = True

    with pytest.raises(secrets.SecretsError):
        secrets_linux.encrypt_plain()

    assert (store / "a").read_text() == "plain-a\n"


def test_encrypt_plain_with_no_secrets_folder_is_fine(hosted, store):
    assert secrets_linux.encrypt_plain() == (0, 0)


def test_encrypt_plain_is_refused_off_the_server(store):
    with pytest.raises(secrets.SecretsError):
        secrets_linux.encrypt_plain()


def test_a_plain_file_not_yet_migrated_is_still_read_on_a_hosted_household(hosted, store):
    store.mkdir(parents=True)
    (store / NAME).write_text(SECRET + "\n")

    assert secrets.get(NAME) == SECRET


def test_the_signup_command_prints_counts_and_no_secret(hosted, store, capsys):
    from family_brief.signup import cmd_encrypt_secrets

    store.mkdir(parents=True)
    (store / "a").write_text("plain-a\n")

    assert cmd_encrypt_secrets(None) == 0

    out = capsys.readouterr()
    assert out.out.strip() == "encrypted 1, already encrypted 0; Wilma sign-ins moved 0, already moved 0"
    assert "plain-a" not in out.out + out.err
    hosted.vault.down = True
    (store / "b").write_text("plain-b\n")
    assert cmd_encrypt_secrets(None) == 1
    assert "plain-b" not in capsys.readouterr().err
