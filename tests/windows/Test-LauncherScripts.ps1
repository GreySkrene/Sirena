[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$scripts = @(
    "Start-Sirena.ps1",
    "Manage-Sirena.ps1",
    "Repair-Sirena.ps1",
    "Install-SirenaShortcut.ps1",
    "Install-SirenaCommand.ps1",
    "Restore-Sirena.ps1",
    "Start-Full-Scan.ps1",
    "Start-Sample-Scan.ps1"
)

foreach ($relativePath in $scripts) {
    $path = Join-Path $projectRoot $relativePath
    $tokens = $null
    $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
    if ($errors.Count -gt 0) {
        $details = $errors | ForEach-Object { $_.Message }
        throw "PowerShell syntax errors in $relativePath`: $($details -join '; ')"
    }
}

function Assert-Contains {
    param([string]$Path, [string]$Text)
    $content = Get-Content -LiteralPath $Path -Raw
    if (-not $content.Contains($Text)) {
        throw "Expected $Path to contain: $Text"
    }
}

function Assert-NotContains {
    param([string]$Path, [string]$Text)
    $content = Get-Content -LiteralPath $Path -Raw
    if ($content.Contains($Text)) {
        throw "Did not expect $Path to contain: $Text"
    }
}

$launcherPath = Join-Path $projectRoot "Start-Sirena.ps1"
Assert-Contains -Path $launcherPath -Text "/api/health"
Assert-Contains -Path $launcherPath -Text "Get-NetTCPConnection"
Assert-Contains -Path $launcherPath -Text "Wait-ForPort8000ListenerProcess"
Assert-Contains -Path $launcherPath -Text "netstat.exe"
Assert-Contains -Path $launcherPath -Text "Get-NetstatPort8000ListenerOwnerIds"
Assert-Contains -Path $launcherPath -Text "Test-SirenaHealth"
Assert-Contains -Path $launcherPath -Text "Wait-Process"
Assert-Contains -Path $launcherPath -Text "HealthTimeoutSeconds"
Assert-Contains -Path $launcherPath -Text '[switch]$Lan'
Assert-Contains -Path $launcherPath -Text '[switch]$NoBrowser'
Assert-Contains -Path $launcherPath -Text '"0.0.0.0"'
Assert-Contains -Path $launcherPath -Text "SIRENA_LAN_MODE"
Assert-Contains -Path $launcherPath -Text "/api/auth/status"
Assert-Contains -Path $launcherPath -Text "Test-Port8000NonLoopbackListener"
Assert-Contains -Path $launcherPath -Text 'SetEnvironmentVariable("SIRENA_LAN_MODE", $lanModeValue, "Process")'
Assert-Contains -Path $launcherPath -Text "RedirectStandardOutput"
Assert-Contains -Path $launcherPath -Text "RedirectStandardError"
Assert-Contains -Path $launcherPath -Text 'Join-Path $projectRoot "data\logs"'
Assert-Contains -Path $launcherPath -Text "Show-SirenaServerLogs"
Assert-Contains -Path $launcherPath -Text "Normalize-ProcessPath"
Assert-Contains -Path $launcherPath -Text '.\Repair-Sirena.cmd -Repair'
Assert-Contains -Path $launcherPath -Text '.\Start-Sirena.cmd -Lan'
Assert-Contains -Path $launcherPath -Text '[Environment]::SetEnvironmentVariable("Path", $null, "Process")'
Assert-Contains -Path $launcherPath -Text 'Get-Content -LiteralPath $log -Tail 80'
Assert-Contains -Path $launcherPath -Text "Stop-LaunchedSirenaProcessTree"
Assert-Contains -Path $launcherPath -Text "taskkill.exe"
Assert-Contains -Path $launcherPath -Text "Invoke-LaunchedSirenaTaskkill"
Assert-NotContains -Path $launcherPath -Text "Start-Sleep -Seconds 2"
Assert-NotContains -Path $launcherPath -Text "-NoNewWindow"
Assert-NotContains -Path $launcherPath -Text "New-NetFirewallRule"
Assert-NotContains -Path $launcherPath -Text "netsh"

$launcherCmdPath = Join-Path $projectRoot "Start-Sirena.cmd"
Assert-Contains -Path $launcherCmdPath -Text 'Start-Sirena.ps1" %*'

# Sample scans must resolve a root relative to the caller before switching to
# backend/. This preserves the explicitly requested root and prevents a failed
# scan from registering a backend-relative lookalike path.
$sampleScanPath = Join-Path $projectRoot "Start-Sample-Scan.ps1"
$sampleScanCmdPath = Join-Path $projectRoot "Start-Sample-Scan.cmd"
if (-not (Test-Path -LiteralPath $sampleScanCmdPath -PathType Leaf)) {
    throw "Sample scan command wrapper is missing: $sampleScanCmdPath"
}
Assert-Contains -Path $sampleScanCmdPath -Text 'Start-Sample-Scan.ps1" %*'
Assert-Contains -Path $sampleScanPath -Text "function Resolve-SampleLibraryRoot"
Assert-Contains -Path $sampleScanPath -Text '$resolvedLibraryRoot = Resolve-SampleLibraryRoot -Path $LibraryRoot'
Assert-Contains -Path $sampleScanPath -Text '"--root", $resolvedLibraryRoot'
$sampleScanContent = Get-Content -LiteralPath $sampleScanPath -Raw
if ($sampleScanContent.IndexOf('$resolvedLibraryRoot = Resolve-SampleLibraryRoot -Path $LibraryRoot') -gt $sampleScanContent.IndexOf('Push-Location')) {
    throw "Sample root must be resolved before the script changes to backend/."
}

function Get-SampleScanFunctionText {
    param([string]$Name)

    $sampleTokens = $null
    $sampleErrors = $null
    $sampleAst = [System.Management.Automation.Language.Parser]::ParseFile($sampleScanPath, [ref]$sampleTokens, [ref]$sampleErrors)
    $definition = $sampleAst.Find({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $Name }, $true)
    if ($null -eq $definition) {
        throw "Expected Start-Sample-Scan.ps1 to define $Name."
    }
    return $definition.Extent.Text
}

$sampleCallerDirectory = Join-Path ([IO.Path]::GetTempPath()) ("sirena-sample-root-test-" + [guid]::NewGuid().ToString("N"))
$sampleLibraryDirectory = Join-Path $sampleCallerDirectory "demo-library"
New-Item -ItemType Directory -Path $sampleLibraryDirectory -Force | Out-Null
try {
    . ([scriptblock]::Create((Get-SampleScanFunctionText -Name "Resolve-SampleLibraryRoot")))
    Push-Location $sampleCallerDirectory
    try {
        $resolvedSampleRoot = Resolve-SampleLibraryRoot -Path ".\demo-library"
    }
    finally {
        Pop-Location
    }
    if ($resolvedSampleRoot -ne [IO.Path]::GetFullPath($sampleLibraryDirectory)) {
        throw "Expected caller-relative sample root to resolve to $sampleLibraryDirectory, got $resolvedSampleRoot"
    }
    $missingRootRejected = $false
    try {
        [void](Resolve-SampleLibraryRoot -Path ".\missing-library")
    }
    catch {
        $missingRootRejected = $true
    }
    if (-not $missingRootRejected) {
        throw "Expected a missing sample root to be rejected before the scan runs."
    }
}
finally {
    Remove-Item -LiteralPath Function:\Resolve-SampleLibraryRoot -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $sampleCallerDirectory -Recurse -Force -ErrorAction SilentlyContinue
}

# The global `sirena` command is intentionally a very thin wrapper. It must
# locate the repository from its own location, then route start/stop/status
# through the reviewed manager rather than relying on the caller's directory.
$globalCommandPath = Join-Path $projectRoot "sirena.cmd"
if (-not (Test-Path -LiteralPath $globalCommandPath -PathType Leaf)) {
    throw "Global Sirena command wrapper is missing: $globalCommandPath"
}
Assert-Contains -Path $globalCommandPath -Text "%~dp0"
Assert-Contains -Path $globalCommandPath -Text 'Manage-Sirena.ps1" %*'
Assert-Contains -Path $globalCommandPath -Text "-ExecutionPolicy Bypass"

$managerPath = Join-Path $projectRoot "Manage-Sirena.ps1"
Assert-Contains -Path $managerPath -Text '[ValidateSet("start", "stop", "status")]'
Assert-Contains -Path $managerPath -Text "Get-ManagedSirenaServer"
Assert-Contains -Path $managerPath -Text "Get-Port8000ListenerOwnerIds"
Assert-Contains -Path $managerPath -Text "sirena.pid"
Assert-Contains -Path $managerPath -Text "Stop-Process -InputObject `$listener -Force"
Assert-Contains -Path $managerPath -Text "Start-Sirena.ps1"
Assert-Contains -Path $managerPath -Text '"unmanaged"'
Assert-NotContains -Path $managerPath -Text "Stop-Process -Id"
Assert-NotContains -Path $managerPath -Text "taskkill.exe"

# Status is always observational. Run it in a child host so the manager's
# explicit exit code cannot end this test script; accept running or stopped.
$managerOutput = @(& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $managerPath status 2>&1)
if ($LASTEXITCODE -notin @(0, 1)) {
    throw "Expected sirena status to finish with a running/stopped result, got exit code $LASTEXITCODE. Output: $($managerOutput -join ' ')"
}
if (-not (($managerOutput -join "`n") -match "Sirena:")) {
    throw "Expected sirena status to provide observable state. Output: $($managerOutput -join ' ')"
}

# Installing the command is an explicit, current-user-only convenience.  It
# may add this exact repository directory once, and -Remove reverses only that
# entry.  It must never replace a user's whole PATH with the repository path.
$commandInstallerPath = Join-Path $projectRoot "Install-SirenaCommand.ps1"
$commandInstallerCmdPath = Join-Path $projectRoot "Install-SirenaCommand.cmd"
if (-not (Test-Path -LiteralPath $commandInstallerCmdPath -PathType Leaf)) {
    throw "Sirena command installer wrapper is missing: $commandInstallerCmdPath"
}
Assert-Contains -Path $commandInstallerCmdPath -Text 'Install-SirenaCommand.ps1" %*'
Assert-Contains -Path $commandInstallerCmdPath -Text "-ExecutionPolicy Bypass"
Assert-Contains -Path $commandInstallerPath -Text '[switch]$Remove'
Assert-Contains -Path $commandInstallerPath -Text 'GetEnvironmentVariable("Path", "User")'
Assert-Contains -Path $commandInstallerPath -Text 'SetEnvironmentVariable("Path"'
Assert-Contains -Path $commandInstallerPath -Text '"User")'
Assert-Contains -Path $commandInstallerPath -Text '$projectRoot'
Assert-NotContains -Path $commandInstallerPath -Text 'SetEnvironmentVariable("Path", $projectRoot, "User")'
Assert-NotContains -Path $commandInstallerPath -Text 'SetEnvironmentVariable("Path", $null, "Machine")'
Assert-NotContains -Path $commandInstallerPath -Text 'SetEnvironmentVariable("Path", $null, "User")'

# A healthy response alone is not enough to reuse port 8000: the launcher must
# establish that it is the Sirena instance it owns before relying on its PID.
Assert-Contains -Path $launcherPath -Text "sirena.pid"
Assert-Contains -Path $launcherPath -Text "Test-SirenaCapability"
Assert-Contains -Path $launcherPath -Text "api_revision"
Assert-Contains -Path $launcherPath -Text "launcher_process_id"
Assert-Contains -Path $launcherPath -Text "launcher_process_started_at"
Assert-Contains -Path $launcherPath -Text "listener_process_id"
Assert-Contains -Path $launcherPath -Text "listener_process_started_at"
Assert-Contains -Path $launcherPath -Text "project_root"
Assert-Contains -Path $launcherPath -Text "Get-Process"
Assert-Contains -Path $launcherPath -Text "StartTime"
Assert-NotContains -Path $launcherPath -Text "Get-CimInstance Win32_Process"

function Get-LauncherFunctionText {
    param([string]$Name)

    $ast = [System.Management.Automation.Language.Parser]::ParseFile($launcherPath, [ref]$tokens, [ref]$errors)
    $definition = $ast.Find({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $Name }, $true)
    if ($null -eq $definition) {
        throw "Expected Start-Sirena.ps1 to define $Name."
    }
    return $definition.Extent.Text
}

# Exercise the revision gate directly without starting a server or touching a
# real PID marker.  A healthy-looking old server must not be reused.
$requiredApiRevision = 2
. ([scriptblock]::Create((Get-LauncherFunctionText -Name "Test-SirenaCapability")))
if (-not (Test-SirenaCapability -Health ([pscustomobject]@{ status = "ok"; service = "sirena"; api_revision = 2 }))) {
    throw "Expected the required Sirena API revision to be accepted."
}
if (Test-SirenaCapability -Health ([pscustomobject]@{ status = "ok"; service = "sirena"; api_revision = 1 })) {
    throw "An older Sirena API revision must not be reused."
}
if (Test-SirenaCapability -Health ([pscustomobject]@{ status = "ok"; service = "sirena" })) {
    throw "A health response without an API revision must not be reused."
}

# A taskkill failure must fall back only to the exact Process object returned
# from Start-Process.  Exercise that branch with a harmless worker process and
# a mocked taskkill result; no listener or port owner is ever used as a target.
$stopLaunchedTreeText = Get-LauncherFunctionText -Name "Stop-LaunchedSirenaProcessTree"
if (-not $stopLaunchedTreeText.Contains("Stop-Process -InputObject `$Process -Force")) {
    throw "Expected taskkill failure cleanup to stop the exact launcher-created Process object."
}
if ($stopLaunchedTreeText.Contains("Stop-Process -Id")) {
    throw "Fallback cleanup must not rediscover and terminate a process by PID."
}
. ([scriptblock]::Create((Get-LauncherFunctionText -Name "Invoke-LaunchedSirenaTaskkill")))
. ([scriptblock]::Create($stopLaunchedTreeText))
. ([scriptblock]::Create((Get-LauncherFunctionText -Name "Test-Port8000Listener")))

$script:taskkillFallbackUsed = $false
function Invoke-LaunchedSirenaTaskkill {
    param([Parameter(Mandatory = $true)][int]$ProcessId)

    return 5
}

function Stop-Process {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][System.Diagnostics.Process]$InputObject,
        [switch]$Force
    )

    $script:taskkillFallbackUsed = $true
    Microsoft.PowerShell.Management\Stop-Process @PSBoundParameters
}

