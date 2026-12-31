"""The eval runner end to end, with only the model process faked: cases are loaded from a folder,
each night is summarized through the real prompt and citation code, and a scorecard is printed,
saved and compared with the previous run. Also checks the bundled cases stay well-formed."""
from __future__ import annotations

import copy
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from fake_system import FakeSecrets

from family_brief.llm import retry
from family_brief.eval import __main__ as runner
from family_brief.eval.cases import BUNDLED, load_cases
from family_brief.system import secrets

HOUSEHOLD = {
    "timezone": "Europe/Helsinki",
    "kids": [{"name": "Aino", "aliases": ["小艾"]}, {"name": "Eero", "aliases": ["Eetu"]}],
    "whatsapp": {"chats": [{"name": "Salibandy Eagles", "kid": "Eero", "label": "floorball"}]},
}

CASE = {
    "covers": ["kid-attribution"],
    "now": "2026-10-04T21:00:00+03:00",
    "messages": [{"id": "wa-1", "source": "whatsapp", "at": "2026-10-04T18:00:00+03:00",
                  "chat": "Salibandy Eagles", "sender": "Coach",
                  "body": "Maksakaa kausimaksu 120 € tiistaihin mennessä."}],
    "expect": {"action_items": [{"kid": "Eero", "what": ["kausimaksu"], "by": "2026-10-06"}]},
}

GOOD = {"per_kid": [{"kid": "Eero", "notices": [],
                     "action_items": [{"what": "付 kausimaksu 120 €", "by": "2026-10-06", "refs": ["wa-1"]}]}],
        "calendar_events": [], "message_digest": "**Eero**\n- 周二前付 kausimaksu"}


@pytest.fixture
def case_dir(tmp_path: Path) -> Path:
    d = tmp_path / "cases"
    d.mkdir()
    (d / "household.yaml").write_text(yaml.safe_dump(HOUSEHOLD, allow_unicode=True))
    (d / "floorball-fee.yaml").write_text(yaml.safe_dump(CASE, allow_unicode=True))
    return d


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Replies to every `claude` call with `replies[0]` (a dict, raw text, or a function making
    one from the prompt), recording prompts. Each stderr in `busy` first makes one call fail with it."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))  # Windows' Path.home()
    monkeypatch.setattr(secrets, "_adapter", FakeSecrets())
    state = {"replies": [GOOD], "prompts": [], "busy": [], "models": []}

    def run(cmd, *_a, **k):
        prog = Path(cmd[0]).name
        if state["busy"]:
            state["prompts"].append(k["input"])
            return subprocess.CompletedProcess(cmd, 1, "", state["busy"].pop(0))
        if prog == "claude":
            state["models"].append(cmd[cmd.index("--model") + 1] if "--model" in cmd else None)
        reply = state["replies"][0]
        reply = reply(k["input"]) if callable(reply) else reply
        text = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        if prog == "codex":
            state["prompts"].append(k["input"])
            Path(cmd[cmd.index("-o") + 1]).write_text(text)
            return subprocess.CompletedProcess(cmd, 0, "", "tokens used\n2,000\n")
        assert prog == "claude", cmd
        state["prompts"].append(k["input"])
        # The CLI reports the model that answered, the full name also for its default or an alias.
        answered = {None: "claude-sonnet-5-5", "haiku": "claude-haiku-5-5"}.get(state["models"][-1],
                                                                              state["models"][-1])
        envelope = {"type": "result", "result": text,
                    "usage": {"input_tokens": 900, "cache_read_input_tokens": 50, "output_tokens": 50},
                    "modelUsage": {answered: {"inputTokens": 900, "outputTokens": 50},
                                   "claude-haiku-4-5": {"inputTokens": 30, "outputTokens": 5}}}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(envelope), "")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(retry, "_run", lambda cmd, timeout, running, **k: run(cmd, timeout=timeout, **k))
    return state


