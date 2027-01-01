"""tests/test_recommend.py — synthetic-DB tests for recommend.py.

No model calls, no Ollama needed.
Run: python3 tests/test_recommend.py
"""
import contextlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml

import recommend
from store import open_db
from recommend import (
    build_report,
    compute_tied_group,
    score_models,
    select_pick,
    model_family,
    wilson_ci,
)


# ── Synthetic DB helpers ───────────────────────────────────────────────────────

def make_db():
    return open_db(Path(":memory:"))


def insert_hw(db, vram_mb: int = 16000) -> int:
    cur = db.execute(
        """INSERT INTO hardware_profiles (collected_at, gpu_name, vram_mb, ram_gb, ollama_version)
           VALUES (?,?,?,?,?)""",
        ("2026-01-01T00:00:00Z", "Test GPU", vram_mb, 32.0, "0.0.0"),
    )
    db.commit()
    return cur.lastrowid


def insert_row(
    db,
    *,
    run_id: str,
    role_id: str,
    model: str,
    task_id: str,
    run: int,
    passed: int,
    expected_verdict: str = "",
    runner_commit: str = "abc1234",
    tps: float = 50.0,
    vram_gpu_mb: int = 5000,
    num_ctx: int = 8192,
    hw_id: int = 1,
    is_stub: int = 0,
    think=None,
) -> None:
    db.execute(
        """INSERT INTO run_logs (
               run_id, role_id, model, task_id, run,
               passed, failure_type, check_detail,
               tps, load_ms, timed_out,
               runner_commit, hw_profile_id,
               expected_verdict, is_stub,
               vram_gpu_mb, num_ctx, output, think
           ) VALUES (?,?,?,?,?, ?,?,?, ?,?,?, ?,?, ?,?, ?,?,?,?)""",
        (
            run_id, role_id, model, task_id, run,
            passed, None, None,
            tps, 100.0, 0,
            runner_commit, hw_id,
            expected_verdict, is_stub,
            vram_gpu_mb, num_ctx, "", think,
        ),
    )
    db.commit()


def make_registry(roles: dict) -> Path:
    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".yaml", delete=False, encoding="utf-8"
    )
    yaml.dump({"roles": roles}, tmp)
    tmp.flush()
    return Path(tmp.name)


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestWilsonCI(unittest.TestCase):
    def test_perfect(self):
        lo, hi = wilson_ci(10, 10)
        self.assertGreater(lo, 0.6)
        self.assertEqual(hi, 1.0)

    def test_zero(self):
        lo, hi = wilson_ci(0, 0)
        self.assertEqual(lo, 0.0)
        self.assertEqual(hi, 0.0)

    def test_half(self):
        lo, hi = wilson_ci(5, 10)
        self.assertLess(lo, 0.5)
        self.assertGreater(hi, 0.5)


class TestModelFamily(unittest.TestCase):
    def test_qwen_coder(self):
        self.assertEqual(model_family("qwen2.5-coder:7b"), "qwen")

    def test_gemma(self):
        self.assertEqual(model_family("gemma4:e4b"), "gemma")

    def test_granite(self):
        self.assertEqual(model_family("granite4.1:8b"), "granite")

    def test_deepseek(self):
        self.assertEqual(model_family("deepseek-r1:8b"), "deepseek-r")


class TestScoreModels(unittest.TestCase):
    def setUp(self):
        self.db = make_db()
        self.hw_id = insert_hw(self.db)

    def _fill(self, run_id, model, task_pass: dict, **kw):
        for task_id, passed in task_pass.items():
            for r in range(3):
                insert_row(
                    self.db, run_id=run_id, role_id="testrole", model=model,
                    task_id=task_id, run=r, passed=int(passed), hw_id=self.hw_id, **kw,
                )

    def test_basic_majority(self):
        # 2/3 passes -> majority pass
        for r in range(3):
            insert_row(
                self.db, run_id="run1", role_id="testrole", model="modelA",
                task_id="task1", run=r, passed=(1 if r < 2 else 0), hw_id=self.hw_id,
            )
        results = score_models(self.db, ["run1"], is_critic=False, n_tasks_expected=1)
        self.assertEqual(results[0]["k_tasks"], 1)

    def test_minority_fails(self):
        for r in range(3):
            insert_row(
                self.db, run_id="run1", role_id="testrole", model="modelA",
                task_id="task1", run=r, passed=(1 if r == 0 else 0), hw_id=self.hw_id,
            )
        results = score_models(self.db, ["run1"], is_critic=False, n_tasks_expected=1)
        self.assertEqual(results[0]["k_tasks"], 0)

    def test_no_pool_across_unregistered_runs(self):
        self._fill("reg_run", "modelA", {"t1": True, "t2": True})
        self._fill("unreg_run", "modelA", {"t3": False, "t4": False})
        results = score_models(self.db, ["reg_run"], is_critic=False, n_tasks_expected=2)
        self.assertEqual(results[0]["n_tasks"], 2)
        self.assertEqual(results[0]["k_tasks"], 2)

    def test_dirty_flag(self):
        self._fill("run1", "modelA", {"t1": True}, runner_commit="abc123-dirty")
        results = score_models(self.db, ["run1"], is_critic=False, n_tasks_expected=1)
        self.assertTrue(results[0]["dirty"])

    def test_clean_no_dirty_flag(self):
        self._fill("run1", "modelA", {"t1": True}, runner_commit="abc123")
        results = score_models(self.db, ["run1"], is_critic=False, n_tasks_expected=1)
        self.assertFalse(results[0]["dirty"])

    def test_partial_flag(self):
        self._fill("run1", "modelA", {"t1": True, "t2": True})
        results = score_models(self.db, ["run1"], is_critic=False, n_tasks_expected=5)
        self.assertTrue(results[0]["partial"])

    def test_task_pass_set(self):
        """score_models returns task_pass_set for n- computation."""
        self._fill("run1", "modelA", {"t1": True, "t2": True, "t3": False})
        results = score_models(self.db, ["run1"], is_critic=False, n_tasks_expected=3)
        self.assertEqual(results[0]["task_pass_set"], frozenset({"t1", "t2"}))

    def test_critic_youden_j(self):
        for r in range(3):
            insert_row(self.db, run_id="run1", role_id="r", model="m",
                       task_id="fail_caught", run=r, passed=1,
                       expected_verdict="fail", hw_id=self.hw_id)
            insert_row(self.db, run_id="run1", role_id="r", model="m",
                       task_id="fail_missed", run=r, passed=0,
                       expected_verdict="fail", hw_id=self.hw_id)
            insert_row(self.db, run_id="run1", role_id="r", model="m",
                       task_id="pass_ok1", run=r, passed=1,
                       expected_verdict="pass", hw_id=self.hw_id)
            insert_row(self.db, run_id="run1", role_id="r", model="m",
                       task_id="pass_ok2", run=r, passed=1,
                       expected_verdict="pass", hw_id=self.hw_id)
        results = score_models(self.db, ["run1"], is_critic=True, n_tasks_expected=4)
        r = results[0]
        self.assertAlmostEqual(r["tpr"], 0.5)
        self.assertAlmostEqual(r["tnr"], 1.0)
        self.assertAlmostEqual(r["j"], 0.5)


class TestComputeTiedGroup(unittest.TestCase):
    def _make_result(self, model, task_pass_set, n_tasks=27, partial=False, vram=5000, tps=50.0):
        return {
            "model": model,
            "n_tasks": n_tasks,
            "k_tasks": len(task_pass_set),
            "task_pass_set": frozenset(task_pass_set),
            "partial": partial,
            "vram_gpu_mb": vram,
            "model_total_mb": None,
            "avg_tps": tps,
            "n_minus": None,
            "tied": False,
            "rate": len(task_pass_set) / n_tasks,
            "ci_lo": 0.0,
            "ci_hi": 1.0,
        }

    def _base_tasks(self, n=27):
        return {f"t{i}" for i in range(n)}

    def test_margin_coder_27_tasks(self):
        """N=27 -> margin = round(0.06*27) = round(1.62) = 2."""
        all_tasks = self._base_tasks(27)
        best = self._make_result("best", all_tasks)
        # n- = 1 -> tied
        t1 = self._make_result("tied1", all_tasks - {"t0"})
        # n- = 2 -> tied (at boundary)
        t2 = self._make_result("tied2", all_tasks - {"t0", "t1"})
        # n- = 3 -> NOT tied (above margin)
        t3 = self._make_result("not_tied", all_tasks - {"t0", "t1", "t2"})

        results = [best, t1, t2, t3]
        tied, margin = compute_tied_group(results)

        self.assertEqual(margin, 2)
        tied_names = {r["model"] for r in tied}
        self.assertIn("best", tied_names)
        self.assertIn("tied1", tied_names)
        self.assertIn("tied2", tied_names)
        self.assertNotIn("not_tied", tied_names)

    def test_n_minus_values_set_correctly(self):
        all_tasks = self._base_tasks(27)
        best = self._make_result("best", all_tasks)
        candidate = self._make_result("cand", all_tasks - {"t0", "t1", "t2"})
        results = [best, candidate]
        compute_tied_group(results)
        self.assertEqual(best["n_minus"], 0)
        self.assertEqual(candidate["n_minus"], 3)

    def test_partial_excluded(self):
        all_tasks = self._base_tasks(27)
        best = self._make_result("best", all_tasks)
        # partial model with n- = 1 should NOT be in tied group
        part = self._make_result("partial_model", all_tasks - {"t0"}, partial=True)
        results = [best, part]
        tied, _ = compute_tied_group(results)
        tied_names = {r["model"] for r in tied}
        self.assertNotIn("partial_model", tied_names)
        self.assertIsNone(part["n_minus"])  # not computed for partial models

    def test_coder_scenario_reproduces_notes(self):
        """N=27, margin=2: gemma (n-=4) excluded, qwen2.5-coder (n-=1) and granite (n-=2) tied."""
        all_tasks = self._base_tasks(27)
        best = self._make_result("qwen3.5:9b", all_tasks)
        qwen_coder = self._make_result("qwen2.5-coder:7b", all_tasks - {"t0"})          # n-=1
        granite = self._make_result("granite4.1:8b", all_tasks - {"t0", "t1"})         # n-=2
        gemma = self._make_result("gemma4:e4b", all_tasks - {"t0", "t1", "t2", "t3"}) # n-=4

        results = [best, qwen_coder, granite, gemma]
        tied, margin = compute_tied_group(results)
        self.assertEqual(margin, 2)
        tied_names = {r["model"] for r in tied}
        self.assertIn("qwen3.5:9b", tied_names)
        self.assertIn("qwen2.5-coder:7b", tied_names)
        self.assertIn("granite4.1:8b", tied_names)
        self.assertNotIn("gemma4:e4b", tied_names)
        # VRAM-first pick: qwen2.5-coder:7b (5000) == granite (5000) tie on VRAM here,
        # but in real data qwen2.5-coder:7b has lower VRAM
        self.assertEqual(gemma["n_minus"], 4)

    def test_empty_results(self):
        tied, margin = compute_tied_group([])
        self.assertEqual(tied, [])
        self.assertEqual(margin, 0)

    def test_all_partial_returns_empty(self):
        all_tasks = self._base_tasks(10)
        results = [
            self._make_result("modelA", all_tasks, partial=True),
            self._make_result("modelB", all_tasks - {"t0"}, partial=True),
        ]
        tied, margin = compute_tied_group(results)
        self.assertEqual(tied, [])


