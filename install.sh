#!/bin/bash
# Install or update Parent Recap into ~/ParentRecap, on a Mac or, for the hosted version
# (ADR 0029), on a Linux server, where ops/gateway/gateway-setup.sh runs it as root into the one
# copy every Hosted Household runs (ADR 0035).
# Each install goes into a folder of its own in ~/ParentRecap/versions, beside the running
# version, which keeps running until it finished; then ~/ParentRecap/app, the one path the jobs
# and entries start the program from, is switched to it, and the version before is kept to
# switch back to (`parent-recap switch-back`, ADR 0047; family_brief/versions.py).
# Safe to re-run: never touches the config, tokens or Keychain. It only adds what it creates to
# setup's record (~/.family/install-record.json), so `parent-recap uninstall` can remove it.
set -euo pipefail

PLUGIN_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="${PARENT_RECAP_HOME:-$HOME/ParentRecap}"
APP="$TARGET/app"
VERSIONS="$TARGET/versions"

# ── Old install check
# An install from before ADR 0010 lives in ~/FamilyBrief and runs the jobs com.family.brief and
# com.family.weekend-events. There is no migration: the version that made it uninstalls it. A
# ~/FamilyBrief that only holds a kept archive of past Briefs is not an install.
# Kept in sync with get.sh: that one runs before anything is downloaded, this one when a
# release zip's install.sh runs alone.
refuse_old_install() {
  local old=no label plist
  [ ! -d "$HOME/FamilyBrief/app" ] || old=yes
  for label in com.family.brief com.family.weekend-events; do
    plist="$HOME/Library/LaunchAgents/$label.plist"
    if [ -f "$plist" ] && grep -q family_brief "$plist"; then old=yes; fi
  done
  [ "$old" = yes ] || return 0
  echo "❌ An older Parent Recap is installed (its folder is ~/FamilyBrief). Nothing was changed."
  echo "   Uninstall it with its own version first, then paste the install line again:"
  echo "     ~/FamilyBrief/app/.venv/bin/family-brief uninstall"
  exit 1
}

# ── macOS version check
# The pinned Node below needs macOS 13.5 or newer: on an older one the install would fail halfway
# with an error a family can't act on (#571). A version sw_vers can't tell lets the install go on.
# Kept in sync with get.sh, which checks before it downloads the release, and with the README.
refuse_old_macos() {
  local version major minor
  version=$(sw_vers -productVersion 2>/dev/null) || return 0
  IFS=. read -r major minor _ <<<"$version"
  [[ "$major" =~ ^[0-9]+$ ]] || return 0
  minor=${minor:-0}
  [[ "$minor" =~ ^[0-9]+$ ]] || return 0
  if ((major > 13 || (major == 13 && minor >= 5))); then return 0; fi
  echo "❌ Parent Recap needs macOS 13.5 (Ventura) or newer; this Mac has macOS $version. Nothing was changed."
  echo "   Update macOS, or install Parent Recap on another computer."
  echo "   Parent Recap vaatii macOS 13.5:n (Ventura) tai uudemman; tässä Macissa on macOS $version."
  echo "   Päivitä macOS tai asenna Parent Recap toiselle tietokoneelle."
  echo "   Parent Recap 需要 macOS 13.5 (Ventura) 或更新版本，这台 Mac 是 macOS ${version}。"
  echo "   请升级 macOS，或在另一台电脑上安装 Parent Recap。"
  exit 1
}

