"""tests/test_embedding_v1_run.py -- run_embedding_v1.py and analyze_embedding_v1.py with a fake Ollama.

No model calls, no Ollama needed.
Run: python3 tests/test_embedding_v1_run.py
"""
import sys
import unittest
import zlib
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "experiments"))

import yaml

import analyze_embedding_v1 as an
import run_embedding_v1 as rn
import store

ROLE = yaml.safe_load((REPO / "roles/embedding_v1.yaml").read_text(encoding="utf-8"))
INC, CHALLENGERS, FLOOR = an.role_parts(ROLE)
Q = [f"q{i:02d}" for i in range(1, 42)]


def sets(**passes):
    """passes per model given as counts: the first n query ids."""
    return {m: set(Q[:n]) for m, n in passes.items()}


class TestDecide(unittest.TestCase):
    def setUp(self):
        self.sizes = {m: 100 * (i + 1) for i, m in enumerate([INC] + CHALLENGERS)}

    def passed(self, inc, *ch):
        out = {INC: set(Q[:inc])}
        for m, n in zip(CHALLENGERS, ch):
            out[m] = set(Q[:n])
        return out

    def test_role_parts(self):
        self.assertEqual(INC, "nomic-embed-text:v1.5")
        self.assertEqual(len(CHALLENGERS), 4)
        self.assertEqual(FLOOR, 25)

    def test_clear_winner_is_picked(self):
        rep = an.decide(self.passed(25, 25, 25, 25, 36), 41, INC, CHALLENGERS, FLOOR, self.sizes)
        self.assertEqual(rep["pick"], CHALLENGERS[3])
        r = rep["models"][CHALLENGERS[3]]
        self.assertEqual((r["wins"], r["losses"]), (11, 0))
        self.assertTrue(r["eligible"])
        self.assertAlmostEqual(r["p_holm"], 4 * r["p_raw"])

    def test_tie_goes_to_the_smaller_model(self):
        rep = an.decide(self.passed(25, 25, 25, 36, 36), 41, INC, CHALLENGERS, FLOOR, self.sizes)
        self.assertEqual(rep["pick"], CHALLENGERS[2])  # smaller size than CHALLENGERS[3]

    def test_margin_needed(self):
        rep = an.decide(self.passed(30, 33, 0, 0, 0), 41, INC, CHALLENGERS, FLOOR, self.sizes)
        self.assertFalse(rep["models"][CHALLENGERS[0]]["conditions"]["margin"])  # 33 < 30 + 4
        self.assertEqual(rep["pick"], INC)

    def test_ceiling(self):
        rep = an.decide(self.passed(25, 37, 0, 0, 0), 41, INC, CHALLENGERS, FLOOR, self.sizes)
        self.assertTrue(rep["ceiling_hit"])
        self.assertEqual(rep["pick"], INC)

    def test_no_pick_when_incumbent_below_floor_and_nobody_eligible(self):
        rep = an.decide(self.passed(20, 22, 0, 0, 0), 41, INC, CHALLENGERS, FLOOR, self.sizes)
        self.assertIsNone(rep["pick"])
        self.assertIn("NO PICK", rep["decision"])

    def test_challenger_needs_the_floor(self):
        rep = an.decide(self.passed(10, 24, 0, 0, 0), 41, INC, CHALLENGERS, FLOOR, self.sizes)
        self.assertFalse(rep["models"][CHALLENGERS[0]]["conditions"]["floor"])
        self.assertIsNone(rep["pick"])


class FakeOllama:
    """Deterministic fake: a text's vector is a bag of hashed words, so a query and the chunk it copies match."""

    def __init__(self, drift=0.0, partial=False):
        self.drift, self.partial, self.seen, self.current = drift, partial, set(), None

    def vec(self, text):
        v = [0.0] * 512
        for w in text.lower().split():
            v[zlib.crc32(w.encode()) % 512] += 1.0
        return v

    def embed(self, model, inputs, options=None):
        self.current = model
        out = [self.vec(t) for t in inputs]
        if self.drift and all(t in self.seen for t in inputs):  # texts embedded before: the determinism re-check
            out = [[x + self.drift for x in v] for v in out]
        self.seen.update(inputs)
        return out, {"load_ms": 1.0, "prompt_eval_count": 10}

    def loaded(self):
        if not self.current:
            return {}
        return {self.current: (500 if self.partial else 1000, 1000)}


def patched(fake):
    return mock.patch.multiple(rn, embed=fake.embed, loaded=fake.loaded, unload_all=lambda: None,
                               gpu_used_mb=lambda: 1000)