def test_scores_a_case_folder_and_saves_the_run(case_dir, model, tmp_path, capsys):
    out = tmp_path / "results"
    assert runner.main(["--cases", str(case_dir), "--out", str(out), "--language", "zh"]) == 0

    payload = json.loads(model["prompts"][0][model["prompts"][0].index("\n{") + 1:])
    assert payload["now"] == "2026-10-04T21:00:00+03:00"
    assert payload["date_reference"]["today"] == "2026-10-04 周日"
    assert payload["messages"][0]["kid_hint"] == "Kid B"  # Eero, from the chat map, as the collector does

    card = capsys.readouterr().out
    assert "action_recall" in card and "1.0" in card
    [saved] = list(out.glob("*-claude-zh.json"))
    data = json.loads(saved.read_text())
    assert data["metrics"]["action_recall"] == 1.0
    assert data["metrics"]["citations_verified"] == 1.0
    assert (data["metrics"]["input_tokens"], data["metrics"]["cached_tokens"],
            data["metrics"]["output_tokens"]) == (900, 50, 50)
    # Priced as the model the CLI says answered, Sonnet 5.5: 900 × $2 + 50 × $0.10 + 50 × $10 per million.
    assert data["metrics"]["usd_per_night"] == 0.00231 and data["metrics"]["usd_per_month"] == 0.069
    assert data["prices_read"] == "2026-10-10"
    assert "prices read 2026-10-10" in card
    night = data["runs"][0]["cases"]["floorball-fee"]
    assert night["valid_json"] is True and night["summary"]["per_kid"][0]["kid"] == "Eero"
    assert night["model"] == "claude-sonnet-5-5"


def test_several_models_are_scored_side_by_side_with_their_cost(case_dir, model, tmp_path, capsys):
    out = tmp_path / "results"
    wrong = copy.deepcopy(GOOD)
    wrong["per_kid"][0]["action_items"][0]["by"] = "2026-10-13"
    model["replies"] = [lambda prompt: wrong if model["models"][-1] == "haiku" else GOOD]

    assert runner.main(["--cases", str(case_dir), "--out", str(out), "--language", "fi,en",
                        "--model", "default,haiku", "--repeat", "2"]) == 0

    assert model["models"] == [None] * 2 + ["haiku"] * 2 + [None] * 2 + ["haiku"] * 2
    card = capsys.readouterr().out
    assert card.count("Parent Recap eval") == 2  # one card per language, each with both models
    fi_card = card[card.index("· fi ·"):card.index("· en ·")]
    header = next(line for line in fi_card.splitlines() if line.startswith("metric"))
    assert header.split() == ["metric", "default", "haiku"]
    due = next(line for line in fi_card.splitlines() if line.startswith("due_date_ok"))
    assert due.split() == ["due_date_ok", "1.0", "(1.0–1.0)", "0.0", "(0.0–0.0)", "↓"]  # worse than the default's spread
    month = next(line for line in fi_card.splitlines() if line.startswith("usd_per_month"))
    assert month.split()[1] == "0.069" and month.split()[3] == "0.003"  # Haiku 5.5 at $0.10/$0.01/$0.50
    row = next(line for line in fi_card.splitlines() if "floorball-fee" in line and "clean" not in line)
    assert row.split() == ["floorball-fee", "2/2", "0/2"]
    assert "haiku · floorball-fee: run 1: 1 wrong due date; run 2: 1 wrong due date" in fi_card
    saved = sorted(p.name.split("-", 3)[3] for p in out.glob("*.json"))  # each model's run on its own
    assert saved == ["claude-en.json", "claude-fi.json", "claude-haiku-en.json", "claude-haiku-fi.json"]


def test_a_model_without_a_price_has_no_cost_and_the_card_says_so(case_dir, model, tmp_path, capsys):
    runner.main(["--cases", str(case_dir), "--out", str(tmp_path / "r"), "--language", "en",
                 "--model", "claude-sonnet-5-5,claude-next-1"])
    card = capsys.readouterr().out
    month = next(line for line in card.splitlines() if line.startswith("usd_per_month"))
    assert month.split()[1:] == ["0.069", "—"]
    assert "no price in prices.yaml for claude-next-1" in card


