[CmdletBinding()]
param(
    [ValidateRange(5, 120)]
    [int]$HealthTimeoutSeconds = 30,

    [switch]$Lan,

    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"

$projectRoot = $PSScriptRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$backend = Join-Path $projectRoot "backend"
$frontendIndex = Join-Path $projectRoot "frontend\dist\index.html"
$logDirectory = Join-Path $projectRoot "data\logs"
$appUrl = "http://127.0.0.1:8000"
$healthUrl = "$appUrl/api/health"
$authenticationStatusUrl = "$appUrl/api/auth/status"
$requiredApiRevision = 2
$serverRunDirectory = Join-Path $projectRoot "data\run"
$serverPidFile = Join-Path $serverRunDirectory "sirena.pid"

function Normalize-ProcessPath {
    # Some Windows hosts inject both `Path` and `PATH`. Start-Process copies
    # environment variables into a case-insensitive dictionary and aborts on
    # that duplicate. Replacing both variants with one equivalent value fixes
    # child-process startup without changing the effective search path.
    $processPath = [Environment]::GetEnvironmentVariable("PATH", "Process")
    if ($null -ne $processPath) {
        [Environment]::SetEnvironmentVariable("Path", $null, "Process")
        [Environment]::SetEnvironmentVariable("Path", $processPath, "Process")
    }
}

function Show-SirenaServerLogs {
    param(
        [Parameter(Mandatory = $true)]
        [string]$StandardOutputLog,

        [Parameter(Mandatory = $true)]
        [string]$StandardErrorLog
    )

    Write-Host "Sirena server logs:"
    Write-Host "  stderr: $StandardErrorLog"
    Write-Host "  stdout: $StandardOutputLog"

    foreach ($log in @($StandardErrorLog, $StandardOutputLog)) {
        if ((Test-Path -LiteralPath $log -PathType Leaf) -and (Get-Item -LiteralPath $log).Length -gt 0) {
            Write-Host ""
            Write-Host "Last server output from $log`:"
            Get-Content -LiteralPath $log -Tail 80
        }
    }
}

function Get-SirenaHealthResponse {
    try {
        return Invoke-RestMethod -Uri $healthUrl -Method Get -TimeoutSec 2 -ErrorAction Stop
    }
    catch {
        return $null
    }
}

function Test-SirenaCapability {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Health
    )

    if ($Health.status -ne "ok" -or $Health.service -ne "sirena") {
        return $false
    }
    try {
        return [int]$Health.api_revision -ge $requiredApiRevision
    }
    catch {
        return $false
    }
}

function Test-SirenaHealth {
    $response = Get-SirenaHealthResponse
    return $null -ne $response -and (Test-SirenaCapability -Health $response)
}

function Invoke-SirenaNetstat {
    $output = @(& "$env:SystemRoot\System32\netstat.exe" -ano -p tcp 2>$null)
    if ($LASTEXITCODE -ne 0) {
        return @()
    }
    return $output
}

function Get-NetstatPort8000ListenerOwnerIds {
    $output = @()
    try {
        # netstat is available to standard users in environments where the
        # Get-NetTCPConnection CIM provider denies listener enumeration.
        $output = @(Invoke-SirenaNetstat)
    }
    catch {
        return @()
    }

    if ($output.Count -eq 0) {
        return @()
    }

    $ownerIds = @()
    foreach ($line in $output) {
        $columns = @(([string]$line).Trim() -split "\s+")
        if ($columns.Count -ne 5 -or $columns[0] -ne "TCP" -or $columns[3] -ne "LISTENING") {
            continue
        }
        if ($columns[1] -notmatch ":(?<port>\d+)$" -or [int]$Matches.port -ne 8000) {
            continue
        }
        $ownerProcessId = 0
        if (-not [int]::TryParse($columns[4], [ref]$ownerProcessId) -or $ownerProcessId -le 0) {
            continue
        }
        $ownerIds += $ownerProcessId
    }
    return @($ownerIds | Select-Object -Unique)
}

