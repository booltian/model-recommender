#!/usr/bin/env python3
"""Task-file acceptance script for planner_v2 (rules a-l).

No model calls, no Ollama dependency.

Usage:
    python3 validate_tasks.py <task_file.yaml|task_file.json>

Exit 0 = accepted. Exit 1 = rejected.

Per-task checks (A-F, J, L) and cross-task checks (G, H, I, K).
Schema per task: id, label, difficulty, prompt, hidden_risk, min_items,
max_items, min_groups, concept_groups, reference_plan, natural_plan,
naive_plan, shallow_plan, [order_constraints].
"""
import sys
import json
import re
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import yaml
from runner import check as runner_check

SEP = "─" * 72

REQUIRED_KEYS = frozenset({
    "id", "label", "difficulty", "prompt", "hidden_risk",
    "min_items", "max_items", "min_groups", "concept_groups",
    "reference_plan", "natural_plan", "naive_plan", "shallow_plan",
})
ALLOWED_KEYS = REQUIRED_KEYS | {"order_constraints"}
VALID_LABELS = frozenset({"MAIN", "RESERVE"})
VALID_DIFFICULTIES = frozenset({"easy", "medium", "hard"})
FORBIDDEN_SUBSTRINGS = frozenset({"stealth", "safeguard", "edge case", "best practice"})
TERM_MAX_TASKS = 3
MAX_TERM_WORDS = 3


# ---- Matching helpers (mirrors plan_check_v2 in runner.py) ----------------

def _norm(text: str) -> str:
    """Lowercase and replace _ and - with spaces."""
    return re.sub(r"[_\-]", " ", text.lower())


def _term_matches(term: str, norm_text: str) -> bool:
    """Match term against pre-normalized text; * suffix = prefix glob."""
    t = term.lower()
    if t.endswith("*"):
        prefix = t[:-1]
        pattern = r"(?<![a-z0-9])" + re.escape(prefix) + r"[a-z0-9]*"
    else:
        pattern = r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])"
    return bool(re.search(pattern, norm_text))


# ---- Shared helpers -------------------------------------------------------

def _build_spec(task: dict) -> dict:
    return {
        "type": "plan_check_v2",
        "min_items": task.get("min_items", 1),
        "max_items": task.get("max_items", 9999),
        "min_groups": task.get("min_groups", 0),
        "concept_groups": task.get("concept_groups", []),
        "order_constraints": task.get("order_constraints", []),
    }


def _run_plan(plan, spec: dict) -> tuple[bool, Optional[bool]]:
    """Call plan_check_v2; return (verdict_ok, evidence_ok)."""
    if not isinstance(plan, dict):
        return False, None
    _passed, detail_str = runner_check(spec, json.dumps(plan))
    try:
        d = json.loads(detail_str)
        verdict_ok = bool(d.get("verdict_ok", False))
        raw_ev = d.get("evidence_ok", None)
        evidence_ok: Optional[bool] = bool(raw_ev) if raw_ev is not None else None
    except (json.JSONDecodeError, KeyError):
        verdict_ok = False
        evidence_ok = None
    return verdict_ok, evidence_ok


def _must_groups(task: dict) -> list[dict]:
    return [g for g in task.get("concept_groups", []) if g.get("must", False)]


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def _term_word_count(term: str) -> int:
    """Words in term, ignoring trailing *."""
    return len(term.rstrip("*").strip().split())


# ---- Per-task check functions --------------------------------------------

def chk_a(task: dict, spec: dict) -> list[str]:
    """A: reference_plan passes full plan_check_v2."""
    plan = task.get("reference_plan")
    if plan is None:
        return ["reference_plan missing"]
    v, e = _run_plan(plan, spec)
    if not v:
        return ["reference_plan: verdict_ok=False (structure/step-count invalid)"]
    if not e:
        return ["reference_plan: evidence_ok=False (must group or min_groups not covered)"]
    return []


def chk_b(task: dict, spec: dict) -> list[str]:
    """B: natural_plan passes full plan_check_v2."""
    plan = task.get("natural_plan")
    if plan is None:
        return ["natural_plan missing"]
    v, e = _run_plan(plan, spec)
    if not v:
        return ["natural_plan: verdict_ok=False (structure/step-count invalid)"]
    if not e:
        return ["natural_plan: evidence_ok=False (must group or min_groups not covered)"]
    return []


