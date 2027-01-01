"""tests/test_best_fit.py -- synthetic-DB tests for best_fit.py and recommend.py's best_fit block.

No model calls, no Ollama needed.
Run: python3 tests/test_best_fit.py
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml

import best_fit
from recommend import build_report, validated_picks
from store import open_db

HASH = "abcd1234abcd1234"
SANDBOX = "windows-appcontainer:py3.11.9"
TASKS = [f"t{i:02d}" for i in range(30)]
BATCH = {t: ("work3hard" if i < 10 else "work4hard" if i < 20 else "work5hard") for i, t in enumerate(TASKS)}


def role_file(tmp: Path) -> Path:
    p = tmp / "role.yaml"
    p.write_text(yaml.safe_dump({"tasks": [{"id": t, "description": f"{BATCH[t]}. task {t}"} for t in TASKS]}),
                 encoding="utf-8")
    return p


def add_hw(db, vram_mb: int = 16380) -> int:
    cur = db.execute("INSERT INTO hardware_profiles (collected_at, gpu_name, vram_mb, ram_gb, ollama_version) "
                     "VALUES (?,?,?,?,?)", ("2026-12-03T00:00:00Z", "Test GPU", vram_mb, 32.0, "0.0.0"))
    db.commit()
    return cur.lastrowid


def add_arm(db, run_id: str, model: str, passing: set, *, total_mb: int = 5000, on_gpu_mb=None,
            sandbox: str = SANDBOX, extractor: str = "pipeline.extract_code@aaa1111", hash_: str = HASH,
            runs=(0, 1, 2), tasks=TASKS, hw_id: int = 1, role_id: str = "tier") -> None:
    """3 runs per task; a task in `passing` passes runs 0 and 1 (2 of 3), every other task passes none."""
    for t in tasks:
        for run in runs:
            db.execute(
                "INSERT INTO run_logs (run_id, role_id, role_file_hash, model, task_id, run, passed, tps, wall_s, "
                "vram_used_mb, model_total_mb, sandbox, extractor, hw_profile_id, is_stub, runner_commit, output) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,'abc1234','')",
                (run_id, role_id, hash_, model, t, run, int(t in passing and run < 2), 30.0, 40.0,
                 total_mb if on_gpu_mb is None else on_gpu_mb, total_mb, sandbox, extractor, hw_id))
    db.commit()


def cfg(role: Path, candidates: list[dict], default=None) -> dict:
    return {"tier": "tier", "role_file": str(role), "role_file_hash": HASH, "engine": "Ollama", "refs": "test",
            "extractor_commits": ["aaa1111"], "default": default or {"model": "small", "run_id": "R1"},
            "candidates": candidates}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.role = role_file(self.tmp)
        self.db = open_db(Path(":memory:"))
        add_hw(self.db)
        add_arm(self.db, "R1", "small", set(TASKS[:6]))  # default: 6/30, all six in work3hard

    def block(self, candidates, vram=16380, headroom=1500):
        return best_fit.best_fit_block(self.db, cfg(self.role, candidates), vram, headroom)


class TestDecide(Base):
    def test_clear_winner_that_fits_is_the_best_fit(self):
        add_arm(self.db, "R2", "big", set(TASKS[:23]), total_mb=10744)
        b = self.block([{"model": "big", "run_id": "R2"}])
        self.assertTrue(b["available"], b.get("reason"))
        rep = b["report"]
        self.assertEqual(rep["pick"], "big")
        self.assertEqual((rep["models"]["big"]["discordant_wins"], rep["models"]["big"]["discordant_losses"]), (17, 0))
        self.assertTrue(rep["models"]["big"]["eligible"])

    def test_partial_gpu_load_does_not_fit(self):
        add_arm(self.db, "R2", "big", set(TASKS[:23]), total_mb=10744, on_gpu_mb=9000)
        rep = self.block([{"model": "big", "run_id": "R2"}])["report"]
        self.assertFalse(rep["models"]["big"]["fits"])
        self.assertEqual(rep["pick"], "small")

    def test_too_big_for_this_gpu_does_not_fit(self):
        add_arm(self.db, "R2", "big", set(TASKS[:23]), total_mb=10744)
        rep = self.block([{"model": "big", "run_id": "R2"}], vram=12000, headroom=1500)["report"]
        self.assertEqual(rep["available_mb"], 10500)
        self.assertFalse(rep["models"]["big"]["fits"])
        self.assertEqual(rep["pick"], "small")

    def test_below_margin_is_not_eligible(self):
        add_arm(self.db, "R2", "mid", set(TASKS[:9]), total_mb=8000)  # 9 < 6 + 4
        rep = self.block([{"model": "mid", "run_id": "R2"}])["report"]
        self.assertFalse(rep["models"]["mid"]["conditions"]["margin"])
        self.assertEqual(rep["pick"], "small")

    def test_first_batch_condition(self):
        add_arm(self.db, "R2", "big", set(TASKS[10:30]), total_mb=8000)  # 20 tasks, none in work3hard
        rep = self.block([{"model": "big", "run_id": "R2"}])["report"]
        self.assertFalse(rep["models"]["big"]["conditions"]["first_batch"])
        self.assertEqual(rep["pick"], "small")

    def test_ceiling_keeps_the_default(self):
        add_arm(self.db, "R2", "big", set(TASKS[:28]), total_mb=8000)  # 28 >= ceil(27*30/30) = 27
        rep = self.block([{"model": "big", "run_id": "R2"}])["report"]
        self.assertTrue(rep["ceiling_hit"])
        self.assertEqual(rep["pick"], "small")

    def test_tie_goes_to_the_smaller_model(self):
        add_arm(self.db, "R2", "big", set(TASKS[:23]), total_mb=12000)
        add_arm(self.db, "R3", "lean", set(TASKS[:23]), total_mb=9000)
        rep = self.block([{"model": "big", "run_id": "R2"}, {"model": "lean", "run_id": "R3"}])["report"]
        self.assertEqual(rep["k"], 2)
        self.assertEqual(rep["pick"], "lean")

    def test_holm_counts_every_listed_candidate(self):
        add_arm(self.db, "R2", "big", set(TASKS[:23]), total_mb=8000)
        add_arm(self.db, "R2", "other", set(TASKS[:5]), total_mb=8000)
        rep = self.block([{"model": "big", "run_id": "R2"}, {"model": "other", "run_id": "R2"}])["report"]
        p = rep["models"]["big"]["p_raw"]
        self.assertAlmostEqual(rep["models"]["big"]["p_holm"], 2 * p)


class TestRefusals(Base):
    def test_mixed_sandboxes_refused(self):
        add_arm(self.db, "R2", "big", set(TASKS[:23]), sandbox="docker:07d4824036af")
        b = self.block([{"model": "big", "run_id": "R2"}])
        self.assertFalse(b["available"])
        self.assertIn("sandbox", b["reason"])

    def test_unlisted_extractor_commit_refused(self):
        add_arm(self.db, "R2", "big", set(TASKS[:23]), extractor="pipeline.extract_code@bbb2222")
        b = self.block([{"model": "big", "run_id": "R2"}])
        self.assertFalse(b["available"])
        self.assertIn("bbb2222", b["reason"])

    def test_wrong_role_file_hash_refused(self):
        add_arm(self.db, "R2", "big", set(TASKS[:23]), hash_="ffff0000ffff0000")
        b = self.block([{"model": "big", "run_id": "R2"}])
        self.assertFalse(b["available"])
        self.assertIn("role file hash", b["reason"])

    def test_incomplete_block_refused(self):
        add_arm(self.db, "R2", "big", set(TASKS[:23]), runs=(0, 1))
        b = self.block([{"model": "big", "run_id": "R2"}])
        self.assertFalse(b["available"])
        self.assertIn("incomplete", b["reason"])

    def test_missing_rows_refused(self):
        b = self.block([{"model": "ghost", "run_id": "R9"}])
        self.assertFalse(b["available"])
        self.assertIn("ghost", b["reason"])

    def test_dropped_task_left_out_for_every_model(self):
        self.db.execute("INSERT INTO coder_v3_dropped (run_id, task_id, reason, at_utc) "
                        "VALUES ('R2', 't29', 'test', '2026-12-03T00:00:00Z')")
        add_arm(self.db, "R2", "big", set(TASKS[:23]), total_mb=8000)
        rep = self.block([{"model": "big", "run_id": "R2"}])["report"]
        self.assertEqual(rep["n_tasks"], 29)


class TestRecommendIntegration(Base):
    def registry(self, with_best_fit: bool = True) -> Path:
        coder = {"run_ids": ["R1"], "status": "FINAL", "cost_rule": "vram_first", "is_critic": False,
                 "floor": 0.0, "n_tasks_expected": 30}
        if with_best_fit:
            coder["best_fit"] = cfg(self.role, [{"model": "big", "run_id": "R2"}])
        p = self.tmp / "registry.yaml"
        p.write_text(yaml.safe_dump({"roles": {"coder": coder}}), encoding="utf-8")
        return p

    def report(self, with_best_fit: bool = True):
        add_arm(self.db, "R2", "big", set(TASKS[:23]), total_mb=10744)
        dbp = self.tmp / "results.db"
        disk = open_db(dbp)
        self.db.backup(disk)
        disk.close()
        return build_report(self.registry(with_best_fit), dbp)

    def test_best_fit_is_a_second_answer_and_never_the_pick(self):
        lines, output, code = self.report()
        self.assertEqual(code, 0)
        coder = output["roles"]["coder"]
        self.assertEqual(coder["pick"], "small")
        self.assertEqual(coder["best_fit_pick"], "big")
        self.assertEqual(validated_picks(output), {"coder": "small"})
        text = "\n".join(lines)
        self.assertIn("Fast default:   small", text)
        self.assertIn("Best that fits: big", text)
        self.assertIn("best_fit DECISION: big clears the bar", text)

    def test_measured_on_label(self):
        lines, output, _ = self.report(with_best_fit=False)
        self.assertEqual(output["measured_on"]["vram_sizes_mb"], [16380])
        self.assertIn("All results measured on Test GPU 16380 MB", "\n".join(lines))
        self.assertNotIn("best_fit", output["roles"]["coder"])

    def test_measured_on_counts_best_fit_runs(self):
        add_hw(self.db, vram_mb=8192)
        self.db.execute("UPDATE run_logs SET hw_profile_id = 2 WHERE run_id = 'R1'")
        lines, output, _ = self.report()
        self.assertEqual(output["measured_on"]["vram_sizes_mb"], [8192, 16380])


if __name__ == "__main__":
    unittest.main()
