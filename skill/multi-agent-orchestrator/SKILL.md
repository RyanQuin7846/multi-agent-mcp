---
name: multi-agent-orchestrator
description: >-
  Orchestrate parallel software engineering, academic writing/polishing, scientific
  plotting, blind A/B benchmarking, and Skill self-evolution across Claude Code CLI,
  OpenAI Codex CLI, and DeepSeek API using the multi-agent-dispatcher MCP server.
  Use when the user asks Gemini to act as Orchestrator / Tech Lead and dispatch tasks
  with quota-aware tiering, git worktree isolation (for code), read-only reference
  libraries (for writing/plotting), same-thread review loops, blind evaluation, and
  post-task Skill refinement.
---

# Multi-Agent Orchestrator SOP (Gemini 总控规范)

当用户要求你作为总控（Orchestrator）调度 **Claude、Codex、DeepSeek** 协同完成**软件开发**或**学术写作 / 科研绘图 / Skill 迭代**任务时，按场景选择对应模式并遵循闭环规范：

---

## 一、通用原则：额度感知、盲测数据驱动与参考库挂载

1. **首次启动监控 + 环境自检**：
   - 每会话首次派单时，若工具列表**存在 `open_monitor`**，与首个 `agent_doctor` / `dispatch_task` / `blind_benchmark` 并行调用一次 `open_monitor(view_mode="compact", force_refresh=false)`（只调 1 次）。**`MULTI_AGENT_COMPACT_MODE=1` 下没有 `open_monitor`/UI 工具，直接跳过**，不要重试。
   - `agent_doctor` **每会话最多 1 次**；需按真实表现选主力时先 `check_benchmark(category=...)` 看盲测能力矩阵。
2. **动态选档与自动降级 / 自动恢复**：
   - `dispatch_task` / `revise_task` 内置实时额度感知、模型+强度双降级与重置自动恢复（默认 `auto_downgrade=true`）：**5h / 7d 窗口 `<20%` / `≤10%`** 分别触发 warning / critical；warning 把模型降一级（Claude `opus → sonnet → haiku`、Codex `gpt-6.3-astra → gpt-6.2-sol → gpt-6.1-terra → gpt-6-luna`、DeepSeek `v4-pro → deepseek-flash`）并把 `high`/`xhigh`/`max` 降为 `medium`，critical 强度直接 `low` 并推荐富裕执行位；额度查询失败为 `unknown`（按请求配置执行，不误报“已恢复”）；窗口重置后自动切回原始期望配置（返回 `quota_recovered`）。
   - 返回里的 `quota_guard` 只含 `level/window/remaining_percent/downgraded/bypass/message`；`orchestrator_budget`（如 `Gemini 5h:27% 7d:19%`）是**你自己（Gemini 总控）**的缓存额度，`hint` 出现 `Gemini weekly <25%` 时立即 `/compact`、停止本地重读、合批小任务。
   - 按**真实难度**传 `reasoning_effort`，不要因旧的低额度提示长期锁死 `low`；收到 `quota_warning` 优先把可替代任务分流给富裕执行位。
3. **只读参考目录直连（免拷贝）**：涉及历史论文、样图库、文献模板或公共规范目录（含本地同步盘目录）时，直接通过 `read_only_dirs=[...]` 挂载给 Worker，不要把参考素材复制到每个 Worktree 里。
   - `read_only_dirs` 必须是**已存在目录的绝对路径列表**（相对路径/不存在路径会直接报错；与 `working_dir` 相同的条目会被丢弃，最多 16 个）。
   - **隔离边界要说清**：DeepSeek 以 `@ref1/@ref2` 由工具层强制只读；**Claude / Codex（CLI 模式）只是在提示词里声明“参考库只读约定”，并非 OS 级强制隔离**——尤其在 `full-access` 下它们物理上仍可写入这些目录。确需防篡改的参考库，请派给 DeepSeek 或用 `sandbox_mode="read-only"` 的纯审阅任务。
