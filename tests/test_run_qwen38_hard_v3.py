"""Unit tests for experiments/run_qwen38_hard_v3.py and experiments/analyze_qwen38_hard_v3.py. No model calls."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import run_coder_hard_v3 as v3  # noqa: E402
import run_qwen38_hard_v3 as rq  # noqa: E402
import analyze_qwen38_hard_v3 as aq  # noqa: E402

ORIGINAL = {k: getattr(v3, k) for k in ("MODELS", "DIGESTS", "MODELFILE_SYSTEM", "OLLAMA_VERSION", "PREREG", "ask")}


def _restore():
    for k, v in ORIGINAL.items():
        setattr(v3, k, v)


class Wrapper(unittest.TestCase):
    def tearDown(self):
        _restore()

    def test_pins(self):
        self.assertEqual((rq.TAG, rq.DIGEST, rq.MODELFILE_SYSTEM), ("hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_XXS",
                                                                   "db3df2eacb09", ""))

    def test_smoke_answer_check(self):
        import sqlite3
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "s.db")
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE run_logs (model TEXT, run_id TEXT, failure_type TEXT, output TEXT)")
            db.execute("INSERT INTO run_logs VALUES (?, 'smoke_x', 'empty', '')", (rq.TAG,))
            db.commit()
            self.assertIn("empty", rq.smoke_answer_problem(path))
            db.execute("INSERT INTO run_logs VALUES (?, 'smoke_y', 'check_fail', 'def f(): pass')", (rq.TAG,))
            db.commit()
            db.close()
            self.assertIsNone(rq.smoke_answer_problem(path))

    def test_refuses_until_pinned(self):
        with patch.object(rq, "TAG", "FILL_AFTER_PULL"):
            with self.assertRaises(SystemExit) as cm:
                rq.main(["--go"])
        self.assertIn("not pinned", str(cm.exception.code))
        self.assertEqual(v3.MODELS, ORIGINAL["MODELS"], "nothing patched before the pins exist")

    def test_configure_replaces_only_the_model_constants(self):
        with patch.object(rq, "TAG", "q38:test"), patch.object(rq, "DIGEST", "abcdef123456"):
            rq.configure()
        self.assertEqual(v3.MODELS, ["q38:test"])
        self.assertEqual(v3.DIGESTS, {"q38:test": "abcdef123456"})
        self.assertEqual(v3.MODELFILE_SYSTEM, {"q38:test": ""})
        self.assertEqual(v3.PREREG, rq.PREREG)
        self.assertEqual(v3.ROLE_HASH, "dd8968b2d837029d")
        self.assertIs(v3.ask, rq.ask_no_thinking)

    def test_request_body_is_e18s(self):
        role = {"runtime": {"temperature": 0.2, "think": False}, "requires": {"min_context": 8192}}
        with patch.object(rq, "TAG", "q38:test"), patch.object(rq, "DIGEST", "abcdef123456"):
            rq.configure()
        body = v3.build_body("q38:test", "p", role)
        self.assertEqual(body, {"model": "q38:test", "stream": False, "messages": [{"role": "user", "content": "p"}],
                                "options": {"temperature": 0.2, "num_ctx": 8192}, "think": False})

    def test_thinking_text_is_an_error_and_plain_answers_pass_through(self):
        ok = ({"message": {"content": "code", "thinking": ""}}, 1.0, False)
        with patch.object(rq, "_original_ask", return_value=ok):
            self.assertEqual(rq.ask_no_thinking("m", {"prompt": "p"}, {}), ok)
        bad = ({"message": {"content": "code", "thinking": "Let me think"}}, 1.0, False)
        with patch.object(rq, "_original_ask", return_value=bad):
            with self.assertRaises(rq.ThinkingNotOff):
                rq.ask_no_thinking("m", {"prompt": "p"}, {})
        timeout = ({}, 600.0, True)
        with patch.object(rq, "_original_ask", return_value=timeout):
            self.assertEqual(rq.ask_no_thinking("m", {"prompt": "p"}, {}), timeout)


TASKS = [f"w3_{i}" for i in range(10)] + [f"w4_{i}" for i in range(10)] + [f"w5_{i}" for i in range(10)]
BATCH = {t: {"w3": "work3hard", "w4": "work4hard", "w5": "work5hard"}[t[:2]] for t in TASKS}


def _c(n):
    return {t: (3 if i < n else 0) for i, t in enumerate(TASKS)}


class Decision(unittest.TestCase):
    def test_15_of_17_and_fast_enough_goes_to_stage_2(self):
        r = aq.decide(_c(15), _c(17), _c(6), BATCH, wall_q=50.0, wall_b=40.3)
        self.assertTrue(r["stage2"], r)
        self.assertEqual(r["needed"], {"tasks": 15, "mean_wall_s": 50.4})

    def test_14_of_17_keeps_bonsai(self):
        r = aq.decide(_c(14), _c(17), _c(6), BATCH, wall_q=30.0, wall_b=40.3)
        self.assertFalse(r["conditions"]["tasks_non_inferior"])
        self.assertIn("KEEP", r["decision"])

    def test_too_slow_keeps_bonsai_even_with_more_tasks(self):
        r = aq.decide(_c(20), _c(17), _c(6), BATCH, wall_q=50.5, wall_b=40.3)
        self.assertTrue(r["conditions"]["tasks_non_inferior"])
        self.assertFalse(r["conditions"]["speed"])
        self.assertFalse(r["stage2"])


if __name__ == "__main__":
    unittest.main()
