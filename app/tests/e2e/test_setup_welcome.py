"""The setup page's Welcome step, driven with HTTP calls as the page makes them (ADR 0006).

The server runs in-process on a free port, inside the harness, as `setup_page.py` starts it, so the
config, the progress record, the secrets, the jobs, the wake and the desktop are the harness's.
Assertions are on what the page and the family see: the responses, the config and progress written,
and what was opened."""
from __future__ import annotations

import json
import re
import subprocess

import pytest
import yaml

from family_brief import setup_server
from family_brief.config import Config
from family_brief.llm import claude as claude_backend
from setup_page import PAGE_DIR, call, check_ai, config_file, inside, one_line, welcome
from setup_page import ai, clock, page  # noqa: F401


# ── Welcome


def test_each_welcome_choice_has_a_default(harness, page):
    call(page.url, "api/language", method="POST", body={"language": "zh"})

    state = call(page.url, "api/state").json()
    assert state["welcome"] == {
        "ai": state["ais"][0],  # Claude, or on Windows the gateway, for now
        "partner": {"add": True, "address": "", "language": "zh"},
    }


@pytest.mark.macos
def test_the_welcome_answers_are_saved(harness, page):
    call(page.url, "api/language", method="POST", body={"language": "fi"})

    r = welcome(page.url, ai="codex", partner={"address": "partner@example.com", "language": "zh"})

    assert r.status == 200 and r.json()["result"] == "saved"
    cfg = Config.load(config_file(harness))
    assert cfg.llm.backend == "codex"
    progress = call(page.url, "api/state").json()["progress"]
    assert progress["phase"] == "connect" and progress["source"] == "wilma"
    assert call(page.url, "api/state").json()["welcome"] == {
        "ai": "codex",
        "partner": {"add": True, "address": "partner@example.com", "language": "zh"},
    }


def test_welcome_doesnt_ask_about_pilot_feedback_and_leaves_an_old_answer_alone(harness, page):
    # Pilot feedback is gone (#939): Welcome neither offers nor takes it, and a config that still
    # has its section keeps it as it was, unread.
    harness.config["feedback"] = {"enabled": True, "household_label": "household-0123abcd"}
    config_file(harness).parent.mkdir(parents=True, exist_ok=True)
    config_file(harness).write_text(yaml.safe_dump(harness.config, allow_unicode=True))

    assert "feedback" not in call(page.url, "api/state").json()["welcome"]
    assert call(page.url, "api/welcome", method="POST",
                body={"ai": "claude", "partner": None, "feedback": True}).status == 400
    assert welcome(page.url).status == 200

    assert yaml.safe_load(config_file(harness).read_text())["feedback"] == harness.config["feedback"]


def test_the_partner_comes_after_the_parent_once_the_parent_s_gmail_is_known(harness, page):
    config_file(harness).parent.mkdir(parents=True, exist_ok=True)
    config_file(harness).write_text(yaml.safe_dump(harness.config, allow_unicode=True))

    welcome(page.url, partner={"address": "partner@example.com", "language": "fi"})

    to = Config.load(config_file(harness)).email.to
    assert [(r.address, r.language) for r in to] == \
        [("parent@example.com", None), ("partner@example.com", "fi")]


def test_only_me_leaves_the_parent_as_the_only_recipient(harness, page):
    config_file(harness).parent.mkdir(parents=True, exist_ok=True)
    config_file(harness).write_text(yaml.safe_dump(harness.config, allow_unicode=True))

    assert welcome(page.url, partner=None).status == 200

    assert [r.address for r in Config.load(config_file(harness)).email.to] == ["parent@example.com"]
    assert call(page.url, "api/state").json()["welcome"]["partner"]["add"] is False


def test_the_partner_keeps_every_recipient_the_chat_saved_beyond_two(harness, page):
    # #699: Welcome changes the partner's row, or adds them, and drops nobody else.
    harness.config["email"]["to"] = ["parent@example.com", "partner@example.com",
                                     {"address": "grandma@example.fi", "language": "fi"}]
    config_file(harness).parent.mkdir(parents=True, exist_ok=True)
    config_file(harness).write_text(yaml.safe_dump(harness.config, allow_unicode=True))

    welcome(page.url, partner={"address": "Partner@example.com", "language": "zh"})

    to = Config.load(config_file(harness)).email.to
    assert [(r.address, r.language) for r in to] == [
        ("parent@example.com", None), ("partner@example.com", "zh"), ("grandma@example.fi", "fi")]

    welcome(page.url, partner={"address": "other@example.com", "language": "en"})

    assert [r.address for r in Config.load(config_file(harness)).email.to] == [
        "parent@example.com", "partner@example.com", "grandma@example.fi", "other@example.com"]


