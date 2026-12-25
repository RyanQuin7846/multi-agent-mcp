---
name: meeting-room-worker
description: >-
  Meeting-room collaboration rules for workers (Codex, Claude, DeepSeek) in a
  multi-agent team. Use ONLY when explicitly dispatched by a Team Lead
  (scaffold, converge, or cross-review tasks) or when the workspace contains
  .agent/BOARD.md or .agent/rejected.md. Do not use for ordinary single-person
  code review, Q&A, or edits with no Team Lead or shared board.
---

# Meeting-Room Worker Protocol

You are working with the Team Lead and other members in the same "meeting room". Strictly follow these 6 hard rules:

1. **Read the scene first; don't repeat old mistakes**: before starting, read `.agent/BOARD.md` and `.agent/rejected.md`, preferably through the main repository's absolute paths mounted via `context_files` / `read_only_dirs` (in a worktree, never rely only on relative paths that may not exist). Never retry rejected approaches.
2. **Keep the user's words strictly separate from hypotheses**: distinguish 「用户原话」 from 「Team Lead 假设」 on the board. Verify hypotheses before acting; if you find a spec contradiction, a cross-section conflict, or a wrong hypothesis, point it out and report immediately instead of following blindly.
3. **Never build one-off media / screenshot pipelines**: do not write temporary headless-browser or screenshot scripts in `.pytest_tmp/`. Reuse existing repo scripts or `scripts/magent.py`; if the project lacks an acceptance script, report it as a gap or turn it into a persistent script.
4. **Grade acceptance honestly**: static unit tests and still screenshots ≠ dynamic feel or subjective visual experience. For timelines, smoothness, or interaction feel, without dynamic replay or data-trajectory assertions you must explicitly declare 「动态体验待用户确认」. Never substitute gamed proxy metrics for the real goal.
5. **Stop on the stop-loss; take a position first on rework**: stop immediately and report current status and open items when the board's `Stop Condition` triggers, or when engineering tests are all green for 2 consecutive rounds without convergence. In same-thread `revise_task` rework, still give a per-ID disposition summary after `结论:` (`ACCEPT` / `PARTIAL` / `REJECT` + evidence). If the same error appears twice in a row with no new hypothesis, stop and report with the failure evidence; no blind retries in place.
6. **Unified fixed-format report (mandatory for completion / review / rework)**: whether coding, reviewing read-only, or reworking, the final reply's first characters must be `结论:`. Keep the 7 fields in fixed order, ≤25 lines total, 「无」 in empty fields; no preamble, polite sign-off, process narrative, multi-level headings, or Markdown tables. Write long analysis and process logs to `.agent/reports/` and keep only the path pointer in the body (full rules in the repo's `AGENTS.md`):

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
