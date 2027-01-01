"""tests/test_llmfit_wrap.py -- optional llmfit estimates (section 51). No model calls, no llmfit needed.

Run: python3 tests/test_llmfit_wrap.py
"""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml

import llmfit_wrap as lw
from recommend import build_report
from store import open_db

# Trimmed from `llmfit --json plan "Qwen/Qwen3-Embedding-4B" --context 1024 --quant Q4_K_M` (llmfit 1.1.22).
PLAN = {
    "estimate_notice": "Estimate-based output",
    "model_name": "Qwen/Qwen3-Embedding-4B", "context": 1024, "quantization": "Q4_K_M",
    "minimum": {"vram_gb": 2.97325411488, "ram_gb": 8.0, "cpu_cores": 4},
    "recommended": {"vram_gb": 3.7, "ram_gb": 12.0, "cpu_cores": 8},
    "run_paths": [
        {"path": "gpu", "feasible": True, "minimum": {"vram_gb": 2.97325411488}, "recommended": {"vram_gb": 3.7},
         "estimated_tps": 78.77120234326347, "fit_level": "Perfect"},
        {"path": "cpu_only", "feasible": True, "minimum": {"vram_gb": None}, "recommended": {"vram_gb": None},
         "estimated_tps": 6.0, "fit_level": "Marginal"},
    ],
}
NAMES = {"qwen3-embedding:4b": "Qwen/Qwen3-Embedding-4B"}


def fake_runner(calls):
    def run(argv):
        calls.append(argv)
        if argv == ["--version"]:
            return "llmfit 1.1.22\n"
        if argv[0] == "plan" and argv[1] == "Qwen/Qwen3-Embedding-4B":
            d = dict(PLAN, context=int(argv[3]), quantization=argv[5])
            return json.dumps(d)
        return json.dumps({"error": {"kind": "model_not_found"}})
    return run


def missing_runner(argv):
    return None


class Parse(unittest.TestCase):
    def test_gib_to_mib(self):
        self.assertEqual(lw.gib_to_mb(16.0), 16384)
        self.assertEqual(lw.gib_to_mb(None), None)

    def test_parse_plan_takes_gpu_path(self):
        p = lw.parse_plan(json.dumps(PLAN))
        self.assertEqual(p["min_vram_mb"], 3045)
        self.assertEqual(p["rec_vram_mb"], 3789)
        self.assertEqual(p["fit_level"], "Perfect")
        self.assertEqual(p["num_ctx"], 1024)

    def test_parse_plan_rejects_errors_and_garbage(self):
        self.assertIsNone(lw.parse_plan(json.dumps({"error": {"kind": "model_not_found"}})))
        self.assertIsNone(lw.parse_plan("not json"))
        self.assertIsNone(lw.parse_plan(None))

    def test_version(self):
        self.assertEqual(lw.version(fake_runner([])), "1.1.22")
        self.assertIsNone(lw.version(missing_runner))

    def test_estimate_needs_name_quant_and_ctx(self):
        calls = []
        run = fake_runner(calls)
        self.assertIsNone(lw.estimate("gemma4:e4b", 8192, "Q4_K_M", NAMES, run))
        self.assertIsNone(lw.estimate("qwen3-embedding:4b", 1024, None, NAMES, run))
        self.assertIsNone(lw.estimate("qwen3-embedding:4b", None, "Q4_K_M", NAMES, run))
        self.assertEqual(calls, [])
        e = lw.estimate("qwen3-embedding:4b", 1024, "Q4_K_M", NAMES, run)
        self.assertEqual(calls, [["plan", "Qwen/Qwen3-Embedding-4B", "--context", "1024", "--quant", "Q4_K_M", "--json"]])
        self.assertEqual(e["min_vram_mb"], 3045)

    def test_never_calls_bench_or_recommend(self):
        calls = []
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE hardware_profiles (id INTEGER PRIMARY KEY)")
        lw.snapshot(db, [("embedding", "qwen3-embedding:4b", 1024), ("ocr", "gemma4:e4b", 8192)], NAMES,
                    fake_runner(calls), lambda m: "Q4_K_M")
        self.assertFalse([c for c in calls if c and c[0] in ("bench", "recommend")])

    def test_names_file_is_valid(self):
        names = lw.load_names()
        self.assertEqual(names["gemma4:e4b"], "google/gemma-4-E4B-it")
        for tag, repo in names.items():
            self.assertIn("/", repo, tag)


