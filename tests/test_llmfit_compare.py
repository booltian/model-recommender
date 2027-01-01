"""tests/test_llmfit_compare.py -- the llmfit comparison (section 62). No model calls: llmfit talks to a fake Ollama here.

Run: python3 tests/test_llmfit_compare.py
"""
import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import llmfit_compare as lc  # noqa: E402
import sandbox  # noqa: E402

TASKS = yaml.safe_load((ROOT / "tasks" / "llmfit_coding_v1.yaml").read_text(encoding="utf-8"))["tasks"]
MAX = {t["name"]: t["max_score"] for t in TASKS}


def fenced(code: str) -> str:
    return f"```python\n{code}```"


def task_of(prompt: str) -> dict:
    """The task a llmfit prompt belongs to, by the function it names."""
    found = [t for t in TASKS if re.search(rf"\b{t['target'] or 'more Pythonic'}\b", prompt)]
    assert len(found) == 1, prompt
    return found[0]


GOOD, BAD = list(lc.MODELS)[:2]


def fake_ollama(path: str, body: dict) -> dict:
    """An Ollama where BAD gives the wrong answer of every task and all other models the right one."""
    if path == "/api/tags":
        return {"models": [{"name": n} for n in ("not-in-the-run:1b", *reversed(lc.MODELS))]}
    if path == "/api/ps":
        return {"models": [{"name": GOOD, "size_vram": 5, "size": 7}]}
    assert body["options"]["num_ctx"] == 4096, body["options"]  # section 62.A
    kind = "bad" if body["model"] == BAD else "good"
    text = "Hello." if body["prompt"] == lc.WARMUP else fenced(task_of(body["prompt"])[kind])
    return {"response": text, "eval_count": 100, "eval_duration": 2_000_000_000, "prompt_eval_duration": 1}


def reply(model: str, task: str, score: float, passed: bool) -> dict:
    return {"model": model, "task": task, "llmfit": score, "passed": passed}


def full(broken: dict) -> list[dict]:
    """5 passes of every model on every task: working code with full points, except broken[(model, task)] = score."""
    return [reply(m, t, broken.get((m, t), MAX[t]), (m, t) not in broken)
            for _ in range(5) for m in lc.MODELS for t in MAX]


class Tasks(unittest.TestCase):
    def test_good_passes_and_bad_fails(self):
        try:
            sandbox.preflight("auto")
        except sandbox.SandboxUnavailable as e:
            self.skipTest(str(e))
        for t in TASKS:
            with self.subTest(t["name"]):
                self.assertEqual(lc.check(fenced(t["good"]), t), (True, "exit 0"))
                passed, detail = lc.check(fenced(t["bad"]), t)
                self.assertFalse(passed)
                self.assertRegex(detail, "AssertionError|RecursionError")

    def test_a_banned_call_or_a_missing_function_fails_without_running(self):
        merge = TASKS[0]
        code = "def merge_sorted_lists(a, b):\n    return sorted(a + b)\n"
        self.assertIn("calls sorted", lc.check(fenced(code), merge)[1])
        self.assertIn("no code that parses", lc.check("I can't do that.", merge)[1])
        self.assertIn("defines merge_sorted_lists", lc.check(fenced("def merge(a, b):\n    return a\n"), merge)[1])


class WithLlmfit(unittest.TestCase):
    @unittest.skipUnless(shutil.which("llmfit"), "llmfit is not installed")
    def test_the_real_llmfit_through_the_proxy(self):
        ollama, calls = lc.serve(fake_ollama), []
        proxy = lc.serve(lc.forward(calls))
        for server in (ollama, proxy):
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        with patch.object(lc.runner, "OLLAMA", f"http://127.0.0.1:{ollama.server_port}"):
            result = lc.llmfit_pass(proxy)
        rows = lc.join(result, calls)
        self.assertEqual([(r["model"], r["task"]) for r in rows], [(m, t) for m in lc.MODELS for t in MAX],
                         "only our models, and llmfit's prompts are the 8 we have tests for")
        for r in rows:
            self.assertEqual(task_of(r["prompt"])["name"], r["task"])
            self.assertEqual(r["options"], {"num_predict": 1024, "temperature": 0.3})
            self.assertEqual((r["tps"], r["tokens"]), (50.0, 100))
            self.assertEqual(r["size_vram_and_size"], (5, 7) if r["model"] == GOOD else None)
        self.assertEqual({r["task"]: r["llmfit"] for r in rows if r["model"] == GOOD}, GOOD_SCORES)
        self.assertEqual({r["task"]: r["llmfit"] for r in rows if r["model"] == BAD}, BAD_SCORES)
        self.assertEqual(result["routing"][0]["role"], "coding")

    def test_join_refuses_replies_that_do_not_belong_to_the_scores(self):
        result = {"quality_results": [{"model": "m", "test_results": [
            {"test_name": "t", "error": None, "response_preview": "abc", "quality": 1.0, "tok_per_sec": 1.0}]}]}
        call = {"model": "m", "prompt": "p", "response": "abc"}
        self.assertEqual(lc.join(result, [call])[0]["llmfit"], 1.0)
        for calls in ([], [dict(call, response="xyz")]):
            with self.assertRaises(SystemExit):
                lc.join(result, calls)