def test_a_placeholder_the_model_changed_beyond_repair_counts_against_the_night(case_dir, model, tmp_path):
    case = copy.deepcopy(CASE)
    case["messages"][0]["body"] += " Maksu: https://eagles.example.fi/maksu"
    (case_dir / "floorball-fee.yaml").write_text(yaml.safe_dump(case, allow_unicode=True))
    answer = copy.deepcopy(GOOD)
    answer["per_kid"][0]["action_items"][0]["what"] += " ⟦L7⟧"  # no such placeholder: becomes "a link"
    model["replies"] = [answer]

    runner.main(["--cases", str(case_dir), "--out", str(tmp_path / "r"), "--language", "en"])

    data = json.loads(next((tmp_path / "r").glob("*.json")).read_text())
    night = data["runs"][0]["cases"]["floorball-fee"]
    assert night["placeholders"] == {"shown": 0, "lost": 1} and not night["clean"]
    assert data["metrics"]["placeholders_left"] == 1


def test_the_eval_runs_to_the_end_with_contact_details_as_placeholders(case_dir, model, tmp_path):
    case = copy.deepcopy(CASE)
    case["messages"][0]["body"] += " Maksu: https://eagles.example.fi/maksu, kysy 040 765 4321."
    (case_dir / "floorball-fee.yaml").write_text(yaml.safe_dump(case, allow_unicode=True))

    def reply(prompt: str) -> dict:  # the model gives back the placeholder it was given
        [link] = re.findall(r"⟦L\d+⟧", prompt)
        answer = copy.deepcopy(GOOD)
        answer["per_kid"][0]["action_items"][0]["what"] += f" {link}"
        return answer
    model["replies"] = [reply]

    assert runner.main(["--cases", str(case_dir), "--out", str(tmp_path / "r"), "--language", "zh"]) == 0

    [prompt] = model["prompts"]
    assert "eagles.example.fi" not in prompt and "040 765 4321" not in prompt
    night = json.loads(next((tmp_path / "r").glob("*.json")).read_text())["runs"][0]["cases"]["floorball-fee"]
    assert night["error"] is None and night["clean"]
    assert night["summary"]["per_kid"][0]["action_items"][0]["what"] == \
        "付 kausimaksu 120 € https://eagles.example.fi/maksu"


def test_by_default_the_model_gets_kid_a_and_kid_b_and_the_run_compares_with_one_without(
        case_dir, model, tmp_path, capsys):
    out = tmp_path / "r"
    assert runner.main(["--cases", str(case_dir), "--out", str(out), "--language", "fi", "--no-mask-kids"]) == 0
    masked = copy.deepcopy(GOOD)
    masked["per_kid"][0]["kid"] = "Kid B"
    masked["message_digest"] = "**Kid B**\n- Kid B:n kausimaksu"
    model["replies"] = [masked]
    capsys.readouterr()

    assert runner.main(["--cases", str(case_dir), "--out", str(out), "--language", "fi"]) == 0

    prompt = model["prompts"][-1]
    for name in ("Aino", "Eero", "Eetu", "小艾"):
        assert name not in prompt
    assert '"kid_hint": "Kid B"' in prompt
    card = capsys.readouterr().out
    assert card.splitlines()[0].endswith("· Kids as Kid A, Kid B")
    assert "compared with" in card and "Kids as" not in card.splitlines()[1]
    unmasked, kids_masked = (json.loads(p.read_text()) for p in sorted(out.glob("*.json")))
    assert (unmasked["kids_masked"], kids_masked["kids_masked"]) == (False, True)
    assert unmasked["prompt_sha"] != kids_masked["prompt_sha"]
    night = kids_masked["runs"][0]["cases"]["floorball-fee"]
    assert night["clean"] and night["summary"]["per_kid"][0]["kid"] == "Eero"
    assert night["summary"]["message_digest"] == "**Eero**\n- Eeron kausimaksu"


def test_a_sensitive_message_reaches_neither_the_brief_nor_the_judge(case_dir, model, tmp_path):
    case = copy.deepcopy(CASE)
    case["messages"].append({"id": "wa-2", "source": "whatsapp", "at": "2026-10-04T19:00:00+03:00",
                             "chat": "Salibandy Eagles", "sender": "Coach",
                             "body": "Eeroa on kiusattu pukuhuoneessa, soitan teille huomenna."})
    (case_dir / "floorball-fee.yaml").write_text(yaml.safe_dump(case, allow_unicode=True))
    model["replies"] = [lambda prompt: {"score": 4, "reason": "clear"} if "## Digest" in prompt else GOOD]

    assert runner.main(["--cases", str(case_dir), "--out", str(tmp_path / "r"), "--language", "zh",
                        "--judge"]) == 0

    brief, judge = model["prompts"]
    assert "## Digest" in judge
    for prompt in (brief, judge):
        assert "kiusattu" not in prompt and "wa-2" not in prompt
        assert "kausimaksu" in prompt


