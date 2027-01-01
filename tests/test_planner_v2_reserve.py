#!/usr/bin/env python3
"""Tests for reserve-stage declared_pick check and verdict.

No Ollama, no model calls. Uses in-memory SQLite for DB cross-check tests.

Covers:
  - Non-reserve role → returns None, no exit
  - Reserve fails without declared_pick in registry.yaml
  - Reserve fails when base role absent from registry.yaml
  - Reserve passes (db=None / dry-run) when declared_pick present
  - Reserve fails DB check when MAIN rows absent
  - Reserve passes DB check when sufficient rows present
  - Ignores declarations for other roles
  - _reserve_verdict default thresholds (9/6): regression for critic_v2_reserve
  - _reserve_verdict planner_v2 thresholds (5/3): 5=CONFIRMED, 4/3=INCONCLUSIVE, 2=DISCONFIRMED

Run from project root:
    python tests/test_planner_v2_reserve.py
"""
import sys
import io
import sqlite3
import tempfile
import textwrap
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import runner
import store

SEP = "─" * 60

REGISTRY_WITH_PICK = textwrap.dedent("""\
    roles:
      planner_v2:
        status: FINAL
        cost_rule: tps_first
        is_critic: false
        floor: 0.5
        n_tasks_expected: 30
        declared_pick:
          model: qwen3.5:9b
          think: false
          main_run_ids:
            - 20261111T000000Z_abc12345
        notes: test
""")

REGISTRY_NO_PICK = textwrap.dedent("""\
    roles:
      planner_v2:
        status: PENDING
        cost_rule: tps_first
        n_tasks_expected: 30
        notes: test
""")

REGISTRY_WRONG_ROLE = textwrap.dedent("""\
    roles:
      coder:
        status: FINAL
        declared_pick: qwen2.5-coder:7b
""")


def _make_reserve_role(reserve_for="planner_v2"):
    return {"id": "planner_v2_reserve", "requires": {"reserve_for": reserve_for}, "tasks": []}


def _make_nonreserve_role():
    return {"id": "planner_v2", "requires": {}, "tasks": []}


def _open_mem_db() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    store._create_tables(db)
    store._migrate(db)
    return db


def _insert_rows(db, model, role_id, n_tasks, think=None):
    for i in range(n_tasks):
        db.execute(
            "INSERT INTO run_logs (role_id, role_file_hash, model, task_id, run, passed, failure_type, tps, load_ms, timed_out, hw_profile_id, output, think) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (role_id, "aabbccdd", model, f"task_{i:03d}", 0, 1, "pass", 50.0, 100.0, 0, None, "ok", think),
        )
    db.commit()


# ── _check_reserve_declared_pick ────────────────────────────────────────────

def test_non_reserve_returns_none():
    """Role without reserve_for → None, no exit."""
    role = _make_nonreserve_role()
    result = runner._check_reserve_declared_pick(role, db=None)
    assert result is None, f"expected None, got {result!r}"
    print("PASS  non-reserve role → returns None")


