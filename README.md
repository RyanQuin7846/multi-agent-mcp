# Multi-Agent MCP Dispatcher

A zero-dependency Python MCP Server + Antigravity MCP App (**Agent Monitor**) that lets **Gemini (Antigravity Orchestrator)** directly dispatch coding, debugging, testing, and review tasks to **Claude Code CLI**, **OpenAI Codex CLI**, and **DeepSeek API** — with Git Worktree isolation, same-thread revision loops, tiered model/reasoning-effort control, and a live 4-agent quota dashboard.

---

## Features

- **Zero Python Dependencies**: Built purely with the Python 3.10+ standard library (fast startup, no `pip install` or `venv` headaches).
- **Unified 3-Worker Dispatch**:
  - **Claude (`claude`)**: Drives your subscription-authenticated Claude Code CLI (`claude -p --output-format json`), supporting `--resume` for same-thread revisions and `--model` / `--effort`.
  - **Codex (`codex`)**: Drives your subscription-authenticated OpenAI Codex CLI (`codex exec --json`), supporting `codex exec resume` for same-thread revisions and `-m` / `-c model_reasoning_effort=...`.
  - **DeepSeek (`deepseek`)**: Connects directly to the DeepSeek OpenAI-compatible API with a built-in **directory-sandboxed tool-calling coding loop** (`list_files`, `read_file`, `search_text`, `write_file`, `edit_file`, optional `run_command`) and persistent conversation history for same-thread revisions.
- **Tiered Model & Reasoning Effort Control**: Pass `model` and `reasoning_effort` (`low` / `medium` / `high` / `xhigh` / `max`) per task or set defaults in `mcp_config.json` — run routine work on `medium` to protect 5h/weekly quotas and escalate hard architecture/audit tasks to `high` (DeepSeek automatically switches to `deepseek-reasoner` on `high`+).
- **Async Parallel Fan-Out**: Dispatch multiple workers simultaneously (`wait_seconds=0`), poll with `check_task`, inspect changes with `worktree_diff`, and send review feedback back to the exact same worker session with `revise_task`.
- **Built-in Git Worktree Isolation**: Automatically creates isolated sibling worktrees (`<repo>.worktrees/<worker>-<slug>`) on `agent/<worker>/<slug>` branches so parallel agents never collide.
- **Native Antigravity MCP App (`Agent Monitor`)**:
  - Appears in both the **left sidebar (`global`)** and the **right auxiliary pane `+` menu (`aux_pane`)**;
  - Auto-switches into a sleek **Compact Mini Mode** when opened in the narrow side pane (4 color-coded 5h remaining bars + compact live task board), and expands to full 4-card 5h/7d view on wide screens;
  - Monitors **Gemini** (`agy usage --json`), **Codex** (`codex app-server`), **Claude** (OAuth usage + local JSONL fallback), and **DeepSeek** (`/user/balance`) with local caching and **zero Gemini token consumption** on refresh.

---

## Exposed MCP Tools

| Tool | Description |
| :--- | :--- |
| `open_monitor` | Open the **Agent Monitor** MCP App UI (sidebar & side-pane entrypoints) |
| `get_quotas` | Fetch live 5h/weekly quotas (Gemini, Codex, Claude) and DeepSeek balance |
| `agent_doctor` | Verify `claude`, `codex`, `git`, Python, and DeepSeek API key configuration |
| `worktree_create` | Create an isolated Git Worktree + `agent/<worker>/<slug>` branch |
| `worktree_diff` | Inspect `git status` and unified diff in a worker's worktree |
| `worktree_cleanup` | Remove a finished worktree (and optionally delete its `agent/*` branch) |
| `dispatch_task` | Dispatch a task to `claude`, `codex`, or `deepseek` (sync or async parallel) |
| `revise_task` | Resume the original worker thread with review feedback or test errors |
| `check_task` | Poll a specific `task_id` or list recent dispatched tasks |
| `cancel_task` | Terminate a running worker task |

*(Internal app-only tools `monitor_snapshot` and `monitor_cancel_task` are hidden from the LLM and called exclusively by the Agent Monitor UI.)*

---

## Prerequisites

- **Python 3.10+** and **Git**
- **Claude Code CLI** (optional, for `claude` worker & quota):
  ```bash
  npm install -g @anthropic-ai/claude-code
  claude   # complete subscription sign-in
  ```
- **OpenAI Codex CLI** (optional, for `codex` worker & quota):
  ```bash
  npm install -g @openai/codex
  codex login
  ```
- **Antigravity CLI (`agy`)** (optional, for Gemini 5h/weekly quota card):
  ```powershell
  # Windows PowerShell
  irm https://antigravity.google/cli/install.ps1 | iex
  agy      # complete sign-in, verify with: agy usage --json
  ```
- **DeepSeek API Key** (`sk-...`, optional, for `deepseek` worker & balance): create at https://platform.deepseek.com/api_keys

---

## Quick Start

### Option A: Windows One-Click Installer

Clone this repository, then run:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The script automatically locates your real Python 3.10+ interpreter, merges `multi-agent-dispatcher` into `%USERPROFILE%\.gemini\config\mcp_config.json` (preserving any existing MCP servers), installs the `multi-agent-orchestrator` Skill, and runs the unit test suite.

### Option B: Manual Setup (Windows / macOS / Linux)

1. **Configure MCP**: Merge [mcp_config.example.json](./mcp_config.example.json) into `~/.gemini/config/mcp_config.json`, replacing the Python path, `server.py` path, and `DEEPSEEK_API_KEY`:
   ```json
   {
     "mcpServers": {
       "multi-agent-dispatcher": {
         "command": "/path/to/python3",
         "args": ["/path/to/multi-agent-mcp/server.py"],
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
   > Windows tip: Avoid the `Microsoft\WindowsApps\python.exe` store stub; use a real Python path (e.g. from `uv python find` or your Python installation directory).

2. **Install the Orchestrator Skill** (optional, recommended):
   Copy `skill/multi-agent-orchestrator/SKILL.md` to `~/.gemini/config/skills/multi-agent-orchestrator/SKILL.md`.

3. **Restart Antigravity** and verify:
   - Ask Gemini: `Run agent_doctor to check all workers.`
   - Open **Agent Monitor** from the left sidebar or from the right auxiliary pane **`+` → `Agent Monitor`**.

---

## Customizing Agent Monitor UI & Avatars

The compiled single-file MCP App bundle is pre-built at `ui/dist/monitor.html` so end users **do not need Node.js or `npm install`** to run the server.

To customize avatars or UI styles:
1. Replace the PNG icons in `ui/assets/` (`gemini.png`, `codex.png`, `claude.png`, `deepseek.png`).
2. Rebuild the single-file bundle:
   ```bash
   cd ui
   npm install
   npm run build
   ```
3. Close and reopen the **Agent Monitor** view (no Antigravity restart needed for UI-only changes).

---

## Development & Testing

Run the zero-dependency unit and end-to-end test suite:

```bash
python3 tests/test_dispatcher.py
```

---

## Security & Privacy Notes

- Never commit your real `~/.gemini/config/mcp_config.json`, `.env`, or `.state/` directory (all ignored by `.gitignore`).
- This repository contains **zero hardcoded credentials, API keys, or local session logs**. Credentials are read at runtime solely from environment variables or local authenticated CLI sessions on your own machine.

## License

[MIT](./LICENSE)
