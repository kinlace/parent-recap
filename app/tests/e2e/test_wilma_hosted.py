"""Wilma on a Hosted Household (ADR 0061, #1231): its sign-in is in the Household's config and its
password in the secrets store, encrypted by the decrypt service, and each command of the wilma CLI
gets one sign-in in its environment (`WILMA_TENANT`, `WILMA_USERNAME`, `WILMA_PASSWORD`, and
`WILMA_TOTP_SECRET` when it has a two-step key) instead of reading a profile with the password from
its config. The evening run, `doctor` and the Agent Connector's refresh read that way, a Household
with two sign-ins runs the CLI once for each, the CLI's sessions file is left without the v1 key
(the unsalted hash of the password) after each command, and when the password can't be had Wilma
is left out of the Brief, which says so. The one-off migration moves a Household's profile out of
the CLI's config and is safe to run again. The CLI is the fake one (fake_sources.py); the secrets
store and the decrypt service are the fake store with `on_hosted_household`. All names, Wilmas and
passwords are made up."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import time_machine
import yaml

from conftest import NOW, without_unread_note
from test_agent_connector import client, hosted_after_the_evening_run, refresh  # noqa: F401
from test_source_failures import the_model_says_something  # noqa: F401 (autouse)
from test_wilma_source import FIRST, LEO, MIA, OTHER, archived, block, cli, item, listed, read  # noqa: F401

from family_brief import ops, setup_wilma, wilma_hosted
from family_brief.collectors import wilma
from family_brief.config import Config
from family_brief.signup import household
from family_brief.system.secrets_error import SecretsError

PASSWORD = "salasana-1"
OTHER_PASSWORD = "toinen-salasana-2"
TWO_STEP = "JBSWY3DPEHPK3PXP"

# The CLI's own keys, from its session-keys.js (2.5.0) run on these inputs: sessionKeyV1 of
# "https://kuvitteellinen.inschool.fi", "Huoltaja" and PASSWORD, and sessionKeyV2 of the first two.
V1 = "1eb28f9019085fd84a3639e8cda566e0d0d2b01c18c5e2f14c342f1187c9cc44"
V2 = "b5e6421bc0f30b88a0dda4f25e97671a9ff3219c75140e0ad8b2c8d0a5d9b67f"


def sessions_file() -> Path:
    return setup_wilma.config_path().with_name(setup_wilma.SESSIONS)


def keys_of(url: str, username: str, password: str) -> tuple[str, str]:
    """A login's v2 and v1 keys, as session-keys.js makes them (V1 and V2 above are its output for
    one login, which a test checks this against)."""
    name = username.lower()
    v2 = hashlib.sha256(f"wilmai-session-v2\n{url}\n{name}".encode()).hexdigest()
    return v2, hashlib.sha256(f"{url}\n{name}\n{password}".encode()).hexdigest()


def hosted(harness, *signins: tuple[dict, str, str, list[dict]], totp: str | None = None) -> None:
    """A Hosted Household whose sign-ins are in its config, each with its password in the secrets
    store, and none in the wilma CLI's config."""
    harness.secrets.on_hosted_household = True
    harness.config["wilma"]["signins"] = [
        {"tenant_url": tenant["url"], "tenant_name": tenant["name"], "username": username,
         "students": [{"student_number": s["studentNumber"], "name": s["name"]} for s in students]}
        for tenant, username, _, students in signins]
    for tenant, username, password, _ in signins:
        harness.secrets[wilma_hosted.password_name(tenant["url"], username)] = password
        if totp:
            harness.secrets[wilma_hosted.totp_name(tenant["url"], username)] = totp


def one(harness) -> None:
    hosted(harness, (FIRST, "huoltaja", PASSWORD, [MIA]))


def saves_sessions(cli) -> list[str]:
    """Has the fake CLI save the session of the login it was given, as the real one does for an
    environment login (`fileLoginKeys`): under its v2 key and its v1 key. Returns the passwords it
    saw, for a test to look for them."""
    seen: list[str] = []
    real = cli.run

    def run(cmd, **k):
        env = k.get("env") or {}
        v2, v1 = keys_of(env["WILMA_TENANT"], env["WILMA_USERNAME"], env["WILMA_PASSWORD"])
        file = sessions_file()
        saved = json.loads(file.read_text()) if file.exists() else {}
        saved.update({v2: {"state": "s", "savedAt": 1, "by": "cli"},
                      v1: {"state": "s", "savedAt": 1, "by": "cli"}})
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(saved))
        seen.append(env["WILMA_PASSWORD"])
        return real(cmd, **k)
    cli.run = run
    return seen


