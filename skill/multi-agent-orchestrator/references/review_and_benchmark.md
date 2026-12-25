# Cross-Review, Blind-Test Selection, and Skill Self-Evolution Protocol (`references/review_and_benchmark.md`)

Follow this file when entering code / manuscript cross-review, blind comparison, or a post-task Skill retrospective.

---

## 1. Cross-Review and Evidence-Based Rebuttal Protocol (Modes A / B)

1. **Tiered trigger gate (against bureaucracy)**:
   - **L0 (no peer review)**: small single-file change, formatting, one-off script → pass on unit tests / self-check.
   - **L1 (risk-triggered single-round light review)**: routine low-risk small fixes prefer same-thread self-check + objective acceptance commands, with no heterogeneous review by default. For core architecture, security / permissions, high-risk cross-module changes, external factual claims, or when independent evidence is needed, run 1 round of heterogeneous `read-only` review + same-thread `revise_task` disposition; stop once acceptance passes, with no forced round-2 re-check.
   - **L2 (two-round strong review)**: core architecture / security / data-leak prevention, paper lead draft / final review, complex multi-module integration → full two-round review, original-thread re-check, and dispute ruling.

2. **Reviewer grading + hard evidence bar**:
   - Keep `sandbox_mode="read-only"` and return a structured body of ≤1200 characters directly (not written to disk); each item: `[ID][BLOCKER|MAJOR|MINOR] location | problem | basis | suggestion`.
   - `BLOCKER / MAJOR` must include verbatim-checkable basis (copyable command + output excerpt / `path:line` + quoted original / contract or source-data entry); without basis it is downgraded to `MINOR` and excluded from `feedback`.
   - **Software `BLOCKER`**: broken contract, failing tests, out-of-scope edits, security issues. **Writing / plotting `BLOCKER / MAJOR`**: data mismatch, fabrication, formula symbol errors, figure font `<9pt` or missing units / legend occlusion / non-color-blind-safe palette, logic gaps or defensive writing (quote the original sentence and give the missing premise, or the clause number of a Skill mounted via `read_only_dirs`).

   **Review examples (ordered by impact; fill angle brackets with real evidence)**

   - `[R-01][BLOCKER] <path:line> | Appending a record overwrote existing board content | <command actually run and output excerpt showing old content lost> | Re-run the original failing case after the fix.`
   - `[R-02][MAJOR] <path:line> | Acceptance notes lack how to report unexecuted items | <corresponding contract entry and original doc text> | Add status and reason for unexecuted items.`
   - **Safety boundaries listed separately**: <this round's applicable sandbox, permissions, file ownership, credential, and merge boundaries, plus verification evidence>.

3. **Evidence-based rebuttal by the reviewee + delegated fake-checking**:
   - `revise_task` requires the author to give a per-ID disposition summary on the **first line of the reply** (guards against `check_task` truncation), taking an explicit position on each `BLOCKER / MAJOR`: `ACCEPT(change location/quote)`, `PARTIAL(adopted part + reason)`, or `REJECT(test/contract/source-data/counterexample evidence)`; no blind compliance. `MINOR` may go unanswered.
   - **Against fake evidence and blind compliance**: the Team Lead spot-checks only the 1 most critical `BLOCKER` in O(1); the authenticity of other citations is verified by the author during rebuttal. Once a reviewer is proven to have forged a citation, the whole report is void and the reviewer is replaced. Check code via `worktree_diff`; check writing / plotting via the revised text / figure location attached to each `ACCEPT`. Claiming `ACCEPT` without an actual change counts as blind compliance.

