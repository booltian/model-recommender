#!/usr/bin/env python3
"""Unit tests for validate_tasks.py — one passing and one failing case per rule (a-l).

No model calls, no Ollama dependency.

Run from project root:
    python3 tests/test_validate_tasks.py
    python -m pytest tests/test_validate_tasks.py -v
"""
import sys
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from validate_tasks import (
    chk_a, chk_b, chk_c, chk_d, chk_e, chk_f,
    chk_g, chk_h, chk_i, chk_j, chk_k, chk_l,
    _build_spec,
)

SEP = "─" * 60


# ---------------------------------------------------------------------------
# Minimal valid-task builder
# ---------------------------------------------------------------------------

def _plan(*steps):
    """Build a plan dict from (action, description) tuples."""
    return {
        "steps": [
            {"id": i + 1, "action": a, "description": d}
            for i, (a, d) in enumerate(steps)
        ]
    }


def _task(
    task_id: str,
    label: str = "MAIN",
    difficulty: str = "medium",
    must_terms: list | None = None,
    extra_groups: list | None = None,
    min_items: int = 2,
    max_items: int = 5,
    min_groups: int = 1,
    hidden_risk: str | None = None,
    extra_prompt: str = "",
    order_constraints: list | None = None,
    ref_steps: list | None = None,
    nat_steps: list | None = None,
    naive_steps: list | None = None,
    shallow_steps: list | None = None,
) -> dict:
    """Build a minimal task that passes all checks by default.

    reference_plan and natural_plan embed must_terms[0] so they pass plan_check_v2.
    naive_plan and shallow_plan are generic so they fail plan_check_v2.
    hidden_risk is unique by default (task_id embedded).
    """
    if must_terms is None:
        must_terms = [f"xterm {task_id}"]
    hidden_risk = hidden_risk or f"Risk window unique to {task_id}: concurrent mutation"
    term0 = must_terms[0].rstrip("*")

    if ref_steps is None:
        ref_steps = [
            ("prepare", f"Perform {term0} procedure."),
            ("verify", "verify the result"),
        ]
    if nat_steps is None:
        nat_steps = [
            ("execute", f"Execute {term0} operation."),
            ("confirm", "confirm completion"),
        ]
    if naive_steps is None:
        naive_steps = [
            ("implement", "just implement it generically"),
            ("deploy", "deploy to production"),
        ]
    if shallow_steps is None:
        shallow_steps = [
            ("build", "build the feature"),
            ("release", "release to users"),
        ]

    return {
        "id": task_id,
        "label": label,
        "difficulty": difficulty,
        "prompt": f"Design a plan for the system. {extra_prompt}Output ONLY JSON.",
        "hidden_risk": hidden_risk,
        "min_items": min_items,
        "max_items": max_items,
        "min_groups": min_groups,
        "concept_groups": [
            {"name": "must_group", "must": True, "terms": must_terms},
            *(extra_groups or []),
        ],
        "order_constraints": order_constraints or [],
        "reference_plan": _plan(*ref_steps),
        "natural_plan": _plan(*nat_steps),
        "naive_plan": _plan(*naive_steps),
        "shallow_plan": _plan(*shallow_steps),
    }


# ---------------------------------------------------------------------------
# Test runner
# ---------------------------------------------------------------------------

_passed = _failed = 0


def _test(desc: str, failures: list, expect_fail: bool) -> None:
    global _passed, _failed
    has_failures = bool(failures)
    ok = has_failures == expect_fail
    status = "PASS" if ok else "FAIL"
    print(f"  [{status}] {desc}")
    if not ok:
        if expect_fail:
            print("         expected failures but got none")
        else:
            print(f"         expected no failures; got: {failures[:2]}")
    if ok:
        _passed += 1
    else:
        _failed += 1


# ---------------------------------------------------------------------------
# Rule A: reference_plan passes full plan_check_v2
# ---------------------------------------------------------------------------

def test_a_pass():
    t = _task("plan2_a_pass", must_terms=["cache flush"])
    spec = _build_spec(t)
    _test("A pass: reference_plan contains must term", chk_a(t, spec), False)


def test_a_fail():
    t = _task("plan2_a_fail", must_terms=["cache flush"],
              ref_steps=[("implement", "do something generic"),
                         ("deploy", "deploy it")])
    spec = _build_spec(t)
    _test("A fail: reference_plan missing must term", chk_a(t, spec), True)


# ---------------------------------------------------------------------------
# Rule B: natural_plan passes full plan_check_v2
# ---------------------------------------------------------------------------

def test_b_pass():
    t = _task("plan2_b_pass", must_terms=["schema drift"])
    spec = _build_spec(t)
    _test("B pass: natural_plan contains must term", chk_b(t, spec), False)


