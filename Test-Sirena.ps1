[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$projectRoot = $PSScriptRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$backend = Join-Path $projectRoot "backend"
$frontend = Join-Path $projectRoot "frontend"
$frontendModules = Join-Path $frontend "node_modules"
$launcherChecks = Join-Path $projectRoot "tests\windows\Test-LauncherScripts.ps1"

function Invoke-CheckedCommand {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,

        [string[]]$Arguments = @(),

        [Parameter(Mandatory = $true)]
        [string]$Description
    )

    Write-Host "`n==> $Description"
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Description failed with exit code $LASTEXITCODE."
    }
}

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "The project virtual environment is missing: $python. Run .\Repair-Sirena.cmd -Repair first."
}
if (-not (Test-Path -LiteralPath $frontendModules -PathType Container)) {
    throw "Frontend dependencies are missing: $frontendModules. Run .\Repair-Sirena.cmd -Repair first."
}
if (-not (Test-Path -LiteralPath $launcherChecks -PathType Leaf)) {
    throw "Launcher checks are missing: $launcherChecks"
}

$npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
if ($null -eq $npm) {
    throw "npm.cmd was not found. Install the supported Node.js version before running verification."
}

Push-Location $backend
try {
    Invoke-CheckedCommand -FilePath $python -Arguments @("-m", "pytest", "-q") -Description "Running backend tests"
}
finally {
    Pop-Location
}

Push-Location $frontend
try {
    Invoke-CheckedCommand -FilePath $npm.Source -Arguments @("run", "test") -Description "Running frontend tests"
    Invoke-CheckedCommand -FilePath $npm.Source -Arguments @("run", "build") -Description "Building the frontend for production"
}
finally {
    Pop-Location
}

Invoke-CheckedCommand -FilePath (Join-Path $PSHOME "powershell.exe") -Arguments @(
    "-NoProfile",
    "-ExecutionPolicy",
    "Bypass",
    "-File",
    $launcherChecks
) -Description "Running launcher script checks"

Write-Host "`nSirena verification completed. No service was started and no media-library files were read or changed."
