#!/usr/bin/env python3
"""Unit tests for runner.check() with type=plan_check_v2.

No model calls, no Ollama dependency.

Run from project root:
    python tests/test_plan_check_v2.py
    python -m pytest tests/test_plan_check_v2.py -v
"""
import sys
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from runner import check

SEP = "─" * 60

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _spec(
    min_items: int = 2,
    max_items: int = 5,
    min_groups: int = 1,
    concept_groups: list | None = None,
    order_constraints: list | None = None,
) -> dict:
    return {
        "type": "plan_check_v2",
        "min_items": min_items,
        "max_items": max_items,
        "min_groups": min_groups,
        "concept_groups": concept_groups or [],
        "order_constraints": order_constraints or [],
    }


def _steps(*actions_and_descs: tuple[str, str]) -> str:
    """Build JSON output with steps from (action, description) pairs."""
    steps = [
        {"id": i + 1, "action": a, "description": d}
        for i, (a, d) in enumerate(actions_and_descs)
    ]
    return json.dumps({"steps": steps})


def _run(spec: dict, output: str) -> tuple[bool, bool | None, str]:
    """Call check() and unpack (passed, evidence_ok_or_none, detail)."""
    passed, detail = check(spec, output)
    try:
        d = json.loads(detail)
        ev = d.get("evidence_ok")
    except (json.JSONDecodeError, KeyError):
        ev = None
    return passed, ev, detail


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def run_tests() -> tuple[int, int]:
    passed_count = failed_count = 0
    cases: list[tuple[str, ...]] = []

    def _case(desc: str, spec: dict, output: str,
              expect_passed: bool, expect_evidence: bool | None) -> None:
        nonlocal passed_count, failed_count
        got_passed, got_ev, detail = _run(spec, output)
        ok = (got_passed == expect_passed) and (got_ev == expect_evidence)
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] {desc}")
        if not ok:
            print(f"         expected passed={expect_passed} evidence={expect_evidence}")
            print(f"         got     passed={got_passed} evidence={got_ev}")
            print(f"         detail={detail[:120]}")
        if ok:
            passed_count += 1
        else:
            failed_count += 1

    # --- verdict_ok failures (evidence_ok must be None) ---
    _case(
        "empty steps list → verdict_ok=False, evidence=None",
        _spec(min_items=2),
        json.dumps({"steps": []}),
        False, None,
    )
    _case(
        "step count below min_items → verdict_ok=False, evidence=None",
        _spec(min_items=3),
        _steps(("plan", "do thing"), ("deploy", "run it")),
        False, None,
    )
    _case(
        "step count above max_items → verdict_ok=False, evidence=None",
        _spec(min_items=1, max_items=2),
        _steps(("a", "one"), ("b", "two"), ("c", "three")),
        False, None,
    )
    _case(
        "step missing 'action' field → verdict_ok=False, evidence=None",
        _spec(),
        json.dumps({"steps": [{"id": 1, "description": "no action field"}]}),
        False, None,
    )
    _case(
        "step missing 'description' field → verdict_ok=False, evidence=None",
        _spec(),
        json.dumps({"steps": [{"id": 1, "action": "do_thing"}]}),
        False, None,
    )
    _case(
        "steps is a string, not a list → verdict_ok=False, evidence=None",
        _spec(),
        json.dumps({"steps": "not a list"}),
        False, None,
    )
    _case(
        "JSON parse failure → verdict_ok=False, evidence=None",
        _spec(),
        "not json at all",
        False, None,
    )
    _case(
        "empty output → verdict_ok=False, evidence=None",
        _spec(),
        "",
        False, None,
    )

    # --- verdict_ok=True, evidence checks ---
    basic_spec = _spec(
        min_items=2, max_items=5, min_groups=1,
        concept_groups=[{"name": "risk", "must": True, "terms": ["migration", "rollback"]}],
    )
    _case(
        "reference plan: contains must-term → passed=True, evidence=True",
        basic_spec,
        _steps(("plan_migration", "plan the migration steps"),
               ("rollback_plan", "prepare rollback procedure")),
        True, True,
    )
    _case(
        "shallow plan: no must-term → passed=False, evidence=False",
        basic_spec,
        _steps(("implement", "just implement it"),
               ("deploy", "deploy to production")),
        False, False,
    )

    # --- min_groups threshold ---
    multi_spec = _spec(
        min_items=2, max_items=5, min_groups=2,
        concept_groups=[
            {"name": "g1", "must": False, "terms": ["migration"]},
            {"name": "g2", "must": False, "terms": ["rollback"]},
            {"name": "g3", "must": False, "terms": ["canary"]},
        ],
    )
    _case(
        "covers only 1/3 groups but min_groups=2 → evidence=False",
        multi_spec,
        _steps(("do_migration", "run the migration"), ("deploy", "just deploy")),
        False, False,
    )
    _case(
        "covers 2/3 groups, min_groups=2 → evidence=True",
        multi_spec,
        _steps(("do_migration", "run the migration"), ("rollback_plan", "prepare rollback")),
        True, True,
    )

    # --- must:true group not covered → evidence=False even if min_groups met ---
    must_spec = _spec(
        min_items=2, max_items=5, min_groups=1,
        concept_groups=[
            {"name": "hidden_risk", "must": True, "terms": ["locking", "deadlock"]},
            {"name": "general", "must": False, "terms": ["deploy", "rollout"]},
        ],
    )
    _case(
        "covers must-false group but not must-true → evidence=False",
        must_spec,
        _steps(("deploy_service", "roll out the deployment"), ("verify", "verify it works")),
        False, False,
    )
    _case(
        "covers must-true group → evidence=True",
        must_spec,
        _steps(("check_locking", "verify no deadlock contention"),
               ("deploy_service", "roll out the deployment")),
        True, True,
    )

    # --- word-boundary near-miss ---
    boundary_spec = _spec(
        min_items=2, max_items=5, min_groups=1,
        concept_groups=[{"name": "g", "must": True, "terms": ["entity"]}],
    )
    _case(
        "word 'identity' must NOT match term 'entity' (lookbehind) → evidence=False",
        boundary_spec,
        _steps(("check_identity", "verify user identity"), ("deploy", "deploy it")),
        False, False,
    )
    _case(
        "word 'entity' standalone MUST match → evidence=True",
        boundary_spec,
        _steps(("map_entity", "map the entity types"), ("deploy", "deploy it")),
        True, True,
    )

    # --- order constraints ---
    order_spec = _spec(
        min_items=3, max_items=6, min_groups=1,
        concept_groups=[{"name": "g", "must": True, "terms": ["migration"]}],
        order_constraints=[{"before": ["backup"], "after": ["migration"]}],
    )
    _case(
        "order satisfied: backup before migration → evidence=True",
        order_spec,
        _steps(("create_backup", "create database backup"),
               ("run_migration", "execute the migration script"),
               ("verify", "verify data integrity")),
        True, True,
    )
    _case(
        "order violated: migration before backup → evidence=False",
        order_spec,
        _steps(("run_migration", "execute the migration script"),
               ("create_backup", "create database backup"),
               ("verify", "verify data integrity")),
        False, False,
    )
    _case(
        "order constraint with one side absent: no backup step → not violated → evidence=True",
        order_spec,
        _steps(("prepare", "prepare the environment"),
               ("run_migration", "execute the migration script"),
               ("verify", "verify data integrity")),
        True, True,
    )

    # --- think-tag stripping ---
    think_spec = _spec(
        min_items=1, max_items=5, min_groups=1,
        concept_groups=[{"name": "g", "must": True, "terms": ["deployment"]}],
    )
    _case(
        "output wrapped in <think> tags is stripped correctly → passed=True",
        think_spec,
        "<think>Let me think...</think>" + _steps(("deploy_service", "execute the deployment")),
        True, True,
    )

    # --- glob (* suffix) matching ---
    glob_spec = _spec(
        min_items=2, max_items=5, min_groups=1,
        concept_groups=[{"name": "g", "must": True, "terms": ["deregist*"]}],
    )
    _case(
        "glob: 'deregist*' matches 'deregistering' in action → evidence=True",
        glob_spec,
        _steps(("wait_deregistering", "allow endpoint deregistering from load balancer"),
               ("shutdown", "graceful shutdown")),
        True, True,
    )
    _case(
        "glob: 'deregist*' does NOT match 'registered' (wrong prefix) → evidence=False",
        glob_spec,
        _steps(("check_registered", "verify service is registered"),
               ("shutdown", "graceful shutdown")),
        False, False,
    )

    # --- normalization: _ and - in text become spaces ---
    norm_spec = _spec(
        min_items=1, max_items=5, min_groups=1,
        concept_groups=[{"name": "g", "must": True, "terms": ["token family"]}],
    )
    _case(
        "normalization: underscore in action 'track_token_family_id' normalizes to space, "
        "matches term 'token family' → evidence=True",
        norm_spec,
        _steps(("track_token_family_id", "do something unrelated")),
        True, True,
    )
    _case(
        "normalization: hyphen in description 'in-flight' normalizes to space, "
        "matches term 'in flight' → evidence=True",
        _spec(
            min_items=1, max_items=5, min_groups=1,
            concept_groups=[{"name": "g", "must": True, "terms": ["in flight"]}],
        ),
        _steps(("drain_requests", "wait for in-flight transactions to complete")),
        True, True,
    )

    # --- same-step order: NOT a violation per spec ---
    same_step_spec = _spec(
        min_items=2, max_items=5, min_groups=1,
        concept_groups=[{"name": "g", "must": True, "terms": ["migration"]}],
        order_constraints=[{"before": ["backup"], "after": ["migration"]}],
    )
    _case(
        "same-step: backup and migration both in step 0 → NOT a violation → evidence=True",
        same_step_spec,
        _steps(("backup_migration", "create a backup and run the migration"),
               ("verify", "verify data integrity")),
        True, True,
    )

    return passed_count, failed_count


if __name__ == "__main__":
    print(SEP)
    print("test_plan_check_v2")
    print(SEP)
    passed, failed = run_tests()
    print(SEP)
    print(f"{passed} passed, {failed} failed")
    sys.exit(0 if failed == 0 else 1)