4. **Re-verification, ruling, and convergence cap**:
   - By default at most **2 rounds** of revision (each round's scope = items left open last round + regressions newly introduced this round); the round-2 re-check reuses the same review thread.
   - Before closing a `BLOCKER`, re-verify the original failure evidence specifically; `PARTIAL / REJECT` on a `MAJOR` requires the Team Lead to accept the risk or rule. Termination: `BLOCKER=0`, every `MAJOR` disposed, and acceptance passed.
   - On a dispute that can't be decided, send a third-party family for a read-only ruling (pass `auto_downgrade=false` for key rulings). Failing after 2 rounds, undecidable environment faults, or hitting the cap on changing the lead author (at most once) all escalate to the user. Confirmed reviewer false-positive patterns are distilled into Skill prohibitions per Section 3.

---

## 2. Blind A/B Benchmark Selection and Capability Matrix

When you need objective data on "which model / tier is strongest, on which sub-dimension, for a class of your own tasks":
1. Call `blind_benchmark(prompt=..., working_dir=..., category=..., candidates=[...], rubric=[...])`:
   - Runs 2~6 candidates concurrently (default `read-only` to avoid write conflicts);
   - The system shuffles and anonymizes them as `Candidate A/B/C`; an independent judge (forced `read-only`; **preferably pass `judge_worker="claude"` + `claude-sonnet-5-6:medium` explicitly**, switching to `codex` when testing Claude; the code default `deepseek` is the zero-subscription-quota fallback) scores blind by dimension, then identities are revealed and written to `.state/benchmarks.json`.
   - Candidate bodies are wrapped in random nonce delimiters and the judge JSON is strictly validated (covers all candidates and all rubric dimensions, finite numbers 0~10, `winner` is the top score); failures are marked `failed`.
2. After 2~5 rounds on different real samples, call `check_benchmark(category=...)` to view the win-rate and mean-score matrix accumulated by category and sub-dimension, as supplementary input for evaluating later default dispatch roles; changing default routing also requires the fixed-sample evaluation process below.

3. **SAS control arm**: when evaluating a multi-agent (MAS) scheme or a high-tier model, pair it with an equally optimized single-context (SAS) workflow as the control arm: explicit planning + objective acceptance + necessary format repair / continuation, with identical task, baseline, budget, and acceptance in both arms. Record end-to-end wall-clock time, total usage / cost, `cache_read_ratio`, and pass rate; mark missing usage as unknown, never zero. MAS superiority claims without a control arm are not accepted.

### Fixed-Sample Evaluation Process

Fixed tasks with their baselines, allowlists, budgets, and acceptance commands are in the [P0 fixed sample set](../../../tests/benchmark_samples/p0_fixed_samples.md). Before a round, freeze the sample version and actual baseline commit; keep environment, task, budget, acceptance, and judge identical between control and candidate groups, changing only one of model, reasoning tier, or prompt each time, and record requested config, actually executed config, and any downgrade.

1. Read-only samples use the existing `blind_benchmark`; for write samples each candidate runs in its own worktree on the same baseline, with no shared write directory. Keep the original task and feedback record for same-thread rework; keep the actual blocking evidence for blocked samples.
2. Reviewers first check each worktree's `worktree_diff`, allowlist, actual acceptance commands, exit codes, and output, then compare artifacts and evidence anonymously. Changing the acceptance target without authorization, out-of-scope edits, failing key tests, or fabricated evidence are hard failures not offset by blind scores; unexecuted acceptance is marked unverified and must not be claimed as passed.
3. For candidates that all pass the hard gates, re-evaluate with swapped presentation order, and manually spot-check disputed cases and their raw evidence. Record sample-level results and re-evaluation order so automated scores are not treated as fact-checking.
4. Summarize existing blind results with `check_benchmark` and, with task and usage records, aggregate per sample the pass rate, duration, tokens, quota increment, and rework count; record manual comparison results for write samples separately; mark missing or unobtainable usage unknown, never zero. State sample count, failures, and unverified items when comparing.
5. Only after completing and passing one round covering representative samples, evaluate whether to adjust default routing; save the original config, rationale, and results for rollback. The earlier continued evaluation on different real samples remains a supplement.
---

## 3. Skill Self-Evolution Loop (after each key task or blind test)

1. **Route to `harness-evolution` for evidence-based diagnosis**: for improving Harness / Skills / rules from execution traces or auditing bloat in always-on text, invoke the global skill `harness-evolution` to do two-dimensional decomposition, component cost routing, and anti-fake attribution (mixed multi-site changes not isolated must be marked `confounded`, not re-run must be marked `unvalidated`, and with no clear control evidence output `NO_ENTRY`, so pseudo-experience never gets stored).
2. **Distill reusable failure patterns or high-scoring experience (at most 1~3)**: filter out one-off incidental context; keep only evidence-backed hard rules reusable across tasks.
3. **Suggest first, write later (no silent rewrites)**: when delivering results to the user, attach a brief "Skill evolution suggestion" (naming which `SKILL.md` to update and the exact 1~3 rules), and write them with a minimal incremental edit **after the user confirms**.