def test_reserve_fails_no_declared_pick():
    """reserve_for set but no declared_pick → SystemExit(1)."""
    role = _make_reserve_role()
    import yaml
    reg = yaml.safe_load(REGISTRY_NO_PICK)
    with patch("runner.yaml.safe_load", return_value=reg):
        with patch("runner.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = REGISTRY_NO_PICK
            try:
                runner._check_reserve_declared_pick(role, db=None)
                assert False, "expected SystemExit"
            except SystemExit as e:
                assert e.code == 1, f"expected exit 1, got {e.code}"
    print("PASS  no declared_pick → SystemExit(1)")


def test_reserve_fails_role_not_in_registry():
    """reserve_for role not in registry → SystemExit(1)."""
    role = _make_reserve_role(reserve_for="planner_v2")
    import yaml
    reg = yaml.safe_load(REGISTRY_WRONG_ROLE)
    with patch("runner.yaml.safe_load", return_value=reg):
        with patch("runner.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = REGISTRY_WRONG_ROLE
            try:
                runner._check_reserve_declared_pick(role, db=None)
                assert False, "expected SystemExit"
            except SystemExit as e:
                assert e.code == 1, f"expected exit 1, got {e.code}"
    print("PASS  role not in registry → SystemExit(1)")


def test_reserve_passes_dryrun_with_pick():
    """declared_pick present + db=None (dry-run) → passes, returns declared dict."""
    role = _make_reserve_role()
    import yaml
    reg = yaml.safe_load(REGISTRY_WITH_PICK)
    with patch("runner.yaml.safe_load", return_value=reg):
        with patch("runner.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = REGISTRY_WITH_PICK
            result = runner._check_reserve_declared_pick(role, db=None)
    assert result is not None, "expected declared_pick, got None"
    model = result if isinstance(result, str) else result.get("model")
    assert model == "qwen3.5:9b", f"expected qwen3.5:9b, got {model!r}"
    print("PASS  declared_pick + db=None → passes, returns pick")


def test_reserve_fails_db_check_missing_rows():
    """declared_pick present but MAIN rows missing from DB → SystemExit(1)."""
    role = _make_reserve_role()
    import yaml
    reg = yaml.safe_load(REGISTRY_WITH_PICK)
    db = _open_mem_db()
    _insert_rows(db, "qwen3.5:9b", "planner_v2", 10, think=0)  # only 10/30 tasks
    with patch("runner.yaml.safe_load", return_value=reg):
        with patch("runner.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = REGISTRY_WITH_PICK
            try:
                runner._check_reserve_declared_pick(role, db=db)
                assert False, "expected SystemExit"
            except SystemExit as e:
                assert e.code == 1, f"expected exit 1, got {e.code}"
    db.close()
    print("PASS  declared_pick + 10/30 MAIN rows → SystemExit(1)")


def test_reserve_passes_db_check_full_rows():
    """declared_pick present + 30 MAIN rows with correct think value in DB → passes."""
    role = _make_reserve_role()
    import yaml
    reg = yaml.safe_load(REGISTRY_WITH_PICK)
    db = _open_mem_db()
    _insert_rows(db, "qwen3.5:9b", "planner_v2", 30, think=0)  # think: false → 0
    with patch("runner.yaml.safe_load", return_value=reg):
        with patch("runner.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = REGISTRY_WITH_PICK
            result = runner._check_reserve_declared_pick(role, db=db)
    assert result is not None
    db.close()
    print("PASS  declared_pick + 30 MAIN rows (think=0) → passes")


def test_reserve_fails_db_check_wrong_think():
    """declared_pick think=false but only think-on rows in DB → SystemExit(1)."""
    role = _make_reserve_role()
    import yaml
    reg = yaml.safe_load(REGISTRY_WITH_PICK)  # declared think: false
    db = _open_mem_db()
    _insert_rows(db, "qwen3.5:9b", "planner_v2", 30, think=1)  # wrong think value
    with patch("runner.yaml.safe_load", return_value=reg):
        with patch("runner.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = REGISTRY_WITH_PICK
            try:
                runner._check_reserve_declared_pick(role, db=db)
                assert False, "expected SystemExit"
            except SystemExit as e:
                assert e.code == 1, f"expected exit 1, got {e.code}"
    db.close()
    print("PASS  declared_pick think=false + think=1 rows → SystemExit(1)")


REGISTRY_WITH_THINK_ON_PICK = textwrap.dedent("""\
    roles:
      planner_v2:
        status: FINAL
        cost_rule: tps_first
        is_critic: false
        floor: 0.35
        n_tasks_expected: 30
        declared_pick:
          model: qwen3.5:9b
          think: true
          main_run_ids:
            - 20261112T000000Z_def56789
        notes: test
""")


def test_reserve_passes_db_check_think_on():
    """declared_pick think=true + 30 think-on rows in DB → passes."""
    role = _make_reserve_role()
    import yaml
    reg = yaml.safe_load(REGISTRY_WITH_THINK_ON_PICK)
    db = _open_mem_db()
    _insert_rows(db, "qwen3.5:9b", "planner_v2", 30, think=1)
    with patch("runner.yaml.safe_load", return_value=reg):
        with patch("runner.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = REGISTRY_WITH_THINK_ON_PICK
            result = runner._check_reserve_declared_pick(role, db=db)
    assert result is not None
    db.close()
    print("PASS  declared_pick think=true + 30 MAIN rows (think=1) → passes")


def test_reserve_ignores_other_roles():
    """declared_pick for 'coder' does not affect planner_v2 reserve check."""
    role = _make_reserve_role(reserve_for="planner_v2")
    import yaml
    reg = yaml.safe_load(REGISTRY_NO_PICK)
    with patch("runner.yaml.safe_load", return_value=reg):
        with patch("runner.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = REGISTRY_NO_PICK
            try:
                runner._check_reserve_declared_pick(role, db=None)
                assert False, "expected SystemExit"
            except SystemExit as e:
                assert e.code == 1
    print("PASS  coder declared_pick does not satisfy planner_v2 reserve")


# ── majority aggregation rule (passes*2 >= runs) ────────────────────────────

def test_majority_aggregation_k3():
    """k=3 repeats per task: 2/3 passes → task PASS; 1/3 passes → task FAIL.

    store.rank_models uses `passes * 2 >= runs` as the per-task flag, so the
    boundary is strict majority.  This is the same rule as critic_v2_reserve
    (also runs_per_task=3, same code path).
    """
    db = _open_mem_db()
    ROLE_ID = "pv2_reserve_test"
    # 8 tasks: 2/3 passes each → all 8 count as PASS
    for t in range(8):
        for rep in range(3):
            passed = 1 if rep < 2 else 0  # 2 pass, 1 fail
            db.execute(
                "INSERT INTO run_logs (role_id, role_file_hash, model, task_id, run, passed, failure_type, tps, load_ms, timed_out, hw_profile_id, output) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ROLE_ID, "aabbccdd", "pick_model", f"task_pass_{t:02d}", rep, passed,
                 "pass" if passed else "check_fail", 50.0, 100.0, 0, None, "ok"),
            )
    # 4 tasks: 1/3 passes each → all 4 count as FAIL
    for t in range(4):
        for rep in range(3):
            passed = 1 if rep == 0 else 0  # 1 pass, 2 fail
            db.execute(
                "INSERT INTO run_logs (role_id, role_file_hash, model, task_id, run, passed, failure_type, tps, load_ms, timed_out, hw_profile_id, output) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ROLE_ID, "aabbccdd", "pick_model", f"task_fail_{t:02d}", rep, passed,
                 "pass" if passed else "check_fail", 50.0, 100.0, 0, None, "ok"),
            )
    db.commit()

    ranked = store.rank_models(db, ROLE_ID, min_pass_rate=0.0, tie_margin_tasks=2)
    db.close()

    assert len(ranked) == 1, f"expected 1 model, got {len(ranked)}"
    r = ranked[0]
    assert r["k_tasks"] == 8, f"expected 8 task-passes (2/3 each), got {r['k_tasks']}"
    assert r["n_tasks"] == 12, f"expected 12 total tasks, got {r['n_tasks']}"
    print(f"PASS  k=3 majority aggregation: 2/3→PASS (8), 1/3→FAIL (4); k_tasks=8/12")


# ── _reserve_verdict: default thresholds (9/6) — regression for critic ───────

def test_verdict_default_confirmed():
    assert runner._reserve_verdict(9, 12) == "CONFIRMED"
    print("PASS  default 9/12 → CONFIRMED")


def test_verdict_default_inconclusive_hi():
    assert runner._reserve_verdict(8, 12) == "INCONCLUSIVE"
    print("PASS  default 8/12 → INCONCLUSIVE")


def test_verdict_default_inconclusive_lo():
    assert runner._reserve_verdict(6, 12) == "INCONCLUSIVE"
    print("PASS  default 6/12 → INCONCLUSIVE")


def test_verdict_default_disconfirmed():
    assert runner._reserve_verdict(5, 12) == "DISCONFIRMED"
    print("PASS  default 5/12 → DISCONFIRMED")


# ── _reserve_verdict: planner_v2 thresholds (confirmed_min=5, inconclusive_min=3) ──

def test_verdict_pv2_confirmed_5():
    assert runner._reserve_verdict(5, 12, confirmed_min=5, inconclusive_min=3) == "CONFIRMED"
    print("PASS  pv2 5/12 → CONFIRMED")


def test_verdict_pv2_confirmed_12():
    assert runner._reserve_verdict(12, 12, confirmed_min=5, inconclusive_min=3) == "CONFIRMED"
    print("PASS  pv2 12/12 → CONFIRMED")


def test_verdict_pv2_inconclusive_4():
    assert runner._reserve_verdict(4, 12, confirmed_min=5, inconclusive_min=3) == "INCONCLUSIVE"
    print("PASS  pv2 4/12 → INCONCLUSIVE")


def test_verdict_pv2_inconclusive_3():
    assert runner._reserve_verdict(3, 12, confirmed_min=5, inconclusive_min=3) == "INCONCLUSIVE"
    print("PASS  pv2 3/12 → INCONCLUSIVE")


def test_verdict_pv2_disconfirmed_2():
    assert runner._reserve_verdict(2, 12, confirmed_min=5, inconclusive_min=3) == "DISCONFIRMED"
    print("PASS  pv2 2/12 → DISCONFIRMED")


def test_verdict_pv2_disconfirmed_0():
    assert runner._reserve_verdict(0, 12, confirmed_min=5, inconclusive_min=3) == "DISCONFIRMED"
    print("PASS  pv2 0/12 → DISCONFIRMED")


if __name__ == "__main__":
    tests = [
        test_majority_aggregation_k3,
        test_non_reserve_returns_none,
        test_reserve_fails_no_declared_pick,
        test_reserve_fails_role_not_in_registry,
        test_reserve_passes_dryrun_with_pick,
        test_reserve_fails_db_check_missing_rows,
        test_reserve_passes_db_check_full_rows,
        test_reserve_fails_db_check_wrong_think,
        test_reserve_passes_db_check_think_on,
        test_reserve_ignores_other_roles,
        # default thresholds (9/6) — regression for critic_v2_reserve
        test_verdict_default_confirmed,
        test_verdict_default_inconclusive_hi,
        test_verdict_default_inconclusive_lo,
        test_verdict_default_disconfirmed,
        # planner_v2 thresholds (5/3)
        test_verdict_pv2_confirmed_5,
        test_verdict_pv2_confirmed_12,
        test_verdict_pv2_inconclusive_4,
        test_verdict_pv2_inconclusive_3,
        test_verdict_pv2_disconfirmed_2,
        test_verdict_pv2_disconfirmed_0,
    ]
    passed = failed = 0
    print(SEP)
    for t in tests:
        try:
            t()
            passed += 1
        except AssertionError as e:
            print(f"FAIL  {t.__name__}: {e}")
            failed += 1
        except Exception as e:
            print(f"ERROR {t.__name__}: {type(e).__name__}: {e}")
            failed += 1
    print(SEP)
    print(f"{passed} passed, {failed} failed")
    if failed:
        sys.exit(1)