def coverage(h) -> str:
    [email] = h.sent
    return without_unread_note(email.text).rsplit("\n\n", 1)[1]


def wilma_lines(capsys) -> list[str]:
    return [line for line in capsys.readouterr().out.splitlines() if "Wilma:" in line]


def test_the_session_keys_are_the_clis_own():
    v1 = wilma_hosted.v1_keys("https://kuvitteellinen.inschool.fi/", "Huoltaja", PASSWORD)

    assert V1 in v1 and V2 not in v1
    assert keys_of("https://kuvitteellinen.inschool.fi", "Huoltaja", PASSWORD) == (V2, V1)


# ── The environment handover

def test_every_command_of_the_evening_run_gets_the_signin_in_its_environment(harness, cli):
    one(harness)
    cli.answers = {("messages", "list"): listed({"wilmaId": 812, "subject": "Retki"}),
                   ("messages", "read"): read(812, "Retki torstaina.")}

    assert harness.run() == 0

    assert cli.ran and [m["body"] for m in archived(harness)] == ["Retki torstaina."]
    for env in cli.envs:
        assert (env["WILMA_TENANT"], env["WILMA_USERNAME"], env["WILMA_PASSWORD"]) == (
            FIRST["url"], "huoltaja", PASSWORD)
        assert "WILMA_TOTP_SECRET" not in env and "WILMAI_CONFIG_PATH" not in env


def test_a_two_step_key_is_handed_over_too(harness, cli):
    hosted(harness, (FIRST, "huoltaja", PASSWORD, [MIA]), totp=TWO_STEP)

    assert harness.run() == 0

    assert {env["WILMA_TOTP_SECRET"] for env in cli.envs} == {TWO_STEP}


def test_a_wilma_variable_of_the_servers_own_is_never_passed_on(harness, cli, monkeypatch):
    monkeypatch.setenv("WILMA_PASSWORD", "from-the-server")
    monkeypatch.setenv("WILMA_TOTP_SECRET", "from-the-server")
    one(harness)

    assert harness.run() == 0

    assert {env["WILMA_PASSWORD"] for env in cli.envs} == {PASSWORD}
    assert all("WILMA_TOTP_SECRET" not in env for env in cli.envs)


def test_the_password_is_asked_of_the_secrets_service_once_for_a_whole_reading(harness, cli, monkeypatch):
    one(harness)
    cli.answers = {("messages", "list"): listed({"wilmaId": 812, "subject": "Retki"},
                                                {"wilmaId": 813, "subject": "Kysely"})}
    asked: list[str] = []
    real = harness.secrets.get
    monkeypatch.setattr(harness.secrets, "get",
                        lambda name, default=None: asked.append(name) or real(name, default))

    assert harness.run() == 0

    assert len(cli.ran) > 3
    assert asked.count(wilma_hosted.password_name(FIRST["url"], "huoltaja")) == 1


def test_no_profile_with_a_password_is_written_to_the_clis_config(harness, cli):
    one(harness)

    assert harness.run() == 0

    assert setup_wilma.signins() == []
    config = setup_wilma.config_path()
    assert not config.exists() or PASSWORD not in config.read_text()


# ── The sessions file

def test_after_each_command_the_sessions_file_holds_the_v2_key_and_not_the_v1_key(harness, cli):
    one(harness)
    seen = saves_sessions(cli)

    assert harness.run() == 0

    assert len(seen) == len(cli.ran) > 1
    saved = json.loads(sessions_file().read_text())
    assert set(saved) == {V2}, "the session is found by its v2 key on the next command"
    assert PASSWORD not in sessions_file().read_text()