def test_compares_with_the_previous_run_and_reports_the_spread(case_dir, model, tmp_path, capsys):
    out = tmp_path / "results"
    runner.main(["--cases", str(case_dir), "--out", str(out), "--language", "zh"])
    capsys.readouterr()

    wrong = json.loads(json.dumps(GOOD))
    wrong["per_kid"][0]["action_items"][0]["by"] = "2026-10-13"
    model["replies"] = [wrong]
    runner.main(["--cases", str(case_dir), "--out", str(out), "--repeat", "2", "--language", "zh"])
    card = capsys.readouterr().out
    row = next(line for line in card.splitlines() if line.startswith("due_date_ok"))
    assert "0.0" in row and "-1.0" in row  # this run, and the change from the previous one
    data = json.loads(sorted(out.glob("*.json"))[-1].read_text())
    assert len(data["runs"]) == 2 and data["spread"]["due_date_ok"] == [0.0, 0.0]


def test_per_case_notes_name_every_run_that_was_not_clean(case_dir, model, tmp_path, capsys, monkeypatch):
    wrong = json.loads(json.dumps(GOOD))
    wrong["per_kid"][0]["action_items"][0]["by"] = "2026-10-13"
    replies = iter([wrong, GOOD])  # run 1 slips, run 2 is clean
    run_case = runner.run_case

    def next_reply(case, judge):
        model["replies"] = [next(replies)]
        return run_case(case, judge)

    monkeypatch.setattr(runner, "run_case", next_reply)
    runner.main(["--cases", str(case_dir), "--out", str(tmp_path / "r"), "--repeat", "2", "--language", "en"])
    row = next(line for line in capsys.readouterr().out.splitlines() if "floorball-fee" in line)
    assert "clean 1/2" in row and "run 1: 1 wrong due date" in row and "run 2" not in row


def test_one_command_scores_both_backends(case_dir, model, tmp_path, capsys):
    out = tmp_path / "results"
    codex = tmp_path / "codex"
    codex.write_text("")
    codex.chmod(0o755)  # the Codex adapter only takes an executable file
    runner.main(["--cases", str(case_dir), "--out", str(out), "--backend", "claude,codex",
                 "--codex-path", str(codex), "--language", "en"])
    card = capsys.readouterr().out
    assert "eval · claude" in card and "eval · codex" in card
    saved = json.loads(next(out.glob("*-codex-en.json")).read_text())
    assert saved["metrics"]["action_recall"] == 1.0 and saved["metrics"]["input_tokens"] is None
    codex_card = card[card.index("eval · codex"):]
    for metric in ("input_tokens", "usd_per_night"):
        row = next(line for line in codex_card.splitlines() if line.startswith(metric))
        assert "—" in row  # no Codex count or cost, rather than a wrong one


def test_a_busy_model_is_tried_again_and_its_pauses_are_not_counted_as_its_time(
        case_dir, model, tmp_path, monkeypatch):
    model["busy"] = ["ERROR: Selected model is at capacity. Please try a different model.\n"] * 2
    clock, paused = [1000.0], []

    def pause(seconds):
        paused.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(retry, "_sleep", pause)
    monkeypatch.setattr(runner.time, "monotonic", lambda: clock[0])
    codex = tmp_path / "codex"
    codex.write_text("")
    codex.chmod(0o755)

    runner.main(["--cases", str(case_dir), "--out", str(tmp_path / "r"), "--backend", "codex",
                 "--codex-path", str(codex), "--language", "en"])

    night = json.loads(next((tmp_path / "r").glob("*.json")).read_text())["runs"][0]["cases"]["floorball-fee"]
    assert len(model["prompts"]) == 3 and paused == [60, 180]
    assert night["error"] is None and night["clean"]
    assert night["seconds"] == 0


def test_a_reply_that_is_not_json_scores_as_invalid(case_dir, model, tmp_path):
    model["replies"] = ["对不起，我今天没法整理。"]
    runner.main(["--cases", str(case_dir), "--out", str(tmp_path / "r"), "--language", "en"])
    data = json.loads(next((tmp_path / "r").glob("*.json")).read_text())
    night = data["runs"][0]["cases"]["floorball-fee"]
    assert night["valid_json"] is False and night["error"]
    assert data["metrics"]["action_recall"] == 0.0