# ── Parent Recap's own Python (ADR 0011)
# A pinned python-build-standalone build, so no `brew upgrade` or `uv python upgrade` can move the
# Python the scheduled job runs on, or break the venv. To bump it, see CONTRIBUTING.md.
PYTHON_VERSION=3.13.16
PYTHON_BUILD=20261003
PYTHON_SHA256_AARCH64=d8975d7df4f08f7b1c7aafcdfacbddcec3d366415f2c1a72b2466b6850815933
PYTHON_SHA256_X86_64=8e9cb087305bfb8969f68a905f79f41469d4aa5220c1aa71ada7fc9953bdba0f
PYTHON_SHA256_LINUX_AARCH64=6477121f22904963a066ac8ff89983baae781510815590e894daa3c11ce86652
PYTHON_SHA256_LINUX_X86_64=0a0272910b10417c659a9312fb3f2d7a6d774da7bd510999be7a3ba83273dc1f
# Where the builds are, tried in turn: Astral's mirror, which uv downloads from, then the project's
# GitHub releases, which once answered every download with 504 for hours (#843). Both serve the
# same files, and the checksums above decide what is used.
PYTHON_RELEASES=(
  https://releases.astral.sh/github/python-build-standalone/releases/download
  https://github.com/astral-sh/python-build-standalone/releases/download
)
# Each pinned version gets its own folder: macOS is assumed not to keep the permission for a
# binary replaced at the same path (#168).
RUNTIMES="$TARGET/runtime"
RUNTIME="$RUNTIMES/python-$PYTHON_VERSION-$PYTHON_BUILD"
PY="$RUNTIME/bin/python3"

# ── Parent Recap's own Node (ADR 0011)
# A nodejs.org LTS release, which the wilma CLI runs on (own_node.py), so a family needs no Node,
# and no Homebrew, for Wilma. To bump it, see CONTRIBUTING.md.
NODE_VERSION=24.21.0
NODE_SHA256_ARM64=6239d4cf92d864487ec8cd3615038f7b67e7f58b77b21cd2f09ea9fbd68065fe
NODE_SHA256_X64=0ae5a24c24bb7d015cd816c5036b3f90f2945aa872fcf54e58da054753b3a299
NODE_SHA256_LINUX_ARM64=6ad1325edbdb5649c379b75a237147a666c95d4f9ae8d340fef2d1575d289ad2
NODE_SHA256_LINUX_X64=fd8e59d5a511510f6a298afb548f18c7d2b1be404d8b4a27d94fbe49f56cb2d6
NODE_RELEASES=https://nodejs.org/dist
NODE_RUNTIME="$RUNTIMES/node-v$NODE_VERSION"
NODE="$NODE_RUNTIME/bin/node"

# The system and its chip, as the builds name them. On a Mac `uname -m` says x86_64 in a Rosetta
# terminal; sysctl says 1 on any Apple Silicon Mac.
case "$(uname)" in
  Darwin)
    OS=macos COMPUTER=Mac
    if [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ]; then ARCH=aarch64; else ARCH=x86_64; fi
    ;;
  Linux)
    OS=linux COMPUTER=server
    case "$(uname -m)" in
      aarch64 | arm64) ARCH=aarch64 ;;
      x86_64 | amd64) ARCH=x86_64 ;;
      *) echo "❌ Parent Recap runs on Linux on aarch64 or x86_64, not on $(uname -m). Nothing was changed."; exit 1 ;;
    esac
    ;;
  *) echo "❌ Only macOS and Linux are supported for now"; exit 1 ;;
esac

# A numbered line before each step that can take long, so a first install's minutes of downloads,
# pip and npm don't look like a hang (#1001). Every install says all four, also when a step has
# nothing to do: a count of steps, as pip and npm give no total to make a percentage of.
STEPS=4
step() {
  echo "[$1/$STEPS] $2"
}

runtime_failed() {
  echo "❌ $1 Nothing was changed."
  echo "   Run the install again. If it fails again, tell the Parent Recap team."
  exit 1
}

# The SHA-256 of the file $1: with sha256sum, which every Linux has, else macOS's shasum.
sha256() {
  if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1
}

# Downloads the pinned $1 (Python or Node) from the first of the URLs $4... that serves it, checks
# it against the checksum $2, and unpacks it into $tmp/$1, where $3 must then be.
fetch_runtime() {
  local what=$1 sha=$2 program=$3
  shift 3
  local tarball url got=no
  tarball="$tmp/$(basename "$1")"
  for url in "$@"; do
    if curl -fsSL --retry 2 -o "$tarball" "$url" 2>/dev/null; then got=yes; break; fi
  done
  [ "$got" = yes ] ||
    runtime_failed "Parent Recap couldn't download its $what (is this $COMPUTER online?)."
  [ "$(sha256 "$tarball")" = "$sha" ] ||
    runtime_failed "The $what Parent Recap downloaded isn't the one it expects (its checksum doesn't match), so it wasn't used."
  mkdir "$tmp/$what"
  tar -xf "$tarball" -C "$tmp/$what" --strip-components 1 2>/dev/null && [ -x "$tmp/$what/$program" ] ||
    runtime_failed "Parent Recap couldn't unpack the $what it downloaded."
}