def test_the_scrub_leaves_other_logins_sessions_and_a_file_without_a_v1_key_untouched(tmp_path):
    file = tmp_path / "wilmai-sessions.json"
    other_v2, other_v1 = keys_of("https://toinen.inschool.fi", "oma.huoltaja", "oma")
    file.write_text(json.dumps({V2: {"state": "a"}, V1: {"state": "a"}, other_v2: {"state": "b"},
                                other_v1: {"state": "b"}}))

    assert wilma_hosted.scrub(FIRST["url"], "Huoltaja", PASSWORD, file) == 1

    assert set(json.loads(file.read_text())) == {V2, other_v2, other_v1}
    assert oct(file.stat().st_mode & 0o777) == "0o600"
    before = file.read_bytes()
    assert wilma_hosted.scrub(FIRST["url"], "Huoltaja", PASSWORD, file) == 0
    assert file.read_bytes() == before
    assert wilma_hosted.scrub(FIRST["url"], "Huoltaja", PASSWORD, tmp_path / "none.json") == 0


def test_a_sessions_file_that_isnt_json_is_left_alone_and_the_run_goes_on(harness, cli, caplog):
    one(harness)
    sessions_file().parent.mkdir(parents=True, exist_ok=True)
    sessions_file().write_text("not json")

    with caplog.at_level(logging.WARNING):
        assert harness.run() == 0

    assert sessions_file().read_text() == "not json"
    assert PASSWORD not in caplog.text and V1 not in caplog.text


def test_the_sessions_file_is_scrubbed_also_when_the_command_fails(harness, cli):
    one(harness)
    saves_sessions(cli)
    cli.answers = {("kids", "list"): (1, {"status": "error", "code": "login_failed", "message": "no"})}

    with pytest.raises(wilma.WilmaError):
        with wilma.signed_in(Config.model_validate(harness.config)):
            wilma.list_kids()

    assert set(json.loads(sessions_file().read_text())) == {V2}


# ── Two sign-ins

def two(harness) -> None:
    hosted(harness, (FIRST, "huoltaja", PASSWORD, [MIA]),
           (OTHER, "huoltaja.toinen", OTHER_PASSWORD, [LEO]))


def test_a_household_with_two_signins_runs_the_cli_once_for_each_and_reads_both(harness, cli):
    two(harness)

    def lists(args):
        who = cli.envs[-1]["WILMA_USERNAME"]
        mine = {"huoltaja": (MIA, 812, "Retki"), "huoltaja.toinen": (LEO, 812, "Uimakoulu")}[who]
        return {"students": [{"student": mine[0], "messages": [item(mine[1], mine[2])]}]}
    cli.answers = {("messages", "list"): lists,
                   ("messages", "read"): lambda args: read(int(args[2]), f"text of {args[2]}")}

    assert harness.run() == 0

    lists_run = [env["WILMA_USERNAME"] for c, env in zip(cli.ran, cli.envs) if c[:2] == ["messages", "list"]]
    assert lists_run == ["huoltaja", "huoltaja.toinen"]
    assert {(env["WILMA_USERNAME"], env["WILMA_PASSWORD"]) for env in cli.envs} == {
        ("huoltaja", PASSWORD), ("huoltaja.toinen", OTHER_PASSWORD)}
    messages = archived(harness)
    assert sorted(m["metadata"]["wilma_url"] for m in messages) == [FIRST["url"], OTHER["url"]]
    # Each message is read as the sign-in its student belongs to.
    reads = [(c[4], env["WILMA_USERNAME"]) for c, env in zip(cli.ran, cli.envs) if c[:2] == ["messages", "read"]]
    assert sorted(reads) == [(MIA["studentNumber"], "huoltaja"), (LEO["studentNumber"], "huoltaja.toinen")]


def test_a_signin_that_fails_while_the_other_answers_is_a_problem_the_brief_names(harness, cli):
    two(harness)

    def lists(args):
        if cli.envs[-1]["WILMA_USERNAME"] == "huoltaja.toinen":
            return 1, {"status": "error", "code": "login_failed", "message": "Wilma login failed"}
        return {"students": [{"student": MIA, "messages": [item(812, "Retki")]}]}
    cli.answers = {("messages", "list"): lists, ("messages", "read"): read(812, "Retki torstaina.")}

    assert harness.run() == 0

    assert [m["body"] for m in archived(harness)] == ["Retki torstaina."]
    assert OTHER["name"] in coverage(harness)


# ── When the password can't be had