class TestSelectPick(unittest.TestCase):
    def _r(self, model, avg_tps=50.0, vram_gpu_mb=5000, think=None):
        return {"model": model, "think": think, "avg_tps": avg_tps, "vram_gpu_mb": vram_gpu_mb, "model_total_mb": None}

    def test_vram_first_picks_cheapest(self):
        tied = [self._r("expensive", vram_gpu_mb=8000), self._r("cheap", vram_gpu_mb=4000)]
        self.assertEqual(select_pick(tied, "vram_first")["model"], "cheap")

    def test_tps_first_picks_fastest(self):
        tied = [self._r("slow", avg_tps=30.0), self._r("fast", avg_tps=80.0)]
        self.assertEqual(select_pick(tied, "tps_first")["model"], "fast")

    def test_vram_tiebreak_by_tps(self):
        tied = [
            self._r("a", avg_tps=30.0, vram_gpu_mb=5000),
            self._r("b", avg_tps=70.0, vram_gpu_mb=5000),  # same VRAM, faster
        ]
        self.assertEqual(select_pick(tied, "vram_first")["model"], "b")

    def test_empty_returns_none(self):
        self.assertIsNone(select_pick([], "vram_first"))


class TestBuildReport(unittest.TestCase):
    def setUp(self):
        self._db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._db_path = Path(self._db_file.name)
        db = open_db(self._db_path)
        self._hw_id = insert_hw(db, vram_mb=16000)
        db.close()

    def _db(self):
        return open_db(self._db_path)

    def _fill3(self, db, run_id, role_id, model, tasks_pass: dict, ev_map: dict = None,
               runner_commit="abc1234", vram_gpu_mb=5000):
        for task_id, passed in tasks_pass.items():
            ev = (ev_map or {}).get(task_id, "")
            for r in range(3):
                insert_row(db, run_id=run_id, role_id=role_id, model=model,
                           task_id=task_id, run=r, passed=int(passed),
                           expected_verdict=ev, runner_commit=runner_commit,
                           vram_gpu_mb=vram_gpu_mb, hw_id=self._hw_id)

    def test_no_pick_status_honoured(self):
        """NO_PICK registry status skips scoring and reports NO PICK."""
        db = self._db()
        self._fill3(db, "run1", "r", "modelA", {"t1": True, "t2": True})
        db.close()
        reg = make_registry({"myrole": {
            "run_ids": ["run1"], "status": "NO_PICK", "cost_rule": "vram_first",
            "is_critic": False, "floor": 0.0, "n_tasks_expected": 2, "notes": "",
        }})
        lines, out, ec = build_report(reg, self._db_path)
        self.assertIn("NO PICK", "\n".join(lines))
        self.assertIsNone(out["roles"]["myrole"]["pick"])
        self.assertEqual(ec, 0)

    def test_no_pick_best_candidate_shown(self):
        """NO_PICK with best_candidate_seen prints informational line, not a pick."""
        db = self._db()
        self._fill3(db, "run1", "r", "modelA", {"t1": True})
        db.close()
        reg = make_registry({"myrole": {
            "run_ids": ["run1"], "status": "NO_PICK", "cost_rule": "tps_first",
            "is_critic": True, "floor": 0.35, "n_tasks_expected": 2,
            "notes": "DISCONFIRMED.",
            "best_candidate_seen": "gemma4:e4b J=0.650 on 40-task set; NOT confirmed on reserve",
        }})
        lines, out, ec = build_report(reg, self._db_path)
        joined = "\n".join(lines)
        self.assertIn("NO PICK", joined)
        self.assertIn("informational only, NOT a pick", joined)
        self.assertIn("gemma4:e4b", joined)
        self.assertIsNone(out["roles"]["myrole"]["pick"])
        self.assertEqual(ec, 0)

    def test_no_pick_no_best_candidate_field(self):
        """NO_PICK without best_candidate_seen omits the informational line."""
        db = self._db()
        self._fill3(db, "run1", "r", "modelA", {"t1": True})
        db.close()
        reg = make_registry({"myrole": {
            "run_ids": ["run1"], "status": "NO_PICK", "cost_rule": "tps_first",
            "is_critic": True, "floor": 0.35, "n_tasks_expected": 2, "notes": "",
        }})
        lines, out, ec = build_report(reg, self._db_path)
        self.assertNotIn("informational only", "\n".join(lines))
        self.assertIsNone(out["roles"]["myrole"]["pick"])
        self.assertEqual(ec, 0)

    def test_dirty_run_flagged_in_output(self):
        db = self._db()
        self._fill3(db, "run1", "r", "modelA", {"t1": True, "t2": True},
                    runner_commit="abc1234-dirty")
        db.close()
        reg = make_registry({"myrole": {
            "run_ids": ["run1"], "status": "FINAL", "cost_rule": "vram_first",
            "is_critic": False, "floor": 0.0, "n_tasks_expected": 2, "notes": "",
        }})
        lines, _, _ = build_report(reg, self._db_path)
        self.assertTrue(any("DIRTY" in l for l in lines))

    def test_unregistered_run_not_pooled(self):
        db = self._db()
        self._fill3(db, "reg_run", "r", "modelA", {"t1": True, "t2": True})
        for i in range(10):
            self._fill3(db, "unreg_run", "r", "modelA", {f"extra{i}": True})
        db.close()
        reg = make_registry({"myrole": {
            "run_ids": ["reg_run"], "status": "FINAL", "cost_rule": "vram_first",
            "is_critic": False, "floor": 0.0, "n_tasks_expected": 2, "notes": "",
        }})
        _, out, _ = build_report(reg, self._db_path)
        result = next(r for r in out["roles"]["myrole"]["results"] if r["model"] == "modelA")
        self.assertEqual(result["n_tasks"], 2)

    def test_declared_pick_matches_computed_ok(self):
        """declared_pick that matches computed pick passes without error."""
        db = self._db()
        # Two models, 10 tasks each. bestModel passes all 10; cheapModel passes 9 (n-=1).
        # N=10, margin=round(0.06*10)=1 -> cheapModel is tied.
        # VRAM-first: cheapModel (3000) < bestModel (8000) -> computed pick = cheapModel.
        all_t = {f"t{i}": True for i in range(10)}
        self._fill3(db, "run1", "r", "bestModel", all_t, vram_gpu_mb=8000)
        cheap_t = {**all_t, "t0": False}
        self._fill3(db, "run1", "r", "cheapModel", cheap_t, vram_gpu_mb=3000)
        db.close()
        reg = make_registry({"myrole": {
            "run_ids": ["run1"], "status": "FINAL", "cost_rule": "vram_first",
            "is_critic": False, "floor": 0.0, "n_tasks_expected": 10, "notes": "",
            "declared_pick": "cheapModel",
        }})
        lines, out, ec = build_report(reg, self._db_path)
        self.assertEqual(ec, 0)
        self.assertEqual(out["roles"]["myrole"]["pick"], "cheapModel")

    def test_declared_pick_outside_tied_group_exits_nonzero(self):
        """declared_pick not in tied group -> exit code 1 and error message."""
        db = self._db()
        all_t = {f"t{i}": True for i in range(10)}
        self._fill3(db, "run1", "r", "bestModel", all_t, vram_gpu_mb=8000)
        # poorModel fails 5 tasks (n-=5 > margin=1 for N=10)
        poor_t = {f"t{i}": (i >= 5) for i in range(10)}
        self._fill3(db, "run1", "r", "poorModel", poor_t, vram_gpu_mb=3000)
        db.close()
        reg = make_registry({"myrole": {
            "run_ids": ["run1"], "status": "FINAL", "cost_rule": "vram_first",
            "is_critic": False, "floor": 0.0, "n_tasks_expected": 10, "notes": "",
            "declared_pick": "poorModel",  # NOT in tied group
        }})
        lines, out, ec = build_report(reg, self._db_path)
        self.assertEqual(ec, 1)
        self.assertIn("ERROR", "\n".join(lines))

    def test_combination_fit_check(self):
        db = self._db()
        self._fill3(db, "run_c", "coder", "modelA", {"t1": True, "t2": True}, vram_gpu_mb=5000)
        self._fill3(db, "run_p", "planner", "modelB", {"t1": True, "t2": True}, vram_gpu_mb=6000)
        db.close()
        reg = make_registry({
            "coder": {"run_ids": ["run_c"], "status": "FINAL", "cost_rule": "vram_first",
                      "is_critic": False, "floor": 0.0, "n_tasks_expected": 2, "notes": ""},
            "planner": {"run_ids": ["run_p"], "status": "FINAL", "cost_rule": "tps_first",
                        "is_critic": False, "floor": 0.0, "n_tasks_expected": 2, "notes": ""},
        })
        _, out, _ = build_report(reg, self._db_path, headroom_mb=1500)
        fit = out["combination_fit"]
        self.assertEqual(fit["available_mb"], 14500)
        self.assertEqual(fit["default_total_mb"], 11000)

    def test_combination_fit_shared_model_counted_once(self):
        db = self._db()
        self._fill3(db, "run_c", "coder", "sharedModel", {"t1": True}, vram_gpu_mb=5000)
        self._fill3(db, "run_p", "planner", "sharedModel", {"t1": True}, vram_gpu_mb=5000)
        db.close()
        reg = make_registry({
            "coder": {"run_ids": ["run_c"], "status": "FINAL", "cost_rule": "vram_first",
                      "is_critic": False, "floor": 0.0, "n_tasks_expected": 1, "notes": ""},
            "planner": {"run_ids": ["run_p"], "status": "FINAL", "cost_rule": "tps_first",
                        "is_critic": False, "floor": 0.0, "n_tasks_expected": 1, "notes": ""},
        })
        _, out, _ = build_report(reg, self._db_path, headroom_mb=1500)
        self.assertEqual(out["combination_fit"]["default_total_mb"], 5000)

    def test_critic_j_floor_no_pick(self):
        """Critic role with J floor: no pick if no model meets floor."""
        db = self._db()
        for r in range(3):
            for task_id, ev, passed in [
                ("f1", "fail", 1), ("f2", "fail", 0),
                ("p1", "pass", 1), ("p2", "pass", 0),
            ]:
                insert_row(db, run_id="run1", role_id="cr", model="m",
                           task_id=task_id, run=r, passed=passed,
                           expected_verdict=ev, hw_id=self._hw_id)
        db.close()
        reg = make_registry({"critic": {
            "run_ids": ["run1"], "status": "FINAL", "cost_rule": "tps_first",
            "is_critic": True, "floor": 0.35, "n_tasks_expected": 4, "notes": "",
        }})
        lines, out, ec = build_report(reg, self._db_path)
        self.assertIn("NO PICK", "\n".join(lines))
        self.assertIsNone(out["roles"]["critic"]["pick"])
        self.assertEqual(ec, 0)

    def test_n_minus_rule_excludes_weak_model(self):
        """Model with n- > margin is not in tied group, so not picked even if cheapest."""
        db = self._db()
        # N=10, margin=round(0.06*10)=1
        # bestModel passes 10/10; weakModel passes only 5/10 (n-=5 > 1)
        # weakModel has lower VRAM but should NOT be picked
        all_t = {f"t{i}": True for i in range(10)}
        self._fill3(db, "run1", "r", "bestModel", all_t, vram_gpu_mb=8000)
        weak_t = {f"t{i}": (i >= 5) for i in range(10)}
        self._fill3(db, "run1", "r", "weakModel", weak_t, vram_gpu_mb=2000)
        db.close()
        reg = make_registry({"myrole": {
            "run_ids": ["run1"], "status": "FINAL", "cost_rule": "vram_first",
            "is_critic": False, "floor": 0.0, "n_tasks_expected": 10, "notes": "",
        }})
        _, out, ec = build_report(reg, self._db_path)
        self.assertEqual(out["roles"]["myrole"]["pick"], "bestModel")

    def test_ceiling_warning_when_best_passes_90_percent(self):
        """Best 9/10 (90%): the report and JSON say the tier cannot separate the models."""
        db = self._db()
        self._fill3(db, "run1", "r", "bestModel", {f"t{i}": i < 9 for i in range(10)})
        self._fill3(db, "run1", "r", "otherModel", {f"t{i}": i < 8 for i in range(10)})
        db.close()
        reg = make_registry({"myrole": {
            "run_ids": ["run1"], "status": "FINAL", "cost_rule": "vram_first",
            "is_critic": False, "floor": 0.0, "n_tasks_expected": 10, "notes": "",
        }})
        lines, out, _ = build_report(reg, self._db_path)
        self.assertTrue(out["roles"]["myrole"]["ceiling"])
        self.assertIn("[CEILING] best model passes 9/10 (>= 90%)", "\n".join(lines))

    def test_no_ceiling_warning_below_90_percent(self):
        """Best 10/12 (83%, the coder_hard_v2 case): no warning."""
        db = self._db()
        self._fill3(db, "run1", "r", "bestModel", {f"t{i}": i < 10 for i in range(12)})
        db.close()
        reg = make_registry({"myrole": {
            "run_ids": ["run1"], "status": "FINAL", "cost_rule": "vram_first",
            "is_critic": False, "floor": 0.0, "n_tasks_expected": 12, "notes": "",
        }})
        lines, out, _ = build_report(reg, self._db_path)
        self.assertFalse(out["roles"]["myrole"]["ceiling"])
        self.assertNotIn("[CEILING]", "\n".join(lines))

    def test_pick_caveat_is_in_machine_readable_output(self):
        """pick_caveat reaches the JSON output, so a consumer can refuse an unvalidated pick."""
        db = self._db()
        self._fill3(db, "run1", "r", "modelA", {"t1": True, "t2": True})
        db.close()
        base = {"run_ids": ["run1"], "cost_rule": "vram_first", "is_critic": False, "floor": 0.0,
                "n_tasks_expected": 2, "notes": ""}
        reg = make_registry({
            "flagged": {**base, "status": "PROVISIONAL", "pick_caveat": "unvalidated (audit failed)"},
            "plain": {**base, "status": "FINAL"},
        })
        lines, out, ec = build_report(reg, self._db_path)
        self.assertEqual(out["roles"]["flagged"]["pick"], "modelA")
        self.assertEqual(out["roles"]["flagged"]["caveat"], "unvalidated (audit failed)")
        self.assertIsNone(out["roles"]["plain"]["caveat"])
        self.assertIn("unvalidated (audit failed)", "\n".join(lines))

    def test_rows_from_different_sandboxes_are_refused(self):
        """A role whose rows carry two sandbox labels gets no pick (ERROR, exit 1); one label is fine."""
        db = self._db()
        self._fill3(db, "run1", "r", "modelA", {"t1": True, "t2": True})
        self._fill3(db, "run2", "r", "modelA", {"t3": True, "t4": True})
        db.execute("UPDATE run_logs SET sandbox = 'docker:07d4824036af' WHERE run_id = 'run1'")
        db.execute("UPDATE run_logs SET sandbox = 'windows-appcontainer:py3.11.9' WHERE run_id = 'run2'")
        db.commit()
        db.close()
        base = {"cost_rule": "vram_first", "is_critic": False, "floor": 0.0, "n_tasks_expected": 2,
                "notes": "", "status": "FINAL"}
        reg = make_registry({"mixed": {**base, "run_ids": ["run1", "run2"]}, "single": {**base, "run_ids": ["run2"]}})
        lines, out, ec = build_report(reg, self._db_path)
        self.assertEqual(ec, 1)
        self.assertEqual(out["roles"]["mixed"]["status"], "ERROR")
        self.assertIn("different sandboxes", out["roles"]["mixed"]["error"])
        self.assertIn("docker:07d4824036af", "\n".join(lines))
        self.assertEqual(out["roles"]["single"]["pick"], "modelA")

    def test_rows_from_different_extractors_are_refused(self):
        """Same sandbox, but runner.extract_code rows (NULL extractor) pooled with pipeline.extract_code rows: ERROR."""
        db = self._db()
        self._fill3(db, "old", "r", "modelA", {"t1": True, "t2": True})
        self._fill3(db, "new", "r", "modelA", {"t3": True, "t4": True})
        self._fill3(db, "new2", "r", "modelA", {"t5": True, "t6": True})
        db.execute("UPDATE run_logs SET sandbox = 'windows-appcontainer:py3.11.9'")
        db.execute("UPDATE run_logs SET extractor = 'pipeline.extract_code@683a0e5' WHERE run_id IN ('new', 'new2')")
        db.commit()
        db.close()
        base = {"cost_rule": "vram_first", "is_critic": False, "floor": 0.0, "n_tasks_expected": 2,
                "notes": "", "status": "FINAL"}
        reg = make_registry({"mixed": {**base, "run_ids": ["old", "new"]}, "same": {**base, "run_ids": ["new", "new2"]},
                             "legacy": {**base, "run_ids": ["old"]}})
        lines, out, ec = build_report(reg, self._db_path)
        self.assertEqual(ec, 1)
        self.assertEqual(out["roles"]["mixed"]["status"], "ERROR")
        self.assertIn("different code extractors", out["roles"]["mixed"]["error"])
        self.assertIn("runner.extract_code", out["roles"]["mixed"]["error"])
        self.assertEqual(out["roles"]["same"]["pick"], "modelA")
        self.assertEqual(out["roles"]["legacy"]["pick"], "modelA")

    def test_dropped_tasks_are_left_out_for_every_model_of_that_run_only(self):
        """coder_v3_dropped(run, task) removes that task's rows for all models of that run; other runs keep it."""
        import recommend
        import store
        db = self._db()
        self._fill3(db, "run1", "r", "modelA", {"t1": True, "t2": False})
        self._fill3(db, "run1", "r", "modelB", {"t1": True, "t2": True})
        self._fill3(db, "run2", "r", "modelA", {"t2": False})
        db.execute("CREATE TABLE IF NOT EXISTS coder_v3_dropped (run_id TEXT NOT NULL, task_id TEXT NOT NULL, "
                   "reason TEXT, at_utc TEXT NOT NULL, PRIMARY KEY (run_id, task_id))")
        store.save_dropped(db, "run1", "t2", "second ERROR")
        store.save_dropped(db, "run1", "t2", "repeat ignored")
        rows = recommend._fetch_rows(db, ["run1", "run2"])
        self.assertEqual({(r[0], r[1]) for r in rows}, {("modelA", "t1"), ("modelB", "t1"), ("modelA", "t2")})
        self.assertEqual(store.dropped_tasks(db, "run1"), {"t2"})
        self.assertEqual(db.execute("SELECT COUNT(*) FROM coder_v3_dropped").fetchone()[0], 1)
        db.execute("DROP TABLE coder_v3_dropped")
        self.assertEqual(len(recommend._fetch_rows(db, ["run1"])), 12, "no table: nothing excluded")
        self.assertEqual(store.dropped_tasks(db, "run1"), set())
        db.close()

    def test_validated_picks_and_fit_check_skip_provisional_and_caveated(self):
        """Only FINAL picks without a caveat are validated; fit_check reads its picks through the same rule."""
        from unittest.mock import patch
        import fit_check
        import recommend
        report = {"roles": {
            "coder": {"status": "FINAL", "pick": "m9b", "caveat": None},
            "coder2": {"status": "FINAL", "pick": "m9b", "caveat": None},
            "planner": {"status": "PROVISIONAL", "pick": "gemma", "caveat": None},
            "critic": {"status": "FINAL", "pick": "c1b", "caveat": "unvalidated (x)"},
            "none": {"status": "NO_PICK", "pick": None},
        }}
        self.assertEqual(recommend.validated_picks(report), {"coder": "m9b", "coder2": "m9b"})
        with patch.object(fit_check.recommend, "build_report", return_value=([], report, 0)) as br, \
                patch.object(fit_check, "REGISTRY_PATH", make_registry({})):
            self.assertEqual(fit_check._picks_from_registry(), ["m9b"])
        br.assert_called_once()

    def test_margin_15_tasks(self):
        """N=15 -> margin = round(0.06*15) = round(0.9) = 1."""
        all_tasks = {f"t{i}": True for i in range(15)}
        db = make_db()
        hw = insert_hw(db)
        # bestModel passes 15/15; tiedModel passes 14/15 (n-=1 <= 1)
        # out_model passes 13/15 (n-=2 > 1)
        for model, task_pass in [
            ("bestModel", {**all_tasks}),
            ("tiedModel", {**all_tasks, "t0": False}),
            ("outModel", {**all_tasks, "t0": False, "t1": False}),
        ]:
            for tid, p in task_pass.items():
                for r in range(3):
                    insert_row(db, run_id="run1", role_id="r", model=model,
                               task_id=tid, run=r, passed=int(p), hw_id=hw)

        results = [r for r in
                   score_models(db, ["run1"], is_critic=False, n_tasks_expected=15)]
        # Sort by k_tasks desc to put bestModel first
        results.sort(key=lambda r: r["k_tasks"], reverse=True)
        tied, margin = compute_tied_group(results)
        self.assertEqual(margin, 1)
        tied_names = {r["model"] for r in tied}
        self.assertIn("bestModel", tied_names)
        self.assertIn("tiedModel", tied_names)
        self.assertNotIn("outModel", tied_names)


