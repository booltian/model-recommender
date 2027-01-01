"""tests/test_formula_hard_v1_run.py -- run_formula_hard_v1.py and analyze_formula_hard_v1.py with a fake Ollama.
No model calls.

Run: python3 tests/test_formula_hard_v1_run.py
"""
import inspect
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "experiments"))

import yaml

import analyze_formula_hard_v1 as ah
import run_formula_hard_v1 as rh
import store

ROLE = yaml.safe_load((REPO / "roles/formula_hard_v1.yaml").read_text(encoding="utf-8"))
OLD = yaml.safe_load((REPO / "roles/formula_v1.yaml").read_text(encoding="utf-8"))
rf = rh.rf
av = ah.av
norm = rf.formula_check.normalise_spelling


class TestRoleAndItems(unittest.TestCase):
    def test_guards(self):
        self.assertEqual(rh.main([]), 1)
        self.assertEqual(rh.main(["--go", "--smoke"]), 1)

    def test_items_load_and_match_pins(self):
        items = rf.ro.load_items(ROLE)
        self.assertEqual([i["id"] for i in items],
                         [f"p{n:02d}" for n in range(1, 11)] + [f"h{n:02d}" for n in range(1, 51)])
        self.assertTrue(set(rh.SMOKE_ITEMS) <= {i["id"] for i in items})

    def test_every_accepted_form_passes_only_its_own_item(self):
        owner = {}
        for it in rf.ro.load_items(ROLE):
            for a in it["accepted"]:
                self.assertTrue(rf.formula_check.passes(a, it["accepted"], norm), (it["id"], a))
                self.assertEqual(owner.setdefault(norm(a), it["id"]), it["id"], a)

    def test_no_item_reused_from_formula_v1(self):
        old = rf.ro.load_items(OLD)
        new = rf.ro.load_items(ROLE)
        self.assertFalse({i["sha256"] for i in old} & {i["sha256"] for i in new})
        self.assertFalse({norm(a) for i in old for a in i["accepted"]} & {norm(a) for i in new for a in i["accepted"]})

    def test_candidates_settings_and_rule(self):
        self.assertEqual(list(ROLE["models"]), ["gemma4:e4b", "qwen3-vl:4b-instruct", "qwen3-vl:8b-instruct",
                                                "qwen3.5:9b", "minicpm-v4.5:latest"])
        inc, ch, floor = av.ae.role_parts(ROLE)
        self.assertEqual((inc, len(ch), floor), ("gemma4:e4b", 4, 30))
        self.assertEqual(ROLE["runtime"], OLD["runtime"])
        for m, f in ROLE["models"].items():
            self.assertEqual(f, OLD["models"][m], m)  # digest, prompt and think as in formula_v1