# Moves the $1 unpacked in $tmp to its folder $2: under a temporary name first, since $TMPDIR may
# be another disk, and only a rename on the same disk can't leave a half-copied folder behind. A
# run cut off here leaves .incoming, which the next one clears.
place_runtime() {
  rm -rf "$RUNTIMES/.incoming"
  { mv "$tmp/$1" "$RUNTIMES/.incoming" && mv "$RUNTIMES/.incoming" "$2"; } || {
    rm -rf "$RUNTIMES/.incoming"
    runtime_failed "Parent Recap couldn't put the $1 it downloaded in place (is the disk full?)."
  }
}

# Downloads and unpacks the pinned Python and Node unless they're already there. Both are
# downloaded and checked in a temporary folder before either is put in place, so a failure
# leaves the install as it was.
install_runtimes() {
  local python=no node=no
  [ -x "$PY" ] || python=yes
  [ -x "$NODE" ] || node=yes
  case "$python$node" in
    nono) step 1 "Parent Recap's own Python and Node are already here."; return 0 ;;
    yesyes) step 1 "Downloading Parent Recap's own Python and Node..." ;;
    yesno) step 1 "Downloading Parent Recap's own Python..." ;;
    noyes) step 1 "Downloading Parent Recap's own Node..." ;;
  esac
  local py_sha=$PYTHON_SHA256_X86_64 node_arch=x64 node_sha=$NODE_SHA256_X64
  local py_os=apple-darwin node_os=darwin
  if [ "$ARCH" = aarch64 ]; then
    py_sha=$PYTHON_SHA256_AARCH64 node_arch=arm64 node_sha=$NODE_SHA256_ARM64
  fi
  if [ "$OS" = linux ]; then
    py_os=unknown-linux-gnu node_os=linux py_sha=$PYTHON_SHA256_LINUX_X86_64 node_sha=$NODE_SHA256_LINUX_X64
    if [ "$ARCH" = aarch64 ]; then
      py_sha=$PYTHON_SHA256_LINUX_AARCH64 node_sha=$NODE_SHA256_LINUX_ARM64
    fi
  fi
  tmp=$(mktemp -d)  # not local: the trap reads it when runtime_failed exits
  trap 'rm -rf "$tmp"' EXIT
  local py_file="cpython-$PYTHON_VERSION+$PYTHON_BUILD-$ARCH-$py_os-install_only.tar.gz"
  # Each of PYTHON_RELEASES with the build's folder and the file after it.
  [ "$python" = no ] || fetch_runtime Python "$py_sha" bin/python3 \
    "${PYTHON_RELEASES[@]/%//$PYTHON_BUILD/$py_file}"
  [ "$node" = no ] || fetch_runtime Node "$node_sha" bin/node \
    "$NODE_RELEASES/v$NODE_VERSION/node-v$NODE_VERSION-$node_os-$node_arch.tar.xz"
  mkdir -p "$RUNTIMES"
  [ "$python" = no ] || place_runtime Python "$RUNTIME"
  [ "$node" = no ] || place_runtime Node "$NODE_RUNTIME"
  rm -rf "$tmp"
  trap - EXIT
}

[ "$OS" = linux ] || refuse_old_macos
refuse_old_install
install_runtimes

