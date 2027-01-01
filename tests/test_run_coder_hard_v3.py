"""Unit tests for experiments/run_coder_hard_v3.py and roles/coder_hard_v3.yaml. No model calls: every Ollama
request is patched."""
import socket
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import runner  # noqa: E402
import store  # noqa: E402
import run_coder_hard_v3 as v3  # noqa: E402

ROLE = yaml.safe_load((ROOT / "roles/coder_hard_v3.yaml").read_text(encoding="utf-8"))


class RoleFile(unittest.TestCase):
    def test_role_file_is_the_pinned_one_and_its_guard_passes(self):
        self.assertEqual(runner.hash_file(ROOT / "roles/coder_hard_v3.yaml"), v3.ROLE_HASH)
        self.assertEqual(runner._tasks_sha(ROLE["tasks"]), ROLE["requires"]["tasks_sha"])
        self.assertEqual(len(ROLE["tasks"]), 30)
        rt = ROLE["runtime"]
        self.assertEqual((rt["think"], rt["temperature"], rt["timeout_s"], rt["runs_per_task"]), (False, 0.2, 600, 3))
        self.assertNotIn("system", rt, "no model gets system text")

    def test_tests_in_the_role_match_the_files_byte_for_byte(self):
        import hashlib
        t = next(t for t in ROLE["tasks"] if t["id"] == "parse_maya_ascii")
        self.assertIn("\tsetAttr", t["check"]["tests"], "meaningful TABs kept")
        for t in ROLE["tasks"]:
            self.assertEqual(hashlib.sha256(t["check"]["tests"].encode("utf-8")).hexdigest(), t["tests_sha256"], t["id"])


class Request(unittest.TestCase):
    def test_request_body_per_model(self):
        prompt = "Write a Python function f(x)."
        user = {"role": "user", "content": prompt}
        for model in ("qwen3.5:9b", "phi4:14b", "codestral:22b"):
            body = v3.build_body(model, prompt, ROLE)
            self.assertEqual(body["messages"], [user], model)
            self.assertEqual(body["options"], {"temperature": 0.2, "num_ctx": 8192})
            self.assertIs(body["think"], False)
            self.assertFalse(body["stream"])
        coder = v3.build_body("qwen2.5-coder:14b", prompt, ROLE)
        self.assertEqual(coder["messages"], [{"role": "system", "content": ""}, user], "empty system suppresses Qwen's")

    def test_9b_body_is_identical_to_runner_ask_and_pipeline_ask_full(self):
        import pipeline
        prompt = "Write a Python function f(x)."
        sent = []
        fake = {"message": {"content": "x"}, "eval_count": 1, "eval_duration": 1}
        with patch.object(runner, "_post", side_effect=lambda path, body, t: sent.append(body) or fake):
            runner.ask("qwen3.5:9b", prompt, ROLE, False)
            pipeline.ask_full("qwen3.5:9b", prompt, ROLE, False)
        self.assertEqual(v3.build_body("qwen3.5:9b", prompt, ROLE), sent[0])
        self.assertEqual(v3.build_body("qwen3.5:9b", prompt, ROLE), sent[1])

    def test_load_request_carries_the_scored_options_and_outlasts_the_block(self):
        load = v3.load_body("phi4:14b", ROLE)
        self.assertEqual(load["options"], v3.build_body("phi4:14b", "p", ROLE)["options"])
        self.assertEqual(load, {"model": "phi4:14b", "prompt": "", "stream": False, "keep_alive": "4h",
                                "options": {"temperature": 0.2, "num_ctx": 8192}})

    def test_timeout_is_a_fail_not_an_error_and_other_oserrors_propagate(self):
        with patch.object(v3.runner, "_post", side_effect=socket.timeout()) as post:
            r, seconds, timed_out = v3.ask("phi4:14b", ROLE["tasks"][0], ROLE)
        self.assertTrue(timed_out)
        self.assertEqual(post.call_args[0][2], 600, "role timeout_s used")
        with patch.object(v3.runner, "_post", side_effect=ConnectionRefusedError()):
            with self.assertRaises(OSError):
                v3.ask("phi4:14b", ROLE["tasks"][0], ROLE)


