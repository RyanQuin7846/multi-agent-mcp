# Repository Collaboration Rules

- Run tests from the repository root: `python -m unittest discover -s tests -p "test_*.py"`; single-file example: `python -m unittest tests.test_magent_cli -v`. Use `python scripts/verify_release.py` for Windows release verification.
- On Windows, prefer the executable path from `python_executable` reported by `agent_doctor`; in PowerShell run `& "<python_executable>" -m unittest ...` or `& "<python_executable>" scripts/verify_release.py`. Do not guess `python` / `py`.
- Writes are limited to the task's authorized scope. Each file or directory (and its worktree) has one explicit sole writer; other participants only read or report deltas. The Team Lead maintains the shared board with current status and next step; history is appended via `magent board append`.
- Every dispatch states the baseline commit, working directory / worktree, permitted write scope with its sole writer, and objective acceptance commands.
- At sign-off, check the exit codes and key output of the commands actually executed, and check the actual worktree diff against the authorized scope. Same-thread rework includes issue IDs, failure evidence, and re-verification commands.
- Architecture boundary: multi-agent-mcp is only a human-in-the-loop, synchronous / session-level MCP dispatcher. It does not listen on persistent ports and has no built-in background event scheduler. For timed or external-event triggers, an external system invokes the magent CLI as a command.
- Language convention: write all repository code, tests, comments, docs, and Skill Markdown in English, preserving only required Chinese protocol literals, trigger keywords, and canonical template originals (with `README.zh-CN.md` as the sole Chinese README).

## Report Format (unified for Worker / Lead; converged at the three-party meeting, 1220)

Worker completion / rework reports: fixed fields, fixed order, ≤25 lines total; write 「无」 in empty fields; a missing field is non-compliant and is rejected at sign-off. (v2: three-party meeting 1220 convergence + R1/R2 review applied)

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

- For writable tasks only, record any unrequested architecture, design or UX choices under `做了什么` as up to three `- 自主决策: <选择> | <理由> | <弃用备选>` sub-bullets. Escalations and scope changes belong in `待裁决`.
- The conclusion goes on the first line and matches the status (✅ = can be signed off; for ⚠️/❌ say in the conclusion what is missing); the Lead can decide from the first two lines alone.
- The baseline is copied from the first 7 characters of the dispatch's baseline commit; never infer or invent it. If the dispatch gives none, write `基线:无`.
- Check scope with `git status --porcelain` (diff misses untracked out-of-scope files); mark pre-existing dirty paths in the repo as `非本次:`; a non-empty `越界` forbids ✅; without actually running the check, never write 「无改动」.
- Verdict criteria: ✅ = every acceptance command actually ran and passed and there are no open issues. Any 「未执行」 or partial pass → must be ⚠️, ✅ forbidden. Failed commands must be listed. "Should pass" without a command run in this round = unverified.
- Open-issue levels: [阻塞] = must not be signed off until resolved; [风险] = can be signed off but has consequences; [提示] = informational only. The next step always names an owner.
- Every pending decision carries 「推荐:<X>」 + a decision maker; otherwise it is non-compliant. State results with numbers or comparisons (e.g. "all 12 cases pass", not "basically passes").
- Redaction: no raw keys / credentials / tokens in reports or logs; write only paths + environment variable names.
- The final reply contains only the report body: the first characters must be `结论:`. No preamble, self-description, or polite sign-off (lines such as 「已完成…」 or 「以下是汇报全文：」 are defensive filler and are rejected at sign-off). This also applies when the dispatch prompt asks for the full text to be pasted.
- `[AC-n]` acceptance numbering (officially enabled): when a dispatch passes `acceptance`, the server generates an `[AC-1]`..`[AC-n]` checklist and appends it to the end of the dispatch prompt. Worker reports must cite every number, each with `exit <码>` or 「未执行」 and the reason. The server's `ac_gate` only checks format completeness (whether every number is cited and carries an exit code or 「未执行」); it does not mean the commands really passed and does not replace the Lead's own verification runs. Without `acceptance`, numbering is not evaluated; do not invent AC labels. Example: `skill/multi-agent-orchestrator/references/meeting_room_templates.md` §3.
- Rework reports still start with the conclusion line, followed by a disposition per ID: `R-01 ACCEPT(证据) | R-02 PARTIAL(…) | R-03 REJECT(证据)`.
- Put process narrative and long logs in `.agent/reports/`; the report keeps only the path pointer.
- Forbidden: process narrative ("I first… then…"), defensive filler, hiding failures under ✅, silently changing criteria or exceeding scope, multi-level headings / tables, raw secrets.

Lead board line (`magent board append`, single line ≤200 characters; the only owner spelling is `TeamLead`):

```text
<任务简称><状态> | 做:<结果+路径> | 证:<命令→exit/通过数> | 签收:<Lead 复核或「待核」> | 留:<未解决或无> | 下一步:<责任人+动作；待裁决写裁决人+决策>
```

Do not write `[角色]`/`[时间]` in the body (the CLI adds them); the board line and the Worker report must agree on status.

Lead deliveries to the user (converged at the 1220 three-party talk): the closing report (`结论/状态/交付/验证/遗留` + `待办`, all two-character labels aligned, ≤12 lines), batch summary (1 line per task, ≤15 lines), and decision request (`问/选/荐/影响`, ≤8 lines) use templates. Everyday Q&A does not; it only needs the answer in the first sentence.
Trigger: use a template only when the reply closes a dispatch / batch or needs a user decision; when unsure, don't; treat every user follow-up as everyday Q&A.
Full text and examples: `skill/multi-agent-orchestrator/references/meeting_room_templates.md` §4.4. Status wording must be consistent across all three (Worker report / board / user reply).
