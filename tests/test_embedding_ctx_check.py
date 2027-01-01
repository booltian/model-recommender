"""tests/test_embedding_ctx_check.py -- the num_ctx option and the section 48 decision. No model calls.

Run: python3 tests/test_embedding_ctx_check.py
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "experiments"))

import run_embedding_ctx_check as cc
import run_embedding_v1 as rn

Q = [f"q{i:02d}" for i in range(1, 42)]


class TestEmbedOptions(unittest.TestCase):
    def bodies(self, options):
        sent = []

        def fake_post(path, body, timeout=0):
            sent.append(body)
            return {"embeddings": [[1.0] for _ in body["input"]], "load_duration": 0, "prompt_eval_count": 1}
        with mock.patch.object(rn, "_post", fake_post):
            rn.embed("m", ["a"] * 20, options)
        return sent

    def test_no_options_sends_none(self):  # the scored run's request is unchanged
        self.assertTrue(all("options" not in b for b in self.bodies(None)))

    def test_options_sent_on_every_batch(self):
        sent = self.bodies({"num_ctx": 1024})
        self.assertEqual(len(sent), 2)
        self.assertTrue(all(b["options"] == {"num_ctx": 1024} and b["truncate"] is False for b in sent))


def base(passed):
    return {q: {"passed": q in passed, "top": [f"c{q}"] * 5, "gpu_delta_mb": 8745, "size_mb": 8603} for q in Q}


def result(passed, delta, same_top=True):
    return {"scored": {"per_query": {q: {"hit": q in passed, "rank": 1} for q in Q}},
            "rankings": {q: ([f"c{q}"] * 5 if same_top else ["x"] * 5) for q in Q},
            "gpu_delta_mb": delta, "size_mb": 2000}


class TestDecide(unittest.TestCase):
    def test_budget(self):
        self.assertEqual(cc.BUDGET_MB, 8273)

    def test_adopt_when_same_passes_and_fits(self):
        p = set(Q[:36])
        rep = cc.decide(base(p), result(p, 3000), 5)
        self.assertTrue(rep["adopt"])
        self.assertEqual((rep["same_top5"], rep["passes"]), (41, (36, 36)))

    def test_keep_when_one_query_differs(self):
        rep = cc.decide(base(set(Q[:36])), result(set(Q[:35]) | {Q[40]}, 3000), 5)
        self.assertFalse(rep["adopt"])
        self.assertEqual((rep["gained"], rep["lost"]), ([Q[40]], [Q[35]]))

    def test_keep_when_over_budget_or_unknown(self):
        p = set(Q[:36])
        self.assertFalse(cc.decide(base(p), result(p, 8274), 5)["adopt"])
        self.assertFalse(cc.decide(base(p), result(p, None), 5)["adopt"])

    def test_top5_changes_are_information_only(self):
        p = set(Q[:36])
        rep = cc.decide(base(p), result(p, 3000, same_top=False), 5)
        self.assertTrue(rep["adopt"])
        self.assertEqual(rep["same_top5"], 0)


class TestGuards(unittest.TestCase):
    def test_no_go_refused(self):
        self.assertEqual(cc.main([]), 1)


if __name__ == "__main__":
    unittest.main()
