[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$RegisteredRoot,

    [switch]$Confirm
)

$ErrorActionPreference = "Stop"

if (-not $Confirm) {
    throw "A full scan reads every WAV in one registered root. Re-run with -Confirm after closing any Sirena server that uses this catalog."
}

$projectPath = $PSScriptRoot
$pythonPath = Join-Path $projectPath ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw "Python environment not found at $pythonPath. Create the project virtual environment first."
}

Push-Location (Join-Path $projectPath "backend")
$scanExitCode = 0
try {
    # The backend resolves only an existing catalog root ID or unambiguous label.
    # It performs no source-media writes and emits no per-file progress.
    & $pythonPath -m app.full_scan --root $RegisteredRoot --confirm "SCAN-ALL-SONGS"
    $scanExitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}
exit $scanExitCode