step 2 "Installing Parent Recap's Python packages. This can take a few minutes..."
mkdir -p "$VERSIONS" "$TARGET/logs"
# The archive holds every collected message and the logs, so only this account may read them
# (home folders on macOS let every standard account in, and Households share a server). This also
# fixes installs from before it was done.
chmod 700 "$TARGET"
chmod -R go-rwx "$TARGET"
mkdir -p "$HOME/.family" && chmod 700 "$HOME/.family"
VERSION=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$PLUGIN_ROOT/.claude-plugin/plugin.json" | head -1)
# This release's own folder, beside the running version, which goes on as it was until the switch
# below. Built where it stays, as a venv names its own folder. One an install that failed or was
# cut off left is removed by the next one's switch.
NEW=$(mktemp -d "$VERSIONS/${VERSION:-unknown}.XXXXXX")
trap 'rm -rf "$NEW"' EXIT  # until the switch: an install that fails leaves nothing of itself
chmod 700 "$NEW"
rsync -a --exclude .venv --exclude '__pycache__' --exclude '*.egg-info' --exclude /tests "$PLUGIN_ROOT/app/" "$NEW/"
echo "${VERSION:-unknown}" > "$NEW/VERSION"
# The runtimes this version runs on, which the switch keeps while it's running or kept.
printf '%s\n' "$(basename "$RUNTIME")" "$(basename "$NODE_RUNTIME")" > "$NEW/RUNTIMES"
"$PY" -m venv "$NEW/.venv"

