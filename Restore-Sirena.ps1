[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ExportPath,

    [switch]$Confirm
)

$ErrorActionPreference = "Stop"

if (-not $Confirm) {
    throw "Restore is offline-only and replaces the configured catalog. Stop Sirena, then re-run with -Confirm."
}

$projectRoot = $PSScriptRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "The project virtual environment is missing: $python. Run .\Repair-Sirena.cmd -Repair first."
}

$resolvedExport = [System.IO.Path]::GetFullPath($ExportPath)
if (-not (Test-Path -LiteralPath $resolvedExport -PathType Leaf)) {
    throw "JSON catalog export was not found: $resolvedExport"
}

Push-Location (Join-Path $projectRoot "backend")
try {
    & $python -m app.restore_catalog --export $resolvedExport
    if ($LASTEXITCODE -ne 0) {
        throw "Catalog restore failed with exit code $LASTEXITCODE. The catalog was not replaced."
    }
}
finally {
    Pop-Location
}