# What llmfit 1.1.22 gives the answers of tasks/llmfit_coding_v1.yaml.
GOOD_SCORES = {"function_generation": 9, "bug_fix": 9, "refactoring": 8, "two_sum": 10, "is_palindrome": 10,
               "flatten_list": 10, "fibonacci_memo": 5, "parse_csv": 9}
BAD_SCORES = {"function_generation": 9, "bug_fix": 9, "refactoring": 8, "two_sum": 10, "is_palindrome": 10,
              "flatten_list": 10, "fibonacci_memo": 10, "parse_csv": 9}


class Grade(unittest.TestCase):
    def test_grade_end_to_end_and_refuses_an_unfinished_run(self):
        if sys.platform != "win32":
            self.skipTest("the run and its grading use the Windows sandbox")
        rows = [{"pass": 1, "model": m, "task": t["name"], "llmfit": t["max_score"], "tps": 30.0,
                 "response": fenced(t["bad" if m == BAD else "good"])} for m in lc.MODELS for t in TASKS]
        data = {"tasks_sha256": lc.runner.hash_file(ROOT / lc.TASKS), "picks": [{"model": BAD}] * lc.PASSES, "replies": rows}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "run.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                lc.grade(path)
            self.assertIn("miss most of the broken code: 8 of 8", out.getvalue())
            self.assertIn("no match", out.getvalue())
            path.write_text(json.dumps(dict(data, picks=[])), encoding="utf-8")
            with self.assertRaises(SystemExit):
                lc.grade(path)


class Rule(unittest.TestCase):
    def decide(self, broken, picks=("phi4:14b",) * 5):
        return lc.decide(full(broken), list(picks), MAX)

    def test_miss_catch_half_and_too_few(self):
        keys = [(m, t) for m in (GOOD, BAD) for t in MAX][:6]
        self.assertIn("too few", self.decide({k: 10 for k in keys[:4]})["grader"])
        self.assertIn("miss most", self.decide({k: 10 for k in keys})["grader"])
        self.assertIn("catch most", self.decide({k: 0 for k in keys})["grader"])
        half = self.decide({k: 10 if n < 3 else 0 for n, k in enumerate(keys)})
        self.assertIn("miss half", half["grader"])
        self.assertEqual((half["broken_replies"], half["missed_replies"]), (30, 15))

    def test_high_is_80_percent_of_the_prompts_maximum(self):
        key = (GOOD, "refactoring")  # at most 8 points, so 6.4
        self.assertEqual(self.decide({key: 6})["missed_pairs"], [])
        self.assertEqual(self.decide({key: 7})["missed_pairs"], [key])

    def test_a_pair_is_broken_when_most_of_its_replies_fail(self):
        for fails, broken in ((2, 0), (3, 1)):
            rows = full({})
            mine = [r for r in rows if (r["model"], r["task"]) == (GOOD, "two_sum")]
            for r in mine[:fails]:
                r["passed"] = False
            d = lc.decide(rows, ["phi4:14b"], MAX)
            self.assertEqual((len(d["broken_pairs"]), d["broken_replies"]), (broken, fails))

    def test_pick_and_ceiling(self):
        d = self.decide({}, ["phi4:14b"] * 3 + ["qwen3.5:9b"] * 2)
        self.assertEqual((d["pick"], d["ceiling"], d["strongest"]), ("phi4:14b", True, GOOD))
        self.assertIsNone(self.decide({}, ["phi4:14b"] * 2 + ["qwen3.5:9b"] * 2)["pick"])
        d = self.decide({(m, "two_sum"): 10 for m in lc.MODELS})
        self.assertEqual((d["passes"][GOOD], d["per_model"], d["ceiling"]), (35, 40, False))


if __name__ == "__main__":
    unittest.main()