function Test-Port8000Listener {
    return $false
}

$fallbackWorker = $null
try {
    $powerShellExecutable = (Get-Command powershell.exe -ErrorAction Stop).Source
    $fallbackWorker = Start-Process -FilePath $powerShellExecutable -ArgumentList @("-NoProfile", "-Command", "Start-Sleep -Seconds 30") -WindowStyle Hidden -PassThru
    Stop-LaunchedSirenaProcessTree -Process $fallbackWorker
    if (-not $script:taskkillFallbackUsed) {
        throw "Expected a failed taskkill to use the exact-process fallback."
    }
    $fallbackWorker.Refresh()
    if (-not $fallbackWorker.HasExited) {
        throw "Expected the taskkill fallback to stop the launcher-created worker process."
    }
}
finally {
    if ($null -ne $fallbackWorker) {
        try {
            $fallbackWorker.Refresh()
            if (-not $fallbackWorker.HasExited) {
                Microsoft.PowerShell.Management\Stop-Process -InputObject $fallbackWorker -Force -ErrorAction SilentlyContinue
            }
        }
        catch {
            # The test worker may already have exited.
        }
    }
    Remove-Item -LiteralPath Function:\Stop-Process -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath Function:\Invoke-LaunchedSirenaTaskkill -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath Function:\Test-Port8000Listener -ErrorAction SilentlyContinue
}