def test_wilma_is_left_out_of_the_brief_with_a_note_when_the_secrets_service_doesnt_answer(
        harness, cli, monkeypatch):
    harness.config["summary_language"] = "en"
    one(harness)
    real = harness.secrets.get

    def get(name, default=None):
        if name == wilma_hosted.password_name(FIRST["url"], "huoltaja"):
            raise SecretsError("the secrets service couldn't reach OCI Vault")
        return real(name, default)
    monkeypatch.setattr(harness.secrets, "get", get)

    assert harness.run() == 0

    assert cli.ran == []
    said = coverage(harness)
    assert "Wilma not read (the Wilma password couldn't be read (the secrets service" in said
    assert said.endswith("Tonight's Brief may be incomplete.")
    assert PASSWORD not in said


def test_a_password_the_store_no_longer_has_is_said_too(harness, cli):
    harness.config["summary_language"] = "en"
    one(harness)
    del harness.secrets[wilma_hosted.password_name(FIRST["url"], "huoltaja")]

    assert harness.run() == 0

    assert cli.ran == []
    assert "Wilma not read (the Wilma password is no longer stored)" in coverage(harness)


def test_a_household_signed_up_before_this_still_reads_from_the_clis_config_until_it_is_moved(
        harness, cli):
    harness.secrets.on_hosted_household = True  # hosted, but the config names no sign-in yet
    setup_wilma.write_profile(setup_wilma.config_path(), FIRST, "huoltaja", PASSWORD, [MIA])

    assert harness.run() == 0

    assert cli.ran and all("WILMA_PASSWORD" not in env for env in cli.envs)


# ── doctor, and the Agent Connector's refresh

def test_doctor_signs_in_with_the_password_from_the_secrets_service(harness, cli, capsys):
    del harness.config["kids"][0]["myclub_ical_url"]  # no network in tests
    one(harness)
    cli.answers = {("kids", "list"): {"students": [MIA]}}

    harness.cli("doctor", "--skip-llm")

    lines = wilma_lines(capsys)
    assert any(f"students in Wilma: {MIA['name']}" in line for line in lines), lines
    assert any("is encrypted by the server's decrypt service" in line for line in lines), lines
    assert not any(line.startswith(ops.FAIL) for line in lines)
    assert [c[:2] for c in cli.ran] == [["kids", "list"]]
    assert cli.envs[0]["WILMA_PASSWORD"] == PASSWORD


def test_doctor_says_when_the_password_cant_be_read_and_what_the_maintainers_do(
        harness, cli, capsys, monkeypatch):
    del harness.config["kids"][0]["myclub_ical_url"]  # no network in tests
    one(harness)
    monkeypatch.setattr(harness.secrets, "get", lambda name, default=None: (_ for _ in ()).throw(
        SecretsError("the secrets service on this server didn't answer")))

    harness.cli("doctor", "--skip-llm")

    [line] = wilma_lines(capsys)
    assert line.startswith(ops.FAIL) and "journalctl -u parent-recap-secrets" in line
    assert cli.ran == []


def test_doctor_names_the_signin_that_fails_while_the_other_works(harness, cli, capsys):
    del harness.config["kids"][0]["myclub_ical_url"]  # no network in tests
    two(harness)

    def kids(args):
        if cli.envs[-1]["WILMA_USERNAME"] == "huoltaja.toinen":
            return 1, {"status": "error", "code": "login_failed", "message": "Wilma login failed"}
        return {"students": [MIA]}
    cli.answers = {("kids", "list"): kids}

    harness.cli("doctor", "--skip-llm")

    lines = wilma_lines(capsys)
    assert any(line.startswith(ops.FAIL) and OTHER["name"] in line for line in lines), lines
    assert any(line.startswith(ops.OK) and FIRST["name"] in line for line in lines), lines


def test_the_agent_connector_s_refresh_signs_in_with_the_password_from_the_secrets_service(
        harness, client):
    hosted_after_the_evening_run(harness)
    one(harness)
    harness.source_fakes["wilma"].set_up()

    evening = len(harness.source_fakes["wilma"].envs)
    with time_machine.travel(NOW + timedelta(minutes=30), tick=False):
        result = refresh(client)

    assert result["refreshed"] == ["Wilma"]
    envs = harness.source_fakes["wilma"].envs[evening:]
    assert envs and all(env["WILMA_PASSWORD"] == PASSWORD for env in envs)
    assert setup_wilma.signins() == []


# ── The sign-up