function Get-Port8000ListenerOwnerIds {
    try {
        $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction Stop)
        return @($listeners | ForEach-Object { [int]$_.OwningProcess } | Select-Object -Unique)
    }
    catch {
        # This is an observation fallback only.  It does not confer authority
        # to terminate a process that was discovered from the port.
        return @(Get-NetstatPort8000ListenerOwnerIds)
    }
}

function Get-Port8000ListenerProcess {
    $ownerIds = @(Get-Port8000ListenerOwnerIds)
    if ($ownerIds.Count -ne 1) {
        return $null
    }
    try {
        return Get-Process -Id $ownerIds[0] -ErrorAction Stop
    }
    catch {
        return $null
    }
}

function Wait-ForPort8000ListenerProcess {
    param(
        [ValidateRange(1, 50)]
        [int]$RetryCount = 20,

        [ValidateRange(0, 1000)]
        [int]$RetryDelayMilliseconds = 100
    )

    # Uvicorn can answer its health check just before Windows makes the TCP
    # listener visible to Get-NetTCPConnection (or before Get-Process can open
    # its owner).  Retry only the observation; a missing or ambiguous identity
    # is never converted into permission to stop a process.
    for ($attempt = 0; $attempt -lt $RetryCount; $attempt += 1) {
        $listenerProcess = Get-Port8000ListenerProcess
        if ($null -ne $listenerProcess) {
            return $listenerProcess
        }
        if ($attempt -lt ($RetryCount - 1) -and $RetryDelayMilliseconds -gt 0) {
            Start-Sleep -Milliseconds $RetryDelayMilliseconds
        }
    }
    return $null
}

function Get-SirenaOwnedServer {
    if (-not (Test-Path -LiteralPath $serverPidFile -PathType Leaf)) {
        return $null
    }
    try {
        $record = Get-Content -LiteralPath $serverPidFile -Raw | ConvertFrom-Json -ErrorAction Stop
        $recordedRoot = [IO.Path]::GetFullPath([string]$record.project_root).TrimEnd("\\")
        $expectedRoot = [IO.Path]::GetFullPath($projectRoot).TrimEnd("\\")
        if (-not [string]::Equals($recordedRoot, $expectedRoot, [StringComparison]::OrdinalIgnoreCase)) {
            return $null
        }

        $listenerProcessId = [int]$record.listener_process_id
        $listenerStartedAt = [datetime]::Parse([string]$record.listener_process_started_at).ToUniversalTime()
        $listenerProcess = Get-Process -Id $listenerProcessId -ErrorAction Stop
        if ($listenerProcess.StartTime.ToUniversalTime().Ticks -ne $listenerStartedAt.Ticks) {
            return $null
        }

        $currentListener = Get-Port8000ListenerProcess
        if ($null -eq $currentListener -or $currentListener.Id -ne $listenerProcessId) {
            return $null
        }

        $launcherProcess = $null
        try {
            $launcherProcessId = [int]$record.launcher_process_id
            $launcherStartedAt = [datetime]::Parse([string]$record.launcher_process_started_at).ToUniversalTime()
            $candidate = Get-Process -Id $launcherProcessId -ErrorAction Stop
            if ($candidate.StartTime.ToUniversalTime().Ticks -eq $launcherStartedAt.Ticks) {
                $launcherProcess = $candidate
            }
        }
        catch {
            # The venv redirector can already have exited while its Python
            # child keeps serving. The verified listener remains safe to stop.
        }

        return [pscustomobject]@{
            ListenerProcess = $listenerProcess
            LauncherProcess = $launcherProcess
        }
    }
    catch {
        return $null
    }
}

function Remove-SirenaPidFile {
    param([int]$ExpectedListenerProcessId)

    if (-not (Test-Path -LiteralPath $serverPidFile -PathType Leaf)) {
        return
    }
    try {
        $record = Get-Content -LiteralPath $serverPidFile -Raw | ConvertFrom-Json -ErrorAction Stop
        if ([int]$record.listener_process_id -eq $ExpectedListenerProcessId) {
            Remove-Item -LiteralPath $serverPidFile -Force
        }
    }
    catch {
        # An invalid project-local marker never authorizes terminating a process.
    }
}

