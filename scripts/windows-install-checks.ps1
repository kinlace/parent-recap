# The windows-install CI job's checks of install.ps1 and the program it installs, one per step:
# `scripts\windows-install-checks.ps1 <check>`. They live here rather than in the workflow so a
# change to the program (a Source added or reordered, a new scheduled task, a reworded message)
# changes no file under .github/, which an unattended agent's push can't change (#720). Where a
# check needs what the program offers, it asks the installed program instead of listing it.
#
# Windows PowerShell 5.1, as families run install.ps1, which reads a file without a BOM in the
# PC's code page: this file stays ASCII.
param(
  [Parameter(Mandatory = $true)]
  [ValidateSet('pins', 'failed-download', 'net-types', 'install', 'own-runtimes', 'new-window',
    'setup-page', 'second-install', 'wilma', 'uninstall')]
  [string]$Check
)

$ErrorActionPreference = 'Stop'

$Repo = Split-Path -Parent $PSScriptRoot
$Install = Join-Path $Repo 'install.ps1'
# The release's installer install.ps1 hands over to once it has the pinned Python (#990).
$Installer = Join-Path $Repo 'app\windows_install.py'
$Installed = "$env:LOCALAPPDATA\ParentRecap"
$Py = "$Installed\app\.venv\Scripts\python.exe"
$StartMenu = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Parent Recap"
# What a new window's PATH is, the PC's and the user's as Windows keeps them; this process's own
# is the runner's, from before the install (#560). Single quotes only: Windows PowerShell drops
# double quotes from a -Command argument.
$NewWindow = "`$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + " +
  "[Environment]::GetEnvironmentVariable('Path', 'User'); "
# For the PowerShells a check starts, which read it themselves.
$env:PARENT_RECAP = $Install

# Runs Python code on the installed program's Python, its output passed on, and throws `Failure`
# when it exits with an error.
function Invoke-Py([string]$Code, [string]$Failure) {
  & $Py -c $Code
  if ($LASTEXITCODE -ne 0) { throw $Failure }
}

# The version's folder `app` is a junction to (#991); throws when it isn't one into versions.
function Get-Running {
  $app = Get-Item -LiteralPath "$Installed\app" -Force
  if ($app.LinkType -ne 'Junction') { throw "app is a $(if ($app.LinkType) { $app.LinkType } else { 'folder' }), not a junction" }
  $target = "$(@($app.Target)[0])" -replace '^\\\\\?\\', ''
  if ((Split-Path -Parent $target) -ne "$Installed\versions") { throw "app points at $target, not into versions" }
  if (-not (Test-Path -LiteralPath $target -PathType Container)) { throw "app points at $target, which isn't there" }
  return $target
}

# Runs PowerShell code in a new window's PATH, its output passed on.
function Invoke-NewWindow([string]$Code, [switch]$PSReadLine) {
  $first = if ($PSReadLine) { 'Import-Module PSReadLine; ' } else { '' }
  powershell -NoProfile -Command ($first + $NewWindow + $Code)
}

# ---------------------------------------------------------------- the checks

