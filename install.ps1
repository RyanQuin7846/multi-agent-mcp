<#
.SYNOPSIS
  One-click Windows installer for multi-agent-mcp (Antigravity MCP Server + Orchestrator Skill + Agent Monitor UI).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1
#>
param(
  [string]$PythonPath = "",
  [string]$DeepSeekApiKey = ""
)

$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerPy = Join-Path $RootDir "server.py"
$SkillSrc = Join-Path $RootDir "skill\multi-agent-orchestrator\SKILL.md"
$TestPy = Join-Path $RootDir "tests\test_dispatcher.py"

Write-Host "=== Multi-Agent MCP Installer (Windows) ===" -ForegroundColor Cyan
Write-Host "Repository directory: $RootDir"

function Find-RealPython {
  param([string]$Preferred)
  if ($Preferred -and (Test-Path $Preferred)) { return $Preferred }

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

$GeminiConfigDir = Join-Path $env:USERPROFILE ".gemini\config"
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

$SkillDstDir = Join-Path $GeminiConfigDir "skills\multi-agent-orchestrator"
New-Item -ItemType Directory -Force $SkillDstDir | Out-Null
Copy-Item -Force $SkillSrc (Join-Path $SkillDstDir "SKILL.md")
Write-Host "[OK] Installed orchestrator skill: $SkillDstDir\SKILL.md" -ForegroundColor Green

Write-Host "`nRunning unit tests..." -ForegroundColor Cyan
& $PythonExe $TestPy
if ($LASTEXITCODE -ne 0) {
  Write-Host "[ERROR] Unit tests failed." -ForegroundColor Red
  exit $LASTEXITCODE
}

Write-Host "`n=== Installation Complete ===" -ForegroundColor Green
Write-Host "1. Install and sign in to any missing CLIs noted with [WARN] above."
Write-Host "2. Restart Antigravity to load multi-agent-dispatcher and Agent Monitor."
Write-Host "3. Open Agent Monitor from the left sidebar or Aux Pane '+' menu, or run agent_doctor in chat."
