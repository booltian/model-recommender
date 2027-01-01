"""Unit tests for experiments/run_bonsai_hard_v3.py and experiments/analyze_bonsai_hard_v3.py. No model calls and
no server: every request is patched."""
import io
import subprocess
import sys
import unittest
import urllib.error
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import pipeline  # noqa: E402
import run_bonsai_hard_v3 as rb  # noqa: E402
import analyze_bonsai_hard_v3 as ab  # noqa: E402

ROLE = yaml.safe_load((ROOT / "roles/coder_hard_v3.yaml").read_text(encoding="utf-8"))
HAS_HISTORY = subprocess.run(["git", "cat-file", "-e", rb.BASE_COMMIT], capture_output=True, cwd=ROOT).returncode == 0
needs_history = unittest.skipUnless(HAS_HISTORY, f"needs commit {rb.BASE_COMMIT} (not in the public copy)")


class Request(unittest.TestCase):
    def test_body_is_user_only_temp_02_thinking_off_no_output_cap(self):
        body = rb.build_body("Write a Python function f(x).", ROLE)
        self.assertEqual(body["messages"], [{"role": "user", "content": "Write a Python function f(x)."}])
        self.assertEqual(body["temperature"], 0.2)
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertFalse(body["stream"])
        self.assertNotIn("max_tokens", body)
        self.assertNotIn("n_predict", body)

    def test_settings_match_the_coder_hard_v3_role(self):
        self.assertEqual(rb.NUM_CTX, ROLE["requires"]["min_context"])
        self.assertEqual(rb.ROLE_HASH, "dd8968b2d837029d")
        args = rb.SERVER_ARGS
        self.assertEqual(args[args.index("-c") + 1], "8192")
        self.assertEqual(args[args.index("-np") + 1], "1")
        self.assertEqual(args[args.index("-ngl") + 1], "99")
        self.assertEqual(args[args.index("--fit") + 1], "off")
        self.assertNotIn("--temp", args, "temperature is sent per request only")

    def test_read_timeout_is_fail_and_urlerror_is_error(self):
        task = {"prompt": "p"}
        with patch.object(rb, "_post", side_effect=TimeoutError("read")):
            r, _s, timed_out = rb.ask(task, ROLE)
        self.assertTrue(timed_out)
        self.assertEqual(r, {})
        with patch.object(rb, "_post", side_effect=urllib.error.URLError("refused")):
            with self.assertRaises(urllib.error.URLError):
                rb.ask(task, ROLE)
        with patch.object(rb, "_post", side_effect=ValueError("bad json")):
            with self.assertRaises(ValueError):
                rb.ask(task, ROLE)

    def test_parse_response(self):
        r = {"choices": [{"message": {"content": "code", "reasoning_content": ""}, "finish_reason": "stop"}],
             "usage": {"completion_tokens": 109, "prompt_tokens": 24}, "timings": {"predicted_per_second": 34.07}}
        p = rb.parse_response(r)
        self.assertEqual((p["answer"], p["finish_reason"], p["output_tokens"], p["tps"]), ("code", "stop", 109, 34.1))
        self.assertEqual(rb.parse_response({})["answer"], "")


class RenderedPrompt(unittest.TestCase):
    def _check(self, text):
        with patch.object(rb, "_post", return_value={"prompt": text}):
            return rb.rendered_prompt_problem(ROLE)[0]

    def test_user_only_with_empty_think_block_passes(self):
        good = ("<|im_start|>user" + chr(10) + "Write a Python function f(x).<|im_end|>" + chr(10) +
                "<|im_start|>assistant" + chr(10) + "<think>" + chr(10) * 2 + "</think>" + chr(10) * 2)
        self.assertIsNone(self._check(good))

    def test_system_turn_is_refused(self):
        bad = "<|im_start|>system" + chr(10) + "You are helpful.<|im_end|><|im_start|>user Write a Python function f(x)."
        self.assertIn("system", self._check(bad))

    def test_open_think_block_is_refused(self):
        bad = "<|im_start|>user Write a Python function f(x).<|im_end|><|im_start|>assistant" + chr(10) + "<think>"
        self.assertIn("think", self._check(bad))


