# End-to-end check of an installed oeleo, set up like an instrument PC.
#
# Run in Windows CI after a silent install with /TASKS=scheduledtask, from an
# administrator PowerShell (the GitHub runner). It:
#   1. checks HTTPS from the bundled Python with the Windows certificate store,
#   2. blocks internet for the bundled Python (Windows Firewall),
#   3. writes a real config and lets the SYSTEM scheduled task copy files,
#   4. checks the status page refuses to run as administrator,
#   5. starts the status page as a standard user and drives it in a browser
#      (installer/tests/ui_check.py): see files, Save is refused, Run now
#      starts the task, which then copies a second file,
#   6. checks the standard user cannot read secrets.env or change the config.
# Screenshots and logs go to $env:E2E_OUT (default C:\oeleo-e2e\out).

param(
    [string]$App = "C:\Program Files\oeleo",
    [string]$Out = $(if ($env:E2E_OUT) { $env:E2E_OUT } else { "C:\oeleo-e2e\out" })
)
$ErrorActionPreference = "Stop"
$Root = "C:\oeleo-e2e"
$From = "$Root\from"
$To = "$Root\to"
$Ui = "$Root\ui"
$Cfg = "$App\config\oeleo.toml"
$Py = "$App\python\python.exe"
$Pyw = "$App\python\pythonw.exe"
$Data = "$App\data"
$User = "oeleotest"
New-Item -ItemType Directory -Force $From, $To, $Ui, $Out | Out-Null

function Step($text) { Write-Output ""; Write-Output "=== $text" }
function Fail($text) { throw "E2E FAILED: $text" }

function Wait-For($what, [scriptblock]$check, [int]$seconds = 120) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        if (& $check) { Write-Output "ok: $what"; return }
        Start-Sleep -Seconds 2
    }
    Fail "timed out waiting for: $what"
}

function Show-Logs {
    foreach ($f in "$Data\logs\oeleo.log", "$Data\logs\transfers.jsonl", "$Ui\page.out", "$Ui\page.err") {
        if (Test-Path $f) { Write-Output "--- $f"; Get-Content $f -Tail 40 }
    }
    schtasks /Query /TN "oeleo\Run" /V /FO LIST
}

try {
    # ------------------------------------------------------------------
    Step "1. HTTPS from the bundled Python uses the Windows certificate store"
    & $Py -c @"
from oeleo.sharepoint import use_system_certificates
use_system_certificates()
import requests
r = requests.get('https://graph.microsoft.com/v1.0/', timeout=30)
print('graph.microsoft.com answered', r.status_code, '(TLS verified with the Windows store)')
"@
    if ($LASTEXITCODE -ne 0) { Fail "HTTPS with the Windows certificate store" }

    # ------------------------------------------------------------------
    Step "2. Block internet for the bundled Python (like an offline lab PC)"
    New-NetFirewallRule -DisplayName "oeleo-e2e-offline" -Direction Outbound -Action Block -Program $Py | Out-Null
    New-NetFirewallRule -DisplayName "oeleo-e2e-offline-w" -Direction Outbound -Action Block -Program $Pyw | Out-Null
    & $Py -c "import urllib.request as u; u.urlopen('https://pypi.org', timeout=10)" 2>$null
    if ($LASTEXITCODE -eq 0) {
        Write-Output "note: the firewall rule did not block outbound traffic on this runner"
    } else {
        Write-Output "ok: python.exe has no internet access"
    }
    $global:LASTEXITCODE = 0

    # ------------------------------------------------------------------
    Step "3. Real config + SYSTEM scheduled task copies files"
    $toml = Get-Content $Cfg -Raw
    $toml = $toml -replace "base_dir_from = '.*'", "base_dir_from = '$From'"
    $toml = $toml -replace "base_dir_to = '.*'", "base_dir_to = '$To'"
    [System.IO.File]::WriteAllText($Cfg, $toml)   # UTF-8 without BOM
    Get-Content $Cfg
    Set-Content "$From\cell_001.res" "first measurement"
    Set-Content "$From\notes.txt" "not a .res file"
    schtasks /Run /TN "oeleo\Run"
    if ($LASTEXITCODE -ne 0) { Fail "schtasks /Run as administrator" }
    Wait-For "cell_001.res copied by the SYSTEM task" { Test-Path "$To\cell_001.res" }
    Wait-For "database written" { Test-Path "$Data\oeleo.db" }
    Wait-For "log written" { Test-Path "$Data\logs\oeleo.log" }
    Wait-For "transfer log written" { (Test-Path "$Data\logs\transfers.jsonl") -and (Select-String -Quiet -Path "$Data\logs\transfers.jsonl" -Pattern "cell_001") }
    if (Test-Path "$To\notes.txt") { Fail "notes.txt copied despite the .res filter" }
    if ((Get-Content "$To\cell_001.res" -Raw).Trim() -ne "first measurement") { Fail "copied file content differs" }
    & "$App\oeleo.cmd" --config $Cfg dump-db
    if ($LASTEXITCODE -ne 0) { Fail "oeleo dump-db" }

    # ------------------------------------------------------------------
    Step "4. The status page refuses to run as administrator"
    $elevated = & $Py -c "from oeleo_app.status import is_elevated; print(is_elevated())"
    Write-Output "runner elevated: $elevated"
    if ($elevated -eq "True") {
        $p = Start-Process $Py -ArgumentList "-m", "oeleo_app.main", "--config", "`"$Cfg`"", "--no-browser", "--port", "8799" `
            -RedirectStandardError "$Out\elevated.err" -NoNewWindow -PassThru
        if (-not $p.WaitForExit(60000)) { $p.Kill(); Fail "elevated page did not exit" }
        if ($p.ExitCode -ne 1) { Fail "elevated page exit code $($p.ExitCode), expected 1" }
        Get-Content "$Out\elevated.err"
        Write-Output "ok: refused to run elevated"
    } else {
        Write-Output "note: runner is not elevated, skipped"
    }

    # ------------------------------------------------------------------
    Step "5. Status page as a standard user, driven in a browser"
    $pass = "E2e-" + [guid]::NewGuid().ToString("N").Substring(0, 16) + "!"
    net user $User $pass /add /y | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "could not create the standard user" }
    $admins = net localgroup Administrators | Out-String
    if ($admins -match "\b$User\b") { Fail "test user is an administrator" }
    icacls $Ui /grant "${User}:(OI)(CI)M" | Out-Null
    $cred = New-Object System.Management.Automation.PSCredential($User, (ConvertTo-SecureString $pass -AsPlainText -Force))

    # What the standard user can and cannot do, in their own process.
    $probe = @"
