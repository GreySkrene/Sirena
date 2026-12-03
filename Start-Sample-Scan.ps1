[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$LibraryRoot,

    [ValidateRange(1, 500)]
    [int]$SampleLimit = 25,

    [string]$SelectorSeed = "phase-0",

    [string]$DisplayName
)

$ErrorActionPreference = "Stop"
$projectPath = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonPath = Join-Path $projectPath ".venv\Scripts\python.exe"

function Resolve-SampleLibraryRoot {
    param(
        [Parameter(Mandatory = $true)]
        [ValidateNotNullOrEmpty()]
        [string]$Path
    )

    # Resolve while the caller's working directory is still active. The scan
    # process runs from backend/, so passing a relative path through unchanged
    # would otherwise register and inspect the wrong location.
    $resolvedPath = (Resolve-Path -LiteralPath $Path -ErrorAction Stop).Path
    if (-not (Test-Path -LiteralPath $resolvedPath -PathType Container)) {
        throw "Library root must be an existing directory: $Path"
    }
    return $resolvedPath
}

$resolvedLibraryRoot = Resolve-SampleLibraryRoot -Path $LibraryRoot

if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw "Python environment not found at $pythonPath. Create the project virtual environment first."
}

$arguments = @("-m", "app.sample_scan", "--root", $resolvedLibraryRoot, "--sample-limit", $SampleLimit, "--selector-seed", $SelectorSeed)
if ($DisplayName) {
    $arguments += @("--display-name", $DisplayName)
}

Push-Location (Join-Path $projectPath "backend")
$scanExitCode = 0
try {
    # This command is intentionally sample-only.  It writes catalog/report data
    # under the project and opens media under $LibraryRoot for reading only.
    & $pythonPath @arguments
    $scanExitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}
exit $scanExitCode
