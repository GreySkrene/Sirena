[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "status")]
    [string]$Action = "start",

    [ValidateRange(5, 120)]
    [int]$HealthTimeoutSeconds = 30,

    [switch]$Lan,

    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"

$projectRoot = [IO.Path]::GetFullPath($PSScriptRoot).TrimEnd("\\")
$appUrl = "http://127.0.0.1:8000"
$healthUrl = "$appUrl/api/health"
$requiredApiRevision = 2
$serverPidFile = Join-Path $projectRoot "data\run\sirena.pid"

function Get-SirenaHealth {
    try {
        return Invoke-RestMethod -Uri $healthUrl -Method Get -TimeoutSec 2 -ErrorAction Stop
    }
    catch {
        return $null
    }
}

function Test-SirenaCapability {
    param([AllowNull()][object]$Health)

    if ($null -eq $Health -or $Health.status -ne "ok" -or $Health.service -ne "sirena") {
        return $false
    }
    try {
        return [int]$Health.api_revision -ge $requiredApiRevision
    }
    catch {
        return $false
    }
}

function Get-NetstatPort8000ListenerOwnerIds {
    try {
        $lines = @(& "$env:SystemRoot\System32\netstat.exe" -ano -p tcp 2>$null)
        if ($LASTEXITCODE -ne 0) {
            return @()
        }
    }
    catch {
        return @()
    }
    $ownerIds = @()
    foreach ($line in $lines) {
        $columns = @(([string]$line).Trim() -split "\s+")
        if ($columns.Count -ne 5 -or $columns[0] -ne "TCP" -or $columns[3] -ne "LISTENING") {
            continue
        }
        if ($columns[1] -notmatch ":(?<port>\d+)$" -or [int]$Matches.port -ne 8000) {
            continue
        }
        $ownerId = 0
        if ([int]::TryParse($columns[4], [ref]$ownerId) -and $ownerId -gt 0) {
            $ownerIds += $ownerId
        }
    }
    return @($ownerIds | Select-Object -Unique)
}

function Get-Port8000ListenerOwnerIds {
    try {
        return @(Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction Stop |
            ForEach-Object { [int]$_.OwningProcess } | Select-Object -Unique)
    }
    catch {
        # Standard-user hosts can deny the CIM query. Netstat is read-only and
        # is used only to validate a marker, never to select a stop target.
        return @(Get-NetstatPort8000ListenerOwnerIds)
    }
}

function Get-ManagedSirenaServer {
    if (-not (Test-Path -LiteralPath $serverPidFile -PathType Leaf)) {
        return $null
    }
    try {
        $record = Get-Content -LiteralPath $serverPidFile -Raw | ConvertFrom-Json -ErrorAction Stop
        $recordedRoot = [IO.Path]::GetFullPath([string]$record.project_root).TrimEnd("\\")
        if (-not [string]::Equals($recordedRoot, $projectRoot, [StringComparison]::OrdinalIgnoreCase)) {
            return $null
        }

        $listenerId = [int]$record.listener_process_id
        $listenerStartedAt = [datetime]::Parse([string]$record.listener_process_started_at).ToUniversalTime()
        $listener = Get-Process -Id $listenerId -ErrorAction Stop
        if ($listener.StartTime.ToUniversalTime().Ticks -ne $listenerStartedAt.Ticks) {
            return $null
        }
        # The marker is not enough: confirm that this exact validated process
        # still owns the expected listener. A port-discovered process alone is
        # never considered project-managed and is never stopped.
        $ownerIds = @(Get-Port8000ListenerOwnerIds)
        if ($ownerIds.Count -ne 1 -or $ownerIds[0] -ne $listenerId) {
            return $null
        }

        $launcher = $null
        try {
            $launcherId = [int]$record.launcher_process_id
            $launcherStartedAt = [datetime]::Parse([string]$record.launcher_process_started_at).ToUniversalTime()
            $candidate = Get-Process -Id $launcherId -ErrorAction Stop
            if ($candidate.StartTime.ToUniversalTime().Ticks -eq $launcherStartedAt.Ticks) {
                $launcher = $candidate
            }
        }
        catch {
            # It is normal for the venv redirector to exit while Python keeps
            # serving. The validated listener is the only required identity.
        }
        return [pscustomobject]@{ ListenerProcess = $listener; LauncherProcess = $launcher }
    }
    catch {
        return $null
    }
}

