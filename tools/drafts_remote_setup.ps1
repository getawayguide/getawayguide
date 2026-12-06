# First-time setup of the Drafts repo's PRIVATE GitHub copy (Blog Cloud Plan phase H, Kevin 2026-11-30:
# "The private drafts repo on GitHub: ... yes"), then the 5-minute sync task.
#
#   powershell -ExecutionPolicy Bypass -File tools/drafts_remote_setup.ps1              create/verify, push, verify, install task
#   powershell -ExecutionPolicy Bypass -File tools/drafts_remote_setup.ps1 -VerifyOnly  just the checks, nothing changes
#   powershell -ExecutionPolicy Bypass -File tools/drafts_remote_setup.ps1 -RemoveTask  uninstall the sync task
#
# The repo is created with gh when gh is installed and logged in as getawayguide (`winget install GitHub.cli`,
# then `gh auth login`). Without gh, create it by hand first at https://github.com/new: owner getawayguide,
# name getawayguide-drafts, PRIVATE, no README/license/.gitignore. Either way NOTHING is pushed until the repo
# is shown not to be public: gh must say private=true (when gh is available) AND an anonymous request for the
# repo page and its API address must both get 404. Pushes go through Drafts/.git/hooks/pre-push, which checks
# the same things again. Never force-pushes; never touches the parent repo.

param([switch] $VerifyOnly, [switch] $RemoveTask, [int] $EveryMinutes = 5, [string] $TaskName = "drafts-remote-sync")

$ErrorActionPreference = "Continue"     # native git/gh failures are checked through $LASTEXITCODE
$Owner = "getawayguide"; $Name = "getawayguide-drafts"; $Slug = "$Owner/$Name"
$Url = "https://github.com/$Slug.git"
$root = Split-Path -Parent $PSScriptRoot
$drafts = Join-Path $root "Drafts"
$sync = Join-Path $root "tools\drafts_remote_sync.py"
$env:GIT_TERMINAL_PROMPT = "0"

function Fail($m) { Write-Output "STOP: $m"; exit 1 }
function Anon($u) {
  # curl.exe, not Invoke-WebRequest: PowerShell 5.1 can't read github.com's 404 page ("connection was closed
  # unexpectedly"), which would read as "could not be asked". No credentials are sent; redirects not followed.
  $c = & curl.exe -s -o NUL -w "%{http_code}" --max-time 30 -A "drafts-remote-setup" $u
  if ($c -match '^\d{3}$') { [int]$c } else { 0 }
}
function NotPublic {
  $a = Anon "https://api.github.com/repos/$Slug"; $p = Anon "https://github.com/$Slug"
  Write-Host "  anonymous: api.github.com/repos/$Slug -> $a, github.com/$Slug -> $p (404 = not visible to the public)"
  return ($a -eq 404 -and $p -eq 404)
}

if ($RemoveTask) {
  try { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop; Write-Output "removed task '$TaskName'" }
  catch { Write-Output "no task called '$TaskName'" }
  exit 0
}
if (-not (Test-Path (Join-Path $drafts ".git"))) { Fail "no Drafts repo at $drafts" }

# 1. gh (optional) ---------------------------------------------------------------------------------------
$gh = (Get-Command gh -ErrorAction SilentlyContinue).Source
if (-not $gh) { $p = Join-Path $root ".tmp\drafts_remote\dl_gh\bin\bin\gh.exe"; if (Test-Path $p) { $gh = $p } }
$ghOk = $false
if ($gh) {
  $login = & $gh api user --jq .login
  if ($LASTEXITCODE -eq 0 -and $login -eq $Owner) { $ghOk = $true; Write-Output "gh: logged in as $login" }
  elseif ($LASTEXITCODE -eq 0) { Fail "gh is logged in as '$login', not $Owner" }
  else { Write-Output "gh: not logged in (gh auth login); falling back to the anonymous checks" }
} else { Write-Output "gh: not installed; falling back to the anonymous checks (create the repo by hand first)" }

# 2. create if missing (gh only) -------------------------------------------------------------------------
if ($ghOk) {
  $priv = & $gh api "repos/$Slug" --jq .private
  if ($LASTEXITCODE -ne 0) {
    if ($VerifyOnly) { Fail "$Slug does not exist yet" }
    Write-Output "creating $Slug (private)"
    & $gh repo create $Slug --private --description "Private drafts for getawayguide (never public)" --disable-wiki | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "gh repo create failed" }
    $priv = & $gh api "repos/$Slug" --jq .private
  }
  Write-Output "gh api repos/$Slug .private = $priv"
  if ($priv -ne "true") { Fail "$Slug is NOT private. Nothing pushed." }
}