# Health can respond during the small Windows networking/process-observation
# window in which the listener PID is not yet available.  Verify that the
# launcher retries this read without inventing an identity when it stays
# ambiguous.
. ([scriptblock]::Create((Get-LauncherFunctionText -Name "Wait-ForPort8000ListenerProcess")))
$script:listenerLookupAttempts = 0
$script:retriedListener = [pscustomobject]@{ Id = 26188 }
function Get-Port8000ListenerProcess {
    $script:listenerLookupAttempts += 1
    if ($script:listenerLookupAttempts -lt 3) {
        return $null
    }
    return $script:retriedListener
}

$listenerAfterRetry = Wait-ForPort8000ListenerProcess -RetryCount 3 -RetryDelayMilliseconds 0
if ($null -eq $listenerAfterRetry -or $listenerAfterRetry.Id -ne 26188 -or $script:listenerLookupAttempts -ne 3) {
    throw "Expected listener identity lookup to retry through the transient post-health window."
}

function Get-Port8000ListenerProcess {
    return $null
}

if ($null -ne (Wait-ForPort8000ListenerProcess -RetryCount 2 -RetryDelayMilliseconds 0)) {
    throw "An unresolved listener identity must remain unverified after the bounded retry."
}

# Standard users can be denied the Get-NetTCPConnection CIM query even while
# netstat can read the same socket table.  The fallback accepts only exact TCP
# port-8000 LISTENING rows and preserves ambiguity instead of selecting a PID.
. ([scriptblock]::Create((Get-LauncherFunctionText -Name "Invoke-SirenaNetstat")))
. ([scriptblock]::Create((Get-LauncherFunctionText -Name "Get-NetstatPort8000ListenerOwnerIds")))
. ([scriptblock]::Create((Get-LauncherFunctionText -Name "Get-Port8000ListenerOwnerIds")))
. ([scriptblock]::Create((Get-LauncherFunctionText -Name "Test-Port8000Listener")))