function Remove-ManagedMarker {
    param([Parameter(Mandatory = $true)][int]$ExpectedListenerProcessId)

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
        # A malformed marker is left for explicit inspection; it grants no
        # stopping authority and is not a reason to touch any process.
    }
}

function Show-SirenaStatus {
    $health = Get-SirenaHealth
    $managed = Get-ManagedSirenaServer
    if (Test-SirenaCapability -Health $health) {
        $ownership = if ($null -ne $managed) { "managed" } else { "unmanaged" }
        Write-Host "Sirena: running ($ownership)"
        Write-Host "URL: $appUrl"
        Write-Host "API revision: $($health.api_revision)"
        if ($null -eq $managed) {
            Write-Host "Stop: not available; this command only stops a listener validated by this project's PID marker."
        }
        return 0
    }
    if ($null -ne $managed) {
        # This branch is defensive: a marked listener should answer the health
        # request. It remains safe to stop because both marker and listener
        # identity were validated above.
        Write-Host "Sirena: listener is managed but health is unavailable. Use 'sirena stop' to stop the validated managed listener."
        return 1
    }
    if (Test-Path -LiteralPath $serverPidFile -PathType Leaf) {
        Write-Host "Sirena: stopped or unmanaged (the project PID marker is stale or does not validate)."
    }
    else {
        Write-Host "Sirena: stopped."
    }
    Write-Host "Start with: sirena start"
    return 1
}

function Stop-ManagedSirenaServer {
    $managed = Get-ManagedSirenaServer
    if ($null -eq $managed) {
        $health = Get-SirenaHealth
        if (Test-SirenaCapability -Health $health) {
            Write-Host "Sirena is running but unmanaged. It was not stopped because its process is not validated by this project's PID marker."
            return 2
        }
        Write-Host "No validated managed Sirena listener is running."
        return 0
    }

    $listener = $managed.ListenerProcess
    Write-Host "Stopping validated managed Sirena listener PID $($listener.Id)."
    Stop-Process -InputObject $listener -Force -ErrorAction Stop
    [void]$listener.WaitForExit(10000)
    $listener.Refresh()
    if (-not $listener.HasExited) {
        throw "The validated managed Sirena listener did not exit. The PID marker was retained."
    }

    $launcher = $managed.LauncherProcess
    if ($null -ne $launcher -and $launcher.Id -ne $listener.Id) {
        try {
            # Stopping Uvicorn wakes the foreground Start-Sirena owner, which
            # can exit and clean its own marker before this branch runs.
            $launcher.Refresh()
            if (-not $launcher.HasExited) {
                Stop-Process -InputObject $launcher -Force -ErrorAction Stop
                [void]$launcher.WaitForExit(10000)
            }
        }
        catch {
            # An already-exited, previously validated launcher is not an
            # error and never justifies rediscovering another PID.
        }
    }
    Remove-ManagedMarker -ExpectedListenerProcessId $listener.Id
    Write-Host "Sirena stopped."
    return 0
}

switch ($Action) {
    "start" {
        $launcher = Join-Path $projectRoot "Start-Sirena.ps1"
        $arguments = @{ HealthTimeoutSeconds = $HealthTimeoutSeconds }
        if ($Lan) { $arguments.Lan = $true }
        if ($NoBrowser) { $arguments.NoBrowser = $true }
        & $launcher @arguments
        exit $LASTEXITCODE
    }
    "status" { exit (Show-SirenaStatus) }
    "stop" { exit (Stop-ManagedSirenaServer) }
}
