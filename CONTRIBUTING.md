# Contributing

## Outside contributors

Fixes and ideas are welcome from anyone.

1. For anything bigger than a typo, [open an issue](https://github.com/kinlace/parent-recap/issues) first and say what you want to change, so we can agree on the approach before you write code.
2. Fork `kinlace/parent-recap` on GitHub, clone your fork and create a branch from `main`.
3. Make the change with its tests, and run the tests (see [`app/tests/README.md`](app/tests/README.md)).
4. Push the branch to your fork and open a PR against `main` of `kinlace/parent-recap`. Fill in the PR template, including the `What changes for families:` line.

A maintainer reviews and merges it once CI is green. Security problems go through [SECURITY.md](SECURITY.md), not a public issue or PR.

## Setup

1. Clone the repo (or your fork) and run `gh auth login` (issues and PRs go through the `gh` CLI).
2. Open the folder in Claude Code or Codex. The dev-workflow skills (`/implement`, `/tdd`, `/grill-with-docs`, ...) load automatically from `.agents/skills/`; nothing to install.
3. Build the test environment and run the tests, before and after changing code (in the `app/` folder):

   ```bash
   ../scripts/ci-install.sh   # in an isolated env, as CI installs: pip, the pinned packages, the program
   python -m pytest
   ```

   The tests compare the Brief and the prompt word for word against `app/tests/golden/`; [`app/tests/README.md`](app/tests/README.md) says how to update them on purpose.

## How work flows

Work is issue-driven ([GitHub Issues](https://github.com/kinlace/parent-recap/issues)).

- **Pick up a ticket**: open issues labelled `ready-for-agent`, not blocked and unassigned. Start with `/implement #N` and open a PR to `main`.
- **New idea**: start at `/grill-with-docs`.
- **Bug**: `/triage` to file it, or `/diagnosing-bugs` to dig in.

Unsure what comes next? Ask `/ask-matt`; it knows the whole flow and stays current with the skills.

To work through issues labelled `ready-for-agent` unattended, one PR at a time, use `scripts/issue-loop.sh` (macOS, Claude Code). What it needs and how to run it are at the top of that file; try `scripts/issue-loop.sh --dry-run` first.

## Outside the repository

- The Google app file shared with pilot families is not in the repository or the package: the Parent Recap team sends it separately to pilot families who want Google Calendar mode, and `/parent-recap:manage` saves it to `~/.family/calendar_credentials.json`.
- The homepage at [parentrecap.com](https://parentrecap.com) lives in [kinlace/parent-recap-site](https://github.com/kinlace/parent-recap-site), which deploys it and holds the domain's DNS script. It links to the README for installing and privacy, so keep the README's `#install`, `#privacy` and `#what-the-ai-sees` headings or update its links. Every Brief from a family's own computer links `#change-settings` in the README of its language on `stable` (`settings_help` in `app/src/family_brief/brief_text.py`), so keep that anchor in all three READMEs. A Chinese Brief from a family's own computer also links the site's video of changing Parent Recap by asking one's AI, `/ask-your-ai/zh/` with `utm_source=brief` (`video_help` in the same file), so keep that page; add a language there when its video page exists.

## Conventions

- Conventional commits: `type: concise description` (`feat:`, `fix:`, `refactor:`, `docs:`, `test:`, `chore:`, `ci:`).
- `README.fi.md` and `README.zh-CN.md` translate the README for Finnish and Chinese families: change them together with it. The demo video is in English and Chinese, so the Finnish README links to the English one.
- Formatting: Prettier 3.9.6 with its defaults (`.prettierrc`) formats every file in its languages; Python is outside its scope. The shared Claude Code hook in `.claude/settings.json` runs it from the repo root on each file Claude Code edits, so `.prettierignore` applies whatever the shell's current directory is (Claude Code asks once to trust the project hook). CI's `format` job runs `npx prettier@3.9.6 --check .`; to fix a file by hand, `npx prettier@3.9.6 --write <file>` from the repo root. `.prettierignore` keeps out the golden files, which the tests compare byte for byte, and the vendored skills. The one-time format commit is in `.git-blame-ignore-revs`; run `git config blame.ignoreRevsFile .git-blame-ignore-revs` once so `git blame` skips it.
- Tests and golden regeneration: see [`app/tests/README.md`](app/tests/README.md).
- Coverage, as CI's macOS job reports it (lines and branches per module, no threshold): from `app/`, `python -m pytest --cov --cov-report=term`.

## Reviews

Maintainers' own PRs don't wait for a review. Once CI is green, the author **rebases and merges** it, so `main` keeps moving fast. CI and the tests are the safety net; quality gets a proper check at each milestone. If something needs the other person's eyes, ask them directly (add them as Reviewer or bring it up in a call). `main`'s ruleset asks for no review, only that the `test`, `gitleaks` and `format` checks pass before a merge.

**Urgent hotfix.** Repository admins may bypass the ruleset, but only when merging a PR: `gh pr merge N --rebase --admin` merges before the PR's CI finishes. It doesn't skip the server's gate: `sudo admin deploy` still deploys an unreleased commit only once its `test` check passed (`--anyway` skips only the evening-run and status checks, see `ops/gateway/README.md`). A merged PR whose code matches its tested head (the head was rebased onto the current `main` before merging, and its `test` passed) deploys at once, without waiting for `test` to run again on `main`; otherwise the deploy waits for that run. Use it only for a small fix that can't wait, such as wrong text on the sign-up page; anything else waits for CI. If `main`'s CI then fails, fix it at once. Tell the other maintainer when you used it.

**Keeping each other informed:** the first line of every PR description is `What changes for families:` plus one plain sentence, or `nothing` (the PR template prompts for it). Before a release, whoever releases collects these sentences into [`CHANGELOG.md`](CHANGELOG.md), so all changes can be read in one go, and runs the [Brief quality eval](app/tests/README.md#brief-quality-eval) on the commit to tag. A metric worse than the previous release's run by more than its spread holds the release until it's understood. It also rereads the [Commercial Terms](https://www.anthropic.com/legal/commercial-terms), section B, to check that Anthropic still may not train on Customer Content: SECURITY.md and the setup page tell Households on the gateway that it may not, and SECURITY.md quotes the clause as of the terms effective 2025-06-17. If it changed, fix both before the release.

## Releasing

Add the release's `What changes for families:` lines to `CHANGELOG.md` (an `## Unreleased` section there becomes the release's own) and bump the version in `.claude-plugin/plugin.json` and `app/pyproject.toml` on `main` and run `uv lock` in `app/` so `app/uv.lock` carries the new version too, raise the value in `release.json` if the release needs the family at the computer ("A release that needs the family" below), then, as the last change before the commit, run `python3 scripts/release.py --parts` ("What a release changed" below). Then tag that commit and push the tag:

```bash
git tag v0.4.0 && git push origin v0.4.0
```

The tag push runs `.github/workflows/release.yml` (see [ADR 0002](docs/adr/0002-tags-are-releases-main-may-be-unstable.md)): the tests on macOS, then `scripts/release.py` builds `parent-recap-0.4.0.zip`, which is signed (below) and attached with its signature to a GitHub Release, then the `stable` branch moves to the tag if it is the highest version so far. Never push `stable` by hand. PRs and `main` run the same macOS tests, except a change that only touches docs no test reads (`docs/adr/`, `docs/agents/`, `CONTEXT.md`, `CONTRIBUTING.md`, `CLAUDE.md`, `SECURITY.md`, `THIRD_PARTY_NOTICES.md`), which skips them; every push and PR also runs a gitleaks secret scan (`.github/workflows/secret-scan.yml`) that fails on any finding. The next morning the hosted server deploys the release `stable` points at by itself, checks it, switches back if a check fails, and mails the maintainers how it went (ADR 0045, `ops/gateway/README.md` "The morning's automatic deploy").

**A release that needs the snapshot to switch back.** A release must not leave a Household's data unreadable to the release before it (ADR 0036). One that has to, such as one that changes a stored file's format, carries this line in its section of `CHANGELOG.md`, under its `## X.Y.Z` heading:

```markdown
<!-- switching back needs the snapshot -->
```

It is an HTML comment, so families reading the changelog don't see it. The server then doesn't deploy that release by itself, since its automatic switch-back can't restore data: it mails the maintainers that the release waits, and a maintainer deploys it with `sudo admin deploy vX.Y.Z` while able to switch back with `sudo admin rollback --restore`.

**A release that needs the family.** A family's computer installs each release in the background, with nobody at it (ADR 0047). A release that can't be installed that way says so in `release.json` at the root, which ships in the zip, so the signature covers it. A release must raise the value to itself when installing it over an older version:

- asks for the Mac password, a new permission or a QR scan, or shows any other dialog, or
- changes the config or the state in a way the version before can't read, so that switching back wouldn't be safe. Until #549 settles how configs migrate, every such release raises the value.

To raise it, set `background_from` to the release's own version, the lowest version that can take it in the background, and `asks` to one sentence in each of `en`, `fi` and `zh` on what the family will be asked, in the same commit as the version bump:

```json
{
  "background_from": "0.4.0",
  "asks": {
    "en": "macOS asks for your Mac password once, to move the Mac's wake-up.",
    "fi": "macOS kysyy Macin salasanaa kerran, jotta Macin herätys voidaan siirtää.",
    "zh": "macOS 会问一次 Mac 密码，用来调整 Mac 的唤醒时间。"
  }
}
```

A Household on a version below `background_from` is never updated in the background: its Brief says once that the update is waiting and what it asks, the setup page shows the same with Update now, and the install then runs with its dialogs. A release that needs nothing leaves the file as it is, which carries the value forward: a Household several releases behind reads only the newest release's file, so the value may never be lowered or dropped, and `scripts/release.py` refuses to build a tag that does either, or whose file the program couldn't read. When a release raises a value that an earlier release set, its `asks` should still cover what that earlier release asks, as a Household from before both gets both. With no release that needed the family, `background_from` and `asks` are `null`.

**What a release changed.** `release.json` also says the release's `version` and its `parts`: for the core and for each Source with a folder of its own (`app/src/family_brief/sources/<group>/<name>/`), the last version that changed it (ADR 0051). Never write them by hand: `python3 scripts/release.py --parts` writes both from the version in `.claude-plugin/plugin.json` and the paths changed since the release before, committed or not, and running it again changes nothing. A path in a Source's folder is that Source's; the short list `COUNTS_FOR_NOTHING` in `scripts/release.py` (the documents, the tests, the workflows, `CHANGELOG.md`, `release.json`) and the lines that hold the version are no part's; every other path is the core's. A hotfix on a release branch is compared with the tag it comes from. The build works the parts out again and refuses a tag whose file says otherwise; a change made after running the script needs it run again.

**The signature.** Before anything is published, the workflow's `sign` job signs the zip with `ssh-keygen -Y sign` under the namespace `release@parentrecap.com` (ADR 0047), and the release gets the signature beside the zip as `parent-recap-0.4.0.zip.sig`. The key is the secret `RELEASE_SIGNING_KEY` of the environment `release-signing`, which only `v*` tags may use; only the signing step is given it. The `publish` job then builds the zip again and checks the signature against the workflow's public key in `app/src/family_brief/release_signers`; when the secret is missing or the signature doesn't verify, the release stops before it is published and before `stable` moves. A family's computer accepts a zip signed by either key in that file: `workflow`, the workflow's key, or `backup`, an Ed25519 key a maintainer holds outside GitHub.

**Signing with the backup key by hand.** When the workflow's key is lost (GitHub never shows a secret again) or leaked, replace it: make a new key without a passphrase (the workflow can't type one) with `ssh-keygen -t ed25519 -N "" -C "" -f release-workflow-key`, put `release-workflow-key.pub`'s key on the `workflow` line of `app/src/family_brief/release_signers` and in `WORKFLOW_KEY` in `app/tests/adapters/test_release_signature.py` in a PR, store the private key with `gh secret set RELEASE_SIGNING_KEY --env release-signing < release-workflow-key`, and delete the key file. Installed programs still trust only the old keys, so the next release has to carry the backup's signature: once its workflow published it, sign the zip by hand and replace the signature (`ssh-keygen` is on every Mac):

```bash
gh release download v0.4.0 -p parent-recap-0.4.0.zip
ssh-keygen -Y sign -f <the backup key> -n release@parentrecap.com parent-recap-0.4.0.zip
ssh-keygen -Y verify -f app/src/family_brief/release_signers -I backup -n release@parentrecap.com \
  -s parent-recap-0.4.0.zip.sig < parent-recap-0.4.0.zip
gh release upload v0.4.0 parent-recap-0.4.0.zip.sig --clobber
```

This step is not optional: until it is done, no installed program can take that release or any after it. Do it the day the release is out: a family's computer takes a release only once it is a day old, and one that reads the workflow's signature before the replacement fails to verify it and tries again the next evening. Programs from that release on trust the new workflow key. Never keep the backup key in GitHub or on a shared machine.

The zip is built from the tag with `git archive`, so local edits never get in. `.gitattributes` export-ignore rules keep developer-only files out, and the script refuses to build if the versions disagree or if a venv, cache or `.env` was committed. To build the same zip locally: `python3 scripts/release.py v0.4.0`.

## Pinned packages

`install.sh`, `install.ps1` and CI (`scripts/ci-install.sh`) install only prebuilt packages (wheels), at the versions in `app/constraints.txt`, so every family gets what CI tested and no install compiles anything. The file pins every package, pip and the build system's setuptools included, with the SHA-256 checksums of all its wheels on PyPI, and the installs run pip with `--require-hashes`: a package file that doesn't match its checksum, or a package the file doesn't pin, stops the install before anything is installed. pip first, at its pinned version; then the packages `app/requirements.py` names (the build system and the dependencies in `app/pyproject.toml`, and the extras asked for); then the program itself from its own folder, which pip can't check by checksum, with `--no-deps --no-build-isolation`, so it brings in nothing. The file also pins the `google` extra (Google's packages, and `cryptography` with them), which the installs add only when the config's calendar mode is google. CI's `scripts/check_wheels.py` fails if a pinned package has no wheel for Apple Silicon or Intel Macs on Python 3.11 to 3.14.

To move the pins (a new dependency, or newer versions), regenerate the file from a fresh environment that passes the tests, from `app/`:

```bash
python3 -m venv "$TMPDIR/pins"
"$TMPDIR/pins/bin/pip" install --upgrade pip setuptools
"$TMPDIR/pins/bin/pip" install --only-binary :all: -e '.[test,google]' 'cryptography<49'
"$TMPDIR/pins/bin/python" -m pytest
"$TMPDIR/pins/bin/pip" freeze --all --exclude-editable > "$TMPDIR/pins.txt"
echo 'colorama==0.4.6' >> "$TMPDIR/pins.txt"   # Windows only, so a Mac's freeze leaves it out
python3 ../scripts/pin_hashes.py "$TMPDIR/pins.txt"   # rewrites everything below the comments in constraints.txt
python3 ../scripts/check_wheels.py
```

`scripts/pin_hashes.py` takes each version's checksums from PyPI's JSON API, every wheel's, so the same file serves every Mac, Linux server and Windows PC. Review the diff before committing: a changed checksum on a version that didn't move needs explaining before it goes in.

The `colorama` line is there because pytest needs colorama on Windows and nowhere else, so the freeze taken on a Mac doesn't list it, and with `--require-hashes` CI's `windows` job stops at a package the file doesn't pin. Add a line the same way for any other package only Windows installs; that job fails naming it.

`cryptography<49` stays while Intel Macs are supported: 49 and later have no Intel wheel. Drop it there and in the file's comment once they aren't.

## Pinned Python

`install.sh` downloads its own Python, a python-build-standalone `install_only` build, and builds the venv on it (ADR 0011). To move it to a newer Python or build, take one [release](https://github.com/astral-sh/python-build-standalone/releases) and change the six lines under `Parent Recap's own Python` in `install.sh`: `PYTHON_VERSION` and `PYTHON_BUILD` (the release's date tag), then `PYTHON_SHA256_AARCH64` and `PYTHON_SHA256_X86_64`, the checksums of the two `cpython-<version>+<build>-<arch>-apple-darwin-install_only.tar.gz` files, and `PYTHON_SHA256_LINUX_AARCH64` and `PYTHON_SHA256_LINUX_X86_64`, those of the two `-unknown-linux-gnu-` ones the hosted version's server installs (ADR 0029), from the release's `SHA256SUMS`:

```bash
curl -fsSL https://releases.astral.sh/github/python-build-standalone/releases/download/<build>/SHA256SUMS \
  | grep -E 'cpython-<version>\+<build>-(aarch64|x86_64)-(apple-darwin|unknown-linux-gnu)-install_only\.tar\.gz$'
```

That's Astral's mirror of the release, which uv downloads from: both installs try it first and then GitHub's `https://github.com/astral-sh/python-build-standalone/releases/download/<build>/`, which serves the same files (#843), so only the checksums decide what gets installed.

The Windows install pins the same Python twice: in `install.ps1`, which downloads it before any Python is there, and in `app/windows_install.py`, the installer `install.ps1` hands over to, which downloads it itself when the Python it runs on isn't the release's (as an update's may be). Change `$PythonVersion` and `$PythonBuild` in `install.ps1`, and `PYTHON_VERSION` and `PYTHON_BUILD` in `app/windows_install.py`, and in both `$PythonSha256` and `PYTHON_SHA256` to the checksum of `cpython-<version>+<build>-x86_64-pc-windows-msvc-install_only.tar.gz` from the same `SHA256SUMS`. CI's windows-install and linux-install jobs check the pinned checksums against the published lists and prints the published line when one doesn't match; `tests/scripts/test_install_ps1.py` checks the three files pin the same versions, and the two Windows ones the same checksum.

A new minor Python also goes into `PYTHONS` in `scripts/check_wheels.py`. Each version goes into its own folder.

## Pinned Node

`install.sh` also downloads its own Node, which the wilma CLI runs on (ADR 0011). To move it to a newer Node, take an LTS [release](https://nodejs.org/en/about/previous-releases) and change the five lines under `Parent Recap's own Node` in `install.sh`: `NODE_VERSION`, then `NODE_SHA256_ARM64` and `NODE_SHA256_X64`, the checksums of the two `node-v<version>-darwin-<arch>.tar.xz` files, and `NODE_SHA256_LINUX_ARM64` and `NODE_SHA256_LINUX_X64`, those of the two `node-v<version>-linux-<arch>.tar.xz` ones, from the release's `SHASUMS256.txt`:

```bash
curl -fsSL https://nodejs.org/dist/v<version>/SHASUMS256.txt | grep -E '(darwin|linux)-(arm64|x64)\.tar\.xz$'
```

The Windows install's Node is pinned in `app/windows_install.py`, the installer `install.ps1` hands over to, which downloads it: change `NODE_VERSION` there too, and `NODE_SHA256` to the checksum of `node-v<version>-win-x64.zip` from the same `SHASUMS256.txt`.

The wilma CLI already installed keeps working on a new Node: the next install replaces the old one.

If the new Node needs a newer macOS than 13.5 (see its release's supported platforms), raise the minimum in `refuse_old_macos` in both `install.sh` and `get.sh`, and under "What you need" in the README.

## Pinned Baileys

The Linked Device runs on Baileys (ADR 0025), whose whole npm tree is pinned in `app/src/family_brief/baileys/`: `package.json` names the Baileys version, and `package-lock.json` pins every package with its integrity hash. The installers install exactly that tree with `npm ci`. To move Baileys, change its version in `package.json` and `BAILEYS_VERSION` in `family_brief/baileys_install.py`, then rebuild the lockfile in that folder with the pinned Node's npm and review its diff:

```bash
npm install --package-lock-only --ignore-scripts
```

The next install of each family replaces the tree, since its lockfile no longer matches.

The Linked Device's own program, `linked_device.mjs` in the same folder, is tested on a fake Baileys (`app/tests/fake_baileys/`), not the real one. So read the new version's changelog for what the program uses (`makeWASocket`'s options, `connection.update`, `creds.update`, `messages.upsert`, `messaging-history.set`, `groups.update`, `groupFetchAllParticipating`, `groupMetadata`, the shape of a message (`key`, `pushName`, `messageTimestamp`) and the `normalizeMessageContent` and `getContentType` that read its content, the auth state's `BufferJSON`, `initAuthCreds` and `proto`), and change the fake with the program when it moves.

## Pinned wilma CLI

Wilma is read through the wilma CLI (ADR 0008), whose whole npm tree is pinned the same way in `app/src/family_brief/wilma_cli/`: `package.json` names the CLI's version, and `package-lock.json` pins every package with its integrity hash. Setup and the installers install exactly that tree with `npm ci --ignore-scripts`. To move the CLI to a newer version, change the pin, `WILMA_CLI_VERSION` in `family_brief/setup_wilma.py` and the same version in that `package.json`, then make the lockfile again in that folder with the pinned Node's npm and review its diff:

```bash
npm install --package-lock-only --ignore-scripts
```

No package's install script runs, so one that needs its script wouldn't work: `tests/unit/test_wilma_pin.py` fails when the new tree has a package with `hasInstallScript`, as it does when the lockfile's CLI isn't the pinned version, or a package has no integrity hash or comes from another host than `registry.npmjs.org`. Then install the tree once in a scratch folder (`npm ci --ignore-scripts` beside copies of the two files) and run `node node_modules/@wilm-ai/wilma-cli/dist/index.js --version`.

The next install of each family that connected Wilma replaces its CLI with the new tree. The profile setup writes isn't a documented format, so `tests/e2e/test_setup_wilma.py` checks it against the pinned version's way of reading it: read the new version's changelog for its config and for `kids list`, `config secrets` and `accounts remove`, and change the fake CLI with it.

## Three kinds of skills

- `skills/` is the product: the `setup` and `manage` skills users install. Edit these freely.
- `agent-skills/parent-recap/` is a short skill for personal agents such as OpenClaw, published on [ClawHub](https://clawhub.ai) (ClawHub licenses published skills MIT-0). It tells an agent helping a parent what Parent Recap does and how to install it, so the agent suggests it instead of asking for passwords. Its facts come from the README and SECURITY.md, like parentrecap.com's `llms.txt`: when Install, Sources or Privacy change, change both and republish it with `clawhub skill publish agent-skills/parent-recap --owner kinlace --version <next>`.
- `.agents/skills/` (linked from `.claude/skills/`) holds Matt Pocock's skills, vendored from [mattpocock/skills](https://github.com/mattpocock/skills) and pinned in `skills-lock.json` (each skill's `computedHash` is its version; upstream has no version numbers). **Never edit them.** To steer a single run, add the instruction to the slash command's arguments, e.g. `/implement #12 — show each test failing before the fix`.

## Updating the vendored skills

Update the global and project copies together:

```bash
npx skills update -g   # your global copies, if you keep them
npx skills update -p   # the repo's copies and skills-lock.json
```

A routine update is just a PR with the diff. If an update changes the workflow (a skill renamed or removed, the flow changes, docs need to follow), open an issue first.

**Global copies win.** A personal skill in `~/.claude/skills/` takes priority over the project copy with the same name, so if you keep global copies, keep them in sync. Drift check (prints nothing when in sync):

```bash
bash -c 'for s in $(jq -r ".skills | keys[]" skills-lock.json); do [ -e ~/.claude/skills/$s ] && diff -rq ~/.claude/skills/$s/ .agents/skills/$s/; done'
```