class TestScoreModelsThinkSeparation(unittest.TestCase):
    """Verify that rows with different think values produce separate score entries."""

    def setUp(self):
        self.db = make_db()
        self.hw_id = insert_hw(self.db)

    def _ins(self, run_id, model, task_id, run, passed, think):
        insert_row(
            self.db, run_id=run_id, role_id="tr", model=model,
            task_id=task_id, run=run, passed=passed, hw_id=self.hw_id, think=think,
        )

    def test_think_off_and_on_produce_two_entries(self):
        """Same model, two run_ids with different think values → two separate entries."""
        # Run A think=0: task1=2/3 pass, task2=3/3 pass, task3=0/3 fail  → k=2
        # Run B think=1: task1=0/3 fail, task2=0/3 fail, task3=3/3 pass  → k=1
        for r in range(3):
            self._ins("runA", "modelX", "task1", r, 1 if r < 2 else 0, think=0)
            self._ins("runA", "modelX", "task2", r, 1,                   think=0)
            self._ins("runA", "modelX", "task3", r, 0,                   think=0)
            self._ins("runB", "modelX", "task1", r, 0,                   think=1)
            self._ins("runB", "modelX", "task2", r, 0,                   think=1)
            self._ins("runB", "modelX", "task3", r, 1,                   think=1)

        results = score_models(self.db, ["runA", "runB"], is_critic=False, n_tasks_expected=3)

        self.assertEqual(len(results), 2, f"Expected 2 entries, got {len(results)}: {results}")

        think_off = next((r for r in results if r["think"] == 0), None)
        think_on  = next((r for r in results if r["think"] == 1), None)

        self.assertIsNotNone(think_off, "No think=0 entry found")
        self.assertIsNotNone(think_on,  "No think=1 entry found")

        # think-off: task1=2/3 PASS, task2=3/3 PASS, task3=0/3 FAIL → k=2
        self.assertEqual(think_off["k_tasks"], 2)
        self.assertEqual(think_off["task_pass_set"], frozenset({"task1", "task2"}))

        # think-on: task1=0/3 FAIL, task2=0/3 FAIL, task3=3/3 PASS → k=1
        self.assertEqual(think_on["k_tasks"], 1)
        self.assertEqual(think_on["task_pass_set"], frozenset({"task3"}))

    def test_pooled_would_give_wrong_result(self):
        """Confirm that the old pooling behavior (ignoring think) would change task_pass_set."""
        # Same rows as above. If pooled: task1=2/6 FAIL, task2=3/6 PASS (tie), task3=3/6 PASS → k=2
        # but the tasks that pass would be {task2,task3} not {task1,task2}
        for r in range(3):
            self._ins("runA", "modelY", "task1", r, 1 if r < 2 else 0, think=0)
            self._ins("runA", "modelY", "task2", r, 1,                   think=0)
            self._ins("runA", "modelY", "task3", r, 0,                   think=0)
            self._ins("runB", "modelY", "task1", r, 0,                   think=1)
            self._ins("runB", "modelY", "task2", r, 0,                   think=1)
            self._ins("runB", "modelY", "task3", r, 1,                   think=1)

        results = score_models(self.db, ["runA", "runB"], is_critic=False, n_tasks_expected=3)

        # With fix: 2 separate entries
        self.assertEqual(len(results), 2)

        think_off = next(r for r in results if r["think"] == 0)
        # think-off task_pass_set must be {task1, task2}, NOT the pooled {task2, task3}
        self.assertEqual(think_off["task_pass_set"], frozenset({"task1", "task2"}))