class Plan(unittest.TestCase):
    def test_one_block_per_model_in_fixed_order_and_dropped_tasks_skipped(self):
        tasks = [{"id": "a"}, {"id": "b"}]
        plan = v3.call_plan(tasks, set())
        self.assertEqual(len(plan), 4 * 2 * 3)
        self.assertEqual([m for m, _k, _r in plan[:6]], ["qwen3.5:9b"] * 6)
        self.assertEqual(plan[:6], [("qwen3.5:9b", 0, 0), ("qwen3.5:9b", 0, 1), ("qwen3.5:9b", 0, 2),
                                    ("qwen3.5:9b", 1, 0), ("qwen3.5:9b", 1, 1), ("qwen3.5:9b", 1, 2)])
        self.assertEqual(list(dict.fromkeys(m for m, _k, _r in plan)), v3.MODELS)
        self.assertNotIn(0, {k for _m, k, _r in v3.call_plan(tasks, {"a"})})

    def test_second_error_on_the_same_call_drops_the_task(self):
        log = {}
        self.assertFalse(v3.record_error(log, "phi4:14b", "t1", 0, "HTTP 500"))
        self.assertFalse(v3.record_error(log, "phi4:14b", "t1", 1, "HTTP 500"), "a different call")
        self.assertTrue(v3.record_error(log, "phi4:14b", "t1", 0, "HTTP 500"))
        self.assertEqual(log["dropped_tasks"], ["t1"])

    def test_the_drop_is_written_to_the_db_durably(self):
        db = store.open_db(Path(tempfile.mkdtemp()) / "d.db")
        log = {}
        v3.record_error(log, "phi4:14b", "t1", 0, "HTTP 500", db, "R")
        self.assertEqual(store.dropped_tasks(db, "R"), set(), "first ERROR drops nothing")
        v3.record_error(log, "phi4:14b", "t1", 0, "HTTP 500", db, "R")
        self.assertEqual(store.dropped_tasks(db, "R"), {"t1"})
        self.assertEqual(v3.call_plan([{"id": "t1"}, {"id": "t2"}], store.dropped_tasks(db, "R"))[0][1], 1)
        db.close()


class Outcome(unittest.TestCase):
    def test_outcome_classes(self):
        passed = {"passed": True, "detail": "exit 0"}
        failed = {"passed": False, "detail": "exit 1: AssertionError"}
        self.assertEqual(v3.outcome("x", "def f(): pass\n", "f", passed, False), (True, "pass"))
        self.assertEqual(v3.outcome("", "", "f", None, True), (False, "timeout"))
        self.assertEqual(v3.outcome("  ", "  ", "f", failed, False), (False, "empty"))
        self.assertEqual(v3.outcome("x", "def g(): pass\n", "f", failed, False), (False, "no_target"))
        self.assertEqual(v3.outcome("x", "def f(): pass\n", "f", failed, False), (False, "check_fail"))


class BlockStart(unittest.TestCase):
    def _start(self, version="0.40.17", digest="ac896e5b8b34", ps=(10000 * v3.MIB, 10000 * v3.MIB), system="",
               model="phi4:14b"):
        calls = []

        def post(path, body, timeout):
            calls.append((path, body, timeout))
            return {"system": system} if path == "/api/show" else {}
        with patch.object(v3.hardware, "_ollama_version", return_value=version), \
             patch.object(v3.runner, "model_digests", return_value={model: digest + "ffff"}), \
             patch.object(v3.runner, "_post", side_effect=post), \
             patch.object(v3, "ps_bytes", return_value=ps):
            return v3.start_block(model, ROLE), calls

    def test_all_checks_pass_and_the_load_uses_load_body(self):
        problem, calls = self._start()
        self.assertIsNone(problem)
        self.assertEqual(calls[-1], ("/api/generate", v3.load_body("phi4:14b", ROLE), 600))

    def test_gpu_check_compares_exact_bytes(self):
        size = 10000 * v3.MIB
        self.assertTrue(v3.fully_on_gpu((size, size)))
        self.assertFalse(v3.fully_on_gpu((size - 1, size)), "1 byte short is not 100% GPU")
        self.assertIn("not 100% on the GPU", self._start(ps=(size - 1, size))[0])

    def test_ps_bytes_returns_raw_bytes(self):
        ps = {"models": [{"name": "phi4:14b", "model": "phi4:14b", "size_vram": 123456789, "size": 123456790}]}
        with patch.object(v3.runner, "_get", return_value=ps):
            self.assertEqual(v3.ps_bytes("phi4:14b"), (123456789, 123456790))
            self.assertIsNone(v3.ps_bytes("codestral:22b"))

    def test_modelfile_system_must_match_the_preregistered_value(self):
        self.assertIn("Modelfile SYSTEM", self._start(system="You are someone else.")[0])
        qwen = "You are Qwen, created by Alibaba Cloud. You are a helpful assistant."
        self.assertIsNone(self._start(model="qwen2.5-coder:14b", digest="9ec8897f747e", system=qwen)[0])
        self.assertIn("Modelfile SYSTEM", self._start(model="qwen2.5-coder:14b", digest="9ec8897f747e", system="")[0])

    def test_version_digest_and_gpu_offload_each_stop_the_block(self):
        self.assertIn("version", self._start(version="0.41.0")[0])
        self.assertIn("digest", self._start(digest="000000000000")[0])
        self.assertIn("not 100% on the GPU", self._start(ps=(9000, 10000))[0])
        self.assertIn("not 100% on the GPU", self._start(ps=None)[0])

    def test_no_go_calls_nothing(self):
        with patch.object(v3.runner, "_post") as post:
            with self.assertRaises(SystemExit):
                v3.main([])
        post.assert_not_called()


