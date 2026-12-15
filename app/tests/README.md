# Tests

What each test checks is in its module's docstring and its name; this page is the map.

## Commands

From `app/`:

```bash
# once, in an isolated env: pip, then the packages by checksum, then the program (CONTRIBUTING.md, "Pinned packages")
../scripts/ci-install.sh
python -m pytest                                # whole suite
python -m pytest -m unit                        # one layer (or: python -m pytest tests/unit)
python -m pytest tests/e2e/test_nightly_brief.py  # one file
python -m pytest --update-goldens=normal_night  # rewrite one night's goldens (see Golden files)
python -m playwright install --only-shell chromium  # once, for the browser tests
python -m pytest -m "e2e and not browser"       # the e2e layer without them
python -m pytest -n auto                        # on every core (pytest-xdist)
```

CI runs the layers as separate steps, fastest first (unit, integration, e2e, adapters, scripts),
so a failure in the fast layers shows in a minute. The browser tests run last. Each step is
`../scripts/ci-tests.sh <layer>`, which holds the layer's markers and flags; run it to run a layer
as CI does. The e2e and script layers (on macOS and Linux) and the browser layer (on macOS) run on
every core (`-n auto`), so a test must not share state with another: a free port, files under
`tmp_path`. Windows runs its end-to-end tests in one process.

## Layers

Every test file lives in the folder of its layer, and `conftest.py` marks each test with its
folder's name, so `-m <layer>` runs one layer. A file outside these folders stops the run.