REPO = Path(__file__).parent.parent
V3_RUN_ID = "20261123T220357Z_dd8968b2"
TEXT_FIXTURE = REPO / "tests" / "fixtures" / "recommend_text.txt"
CLEAN_FIXTURE = REPO / "tests" / "fixtures" / "recommend_text_clean.txt"


def make_fixture_inputs(clean: bool = False) -> tuple[Path, Path]:
    """Synthetic registry + DB that reach every text-report branch (declared_pick NOTE, CEILING, PARTIAL, DIRTY,
    PROVISIONAL caveat, critic table, NO_PICK best candidate, floor NO PICK, sandbox ERROR, combination fit).
    tests/fixtures/recommend_text.txt is build_report's text for these inputs, frozen from recommend.py at c73c064;
    its exit 1 comes from the 'mixed' role (sandbox ERROR). clean=True leaves that role out (exit 0):
    tests/fixtures/recommend_text_clean.txt, frozen from recommend.py at 6735531 (no licence lines, no v3 block).
    Both re-frozen once for BELOW_FLOOR (fix round 4 item 1): only critB's row changed (n- 4, BELOW_FLOOR)."""
    db_path = Path(tempfile.NamedTemporaryFile(suffix=".db", delete=False).name)  # returned, so it outlives this call
    db = open_db(db_path)
    hw = insert_hw(db, vram_mb=16380)

    def fill(run_id, model, tasks, **kw):
        for t, ok in tasks.items():
            for r in range(3):
                insert_row(db, run_id=run_id, role_id="fx", model=model, task_id=t, run=r, passed=int(ok),
                           hw_id=hw, **kw)

    ten = {f"t{i}": True for i in range(10)}
    fill("fx_coder", "bigModel", ten, vram_gpu_mb=9000, tps=40.0)
    fill("fx_coder", "smallModel", {**ten, "t0": False}, vram_gpu_mb=4000, tps=80.0)
    fill("fx_coder", "partModel", {f"t{i}": True for i in range(5)}, vram_gpu_mb=3000, tps=90.0)
    fill("fx_planner", "modelP", {f"p{i}": i < 4 for i in range(5)}, vram_gpu_mb=4500, tps=120.0,
         runner_commit="abc1234-dirty")
    for model, ok in (("critA", True), ("critB", False)):
        for t, ev in (("f1", "fail"), ("f2", "fail"), ("p1", "pass"), ("p2", "pass")):
            fill("fx_critic", model, {t: ok}, expected_verdict=ev, vram_gpu_mb=3500)
    fill("fx_floor", "modelF", {"a": True, "b": False})
    fill("fx_mix1", "modelM", {"m1": True})
    fill("fx_mix2", "modelM", {"m2": True})
    db.execute("UPDATE run_logs SET sandbox = 'docker:fixture' WHERE run_id = 'fx_mix1'")
    db.execute("UPDATE run_logs SET sandbox = 'windows-appcontainer:fixture' WHERE run_id = 'fx_mix2'")
    db.commit()
    db.close()
    base = {"is_critic": False, "floor": 0.0, "notes": ""}
    reg = make_registry({
        "coder": {**base, "run_ids": ["fx_coder"], "status": "FINAL", "cost_rule": "vram_first",
                  "n_tasks_expected": 10, "declared_pick": "bigModel", "notes": "fixture coder note"},
        "planner": {**base, "run_ids": ["fx_planner"], "status": "PROVISIONAL", "cost_rule": "tps_first",
                    "n_tasks_expected": 5, "pick_caveat": "unvalidated (fixture)"},
        "critic": {**base, "run_ids": ["fx_critic"], "status": "FINAL", "cost_rule": "tps_first", "is_critic": True,
                   "floor": 0.35, "n_tasks_expected": 4},
        "nopick": {**base, "run_ids": ["fx_none"], "status": "NO_PICK", "cost_rule": "tps_first",
                   "n_tasks_expected": 3, "best_candidate_seen": "critA (think-on) J=1.000, informational"},
        "floorfail": {**base, "run_ids": ["fx_floor"], "status": "FINAL", "cost_rule": "vram_first", "floor": 0.9,
                      "n_tasks_expected": 2},
        **({} if clean else {"mixed": {**base, "run_ids": ["fx_mix1", "fx_mix2"], "status": "FINAL",
                                       "cost_rule": "vram_first", "n_tasks_expected": 1}}),
    })
    return reg, db_path


class FakeShow:
    """Stands in for urllib.request.urlopen on Ollama /api/show: {model: licence text}; other models get HTTP 404."""

    def __init__(self, licences: dict):
        self.licences = licences
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, req, timeout=None):
        import io
        import urllib.error
        body = json.loads(req.data)
        self.calls.append((req.full_url, body))
        if body["model"] not in self.licences:
            raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, io.BytesIO(b""))
        return _Ctx(io.BytesIO(json.dumps({"license": self.licences[body["model"]]}).encode()))


class _Ctx:
    def __init__(self, f):
        self.f = f

    def __enter__(self):
        return self.f

    def __exit__(self, *a):
        return False


def offline(req, timeout=None):
    import urllib.error
    raise urllib.error.URLError("connection refused (test: Ollama offline)")


def run_main(argv: list[str], registry, urlopen=offline, prereg=None, db_default=None) -> tuple[int, str]:
    """recommend.main() with argv and a registry path (None: the default REGISTRY_PATH is left as is); Ollama is
    mocked (offline unless urlopen is given), never live. prereg replaces recommend.PREREG (None: no pre-registered
    block); db_default, if given, replaces recommend.DB_PATH. Returns (exit code, stdout)."""
    import contextlib
    import io
    from unittest.mock import patch
    import recommend
    buf = io.StringIO()
    with patch.object(sys, "argv", ["recommend.py"] + argv), \
            patch.object(recommend, "REGISTRY_PATH", registry or recommend.REGISTRY_PATH), \
            patch.object(recommend, "DB_PATH", db_default or recommend.DB_PATH), \
            patch.object(recommend.urllib.request, "urlopen", urlopen), patch.object(recommend, "PREREG", prereg), \
            contextlib.redirect_stdout(buf):
        try:
            recommend.main()
            code = 0
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    return code, buf.getvalue()