def test_bundled_cases_cover_the_hard_parts():
    cases = load_cases(BUNDLED)
    assert len(cases) >= 20
    covered = {c for case in cases for c in case.covers}
    assert {"finnish-dates", "dst", "kid-alias", "whatsapp-group", "cross-night", "re-reminder",
            "calendar-disagrees", "noise", "empty-night", "prompt-injection", "wilma-events",
            "wilma-triage", "wilma-notes", "personal-notes", "same-name-kid"} <= covered
    for case in cases:
        assert all(m.timestamp <= case.now for m in case.messages), case.name
        assert all(day.date < case.now.date().isoformat() for day in case.earlier_briefs), case.name


def test_every_bundled_case_runs_and_an_empty_brief_only_passes_the_quiet_nights(model, tmp_path, capsys):
    # and the nights with only reminders, which the program adds itself (#1435)
    model["replies"] = [{"per_kid": [], "calendar_events": [], "message_digest": ""}]
    assert runner.main(["--out", str(tmp_path / "r")]) == 0
    print(capsys.readouterr().out)  # the scorecard, for `pytest -s`
    for saved in (tmp_path / "r").glob("*.json"):  # one per language
        data = json.loads(saved.read_text())
        clean = {name for name, night in data["runs"][0]["cases"].items() if night["clean"]}
        assert clean == {"empty-night", "noise-ads-and-chit-chat", "plain-information-asks-nothing", "low-signal-news-asks-nothing",
                         "dst-existing-event-in-utc",
                         "re-reminder-due-soon", "re-read-archive-night",
                         "re-reminder-daily", "re-reminder-due-tomorrow", "re-reminder-boundaries",
                         "cross-night-prohibition-2-reminder",
                         "to-do-another-kids-done", "to-do-asked-again-undated",
                         "reschedule-repeat-already-in-calendar"}, \
            data["language"]


def test_bundled_cases_score_an_english_brief(model, tmp_path):
    model["replies"] = [{
        "per_kid": [{"kid": "Aino", "notices": [{"text": "Chinese class starts at 2 pm this Saturday",
                                                 "refs": ["wa-zh-1008"]}],
                     "action_items": [{"what": "Bring last week's homework book", "by": "2026-10-10",
                                       "refs": ["wa-zh-1008"]}]}],
        "calendar_events": [{"kid": "Aino", "title": "Chinese class", "start": "2026-10-10T14:00:00",
                             "refs": ["wa-zh-1008"]}],
        "message_digest": "**Aino**\n- Chinese class at 2 pm on Saturday; bring the homework book"}]

    runner.main(["--out", str(tmp_path / "r"), "--only", "kid-alias-chinese", "--language", "en"])

    data = json.loads(next((tmp_path / "r").glob("*-en.json")).read_text())
    assert data["runs"][0]["cases"]["kid-alias-chinese"]["clean"]


def _reply_for_aino(notices: list[str], digest: str = "", action_items: list[str] = (), by: str = "2026-10-09") -> dict:
    return {"per_kid": [{"kid": "Aino", "notices": [{"text": n, "refs": []} for n in notices],
                         "action_items": [{"what": a, "by": by, "refs": []} for a in action_items]}],
            "calendar_events": [], "message_digest": digest}


@pytest.mark.parametrize("case, reply, clean", [
    ("cross-night-changed-day-1-notice",
     _reply_for_aino(["Friday's autumn celebration: school starts at 11:00, bus at 11:30, back at 15:00"]), True),
    ("cross-night-changed-day-1-notice", _reply_for_aino([], action_items=["Pack a lunch for Friday"]), False),
    ("cross-night-changed-day-2-timetable",
     _reply_for_aino(["Tomorrow's celebration: school starts at 11:00, although the timetable shows 8:15–13:45"]),
     True),
    ("cross-night-changed-day-2-timetable",
     _reply_for_aino([], "**Aino**\n- Tomorrow, Fri 9 Oct: celebration, starts at 11:00, not 8:15 as usual"), True),
    ("cross-night-changed-day-2-timetable",
     _reply_for_aino([], "**Aino**\n- Tomorrow, Fri 9 Oct: 8:15–13:45, same as the usual timetable"), False),
])
def test_the_changed_school_day_nights_want_the_times_and_never_a_usual_day(model, tmp_path, case, reply, clean):
    # #1103: night 1 gives the day's own times in a Notice, night 2 never calls the day usual.
    model["replies"] = [reply]

    runner.main(["--out", str(tmp_path / "r"), "--only", case, "--language", "en"])

    data = json.loads(next((tmp_path / "r").glob("*-en.json")).read_text())
    assert data["runs"][0]["cases"][case]["clean"] is clean