def make_db(tmp: Path) -> Path:
    dbp = tmp / "results.db"
    db = open_db(dbp)
    db.execute("INSERT INTO hardware_profiles (collected_at, gpu_name, vram_mb, ram_gb, ollama_version) "
               "VALUES ('x', 'Test GPU', 16380, 32.0, '0')")
    for i in range(10):
        db.execute("INSERT INTO run_logs (run_id, role_id, model, task_id, run, passed, tps, load_ms, timed_out, "
                   "runner_commit, hw_profile_id, is_stub, vram_gpu_mb, num_ctx, output) "
                   "VALUES ('R1','embedding_v1','qwen3-embedding:4b',?,0,1,0,0,0,'abc1234',1,0,2801,1024,'')",
                   (f"t{i}",))
    db.commit()
    db.close()
    return dbp


def make_registry(tmp: Path) -> Path:
    reg = {"roles": {"embedding": {"run_ids": ["R1"], "status": "FINAL", "cost_rule": "vram_first",
                                   "is_critic": False, "floor": 0.5, "n_tasks_expected": 10}}}
    p = tmp / "registry.yaml"
    p.write_text(yaml.safe_dump(reg))
    return p


class Snapshot(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dbp = make_db(self.tmp)
        self.reg = make_registry(self.tmp)

    def test_missing_llmfit_stores_nothing_and_report_is_unchanged(self):
        before = build_report(self.reg, self.dbp)
        db = sqlite3.connect(str(self.dbp))
        res = lw.snapshot(db, [("embedding", "qwen3-embedding:4b", 1024)], NAMES, missing_runner, lambda m: "Q4_K_M")
        db.close()
        self.assertIsNone(res["version"])
        self.assertEqual(res["stored"], 0)
        after = build_report(self.reg, self.dbp)
        self.assertEqual(before[0], after[0])
        self.assertIsNone(after[1]["combination_fit"]["llmfit_estimates"])

    def test_report_shows_estimate_beside_measurement_and_pick_is_unchanged(self):
        lines0, rep0, code0 = build_report(self.reg, self.dbp)
        picks = lw.picks_from_report(rep0)
        self.assertEqual(picks, [("embedding", "qwen3-embedding:4b", 1024)])
        db = sqlite3.connect(str(self.dbp))
        res = lw.snapshot(db, picks, NAMES, fake_runner([]), lambda m: "Q4_K_M")
        db.close()
        self.assertEqual(res["stored"], 1)
        lines, rep, code = build_report(self.reg, self.dbp)
        self.assertEqual(code, code0)
        self.assertEqual(rep["roles"]["embedding"]["pick"], rep0["roles"]["embedding"]["pick"])
        self.assertEqual(rep["combination_fit"]["default_total_mb"], rep0["combination_fit"]["default_total_mb"])
        text = "\n".join(lines)
        self.assertIn("est 3045-3789 MB", text)
        self.assertIn("measured 2801 MB", text)
        self.assertIn("never used for a pick", text)
        e = rep["combination_fit"]["llmfit_estimates"]["embedding"]
        self.assertEqual((e["min_vram_mb"], e["rec_vram_mb"], e["llmfit_version"]), (3045, 3789, "1.1.22"))

    def test_unmapped_pick_is_skipped_with_reason(self):
        db = sqlite3.connect(str(self.dbp))
        res = lw.snapshot(db, [("ocr", "some:model", 8192)], NAMES, fake_runner([]), lambda m: "Q4_K_M")
        db.close()
        self.assertEqual(res["stored"], 0)
        self.assertEqual(res["skipped"], [("some:model", "no llmfit name in llmfit_names.yaml")])


if __name__ == "__main__":
    unittest.main()