class TestOutputFormats(unittest.TestCase):
    def setUp(self):
        self.reg, self.db_path = make_fixture_inputs()
        self.tmp = Path(tempfile.mkdtemp())

    def test_text_output_matches_frozen_fixture(self):
        """Default text output is byte-identical to the fixture frozen before --format existed."""
        lines, _, ec = build_report(self.reg, self.db_path)
        self.assertEqual(ec, 1, "the fixture's mixed-sandbox role makes exit 1")
        self.assertEqual("\n".join(lines) + "\n", TEXT_FIXTURE.read_text(encoding="utf-8"))

    def test_clean_text_output_matches_frozen_fixture(self):
        """Same inputs without the sandbox-ERROR role: exit 0, byte-identical to its frozen fixture."""
        reg, db_path = make_fixture_inputs(clean=True)
        lines, out, ec = build_report(reg, db_path)
        self.assertEqual(ec, 0)
        self.assertNotIn("ERROR", "\n".join(lines))
        self.assertEqual("\n".join(lines) + "\n", CLEAN_FIXTURE.read_text(encoding="utf-8"))

    def test_out_text_writes_utf8_lf_and_prints_only_the_path(self):
        """--out text: UTF-8, LF, only the path on stdout. Apart from the licence lines the CLI adds (Ollama mocked
        offline: 'licence: unknown'), the file is the frozen fixture byte for byte."""
        out = self.tmp / "r.txt"
        code, stdout = run_main(["--db", str(self.db_path), "--out", str(out)], self.reg)
        self.assertEqual(code, 1)
        self.assertEqual(stdout, f"{out}\n")
        data = out.read_bytes()
        self.assertNotIn(b"\r", data)
        text = data.decode("utf-8")
        self.assertIn("  smallModel                      licence: unknown\n", text)
        kept = [l for l in text.split("\n") if "  licence: " not in l]
        self.assertEqual("\n".join(kept), TEXT_FIXTURE.read_text(encoding="utf-8"))

    def test_json_alias_equals_format_json(self):
        a = run_main(["--db", str(self.db_path), "--json"], self.reg)
        b = run_main(["--db", str(self.db_path), "--format", "json"], self.reg)
        self.assertEqual(a, b)
        self.assertEqual(json.loads(a[1])["roles"]["coder"]["pick"], "smallModel")

    def test_md_has_role_headings_pipe_tables_and_a_fit_list(self):
        out = self.tmp / "r.md"
        code, stdout = run_main(["--db", str(self.db_path), "--format", "md", "--out", str(out)], self.reg)
        self.assertEqual((code, stdout), (1, f"{out}\n"))
        data = out.read_bytes()
        self.assertNotIn(b"\r", data)
        md = data.decode("utf-8")
        for role in ("CODER", "PLANNER", "CRITIC", "NOPICK", "FLOORFAIL", "MIXED"):
            self.assertIn(f"\n## {role}\n", md)
        self.assertIn("| model | k/n | rate | CI-95% | n- | tok/s | vram_mb | ctx | flags | licence |", md)
        self.assertIn("| smallModel | 9/10 | 0.900 | [0.60, 0.98] | 1 | 80.0 | 4000 | 8192 | <- pick | unknown |", md)
        self.assertIn("| model | TPR | TNR | J | n- | tok/s | vram_mb | flags | licence |", md)
        self.assertIn("\nPick: smallModel\n", md)
        self.assertIn("\n[CEILING] best model passes 10/10 (>= 90%)", md)
        self.assertIn("\n## COMBINATION FIT\n", md)
        self.assertIn("\n- Hardware:  Test GPU, 16380 MB\n", md)
        self.assertIn("\n- coder         smallModel  (4000 MB, num_ctx 8192)\n", md)
        self.assertNotIn(_SEP_LINE, md)


_SEP_LINE = "-" * 68

MISTRAL = "\n# Mistral AI Non-Production License \n\n## 1. Scope and acceptance\n"


class TestLicence(unittest.TestCase):
    def setUp(self):
        self.reg, self.db_path = make_fixture_inputs()

    def test_fetch_licence_reads_the_first_non_empty_line_from_api_show(self):
        import recommend
        from unittest.mock import patch
        fake = FakeShow({"codestral:22b": MISTRAL, "qwen3.5:9b": ["Apache License\nVersion 2.0"]})
        with patch.object(recommend.urllib.request, "urlopen", fake):
            self.assertEqual(recommend.fetch_licence("codestral:22b"), "Mistral AI Non-Production License")
            self.assertEqual(recommend.fetch_licence("qwen3.5:9b"), "Apache License")
            self.assertEqual(recommend.fetch_licence("notpulled:1b"), "unknown")
        self.assertEqual(fake.calls[0], ("http://127.0.0.1:11434/api/show", {"model": "codestral:22b"}))

    def test_licence_line_prefers_a_line_naming_the_licence(self):
        """First of the first 10 non-empty lines containing 'licen' (any case), '# ' stripped; else the first line."""
        import recommend
        from unittest.mock import patch
        samples = {
            "apache": "\n                                 Apache License\n                           Version 2.0, "
                      "January 2004\n                        http://www.apache.org/licenses/\n",
            "phi4": "Microsoft.\nCopyright (c) Microsoft Corporation.\n\nMIT License\n\nPermission is hereby granted",
            "mistral": MISTRAL,
            "empty": "",
            "nameless": "Copyright 2026 Someone\nAll rights reserved.\n",
            "late": "\n".join(f"line {i}" for i in range(10)) + "\nMIT License\n",
        }
        with patch.object(recommend.urllib.request, "urlopen", FakeShow(samples)):
            got = {m: recommend.fetch_licence(m) for m in samples}
        self.assertEqual(got, {"apache": "Apache License", "phi4": "MIT License",
                               "mistral": "Mistral AI Non-Production License", "empty": "unknown",
                               "nameless": "Copyright 2026 Someone", "late": "line 0"})

    def test_fetch_licence_is_unknown_when_offline_or_empty(self):
        import recommend
        from unittest.mock import patch
        with patch.object(recommend.urllib.request, "urlopen", offline):
            self.assertEqual(recommend.fetch_licence("qwen3.5:9b"), "unknown")
        with patch.object(recommend.urllib.request, "urlopen", FakeShow({"m": "  \n \n"})):
            self.assertEqual(recommend.fetch_licence("m"), "unknown")

    def test_report_shows_licences_in_text_md_and_json_once_per_model(self):
        fake = FakeShow({"smallModel": MISTRAL, "critA": "Apache License 2.0", "bigModel": "MIT License"})
        tmp = Path(tempfile.mkdtemp())
        _, text = run_main(["--db", str(self.db_path)], self.reg, urlopen=fake)
        self.assertIn("  smallModel                      licence: Mistral AI Non-Production License\n", text)
        self.assertIn("  bigModel                        licence: MIT License\n", text)
        self.assertIn("  partModel                       licence: unknown\n", text)
        self.assertIn("  critA                           licence: Apache License 2.0\n", text)  # NO_PICK best candidate
        self.assertEqual(len({m for _, b in fake.calls for m in [b["model"]]}), len(fake.calls), "one call per model")
        run_main(["--db", str(self.db_path), "--format", "md", "--out", str(tmp / "r.md")], self.reg, urlopen=fake)
        md = (tmp / "r.md").read_text(encoding="utf-8")
        self.assertIn("| smallModel | 9/10 | 0.900 | [0.60, 0.98] | 1 | 80.0 | 4000 | 8192 | <- pick "
                      "| Mistral AI Non-Production License |", md)
        self.assertIn("\nlicence (critA): Apache License 2.0\n", md)
        _, js = run_main(["--db", str(self.db_path), "--json"], self.reg, urlopen=fake)
        out = json.loads(js)
        coder = {r["model"]: r["licence"] for r in out["roles"]["coder"]["results"]}
        self.assertEqual(coder, {"bigModel": "MIT License", "smallModel": "Mistral AI Non-Production License",
                                 "partModel": "unknown"})
        self.assertEqual(out["roles"]["nopick"]["best_candidate"], {"model": "critA", "licence": "Apache License 2.0"})

    def test_offline_ollama_never_changes_the_exit_code(self):
        """Licence lookups failing is not an error: a clean registry still exits 0."""
        db = open_db(self.db_path)
        db.close()
        reg = make_registry({"coder": {"run_ids": ["fx_coder"], "status": "FINAL", "cost_rule": "vram_first",
                                       "is_critic": False, "floor": 0.0, "n_tasks_expected": 10, "notes": ""}})
        code, text = run_main(["--db", str(self.db_path)], reg)
        self.assertEqual(code, 0)
        self.assertIn("licence: unknown", text)

    def test_build_report_without_licence_fn_makes_no_http_call(self):
        """Library callers (pipeline.py, fit_check.py) get no lookups: build_report's text stays the fixture."""
        import recommend
        from unittest.mock import patch
        with patch.object(recommend.urllib.request, "urlopen", side_effect=AssertionError("HTTP call")):
            lines, _, _ = build_report(self.reg, self.db_path)
        self.assertNotIn("licence", "\n".join(lines))


