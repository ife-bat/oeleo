# A fake battery cycler: writes measurement files into a folder, like an
# instrument PC does. Every few seconds it appends a data line to the current
# cell_NNN.res; every few minutes it starts a new file. It also writes a .txt
# file now and then, which oeleo should skip (it only copies .res).
#
#     powershell -File fake-instrument.ps1 -Folder C:\data\raw

param(
    [string]$Folder = "C:\data\raw",
    [int]$LineSeconds = 10,
    [int]$FileMinutes = 5
)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $Folder | Out-Null

$cell = 1
while ($true) {
    $name = "cell_{0:D3}.res" -f $cell
    $path = Join-Path $Folder $name
    Write-Output "$(Get-Date -Format s) writing $name"
    Add-Content $path "# fake cycler data for $name, started $(Get-Date -Format s)"
    $end = (Get-Date).AddMinutes($FileMinutes)
    $step = 0
    while ((Get-Date) -lt $end) {
        $step++
        $voltage = 3.0 + 1.2 * [math]::Abs([math]::Sin($step / 20))
        Add-Content $path ("{0}`t{1}`t{2:F4}" -f $step, (Get-Date -Format s), $voltage)
        Start-Sleep -Seconds $LineSeconds
    }
    Set-Content (Join-Path $Folder ("notes_{0:D3}.txt" -f $cell)) "operator notes, not a .res file"
    $cell++
}
