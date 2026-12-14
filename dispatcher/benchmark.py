"""Blind A/B/C Benchmark engine with randomized anonymization, LLM judging, and capability leaderboard."""

from __future__ import annotations

import json
import os
import random
import re
import threading
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

from .manager import DispatchManager, VALID_REASONING_EFFORTS, VALID_SANDBOX_MODES, VALID_WORKERS
from .store import (
    DEFAULT_LEASE_SECONDS,
    INSTANCE_ID,
    atomic_write_text,
    file_signature,
    interprocess_lock,
    lease_expired,
    merge_records,
    read_json_map,
)


DEFAULT_RUBRICS: dict[str, list[str]] = {
    "academic_writing": ["自然度与去AI腔", "逻辑严谨与忠实度", "学术表达精准度", "指令遵循度"],
    "writing": ["自然度与人性化", "结构与逻辑清晰度", "信息准确度", "指令遵循度"],
    "code": ["正确性与边界处理", "代码清晰与可维护性", "工程效率与实践", "指令遵循度"],
    "review": ["缺陷命中深度", "证据与定位准确性", "改进建议可执行性", "指令遵循度"],
    "plotting": ["图表可读性与美观度", "代码可运行性", "数据忠实度", "指令遵循度"],
    "general": ["准确性与可靠性", "深度与实用性", "清晰度与可读性", "指令遵循度"],
}


def _default_rubric_for(category: str) -> list[str]:
    key = (category or "").strip().lower()
    if key in DEFAULT_RUBRICS:
        return list(DEFAULT_RUBRICS[key])
    if any(tok in key for tok in ("write", "polish", "paper", "abstract", "学术", "写作", "润色")):
        return list(DEFAULT_RUBRICS["academic_writing"])
    if any(tok in key for tok in ("code", "bug", "test", "script", "refactor", "代码", "脚本")):
        return list(DEFAULT_RUBRICS["code"])
    if any(tok in key for tok in ("review", "audit", "math", "redteam", "审计", "复检", "数学")):
        return list(DEFAULT_RUBRICS["review"])
    if any(tok in key for tok in ("plot", "figure", "chart", "vis", "绘图", "作图")):
        return list(DEFAULT_RUBRICS["plotting"])
    return list(DEFAULT_RUBRICS["general"])


def _candidate_profile_key(cand: dict[str, Any]) -> str:
    worker = str(cand.get("worker") or "").strip().lower()
    model = str(cand.get("model") or "").strip()
    effort = str(cand.get("reasoning_effort") or "").strip().lower()
    parts = [worker]
    if model:
        parts.append(model)
    if effort:
        parts.append(effort)
    return ":".join(parts)


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    # Prefer fenced ```json ... ``` block if present
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    for block in reversed(fenced):
        try:
            parsed = json.loads(block)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    # Direct parse
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    # Outermost braces slice
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return None


def _build_blind_judge_prompt(
    task_prompt: str,
    category: str,
    rubric: list[str],
    anonymized_entries: list[dict[str, Any]],
) -> str:
    dim_lines = "\n".join(f"  - {dim} (0-10 分，可保留 1 位小数)" for dim in rubric)
    cand_blocks: list[str] = []
    for entry in anonymized_entries:
        label = entry["blind_label"]
        out_text = str(entry.get("output") or "").strip()
        if len(out_text) > 14000:
            out_text = out_text[:14000] + "\n...[truncated for length]..."
        cand_blocks.append(f"=== {label} ===\n{out_text}\n=== END {label} ===")

    schema_example = {
        "winner": anonymized_entries[0]["blind_label"],
        "summary": "一句话总结各候选核心差异与胜出原因",
        "evaluations": [
            {
                "candidate": anonymized_entries[0]["blind_label"],
                "overall_score": 8.5,
                "dimension_scores": {dim: 8.5 for dim in rubric},
                "strengths": ["优点1"],
                "weaknesses": ["缺点1"],
            }
        ],
    }

    return (
        "你是一位严格、客观的匿名盲测评委（Blind Evaluator）。\n"
        "以下多个候选回答由不同 AI 模型独立完成，身份已完全随机打乱隐藏。你**禁止猜测模型身份**，仅根据回答本身的质量客观打分。\n"
        "注意：不要读、改任何文件，直接基于下方材料完成评估。\n\n"
        f"## 评测场景类别\n{category}\n\n"
        f"## 原始任务提示词\n{task_prompt}\n\n"
        f"## 评分维度（每项 0~10 分）\n{dim_lines}\n\n"
        "## 匿名候选回答\n"
        + "\n\n".join(cand_blocks)
        + "\n\n## 输出要求（严格遵守）\n"
        "请只输出一个合法 JSON 对象（可用 ```json ... ``` 包裹），字段结构严格如下：\n"
        "```json\n"
        + json.dumps(schema_example, ensure_ascii=False, indent=2)
        + "\n```\n"
        "要求：\n"
        "1. `evaluations` 必须覆盖每一个候选（名称与上方 `Candidate A/B/...` 严格一致）。\n"
        "2. `dimension_scores` 必须包含上方每一个评分维度，数值为 0~10 的数字。\n"
        "3. `winner` 必须是综合得分最高的候选标签（如 `Candidate B`）。\n"
        "4. `strengths` / `weaknesses` / `summary` 使用简洁中文，指出具体差异与短板。\n"
    )