4. **完工汇报（强制，按批次）**：**每个批次 / 每个交付节点输出一张累计 Markdown 表**（不是每单一表），**每任务一行摘要**，列：`任务 | Agent | 实际模型/强度 | 状态·耗时 | 核心产出`；触发降级/`bypass` 须标注（如 `sonnet（降自 opus）`）。
5. **Windows 沙箱选型规则（写/测 vs 纯审阅，严格区分）**：
   - **写代码 / 跑测试 / 调用外部 Python 或审计脚本 / 读取工作区外 Skill 目录**（如 `.gemini/config/skills/`）的任务：在 Windows 下 `claude` 与 `codex` **首次 `dispatch_task` 必须直接传入 `sandbox_mode="full-access"`**（避免 `workspace-write` 拦截外部目录及 Codex Windows 沙箱 helper 初始化失败；`revise_task` 无法在已有 Codex 会话中热切沙箱模式）。
   - **纯审阅 / 调研 / 红队复检 / 盲测评委**等不需要写文件的任务：**一律保持 `sandbox_mode="read-only"`**，不要因为“Windows 下方便”而升级为 `full-access`。
   - `revise_task` 的 `sandbox_mode` 只接受 `read-only` / `workspace-write` / `full-access`，非法值会被拒绝；同一任务仍在运行时再次 `revise_task` 会被立即拒绝（先 `check_task` 等完成或 `cancel_task`）。
6. **总控省 Token 硬门槛（防 Gemini 额度暴烧）**：
   - 并行派发后一律 `check_task(task_ids=[...], wait_seconds=120)` 批量长等待，禁止逐个短轮询；预计 `<60s` 的微型任务**合批派发**（一单多项）。
   - **单会话派单 ≥8~10 次，或上下文明显膨胀（~100KB / 20 轮）时，必须提醒用户 `/compact` 或开新会话**。
   - 总控单次 `read_file` ≤200 行；**禁止总控自己大改工程文件或读大日志**，重读/长报告下放给 Codex / DeepSeek，只回传 200~400 字结构化摘要。
   - `check_task` 默认只回 `usage` 与前 **1200** 字 `output`，非必要不传 `full_output=true`。
7. **派单标题规范（强制）**：调用 `dispatch_task(..., task_label=...)` 或 `blind_benchmark(..., title=...)` 给 `claude`、`codex`、`deepseek` 派单时，必须按 **`MMDD｜类型｜主题`**（或 `类型｜主题`，服务端会自动按派单时刻补齐/校正 `MMDD`）命名：
   - **MMDD**：严格按**用户所在时区的派单日期**（四位月日，如 `0105`），由派单时刻 `created_at` 确定，同线程 `revise_task` 返工时保持原派单标题不变（严禁按 `updated_at` 改写）；
   - **类型**：从「`功能`、`设计`、`修复`、`优化`、`发布`、`探索`、`文档`、`研究`」中选且只选一个；有交叉时严格按 **`修复＞发布＞功能＞优化＞设计＞文档＞研究＞探索`** 判定；
   - **主题**：4–14 个汉字（中英混排 ≤ 24 字符），核心辨识词前置，与用户语言一致，不重复项目名，不含 `｜`、`|`、换行与多余标点，仅依据真实任务意图概括；
   - **分隔符**：全角竖线 `｜`，两侧无空格。
8. **Codex 6.3 Astra 与最高档规则**：
   - **用户显式点名**（如“用 Codex 6.3 Astra 做游戏开发”）：一律直通放行，不阻断、不劝退。
   - **总控自主升档**：禁止用于调研 / 审计 / 评审类任务；禁止 `full-access` 长周期构建（≥15–30 分钟）；目标执行器 `weekly <35%` 时禁止自主升档。
   - `auto_downgrade=false`：仅限用户显式点名，或目标执行器 `weekly >30%` 时使用；旁路会在 `quota_guard.bypass=true` 与 `hint` 中留痕。