function Write-SirenaPidFile {
    param(
        [Parameter(Mandatory = $true)][int]$LauncherProcessId,
        [Parameter(Mandatory = $true)][datetime]$LauncherProcessStartedAt,
        [Parameter(Mandatory = $true)][object]$ListenerProcess
    )

    New-Item -ItemType Directory -Path $serverRunDirectory -Force | Out-Null
    $record = [ordered]@{
        launcher_process_id = $LauncherProcessId
        launcher_process_started_at = $LauncherProcessStartedAt.ToUniversalTime().ToString("o")
        listener_process_id = $ListenerProcess.Id
        listener_process_started_at = $ListenerProcess.StartTime.ToUniversalTime().ToString("o")
        project_root = [IO.Path]::GetFullPath($projectRoot)
    } | ConvertTo-Json -Compress
    $temporaryFile = "$serverPidFile.$PID.tmp"
    [IO.File]::WriteAllText($temporaryFile, $record, [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $temporaryFile -Destination $serverPidFile -Force
}

function Stop-OwnedSirenaServer {
    $ownedServer = Get-SirenaOwnedServer
    if ($null -eq $ownedServer) {
        return $false
    }
    $listenerProcess = $ownedServer.ListenerProcess
    Write-Host "Stopping API-incompatible Sirena listener process $($listenerProcess.Id) recorded by this project launcher."
    Stop-Process -Id $listenerProcess.Id -Force
    $listenerProcess.WaitForExit()

    $launcherProcess = $ownedServer.LauncherProcess
    if ($null -ne $launcherProcess -and $launcherProcess.Id -ne $listenerProcess.Id) {
        $launcherProcess.Refresh()
        if (-not $launcherProcess.HasExited) {
            Stop-Process -Id $launcherProcess.Id -Force
            $launcherProcess.WaitForExit()
        }
    }
    Remove-SirenaPidFile -ExpectedListenerProcessId $listenerProcess.Id
    return $true
}

function Invoke-LaunchedSirenaTaskkill {
    param([Parameter(Mandatory = $true)][int]$ProcessId)

    & "$env:SystemRoot\System32\taskkill.exe" /PID $ProcessId /T /F | Out-Null
    return $LASTEXITCODE
}

function Stop-LaunchedSirenaProcessTree {
    param([Parameter(Mandatory = $true)][System.Diagnostics.Process]$Process)

    $Process.Refresh()
    if ($Process.HasExited) {
        return
    }
    # The process object came directly from this launcher's Start-Process
    # invocation. /T covers the venv executable's Python child if Windows
    # assigns them distinct PIDs, without ever targeting a port occupant by
    # discovery alone.
    $taskkillExitCode = Invoke-LaunchedSirenaTaskkill -ProcessId $Process.Id
    if ($taskkillExitCode -ne 0) {
        # taskkill can be denied even for a venv process that this invocation
        # just created.  The Process object, rather than a rediscovered PID or
        # port owner, is the fallback's authority to terminate anything.
        Write-Warning "taskkill could not stop the Sirena process tree rooted at PID $($Process.Id) (exit code $taskkillExitCode). Stopping the exact launcher-created process instead."
        try {
            Stop-Process -InputObject $Process -Force -ErrorAction Stop
        }
        catch {
            throw "Could not stop the launcher-created Sirena process rooted at PID $($Process.Id) after taskkill failed (exit code $taskkillExitCode): $($_.Exception.Message)"
        }
    }

    if (-not $Process.WaitForExit(5000)) {
        throw "The launcher-created Sirena process rooted at PID $($Process.Id) did not exit after cleanup."
    }
    $Process.Refresh()
    if (-not $Process.HasExited) {
        throw "The launcher-created Sirena process rooted at PID $($Process.Id) is still running after cleanup."
    }

    # The port was confirmed free before this launch.  This is verification
    # only: even if another program raced us onto the port, it is never used
    # as a cleanup target.  A remaining listener means the failed launch did
    # not leave a state in which another safe Sirena launch can proceed.
    if (Test-Port8000Listener) {
        throw "A listener remains on port 8000 after stopping the launcher-created Sirena process. No port owner was terminated; inspect the listener before launching again."
    }
}

function Test-Port8000Listener {
    # A listener on any local address prevents Uvicorn from binding this port.
    # Use the same non-admin-capable identity lookup as startup cleanup.
    return @(Get-Port8000ListenerOwnerIds).Count -gt 0
}

function Test-Port8000NonLoopbackListener {
    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue)
    foreach ($listener in $listeners) {
        try {
            $address = [System.Net.IPAddress]::Parse([string]$listener.LocalAddress)
            # 0.0.0.0 and :: are intentionally accepted: they bind all interfaces.
            if (-not [System.Net.IPAddress]::IsLoopback($address)) {
                return $true
            }
        }
        catch {
            # An unparseable address cannot prove that the service is reachable
            # on the LAN, so it must not be reused for -Lan.
        }
    }
    return $false
}

function Test-SirenaLanAuthenticationRequired {
    try {
        $response = Invoke-RestMethod -Uri $authenticationStatusUrl -Method Get -TimeoutSec 2 -ErrorAction Stop
        return $response.required -eq $true
    }
    catch {
        return $false
    }
}

Normalize-ProcessPath

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "The project virtual environment is missing. Run .\Repair-Sirena.cmd -Repair, or follow README.md."
}
if (-not (Test-Path -LiteralPath $frontendIndex -PathType Leaf)) {
    throw "The frontend build is missing. Run .\Repair-Sirena.cmd -Repair, or run 'npm.cmd run build' from frontend."
}

