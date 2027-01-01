#!/usr/bin/env python3
"""Tests for the n-margin tie rule and cost_rule pick logic in store.rank_models.

No Ollama, no model calls. Uses in-memory SQLite.

Covers:
  - tie_margin_tasks=2: k_best=20, k=18 → tied (margin exactly 2)
  - tie_margin_tasks=2: k_best=20, k=17 → not tied (margin 3)
  - tie_margin_tasks=None → original CI overlap (unchanged behavior)
  - cost_rule="tps_first" picks the highest tok/s model in the tied pool
  - cost_rule="vram_first" picks the lowest VRAM model (default, unchanged)
  - Continuous score with k>1 repeats stays on 0..n_tasks scale

Run from project root:
    python tests/test_planner_v2_tie_margin.py
"""
import sys
import sqlite3
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import store

SEP = "─" * 60

ROLE_ID = "planner_v2_test"


def _open_mem_db() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    store._create_tables(db)
    store._migrate(db)
    return db


def _insert_model(db, model, n_pass, n_total_tasks, tps=50.0, vram_mb=None):
    """Insert n_total_tasks tasks for model; first n_pass pass, rest fail."""
    for i in range(n_total_tasks):
        passed = 1 if i < n_pass else 0
        db.execute(
            "INSERT INTO run_logs (role_id, role_file_hash, model, task_id, run, passed, failure_type, tps, load_ms, timed_out, hw_profile_id, output, vram_used_mb) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ROLE_ID, "aabbccdd", model, f"task_{i:03d}", 0, passed, "pass" if passed else "check_fail", tps, 100.0, 0, None, "ok", vram_mb),
        )
    db.commit()


def test_nmargin_tie_exactly_2():
    """k_best=20, k_candidate=18: margin=2 → tied."""
    db = _open_mem_db()
    _insert_model(db, "model_best", 20, 30, tps=60.0)
    _insert_model(db, "model_b", 18, 30, tps=80.0)
    ranked = store.rank_models(db, ROLE_ID, min_pass_rate=0.0, tie_margin_tasks=2)
    db.close()
    b = next(r for r in ranked if r["model"] == "model_b")
    assert b["tied_with_above"], f"expected model_b to be tied (score diff=2, margin=2), got tied={b['tied_with_above']}"
    print("PASS  k_best=20, k=18 → tied (margin exactly 2)")


def test_nmargin_notie_3():
    """k_best=20, k_candidate=17: margin=3 → NOT tied."""
    db = _open_mem_db()
    _insert_model(db, "model_best", 20, 30, tps=60.0)
    _insert_model(db, "model_c", 17, 30, tps=80.0)
    ranked = store.rank_models(db, ROLE_ID, min_pass_rate=0.0, tie_margin_tasks=2)
    db.close()
    c = next(r for r in ranked if r["model"] == "model_c")
    assert not c["tied_with_above"], f"expected model_c NOT tied (score diff=3 > margin=2), got tied={c['tied_with_above']}"
    print("PASS  k_best=20, k=17 → NOT tied (margin 3 > 2)")


def test_nmargin_ci_overlap_unchanged():
    """tie_margin_tasks=None → original CI overlap behavior (no regression)."""
    db = _open_mem_db()
    _insert_model(db, "model_a", 25, 30, tps=60.0)
    _insert_model(db, "model_b", 24, 30, tps=80.0)
    ranked_overlap = store.rank_models(db, ROLE_ID, min_pass_rate=0.0, tie_margin_tasks=None)
    ranked_nmargin = store.rank_models(db, ROLE_ID, min_pass_rate=0.0, tie_margin_tasks=2)
    db.close()
    # With CI overlap, 25/30 and 24/30 likely tied (CIs overlap); with n-margin 2, also tied.
    # We just check both runs succeed and return the same models.
    names_overlap = {r["model"] for r in ranked_overlap}
    names_nmargin = {r["model"] for r in ranked_nmargin}
    assert names_overlap == names_nmargin, f"model sets differ: {names_overlap} vs {names_nmargin}"
    print("PASS  tie_margin_tasks=None → CI overlap path runs without error")


def test_tps_first_picks_fastest():
    """cost_rule=tps_first: best and tied candidate; picks higher tok/s."""
    db = _open_mem_db()
    _insert_model(db, "fast_model", 20, 30, tps=120.0, vram_mb=8000)
    _insert_model(db, "slow_model", 20, 30, tps=40.0, vram_mb=4000)  # lower VRAM but slower
    ranked = store.rank_models(db, ROLE_ID, min_pass_rate=0.0, tie_margin_tasks=2, cost_rule="tps_first")
    db.close()
    pick = next((r for r in ranked if r["is_pick"]), None)
    assert pick is not None, "no pick found"
    assert pick["model"] == "fast_model", f"expected fast_model (highest tps), got {pick['model']!r}"
    print("PASS  tps_first → picks fast_model (120 tok/s) over slow_model (40 tok/s, lower VRAM)")


def test_vram_first_picks_cheapest():
    """cost_rule=vram_first (default): picks lower VRAM even if slower."""
    db = _open_mem_db()
    _insert_model(db, "fast_big", 20, 30, tps=120.0, vram_mb=8000)
    _insert_model(db, "slow_small", 20, 30, tps=40.0, vram_mb=4000)
    ranked = store.rank_models(db, ROLE_ID, min_pass_rate=0.0, tie_margin_tasks=2, cost_rule="vram_first")
    db.close()
    pick = next((r for r in ranked if r["is_pick"]), None)
    assert pick is not None, "no pick found"
    assert pick["model"] == "slow_small", f"expected slow_small (lower VRAM), got {pick['model']!r}"
    print("PASS  vram_first → picks slow_small (4000 MB) over fast_big (8000 MB)")


def test_continuous_score_k_repeats():
    """With k>1 repeats, cont_score stays on 0..n_tasks scale.

    Model with 1 repeat: 20/30 binary → cont_score=20.
    Model with 3 repeats (20 pass all 3, 10 fail all 3) → cont_score=20.
    Both should produce the same cont_score.
    """
    db = _open_mem_db()
    for i in range(30):
        passed = 1 if i < 20 else 0
        for rep in range(3):
            db.execute(
                "INSERT INTO run_logs (role_id, role_file_hash, model, task_id, run, passed, failure_type, tps, load_ms, timed_out, hw_profile_id, output) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ROLE_ID, "aabbccdd", "model_3rep", f"task_{i:03d}", rep, passed, "pass" if passed else "check_fail", 50.0, 100.0, 0, None, "ok"),
            )
    db.commit()
    _insert_model(db, "model_1rep", 20, 30, tps=50.0)
    ranked = store.rank_models(db, ROLE_ID, min_pass_rate=0.0, tie_margin_tasks=2)
    db.close()
    scores = {r["model"]: r["cont_score"] for r in ranked}
    assert abs(scores["model_3rep"] - scores["model_1rep"]) < 0.01, (
        f"expected equal cont_score (20.0), got 3rep={scores['model_3rep']}, 1rep={scores['model_1rep']}"
    )
    print(f"PASS  k>1 repeats: cont_score=20.0 for both 1-rep and 3-rep (uniform pass/fail)")


if __name__ == "__main__":
    tests = [
        test_nmargin_tie_exactly_2,
        test_nmargin_notie_3,
        test_nmargin_ci_overlap_unchanged,
        test_tps_first_picks_fastest,
        test_vram_first_picks_cheapest,
        test_continuous_score_k_repeats,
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
