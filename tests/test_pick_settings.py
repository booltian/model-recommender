"""tests/test_pick_settings.py -- recommend.py's registry `pick_settings` (section 49). No model calls.

Run: python3 tests/test_pick_settings.py
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml

from recommend import build_report, pick_settings, validated_picks
from store import open_db


def add_hw(db):
    db.execute("INSERT INTO hardware_profiles (collected_at, gpu_name, vram_mb, ram_gb, ollama_version) "
               "VALUES ('x', 'Test GPU', 16380, 32.0, '0')")
    db.commit()


def add_row(db, run_id, model, task, passed, vram, num_ctx=None, role_id="embedding_v1"):
    db.execute("INSERT INTO run_logs (run_id, role_id, model, task_id, run, passed, tps, load_ms, timed_out, "
               "runner_commit, hw_profile_id, is_stub, vram_gpu_mb, num_ctx, output) "
               "VALUES (?,?,?,?,0,?,0,0,0,'abc1234',1,0,?,?,'')", (run_id, role_id, model, task, passed, vram, num_ctx))


SETTINGS = {"model": "big", "num_ctx": 1024, "run_id": "CTX", "refs": "test"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dbp = self.tmp / "results.db"
        db = open_db(self.dbp)
        add_hw(db)
        for i in range(10):
            add_row(db, "R1", "big", f"t{i}", 1, 8745)
            add_row(db, "R1", "small", f"t{i}", int(i < 5), 400)
            add_row(db, "CTX", "big", f"t{i}", 1, 2801, num_ctx=1024)
            add_row(db, "C1", "coder9b", f"c{i}", 1, 6607, num_ctx=8192, role_id="coder")
        db.commit()
        self.db = db

    def registry(self, settings):
        emb = {"run_ids": ["R1"], "status": "FINAL", "cost_rule": "vram_first", "is_critic": False,
               "floor": 0.6, "n_tasks_expected": 10}
        if settings is not None:
            emb["pick_settings"] = settings
        coder = {"run_ids": ["C1"], "status": "FINAL", "cost_rule": "vram_first", "is_critic": False,
                 "floor": 0.5, "n_tasks_expected": 10}
        p = self.tmp / "registry.yaml"
        p.write_text(yaml.safe_dump({"roles": {"coder": coder, "embedding": emb}}), encoding="utf-8")
        return p


class TestPickSettings(Base):
    def test_applied(self):
        s = pick_settings(self.db, SETTINGS, "big")
        self.assertEqual((s["applied"], s["vram_gpu_mb"], s["rows"]), (True, 2801, 10))

    def test_other_model_not_applied(self):
        s = pick_settings(self.db, SETTINGS, "small")
        self.assertFalse(s["applied"])
        self.assertIn("not the pick", s["reason"])

    def test_wrong_num_ctx_or_missing_run_not_applied(self):
        self.assertFalse(pick_settings(self.db, dict(SETTINGS, num_ctx=2048), "big")["applied"])
        self.assertFalse(pick_settings(self.db, dict(SETTINGS, run_id="NONE"), "big")["applied"])

    def test_none(self):
        self.assertIsNone(pick_settings(self.db, None, "big"))


class TestReport(Base):
    def test_combination_fit_uses_the_adopted_settings(self):
        lines, out, code = build_report(self.registry(SETTINGS), self.dbp)
        self.assertEqual(code, 0)
        emb = out["roles"]["embedding"]
        self.assertEqual(emb["pick"], "big")
        self.assertTrue(emb["pick_settings"]["applied"])
        self.assertEqual(out["combination_fit"]["default_total_mb"], 6607 + 2801)
        self.assertTrue(out["combination_fit"]["fits"])
        text = "\n".join(lines)
        self.assertIn("Pick settings: num_ctx 1024, 2801 MB", text)
        self.assertIn("embedding     big  (2801 MB, num_ctx 1024)", text)
        self.assertEqual(validated_picks(out), {"coder": "coder9b", "embedding": "big"})

    def test_without_settings_the_scored_figures_stand(self):
        _, out, _ = build_report(self.registry(None), self.dbp)
        self.assertEqual(out["combination_fit"]["default_total_mb"], 6607 + 8745)
        self.assertFalse(out["combination_fit"]["fits"])
        self.assertNotIn("pick_settings", out["roles"]["embedding"])


if __name__ == "__main__":
    unittest.main()