$existingHealth = Get-SirenaHealthResponse
if ($null -ne $existingHealth -and (Test-SirenaCapability -Health $existingHealth)) {
    if ($Lan -and (-not (Test-SirenaLanAuthenticationRequired) -or -not (Test-Port8000NonLoopbackListener))) {
        throw "A healthy Sirena server is already running at $appUrl, but it is not confirmed as an authenticated LAN instance. Stop the existing instance, then run .\Start-Sirena.cmd -Lan."
    }
    Write-Host "Sirena is already healthy at $appUrl. Reusing the existing server."
    if (-not $NoBrowser) {
        Start-Process $appUrl
    }
    exit 0
}

if (Test-Port8000Listener) {
    if ($null -ne $existingHealth -and $existingHealth.status -eq "ok" -and $existingHealth.service -eq "sirena") {
        $reportedRevision = if ($null -eq $existingHealth.api_revision) { "missing" } else { [string]$existingHealth.api_revision }
        Write-Warning "The Sirena server on port 8000 is API-incompatible (reported revision $reportedRevision; this launcher requires $requiredApiRevision or newer)."
        if (Stop-OwnedSirenaServer) {
            Write-Host "The project-owned stale server was stopped. Starting the current Sirena backend."
            for ($attempt = 0; $attempt -lt 20 -and (Test-Port8000Listener); $attempt += 1) {
                Start-Sleep -Milliseconds 100
            }
        }
        else {
            throw "The incompatible Sirena server is not proven to be owned by this launcher (no matching $serverPidFile marker). Sirena will not terminate an unverified process on port 8000. Inspect it with 'Get-NetTCPConnection -State Listen -LocalPort 8000 | Select-Object LocalAddress, OwningProcess', stop the confirmed process manually, then run sirena again."
        }
    }
}

if (Test-Port8000Listener) {
    throw "Port 8000 is already occupied, but it is not a healthy Sirena server at $healthUrl. Stop the other process or choose a different port before launching Sirena."
}

$bindHost = if ($Lan) { "0.0.0.0" } else { "127.0.0.1" }
$lanModeValue = if ($Lan) { "true" } else { "false" }
if ($Lan) {
    Write-Host "Starting explicitly requested LAN mode on 0.0.0.0. Firewall configuration is unchanged."
}
else {
    Write-Host "Starting localhost-only Sirena."
}
Write-Host "Server failures will be summarized here."

New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
$launchTimestamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssfffZ")
$stdoutLog = Join-Path $logDirectory "sirena-$launchTimestamp-stdout.log"
$stderrLog = Join-Path $logDirectory "sirena-$launchTimestamp-stderr.log"
Write-Host "Server logs will be saved under $logDirectory."