class TestPreregisteredBlock(unittest.TestCase):
    """coder_hard_v3 is shown by analyze_coder_hard_v3.load() + decide(), display only (NOTES section 31)."""

    def setUp(self):
        import recommend
        self.prereg = recommend.PREREG
        _, self.db_path = make_fixture_inputs()
        self.reg = make_registry({"coder": {"run_ids": ["fx_coder"], "status": "FINAL", "cost_rule": "vram_first",
                                            "is_critic": False, "floor": 0.0, "n_tasks_expected": 10, "notes": ""}})

    def _fill_v3(self, passes: dict):
        """360 rows for the real v3 run_id on the real coder_hard_v3 task list; passes[model] = task ids passed 3/3."""
        role = yaml.safe_load((REPO / "roles" / "coder_hard_v3.yaml").read_text(encoding="utf-8"))
        db = open_db(self.db_path)
        db.executemany(
            "INSERT INTO run_logs (run_id, role_id, model, task_id, run, passed, runner_commit, hw_profile_id, "
            "is_stub, sandbox, extractor) VALUES (?, 'coder_hard_v3', ?, ?, ?, ?, 'abc1234', 1, 0, ?, ?)",
            [(V3_RUN_ID, m, t["id"], r, int(t["id"] in passes.get(m, ())), "windows-appcontainer:py3.11.9",
              "pipeline.extract_code@test")
             for m in ("qwen3.5:9b", "qwen2.5-coder:14b", "phi4:14b", "codestral:22b")
             for t in role["tasks"] for r in range(3)])
        db.commit()
        db.close()
        return [t["id"] for t in role["tasks"]]

    def test_registry_pick_unchanged_when_a_challenger_is_eligible(self):
        """phi4:14b made eligible (15 vs 6 tasks, 9-0 discordant): the block says so, the coder pick does not move."""
        _, before = run_main(["--db", str(self.db_path), "--json"], self.reg)
        role = yaml.safe_load((REPO / "roles" / "coder_hard_v3.yaml").read_text(encoding="utf-8"))
        tasks = [t["id"] for t in role["tasks"]]  # 10 work3hard, then work4hard, then work5hard
        inc = set(tasks[:6])
        self._fill_v3({"qwen3.5:9b": inc, "phi4:14b": inc | set(tasks[10:19])})
        code, text = run_main(["--db", str(self.db_path)], self.reg, prereg=self.prereg)
        _, js = run_main(["--db", str(self.db_path), "--json"], self.reg, prereg=self.prereg)
        after = json.loads(js)
        self.assertEqual(code, 0)
        self.assertEqual(after["roles"]["coder"]["pick"], "smallModel")
        self.assertEqual(after["roles"]["coder"]["pick"], json.loads(before)["roles"]["coder"]["pick"])
        block = after["roles"]["coder"]["preregistered"]
        self.assertTrue(block["available"])
        self.assertEqual(block["report"]["pick"], "phi4:14b")
        self.assertTrue(block["report"]["models"]["phi4:14b"]["eligible"])
        self.assertIn("  Display only; the pick above comes from the registry tier.\n", text)
        self.assertIn("    phi4:14b               15/30  yes       0.0117", text)
        self.assertIn("    qwen3.5:9b              6/30  incumbent -     ", text)
        self.assertIn("  coder_hard_v3 DECISION: phi4:14b replaces qwen3.5:9b as the hard-tier pick\n", text)
        self.assertIn("  Pick: smallModel\n", text)

    def test_block_shows_discordant_wins_losses_and_margin_needed(self):
        role = yaml.safe_load((REPO / "roles" / "coder_hard_v3.yaml").read_text(encoding="utf-8"))
        tasks = [t["id"] for t in role["tasks"]]
        inc = set(tasks[:6])
        self._fill_v3({"qwen3.5:9b": inc, "phi4:14b": inc | set(tasks[10:19])})
        _, text = run_main(["--db", str(self.db_path)], self.reg, prereg=self.prereg)
        self.assertIn("    model                  tasks  eligible  p_holm  W-L vs 9b\n", text)
        self.assertIn("    phi4:14b               15/30  yes       0.0117  9-0      ", text)
        self.assertIn("    qwen2.5-coder:14b       0/30  no        0.0625  0-6      ", text)
        self.assertIn("    qwen3.5:9b              6/30  incumbent -       -        ", text)
        self.assertIn("  margin needed: 10\n  coder_hard_v3 DECISION:", text)

    def test_block_works_from_another_folder_and_restores_it(self):
        """load() reads roles/coder_hard_v3.yaml relative to the folder; recommend switches to the repo root and back."""
        import os
        self._fill_v3({"qwen3.5:9b": set(), "phi4:14b": set()})
        before, tmp = os.getcwd(), tempfile.mkdtemp()
        os.chdir(tmp)
        try:
            code, text = run_main(["--db", str(self.db_path)], self.reg, prereg=self.prereg)
            after = os.getcwd()
        finally:
            os.chdir(before)
        self.assertEqual(code, 0)
        self.assertEqual(Path(after).resolve(), Path(tmp).resolve())
        self.assertIn("  Pre-registered tier coder_hard_v3: run ", text)
        self.assertNotIn("unavailable", text)

    def test_default_paths_resolve_against_the_repo_from_any_folder(self):
        """No --db: runs/results.db and registry.yaml next to recommend.py. The DB default is patched to a synthetic
        file (never the real runs/results.db); the real registry.yaml is read through its resolved default."""
        import os
        import recommend
        here = Path(recommend.__file__).resolve().parent
        self.assertEqual(recommend.DB_PATH, here / "runs" / "results.db")
        self.assertEqual(recommend.REGISTRY_PATH, here / "registry.yaml")
        reg = yaml.safe_load(recommend.REGISTRY_PATH.read_text(encoding="utf-8"))
        db = open_db(self.db_path)
        for t in range(12):
            for r in range(3):
                insert_row(db, run_id=reg["roles"]["coder"]["run_ids"][0], role_id="coder_hard_v2",
                           model="qwen3.5:9b", task_id=f"t{t}", run=r, passed=1, vram_gpu_mb=6607)
        db.close()
        self._fill_v3({"qwen3.5:9b": set(), "phi4:14b": set()})
        before, tmp = os.getcwd(), tempfile.mkdtemp()
        os.chdir(tmp)
        try:
            code, text = run_main([], None, prereg=self.prereg, db_default=self.db_path)
        finally:
            os.chdir(before)
        self.assertEqual(code, 0)
        self.assertIn("  Pick: qwen3.5:9b\n", text)
        self.assertIn("  Pre-registered tier coder_hard_v3: run ", text)
        self.assertNotIn("coder_hard_v3: unavailable", text)
        # best_fit read its role file from the repo too; this synthetic DB has no Qwen3.8 rows, so it says so
        self.assertIn("  best_fit unavailable: no rows for ['hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_XXS']", text)

    def test_explicit_db_is_used_as_given(self):
        import os
        before, tmp = os.getcwd(), Path(tempfile.mkdtemp())
        os.chdir(tmp)
        try:
            code, text = run_main(["--db", "relative.db"], self.reg)
        finally:
            os.chdir(before)
        self.assertEqual((code, text), (1, ""), "relative --db is looked up in the current folder, not the repo")

    def test_missing_registry_error_names_the_resolved_path(self):
        import recommend
        from unittest.mock import patch
        missing = Path(tempfile.mkdtemp()) / "nope" / "registry.yaml"
        with patch.object(sys, "argv", ["recommend.py", "--db", str(self.db_path)]), \
                patch.object(recommend, "REGISTRY_PATH", missing):
            with self.assertRaises(SystemExit) as cm:
                recommend.main()
        self.assertEqual(cm.exception.code, f"ERROR: registry not found at {missing.resolve()}")
        self.assertNotIn("project root", cm.exception.code)

    def test_missing_run_prints_unavailable_and_exits_0(self):
        code, text = run_main(["--db", str(self.db_path)], self.reg, prereg=self.prereg)
        self.assertEqual(code, 0)
        self.assertIn(f"  coder_hard_v3: unavailable (ERROR: run {V3_RUN_ID} has sandbox labels []; need exactly one)\n",
                      text)
        self.assertIn("  Pick: smallModel\n", text)

    def test_json_carries_the_block_under_preregistered(self):
        _, js = run_main(["--db", str(self.db_path), "--json"], self.reg, prereg=self.prereg)
        block = json.loads(js)["roles"]["coder"]["preregistered"]
        self.assertEqual((block["tier"], block["run_id"], block["display_only"], block["available"]),
                         ("coder_hard_v3", V3_RUN_ID, True, False))
        self.assertIn("sandbox labels []", block["reason"])

    def test_constant_points_at_the_section_31_run_and_any_exception_is_caught(self):
        import recommend
        from unittest.mock import patch
        self.assertEqual(self.prereg["run_id"], V3_RUN_ID)
        self.assertEqual(self.prereg["role"], "coder")
        with patch("experiments.analyze_coder_hard_v3.decide", side_effect=KeyError("boom")):
            self._fill_v3({})
            block = recommend.preregistered_block(self.db_path, self.prereg)
        self.assertEqual((block["available"], block["reason"]), (False, "KeyError: 'boom'"))