# Prints the published line for a pin that doesn't match, so a bump can copy it. install.ps1 pins
# the Python it downloads, the installer it hands over to the Node (and the same Python, which
# tests\scripts\test_install_ps1.py checks).
function Test-Pins {
  $ps1 = Get-Content $Install -Raw
  $installerText = Get-Content $Installer -Raw
  function Pin([string]$Name) {
    if ($ps1 -notmatch ('(?m)^\s*\$' + $Name + " = '([^']*)'")) { throw "install.ps1 pins no $Name" }
    return $Matches[1]
  }
  function PyPin([string]$Name) {
    if ($installerText -notmatch ('(?m)^' + $Name + ' = "([^"]*)"')) { throw "windows_install.py pins no $Name" }
    return $Matches[1]
  }
  $py = Pin PythonVersion; $build = Pin PythonBuild; $node = PyPin NODE_VERSION
  # Each list from the first place that serves it, as install.ps1 downloads the Python (#843).
  $pins = @(
    @{ Lists = @("https://releases.astral.sh/github/python-build-standalone/releases/download/$build/SHA256SUMS",
                 "https://github.com/astral-sh/python-build-standalone/releases/download/$build/SHA256SUMS")
       File = "cpython-$py+$build-x86_64-pc-windows-msvc-install_only.tar.gz"; Pinned = Pin PythonSha256
       Script = 'install.ps1' },
    @{ Lists = @("https://nodejs.org/dist/v$node/SHASUMS256.txt")
       File = "node-v$node-win-x64.zip"; Pinned = PyPin NODE_SHA256; Script = 'app\windows_install.py' })
  $sums = Join-Path $env:RUNNER_TEMP 'sums.txt'
  $wrong = @()
  foreach ($p in $pins) {
    $got = $null
    foreach ($list in $p.Lists) {
      try { Invoke-WebRequest $list -OutFile $sums -UseBasicParsing; $got = $list; break }
      catch { Write-Host "Downloading $list failed: $_" }
    }
    if (-not $got) { throw "none of $($p.Lists -join ', ') could be downloaded" }
    $p.List = $got
    $line = Get-Content $sums | Where-Object { $_.Trim() -match ('\s\*?' + [regex]::Escape($p.File) + '$') }
    if (-not $line -or ($line -split '\s+')[0] -ne $p.Pinned) {
      $wrong += "$($p.File): $($p.Script) pins $($p.Pinned), $($p.List) says: $line"
    }
  }
  Remove-Item $sums
  if ($wrong) { throw ($wrong -join "`n") }
}

function Test-FailedDownload {
  # Beside install.ps1, which finds the checkout from its own folder.
  $offline = Join-Path $Repo 'install-offline.ps1'
  # Every place it downloads the Python from fails.
  (Get-Content $Install -Raw) -replace "(?s)PythonReleases = @\(.*?\)", "PythonReleases = @('https://github.com/kinlace/no-such-release')" |
    Set-Content $offline -Encoding ascii
  try {
    $out = powershell -NoProfile -ExecutionPolicy Bypass -File $offline *>&1 | Out-String
    $code = $LASTEXITCODE
  } finally {
    Remove-Item $offline
  }
  Write-Host $out
  if ($code -ne 1) { throw "exited with $code, not 1" }
  if ($out -notmatch "couldn't download its Python") { throw 'no message about the download' }
  if (Get-ChildItem "$Installed\runtime" -Filter 'python-*') { throw 'a Python was left behind' }
  Test-FailedHandOver
}