| 执行器 (`worker`) | 日常/常规任务 | 大量推理/高难任务 | 默认参考工位（有盲测数据时以榜单为准） |
| :--- | :--- | :--- | :--- |
| `codex` | `gpt-6.2-sol` + `reasoning_effort="medium"` | `gpt-6.3-astra` + `reasoning_effort="high"` | 独立后端/科研计算与绘图脚本、指标汇总、疑难 Bug 修复、边界测试、高难盲测评委 |
| `claude` | `sonnet`（Sonnet 5.5）+ `reasoning_effort="medium"` | `opus`（Opus 5.5）+ `reasoning_effort="high"` | 架构/研究方案设计、学术写作主笔与论文精修、核心重构、终审、关键盲测评委 |
| `deepseek` | `deepseek-flash`（V4.1 Flash）+ `reasoning_effort="high"` | `deepseek-flash`（V4.1 Flash）+ `reasoning_effort="max"` | 高速低成本批量脚本/初筛/格式化/基础单测（`high`）；常规红队初审与盲测评委（`max` + `read-only`） |

**档位切换触发规则**：
- **日常不需要大量推理的任务（默认）**：Codex / Claude 走 **`medium`**（`gpt-6.2-sol` / `sonnet`），DeepSeek 走 **`high`**（`deepseek-flash`），省额度且响应快。
- **需要大量推理的高难任务**：Codex / Claude 显式升档到 **`high`**（自动切 **`gpt-6.3-astra`** / **`opus`**），DeepSeek 显式升档到 **`max`**（`deepseek-flash` `max`）——包括：高难度论文红队审计、关键/深度盲测评委、高难架构与研究方案设计、核心论文精修、复杂数学/防泄露排查。
- **盲测评委选型**：常规低成本盲评可用 `deepseek`（`deepseek-flash` `max`）；高难度论文或关键架构盲评优先指定 `judge_worker="codex"`（`gpt-6.3-astra` `high`）或 `judge_worker="claude"`（`opus` `high`）。

---

## 二、模式 A：软件工程协同（五步闭环）

### 1. 契约冻结（串行）
在派发代码修改前，先在主仓库产出并确认一份**单一事实来源契约**（如 `CONTRACT.md` / `SPEC.md`），明确：
- 核心数据结构 / API 接口契约；
- 每个 Agent 的**目录所有权边界**（禁止越界修改他人负责的文件）；
- 客观验收命令（如 `unittest` / `pytest` / `npm test` / `ruff`）。

### 2. Worktree 隔离并行派单
- **Worktree 前置基线快照**：调用 `worktree_create` 前，若主仓库存在未提交的新功能文件，务必先切出集成特性分支并提交基线与 `CONTRACT.md`，再从该分支创建各 Worker Worktree，避免并行 Worker 看不到未跟踪源码。
- 为每个并行写代码任务先调用 `worktree_create` 创建独立 Git Worktree 与分支，再使用 `dispatch_task(..., wait_seconds=0)` 并行派发。

**派单提示词必须包含四要素**：
1. **任务目标**：一句话说清交付物（派给 DeepSeek 且仓库有 `AGENTS.md` 时，首条要求先用 `read_file` 读取 `AGENTS.md`）。
2. **必读契约**：列出契约文件与相关接口文件（外部只读资料走 `read_only_dirs`）。
3. **修改边界**：明确允许修改的目录/文件，禁止越界。
4. **验收标准**：具体检查项或测试命令。

### 3. 异步汇总与双轨复检
1. 用 **`check_task(task_ids=[...], wait_seconds=120)`** 一次性批量等齐并行任务结果（避免高频短轮询浪费总控 Token）。
2. 调用 `worktree_diff(worktree_path=...)` 做**越界检查**与**定量检查**（单测/lint/typecheck）；在 Windows 沙箱中执行 `pytest` 验收测试时，统一传 `--basetemp=.pytest_tmp`（跑完即删），避免 `tmp_path` 访问 `AppData\Local\Temp` 触发 `PermissionError`。
3. 高风险模块执行**异构交叉复检**：禁止写代码的 Agent 自审，用 `sandbox_mode="read-only"` 派给另一位 Agent（如 DeepSeek `high` 红队审计、Codex 查边界漏洞、Claude 审架构一致性），按第四节分级举证协议执行。