def test_before_the_parent_s_gmail_is_known_no_recipient_is_written(harness, page):
    welcome(page.url, partner={"address": "partner@example.com", "language": "fi"})

    assert Config.load(config_file(harness)).email.to == []  # the partner isn't the first one


def test_the_partner_s_email_and_language_are_asked_only_when_a_partner_is_added(harness, page):
    for partner in [{"address": "", "language": "fi"}, {"address": "not an address", "language": "fi"},
                    {"address": "partner@example.com"}, {"address": "partner@example.com",
                                                         "language": "sv"}]:
        r = welcome(page.url, partner=partner)
        assert r.status == 400 and r.json()["result"] == "invalid-answers", partner
    for body in [{"ai": "gemini", "partner": None},
                 {"ai": "claude", "partner": None, "feedback": True},
                 {"ai": "claude"}]:
        r = call(page.url, "api/welcome", method="POST", body=body)
        assert r.status == 400, body
    assert not config_file(harness).exists()

    assert welcome(page.url, partner=None).status == 200  # only me: nothing more to ask


@pytest.mark.macos
def test_a_missing_claude_code_gets_its_native_installer_and_is_checked_again(harness, page, ai):
    r = check_ai(page.url, "claude")

    assert r.status == 200
    assert r.json() == {"result": "not-installed", "ai": "claude",
                        "install": "curl -fsSL https://claude.ai/install.sh | bash",
                        "sign_in": "~/.local/bin/claude"}

    ai("claude", harness.home / ".local" / "bin")  # the native installer's folder, not on PATH

    assert check_ai(page.url, "claude").json() == {"result": "ready", "ai": "claude"}
    assert ["auth", "status"] == harness.commands[-1][1:3]


@pytest.mark.macos
def test_with_the_claude_app_but_no_claude_code_the_check_says_the_app_is_there(
        harness, page, ai, monkeypatch):
    # #1059: a parent with the Claude desktop app reads "Claude Code isn't on this Mac" as a
    # false alarm. The app is no Claude Code, so the install line stays.
    monkeypatch.setattr(claude_backend, "DESKTOP_APPS", ("~/Applications/Claude.app",))
    (harness.home / "Applications" / "Claude.app").mkdir(parents=True)

    assert check_ai(page.url, "claude").json() == {
        "result": "not-installed", "ai": "claude", "desktop_app": True,
        "install": "curl -fsSL https://claude.ai/install.sh | bash",
        "sign_in": "~/.local/bin/claude"}

    ai("claude")
    assert check_ai(page.url, "claude").json() == {"result": "ready", "ai": "claude"}


def test_the_claude_app_is_looked_for_in_both_applications_folders():
    assert claude_backend.DESKTOP_APPS == ("/Applications/Claude.app", "~/Applications/Claude.app")


def test_the_claude_app_s_line_names_the_difference_and_keeps_the_install_line_in_each_language():
    text = json.loads((PAGE_DIR / "text.json").read_text())

    for language, table in text.items():
        line = table.get("ai.claude.not-installed.app", "")
        assert "Claude Code" in line, language
        assert line != table["ai.claude.not-installed"], language
        # Today's steps follow: paste the line in Terminal, then sign in with `claude`.
        steps = re.split(r"(?<=[.。])\s*", table["ai.claude.not-installed"], maxsplit=1)[1]
        assert line.endswith(steps.removeprefix("Avaa Pääte (Terminal), ")), language


@pytest.mark.macos
def test_the_install_box_shows_only_with_an_install_line_in_it(harness, page, ai):
    html = (PAGE_DIR / "index.html").read_text()
    css = (PAGE_DIR / "page.css").read_text()

    box = re.search(r'<div id="ai-install"[^>]*>.*?</div>', html, re.S).group(0)
    assert " hidden" in box.split(">", 1)[0] and 'id="ai-copy"' in box and 'id="ai-install-line"' in box
    # `hidden` wins over the box's own `display: flex`, here and in every other step.
    assert re.search(r"^\[hidden\]\s*\{\s*display:\s*none\s*!important;\s*\}", css, re.M)

    ai("claude")
    assert "install" not in check_ai(page.url, "claude").json()  # ready: nothing to install


@pytest.mark.macos
def test_a_signed_out_claude_code_is_caught_and_checked_again(harness, page, ai):
    ai("claude")
    harness.signed_in["claude"] = False

    assert check_ai(page.url, "claude").json() == {"result": "signed-out", "ai": "claude",
                                                   "sign_in": "~/bin/claude"}

    harness.signed_in["claude"] = True
    assert check_ai(page.url, "claude").json() == {"result": "ready", "ai": "claude"}
    assert not harness.model_calls  # checked with its own status, not a call to the model