$script:netstatRows = @(
    "  TCP    127.0.0.1:8000         0.0.0.0:0              LISTENING       26188",
    "  TCP    [::1]:8000             [::]:0                 LISTENING       26188",
    "  TCP    127.0.0.1:8001         0.0.0.0:0              LISTENING       30001",
    "  TCP    127.0.0.1:8000         127.0.0.1:55000        ESTABLISHED     26188"
)
function Get-NetTCPConnection {
    [CmdletBinding()]
    param([string]$State, [int]$LocalPort)

    throw [System.UnauthorizedAccessException]::new("Access denied")
}

function Invoke-SirenaNetstat {
    return $script:netstatRows
}

try {
    $netstatOwnerIds = @(Get-Port8000ListenerOwnerIds)
    if ($netstatOwnerIds.Count -ne 1 -or $netstatOwnerIds[0] -ne 26188) {
        throw "Expected the non-admin netstat fallback to retain the one exact listening PID."
    }
    if (-not (Test-Port8000Listener)) {
        throw "Expected port-occupancy detection to use the non-admin netstat fallback."
    }

    $script:netstatRows += "  TCP    0.0.0.0:8000           0.0.0.0:0              LISTENING       30002"
    $netstatOwnerIds = @(Get-Port8000ListenerOwnerIds)
    if ($netstatOwnerIds.Count -ne 2 -or $netstatOwnerIds -notcontains 26188 -or $netstatOwnerIds -notcontains 30002) {
        throw "Multiple netstat listener PIDs must remain ambiguous."
    }
}
finally {
    Remove-Item -LiteralPath Function:\Get-NetTCPConnection -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath Function:\Invoke-SirenaNetstat -ErrorAction SilentlyContinue
}