# 3. not public ------------------------------------------------------------------------------------------
if (-not (NotPublic)) { Fail "GitHub shows $Slug to anonymous visitors (or could not be asked). Nothing pushed." }

# 4. hook + remote ---------------------------------------------------------------------------------------
Push-Location $drafts
try {
  $hook = Join-Path $drafts ".git\hooks\pre-push"
  if (-not ((Test-Path $hook) -and (Select-String -Path $hook -Pattern "Drafts pre-push guard" -Quiet))) {
    if ($VerifyOnly) { Fail "pre-push guard is not installed" }
    python $sync --install-hook
  }
  $remotes = @(git remote)
  if ($remotes -contains "origin") {
    $cur = git remote get-url origin; $curPush = git remote get-url --push origin
    if ($cur -ne $Url -or $curPush -ne $Url) { Fail "Drafts origin is '$cur' (push '$curPush'), expected $Url" }
  } elseif (-not $VerifyOnly) {
    git remote add origin $Url; Write-Output "added origin $Url"
  } else { Fail "Drafts has no origin yet" }

  # 5. push (all branches + tags, never forced) ----------------------------------------------------------
  if (-not $VerifyOnly) {
    git push origin --all
    if ($LASTEXITCODE -ne 0) { Fail "git push --all failed (see above). If the repo does not exist yet, create it first." }
    git push origin --tags
    if ($LASTEXITCODE -ne 0) { Fail "git push --tags failed" }
    git branch --set-upstream-to=origin/main main | Out-Null
  }

  # 6. verify ----------------------------------------------------------------------------------------------
  git fetch --quiet origin
  $bad = 0
  foreach ($b in @(git for-each-ref --format="%(refname:short)" refs/heads)) {
    $l = git rev-parse $b; $r = (git ls-remote origin "refs/heads/$b") -split "\s+" | Select-Object -First 1
    $lc = git rev-list --count $b
    $rc = if ($r) { git rev-list --count $r } else { "-" }
    $same = ($l -eq $r)
    if (-not $same) { $bad++ }
    Write-Output ("  branch {0}: local {1} ({2} commits)  remote {3} ({4} commits)  {5}" -f $b, $l.Substring(0, 8), $lc, $(if ($r) { $r.Substring(0, 8) } else { "missing" }), $rc, $(if ($same) { "MATCH" } else { "DIFFERENT" }))
  }
  if ($ghOk) {
    $q = 'query{repository(owner:"' + $Owner + '",name:"' + $Name + '"){isPrivate defaultBranchRef{target{... on Commit{history{totalCount}}}}}}'
    $j = & $gh api graphql -f query=$q | ConvertFrom-Json
    Write-Output ("  GitHub says: isPrivate={0}, main has {1} commits" -f $j.data.repository.isPrivate, $j.data.repository.defaultBranchRef.target.history.totalCount)
    if (-not $j.data.repository.isPrivate) { Fail "GitHub reports the repo is not private" }
  }
  if (-not (NotPublic)) { Fail "after the push GitHub shows $Slug to anonymous visitors" }
  if ($bad) { Fail "$bad branch(es) differ from GitHub" }
} finally { Pop-Location }

# 7. the sync task ---------------------------------------------------------------------------------------
if ($VerifyOnly) { Write-Output "verified (no changes made)"; exit 0 }
$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) { Fail "python is not on PATH" }
$pythonw = Join-Path (Split-Path -Parent $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) { Fail "no pythonw.exe beside $python" }
$action = New-ScheduledTaskAction -Execute $pythonw -Argument ('"' + $sync + '"') -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes $EveryMinutes)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries `
  -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -Hidden
try { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop } catch {}
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Description (
  "Pull --rebase + push the Drafts repo with its PRIVATE GitHub copy ($Slug). Travel Blog\tools\drafts_remote_sync.py; " +
  "log .tmp\drafts_remote\sync.log; problems in .tmp\drafts_remote\ALERT.txt") | Out-Null
Write-Output "installed task '$TaskName' -- every $EveryMinutes minutes ($pythonw `"$sync`")"
Write-Output "done: $Slug is private, all branches match, sync installed"