@pytest.mark.macos
@pytest.mark.parametrize("folder, said", [
    (".local/bin", "~/.local/bin/claude"),
    ("My Tools/bin", "~/'My Tools/bin/claude'"),
], ids=["native", "space"])
def test_a_signed_out_claude_code_s_sign_in_names_the_claude_found_in_full(
        harness, page, ai, monkeypatch, folder, said):
    # #1076: the window the install ran in, and bash in a new one, may not find a bare `claude`.
    ai("claude", harness.home / folder)
    monkeypatch.setenv("PATH", str(harness.home / folder))
    harness.signed_in["claude"] = False

    assert check_ai(page.url, "claude").json()["sign_in"] == said


@pytest.mark.macos
def test_a_signed_out_claude_code_outside_home_is_named_by_its_full_path(
        harness, page, ai, tmp_path, monkeypatch):
    folder = tmp_path / "opt" / "bin"
    ai("claude", folder)
    monkeypatch.setenv("PATH", str(folder))
    harness.signed_in["claude"] = False

    assert check_ai(page.url, "claude").json()["sign_in"] == str(folder / "claude")


def test_the_mac_claude_sign_in_texts_type_the_command_and_exit_in_every_language():
    # #1076: the page fills in the full path of `claude`, not a bare `claude` the shell may miss.
    for language, table in json.loads((PAGE_DIR / "text.json").read_text()).items():
        for key in ("ai.claude.not-installed", "ai.claude.signed-out", "ai.claude.not-installed.app"):
            said = table[key]
            assert "{command}" in said and "/exit" in said, (language, key)
            assert not re.search(r"(?<![{/])\bclaude\b(?!\})", said.replace("Claude", "")), (
                language, key)


@pytest.mark.macos
def test_a_missing_or_signed_out_codex_is_caught_and_checked_again(harness, page, ai):
    assert check_ai(page.url, "codex").json() == {"result": "not-installed", "ai": "codex"}

    ai("codex")
    harness.signed_in["codex"] = False
    assert check_ai(page.url, "codex").json() == {"result": "signed-out", "ai": "codex"}
    assert ["login", "status"] == harness.commands[-1][1:3]

    harness.signed_in["codex"] = True
    assert check_ai(page.url, "codex").json() == {"result": "ready", "ai": "codex"}


@pytest.mark.macos
@pytest.mark.parametrize("name", ["claude", "codex"])
def test_an_ai_only_the_login_shell_finds_is_ready(harness, page, ai, login_shell, name):
    folder = harness.home / "tools" / "bin"  # on the family's shell's PATH, not the page's
    ai(name, folder)
    login_shell(folder)

    assert check_ai(page.url, name).json() == {"result": "ready", "ai": name}
    assert harness.commands[-1][0] == str(folder / name)


@pytest.mark.macos
@pytest.mark.parametrize("error, said", [
    (lambda cmd: subprocess.TimeoutExpired(cmd, 20),
     "claude auth status didn't finish within 20 seconds."),
    (lambda cmd: PermissionError(13, "Permission denied"),
     "The check stopped: PermissionError: [Errno 13] Permission denied"),
], ids=["timeout", "cannot-run"])
def test_an_ai_check_that_cannot_run_says_so_and_why(harness, page, ai, monkeypatch, caplog,
                                                     error, said):
    ai("claude")
    run = subprocess.run

    def fails(cmd, *a, **k):
        if cmd[1:3] == ["auth", "status"]:
            raise error(cmd)
        return run(cmd, *a, **k)
    monkeypatch.setattr(subprocess, "run", fails)

    assert check_ai(page.url, "claude").json() == \
        {"result": "check-failed", "reason": said, "ai": "claude"}
    assert said in caplog.text


def test_only_claude_or_chatgpt_is_checked(page):
    for body in [{"ai": "gemini"}, {}, {"ai": "claude", "x": 1}]:
        assert call(page.url, "api/ai", method="POST", body=body).status == 400, body


def test_every_ai_result_says_what_to_do_in_all_three_languages():
    text = json.loads((PAGE_DIR / "text.json").read_text())

    for language, table in text.items():
        for name in setup_server.context.AIS:
            # The gateway has nothing to install or sign in to on the Mac: it's always ready.
            for result in ("ready",) if name == "gateway" else setup_server.welcome.AI_RESULTS:
                assert table.get(f"ai.{name}.{result}", "").strip(), (language, name, result)