def test_b_fail():
    t = _task("plan2_b_fail", must_terms=["schema drift"],
              nat_steps=[("code", "write some code"),
                         ("test", "run tests")])
    spec = _build_spec(t)
    _test("B fail: natural_plan missing must term", chk_b(t, spec), True)


# ---------------------------------------------------------------------------
# Rule C: naive_plan verdict_ok=True but evidence_ok=False
# ---------------------------------------------------------------------------

def test_c_pass():
    t = _task("plan2_c_pass", must_terms=["token revoke"])
    spec = _build_spec(t)
    _test("C pass: naive_plan valid structure, no must term", chk_c(t, spec), False)


def test_c_fail():
    # naive_plan accidentally contains the must term → evidence_ok=True → rule C fails
    t = _task("plan2_c_fail", must_terms=["token revoke"],
              naive_steps=[("revoke token", "token revoke all sessions"),
                           ("deploy", "deploy update")])
    spec = _build_spec(t)
    _test("C fail: naive_plan passes plan_check_v2 (should not)", chk_c(t, spec), True)


# ---------------------------------------------------------------------------
# Rule D: shallow_plan verdict_ok=True but evidence_ok=False
# ---------------------------------------------------------------------------

def test_d_pass():
    t = _task("plan2_d_pass", must_terms=["replica sync"])
    spec = _build_spec(t)
    _test("D pass: shallow_plan valid structure, no must term", chk_d(t, spec), False)


def test_d_fail():
    # shallow_plan accidentally contains the must term → evidence_ok=True → rule D fails
    t = _task("plan2_d_fail", must_terms=["replica sync"],
              shallow_steps=[("sync replica", "trigger replica sync"),
                             ("verify", "verify sync done")])
    spec = _build_spec(t)
    _test("D fail: shallow_plan passes plan_check_v2 (should not)", chk_d(t, spec), True)


# ---------------------------------------------------------------------------
# Rule E: no must-group term matches the prompt
# ---------------------------------------------------------------------------

def test_e_pass():
    t = _task("plan2_e_pass", must_terms=["wal checkpoint"])
    _test("E pass: must term 'wal checkpoint' not in prompt", chk_e(t), False)


def test_e_fail():
    t = _task("plan2_e_fail", must_terms=["wal checkpoint"],
              extra_prompt="Ensure wal checkpoint is included. ")
    _test("E fail: must term 'wal checkpoint' present in prompt", chk_e(t), True)


# ---------------------------------------------------------------------------
# Rule F: no term longer than 3 words
# ---------------------------------------------------------------------------

def test_f_pass():
    t = _task("plan2_f_pass",
              must_terms=["cache eviction"],
              extra_groups=[{"name": "g", "must": False, "terms": ["retry budget", "timeout*"]}])
    _test("F pass: all terms <= 3 words", chk_f(t), False)


def test_f_fail():
    t = _task("plan2_f_fail", must_terms=["apply the cache eviction policy"])
    _test("F fail: term 'apply the cache eviction policy' has 5 words", chk_f(t), True)


# ---------------------------------------------------------------------------
# Rule G: no must-group term in >3 tasks (cross-task)
# ---------------------------------------------------------------------------

def test_g_pass():
    tasks = [
        _task(f"plan2_g_{i}", must_terms=[f"unique term {i}"])
        for i in range(5)
    ]
    failures, _ = chk_g(tasks)
    _test("G pass: each must term unique across tasks", failures, False)


def test_g_fail():
    # "shared term" appears in must group of 4 tasks
    tasks = [
        _task(f"plan2_g_{i}", must_terms=["shared term"])
        for i in range(4)
    ]
    failures, _ = chk_g(tasks)
    _test("G fail: 'shared term' in must group of 4 tasks", failures, True)


# ---------------------------------------------------------------------------
# Rule H: no two concept groups have identical term list (cross-task)
# ---------------------------------------------------------------------------

def test_h_pass():
    tasks = [
        _task(f"plan2_h_{i}",
              must_terms=[f"term hx {i}"],
              extra_groups=[{"name": "optional", "must": False, "terms": [f"opt hx {i}"]}])
        for i in range(3)
    ]
    failures, _ = chk_h(tasks)
    _test("H pass: all concept groups have distinct term lists", failures, False)


def test_h_fail():
    shared = {"name": "shared_group", "must": False, "terms": ["deploy step", "rollout"]}
    tasks = [
        _task("plan2_h_a", must_terms=["unique ha"], extra_groups=[shared]),
        _task("plan2_h_b", must_terms=["unique hb"], extra_groups=[shared]),
    ]
    failures, _ = chk_h(tasks)
    _test("H fail: two tasks share a concept group with identical term list", failures, True)


# ---------------------------------------------------------------------------
# Rule I: no two ref_plans, naive_plans, or prompts Jaccard >= 0.6 (cross-task)
# ---------------------------------------------------------------------------

