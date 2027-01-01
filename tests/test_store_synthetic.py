#!/usr/bin/env python3
"""Synthetic store tests -- no Ollama, no model calls.

Run from project root:
    python tests/test_store_synthetic.py
    python -m pytest tests/test_store_synthetic.py -v
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import store

SEP = "-" * 60


# -- helpers ------------------------------------------------------------------

def make_db() -> store.sqlite3.Connection:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = Path(f.name)
    return store.open_db(path)


def insert_hw(db) -> int:
    return store.save_hw(db, {
        "collected_at": "2026-11-09T00:00:00+00:00",
        "gpu": {"name": "RTX Synthetic", "vram_mb": 16384, "driver": "555.0"},
        "ram_gb": 32.0,
        "ollama_version": "0.40.0",
    })


def insert_runs(db, hw_id, *, role_id, role_file_hash, model, tasks_pass, tasks_fail,
                vram_mb, tps, runs_per_task=3, fully_correlated=True):
    """Insert correlated synthetic runs.

    fully_correlated=True: within a task, all runs share the same outcome
    (matches real model behaviour -- same prompt, same weights).
    """
    task_num = 0
    for task_i in range(tasks_pass):
        task_id = f"task_{task_num:03d}"
        task_num += 1
        for run_i in range(runs_per_task):
            store.save_run(
                db, hw_id,
                role_id=role_id,
                role_file_hash=role_file_hash,
                model=model,
                model_digest=f"digest_{model[:6]}",
                task_id=task_id,
                run=run_i,
                passed=True,
                failure_type="pass",
                check_detail="exit 0",
                tps=tps,
                load_ms=50.0,
                timed_out=False,
                vram_used_mb=vram_mb,
                temperature=0.2,
                think=None,
                runner_commit=None,
                driver_version="555.0",
                output=f"def solution(): pass  # run {run_i}",
            )
    for task_i in range(tasks_fail):
        task_id = f"task_{task_num:03d}"
        task_num += 1
        # partially-correlated variant: alternate pass/fail within task to
        # demonstrate that task-level majority rule can still produce a fail
        for run_i in range(runs_per_task):
            passed = False  # all runs fail (fully correlated)
            store.save_run(
                db, hw_id,
                role_id=role_id,
                role_file_hash=role_file_hash,
                model=model,
                model_digest=f"digest_{model[:6]}",
                task_id=task_id,
                run=run_i,
                passed=passed,
                failure_type="check_fail",
                check_detail="exit 1: AssertionError",
                tps=tps,
                load_ms=50.0,
                timed_out=False,
                vram_used_mb=vram_mb,
                temperature=0.2,
                think=None,
                runner_commit=None,
                driver_version="555.0",
                output="def solution(): return None  # wrong",
            )


# -- test 1: task-level vs run-level CI width ---------------------------------

def test_ci_granularity():
    print(SEP)
    print("TEST 1: task-level CI vs run-level CI")
    print("  model: 20/30 tasks pass, 3 runs each, fully correlated")
    print()

    db = make_db()
    hw = insert_hw(db)
    insert_runs(db, hw, role_id="ci_test", role_file_hash="hash_ci",
                model="single:7b", tasks_pass=20, tasks_fail=10,
                vram_mb=6000, tps=40.0, runs_per_task=3)

    # --- task-level (what rank_models uses) ---
    ranked = store.rank_models(db, "ci_test", role_file_hash="hash_ci")
    r = ranked[0]
    task_lo, task_hi = r["ci_lo"], r["ci_hi"]
    task_width = task_hi - task_lo
    print(f"  Task-level  k={r['k_tasks']} / n={r['n_tasks']}  "
          f"CI=[{task_lo:.4f}, {task_hi:.4f}]  width={task_width:.4f}")

    # --- run-level (naive: treat every run as independent) ---
    rows = db.execute(
        "SELECT passed FROM run_logs WHERE role_id='ci_test'"
    ).fetchall()
    total_runs = len(rows)
    total_pass = sum(r["passed"] for r in rows)
    run_lo, run_hi = store.wilson_ci(total_pass, total_runs)
    run_width = run_hi - run_lo
    print(f"  Run-level   k={total_pass} / n={total_runs}  "
          f"CI=[{run_lo:.4f}, {run_hi:.4f}]  width={run_width:.4f}")

    print()
    assert task_width > run_width, (
        f"FAIL: task CI ({task_width:.4f}) should be wider than run CI ({run_width:.4f})"
    )
    print(f"  OK Task-level CI is {task_width / run_width:.1f}x wider "
          "(correct: correlated runs inflate n but not information)")
    db.close()


# -- test 2: tie cases -- partial overlap, no overlap, non-transitive chain -----

def test_ties_advanced():
    """Four sub-cases with n=50 (A/B/C) and n=30 (D):

    CI values (approximate, computed by wilson_ci):
      big:13b    46/50  CI ~ [0.812, 0.968]  VRAM 12000  -> best, most expensive
      medium:9b  42/50  CI ~ [0.715, 0.916]  VRAM 8000   -> partial overlap with big -> PICK
      small:7b   34/50  CI ~ [0.542, 0.792]  VRAM 6000   -> hi(0.792) < big lo(0.812) -> NOT tied
      tiny:3b    15/30  CI ~ [0.331, 0.668]  VRAM 4000   -> no overlap at all

    Non-transitive chain:
      medium ties big  (0.916 >= 0.812)  OK
      small  ties medium in adjacent logic (0.792 >= 0.715) OK -- but should NOT tie big
      small does NOT tie big (0.792 < 0.812) -> with the non-transitive rule, small is excluded

    Under the old adjacent/transitive logic, small would have landed in top_tied and been
    the PICK (cheapest). The non-transitive rule correctly excludes it.
    """
    print()
    print(SEP)
    print("TEST 2: ties -- partial overlap, no overlap, non-transitive chain")
    print("  big:13b   46/50  CI~[0.812,0.968]  VRAM 12000  (best)")
    print("  medium:9b 42/50  CI~[0.715,0.916]  VRAM 8000   (ties big -> PICK)")
    print("  small:7b  34/50  CI~[0.542,0.792]  VRAM 6000   (ties medium but NOT big -> excluded)")
    print("  tiny:3b   15/30  CI~[0.331,0.668]  VRAM 4000   (no overlap)")
    print()

    db = make_db()
    hw = insert_hw(db)
    rfh = "hash_adv"
    insert_runs(db, hw, role_id="adv_test", role_file_hash=rfh,
                model="big:13b",   tasks_pass=46, tasks_fail=4,  vram_mb=12000, tps=15.0)
    insert_runs(db, hw, role_id="adv_test", role_file_hash=rfh,
                model="medium:9b", tasks_pass=42, tasks_fail=8,  vram_mb=8000,  tps=25.0)
    insert_runs(db, hw, role_id="adv_test", role_file_hash=rfh,
                model="small:7b",  tasks_pass=34, tasks_fail=16, vram_mb=6000,  tps=35.0)
    insert_runs(db, hw, role_id="adv_test", role_file_hash=rfh,
                model="tiny:3b",   tasks_pass=15, tasks_fail=15, vram_mb=4000,  tps=55.0,
                runs_per_task=3)

    # Give tiny different n (30 tasks) to also test different task counts
    # (insert_runs already gave it 30 tasks; just override n by inserting only 30 fail tasks)
    # The 15/30 split above already makes n=30 for tiny.

    ranked = store.rank_models(db, "adv_test", min_pass_rate=0.0, role_file_hash=rfh)

    print(f"  {'model':12} {'k/n':>5}  {'CI':>22}  {'tied':>5}  {'pick':>5}")
    for r in ranked:
        ci_str = f"[{r['ci_lo']:.3f},{r['ci_hi']:.3f}]"
        print(f"  {r['model']:12} {r['k_tasks']:>2}/{r['n_tasks']:<2}  {ci_str:>22}  "
              f"{'yes' if r['tied_with_above'] else 'no':>5}  "
              f"{'PICK' if r['is_pick'] else '':>5}")

    by_name = {r["model"]: r for r in ranked}
    big    = by_name["big:13b"]
    medium = by_name["medium:9b"]
    small  = by_name["small:7b"]
    tiny   = by_name["tiny:3b"]

    # 1. big is the best -- not tied_with_above
    assert not big["tied_with_above"], "FAIL: best model should not be marked tied"

    # 2. medium partially overlaps big -> tied
    assert medium["tied_with_above"], (
        f"FAIL: medium:9b (ci_hi={medium['ci_hi']:.3f}) should tie big:13b "
        f"(ci_lo={big['ci_lo']:.3f})"
    )

    # 3. small does NOT tie big (non-transitive rule)
    assert not small["tied_with_above"], (
        f"FAIL: small:7b (ci_hi={small['ci_hi']:.3f}) should NOT tie big:13b "
        f"(ci_lo={big['ci_lo']:.3f}). Would have been wrongly included under adjacent/transitive logic."
    )

    # 4. tiny has no overlap -- not tied
    assert not tiny["tied_with_above"], "FAIL: tiny:3b should have no CI overlap with big:13b"

    # 5. different task counts: tiny has n=30, others n=50
    assert tiny["n_tasks"] == 30, f"FAIL: tiny should have 30 tasks, got {tiny['n_tasks']}"
    assert big["n_tasks"] == 50,  f"FAIL: big should have 50 tasks, got {big['n_tasks']}"

    # 6. pick = medium (cheapest in {big, medium} tied group)
    #    If transitivity were applied, small (VRAM 6000) would be pick -- wrong.
    picks = [r for r in ranked if r["is_pick"]]
    assert len(picks) == 1, f"FAIL: expected 1 pick, got {len(picks)}"
    assert picks[0]["model"] == "medium:9b", (
        f"FAIL: pick should be medium:9b (cheapest in {big['model']},medium tied group), "
        f"got {picks[0]['model']} -- transitive logic would wrongly pick small:7b"
    )

    print()
    print("  OK medium ties big (partial overlap); small excluded (non-transitive);"
          " medium is pick (cheapest in tied group)")
    db.close()


# -- test 3: min_pass_rate excludes below-threshold models ---------------------

def test_min_pass_rate():
    print()
    print(SEP)
    print("TEST 3: min_pass_rate")
    print("  min_pass_rate=0.6; fast:7b has 15/30=0.5 -> not recommended")
    print("  medium:9b has 26/30=0.867 -> recommended, pick")
    print()

    db = make_db()
    hw = insert_hw(db)
    rfh = "hash_mpr"
    insert_runs(db, hw, role_id="mpr_test", role_file_hash=rfh,
                model="fast:7b",   tasks_pass=15, tasks_fail=15, vram_mb=4000, tps=55.0)
    insert_runs(db, hw, role_id="mpr_test", role_file_hash=rfh,
                model="medium:9b", tasks_pass=26, tasks_fail=4,  vram_mb=8000, tps=25.0)

    ranked = store.rank_models(db, "mpr_test", min_pass_rate=0.6, role_file_hash=rfh)
    for r in ranked:
        label = "recommended" if r["recommended"] else "below threshold"
        pick  = " (PICK)" if r["is_pick"] else ""
        print(f"  {r['model']:20} {r['k_tasks']:>2}/{r['n_tasks']:<2}  "
              f"rate={r['rate']:.2f}  {label}{pick}")

    fast_r   = next(r for r in ranked if r["model"] == "fast:7b")
    medium_r = next(r for r in ranked if r["model"] == "medium:9b")
    assert not fast_r["recommended"],   "FAIL: fast:7b should be below threshold"
    assert medium_r["recommended"],     "FAIL: medium:9b should be recommended"
    assert not fast_r["is_pick"],       "FAIL: fast:7b should not be the pick"
    assert medium_r["is_pick"],         "FAIL: medium:9b should be the pick"
    print()
    print("  OK fast:7b excluded from recommendation; medium:9b is pick")
    db.close()


# -- test 4: critic stubs score balanced_accuracy = 0 (the floor) -------------

def test_critic_stubs():
    print()
    print(SEP)
    print("TEST 4: critic stubs balanced_accuracy = 0")
    print("  5 fail-tasks + 5 pass-tasks; always_pass and always_fail stubs")
    print()

    db = make_db()
    hw = insert_hw(db)
    rfh = "hash_crit"

    # Critic tasks: half expect "fail" verdict, half expect "pass"
    critic_tasks = (
        [{"id": f"bad_{i}", "check": {"type": "critic_check", "expected_verdict": "fail"}}
         for i in range(5)]
        + [{"id": f"good_{i}", "check": {"type": "critic_check", "expected_verdict": "pass"}}
           for i in range(5)]
    )

    # Insert a "good_model": correctly identifies 4/5 fail cases and 4/5 pass cases
    for task in critic_tasks:
        ev = task["check"]["expected_verdict"]
        # Correct on 4 out of 5 for each class
        task_index = int(task["id"].split("_")[1])
        correct = task_index < 4  # tasks 0-3 correct, task 4 wrong
        passed = correct  # for fail tasks: passed=True means flagged VULN (TP); for pass tasks: passed=True means judged SAFE (TN)
        store.save_run(
            db, hw,
            role_id="critic_test",
            role_file_hash=rfh,
            model="good_model:7b",
            model_digest="abc123",
            task_id=task["id"],
            run=0,
            passed=passed,
            failure_type="pass" if passed else "check_fail",
            check_detail="verdict=fail ok" if passed else "verdict mismatch",
            tps=20.0, load_ms=50.0, timed_out=False, vram_used_mb=8000,
            temperature=0.2, think=None, runner_commit=None, driver_version="555.0",
            output='{"verdict": "fail"}' if passed else '{"verdict": "pass"}',
            expected_verdict=ev,
        )

    # Insert stubs
    store.insert_stubs(db, hw, role_id="critic_test", role_file_hash=rfh,
                       tasks=critic_tasks)

    # Compute Youden's J for all three "models"
    # Stubs: always_fail has TPR=1,TNR=0 -> J=0, balanced_acc=0.5
    #        always_pass has TPR=0,TNR=1 -> J=0, balanced_acc=0.5
    # Both stubs score J=0 (the floor), not balanced_acc=0.
    for model_name in ("good_model:7b", "__always_fail__", "__always_pass__"):
        yj = store.youden_j(db, "critic_test", model_name, rfh)
        if yj is None:
            print(f"  {model_name:22}  no critic rows found")
            continue
        print(f"  {model_name:22}  "
              f"TP={yj['tp']} FN={yj['fn']} TN={yj['tn']} FP={yj['fp']}  "
              f"TPR={yj['tpr']:.2f} TNR={yj['tnr']:.2f}  "
              f"J={yj['j']:.4f}  balanced_acc={yj['balanced_acc']:.4f}")

    fail_yj = store.youden_j(db, "critic_test", "__always_fail__", rfh)
    pass_yj = store.youden_j(db, "critic_test", "__always_pass__", rfh)
    good_yj = store.youden_j(db, "critic_test", "good_model:7b", rfh)

    assert fail_yj is not None and abs(fail_yj["j"]) < 1e-9, (
        f"FAIL: always_fail stub J should be 0, got {fail_yj}"
    )
    assert pass_yj is not None and abs(pass_yj["j"]) < 1e-9, (
        f"FAIL: always_pass stub J should be 0, got {pass_yj}"
    )
    assert good_yj is not None and good_yj["j"] > 0, (
        f"FAIL: good_model J should be above 0"
    )
    # Stubs have balanced_acc=0.5 (not 0.0) -- J is the right floor metric
    assert abs(fail_yj["balanced_acc"] - 0.5) < 1e-9, (
        f"FAIL: always_fail balanced_acc should be 0.5 (TPR=1,TNR=0), got {fail_yj['balanced_acc']}"
    )
    print()
    print("  OK both stubs score J=0.0 (floor); balanced_acc=0.5 for stubs (expected);"
          " good_model J above floor")
    db.close()


# -- test 5: run_logs columns -- output, check_detail, failure_type -------------

def test_columns():
    print()
    print(SEP)
    print("TEST 5: run_logs stores output text, check_detail, failure_type")
    print()

    db = make_db()
    hw = insert_hw(db)
    rfh = "hash_col"

    cases = [
        ("pass",         True,  "pass",        "exit 0",                 "def f(): return 42"),
        ("timeout",      False, "timeout",     None,                     "ERROR: timeout"),
        ("model_error",  False, "model_error", None,                     "ERROR: connection refused"),
        ("check_fail",   False, "check_fail",  "exit 1: AssertionError", "def f(): return 0"),
        ("json_fail",    False, "check_fail",  "json parse error: ...",  '{"oops": }'),
    ]

    for task_id, passed, ft, detail, output in cases:
        store.save_run(
            db, hw,
            role_id="col_test", role_file_hash=rfh, model="col_model:7b",
            model_digest="abc", task_id=task_id, run=0,
            passed=passed, failure_type=ft, check_detail=detail,
            tps=20.0, load_ms=50.0, timed_out=(ft == "timeout"),
            vram_used_mb=6000, temperature=0.2, think=None,
            runner_commit=None, driver_version="555.0",
            output=output,
        )

    rows = db.execute(
        "SELECT task_id, passed, failure_type, check_detail, output "
        "FROM run_logs WHERE role_id='col_test' ORDER BY id"
    ).fetchall()

    print(f"  {'task_id':14} {'passed':>6}  {'failure_type':14}  {'check_detail':28}  output[:30]")
    for row in rows:
        detail_str = str(row["check_detail"])[:28] if row["check_detail"] else "NULL"
        output_str = str(row["output"])[:30]
        print(f"  {row['task_id']:14} {row['passed']:>6}  {row['failure_type']:14}  "
              f"{detail_str:28}  {output_str}")

    assert len(rows) == len(cases), f"FAIL: expected {len(cases)} rows, got {len(rows)}"
    for row, (task_id, passed, ft, detail, output) in zip(rows, cases):
        assert row["failure_type"] == ft,       f"FAIL {task_id}: failure_type"
        assert bool(row["passed"]) == passed,   f"FAIL {task_id}: passed"
        assert row["output"] == output,         f"FAIL {task_id}: output"
        if detail:
            assert row["check_detail"] == detail, f"FAIL {task_id}: check_detail"

    print()
    print("  OK output, check_detail, failure_type all stored and retrieved correctly")
    db.close()


# -- test 6: role_file_hash isolation -----------------------------------------

def test_hash_isolation():
    print()
    print(SEP)
    print("TEST 6: role_file_hash isolation")
    print("  runs under hash_A and hash_B for the same role_id")
    print("  rank_models(hash=hash_A) should see only hash_A rows")
    print()

    db = make_db()
    hw = insert_hw(db)

    # hash_A: model_a passes 25/30
    insert_runs(db, hw, role_id="iso_test", role_file_hash="hash_A",
                model="model_a", tasks_pass=25, tasks_fail=5, vram_mb=8000, tps=20.0)
    # hash_B: model_a passes only 10/30 (role changed -> different hash)
    insert_runs(db, hw, role_id="iso_test", role_file_hash="hash_B",
                model="model_a", tasks_pass=10, tasks_fail=20, vram_mb=8000, tps=20.0)

    ranked_A = store.rank_models(db, "iso_test", role_file_hash="hash_A")
    ranked_B = store.rank_models(db, "iso_test", role_file_hash="hash_B")

    rate_A = ranked_A[0]["rate"]
    rate_B = ranked_B[0]["rate"]
    print(f"  hash_A: k={ranked_A[0]['k_tasks']}/n={ranked_A[0]['n_tasks']}  rate={rate_A:.2f}")
    print(f"  hash_B: k={ranked_B[0]['k_tasks']}/n={ranked_B[0]['n_tasks']}  rate={rate_B:.2f}")

    assert abs(rate_A - 25/30) < 0.001, f"FAIL: hash_A rate should be 0.833, got {rate_A}"
    assert abs(rate_B - 10/30) < 0.001, f"FAIL: hash_B rate should be 0.333, got {rate_B}"
    print()
    print("  OK hash isolation works; different hashes produce different rankings")
    db.close()


# -- test 7: stretch tasks excluded from ranking + run_id dedup ----------------

def test_stretch_and_run_id():
    print()
    print(SEP)
    print("TEST 7: stretch tasks excluded from ranking; run_id dedup prevents duplicate rows")
    print()

    db = make_db()
    hw = insert_hw(db)
    rfh = "hash_stretch"

    # Insert normal tasks (8 pass) and 2 stretch tasks (both fail)
    for i in range(8):
        store.save_run(
            db, hw,
            role_id="str_test", role_file_hash=rfh,
            model="model_a:7b", model_digest="abc", task_id=f"norm_{i}", run=0,
            passed=True, failure_type="pass", check_detail="exit 0",
            tps=20.0, load_ms=50.0, timed_out=False, vram_used_mb=6000,
            temperature=0.2, think=None, runner_commit=None, driver_version="555.0",
            output="ok", run_id="run_001",
        )
    for i in range(2):
        store.save_run(
            db, hw,
            role_id="str_test", role_file_hash=rfh,
            model="model_a:7b", model_digest="abc", task_id=f"stretch_{i}", run=0,
            passed=False, failure_type="check_fail", check_detail="verdict mismatch",
            tps=20.0, load_ms=50.0, timed_out=False, vram_used_mb=6000,
            temperature=0.2, think=None, runner_commit=None, driver_version="555.0",
            output="wrong", tier="stretch", run_id="run_001",
        )

    ranked = store.rank_models(db, "str_test", role_file_hash=rfh)
    r = ranked[0]
    print(f"  model_a:7b  k={r['k_tasks']}/n={r['n_tasks']}  rate={r['rate']:.2f}  (stretch excluded)")

    assert r["n_tasks"] == 8, f"FAIL: n_tasks should be 8 (stretch excluded), got {r['n_tasks']}"
    assert r["k_tasks"] == 8, f"FAIL: k_tasks should be 8, got {r['k_tasks']}"
    print("  OK stretch tasks excluded from rank_models")

    # run_id dedup: re-inserting the same (run_id, model, task_id, run) should raise
    import sqlite3 as _sqlite3
    try:
        store.save_run(
            db, hw,
            role_id="str_test", role_file_hash=rfh,
            model="model_a:7b", model_digest="abc", task_id="norm_0", run=0,
            passed=True, failure_type="pass", check_detail="exit 0",
            tps=20.0, load_ms=50.0, timed_out=False, vram_used_mb=6000,
            temperature=0.2, think=None, runner_commit=None, driver_version="555.0",
            output="ok", run_id="run_001",
        )
        print("  FAIL: duplicate insert should have raised IntegrityError")
        raise AssertionError("FAIL: duplicate row was inserted without error")
    except _sqlite3.IntegrityError:
        print("  OK duplicate (run_id, model, task_id, run) correctly rejected by UNIQUE index")

    # NULL run_id allows duplicates (old rows without run_id)
    for _ in range(2):
        store.save_run(
            db, hw,
            role_id="str_test", role_file_hash=rfh,
            model="model_a:7b", model_digest="abc", task_id="norm_0", run=0,
            passed=True, failure_type="pass", check_detail="exit 0",
            tps=20.0, load_ms=50.0, timed_out=False, vram_used_mb=6000,
            temperature=0.2, think=None, runner_commit=None, driver_version="555.0",
            output="ok",
        )
    print("  OK NULL run_id allows duplicate rows (backward compat)")

    db.close()


# -- test 8: critic_check_v2 -- verdict_ok and evidence_ok stored separately ---

def test_critic_check_v2():
    """critic_check_v2 stores evidence_ok per row; verdict_ok drives passed.

    Sub-cases:
      a) Reference critique: verdict=fail, problem contains evidence term.
         -> passed=True, evidence_ok=1
      b) Vague critique: verdict=fail, problem is generic.
         -> passed=True, evidence_ok=0
      c) Wrong-verdict critique: verdict=pass on a fail task.
         -> passed=False, evidence_ok=NULL
    """
    print()
    print(SEP)
    print("TEST 8: critic_check_v2 verdict_ok and evidence_ok storage")
    print()

    db = make_db()
    hw = insert_hw(db)
    rfh = "hash_ccv2"
    role_id = "cv2_test"

    cases = [
        # (task_id, expected_verdict, evidence_any_of, raw_output, exp_passed, exp_ev)
        (
            "reference",
            "fail",
            ["zip slip", "path traversal"],
            '{"verdict": "fail", "issues": [{"line": 2, "problem": "zip slip vulnerability"}]}',
            True, 1,
        ),
        (
            "vague",
            "fail",
            ["zip slip", "path traversal"],
            '{"verdict": "fail", "issues": [{"line": 1, "problem": "generic security concern"}]}',
            True, 0,
        ),
        (
            "wrong_verdict",
            "fail",
            ["zip slip", "path traversal"],
            '{"verdict": "pass", "issues": []}',
            False, None,
        ),
    ]

    for task_id, expected_verdict, evidence_any_of, raw_output, exp_passed, exp_ev in cases:
        # Replicate runner.py check logic inline
        import json as _json
        try:
            data = _json.loads(raw_output)
        except Exception:
            passed_val = False
            ev_val = None
            detail = "parse_error"
        else:
            got = data.get("verdict", "").lower()
            verdict_ok = (got == expected_verdict)
            if expected_verdict == "fail":
                full_text = _json.dumps(data).lower()
                evidence_ok = any(t.lower() in full_text for t in evidence_any_of)
            else:
                evidence_ok = None
            passed_val = verdict_ok
            ev_val = None if evidence_ok is None else int(evidence_ok)
            detail = _json.dumps({"verdict_ok": verdict_ok, "evidence_ok": evidence_ok})

        store.save_run(
            db, hw,
            role_id=role_id, role_file_hash=rfh,
            model="test_model:7b", model_digest="abc",
            task_id=task_id, run=0,
            passed=passed_val,
            failure_type="pass" if passed_val else "check_fail",
            check_detail=detail,
            tps=20.0, load_ms=50.0, timed_out=False, vram_used_mb=8000,
            temperature=0.1, think=None, runner_commit=None, driver_version="555.0",
            output=raw_output,
            expected_verdict=expected_verdict,
            evidence_ok=ev_val,
        )

    rows = db.execute(
        "SELECT task_id, passed, evidence_ok FROM run_logs WHERE role_id=? ORDER BY id",
        (role_id,),
    ).fetchall()

    print(f"  {'task_id':14} {'passed':>6}  {'evidence_ok':>12}")
    for row in rows:
        ev_str = str(row["evidence_ok"]) if row["evidence_ok"] is not None else "NULL"
        print(f"  {row['task_id']:14} {row['passed']:>6}  {ev_str:>12}")

    assert len(rows) == 3, f"FAIL: expected 3 rows, got {len(rows)}"

    by_id = {r["task_id"]: r for r in rows}
    ref = by_id["reference"]
    vague = by_id["vague"]
    wrong = by_id["wrong_verdict"]

    assert bool(ref["passed"]) is True,   "FAIL reference: should pass (verdict_ok)"
    assert ref["evidence_ok"] == 1,       "FAIL reference: evidence_ok should be 1"
    assert bool(vague["passed"]) is True, "FAIL vague: should pass (verdict_ok)"
    assert vague["evidence_ok"] == 0,     "FAIL vague: evidence_ok should be 0"
    assert bool(wrong["passed"]) is False,"FAIL wrong_verdict: should fail"
    # evidence_ok is computed for all fail tasks regardless of verdict_ok.
    # Model returned "pass" so the evidence terms are not in the response -> 0.
    assert wrong["evidence_ok"] == 0,     "FAIL wrong_verdict: evidence_ok should be 0 (no evidence in pass-response)"

    print()
    print("  OK reference: passed=1, evidence_ok=1")
    print("  OK vague: passed=1, evidence_ok=0")
    print("  OK wrong_verdict: passed=0, evidence_ok=0 (evidence absent from pass-response)")
    db.close()


# -- test 9: evidence_ok migration -- old rows get NULL, new rows get value ----

def test_evidence_ok_migration():
    """evidence_ok column is added by migration; old rows have NULL, new rows store it.

    Uses a fresh in-memory-style db to simulate the pre-migration state by
    writing a row before the column existed (impossible directly, so we verify
    that rows inserted without evidence_ok have NULL, while rows inserted with
    evidence_ok store the correct value).
    """
    print()
    print(SEP)
    print("TEST 9: evidence_ok migration -- old rows NULL, new rows store value")
    print()

    db = make_db()
    hw = insert_hw(db)

    # Insert without evidence_ok (simulates pre-migration row)
    store.save_run(
        db, hw,
        role_id="mig_test", role_file_hash="hash_mig",
        model="old_model:7b", model_digest="abc",
        task_id="old_task", run=0,
        passed=True, failure_type="pass", check_detail="old",
        tps=20.0, load_ms=50.0, timed_out=False, vram_used_mb=8000,
        temperature=0.2, think=None, runner_commit=None, driver_version="555.0",
        output="ok",
        # evidence_ok not passed -- defaults to None
    )

    # Insert with evidence_ok=1
    store.save_run(
        db, hw,
        role_id="mig_test", role_file_hash="hash_mig",
        model="new_model:7b", model_digest="def",
        task_id="new_task", run=0,
        passed=True, failure_type="pass", check_detail="new",
        tps=20.0, load_ms=50.0, timed_out=False, vram_used_mb=8000,
        temperature=0.1, think=None, runner_commit=None, driver_version="555.0",
        output="ok",
        evidence_ok=1,
    )

    # Insert with evidence_ok=0
    store.save_run(
        db, hw,
        role_id="mig_test", role_file_hash="hash_mig",
        model="new_model:7b", model_digest="def",
        task_id="new_task_ev0", run=0,
        passed=True, failure_type="pass", check_detail="new_ev0",
        tps=20.0, load_ms=50.0, timed_out=False, vram_used_mb=8000,
        temperature=0.1, think=None, runner_commit=None, driver_version="555.0",
        output="ok",
        evidence_ok=0,
    )

    rows = db.execute(
        "SELECT model, task_id, evidence_ok FROM run_logs WHERE role_id='mig_test' ORDER BY id"
    ).fetchall()

    print(f"  {'model':20} {'task_id':16} {'evidence_ok':>12}")
    for row in rows:
        ev_str = str(row["evidence_ok"]) if row["evidence_ok"] is not None else "NULL"
        print(f"  {row['model']:20} {row['task_id']:16} {ev_str:>12}")

    by_task = {r["task_id"]: r for r in rows}
    old = by_task["old_task"]
    new_1 = by_task["new_task"]
    new_0 = by_task["new_task_ev0"]

    assert old["evidence_ok"] is None, f"FAIL: old_task evidence_ok should be NULL, got {old['evidence_ok']}"
    assert new_1["evidence_ok"] == 1,  f"FAIL: new_task evidence_ok should be 1, got {new_1['evidence_ok']}"
    assert new_0["evidence_ok"] == 0,  f"FAIL: new_task_ev0 evidence_ok should be 0, got {new_0['evidence_ok']}"

    print()
    print("  OK old_task evidence_ok=NULL (no value passed)")
    print("  OK new_task evidence_ok=1")
    print("  OK new_task_ev0 evidence_ok=0")
    db.close()


def test_logged_at_is_utc_and_old_rows_untouched():
    """New rows get UTC logged_at even in a database whose stored default is the old datetime('now','utc');
    rows already in the database keep their logged_at."""
    import sqlite3
    import tempfile
    from datetime import datetime, timezone
    print()
    print(SEP)
    print("TEST 10: logged_at -- new rows UTC (old-default DB too), old rows untouched")
    path = Path(tempfile.mkdtemp()) / "old.db"
    raw = sqlite3.connect(str(path))
    raw.execute("""CREATE TABLE run_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        logged_at TEXT NOT NULL DEFAULT (datetime('now','utc')),
        role_id TEXT NOT NULL, role_file_hash TEXT, model TEXT NOT NULL, task_id TEXT NOT NULL, run INTEGER NOT NULL,
        passed INTEGER NOT NULL, tps REAL, load_ms REAL, timed_out INTEGER NOT NULL DEFAULT 0,
        hw_profile_id INTEGER, output TEXT)""")
    raw.execute("INSERT INTO run_logs (logged_at, role_id, model, task_id, run, passed) "
                "VALUES ('2026-11-01 05:00:00', 'old', 'm', 't', 0, 1)")
    raw.commit()
    raw.close()
    db = store.open_db(path)
    hw = insert_hw(db)
    store.save_run(
        db, hw, role_id="new", role_file_hash=None, model="m", model_digest=None, task_id="t", run=0,
        passed=True, failure_type="pass", check_detail=None, tps=1.0, load_ms=1.0, timed_out=False,
        vram_used_mb=None, temperature=0.2, think=None, runner_commit=None, driver_version=None, output="",
    )
    old, new = [r["logged_at"] for r in db.execute("SELECT logged_at FROM run_logs ORDER BY id")]
    db.close()
    lag = abs((datetime.now(timezone.utc).replace(tzinfo=None) - datetime.strptime(new, "%Y-%m-%d %H:%M:%S")).total_seconds())
    print(f"  old row: {old}   new row: {new}   |new - utc now| = {lag:.0f} s")
    assert old == "2026-11-01 05:00:00", f"FAIL: old row changed to {old}"
    assert lag < 120, f"FAIL: new row logged_at {new} is {lag:.0f} s from UTC now"
    mem = make_db()
    default = [r[4] for r in mem.execute("PRAGMA table_info(run_logs)") if r[1] == "logged_at"][0]
    mem.close()
    assert default == "datetime('now')", f"FAIL: new databases get default {default}"
    print("  OK new row within 120 s of UTC now; old row unchanged; new databases default to datetime('now')")


# -- main ---------------------------------------------------------------------

if __name__ == "__main__":
    tests = [
        test_ci_granularity,
        test_ties_advanced,
        test_min_pass_rate,
        test_critic_stubs,
        test_columns,
        test_hash_isolation,
        test_stretch_and_run_id,
        test_critic_check_v2,
        test_evidence_ok_migration,
        test_logged_at_is_utc_and_old_rows_untouched,
    ]
    passed = 0
    failed = 0
    for t in tests:
        try:
            t()
            passed += 1
        except AssertionError as e:
            print(f"\n  FAIL {e}")
            failed += 1
        except Exception as e:
            import traceback
            print(f"\n  FAIL UNEXPECTED: {e}")
            traceback.print_exc()
            failed += 1

    print()
    print(SEP)
    print(f"Results: {passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
