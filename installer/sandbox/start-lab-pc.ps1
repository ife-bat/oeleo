# Start a throwaway Windows "lab PC" with oeleo installed, in Windows Sandbox.
#
# Run on your own Windows PC (no administrator rights needed once Windows
# Sandbox is turned on):
#
#     powershell -ExecutionPolicy Bypass -File installer\sandbox\start-lab-pc.ps1
#
# The sandbox is a clean Windows that is thrown away when you close it. Inside
# it, lab-pc-guest.ps1 installs oeleo like on an instrument PC (offline, SYSTEM
# scheduled task), starts a fake instrument that writes .res files, and opens
# the status page as a standard user. Files that oeleo copies land in the
# "server share" folder on your own PC, so you can watch them arrive.
#
# Folders (default under %USERPROFILE%\oeleo-lab-pc):
#   setup\         installer + scripts, read-only inside the sandbox (C:\lab-setup)
#   server-share\  stands in for \\server\share (C:\server-share in the sandbox)
#   out\           logs and the status page address (C:\lab-out in the sandbox)

param(
    # oeleo-setup-*.exe or the oeleo-setup.zip artifact from GitHub Actions.
    # Default: the newest one in installer\build or your Downloads folder.
    [string]$Setup,
    # Give the sandbox network access. Default: no network, like an offline lab PC.
    [switch]$Online,
    [string]$Workspace = "$env:USERPROFILE\oeleo-lab-pc",
    [int]$MemoryMB = 4096
)
$ErrorActionPreference = "Stop"

$sandboxExe = "$env:windir\System32\WindowsSandbox.exe"
if (-not (Test-Path $sandboxExe)) {
    Write-Output @"
Windows Sandbox is not turned on for this PC. It needs Windows Pro or
Enterprise and virtualization. Turn it on once from an administrator
PowerShell, then restart the PC:

    Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All

(or: Start > "Turn Windows features on or off" > Windows Sandbox).
On a PC managed by IT, ask them to turn it on.
"@
    exit 1
}

function Find-Setup {
    $repoBuild = Join-Path $PSScriptRoot "..\build"
    $candidates = @()
    foreach ($dir in $repoBuild, "$env:USERPROFILE\Downloads") {
        if (Test-Path $dir) {
            $candidates += Get-ChildItem $dir -File -Filter "oeleo-setup*" |
                Where-Object { $_.Extension -in ".exe", ".zip" }
        }
    }
    $newest = $candidates | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $newest) {
        throw ("No oeleo-setup*.exe or oeleo-setup*.zip found in installer\build or Downloads. " +
            "Download the 'oeleo-setup' artifact from the 'Windows installer' workflow on GitHub " +
            "Actions, or pass -Setup <path>.")
    }
    return $newest.FullName
}

if (-not $Setup) { $Setup = Find-Setup }
$Setup = (Resolve-Path $Setup).Path
Write-Output "Installer: $Setup"

$setupDir = Join-Path $Workspace "setup"
$shareDir = Join-Path $Workspace "server-share"
$outDir = Join-Path $Workspace "out"
# A fresh setup folder each time, so an old installer is never picked up.
if (Test-Path $setupDir) { Remove-Item $setupDir -Recurse -Force }
New-Item -ItemType Directory -Force $setupDir, $shareDir, $outDir | Out-Null

if ($Setup.EndsWith(".zip")) {
    Expand-Archive $Setup -DestinationPath $setupDir
} else {
    Copy-Item $Setup $setupDir
}
if (-not (Get-ChildItem $setupDir -Filter "oeleo-setup*.exe")) {
    throw "No oeleo-setup*.exe inside $Setup"
}
Copy-Item (Join-Path $PSScriptRoot "lab-pc-guest.ps1"), (Join-Path $PSScriptRoot "fake-instrument.ps1") $setupDir

function Xml([string]$text) { [System.Security.SecurityElement]::Escape($text) }
$networking = if ($Online) { "Default" } else { "Disable" }
$wsb = @"
<Configuration>
  <Networking>$networking</Networking>
  <MemoryInMB>$MemoryMB</MemoryInMB>
  <ClipboardRedirection>Enable</ClipboardRedirection>
  <MappedFolders>
    <MappedFolder>
      <HostFolder>$(Xml $setupDir)</HostFolder>
      <SandboxFolder>C:\lab-setup</SandboxFolder>
      <ReadOnly>true</ReadOnly>
    </MappedFolder>
    <MappedFolder>
      <HostFolder>$(Xml $shareDir)</HostFolder>
      <SandboxFolder>C:\server-share</SandboxFolder>
      <ReadOnly>false</ReadOnly>
    </MappedFolder>
    <MappedFolder>
      <HostFolder>$(Xml $outDir)</HostFolder>
      <SandboxFolder>C:\lab-out</SandboxFolder>
      <ReadOnly>false</ReadOnly>
    </MappedFolder>
  </MappedFolders>
  <LogonCommand>
    <Command>powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\lab-setup\lab-pc-guest.ps1</Command>
  </LogonCommand>
</Configuration>
"@
$wsbPath = Join-Path $Workspace "lab-pc.wsb"
[System.IO.File]::WriteAllText($wsbPath, $wsb)

Write-Output "Network in the sandbox: $(if ($Online) { 'on' } else { 'off (offline lab PC)' })"
Write-Output "Copied files appear in: $shareDir\raw"
Write-Output "Logs:                   $outDir"
Write-Output "Starting Windows Sandbox (setup inside takes a minute or two)..."
Start-Process $sandboxExe -ArgumentList "`"$wsbPath`""
