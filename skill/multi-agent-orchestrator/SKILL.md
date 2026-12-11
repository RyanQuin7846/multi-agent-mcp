---
name: multi-agent-orchestrator
description: >-
  Orchestrate parallel software development across Claude Code CLI, OpenAI Codex CLI,
  and DeepSeek API using the multi-agent-dispatcher MCP server. Use when the user asks
  Gemini to act as Tech Lead / Orchestrator and dispatch tasks directly to Claude, Codex,
  and DeepSeek with git worktree isolation, tiered model/reasoning-effort control, and
  same-thread review loops.
---

# Multi-Agent Orchestrator SOP (Gemini 总控规范)

当用户要求你作为总控（Orchestrator）调度 **Claude、Codex、DeepSeek** 协同开发时，严格遵循以下五步闭环：

## 1. 环境自检与契约冻结（串行）
1. 首次派单前先调用 `agent_doctor`，确认可用执行器与默认模型/强度配置（若有缺失，立即告知用户或重分配）。
2. 在派发任何代码修改前，先在主仓库产出并确认一份**单一事实来源契约**（例如 `CONTRACT.md`、`SPEC.md` 或项目已有规范文档），明确：
   - 核心数据结构 / API 接口契约；
   - 每个 Agent 的**目录所有权边界**（禁止越界修改其他 Agent 负责的文件）；
   - 客观验收命令（如 `unittest` / `pytest` / `npm test` / `ruff`）。

## 2. 按特长与难度精准选档 + Worktree 隔离（并行）
为每个并行写代码任务先调用 `worktree_create` 创建独立 Git Worktree 与分支，再使用 `dispatch_task(..., wait_seconds=0)` 并行派发。

**务必按任务难度选择 `reasoning_effort` 与 `model`（避免全程高配烧光 5 小时/周额度）：**

| 执行器 (`worker`) | 常规任务（省额度） | 高难/关键任务（拉满质量） | 典型工位 |
| :--- | :--- | :--- | :--- |
| `claude` | `reasoning_effort="medium"`（可选 `model="sonnet"`） | `reasoning_effort="high"`（可选 `model="opus"`） | 架构/研究方案设计、核心业务逻辑、复杂重构、架构终审 |
| `codex` | `reasoning_effort="medium"` | `reasoning_effort="high"`（极难可用 `xhigh`） | 独立后端/科研脚本、指标汇总、疑难 Bug 修复、集成/边界测试 |
| `deepseek` | `reasoning_effort="medium"`（自动用 `deepseek-chat`，工具调用稳且快） | `reasoning_effort="high"`（自动切 `deepseek-reasoner`） | 低成本批量 CRUD/脚本/基础单测（`medium`）；深度红队审计、泄露与数学漏洞审查（`high` + `read-only`） |

**派单提示词模板（必须包含四要素）：**
1. **任务目标**：一句话说清要交付什么（若派给 DeepSeek 且仓库有 `AGENTS.md`，首条强制要求先用 `read_file` 读取 `AGENTS.md`）。
2. **必读契约**：列出契约文件路径与相关接口文件。
3. **修改边界**：明确允许修改的目录/文件，禁止改动其他模块。
4. **验收标准**：写明完成后需要满足的具体检查项或测试命令。

## 3. 异步汇总与双轨复检
1. 使用 `check_task(task_id=..., wait_seconds=30)` 收集并行任务结果。
2. 任务完成后，调用 `worktree_diff(worktree_path=...)` 检查实际改动：
   - **越界检查**：是否修改了边界外的文件；
   - **定量检查**：是否通过项目约定的单测 / lint / typecheck；
   - **交叉语义复检（高风险模块）**：不要让写代码的 Agent 自己审自己，可用 `sandbox_mode="read-only"` 派给另一位 Agent（如 DeepSeek `high` 红队审计、Codex 查边界漏洞、Claude 审架构一致性）。

## 4. 同线程返工（禁止新开会话重讲背景）
复检发现问题时，**务必使用 `revise_task(task_id=..., feedback=...)`**，把具体的 diff 问题、报错日志和修改要求发回原线程修订（必要时可在返工轮次临时把 `reasoning_effort` 升到 `high`），直到通过所有验收门禁。

## 5. 集成与清理
1. 向用户汇总各分支改动、验收结果与风险点，确认后合并分支；
2. 合并完成后，调用 `worktree_cleanup` 清理临时 Worktree。
