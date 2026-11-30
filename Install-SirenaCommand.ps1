[CmdletBinding()]
param(
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$projectRoot = [IO.Path]::GetFullPath($PSScriptRoot).TrimEnd("\\")

function Normalize-PathEntry {
    param([AllowNull()][string]$Entry)

    if ([string]::IsNullOrWhiteSpace($Entry)) {
        return ""
    }
    try {
        return [IO.Path]::GetFullPath($Entry.Trim().Trim('"')).TrimEnd("\\")
    }
    catch {
        # Keep unrecognized PATH entries untouched; they might be intentionally
        # expandable or supplied by another tool.
        return $Entry.Trim().Trim('"').TrimEnd("\\")
    }
}

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
$entries = @($userPath -split ";" | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
$matchingEntries = @($entries | Where-Object {
    [string]::Equals((Normalize-PathEntry $_), $projectRoot, [StringComparison]::OrdinalIgnoreCase)
})

if ($Remove) {
    if ($matchingEntries.Count -eq 0) {
        Write-Host "Sirena is not present in the current user's PATH."
        exit 0
    }
    $remaining = @($entries | Where-Object {
        -not [string]::Equals((Normalize-PathEntry $_), $projectRoot, [StringComparison]::OrdinalIgnoreCase)
    })
    [Environment]::SetEnvironmentVariable("Path", ($remaining -join ";"), "User")
    Write-Host "Removed the Sirena project folder from the current user's PATH. Open a new terminal for the change to take effect."
    exit 0
}

if ($matchingEntries.Count -gt 0) {
    Write-Host "Sirena is already available from the current user's PATH. Open a new terminal and run: sirena"
    exit 0
}

$updatedPath = if ([string]::IsNullOrWhiteSpace($userPath)) { $projectRoot } else { "$userPath;$projectRoot" }
[Environment]::SetEnvironmentVariable("Path", $updatedPath, "User")
Write-Host "Added Sirena to the current user's PATH. Open a new terminal and run: sirena"
