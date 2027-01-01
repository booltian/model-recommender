"""tests/test_ocr_v1_run.py -- run_ocr_v1.py and analyze_ocr_v1.py with a fake Ollama. No model calls.

Run: python3 tests/test_ocr_v1_run.py
"""
import io
import socket
import sys
import urllib.error
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "experiments"))

import yaml

import analyze_ocr_v1 as ao
import probe_ocr_deepseek_prompt as pd
import run_ocr_v1 as ro
import store

ROLE = yaml.safe_load((REPO / "roles/ocr_v1.yaml").read_text(encoding="utf-8"))
ITEMS = [{"id": f"s{i:02d}", "text": f"alpha{i} beta{i} gamma{i} delta{i} epsilon{i}"} for i in range(1, 6)]
IMAGES = {it["id"]: "AAAA" for it in ITEMS}
REAL = REPO / "tasks/ocr_v1/real.yaml"
needs_real = unittest.skipUnless(REAL.exists(), "needs the 15 screenshots (not in the public copy)")


class FakeChat:
    """Answers with the expected text of the item whose position matches the call order, or a broken one."""

    def __init__(self, good=True, partial_gpu=False, thinking=False, timeout_on=None):
        self.good, self.partial_gpu, self.thinking, self.timeout_on = good, partial_gpu, thinking, timeout_on
        self.calls, self.bodies, self.current = 0, [], None

    def post(self, path, body, timeout=0):
        self.bodies.append(body)
        self.current = body["model"]
        it = ITEMS[self.calls % len(ITEMS)]
        self.calls += 1
        if self.timeout_on == it["id"]:
            raise socket.timeout("timed out")
        text = it["text"] if self.good else "nothing useful"
        return {"message": {"content": f"**{text}**", "thinking": "hmm" if self.thinking else ""},
                "done_reason": "stop", "eval_count": 20, "eval_duration": 1e9}

    def loaded(self):
        return {self.current: (500 if self.partial_gpu else 1000, 1000)} if self.current else {}


def patched(fake):
    return mock.patch.multiple(ro.rn, _post=fake.post, loaded=fake.loaded, unload_all=lambda: None,
                               gpu_used_mb=lambda: 1000)


class TestRunModel(unittest.TestCase):
    def test_good_answers_pass_and_markdown_is_ignored(self):
        fake = FakeChat()
        with patched(fake):
            res = ro.run_model("gemma4:e4b", ROLE["models"]["gemma4:e4b"], ITEMS, ROLE, IMAGES)
        self.assertEqual(res["passes"], 5)
        self.assertEqual(fake.bodies[0]["think"], False)                     # gemma4: think false sent
        self.assertEqual(fake.bodies[0]["options"], ROLE["runtime"]["options"])
        self.assertEqual(fake.bodies[0]["messages"][0]["images"], ["AAAA"])

    def test_no_think_field_for_models_without_it(self):
        fake = FakeChat()
        with patched(fake):
            ro.run_model("glm-ocr:latest", ROLE["models"]["glm-ocr:latest"], ITEMS, ROLE, IMAGES)
        self.assertNotIn("think", fake.bodies[0])
        self.assertEqual(fake.bodies[0]["messages"][0]["content"], "Text Recognition:")

    def test_wrong_answers_fail(self):
        with patched(FakeChat(good=False)):
            res = ro.run_model("m", {"prompt": "p"}, ITEMS, ROLE, IMAGES)
        self.assertEqual(res["passes"], 0)

    def test_timeout_is_a_fail_not_an_error(self):
        with patched(FakeChat(timeout_on="s03")):
            res = ro.run_model("m", {"prompt": "p"}, ITEMS, ROLE, IMAGES)
        r = res["results"]["s03"]
        self.assertEqual((r["timed_out"], r["passed"], r["answer"]), (True, False, ""))
        self.assertEqual(res["passes"], 4)

    def test_partial_gpu_and_thinking_are_errors(self):
        for fake in (FakeChat(partial_gpu=True), FakeChat(thinking=True)):
            with patched(fake), self.assertRaises(ro.rn.RunError):
                ro.run_model("m", {"prompt": "p"}, ITEMS, ROLE, IMAGES)


