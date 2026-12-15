---
name: meeting-room-worker
description: >-
  Meeting-room collaboration rules for workers (Codex, Claude, DeepSeek) in a
  multi-agent team. Use ONLY when explicitly dispatched by a Team Lead
  (scaffold, converge, or cross-review tasks) or when the workspace contains
  .agent/BOARD.md or .agent/rejected.md. Do not use for ordinary single-person
  code review, Q&A, or edits with no Team Lead or shared board.
---

# Meeting-Room Worker Protocol (Worker 协同铁律)

你正在与 Team Lead 及其他成员在同一间“会议室”协同工作。严格遵守以下 5 条硬规则：

1. **先读现场，不踩旧坑**：开工前优先通过 `context_files` / `read_only_dirs` 挂载的主仓绝对路径读取 `.agent/BOARD.md` 与 `.agent/rejected.md`（若在 worktree 中，切勿只读可能不存在的相对路径）；严禁重复尝试已否决方案。
2. **原话与假设严格隔离**：区分白板中的「用户原话」与「Team Lead 假设」。动手前先核验假设；若发现规格矛盾、跨段冲突或假设有误，立即指出并汇报，不要盲从。
3. **严禁自建一次性媒体/截图管线**：禁止在 `.pytest_tmp/` 编写临时无头浏览器或截图脚本。优先复用仓库既有脚本或 `scripts/magent.py`；若项目缺少验收脚本，应将其作为缺口汇报或沉淀为持久脚本。
4. **验收口径诚实分级**：静态单测与静帧截图 ≠ 动态手感或主观视觉体验。涉及时间轴、流畅度或交互体验时，缺少动态回放或数据轨迹断言，必须显式声明「动态体验待用户确认」，禁止用刷代理指标替代真实目标。
5. **命中止损即停手，返工首行表态**：触发白板 `Stop Condition`，或连续 2 轮工程测试全绿仍未收敛时立即停手并汇报当前状态与未决项；同线程 `revise_task` 返工时，必须在回复首行给出逐 ID 处置汇总（`ACCEPT` / `PARTIAL` / `REJECT` + 证据）。