# Start-Process inherits its environment. Set this only for the short launch
# window, then restore the caller's process environment without touching user
# or machine state.
$previousLanModeValue = [Environment]::GetEnvironmentVariable("SIRENA_LAN_MODE", "Process")
$serverProcess = $null
$serverProcessStartedAt = $null
$listenerProcess = $null
try {
    [Environment]::SetEnvironmentVariable("SIRENA_LAN_MODE", $lanModeValue, "Process")
    $serverProcess = Start-Process -FilePath $python -ArgumentList @(
        "-m", "uvicorn", "app.main:app", "--host", $bindHost, "--port", "8000"
    ) -WorkingDirectory $backend -RedirectStandardOutput $stdoutLog -RedirectStandardError $stderrLog -WindowStyle Hidden -PassThru
    $serverProcess.Refresh()
    $serverProcessStartedAt = $serverProcess.StartTime.ToUniversalTime()
}
finally {
    [Environment]::SetEnvironmentVariable("SIRENA_LAN_MODE", $previousLanModeValue, "Process")
}

$serverExitCode = $null
try {
    $deadline = (Get-Date).AddSeconds($HealthTimeoutSeconds)
    $healthy = $false
    while ((Get-Date) -lt $deadline) {
        if (Test-SirenaHealth) {
            if (-not $Lan -or ((Test-SirenaLanAuthenticationRequired) -and (Test-Port8000NonLoopbackListener))) {
                $healthy = $true
                break
            }
        }

        # The virtual-environment launcher can hand off to a distinct Python
        # listener process and exit before Uvicorn is ready. Health, rather
        # than the wrapper's lifetime, is the authoritative startup signal.
        Start-Sleep -Milliseconds 250
    }

    if (-not $healthy) {
        $serverProcess.Refresh()
        if (-not $serverProcess.HasExited) {
            Stop-LaunchedSirenaProcessTree -Process $serverProcess
        }
        Show-SirenaServerLogs -StandardOutputLog $stdoutLog -StandardErrorLog $stderrLog
        throw "Sirena did not become healthy within $HealthTimeoutSeconds seconds. The startup process was stopped."
    }

    $listenerProcess = Wait-ForPort8000ListenerProcess
    if ($null -eq $listenerProcess) {
        throw "Sirena reported healthy, but the launcher could not identify one process owning port 8000 after a bounded retry. Startup cleanup will stop only the launcher-created process tree; no unverified listener will be terminated."
    }
    Write-SirenaPidFile -LauncherProcessId $serverProcess.Id -LauncherProcessStartedAt $serverProcessStartedAt -ListenerProcess $listenerProcess

    Write-Host "Server logs: $stderrLog"
    if ($NoBrowser) {
        Write-Host "Sirena is ready at $appUrl"
    }
    else {
        Write-Host "Sirena is ready. Opening $appUrl"
        Start-Process $appUrl
    }

    # Keep this console responsible for Uvicorn. The finally block also stops
    # the child if PowerShell is interrupted, preventing an orphaned listener.
    Wait-Process -Id $listenerProcess.Id
    $listenerProcess.Refresh()
    $serverExitCode = $listenerProcess.ExitCode
    if ($serverExitCode -ne 0) {
        Show-SirenaServerLogs -StandardOutputLog $stdoutLog -StandardErrorLog $stderrLog
        throw "Sirena exited unexpectedly (exit code $serverExitCode)."
    }
}
finally {
    if ($null -ne $listenerProcess) {
        $listenerProcess.Refresh()
        if (-not $listenerProcess.HasExited) {
            Write-Host "Stopping Sirena listener process $($listenerProcess.Id)."
            Stop-Process -Id $listenerProcess.Id -Force
            $listenerProcess.WaitForExit()
        }
        Remove-SirenaPidFile -ExpectedListenerProcessId $listenerProcess.Id
    }
    if ($null -ne $serverProcess) {
        $serverProcess.Refresh()
        if (-not $serverProcess.HasExited) {
            Write-Host "Stopping Sirena launch process tree rooted at $($serverProcess.Id)."
            Stop-LaunchedSirenaProcessTree -Process $serverProcess
        }
    }
}

exit $serverExitCode
