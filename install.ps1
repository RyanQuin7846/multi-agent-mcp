<#
.SYNOPSIS
  One-click Windows installer for multi-agent-mcp (Antigravity MCP Server + Orchestrator Skill + Agent Monitor UI).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1
#>
param(
  [string]$PythonPath = "",
  [string]$DeepSeekApiKey = "",
  [string]$TestRoot = "",
  [switch]$NonInteractive
)

$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerPy = Join-Path $RootDir "server.py"
$SkillRoot = Join-Path $RootDir "skill"
$TestPy = Join-Path $RootDir "tests\test_dispatcher.py"

$IsTest = [bool]$TestRoot
if ($IsTest) {
  New-Item -ItemType Directory -Force $TestRoot | Out-Null
  $HomeDir = (Resolve-Path $TestRoot).Path
  $NonInteractive = $true
} else {
  $HomeDir = $env:USERPROFILE
}

Write-Host "=== Multi-Agent MCP Installer (Windows) ===" -ForegroundColor Cyan
Write-Host "Repository directory: $RootDir"

function Find-RealPython {
  param([string]$Preferred)
  if ($Preferred -and (Test-Path -LiteralPath $Preferred -PathType Leaf)) {
    return (Resolve-Path -LiteralPath $Preferred).ProviderPath
  }

  $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
  if ($uvCmd) {
    $found = (& uv python find 2>$null | Select-Object -First 1)
    if ($found -and (Test-Path $found)) { return $found.Trim() }
  }

  $candidates = @()
  foreach ($name in @("python", "python3")) {
    $cmds = Get-Command $name -All -ErrorAction SilentlyContinue
    foreach ($c in $cmds) {
      if ($c.Source -and ($c.Source -notlike "*\WindowsApps\*") -and (Test-Path $c.Source)) {
        $candidates += $c.Source
      }
    }
  }
  foreach ($cand in $candidates) {
    $ver = (& $cand -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null)
    if ($ver -match "^3\.(\d+)$" -and [int]$Matches[1] -ge 10) {
      return $cand
    }
  }
  return $null
}

$PythonExe = Find-RealPython -Preferred $PythonPath
if (-not $PythonExe) {
  Write-Host "[ERROR] No usable Python 3.10+ found (WindowsApps stub skipped)." -ForegroundColor Red
  Write-Host "Please install Python 3.10+ or run: uv python install 3.13" -ForegroundColor Yellow
  exit 1
}
Write-Host "[OK] Python: $PythonExe" -ForegroundColor Green

$checks = @(
  @{ Name = "git";    Hint = "Install Git for Windows" },
  @{ Name = "claude"; Hint = "npm i -g @anthropic-ai/claude-code ; claude" },
  @{ Name = "codex";  Hint = "npm i -g @openai/codex ; codex login" },
  @{ Name = "agy";    Hint = "irm https://antigravity.google/cli/install.ps1 | iex ; agy" }
)
foreach ($chk in $checks) {
  $cmd = Get-Command $chk.Name -ErrorAction SilentlyContinue
  if ($cmd) {
    Write-Host "[OK] $($chk.Name): $($cmd.Source)" -ForegroundColor Green
  } else {
    Write-Host "[WARN] $($chk.Name) not found on PATH -> $($chk.Hint)" -ForegroundColor Yellow
  }
}

$GeminiConfigDir = Join-Path $HomeDir ".gemini\config"
$McpConfigPath = Join-Path $GeminiConfigDir "mcp_config.json"
New-Item -ItemType Directory -Force $GeminiConfigDir | Out-Null

$cfg = $null
if (Test-Path $McpConfigPath) {
  try {
    $cfg = Get-Content -Raw -Encoding UTF8 $McpConfigPath | ConvertFrom-Json
  } catch {
    $backup = "$McpConfigPath.bak.$(Get-Date -Format 'yyyyMMddHHmmss')"
    Copy-Item $McpConfigPath $backup
    Write-Host "[WARN] Existing mcp_config.json could not be parsed; backed up to $backup" -ForegroundColor Yellow
  }
}
if (-not $cfg) {
  $cfg = [PSCustomObject]@{ mcpServers = [PSCustomObject]@{} }
}
if (-not ($cfg.PSObject.Properties.Name -contains "mcpServers") -or -not $cfg.mcpServers) {
  $cfg | Add-Member -Force -NotePropertyName "mcpServers" -NotePropertyValue ([PSCustomObject]@{})
}

$existingKey = ""
if ($cfg.mcpServers.PSObject.Properties.Name -contains "multi-agent-dispatcher") {
  $oldSrv = $cfg.mcpServers."multi-agent-dispatcher"
  if ($oldSrv.env -and $oldSrv.env.DEEPSEEK_API_KEY) {
    $existingKey = [string]$oldSrv.env.DEEPSEEK_API_KEY
  }
}