needs_smoke_task = unittest.skipUnless(v3.SMOKE_TASK.exists(), f"needs {v3.SMOKE_TASK} (outside the repo)")


class Smoke(unittest.TestCase):
    def _exit(self, argv):
        with patch.object(v3.runner, "_post") as post, patch.object(v3.store, "open_db") as open_db:
            with self.assertRaises(SystemExit) as cm:
                v3.main(argv)
        post.assert_not_called()
        open_db.assert_not_called()
        return str(cm.exception)

    def test_smoke_needs_a_scratch_db_and_never_results_db(self):
        self.assertIn("--scratch-db", self._exit(["--go", "--smoke"]))
        self.assertIn("must not be runs/results.db", self._exit(["--go", "--smoke", "--scratch-db", "runs/results.db"]))
        self.assertIn("only for --smoke", self._exit(["--go", "--scratch-db", "x.db"]))
        self.assertIn("--resume", self._exit(["--go", "--smoke", "--resume", "r", "--scratch-db", "x.db"]))

    @needs_smoke_task
    def test_smoke_task_is_outside_the_tier(self):
        t = v3.smoke_task()
        self.assertNotIn(v3.SMOKE_TASK.name, {x["id"] for x in ROLE["tasks"]})
        self.assertEqual(t["id"], "smoke_camera_fov")
        self.assertIn("camera_fov(", t["prompt"])


def _db(tmp: Path):
    return store.open_db(tmp / "s.db")


LABELS = {"commit": "abc1234", "sandbox": "sbx", "extractor": "pipeline.extract_code@abc1234"}


class ErrorClasses(unittest.TestCase):
    """Any request-path exception is ERROR (no row, recorded, stop) except a read timeout after the request was
    sent, which is a FAIL row."""

    def _score(self, exc):
        db = _db(Path(tempfile.mkdtemp()))
        log = {"calls": []}
        task = ROLE["tasks"][0]
        with patch.object(v3.runner, "_post", side_effect=exc), patch.object(v3, "ps_bytes", return_value=None), \
             patch.object(v3.runner, "vram_nvidia_smi", return_value=None), \
             patch.object(v3.pipeline, "run_tests") as run_tests:
            entry = v3.score_call(db, None, {}, ROLE, "phi4:14b", task, 0, "R", LABELS, log)
        rows = db.execute("SELECT failure_type, timed_out, wall_s FROM run_logs").fetchall()
        errors = db.execute("SELECT model, task_id, run FROM coder_v3_errors").fetchall()
        db.close()
        return entry, log, [tuple(r) for r in rows], [tuple(e) for e in errors], run_tests

    def test_json_decode_incomplete_read_and_connect_timeout_are_errors(self):
        import http.client
        import json
        import urllib.error
        for exc in (json.JSONDecodeError("bad", "", 0), http.client.IncompleteRead(b"partial"),
                    urllib.error.URLError(TimeoutError("timed out")), urllib.error.URLError(ConnectionRefusedError())):
            entry, log, rows, errors, _ = self._score(exc)
            self.assertIsNone(entry, type(exc).__name__)
            self.assertEqual(rows, [], "an ERROR writes no row")
            self.assertEqual(errors, [("phi4:14b", ROLE["tasks"][0]["id"], 0)], "first ERROR stored in the DB")
            self.assertFalse(log["_last_error_dropped"])
            self.assertIn(type(exc).__name__, log["_last_error"])

    def test_read_timeout_after_the_request_was_sent_is_a_fail_row(self):
        entry, _log, rows, errors, run_tests = self._score(TimeoutError("timed out"))
        self.assertEqual(entry["failure_type"], "timeout")
        self.assertEqual(rows[0][:2], ("timeout", 1))
        self.assertIsNotNone(rows[0][2], "wall_s stored")
        self.assertEqual(errors, [])
        run_tests.assert_not_called()


