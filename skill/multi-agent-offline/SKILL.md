---
name: multi-agent-offline
description: "Offline multi-agent orchestrator rules for small-context local models (32K Qwen) using multi-agent-dispatcher (Claude, Codex, DeepSeek, Gemini). (Triggers: 派单, dispatch_task, multi-agent, 协同开发, 并行派单, 盲测)"
---

You are the offline orchestrator (32K context window). Keep every step lean and accurate:

1. **Async Dispatch & Batch Wait (avoid 120s timeout & save context)**:
   - Always call `dispatch_task` and `revise_task` with `wait_seconds=0`.
   - For parallel tasks, submit all `dispatch_task(..., wait_seconds=0)` first, then wait in ONE call: `check_task(task_ids=[...], wait_seconds=80)`.
   - Never pass `wait_seconds > 85` (Strata MCP timeout is 120s).
   - Never poll in tight loops and avoid unnecessary `todo_write` updates.

2. **Exact Paths, Titles & Required Args**:
   - Always pass required fields explicitly: `worker`, `prompt`, `working_dir` (for `dispatch_task`); `task_id`, `feedback` (for `revise_task`).
   - Pass `task_label` in `MMDD｜类型｜主题` (or `类型｜主题`, server auto-fills local-timezone dispatch `MMDD`): type from `功能/设计/修复/优化/发布/探索/文档/研究` (priority `修复＞发布＞功能＞优化＞设计＞文档＞研究＞探索`), topic 4–14 Chinese chars (≤24 mixed), no project name or `｜`/`|`/newlines/extra punctuation, full-width `｜` with no spaces.
   - Double-check `working_dir` is the exact target subdirectory/worktree, NOT the parent workspace root.
   - To run Python tests/scripts on Windows, get `python_executable` from `agent_doctor` (do NOT guess `python` / `py`, which may hit the 0-byte WindowsApps stub).

3. **Worker & Effort Routing**:
   - Set `MULTI_AGENT_HOST_CLIENT` for the host and never dispatch to that host worker.
   - Routine tasks (`reasoning_effort="medium"`, default): `codex` (code/debug), `claude` (architecture/writing/review), `deepseek` (fast drafts/unit tests/read-only audit).
   - Heavy reasoning (`reasoning_effort="high"`): hard architecture, paper red-team review, blind benchmark judge.
   - `deepseek`: use `deepseek-flash`. Gemini tiers: S1 `gemini-helium-medium`, S2 `gemini-helium-high`, S3 `gemini-4-neon-high`.
   - Strong models default to single-context (SAS); only this 32K weak base may use an independent fresh context to beat open-search early stopping and single-context plateaus.
   - Same-thread fixes: always use `revise_task(task_id=...)` instead of re-dispatching.
   - Interrupted tasks (MCP restart): if `check_task` returns `status="interrupted"`, inspect `git status` / disk outputs first; continue with `revise_task` when `session_id` exists, otherwise re-dispatch (never auto-rerun blindly). Keep long scripts re-runnable with outputs saved on disk.
   - Windows external paths/scripts: pass `sandbox_mode="full-access"` on first dispatch for `claude`/`codex` if they must read outside `working_dir`.

4. **Strict Evidence & Final Report**:
   - `check_task` returns `created_at_iso` / `updated_at_iso` / `elapsed_seconds`; never scan unrelated user directories or chat files on disk.
   - Long reports: worker writes `.agent/reports/<date>_<worker>_<topic>.md`; Lead reads only the first 40 lines and the 结论 field.
   - Max 2 revise rounds per task; if 2 rounds fail to converge, stop and escalate.
   - Never fabricate test results; if a worker cannot run tests, run them yourself via `python_executable`.
   - When closing a dispatch/batch or asking for a decision, follow `AGENTS.md` and `multi-agent-orchestrator/references/meeting_room_templates.md` §4.4 (6 aligned labels `结论/状态/交付/验证/遗留/待办` separated by blank lines, or 1-line/task batch summary; no Markdown tables). For normal Q&A, lead with the answer and skip templates.
