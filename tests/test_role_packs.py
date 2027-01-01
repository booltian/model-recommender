"""tests/test_role_packs.py -- every pack in role_packs/, and role_pack.py with a fake Ollama. No model calls.

Run: python3 tests/test_role_packs.py
"""
import base64
import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "experiments"))

import recommend
import role_pack as rp
import store

PACKS = sorted(p for p in (REPO / "role_packs").iterdir() if p.is_dir())
TEMPLATE = REPO / "role_packs" / "template"


class TestCommittedPacks(unittest.TestCase):
    def test_template_only_needs_its_todos_filled(self):
        found = rp.problems(TEMPLATE)
        self.assertTrue(found)
        self.assertEqual([p for p in found if "TODO" not in p], [])

    def test_every_finished_pack_is_clean(self):
        for pack in PACKS:
            found = rp.problems(pack)
            if not any(p.endswith("TODO left") for p in found):  # a TODO marks a draft; run refuses those
                self.assertEqual(found, [], pack.name)


class PackCase(unittest.TestCase):
    """A finished pack in a temporary repo root: the template with its TODOs filled in, named demo."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.pack = self.root / "role_packs" / "demo"
        shutil.copytree(TEMPLATE, self.pack, ignore=shutil.ignore_patterns("__pycache__"))
        for module in (rp, rp.rv, rp.rv.ro, rp.av.ao):
            p = mock.patch.object(module, "ROOT", self.root)
            p.start()
            self.addCleanup(p.stop)
        for name in ("README.md", "check.py", "items.yaml"):
            self.edit(name, "TODO", "done")
        self.edit("role.yaml", "digest: TODO", "digest: 0123456789ab")
        self.edit("role.yaml", "TODO", "done")
        self.edit("role.yaml", "template", "demo")
        self.repin()

    def edit(self, name, old, new):
        path = self.pack / name
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_bytes(text.replace(old, new).encode("utf-8"))

    def repin(self):
        pin = rp.load_role(self.pack)["items"][0]["sha256"]
        self.edit("role.yaml", pin, rp.rn.sha16(self.pack / "items.yaml"))


    def add_image(self):
        image = self.pack / "images" / "r01.png"
        image.parent.mkdir()
        image.write_bytes(rp.PNG + b"demo")
        self.edit("items.yaml", "- id: r01\n",
                  f"- id: r01\n  file: role_packs/demo/images/r01.png\n  sha256: {rp.rn.sha16(image)}\n")
        self.edit("role.yaml", "[text] ", "[vision] ")
        self.repin()


class TestProblems(PackCase):
    def test_filled_in_template_is_ready(self):
        self.assertEqual(rp.problems(self.pack), [])

    def test_each_mistake_is_reported(self):
        cases = [("items.yaml", "bad: ['2', '3']", "bad: ['1']", "r01: '1' should fail and does not"),
                 ("items.yaml", "good: ['1', One]", "good: [two]", "r01: 'two' should pass and does not"),
                 ("items.yaml", "  bad: ['2', '3']\n", "", "r01: missing ['bad']"),
                 ("items.yaml", "accepted: ['1', one]", "accepted: [1, one]", "are numbers quoted?"),
                 ("items.yaml", "id: r02", "id: r01", "item id r01 is used twice"),
                 ("items.yaml", "id: r01", "id: r09", "smoke item r01 does not exist"),
                 ("items.yaml", "- id: g02\n", "- id: g02\n  file: role_packs/demo/images/a.png\n", "a.png is missing"),
                 ("items.yaml", "- id: g02\n", "- id: g02\n  file: role_packs/demo/check.py\n", "is not a PNG image"),
                 ("items.yaml", "- id: g02\n", "- id: g02\n  image: a.png\n", "g02: unknown fields ['image']"),
                 ("items.yaml", "- id: g02\n  question", "- question", "every item needs an id"),
                 ("items.yaml", "bad: ['2', '3']", "bad: ['2', '3'", "the check could not go on: ParserError"),
                 ("role.yaml", "[text]", "[vision]", "say vision, but the items have no images"),
                 ("role.yaml", "smoke_items: [g01, r01]", "smoke_items: []", "missing ['runtime.smoke_items']"),
                 ("items.yaml", "\n", "\r\n", "LF line endings"),
                 ("items.yaml", "bad: ['2', '3']", "bad: '2'", "bad must be a list"),
                 ("items.yaml", "bad: ['2', '3']", "bad: ['']", "bad must be a list"),
                 ("items.yaml", "The log line is", "x" * 20000, "may not fit in num_ctx"),
                 ("items.yaml", "id: g02", "id: 2", "every item needs an id that is text"),
                 ("role.yaml", "runs_per_task: 1", "runs_per_task: 3", "runs_per_task must be 1"),
                 ("role.yaml", "\n", "\r\n", "role.yaml: save it with LF"),
                 ("role.yaml", "id: demo ", "id: other ", "the folder is 'demo'"),
                 ("role.yaml", "path: role_packs/demo/", "path: role_packs/template/", "outside the pack"),
                 ("role.yaml", "floor_hits: 2", "floor_hits: 4", "floor_hits 4 must be"),
                 ("role.yaml", "    role: incumbent\n", "", "exactly one model with role: incumbent"),
                 ("role.yaml", "digest: 0123456789ab", "digest: 0123", "is not 12 hex"),
                 ("role.yaml", "num_ctx: 8192, ", "", "missing ['runtime.options.num_ctx']"),
                 ("README.md", "done: role name", "TODO", "README.md line 1: TODO left")]
        for name, old, new, expected in cases:
            before = {f: (self.pack / f).read_bytes() for f in (name, "role.yaml")}
            with self.subTest(expected):
                self.edit(name, old, new)
                if name == "items.yaml":
                    self.repin()
                self.assertTrue([p for p in rp.problems(self.pack) if expected in p], rp.problems(self.pack))
            for f, b in before.items():
                (self.pack / f).write_bytes(b)

    def test_changed_items_break_the_pin_and_the_new_pin_is_printed(self):
        self.edit("items.yaml", "frame 148", "frame 149")
        found, = rp.problems(self.pack)
        self.assertIn(rp.rn.sha16(self.pack / "items.yaml"), found)

    def test_a_checker_that_does_not_answer_true_or_false_is_caught(self):
        (self.pack / "check.py").write_text("import re\ndef passes(a, accepted): return re.search(accepted[0], a)\n"
                                            "def verbose(a, accepted): return False\n", encoding="utf-8")
        self.assertTrue([p for p in rp.problems(self.pack) if "must return True or False" in p])
        (self.pack / "check.py").write_text("from vqa_check import passes\ndef verbose(a, accepted): return None\n",
                                            encoding="utf-8")
        self.assertTrue([p for p in rp.problems(self.pack) if "must return True or False" in p])

    def test_a_broken_draft_is_still_a_draft(self):
        (self.pack / "README.md").unlink()
        self.edit("role.yaml", "id: demo ", "id: [TODO ")
        found = rp.problems(self.pack)
        self.assertTrue(found[0].endswith("TODO left"), found)
        self.assertIn("missing files: ['README.md']", found)

    def test_an_image_is_pinned_and_a_pack_with_one_says_vision(self):
        self.add_image()
        self.assertEqual(rp.problems(self.pack), [])
        self.edit("role.yaml", "[vision]", "[text]")
        self.assertIn("do not say vision", rp.problems(self.pack)[0])
        (self.pack / "images" / "r01.png").write_bytes(rp.PNG + b"other")
        self.assertTrue([p for p in rp.problems(self.pack) if "the sha256 of role_packs/demo/images/r01.png" in p])
        with self.assertRaises(rp.rn.RunError):
            rp.rv.ro.load_items(rp.load_role(self.pack))

    def test_a_checker_that_would_crash_on_an_odd_reply_is_caught(self):
        (self.pack / "check.py").write_text("import vqa_check\ndef passes(a, accepted):\n    if a[:1].isdigit() and '.' in a:\n"
                                            "        float(a)\n    return vqa_check.passes(a, accepted)\n"
                                            "verbose = vqa_check.verbose\n", encoding="utf-8")
        found = rp.problems(self.pack)
        self.assertTrue(all("stopped on the answer '1.2.3'" in p for p in found) and len(found) == 4, found)

    def test_a_checker_that_passes_an_empty_answer_is_caught(self):
        (self.pack / "check.py").write_text("def passes(a, accepted): return a in ('', *accepted)\n"
                                            "def verbose(a, accepted): return False\n", encoding="utf-8")
        self.assertIn("r01: '' should fail and does not", rp.problems(self.pack))


class TestRunAndAnalyse(PackCase):
    INC, CH = "done-incumbent:tag", "done-challenger:tag"

    def call(self, *argv, status=""):
        """role_pack.main with a fake Ollama: the incumbent answers everything right, the challenger all but g01."""
        self.bodies = []
        items = rp.rv.ro.load_items(rp.load_role(self.pack))

        def post(path, body, timeout=0):
            self.bodies.append(body)
            it = next(i for i in items if body["messages"][0]["content"].startswith(i["question"]))
            wrong = body["model"] == self.CH and it["id"] == "g01"
            return {"message": {"content": it["bad"][0] if wrong else it["good"][-1]}, "done_reason": "stop",
                    "eval_count": 5, "eval_duration": 1e9}

        out = io.StringIO()
        with mock.patch.multiple(rp.rn, _post=post, loaded=lambda: {self.bodies[-1]["model"]: (2**20, 2**20)},
                                 unload_all=lambda: None, gpu_used_mb=lambda: 1000, LOG_DIR=self.root / "logs",
                                 digests=lambda: {self.INC: "0123456789ab", self.CH: "0123456789ab"},
                                 git=lambda *a: status if a[0] == "status" else "abc1234"), \
                mock.patch.multiple(rp.rv.hardware, collect=lambda: {"collected_at": "x", "gpu": {
                    "name": "G", "vram_mb": 16380}}, summarize=lambda p: "hw"), contextlib.redirect_stdout(out):
            code = rp.main([argv[0], str(self.pack), *argv[1:]])
        return code, out.getvalue()

    def test_run_then_analyse_then_recommend(self):
        """With one image item and a checker that accepts a reply the ready-made one would not."""
        self.add_image()
        self.edit("items.yaml", "'**48**', Forty-eight.]", "'**48**', XLVIII]")
        for n, skill in (("g01", "counting"), ("g02", "counting"), ("r01", "reading"), ("r02", "reading")):
            self.edit("items.yaml", f"- id: {n}\n", f"- id: {n}\n  skill: {skill}\n")
        self.repin()
        (self.pack / "check.py").write_text("import vqa_check\nverbose = vqa_check.verbose\n\n\ndef passes(a, accepted):\n"
                                            "    return vqa_check.passes(a.replace('XLVIII', '48'), accepted)\n",
                                            encoding="utf-8")
        path = self.root / "r.db"
        code, out = self.call("run", "--go", "--db", str(path))
        self.assertEqual(code, 0, out)
        run_id = out.split("run ", 1)[1].split()[0]
        self.assertIn(f"role_pack.py analyze role_packs/demo {run_id}", out)
        for body in self.bodies:
            image = [base64.b64encode(rp.PNG + b"demo").decode()] if "The log line" in body["messages"][0]["content"] else None
            self.assertEqual(body["messages"][0].get("images"), image)
        self.assertIs(self.bodies[0]["think"], False)
        db = store.open_db(path)
        self.addCleanup(db.close)
        rows = db.execute("SELECT model, role_id, extractor, SUM(passed), COUNT(*) FROM run_logs GROUP BY 1, 2, 3")
        self.assertEqual(sorted(map(tuple, rows)), [(self.CH, "demo", "demo_check@abc1234", 3, 4),
                                                    (self.INC, "demo", "demo_check@abc1234", 4, 4)])
        code, out = self.call("analyze", run_id, "--db", str(path))
        self.assertEqual(code, 0)
        self.assertIn("DECISION: ceiling: best model 4/4", out)
        self.assertIn("3/4 (generated 1/2, real 2/2)", out)
        self.assertIn("counting 1/2  reading 2/2", out)
        with mock.patch.object(recommend, "HERE", self.root):
            self.assertEqual(recommend.prereg_decision(db, [run_id], "role_packs/demo/role.yaml")["pick"], self.INC)

    def test_refuses_without_go_with_problems_or_on_a_dirty_tree(self):
        for argv, status in ((["run"], ""), (["run", "--go", "--smoke"], ""), (["run", "--go"], " M x"), (["run", "--go"], "")):
            if (argv, status) == (["run", "--go"], ""):
                self.edit("README.md", "done: role name", "TODO")
            self.assertEqual((self.call(*argv, status=status)[0], self.bodies), (1, []), (argv, status))

    def test_smoke_asks_only_the_smoke_items(self):
        code, out = self.call("run", "--go", "--smoke", "--scratch-db", str(self.root / "s.db"))
        self.assertEqual(code, 0, out)
        asked = {b["messages"][0]["content"].split()[0:3][-1] for b in self.bodies}
        self.assertEqual(asked, {"runs", "line"})  # g01 "A clip runs", r01 "The log line"
        self.assertIn("SMOKE PASS", out)


if __name__ == "__main__":
    unittest.main()
