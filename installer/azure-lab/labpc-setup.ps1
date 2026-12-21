# Sets up the Azure lab PC as an instrument PC. deploy.ps1 runs this on the VM
# (as SYSTEM, through Azure Run Command) while the VM still has internet.
#
#   1. downloads the installer and the fake instrument from the lab's storage,
#   2. installs oeleo silently with the SYSTEM scheduled task,
#   3. config: C:\data\raw -> SSH to the lab server, /srv/oeleo/raw,
#   4. task every 5 minutes, the fake instrument as a startup task,
#   5. a standard user "labuser" (Remote Desktop allowed), the operator.

param(
    [Parameter(Mandatory)][string]$SetupUrl,
    [Parameter(Mandatory)][string]$InstrumentUrl,
    [Parameter(Mandatory)][string]$ServerIp,
    [Parameter(Mandatory)][string]$Password,
    [int]$TaskMinutes = 5
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # much faster Invoke-WebRequest

$Lab = "C:\oeleo-lab"
$App = "C:\Program Files\oeleo"
$Cfg = "$App\config\oeleo.toml"
$From = "C:\data\raw"
New-Item -ItemType Directory -Force $Lab, $From | Out-Null

Write-Output "=== 1. Download"
Invoke-WebRequest $SetupUrl -OutFile "$Lab\oeleo-setup.exe" -UseBasicParsing
Invoke-WebRequest $InstrumentUrl -OutFile "$Lab\fake-instrument.ps1" -UseBasicParsing

Write-Output "=== 2. Install oeleo"
$p = Start-Process "$Lab\oeleo-setup.exe" -PassThru -Wait -ArgumentList `
    "/VERYSILENT", "/SUPPRESSMSGBOXES", "/TASKS=scheduledtask,desktopicon", "/LOG=`"$Lab\install.log`""
if ($p.ExitCode -ne 0) { Get-Content "$Lab\install.log" -Tail 30; throw "installer exit code $($p.ExitCode)" }
& "$App\oeleo.cmd" version

Write-Output "=== 3. Config: $From -> oeleo@${ServerIp}:/srv/oeleo/raw"
$toml = Get-Content $Cfg -Raw
$toml = $toml -replace 'target = ".*"', 'target = "ssh"'
$toml = $toml -replace "base_dir_from = '.*'", "base_dir_from = '$From'"
$toml = $toml -replace "base_dir_to = '.*'", "base_dir_to = '/srv/oeleo/raw'"
if ($toml -notmatch "external_host") {
    $toml = $toml.TrimEnd() + "`nexternal_host = '$ServerIp'`nusername = 'oeleo'`n"
}
[System.IO.File]::WriteAllText($Cfg, $toml)   # UTF-8 without BOM
Get-Content $Cfg
# The password goes in secrets.env (SYSTEM and administrators only).
[System.IO.File]::WriteAllText("$App\config\secrets.env", "OELEO_PASSWORD=$Password`n")

Write-Output "=== 4. Task every $TaskMinutes minutes, fake instrument at startup"
$task = Get-ScheduledTask -TaskPath "\oeleo\" -TaskName "Run"
$task.Triggers[0].Repetition.Interval = "PT${TaskMinutes}M"
Set-ScheduledTask -InputObject $task | Out-Null
& "$App\allow-users-run-task.ps1"   # re-registering resets who may start it

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument `
    "-NoProfile -ExecutionPolicy Bypass -File `"$Lab\fake-instrument.ps1`" -Folder `"$From`""
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskPath "\oeleo-lab\" -TaskName "FakeInstrument" -Action $action -Trigger $trigger `
    -Settings $settings -User "SYSTEM" -RunLevel Highest -Force | Out-Null
Start-ScheduledTask -TaskPath "\oeleo-lab\" -TaskName "FakeInstrument"

Write-Output "=== 5. Standard user labuser (the operator)"
if (-not (Get-LocalUser labuser -ErrorAction SilentlyContinue)) {
    New-LocalUser labuser -Password (ConvertTo-SecureString $Password -AsPlainText -Force) `
        -PasswordNeverExpires -FullName "Lab operator" | Out-Null
}
Add-LocalGroupMember -Group "Users" -Member labuser -ErrorAction SilentlyContinue
Add-LocalGroupMember -SID "S-1-5-32-555" -Member labuser -ErrorAction SilentlyContinue   # Remote Desktop Users

Write-Output "=== First run"
Start-Sleep -Seconds 15   # let the fake instrument write a line first
schtasks /Run /TN "oeleo\Run"
Write-Output "LAB PC READY"
