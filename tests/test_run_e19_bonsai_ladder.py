"""Unit tests for experiments/run_e19_bonsai_ladder.py. No model calls, no server."""
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import run_e19_bonsai_ladder as e19  # noqa: E402


T_OLD = sum(s for s, _ in e19.OLD.values())


def _all(passed=(), step=40.0):
    return {t: {"passed": t in passed, "step_s": step} for t in e19.OLD}


class Pins(unittest.TestCase):
    def test_twenty_tasks_six_hand_fixes_and_the_old_total(self):
        self.assertEqual(len(e19.OLD), 20)
        self.assertEqual(set(e19.OLD), set(e19.PINS))
        self.assertEqual(e19.HAND_FIX, {"work6/chunk_fixed", "work6/chunk_sentences", "work7/inventory_add",
                                        "work9/bounce_keys", "work9/parse_chat_command", "work9/resolve_base_url"})
        self.assertAlmostEqual(T_OLD, 4128.2, places=6)

    @unittest.skipUnless(e19.TASK_ROOT.exists(), "task folders only on the Windows machine")
    def test_task_files_match_the_pins(self):
        self.assertEqual(e19.pin_problems(), [])

    def test_ladder_role_is_coder_yaml_think_off_300s(self):
        rt = e19.ladder_role()["runtime"]
        self.assertEqual((rt["think"], rt["temperature"], rt["timeout_s"]), (False, 0.2, 300))


class Decision(unittest.TestCase):
    def test_two_rescues_adopt_even_if_slower(self):
        r = e19.decide(_all(passed={"work9/bounce_keys", "work6/chunk_fixed"}, step=300.0))
        self.assertEqual(r["R"], 2)
        self.assertGreater(r["T_new_s"], r["T_old_s"])
        self.assertTrue(r["adopt"])
        self.assertEqual(r["ladder_solved_new"], 16)

    def test_one_rescue_and_slower_keeps_the_old_ladder(self):
        r = e19.decide(_all(passed={"work9/bounce_keys"}, step=60.0))
        self.assertEqual(r["R"], 1)
        self.assertFalse(r["adopt"])
        self.assertIn("KEEP", r["decision"])

    def test_faster_without_rescue_adopts(self):
        solved_old = {t for t, (_s, ok) in e19.OLD.items() if ok}
        r = e19.decide(_all(passed=solved_old, step=40.0))
        self.assertEqual(r["R"], 0)
        self.assertLess(r["T_new_s"], r["T_old_s"])
        self.assertTrue(r["adopt"])

    def test_time_counts_think_on_only_after_a_bonsai_fail(self):
        r = e19.decide(_all(passed=set(), step=10.0))
        self.assertAlmostEqual(r["T_new_s"], round(200.0 + T_OLD, 1), places=6)
        self.assertFalse(r["adopt"])

    def test_missing_task_refuses(self):
        res = _all()
        res.pop("work/mesh_bounds")
        with self.assertRaises(SystemExit):
            e19.decide(res)

    def test_analyze_counts_errored_twice_as_fail_at_timeout(self):
        res = [{"task": t, "passed": False, "step_s": 40.0} for t in e19.OLD if t != "work9/smelt_plan"]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "log.json"
            p.write_text(json.dumps({"results": res, "errored_twice": ["work9/smelt_plan"]}), encoding="utf-8")
            out = StringIO()
            with redirect_stdout(out):
                e19.analyze(p)
        r = json.loads(out.getvalue())
        self.assertEqual(r["bonsai_passes"], 0)
        self.assertAlmostEqual(r["T_new_s"], round(19 * 40.0 + 300.0 + T_OLD, 1), places=6)


class Cli(unittest.TestCase):
    def test_needs_go(self):
        with self.assertRaises(SystemExit) as cm:
            e19.main([])
        self.assertIn("--go", str(cm.exception.code))


if __name__ == "__main__":
    unittest.main()
