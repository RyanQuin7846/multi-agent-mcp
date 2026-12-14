# Multi-Agent MCP Dispatcher

[![MIT Licensed](https://img.shields.io/badge/license-MIT-brightgreen.svg?style=flat-square)](LICENSE)

[English](README.md) | 简体中文

一个零第三方依赖的 Python 3.10+ MCP 服务端（`server.py`）与 Antigravity MCP App（**Agent Monitor**），供总控 Agent 将编码、调试、测试、评审与盲测任务派发至 **Claude Code CLI**、**OpenAI Codex CLI** 与 **DeepSeek API**。适用于在本地仓库中协调多 Agent 执行器的 Antigravity（Gemini）及其他 MCP 客户端。

## 环境要求

- **Python 3.10+**（仅使用标准库，无需安装任何 Python 第三方包）与 **Git**
- 可选执行器 CLI 与凭据（按需安装与配置）：
  - **Claude Code CLI**（`claude` 执行器与 Claude 额度）：运行 `npm i -g @anthropic-ai/claude-code`，再执行 `claude` 完成登录
  - **OpenAI Codex CLI**（`codex` 执行器与 Codex 额度）：运行 `npm i -g @openai/codex`，再执行 `codex login`
  - **Antigravity CLI（`agy`）**（Gemini 额度卡片）：在 Windows PowerShell 中运行 `irm https://antigravity.google/cli/install.ps1 | iex`，再执行 `agy` 完成登录
  - **DeepSeek API Key**（`deepseek` 执行器与余额查询）：在 MCP 服务端环境变量中设置 `DEEPSEEK_API_KEY`
- **Node.js 与 npm** 仅在需要重新构建预编译的 Agent Monitor UI 产物（`ui/dist/monitor.html`）时需要

## 安装

### Windows 一键安装脚本

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

> [!WARNING]
> `install.ps1` 会更新 `%USERPROFILE%\.gemini\config\mcp_config.json`，覆盖 `%USERPROFILE%\.gemini\config\skills\multi-agent-orchestrator\SKILL.md`，并运行 `tests/test_dispatcher.py`。更新已有的 `multi-agent-dispatcher` 条目时会整块替换该条目（仅保留原有的 `DEEPSEEK_API_KEY`，其余自定义 `env` 键会被清除）。若 `mcp_config.json` 无法解析，脚本会将其备份为 `.bak.*`，并写入仅包含 `multi-agent-dispatcher` 的新配置。

可通过 `-PythonPath` 或 `-DeepSeekApiKey` 参数覆盖自动检测结果。

### 手动配置（Windows / macOS / Linux）

1. 克隆本仓库：

   ```bash
   git clone https://github.com/RyanQuin7846/multi-agent-mcp.git
   ```

2. 将 [mcp_config.example.json](mcp_config.example.json) 中的服务端条目合并到 `~/.gemini/config/mcp_config.json`（见[配置](#配置)）。
3. 可选：将编排 Skill 复制到 `~/.gemini/config/skills/`：
   - [skill/multi-agent-orchestrator/SKILL.md](skill/multi-agent-orchestrator/SKILL.md)：标准多 Agent 编排规范
   - [skill/multi-agent-offline/SKILL.md](skill/multi-agent-offline/SKILL.md)：面向小上下文本地模型的精简编排规范

## 配置

将 [mcp_config.example.json](mcp_config.example.json) 中的 `multi-agent-dispatcher` 配置合并到 `~/.gemini/config/mcp_config.json`，并替换 Python 解释器路径、`server.py` 路径和 `DEEPSEEK_API_KEY`：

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
> 在 Windows 上，请将 `command` 指向真实的 Python 3.10+ 可执行文件（例如通过 `uv python find` 获取），不要使用 `Microsoft\WindowsApps\python.exe` 商店占位符。

运行时支持的其他可选环境变量：

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容 DeepSeek API 基础地址 |
| `DEEPSEEK_MAX_STEPS` | `40` | DeepSeek 执行器最大工具调用步数（范围 `3`–`100`） |
| `CLAUDE_HIGH_MODEL`, `CODEX_HIGH_MODEL` | *(未设置)* | `reasoning_effort` 为 `high` / `xhigh` / `max` 时使用的默认模型 |
| `CLAUDE_FALLBACK_MODEL`, `CODEX_FALLBACK_MODEL`, `DEEPSEEK_FALLBACK_MODEL` | *(内置降级梯队)* | 覆盖低额度自动降级时的目标模型 |
| `QUOTA_WARN_PERCENT`, `QUOTA_CRITICAL_PERCENT` | `20.0`, `10.0` | 5 小时 / 周剩余额度的预警与紧急自动降级阈值 |
| `DEEPSEEK_WARN_CNY`, `DEEPSEEK_CRITICAL_CNY` | `10.0`, `2.0` | DeepSeek 人民币余额预警与紧急告警阈值 |
| `GEMINI_QUOTA_TTL_SECONDS` | `600` | `agy usage --json` 独立缓存时间（秒），减少后台 CLI 启动频率 |
| `MULTI_AGENT_STATE_DIR` | `.state/` | 任务与盲测持久化状态目录 |
| `MULTI_AGENT_MONITOR_HTML` | `ui/dist/monitor.html` | 自定义编译后的 Agent Monitor UI 文件路径 |
| `MULTI_AGENT_COMPACT_MODE`（`MCP_COMPACT_MODE`） | *(关闭)* | 设为 `1`/`true`/`yes`/`on` 可精简工具 Schema、将默认 `wait_seconds` 设为 `0` 并省略 MCP App UI 工具 |

所有凭据仅在运行时从环境变量或本机已登录的 CLI 会话读取；[.gitignore](.gitignore) 已忽略 `.state/`、`mcp_config.json`、`.env` 与 `.env.*`。

## 快速开始

1. 重启 Antigravity 以加载 `multi-agent-dispatcher`。
2. 在对话中调用 `agent_doctor`，确认 Python、Git、各执行器 CLI 与 `DEEPSEEK_API_KEY` 状态。
3. 从左侧边栏或右侧辅助面板 `+` 菜单打开 **Agent Monitor**（或调用 `open_monitor`）。
4. 使用 `dispatch_task` 派发任务（涉及代码修改时，建议先调用 `worktree_create` 创建隔离工作树并将其 `worktree_path` 传入 `working_dir`）：

   ```json
   {
     "worker": "deepseek",
     "prompt": "Summarize the MCP tools registered in server.py.",
     "working_dir": "/path/to/multi-agent-mcp",
     "sandbox_mode": "read-only",
     "wait_seconds": 0
   }
   ```

5. 通过 `check_task` 轮询单个 `task_id` 或批量等待多个 `task_ids`，并使用 `revise_task` 在原执行器会话内发送修改意见。

## 核心功能

- **三执行器适配**：支持 `claude`（`claude -p --output-format json` 与 `--resume`）、`codex`（`codex exec --json` 与 `codex exec resume`）以及 `deepseek`（OpenAI 兼容 API + 目录沙箱工具循环，禁止写入 `.git`/`.gitmodules`，支持通过 `read_only_dirs` 将外部参考目录以 `@ref1`/`@ref2` 只读挂载）。
- **异步并行派单与同线程返工**：通过 `wait_seconds=0` 立即并发派发多路任务，使用 `check_task(task_ids=[...])` 单次批量等待，并通过 `revise_task` 续接原执行器上下文。
- **同级 Git Worktree 隔离**：`worktree_create` 在 `<repo>.worktrees/<worker>-<slug>` 创建基于 `agent/<worker>/<slug>` 分支的隔离工作树；`worktree_cleanup` 对 `delete_branch` 和 `force` 执行严格 JSON 布尔校验。
- **额度感知自动降级与恢复**：`dispatch_task` 与 `revise_task` 默认启用 `auto_downgrade=true`，按缓存的 5 小时与周剩余额度中的较低值触发——`< 20%`（预警）时模型降级并将 `high`/`xhigh`/`max` 降至 `medium`；`<= 10%`（紧急）时模型降级并将推理强度降至 `low`；额度重置后自动恢复原始期望档位。
- **匿名盲测评估（Blind A/B Benchmark）**：`blind_benchmark` 将同一提示词发给 2–6 个候选配置，对输出加密洗牌后交由盲测评委（默认 `deepseek`、`high` 强度）按维度打分，并通过 `check_benchmark` 聚合分领域能力榜单。
- **Agent Monitor MCP App**：在 `aux_pane` 与 `global` 入口提供预编译单文件面板 `ui/dist/monitor.html`，实时展示 Gemini（`agy`）、Codex、Claude、DeepSeek 额度、任务日志与盲测结果，面板刷新走 app-only 工具，零 LLM Token 消耗。在 Windows 上，原生 `agy` 额度查询以挂起单进程 Job Object（`ActiveProcessLimit=1`）运行，杜绝其内部版本检查拉起孙进程导致终端黑框闪现。

## 可选：零 Token 每日自动更新（Windows）

可通过仓库自带脚本注册无窗口 Windows 计划任务（`MultiAgentMCP-AutoUpdate`），使用 `pythonw.exe` 每天静默运行 `scripts/auto_update.py`（仅在 `main` 分支且工作区干净时执行 `git pull --ff-only`，日志写入 `.state/auto_update.log`）：

```powershell
# 注册每日任务（默认 09:00，若当时关机则下次开机自动补跑）
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Install

# 查看状态与日志 / 立即执行一次 / 卸载任务
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Status
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -RunNow
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Uninstall
```

## 测试

```bash
python3 -m unittest discover -s tests -v
```

## MCP 工具列表

| 工具 | 说明 |
| --- | --- |
| `open_monitor` | 打开 **Agent Monitor** MCP App 面板（`view_mode`：`auto`、`compact` 或 `full`） |
| `get_quotas` | 获取缓存的 5 小时/周额度（Gemini、Codex、Claude）与 DeepSeek 余额 |
| `agent_doctor` | 检测 `claude`、`codex`、`git`、Python 运行时及 DeepSeek API Key 配置 |
| `worktree_create` | 创建基于 `agent/<worker>/<task_slug>` 分支的隔离 Git Worktree |
| `worktree_diff` | 查看指定 Worktree 的 `git status`、变更文件列表与 unified diff |
| `worktree_cleanup` | 移除已完成的 Worktree，并可选删除对应的 `agent/*` 分支 |
| `dispatch_task` | 向 `claude`、`codex` 或 `deepseek` 派发同步或异步任务 |
| `revise_task` | 在原执行器会话中续接已有 `task_id` 并附带评审反馈 |
| `check_task` | 查询单个 `task_id`、批量等待多个 `task_ids`，或列出近期任务 |
| `cancel_task` | 取消运行中的任务并终止其子进程 |
| `blind_benchmark` | 对 2–6 个执行器配置执行匿名盲测与评委打分 |
| `check_benchmark` | 查看指定 `benchmark_id` 结果或按类别聚合的能力排行榜 |

另有 4 个仅面板可见的内部工具（`monitor_snapshot`、`monitor_task_detail`、`monitor_benchmark_detail`、`monitor_cancel_task`）通过 `_meta.ui.visibility = ["app"]` 对 LLM 隐藏，专供 Agent Monitor UI 调用。

## 自定义 Agent Monitor UI

如需修改界面源码（`ui/src/app.ts`）或替换 `ui/assets/` 下的 4 张头像 PNG（`gemini.png`、`codex.png`、`claude.png`、`deepseek.png`），执行以下命令重新构建单文件产物：

```bash
cd ui
npm install
npm run build
```

关闭并重新打开 **Agent Monitor** 即可加载更新后的界面。

## 许可证

基于 [MIT License](LICENSE) 开源。