# The Windows venv launcher can be a parent redirector while the base-Python
# child owns port 8000. Verify that the marker keeps both identities, validates
# the listener identity rather than assuming they match, and removes only the
# matching listener marker.
$serverRunDirectory = Join-Path ([IO.Path]::GetTempPath()) ("sirena-launcher-test-" + [guid]::NewGuid().ToString("N"))
$serverPidFile = Join-Path $serverRunDirectory "sirena.pid"
$launcherStart = [datetime]::UtcNow.AddMinutes(-2)
$listenerStart = [datetime]::UtcNow.AddMinutes(-1)
$script:fakeLauncher = [pscustomobject]@{ Id = 46604; StartTime = $launcherStart }
$script:fakeListener = [pscustomobject]@{ Id = 26188; StartTime = $listenerStart }

. ([scriptblock]::Create((Get-LauncherFunctionText -Name "Write-SirenaPidFile")))
. ([scriptblock]::Create((Get-LauncherFunctionText -Name "Get-SirenaOwnedServer")))
. ([scriptblock]::Create((Get-LauncherFunctionText -Name "Remove-SirenaPidFile")))

function Get-Process {
    [CmdletBinding()]
    param([int]$Id)

    switch ($Id) {
        46604 { return $script:fakeLauncher }
        26188 { return $script:fakeListener }
        default { throw "Unexpected fake process ID $Id" }
    }
}

function Get-Port8000ListenerProcess {
    return $script:fakeListener
}

