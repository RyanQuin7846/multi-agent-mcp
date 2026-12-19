# Multi-Agent MCP Dispatcher

[![MIT Licensed](https://img.shields.io/badge/license-MIT-brightgreen.svg?style=flat-square)](LICENSE)

English | [简体中文](README.zh-CN.md)

Multi-Agent MCP Dispatcher lets Antigravity and other MCP clients send coding and review tasks to Claude Code CLI, OpenAI Codex CLI, or the DeepSeek API. It supports parallel work in Git worktrees, follow-up revisions in worker sessions, and blind benchmarks. Antigravity's Agent Monitor shows task activity and worker quotas.

## Requirements

- Python 3.10 or newer. The server and `magent` use the Python standard library.
- Git to clone the repository and use worktrees or `magent`'s repository commands.
- A client that supports stdio MCP. Use Antigravity for the Agent Monitor integration described here.
- At least one worker for task dispatch. Sign in to Claude Code (`claude`) or Codex (`codex`), or provide a DeepSeek API key.
- Windows PowerShell for the installer and the full release verification.

## Installation

```sh
git clone https://github.com/RyanQuin7846/multi-agent-mcp.git
```

On Windows, run the installer from the checkout.

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

> [!WARNING]
> The installer replaces the `multi-agent-dispatcher` config entry and any existing copies of the skills it installs. It reuses an existing non-placeholder DeepSeek key that starts with `sk-` if you leave the key unset. If it cannot parse `mcp_config.json`, it backs up the file and writes a fresh configuration.

The installer adds `magent` wrappers to your user PATH and runs `tests/test_dispatcher.py`. Open a new terminal to use the wrappers. Keep the checkout at its installed location because the config and wrappers point to files there.

## Configuration

For Antigravity, the installer writes `~/.gemini/config/mcp_config.json`. For manual setup, merge the `multi-agent-dispatcher` entry into your client's MCP configuration. Set `command` to your Python executable and `args` to a one-item array containing the absolute path to `server.py`. On Windows, use the Python executable's real path and avoid the WindowsApps alias. [MCP configuration example](mcp_config.example.json)

Set `DEEPSEEK_API_KEY` in the server entry's `env` only if you use DeepSeek. For worker executables outside PATH, set `CLAUDE_BIN` or `CODEX_BIN`. Set `AGY_BIN` if Agent Monitor needs an explicit path to `agy` for Gemini quota checks.

For Claude and Codex, the quota guard reads these optional settings from the server's `env`. The defaults mark remaining quota below 20% as a warning and at or below 10% as critical. [Quota guard source](dispatcher/quota.py)

| Quota window | Warning threshold (20%) | Critical threshold (10%) |
| --- | --- | --- |
| 5 hours | `QUOTA_WARN_PERCENT` | `QUOTA_CRITICAL_PERCENT` |
| 7 days | `QUOTA_WARN_PERCENT_7D` | `QUOTA_CRITICAL_PERCENT_7D` |

To install an Antigravity skill manually, copy its entire directory from [`skill/`](skill/) into `~/.gemini/config/skills/` so any bundled references are included.

## Quick start

Restart Antigravity or reload your client's MCP configuration. Call `agent_doctor` to check Python, Git, and worker setup. For a first task, call `dispatch_task` with the following arguments. Use the absolute path to your checkout for `working_dir`. If you configured Claude or Codex, set `worker` to `claude` or `codex`.

```json
{
  "worker": "deepseek",
  "prompt": "Summarize the MCP tools registered in server.py.",
  "working_dir": "/path/to/multi-agent-mcp",
  "sandbox_mode": "read-only",
  "wait_seconds": 0
}
```

Pass the returned `task_id` to `check_task` to read the result when the task finishes.

### magent CLI

From the root of the Git repository you want to coordinate in, initialize the shared board and check the repository status.

```powershell
magent board init
magent --json doctor
```

`board init` creates `.agent/BOARD.md` if absent. The JSON report includes the board, `.agent/rejected.md`, Git status, and worktrees. For a manual installation, invoke [`scripts/magent.py`](scripts/magent.py) with Python and the same arguments. Use `magent --help` to find board, rejection log, and diff summary commands.

## What it does

| MCP tools | Purpose |
| --- | --- |
| `agent_doctor`, `get_quotas` | Check environment and worker setup, or fetch quotas and DeepSeek balance with caching. |
| `worktree_create`, `worktree_diff`, `worktree_cleanup` | Create an isolated Git worktree, inspect changes, and remove the worktree when finished. |
| `dispatch_task`, `check_task`, `revise_task`, `cancel_task` | Start work, check one task or wait on a batch, send feedback to a resumable worker session, or cancel a running task. |
| `blind_benchmark`, `check_benchmark` | Compare worker configurations on one prompt with blind judging, then retrieve results or category rankings. Candidate `working_dir` values must resolve within the benchmark root. Write modes require non-overlapping candidate directories. |
| `open_monitor` | Open Agent Monitor in Antigravity. |

Agent Monitor also uses four app-only tools for snapshots, task details, benchmark details, and cancellation. Setting `MULTI_AGENT_COMPACT_MODE=1` in the server's environment shortens tool schemas and disables the monitor tools, including `open_monitor`. [MCP tool definitions](server.py)

## Documentation

- [Orchestrator skill](skill/multi-agent-orchestrator/SKILL.md) covers worktrees, cross-model review, and blind benchmarks.
- [Offline orchestrator skill](skill/multi-agent-offline/SKILL.md) covers orchestration with a small-context local model.
- [Meeting-room worker skill](skill/meeting-room-worker/SKILL.md) covers the shared board, rejected decisions, and review feedback.
- [Windows auto-update script](scripts/setup_auto_update.ps1) manages the optional daily fast-forward update task.

## Testing

On Windows, run release verification from the checkout.

```powershell
python scripts/verify_release.py
```

The four gates run the test suite, validate the orchestrator and meeting-room worker skills, check an isolated `install.ps1 -TestRoot` installation, and smoke-test `magent.cmd` inside and outside a Git repository. `--gates` selects comma-separated gate numbers. Include gate 3 when selecting gate 4. `--keep` retains the temporary directory. [Release verification script](scripts/verify_release.py)

## Credits

Google Gemini led integration acceptance. OpenAI GPT / Codex worked on the backend and release verification, Anthropic Claude on architecture, installation, and documentation, and DeepSeek on `magent` and boundary reviews.

## License

[MIT](LICENSE)