class TestRunSharesFormulaV1(unittest.TestCase):
    def test_main_passes_its_own_role_and_scoring(self):
        with mock.patch.object(rf, "main", return_value=7) as m:
            self.assertEqual(rh.main(["--go"]), 7)
        self.assertEqual(m.call_args.kwargs, {"role_path": rh.ROLE, "role_id": "formula_hard_v1",
                                              "smoke_items": ("p07", "h05", "h42"),
                                              "analyzer": "analyze_formula_hard_v1.py", "norm": norm})

    def test_formula_v1_defaults_unchanged(self):
        d = {k: p.default for k, p in inspect.signature(rf.main).parameters.items()}
        self.assertEqual((d["role_path"], d["role_id"], d["smoke_items"], d["analyzer"], d["norm"]),
                         (rf.ROLE, "formula_v1", ("g01", "g17", "w07"), "analyze_formula_v1.py",
                          rf.formula_check.normalise))
        self.assertIs(inspect.signature(rf.run_model).parameters["norm"].default, rf.formula_check.normalise)
        self.assertEqual(inspect.signature(rf.save_rows).parameters["role_id"].default, "formula_v1")

    def test_main_end_to_end_with_a_fake_ollama(self):
        """The whole smoke path into a scratch DB: every answer uses a spelling only the new scoring accepts."""
        answers = {"p07": None, "h05": None, "h42": None}
        for it in rf.ro.load_items(ROLE):
            if it["id"] in answers:
                answers[it["id"]] = "{" + it["accepted"][0] + "}"
        order = [i["id"] for i in rf.ro.load_items(ROLE) if i["id"] in answers]
        state = {"n": 0, "model": None}

        def post(path, body, timeout=0):
            if state["model"] != body["model"]:
                state.update(n=0, model=body["model"])
            item = order[state["n"] % len(order)]
            state["n"] += 1
            return {"message": {"content": answers[item], "thinking": ""}, "done_reason": "stop", "eval_count": 5,
                    "eval_duration": 1e9}

        saved = []
        db = store.open_db(Path(":memory:"))
        have = {m: f["digest"] for m, f in ROLE["models"].items()}
        with mock.patch.multiple(rf.rn, _post=post, loaded=lambda: {state["model"]: (1000, 1000)},
                                 unload_all=lambda: None, gpu_used_mb=lambda: 1000, digests=lambda: have,
                                 check_digests=lambda role, h: None, git=lambda *a: "" if a[0] == "status" else "abc1234",
                                 LOG_DIR=mock.MagicMock()), \
                mock.patch.object(rf.store, "open_db", lambda p: saved.append(p) or db), \
                mock.patch.object(rf.hardware, "collect", lambda: {"collected_at": "x",
                                                                   "gpu": {"name": "G", "vram_mb": 16380}}), \
                mock.patch.object(rf.hardware, "summarize", lambda p: "hw"), mock.patch("builtins.print"):
            self.assertEqual(rh.main(["--go", "--smoke", "--scratch-db", "scratch.db"]), 0)
        self.assertEqual(saved, [Path("scratch.db")])
        rows = [tuple(r) for r in db.execute("SELECT role_id, tier, passed, COUNT(*) FROM run_logs GROUP BY 1, 2, 3")]
        self.assertEqual(rows, [("formula_hard_v1", "formula_hard_v1", 1, 15)])


class TestAnalyzer(unittest.TestCase):
    def _db(self, wins):
        db = store.open_db(Path(":memory:"))
        hw = store.save_hw(db, {"collected_at": "x", "gpu": {"name": "G", "vram_mb": 16380}})
        ids = av.ao.item_ids(ROLE)
        role_hash = rf.rn.sha16(rh.ROLE)
        for m in ROLE["models"]:
            k = wins.get(m, 25)
            res = {"results": {i: {"answer": "x", "passed": j < k, "verbose": False, "timed_out": False,
                                   "done_reason": "stop", "eval_count": 1, "tps": 1.0, "wall_s": 1.0}
                               for j, i in enumerate(ids)},
                   "size_vram_mb": 100, "size_mb": 100, "gpu_delta_mb": 1}
            rf.save_rows(db, hw, "R1", m, "d", role_hash, "abc1234", None, ROLE, res, "formula_hard_v1")
        return db, role_hash

    def _decide(self, wins):
        db, role_hash = self._db(wins)
        passed, n, sizes, info = av.load(db, "R1", ROLE, role_hash, "formula_hard_v1", "p")
        inc, ch, floor = av.ae.role_parts(ROLE)
        return av.ae.decide(passed, n, inc, ch, floor, sizes), n, info

    def test_clear_winner_is_picked(self):
        rep, n, info = self._decide({"gemma4:e4b": 32, "minicpm-v4.5:latest": 48})
        self.assertEqual((n, rep["ceiling"], rep["k"], rep["pick"]), (60, 54, 4, "minicpm-v4.5:latest"))
        self.assertEqual((info["minicpm-v4.5:latest"]["generated"], info["minicpm-v4.5:latest"]["real"]), (10, 38))

    def test_small_lead_keeps_the_incumbent_and_floor_gives_no_pick(self):
        self.assertEqual(self._decide({"gemma4:e4b": 32, "minicpm-v4.5:latest": 35})[0]["pick"], "gemma4:e4b")
        self.assertIsNone(self._decide({"gemma4:e4b": 29})[0]["pick"])

    def test_formula_v1_rows_are_not_read_as_hard_rows(self):
        db, role_hash = self._db({})
        with self.assertRaises(SystemExit):
            av.load(db, "R1", ROLE, role_hash, "formula_v1", "g")

    def test_error_rows_refuse(self):
        db = store.open_db(Path(":memory:"))
        store.save_error(db, "R2", "gemma4:e4b", "*", 0, "boom")
        with self.assertRaises(SystemExit):
            av.load(db, "R2", ROLE, "x", "formula_hard_v1", "p")


if __name__ == "__main__":
    unittest.main()