try {
    Write-SirenaPidFile -LauncherProcessId $script:fakeLauncher.Id -LauncherProcessStartedAt $launcherStart -ListenerProcess $script:fakeListener
    $ownedServer = Get-SirenaOwnedServer
    if ($null -eq $ownedServer -or $ownedServer.ListenerProcess.Id -ne 26188 -or $ownedServer.LauncherProcess.Id -ne 46604) {
        throw "Expected distinct venv launcher and listener PIDs to validate as one launcher-owned Sirena server."
    }

    $script:fakeListener = [pscustomobject]@{ Id = 26188; StartTime = $listenerStart.AddSeconds(1) }
    if ($null -ne (Get-SirenaOwnedServer)) {
        throw "A reused listener PID with a different start time must not validate."
    }

    $script:fakeListener = [pscustomobject]@{ Id = 26188; StartTime = $listenerStart }
    Remove-SirenaPidFile -ExpectedListenerProcessId 46604
    if (-not (Test-Path -LiteralPath $serverPidFile -PathType Leaf)) {
        throw "A launcher PID must not be able to remove a listener-owned marker."
    }
    Remove-SirenaPidFile -ExpectedListenerProcessId 26188
    if (Test-Path -LiteralPath $serverPidFile -PathType Leaf) {
        throw "Expected the matching listener PID to remove its marker."
    }
}
finally {
    Remove-Item -LiteralPath $serverRunDirectory -Recurse -Force -ErrorAction SilentlyContinue
}

$repairCmdPath = Join-Path $projectRoot "Repair-Sirena.cmd"
if (-not (Test-Path -LiteralPath $repairCmdPath -PathType Leaf)) {
    throw "Repair command wrapper is missing: $repairCmdPath"
}
Assert-Contains -Path $repairCmdPath -Text 'Repair-Sirena.ps1" %*'
Assert-Contains -Path $repairCmdPath -Text "-ExecutionPolicy Bypass"

$restoreCmdPath = Join-Path $projectRoot "Restore-Sirena.cmd"
if (-not (Test-Path -LiteralPath $restoreCmdPath -PathType Leaf)) {
    throw "Restore command wrapper is missing: $restoreCmdPath"
}
Assert-Contains -Path $restoreCmdPath -Text 'Restore-Sirena.ps1" %*'
Assert-Contains -Path $restoreCmdPath -Text "-ExecutionPolicy Bypass"

$restorePath = Join-Path $projectRoot "Restore-Sirena.ps1"
Assert-Contains -Path $restorePath -Text '[switch]$Confirm'
Assert-Contains -Path $restorePath -Text "app.restore_catalog"
Assert-Contains -Path $restorePath -Text "Stop Sirena"

$fullScanCmdPath = Join-Path $projectRoot "Start-Full-Scan.cmd"
if (-not (Test-Path -LiteralPath $fullScanCmdPath -PathType Leaf)) {
    throw "Full scan command wrapper is missing: $fullScanCmdPath"
}
Assert-Contains -Path $fullScanCmdPath -Text 'Start-Full-Scan.ps1" %*'
Assert-Contains -Path $fullScanCmdPath -Text "-ExecutionPolicy Bypass"

$fullScanPath = Join-Path $projectRoot "Start-Full-Scan.ps1"
Assert-Contains -Path $fullScanPath -Text '[switch]$Confirm'
Assert-Contains -Path $fullScanPath -Text 'app.full_scan'
Assert-Contains -Path $fullScanPath -Text 'SCAN-ALL-SONGS'
Assert-Contains -Path $fullScanPath -Text 'RegisteredRoot'
Assert-NotContains -Path $fullScanPath -Text 'SIRENA_ALLOW_FULL_SCAN'

$shortcutCmdPath = Join-Path $projectRoot "Install-SirenaShortcut.cmd"
if (-not (Test-Path -LiteralPath $shortcutCmdPath -PathType Leaf)) {
    throw "Shortcut command wrapper is missing: $shortcutCmdPath"
}
Assert-Contains -Path $shortcutCmdPath -Text 'Install-SirenaShortcut.ps1" %*'
Assert-Contains -Path $shortcutCmdPath -Text "-ExecutionPolicy Bypass"