if (-not $DeepSeekApiKey) {
  if ($existingKey -and $existingKey.StartsWith("sk-") -and $existingKey -ne "sk-your-deepseek-api-key") {
    $DeepSeekApiKey = $existingKey
    Write-Host "[OK] Preserved existing DEEPSEEK_API_KEY" -ForegroundColor Green
  } elseif ($NonInteractive) {
    $DeepSeekApiKey = "sk-your-deepseek-api-key"
  } else {
    $inputKey = Read-Host "Enter your DeepSeek API Key (sk-..., or leave empty to edit mcp_config.json later)"
    if ($inputKey) { $DeepSeekApiKey = $inputKey.Trim() } else { $DeepSeekApiKey = "sk-your-deepseek-api-key" }
  }
}

$serverEntry = [PSCustomObject]@{
  command = $PythonExe
  args    = @($ServerPy)
  env     = [PSCustomObject]@{
    DEEPSEEK_API_KEY        = $DeepSeekApiKey
    DEEPSEEK_MODEL          = "deepseek-chat"
    DEEPSEEK_REASONER_MODEL = "deepseek-reasoner"
    DEEPSEEK_EFFORT         = "medium"
    CLAUDE_MODEL            = ""
    CLAUDE_EFFORT           = "medium"
    CODEX_MODEL             = ""
    CODEX_EFFORT            = "medium"
    CLAUDE_BIN              = ""
    CODEX_BIN               = ""
    AGY_BIN                 = ""
  }
}

$cfg.mcpServers | Add-Member -Force -NotePropertyName "multi-agent-dispatcher" -NotePropertyValue $serverEntry
$jsonOut = $cfg | ConvertTo-Json -Depth 10
[System.IO.File]::WriteAllText($McpConfigPath, $jsonOut, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "[OK] Updated MCP config: $McpConfigPath" -ForegroundColor Green

function Install-SkillDir {
  param([string]$Name, [string]$DstParent)
  $src = Join-Path $SkillRoot $Name
  if (-not (Test-Path (Join-Path $src "SKILL.md"))) {
    Write-Host "[WARN] Skill source missing, skipped: $src" -ForegroundColor Yellow
    return
  }
  $dst = Join-Path $DstParent $Name
  New-Item -ItemType Directory -Force $DstParent | Out-Null
  if (Test-Path $dst) { Remove-Item -Recurse -Force $dst }
  Copy-Item -Recurse -Force $src $dst
  Get-ChildItem -Path $dst -Recurse -Force -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
  Write-Host "[OK] Installed skill (recursive): $dst" -ForegroundColor Green
}

$GeminiSkills = Join-Path $GeminiConfigDir "skills"
foreach ($n in @("multi-agent-orchestrator", "multi-agent-offline", "meeting-room-worker")) {
  Install-SkillDir -Name $n -DstParent $GeminiSkills
}
Install-SkillDir -Name "meeting-room-worker" -DstParent (Join-Path $HomeDir ".codex\skills")
Install-SkillDir -Name "meeting-room-worker" -DstParent (Join-Path $HomeDir ".claude\skills")

# magent CLI wrappers
$MagentPy = Join-Path $RootDir "scripts\magent.py"
$MagentBin = Join-Path $HomeDir ".magent\bin"
New-Item -ItemType Directory -Force $MagentBin | Out-Null
$cmdBody = "@echo off`r`n`"$PythonExe`" `"$MagentPy`" %*`r`nexit /b %ERRORLEVEL%`r`n"
$ps1Body = "& `"$PythonExe`" `"$MagentPy`" @args`r`nexit `$LASTEXITCODE`r`n"
[System.IO.File]::WriteAllText((Join-Path $MagentBin "magent.cmd"), $cmdBody, (New-Object System.Text.UTF8Encoding($false)))
[System.IO.File]::WriteAllText((Join-Path $MagentBin "magent.ps1"), $ps1Body, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "[OK] Installed magent wrapper: $MagentBin\magent.cmd" -ForegroundColor Green

if (-not $IsTest) {
  $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
  $parts = @()
  if ($userPath) { $parts = @($userPath -split ";" | Where-Object { $_ }) }
  if (-not ($parts | Where-Object { $_.TrimEnd("\") -ieq $MagentBin.TrimEnd("\") })) {
    $newPath = ($parts + $MagentBin) -join ";"
    [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    Write-Host "[OK] Added to user PATH (open a new terminal): $MagentBin" -ForegroundColor Green
  } else {
    Write-Host "[OK] User PATH already contains $MagentBin" -ForegroundColor Green
  }
}

if ($IsTest) {
  Write-Host "[SKIP] Unit tests skipped in -TestRoot mode (use scripts/verify_release.py)." -ForegroundColor Yellow
} else {
  Write-Host "`nRunning unit tests..." -ForegroundColor Cyan
  & $PythonExe $TestPy
  if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] Unit tests failed." -ForegroundColor Red
    exit $LASTEXITCODE
  }
}

Write-Host "`n=== Installation Complete ===" -ForegroundColor Green
Write-Host "1. Install and sign in to any missing CLIs noted with [WARN] above."
Write-Host "2. Restart Antigravity to load multi-agent-dispatcher and Agent Monitor."
Write-Host "3. Open Agent Monitor from the left sidebar or Aux Pane '+' menu, or run agent_doctor in chat."