# Past the hand-over: a release whose installer can't download the Node, run as a file. It gets the
# real pinned Python, hands over, fails there with install.ps1's words and exit code, and leaves the
# Python for the next run, which the install check below is.
function Test-FailedHandOver {
  $release = Join-Path $env:RUNNER_TEMP 'release-without-node'
  New-Item -ItemType Directory -Force $release | Out-Null
  Copy-Item $Install $release
  Copy-Item (Join-Path $Repo '.claude-plugin') $release -Recurse
  robocopy (Join-Path $Repo 'app') (Join-Path $release 'app') /E /XD (Join-Path $Repo 'app\tests') /NFL /NDL /NJH /NJS /NP | Out-Null
  if ($LASTEXITCODE -ge 8) { throw "robocopy couldn't copy the release ($LASTEXITCODE)" }
  $copy = Join-Path $release 'app\windows_install.py'
  $text = (Get-Content $copy -Raw) -replace '(?m)^NODE_RELEASES = .*$', 'NODE_RELEASES = ("https://github.com/kinlace/no-such-release",)'
  if ($text -notmatch 'no-such-release') { throw 'windows_install.py has no NODE_RELEASES line to change' }
  [IO.File]::WriteAllText($copy, $text)
  try {
    $out = powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $release 'install.ps1') *>&1 | Out-String
    $code = $LASTEXITCODE
  } finally {
    Remove-Item $release -Recurse -Force
  }
  Write-Host $out
  if ($code -ne 1) { throw "past the hand-over, exited with $code, not 1" }
  if ($out -notmatch "Parent Recap wasn't installed. Parent Recap couldn't download its Node \(is this PC online\?\)") {
    throw 'no message about the Node download'
  }
  if ($out -notmatch 'Run the install line again') { throw 'no word on what to do' }
  if (Get-ChildItem "$Installed\runtime" -Filter 'node-*') { throw 'a Node was left behind' }
  if (Test-Path -LiteralPath "$Installed\runtime\.download") { throw 'the download folder was left behind' }
  if (-not (Test-Path "$Installed\runtime\python-*\python.exe")) { throw "the Python got before the hand-over wasn't kept" }
  $log = Get-ChildItem "$Installed\logs\install-*.log" | Sort-Object LastWriteTime | Select-Object -Last 1
  Get-Content $log.FullName
  if (-not (Select-String -LiteralPath $log.FullName -Pattern '^Installer: .*windows_install\.py' -Quiet)) {
    throw "the install log doesn't say the installer ran"
  }
  if (-not (Select-String -LiteralPath $log.FullName -Pattern 'no-such-release.* failed' -Quiet)) {
    throw "the install log doesn't say which download failed"
  }
}

# A family's PowerShell window has PSReadLine loaded, which CI's shell and -File don't, and its
# own internal types can stand in for .NET's of the same name (#374).
function Test-NetTypes {
  Import-Module PSReadLine
  function Test-NetOwn([string]$Name) { $t = $Name -as [type]; [bool]($t -and $t.Assembly.GlobalAssemblyCache) }
  # The type that broke the pasted line in 0.6.0, so this check is known to tell.
  if (Test-NetOwn 'System.Runtime.InteropServices.RuntimeInformation') {
    throw "PSReadLine's RuntimeInformation doesn't stand in for .NET's here, so this check can't tell"
  }
  $ast = [System.Management.Automation.Language.Parser]::ParseFile($Install, [ref]$null, [ref]$null)
  $names = $ast.FindAll({ param($n)
      $n -is [System.Management.Automation.Language.TypeExpressionAst] -or
      $n -is [System.Management.Automation.Language.TypeConstraintAst] }, $true) |
    ForEach-Object { $_.TypeName.FullName } | Sort-Object -Unique
  Write-Host "install.ps1 names: $($names -join ', ')"
  $shadowed = @($names | Where-Object { -not (Test-NetOwn $_) })
  if ($shadowed) { throw "not .NET's own type with PSReadLine loaded: $($shadowed -join ', ')" }
}

function Test-Install {
  $out = powershell -NoProfile -ExecutionPolicy Bypass -Command 'Import-Module PSReadLine; & $env:PARENT_RECAP; exit $LASTEXITCODE' *>&1 |
    Out-String
  $code = $LASTEXITCODE
  Write-Host $out
  if ($code -ne 0) { throw "exited with $code" }
  Get-Content "$Installed\logs\*.log" -Tail 20
  # It picks up where the failed hand-over above stopped: the Python is there, the Node isn't.
  if ($out -match "own Python") { throw 'it downloaded the Python the run before had left' }
  if ($out -notmatch "own Node") { throw "it didn't download the Node, which only the installer it hands over to does" }
  if ($out -notmatch 'is installed in') { throw "the installer it hands over to didn't say the install worked" }
  # `app` is a junction into versions, the one path everything starts the program from (#991).
  $running = Get-Running
  Write-Host "app: a junction to $running"
  $versions = @(Get-ChildItem "$Installed\versions" -Force | ForEach-Object Name) -join ','
  if ($versions -ne (Split-Path -Leaf $running)) { throw "versions holds $versions, not only the version app points at" }
  # A step that ends in a traceback still lets the install go on, so only its log tells (#596).
  if (Select-String -Path "$Installed\logs\*.log" -Pattern '^Traceback' -Quiet) { throw 'a Python step ended in a traceback' }
}

