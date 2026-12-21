# Create (or remove) the simulated oeleo lab in Azure. See README.md.
#
#     ./deploy.ps1 -Setup oeleo-setup.zip            # create, ~20 minutes
#     ./deploy.ps1 -Remove                           # delete everything
#
# Needs the Azure CLI, signed in (az login), on Windows PowerShell, pwsh or
# Azure Cloud Shell. Everything goes into one resource group, so -Remove
# deletes the whole lab and stops all costs.

param(
    [string]$ResourceGroup = "oeleo-lab",
    [string]$Location = "norwayeast",
    # oeleo-setup-*.exe, or the oeleo-setup.zip artifact from GitHub Actions.
    [string]$Setup,
    # Your public IP or CIDR range for RDP/SSH. Default: looked up (not in Cloud Shell).
    [string]$AllowedIp,
    # Keep internet on the lab PC (like a lab PC that has internet).
    [switch]$Online,
    # Lab password; asked for when not given.
    [securestring]$Password,
    # Delete the resource group and everything in it.
    [switch]$Remove
)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot

function Invoke-Az {
    # Run az and stop on failure (not named 'az': PowerShell names ignore case,
    # so it would call itself); returns the output parsed from JSON when possible.
    $out = & az @args
    if ($LASTEXITCODE -ne 0) { throw "az $($args -join ' ') failed" }
    $text = $out -join "`n"
    try { return $text | ConvertFrom-Json } catch { return $text }
}

function To-B64([string]$text) { [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($text)) }

function Invoke-VmScript([string]$vm, [string]$scriptFile, [hashtable]$params) {
    # Run a PowerShell script on a VM with Azure Run Command. Values go in as
    # base64 inside a small wrapper script, so URLs and passwords with & % ^ "
    # survive every layer of quoting on the way.
    $lines = @('$p = @{}')
    foreach ($k in $params.Keys) {
        $lines += "`$p['$k'] = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('$(To-B64 $params[$k])'))"
    }
    $body = To-B64 (Get-Content $scriptFile -Raw)
    $lines += "`$s = [scriptblock]::Create([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('$body')))"
    $lines += '& $s @p'
    $wrapper = Join-Path ([IO.Path]::GetTempPath()) "oeleo-lab-$vm.ps1"
    Set-Content $wrapper ($lines -join "`n")
    try {
        $r = Invoke-Az vm run-command invoke -g $ResourceGroup -n $vm --command-id RunPowerShellScript --scripts "@$wrapper" -o json
    } finally {
        Remove-Item $wrapper -ErrorAction SilentlyContinue
    }
    $messages = ($r.value | ForEach-Object { $_.message }) -join "`n"
    Write-Host $messages
    return $messages
}

if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    throw "The Azure CLI (az) is not installed. Use Azure Cloud Shell (portal.azure.com), or install az."
}
$account = Invoke-Az account show -o json
Write-Output "Azure subscription: $($account.name) ($($account.id))"

if ($Remove) {
    Write-Output "Deleting resource group $ResourceGroup and everything in it..."
    Invoke-Az group delete -n $ResourceGroup --yes --no-wait | Out-Null
    Write-Output "Deletion started; it finishes in the background in a few minutes."
    return
}

# --- Installer -------------------------------------------------------------
if (-not $Setup) { throw "Pass -Setup <oeleo-setup-*.exe or oeleo-setup.zip>." }
$Setup = (Resolve-Path $Setup).Path
$work = Join-Path ([IO.Path]::GetTempPath()) "oeleo-lab-upload"
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory $work | Out-Null
if ($Setup.EndsWith(".zip")) { Expand-Archive $Setup -DestinationPath $work } else { Copy-Item $Setup $work }
$setupExe = Get-ChildItem $work -Filter "oeleo-setup*.exe" | Select-Object -First 1
if (-not $setupExe) { throw "No oeleo-setup*.exe in $Setup" }
Write-Output "Installer: $($setupExe.Name)"

# --- Password and your IP --------------------------------------------------
$secure = if ($Password) { $Password } else {
    Read-Host "Choose a lab password (12+ characters, upper, lower, digit, symbol)" -AsSecureString
}
$password = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
if ($password.Length -lt 12) { throw "The password must have at least 12 characters." }
if (-not $AllowedIp) {
    if ($env:ACC_CLOUD) { throw "In Cloud Shell, pass -AllowedIp <your public IP> (search 'what is my IP')." }
    $AllowedIp = (Invoke-RestMethod "https://api.ipify.org").Trim()
}
Write-Output "RDP/SSH allowed from: $AllowedIp"

