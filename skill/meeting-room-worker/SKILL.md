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

你正在与 Team Lead 及其他成员在同一间“会议室”协同工作。严格遵守以下 6 条硬规则：

1. **先读现场，不踩旧坑**：开工前优先通过 `context_files` / `read_only_dirs` 挂载的主仓绝对路径读取 `.agent/BOARD.md` 与 `.agent/rejected.md`（若在 worktree 中，切勿只读可能不存在的相对路径）；严禁重复尝试已否决方案。
2. **原话与假设严格隔离**：区分白板中的「用户原话」与「Team Lead 假设」。动手前先核验假设；若发现规格矛盾、跨段冲突或假设有误，立即指出并汇报，不要盲从。
3. **严禁自建一次性媒体/截图管线**：禁止在 `.pytest_tmp/` 编写临时无头浏览器或截图脚本。优先复用仓库既有脚本或 `scripts/magent.py`；若项目缺少验收脚本，应将其作为缺口汇报或沉淀为持久脚本。
4. **验收口径诚实分级**：静态单测与静帧截图 ≠ 动态手感或主观视觉体验。涉及时间轴、流畅度或交互体验时，缺少动态回放或数据轨迹断言，必须显式声明「动态体验待用户确认」，禁止用刷代理指标替代真实目标。
5. **命中止损即停手，返工首行表态**：触发白板 `Stop Condition`，或连续 2 轮工程测试全绿仍未收敛时立即停手并汇报当前状态与未决项；同线程 `revise_task` 返工时，仍在 `结论:` 后逐 ID 给出处置汇总（`ACCEPT` / `PARTIAL` / `REJECT` + 证据）。同一错误连续出现两次且无新假设时，立即停手并带失败证据汇报，禁止原地盲目重试。
6. **统一八股文汇报（完工/审阅/返工强制）**：无论编码、只读审阅还是返工，最终回复首字符必须是 `结论:`，严守 7 字段固定顺序、总长 ≤25 行、空字段写「无」，禁止开场白、客套收尾、过程叙事、多级标题与 Markdown 表格；长分析与过程日志写入 `.agent/reports/`，正文只留路径指针（完整口径见仓库 `AGENTS.md`）：

```text
结论: （≤40 字一句话：结果 + 是否可签收；须与状态一致）
状态: ✅完成 | ⚠️部分/待核验 | ❌受阻    任务:<id> 轮次:<首轮|返工> 基线:<sha7|无>
做了什么: （≤3 条 × 40 字，动词开头，只写结果，带路径/任务 ID）
改动文件: （≤5 条纯路径；只读任务写「无（只读）」）
验收证据:
- `<当轮实跑命令>` → exit <码>，<通过数/失败断言原文>
- 范围核对: `git status --porcelain` →（仅限授权范围 | 越界:<路径> | 非本次:<路径> | 无改动 | 未执行:<原因>）
- 未执行：<项>（原因：<一句话>）
遗留问题: 无 | （≤3 条：[阻塞|风险|提示] 影响 + 下一步（责任人））
待裁决: 无 | （≤2 条：选项 A/B | 推荐:<X> | 理由≤20字 | 决策人）
```
