"""tests/test_vqa_v1_run.py -- run_vqa_v1.py and analyze_vqa_v1.py with a fake Ollama. No model calls.

Run: python3 tests/test_vqa_v1_run.py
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

import analyze_vqa_v1 as av
import run_vqa_v1 as rv
import store
import vqa_check

ROLE = yaml.safe_load((REPO / "roles/vqa_v1.yaml").read_text(encoding="utf-8"))
ITEMS = [{"id": f"v{i:02d}", "question": f"Q{i}?", "accepted": [str(i), f"n{i}"]} for i in range(1, 6)]
IMAGES = {it["id"]: "AAAA" for it in ITEMS}
needs_real = unittest.skipUnless((REPO / "tasks/vqa_v1/real.yaml").exists(),
                                 "needs the 15 vqa_v1 pictures (not in the public copy)")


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
        answer = {"good": f"**{it['accepted'][0]}.**", "verbose": f"The answer is {it['accepted'][0]}.",
                  "bad": "no idea"}[self.mode]
        return {"message": {"content": answer, "thinking": "hmm" if self.thinking else ""},
                "done_reason": "stop", "eval_count": 5, "eval_duration": 1e9}

    def loaded(self):
        return {self.current: (500 if self.partial_gpu else 1000, 1000)} if self.current else {}


def patched(fake):
    return mock.patch.multiple(rv.rn, _post=fake.post, loaded=fake.loaded, unload_all=lambda: None,
                               gpu_used_mb=lambda: 1000)


class TestRunModel(unittest.TestCase):
    def test_prompt_is_question_plus_instruction_and_think_false_sent(self):
        fake = FakeChat()
        with patched(fake):
            res = rv.run_model("qwen3.5:9b", ROLE["models"]["qwen3.5:9b"], ITEMS, ROLE, IMAGES)
        self.assertEqual(res["passes"], 5)
        self.assertEqual(fake.bodies[0]["messages"][0]["content"], "Q1?\n" + ROLE["answer_instruction"])
        self.assertIs(fake.bodies[0]["think"], False)
        self.assertEqual(fake.bodies[0]["options"], ROLE["runtime"]["options"])

    def test_no_think_field_for_qwen3_vl(self):
        fake = FakeChat()
        with patched(fake):
            rv.run_model("qwen3-vl:8b-instruct", ROLE["models"]["qwen3-vl:8b-instruct"], ITEMS, ROLE, IMAGES)
        self.assertNotIn("think", fake.bodies[0])

    def test_verbose_answers_fail_and_are_labelled(self):
        with patched(FakeChat(mode="verbose")):
            res = rv.run_model("m", {}, ITEMS, ROLE, IMAGES)
        self.assertEqual(res["passes"], 0)
        self.assertTrue(all(rv.failure_type(r) == "verbose" for r in res["results"].values()))

    def test_wrong_answer_is_a_miss(self):
        with patched(FakeChat(mode="bad")):
            res = rv.run_model("m", {}, ITEMS, ROLE, IMAGES)
        self.assertTrue(all(rv.failure_type(r) == "miss" for r in res["results"].values()))

    def test_timeout_is_a_fail(self):
        with patched(FakeChat(timeout_on="v03")):
            res = rv.run_model("m", {}, ITEMS, ROLE, IMAGES)
        self.assertEqual(rv.failure_type(res["results"]["v03"]), "timeout")
        self.assertEqual(res["passes"], 4)

    def test_partial_gpu_and_thinking_are_errors(self):
        for fake in (FakeChat(partial_gpu=True), FakeChat(thinking=True)):
            with patched(fake), self.assertRaises(rv.rn.RunError):
                rv.run_model("m", {"think": False}, ITEMS, ROLE, IMAGES)


class TestRoleAndItems(unittest.TestCase):
    def test_guards(self):
        self.assertEqual(rv.main([]), 1)
        self.assertEqual(rv.main(["--go", "--smoke"]), 1)

    @needs_real
    def test_items_load_and_match_pins(self):
        items = rv.ro.load_items(ROLE)
        self.assertEqual(len(items), 40)
        self.assertEqual(sum(i["id"].startswith("v") for i in items), 25)
        self.assertEqual(sum(i["id"].startswith("r") for i in items), 15)
        self.assertTrue(set(rv.SMOKE_ITEMS) <= {i["id"] for i in items})

    @needs_real
    def test_every_accepted_answer_scores_as_itself(self):
        for it in rv.ro.load_items(ROLE):
            self.assertTrue(it["question"].strip(), it["id"])
            for a in it["accepted"]:
                self.assertTrue(vqa_check.passes(a, it["accepted"]), (it["id"], a))

    def test_candidates_and_rule(self):
        self.assertEqual(list(ROLE["models"]), ["gemma4:e4b", "qwen3-vl:4b-instruct", "qwen3-vl:8b-instruct",
                                                "qwen3.5:9b", "minicpm-v4.5:latest"])
        self.assertEqual(ROLE["models"]["gemma4:e4b"]["role"], "incumbent")
        for m in ("gemma4:e4b", "qwen3.5:9b", "minicpm-v4.5:latest"):
            self.assertIs(ROLE["models"][m]["think"], False)
        self.assertEqual(ROLE["scoring"]["floor_hits"], 20)


class TestAnalyzer(unittest.TestCase):
    @needs_real
    def test_rows_saved_then_analysed(self):
        db = store.open_db(Path(":memory:"))
        hw = store.save_hw(db, {"collected_at": "x", "gpu": {"name": "G", "vram_mb": 16380}})
        ids = av.ao.item_ids(ROLE)
        role_hash = rv.rn.sha16(rv.ROLE)
        wins = {"gemma4:e4b": 22, "qwen3.5:9b": 33}
        for m in ROLE["models"]:
            k = wins.get(m, 18)
            res = {"results": {i: {"answer": "x", "passed": j < k, "verbose": False, "timed_out": False,
                                   "done_reason": "stop", "eval_count": 1, "tps": 1.0, "wall_s": 1.0}
                               for j, i in enumerate(ids)},
                   "size_vram_mb": 100, "size_mb": 100, "gpu_delta_mb": 1}
            rv.save_rows(db, hw, "R1", m, "d", role_hash, "abc1234", None, ROLE, res)
        passed, n, sizes, info = av.load(db, "R1", ROLE, role_hash)
        inc, ch, floor = av.ae.role_parts(ROLE)
        rep = av.ae.decide(passed, n, inc, ch, floor, sizes)
        self.assertEqual((n, rep["ceiling"]), (40, 36))
        self.assertEqual(rep["pick"], "qwen3.5:9b")
        self.assertEqual(info["qwen3.5:9b"]["generated"] + info["qwen3.5:9b"]["real"], 33)

    @needs_real
    def test_error_rows_refuse(self):
        db = store.open_db(Path(":memory:"))
        store.save_error(db, "R2", "gemma4:e4b", "*", 0, "boom")
        with self.assertRaises(SystemExit):
            av.load(db, "R2", ROLE, "x")


if __name__ == "__main__":
    unittest.main()
