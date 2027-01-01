"""Tests for experiments/analyze_coder_hard_v3.py on synthetic rows with hand-checked answers. No model calls.

Hand-checked exact two-sided sign test values: 6-0 0.03125, 7-0 0.015625, 8-0 0.0078, 8-1 0.0391, 9-1 0.0215,
10-1 0.0117. Holm first step: 0.05/3 = 0.0167 (k = 3), 0.05/2 = 0.025 (k = 2)."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import store  # noqa: E402
import analyze_coder_hard_v3 as an  # noqa: E402

NINE, QC, PHI, COD = "qwen3.5:9b", "qwen2.5-coder:14b", "phi4:14b", "codestral:22b"
TASKS = [f"w{b}_{i:02d}" for b in (3, 4, 5) for i in range(10)]
BATCH = {t: f"work{t[1]}hard" for t in TASKS}
COMMON = ["w3_00", "w3_01", "w3_02", "w3_03", "w3_04", "w4_00", "w4_01", "w4_02", "w4_03", "w4_04"]
WIN_POOL = [f"w4_{i:02d}" for i in range(5, 10)] + [f"w5_{i:02d}" for i in range(9)]  # never work3hard


def scenario(spec: dict, nine_only=(), k=3, batch_of=None) -> dict:
    """spec[challenger] = (wins, loss tasks). The 9b passes COMMON + nine_only; a challenger passes COMMON + its
    wins (from WIN_POOL) and not its loss tasks (which must be in nine_only). Unlisted challengers copy the 9b."""
    batch_of = batch_of or BATCH
    nine = set(COMMON) | set(nine_only)
    counts = {NINE: {t: (2 if t == "w3_00" else 3) if t in nine else (1 if t == "w5_09" else 0) for t in batch_of}}
    for c in [QC, PHI, COD][:k]:
        wins, losses = spec.get(c, (0, ()))
        passing = (nine - set(losses)) | set(WIN_POOL[:wins])
        counts[c] = {t: 3 if t in passing else 0 for t in batch_of}
    return an.decide(counts, batch_of)


class SignAndHolm(unittest.TestCase):
    def test_sign_test_values(self):
        for (w, l), p in {(6, 0): 0.03125, (7, 0): 0.015625, (8, 1): 0.0390625, (9, 1): 0.021484375,
                          (10, 1): 0.01171875, (0, 0): 1.0}.items():
            self.assertAlmostEqual(an.sign_test_p(w, l), p, places=9, msg=f"{w}-{l}")

    def test_holm_stops_at_first_non_rejection(self):
        rejected, adjusted = an.holm({"a": 0.01, "b": 0.03, "c": 0.02})
        self.assertEqual(rejected, {"a": True, "c": True, "b": True})   # 0.01<0.0167, 0.02<0.025, 0.03<0.05
        rejected, _ = an.holm({"a": 0.01, "b": 0.02, "c": 0.04})
        self.assertEqual(rejected, {"a": True, "b": True, "c": True})
        rejected, _ = an.holm({"a": 0.02, "b": 0.001, "c": 0.04})
        self.assertEqual(rejected, {"b": True, "a": True, "c": True})
        rejected, _ = an.holm({"a": 0.03, "b": 0.001, "c": 0.01})
        self.assertEqual(rejected, {"b": True, "c": True, "a": True})
        rejected, _ = an.holm({"a": 0.03, "b": 0.001, "c": 0.04})
        self.assertEqual(rejected, {"b": True, "a": False, "c": False}, "0.03 >= 0.025 stops; 0.04 is not tested")


class Decision(unittest.TestCase):
    def test_7_0_passes_at_k3(self):
        r = scenario({QC: (7, ())})
        self.assertEqual((r["models"][QC]["discordant_wins"], r["models"][QC]["discordant_losses"]), (7, 0))
        self.assertTrue(r["models"][QC]["eligible"])
        self.assertEqual(r["pick"], QC)

    def test_6_0_fails(self):
        r = scenario({QC: (6, ())})
        self.assertFalse(r["models"][QC]["conditions"]["holm"])
        self.assertEqual(r["pick"], NINE)

    def test_10_1_passes_at_k3(self):
        r = scenario({QC: (10, ("w5_09",))}, nine_only=("w5_09",))
        self.assertEqual((r["models"][QC]["discordant_wins"], r["models"][QC]["discordant_losses"]), (10, 1))
        self.assertTrue(r["models"][QC]["eligible"])

    def test_9_1_fails_at_k3_and_passes_at_k2(self):
        spec = {QC: (9, ("w5_09",))}
        self.assertFalse(scenario(spec, nine_only=("w5_09",), k=3)["models"][QC]["eligible"])
        r2 = scenario(spec, nine_only=("w5_09",), k=2)
        self.assertEqual(r2["k"], 2)
        self.assertTrue(r2["models"][QC]["eligible"])
        self.assertEqual(r2["pick"], QC)

    def test_8_1_fails_at_k3(self):
        r = scenario({QC: (8, ("w5_09",))}, nine_only=("w5_09",))
        self.assertAlmostEqual(r["models"][QC]["p_raw"], 0.0390625)
        self.assertFalse(r["models"][QC]["eligible"])

    def test_dropped_tasks_rescale_floor_and_ceiling_but_not_margin(self):
        remaining = {t: b for t, b in BATCH.items() if t not in ("w5_05", "w5_06", "w5_07", "w5_08")}
        r = scenario({QC: (7, ())}, batch_of=remaining)
        self.assertEqual((r["n_tasks"], r["floor"], r["ceiling"]), (26, 8, 24))   # ceil(7.8), ceil(23.4)
        self.assertEqual(r["margin_needed"], r["models"][NINE]["tasks"] + 4)
        full = scenario({QC: (7, ())})
        self.assertEqual((full["floor"], full["ceiling"]), (9, 27))

    def test_margin_stays_absolute_with_8_tasks_dropped(self):
        drop = {"w3_05", "w3_06", "w3_07", "w3_08", "w3_09", "w5_07", "w5_08", "w5_09"}
        remaining = {t: b for t, b in BATCH.items() if t not in drop}
        r = scenario({QC: (3, ())}, batch_of=remaining)
        self.assertEqual((r["n_tasks"], r["floor"], r["ceiling"]), (22, 7, 20))   # ceil(6.6), ceil(19.8)
        self.assertEqual(r["models"][NINE]["tasks"], 10)
        self.assertEqual(r["margin_needed"], 14, "9b + 4, not 9b + ceil(4*22/30) = 9b + 3")
        self.assertEqual(r["models"][QC]["tasks"], 13)
        self.assertFalse(r["models"][QC]["conditions"]["margin"])

    def test_ceiling_at_27_of_30_means_no_change(self):
        top = {t: 3 for t in TASKS[:27]}
        counts = {NINE: {t: top.get(t, 0) for t in TASKS}}
        counts[QC] = dict(counts[NINE])
        counts[PHI] = dict(counts[NINE])
        counts[COD] = dict(counts[NINE])
        r = an.decide(counts, BATCH)
        self.assertTrue(r["ceiling_hit"])
        self.assertEqual(r["pick"], NINE)
        self.assertIn("ceiling", r["decision"])

    def test_work3hard_condition_fails_an_otherwise_eligible_challenger(self):
        r = scenario({QC: (10, ("w3_05",))}, nine_only=("w3_05",))
        cond = r["models"][QC]["conditions"]
        self.assertTrue(cond["holm"] and cond["more_wins"] and cond["margin"] and cond["floor"])
        self.assertFalse(cond["work3hard"])
        self.assertEqual(r["pick"], NINE)

    def test_tie_goes_to_lower_fit_check_delta(self):
        r = scenario({PHI: (7, ()), COD: (7, ())})
        self.assertTrue(r["models"][PHI]["eligible"] and r["models"][COD]["eligible"])
        self.assertEqual(r["pick"], PHI)   # 10388 < 13959
        self.assertEqual(scenario({QC: (7, ()), PHI: (7, ())})["pick"], QC)   # 10037 < 10388

    def test_two_eligible_most_tasks_wins(self):
        r = scenario({QC: (7, ()), COD: (8, ())})
        self.assertTrue(r["models"][QC]["eligible"] and r["models"][COD]["eligible"])
        self.assertEqual(r["pick"], COD)

    def test_two_of_three_is_a_task_pass_and_one_of_three_is_not(self):
        r = scenario({})
        self.assertEqual(r["models"][NINE]["tasks"], 10, "w3_00 at 2/3 counts, w5_09 at 1/3 does not")


class Load(unittest.TestCase):
    def _db(self, drop=None, mixed=False, missing=False) -> Path:
        path = Path(tempfile.mkdtemp()) / "a.db"
        db = store.open_db(path)
        import yaml
        role = yaml.safe_load((ROOT / "roles/coder_hard_v3.yaml").read_text(encoding="utf-8"))
        for m in [NINE, QC, PHI, COD]:
            for i, t in enumerate(role["tasks"]):
                for run in range(3):
                    if missing and m == COD and i == 0 and run == 2:
                        continue
                    store.save_run(db, None, role_id="coder_hard_v3", role_file_hash="h", model=m, model_digest="d",
                                   task_id=t["id"], run=run, passed=(i % 2 == 0), failure_type="x", check_detail=None,
                                   tps=1.0, load_ms=1.0, timed_out=False, vram_used_mb=None, temperature=0.2,
                                   think=False, runner_commit="c", driver_version=None, output="", run_id="R",
                                   sandbox="s", extractor="pipeline.extract_code@c2" if (mixed and m == PHI) else
                                   "pipeline.extract_code@c")
        if drop:
            store.save_dropped(db, "R", drop, "second ERROR")
        db.close()
        return path

    def _load(self, path):
        import sqlite3
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
            cwd = Path.cwd()
            try:
                import os
                os.chdir(ROOT)
                return an.load(db, "R")
            finally:
                os.chdir(cwd)

    def test_dropped_task_from_the_table_is_left_out_for_all_models(self):
        counts, batch_of, dropped = self._load(self._db(drop="bpe_encode"))
        self.assertEqual(dropped, {"bpe_encode"})
        self.assertEqual(len(batch_of), 29)
        self.assertTrue(all("bpe_encode" not in counts[m] for m in counts))

    def test_mixed_extractor_and_missing_blocks_are_refused(self):
        with self.assertRaises(SystemExit) as cm:
            self._load(self._db(mixed=True))
        self.assertIn("extractor", str(cm.exception))
        with self.assertRaises(SystemExit) as cm:
            self._load(self._db(missing=True))
        self.assertIn("incomplete blocks", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
