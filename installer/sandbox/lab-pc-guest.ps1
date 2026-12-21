# Turns a fresh Windows (Windows Sandbox, or a CI runner) into a simulated
# instrument PC running oeleo. start-lab-pc.ps1 runs this at logon inside the
# sandbox, as the sandbox's administrator account.
#
# It:
#   1. installs oeleo silently from the setup folder, with the SYSTEM scheduled task,
#   2. points the config at C:\data\raw -> <Share>\raw (the "server share"),
#   3. makes the task run every few minutes instead of every 30,
#   4. starts a fake instrument that writes .res files into C:\data\raw,
#   5. starts the status page as a standard user ("labuser") and opens it,
#      because the page refuses to run with administrator rights.
# A log and the status page address go to <Out>.

param(
    [string]$SetupDir = "C:\lab-setup",
    [string]$Share = "C:\server-share",
    [string]$Out = "C:\lab-out",
    [int]$TaskMinutes = 2,
    [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $Out | Out-Null
Start-Transcript -Path (Join-Path $Out "guest-setup.log") -Force | Out-Null

$App = "C:\Program Files\oeleo"
$Cfg = "$App\config\oeleo.toml"
$Py = "$App\python\python.exe"
$From = "C:\data\raw"
$To = Join-Path $Share "raw"
$Ui = "C:\lab-ui"
$User = "labuser"

function Step($text) { Write-Output ""; Write-Output "=== $text" }

try {
    Step "1. Install oeleo (offline, with the SYSTEM scheduled task)"
    $setup = Get-ChildItem $SetupDir -Filter "oeleo-setup*.exe" | Select-Object -First 1
    if (-not $setup) { throw "no oeleo-setup*.exe in $SetupDir" }
    $log = Join-Path $Out "install.log"
    $p = Start-Process $setup.FullName -PassThru -Wait -ArgumentList `
        "/VERYSILENT", "/SUPPRESSMSGBOXES", "/TASKS=scheduledtask,desktopicon", "/LOG=`"$log`""
    if ($p.ExitCode -ne 0) { throw "installer exit code $($p.ExitCode), see $log" }
    & "$App\oeleo.cmd" version

    Step "2. Config: $From -> $To"
    New-Item -ItemType Directory -Force $From, $To | Out-Null
    $toml = Get-Content $Cfg -Raw
    $toml = $toml -replace "base_dir_from = '.*'", "base_dir_from = '$From'"
    $toml = $toml -replace "base_dir_to = '.*'", "base_dir_to = '$To'"
    [System.IO.File]::WriteAllText($Cfg, $toml)   # UTF-8 without BOM
    Get-Content $Cfg

    Step "3. Scheduled task every $TaskMinutes minutes"
    $task = Get-ScheduledTask -TaskPath "\oeleo\" -TaskName "Run"
    $task.Triggers[0].Repetition.Interval = "PT${TaskMinutes}M"
    Set-ScheduledTask -InputObject $task | Out-Null
    # Re-registering resets who may start the task: let Users start it again
    # (the page's "Run now" button), as the installer does.
    & "$App\allow-users-run-task.ps1"

    Step "4. Fake instrument writes into $From"
    $instrument = Start-Process powershell.exe -PassThru -WindowStyle Minimized -ArgumentList `
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$SetupDir\fake-instrument.ps1`"", "-Folder", "`"$From`""
    Write-Output "fake instrument process id: $($instrument.Id)"

    Step "5. Status page as the standard user '$User'"
    $pass = "Lab-" + [guid]::NewGuid().ToString("N").Substring(0, 16) + "!"
    net user $User $pass /add /y | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "could not create the standard user" }
    New-Item -ItemType Directory -Force $Ui | Out-Null
    icacls $Ui /grant "${User}:(OI)(CI)M" | Out-Null
    $cred = New-Object System.Management.Automation.PSCredential($User, (ConvertTo-SecureString $pass -AsPlainText -Force))
    # python.exe (not pythonw) so the page prints its address with the token.
    Start-Process $Py -Credential $cred -LoadUserProfile -WorkingDirectory $Ui `
        -RedirectStandardOutput "$Ui\page.out" -RedirectStandardError "$Ui\page.err" -ArgumentList `
        "-m", "oeleo_app.main", "--config", "`"$Cfg`"", "--run-task", "oeleo\Run", "--no-browser", "--port", "8765" | Out-Null
    $url = $null
    $deadline = (Get-Date).AddSeconds(120)
    while (-not $url -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 2
        if (Test-Path "$Ui\page.out") {
            $m = Select-String -Path "$Ui\page.out" -Pattern "http://\S+token=\S+"
            if ($m) { $url = $m.Matches[0].Value }
        }
    }
    if (-not $url) {
        Get-Content "$Ui\page.err" -ErrorAction SilentlyContinue
        throw "status page did not print its address"
    }
    Set-Content (Join-Path $Out "status-page-url.txt") $url
    Write-Output "status page: $url"

    # Shortcuts for whoever looks at the sandbox desktop.
    $desktop = [Environment]::GetFolderPath("Desktop")
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut("$desktop\Status page (lab user).url")
    $lnk.TargetPath = $url
    $lnk.Save()
    $lnk = $shell.CreateShortcut("$desktop\Instrument data (C-data-raw).lnk")
    $lnk.TargetPath = $From
    $lnk.Save()
    $lnk = $shell.CreateShortcut("$desktop\Server share.lnk")
    $lnk.TargetPath = $To
    $lnk.Save()

    if (-not $NoBrowser) { Start-Process $url }

    Write-Output ""
    Write-Output "LAB PC READY"
    Set-Content (Join-Path $Out "status.txt") "ready $(Get-Date -Format s)"
}
catch {
    Write-Output $_
    Set-Content (Join-Path $Out "status.txt") "failed $(Get-Date -Format s): $_"
    foreach ($f in "$App\data\logs\oeleo.log", "$Ui\page.err") {
        if (Test-Path $f) { Write-Output "--- $f"; Get-Content $f -Tail 40 }
    }
    exit 1
}
finally {
    Stop-Transcript | Out-Null
}