class BenchmarkStore:
    """Thread- and process-safe JSON persistence for blind benchmarks (read-merge-write under a file lock)."""

    def __init__(self, state_dir: Path, lease_seconds: float = DEFAULT_LEASE_SECONDS) -> None:
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.file_path = self.state_dir / "benchmarks.json"
        self.lock_file = self.state_dir / "benchmarks.json.lock"
        self.lease_seconds = float(lease_seconds)
        self.instance_id = INSTANCE_ID
        self._lock = threading.RLock()
        self._items: dict[str, dict[str, Any]] = {}
        self._disk_sig: tuple[int, int, int] | None = None
        self._dirty: set[str] = set()
        self._load()

    def _load(self) -> None:
        with self._lock, interprocess_lock(self.lock_file):
            corrupt = False
            read_failed = False
            try:
                data, corrupt = read_json_map(self.file_path)
            except OSError:
                data = {}
                read_failed = True
            self._items = data
            # Never remember the signature of a file we failed to read, so the next merge retries the disk.
            self._disk_sig = None if read_failed else file_signature(self.file_path)

            # Only benchmarks whose owning process is gone are interrupted; live sibling instances are untouched.
            changed = False
            now = time.time()
            for bid, rec in self._items.items():
                if rec.get("status") in ("running", "judging") and lease_expired(rec, self.lease_seconds, now):
                    rec["status"] = "interrupted"
                    rec["error"] = "MCP server restarted while benchmark was running (owner process is gone)."
                    rec["updated_at"] = now
                    self._dirty.add(bid)
                    changed = True
            if changed or corrupt:
                self._write_locked()

    def _merge_from_disk_locked(self) -> None:
        sig = file_signature(self.file_path)
        if sig is None or sig == self._disk_sig:
            return
        try:
            disk, _corrupt = read_json_map(self.file_path)
        except OSError:
            return
        merge_records(self._items, disk, self._dirty)
        self._disk_sig = file_signature(self.file_path)

    def _write_locked(self) -> None:
        atomic_write_text(self.file_path, json.dumps(self._items, ensure_ascii=False, indent=2))
        self._disk_sig = file_signature(self.file_path)
        self._dirty.clear()

    def _save_locked(self) -> None:
        with interprocess_lock(self.lock_file):
            self._merge_from_disk_locked()
            self._write_locked()

    def _refresh_locked(self) -> None:
        if file_signature(self.file_path) == self._disk_sig:
            return
        with interprocess_lock(self.lock_file, timeout=2.0):
            self._merge_from_disk_locked()

    def create(self, benchmark_id: str, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            full = {
                "benchmark_id": benchmark_id,
                "created_at": now,
                "updated_at": now,
                "owner_pid": os.getpid(),
                "owner_instance_id": self.instance_id,
                "heartbeat_at": now,
                **record,
            }
            self._items[benchmark_id] = full
            self._dirty.add(benchmark_id)
            self._save_locked()
            return dict(full)

    def update(self, benchmark_id: str, **updates: Any) -> dict[str, Any]:
        with self._lock:
            if benchmark_id not in self._items:
                raise KeyError(f"Benchmark not found: {benchmark_id}")
            rec = self._items[benchmark_id]
            rec.update(updates)
            now = time.time()
            rec["updated_at"] = now
            if rec.get("owner_instance_id") == self.instance_id:
                rec["heartbeat_at"] = now
            self._dirty.add(benchmark_id)
            self._save_locked()
            return dict(rec)

    def get(self, benchmark_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._refresh_locked()
            rec = self._items.get(benchmark_id)
            return dict(rec) if rec else None

    def list_recent(self, limit: int = 20, category: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            self._refresh_locked()
            vals = list(self._items.values())
            if category:
                cat_l = category.strip().lower()
                vals = [v for v in vals if str(v.get("category") or "").strip().lower() == cat_l]
            vals.sort(key=lambda item: item.get("updated_at", 0), reverse=True)
            return [dict(v) for v in vals[:limit]]


class BenchmarkManager:
    """Runs parallel blind benchmarks across workers and aggregates per-category leaderboards."""

    def __init__(self, state_dir: Path, dispatch_manager: DispatchManager) -> None:
        self.store = BenchmarkStore(state_dir)
        self.dispatcher = dispatch_manager
        self._lock = threading.RLock()
        self._events: dict[str, threading.Event] = {}

    def _cancel_on_deadline(self, task_id: str, view: dict[str, Any], role: str) -> dict[str, Any]:
        """Cancel a still-running benchmark task whose deadline expired; return a non-running view."""
        cancel_res: dict[str, Any] = {}
        try:
            cancel_res = self.dispatcher.cancel_task(task_id) or {}
        except Exception as exc:  # noqa: BLE001 - never let cancellation errors kill the runner
            cancel_res = {"cancelled": False, "cancel_state": "error", "note": str(exc)}
        cancel_state = cancel_res.get("cancel_state") or ("done" if cancel_res.get("cancelled") else "requested")
        status = cancel_res.get("status")
        if cancel_res.get("cancelled") and status and status != "running":
            final_status = status
        else:
            final_status = "timeout"
        return {
            **view,
            "status": final_status,
            "error": (
                f"Benchmark {role} exceeded deadline; cancel_task issued "
                f"(cancelled={bool(cancel_res.get('cancelled'))}, cancel_state={cancel_state})."
            ),
            "cancel": {
                "cancelled": bool(cancel_res.get("cancelled")),
                "cancel_state": cancel_state,
                "status": status,
            },
        }

    def start_benchmark(
        self,
        prompt: str,
        working_dir: str,
        category: str = "general",
        title: str | None = None,
        candidates: list[dict[str, Any]] | None = None,
        rubric: list[str] | None = None,
        judge_worker: str = "deepseek",
        judge_model: str | None = None,
        judge_effort: str = "high",
        sandbox_mode: str = "read-only",
        wait_seconds: int = 25,
        timeout_seconds: int = 600,
    ) -> dict[str, Any]:
        if not prompt.strip():
            raise ValueError("prompt cannot be empty.")
        cwd = Path(working_dir).resolve()
        if not cwd.exists() or not cwd.is_dir():
            raise ValueError(f"working_dir does not exist or is not a directory: {cwd}")
        if sandbox_mode not in VALID_SANDBOX_MODES:
            raise ValueError(f"Unsupported sandbox_mode '{sandbox_mode}'.")

        jw = judge_worker.strip().lower()
        if jw not in VALID_WORKERS:
            raise ValueError(f"Unsupported judge_worker '{judge_worker}'.")
        je = judge_effort.strip().lower() if judge_effort else "high"
        if je not in VALID_REASONING_EFFORTS:
            raise ValueError(f"Unsupported judge_effort '{judge_effort}'.")

        raw_candidates = candidates or [
            {"worker": "claude", "reasoning_effort": "medium"},
            {"worker": "codex", "reasoning_effort": "medium"},
            {"worker": "deepseek", "reasoning_effort": "medium"},
        ]
        if len(raw_candidates) < 2:
            raise ValueError("Blind benchmark requires at least 2 candidates.")
        if len(raw_candidates) > 6:
            raise ValueError("Blind benchmark supports at most 6 candidates.")

        norm_candidates: list[dict[str, Any]] = []
        for idx, c in enumerate(raw_candidates):
            if not isinstance(c, dict):
                raise ValueError(f"Candidate #{idx + 1} must be an object.")
            w = str(c.get("worker") or "").strip().lower()
            if w not in VALID_WORKERS:
                raise ValueError(f"Candidate #{idx + 1} has unsupported worker '{w}'.")
            m = str(c.get("model") or "").strip() or None
            eff_raw = str(c.get("reasoning_effort") or "").strip().lower() or None
            if eff_raw and eff_raw not in VALID_REASONING_EFFORTS:
                raise ValueError(f"Candidate #{idx + 1} has unsupported reasoning_effort '{eff_raw}'.")
            cand_entry = {
                "worker": w,
                "model": m,
                "reasoning_effort": eff_raw,
                "profile": _candidate_profile_key({"worker": w, "model": m, "reasoning_effort": eff_raw}),
            }
            norm_candidates.append(cand_entry)

        clean_cat = (category or "general").strip() or "general"
        clean_rubric = [str(r).strip() for r in (rubric or _default_rubric_for(clean_cat)) if str(r).strip()]
        if not clean_rubric:
            clean_rubric = _default_rubric_for(clean_cat)

        benchmark_id = f"bench_{uuid.uuid4().hex[:8]}"
        clean_title = (title or f"[{clean_cat}] Blind Benchmark ({len(norm_candidates)} candidates)").strip()

        self.store.create(
            benchmark_id,
            {
                "title": clean_title,
                "category": clean_cat,
                "prompt": prompt,
                "working_dir": str(cwd),
                "sandbox_mode": sandbox_mode,
                "rubric": clean_rubric,
                "status": "running",
                "phase": "candidates",
                "judge": {"worker": jw, "model": judge_model, "reasoning_effort": je, "task_id": None},
                "candidates": norm_candidates,
                "results": [],
                "winner_profile": None,
                "winner_blind_label": None,
                "judge_summary": "",
                "elapsed_seconds": None,
                "error": None,
            },
        )

        done_event = threading.Event()
        with self._lock:
            self._events[benchmark_id] = done_event

        def _runner() -> None:
            started = time.monotonic()
            try:
                # 1. Dispatch all candidates in parallel
                launched: list[tuple[dict[str, Any], str]] = []
                for idx, cand in enumerate(norm_candidates):
                    t_res = self.dispatcher.dispatch_task(
                        worker=cand["worker"],
                        prompt=prompt,
                        working_dir=str(cwd),
                        sandbox_mode=sandbox_mode,
                        model=cand["model"],
                        reasoning_effort=cand["reasoning_effort"],
                        task_label=f"[盲测候选 {idx + 1}] {clean_title}",
                        wait_seconds=0,
                        timeout_seconds=timeout_seconds,
                        auto_downgrade=False,
                    )
                    launched.append((cand, t_res["task_id"]))

                # Update store with candidate task IDs so user can watch live progress
                cands_with_ids = [
                    {**cand, "task_id": tid, "status": "running"}
                    for cand, tid in launched
                ]
                self.store.update(benchmark_id, candidates=cands_with_ids)

                # 2. Wait for all candidate tasks to finish
                deadline = time.monotonic() + max(60, int(timeout_seconds))
                collected: list[dict[str, Any]] = []
                for cand, tid in launched:
                    while True:
                        remaining = max(1, int(deadline - time.monotonic()))
                        view = self.dispatcher.check_task(task_id=tid, wait_seconds=min(30, remaining), full_output=True)
                        if view.get("status") == "running" and time.monotonic() >= deadline:
                            # Deadline hit: actively cancel the orphan candidate so it stops burning quota.
                            view = self._cancel_on_deadline(tid, view, "candidate")
                        if view.get("status") != "running" or time.monotonic() >= deadline:
                            collected.append(
                                {
                                    **cand,
                                    "task_id": tid,
                                    "status": view.get("status"),
                                    "output": view.get("output") or "",
                                    "error": view.get("error"),
                                    "elapsed_seconds": view.get("elapsed_seconds"),
                                    "usage": view.get("usage") or {},
                                }
                            )
                            break

                valid = [c for c in collected if c.get("status") == "completed" and (c.get("output") or "").strip()]
                if len(valid) < 2:
                    failed_notes = "; ".join(
                        f"{c['profile']}: {c.get('status')} ({c.get('error') or 'empty output'})"
                        for c in collected
                    )
                    self.store.update(
                        benchmark_id,
                        status="failed",
                        phase="candidates",
                        candidates=collected,
                        elapsed_seconds=round(time.monotonic() - started, 2),
                        error=f"少于 2 个候选成功产出有效回答，无法盲评。详情：{failed_notes}",
                    )
                    return

                # 3. Cryptographically shuffle & assign blind labels Candidate A/B/C...
                rng = random.SystemRandom()
                shuffled = list(valid)
                rng.shuffle(shuffled)
                letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                blind_map: dict[str, dict[str, Any]] = {}
                anonymized_entries: list[dict[str, Any]] = []
                for idx, cand in enumerate(shuffled):
                    label = f"Candidate {letters[idx]}"
                    cand["blind_label"] = label
                    blind_map[label] = cand
                    anonymized_entries.append({"blind_label": label, "output": cand["output"]})

                self.store.update(
                    benchmark_id,
                    status="judging",
                    phase="judging",
                    candidates=collected,
                )

                # 4. Run blind judge (always read-only!)
                judge_prompt = _build_blind_judge_prompt(
                    task_prompt=prompt,
                    category=clean_cat,
                    rubric=clean_rubric,
                    anonymized_entries=anonymized_entries,
                )
                judge_launch = self.dispatcher.dispatch_task(
                    worker=jw,
                    prompt=judge_prompt,
                    working_dir=str(cwd),
                    sandbox_mode="read-only",
                    model=judge_model,
                    reasoning_effort=je,
                    task_label=f"[盲测评委] {clean_title}",
                    wait_seconds=0,
                    timeout_seconds=min(timeout_seconds, 600),
                    auto_downgrade=False,
                )
                judge_tid = judge_launch["task_id"]
                self.store.update(
                    benchmark_id,
                    judge={"worker": jw, "model": judge_model, "reasoning_effort": je, "task_id": judge_tid},
                )

                judge_deadline = time.monotonic() + min(timeout_seconds, 600)
                judge_view: dict[str, Any] = {}
                while True:
                    rem = max(1, int(judge_deadline - time.monotonic()))
                    judge_view = self.dispatcher.check_task(task_id=judge_tid, wait_seconds=min(30, rem), full_output=True)
                    if judge_view.get("status") == "running" and time.monotonic() >= judge_deadline:
                        judge_view = self._cancel_on_deadline(judge_tid, judge_view, "judge")
                    if judge_view.get("status") != "running" or time.monotonic() >= judge_deadline:
                        break

                if judge_view.get("status") != "completed":
                    self.store.update(
                        benchmark_id,
                        status="failed",
                        phase="judging",
                        elapsed_seconds=round(time.monotonic() - started, 2),
                        error=f"盲测评委执行失败: {judge_view.get('error') or judge_view.get('status')}",
                    )
                    return

                verdict = _extract_json_object(judge_view.get("output") or "")
                if not verdict or not isinstance(verdict.get("evaluations"), list):
                    self.store.update(
                        benchmark_id,
                        status="failed",
                        phase="judging",
                        elapsed_seconds=round(time.monotonic() - started, 2),
                        judge_summary=(judge_view.get("output") or "")[:1200],
                        error="评委输出未能解析为标准 JSON 评分格式。",
                    )
                    return

                # 5. Unblind evaluations back to real candidates
                unblinded_results: list[dict[str, Any]] = []
                for ev in verdict.get("evaluations") or []:
                    if not isinstance(ev, dict):
                        continue
                    bl = str(ev.get("candidate") or "").strip()
                    matched = blind_map.get(bl)
                    if not matched:
                        continue
                    dim_scores: dict[str, float] = {}
                    raw_dims = ev.get("dimension_scores") or {}
                    if isinstance(raw_dims, dict):
                        for k, v in raw_dims.items():
                            try:
                                dim_scores[str(k)] = round(float(v), 2)
                            except (TypeError, ValueError):
                                pass
                    try:
                        overall = round(float(ev.get("overall_score")), 2)
                    except (TypeError, ValueError):
                        overall = round(sum(dim_scores.values()) / len(dim_scores), 2) if dim_scores else 0.0

                    unblinded_results.append(
                        {
                            "blind_label": bl,
                            "profile": matched["profile"],
                            "worker": matched["worker"],
                            "model": matched.get("model"),
                            "reasoning_effort": matched.get("reasoning_effort"),
                            "task_id": matched.get("task_id"),
                            "elapsed_seconds": matched.get("elapsed_seconds"),
                            "overall_score": overall,
                            "dimension_scores": dim_scores,
                            "strengths": [str(x) for x in (ev.get("strengths") or [])][:5],
                            "weaknesses": [str(x) for x in (ev.get("weaknesses") or [])][:5],
                        }
                    )

                unblinded_results.sort(key=lambda r: r["overall_score"], reverse=True)
                winner_bl = str(verdict.get("winner") or "").strip()
                winner_cand = blind_map.get(winner_bl)
                if not winner_cand and unblinded_results:
                    winner_bl = unblinded_results[0]["blind_label"]
                    winner_profile = unblinded_results[0]["profile"]
                else:
                    winner_profile = winner_cand["profile"] if winner_cand else None

                self.store.update(
                    benchmark_id,
                    status="completed",
                    phase="done",
                    candidates=collected,
                    results=unblinded_results,
                    winner_blind_label=winner_bl,
                    winner_profile=winner_profile,
                    judge_summary=str(verdict.get("summary") or "").strip(),
                    elapsed_seconds=round(time.monotonic() - started, 2),
                    error=None,
                )
            except Exception as exc:  # noqa: BLE001
                self.store.update(
                    benchmark_id,
                    status="failed",
                    elapsed_seconds=round(time.monotonic() - started, 2),
                    error=f"Benchmark error: {exc}",
                )
            finally:
                done_event.set()

        threading.Thread(target=_runner, name=f"bench-{benchmark_id}", daemon=True).start()

        wait_clamped = max(0, min(int(wait_seconds), 120))
        if wait_clamped > 0:
            done_event.wait(timeout=wait_clamped)

        return self.format_view(self.store.get(benchmark_id) or {})

    def check_benchmark(
        self,
        benchmark_id: str | None = None,
        wait_seconds: int = 0,
        category: str | None = None,
        limit: int = 15,
    ) -> dict[str, Any]:
        if benchmark_id:
            if wait_seconds > 0:
                with self._lock:
                    ev = self._events.get(benchmark_id)
                if ev is not None:
                    ev.wait(timeout=max(0, min(int(wait_seconds), 120)))
            rec = self.store.get(benchmark_id)
            if not rec:
                raise KeyError(f"Benchmark not found: {benchmark_id}")
            return self.format_view(rec)

        recent = self.store.list_recent(limit=limit, category=category)
        return {
            "count": len(recent),
            "leaderboard": self.get_leaderboard(category=category),
            "benchmarks": [self.format_summary(r) for r in recent],
        }

    def get_leaderboard(self, category: str | None = None) -> dict[str, Any]:
        """Aggregate completed blind benchmarks into a per-category capability matrix."""
        all_items = self.store.list_recent(limit=500, category=category)
        completed = [b for b in all_items if b.get("status") == "completed" and b.get("results")]

        by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for b in completed:
            by_category[str(b.get("category") or "general")].append(b)

        categories_out: dict[str, Any] = {}
        for cat, items in sorted(by_category.items()):
            prof_stats: dict[str, dict[str, Any]] = {}
            dim_best: dict[str, tuple[str, float]] = {}

            for b in items:
                winner_prof = b.get("winner_profile")
                for res in b.get("results") or []:
                    prof = str(res.get("profile") or res.get("worker") or "")
                    if not prof:
                        continue
                    st = prof_stats.setdefault(
                        prof,
                        {
                            "profile": prof,
                            "worker": res.get("worker"),
                            "rounds": 0,
                            "wins": 0,
                            "scores": [],
                            "dim_scores": defaultdict(list),
                        },
                    )
                    st["rounds"] += 1
                    if winner_prof and prof == winner_prof:
                        st["wins"] += 1
                    if isinstance(res.get("overall_score"), (int, float)):
                        st["scores"].append(float(res["overall_score"]))
                    for dk, dv in (res.get("dimension_scores") or {}).items():
                        if isinstance(dv, (int, float)):
                            st["dim_scores"][str(dk)].append(float(dv))

            ranking: list[dict[str, Any]] = []
            for st in prof_stats.values():
                avg_score = round(sum(st["scores"]) / len(st["scores"]), 2) if st["scores"] else 0.0
                win_rate = round((st["wins"] / st["rounds"]) * 100.0, 1) if st["rounds"] > 0 else 0.0
                dim_avgs = {
                    dk: round(sum(vs) / len(vs), 2)
                    for dk, vs in st["dim_scores"].items()
                    if vs
                }
                for dk, avg_v in dim_avgs.items():
                    if dk not in dim_best or avg_v > dim_best[dk][1]:
                        dim_best[dk] = (st["profile"], avg_v)
                ranking.append(
                    {
                        "profile": st["profile"],
                        "worker": st["worker"],
                        "rounds": st["rounds"],
                        "wins": st["wins"],
                        "win_rate_percent": win_rate,
                        "avg_score": avg_score,
                        "dimension_averages": dim_avgs,
                    }
                )

            ranking.sort(key=lambda r: (r["avg_score"], r["win_rate_percent"], r["rounds"]), reverse=True)
            categories_out[cat] = {
                "rounds": len(items),
                "top_profile": ranking[0]["profile"] if ranking else None,
                "best_by_dimension": {dk: {"profile": p, "avg_score": v} for dk, (p, v) in dim_best.items()},
                "ranking": ranking,
            }

        return {
            "total_completed_benchmarks": len(completed),
            "categories": categories_out,
        }

    @staticmethod
    def format_summary(rec: dict[str, Any]) -> dict[str, Any]:
        return {
            "benchmark_id": rec.get("benchmark_id"),
            "title": rec.get("title"),
            "category": rec.get("category"),
            "status": rec.get("status"),
            "phase": rec.get("phase"),
            "winner_profile": rec.get("winner_profile"),
            "winner_blind_label": rec.get("winner_blind_label"),
            "judge_summary": rec.get("judge_summary"),
            "judge": rec.get("judge"),
            "rubric": rec.get("rubric") or [],
            "results": rec.get("results") or [],
            "candidate_count": len(rec.get("candidates") or []),
            "elapsed_seconds": rec.get("elapsed_seconds"),
            "updated_at": rec.get("updated_at"),
            "error": rec.get("error"),
        }

    @staticmethod
    def format_view(rec: dict[str, Any]) -> dict[str, Any]:
        view = {
            **BenchmarkManager.format_summary(rec),
            "prompt": rec.get("prompt"),
            "working_dir": rec.get("working_dir"),
            "candidates": [
                {
                    "profile": c.get("profile"),
                    "worker": c.get("worker"),
                    "model": c.get("model"),
                    "reasoning_effort": c.get("reasoning_effort"),
                    "blind_label": c.get("blind_label"),
                    "task_id": c.get("task_id"),
                    "status": c.get("status"),
                    "elapsed_seconds": c.get("elapsed_seconds"),
                    "output": c.get("output") or "",
                    "error": c.get("error"),
                }
                for c in (rec.get("candidates") or [])
            ],
        }
        if rec.get("status") in ("running", "judging"):
            view["hint"] = "Blind benchmark is running asynchronously. Call check_benchmark(benchmark_id=..., wait_seconds=30) to poll."
        return view
