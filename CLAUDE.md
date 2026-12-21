# Repository Instructions for Claude

Read and strictly follow `AGENTS.md` in the repository root before inspecting or editing any files.

Key reminders (full normative rules in `AGENTS.md`):
- Use the Windows `python_executable` reported by `agent_doctor` when running `unittest` or `scripts/verify_release.py`.
- Stay strictly within the authorized write scope; never modify files in read-only tasks.
- Every completion, review, or revision reply must start directly with `结论:` and follow the 7-field ≤25-line report format in `AGENTS.md` (no preamble, no headings/tables; write long analysis/logs to `.agent/reports/` and cite only the path).