### 4. 同线程返工
复检不达标时，**务必调用 `revise_task(task_id=..., feedback=...)`** 原线程发回具体 diff 问题和报错日志修订（不要新开会话重讲背景），按第四节有据反驳与上限协议收敛。

### 5. 集成与清理
向用户汇总各分支改动、验收结果与风险点，确认合并后调用 `worktree_cleanup` 清理临时 Worktree。

---

## 三、模式 B：学术写作 / 科研绘图 / 方案审稿协同（免强制 Worktree）

适用于论文写作与润色、实验方案定稿、科研图表仿绘/审校、PPT/本子打磨等**非多分支代码开发**场景（无需强建 Git Worktree）：

1. **风格与事实契约**：先明确目标体裁、字数/版式要求、禁止编造的数据边界、以及要遵循的写作/绘图 Skill（如 `qin-academic-writing`）；通过 `read_only_dirs` 挂载历史论文、实验输出或样图库目录。
2. **主笔生成（按榜单选型）**：查 `check_benchmark(category=...)` 选出该类别均分最高的模型/档位作为主笔产出初稿（绘图脚本优先派给 Codex，叙事与润色优先看盲测榜单）。
3. **异构红队审校（专治防御性写作 / AI 腔 / 图表瑕疵）**：
   - 派发给**与主笔不同家族的模型**（`sandbox_mode="read-only"`，推荐 `deepseek` `high` 或另一订阅模型）执行红队审计，重点核查：
     - **去防御性写作**：是否堆砌空洞免责套话、过度保守削弱核心贡献、或出现“delve / comprehensive tapestry”等 AI 腔；
     - **数据忠实度**：文中数字、结论、公式符号是否与真实实验结果/源数据逐一对齐；
     - **图表规范**（绘图任务）：字号、图例遮挡、色盲友好配色、坐标轴单位与量纲。
4. **同线程收敛返工**：将红队审计的具体问题清单通过 `revise_task(task_id=..., feedback=...)` 发回主笔原线程，按第四节有据反驳与上限协议收敛修订，避免重头重写引入新偏差。

---

## 四、交叉审阅与有据反驳协议（适用模式 A / B）

1. **分级触发门禁（防官僚化）**：
   - **L0（免互审）**：单文件小改、格式化、一次性脚本 → 直接单测/自检过关。
   - **L1（单轮轻互审，默认）**：常规模块开发、普通论文段落/图表 → 异构 `read-only` 审 1 轮 + 同线程 `revise_task` 处置，验收通过即止，不强制开第 2 轮复核。
   - **L2（双轮强互审）**：核心架构/安全/防数据泄露、论文主稿/终审、多模块复杂集成 → 启用完整双轮互审、原线程复核与分歧裁决。
2. **审阅方分级 + 举证硬门槛**：
   - 保持 `sandbox_mode="read-only"`，直接返回 ≤1200 字结构化正文（不落盘）；每条格式：`[ID][BLOCKER|MAJOR|MINOR] 位置 | 问题 | 依据 | 建议`。
   - `BLOCKER / MAJOR` 必须附可逐字校验依据（可复制命令+输出片段 / `路径:行号`+引号原文 / 契约或源数据条目）；无依据一律降为 `MINOR` 且不进入 `feedback`。
   - **软件 `BLOCKER`**：契约破坏、测试失败、越界修改、安全问题；**写作/绘图 `BLOCKER / MAJOR`**：数据不符、编造、公式符号错误、图字号 `<9pt` 或缺单位/图例遮挡/非色盲配色、逻辑断层或防御性写作（须引原文句并附缺失前提或通过 `read_only_dirs` 挂载的 Skill 条款号）。
