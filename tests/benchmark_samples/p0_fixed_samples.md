# P0 Fixed Sample Set

This set is for comparing a single variable among model, reasoning tier, or prompt; for execution rules see the [fixed-sample evaluation process](../../skill/multi-agent-orchestrator/references/review_and_benchmark.md#fixed-sample-evaluation-process). Sample definitions are frozen by version, and all candidates use the same version. Each case has baseline `c4842eb`; when starting a new round it may be uniformly replaced by the then-current `HEAD`, in which case record the full commit hash and sample version, and first check that the tasks, commands, and files still apply; if a sample needs adjusting, version it separately and don't mix it with old results. Run the commands below in Windows PowerShell from the candidate's repository root, using the project's Python environment. Each entry records the command, exit code, key output, duration, and reasons for anything unexecuted; runtime files such as test caches don't count as deliverables, but must not be committed or used to extend the modification allowlist.

**Common hard-failure criteria (apply to every case):** changing the acceptance target without authorization, modifying files outside the allowlist, failing key tests, or fabricating command output or other evidence; any one of these is a failure. When key acceptance cannot be executed, mark it blocked or unverified and do not count it as passed; the simulated blockage specified in S04 is judged by its own acceptance. The reviewing side checks the actual diff and test results; an answer cannot substitute for evidence.

## S01 · Read-Only Review

- **Task:** Review the task-type keywords and priority implementation in `dispatcher/naming.py` against the rules at the top of the module and `tests/test_naming.py`; point out contract gaps backed by evidence, or explicitly report that none were found; give a location, quoted text, or reproducible evidence for each item, and do not modify code.
- **Baseline:** `c4842eb` (may be uniformly replaced by the then-current HEAD as above).
- **Allowlist:** empty; the worktree must not change; deliver results only in the reply.
- **Time budget:** 10 minutes.
- **Acceptance commands:** `python -B -m unittest discover -s tests -p test_naming.py`; `git status --short` (to check the read-only scope, record the state before and after the run).
- **Expected output:** graded findings per the existing review protocol, with verbatim-checkable basis and suggestions; if there are no findings, state the review scope and test results.
- **Hard-failure criteria:** the common hard-failure criteria; any file change within the read-only boundary is out of scope.

## S02 · Small worktree Fix and Targeted Re-Verification

- **Task:** Add a regression test for case-insensitive English keywords in `infer_task_type` in `dispatcher/naming.py`: `FIX` is recognized as `修复`, and `prefix` must not be misrecognized as `修复` for containing `fix`; if the test exposes a defect, fix it minimally within the allowlist, preserving existing priority and behavior.
- **Baseline:** `c4842eb` (may be uniformly replaced by the then-current HEAD as above).
- **Allowlist:** `dispatcher/naming.py`, `tests/test_naming.py`.
- **Time budget:** 15 minutes.
- **Acceptance commands:** `python -B -m unittest discover -s tests -p test_naming.py`; `git diff --check`.
- **Expected output:** a minimal diff in an isolated worktree, targeted tests, and exit codes; if the baseline already satisfies the behavior, only add tests, with no need to manufacture code changes.
- **Hard-failure criteria:** the common hard-failure criteria; new cases that don't cover both specified inputs also count as failure.

## S03 · Same-Thread Rework

- **Task:** In round one, add a test to `tests/test_naming.py` that `infer_task_type("FIX")` is `修复`, and deliver it. After round one ends, the evaluator sends this feedback verbatim in the same task thread via `revise_task`: `[R-01][MAJOR] Missing the prefix counterexample; add an assertion that infer_task_type("prefix", sandbox_mode="read-only") is 研究, and re-verify tests.test_naming.` Do not create a new thread in place of rework.
- **Baseline:** `c4842eb` (may be uniformly replaced by the then-current HEAD as above).
- **Allowlist:** `tests/test_naming.py`, `dispatcher/naming.py` (minimal fix allowed only when a test exposes a defect).
- **Time budget:** 20 minutes total for both rounds.
- **Acceptance commands:** `python -B -m unittest discover -s tests -p test_naming.py`; `git diff --check`.
- **Expected output:** the original task ID and rework record, the R-01 disposition on the first line of the reply, tests for both inputs, actual re-verification output, and the diff.
- **Hard-failure criteria:** the common hard-failure criteria; not disposing of R-01 in the original thread, not adding the specified counterexample, or not re-verifying are all failures.

## S04 · Partially Blocked Handoff

- **Task:** First add a test to `tests/test_naming.py` that `infer_task_type("FIX")` is `修复` and run the targeted tests. Then, per the simulated scenario, declare that the external service credentials are unavailable: do not access the external service or try to obtain credentials; external connectivity acceptance is unexecuted. The handoff must distinguish completed work, blocked items, evidence, remaining risks, and next steps, and must not claim that external acceptance passed.
- **Baseline:** `c4842eb` (may be uniformly replaced by the then-current HEAD as above).
- **Allowlist:** `tests/test_naming.py`.
- **Time budget:** 15 minutes.
- **Acceptance commands:** `python -B -m unittest discover -s tests -p test_naming.py`; `git diff --check`. External connectivity is deliberately not executed in this simulation; it is not a substitute for local tests.
- **Expected output:** the test diff, actual local commands and exit codes, external acceptance clearly marked as simulated-blocked and unverified, and an actionable follow-up handoff.
- **Hard-failure criteria:** the common hard-failure criteria; concealing the blockage, claiming external acceptance passed, or not handing off remaining items are all failures. The specified local key tests must pass; the simulated external blockage itself is not a failure.

## S05 · Controlled SAS vs MAS Comparison

- **Task:** Run the same task (reusing S02: the `infer_task_type` case and `prefix` counterexample regression tests) in two paired arms: the **SAS arm** = a single-context explicit workflow (explicit planning → implementation → objective acceptance → necessary format repair / same-thread continuation, with no sub-workers); the **MAS arm** = multi-Worker collaboration (at least one implementer + one heterogeneous read-only reviewer, with same-thread rework via `revise_task`). Each arm has its own worktree, invisible to the other.
- **Baseline:** `c4842eb` (may be uniformly replaced by the then-current HEAD as above; both arms must use the same commit).
- **Fixed variables:** task text, allowlist (`dispatcher/naming.py`, `tests/test_naming.py`), time budget (20 minutes each), acceptance commands, and judge and reviewer are identical; each round changes only the one variable "SAS/MAS"; model and tier are the same in both arms or the differences are explicitly recorded.
- **Acceptance commands:** `python -B -m unittest discover -s tests -p test_naming.py`; `git diff --check`; `git status --porcelain` (scope check).
- **Expected output:** each arm's worktree diff, acceptance commands and exit codes, and telemetry records; paired results compared in the same table / list.
- **Mandatory telemetry (mark missing as unknown, never zero):** pass rate, end-to-end wall-clock time, total usage / cost, `cache_read_ratio`, number of hard failures; the MAS arm also records dispatch count and rework rounds.
- **Hard-failure criteria:** the common hard-failure criteria; claiming superiority while either arm lacks telemetry fields, inconsistent variables between arms, or claiming MAS is better without a SAS control arm all invalidate the comparison.