$repairPath = Join-Path $projectRoot "Repair-Sirena.ps1"
Assert-Contains -Path $repairPath -Text '[switch]$Repair'
Assert-Contains -Path $repairPath -Text '"ci"'
Assert-Contains -Path $repairPath -Text '"run", "build"'
Assert-Contains -Path $repairPath -Text "No media-library files were read or changed"
Assert-Contains -Path $repairPath -Text '.\Repair-Sirena.cmd -Repair'
Assert-Contains -Path $repairPath -Text "Get-SupportedPythonLauncher"
Assert-Contains -Path $repairPath -Text '"-0p"'
Assert-Contains -Path $repairPath -Text "Test-SupportedPythonVersion"
Assert-NotContains -Path $repairPath -Text '@("-3.12") + $venvArguments'

function Get-RepairFunctionText {
    param([string]$Name)

    $ast = [System.Management.Automation.Language.Parser]::ParseFile($repairPath, [ref]$tokens, [ref]$errors)
    $definition = $ast.Find({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $Name }, $true)
    if ($null -eq $definition) {
        throw "Expected Repair-Sirena.ps1 to define $Name."
    }
    return $definition.Extent.Text
}

# Exercise only the interpreter-selection functions.  The fake launcher functions
# are never allowed to create a venv or invoke the real project environment.
. ([scriptblock]::Create((Get-RepairFunctionText -Name "Get-PythonVersion")))
. ([scriptblock]::Create((Get-RepairFunctionText -Name "Test-SupportedPythonVersion")))
. ([scriptblock]::Create((Get-RepairFunctionText -Name "Get-SupportedPythonLauncher")))

$script:fakePyListing = @(
    " -3.14-64 C:\\Python314\\python.exe",
    " -3.13-64 C:\\Python313\\python.exe",
    " -3.11-64 C:\\Python311\\python.exe"
)
$script:fakePyVersions = @{ "-3.14" = "3.11.9"; "-3.13" = "3.13.2" }
$script:fakePythonVersion = "3.13.4"
$script:pythonLauncherAvailable = $false

function py.exe {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
    $global:LASTEXITCODE = 0
    if ($Arguments -contains "-0p") {
        return $script:fakePyListing
    }
    return $script:fakePyVersions[$Arguments[0]]
}

function python.exe {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
    $global:LASTEXITCODE = 0
    return $script:fakePythonVersion
}

function Get-Command {
    [CmdletBinding()]
    param([Parameter(Position = 0)][string]$Name)

    switch ($Name) {
        "py.exe" { return [pscustomobject]@{ Source = "py.exe" } }
        "python.exe" {
            if ($script:pythonLauncherAvailable) {
                return [pscustomobject]@{ Source = "python.exe" }
            }
            return $null
        }
        default { return Microsoft.PowerShell.Core\Get-Command @PSBoundParameters }
    }
}

$selectedLauncher = Get-SupportedPythonLauncher
if ($selectedLauncher.FilePath -ne "py.exe" -or $selectedLauncher.Arguments.Count -ne 1 -or $selectedLauncher.Arguments[0] -ne "-3.13" -or $selectedLauncher.Version -ne [version]"3.13.2") {
    throw "Expected the validated newest supported py.exe interpreter (Python 3.13) to be selected."
}

$script:fakePyListing = @(" -3.11-64 C:\\Python311\\python.exe")
$script:pythonLauncherAvailable = $true
$selectedLauncher = Get-SupportedPythonLauncher
if ($selectedLauncher.FilePath -ne "python.exe" -or $selectedLauncher.Arguments.Count -ne 0 -or $selectedLauncher.Version -ne [version]"3.13.4") {
    throw "Expected supported python.exe to remain the fallback when py.exe has no supported interpreter."
}

$shortcutPath = Join-Path $projectRoot "Install-SirenaShortcut.ps1"
Assert-Contains -Path $shortcutPath -Text "WScript.Shell"
Assert-Contains -Path $shortcutPath -Text 'SpecialFolders("Desktop")'
Assert-Contains -Path $shortcutPath -Text "Start-Sirena.cmd"

$provisionPinPath = Join-Path $projectRoot "backend\app\provision_pin.py"
Assert-Contains -Path $provisionPinPath -Text '.\\Start-Sirena.cmd -Lan'

$testPath = Join-Path $projectRoot "Test-Sirena.ps1"
Assert-Contains -Path $testPath -Text '.\Repair-Sirena.cmd -Repair'

Write-Host "Launcher script syntax and static safety checks passed."