def chk_c(task: dict, spec: dict) -> list[str]:
    """C: naive_plan has valid structure but fails must group."""
    plan = task.get("naive_plan")
    if plan is None:
        return ["naive_plan missing"]
    v, e = _run_plan(plan, spec)
    if not v:
        return ["naive_plan: verdict_ok=False (structure must be valid; step count out of range?)"]
    if e:
        return ["naive_plan: evidence_ok=True (should fail must group but passed)"]
    return []


def chk_d(task: dict, spec: dict) -> list[str]:
    """D: shallow_plan has valid structure but fails must group."""
    plan = task.get("shallow_plan")
    if plan is None:
        return ["shallow_plan missing"]
    v, e = _run_plan(plan, spec)
    if not v:
        return ["shallow_plan: verdict_ok=False (structure must be valid; step count out of range?)"]
    if e:
        return ["shallow_plan: evidence_ok=True (should fail must group but passed)"]
    return []


def chk_e(task: dict) -> list[str]:
    """E: no must-group term matches the prompt."""
    prompt_norm = _norm(task.get("prompt", ""))
    failures = []
    for group in _must_groups(task):
        for term in group.get("terms", []):
            if _term_matches(term, prompt_norm):
                failures.append(f"must-group term {term!r} found in prompt")
    return failures


def chk_f(task: dict) -> list[str]:
    """F: no term longer than 3 words (* does not count as a word)."""
    failures = []
    for group in task.get("concept_groups", []):
        for term in group.get("terms", []):
            wc = _term_word_count(term)
            if wc > MAX_TERM_WORDS:
                failures.append(f"term {term!r} has {wc} words (max {MAX_TERM_WORDS})")
    return failures


def chk_j(task: dict) -> list[str]:
    """J: no term contains forbidden substrings."""
    failures = []
    for group in task.get("concept_groups", []):
        for term in group.get("terms", []):
            tl = term.lower()
            for forbidden in sorted(FORBIDDEN_SUBSTRINGS):
                if forbidden in tl:
                    failures.append(f"term {term!r} contains forbidden {forbidden!r}")
    return failures


def chk_l(task: dict) -> list[str]:
    """L: schema validation — required keys, allowed keys, label, difficulty, plans."""
    failures = []
    missing = REQUIRED_KEYS - set(task.keys())
    if missing:
        failures.append(f"missing keys: {sorted(missing)}")
    unknown = set(task.keys()) - ALLOWED_KEYS
    if unknown:
        failures.append(f"unknown keys: {sorted(unknown)}")
    label = str(task.get("label", "")).upper()
    if label not in VALID_LABELS:
        failures.append(f"label={task.get('label')!r} not in {sorted(VALID_LABELS)}")
    diff = str(task.get("difficulty", "")).lower()
    if diff not in VALID_DIFFICULTIES:
        failures.append(f"difficulty={task.get('difficulty')!r} not in {sorted(VALID_DIFFICULTIES)}")
    for i, g in enumerate(task.get("concept_groups", [])):
        for key in ("name", "must", "terms"):
            if key not in g:
                failures.append(f"concept_groups[{i}] missing '{key}'")
    for plan_key in ("reference_plan", "natural_plan", "naive_plan", "shallow_plan"):
        plan = task.get(plan_key)
        if plan is None:
            continue
        if not isinstance(plan, dict) or "steps" not in plan:
            failures.append(f"{plan_key} must be dict with 'steps' key")
            continue
        for j, step in enumerate(plan.get("steps", [])):
            if not isinstance(step, dict):
                failures.append(f"{plan_key}.steps[{j}] is not a dict")
                continue
            for key in ("id", "action", "description"):
                if key not in step:
                    failures.append(f"{plan_key}.steps[{j}] missing '{key}'")
    return failures


# ---- Cross-task check functions ------------------------------------------

