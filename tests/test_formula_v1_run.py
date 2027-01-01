"""tests/test_formula_v1_run.py -- run_formula_v1.py and analyze_formula_v1.py with a fake Ollama. No model calls.

Run: python3 tests/test_formula_v1_run.py
"""
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "experiments"))

import yaml

import analyze_formula_v1 as af
import formula_check
import run_formula_v1 as rf
import store

ROLE = yaml.safe_load((REPO / "roles/formula_v1.yaml").read_text(encoding="utf-8"))
ITEMS = [{"id": f"g{i:02d}", "accepted": [f"x^{{{i}}}+1"]} for i in range(10, 15)]
IMAGES = {it["id"]: "AAAA" for it in ITEMS}
av = af.av


class FakeChat:
    def __init__(self, mode="good", partial_gpu=False, thinking=False, timeout_on=None):
        self.mode, self.partial_gpu, self.thinking, self.timeout_on = mode, partial_gpu, thinking, timeout_on
        self.calls, self.bodies, self.current = 0, [], None

    def post(self, path, body, timeout=0):
        self.bodies.append(body)
        self.current = body["model"]
        it = ITEMS[self.calls % len(ITEMS)]
        self.calls += 1
        if self.timeout_on == it["id"]:
            raise socket.timeout("timed out")
        key = it["accepted"][0]
        answer = {"good": "$$ " + key + " $$", "doctags": "<formula>" + key + "</formula><end_of_utterance>",
                  "verbose": "The formula is $" + key + "$.", "bad": "x^2"}[self.mode]
        return {"message": {"content": answer, "thinking": "hmm" if self.thinking else ""},
                "done_reason": "stop", "eval_count": 5, "eval_duration": 1e9}

    def loaded(self):
        return {self.current: (500 if self.partial_gpu else 1000, 1000)} if self.current else {}


def patched(fake):
    return mock.patch.multiple(rf.rn, _post=fake.post, loaded=fake.loaded, unload_all=lambda: None,
                               gpu_used_mb=lambda: 1000)


class TestRunModel(unittest.TestCase):
    def test_each_model_gets_its_own_prompt(self):
        for model in ("gemma4:e4b", "qwen3-vl:8b-instruct", "ibm/granite-docling:258m"):
            fake = FakeChat()
            with patched(fake):
                res = rf.run_model(model, ROLE["models"][model], ITEMS, ROLE, IMAGES)
            self.assertEqual(res["passes"], 5, model)
            self.assertEqual(fake.bodies[0]["messages"][0]["content"], ROLE["models"][model]["prompt"])
            self.assertEqual(fake.bodies[0]["options"], ROLE["runtime"]["options"])

    def test_think_false_only_where_the_role_says(self):
        for model, fmt in ROLE["models"].items():
            fake = FakeChat()
            with patched(fake):
                rf.run_model(model, fmt, ITEMS[:1], ROLE, IMAGES)
            if model in ("gemma4:e4b", "qwen3.5:9b", "minicpm-v4.5:latest"):
                self.assertIs(fake.bodies[0]["think"], False, model)
            else:
                self.assertNotIn("think", fake.bodies[0], model)

    def test_doctags_answer_passes(self):
        with patched(FakeChat(mode="doctags")):
            res = rf.run_model("ibm/granite-docling:258m", ROLE["models"]["ibm/granite-docling:258m"], ITEMS, ROLE,
                               IMAGES)
        self.assertEqual(res["passes"], 5)

    def test_verbose_miss_timeout(self):
        with patched(FakeChat(mode="verbose")):
            res = rf.run_model("m", {"prompt": "p"}, ITEMS, ROLE, IMAGES)
        self.assertTrue(all(rf.failure_type(r) == "verbose" for r in res["results"].values()))
        with patched(FakeChat(mode="bad")):
            res = rf.run_model("m", {"prompt": "p"}, ITEMS, ROLE, IMAGES)
        self.assertTrue(all(rf.failure_type(r) == "miss" for r in res["results"].values()))
        with patched(FakeChat(timeout_on="g12")):
            res = rf.run_model("m", {"prompt": "p"}, ITEMS, ROLE, IMAGES)
        self.assertEqual((rf.failure_type(res["results"]["g12"]), res["passes"]), ("timeout", 4))

    def test_partial_gpu_and_thinking_are_errors(self):
        for fake in (FakeChat(partial_gpu=True), FakeChat(thinking=True)):
            with patched(fake), self.assertRaises(rf.rn.RunError):
                rf.run_model("m", {"prompt": "p", "think": False}, ITEMS, ROLE, IMAGES)