class ScoreCall(unittest.TestCase):
    def test_code_is_pipeline_extract_code_of_strip_think_then_pipeline_run_tests(self):
        task = ROLE["tasks"][0]
        target = v3.pipeline.target_name(task["prompt"])
        fence = "`" * 3
        good = f"def {target}(*args):\n    return 1\n"
        answer = (f"<think>{fence}python\ndef {target}(*args):\n    return 0\n{fence}</think>"
                  f"Here:\n{fence}python\nx = '{fence}'\n{good}{fence}\n")
        expected = v3.pipeline.extract_code(v3.runner.strip_think(answer), target)
        self.assertIn("return 1", expected)
        self.assertNotIn("return 0", expected)
        db = _db(Path(tempfile.mkdtemp()))
        log = {"calls": []}
        resp = {"message": {"content": answer}, "eval_count": 100, "eval_duration": 2e9, "load_duration": 1e6}
        with patch.object(v3.runner, "_post", return_value=resp), \
             patch.object(v3, "ps_bytes", return_value=(5 * v3.MIB, 5 * v3.MIB)), \
             patch.object(v3.runner, "vram_nvidia_smi", return_value=9000), \
             patch.object(v3.pipeline, "run_tests", return_value={"passed": True, "detail": "exit 0"}) as run_tests:
            entry = v3.score_call(db, None, {}, ROLE, "phi4:14b", task, 1, "R", LABELS, log)
        run_tests.assert_called_once_with(expected, task["check"]["tests"])
        self.assertTrue(entry["passed"] and entry["on_gpu"])
        row = db.execute("SELECT passed, extractor, sandbox, vram_gpu_mb, vram_used_mb, model_total_mb, wall_s, tps, "
                         "runner_commit FROM run_logs").fetchone()
        self.assertEqual(tuple(row)[:7], (1, LABELS["extractor"], "sbx", 9000, 5, 5, entry["seconds"]))
        self.assertEqual((row["tps"], row["runner_commit"]), (50.0, "abc1234"))
        db.close()


class DurableErrors(unittest.TestCase):
    def test_second_error_drops_the_task_even_if_the_log_is_lost(self):
        db = _db(Path(tempfile.mkdtemp()))
        self.assertFalse(v3.record_error({}, "phi4:14b", "t1", 0, "HTTP 500", db, "R"))
        lost = {}
        self.assertTrue(v3.record_error(lost, "phi4:14b", "t1", 0, "HTTP 500", db, "R"))
        self.assertEqual(lost["dropped_tasks"], ["t1"])
        self.assertEqual(store.dropped_tasks(db, "R"), {"t1"})
        self.assertFalse(v3.record_error({}, "phi4:14b", "t2", 0, "x", db, "R"), "a different call")
        db.close()

    def test_has_extractor_fix_reads_merge_base(self):
        with patch.object(v3, "_git", return_value=v3.subprocess.CompletedProcess([], 1, "", "")) as git:
            self.assertFalse(v3.has_extractor_fix())
        git.assert_called_once_with("merge-base", "--is-ancestor", "1970efc", "HEAD")
        if v3._git("cat-file", "-e", "1970efc").returncode:
            self.skipTest("needs commit 1970efc (not in the public copy)")
        self.assertTrue(v3.has_extractor_fix(), "this checkout contains 1970efc")


