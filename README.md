# Multi-Agent MCP Dispatcher

[![MIT Licensed](https://img.shields.io/badge/license-MIT-brightgreen.svg?style=flat-square)](LICENSE)

English | [简体中文](README.zh-CN.md)

Multi-Agent MCP Dispatcher lets Antigravity and other MCP clients send coding and review tasks to Claude Code CLI, OpenAI Codex CLI, the DeepSeek API, or Gemini through the Antigravity CLI (`agy`). It supports parallel work in Git worktrees, follow-up revisions in worker sessions, and blind benchmarks. Antigravity's Agent Monitor shows task activity and worker quotas, and lets you sign off finished work.

- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Quick start](#quick-start)
- [What it does](#what-it-does)
- [Guide: sync skills and global rules across agents](#guide-sync-skills-and-global-rules-across-agents)
- [Documentation](#documentation)
- [Testing](#testing)

## Requirements

- Python 3.10 or newer. The server and `magent` use the Python standard library.
- Git to clone the repository and use worktrees or `magent`'s repository commands.
- A client that supports stdio MCP. Use Antigravity for the Agent Monitor integration described here.
- At least one worker for task dispatch. Sign in to Claude Code (`claude`), Codex (`codex`), or the Antigravity CLI (`agy`), or provide a DeepSeek API key.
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
> The installer replaces the whole `multi-agent-dispatcher` config entry, including any `env` settings you added, and any existing copies of the skills it installs. It reuses an existing non-placeholder DeepSeek key that starts with `sk-` if you leave the key unset. If it cannot parse `mcp_config.json`, it backs up the file and writes a fresh configuration.

The installer adds `magent` wrappers to your user PATH and runs `tests/test_dispatcher.py`. Open a new terminal to use the wrappers. Keep the checkout at its installed location because the config and wrappers point to files there.

The installer does not set `MULTI_AGENT_HOST_CLIENT`. Add it afterwards as described in [Host client and enabled workers](#host-client-and-enabled-workers).

## Configuration

For Antigravity, the installer writes `~/.gemini/config/mcp_config.json`. For manual setup, merge the `multi-agent-dispatcher` entry into your client's MCP configuration. Set `command` to your Python executable and `args` to a one-item array containing the absolute path to `server.py`. On Windows, use the Python executable's real path and avoid the WindowsApps alias. [MCP configuration example](mcp_config.example.json)

Set `DEEPSEEK_API_KEY` in the server entry's `env` only if you use DeepSeek. For executables outside PATH, set `CLAUDE_BIN`, `CODEX_BIN`, `AGY_BIN` (Gemini worker and quota checks), or `COLAB_BIN` (Colab balance).

### Host client and enabled workers

Set `MULTI_AGENT_HOST_CLIENT` to the client that runs this server, so it never dispatches tasks to itself. [Worker selection source](dispatcher/workers/base.py)

| Host | Value | Worker excluded |
| --- | --- | --- |
| Antigravity | `gemini` or `antigravity` | `gemini` |
| Claude Code | `claude` or `anthropic` | `claude` |
| Codex | `codex`, `openai`, or `chatgpt` | `codex` |
| Local model | `local` | None |

- `MULTI_AGENT_DISABLED_WORKERS` takes a comma-separated list of workers to turn off, such as `codex,deepseek`.
- The Gemini worker stays off while `MULTI_AGENT_HOST_CLIENT` is unset, unless you set `MULTI_AGENT_ENABLE_GEMINI_WORKER=1`. Setting that variable to `0` always turns it off.
- `agent_doctor` reports the resolved host, the enabled workers, and the disabled workers.

### Quota thresholds

For Claude, Codex, and Gemini, the quota guard reads these optional settings from the server's `env`. The defaults mark remaining quota below 20% as a warning and at or below 10% as critical. [Quota guard source](dispatcher/quota.py)

| Quota window | Warning threshold (20%) | Critical threshold (10%) |
| --- | --- | --- |
| 5 hours | `QUOTA_WARN_PERCENT` | `QUOTA_CRITICAL_PERCENT` |
| 7 days | `QUOTA_WARN_PERCENT_7D` | `QUOTA_CRITICAL_PERCENT_7D` |

DeepSeek uses its balance instead: `DEEPSEEK_WARN_CNY` (default 10) and `DEEPSEEK_CRITICAL_CNY` (default 2).

### Other settings

| Variable | Effect |
| --- | --- |
| `MULTI_AGENT_MAX_CONCURRENT_TASKS` | Concurrent task limit. The default is 3, and 0 or less removes the limit. |
| `MULTI_AGENT_ENFORCE_FANOUT` | Set to `1` to reject dispatches over the limit. By default they only return a warning. |
| `MULTI_AGENT_PRESETS_FILE` | JSON file that overrides fields of the built-in role presets. |
| `MULTI_AGENT_STATE_DIR` | Task state directory. The default is `.state` in the checkout. |
| `MULTI_AGENT_COMPACT_MODE` | Set to `1` to shorten tool schemas and disable the monitor tools, including `open_monitor`. |
| `MULTI_AGENT_LOCALE` | Default display language for Agent Monitor (`en`, `zh`, or `ja`; defaults to `en`). Also used for reports unless overridden below. |
| `MULTI_AGENT_REPORT_LOCALE` | Report and blind-benchmark language (`en`, `zh`, or `ja`; defaults to `zh` when neither locale variable is set). Locked per task across revisions. |

To install an Antigravity skill manually, copy its entire directory from [`skill/`](skill/) into `~/.gemini/config/skills/` so any bundled references are included.

## Quick start

Restart Antigravity or reload your client's MCP configuration. Call `agent_doctor` to check Python, Git, and worker setup. For a first task, call `dispatch_task` with the following arguments. Use the absolute path to your checkout for `working_dir`. If you configured another worker, set `worker` to `claude`, `codex`, or `gemini`.

```json
{
  "worker": "deepseek",
  "prompt": "Summarize the MCP tools registered in server.py.",
  "working_dir": "/path/to/multi-agent-mcp",
  "sandbox_mode": "read-only",
  "wait_seconds": 0
}
```

Pass the returned `task_id` to `check_task` to read the result when the task finishes. After reviewing it, call `ack_task` with the `task_id` and the current `round`, or sign off in Agent Monitor.

### magent CLI

From the root of the Git repository you want to coordinate in, initialize the shared board and check the repository status.

```powershell
magent board init
magent --json doctor
```

`board init` creates `.agent/BOARD.md` if absent. The `doctor` report includes the board, `.agent/rejected.md`, Git status, and worktrees. It exits with 1 if it finds a problem.

| Command | Purpose |
| --- | --- |
| `magent doctor` | Check the board, rejection log, Git status, and worktrees. |
| `magent board init` | Create the board from a template. Safe to run again. |
| `magent board show --limit 60` | Print the end of the board. |
| `magent board append --owner TeamLead --text "..."` | Append one timestamped line of up to 200 characters. |
| `magent board archive --keep 10` | Move older log lines to `.agent/archive/BOARD-YYYYMMDD.md`. |
| `magent reject add --id R-001 --title "..." --location "..." --reason "..."` | Record a rejected idea. `--reopen` adds a condition for revisiting it. |
| `magent reject list` | List rejected ideas. |
| `magent diff-summary --base main` | Print a short Git status and diff summary. |
| `magent preset list`, `magent preset show reviewer` | Inspect role presets with their resolved model and effort. |
| `magent stats --last 10` | Summarize pass rate, revisions, latency, tokens, and cost for recent tasks. |
| `magent why <task_id>` | Explain a task's latest round: status, quota decision, concurrency decision, usage, and failure category. |

Every command accepts `--json` and `--repo PATH`. `stats` and `why` also accept `--state-dir PATH`. For a manual installation, invoke [`scripts/magent.py`](scripts/magent.py) with Python and the same arguments.

## What it does

| MCP tools | Purpose |
| --- | --- |
| `agent_doctor`, `get_quotas` | Check environment and worker setup, or fetch quotas and DeepSeek balance with caching. |
| `worktree_create`, `worktree_diff`, `worktree_cleanup` | Create an isolated Git worktree, inspect changes, and remove the worktree when finished. |
| `dispatch_task`, `check_task`, `revise_task`, `cancel_task` | Start work, check one task or wait on a batch, send feedback to a resumable worker session, or cancel a running task. |
| `ack_task` | Sign off a finished task, or withdraw the sign-off with `acked=false`. |
| `blind_benchmark`, `check_benchmark` | Compare worker configurations on one prompt with blind judging, then retrieve results or category rankings. |
| `open_monitor` | Open Agent Monitor in Antigravity. |

Agent Monitor also uses six app-only tools for snapshots, task details, change summaries, sign-off, benchmark details, and cancellation. [MCP tool definitions](server.py)

### Dispatch checks

`dispatch_task` checks a request before starting a worker. [Dispatch source](dispatcher/manager.py)

| Check | Result |
| --- | --- |
| `model` is empty or contains a colon | Rejected. Pass the model and `reasoning_effort` separately. |
| `working_dir`, `read_only_dirs`, or `context_files` is missing or unreadable | Rejected. Invalid reference directories and context files are listed together. |
| `requires_shell=true` with `deepseek` | Rejected. Choose another worker. |
| A DeepSeek prompt appears to ask for commands or tests | Allowed, with a note in `preflight_warnings`. |
| `full-access` with reference paths that look like original documents, such as a OneDrive folder | Allowed, with a warning to use a copy. |

### Role presets

Pass `role` instead of `worker` to use a preset. An explicit `worker`, `model`, or `reasoning_effort` overrides it. [Preset source](dispatcher/presets.py)

| Role | Default worker | Tier | Sandbox |
| --- | --- | --- | --- |
| `architect` | `claude` | S3 | `workspace-write` |
| `implementer` | `codex` | S2 | `workspace-write` |
| `reviewer` | `claude` | S2 | `read-only` |
| `scout` | `deepseek` | S1 | `read-only` |

A dispatch cannot exceed its role's sandbox limit, so `reviewer` and `scout` always stay read-only.

### Quota downgrade and recovery

Tiers run from S3 (strongest) to S1 (cheapest). With `auto_downgrade` on, which is the default, a warning moves a task down one tier and a critical level moves it to S1. S1 tasks stay where they are. The next dispatch or revision after the quota recovers uses the model and effort you originally requested. If a quota is fully used up, the call returns `quota_exhausted` with the reset time and any workers that still have capacity.

Benchmarks never downgrade. They refuse to start at a critical quota unless you pass `confirm_critical_quota=true`.

### Reports and acceptance checks

[AGENTS.md](AGENTS.md) defines one report format for all workers: seven fields in a fixed order, at most 25 lines, starting with `结论:` (or `Conclusion:` in English). `dispatch_task` automatically injects this compact template from [`dispatcher/report_format.py`](dispatcher/report_format.py) for `claude`, `codex`, and `gemini` (skipped for blind benchmarks to keep judge JSON clean, and for DeepSeek which already enforces it), and `revise_task` appends a one-line reminder keeping the task's original report language.

| Field | Content |
| --- | --- |
| `结论` / `Conclusion` / `結論` | One-line conclusion |
| `状态` / `Status` / `状態` | Status, task ID, round, and baseline commit |
| `做了什么` / `Changes` / `実施内容` | What was done (plus up to 3 optional `Autonomous decision` sub-bullets for writable tasks) |
| `改动文件` / `Files` / `変更ファイル` | Changed files |
| `验收证据` / `Verification` / `検証結果` | Commands run, exit codes, and scope check |
| `遗留问题` / `Open issues` / `残課題` | Open issues |
| `待裁决` / `Pending` / `要判断` | Decisions needed |

Pass up to eight checks in `acceptance` to add a numbered `[AC-1]` to `[AC-n]` list to the prompt. `check_task` then returns `ac_gate`, which shows any number the report did not cite on the same line as `exit <code>` or `未执行` / `Not run` / `未実行`. The parser also tolerates optional Markdown bold or bullet prefixes in the first 25 lines.

> [!IMPORTANT]
> `ac_gate` only checks the report's format. Exit codes are reported by the worker, so rerun the commands before you sign off.

### Sign-off and recovery

- **Sign-off applies to one round.** `ack_task` requires the current round number and rejects running tasks. A new `revise_task` round clears the earlier sign-off.
- **Interrupted tasks include a recovery hint.** If the server stops during a task, `check_task` tells you to inspect the working directory first. It then recommends `revise_task` if the session can be resumed, or a new dispatch if it cannot.

### Credential redaction

Prompts, feedback, displayed logs, and board entries are filtered for private keys, `KEY`/`TOKEN`/`SECRET`/`PASSWORD` assignments, common API key prefixes, and bearer tokens. Inherited variables ending in `_API_KEY`, `_TOKEN`, `_SECRET`, or `_PASSWORD` are withheld from worker subprocesses. Filtering relies on patterns, so keep secrets out of prompts and pass only the environment variable name. [Redaction source](dispatcher/credentials.py)

### Agent Monitor

- **Interface:** The design follows Apple's Human Interface Guidelines, with Liquid Glass effects on floating layers, light and dark themes, and support for reduced motion, reduced transparency, and higher contrast.
- **Languages:** Switch instantly between English (`EN`), Simplified Chinese (`中文`), and Japanese (`日本語`) from the header without losing open drawer state. Saved choice in `localStorage` takes precedence over `MULTI_AGENT_LOCALE` and the browser language.
- **Task board:** Tasks appear under Running, Needs Decision, To Review, and Done. The narrow side pane groups Needs Decision and To Review into one to-do filter. Plain task titles are used directly without forced category prefixes; completed non-benchmark tasks missing a valid report header show a format badge.
- **Live polling & elapsed timer:** The panel polls every 10s while tasks are running and every 15s when idle (pausing in hidden tabs and refreshing on return). Running tasks show a live elapsed timer counted from `created_at`, and the header shows `Live` only while tasks are active.
- **One-click sign-off:** Cards in To Review and Needs Decision have a sign-off button. Task details also show a change summary for the working directory.
- **Quota time marker:** A line on each 5-hour and 7-day bar shows how much of the window's time remains. If the quota bar ends before the line, you are using quota faster than time is passing.
- **Colab compute units:** If the `colab` CLI is installed, the Gemini card shows the balance. An alert appears while a session is active or units are being spent. The monitor only reads this data and cannot stop a session.
- **Provider filtering:** Providers that are not installed or not signed in are hidden.

## Guide: sync skills and global rules across agents

Each agent client reads skills and global rules from its own directory, so copies drift apart over time and between computers. This guide describes a way to maintain them in one place.

> [!NOTE]
> This is a reusable pattern, not a feature of this repository. `sync_skills`, `sync_rules`, and the files under `agy-sync/` are not included here. Use the behavior below as a specification for your own scripts.

### 1. Keep a single source of truth

Put everything in one cloud-synced directory, such as `agy-sync/` in OneDrive. The examples use `~/agy-sync/`, or `%USERPROFILE%\agy-sync\` on Windows.

```text
agy-sync/
├── skills/                      # One directory per skill
│   └── <skill-name>/SKILL.md
└── config/
    ├── AGENTS.md                # Shared global rules template
    ├── codex-AGENTS.md          # Codex rules template
    ├── claude-CLAUDE.md         # Managed block for Claude Code
    └── sync_skills.config.json  # Which client gets which skills
```

Edit only these files. Treat the copies in each client's directory as generated output.

### 2. Connect Antigravity with a junction

Point `~/.gemini/config/skills` at the shared `skills/` directory. Any global skill that Antigravity creates or updates is then saved straight to the cloud directory.

1. Move the contents of any existing `~/.gemini/config/skills` directory into `agy-sync/skills/`, then remove the empty directory.
2. Create the NTFS junction.

   ```powershell
   cmd /c mklink /J "%USERPROFILE%\.gemini\config\skills" "%USERPROFILE%\agy-sync\skills"
   ```

3. Check that `skills` is listed as `<JUNCTION>`.

   ```powershell
   cmd /c dir /AL "%USERPROFILE%\.gemini\config"
   ```

> [!WARNING]
> Once the junction exists, this repository's `install.ps1` writes through it and replaces its three skills in your cloud directory. It also copies `meeting-room-worker` directly to `~/.claude/skills/` and `~/.codex/skills/`, which a sync script may report as a local change.

### 3. Distribute skills by group

Claude Code and Codex receive copies, because each client needs a different set. `sync_skills` reads the selection from `sync_skills.config.json`. The skill names here are placeholders.

```json
{
  "groups": {
    "dev": ["code-review-helper", "test-runner"],
    "research": ["literature-search"],
    "game": ["game-runtime"],
    "antigravity_only": ["orchestrator"]
  },
  "target_groups": {
    "claude": ["dev", "research"],
    "codex": ["dev", "game"]
  },
  "exclude_all": ["draft-skill"],
  "exclude_by_target": {
    "codex": ["literature-search"]
  }
}
```

| Key | Purpose |
| --- | --- |
| `groups` | Named sets of skills. Skills in `antigravity_only` are not copied because Antigravity reads them through the junction. |
| `target_groups` | Groups sent to `~/.claude/skills/` and `~/.codex/skills/`. |
| `exclude_all` | Skills that are never copied. |
| `exclude_by_target` | Exceptions for one client. |

The script should follow these rules:

- **Track what it wrote.** Store a SHA-256 hash for each copied skill in `.agy-sync-state.json`. Convert CRLF to LF before hashing, and ignore `__pycache__` and `.pyc` files, so that line endings and caches do not look like changes.
- **Skip unknown changes.** If a target differs from the recorded hash, or was never recorded, report a conflict and leave it alone.
- **Leave other skills alone.** Never overwrite the built-in `.system` and `synced` directories, or skills that exist only in one client.
- **Offer a preview and an override.** `-DryRun` lists the planned changes. `-Force` overwrites conflicts after you review them.

### 4. Render global rules from templates

`sync_rules` turns each template into the rules file its client reads.

**Render literal paths.** Write `{{USERPROFILE}}` in templates and replace it with the local home directory, using forward slashes. A command containing `$env:USERPROFILE` or `%USERPROFILE%` may fail to match a client's approved command prefixes, while a literal path can match.

```text
Template:  & "{{USERPROFILE}}/tools/python.exe" -m unittest
Rendered:  & "C:/Users/<you>/tools/python.exe" -m unittest
```

**Detect conflicts with three hashes.** For `AGENTS.md`, store `template_hash` and `rendered_hash` from the last sync and compare them with `local_hash`, the hash of the current local file.

| Template since last sync | Local file since last sync | Action |
| --- | --- | --- |
| Unchanged | Unchanged | Nothing to do. |
| Changed | Unchanged | Render and write the new version. |
| Unchanged | Changed | Stop and report local edits. |
| Changed | Changed | Stop and report a conflict. |

| Option | Behavior |
| --- | --- |
| `-DryRun` | Show the result without writing anything. |
| `-AdoptLocal` | Copy local edits back into the template. Restore the placeholders, render the result again, and save only if it matches the local file exactly. |
| `-Force` | Overwrite the local file after backing it up to `~/.agy-sync-backup/`. Keep the five most recent backups. |

Each run should also look for OneDrive conflict copies and confirm that the skills junction is intact.

**Use a managed block for `CLAUDE.md`.** `~/.claude/CLAUDE.md` often contains private rules for one computer. Update only the text between these markers and keep everything outside them.

```markdown
<!-- agy-sync:begin -->
Shared rules generated from claude-CLAUDE.md
<!-- agy-sync:end -->

Private rules for this computer
```

### 5. Daily workflow

1. Edit a skill or template in `agy-sync/` and wait for the cloud sync to finish.
2. Run `sync_skills` and `sync_rules` with `-DryRun` and review the changes.
3. Run them again without `-DryRun`.
4. Resolve conflicts one at a time. Use `-AdoptLocal` to keep local rule edits, or `-Force` to discard them.
5. Restart the clients, or start new sessions, to load the changes.

On another computer, wait for the cloud directory to download, create the junction, and start from step 2.

## Documentation

- [Collaboration rules](AGENTS.md) cover write scope, sign-off, and the report format.
- [Orchestrator skill](skill/multi-agent-orchestrator/SKILL.md) covers worktrees, cross-model review, and blind benchmarks.
- [Meeting room templates](skill/multi-agent-orchestrator/references/meeting_room_templates.md) provide dispatch, report, and handoff examples.
- [Offline orchestrator skill](skill/multi-agent-offline/SKILL.md) covers orchestration with a small-context local model.
- [Meeting-room worker skill](skill/meeting-room-worker/SKILL.md) covers the shared board, rejected decisions, and review feedback.
- [Windows auto-update script](scripts/setup_auto_update.ps1) manages the optional daily fast-forward update task.

## Testing

Run the test suite from the checkout.

```powershell
python -m unittest discover -s tests -p "test_*.py"
```

On Windows, run release verification from the checkout.

```powershell
python scripts/verify_release.py
```

The four gates run the test suite, validate the orchestrator and meeting-room worker skills, check an isolated `install.ps1 -TestRoot` installation, and smoke-test `magent.cmd` inside and outside a Git repository. `--gates` selects comma-separated gate numbers. Include gate 3 when selecting gate 4. `--keep` retains the temporary directory. [Release verification script](scripts/verify_release.py)

## Credits

Google Gemini led integration acceptance. OpenAI GPT / Codex worked on the backend and release verification, Anthropic Claude on architecture, installation, and documentation, and DeepSeek on `magent` and boundary reviews.

## License

[MIT](LICENSE)