CORPUS = [{"id": f"c{i}", "title": "t", "text": f"alpha{i} beta{i} gamma{i} delta{i}"} for i in range(40)]
QUERIES = [{"id": f"q{i}", "query": f"alpha{i} beta{i}", "relevant": [f"c{i}"]} for i in range(20)]
FMT = {"query": "search_query: {text}", "document": "search_document: {text}"}


class TestRunModel(unittest.TestCase):
    def test_scores_and_measures(self):
        fake = FakeOllama()
        with patched(fake):
            res = rn.run_model("m", FMT, CORPUS, QUERIES, 5)
        self.assertEqual(res["scored"]["n"], 20)
        self.assertEqual(res["scored"]["hits"], 20)
        self.assertEqual((res["size_mb"], res["drift"]), (0, 0.0))

    def test_drift_is_an_error(self):
        with patched(FakeOllama(drift=1e-3)), self.assertRaises(rn.RunError):
            rn.run_model("m", FMT, CORPUS, QUERIES, 5)

    def test_partial_gpu_is_an_error(self):
        with patched(FakeOllama(partial=True)), self.assertRaises(rn.RunError):
            rn.run_model("m", FMT, CORPUS, QUERIES, 5)


class TestUnloadAll(unittest.TestCase):
    def test_unloads_without_embed_then_waits_for_the_memory(self):
        """/api/embed reloaded the model at the default context, which made later GPU baselines too high."""
        up, calls = {"a": (1, 1), "b": (1, 1)}, []

        def post(path, body, timeout=None):
            calls.append(path)
            self.assertEqual((body["keep_alive"], body["prompt"]), (0, ""))
            up.pop(body["model"])

        with mock.patch.object(rn, "loaded", lambda: dict(up)), mock.patch.object(rn.runner, "_post", post), \
                mock.patch.object(rn, "_post", side_effect=AssertionError("unload must use runner.unload_model")), \
                mock.patch.object(rn.runner, "wait_for_unload", lambda: calls.append(f"wait, {len(up)} loaded")):
            rn.unload_all()
        self.assertEqual(calls, ["/api/generate", "/api/generate", "wait, 0 loaded"])


class TestGuards(unittest.TestCase):
    def test_no_go_refused(self):
        self.assertEqual(rn.main([]), 1)

    def test_smoke_needs_a_scratch_db(self):
        self.assertEqual(rn.main(["--go", "--smoke"]), 1)
        self.assertEqual(rn.main(["--go", "--smoke", "--scratch-db", str(store.DB_PATH)]), 1)

    def test_pins_pass_on_the_frozen_files(self):
        corpus, queries = rn.check_pins(ROLE)
        self.assertEqual((len(corpus), len(queries)), (563, 41))

    def test_digest_mismatch_refused(self):
        have = {m: f["digest"] for m, f in ROLE["models"].items()}
        rn.check_digests(ROLE, have)
        have["qwen3-embedding:4b"] = "000000000000"
        with self.assertRaises(rn.RunError):
            rn.check_digests(ROLE, have)

    def test_every_model_pinned(self):
        self.assertTrue(all(f.get("digest") for f in ROLE["models"].values()))


class TestEndToEnd(unittest.TestCase):
    def test_rows_saved_then_analysed(self):
        db = store.open_db(Path(":memory:"))
        hw = store.save_hw(db, {"collected_at": "x", "gpu": {"name": "G", "vram_mb": 16380}, "ram_gb": 34.1})
        queries = [{"id": q, "query": q, "relevant": ["c0"]} for q in Q]
        role_hash = rn.sha16(rn.ROLE)
        for i, m in enumerate(ROLE["models"]):
            n = 25 if m == INC else (36 if i == 4 else 20)
            per = {q: {"hit": j < n, "rank": 1 if j < n else 9} for j, q in enumerate(Q)}
            res = {"scored": {"per_query": per}, "rankings": {q: ["c0"] for q in Q}, "load_ms": 1.0,
                   "size_vram_mb": 100 * (i + 1), "size_mb": 100 * (i + 1), "gpu_delta_mb": 1, "wall_s": 2.0}
            rn.save_rows(db, hw, "R1", m, "d", role_hash, "abc1234", None, queries, 5, res)
        with mock.patch.object(an.embed_check, "load_queries", return_value=queries):
            passed, n, sizes = an.load(db, "R1", ROLE, role_hash)
        rep = an.decide(passed, n, INC, CHALLENGERS, FLOOR, sizes)
        self.assertEqual(rep["pick"], list(ROLE["models"])[4])

    def test_error_rows_refuse_analysis(self):
        db = store.open_db(Path(":memory:"))
        store.save_error(db, "R2", INC, "*", 0, "boom")
        with self.assertRaises(SystemExit):
            an.load(db, "R2", ROLE, "x")


if __name__ == "__main__":
    unittest.main()
