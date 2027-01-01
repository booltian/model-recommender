"""tests/test_try_models.py -- try_models.py, one file with your tasks and one command. No model calls: a fake Ollama.

Run: python3 tests/test_try_models.py
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import llmfit_compare as lc  # noqa: E402  (serve: a local HTTP server that answers with JSON)
import sandbox  # noqa: E402
import try_models as tm  # noqa: E402

GB = 10 ** 9
SMALL, BIG, BROKEN = "small:1b", "big:9b", "broken:3b"


def reply(text: str, done: str = "stop") -> dict:
    return {"answer": text, "done_reason": done}


def fenced(code: str) -> str:
    return f"Here you go:\n```python\n{code}```\n"


# For every task of examples/my_tasks.yaml: a reply that must pass and one that must fail (AGENTS.md rule 4).
EXAMPLE = [
    ("48", "47"),
    ("One.", "2"),
    ('"shot_2"', "shot_10"),
    (fenced("import re\ndef slugify(text):\n    return re.sub('[^a-z0-9]+', '-', text.lower()).strip('-')\n"),
     fenced("def slugify(text):\n    return text.lower().replace(' ', '-')\n")),
    (fenced("def frame_ranges(frames):\n    out = []\n    for f in sorted(set(frames)):\n"
            "        if out and f == out[-1][1] + 1:\n            out[-1][1] = f\n        else:\n"
            "            out.append([f, f])\n"
            "    return ','.join(str(a) if a == b else f'{a}-{b}' for a, b in out)\n"),
     fenced("def frame_ranges(frames):\n    return ','.join(str(f) for f in sorted(set(frames)))\n")),
    (fenced("import re\ndef parse_size(text):\n    m = re.fullmatch(r'([0-9.]+) *(b|kb|mb|gb)', text.lower())\n"
            "    if not m:\n        raise ValueError(text)\n"
            "    return int(float(m[1]) * 1024 ** ['b', 'kb', 'mb', 'gb'].index(m[2]))\n"),
     fenced("import re\ndef parse_size(text):\n    m = re.match(r'([0-9.]+) *(b|kb|mb|gb)', text.lower())\n"
            "    if not m:\n        raise ValueError(text)\n"  # match lets "10 MB extra" through, as gemma4:e4b did
            "    return int(float(m[1]) * 1024 ** ['b', 'kb', 'mb', 'gb'].index(m[2]))\n")),
]


class Files(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "mine.yaml"

    def load(self, text: str):
        self.path.write_text(text, encoding="utf-8")
        return tm.load_tasks(self.path)

    def refused(self, text: str) -> str:
        with self.assertRaises(SystemExit) as e:
            self.load(text)
        return str(e.exception)


class Tasks(Files):
    def test_values_stay_as_written(self):
        tasks = self.load("tasks:\n- {question: when, answer: 12:30}\n- {question: ok, answer: [yes, 1.50]}\n")
        self.assertEqual([t["answer"] for t in tasks], [["12:30"], ["yes", "1.50"]])

    def test_every_problem_is_listed_before_any_call(self):
        out = self.refused("tasks:\n- {answer: 1}\n- {question: a, answer: 1, tests: x}\n- {question: b, answer: '-'}\n"
                           "- {question: c, answr: 1}\n- {question: d, tests: 'if ('}\n- {question: e, answer: []}\n"
                           f"- {{question: {'x' * (tm.MAX_CHARS + 1)}, answer: 1}}\n- just text\n")
        for n, words in enumerate(("needs a question", "either answer or tests", "no letter or digit", "answr",
                                   "not valid Python", "no letter or digit", "characters", "needs a question"), 1):
            self.assertRegex(out, f"task {n}: .*{words}")

    def test_a_file_that_is_no_task_list(self):
        for text in ("", "tasks:\n", "just text", "- question: a\n  answer: 1\n"):
            self.assertIn("needs a list of tasks", self.refused(text))
        self.assertIn("needs double quotes", self.refused("tasks:\n- question: What is this: a or b?\n  answer: a\n"))


class Grading(Files):
    def setUp(self):
        super().setUp()
        try:
            sandbox.preflight("auto")
        except sandbox.SandboxUnavailable as e:
            self.skipTest(str(e))

    def test_the_example_file(self):
        tasks = tm.load_tasks(ROOT / "examples" / "my_tasks.yaml")
        self.assertEqual(len(tasks), len(EXAMPLE))
        for n, (task, (good, bad)) in enumerate(zip(tasks, EXAMPLE), 1):
            with self.subTest(n):
                self.assertEqual(tm.grade(task, reply(good)), (True, "solved"))
                self.assertFalse(tm.grade(task, reply(bad))[0])

    def test_tests_that_check_nothing_are_refused(self):
        self.assertIn("pass without any code", self.refused("tasks:\n- {question: a, tests: x = 1}\n"))

    def test_code_that_stops_before_the_tests_fails(self):
        task = {"question": "Write a Python function f() that returns 2.", "tests": "assert f() == 2"}
        for end in ("exit()", "raise SystemExit(0)", "import os; os._exit(0)"):
            code = f"def f():\n    return 1\nif __name__ == '__main__':\n    print(f())\n    {end}\n"
            self.assertEqual(tm.grade(task, reply(fenced(code))), (False, "ended before the tests were done"))
        noisy = "def f():\n    return 2\nprint('no newline', end='')\n"
        self.assertEqual(tm.grade(task, reply(fenced(noisy))), (True, "solved"))

    def test_a_short_answer_may_follow_its_working(self):
        task = {"question": "q", "answer": ["48"]}
        for text, ok in (("148 - 101 = 47, plus 1.\n\nAnswer: 48", True), ("So 47 + 1.\n**Final answer:** 48.", True),
                         ("Answer:\n48\n\n(Note: both ends count.)", True), ("Answer: 47\nNo.\nAnswer: 48", True),
                         ("148 - 101 + 1 =\n48", True), ("48 - 1 = 47\nAnswer: 47", False),
                         ("Answer: 48\nAnswer: 47", False), ("48\nso 47", False), ("Answer: 47 or 48", False),
                         ("48\nAnswer:", False), ("", False)):
            with self.subTest(text):
                self.assertEqual(tm.grade(task, reply(text))[0], ok)
        self.assertEqual(tm.grade(task, reply("First I count\n48", "length")),
                         (False, "the reply was too long and got cut off"))

    def test_a_minus_sign_and_a_leading_dot_count(self):
        for answer, text, ok in (("-5", "-5", True), ("-5", "**Answer:** **\u22125**.", True), ("-5", "$-5$", True),
                                 ("-$5", "-$5", True), ("-0.5", "Answer: -0.5", True), ("-5", "5", False),
                                 ("5", "-5", False), ("-$5", "$5", False), ("5", "Answer:\n- 5", True),
                                 ("5-10", "5-10", True), ("shot-5", "shot-5", True),
                                 (".5", "**.5**", True), ("-.5", "-.5", True), ("5", ".5", False), (".5", "5", False),
                                 ("-5", "-.5", False), ("5%", ".5%", False), (".7z", "7z", True), ("5", "5.", True)):
            with self.subTest(answer=answer, text=text):
                self.assertEqual(tm.grade({"question": "q", "answer": [answer]}, reply(text)),
                                 (ok, "solved" if ok else "wrong answer"))

    def test_the_question_says_how_to_answer(self):
        self.assertEqual(tm.prompt_for({"question": "How many? ", "answer": ["48"]}), f"How many?\n{tm.SHORT}")
        self.assertRegex(tm.prompt_for({"question": "Write f().", "tests": "assert f()"}),
                         r"^Write f\(\)\.\nThe code has to run on Python 3\.\d+\.\n\nReturn only Python code\.$")

    def test_the_reason_says_what_went_wrong(self):
        short = {"question": "q", "answer": ["48"]}
        code = {"question": "Write a Python function f() that returns 2.", "tests": "assert f() == 2"}
        for task, r, why in ((short, reply("It is 48 frames"), "right answer inside extra text"),
                             (short, reply("<think>47?</think>48"), "solved"),
                             (short, reply("", "timeout"), "no answer in 300 seconds"),
                             (short, reply("I will first", "length"), "the reply was too long and got cut off"),
                             (code, reply("I can't."), "no working code with a function f")):
            self.assertEqual(tm.grade(task, r)[1], why)
        with patch.object(tm.sandbox, "run_python", return_value=(1, "", "", True)):
            self.assertEqual(tm.grade(code, reply("def f(): pass")), (False, "stopped after 10 seconds"))


class Choosing(unittest.TestCase):
    INSTALLED = {f"m{i}:latest": {"size": i * GB} for i in range(1, 7)}

    def refused(self, *args) -> str:
        with self.assertRaises(SystemExit) as e:
            tm.choose(*args)
        return str(e.exception)

    def test_the_smallest_is_the_one_to_beat_unless_named(self):
        self.assertEqual(tm.choose(self.INSTALLED, ["m5", "m2:latest"], None)[1], "m2:latest")
        models, current = tm.choose(self.INSTALLED, ["m1", "m2"], "m6")
        self.assertEqual((list(models), current), (["m1:latest", "m2:latest", "m6:latest"], "m6:latest"))

    def test_too_many_too_few_or_unknown(self):
        self.assertIn("Name 2 to 5", self.refused(self.INSTALLED, None, None))
        self.assertIn("at least 2", self.refused(self.INSTALLED, ["m1"], None))
        self.assertIn("m9 is not an installed", self.refused(self.INSTALLED, ["m9", "m1"], None))
        few = dict(list(self.INSTALLED.items())[:5])
        self.assertEqual(list(tm.choose(few, None, None)[0]), list(few))


class Rule(unittest.TestCase):
    def decide(self, n: int, small: int, big: int, both: int = 0, current: str = SMALL):
        """small and big: tasks only that model solves; both: tasks both solve."""
        passed = {SMALL: set(range(both + small)), BIG: {*range(both), *range(both + small, both + small + big)}}
        return tm.decide(passed, n, current, {SMALL: 1, BIG: 9})

    def test_the_answers(self):
        for args, use, words in (((20, 0, 8, 6), BIG, "BETTER: use big:9b. It solves 14 of 20"),
                                 ((20, 0, 9, 10), BIG, "BETTER"),  # 19 of 20: a proven lead counts at the ceiling too
                                 ((20, 0, 2, 17), SMALL, "TOO EASY: big:9b solves 19 of 20"),
                                 ((20, 2, 4, 9), SMALL, "NO PROVEN DIFFERENCE: big:9b solves 13 of 20"),
                                 ((20, 0, 0, 12), SMALL, "no model solves more tasks than small:1b (12 of 20)"),
                                 ((20, 0, 4, 7), None, "but that can still be luck. Add tasks"),
                                 ((20, 0, 9, 0), None, "NONE IS GOOD ENOUGH: the best, big:9b, solves 9 of 20")):
            with self.subTest(args):
                got_use, text = self.decide(*args)
                self.assertEqual(got_use, use)
                self.assertIn(words, text)

    def test_the_current_model_keeps_its_place_when_it_is_the_best(self):
        self.assertEqual(self.decide(20, 0, 8, 6, current=BIG)[0], BIG)

    def test_wins_needed_is_the_fewest_that_the_rule_accepts(self):
        self.assertEqual([tm.wins_needed(k) for k in range(1, 6)], [6, 7, 7, 8, 8])
        self.assertIn("BETTER", self.decide(12, 0, 6)[1])
        self.assertNotIn("BETTER", self.decide(10, 0, 5)[1])


class FakeOllama:
    """SMALL solves the first 2 tasks and BIG all of them; BROKEN can't be loaded."""
    TAGS = [{"name": BIG, "size": 9 * GB, "digest": "b" * 64}, {"name": SMALL, "size": GB, "digest": "a" * 64},
            {"name": BROKEN, "size": 3 * GB, "digest": "c" * 64}, {"name": "embed:4b", "size": GB, "digest": "e" * 64},
            {"name": "huge:cloud", "size": 300, "digest": "d" * 64, "remote_host": "https://example.test"}]

    def __init__(self):
        self.chats, self.loaded = [], []

    def __call__(self, path: str, body: dict) -> dict:
        if path == "/api/tags":
            return {"models": self.TAGS}
        if path == "/api/show":
            caps = {BIG: ["completion", "thinking"], "embed:4b": ["embedding"]}
            return {"capabilities": caps.get(body["model"], ["completion"])}
        if path == "/api/ps":
            return {"models": [{"name": m, "size_vram": 3, "size": 4} for m in self.loaded]}
        if path == "/api/generate":
            self.loaded.clear()
            return {}
        assert path == "/api/chat", path
        self.chats.append(body)
        if body["model"] == BROKEN:
            raise RuntimeError("unknown model architecture")
        self.loaded[:] = [body["model"]]
        number = int(body["messages"][0]["content"].split()[1])
        answer = number if body["model"] == BIG or number <= 2 else -1
        return {"message": {"content": str(answer)}, "done_reason": "stop", "eval_count": 10, "eval_duration": 10 ** 9}