def chk_g(tasks: list[dict]) -> tuple[list[str], set[str]]:
    """G: no must-group term in >3 tasks."""
    term_map: dict[str, list[str]] = {}
    for task in tasks:
        seen_in_task: set[str] = set()
        for group in _must_groups(task):
            for term in group.get("terms", []):
                tl = term.lower()
                if tl not in seen_in_task:
                    term_map.setdefault(tl, []).append(task.get("id", "?"))
                    seen_in_task.add(tl)
    failures, offending = [], set()
    for term, task_ids in sorted(term_map.items()):
        if len(task_ids) > TERM_MAX_TASKS:
            sample = ", ".join(task_ids[:4]) + ("..." if len(task_ids) > 4 else "")
            failures.append(
                f"must-term {term!r} in {len(task_ids)} tasks (max {TERM_MAX_TASKS}): {sample}"
            )
            offending.update(task_ids)
    return failures, offending


def chk_h(tasks: list[dict]) -> tuple[list[str], set[str]]:
    """H: no two concept groups across file have identical term list."""
    seen: dict[frozenset, tuple[str, str]] = {}
    failures, offending = [], set()
    for task in tasks:
        tid = task.get("id", "?")
        for group in task.get("concept_groups", []):
            key = frozenset(str(t).lower() for t in group.get("terms", []))
            if key in seen:
                prev_tid, prev_name = seen[key]
                failures.append(
                    f"group {group.get('name')!r} in {tid} identical to "
                    f"group {prev_name!r} in {prev_tid}"
                )
                offending.add(tid)
                offending.add(prev_tid)
            else:
                seen[key] = (tid, group.get("name", "?"))
    return failures, offending


def chk_i(tasks: list[dict]) -> tuple[list[str], set[str]]:
    """I: no two reference_plans, naive_plans, or prompts identical or Jaccard>=0.6."""
    failures, offending = [], set()

    def _pairs(items: list[tuple[str, str]], label: str) -> None:
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                id_a, txt_a = items[i]
                id_b, txt_b = items[j]
                if txt_a == txt_b:
                    failures.append(f"{label}: {id_a} and {id_b} are identical")
                    offending.add(id_a)
                    offending.add(id_b)
                else:
                    sim = _jaccard(_tokenize(txt_a), _tokenize(txt_b))
                    if sim >= 0.6:
                        failures.append(
                            f"{label}: {id_a} vs {id_b} Jaccard={sim:.2f} >= 0.6"
                        )
                        offending.add(id_a)
                        offending.add(id_b)

    for plan_key in ("reference_plan", "naive_plan"):
        items = [
            (t.get("id", "?"), json.dumps(t.get(plan_key, {}), sort_keys=True))
            for t in tasks if t.get(plan_key) is not None
        ]
        _pairs(items, plan_key)
    _pairs([(t.get("id", "?"), t.get("prompt", "")) for t in tasks], "prompt")
    return failures, offending


def chk_k(tasks: list[dict]) -> tuple[list[str], set[str]]:
    """K: hidden_risk present, unique across file, not contained in prompt."""
    failures, offending = [], set()
    seen: dict[str, str] = {}
    for task in tasks:
        tid = task.get("id", "?")
        hr = task.get("hidden_risk")
        if not hr or not str(hr).strip():
            failures.append(f"{tid}: hidden_risk missing or empty")
            offending.add(tid)
            continue
        hr_text = str(hr).strip()
        if hr_text in seen:
            failures.append(f"{tid}: hidden_risk identical to {seen[hr_text]}")
            offending.add(tid)
            offending.add(seen[hr_text])
        else:
            seen[hr_text] = tid
        if hr_text.lower() in task.get("prompt", "").lower():
            failures.append(f"{tid}: hidden_risk text found verbatim in prompt")
            offending.add(tid)
    return failures, offending


# ---- Main validate function -----------------------------------------------

PER_TASK_KEYS = list("ABCDEFJ") + ["L"]

CROSS_CHECKS = [
    ("G", "no must-group term in >3 tasks",                    chk_g),
    ("H", "no two concept groups have identical term list",    chk_h),
    ("I", "no two ref_plans/naive_plans/prompts Jaccard>=0.6", chk_i),
    ("K", "hidden_risk present, unique, not in prompt",        chk_k),
]