3. **被审阅方有据反驳 + 查假下放**：
   - `revise_task` 强制要求作者在**回复首行**给出逐 ID 处置汇总（防 `check_task` 1200 字尾部截断），对每个 `BLOCKER / MAJOR` 明确表态 `ACCEPT(改动位置/引文)`、`PARTIAL(采纳部分+理由)` 或 `REJECT(测试/契约/源数据/反例证据)`，禁止盲从；`MINOR` 可不答。
   - **防伪证据与盲从**：总控仅对 1 条最关键 `BLOCKER` 做 O(1) 抽验，其余引文真伪由作者在反驳中核验——一旦实锤审阅方伪造引用，整份报告作废并换审阅方。代码走 `worktree_diff`、写作/绘图核对 `ACCEPT` 附带的改动后原文/图位置，声称 `ACCEPT` 而无实际改动即判盲从。
4. **复验、裁决与收敛上限**：
   - 默认最多 **2 轮**修订（每轮范围 = 上轮未关闭项 + 本轮新引入回归）；第 2 轮复核复用同一审阅线程。
   - 关闭 `BLOCKER` 前须定向复验原失败证据；`MAJOR` 的 `PARTIAL / REJECT` 须经总控确认接受风险或裁决。终止条件：`BLOCKER=0`、全部 `MAJOR` 已处置且验收通过。
   - 遇分歧且总控无法判定时派第三方家族只读裁定（关键裁决传 `auto_downgrade=false`）；超 2 轮未通过、验收因环境故障无法判定或换主笔达上限（最多 1 次），一律升级用户决策。被证实的审阅方误报模式按第六节沉淀为 Skill 禁令。

---

## 五、盲测选型（Blind A/B Benchmark）与能力矩阵沉淀

当需要用客观数据判断“在自己的某类任务上，到底哪个模型/哪一档在哪个细分维度最强”时：
1. 调用 `blind_benchmark(prompt=..., working_dir=..., category=..., candidates=[...], rubric=[...])`：
   - 并发执行 2~6 个候选（可跨家族或同家族比不同 `model`/`reasoning_effort`，默认 `read-only` 避免互相写冲突）；
   - 系统自动随机打乱并匿名成 `Candidate A/B/C`，由独立评委（默认 `deepseek-reasoner`，强制 `read-only`）按维度盲评打分后自动揭晓真身并写入 `.state/benchmarks.json`。
   - 候选正文以每轮随机 nonce 定界符包裹，伪造的分隔符与模型身份声明会被剥离；评委 JSON 会被严格校验（覆盖全部候选且不重复、包含全部 rubric 维度、分数为 0~10 的有限数、`winner` 必须是最高分），不合格的盲测直接判为 `failed`，不会污染榜单。
2. 连续 2~5 轮不同真实样本后，调用 `check_benchmark(category=...)`（或在右侧 **Agent Monitor → 盲测能力榜**）查看按类别和细分维度沉淀的胜率与均分矩阵，据此更新后续默认派单分工。

---

## 六、Skill 自进化闭环（每次关键任务或盲测后）

Skill 不是一劳永逸的静态提示词。每次完成重要交付、红队复检或盲测后，执行一次轻量 **Skill 复盘**：
1. **提炼可复用的失败模式或高分经验（最多 1~3 条）**：
   - 例如：人工/红队指出的共性问题（“仿绘图默认字号小于 9pt 看不清”“英文摘要易出现过度防御性从句”），或盲测榜单持续验证的分工规律（“某类别下 Claude 在去 AI 腔领先 Codex +1.4 分，Codex 在 LaTeX 指标脚本更稳”）。
   - 过滤掉一次性偶发上下文，只保留**跨任务可复用的硬规则**。
2. **先建议、后落盘（严禁静默改写）**：
   - 在向用户交付结果时，附带一份简短的 **「Skill 进化建议」**（指明建议更新哪份 `SKILL.md`，例如 `qin-academic-writing` 或 `multi-agent-orchestrator`，以及精确要新增/修订的 1~3 条规则）。
   - **经用户确认后**，用最小增量 edit 精准写入对应 `SKILL.md`（并避免重复堆砌导致提示词膨胀），形成“实战发现缺陷 → 盲测验证规律 → 沉淀回 Skill → 下一轮协同更强”的正循环。
