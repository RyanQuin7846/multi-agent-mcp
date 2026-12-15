# Multi-Agent MCP Dispatcher

[![MIT Licensed](https://img.shields.io/badge/license-MIT-brightgreen.svg?style=flat-square)](LICENSE)

English | [简体中文](README.zh-CN.md)

A zero-dependency Python 3.10+ MCP server (`server.py`) and Antigravity MCP App (**Agent Monitor**) that moves an orchestrator from one flagship agent doing everything to a coordinated team: it dispatches coding, debugging, testing, review, and blind benchmark tasks to **Claude Code CLI**, **OpenAI Codex CLI**, and the **DeepSeek API**. Built for Antigravity (Gemini) and other MCP clients coordinating multiple agent workers on local repositories.

## From single-agent limits to 1+1 > 2

### ⚠️ Single-agent pain points

- **Flagship is neither guaranteed nor economical**: sending every step to one flagship model burns 5h and weekly subscription quotas quickly without guaranteeing first-pass completion.
- **Strengths do not follow one leaderboard**: one model is stronger at coding and debugging, another at architecture and writing, and a lower-cost API handles bulk checks and drafts.
- **Self-review blind spots**: a model reviewing its own output misses defensive phrasing, subtle regressions, and edge cases that a different model family catches.
- **Serial bottleneck**: one agent works one thread at a time instead of fanning out independent tasks in parallel.

### 🔀 Why manual multi-agent stacking yields 1+1 < 2

Opening two chat windows on the same project and manually asking two agents to critique each other rarely produces 1+1 > 2. Without orchestration infrastructure, coordination friction cancels out the gains:

- **File and merge collisions** when parallel agents edit the same working tree.
- **Context loss and copy-paste fatigue** when shuttling critique back and forth across disconnected sessions.
- **Hype-driven routing** instead of measured performance on your own tasks.
- **Silent token and quota drain** from polling, verbose logs, and hitting 5h/weekly limits mid-run.
- **CLI and API wiring overhead** across separate tools, sandboxes, and external reference directories.

### 🚀 How multi-agent-mcp delivers 1+1 > 2

| Selling point | How multi-agent-mcp solves it |
| --- | --- |
| 🌳 **Isolated parallel execution** | `worktree_create` places each worker in `<repo>.worktrees/<worker>-<slug>` on `agent/<worker>/<slug>`; review via `worktree_diff`, clean up via `worktree_cleanup` (strict JSON booleans for `delete_branch` and `force`) |
| 🔁 **Same-thread cross-model revision** | `revise_task` feeds review comments back into the original worker session (`claude --resume`, `codex exec resume`), so another model family can critique and the author revises without losing context |
| 🏆 **Measured blind-test routing** | `blind_benchmark` runs 2–6 candidates on an identical prompt, shuffles anonymized outputs for a blind judge (default `deepseek` at `high` effort), and `check_benchmark` builds per-category leaderboards |
| ⚡ **Low-token async batching** | Fan out with `wait_seconds=0`, then wait in one call via `check_task(task_ids=[...], wait_seconds=...)` (defaults to `0` unless `wait_seconds` is passed); per-task output is truncated to 2500 chars (1200 in compact mode) |
| 📊 **Quota-aware auto-downgrade & recovery** | `get_quotas` + `auto_downgrade=true`: at `< 20%` (warning) and `<= 10%` (critical) remaining quota, Claude and Codex step down model tier and effort; DeepSeek uses CNY balance thresholds (`DEEPSEEK_WARN_CNY` / `DEEPSEEK_CRITICAL_CNY`). Subsequent dispatches or revisions re-evaluate and restore the requested tier after reset |
| 🔌 **Zero-dependency unified dispatch** | One Python 3.10+ stdlib MCP server wraps `claude -p --output-format json`, `codex exec --json`, and a directory-sandboxed DeepSeek tool loop whose file tools (`write_file`/`edit_file`) block writes to `.git`/`.gitmodules` and which mounts external `read_only_dirs` as `@ref1`/`@ref2` |

🖥️ **Zero-token Agent Monitor**: serves `ui/dist/monitor.html` at `aux_pane` and `global` entrypoints, tracking Gemini (`agy`), Codex, Claude, and DeepSeek quotas plus live task logs and benchmarks via app-only tools that consume zero LLM tokens. On Windows, native `agy` quota probes run inside a suspended single-process Job Object (`ActiveProcessLimit=1`) so internal update checks cannot spawn grandchild processes that flash a visible console window.

🧭 **Customizable orchestrator SOPs** (documentation, not training code):
- [skill/multi-agent-orchestrator/SKILL.md](skill/multi-agent-orchestrator/SKILL.md): contract-first boundaries, cross-family red-team review, and an iterative skill refinement workflow.
- [skill/multi-agent-offline/SKILL.md](skill/multi-agent-offline/SKILL.md): a condensed SOP for 32K small-context local models.

## Setup & Usage (Choose Your Edition)

<details open>
<summary><strong>🌱 Beginner Guide — Let your AI install, configure, and run it for you (click to collapse)</strong></summary>

You do not need to memorize terminal commands or JSON syntax. Copy the prompts below directly into **Antigravity (Gemini)** and let it handle the setup step by step.

### 1. What to prepare first

- **Antigravity** installed on your computer.
- At least one worker you plan to use: **Claude Code**, **OpenAI Codex**, or a **DeepSeek API key** (you can add the others anytime later).

### 2. Ask your Agent to install it

Send this prompt to your Agent:

```text
Clone https://github.com/RyanQuin7846/multi-agent-mcp.git to a local folder. On Windows, run `powershell -ExecutionPolicy Bypass -File .\install.ps1` (leave the DeepSeek API key empty during installation so I can fill it in myself). On macOS/Linux, check that Python 3.10+ and Git are installed and prepare the repo for MCP configuration.
```

### 3. Ask your Agent to finish configuration (fill in your DeepSeek key yourself)

Send this prompt to your Agent:

```text
Check ~/.gemini/config/mcp_config.json and make sure multi-agent-dispatcher points to my real Python 3.10+ executable (not the Windows Store WindowsApps stub) and the local server.py, and install the whole skill/multi-agent-orchestrator directory (including references/) into ~/.gemini/config/skills/multi-agent-orchestrator/. Do NOT ask me to paste my API key into chat — just open mcp_config.json for me so I can paste my DEEPSEEK_API_KEY myself.
```

> [!IMPORTANT]
> For security, always paste your real `DEEPSEEK_API_KEY` directly into `~/.gemini/config/mcp_config.json` yourself instead of sharing it in chat or committing it to Git.

### 4. Restart Antigravity & Quick start

After restarting Antigravity, copy and send any of these three prompts:

**Check health & open the live dashboard:**

```text
Run agent_doctor to verify my workers, and open the Agent Monitor panel.
```

**Run a multi-agent task with cross-model review:**

```text
Use multi-agent orchestration for this task: isolate code changes in a Git worktree, dispatch implementation to Codex or Claude, have a different model family review the diff, and revise in the same thread if needed.
```

**Blind-test which model is best for your task:**

```text
Run blind_benchmark on this prompt across my available workers and show me the unblinded scores.
```

### 5. Optional: Turn on silent daily auto-update (Windows)

Send this prompt to your Agent:

```text
Run `powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Install` in the multi-agent-mcp folder so it checks for updates silently once a day, and tell me how to uninstall it later if I want to turn it off.
```

### 6. Self-check & what the 12 tools do (plain English)

**Verify everything works** — send this prompt to your Agent:

```text
Run the unit tests in multi-agent-mcp and tell me if everything passes.
```

- **What the 12 tools do** (you never have to call them manually — your Agent picks them automatically):
  - **Check status & quotas**: `agent_doctor` (environment check), `get_quotas` (check remaining 5h/weekly quotas and DeepSeek balance), `open_monitor` (open the live visual dashboard).
  - **Keep parallel edits conflict-free**: `worktree_create` (give each worker its own isolated folder/branch), `worktree_diff` (inspect what a worker changed), `worktree_cleanup` (clean up after merging).
  - **Dispatch, wait & revise**: `dispatch_task` (assign work to Claude/Codex/DeepSeek), `check_task` (wait for one or several tasks together), `revise_task` (send review feedback back into the exact same worker chat), `cancel_task` (stop a running worker).
  - **Compare models objectively**: `blind_benchmark` (run an anonymized head-to-head test), `check_benchmark` (view your personal capability leaderboard).

</details>

<details>
<summary><strong>🛠️ Advanced / Manual Setup — Full configuration, environment variables & tool reference (click to expand)</strong></summary>

### Requirements

- **Python 3.10+** (stdlib only; zero third-party Python dependencies) and **Git**
- Optional worker CLIs / credentials:
  - **Claude Code CLI** (`claude` worker & quota): `npm i -g @anthropic-ai/claude-code` → `claude`
  - **OpenAI Codex CLI** (`codex` worker & quota): `npm i -g @openai/codex` → `codex login`
  - **Antigravity CLI (`agy`)** (Gemini quota card, Windows): `irm https://antigravity.google/cli/install.ps1 | iex` → `agy`
  - **DeepSeek API key** (`deepseek` worker & balance): `DEEPSEEK_API_KEY`

### Installation

**Windows one-click installer:**

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

> [!WARNING]
> `install.ps1` updates `%USERPROFILE%\.gemini\config\mcp_config.json`, **recursively copies whole skill directories** (including `references/`): `multi-agent-orchestrator`, `multi-agent-offline` and `meeting-room-worker` into `%USERPROFILE%\.gemini\config\skills\`, plus `meeting-room-worker` into `.codex\skills\` and `.claude\skills\`. It also generates the `magent` CLI wrapper `%USERPROFILE%\.magent\bin\magent.cmd` (idempotently appended to the user PATH; open a new terminal afterwards) and runs `tests/test_dispatcher.py`. Updating an existing `multi-agent-dispatcher` entry replaces it wholesale (preserving only `DEEPSEEK_API_KEY` and dropping other custom `env` keys). If `mcp_config.json` is unparseable, it is backed up as `.bak.*` and replaced with a fresh config containing only `multi-agent-dispatcher`.

Pass `-PythonPath` or `-DeepSeekApiKey` to override auto-detection. Pass `-TestRoot <dir>` (implies `-NonInteractive`) to install everything into an isolated directory without touching your real home, PATH, or running tests.

**`magent` CLI** (pure standard library; every command supports `--help` and `--json`):

```powershell
magent doctor                    # check .agent/BOARD.md, rejected.md, git status, worktrees
magent board init                # inside a Git repo only
magent board show --limit 20
magent board append --owner claude --text "short note (<=200 chars)"
magent reject add --id R-01 --title T --location L --reason R
magent diff-summary --limit 40
```

**Unified release verification** (tests + skill validation + isolated install + CLI smoke):

```bash
python scripts/verify_release.py
```

**Manual setup (Windows / macOS / Linux):**

```bash
git clone https://github.com/RyanQuin7846/multi-agent-mcp.git
```

Merge [mcp_config.example.json](mcp_config.example.json) into `~/.gemini/config/mcp_config.json` (see [Configuration](#configuration)), and optionally copy [skill/multi-agent-orchestrator/SKILL.md](skill/multi-agent-orchestrator/SKILL.md) or [skill/multi-agent-offline/SKILL.md](skill/multi-agent-offline/SKILL.md) into `~/.gemini/config/skills/<skill-name>/SKILL.md`.

### Configuration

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

Additional optional environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | OpenAI-compatible DeepSeek API base URL |
| `DEEPSEEK_MAX_STEPS` | `40` | Max tool-loop steps for the DeepSeek worker (`3`–`100`) |
| `CLAUDE_HIGH_MODEL`, `CODEX_HIGH_MODEL` | *(unset)* | Default model when `reasoning_effort` is `high`, `xhigh`, or `max` |
| `CLAUDE_FALLBACK_MODEL`, `CODEX_FALLBACK_MODEL`, `DEEPSEEK_FALLBACK_MODEL` | *(built-in ladder)* | Override target model for low-quota auto-downgrade |
| `QUOTA_WARN_PERCENT`, `QUOTA_CRITICAL_PERCENT` | `20.0`, `10.0` | Remaining 5h/weekly quota thresholds for warning and critical auto-downgrade |
| `DEEPSEEK_WARN_CNY`, `DEEPSEEK_CRITICAL_CNY` | `10.0`, `2.0` | DeepSeek CNY balance thresholds for warning and critical alerts |
| `MULTI_AGENT_STATE_DIR` | `.state/` | Directory for persisted task and benchmark state |
| `MULTI_AGENT_MONITOR_HTML` | `ui/dist/monitor.html` | Custom path to the compiled Agent Monitor UI bundle |
| `MULTI_AGENT_COMPACT_MODE` (`MCP_COMPACT_MODE`) | *(off)* | Set to `1`/`true`/`yes`/`on` to shrink tool schemas, default `wait_seconds` to `0`, and omit MCP App UI tools |

Credentials are read at runtime from environment variables or local CLI sessions; [.gitignore](.gitignore) excludes `.state/`, `mcp_config.json`, `.env`, and `.env.*`.

### Quick start

Restart Antigravity, run `agent_doctor`, open **Agent Monitor** (sidebar / aux pane `+` / `open_monitor`), and dispatch a task (call `worktree_create` first for code edits):

```json
{
  "worker": "deepseek",
  "prompt": "Summarize the MCP tools registered in server.py.",
  "working_dir": "/path/to/multi-agent-mcp",
  "sandbox_mode": "read-only",
  "wait_seconds": 0
}
```

Poll one `task_id` or a parallel `task_ids` batch with `check_task`, and send follow-up feedback to the same worker session with `revise_task`.

### Zero-token daily auto-update (Windows)

Register a windowless Windows Scheduled Task (`MultiAgentMCP-AutoUpdate`) that runs `scripts/auto_update.py` via `pythonw.exe` once a day (`git pull --ff-only` only when on `main` with a clean working tree, logging to `.state/auto_update.log`):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Install
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Status
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -RunNow
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Uninstall
```

### Testing

```bash
python3 -m unittest discover -s tests -v
```

### MCP tools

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

</details>

## License

Released under the [MIT License](LICENSE).

---

## Contributors

Built and evolved in a four-agent meeting-room workflow:

- **Google Gemini** — Team Lead & integration acceptance
- **OpenAI GPT / Codex** — Core backend, boundary tests, acting-lead convergence & release verification
- **Anthropic Claude** — Architecture design, installer & release gates, documentation
- **DeepSeek** — `magent` CLI, red-team boundary audits & contract round-trip tests
