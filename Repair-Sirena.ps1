[CmdletBinding()]
param(
    [switch]$Repair
)

$ErrorActionPreference = "Stop"

$projectRoot = $PSScriptRoot
$venvDirectory = Join-Path $projectRoot ".venv"
$python = Join-Path $venvDirectory "Scripts\python.exe"
$backend = Join-Path $projectRoot "backend"
$requirementsLock = Join-Path $backend "requirements.lock"
$frontend = Join-Path $projectRoot "frontend"
$frontendModules = Join-Path $frontend "node_modules"
$frontendBuild = Join-Path $frontend "dist\index.html"

function Invoke-CheckedCommand {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,

        [string[]]$Arguments = @(),

        [Parameter(Mandatory = $true)]
        [string]$Description
    )

    Write-Host $Description
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Description failed with exit code $LASTEXITCODE."
    }
}

function Get-PythonVersion {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,

        [string[]]$Arguments = @()
    )

    $versionOutput = & $FilePath @Arguments "-c" "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"
    if ($LASTEXITCODE -ne 0) {
        return $null
    }

    foreach ($line in @($versionOutput)) {
        $parsedVersion = $null
        if ([version]::TryParse("$line".Trim(), [ref]$parsedVersion)) {
            return $parsedVersion
        }
    }

    return $null
}

function Test-SupportedPythonVersion {
    param(
        [Parameter(Mandatory = $true)]
        [version]$Version
    )

    return $Version -ge [version]"3.12"
}

function Get-SupportedPythonLauncher {
    $pyLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($null -ne $pyLauncher) {
        # ``py -0p`` lists every installed interpreter with its executable path.
        # Try newest first, then ask that exact interpreter for its version rather
        # than trusting the launcher listing alone.
        $registeredInterpreters = & $pyLauncher.Source "-0p" 2>$null
        if ($LASTEXITCODE -eq 0) {
            $candidateVersions = foreach ($line in @($registeredInterpreters)) {
                if ("$line" -match "(?<!\d)(?<major>3)\.(?<minor>\d+)(?!\d)") {
                    [version]::new([int]$Matches.major, [int]$Matches.minor)
                }
            }

            foreach ($candidateVersion in @($candidateVersions | Sort-Object -Descending -Unique)) {
                if (-not (Test-SupportedPythonVersion -Version $candidateVersion)) {
                    continue
                }

                $launcherArguments = @("-$($candidateVersion.Major).$($candidateVersion.Minor)")
                $validatedVersion = Get-PythonVersion -FilePath $pyLauncher.Source -Arguments $launcherArguments
                if (
                    $null -ne $validatedVersion -and
                    (Test-SupportedPythonVersion -Version $validatedVersion) -and
                    $validatedVersion.Major -eq $candidateVersion.Major -and
                    $validatedVersion.Minor -eq $candidateVersion.Minor
                ) {
                    return [pscustomobject]@{
                        FilePath = $pyLauncher.Source
                        Arguments = $launcherArguments
                        Version = $validatedVersion
                    }
                }
            }
        }
    }

    # Keep the direct interpreter fallback for systems without the Python launcher
    # (or where it has no supported registered interpreter).
    $pythonLauncher = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($null -ne $pythonLauncher) {
        $validatedVersion = Get-PythonVersion -FilePath $pythonLauncher.Source
        if ($null -ne $validatedVersion -and (Test-SupportedPythonVersion -Version $validatedVersion)) {
            return [pscustomobject]@{
                FilePath = $pythonLauncher.Source
                Arguments = @()
                Version = $validatedVersion
            }
        }
    }

    return $null
}

if (-not (Test-Path -LiteralPath $requirementsLock -PathType Leaf)) {
    throw "Backend lock file is missing: $requirementsLock"
}
if (-not (Test-Path -LiteralPath (Join-Path $frontend "package-lock.json") -PathType Leaf)) {
    throw "Frontend package lock is missing: $(Join-Path $frontend 'package-lock.json')"
}

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    if (-not $Repair) {
        throw "The project virtual environment is missing. Re-run with -Repair to create it."
    }

    $pythonLauncher = Get-SupportedPythonLauncher
    if ($null -eq $pythonLauncher) {
        throw "Python 3.12 or newer was not found. Install it, then re-run this script with -Repair."
    }
    $venvArguments = @($pythonLauncher.Arguments) + @("-m", "venv", $venvDirectory)
    Write-Host "Using Python $($pythonLauncher.Version) to create the project virtual environment."
    Invoke-CheckedCommand -FilePath $pythonLauncher.FilePath -Arguments $venvArguments -Description "Creating the project virtual environment"
}

$npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
if ($null -eq $npm) {
    throw "npm.cmd was not found. Install the supported Node.js version before repairing the frontend."
}

if ($Repair) {
    # All writes stay under this project. This script never receives or modifies
    # a media-library path.
    Invoke-CheckedCommand -FilePath $python -Arguments @("-m", "pip", "install", "-r", $requirementsLock) -Description "Installing locked backend dependencies"
    Invoke-CheckedCommand -FilePath $python -Arguments @("-m", "pip", "install", "-e", $backend, "--no-deps") -Description "Installing the local backend package"

    Push-Location $frontend
    try {
        Invoke-CheckedCommand -FilePath $npm.Source -Arguments @("ci") -Description "Installing locked frontend dependencies"
        Invoke-CheckedCommand -FilePath $npm.Source -Arguments @("run", "build") -Description "Building the frontend"
    }
    finally {
        Pop-Location
    }
}

Invoke-CheckedCommand -FilePath $python -Arguments @("-c", "import fastapi, sqlalchemy, uvicorn") -Description "Checking backend Python dependencies"
Invoke-CheckedCommand -FilePath $python -Arguments @("-m", "pip", "check") -Description "Checking backend dependency consistency"

if (-not (Test-Path -LiteralPath $frontendModules -PathType Container)) {
    throw "Frontend dependencies are missing. Re-run with -Repair to install the locked dependency set."
}
Push-Location $frontend
try {
    Invoke-CheckedCommand -FilePath $npm.Source -Arguments @("ls", "--depth=0") -Description "Checking frontend dependency consistency"
}
finally {
    Pop-Location
}

if (-not (Test-Path -LiteralPath $frontendBuild -PathType Leaf)) {
    if ($Repair) {
        throw "The frontend build is still missing after repair: $frontendBuild"
    }
    throw "The frontend build is missing. Re-run with -Repair to create it."
}

Write-Host "Sirena validation completed. No media-library files were read or changed."
if (-not $Repair) {
    Write-Host "Validation mode made no changes. Use .\Repair-Sirena.cmd -Repair to recreate dependencies and the frontend build."
}
