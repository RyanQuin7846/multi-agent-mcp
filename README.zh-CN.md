# Multi-Agent MCP Dispatcher

[![MIT Licensed](https://img.shields.io/badge/license-MIT-brightgreen.svg?style=flat-square)](LICENSE)

[English](README.md) | 简体中文

Multi-Agent MCP Dispatcher 让 Antigravity 和其他 MCP 客户端将编码、评审任务派发给 Claude Code CLI、OpenAI Codex CLI 或 DeepSeek API。它支持在 Git 工作树中并行执行任务、在原会话中按反馈修订，以及对执行器进行盲测。Antigravity 中的 Agent Monitor 可查看任务进度和执行器额度。

## Requirements

- Python 3.10 或更高版本。服务端和 `magent` 只使用 Python 标准库。
- Git，用于克隆仓库、管理工作树，以及运行 `magent` 的仓库命令。
- 支持 stdio MCP 的客户端。本文介绍的 Agent Monitor 集成使用 Antigravity。
- 派发任务需要至少一个执行器。登录 Claude Code（`claude`）或 Codex（`codex`），也可以提供 DeepSeek API 密钥。
- Windows 安装脚本和完整发布验证需要 Windows PowerShell。

## Installation

```sh
git clone https://github.com/RyanQuin7846/multi-agent-mcp.git
```

在 Windows 上，从克隆后的仓库目录运行安装脚本。

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

> [!WARNING]
> 安装脚本会替换 `multi-agent-dispatcher` 配置项及其安装的同名技能目录。未指定密钥时，脚本会复用已有的、以 `sk-` 开头的非占位 DeepSeek 密钥。如果无法解析 `mcp_config.json`，脚本会备份该文件并写入新配置。

安装脚本会将 `magent` 启动脚本所在目录添加到用户 PATH，并运行 `tests/test_dispatcher.py`。请打开新终端使用 `magent`。配置和启动脚本都引用当前仓库路径，安装后请保留该目录。

## Configuration

本仓库的安装脚本会写入 Antigravity 的 `~/.gemini/config/mcp_config.json`。手动安装时，将 `multi-agent-dispatcher` 条目合并到客户端的 MCP 配置。将 `command` 设为 Python 可执行文件，将 `args` 设为仅包含 `server.py` 绝对路径的数组。Windows 下请填写 Python 可执行文件的实际路径，避开 WindowsApps 别名。[MCP 配置示例](mcp_config.example.json)

使用 DeepSeek 时，在该服务端条目的 `env` 中设置 `DEEPSEEK_API_KEY`。执行器不在 PATH 中时，可用 `CLAUDE_BIN` 或 `CODEX_BIN` 指定路径。若 Agent Monitor 需要显式指定 `agy` 来查询 Gemini 额度，请设置 `AGY_BIN`。

Claude 和 Codex 的额度检查会从服务端的 `env` 读取以下可选设置。默认情况下，剩余额度低于 20% 时发出警告，降至 10% 或以下时判定为严重不足。[额度检查源码](dispatcher/quota.py)

| 额度周期 | 警告阈值（20%） | 严重不足阈值（10%） |
| --- | --- | --- |
| 5 小时 | `QUOTA_WARN_PERCENT` | `QUOTA_CRITICAL_PERCENT` |
| 7 天 | `QUOTA_WARN_PERCENT_7D` | `QUOTA_CRITICAL_PERCENT_7D` |

如需手动安装 Antigravity 技能，请从 [`skill/`](skill/) 将整个技能目录复制到 `~/.gemini/config/skills/`，以保留随附的参考资料。

## Quick start

重启 Antigravity 或重新加载客户端的 MCP 配置。先调用 `agent_doctor` 检查 Python、Git 和执行器配置，再用以下参数调用 `dispatch_task`。`working_dir` 填写本地仓库的绝对路径。若已配置 Claude 或 Codex，将 `worker` 改为 `claude` 或 `codex`。

```json
{
  "worker": "deepseek",
  "prompt": "概述 server.py 注册的 MCP 工具。",
  "working_dir": "/path/to/multi-agent-mcp",
  "sandbox_mode": "read-only",
  "wait_seconds": 0
}
```

将返回的 `task_id` 传给 `check_task`，在任务完成后读取结果。

### magent CLI

在要开展协作的 Git 仓库根目录初始化共享白板，然后查看仓库状态。

```powershell
magent board init
magent --json doctor
```

`board init` 会在白板尚不存在时创建 `.agent/BOARD.md`。JSON 报告包含白板、`.agent/rejected.md`、Git 状态和工作树信息。手动安装时，可用 Python 运行 [`scripts/magent.py`](scripts/magent.py) 并传入相同参数。用 `magent --help` 查看白板、否决记录和变更摘要命令。

## What it does

| MCP 工具 | 用途 |
| --- | --- |
| `agent_doctor`、`get_quotas` | 检查运行环境和执行器配置，或查询带缓存的额度和 DeepSeek 余额。 |
| `worktree_create`、`worktree_diff`、`worktree_cleanup` | 创建独立 Git 工作树、检查改动，并在结束后移除工作树。 |
| `dispatch_task`、`check_task`、`revise_task`、`cancel_task` | 派发任务、检查单个任务或批量等待、向可恢复的执行器会话发送反馈，或取消运行中的任务。 |
| `blind_benchmark`、`check_benchmark` | 在同一提示词下对执行器配置进行匿名盲评，随后查看结果或分类排名。候选的 `working_dir` 解析后必须位于盲测根目录内，写入模式要求候选目录互不重叠。 |
| `open_monitor` | 在 Antigravity 中打开 Agent Monitor。 |

Agent Monitor 另用四个应用专用工具处理快照、任务详情、盲测详情和取消操作。在服务端环境中设置 `MULTI_AGENT_COMPACT_MODE=1` 会缩短工具定义并禁用监控工具，包括 `open_monitor`。[MCP 工具定义](server.py)

## Documentation

- [主控协作技能](skill/multi-agent-orchestrator/SKILL.md)涵盖工作树、跨模型评审与盲测。
- [离线主控技能](skill/multi-agent-offline/SKILL.md)适用于使用小上下文的本地模型做调度。
- [执行器协作技能](skill/meeting-room-worker/SKILL.md)涵盖共享白板、否决记录和评审反馈。
- [Windows 自动更新脚本](scripts/setup_auto_update.ps1)用于管理可选的每日快进更新任务。

## Testing

在 Windows 上，从克隆后的仓库目录运行发布验证。

```powershell
python scripts/verify_release.py
```

四项检查依次运行测试套件，验证主控与执行器协作技能，检查 `install.ps1 -TestRoot` 的隔离安装布局，以及在 Git 仓库内外对 `magent.cmd` 进行冒烟测试。`--gates` 接受逗号分隔的检查编号。选择第 4 项时请同时选择第 3 项。`--keep` 会保留临时目录。[发布验证脚本](scripts/verify_release.py)

## Credits

Google Gemini 负责集成验收。OpenAI GPT / Codex 参与后端和发布验证，Anthropic Claude 参与架构、安装和文档，DeepSeek 参与 `magent` 和边界审查。

## License

[MIT](LICENSE)
