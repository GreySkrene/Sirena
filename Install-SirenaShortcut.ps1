[CmdletBinding()]
param(
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$projectRoot = $PSScriptRoot
$launcher = Join-Path $projectRoot "Start-Sirena.cmd"
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    throw "The launcher is missing: $launcher"
}

$shell = New-Object -ComObject WScript.Shell
$desktop = $shell.SpecialFolders("Desktop")
$shortcutPath = Join-Path $desktop "Sirena.lnk"

if ((Test-Path -LiteralPath $shortcutPath) -and -not $Force) {
    throw "A shortcut already exists at $shortcutPath. Re-run with -Force only if you want to replace it."
}

# This is deliberately a current-user desktop shortcut. No icon is set because
# the project has no existing generic launcher icon asset to reuse.
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $launcher
$shortcut.WorkingDirectory = $projectRoot
$shortcut.Description = "Open the local Sirena music listener"
$shortcut.Save()

Write-Host "Created current-user desktop shortcut: $shortcutPath"
