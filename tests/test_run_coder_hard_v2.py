"""experiments/run_coder_hard_v2.py: call order and the --go guard. No model calls."""
import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "experiments" / "run_coder_hard_v2.py"
spec = importlib.util.spec_from_file_location("run_coder_hard_v2", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class CallOrder(unittest.TestCase):
    def test_every_call_once_and_first_model_rotates_by_task(self):
        order = mod.call_order(12)
        self.assertEqual(len(order), 144)
        self.assertEqual(len(set(order)), 144)
        firsts = [order[k * 12][2] for k in range(12)]
        self.assertEqual(firsts[:4], mod.MODELS)
        self.assertEqual(firsts[4:8], mod.MODELS)

    def test_runs_interleave_within_a_task(self):
        order = mod.call_order(12)
        self.assertEqual([run for _, run, _ in order[:12]], [0] * 4 + [1] * 4 + [2] * 4)
        self.assertEqual({m for _, _, m in order[:4]}, set(mod.MODELS))

    def test_refuses_without_go(self):
        r = subprocess.run([sys.executable, str(SCRIPT)], cwd=ROOT, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no model called", r.stderr)


if __name__ == "__main__":
    unittest.main()
