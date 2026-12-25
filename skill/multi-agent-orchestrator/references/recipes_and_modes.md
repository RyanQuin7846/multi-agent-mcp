# Default Recipes, Autonomy Boundary, and Reference Assumptions (`references/recipes_and_modes.md`)

Load this file when the Task Mode Decision Gate in `SKILL.md` reaches level 3, or when choosing a budget for a dispatch. Recipes are text defaults, not a workflow engine.

---

## 1. Four Default Recipes

Tiers (S1–S3) are defined in the `SKILL.md` executor table. Budgets are starting values, not measured optima; write the chosen values into the Boundary Card ([meeting_room_templates.md](meeting_room_templates.md) §3). "Rework" means `revise_task` in the original thread.

| Recipe | Anthropic Pattern | Use for | Workers | Tier | `timeout_seconds` | Rework cap |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| R1 | Routing | Local change, one clear domain | 1 | S1–S2 | 900 | 1 |
| R2 | Prompt Chaining + Loop | Standard coding / bug fix | 1 | S2 | 900–1800 | 2 |
| R3 | Evaluator-Optimizer | Core refactoring / high-risk change | 1 writer + 1 reviewer | S2–S3 | 1800 per task | 2 |
| R4 | Parallelization | Multi-view architecture / long-document / code audit | 2–3 readers | S2 | 900 per reader | 1 per reader |

### R1: Direct Single-Agent

- **Applies when**: the change is local, the domain and write scope are clear, and one acceptance command can judge it.
- **Steps**: (1) state goal, scope, and acceptance; (2) one Worker edits and self-checks; (3) the Lead checks the diff scope and re-runs the acceptance command.
- **Exit**: acceptance exits 0 and the diff is in scope. If one rework is not enough, switch to R2, counting that rework toward its cap.

### R2: Implement → Verify → Rework (≤2)

- **Applies when**: the task is a normal feature or bug fix with objective tests.
- **Steps**: (1) freeze the baseline commit and acceptance; for a bug, reproduce the failure first; (2) implement; (3) run acceptance and check the diff scope; (4) on failure, rework with the issue ID, failure evidence, and re-verification command.
- **Exit**: all acceptance passes. After 2 failed reworks, stop and report evidence and options to the user; do not open a new session to reset the count.

### R3: High-Risk Implement + Heterogeneous Review

- **Applies when**: the change touches core architecture, security / permissions, data integrity, or several modules, and can be rolled back. Without rollback or verification, use gate level 6 instead.
- **Steps**: (1) for complex work, run one read-only alignment round and record it on the board; (2) one writer implements in an isolated worktree and passes acceptance; (3) a `read-only` reviewer from a different model family checks the result; (4) the writer disposes of each finding by ID and re-verifies; (5) the Lead checks the key evidence.
- **Exit**: `BLOCKER=0`, every `MAJOR` disposed, and acceptance passes. Unresolved after 2 rounds → escalate. Finding format and rebuttal rules: [review_and_benchmark.md](review_and_benchmark.md) §1.
- **Writing / plotting**: use the same flow without a worktree; replace test commands with checks against source data and the style contract.

### R4: Parallel Read-Only Review & Synthesis

- **Applies when**: the question benefits from independent views and no file needs to change.
- **Steps**: (1) give each reader a distinct question or section, the same baseline, and a length cap; (2) dispatch all with `sandbox_mode="read-only"` and `wait_seconds=0`, without sharing one reader's findings with another; (3) batch-wait with `check_task`; (4) the Lead merges duplicates, checks key citations, and lists disagreements instead of averaging them away.
- **Exit**: every assigned question has an answer with evidence or is marked open. Any resulting edit is a new task under R1–R3.

---

## 2. Autonomy vs. Hard Boundary

**Tactics: the Agent decides.** Recipes are defaults. The Agent may change the steps, their order, and its debugging approach, and writes a one-line reason when it departs from the recipe.

**Rules: the Agent proposes, the user approves.**

- Write scope and sole-writer assignment
- Acceptance criteria, including tests and thresholds
- Budget cap: time, rework rounds, and Worker count
- Sandbox level
- `AGENTS.md` and the Skills themselves

A proposal names the rule, the evidence, and the suggested change. Until it is approved, continue with work inside the current boundary, or stop if none remains.

### Action Risk Tiers

| Tier | Scope | Default Gate |
| :--- | :--- | :--- |
| Low | Read-only inspection, search, analysis | Auto-allow (`read-only`) |
| Medium | Reversible edits inside an isolated worktree or authorized scope | Allow with objective acceptance + diff check |
| High | Irreversible or global actions (`worktree_cleanup(force=true)`, `git push`, deleting external files, changing `AGENTS.md` / Skills) | Require explicit human confirmation |

---

## 3. Stage 0 Default Reference Assumptions

Recorded 2026-12-25. These are working assumptions behind the gate and recipes, not results measured in this repository.

Sources:

- Anthropic, *Building Effective Agents* (Dec 2024)
- OpenAI, *A Practical Guide to Building Agents* (Jan 2026)

**Still in use**

- Start with the simplest approach and add complexity only when it brings a measurable gain.
- Put effort into the agent-computer interface (ACI): clear tool names, parameters, and errors. When a Worker repeats the same parameter or tool mistake, prefer poka-yoke (tighten tool validation / error messages) over adding more prompt prohibitions.
- Define stop conditions before starting.
- Layer guardrails, and keep a human in the loop (HITL) for high-risk or irreversible actions.

**Changed with stronger models + Skills**

- Do not split chains or assign roles only to compensate for a weak model; one capable context with the right Skill is the default. Exception: a weak base model may still need a fresh context to overcome early stopping.
- The case for MAS is now isolated context, parallel work on mutually exclusive domains, and independent verification.

**Reopen when** any of these happens:

- A default model generation or the executor table changes.
- `magent stats` shows rising rework rounds or cost, or a falling pass rate.
- `blind_benchmark` with a SAS control arm contradicts a default ([review_and_benchmark.md](review_and_benchmark.md) §2).
- The same recipe is reused often with stable inputs and outputs; then consider moving it into the `magent` CLI.

Also check `magent stats` and accumulated `blind_benchmark` results periodically, at batch retrospectives. Propose changes with evidence and apply them after user approval.