class EndToEnd(Files):
    def setUp(self):
        super().setUp()
        self.ollama = FakeOllama()
        server = lc.serve(self.ollama)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}"
        for target, name, value in ((tm.rn, "OLLAMA", url), (tm.runner, "OLLAMA", url),
                                    (tm.runner, "wait_for_unload", lambda: None),
                                    (tm.hardware, "collect", lambda: {"gpu": None})):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.path.write_text("tasks:\n" + "".join(f"- {{question: Say {i} now, answer: {i}}}\n" for i in range(1, 11)),
                             encoding="utf-8")

    def main(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = tm.main([str(self.path), *args])
        return status, out.getvalue()

    def test_without_go_no_model_is_asked_and_nothing_is_written(self):
        status, out = self.main()
        self.assertEqual((status, self.ollama.chats), (0, []))
        self.assertIn("10 tasks (10 short answers, 0 code), 3 models, 30 questions", out)
        self.assertRegex(out, r"small:1b +1\.0 GB  the one to beat")
        self.assertNotIn("cloud", out)
        self.assertNotIn("embed", out)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_a_full_run(self):
        status, out = self.main("--go")
        self.assertEqual(status, 0, out)
        self.assertIn("BETTER: use big:9b. It solves 10 of 10 tasks and small:1b solves 2", out)
        self.assertRegex(out, r"broken:3b +left out, it did not run: .*unknown model architecture")
        self.assertRegex(out, r"small:1b +2 of 10 .* 10\.0 tokens/s  75% on the GPU\n"
                              r" +task 3, 4, 5, 6, 7, 8, 9, 10: wrong answer")
        thinks = {c["model"]: c.get("think") for c in self.ollama.chats}
        self.assertEqual(thinks, {SMALL: None, BROKEN: None, BIG: False})
        self.assertEqual({json.dumps(c["options"]) for c in self.ollama.chats}, {json.dumps(tm.OPTIONS)})
        self.assertEqual(self.ollama.loaded, [])
        saved, = self.path.parent.glob("mine_results_*.json")
        data = json.loads(saved.read_text(encoding="utf-8"))
        self.assertEqual((data["use"], data["current"]), (BIG, SMALL))
        self.assertEqual([r["answer"] for r in data["models"][SMALL]["replies"]][:3], ["1", "2", "-1"])

    def test_no_answer_when_the_current_model_does_not_run(self):
        status, out = self.main("--current", BROKEN, "--go")
        self.assertEqual(status, 1)
        self.assertIn("NO ANSWER: broken:3b", out)

    def test_too_few_tasks_are_announced_and_unsolved_ones_named(self):
        self.path.write_text("tasks:\n- {question: Say 1 please, answer: 1}\n- {question: Say 2 please, answer: 3}\n",
                             encoding="utf-8")
        out = self.main("--models", SMALL, BIG, "--go")[1]
        self.assertIn("NOTE: 2 tasks are too few", out)
        self.assertIn("No model solved task 2.", out)

    def test_ollama_not_running(self):
        with patch.object(tm.rn, "OLLAMA", "http://127.0.0.1:9"), self.assertRaises(SystemExit) as e:
            self.main()
        self.assertIn("Ollama does not answer", str(e.exception))


if __name__ == "__main__":
    unittest.main()