class TestRoleAndItems(unittest.TestCase):
    def test_guards(self):
        self.assertEqual(rf.main([]), 1)
        self.assertEqual(rf.main(["--go", "--smoke"]), 1)

    def test_items_load_and_match_pins(self):
        items = rf.ro.load_items(ROLE)
        self.assertEqual(len(items), 31)
        self.assertEqual(sum(i["id"].startswith("g") for i in items), 20)
        self.assertEqual(sum(i["id"].startswith("w") for i in items), 11)
        self.assertEqual([i["id"] for i in items[:3]], ["g01", "g02", "g03"])
        self.assertTrue(set(rf.SMOKE_ITEMS) <= {i["id"] for i in items})

    def test_every_accepted_form_scores_as_itself(self):
        for it in rf.ro.load_items(ROLE):
            for a in it["accepted"]:
                self.assertTrue(formula_check.normalise(a), (it["id"], a))
                self.assertTrue(formula_check.passes(a, it["accepted"]), (it["id"], a))

    def test_candidates_prompts_and_rule(self):
        self.assertEqual(list(ROLE["models"]), ["gemma4:e4b", "qwen3-vl:4b-instruct", "qwen3-vl:8b-instruct",
                                                "qwen3.5:9b", "minicpm-v4.5:latest", "ibm/granite-docling:258m"])
        inc, ch, floor = av.ae.role_parts(ROLE)
        self.assertEqual((inc, len(ch), floor), ("gemma4:e4b", 5, 16))  # 55.A: glm-ocr, deepseek-ocr out
        prompts = {m: f["prompt"] for m, f in ROLE["models"].items()}
        self.assertEqual(prompts["ibm/granite-docling:258m"], "<formula>")
        for m in ("gemma4:e4b", "qwen3-vl:4b-instruct", "qwen3-vl:8b-instruct", "qwen3.5:9b", "minicpm-v4.5:latest"):
            self.assertEqual(prompts[m], ROLE["shared_prompt"], m)
        for f in ROLE["models"].values():
            self.assertRegex(f["digest"], r"^[0-9a-f]{12}$")


class TestAnalyzer(unittest.TestCase):
    def _db(self, wins):
        db = store.open_db(Path(":memory:"))
        hw = store.save_hw(db, {"collected_at": "x", "gpu": {"name": "G", "vram_mb": 16380}})
        ids = av.ao.item_ids(ROLE)
        role_hash = rf.rn.sha16(rf.ROLE)
        for m in ROLE["models"]:
            k = wins.get(m, 12)
            res = {"results": {i: {"answer": "x", "passed": j < k, "verbose": False, "timed_out": False,
                                   "done_reason": "stop", "eval_count": 1, "tps": 1.0, "wall_s": 1.0}
                               for j, i in enumerate(ids)},
                   "size_vram_mb": 100, "size_mb": 100, "gpu_delta_mb": 1}
            rf.save_rows(db, hw, "R1", m, "d", role_hash, "abc1234", None, ROLE, res)
        return db, role_hash

    def test_rows_saved_under_own_role_then_analysed(self):
        db, role_hash = self._db({"gemma4:e4b": 14, "qwen3-vl:8b-instruct": 30})
        self.assertEqual([tuple(r) for r in db.execute("SELECT DISTINCT role_id, tier, extractor FROM run_logs")],
                         [("formula_v1", "formula_v1", "formula_check@abc1234")])
        passed, n, sizes, info = av.load(db, "R1", ROLE, role_hash, "formula_v1", "g")
        inc, ch, floor = av.ae.role_parts(ROLE)
        rep = av.ae.decide(passed, n, inc, ch, floor, sizes)
        self.assertEqual((n, rep["ceiling"], rep["k"]), (31, 28, 5))
        self.assertEqual(info["qwen3-vl:8b-instruct"]["generated"], 20)
        self.assertEqual(info["qwen3-vl:8b-instruct"]["real"], 10)

    def test_error_rows_refuse(self):
        db = store.open_db(Path(":memory:"))
        store.save_error(db, "R2", "gemma4:e4b", "*", 0, "boom")
        with self.assertRaises(SystemExit):
            av.load(db, "R2", ROLE, "x", "formula_v1", "g")


if __name__ == "__main__":
    unittest.main()