class TestBelowFloor(unittest.TestCase):
    def test_below_floor_is_its_own_flag_with_a_real_n_minus_and_the_pick_is_unchanged(self):
        """Below the floor with every task: BELOW_FLOOR (not PARTIAL), n- vs the best eligible model, still not tied.
        Fewer tasks than expected: PARTIAL as before (n- '?')."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "r.db"
            db = open_db(db_path)
            hw = insert_hw(db)
            ten = [f"t{i}" for i in range(10)]
            for model, passed, tasks in (("bestModel", set(ten), ten), ("lowModel", set(ten[:3]), ten),
                                         ("shortModel", set(ten[:6]), ten[:6])):
                for t in tasks:
                    for r in range(3):
                        insert_row(db, run_id="run1", role_id="r", model=model, task_id=t, run=r,
                                   passed=int(t in passed), hw_id=hw, vram_gpu_mb=1000 if model == "lowModel" else 5000)
            db.close()
            reg = make_registry({"coder": {"run_ids": ["run1"], "status": "FINAL", "cost_rule": "vram_first",
                                           "is_critic": False, "floor": 0.5, "n_tasks_expected": 10, "notes": ""}})
            lines, out, ec = build_report(reg, db_path)
        text = "\n".join(lines)
        res = {r["model"]: r for r in out["roles"]["coder"]["results"]}
        self.assertEqual(out["roles"]["coder"]["pick"], "bestModel")
        low = res["lowModel"]
        self.assertEqual((low["partial"], low["below_floor"], low["n_minus"], low["tied"]), (False, True, 7, False))
        short = res["shortModel"]
        self.assertEqual((short["partial"], short["below_floor"], short["n_minus"]), (True, False, None))
        self.assertFalse(res["bestModel"]["below_floor"])
        row = next(l for l in lines if l.startswith("  lowModel "))
        self.assertIn("    7  ", row)
        self.assertTrue(row.endswith("BELOW_FLOOR"), row)
        self.assertNotIn("PARTIAL", row)
        self.assertTrue(next(l for l in lines if l.startswith("  shortModel ")).endswith("PARTIAL"))
        self.assertEqual(ec, 0)


class TestJsonCompleteness(unittest.TestCase):
    def test_every_value_the_text_prints_for_a_role_is_in_its_json(self):
        """Walks each role section of the 6-role fixture's text and finds every printed value in that role's JSON.
        The header's registry status is the one exception: an ERROR role's JSON status is 'ERROR' (its error line
        is checked instead)."""
        import re
        reg, db_path = make_fixture_inputs()
        lines, out, _ = build_report(reg, db_path)
        sections = "\n".join(lines).split("-" * 68)[1:-1]  # role sections; the last part is COMBINATION FIT
        self.assertEqual(len(sections), 6)
        for sec in sections:
            sl = sec.strip("\n").split("\n")
            name, status, cost = re.match(r"ROLE: (\S+)  \|  status: (\S+)  \|  cost: (\S+)$", sl[0]).groups()
            js = out["roles"][name.lower()]
            self.assertEqual(js["cost_rule"], cost)
            self.assertEqual(js["run_ids"], sl[1].removeprefix("runs: ").split(", "))
            body = [l.strip() for l in sl[2:] if l.strip()]
            notes = next((l.removeprefix("note: ") for l in body if l.startswith("note: ")), None)
            self.assertEqual(js["notes"], notes, name)
            for l in body:
                if l.startswith("ERROR: "):
                    self.assertEqual(js["status"], "ERROR")
                    self.assertEqual(js["error"], l)
                elif l.startswith("NO PICK -- "):
                    self.assertEqual(js["no_pick_reason"], l.removeprefix("NO PICK -- "), name)
                elif l.startswith("Best candidate (informational only, NOT a pick): "):
                    self.assertEqual(js["best_candidate_text"], l.split(": ", 1)[1], name)
                elif l.startswith("Pick: "):
                    self.assertTrue(l.removeprefix("Pick: ").startswith(js["pick"]), name)
                    if js["caveat"]:
                        self.assertIn(js["caveat"], l)
                elif l.startswith("Tie rule: n- <= "):
                    self.assertEqual(js["tie_margin"], int(l.split()[4]), name)
                elif l.startswith("[CEILING]"):
                    self.assertTrue(js["ceiling"], name)
                elif l.startswith("[NOTE]"):
                    self.assertEqual(js["declared_pick_note"], l, name)
            if js["status"] != "ERROR":
                self.assertEqual(js["status"], status)
            rows = {r["model"]: r for r in js.get("results", [])}
            for l in body:
                cells = l.split()
                if cells and cells[0] in rows and cells[0] != "model":
                    r = rows[cells[0]]
                    n_minus = cells[5] if "/" in cells[1] else cells[4]  # pass-rate table vs critic table
                    self.assertEqual(n_minus, "?" if r["n_minus"] is None else str(r["n_minus"]), l)
                    if "/" in cells[1]:
                        self.assertEqual(cells[1], f"{r['k_tasks']}/{r['n_tasks']}")
                    for flag, key in (("DIRTY", "dirty"), ("PARTIAL", "partial"), ("BELOW_FLOOR", "below_floor")):
                        self.assertEqual(flag in cells, bool(r[key]), (l, flag))


class TestPreregRole(unittest.TestCase):
    """prereg_role: the pick is the frozen role's own decision (formula_hard_v1, section 56.R), not the tie rule."""
    ROLE = "roles/formula_hard_v1.yaml"
    INC, TOP = "gemma4:e4b", "qwen3.5:9b"

    def report(self, passes: dict, prereg: bool = True, role_hash=None, drop=0, declared=None):
        """passes: model -> set of item indexes (0-59) it passes; other models pass items 0-34."""
        import hashlib
        from experiments import analyze_vqa_v1 as av
        raw = (REPO / self.ROLE).read_bytes()
        role = yaml.safe_load(raw)
        ids = sorted(av.ao.item_ids(role))
        path = Path(tempfile.NamedTemporaryFile(suffix=".db", delete=False).name)
        db = open_db(path)
        hw = insert_hw(db)
        for model in role["models"]:
            ok = passes.get(model, set(range(35)))
            for i, item in enumerate(ids[drop:], drop):
                insert_row(db, run_id="r1", role_id=role["id"], model=model, task_id=item, run=0,
                           passed=int(i in ok), hw_id=hw, vram_gpu_mb=-7000 if model == self.TOP else 5000)
        db.execute("UPDATE run_logs SET role_file_hash = ?, model_total_mb = 5590",
                   (role_hash or hashlib.sha256(raw).hexdigest()[:16],))
        db.commit()
        db.close()
        reg = make_registry({"formula": {
            "run_ids": ["r1"], "status": "FINAL", "cost_rule": "vram_first", "is_critic": False, "floor": 0.5,
            "n_tasks_expected": 60, "notes": "", **({"prereg_role": self.ROLE} if prereg else {}),
            **({"declared_pick": declared} if declared else {})}})
        lines, out, ec = build_report(reg, path)
        return "\n".join(lines), out["roles"]["formula"], ec

    # As in the real run: the incumbent passes 42, the best challenger 51, 14 wins to 5 losses.
    REAL = {INC: set(range(42)), TOP: set(range(5, 56))}

    def test_incumbent_stays_although_the_tie_rule_picks_the_top_scorer(self):
        text, js, ec = self.report(self.REAL, declared=self.INC)
        self.assertEqual((js["pick"], ec), (self.INC, 0))
        self.assertIn("Pre-registered rule (roles/formula_hard_v1.yaml): no eligible challenger", text)
        self.assertNotIn("Tie rule", text)
        self.assertEqual([r["model"] for r in js["results"] if r["tied"]], [self.INC])
        self.assertEqual(self.report(self.REAL, prereg=False)[1]["pick"], self.TOP)

    def test_a_proven_challenger_is_picked(self):
        text, js, ec = self.report({self.INC: set(range(30)), self.TOP: set(range(50))})
        self.assertEqual((js["pick"], ec), (self.TOP, 0))

    def test_negative_gpu_delta_is_not_shown(self):
        text, js, _ = self.report(self.REAL)
        self.assertNotIn("-7000", text)
        self.assertEqual(next(r for r in js["results"] if r["model"] == self.TOP)["model_total_mb"], 5590)

    def test_wrong_declared_pick_changed_role_or_missing_rows_is_an_error(self):
        for kw in ({"declared": self.TOP}, {"role_hash": "0" * 16}, {"drop": 1}):
            text, js, ec = self.report(self.REAL, **kw)
            self.assertEqual((js["status"], ec), ("ERROR", 1), kw)
            self.assertNotIn("Pick:", text)

    def test_nobody_reaching_the_frozen_floor_is_no_pick(self):
        # The registry floor (0.5) lets the challenger through; the frozen rule has no eligible model.
        text, js, _ = self.report({self.INC: set(range(28)), self.TOP: set(range(31))})
        self.assertIsNone(js["pick"])
        self.assertIn("NO PICK -- NO PICK: no eligible challenger", text)


class TestSinglePickFit(unittest.TestCase):
    def test_one_unique_pick_replaces_the_dual_residency_lines(self):
        _, db_path = make_fixture_inputs()
        reg = make_registry({"coder": {"run_ids": ["fx_coder"], "status": "FINAL", "cost_rule": "vram_first",
                                       "is_critic": False, "floor": 0.0, "n_tasks_expected": 10, "notes": ""},
                             "nopick": {"run_ids": ["fx_none"], "status": "NO_PICK", "cost_rule": "tps_first",
                                        "is_critic": False, "floor": 0.0, "n_tasks_expected": 3, "notes": ""}})
        lines, out, ec = build_report(reg, db_path)
        text = "\n".join(lines)
        self.assertEqual(ec, 0)
        self.assertIn("  Hardware:  Test GPU, 16380 MB\n  Headroom:  1500 MB  ->  14880 MB available\n"
                      "  Single pick (coder: smallModel, 4000 MB): fits. No combination to measure.\n"
                      "\n  Default combination (shared models counted once):\n", text)
        for gone in ("Dual residency", "32768 NOT validated", "Real combined load", "Run fit_check.py", "ESTIMATE:",
                     "131072"):
            self.assertNotIn(gone, text)
        self.assertIn("    nopick        NO PICK", text)
        self.assertEqual(out["combination_fit"]["default_total_mb"], 4000)

    def test_single_pick_statement_is_the_same_in_text_md_and_json(self):
        _, db_path = make_fixture_inputs()
        reg = make_registry({"coder": {"run_ids": ["fx_coder"], "status": "FINAL", "cost_rule": "vram_first",
                                       "is_critic": False, "floor": 0.0, "n_tasks_expected": 10, "notes": ""}})
        stmt = "Single pick (coder: smallModel, 4000 MB): fits. No combination to measure."
        tmp = Path(tempfile.mkdtemp())
        _, text = run_main(["--db", str(db_path)], reg)
        run_main(["--db", str(db_path), "--format", "md", "--out", str(tmp / "r.md")], reg)
        _, js = run_main(["--db", str(db_path), "--json"], reg)
        self.assertIn(f"\n  {stmt}\n", text)
        md = (tmp / "r.md").read_text(encoding="utf-8")
        self.assertIn(f"\n- {stmt}\n", md)
        fit = json.loads(js)["combination_fit"]
        self.assertEqual(fit["note"], stmt)
        for gone in ("Dual residency", "ESTIMATE", "131072"):
            self.assertNotIn(gone, js)
            self.assertNotIn(gone, md)

    def test_json_fits_is_computed_over_the_picks_and_lists_excluded_roles(self):
        """fits = the text's fit verdict over the picks only; excluded_roles = roles without a pick; null only with
        zero picks."""
        _, db_path = make_fixture_inputs()
        coder = {"run_ids": ["fx_coder"], "status": "FINAL", "cost_rule": "vram_first", "is_critic": False,
                 "floor": 0.0, "n_tasks_expected": 10, "notes": ""}
        nopick = {"run_ids": ["fx_none"], "status": "NO_PICK", "cost_rule": "tps_first", "is_critic": False,
                  "floor": 0.0, "n_tasks_expected": 3, "notes": ""}
        cases = [
            ({"coder": coder, "nopick": nopick}, 1500, True, ["nopick"]),
            ({"coder": coder}, 1500, True, []),
            ({"coder": coder, "nopick": nopick}, 12500, False, ["nopick"]),  # 16380 - 12500 = 3880 < 4000 MB
            ({"nopick": nopick}, 1500, None, ["nopick"]),
        ]
        for roles, headroom, fits, excluded in cases:
            _, out, _ = build_report(make_registry(roles), db_path, headroom_mb=headroom)
            fit = out["combination_fit"]
            self.assertEqual((fit["fits"], fit["excluded_roles"]), (fits, excluded), (list(roles), headroom))
        reg, db_path = make_fixture_inputs(clean=True)
        lines, out, _ = build_report(reg, db_path)
        self.assertIn("  Estimated fit without floorfail, nopick: fits", "\n".join(lines))
        self.assertEqual((out["combination_fit"]["fits"], out["combination_fit"]["excluded_roles"]),
                         (True, ["floorfail", "nopick"]))

    def test_json_fits_is_null_with_a_reason_when_vram_is_unknown_or_there_are_no_picks(self):
        """fits_reason is always present: null when fits is true/false, else the reason fits is null."""
        _, db_path = make_fixture_inputs()
        db = open_db(db_path)
        for t in ("v1", "v2"):
            for r in range(3):
                insert_row(db, run_id="fx_novram", role_id="fx", model="noVram", task_id=t, run=r, passed=1,
                           vram_gpu_mb=0)  # 0 is stored, read back as no VRAM figure
        db.close()
        base = {"cost_rule": "vram_first", "is_critic": False, "floor": 0.0, "notes": "", "status": "FINAL"}
        coder = {**base, "run_ids": ["fx_coder"], "n_tasks_expected": 10}
        novram = {**base, "run_ids": ["fx_novram"], "n_tasks_expected": 2}
        nopick = {**base, "run_ids": ["fx_none"], "status": "NO_PICK", "n_tasks_expected": 3}
        cases = [
            ({"coder": coder, "other": novram}, None, "VRAM data incomplete"),
            ({"other": novram}, None, "VRAM data incomplete"),
            ({"nopick": nopick}, None, "no picks"),
            ({"coder": coder, "nopick": nopick}, True, None),
        ]
        for roles, fits, reason in cases:
            lines, out, _ = build_report(make_registry(roles), db_path)
            fit = out["combination_fit"]
            self.assertEqual((fit["fits"], fit["fits_reason"]), (fits, reason), list(roles))
        lines, _, _ = build_report(make_registry({"coder": coder, "other": novram}), db_path)
        self.assertIn("  (VRAM data incomplete -- fit check skipped)", "\n".join(lines))

    def test_two_or_more_picks_keep_the_old_lines(self):
        reg, db_path = make_fixture_inputs(clean=True)
        text = "\n".join(build_report(reg, db_path)[0])
        self.assertNotIn("Single pick", text)
        for kept in ("Dual residency", "32768 NOT validated", "Real combined load", "Run fit_check.py"):
            self.assertIn(kept, text)