class TestAmendment50B(unittest.TestCase):
    def http_error(self, body):
        def post(path, b, timeout=0):
            raise urllib.error.HTTPError("u", 500, "x", {}, io.BytesIO(body))
        return post

    def test_repeat_limit_is_a_fail_row(self):
        with mock.patch.object(ro.rn, "_post", self.http_error(b'{"error":"prediction aborted, token repeat limit reached"}')):
            r = ro.ask("glm-ocr:latest", {"prompt": "p"}, "AAAA", {}, 1)
        self.assertEqual((r["answer"], r["done_reason"], r["timed_out"]), ("", "repeat_limit", False))

    def test_other_http_errors_still_stop_the_run(self):
        with mock.patch.object(ro.rn, "_post", self.http_error(b'{"error":"unknown model architecture"}')):
            with self.assertRaises(ro.rn.RunError):
                ro.ask("m", {"prompt": "p"}, "AAAA", {}, 1)

    def test_prompt_choice_rule(self):
        free, extract, ground = pd.PROMPTS
        self.assertEqual(pd.choose({free: [0.5, 0.95, 0.2], extract: [0.95, 0.95, 0.3], ground: [0.6, 0.7, 0.9]}, 0.9),
                         extract)                                   # most passes
        self.assertEqual(pd.choose({free: [0.95, 0.5, 0.5], extract: [0.95, 0.6, 0.5], ground: [0.1, 0.1, 0.1]}, 0.9),
                         extract)                                   # tie on passes -> higher mean F1
        self.assertEqual(pd.choose({free: [0.95, 0.5, 0.5], extract: [0.95, 0.5, 0.5], ground: [0.95, 0.5, 0.5]}, 0.9),
                         free)                                      # full tie -> the frozen prompt

    @needs_real
    def test_probe_images_are_outside_the_scored_set(self):
        probe = yaml.safe_load((REPO / "tasks/ocr_v1/probe.yaml").read_text(encoding="utf-8"))["items"]
        scored = {i["text"] for i in ro.load_items(ROLE)}
        self.assertEqual(len(probe), 3)
        self.assertTrue(all(p["text"] not in scored for p in probe))
        self.assertTrue(all(ro.rn.sha16(REPO / p["file"]) == p["sha256"] for p in probe))


class TestGuardsAndPins(unittest.TestCase):
    def test_no_go_and_smoke_guards(self):
        self.assertEqual(ro.main([]), 1)
        self.assertEqual(ro.main(["--go", "--smoke"]), 1)

    @needs_real
    def test_frozen_items_load_and_match_their_pins(self):
        items = ro.load_items(ROLE)
        self.assertEqual(len(items), 45)
        self.assertEqual(sum(i["id"].startswith("r") for i in items), 15)

    def test_a_changed_pin_is_refused(self):
        role = yaml.safe_load(yaml.safe_dump(ROLE))
        role["items"][0]["sha256"] = "0000000000000000"
        with self.assertRaises(ro.rn.RunError):
            ro.load_items(role)

    def test_every_model_pinned_and_prompted(self):
        self.assertEqual(len(ROLE["models"]), 5)
        self.assertNotIn("llama3.2-vision:11b", ROLE["models"])  # 50.A: cannot load on Ollama 0.40.17
        self.assertEqual(ROLE["models"]["qwen3-vl:4b-instruct"]["digest"], "84f7ed8042fa")
        self.assertTrue(all(f.get("digest") and f.get("prompt") for f in ROLE["models"].values()))


class TestAnalyzer(unittest.TestCase):
    @needs_real
    def test_rows_saved_then_analysed(self):
        db = store.open_db(Path(":memory:"))
        hw = store.save_hw(db, {"collected_at": "x", "gpu": {"name": "G", "vram_mb": 16380}})
        ids = ao.item_ids(ROLE)
        role_hash = ro.rn.sha16(ro.ROLE)
        wins = {"gemma4:e4b": 25, "qwen3-vl:8b-instruct": 38}
        for m in ROLE["models"]:
            n = wins.get(m, 20)
            res = {"results": {i: {"answer": "x", "passed": j < n, "timed_out": False, "done_reason": "stop",
                                   "eval_count": 1, "tps": 1.0, "wall_s": 1.0, "score": {"f1": 1.0}}
                               for j, i in enumerate(ids)},
                   "size_vram_mb": 100, "size_mb": 100, "gpu_delta_mb": 1}
            ro.save_rows(db, hw, "R1", m, "d", role_hash, "abc1234", None, ROLE, res)
        passed, n, sizes, info = ao.load(db, "R1", ROLE, role_hash)
        rep = ao.ae.decide(passed, n, "gemma4:e4b", [m for m in ROLE["models"] if m != "gemma4:e4b"], 23, sizes)
        self.assertEqual(n, 45)
        self.assertEqual(rep["pick"], "qwen3-vl:8b-instruct")
        self.assertEqual(info["qwen3-vl:8b-instruct"]["synthetic"] + info["qwen3-vl:8b-instruct"]["real"], 38)

    @needs_real
    def test_error_rows_refuse(self):
        db = store.open_db(Path(":memory:"))
        store.save_error(db, "R2", "gemma4:e4b", "*", 0, "boom")
        with self.assertRaises(SystemExit):
            ao.load(db, "R2", ROLE, "x")


if __name__ == "__main__":
    unittest.main()