function Test-OwnRuntimes {
  & "$Installed\app\.venv\Scripts\parent-recap.exe" --help
  if ($LASTEXITCODE -ne 0) { throw 'parent-recap --help failed' }
  Invoke-Py "import sys; from family_brief import own_node; n = own_node.node(); print(n, own_node.npm()); sys.exit(n is None or own_node.npm() is None)" `
    "the program doesn't find its own Node"
  Invoke-Py "import sys; print(sys._base_executable); sys.exit('ParentRecap' not in sys._base_executable)" `
    "the venv isn't on Parent Recap's own Python"
  Invoke-Py "import sys; from family_brief import baileys_install as b; print(b.folder(), b.installed_version()); sys.exit(not b.up_to_date())" `
    "the install didn't leave the pinned Baileys tree"
  Test-Entries
}

# Parent Recap Settings and Parent Recap Check in the Start menu (ADR 0042), each running a
# program that is there: the venv's pythonw.exe with task_run, as the evening task does, and
# Windows PowerShell kept open.
function Test-Entries {
  $shell = New-Object -ComObject WScript.Shell
  foreach ($name in 'Parent Recap Settings', 'Parent Recap Check') {
    $link = "$StartMenu\$name.lnk"
    if (-not (Test-Path -LiteralPath $link)) { throw "the Start menu has no $name" }
    $s = $shell.CreateShortcut($link)
    Write-Host "${name}: $($s.TargetPath) $($s.Arguments)"
    if (-not (Test-Path -LiteralPath $s.TargetPath -PathType Leaf)) { throw "$name runs $($s.TargetPath), which isn't there" }
  }
  $settings = $shell.CreateShortcut("$StartMenu\Parent Recap Settings.lnk")
  if ($settings.TargetPath -ne "$Installed\app\.venv\Scripts\pythonw.exe" -or
      $settings.Arguments -notmatch '^-m family_brief\.system\.task_run .* -m family_brief setup page$') {
    throw "Parent Recap Settings doesn't run the setup page with the venv's pythonw.exe and task_run"
  }
  if ($shell.CreateShortcut("$StartMenu\Parent Recap Check.lnk").Arguments -notmatch '^-NoExit .* -m family_brief doctor') {
    throw "Parent Recap Check doesn't run doctor in a window that stays open"
  }
}

function Test-NewWindow {
  $found = Invoke-NewWindow -PSReadLine '(Get-Command parent-recap).Source; parent-recap --help | Out-Null; exit $LASTEXITCODE'
  if ($LASTEXITCODE -ne 0) { throw 'parent-recap --help failed in a new window' }
  Write-Host "parent-recap: $found"
  # A script on the venv's Python, not pip's launcher, which Defender can block (#591).
  if ($found -ne "$Installed\bin\parent-recap.cmd") { throw "a new window finds parent-recap at $found" }
  # It passes the program's exit code on: argparse's 2 for a command it doesn't know.
  Invoke-NewWindow 'parent-recap no-such-command; exit $LASTEXITCODE'
  if ($LASTEXITCODE -ne 2) { throw "parent-recap no-such-command exited with $LASTEXITCODE" }
  $python = Invoke-NewWindow '(Get-Command python -ErrorAction SilentlyContinue).Source'
  Write-Host "python: $python"
  if ($python -like "$Installed*") { throw "python in a new window is Parent Recap's: $python" }
  $inside = @(Get-ChildItem "$Installed\bin" | ForEach-Object Name) -join ','
  Write-Host "the PATH folder holds: $inside"
  if ($inside -ne 'parent-recap.cmd') { throw "the PATH folder holds $inside" }
}

# As the pasted line ends: the installed program's setup page, served on this PC, worded for
# Windows and listing the Sources and AIs the program offers on Windows, in its order.
function Test-SetupPage {
  $expected = Invoke-Py "import json; from family_brief import setup_connect; from family_brief.setup_server import context; print(json.dumps({'sources': setup_connect.sources(), 'ais': list(context.ais())}))" `
    "the program didn't say which Sources and AIs it offers" | ConvertFrom-Json
  $wantSources = @($expected.sources) -join ','
  $wantAis = @($expected.ais) -join ','
  $out = Join-Path $env:RUNNER_TEMP 'setup-page.txt'
  # As install.ps1 opens it, on the venv's Python.
  $page = Start-Process $Py -ArgumentList '-m', 'family_brief', 'setup', 'page' `
    -RedirectStandardOutput $out -NoNewWindow -PassThru
  try {
    $url = $null
    for ($i = 0; $i -lt 60 -and -not $url; $i++) {
      Start-Sleep -Seconds 1
      $line = Get-Content $out -ErrorAction SilentlyContinue | Select-Object -First 1
      if ($line) { $url = ($line | ConvertFrom-Json).url }
    }
    if (-not $url) { throw 'the setup page gave no address' }
    $state = Invoke-RestMethod -Uri "${url}api/state" -UseBasicParsing
    $sources = @($state.connect.sources | ForEach-Object { $_.name }) -join ','
    $ais = @($state.ais) -join ','
    Write-Host "system $($state.system), Sources $sources, AIs $ais"
    Write-Host "the program offers Sources $wantSources, AIs $wantAis"
    if ($state.system -ne 'windows') { throw "the page words itself for $($state.system)" }
    if (-not $wantSources -or -not $wantAis) { throw 'the program offers no Source or no AI on Windows' }
    if ($sources -ne $wantSources) { throw "the page lists $sources, not $wantSources" }
    if ($ais -ne $wantAis) { throw "the page offers $ais, not $wantAis" }
  } finally {
    Stop-Process -Id $page.Id -Force -ErrorAction SilentlyContinue
  }
}

function Test-SecondInstall {
  $watched = @("$Installed\runtime", $Py, "$Installed\app\.venv\parent-recap-packages.txt", "$Installed\baileys")
  $before = $watched | ForEach-Object { (Get-Item $_).LastWriteTimeUtc.Ticks }
  $running = Get-Running
  $versionsBefore = @(Get-ChildItem "$Installed\versions" -Force | ForEach-Object Name) -join ','
  $out = powershell -NoProfile -ExecutionPolicy Bypass -File $Install *>&1 | Out-String
  if ($LASTEXITCODE -ne 0) { throw "exited with $LASTEXITCODE" }
  Write-Host $out
  if ($out -match 'Downloading|Installing') { throw 'the second install downloaded or installed something' }
  if ($out -notmatch 'up to date') { throw 'no word that the packages are up to date' }
  $after = $watched | ForEach-Object { (Get-Item $_).LastWriteTimeUtc.Ticks }
  if (Compare-Object $before $after) { throw 'the second install changed the runtimes, the venv or the Baileys tree' }
  # The same version again goes in its own folder: versions holds what it held, app points there.
  $now = Split-Path -Leaf (Get-Running)
  $kept = @(Get-ChildItem "$Installed\versions" -Force | ForEach-Object Name) -join ','
  Write-Host "versions before: $versionsBefore; after: $kept; app points at $now"
  if ($kept -ne $versionsBefore -or $now -ne (Split-Path -Leaf $running)) {
    throw "the second install changed the versions: before $versionsBefore (app at $running), after $kept (app at $now)"
  }
  # Then the versions side by side (#991), with the real install: an install from before versions
  # taken over while its Linked Device's task runs, then a switch back and forward again.
  Test-TakeOver
  Test-SwitchBack
}

# Makes the install one from before versions, with the program in `app` itself at version 0.0.1,
# as 0.20 and older left it: a copy of the running version, its editable install pointed at `app`.
function Set-BeforeVersions {
  $running = Get-Running
  [IO.Directory]::Delete("$Installed\app")  # the junction alone
  robocopy $running "$Installed\app" /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
  if ($LASTEXITCODE -ge 8) { throw "robocopy couldn't copy the program into app ($LASTEXITCODE)" }
  [IO.File]::WriteAllText("$Installed\app\VERSION", "0.0.1`n")
  Remove-Item -LiteralPath "$Installed\app\RUNTIMES"
  & $Py -m pip install --disable-pip-version-check --no-index --no-deps --no-build-isolation -e "$Installed\app" | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "the copy's editable install couldn't be pointed at app" }
  # It holds no junction: there is no previous version yet.
  Remove-Item -LiteralPath "$Installed\versions" -Recurse -Force
  Invoke-Py "import family_brief, sys; print(family_brief.__file__); sys.exit(not family_brief.__file__.startswith(r'$Installed\app' + chr(92)))" `
    "the program in app doesn't run from app"
}

# The Linked Device's task, running from `app` as a paired one does, with its pairing: a program
# that only waits stands in for the Linked Device, which needs a phone to pair.
function Start-StandInLinkedDevice {
  Invoke-Py "import sys; from pathlib import Path; from family_brief import linked_device; from family_brief.system import jobs; a = linked_device.auth_folder(); a.mkdir(parents=True, exist_ok=True); (a / 'creds.json').write_text('{}'); jobs.install_always([sys.executable, '-c', 'import time; time.sleep(3600)'], Path(r'$Installed\logs')); print(jobs.program(jobs.ALWAYS))" `
    "the stand-in Linked Device's task wasn't installed"
  Assert-LinkedDevice 'once installed'
}