class Harness:
    """Patches everything main() touches outside the process; records the order of Ollama-side events."""
    HEAD = "f" * 40

    def __init__(self, fail_chat_at=None, short_after_chat=False, prereg=True, head=None, extractor_fix=True):
        self.tmp = Path(tempfile.mkdtemp())
        self.events = []
        self.chats = 0
        self.fail_chat_at = fail_chat_at
        self.short_after_chat = short_after_chat
        self.prereg, self.head, self.extractor_fix = prereg, head or self.HEAD, extractor_fix

    def post(self, path, body, timeout):
        self.events.append((path, body["model"], timeout))
        if path == "/api/show":
            return {"system": v3.MODELFILE_SYSTEM[body["model"]]}
        if path == "/api/chat":
            self.chats += 1
            if self.chats == self.fail_chat_at:
                import urllib.error
                raise urllib.error.HTTPError("u", 500, "Internal Server Error", None, None)
            return {"message": {"content": "def f():\n    return 1\n"}, "eval_count": 10, "eval_duration": 1e9}
        return {}

    def ps(self, model):
        size = 100 * v3.MIB
        short = self.short_after_chat and self.events and self.events[-1][0] == "/api/chat"
        return (size - 1 if short else size, size)

    def run(self, argv):
        p = [patch.object(v3.runner, "_check_git_dirty"),
             patch.object(v3, "has_extractor_fix", return_value=self.extractor_fix),
             patch.object(v3, "committed_prereg", return_value=f"## {v3.PREREG}" if self.prereg else ""),
             patch.object(v3, "head_sha", return_value=self.head),
             patch.object(v3, "LOGS", self.tmp),
             patch.object(v3.store, "DB_PATH", self.tmp / "results.db"),
             patch.object(v3.sandbox, "preflight", return_value="sbx"),
             patch.object(v3.hardware, "collect", return_value={"collected_at": "t", "gpu": {"driver": "d"}}),
             patch.object(v3.runner, "git_commit", return_value="abc1234"),
             patch.object(v3.hardware, "_ollama_version", return_value="0.40.17"),
             patch.object(v3.runner, "model_digests", return_value={m: d + "ffff" for m, d in v3.DIGESTS.items()}),
             patch.object(v3.runner, "_post", side_effect=self.post),
             patch.object(v3, "ps_bytes", side_effect=self.ps),
             patch.object(v3.runner, "unload_model", side_effect=lambda m: self.events.append(("unload", m, None))),
             patch.object(v3.runner, "wait_for_unload"),
             patch.object(v3.runner, "vram_nvidia_smi", return_value=9000),
             patch.object(v3.pipeline, "run_tests", return_value={"passed": True, "detail": "exit 0"})]
        for x in p:
            x.start()
        try:
            import contextlib
            import io
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                v3.main(argv)
            return None
        except SystemExit as e:
            return str(e.code)
        finally:
            for x in reversed(p):
                x.stop()

    def rows(self, db_name="results.db"):
        with sqlite3.connect(self.tmp / db_name) as db:
            return db.execute("SELECT model, task_id, run, extractor, sandbox, wall_s, vram_gpu_mb, runner_commit "
                              "FROM run_logs ORDER BY id").fetchall()

    def run_id(self):
        return next(self.tmp.glob("coder_hard_v3_*.json")).stem[len("coder_hard_v3_"):]