def test_the_sign_up_stores_the_password_encrypted_and_the_rest_in_the_config_with_no_cli_profile(
        harness, cli):
    harness.secrets.on_hosted_household = True
    config = harness.home / ".family" / "config.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(yaml.safe_dump({"kids": [{"name": "Mia"}], "wilma": {"enabled": True}}))
    signin = household.WilmaSignIn(tenant=household.Tenant(**FIRST), username="huoltaja",
                                   password=PASSWORD, students=[MIA])

    assert household._store_wilma(config, signin) is None

    [stored] = Config.load(config).wilma.signins
    assert (stored.tenant_url, stored.username) == (FIRST["url"], "huoltaja")
    assert [(k.student_number, k.name) for k in stored.students] == [("1001", "Mia")]
    assert harness.secrets == {wilma_hosted.password_name(FIRST["url"], "huoltaja"): PASSWORD}
    assert PASSWORD not in config.read_text()
    assert setup_wilma.signins() == [] and not setup_wilma.config_path().exists()


def test_the_sign_up_says_so_when_the_password_cant_be_stored_and_leaves_no_signin_in_the_config(
        harness, cli):
    harness.secrets.on_hosted_household = True
    harness.secrets.refuses = SecretsError("the secrets service couldn't reach OCI Vault")
    config = harness.home / ".family" / "config.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(yaml.safe_dump({"kids": [{"name": "Mia"}], "wilma": {"enabled": True}}))
    signin = household.WilmaSignIn(tenant=household.Tenant(**FIRST), username="huoltaja",
                                   password=PASSWORD, students=[MIA])

    out = household._store_wilma(config, signin)

    assert out["result"] == "wilma-not-stored" and PASSWORD not in json.dumps(out)
    assert Config.load(config).wilma.signins == []


def test_on_a_familys_own_computer_the_sign_up_path_still_writes_the_clis_profile(harness, cli):
    config = harness.home / ".family" / "config.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(yaml.safe_dump({"kids": [{"name": "Mia"}], "wilma": {"enabled": True}}))
    signin = household.WilmaSignIn(tenant=household.Tenant(**FIRST), username="huoltaja",
                                   password=PASSWORD, students=[MIA])

    assert household._store_wilma(config, signin) is None

    assert [p["username"] for p in setup_wilma.signins()] == ["huoltaja"]
    assert Config.load(config).wilma.signins == []


def test_on_a_familys_own_computer_the_evening_run_reads_without_the_wilma_variables(harness, cli):
    setup_wilma.write_profile(setup_wilma.config_path(), FIRST, "huoltaja", PASSWORD, [MIA])

    assert harness.run() == 0

    assert cli.ran
    for env in cli.envs:
        assert not {"WILMA_TENANT", "WILMA_USERNAME", "WILMA_PASSWORD"} & set(env)


# ── The migration

def a_profile_in_the_clis_config(harness, totp: str | None = None) -> Path:
    """What a Hosted Household has before #1231: the CLI's profile with the password Base64-encoded,
    its sessions under both keys, and a config without a sign-in."""
    harness.secrets.on_hosted_household = True
    profile_id = setup_wilma.write_profile(setup_wilma.config_path(), FIRST, "Huoltaja", PASSWORD, [MIA])
    if totp:
        raw = json.loads(setup_wilma.config_path().read_text())
        raw["profiles"][0]["totpSecretObfuscated"] = setup_wilma.obfuscate(totp)
        setup_wilma._write_config(setup_wilma.config_path(), raw)
    sessions_file().write_text(json.dumps({V2: {"state": "s", "savedAt": 1}, V1: {"state": "s", "savedAt": 1}}))
    assert profile_id == f"{FIRST['url']}|Huoltaja"
    config = harness.home / ".family" / "config.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(yaml.safe_dump(harness.config, allow_unicode=True, sort_keys=False))
    return config


def test_the_migration_moves_the_password_into_the_secrets_store_and_out_of_the_clis_config(harness):
    config = a_profile_in_the_clis_config(harness, totp=TWO_STEP)

    assert wilma_hosted.migrate(config) == (1, 0)

    [stored] = Config.load(config).wilma.signins
    assert (stored.tenant_url, stored.username, stored.tenant_name) == (
        FIRST["url"], "Huoltaja", FIRST["name"])
    assert harness.secrets == {wilma_hosted.password_name(FIRST["url"], "Huoltaja"): PASSWORD,
                               wilma_hosted.totp_name(FIRST["url"], "Huoltaja"): TWO_STEP}
    assert setup_wilma.signins() == []
    cli_files = "".join(p.read_text() for p in setup_wilma.config_path().parent.iterdir())
    for secret in (PASSWORD, TWO_STEP, setup_wilma.obfuscate(PASSWORD), V1):
        assert secret not in cli_files and secret not in config.read_text()
    assert set(json.loads(sessions_file().read_text())) == {V2}, "the session is kept, by its v2 key"


