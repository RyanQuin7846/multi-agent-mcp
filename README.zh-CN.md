# Multi-Agent MCP Dispatcher

[![MIT Licensed](https://img.shields.io/badge/license-MIT-brightgreen.svg?style=flat-square)](LICENSE)

[English](README.md) | 简体中文

一个零第三方依赖的 Python 3.10+ MCP 服务端（`server.py`）与 Antigravity MCP App（**Agent Monitor**），让总控 Agent 从“单个旗舰模型包办一切”转向协同团队：将编码、调试、测试、评审与盲测任务派发至 **Claude Code CLI**、**OpenAI Codex CLI** 与 **DeepSeek API**。适用于在本地仓库中协调多 Agent 执行器的 Antigravity（Gemini）及其他 MCP 客户端。

## 从单 Agent 瓶颈到 1+1 > 2

### ⚠️ 单 Agent 的痛点

- **旗舰模型既不稳也不省**：每一步都交给同一个旗舰模型，会快速烧光 5 小时与每周订阅额度，却仍不保证一次做对。
- **模型强项不按单一榜单排座次**：有的擅长编码与调试，有的擅长架构与写作，低成本 API 适合批量初筛与草稿，强行用单一模型既损质量又费额度。
- **自审盲区**：单个模型审查自己的输出时，容易漏掉防御性措辞、细微回归与边界漏洞，而跨模型家族往往一眼就能揪出。
- **串行瓶颈**：一个 Agent 一次只能推进一条线程，无法把相互独立的子任务并行展开。

### 🔀 为什么手动叠多 Agent 反而会 1+1 < 2

人工同时开两个窗口让两个 Agent 做同一个项目、再手动让它们互相批判，往往达不到理想效果——协作损耗会吃掉多模型的红利：

- **文件与合并冲突**：多个 Agent 并行改动同一目录，互相覆盖、频繁冲突。
- **上下文丢失与复制粘贴损耗**：人工在窗口间来回搬运评审意见，原执行器失去前文上下文，返工越改越偏。
- **凭热度盲选模型**：靠印象或自媒体测评指派分工，而不是基于自己任务的实测表现。
- **静默烧 Token 与中途断额度**：高频轮询、冗长日志拖垮主控上下文，5 小时/周额度耗尽时才被动察觉。
- **CLI 与 API 胶水成本高**：各家 CLI、权限沙箱与外部参考目录各自为政，难以稳定复用。

### 🚀 multi-agent-mcp 如何做到 1+1 > 2

| 核心卖点 | multi-agent-mcp 的工程解法 |
| --- | --- |
| 🌳 **物理隔离并行开发** | `worktree_create` 在 `<repo>.worktrees/<worker>-<slug>` 创建同级工作树（分支 `agent/<worker>/<slug>`）；用 `worktree_diff` 审阅，用 `worktree_cleanup` 清理（`delete_branch` 与 `force` 严格要求 JSON 布尔值） |
| 🔁 **同线程跨模型返工** | `revise_task` 将异构模型的评审意见直接发回原执行器会话（`claude --resume`、`codex exec resume`），原作者保留完整上下文精准修订 |
| 🏆 **匿名盲测数据路由** | `blind_benchmark` 将同一提示词发给 2–6 个候选配置，对匿名输出洗牌后交由盲测评委（默认 `deepseek`、`high` 强度），`check_benchmark` 沉淀分领域能力榜单 |
| ⚡ **省 Token 异步批量调度** | 用 `wait_seconds=0` 异步并发派发，再以单次 `check_task(task_ids=[...], wait_seconds=...)` 批量等待（未传 `wait_seconds` 时默认为 `0`）；单任务输出截断为 2500 字符（精简模式 1200 字符） |
| 📊 **额度感知自动降级与恢复** | `get_quotas` 配合 `auto_downgrade=true`：剩余额度 `< 20%`（预警）与 `<= 10%`（紧急）时，Claude 与 Codex 自动降级模型档位与推理强度；DeepSeek 则按人民币余额阈值触发（`DEEPSEEK_WARN_CNY` / `DEEPSEEK_CRITICAL_CNY`）。后续派发或返工会重新评估并在重置后恢复原档位 |
| 🔌 **零依赖统一派单与沙箱挂载** | 单个 Python 3.10+ 标准库 MCP 服务端统一封装 `claude -p --output-format json`、`codex exec --json` 与目录沙箱的 DeepSeek 工具循环（其文件工具 `write_file`/`edit_file` 禁止写入 `.git`/`.gitmodules`，并支持将外部 `read_only_dirs` 以 `@ref1`/`@ref2` 只读挂载） |

🖥️ **零 Token 实时监控面板（Agent Monitor）**：在 `aux_pane` 与 `global` 入口提供 `ui/dist/monitor.html`，通过 app-only 工具实时展示 Gemini（`agy`）、Codex、Claude、DeepSeek 额度、任务日志与盲测结果，刷新零 LLM Token 消耗。在 Windows 上，原生 `agy` 额度查询以挂起单进程 Job Object（`ActiveProcessLimit=1`）运行，杜绝其内部版本检查拉起孙进程导致终端黑框闪现。

🧭 **可定制的总控编排 SOP**（属于文档，而非训练代码）：
- [skill/multi-agent-orchestrator/SKILL.md](skill/multi-agent-orchestrator/SKILL.md)：契约优先的边界划分、跨模型家族红队评审与 Skill 迭代优化流程。
- [skill/multi-agent-offline/SKILL.md](skill/multi-agent-offline/SKILL.md)：面向 32K 小上下文本地模型的精简 SOP。

## 安装与使用（按需切换版本）

<details open>
<summary><strong>🌱 小白引导版 — 直接对 AI 说话，让它帮你装、帮你配、帮你用（点击折叠）</strong></summary>

不需要背命令行，也不需要懂 JSON 语法。把下面的话直接复制发给 **Antigravity（Gemini）**，让它一步步替你完成。

### 1. 先准备什么

- 电脑上已安装 **Antigravity**。
- 至少有一个你打算调用的助手：**Claude Code**、**OpenAI Codex** 或 **DeepSeek API Key**（其余可以以后随时补装）。

### 2. 让 Agent 帮你自动安装

把这句话发给 Agent：

```text
帮我把 https://github.com/RyanQuin7846/multi-agent-mcp.git 克隆到本地目录。如果是 Windows，请运行 `powershell -ExecutionPolicy Bypass -File .\install.ps1`（安装过程中 DeepSeek API Key 先留空，我稍后自己填）；如果是 macOS/Linux，请确认已安装 Python 3.10+ 和 Git，并准备好 MCP 服务端路径。
```

### 3. 让 Agent 帮你自动配置（DeepSeek API Key 自己手动填）

把这句话发给 Agent：

```text
帮我检查 ~/.gemini/config/mcp_config.json，确认 multi-agent-dispatcher 指向真实的 Python 3.10+ 路径（避开 Windows 应用商店的 WindowsApps 占位符）和本地 server.py，并把整个 skill/multi-agent-orchestrator 目录（含 references/）安装到 ~/.gemini/config/skills/multi-agent-orchestrator/。不要让我在聊天里发 API Key，直接帮我打开 mcp_config.json，我自己把 DEEPSEEK_API_KEY 填进去。
```

> [!IMPORTANT]
> 出于安全考虑，请务必亲手把真实的 `DEEPSEEK_API_KEY` 填进 `~/.gemini/config/mcp_config.json`，不要直接发在聊天记录里，也不要提交到 Git 仓库。

### 4. 重启 Antigravity 后，直接这样开始用

重启 Antigravity 后，复制下面任意一句直接发送：

**一键体检 + 打开可视化额度面板：**

```text
帮我运行 agent_doctor 检查各个 Agent 是否就绪，并打开 Agent Monitor 面板。
```

**派发多 Agent 协同任务（带隔离与跨模型复检）：**

```text
用多 Agent 协作完成这个需求：先给编码任务建隔离 Git 工作树，派给 Codex 或 Claude 实现，完成后换另一家模型审查改动，有问题直接在原线程返工。
```

**匿名盲测，看看哪个模型最适合你的任务：**

```text
用 blind_benchmark 对这个任务匿名盲测我现有的几个模型，跑完把打分结果发给我。
```

### 5. 可选：让 Agent 开启每日静默自动更新（Windows）

把这句话发给 Agent：

```text
在 multi-agent-mcp 目录运行 `powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Install`，帮我开启每天一次的静默自动更新，也告诉我以后如果想关掉怎么卸载。
```

### 6. 怎么验证装好了？以及 12 个工具分别是干嘛的

**验证环境没问题** — 把这句话发给 Agent：

```text
帮我运行 multi-agent-mcp 的单元测试，告诉我是否全部通过。
```

- **12 个工具人话速览**（你不需要自己记工具名，正常提需求时 Agent 会自动调用）：
  - **看状态与额度**：`agent_doctor`（环境体检）、`get_quotas`（查 5 小时/周额度与 DeepSeek 余额）、`open_monitor`（打开实时监控面板）。
  - **防冲突隔离干活**：`worktree_create`（给每个助手开独立文件夹与分支）、`worktree_diff`（看它改了哪些代码）、`worktree_cleanup`（合并完清理现场）。
  - **派活、等结果与返工**：`dispatch_task`（把任务派给 Claude/Codex/DeepSeek）、`check_task`（批量等结果）、`revise_task`（把评审意见发回原助手继续改）、`cancel_task`（随时叫停）。
  - **匿名盲测比高低**：`blind_benchmark`（多模型同题盲测打分）、`check_benchmark`（查看你的个人能力排行榜）。

</details>

<details>
<summary><strong>🛠️ 进阶 / 手动折腾版 — 完整配置、环境变量与工具参考（点击展开）</strong></summary>

### 环境要求

- **Python 3.10+**（纯标准库，零第三方 Python 依赖）与 **Git**
- 可选执行器 CLI 与凭据：
  - **Claude Code CLI**（`claude` 执行器与额度）：`npm i -g @anthropic-ai/claude-code` → `claude`
  - **OpenAI Codex CLI**（`codex` 执行器与额度）：`npm i -g @openai/codex` → `codex login`
  - **Antigravity CLI（`agy`）**（Gemini 额度卡片，Windows）：`irm https://antigravity.google/cli/install.ps1 | iex` → `agy`
  - **DeepSeek API Key**（`deepseek` 执行器与余额）：`DEEPSEEK_API_KEY`

### 安装

**Windows 一键安装脚本：**

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

> [!WARNING]
> `install.ps1` 会更新 `%USERPROFILE%\.gemini\config\mcp_config.json`，**以目录级递归方式复制完整 Skill**（含 `references/`）：将 `multi-agent-orchestrator`、`multi-agent-offline`、`meeting-room-worker` 安装到 `%USERPROFILE%\.gemini\config\skills\`，并把 `meeting-room-worker` 同步安装到 `.codex\skills\` 与 `.claude\skills\`；同时生成 `magent` CLI 包装器 `%USERPROFILE%\.magent\bin\magent.cmd`（幂等追加到用户 PATH，需新开终端生效），并运行 `tests/test_dispatcher.py`。更新已有的 `multi-agent-dispatcher` 条目时会整块替换该条目（仅保留原有的 `DEEPSEEK_API_KEY`，其余自定义 `env` 键会被清除）。若 `mcp_config.json` 无法解析，脚本会将其备份为 `.bak.*`，并写入仅包含 `multi-agent-dispatcher` 的新配置。

可通过 `-PythonPath` 或 `-DeepSeekApiKey` 参数覆盖自动检测结果。传入 `-TestRoot <目录>`（隐含 `-NonInteractive`）可把全部内容安装到隔离目录，不触碰真实用户目录、PATH，也不运行测试。

**`magent` CLI**（纯标准库；所有命令均支持 `--help` 与 `--json`）：

```powershell
magent doctor                    # 检查 .agent/BOARD.md、rejected.md、git 状态与 worktree
magent board init                # 仅限 Git 仓内执行
magent board show --limit 20
magent board append --owner claude --text "简短备注（≤200 字）"
magent reject add --id R-01 --title T --location L --reason R
magent diff-summary --limit 40
```

**统一发布验收**（全量测试 + Skill 校验 + 隔离安装 + CLI 冒烟）：

```bash
python scripts/verify_release.py
```

**手动配置（Windows / macOS / Linux）：**

```bash
git clone https://github.com/RyanQuin7846/multi-agent-mcp.git
```

将 [mcp_config.example.json](mcp_config.example.json) 合并到 `~/.gemini/config/mcp_config.json`（见[配置](#配置)），并按需复制 [skill/multi-agent-orchestrator/SKILL.md](skill/multi-agent-orchestrator/SKILL.md) 或 [skill/multi-agent-offline/SKILL.md](skill/multi-agent-offline/SKILL.md) 到 `~/.gemini/config/skills/<skill-name>/SKILL.md`。

### 配置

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

其他可选环境变量：

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容 DeepSeek API 基础地址 |
| `DEEPSEEK_MAX_STEPS` | `40` | DeepSeek 执行器最大工具调用步数（范围 `3`–`100`） |
| `CLAUDE_HIGH_MODEL`, `CODEX_HIGH_MODEL` | *(未设置)* | `reasoning_effort` 为 `high` / `xhigh` / `max` 时使用的默认模型 |
| `CLAUDE_FALLBACK_MODEL`, `CODEX_FALLBACK_MODEL`, `DEEPSEEK_FALLBACK_MODEL` | *(内置降级梯队)* | 覆盖低额度自动降级时的目标模型 |
| `QUOTA_WARN_PERCENT`, `QUOTA_CRITICAL_PERCENT` | `20.0`, `10.0` | 5 小时 / 周剩余额度的预警与紧急自动降级阈值 |
| `DEEPSEEK_WARN_CNY`, `DEEPSEEK_CRITICAL_CNY` | `10.0`, `2.0` | DeepSeek 人民币余额预警与紧急告警阈值 |
| `MULTI_AGENT_STATE_DIR` | `.state/` | 任务与盲测持久化状态目录 |
| `MULTI_AGENT_MONITOR_HTML` | `ui/dist/monitor.html` | 自定义编译后的 Agent Monitor UI 文件路径 |
| `MULTI_AGENT_COMPACT_MODE`（`MCP_COMPACT_MODE`） | *(关闭)* | 设为 `1`/`true`/`yes`/`on` 可精简工具 Schema、将默认 `wait_seconds` 设为 `0` 并省略 MCP App UI 工具 |

所有凭据仅在运行时从环境变量或本机已登录的 CLI 会话读取；[.gitignore](.gitignore) 已忽略 `.state/`、`mcp_config.json`、`.env` 与 `.env.*`。

### 快速开始

重启 Antigravity，执行 `agent_doctor`，打开 **Agent Monitor**（侧边栏 / 右侧面板 `+` / `open_monitor`），并通过 `dispatch_task` 派单（涉及代码修改时先调用 `worktree_create`）：

```json
{
  "worker": "deepseek",
  "prompt": "Summarize the MCP tools registered in server.py.",
  "working_dir": "/path/to/multi-agent-mcp",
  "sandbox_mode": "read-only",
  "wait_seconds": 0
}
```

通过 `check_task` 轮询单个 `task_id` 或批量等待多个 `task_ids`，并使用 `revise_task` 在原执行器会话内发送修改意见。

### 零 Token 每日自动更新（Windows）

注册无窗口 Windows 计划任务（`MultiAgentMCP-AutoUpdate`），通过 `pythonw.exe` 每天静默运行 `scripts/auto_update.py`（仅在 `main` 分支且工作区干净时执行 `git pull --ff-only`，日志写入 `.state/auto_update.log`）：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Install
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Status
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -RunNow
powershell -ExecutionPolicy Bypass -File .\scripts\setup_auto_update.ps1 -Uninstall
```

### 测试

```bash
python3 -m unittest discover -s tests -v
```

### MCP 工具列表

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

</details>

## 许可证

基于 [MIT License](LICENSE) 开源。

---

## 协作者（Contributors）

本项目在四方会议室协同工作流下共同构建与演进：

- **Google Gemini** — Team Lead 与集成验收
- **OpenAI GPT / Codex** — 核心后端实现、边界测试、代理组长收敛与发布验证
- **Anthropic Claude** — 架构设计、安装脚本与发布门禁、文档编写
- **DeepSeek** — `magent` CLI、红队边界审计与契约往返测试