# Parameters in a file, not on the command line, so the password is not
# mangled by quoting (or visible in the process list).
$paramFile = Join-Path ([IO.Path]::GetTempPath()) "oeleo-lab-params.json"
function Write-Params([bool]$offline) {
    $doc = @{
        '$schema'      = "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#"
        contentVersion = "1.0.0.0"
        parameters     = @{
            allowedSourceIp = @{ value = $AllowedIp }
            adminPassword   = @{ value = $password }
            labPcOffline    = @{ value = $offline }
        }
    }
    Set-Content $paramFile ($doc | ConvertTo-Json -Depth 5)
}

try {
    Write-Output "`n=== Resource group $ResourceGroup in $Location"
    Invoke-Az group create -n $ResourceGroup -l $Location -o none | Out-Null

    Write-Output "`n=== Network, 3 VMs, storage (10-15 minutes)"
    Write-Params $false
    $dep = Invoke-Az deployment group create -g $ResourceGroup -n oeleo-lab --template-file "$here/main.bicep" `
        --parameters "@$paramFile" -o json
    $out = $dep.properties.outputs
    $storageName = $out.storageAccount.value
    $serverIp = $out.serverPrivateIp.value
    $vmNames = $out.vmNames.value
    $publicIps = $out.publicIps.value

    Write-Output "`n=== Upload the installer"
    $key = (Invoke-Az storage account keys list -g $ResourceGroup -n $storageName -o json)[0].value
    Invoke-Az storage container create --account-name $storageName --account-key $key -n lab -o none | Out-Null
    foreach ($f in $setupExe.FullName, (Join-Path $here "..\sandbox\fake-instrument.ps1")) {
        Invoke-Az storage blob upload --account-name $storageName --account-key $key -c lab -f $f `
            -n (Split-Path $f -Leaf) --overwrite -o none | Out-Null
    }
    $expiry = (Get-Date).ToUniversalTime().AddHours(3).ToString("yyyy-MM-ddTHH:mmZ")
    $sas = Invoke-Az storage container generate-sas --account-name $storageName --account-key $key -n lab `
        --permissions r --expiry $expiry --https-only -o tsv
    $base = "https://$storageName.blob.core.windows.net/lab"

    Write-Output "`n=== Set up the lab PC (install oeleo, fake instrument, labuser)"
    $msg = Invoke-VmScript $vmNames[0] (Join-Path $here "labpc-setup.ps1") @{
        SetupUrl      = "$base/$($setupExe.Name)?$sas"
        InstrumentUrl = "$base/fake-instrument.ps1?$sas"
        ServerIp      = $serverIp
        Password      = $password
    }
    if ($msg -notmatch "LAB PC READY") { throw "lab PC setup did not finish, see the output above" }

    Write-Output "`n=== Set up the user PC"
    $msg = Invoke-VmScript $vmNames[1] (Join-Path $here "userpc-setup.ps1") @{
        ServerIp = $serverIp
        Password = $password
    }
    if ($msg -notmatch "USER PC READY") { throw "user PC setup did not finish, see the output above" }

    Write-Output "`n=== Server (first-boot setup)"
    $r = Invoke-Az vm run-command invoke -g $ResourceGroup -n $vmNames[2] --command-id RunShellScript `
        --scripts "cloud-init status --wait >/dev/null; cat /var/log/oeleo-lab-ready; ls -l /srv/oeleo/raw" -o json
    Write-Output ($r.value | ForEach-Object { $_.message })

    if (-not $Online) {
        Write-Output "`n=== Block internet on the lab PC"
        Write-Params $true
        Invoke-Az deployment group create -g $ResourceGroup -n oeleo-lab-offline --template-file "$here/main.bicep" `
            --parameters "@$paramFile" -o none | Out-Null
    }
} finally {
    Remove-Item $paramFile, $work -Recurse -ErrorAction SilentlyContinue
}

Write-Output @"

=== oeleo lab is up
Lab PC   (oeleo, fake instrument): mstsc /v:$($publicIps[0])    users: labuser (operator), labadmin
User PC  (researcher):             mstsc /v:$($publicIps[1])    users: labuser, labadmin
Server   (RHEL 9, target):         ssh labadmin@$($publicIps[2])  files in /srv/oeleo/raw, share \\$serverIp\raw (user oeleo)
Same password everywhere. Lab PC internet: $(if ($Online) { 'on' } else { 'blocked' }).
All VMs shut down daily at 19:00 (W. Europe). Start them in the portal, or:
    az vm start -g $ResourceGroup --ids `$(az vm list -g $ResourceGroup --query "[].id" -o tsv)
Delete everything:  ./deploy.ps1 -Remove
"@