| Layer         | Folder               | What it may fake                                                                                                                                                           |
| ------------- | -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `unit`        | `tests/unit/`        | Nothing: pure functions, table-driven.                                                                                                                                     |
| `integration` | `tests/integration/` | In-memory fakes around one module, which is called through its interface.                                                                                                  |
| `e2e`         | `tests/e2e/`         | Only the OS and network edge and the model (`conftest.py`'s harness); drives `main()` or the setup page over HTTP.                                                         |
| `adapters`    | `tests/adapters/`    | The command an OS adapter calls (`launchctl`, `security`, `pmset`), or nothing where the real OS runs (Credential Manager, Task Scheduler); the `_windows` twins are here. |
| `scripts`     | `tests/scripts/`     | The downloads and programs `install.sh`, `install.ps1`, `windows_install.py`, `release.py` and `issue-loop.sh` call; the workflows are read as written.                    |

A branch a unit test covers gets no end-to-end test of its own (#427). Every layer's folder is on
the import path, so a test may import a helper from a test in another layer.

## Unit tests

| File                                             | What it covers                                                                                                                                      |
| ------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_ai_filter.py`, `test_agent_filter.py`      | The AI filter on its own: messages in, masked text and names out; for agents, "classmate A", "teacher C" and a sender's role (ADR 0056)             |
| `test_baileys_pin.py`, `test_wilma_pin.py`       | The committed npm files pin Baileys and the wilma CLI (#975) and their trees, with hashes                                                           |
| `test_brief.py`                                  | The Brief read from the archive and written back; old archives                                                                                      |
| `test_brief_text.py`                             | The program's own Brief and Weekend Picks text                                                                                                      |
| `test_citations.py`                              | The model's citations checked against what the program supplied                                                                                     |
| `test_demo_week.py`                              | The demo's made-up week: every Source, one held back, its days                                                                                      |
| `test_earlier_points.py`                         | The earlier Briefs' points tonight's gets; a to-do due tomorrow, or with `daily` any not yet due; a notice naming tomorrow                          |
| `test_eepos.py`                                  | Eepos: a school's address, a student as a Kid, entries as events                                                                                    |
| `test_evaka.py`                                  | eVaka: a city and its host, a child as a Kid, events, closed days, the deadline                                                                     |
| `test_socialschools.py`                          | Social Schools: a post's HTML as text, its times, whole days, a child and a post as a Kid's                                                         |
| `test_konnect.py`                                | Konnect: a portal's address, a child as a Kid, message HTML as text, the lists as Messages, planned times                                           |
| `test_ical_feed.py`                              | The iCal download MyClub and the calendar links share: the link as saved, errors with the host only, the window; the links written into the config  |
| `test_eval_scoring.py`                           | The eval's deterministic scoring                                                                                                                    |
| `test_failure.py`                                | Why a setup step failed, as the setup page shows and copies it                                                                                      |
| `test_held_back.py`                              | Which texts look sensitive, against `sensitive_words.yaml`                                                                                          |
| `test_install_share.py`                          | An AI installer's download share, read from what it prints                                                                                          |
| `test_kid_placeholders.py`                       | Each Kid as Kid A, Kid B and back                                                                                                                   |
| `test_update_versions.py`                        | The update's version order and doctor's failing checks (ADR 0047)                                                                                   |
| `test_last_run.py`                               | A run's peak memory; the Run Report's fields and keys, no free text                                                                                 |
| `test_run_report_setting.py`                     | Whether the Run Report is sent: where the setting starts, by how the Brief is sent                                                                  |
| `test_llm_memory.py`                             | The llm package's in-memory adapter (ADR 0023)                                                                                                      |
| `test_llm_parse.py`                              | The model's reply parsed, tier by tier, and the CLI's envelope                                                                                      |
| `test_per_language.py`                           | The Brief's and Weekend Picks' versions, one per language                                                                                           |
| `test_render.py`                                 | Each golden night's Brief rendered, against its golden files                                                                                        |
| `test_run_plan.py`                               | Quiet nights, dry runs and the preview: what tonight's run does                                                                                     |
| `test_school_hours.py`                           | A Kid's usual school hours per weekday, a day that differs, the Brief's line (ADR 0054)                                                             |
| `test_sources.py`                                | The Source registry's records, and the Sources a Household uses                                                                                     |
| `test_source_folders.py`                         | Shared code names a Source's folder only where it lists the Sources (ADR 0051), and reaches it elsewhere through its record                         |
| `test_schoolsoft_reads_and_redaction.py`         | The SchoolSoft capture tool: every request a read, made-up samples redacted, its text                                                               |
| `test_status_lines.py`, `test_signup_setting.py` | The hosted status: an overdue run, a Household's line, its keys; the sign-up's `HOSTED_CAP`-style counts and admin's copy of their defaults (#1176) |
| `test_summarize_normalise.py`                    | The model's reply put in the schema's shape                                                                                                         |
| `test_system_profile.py`                         | The systems' profiles; only `system/` checks the system                                                                                             |
| `test_week_ahead.py`                             | The Week Ahead's items: Sundays only, each thing once, in day order (ADR 0053)                                                                      |
| `test_weekend_pipeline.py`                       | The pure parts of Weekend Picks                                                                                                                     |
| `test_whatsapp_hints.py`                         | The Kid hint on each WhatsApp group the check page lists                                                                                            |

## Integration tests

| File                              | What it covers                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| --------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_admin.py`                   | The gateway's `admin` command: each task, root only, key off/on, a Household found, nightly + sign-up mails, agent connections listed and revoked, the Demo Household made and its password set (#1155); `test_agent_grants.py`: their grants file, a token reads only unexpired and unrevoked, no token's value stored, codes and refresh tokens used once with reuse revoking, 30 days a grant (ADR 0058); `test_secrets_service.py`: the decrypt service for the Households' secrets with a fake Vault, a caller's uid decides the Household, a non-Household caller or another's token is refused before Vault is asked, no plaintext or ciphertext logged, the metadata rule and quota read as written (ADR 0061, #1229) |
| `test_admin_autodeploy.py`        | `admin autodeploy`: a new `stable` deployed and mailed, switched back, waiting, paused, refused for days                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `test_admin_reports.py`           | `admin reports`: each Household's last Run Report, the silent ones first, one Household's runs, no key or address                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `test_admin_problems.py`          | `admin problems`: the Problem Reports without their words, one shown whole with nothing a terminal acts on (#925)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `test_admin_deploy.py`            | `admin deploy`: what is refused, the evening window, each deploy kept, recorded, checked; the Demo Household left out (#1155)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `test_admin_rollback.py`          | Each deploy's snapshot and its pruning, `admin deploys`, which deploy `rollback` picks, `--restore`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `test_brief_relay.py`             | The gateway's Brief relay: the key, the cap, the request, the message, keys on request; `test_agents_mail_relay.py`: its `/v1/agents/mail` for the Agent Connector's sign-in, only under the shared key, codes in the confirmation mails' daily total, not routed by Caddy (#1153); `test_agent_relay.py`: the Agent Relay end to end on real sockets (ADR 0062, #1260): a test computer connects with its Gateway Key and serves TLS for its relay hostname with its own certificate, which the agent sees through the gateway; wrong and revoked keys, stable hostnames, a name with no computer, a newer connection replacing an older one, only times and byte counts logged                                              |
| `test_report_relay.py`            | The gateway taking a Run Report: by key or id, the per-caller limit, only the program's fields, 30 days                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `test_problem_relay.py`           | The gateway taking a Problem Report: by key or id, the size and count limits, its shape, never logged, 30 days (#925)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `test_collector_labels.py`        | The labels Sources add to Messages are English; the timetable only on the evening before its day; Wilma's exams, lesson notes and homework, each once                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `test_command_path.py`            | `parent-recap` put in its own folder on the PATH, once, and recorded                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `test_versions.py`                | The install's switch to a new version, the previous one kept, `switch-back` (ADR 0047); on Windows with the Linked Device stopped and under the run lock (#991)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| `test_update_look.py`             | The update's look for the evening run: a version that failed isn't tried again (ADR 0047)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `test_program_entries.py`         | Parent Recap Settings and Check put where the system lists programs, again on update, none on a server                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `test_schoolsoft_capture.py`      | The SchoolSoft capture tool on a fake SchoolSoft: sign-in, reads, the file, evening refreshes, the lock                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `test_eepos_collector.py`         | Eepos's collector on a fake portal: the sign-in, the calendar, failures, two schools                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `test_evaka_collector.py`         | eVaka's collector on a fake eVaka: the sign-in, the device cookie, the events, the messages, failures, two cities                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `test_socialschools_collector.py` | Social Schools' collector on a fake Social Schools: the iOS app's sign-in, only GETs, posts, events, failures, two schools                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `test_konnect_collector.py`       | Konnect's collector on a fake portal: the sign-in, the lists read and the timeline never, planned times, messages, failures, two portals                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `test_ical_feed_wire.py`          | The iCal download on a real local server: a bracketed query reaches it with its keys and values                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| `test_email_gateway.py`           | The Brief sent through the gateway's relay: the request, refusals, a key, binding, doctor                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `test_email_gmail.py`             | The Brief sent from the Household's own Gmail (ADR 0034): the message, which way, refusals                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `test_eval_runner.py`             | The eval runner end to end, only the model process faked                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `test_evening_run.py`             | The evening run through `run()`: it leaves its config as it was; `test_network_wait.py`: its wait for the network after a wake, on a fake clock, 5 minutes at most (#1207)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `test_goldens.py`                 | The golden files' check and `--update-goldens`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `test_linked_device.py`           | The Linked Device's Node program's four modes on a fake Baileys                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| `test_local_files_collector.py`   | Local Files' collector on a real folder: each kind of file, what it skips and why, the window, once each                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `test_llm_claude.py`              | The Claude adapter, run isolated from the family's own Claude Code                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `test_llm_codex.py`               | The Codex adapter, and a busy model tried again after pauses                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `test_llm_gateway.py`             | The gateway adapter: what its HTTP answers mean, busy, a call the computer slept through, its checks                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `test_setup_claude_token.py`      | The older Terminal script that stores the Claude token                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `test_setup_google_calendar.py`   | The Google Calendar authorization script                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `test_state.py`                   | The state file saved whole, so a reader never sees half of it                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `test_weekend_picks.py`           | Weekend Picks through the same backend as the Brief                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `test_whatsapp_source.py`         | WhatsApp's collector: the Linked Device's store read, mapped to Messages, pruned                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |

## End-to-end tests: the evening run

| File                                                        | What it covers                                                                                                                                                                                                                |
| ----------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_nightly_brief.py`                                     | The Brief a normal night makes, failures at the edges                                                                                                                                                                         |
| `test_nightly_continuity.py`                                | Nights in a row, quiet nights, catching up a missed evening within 10 hours                                                                                                                                                   |
| `test_run_report.py`, `test_run_report_sent.py`             | The Run Report each run leaves (ADR 0048), however it ended, and doctor's line for it; sent to the gateway after each run, with its key or an id, one not taken going with the next run's (#923)                              |
| `test_problem_report.py`                                    | The Problem Report Parent Recap Check offers (#925): shown whole, only a yes sends, in the family's language, only the program's own log lines, with a key or an id, never from doctor run otherwise                          |
| `test_setup_run_report.py`                                  | The setup page's switch for it (#927): on through the gateway, asked when own-Gmail sending is turned on, kept once set, none for a Hosted Household; its words, and manage's row                                             |
| `test_nightly_google_calendar.py`                           | Google Calendar mode                                                                                                                                                                                                          |
| `test_nightly_languages.py`                                 | Recipients in their own languages                                                                                                                                                                                             |
| `test_nightly_placeholders.py`, `test_nightly_held_back.py` | The AI filter end to end: placeholders and Held-back Messages (ADR 0013)                                                                                                                                                      |
| `test_nightly_week_ahead.py`                                | Sunday's Week Ahead: no model call, each thing once, only Sundays, translated (ADR 0053)                                                                                                                                      |
| `test_archive_kept.py`, `test_archive_held_back.py`         | What a Hosted Household's archive keeps (ADR 0057): what is older than `archive.keep_days` is deleted after the run, and a Held-back Message is kept only as the Brief lists it (#1133); a family's own computer keeps it all |
| `test_nightly_new_source.py`                                | A Source added only to the registry is read, counted, caught up                                                                                                                                                               |
| `test_any_language.py`                                      | A Recipient in a language without reviewed program text (ADR 0004)                                                                                                                                                            |
| `test_busy_model.py`                                        | How long each model call may wait for a busy model                                                                                                                                                                            |
| `test_gateway.py`                                           | The gateway backend (ADR 0014): Brief, doctor and `setup gateway`                                                                                                                                                             |
| `test_gateway_sends.py`                                     | Every Brief sent by the gateway (ADR 0032): refusals, doctor, Gmail-sent Households                                                                                                                                           |
| `test_gmail_sends.py`                                       | The Brief from the Household's own Gmail (ADR 0034): run, doctor, `setup sending`, page                                                                                                                                       |
| `test_send_key_on_request.py`                               | A send-only key on request (ADR 0033): setup page, `setup confirm`, doctor, the run                                                                                                                                           |
| `test_source_failures.py`                                   | A Source's transport failing partway or timing out                                                                                                                                                                            |
| `test_wilma_source.py`                                      | The Wilma Source against a fake wilma CLI printing 2.x's JSON, exams in the calendar, an exam and an absence under their Kid with a verified Source (#5), changed school hours                                                |
| `test_wilma_signins.py`, `test_wilma_hosted.py`             | Wilma passwords in the keychain by the CLI, older sign-ins moved, doctor's report (#849); on a Hosted Household, `WILMA_*` per command, the v1 key scrubbed, the migration (#1231)                                            |
| `test_wilma_egress.py`                                      | The hosted server's Wilma calls through the Finnish egress, direct when it's down (ADR 0046)                                                                                                                                  |
| `test_eepos_source.py`                                      | Eepos lessons in the Brief, a wrong password or a changed portal, two schools (#755)                                                                                                                                          |
| `test_evaka_source.py`                                      | eVaka events, closed days, the deadline and messages in the Brief, failures, two cities                                                                                                                                       |
| `test_socialschools_source.py`                              | Social Schools' announcements and events in the Brief, a wrong password or a Google sign-in, nothing written                                                                                                                  |
| `test_konnect_source.py`, `test_calendar_link_source.py`    | Konnect messages, news and planned times in the Brief, once, a wrong or expired password, a changed portal; calendar links' events in the Brief, once, in the window, the blocklist, two links, a broken link, doctor         |
| `test_local_files_source.py`                                | Local Files in the Brief, once each, the AI filter, a broken file, doctor, `setup save`                                                                                                                                       |
| `test_nightly_whatsapp.py`                                  | WhatsApp from the Linked Device's store; a link needing a pairing; Group Digests                                                                                                                                              |
| `test_overlapping_runs.py`                                  | Runs never overlap; `bg` says when its run didn't finish                                                                                                                                                                      |
| `test_private_files.py`                                     | Other accounts can't read what Parent Recap keeps                                                                                                                                                                             |
| `test_ai_filter_report.py`                                  | `parent-recap ai-filter-report` over an archive                                                                                                                                                                               |
| `test_schedule_run_now.py`                                  | `schedule run-now`                                                                                                                                                                                                            |
| `test_schedule_update.py`                                   | An update installs the evening job again and moves an older version's wake, but not for `update`                                                                                                                              |
| `test_without_google_packages.py`                           | Everything but google mode runs without Google's packages                                                                                                                                                                     |

The nights and helpers more than one `test_nightly_*.py` uses are in `e2e/nights.py`.

## End-to-end tests: setup, doctor and uninstall

| File                                                                     | What it covers                                                                              |
| ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------- |
| `test_setup_page.py`                                                     | The page's server, its safeguards, the language, resuming, Source list                      |
| `test_setup_welcome.py`                                                  | Welcome                                                                                     |
| `test_setup_ai.py`                                                       | The AI sign-in, the gateway, changing the AI on Finish                                      |
| `test_setup_gmail.py`, `_wilma`, `_myclub`, `_calendar_link`, `_konnect` | Each Source's `setup` command, then its step on the page, if any                            |
| `test_setup_eepos.py`                                                    | `setup eepos` from a terminal, the page's Eepos step and its Kids (#796), doctor, uninstall |
| `test_setup_evaka.py`                                                    | `setup evaka` from a terminal, the page's eVaka step and its Kids (#796), doctor, uninstall |
| `test_setup_socialschools.py`                                            | `setup socialschools` from a terminal, other sign-ins refused, doctor, uninstall            |
| `test_setup_whatsapp.py`                                                 | WhatsApp's step: the Linked Device's `pair` on a real Node, the job                         |
| `test_setup_back_to_connect.py`                                          | The way back from Check and Finish to Connect, for a skipped Source                         |
| `test_setup_claude.py`                                                   | `setup claude` and its terminal window                                                      |
| `test_setup_check.py`                                                    | Working and Check                                                                           |
| `test_setup_first_brief.py`                                              | First Brief                                                                                 |
| `test_setup_finish.py`                                                   | Finish: the evening job, the wake-up, the outcomes                                          |
| `test_setup_chat.py`                                                     | The chat Welcome sets up, "Continue in the chat"                                            |
| `test_setup_save.py`                                                     | `setup save`: answers and progress                                                          |
| `test_setup_status.py`                                                   | `setup status`: the outcomes that say setup is done                                         |
| `test_setup_steps.py`                                                    | Setup steps a family runs by hand                                                           |
| `test_doctor.py`                                                         | `doctor` and `discover`                                                                     |
| `test_finding_programs.py`                                               | Claude, Codex and Node found off PATH                                                       |
| `test_own_node.py`                                                       | The wilma CLI on Parent Recap's own Node (ADR 0011)                                         |
| `test_baileys_install.py`                                                | The install's Baileys tree, staged with its own Node's `npm ci`                             |
| `test_uninstall.py`                                                      | `uninstall` removes what setup made, and nothing else                                       |
| `test_new_source_doctor_uninstall.py`                                    | A Source added only to the registry in `doctor` and `uninstall`                             |
| `test_setup_page_browser.py`                                             | Main paths and each step's own, in a real browser (ADR 0024)                                |

The page's server, its calls and the steps several files walk through are in `e2e/setup_page.py`.

A setup step's answers, results and files get an HTTP test, as the page's script calls the server.
What only the page does gets a browser test: a step it shows or hides, a button it enables, the
text it picks for a result, or a path a family clicks through. These are marked `browser`, run
headless Chromium through Playwright and skip, saying why, where it isn't installed. They are the
slowest tests, so add one for a main path, not for each result.

## End-to-end tests: the hosted sign-up

| File                       | What it covers                                                                                                                                                                                                            |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_signup.py`           | Hosted sign-up: page, name, Wilma and a bare town's own one (#1064), the town's Wilma sites (#1072), reviewed and best-effort languages (#1094), MyClub, Brief, mail, 404s, removal                                       |
| `test_signup_seats.py`     | Invite Links with seats (#864): several families on one link, the last seat taken once, a failed sign-up's seat given back, the closed page (410), `--seats`, open links in `signup status`                               |
| `test_signup_public.py`    | The public Invite Link and the cap (#1176): one lasting link printed again, any link closed (503) at the cap, the Demo Household not counted, a Household being made counted, `HOSTED_CAP`, `N of CAP` in `signup status` |
| `test_hosted_status.py`    | `signup status`: each Household's last run and doctor, nothing private; the Demo Household made once, marked, named but not checked or counted (#1155)                                                                    |
| `test_hosted_household.py` | `signup show`, `recipients`, `myclub`: one Household seen and changed                                                                                                                                                     |

## End-to-end tests: the update

| File                              | What it covers                                                                                                                                                                                                                                                                                                                                           |
| --------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_update.py`                  | `update` (ADR 0047): installs, refuses, switches back; its hosts, requests, writes, commands; on, off; one update at a time, never beside a run (#977); the READMEs and docs say it                                                                                                                                                                      |
| `test_update_windows.py`          | `update` on a Windows PC (ADR 0052, #993), on every system and Windows' CI (`windows_too`): a test key's signature checked by the real `ssh-keygen`, the release's Python installer with no PowerShell, switch back, no `ssh-keygen`, the Linked Device and the lock, a step the system stops                                                            |
| `test_evening_update_windows.py`  | The evening run's update on a Windows PC (ADR 0052, #994), on every system and Windows' CI (`windows_too`): a release a day old installed after the Brief, the next Brief's line in three languages, updates off, a release that needs the family, a skipped one, no console window, a failure that never fails the run, and `doctor`'s last failed step |
| `test_update_skips.py`            | A release that changes nothing the Household uses is skipped (ADR 0051, #960), and everything says so                                                                                                                                                                                                                                                    |
| `test_evening_update.py`          | The evening run's own update (#915): a day's wait, only after a scheduled Brief, no dialog, jobs kept                                                                                                                                                                                                                                                    |
| `test_evening_update_brief.py`    | The next Brief says what the evening's update did (#916): updated or failed, once, in each language                                                                                                                                                                                                                                                      |
| `test_setup_updates.py`           | The setup page's Updates (#917): the switch, the installed version, Update now, how it ended, and `busy` beside a run or another update                                                                                                                                                                                                                  |
| `test_setup_newest_first.py`      | A Source's `setup` step in Terminal updates first when the Source changed since the installed version (ADR 0051, #961), and the new version runs the step                                                                                                                                                                                                |
| `test_setup_page_newest_first.py` | The same on the setup page (#961): `updating-first`, the program started again at the page's address, and what the page says when the update can't be done                                                                                                                                                                                               |
| `test_setup_updates_windows.py`   | The update setting on a Windows PC (#995): the page's switch and Update now, `busy`, `doctor`'s Updates line, `update on` and `off`, a Source added after an update first on the page and in PowerShell, the page's program started again, and no Terminal or Mac in the update's texts                                                                  |

## End-to-end tests: the demo Brief

| File           | What it covers                                                                                                                                                                                          |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_demo.py` | `parent-recap demo` (#1029): the made-up week's whole Brief sent, no Source read, nothing of the Household changed, its own send-only key held in memory and the address confirmed, saved when it isn't |

## End-to-end tests: the Agent Connector

| File                                    | What it covers                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_agent_connector.py`               | `parent-recap agent-connector` through a test MCP client over stdio: `recent_messages` through the AI filter for agents, the manage switch, the filter off, a missing day (#1141); `list_sources` before and after the first evening run, a Source not read with why, no secret, the per-day call count (#1140); `brief` latest and by date, a date without one, the manage switch, the filter off (#1142); `refresh` reads only Gmail, WhatsApp, MyClub and Eepos, never Wilma or eVaka, leaves the state and the Linked Device's store as they were, a Source it can't read said with why, no secret (#1144); every tool's annotations, and a Hosted Household's: ranges and Brief dates past the archive's 30 days say which dates exist (#1152); the tools' descriptions and the server's instructions in the words parents ask with, Finnish ones included, with no preference over other tools and no claim that Wilma stays unread (#1173); a Hosted Household's `list_sources` and instructions name the Sources the hosted version reads and say there is nothing to connect for WhatsApp and Gmail, a local Household's say nothing of it, and `list_sources`' description asks to be called before saying a Source is missing (#1180); a Hosted Household's `refresh` reads Wilma only, at most every 15 minutes (a second one sooner reads nothing and says when the next can), a failed read says why in one line and still counts, another Source named is answered from the archive, a Wilma message it saw still reaches the next evening's Brief, and its `list_sources` marks Wilma alone refreshable (#1175) |
| `test_agent_connector_upcoming.py`      | `upcoming` through the same client: the events, exams, Changed School Hours and Action Items due in the next days per Kid from the archive, as the Week Ahead gathers them, each with its date, Source and ref, one Kid, more days, a Brief never delivered left out (#1143)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `test_agent_connector_school_record.py` | A Hosted Household's `school_record`, a Live Read, with the wilma CLI faked at its process: each Kid's grades and lesson notes of the last 14 days or a span read from Wilma now, one Kid, teachers as placeholders, a sensitive lesson note only counted, nothing kept or logged, a Wilma that can't be read said in one line; not listed locally or for the Demo Household; the saved session continued right after a refresh, without one a sign-in at most every 15 minutes (refresh's counted), the 21st read in 15 minutes, one during the evening run and one beside another refused with when to try again (#1251)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `test_agent_service.py`                 | The hosted Agent Connector's service over HTTP with the household host's fake: exactly `agent-connector` run as the token's Household, its tools and answers and never another's, 401 without a good token, 405 for `GET /mcp`, one JSON-RPC message a request, 429 per Household and server-wide, a call past 30 seconds and a refresh or `school_record` past 90 (#1152, #1175, #1251); its `initialize` with a Hosted Household's instructions (#1173)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `test_agent_oauth.py`                   | The hosted Agent Connector's sign-in as ChatGPT and the parent's browser do it: discovery, its client metadata document, PKCE, the mailed code, consent, token and refresh, then tools that read only that Household; 401s, `iss` in every redirect, the same page for any address, code expiry, tries and mail caps, the connection mail's disconnect link, 429 per connection and per IP, self-registered clients (#1153); the Demo Household's password, only for its address and refused for every other Household (#1155); Claude Code's loopback redirect URI on any port, with host, path and query exact and its code redeemed only with the port it was issued for (#1198); the code page's sign-up line, the same for every address, left out without `SIGNUP_URL` (#1176)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `test_demo_household.py`                | The Demo Household's evening job writes its fixture archive dated from today, reading no Source and sending nothing, and for any today the four tools answer from it: recent messages, upcoming exams and events, a Brief (#1155); its `refresh` reads nothing and says so (#1175)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |

## Adapter tests

| File                             | What it covers                                                                                             |
| -------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `test_desktop.py`                | macOS desktop: `open`, Terminal, `defaults`                                                                |
| `test_dialog.py`                 | The secret dialog: `osascript` on macOS, none elsewhere                                                    |
| `test_jobs.py`                   | macOS jobs: LaunchAgents and `launchctl`                                                                   |
| `test_secrets.py`                | macOS secrets: the Keychain through `/usr/bin/security`                                                    |
| `test_schoolsoft_capture_mac.py` | The SchoolSoft capture tool's Keychain item and evening job: `security`, `launchctl`                       |
| `test_wake.py`                   | macOS wake: `pmset`                                                                                        |
| `test_user_path.py`              | macOS PATH: the marked line in `~/.zprofile`                                                               |
| `test_entries.py`                | macOS entries: app bundles in `~/Applications`                                                             |
| `test_desktop_windows.py`        | Windows desktop: browser, Notepad, PowerShell windows                                                      |
| `test_jobs_windows.py`           | Windows jobs: Task Scheduler tasks                                                                         |
| `test_secrets_windows.py`        | Windows secrets: Credential Manager                                                                        |
| `test_wake_windows.py`           | Windows wake: wake timers and sleep timeouts                                                               |
| `test_user_path_windows.py`      | Windows PATH: the user's Path in the registry                                                              |
| `test_entries_windows.py`        | Windows entries: Start menu shortcuts                                                                      |
| `test_windows_only.py`           | What only Windows checks for the evening run                                                               |
| `test_secrets_linux.py`          | Linux secrets: owner-only files, written for real                                                          |
| `test_user_path_linux.py`        | Linux PATH: links in `~/.local/bin`                                                                        |
| `test_desktop_linux.py`          | Linux desktop: a printed link, the locale's languages                                                      |
| `test_jobs_linux.py`             | Linux jobs: systemd user timers, lingering, their limits                                                   |
| `test_wake_linux.py`             | Linux wake: a server never sleeps, so no wake-up line                                                      |
| `test_household_host_linux.py`   | The household host: sudo, `signup.sudoers`, Bifrost's API                                                  |
| `test_brief_by_hand_windows.py`  | A Brief started by hand on Windows                                                                         |
| `test_setup_page_windows.py`     | The setup page from a fresh install to Finish, on Windows                                                  |
| `test_setup_wilma_windows.py`    | The Wilma sign-in window on Windows                                                                        |
| `test_model_process.py`          | The model's program run for real; a try slept through stopped                                              |
| `test_release_signature.py`      | A release zip's signature through the system's own `ssh-keygen` (Windows' too), with keys made in the test |
| `test_links.py`                  | Links to a folder: symlinks on macOS and Linux, junctions on Windows (#991)                                |

## Script tests

| File                              | What it covers                                                                                                                                                                                                 |
| --------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_install.py`                 | `install.sh`: pinned Python and Node, prebuilt packages only, each by its checksum                                                                                                                             |
| `test_install_ps1.py`             | `install.ps1` stays in step with `install.sh`, and hands over                                                                                                                                                  |
| `test_windows_install.py`         | `app/windows_install.py`, the Windows install's steps once a Python is there: standard library only, runtimes by checksum, its exit code and words, each version in a folder of its own beside the running one |
| `test_one_line_install.py`        | `get.sh`, the line a family pastes                                                                                                                                                                             |
| `test_schoolsoft_capture_line.py` | The SchoolSoft capture's `get.sh` and `remove`, and the tool run without Parent Recap                                                                                                                          |
| `test_codex_install.py`           | `install.sh --codex` installs the skills for Codex                                                                                                                                                             |
| `test_agent_registration.py`      | The Agent Connector added to Codex, Claude Desktop and Claude Code on a Mac and a PC, beside their own servers, and only it removed (#1145)                                                                    |
| `test_release.py`                 | The release zip built from a tag, and its `release.json`: needing the family (#918), the version and parts (#958)                                                                                              |
| `test_version.py`                 | The plugin and the package ship the same version                                                                                                                                                               |
| `test_workflows.py`               | Every GitHub Actions workflow parses, what `tests.yml` and its `ci-install.sh` and `ci-tests.sh` run, and `release.yml`'s signing and verify steps run as written                                              |
| `test_issue_loop.py`              | `issue-loop.sh`'s merge step and its checker                                                                                                                                                                   |
| `test_tests_readme.py`            | This page lists every test file, in short sections                                                                                                                                                             |

## Fixtures

The shared fakes stay in `tests/`, beside the golden files. `conftest.py` has four fixtures, one
per outside edge of the program, each with its fakes in a module of its own:

- `sources` (`fake_sources.py`): each Source's fake at its transport (Gmail's IMAP server, the
  MyClub feed, the wilma CLI, the Linked Device's store and status file, each Eepos school's
  portal, each city's eVaka, Social Schools' sign-in and API, each Konnect parent portal, each calendar link's feed, the Local Files folder), as `sources.fakes[name]`, serving what `sources.tonight[name]` holds to the real
  collector. One is installed for each Source in the
  registry (ADR 0022), so a new Source adds its fake to `FAKES`. A test gives each Message the id
  its Source makes of it, and only the fields its transport carries.
- `model` (`fake_model.py`): every backend's model calls go to the llm package's in-memory
  Backend (ADR 0023), whose `calls` record each prompt, system prompt and budget. The backend is
  otherwise its real adapter, so it finds its program and checks its sign-in; `model.reached` is
  the program it found for each call, or the gateway's host. A failed call is the exception the
  adapter raises. The model says nothing by default, so a test that needs the night's Brief to
  go out has it reply `SAYS_SOMETHING` (#385). The adapters' own tests (`test_llm_*.py`) meet the
  model's program or the gateway's HTTP instead, through `ModelProcess` and `GatewayServer`.
- `outbox` (`fake_outbox.py`): email, through the gateway's relay or Gmail's SMTP server,
  iMessage and the Google Calendar API, recording what goes out, or failing.
- `system` (`fake_system.py`): in-memory secrets, jobs, wake, desktop and secret dialog, as
  `system.secrets`, `.jobs`, `.wake`, `.desktop` and `.dialog`. Only the adapter tests meet these
  services' commands. `system.profile` is the profile the program sees, this system's until a
  test sets `MACOS`, `WINDOWS` or `LINUX`, so a Mac runs the Windows paths too. On Linux it is
  macOS's until a test sets `LINUX`, as the tests of a family's own computer expect, and so is the
  profile of a test without the fixture.

An integration test asks for the one fixture it uses. `harness` composes all four and runs the
real `parent-recap` in-process in a temporary HOME, with "now" pinned: the end-to-end tests use
it, and reach each fixture's fakes by its attributes (`harness.sources`, `.model_calls`, `.sent`,
`.secrets`, `.system`, ...). What has no interface of its own still meets its command through
the harness's one `subprocess.run` fake (`Processes`): the macOS-only features ADR 0020 leaves
out (iMessage, `open` for the Passwords app), the Sources' own programs, and Claude Code's and
Codex's sign-in and plugin commands. A model call never does. `conftest.py` also has `pauses`
(a busy model's pauses, on a fake clock), `clocks` (the computer's awake and wall clocks, which a
sleep moves apart), `golden`, `login_shell`, `windows_programs` (programs found as Windows finds them, on any system),
`credential_manager`, and the builders `msg`, `local_message`, `myclub_event`, `eepos_entry`, `eepos_student`, `evaka_event`,
`evaka_child`, `evaka_thread`, `evaka_sensitive_thread`, `socialschools_child`, `socialschools_post`, `socialschools_event`,
`konnect_child`, `konnect_conversation`, `konnect_news`, `konnect_newsletter` and `konnect_planned`.

## Other fakes and helpers

- `fake_node.py`: Parent Recap's own Node, a fake wilma CLI and Baileys tree in the test's
  `~/ParentRecap`, and `install_fake_baileys`, which puts `fake_baileys/` in a module folder: a
  stand-in Baileys that plays the steps a test gives it (QR codes, open, close, creds and keys)
  and records each call the Linked Device's program makes. That program runs on a real Node,
  Parent Recap's own where it is installed, else one on PATH; CI's runners have one.
- `fake_packages.py`: packages for tests that run the real pip offline.
- `fake_schoolsoft.py`: a fake SchoolSoft on 127.0.0.1 for the SchoolSoft capture tool in
  `tools/schoolsoft-capture/` (#876), which also plays the guardian's browser and BankID, and
  records every request; with in-memory stand-ins for its Keychain item and evening job.
- `fake_household_host.py`: the sign-up service's household host (ADR 0031): users as folders,
  each with its own secrets and jobs, removed with them, Gateway Keys as a dict, and
  `parent-recap` run as a user in-process with that user's HOME, only as `signup.sudoers` allows.
- `goldens.py`: the golden files' check.
- `no_google/`: Google's packages blocked from import. `no_pty/`: the Wilma window's
  pseudo-terminal as a socket pair, where none can be opened (a sandbox).
- `e2e/nights.py` and `e2e/setup_page.py` (`page`, `clock`, `ai`, `health`, `schedule`) are shared
  by their files; `test_setup_back_to_connect.py`'s `back_to_connect` is Finish's way back too,
  and `test_setup_whatsapp.py`'s `phone` (the fake Baileys playing the QR codes and the scan) is
  the browser tests' too.
  The page's server gets the test's clock and timeouts on its `Context`, and socket pairs for a
  listener where no port can be listened on; a test meets it through its HTTP calls, and never
  reaches its private parts or patches its modules.

Config, state and the archive are real files in a temporary HOME; "now" and the timezone are pinned.

## Markers

The layer markers come from the folder and are never written by hand. Three more say which system
a test needs, and skip it elsewhere, so each CI job runs every other test:

- `@pytest.mark.macos` (a whole module: `pytestmark = pytest.mark.macos`): the macOS adapters,
  macOS-only features (the Passwords app), `install.sh`
  and the other shell scripts, permission bits, and what Windows can't do yet (finding programs by
  bare name, shell-script stand-ins, pseudo-terminal windows). A Windows ticket that makes one work
  there drops the mark.
- `@pytest.mark.posix`: what needs macOS or Linux, such as the Linux adapters run for real
  (permission bits, links) and `install.sh` on a Linux server; skipped on Windows.
- `@pytest.mark.windows`: the Windows adapters and Windows' own layout. The Credential Manager and
  Task Scheduler tests use the real ones, under a test name of their own, and delete what they
  made.
- `@pytest.mark.windows_too`: an end-to-end test that runs on every system, which Windows' CI
  runs too, such as the update's on a PC (`test_update_windows.py`).

`browser` marks the tests that drive the setup page in a real browser; CI's macOS job runs them in
a step of their own, after Chromium is installed. They are the page script's tests: no test reads
`page.js`, and what the page does on Windows is tested by changing the `system` the Mac's server
sends the page (`as_on` in `test_setup_page_browser.py`).

CI runs the suite on macOS, on Linux all but the browser tests, and on Windows the unit,
integration and adapter layers and the end-to-end tests marked `windows` or `windows_too`. `install.ps1` and the
`windows_install.py` it hands over to run for real in CI's windows-install job, and `install.sh` on Linux in its linux-install job.

## Golden files

The Brief's text, HTML, `.ics` and the model's prompts are compared against `golden/`.
When a change to the Brief or the prompt is intended, regenerate the goldens and review the diff:

```bash
python -m pytest --update-goldens               # every golden
python -m pytest --update-goldens=normal_night  # one night's: normal_night.*
python -m pytest --update-goldens='*.ics'       # a glob
git diff tests/golden
```

The pattern is a glob, or a name up to a dot. Only goldens that match and changed are rewritten,
each with one line at the end of the run saying how many lines it gained and lost; the rest are
still compared. Write the pattern with `=`: `--update-goldens tests/e2e` is refused.

The `archive_*` goldens render archives checked in as an earlier version wrote them
(`unit/data/archive-*.raw.json`), so an old archive still loads and renders as it did. Regenerate
them only for a change meant to make every Brief look different, never for a change to how the
archive is read; when the archive's shape changes, check in an archive of the new shape beside them.

## Brief quality eval

The goldens only show that the Brief looks the same. Whether the model got the facts right is
scored by the eval, which calls the real model on each synthetic night in
`src/family_brief/eval/cases/`. It is not part of the suite (real calls, quota, non-determinism).
Run it once per release, on the commit you're about to tag. PRs don't need it (the issue loop's
sandbox can't reach the model anyway), but you can run it before and after a risky prompt change:

```bash
python -m family_brief.eval --backend claude,codex --repeat 2   # or one backend with --model ...
```

It scores Briefs in every reviewed language (English, Chinese and Finnish), one scorecard each
(`--language en`, `zh` or `fi` for one). Each run is saved under `~/ParentRecap/eval/` and
compared with the previous one of the same language (runs saved before Briefs had a language count
as `zh`); the spread column shows run-to-run noise. `--cases DIR` scores a private folder instead;
the case format is described in `src/family_brief/eval/cases.py`.

Keywords in `expect` need Chinese, English and Finnish alternatives; give the Finnish as stems
(`lupalap`, `retk`), since a Finnish Brief inflects them. A keyword matches anywhere in the text,
so check that a short stem can't hide in another word: `kuva` (photo) also matches `jatkuvat`
(continue). Start it with a space (`" kuva"`) to match only at a word's start. A `notices` rule
with `languages: [en, zh]` is checked only on Briefs in those languages, such as Finnish words an
English or Chinese Brief must translate. A rule with `where: digest` checks the Digest's lines,
which sit under no Kid, and `where: anywhere` the notices, action items and Digest together: a
line the parents must never read, such as one saying there is nothing new, goes there. A rule
with `cites: [w-1]` matches only a notice or action item whose refs include one of those message
ids, so a case can ask that the Brief points back to the message that told it; a Digest line
cites nothing and never meets such a rule.

## Eval: trying another model

Before switching the model, or the provider, check that the Brief stays as good, Finnish
especially. Score the backend's own model and the candidate in one run:

```bash
python -m family_brief.eval --backend claude --model default,claude-haiku-5-5 --language fi --repeat 3
```

`--model` takes a comma-separated list; `default` is the model the backend picks itself, the one
Parent Recap uses today. Every case runs on each model in turn, and each language gets one
scorecard with a column per model. With `--repeat`, each cell shows the score and, in brackets, the
spread across runs. A quality score worse than every run of the first model is marked ↓. Each
model's run is also saved on its own, so a later single-model run compares with it.

How to read it:

- **Quality:** a model is good enough when its scores stay within the spread of the current
  default: no ↓, and no case that is clean in every run of the default slips on the candidate
  (Clean runs per case, then What slipped says why). Run at least `--repeat 3`: with fewer runs
  the spread is too narrow to tell noise from a real slip.
- **`placeholders_left`:** texts in the Brief that still show a placeholder (`⟦N1⟧`), plus
  placeholders the model changed beyond repair, which the Brief gives as their kind's words
  ("someone", "a link") where the night's text had the real name or link. A smaller model tends
  to change them more often. It should stay at 0.
- **Cost:** input, cache-write, cached-input and output tokens per night, turned into dollars per
  night and per month (30 nights) from `src/family_brief/eval/prices.yaml`, the Anthropic API's
  prices on the date it gives. A subscription bills none of it; this is what the maintainers' key
  would pay (#186). A night is priced as the model the claude CLI says answered, so `default` gets
  a price too. Codex reports no tokens, and a model missing from the table has no price: the card
  says which. Update the table, and its date, before comparing a model it doesn't list.

## Eval: masking the Kids' names too

The AI filter's `mask_kids` switch, on by default since #300, sends each Kid's names, aliases and
their case forms as Kid A, Kid B too (#268), and the eval does the same. To see what it costs a
backend or language, score it without the switch and then with it, so the second run compares
with the first:

```bash
python -m family_brief.eval --backend claude,codex --repeat 2 --no-mask-kids
python -m family_brief.eval --backend claude,codex --repeat 2
```

The card of a run with it says `Kids as Kid A, Kid B`. Watch `kid_ok` and `cases_clean`
especially, and the cases with a Kid's alias or genitive. ADR 0013 records why it is on.