# pip's full output goes to a dated log, not the Terminal: a failed build is pages of compiler
# output a family can't act on. The log starts with the one line triage needs about this Mac,
# which writes the home folder as ~ so it names no account.
LOG="$TARGET/logs/install-$(date +%Y-%m-%d-%H%M%S).log"
pip_failed() {
  echo "❌ Parent Recap couldn't install its Python packages. The full log is at $LOG"
  echo "   Run the install again. If it fails again, send that log to the Parent Recap team."
  exit 1
}
# Prebuilt packages only: building one from source can download a compiler and still fail. Each
# at the version that was tested (app/constraints.txt, see CONTRIBUTING.md), not what was
# published this morning, and checked against the checksums that file holds (--require-hashes):
# a package file that doesn't match, or a package the file doesn't pin, stops the install.
PIP=("$NEW/.venv/bin/pip" install --only-binary :all: --require-hashes -c "$NEW/constraints.txt")
# pip moves to the version the file pins first, so the line names the pip that installs the
# packages.
UPGRADE=$("${PIP[@]}" pip 2>&1) && UPGRADED=yes || UPGRADED=no
tilde() {
  case "$1" in
    "$HOME"/*) [ "${HOME:-/}" != / ] && echo "~/${1:${#HOME}+1}" || echo "$1" ;;
    *) echo "$1" ;;
  esac
}
CC=$(command -v cc 2>/dev/null) || CC=none
if [ "$OS" = linux ]; then
  MAC="Linux: $ARCH, $(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME" || echo unknown),"
else
  MAC="Mac: $ARCH, macOS $(sw_vers -productVersion 2>/dev/null || echo unknown),"
fi
MAC+=" Python $(tilde "$PY") ($("$PY" -c 'import platform; print(platform.python_version())' 2>/dev/null || echo unknown)),"
MAC+=" pip $("$NEW/.venv/bin/python" -c 'from importlib.metadata import version; print(version("pip"))' 2>/dev/null || echo unknown), cc $(tilde "$CC")"
printf '%s\n%s\n' "$MAC" "$UPGRADE" > "$LOG"
[ "$UPGRADED" = yes ] || pip_failed
# The packages the program needs (app/requirements.py names them; one a word), by checksum.
packages() {
  local names
  names=$("$NEW/.venv/bin/python" -I "$NEW/requirements.py" "$@" 2>> "$LOG") || pip_failed
  [ -n "$names" ] || return 0
  # shellcheck disable=SC2086 # split into one argument a name
  "${PIP[@]}" $names >> "$LOG" 2>&1 || pip_failed
}
packages
# Then the program from this release's folder, which pip can't check by checksum: with nothing of
# its own, as everything it needs is installed above, and built with the setuptools installed there.
"$NEW/.venv/bin/pip" install --no-deps --no-build-isolation -e "$NEW" >> "$LOG" 2>&1 || pip_failed
# Google's packages only for a Household whose config uses Google Calendar: turning it on in
# manage runs this script again, and an update keeps them.
if "$NEW/.venv/bin/python" -m family_brief.google_packages wanted; then
  packages google
fi
# cryptography only while the Agent Relay is on (ADR 0062): turning it on in manage installs it
# into the venv then running, and an update adds it again here while the relay's login item is there.
if "$NEW/.venv/bin/python" -m family_brief.relay_packages wanted; then
  packages relay
fi

# ── The switch (ADR 0047)
# The install finished: `app` now points at it, the version it pointed at before is kept as
# versions/previous (an install from before versions is moved there first), and every other
# version, with the runtimes neither of the two runs on, is removed. From here on the program is
# run through `app`, as the jobs and the entries run it. A switch cut off may already point `app`
# at the new version, so it's no longer removed on the way out; the next switch clears what's left.
trap - EXIT
"$NEW/.venv/bin/python" -m family_brief.versions switch "$TARGET" "$NEW"
RECORD=("$APP/.venv/bin/python" -m family_brief.install_record)
"${RECORD[@]}" program "$APP" versions "$VERSIONS" logs "$TARGET/logs" runtime "$RUNTIMES"
# The copy of the plugin the install line downloads, which the Codex skills run from; Claude
# Code manages its own copy.
if [ "$PLUGIN_ROOT" = "$TARGET/plugin" ]; then "${RECORD[@]}" plugin "$PLUGIN_ROOT"; fi
# `parent-recap` in a folder of its own, $TARGET/bin, with a line in ~/.zprofile that puts it on
# the PATH of every new Terminal window (#560), or on Linux linked into ~/.local/bin.
"$APP/.venv/bin/python" -m family_brief.command_path install "$TARGET"
step 3 "Installing what reads WhatsApp and Wilma..."
# A Household that connected Wilma gets the wilma CLI version this release pins (ADR 0008), on
# the Node above. One that couldn't be updated keeps working, and the next install tries again.
"$APP/.venv/bin/python" -m family_brief.setup_wilma update
# The Baileys tree the Linked Device runs on (ADR 0025), with the Node above's `npm ci` from the
# lockfile this release pins. One that couldn't be installed leaves the one there, and the next
# install tries again.
"$APP/.venv/bin/python" -m family_brief.baileys_install install
step 4 "Finishing..."
# A Linked Device running now is started again, so it runs this version. It never fails the
# install.
"$APP/.venv/bin/python" -m family_brief.linked_device restart
# Parent Recap Settings and Parent Recap Check in ~/Applications, where Spotlight finds them (ADR
# 0042), made again by every install, so an update brings them. A server gets none: a Hosted
# Household's settings are the maintainers'. It never fails the install.
if [ "$OS" = macos ]; then
  "$APP/.venv/bin/python" -m family_brief.program_entries install "$TARGET"
fi
# The Agent Connector registered with Codex, Claude Desktop and Claude Code, when each is on this
# Mac, made again by every install, so an update brings it.
# A server gets none: its Hosted Households' agents aren't on it. It never fails the install.
if [ "$OS" = macos ]; then
  "$APP/.venv/bin/python" -m family_brief.agent_registration install "$TARGET"
fi
# A Mac whose evening Brief is scheduled gets this release's jobs, and an older version's wake,
# 5 minutes before the Brief, moved to the Brief's time (#832): macOS asks for the Mac password
# to move it, and a closed dialog keeps the old wake. It never fails the install.
if [ "$OS" = macos ]; then
  "$APP/.venv/bin/python" -m family_brief.schedule_update
fi

# --codex: also install the two skills for Codex, which reads user skills from ~/.agents/skills.
# They get unique names, Codex's $skill syntax, and a note saying where this plugin folder is.
# Without it, the setup page installs them once the family picks ChatGPT.
if [ "${1:-}" = "--codex" ]; then
  "$APP/.venv/bin/python" -m family_brief.chat_install codex-skills "$PLUGIN_ROOT"
fi

echo "✅ Parent Recap ${VERSION:-} installed to $APP"
# This Terminal's PATH is the one it opened with, before ~/.zprofile had the line.
if [ "$OS" = linux ]; then
  echo "   Command: parent-recap in a new login shell; in this one: $APP/.venv/bin/parent-recap"
else
  echo "   Command: parent-recap in a new Terminal window; in this one: $APP/.venv/bin/parent-recap"
fi
