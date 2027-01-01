"""Unit tests for experiments/run_e21_qwen38_step.py. No model calls."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import run_e19_bonsai_ladder as e19  # noqa: E402
import run_e21_qwen38_step as e21  # noqa: E402


def _res(passed=(), step=65.0):
    return {t: {"passed": t in passed, "step_s": step} for t in e21.TASKS}


class Setup(unittest.TestCase):
    def test_tasks_are_e19s_bonsai_failures(self):
        self.assertEqual(set(e21.TASKS), {"work7/invoice_fields", "work8/onboarding_risk_tier",
                                          "work9/resolve_base_url", "work9/smelt_plan"})
        self.assertAlmostEqual(sum(e19.OLD[t][0] for t in e21.TASKS), 1169.1, places=6)

    def test_role_is_coder_yaml_think_off_300s(self):
        rt = e21.ladder_role()["runtime"]
        self.assertEqual((rt["think"], rt["temperature"], rt["timeout_s"]), (False, 0.2, 300))

    def test_needs_go(self):
        with self.assertRaises(SystemExit) as cm:
            e21.main([])
        self.assertIn("--go", str(cm.exception.code))


class Decision(unittest.TestCase):
    def test_two_passes_at_65s_adopt(self):
        r = e21.decide(_res(passed={"work9/smelt_plan", "work8/onboarding_risk_tier"}))
        self.assertAlmostEqual(r["T_new_s"], round(4 * 65 + 232.3 + 258.3, 1), places=6)
        self.assertTrue(r["adopt"])

    def test_one_long_pass_can_adopt_but_one_short_pass_cannot(self):
        self.assertTrue(e21.decide(_res(passed={"work9/smelt_plan"}))["adopt"])  # 260 + 820.7 < 1169.1
        r = e21.decide(_res(passed={"work7/invoice_fields"}))                   # 260 + 936.8 > 1169.1
        self.assertGreater(r["T_new_s"], r["T_old_s"])
        self.assertFalse(r["adopt"])
        self.assertIn("KEEP", r["decision"])

    def test_rescue_of_the_hand_fix_task_is_reported(self):
        r = e21.decide(_res(passed={"work9/resolve_base_url", "work9/smelt_plan"}))
        self.assertEqual(r["rescued_hand_fix"], ["work9/resolve_base_url"])
        self.assertEqual(r["solved_new"], 4)

    def test_missing_task_refuses(self):
        res = _res()
        res.pop("work9/smelt_plan")
        with self.assertRaises(SystemExit):
            e21.decide(res)


class Step(unittest.TestCase):
    def _step(self, ask_return, ps=(10, 10)):
        role = e21.ladder_role()
        with patch.object(e21, "unload_all"), \
             patch.object(e21.pipeline, "ask_full", return_value=ask_return), \
             patch.object(e21.v3, "ps_bytes", return_value=ps), \
             patch.object(e21.runner, "vram_nvidia_smi", return_value=13000), \
             patch.object(e21.pipeline, "run_tests", return_value={"passed": True, "detail": "exit 0"}), \
             patch.object(e21.e19, "TASK_ROOT", self.root):
            return e21.one_step("t", role)

    @classmethod
    def setUpClass(cls):
        import tempfile
        cls._tmp = tempfile.TemporaryDirectory()   # outside the repo: a scored run needs a clean tree
        cls.root = Path(cls._tmp.name)
        d = cls.root / "t"
        d.mkdir()
        (d / "task.txt").write_text("Write a Python function f() that returns 1.", encoding="utf-8")
        (d / "tests.py").write_text("assert f() == 1", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_plain_answer_passes(self):
        r = self._step({"content": "```python\ndef f():\n    return 1\n```", "thinking": "", "output_tokens": 9,
                        "tps": 22.8, "done_reason": "stop", "load_ms": 8000})
        self.assertTrue(r["passed"])

    def test_thinking_text_or_partial_gpu_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self._step({"content": "x", "thinking": "hmm", "output_tokens": 1, "tps": 1.0, "done_reason": "stop"})
        with self.assertRaises(RuntimeError):
            self._step({"content": "def f(): return 1", "thinking": "", "output_tokens": 1, "tps": 1.0,
                        "done_reason": "stop"}, ps=(9, 10))


if __name__ == "__main__":
    unittest.main()
