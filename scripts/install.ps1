# Install the `bb` launcher on Windows (PowerShell) and add it to the user PATH.
$ErrorActionPreference = "Stop"

$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$HomeDir = if ($env:BBKIT_HOME) { $env:BBKIT_HOME } else { Join-Path $env:USERPROFILE ".bbkit" }
$Bin = Join-Path $HomeDir "bin"
New-Item -ItemType Directory -Force -Path $Bin | Out-Null

$Py = (Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $Py) {
    Write-Error "python not found on PATH. Install Python 3 from python.org or 'winget install Python.Python.3.12'."
    exit 1
}

$cmd = @"
@echo off
set "PYTHONPATH=$Repo;%PYTHONPATH%"
"$Py" -m bbkit %*
"@
Set-Content -Path (Join-Path $Bin "bb.cmd") -Value $cmd -Encoding ASCII

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($null -eq $userPath) { $userPath = "" }
if ($userPath -notlike "*$Bin*") {
    [Environment]::SetEnvironmentVariable("Path", "$Bin;$userPath", "User")
    Write-Host "Added $Bin to your user PATH — open a new terminal to pick it up."
}

Write-Host ""
Write-Host "bbkit installed."
Write-Host "  launcher: $Bin\bb.cmd"
Write-Host "  next    : bb doctor"