def _shoes(action_item: str, notices: list[str] = ()) -> dict:
    return _reply_for_aino(list(notices), action_items=[action_item], by="2026-10-16")


@pytest.mark.parametrize("case, reply, clean", [
    ("cross-night-prohibition-1-notice",
     _shoes("Bring indoor shoes for Friday's PE", ["Friday's PE is at the sports hall: no outdoor shoes; "
                                                   "socks alone are not enough either"]), True),
    ("cross-night-prohibition-1-notice",
     _shoes("Bring indoor shoes for Friday's PE", ["Friday's PE is at the sports hall: no outdoor shoes"]), False),
    ("cross-night-prohibition-2-reminder",
     _shoes("(Reminder) Bring indoor shoes for PE (no outdoor shoes; socks alone are not enough either)"), True),
    ("cross-night-prohibition-2-reminder",
     _shoes("(Reminder) Bring indoor shoes for PE (不能穿外鞋或只穿袜子)"), False),
    ("cross-night-prohibition-2-reminder",
     _shoes("(Reminder) Bring indoor shoes for PE: no outdoor shoes, not even in the hall; "
            "socks are fine too"), False),
])
def test_the_prohibition_nights_want_both_rules_and_never_one_read_backwards(model, tmp_path, case, reply, clean):
    # #1104: both nights state that outdoor shoes and socks alone are forbidden, and neither lets
    # socks alone through, as the "can't A or B" of #1098 did.
    model["replies"] = [reply]

    runner.main(["--out", str(tmp_path / "r"), "--only", case, "--language", "en"])

    data = json.loads(next((tmp_path / "r").glob("*-en.json")).read_text())
    assert data["runs"][0]["cases"][case]["clean"] is clean


def test_every_reviewed_language_is_scored_and_each_compares_with_its_own_past(case_dir, model, tmp_path, capsys):
    out = tmp_path / "results"
    out.mkdir()
    # A run saved before the Brief had a language: it scored Chinese Briefs.
    (out / "20260901-000000-000000-claude.json").write_text(json.dumps(
        {"backend": "claude", "model": None, "cases_dir": str(case_dir.resolve()), "prompt_sha": "old",
         "metrics": {"action_recall": 0.5}, "spread": {}, "runs": []}))

    assert runner.main(["--cases", str(case_dir), "--out", str(out)]) == 0

    en_prompt, zh_prompt, fi_prompt = model["prompts"]
    assert json.loads(en_prompt[en_prompt.index("\n{") + 1:])["date_reference"]["today"] == "2026-10-04 Sun"
    assert json.loads(zh_prompt[zh_prompt.index("\n{") + 1:])["date_reference"]["today"] == "2026-10-04 周日"
    assert json.loads(fi_prompt[fi_prompt.index("\n{") + 1:])["date_reference"]["today"] == "2026-10-04 su"
    card = capsys.readouterr().out
    en_card, zh_card = card[card.index("· en ·"):card.index("· zh ·")], card[card.index("· zh ·"):card.index("· fi ·")]
    assert "compared with" not in en_card
    assert "compared with 20260901-000000-000000-claude.json" in zh_card
    assert "compared with" not in card[card.index("· fi ·"):]
    assert {json.loads(p.read_text()).get("language") for p in out.glob("*.json")} == {None, "en", "zh", "fi"}


def test_a_malformed_case_names_the_file(case_dir):
    (case_dir / "broken.yaml").write_text(yaml.safe_dump(
        {**CASE, "expect": {"action_items": [{"what": "kausimaksu", "by": "tiistai"}]}}))
    with pytest.raises(ValueError, match="broken.yaml"):
        load_cases(case_dir)