class TestNoPickReason(unittest.TestCase):
    def test_no_pick_reason_replaces_the_generic_line_only_where_set(self):
        reg = yaml.safe_load((REPO / "registry.yaml").read_text(encoding="utf-8"))
        planner = reg["roles"]["planner"]
        self.assertEqual(planner["no_pick_reason"], "superseded by planner_v2 NO PICK (blind audit 2026-11-13)")
        self.assertNotIn("Pick is provisional.", planner["notes"])
        self.assertNotIn("Rerun on a clean tree required for FINAL status.", planner["notes"])
        self.assertNotIn("no_pick_reason", reg["roles"]["planner_v2"])
        self.assertNotIn("no_pick_reason", reg["roles"]["critic"])
        with tempfile.TemporaryDirectory() as tmp:  # cleanup fails on Windows if build_report leaves the DB open
            db_path = Path(tmp) / "r.db"
            db = open_db(db_path)
            insert_hw(db)
            db.close()
            lines, _, ec = build_report(REPO / "registry.yaml", db_path)
        text = "\n".join(lines)
        self.assertEqual(ec, 0)
        self.assertIn("ROLE: PLANNER  |  status: NO_PICK  |  cost: tps_first\n", text)
        self.assertIn("  NO PICK -- superseded by planner_v2 NO PICK (blind audit 2026-11-13)\n", text)
        self.assertEqual(text.count("  NO PICK -- no model cleared the floor. See notes."), 2, "planner_v2 + critic")


class TestRegistryGuards(unittest.TestCase):
    def test_coder_hard_v3_is_not_in_registry_and_agents_says_so(self):
        """NOTES section 31: coder_hard_v3 must never be a registry role or run_id (the generic rule would pick phi4:14b)."""
        reg = yaml.safe_load((REPO / "registry.yaml").read_text(encoding="utf-8"))
        self.assertNotIn("coder_hard_v3", reg["roles"])
        for name, cfg in reg["roles"].items():
            ids = list(cfg.get("run_ids") or []) + list(cfg.get("previous_run_ids") or [])
            self.assertNotIn(V3_RUN_ID, ids, name)
        agents = (REPO / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("Do not add coder_hard_v3 to registry.yaml as a role or run_id", agents)

    def test_agents_md_states_planner_no_pick_and_the_new_cli(self):
        agents = (REPO / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("legacy `planner` NO_PICK (superseded by planner_v2, 2026-11-24)", agents)
        self.assertNotIn("legacy `planner` PROVISIONAL", agents)
        layout = next(l for l in agents.splitlines() if l.startswith("- `recommend.py`"))
        for part in ("`--format text|md|json`", "`--out FILE`", "`/api/show`", "CLI only", "coder_hard_v3",
                     "display only"):
            self.assertIn(part, layout)

    def test_agents_md_describes_fits_and_excluded_roles(self):
        agents = (REPO / "AGENTS.md").read_text(encoding="utf-8")
        layout = next(l for l in agents.splitlines() if l.startswith("- `recommend.py`"))
        for part in ("`fits`", "computed over the picks only", "null when there are no picks or VRAM data is incomplete",
                     "`fits_reason`", "`excluded_roles`", "NO_PICK or ERROR"):
            self.assertIn(part, layout)

    def test_planner_v1_is_no_pick_and_leaves_the_combination(self):
        """2026-11-24: planner v1 superseded by planner_v2 NO PICK; gemma4:e4b no longer counts toward VRAM."""
        reg = yaml.safe_load((REPO / "registry.yaml").read_text(encoding="utf-8"))
        planner = reg["roles"]["planner"]
        self.assertEqual(planner["status"], "NO_PICK")
        self.assertTrue(planner["notes"].startswith("Superseded by planner_v2 NO PICK (blind audit 2026-11-13); "
                                                    "2026-11-24 decision."))
        self.assertIn("gemma4:e4b 13/15", planner["best_candidate_seen"])
        with tempfile.TemporaryDirectory() as tmp:  # cleanup fails on Windows if build_report leaves the DB open
            db_path = Path(tmp) / "r.db"
            db = open_db(db_path)
            hw = insert_hw(db)
            for t in range(12):
                for r in range(3):
                    insert_row(db, run_id=reg["roles"]["coder"]["run_ids"][0], role_id="coder_hard_v2",
                               model="qwen3.5:9b", task_id=f"t{t}", run=r, passed=1, vram_gpu_mb=6607, hw_id=hw)
            db.close()
            lines, out, ec = build_report(REPO / "registry.yaml", db_path)
        text = "\n".join(lines)
        self.assertEqual(ec, 0)
        self.assertIsNone(out["roles"]["planner"]["pick"])
        self.assertIn("ROLE: PLANNER  |  status: NO_PICK", text)
        self.assertIn("    planner       NO PICK", text)
        self.assertEqual(out["combination_fit"]["default_total_mb"], 6607)


class TestBlenderSceneNoPick(unittest.TestCase):
    def test_report_shows_the_closed_role_with_its_reason(self):
        """Section 60.R: best model 26/60, floor 30. The entry must stay NO_PICK and match the frozen pack."""
        import hashlib
        cfg = yaml.safe_load((REPO / "registry.yaml").read_text(encoding="utf-8"))["roles"]["blender_scene"]
        raw = (REPO / "role_packs/blender_scene_v3/role.yaml").read_bytes()
        self.assertTrue(cfg["run_ids"][0].endswith(hashlib.sha256(raw).hexdigest()[:8]))
        floor_hits = yaml.safe_load(raw)["scoring"]["floor_hits"]
        self.assertEqual(cfg["floor"] * cfg["n_tasks_expected"], floor_hits)
        with tempfile.TemporaryDirectory() as tmp:  # cleanup fails on Windows if build_report leaves the DB open
            db_path = Path(tmp) / "r.db"
            db = open_db(db_path)
            insert_hw(db)
            db.close()
            lines, out, ec = build_report(REPO / "registry.yaml", db_path)
        self.assertEqual(ec, 0)
        self.assertEqual((out["roles"]["blender_scene"]["status"], out["roles"]["blender_scene"]["pick"]), ("NO_PICK", None))
        self.assertIn("blender_scene", out["combination_fit"]["excluded_roles"])
        self.assertIn(f"  NO PICK -- {cfg['no_pick_reason']}", lines)


class TestOllamaUrls(unittest.TestCase):
    def test_hardware_and_fit_check_use_ipv4_loopback_and_runner_is_untouched(self):
        """hardware.py and fit_check.py call 127.0.0.1 (no ::1 fallback delay); runner.py stays pinned on localhost."""
        import fit_check
        import hardware
        import runner
        self.assertEqual(hardware.OLLAMA, "http://127.0.0.1:11434")
        self.assertEqual(fit_check.OLLAMA_API, "http://127.0.0.1:11434")
        self.assertEqual(runner.OLLAMA, "http://localhost:11434")


class ShippedScores(unittest.TestCase):
    """runs/scores.sql, which a copy without runs/results.db uses."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        (self.dir / "scores.sql").write_bytes(recommend.SCORES_SQL.read_bytes())
        for name, file in (("DB_PATH", "results.db"), ("SCORES_SQL", "scores.sql")):
            p = patch.object(recommend, name, self.dir / file)
            p.start()
            self.addCleanup(p.stop)
        self.registry = yaml.safe_load(recommend.REGISTRY_PATH.read_text(encoding="utf-8"))

    def test_the_full_report_works_without_results_db(self):
        _, report, code = recommend.build_report()
        self.assertEqual(code, 0)
        self.assertFalse(recommend.DB_PATH.exists())
        for name, cfg in self.registry["roles"].items():
            if cfg["status"] == "FINAL":
                self.assertEqual(report["roles"][name]["pick"], cfg["declared_pick"], name)
        self.assertEqual(recommend.validated_picks(report)["coder"], "qwen3.5:9b")

    def test_every_registered_run_is_there_and_no_reply_is(self):
        with contextlib.closing(sqlite3.connect(recommend.scores_db())) as db:
            shipped = {r[0] for r in db.execute("SELECT DISTINCT run_id FROM run_logs")}
            self.assertEqual(shipped, set(recommend.shipped_run_ids(self.registry)),
                             "run scripts/export_scores.py after a registry change")
            self.assertEqual(db.execute("SELECT COUNT(output), COUNT(check_detail) FROM run_logs").fetchone(), (0, 0))

    def test_results_db_is_used_only_when_it_holds_the_registered_runs(self):
        with contextlib.closing(open_db(recommend.DB_PATH)) as db:  # someone's own first run
            self.assertEqual(recommend.scores_db(), self.dir / "scores.db")
            db.execute("INSERT INTO run_logs (role_id, model, task_id, run, passed, run_id) "
                       "VALUES ('r', 'm', 't', 1, 1, ?)", (self.registry["roles"]["coder"]["run_ids"][0],))
            db.commit()
            self.assertEqual(recommend.scores_db(), recommend.DB_PATH)
        recommend.DB_PATH.with_name("empty.db").write_bytes(b"")
        with patch.object(recommend, "DB_PATH", self.dir / "empty.db"):
            self.assertEqual(recommend.scores_db(), self.dir / "scores.db")


if __name__ == "__main__":
    unittest.main(verbosity=2)