# The Linked Device's task runs, from `app`, and its pairing is there.
function Assert-LinkedDevice([string]$When) {
  Invoke-Py "import sys, time; from family_brief import linked_device; from family_brief.system import jobs; [time.sleep(1) for _ in range(20) if not jobs.always_status().running]; s = jobs.always_status(); p = jobs.program(jobs.ALWAYS); print(s, p); sys.exit(not (s.running and (linked_device.auth_folder() / 'creds.json').is_file() and p and p[0].startswith(r'$Installed\app' + chr(92))))" `
    "the Linked Device's task isn't running from app with its pairing $When"
}

function Test-TakeOver {
  Set-BeforeVersions
  Start-StandInLinkedDevice
  # Something else holds the folder: a file in it open, as a program started from it does.
  $held = [IO.File]::Open("$Installed\app\VERSION", 'Open', 'Read', 'Read')
  try {
    $out = powershell -NoProfile -ExecutionPolicy Bypass -File $Install *>&1 | Out-String
    $code = $LASTEXITCODE
  } finally {
    $held.Close()
  }
  Write-Host $out
  if ($code -ne 1) { throw "with app held, the install exited with $code, not 1" }
  if ($out -notmatch "couldn't move its program") { throw 'no word that the program folder is held' }
  if ((Get-Item -LiteralPath "$Installed\app" -Force).LinkType -or (Get-Content "$Installed\app\VERSION") -ne '0.0.1') {
    throw 'the held install was changed'
  }
  if (Get-ChildItem "$Installed\versions" -Force -ErrorAction SilentlyContinue) { throw 'the held install left a version behind' }
  Assert-LinkedDevice 'after the held install'

  $out = powershell -NoProfile -ExecutionPolicy Bypass -File $Install *>&1 | Out-String
  $code = $LASTEXITCODE
  Write-Host $out
  if ($code -ne 0) { throw "the take-over install exited with $code" }
  Get-Running | Out-Null
  $versions = @(Get-ChildItem "$Installed\versions" -Force | ForEach-Object Name | Sort-Object)
  Write-Host "versions: $($versions -join ', ')"
  if ($versions.Count -ne 3 -or $versions -notcontains '0.0.1.before' -or $versions -notcontains 'previous') {
    throw "versions holds $($versions -join ', '), not the version taken over, the new one and previous"
  }
  Invoke-Py "import sys; from pathlib import Path; from family_brief import versions; p = versions.previous(Path(r'$Installed')); print(p); sys.exit(p is None or p.name != '0.0.1.before')" `
    "the version taken over isn't the previous one"
  Assert-LinkedDevice 'after the take-over'
}

