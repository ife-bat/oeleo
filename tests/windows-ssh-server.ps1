# SSH test server on Windows itself, for tests/test_ssh_windows_server.py.
# Only for a machine that is thrown away afterwards, such as a CI runner: it makes a
# local user and replaces the settings of the OpenSSH server. Run as administrator:
#   windows-ssh-server.ps1 -PublicKey <.pub file> -Password <new user's password> -Folder <new folder>
param(
  [Parameter(Mandatory)] [string] $PublicKey,
  [Parameter(Mandatory)] [string] $Password,
  [Parameter(Mandatory)] [string] $Folder
)
$ErrorActionPreference = "Stop"
$user = "oeleo"

if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) {
  Add-WindowsCapability -Online -Name "OpenSSH.Server~~~~0.0.1.0" | Out-Null
}

# A standard user, as on a real server: not an administrator.
New-LocalUser $user -Password (ConvertTo-SecureString $Password -AsPlainText -Force) | Out-Null
Add-LocalGroupMember -SID "S-1-5-32-545" -Member $user  # Users
New-Item -ItemType Directory -Force $Folder | Out-Null
icacls $Folder /grant "${user}:(OI)(CI)M" | Out-Null

$settings = "$env:ProgramData\ssh"
New-Item -ItemType Directory -Force $settings | Out-Null
$keys = "$settings\oeleo_authorized_keys"
Copy-Item $PublicKey $keys
# The server ignores a key file that other users can change.
icacls $keys /inheritance:r /grant "*S-1-5-32-544:F" "*S-1-5-18:F" "${user}:R" | Out-Null
@"
PasswordAuthentication yes
PubkeyAuthentication yes
AuthorizedKeysFile __PROGRAMDATA__/ssh/oeleo_authorized_keys
Subsystem sftp sftp-server.exe
"@ | Set-Content "$settings\sshd_config"

Restart-Service sshd
foreach ($i in 1..30) {
  $client = [System.Net.Sockets.TcpClient]::new()
  try {
    $client.Connect("localhost", 22)
    $greeting = [System.IO.StreamReader]::new($client.GetStream()).ReadLine()
    if ($greeting -like "SSH-*Windows*") { Write-Output "Ready: $greeting"; exit 0 }
    $reason = "unexpected greeting: $greeting"
  } catch { $reason = "$_" } finally { $client.Dispose() }
  Start-Sleep -Seconds 1
}
throw "SSH server did not become ready: $reason"
