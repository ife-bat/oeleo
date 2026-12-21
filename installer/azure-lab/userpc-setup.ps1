# Sets up the Azure user PC: a researcher's PC that reads results from the
# lab server's share. deploy.ps1 runs this on the VM through Azure Run Command.

param(
    [Parameter(Mandatory)][string]$ServerIp,
    [Parameter(Mandatory)][string]$Password
)
$ErrorActionPreference = "Stop"

if (-not (Get-LocalUser labuser -ErrorAction SilentlyContinue)) {
    New-LocalUser labuser -Password (ConvertTo-SecureString $Password -AsPlainText -Force) `
        -PasswordNeverExpires -FullName "Researcher" | Out-Null
}
Add-LocalGroupMember -Group "Users" -Member labuser -ErrorAction SilentlyContinue
Add-LocalGroupMember -SID "S-1-5-32-555" -Member labuser -ErrorAction SilentlyContinue   # Remote Desktop Users

# A shortcut on every user's desktop to the share. Windows asks for the share's
# user name and password the first time: oeleo / the lab password.
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut("C:\Users\Public\Desktop\Lab server share.lnk")
$lnk.TargetPath = "\\$ServerIp\raw"
$lnk.Save()
Write-Output "USER PC READY"
