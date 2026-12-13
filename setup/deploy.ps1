#Requires -Version 5.1
[CmdletBinding()]
param([string]$Destination = 'cad-workshop')
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$tool = Join-Path $PSScriptRoot 'release.py'
$fresh = !(Test-Path -LiteralPath $Destination)
if ($fresh) {
    & git clone --branch v0.17.0 -- https://github.com/wink-/cad-workshop.git $Destination
    if ($LASTEXITCODE -ne 0) { throw 'Git clone failed.' }
}
Push-Location -LiteralPath $Destination
try {
    if (!(Test-Path -LiteralPath '.git') -or !(Test-Path -LiteralPath 'setup/install.ps1')) {
        throw 'Choose a new destination or a cad-workshop Git checkout.'
    }
    $python = if ($env:OS -eq 'Windows_NT') { '.cad/venv/Scripts/python.exe' } else { '.cad/venv/bin/python' }
    if ($fresh -or !(Test-Path -LiteralPath $python)) { & ./setup/install.ps1 }
    if (!$fresh) {
        & $python -I -S $tool update
        if ($LASTEXITCODE -ne 0) { throw 'Workshop update failed.' }
    }
} finally {
    Pop-Location
}