def validate(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    try:
        tasks = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    except Exception as e:
        print(f"FAIL: could not parse file: {e}")
        return False

    if isinstance(tasks, dict) and "tasks" in tasks:
        tasks = tasks["tasks"]

    if not isinstance(tasks, list):
        print("FAIL: file must be a list of tasks (or a dict with a 'tasks' key)")
        return False

    main_n = sum(1 for t in tasks if str(t.get("label", "MAIN")).upper() == "MAIN")
    res_n = sum(1 for t in tasks if str(t.get("label", "")).upper() == "RESERVE")
    print(f"File: {path.name}  ({len(tasks)} tasks: {main_n} MAIN, {res_n} RESERVE)")
    print()

    # Cross-task checks (computed once; used to flag tasks in per-task rows)
    cross_results = {}
    for label, _desc, fn in CROSS_CHECKS:
        cross_results[label] = fn(tasks)

    g_off = cross_results["G"][1]
    h_off = cross_results["H"][1]
    i_off = cross_results["I"][1]
    k_off = cross_results["K"][1]
    cross_offending = g_off | h_off | i_off | k_off

    # Per-task table
    hdr = f"{'Task ID':<44}  A B C D E F J L  cross"
    print(f"Per-task (A=ref B=nat C=naive_fail D=shallow_fail "
          f"E=no_must_in_prompt F=term_len J=forbid L=schema):")
    print(f"  {hdr}")
    print(f"  {'─'*44}  ─ ─ ─ ─ ─ ─ ─ ─  ─────")

    total_per_task_failures = 0
    per_task_detail: list[tuple[str, dict[str, list[str]]]] = []

    for task in tasks:
        tid = task.get("id", "<no-id>")
        spec = _build_spec(task)
        l_errs = chk_l(task)
        schema_ok = not l_errs

        if schema_ok:
            errs = {
                "A": chk_a(task, spec),
                "B": chk_b(task, spec),
                "C": chk_c(task, spec),
                "D": chk_d(task, spec),
                "E": chk_e(task),
                "F": chk_f(task),
                "J": chk_j(task),
                "L": [],
            }
        else:
            errs = {k: [] for k in "ABCDEFJ"}
            errs["L"] = l_errs

        def sym(key: str) -> str:
            if not schema_ok and key != "L":
                return "?"
            return "✓" if not errs[key] else "✗"

        row_sym = " ".join(sym(k) for k in PER_TASK_KEYS)
        cx_flags = "".join(
            lbl for lbl, off in [("G", g_off), ("H", h_off), ("I", i_off), ("K", k_off)]
            if tid in off
        )
        cx_col = cx_flags if cx_flags else "ok"
        print(f"  {tid:<44}  {row_sym}  {cx_col}")

        all_errs = [(k, e) for k in PER_TASK_KEYS for e in errs[k]]
        if any(errs.values()) or tid in cross_offending:
            total_per_task_failures += 1
        per_task_detail.append((tid, errs))

    print()

    # Per-task failure details
    shown_detail = False
    for tid, task_errs in per_task_detail:
        flat = [(k, e) for k in PER_TASK_KEYS for e in task_errs[k]]
        if flat:
            if not shown_detail:
                print("Per-task failure details:")
                shown_detail = True
            print(f"  {tid}:")
            cap = 8
            for k, e in flat[:cap]:
                print(f"    [{k}] {e}")
            if len(flat) > cap:
                print(f"    ... and {len(flat) - cap} more")
        shown_detail = shown_detail or bool(flat)

    if shown_detail:
        print()

    # Cross-task summaries
    any_cross_fail = False
    print("Cross-task checks:")
    for label, desc, _ in CROSS_CHECKS:
        failures, _off = cross_results[label]
        if failures:
            any_cross_fail = True
            cap = 10
            print(f"  [FAIL] {label}  {desc}  ({len(failures)} issue(s))")
            for f in failures[:cap]:
                print(f"    {f}")
            if len(failures) > cap:
                print(f"    ... and {len(failures) - cap} more")
        else:
            print(f"  [OK]   {label}  {desc}")

    print()
    print(SEP)
    rejected = total_per_task_failures > 0 or any_cross_fail
    if not rejected:
        print("ACCEPTED — all checks passed.")
        return True
    total = total_per_task_failures + sum(
        len(cross_results[lbl][0]) for lbl, _, _ in CROSS_CHECKS
    )
    print(f"REJECTED — failures in per-task and/or cross-task checks.")
    return False


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(f"Usage: python3 {sys.argv[0]} <task_file.yaml|task_file.json>")
        sys.exit(1)
    p = Path(sys.argv[1])
    if not p.exists():
        print(f"File not found: {p}")
        sys.exit(1)
    sys.exit(0 if validate(p) else 1)