# `parent-recap switch-back` from a new window, as the family types it: back to the version taken
# over, and forward again.
function Test-SwitchBack {
  $new = (Get-Content "$Installed\app\VERSION").Trim()
  foreach ($to in '0.0.1', $new) {
    $out = Invoke-NewWindow 'parent-recap switch-back; exit $LASTEXITCODE' | Out-String
    $code = $LASTEXITCODE
    Write-Host $out
    if ($code -ne 0) { throw "switch-back to $to exited with $code" }
    if ($out -notmatch "runs version $([regex]::Escape($to)) again") { throw "switch-back didn't say it runs $to again" }
    $now = (Get-Content "$Installed\app\VERSION").Trim()
    if ($now -ne $to) { throw "after switch-back, app holds $now, not $to" }
    Get-Running | Out-Null
    Assert-LinkedDevice "after switch-back to $to"
  }
  # The stand-in goes, so uninstall finds only the program's own tasks.
  Invoke-Py "from family_brief.system import jobs; jobs.remove_always()" "the stand-in Linked Device's task wasn't removed"
}

# As the setup page's Wilma step installs it, from npm, with the program's own Node.
function Test-Wilma {
  Invoke-Py "import sys; from family_brief import setup_wilma; r = setup_wilma.install(); print(r); sys.exit(r['result'] != 'installed')" `
    "the wilma CLI didn't install"
  Invoke-Py "import subprocess, sys; from family_brief import own_node, setup_wilma; c = own_node.wilma(); print(c, setup_wilma.installed_version()); sys.exit(subprocess.run([*c, '--help'], env=own_node.wilma_env()).returncode)" `
    'wilma --help failed'
  & $Py (Join-Path $PSScriptRoot 'check_wilma_user_agent.py')
  if ($LASTEXITCODE -ne 0) { throw "the wilma CLI's requests don't say they come from Parent Recap (#1436)" }
  # The town list the page searches comes with the CLI.
  Invoke-Py "import sys; from family_brief import setup_wilma; t = setup_wilma.tenants(); print(len(t or [])); sys.exit(not t)" `
    "the wilma CLI came without Wilma's town list"
}

# Parent Recap's tasks in Task Scheduler's root folder, as PowerShell sees them.
function Get-OurTasks {
  @(Get-ScheduledTask -TaskPath '\' | Where-Object { $_.TaskName -like 'Parent Recap *' } | ForEach-Object TaskName)
}

# What setup leaves (a config, a secret in Credential Manager, the evening tasks in Task Scheduler,
# the wilma CLI above, the install's Baileys tree), then uninstall run from the installed program,
# as a family runs it: the program and its Python go once it has ended, from a hidden PowerShell.
# The runner's output is a pipe in the PC's code page, as an agent's is, with no emoji (#380).
function Test-Uninstall {
  $pr = "$Installed\app\.venv\Scripts\parent-recap.exe"
  New-Item -ItemType Directory -Force "$HOME\.family" | Out-Null
  $config = "kids:`n- name: Mia`ngmail:`n  username: parent@example.com`nemail:`n  to: [parent@example.com]`nweekend_events:`n  enabled: true`n"
  [IO.File]::WriteAllText("$HOME\.family\config.yaml", $config)
  Invoke-Py "from family_brief import gateway, install_record; from family_brief.system import secrets; secrets.put(gateway.ACCOUNT, 'sk-ci-not-a-real-key'); install_record.add('keychain', gateway.ACCOUNT)" `
    "the Gateway Key wasn't stored"
  & $pr schedule install
  if ($LASTEXITCODE -ne 0) { throw 'schedule install failed' }
  # Started through `app`, so the next version's install leaves them as they are (#991).
  Invoke-Py "import sys; from family_brief.system import jobs; p = jobs.program(jobs.DAILY); print(p); sys.exit(not p or not p[0].startswith(r'$Installed\app' + chr(92)))" `
    "the evening task doesn't start the program through app"
  # The config above turns Weekend Picks on, so the program runs both its evening jobs.
  Invoke-Py "import sys; from family_brief.system import jobs; i = jobs.installed(); print(sorted(i)); sys.exit(not {jobs.DAILY, jobs.WEEKEND} <= i)" `
    "the program doesn't run the evening Brief and Weekend Picks"
  # Whichever tasks those take (the evening Brief, its sign-in catch-up and Weekend Picks today),
  # Task Scheduler holds those the program says it keeps, so uninstall has them to remove.
  $kept = @(Invoke-Py "from family_brief.system import jobs; print('\n'.join(sorted(f.system_name for f in jobs.found())))" `
    "the program didn't list its tasks")
  $tasks = @(Get-OurTasks | Sort-Object)
  Write-Host "Task Scheduler holds: $($tasks -join ', '); the program keeps: $($kept -join ', ')"
  if (-not $tasks) { throw 'no tasks to remove' }
  if (($tasks -join ',') -ne (@($kept | Sort-Object) -join ',')) { throw 'Task Scheduler and the program list different tasks' }

  # From a new window's PATH, as the family types it.
  $out = Invoke-NewWindow 'parent-recap uninstall --confirm --remove-archive; exit $LASTEXITCODE' | Out-String
  $code = $LASTEXITCODE
  Write-Host $out
  if ($code -ne 0) { throw "uninstall exited with $code" }
  if ($out -notmatch 'The program goes once uninstall has ended') { throw 'no word that the program goes once uninstall has ended' }
  for ($i = 0; $i -lt 90 -and (Test-Path -LiteralPath $Installed); $i++) { Start-Sleep -Seconds 1 }

  $left = @(
    Get-OurTasks | ForEach-Object { "task $_" }
    cmdkey /list | Select-String 'Parent Recap/' | ForEach-Object { "credential $($_.Line.Trim())" }
    @($Installed, "$HOME\.family", "$HOME\ParentRecap", $StartMenu) | Where-Object { Test-Path -LiteralPath $_ } | ForEach-Object { "folder $_" }
    "$([Environment]::GetEnvironmentVariable('Path', 'User'))".Split(';') | Where-Object { $_ -like '*ParentRecap*' } | ForEach-Object { "PATH entry $_" }
  )
  if ($left.Count -ne 0) { throw "left behind: $($left -join '; ')" }
}

# ---------------------------------------------------------------- running one

$checks = @{
  'pins' = { Test-Pins }; 'failed-download' = { Test-FailedDownload }; 'net-types' = { Test-NetTypes }
  'install' = { Test-Install }; 'own-runtimes' = { Test-OwnRuntimes }; 'new-window' = { Test-NewWindow }
  'setup-page' = { Test-SetupPage }; 'second-install' = { Test-SecondInstall }; 'wilma' = { Test-Wilma }
  'uninstall' = { Test-Uninstall }
}
try {
  & $checks[$Check]
} catch {
  # The step's name says which check this is; the annotation says it on the run's summary too.
  Write-Host $_.InvocationInfo.PositionMessage
  $saw = "$($_.Exception.Message)" -replace "`r?`n", '%0A'
  Write-Host "::error title=windows-install $Check::$saw"
  exit 1
}
# A check fails only by throwing: a program it ran to see what it does may exit with an error.
exit 0