import pathlib, subprocess
cfg = pathlib.Path(r'$Cfg')
sec = cfg.with_name('secrets.env')
def can(fn):
    try:
        fn(); return True
    except OSError:
        return False
print('read_config', can(lambda: cfg.read_text()))
print('write_config', can(lambda: cfg.open('a').close()))
print('read_secrets', can(lambda: sec.read_text()))
print('write_data', can(lambda: (cfg.parent.parent / 'data' / 'x.tmp').write_text('x')))
r = subprocess.run(['schtasks', '/Query', '/TN', r'oeleo\Run'], capture_output=True)
print('query_task', r.returncode == 0)
"@
    Set-Content "$Ui\probe.py" $probe
    $p = Start-Process $Py -ArgumentList "-I", "`"$Ui\probe.py`"" -Credential $cred -LoadUserProfile -WorkingDirectory $Ui `
        -RedirectStandardOutput "$Ui\probe.out" -RedirectStandardError "$Ui\probe.err" -PassThru -Wait
    Get-Content "$Ui\probe.out", "$Ui\probe.err"
    $r = @{}
    Get-Content "$Ui\probe.out" | ForEach-Object { $k, $v = $_ -split " ", 2; $r[$k] = $v }
    if ($r["read_config"] -ne "True") { Fail "standard user cannot read the config" }
    if ($r["write_config"] -ne "False") { Fail "standard user can change the config" }
    if ($r["read_secrets"] -ne "False") { Fail "standard user can read secrets.env" }
    if ($r["write_data"] -ne "False") { Fail "standard user can write the data folder" }
    Write-Output "ok: standard user reads the config only"

    # The page as the Start menu shortcut starts it, but with python.exe so
    # the token URL is printed (pythonw has no output).
    $page = Start-Process $Py -ArgumentList "-m", "oeleo_app.main", "--config", "`"$Cfg`"", "--run-task", "oeleo\Run", "--no-browser", "--port", "8765" `
        -Credential $cred -LoadUserProfile -WorkingDirectory $Ui `
        -RedirectStandardOutput "$Ui\page.out" -RedirectStandardError "$Ui\page.err" -PassThru
    Wait-For "status page printed its URL" { (Test-Path "$Ui\page.out") -and (Select-String -Quiet -Path "$Ui\page.out" -Pattern "token=") } 90
    $url = ((Select-String -Path "$Ui\page.out" -Pattern "http://\S+").Matches[0].Value)
    Wait-For "status page answers" { try { (Invoke-WebRequest "http://127.0.0.1:8765/" -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200 } catch { $false } } 90

    # A second file, to be copied when the user presses Run now.
    Set-Content "$From\cell_002.res" "second measurement"
    $env:PYTHONIOENCODING = "utf-8"
    uv run --no-project --with playwright python -m playwright install chromium
    if ($LASTEXITCODE -ne 0) { Fail "playwright install" }
    uv run --no-project --with playwright python installer/tests/ui_check.py $url "$Out\screenshots" --expect-file cell_001.res
    if ($LASTEXITCODE -ne 0) { Fail "browser check of the status page" }
    Wait-For "cell_002.res copied after Run now (task started by the standard user)" { Test-Path "$To\cell_002.res" }
    Stop-Process -Id $page.Id -Force -ErrorAction SilentlyContinue

    # The pythonw variant (the real shortcut) starts and serves the page too.
    $pw = Start-Process $Pyw -ArgumentList "-m", "oeleo_app.main", "--config", "`"$Cfg`"", "--run-task", "oeleo\Run", "--no-browser", "--port", "8766" `
        -Credential $cred -LoadUserProfile -WorkingDirectory $Ui -PassThru
    Wait-For "pythonw status page answers without a token" {
        try { (Invoke-WebRequest "http://127.0.0.1:8766/" -UseBasicParsing -TimeoutSec 5).Content -match "Start menu" } catch { $false }
    } 90
    Stop-Process -Id $pw.Id -Force -ErrorAction SilentlyContinue

    Write-Output ""
    Write-Output "E2E OK"
}
catch {
    Write-Output $_
    Show-Logs
    exit 1
}
finally {
    Get-NetFirewallRule -DisplayName "oeleo-e2e-offline*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Copy-Item "$Data\logs\*" $Out -ErrorAction SilentlyContinue
    Copy-Item "$Ui\*.out", "$Ui\*.err" $Out -ErrorAction SilentlyContinue
}
