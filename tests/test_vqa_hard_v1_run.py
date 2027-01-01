"""tests/test_vqa_hard_v1_run.py -- run_vqa_hard_v1.py and analyze_vqa_hard_v1.py with a fake Ollama. No model calls.

Run: python3 tests/test_vqa_hard_v1_run.py
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "experiments"))

import yaml

import analyze_vqa_hard_v1 as ah
import run_vqa_hard_v1 as rh
import store
import vqa_check

ROLE = yaml.safe_load((REPO / "roles/vqa_hard_v1.yaml").read_text(encoding="utf-8"))
rv = rh.rv
av = ah.av


class TestRoleAndItems(unittest.TestCase):
    def test_guards(self):
        self.assertEqual(rh.main([]), 1)
        self.assertEqual(rh.main(["--go", "--smoke"]), 1)

    def test_items_load_and_match_pins(self):
        items = rv.ro.load_items(ROLE)
        self.assertEqual(len(items), 40)
        self.assertEqual(sum(i["id"].startswith("h") for i in items), 30)
        self.assertEqual(sum(i["id"].startswith("r") for i in items), 10)
        self.assertEqual(len({i["id"] for i in items}), 40)
        self.assertTrue(set(rh.SMOKE_ITEMS) <= {i["id"] for i in items})

    def test_every_accepted_answer_scores_as_itself_and_is_not_empty(self):
        for it in rv.ro.load_items(ROLE):
            self.assertTrue(it["question"].strip(), it["id"])
            for a in it["accepted"]:
                self.assertTrue(vqa_check.normalise(a), (it["id"], a))
                self.assertTrue(vqa_check.passes(a, it["accepted"]), (it["id"], a))

    @unittest.skipUnless((REPO / "tasks/vqa_v1/real.yaml").exists(),
                         "needs the 15 vqa_v1 pictures (not in the public copy)")
    def test_no_item_reused_from_vqa_v1(self):
        old = yaml.safe_load((REPO / "roles/vqa_v1.yaml").read_text(encoding="utf-8"))
        old_hashes = {i["sha256"] for i in rv.ro.load_items(old)}
        self.assertFalse(old_hashes & {i["sha256"] for i in rv.ro.load_items(ROLE)})

    def test_candidates_and_rule(self):
        self.assertEqual(list(ROLE["models"]), ["qwen3.5:9b", "qwen3-vl:4b-instruct", "qwen3-vl:8b-instruct",
                                                "minicpm-v4.5:latest"])
        inc, ch, floor = av.ae.role_parts(ROLE)
        self.assertEqual((inc, len(ch), floor), ("qwen3.5:9b", 3, 20))
        for m in ("qwen3.5:9b", "minicpm-v4.5:latest"):
            self.assertIs(ROLE["models"][m]["think"], False)
        for m in ("qwen3-vl:4b-instruct", "qwen3-vl:8b-instruct"):
            self.assertNotIn("think", ROLE["models"][m])
        old = yaml.safe_load((REPO / "roles/vqa_v1.yaml").read_text(encoding="utf-8"))
        for k in ("runtime", "answer_instruction", "scoring"):
            self.assertEqual(ROLE[k], old[k], k)
        for m, f in ROLE["models"].items():
            self.assertEqual(f["digest"], old["models"][m]["digest"], m)


class TestRunSharesVqaV1(unittest.TestCase):
    def test_main_passes_its_own_role(self):
        with mock.patch.object(rv, "main", return_value=7) as m:
            self.assertEqual(rh.main(["--go"]), 7)
        kw = m.call_args.kwargs
        self.assertEqual((kw["role_path"], kw["role_id"], kw["smoke_items"], kw["analyzer"]),
                         (rh.ROLE, "vqa_hard_v1", ("h01", "h15", "r02"), "analyze_vqa_hard_v1.py"))

    def test_vqa_v1_defaults_unchanged(self):
        import inspect
        sig = inspect.signature(rv.main).parameters
        self.assertEqual((sig["role_id"].default, sig["analyzer"].default), ("vqa_v1", "analyze_vqa_v1.py"))
        self.assertEqual(inspect.signature(av.load).parameters["gen_prefix"].default, "v")


class TestAnalyzer(unittest.TestCase):
    def _db(self, wins):
        db = store.open_db(Path(":memory:"))
        hw = store.save_hw(db, {"collected_at": "x", "gpu": {"name": "G", "vram_mb": 16380}})
        ids = av.ao.item_ids(ROLE)
        role_hash = rv.rn.sha16(rh.ROLE)
        for m in ROLE["models"]:
            k = wins.get(m, 18)
            res = {"results": {i: {"answer": "x", "passed": j < k, "verbose": False, "timed_out": False,
                                   "done_reason": "stop", "eval_count": 1, "tps": 1.0, "wall_s": 1.0}
                               for j, i in enumerate(ids)},
                   "size_vram_mb": 100, "size_mb": 100, "gpu_delta_mb": 1}
            rv.save_rows(db, hw, "R1", m, "d", role_hash, "abc1234", None, ROLE, res, "vqa_hard_v1")
        return db, role_hash

    def test_rows_saved_under_own_role_then_analysed(self):
        db, role_hash = self._db({"qwen3.5:9b": 20, "qwen3-vl:8b-instruct": 33})
        self.assertEqual([tuple(r) for r in db.execute("SELECT DISTINCT role_id, tier FROM run_logs")],
                         [("vqa_hard_v1", "vqa_hard_v1")])
        passed, n, sizes, info = av.load(db, "R1", ROLE, role_hash, "vqa_hard_v1", "h")
        inc, ch, floor = av.ae.role_parts(ROLE)
        rep = av.ae.decide(passed, n, inc, ch, floor, sizes)
        self.assertEqual((n, rep["ceiling"], rep["k"]), (40, 36, 3))
        self.assertEqual(rep["pick"], "qwen3-vl:8b-instruct")
        self.assertEqual(info["qwen3-vl:8b-instruct"]["generated"], 30)
        self.assertEqual(info["qwen3-vl:8b-instruct"]["real"], 3)

    def test_vqa_v1_rows_are_not_read_as_hard_rows(self):
        db, role_hash = self._db({})
        with self.assertRaises(SystemExit):
            av.load(db, "R1", ROLE, role_hash)  # default role_id vqa_v1: no rows

    def test_error_rows_refuse(self):
        db = store.open_db(Path(":memory:"))
        store.save_error(db, "R2", "qwen3.5:9b", "*", 0, "boom")
        with self.assertRaises(SystemExit):
            av.load(db, "R2", ROLE, "x", "vqa_hard_v1", "h")


if __name__ == "__main__":
    unittest.main()