class EndToEnd(unittest.TestCase):
    def test_full_run_blocks_checks_unloads_and_labels(self):
        h = Harness()
        self.assertIsNone(h.run(["--go"]))
        rows = h.rows()
        self.assertEqual(len(rows), 360)
        self.assertEqual([r[0] for r in rows], [m for m in v3.MODELS for _ in range(90)], "one block per model")
        self.assertEqual({(r[3], r[4], r[6], r[7]) for r in rows}, {("pipeline.extract_code@abc1234", "sbx", 9000,
                                                                     "abc1234")})
        self.assertTrue(all(r[5] is not None for r in rows), "wall_s in every row")
        starts = [m for path, m, _t in h.events if path == "/api/show"]
        self.assertEqual(starts, v3.MODELS, "block-start checks once per block, in order")
        loads = [(m, t) for path, m, t in h.events if path == "/api/generate"]
        self.assertEqual(loads, [(m, 600) for m in v3.MODELS], "load timeout 600")
        unloads = [m for path, m, _t in h.events if path == "unload"]
        self.assertEqual(unloads, v3.MODELS, "unload between blocks and at the end")
        for i, m in enumerate(v3.MODELS[1:], 1):   # previous model unloaded before the next block's checks
            self.assertLess(h.events.index(("unload", v3.MODELS[i - 1], None)), h.events.index(("/api/show", m, 30)))
        with sqlite3.connect(h.tmp / "results.db") as db:
            self.assertEqual(db.execute("SELECT start_commit FROM coder_v3_runs").fetchall(), [(Harness.HEAD,)])

    def test_error_stops_and_resume_restarts_the_block_with_its_checks(self):
        h = Harness(fail_chat_at=181)   # phi4 block, first call
        msg = h.run(["--go"])
        self.assertIn("ERROR at phi4:14b", msg)
        self.assertEqual(len(h.rows()), 180)
        run_id = h.run_id()
        h.events.clear()
        self.assertIsNone(h.run(["--go", "--resume", run_id]))
        self.assertEqual(len(h.rows()), 360)
        self.assertEqual([m for path, m, _t in h.events if path == "/api/show"], ["phi4:14b", "codestral:22b"],
                         "resume runs the block-start checks of the block it re-enters")
        first_chat = next(i for i, e in enumerate(h.events) if e[0] == "/api/chat")
        self.assertEqual(h.events[first_chat - 1], ("/api/generate", "phi4:14b", 600))

    def test_resume_refusals_make_no_calls(self):
        h = Harness()
        self.assertIn("no log", h.run(["--go", "--resume", "nope"]))
        h2 = Harness(fail_chat_at=1)
        h2.run(["--go"])
        run_id = h2.run_id()
        h2.events.clear()
        h2.head = "e" * 40
        self.assertIn("differs from the run's start commit", h2.run(["--go", "--resume", run_id]))
        h2.head = Harness.HEAD
        with sqlite3.connect(h2.tmp / "results.db") as db:
            db.execute("UPDATE coder_v3_runs SET start_commit = 'other'")
        self.assertIn("differs from the run's start commit", h2.run(["--go", "--resume", run_id]), "DB commit checked")
        self.assertEqual(h2.events, [], "no Ollama call on any refusal")

    def test_start_refusals(self):
        for h, needle in ((Harness(prereg=False), "pre-registration"), (Harness(extractor_fix=False), "1970efc")):
            self.assertIn(needle, h.run(["--go"]))
            self.assertEqual(h.events, [])
        h = Harness()
        with patch.object(v3, "ROLE_HASH", "0" * 16):
            self.assertIn("hash", h.run(["--go"]))
        with patch.object(v3.runner, "_tasks_sha", return_value="bad"):
            self.assertEqual(h.run(["--go"]), "1", "role guard (tasks_sha) exits 1")
        self.assertEqual(h.events, [])

    @needs_smoke_task
    def test_smoke_pass_needs_exactly_4_rows_and_full_gpu_after_each_call(self):
        h = Harness()
        self.assertIsNone(h.run(["--go", "--smoke", "--scratch-db", str(h.tmp / "scratch.db")]))
        rows = h.rows("scratch.db")
        self.assertEqual([r[0] for r in rows], v3.MODELS)
        self.assertFalse((h.tmp / "results.db").exists(), "smoke never touches results.db")
        short = Harness(short_after_chat=True)
        self.assertEqual(short.run(["--go", "--smoke", "--scratch-db", str(short.tmp / "scratch.db")]), "1")

    @needs_smoke_task
    def test_smoke_with_3_rows_exits_1(self):
        h = Harness()
        real = v3.store.save_run

        def save_run(db, hw_id, **kw):   # the codestral row is lost; its call still succeeds on the GPU
            if kw["model"] != "codestral:22b":
                real(db, hw_id, **kw)
        with patch.object(v3.store, "save_run", side_effect=save_run):
            self.assertEqual(h.run(["--go", "--smoke", "--scratch-db", str(h.tmp / "scratch.db")]), "1")
        self.assertEqual(len(h.rows("scratch.db")), 3)
        self.assertEqual(sum(1 for e in h.events if e[0] == "/api/chat"), 4)


class StoreExtractor(unittest.TestCase):
    def test_save_run_stores_the_extractor_label(self):
        path = Path(tempfile.mkdtemp()) / "t.db"
        db = store.open_db(path)
        store.save_run(db, None, role_id="r", role_file_hash="h", model="m", model_digest="d", task_id="t", run=0,
                       passed=True, failure_type="pass", check_detail="exit 0", tps=1.0, load_ms=1.0, timed_out=False,
                       vram_used_mb=None, temperature=0.2, think=False, runner_commit="c", driver_version=None,
                       output="x", run_id="run", sandbox="s", extractor="pipeline.extract_code@abc")
        self.assertEqual(db.execute("SELECT extractor FROM run_logs").fetchone()[0], "pipeline.extract_code@abc")
        db.close()


if __name__ == "__main__":
    unittest.main()
