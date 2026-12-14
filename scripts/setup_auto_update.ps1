<#
.SYNOPSIS
    Manage a zero-token, windowless daily Windows Scheduled Task that runs
    `git pull --ff-only` for multi-agent-mcp via pythonw.exe.

.EXAMPLES
    .\scripts\setup_auto_update.ps1 -Install
    .\scripts\setup_auto_update.ps1 -Install -Time "09:30"
    .\scripts\setup_auto_update.ps1 -RunNow
    .\scripts\setup_auto_update.ps1 -Status
    .\scripts\setup_auto_update.ps1 -Uninstall
#>

[CmdletBinding(DefaultParameterSetName = "Install")]
param(
    [Parameter(ParameterSetName = "Install")]
    [switch]$Install,

    [Parameter(ParameterSetName = "Install")]
    [string]$Time = "09:00",

    [Parameter(ParameterSetName = "Install")]
    [string]$PythonwPath = "",

    [Parameter(ParameterSetName = "RunNow")]
    [switch]$RunNow,

    [Parameter(ParameterSetName = "Status")]
    [switch]$Status,

    [Parameter(ParameterSetName = "Uninstall")]
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$TaskName = "MultiAgentMCP-AutoUpdate"
$RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ScriptPath = Join-Path $RepoDir "scripts\auto_update.py"
$LogPath = Join-Path $RepoDir ".state\auto_update.log"

function Resolve-Pythonw {
    param([string]$Override)
    if ($Override -and (Test-Path $Override)) {
        return (Resolve-Path $Override).Path
    }

    # 1. Reuse the exact pythonw.exe configured in ~/.gemini/config/mcp_config.json if available
    $mcpCfg = Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json"
    if (Test-Path $mcpCfg) {
        try {
            $json = Get-Content $mcpCfg -Raw -Encoding UTF8 | ConvertFrom-Json
            $cmd = $json.mcpServers.'multi-agent-dispatcher'.command
            if ($cmd -and (Test-Path $cmd) -and ($cmd -match "pythonw\.exe$")) {
                return (Resolve-Path $cmd).Path
            }
        } catch {
            # Ignore parse issues and continue fallback search
        }
    }

    # 2. Search uv managed python installations
    $uvRoot = Join-Path $env:APPDATA "uv\python"
    if (Test-Path $uvRoot) {
        $cand = Get-ChildItem $uvRoot -Filter "pythonw.exe" -Recurse -Depth 2 -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if ($cand) {
            return $cand.FullName
        }
    }

    # 3. Fallback to PATH (skip WindowsApps Store stub)
    $cmdInfo = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($cmdInfo -and $cmdInfo.Source -and ($cmdInfo.Source -notmatch "WindowsApps")) {
        return $cmdInfo.Source
    }

    throw "Could not locate a runnable pythonw.exe. Pass -PythonwPath explicitly."
}

if ($Uninstall) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "[OK] Uninstalled scheduled task '$TaskName'."
    } else {
        Write-Host "[INFO] Scheduled task '$TaskName' is not installed."
    }
    exit 0
}

if ($RunNow) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $existing) {
        throw "Scheduled task '$TaskName' is not installed. Run with -Install first."
    }
    Start-ScheduledTask -TaskName $TaskName
    Start-Sleep -Seconds 3
    $info = Get-ScheduledTaskInfo -TaskName $TaskName
    Write-Host "[OK] Triggered '$TaskName'. LastRunTime=$($info.LastRunTime), LastTaskResult=$($info.LastTaskResult)"
    if (Test-Path $LogPath) {
        Write-Host "--- Recent auto_update.log ---"
        Get-Content $LogPath -Tail 5
    }
    exit 0
}

if ($Status) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $existing) {
        Write-Host "[INFO] Scheduled task '$TaskName' is NOT installed."
        exit 0
    }
    $info = Get-ScheduledTaskInfo -TaskName $TaskName
    Write-Host "TaskName       : $TaskName"
    Write-Host "State          : $($existing.State)"
    Write-Host "NextRunTime    : $($info.NextRunTime)"
    Write-Host "LastRunTime    : $($info.LastRunTime)"
    Write-Host "LastTaskResult : $($info.LastTaskResult)"
    Write-Host "Action         : $($existing.Actions[0].Execute) $($existing.Actions[0].Arguments)"
    if (Test-Path $LogPath) {
        Write-Host "--- Recent auto_update.log ---"
        Get-Content $LogPath -Tail 5
    }
    exit 0
}

# Default: Install / Update scheduled task
if (-not (Test-Path $ScriptPath)) {
    throw "Updater script not found: $ScriptPath"
}
$pythonw = Resolve-Pythonw -Override $PythonwPath
$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$ScriptPath`"" -WorkingDirectory $RepoDir
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description "Zero-token, windowless daily git pull --ff-only updater for multi-agent-mcp." `
    -Force | Out-Null

$info = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Host "[OK] Installed scheduled task '$TaskName' (daily at $Time, StartWhenAvailable enabled)."
Write-Host "     Pythonw : $pythonw"
Write-Host "     Script  : $ScriptPath"
Write-Host "     NextRun : $($info.NextRunTime)"