def test_the_migration_is_safe_to_run_again(harness):
    config = a_profile_in_the_clis_config(harness)
    wilma_hosted.migrate(config)
    once = (config.read_text(), dict(harness.secrets), sessions_file().read_text(),
            setup_wilma.config_path().read_text())

    assert wilma_hosted.migrate(config) == (0, 1)

    assert (config.read_text(), dict(harness.secrets), sessions_file().read_text(),
            setup_wilma.config_path().read_text()) == once


def test_a_migration_cut_off_between_the_secret_and_the_profile_is_finished_by_the_next(harness):
    config = a_profile_in_the_clis_config(harness)
    drop = wilma_hosted._drop_profile
    wilma_hosted._drop_profile = lambda *a: (_ for _ in ()).throw(OSError("cut off"))
    try:
        with pytest.raises(OSError):
            wilma_hosted.migrate(config)
    finally:
        wilma_hosted._drop_profile = drop
    assert len(setup_wilma.signins()) == 1  # the profile is still there

    assert wilma_hosted.migrate(config) == (1, 0)

    assert setup_wilma.signins() == [] and len(Config.load(config).wilma.signins) == 1


def test_the_migration_stores_nothing_and_changes_nothing_when_the_service_doesnt_answer(harness):
    config = a_profile_in_the_clis_config(harness)
    harness.secrets.refuses = SecretsError("the secrets service on this server didn't answer")
    before = (config.read_text(), setup_wilma.config_path().read_text(), sessions_file().read_text())

    with pytest.raises(SecretsError):
        wilma_hosted.migrate(config)

    assert (config.read_text(), setup_wilma.config_path().read_text(),
            sessions_file().read_text()) == before
    assert dict(harness.secrets) == {}


def test_after_the_migration_the_evening_run_reads_with_the_password_in_the_environment(harness, cli):
    config = a_profile_in_the_clis_config(harness)
    wilma_hosted.migrate(config)
    harness.config["wilma"]["signins"] = [s.model_dump() for s in Config.load(config).wilma.signins]

    assert harness.run() == 0

    assert cli.ran and {env["WILMA_PASSWORD"] for env in cli.envs} == {PASSWORD}


def test_the_migration_command_prints_counts_and_no_secret(harness, capsys, monkeypatch):
    config = a_profile_in_the_clis_config(harness, totp=TWO_STEP)
    monkeypatch.setattr(harness.secrets, "encrypt_plain", lambda: (2, 3), raising=False)

    assert harness.cli("signup", "encrypt-secrets") == 0

    shown = capsys.readouterr()
    assert shown.out.strip() == "encrypted 2, already encrypted 3; Wilma sign-ins moved 1, already moved 0"
    for text in (shown.out, shown.err):
        for secret in (PASSWORD, TWO_STEP, V1, setup_wilma.obfuscate(PASSWORD),
                       wilma_hosted.password_name(FIRST["url"], "Huoltaja")):
            assert secret not in text


def test_the_migration_command_names_a_failure_and_prints_no_secret(harness, capsys, monkeypatch):
    config = a_profile_in_the_clis_config(harness)
    monkeypatch.setattr(harness.secrets, "encrypt_plain", lambda: (0, 0), raising=False)
    harness.secrets.refuses = SecretsError("the secrets service on this server didn't answer")

    assert harness.cli("signup", "encrypt-secrets") == 1

    shown = capsys.readouterr()
    assert "The Wilma sign-in wasn't moved" in shown.err and "run it again" in shown.err
    assert PASSWORD not in shown.out + shown.err


def test_the_migration_refuses_a_user_that_isnt_a_hosted_households(harness):
    config = a_profile_in_the_clis_config(harness)
    harness.secrets.on_hosted_household = False

    with pytest.raises(SecretsError, match="isn't a Hosted Household's"):
        wilma_hosted.migrate(config)

    assert len(setup_wilma.signins()) == 1