def test_welcome_names_each_ai_s_plan_beside_it_and_nothing_comes_next():
    # #491: each AI says the plan it needs on its own line, and "What comes next" is gone.
    text = json.loads((PAGE_DIR / "text.json").read_text())
    welcome = inside(one_line((PAGE_DIR / "index.html").read_text()), "welcome")

    for name in setup_server.context.AIS:
        assert re.search(rf'<span data-text="welcome.ai.{name}"></span> '
                         rf'<span class="plan" data-text="welcome.ai.{name}.plan"></span>', welcome)
    assert "welcome.next" not in welcome and "welcome.sources" not in welcome
    for language, table in text.items():
        assert "Pro" in table["welcome.ai.claude.plan"] and "Max" in table["welcome.ai.claude.plan"]
        assert "welcome.ai.plan" not in table and "welcome.next" not in table, language
    # Pilot feedback is gone (#939).
    assert "feedback" not in welcome
    assert not any(key.startswith("welcome.feedback") for table in text.values() for key in table)


# What Welcome's "Have these ready" list says in each language (#298), one line each (#491): the
# Wilma login, the Gateway Key from the Parent Recap team (ADR 0032), 2-Step Verification for the
# App Password, only if school mail comes to Gmail, one MyClub link per Kid, and the phone
# that may confirm it's you to Google, on macOS as on Windows now that setup has no WhatsApp Mac app
# to sign in to. The last line says the rest can wait.
READY_WORDS = {
    "en": {"wilma": ("username", "password"),
           "key": ("Gateway Key",),
           "key.why": ("Parent Recap team",),
           "gmail": ("Only if school mail", "2-Step Verification"),
           "myclub": ("calendar link", "each Kid"),
           "phone.why": ("Google",),
           "later": ("until later",)},
    "fi": {"wilma": ("käyttäjätunnu", "salasana"),
           "key": ("Gateway-avain",),
           "key.why": ("Parent Recapin tiimi",),
           "gmail": ("Vain jos koulun viestit", "Kaksivaiheinen vahvistus"),
           "myclub": ("kalenterilinkki", "lapselle"),
           "phone.why": ("Google",),
           "later": ("myöhemmäksi",)},
    "zh": {"wilma": ("用户名", "密码"),
           "key": ("网关密钥",),
           "key.why": ("Parent Recap 团队",),
           "gmail": ("学校邮件发到 Gmail 时才需要", "两步验证"),
           "myclub": ("日历链接", "每个孩子"),
           "phone.why": ("Google",),
           "later": ("以后",)},
}


def test_welcome_has_a_folded_list_of_what_to_have_ready():
    # A pilot parent asked for calm pages that don't show everything at once: it opens on a click.
    page_html = (PAGE_DIR / "index.html").read_text()

    folded = re.search(r'<details\b[^>]*\bid="welcome-ready"[^>]*>', inside(page_html, "welcome"))
    assert folded and not re.search(r"\bopen\b", folded.group(0))
    ready = inside(page_html, "welcome-ready")
    assert '<summary data-text="welcome.ready"></summary>' in ready
    # Each Source by the name the Source list gives it, the Gateway Key every Brief is sent with
    # (ADR 0032), then the phone, each with what it needs.
    items = re.findall(r'<dt data-text="([\w.]+)"></dt>\s*<dd data-text="([\w.]+)"></dd>', ready)
    assert items == [("source.wilma", "welcome.ready.wilma"),
                     ("welcome.ready.key", "welcome.ready.key.why"),
                     ("source.gmail", "welcome.ready.gmail"),
                     ("source.myclub", "welcome.ready.myclub"),
                     ("source.eepos", "welcome.ready.eepos"),
                     ("source.evaka", "welcome.ready.evaka"),
                     ("welcome.ready.phone", "welcome.ready.phone.why")]
    assert 'data-text="welcome.ready.later"' in ready


def test_the_ready_list_names_what_setup_needs_in_each_language():
    page_html = (PAGE_DIR / "index.html").read_text()
    text = json.loads((PAGE_DIR / "text.json").read_text())

    assert set(READY_WORDS) == set(text)
    for language, items in READY_WORDS.items():
        for item, words in items.items():
            said = text[language][f"welcome.ready.{item}"]
            for word in words:
                assert word.lower() in said.lower(), (language, item, word)
        # The same on every system: no WhatsApp Mac app to sign in to.
        assert "WhatsApp" not in text[language]["welcome.ready.phone.why"], language
        assert "welcome.ready.phone.why.windows" not in text[language], language
    # The list replaces Welcome's old Wilma sentence rather than adding a second one.
    assert all("welcome.wilma" not in table for table in text.values())
    assert "welcome.wilma" not in page_html