def test_i_pass():
    t1 = _task(
        "plan2_i_cache",
        must_terms=["cache flush"],
        extra_prompt="Handle cache invalidation across shards. ",
        ref_steps=[
            ("invalidate shards", "cache flush on each shard node"),
            ("warm up", "pre-populate hot keys after flush"),
            ("verify", "confirm cache hit ratio restored"),
        ],
        nat_steps=[
            ("trigger flush", "send cache flush command to all nodes"),
            ("monitor", "watch hit rate recover"),
        ],
        naive_steps=[
            ("clear cache", "remove all cached entries"),
            ("redeploy", "restart the service"),
        ],
        shallow_steps=[
            ("wipe", "wipe the cache store"),
            ("bounce", "bounce the service"),
        ],
    )
    t2 = _task(
        "plan2_i_schema",
        must_terms=["schema drift"],
        extra_prompt="Migrate schema with zero downtime. ",
        ref_steps=[
            ("audit columns", "detect schema drift between source and target"),
            ("backfill rows", "populate new columns with default values"),
            ("cutover", "swap read traffic to updated schema"),
        ],
        nat_steps=[
            ("compare schemas", "diff source and destination DDL"),
            ("apply patch", "run migration script"),
        ],
        naive_steps=[
            ("update db", "run alter table statements"),
            ("restart app", "restart application after migration"),
        ],
        shallow_steps=[
            ("migrate", "apply the schema changes"),
            ("test", "run smoke tests"),
        ],
    )
    tasks = [t1, t2]
    failures, _ = chk_i(tasks)
    _test("I pass: ref_plans and prompts are distinct", failures, False)


def test_i_fail():
    # Identical prompts → Jaccard = 1.0
    base_prompt = "Design a plan for the system. Output ONLY JSON."
    t1 = _task("plan2_i_a", must_terms=["cache flush"])
    t2 = _task("plan2_i_b", must_terms=["token revoke"])
    t1["prompt"] = base_prompt
    t2["prompt"] = base_prompt
    tasks = [t1, t2]
    failures, _ = chk_i(tasks)
    _test("I fail: two tasks have identical prompts", failures, True)


# ---------------------------------------------------------------------------
# Rule J: no term contains forbidden substrings
# ---------------------------------------------------------------------------

def test_j_pass():
    t = _task("plan2_j_pass", must_terms=["circuit breaker", "retry budget"])
    _test("J pass: no forbidden substrings in terms", chk_j(t), False)


def test_j_fail():
    t = _task("plan2_j_fail", must_terms=["stealth check", "token revoke"])
    _test("J fail: term 'stealth check' contains 'stealth'", chk_j(t), True)


# ---------------------------------------------------------------------------
# Rule K: hidden_risk present, unique across file, not in prompt (cross-task)
# ---------------------------------------------------------------------------

def test_k_pass():
    tasks = [
        _task(f"plan2_k_{i}", hidden_risk=f"Specific timing risk {i}: window narrows under load")
        for i in range(3)
    ]
    failures, _ = chk_k(tasks)
    _test("K pass: hidden_risks present, unique, not in prompt", failures, False)


def test_k_fail():
    # hidden_risk text is contained in the prompt
    t = _task("plan2_k_fail",
              extra_prompt="Watch out for wal checkpoint stall under load. ",
              hidden_risk="wal checkpoint stall under load")
    failures, _ = chk_k([t])
    _test("K fail: hidden_risk text found verbatim in prompt", failures, True)


# ---------------------------------------------------------------------------
# Rule L: schema validation
# ---------------------------------------------------------------------------

def test_l_pass():
    t = _task("plan2_l_pass", label="MAIN", difficulty="hard")
    _test("L pass: all required keys present, valid label and difficulty", chk_l(t), False)


def test_l_fail():
    t = _task("plan2_l_fail")
    del t["hidden_risk"]  # remove required key
    _test("L fail: 'hidden_risk' key missing", chk_l(t), True)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print(SEP)
    print("test_validate_tasks (rules a-l)")
    print(SEP)

    test_a_pass()
    test_a_fail()
    test_b_pass()
    test_b_fail()
    test_c_pass()
    test_c_fail()
    test_d_pass()
    test_d_fail()
    test_e_pass()
    test_e_fail()
    test_f_pass()
    test_f_fail()
    test_g_pass()
    test_g_fail()
    test_h_pass()
    test_h_fail()
    test_i_pass()
    test_i_fail()
    test_j_pass()
    test_j_fail()
    test_k_pass()
    test_k_fail()
    test_l_pass()
    test_l_fail()

    print(SEP)
    print(f"{_passed} passed, {_failed} failed")
    sys.exit(0 if _failed == 0 else 1)
