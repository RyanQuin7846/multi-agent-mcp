# Multi-Agent MCP Dispatcher

[![MIT Licensed](https://img.shields.io/badge/license-MIT-brightgreen.svg?style=flat-square)](LICENSE)

English | [简体中文](README.zh-CN.md)

A zero-dependency Python 3.10+ MCP server (`server.py`) and Antigravity MCP App (**Agent Monitor**) that lets an orchestrator dispatch coding, debugging, testing, review, and blind benchmark tasks to **Claude Code CLI**, **OpenAI Codex CLI**, and the **DeepSeek API**. Built for Antigravity (Gemini) and other MCP clients coordinating multiple agent workers on local repositories.

## Requirements

- **Python 3.10+** (standard library only; no Python packages to install) and **Git**
- Optional worker CLIs and credentials, depending on which workers and quota cards you use:
  - **Claude Code CLI** (`claude` worker and Claude quota): `npm i -g @anthropic-ai/claude-code`, then run `claude` to sign in
  - **OpenAI Codex CLI** (`codex` worker and Codex quota): `npm i -g @openai/codex`, then run `codex login`
  - **Antigravity CLI (`agy`)** (Gemini quota card): on Windows PowerShell, run `irm https://antigravity.google/cli/install.ps1 | iex`, then run `agy` to sign in
  - **DeepSeek API key** (`deepseek` worker and balance): set `DEEPSEEK_API_KEY` in the MCP server environment
- **Node.js and npm** are only required when rebuilding the pre-built Agent Monitor UI bundle (`ui/dist/monitor.html`)

## Installation

### Windows one-click installer

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

> [!WARNING]
> `install.ps1` updates `%USERPROFILE%\.gemini\config\mcp_config.json`, overwrites `%USERPROFILE%\.gemini\config\skills\multi-agent-orchestrator\SKILL.md`, and runs `tests/test_dispatcher.py`. When updating an existing `multi-agent-dispatcher` entry, it replaces the entry wholesale (preserving only `DEEPSEEK_API_KEY` and dropping other custom `env` keys). If `mcp_config.json` is unparseable, it backs up the file as `.bak.*` and writes a fresh config containing only `multi-agent-dispatcher`.

Pass `-PythonPath` or `-DeepSeekApiKey` to override auto-detection.

### Manual setup (Windows, macOS, Linux)

1. Clone this repository:

   ```bash
   git clone https://github.com/RyanQuin7846/multi-agent-mcp.git
   ```

2. Add the server entry from [mcp_config.example.json](mcp_config.example.json) to `~/.gemini/config/mcp_config.json` (see [Configuration](#configuration)).
3. Optionally install an orchestrator skill into `~/.gemini/config/skills/`:
   - [skill/multi-agent-orchestrator/SKILL.md](skill/multi-agent-orchestrator/SKILL.md) for standard multi-agent orchestration
   - [skill/multi-agent-offline/SKILL.md](skill/multi-agent-offline/SKILL.md) for small-context local models

## Configuration

Merge the `multi-agent-dispatcher` block from [mcp_config.example.json](mcp_config.example.json) into `~/.gemini/config/mcp_config.json`, replacing the Python executable path, `server.py` path, and `DEEPSEEK_API_KEY`:

```json
{
  "mcpServers": {
    "multi-agent-dispatcher": {
      "command": "/path/to/python3",
      "args": [
        "/path/to/multi-agent-mcp/server.py"
      ],
      "env": {
        "DEEPSEEK_API_KEY": "sk-your-deepseek-api-key",
        "DEEPSEEK_MODEL": "deepseek-chat",
        "DEEPSEEK_REASONER_MODEL": "deepseek-reasoner",
        "DEEPSEEK_EFFORT": "medium",
        "CLAUDE_MODEL": "",
        "CLAUDE_EFFORT": "medium",
        "CODEX_MODEL": "",
        "CODEX_EFFORT": "medium",
        "CLAUDE_BIN": "",
        "CODEX_BIN": "",
        "AGY_BIN": ""
      }
    }
  }
}
```

> [!TIP]
> On Windows, point `command` to a real Python 3.10+ binary (for example from `uv python find`), not the `Microsoft\WindowsApps\python.exe` stub.

Additional optional environment variables read at runtime:

| Variable | Default | Purpose |
| --- | --- | --- |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | OpenAI-compatible DeepSeek API base URL |
| `DEEPSEEK_MAX_STEPS` | `40` | Max tool-loop steps for the DeepSeek worker (`3`–`100`) |
| `CLAUDE_HIGH_MODEL`, `CODEX_HIGH_MODEL` | *(unset)* | Default model when `reasoning_effort` is `high`, `xhigh`, or `max` |
| `CLAUDE_FALLBACK_MODEL`, `CODEX_FALLBACK_MODEL`, `DEEPSEEK_FALLBACK_MODEL` | *(built-in ladder)* | Override target model for low-quota auto-downgrade |
| `QUOTA_WARN_PERCENT`, `QUOTA_CRITICAL_PERCENT` | `20.0`, `10.0` | Remaining 5h/weekly quota thresholds for warning and critical auto-downgrade |
| `DEEPSEEK_WARN_CNY`, `DEEPSEEK_CRITICAL_CNY` | `10.0`, `2.0` | DeepSeek CNY balance thresholds for warning and critical alerts |
| `GEMINI_QUOTA_TTL_SECONDS` | `600` | Longer cache TTL (seconds) for `agy usage --json` to avoid frequent CLI spawns |
| `MULTI_AGENT_STATE_DIR` | `.state/` | Directory for persisted task and benchmark state |
| `MULTI_AGENT_MONITOR_HTML` | `ui/dist/monitor.html` | Custom path to the compiled Agent Monitor UI bundle |
| `MULTI_AGENT_COMPACT_MODE` (`MCP_COMPACT_MODE`) | *(off)* | Set to `1`/`true`/`yes`/`on` to shrink tool schemas, default `wait_seconds` to `0`, and omit MCP App UI tools |

Credentials are read at runtime from environment variables or local authenticated CLI sessions; [.gitignore](.gitignore) excludes `.state/`, `mcp_config.json`, `.env`, and `.env.*`.

## Quick start

1. Restart Antigravity to load `multi-agent-dispatcher`.
2. Run `agent_doctor` in chat to verify Python, Git, installed worker CLIs, and `DEEPSEEK_API_KEY`.
3. Open **Agent Monitor** from the left sidebar or the right auxiliary pane `+` menu (or call `open_monitor`).
4. Dispatch a task with `dispatch_task` (for code edits, call `worktree_create` first and pass its `worktree_path` as `working_dir`):

   ```json
   {
     "worker": "deepseek",
     "prompt": "Summarize the MCP tools registered in server.py.",
     "working_dir": "/path/to/multi-agent-mcp",
     "sandbox_mode": "read-only",
     "wait_seconds": 0
   }
   ```

5. Poll one `task_id` or a parallel `task_ids` batch with `check_task`, and send follow-up feedback to the same worker session with `revise_task`.

## What it does

- **Three-worker adapters**: drives `claude` (`claude -p --output-format json` with `--resume`), `codex` (`codex exec --json` with `codex exec resume`), and `deepseek` (OpenAI-compatible API with a directory-sandboxed tool loop that blocks writes to `.git`/`.gitmodules` and mounts external `read_only_dirs` as `@ref1`/`@ref2`).
- **Async parallel fan-out and same-thread revision**: dispatch multiple workers with `wait_seconds=0`, wait on a batch in one `check_task(task_ids=[...])` call, and resume the original worker thread with `revise_task`.
- **Sibling Git worktrees**: `worktree_create` places isolated worktrees at `<repo>.worktrees/<worker>-<slug>` on `agent/<worker>/<slug>` branches; `worktree_cleanup` requires JSON booleans for `delete_branch` and `force`.
- **Quota-aware auto-downgrade**: `dispatch_task` and `revise_task` default to `auto_downgrade=true`, checking the lower of the cached 5h and weekly remaining quota — at `< 20%` (warning), stepping down the model tier and reducing `high`/`xhigh`/`max` effort to `medium`; at `<= 10%` (critical), stepping down the model tier and reducing effort to `low`; and restoring the requested tier after reset.
- **Blind A/B benchmarking**: `blind_benchmark` runs 2–6 candidates on an identical prompt, shuffles anonymized outputs for a blind judge (default `deepseek` at `high` effort), and records per-category scores for `check_benchmark`.
- **Agent Monitor MCP App**: serves `ui/dist/monitor.html` at `aux_pane` and `global` entrypoints, tracking Gemini (`agy`), Codex, Claude, and DeepSeek quotas plus live task logs and benchmarks via app-only tools that consume zero LLM tokens. On Windows, native `agy` quota probes run inside a suspended single-process Job Object (`ActiveProcessLimit=1`) so internal update checks cannot flash a visible console window.

## Optional: Zero-token daily auto-update (Windows)

Register a windowless Windows Scheduled Task (`MultiAgentMCP-AutoUpdate`) that runs `scripts/auto_update.py` via `pythonw.exe` once a day (`git pull --ff-only` only when on `main` with a clean working tree, logging to `.state/auto_update.log`):

```powershell
# Install daily task (default 09:00, auto-catches up after boot if missed)
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Install

# Check status & recent log / run once now / uninstall
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Status
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -RunNow
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Uninstall
```

## Testing

```bash
python3 -m unittest discover -s tests -v
```

## MCP tools

| Tool | Description |
| --- | --- |
| `open_monitor` | Open the **Agent Monitor** MCP App UI (`view_mode`: `auto`, `compact`, or `full`) |
| `get_quotas` | Fetch cached 5h/weekly quotas (Gemini, Codex, Claude) and DeepSeek balance |
| `agent_doctor` | Verify `claude`, `codex`, `git`, Python, and DeepSeek API key configuration |
| `worktree_create` | Create an isolated Git worktree on an `agent/<worker>/<task_slug>` branch |
| `worktree_diff` | Inspect `git status`, changed files, and unified diff in a worktree |
| `worktree_cleanup` | Remove a worker worktree and optionally delete its `agent/*` branch |
| `dispatch_task` | Dispatch a task to `claude`, `codex`, or `deepseek` (sync or async) |
| `revise_task` | Resume an existing `task_id` in the same worker session with feedback |
| `check_task` | Poll one `task_id`, wait on a `task_ids` batch, or list recent tasks |
| `cancel_task` | Cancel a running worker task and terminate its subprocess |
| `blind_benchmark` | Run an anonymized blind benchmark across 2–6 worker configurations |
| `check_benchmark` | Inspect a `benchmark_id` or view the per-category capability leaderboard |

Four app-only tools (`monitor_snapshot`, `monitor_task_detail`, `monitor_benchmark_detail`, `monitor_cancel_task`) are hidden from the LLM via `_meta.ui.visibility = ["app"]` and called exclusively by the Agent Monitor UI.

## Customizing the Agent Monitor UI

To modify the UI (`ui/src/app.ts`) or replace the four avatar PNGs in `ui/assets/` (`gemini.png`, `codex.png`, `claude.png`, `deepseek.png`), rebuild the single-file bundle:

```bash
cd ui
npm install
npm run build
```

Close and reopen **Agent Monitor** to load the updated bundle.

## License

Released under the [MIT License](LICENSE).