class PipelinePin(unittest.TestCase):
    def test_all_pinned_functions_exist_in_the_current_pipeline(self):
        src = Path(pipeline.__file__).read_text(encoding="utf-8")
        self.assertEqual(set(rb.function_sources(src, rb.PIPELINE_FUNCS)), set(rb.PIPELINE_FUNCS))

    @needs_history
    def test_only_run_tests_differs_from_the_baseline_commit(self):
        """run_tests changed on purpose (section 65), so the finished comparisons refuse to run again. It is the last
        function compared: this message means that all the others are unchanged."""
        self.assertEqual(rb.PIPELINE_FUNCS[-1], "run_tests")
        self.assertEqual(rb.pipeline_unchanged_since(rb.BASE_COMMIT,
                                                     Path(pipeline.__file__).read_text(encoding="utf-8")),
                         f"pipeline.run_tests differs from {rb.BASE_COMMIT}")

    @needs_history
    def test_a_changed_extractor_is_detected(self):
        src = Path(pipeline.__file__).read_text(encoding="utf-8")
        changed = src.replace("def extract_code(", "def extract_code(  ", 1)
        self.assertIn("extract_code", rb.pipeline_unchanged_since(rb.BASE_COMMIT, changed))


class Cli(unittest.TestCase):
    def test_needs_go(self):
        with self.assertRaises(SystemExit) as cm:
            rb.main([])
        self.assertIn("--go", str(cm.exception.code))

    def test_scratch_db_only_with_smoke_and_no_smoke_resume(self):
        with self.assertRaises(SystemExit) as cm:
            rb.main(["--go", "--scratch-db", "x.db"])
        self.assertIn("only for --smoke", str(cm.exception.code))
        with self.assertRaises(SystemExit) as cm:
            rb.main(["--go", "--smoke", "--resume", "r"])
        self.assertIn("cannot be combined", str(cm.exception.code))


def _counts(passing: set, tasks: list) -> dict:
    return {t: (3 if t in passing else 0) for t in tasks}


class Decision(unittest.TestCase):
    TASKS = [f"w3_{i}" for i in range(10)] + [f"w4_{i}" for i in range(10)] + [f"w5_{i}" for i in range(10)]
    BATCH = {t: {"w3": "work3hard", "w4": "work4hard", "w5": "work5hard"}[t[:2]] for t in TASKS}
    INC = {"w3_0", "w3_1", "w3_2", "w4_0", "w4_1", "w5_0"}   # 6 tasks, work3hard 3, as in the baseline

    def _decide(self, chal_set):
        return ab.decide(_counts(self.INC, self.TASKS), _counts(chal_set, self.TASKS), self.BATCH)

    def test_6_0_with_12_tasks_is_eligible(self):
        r = self._decide(self.INC | {"w3_3", "w4_2", "w4_3", "w5_1", "w5_2", "w5_3"})
        self.assertEqual((r["challenger"]["discordant_wins"], r["challenger"]["discordant_losses"]), (6, 0))
        self.assertTrue(r["challenger"]["eligible"], r)

    def test_5_0_fails_the_sign_test(self):
        r = self._decide(self.INC | {"w3_3", "w4_2", "w4_3", "w5_1", "w5_2"})
        self.assertFalse(r["challenger"]["conditions"]["p_below_alpha"])
        self.assertFalse(r["challenger"]["eligible"])

    def test_8_1_is_eligible_and_7_1_is_not(self):
        base = (self.INC - {"w5_0"}) | {"w3_3", "w4_2", "w4_3", "w5_1", "w5_2", "w5_3", "w5_4"}
        self.assertFalse(self._decide(base)["challenger"]["eligible"])               # 7-1, p 0.0703
        self.assertTrue(self._decide(base | {"w5_5"})["challenger"]["eligible"])     # 8-1, p 0.0391

    def test_margin_is_absolute_plus_4(self):
        r = self._decide(self.INC | {"w3_3", "w4_2", "w4_3"})
        self.assertEqual(r["margin_needed"], 10)
        self.assertFalse(r["challenger"]["conditions"]["margin"])

    def test_work3hard_condition(self):
        chal = (self.INC - {"w3_0"}) | {"w4_2", "w4_3", "w4_4", "w5_1", "w5_2", "w5_3", "w5_4", "w5_5"}
        r = self._decide(chal)
        self.assertTrue(r["challenger"]["conditions"]["p_below_alpha"])
        self.assertFalse(r["challenger"]["conditions"]["work3hard"])
        self.assertFalse(r["challenger"]["eligible"])

    def test_ceiling(self):
        r = self._decide(set(self.TASKS[:27]))
        self.assertTrue(r["ceiling_hit"])
        self.assertIn("ceiling", r["decision"])


if __name__ == "__main__":
    unittest.main()
