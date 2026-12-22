#Requires -Version 5.1
[CmdletBinding()]
param([switch]$Offline)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
$oldEnv = $env:UV_PROJECT_ENVIRONMENT
$oldOffline = $env:UV_OFFLINE
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $windowsHost = $env:OS -eq 'Windows_NT'
    if ($windowsHost) {
        $arch = $env:PROCESSOR_ARCHITECTURE
        if ($env:PROCESSOR_ARCHITEW6432) { $arch = $env:PROCESSOR_ARCHITEW6432 }
        $target = "Windows-$arch"
        $suffix = '.exe'
    } else {
        $target = "$(uname -s)-$(uname -m)"
        $suffix = ''
    }
    $row = Import-Csv -LiteralPath 'setup/uv.csv' | Where-Object { $_.platform -eq $target }
    if (!$row) { throw "Unsupported platform $target. See README.md." }
    foreach ($path in @('.cad', '.cad/venv')) {
        if ((Test-Path -LiteralPath $path) -and ((Get-Item -Force -LiteralPath $path).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Refusing to install into linked path $path"
        }
    }
    $cache = [IO.Directory]::CreateDirectory((Join-Path $root '.cad')).FullName
    $version = $row.version
    $uv = Join-Path $cache "uv-$version$suffix"
    if (!(Test-Path -LiteralPath $uv -PathType Leaf)) {
        $found = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found -and ((& $found.Source --version).Split(' ')[1] -eq $version)) {
            $uv = $found.Source
        } else {
            if ($Offline) { throw "uv $version isn't cached. Run setup online once." }
            $tmp = Join-Path $cache ([guid]::NewGuid().ToString())
            $wheel = "$tmp.whl"
            try {
                Write-Host "Downloading uv $version for $target"
                $downloaded = $false
                for ($attempt = 1; $attempt -le 3; $attempt++) {
                    try {
                        Invoke-WebRequest -UseBasicParsing -Uri $row.url -OutFile $wheel
                        $downloaded = $true
                        break
                    } catch {
                        if (Test-Path -LiteralPath $wheel) { Remove-Item -LiteralPath $wheel -Force }
                        if ($attempt -eq 3) { throw }
                        Write-Host "Download attempt $attempt failed; retrying..."
                        Start-Sleep -Seconds $attempt
                    }
                }
                if (!$downloaded) { throw 'uv download failed.' }
                if ((Get-FileHash -Algorithm SHA256 -LiteralPath $wheel).Hash -ne $row.sha256) {
                    throw 'uv checksum mismatch. Download discarded.'
                }
                Add-Type -AssemblyName System.IO.Compression.FileSystem
                $zip = [IO.Compression.ZipFile]::OpenRead($wheel)
                try {
                    $entry = $zip.GetEntry("uv-$version.data/scripts/uv$suffix")
                    [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $tmp)
                } finally { $zip.Dispose() }
                if (!$windowsHost) { & chmod 755 $tmp }
                Move-Item -LiteralPath $tmp -Destination $uv
            } finally {
                foreach ($path in @($wheel, $tmp)) {
                    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
                }
            }
        }
    }
    $env:UV_PROJECT_ENVIRONMENT = Join-Path $cache 'venv'
    $env:UV_OFFLINE = if ($Offline) { 'true' } else { 'false' }
    $pythonVersion = (Get-Content -LiteralPath '.python-version' -Raw).Trim()
    & $uv sync --locked --no-build --no-dev --python $pythonVersion
    if ($LASTEXITCODE -ne 0) { throw "uv sync failed ($LASTEXITCODE)." }
    if ($windowsHost) { & .\cad.cmd doctor --refresh-machine } else { & sh ./cad doctor --refresh-machine }
    if ($LASTEXITCODE -ne 0) { throw 'CAD verification failed. See the checks above.' }
} finally {
    $env:UV_PROJECT_ENVIRONMENT = $oldEnv
    $env:UV_OFFLINE = $oldOffline
    Pop-Location
}
