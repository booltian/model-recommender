#!/usr/bin/env python3
"""Tests for pipeline.py -- no Ollama, no model calls (pipeline.ask_full is mocked).

Run from project root:
    python tests/test_pipeline.py
"""
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import urllib.error
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pipeline

SEP = "-" * 60
FINAL_REPORT = {"roles": {"coder": {"status": "FINAL", "pick": "coder-model:7b"}}}
RAW = "<think>hmm</think>Here you go:\n```python\ndef f():\n    return 1\n```\n"
FAKE_DETAILS = {"hardware": {"gpu": {"name": "Fake GPU", "vram_mb": 16384, "driver": "1"}, "ram_gb": 32.0,
                             "ollama_version": "0.0-test"},
                "model_digest": "abc123def456", "gpu_used_mb": 6100, "model_vram_mb": 5200, "model_size_mb": 5300}


def _full(content, tps=50.0, load_ms=10.0, thinking="", done_reason="stop", output_tokens=100):
    """What pipeline.ask_full returns, for mocks."""
    return {"content": content, "thinking": thinking, "tps": tps, "load_ms": load_ms,
            "output_tokens": output_tokens, "prompt_tokens": 20, "done_reason": done_reason}


def _ran(program, returncode=0, err=""):
    """What the fake sandbox returns. A program that reaches its end has printed its last line, the secret one."""
    return returncode, program.split("'")[-2] if returncode == 0 else "", err, False


def _run(argv, report=FINAL_REPORT, ask_return=(RAW, 50.0, 10.0), confirm=None, log_dir=None, details=FAKE_DETAILS,
         ask_error=None, full=None):
    """Run pipeline.main with the recommender and Ollama mocked. Returns (exit_code, ask_mock, stdout)."""
    out = io.StringIO()
    patches = [
        patch.object(pipeline.recommend, "build_report", return_value=([], report, 0)),
        patch.object(pipeline, "ask_full", side_effect=ask_error or (lambda *a: full or _full(*ask_return))),
        patch.object(pipeline, "LOG_DIR", log_dir or Path(tempfile.mkdtemp())),
        patch.object(pipeline, "run_details", return_value=details),
    ]
    if confirm is not None:
        patches.append(patch.object(pipeline, "_ask_yes_no", confirm))
    with contextlib.ExitStack() as stack:
        mocks = [stack.enter_context(p) for p in patches]
        stack.enter_context(contextlib.redirect_stdout(out))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        code = pipeline.main(argv)
    return code, mocks[1], out.getvalue()


def test_no_go_calls_no_model():
    code, ask, out = _run(["write f"])
    assert code == 2, code
    assert ask.call_count == 0
    assert "coder-model:7b" in out
    print("PASS  without --go: exit 2, model not called, pick shown")


def test_go_uses_recommender_pick_and_role_settings():
    code, ask, out = _run(["write f", "--go"])
    assert code == 0, code
    assert ask.call_count == 1
    model, prompt, role, think = ask.call_args[0]
    assert model == "coder-model:7b"
    assert think is False, think
    assert role["id"] == "coder"
    assert prompt.endswith(pipeline.OUTPUT_INSTRUCTION)
    print("PASS  --go: one call, recommender pick, think=False from roles/coder.yaml")


def test_code_extracted_and_think_stripped():
    _code, _ask, out = _run(["write f", "--go"])
    assert "def f():" in out
    assert "hmm" not in out and "Here you go" not in out
    print("PASS  output shows extracted code only (no think text, no prose)")


def test_no_final_pick_exits():
    for report in ({"roles": {"coder": {"status": "NO_PICK", "pick": None}}},
                   {"roles": {"coder": {"status": "PROVISIONAL", "pick": "m"}}}):
        try:
            _run(["write f", "--go"], report=report)
        except SystemExit as e:
            assert "no FINAL coder pick" in str(e)
        else:
            raise AssertionError(f"expected exit for {report}")
    print("PASS  NO_PICK or PROVISIONAL coder: exits, model not called")


def test_model_override_skips_recommender():
    code, ask, out = _run(["write f", "--go", "--model", "other:1b"],
                          report={"roles": {}})
    assert code == 0
    assert ask.call_args[0][0] == "other:1b"
    assert "override" in out
    print("PASS  --model override is used and labelled as an override")


def test_prompt_instruction_not_duplicated():
    p = pipeline.build_prompt("Write f. Return only Python code.")
    assert p.count(pipeline.OUTPUT_INSTRUCTION) == 1
    print("PASS  output instruction appended once")


def test_out_not_written_when_declined():
    target = Path(tempfile.mkdtemp()) / "f.py"
    _run(["write f", "--go", "--out", str(target)], confirm=lambda q: False)
    assert not target.exists()
    print("PASS  --out declined: file not created")


def test_out_written_when_confirmed():
    target = Path(tempfile.mkdtemp()) / "f.py"
    _run(["write f", "--go", "--out", str(target)], confirm=lambda q: True)
    assert target.read_text(encoding="utf-8") == "def f():\n    return 1\n"
    print("PASS  --out confirmed: file holds the extracted code")


def test_existing_file_kept_when_declined():
    target = Path(tempfile.mkdtemp()) / "f.py"
    target.write_text("ORIGINAL", encoding="utf-8")
    questions = []
    _run(["write f", "--go", "--out", str(target)],
         confirm=lambda q: questions.append(q) or False)
    assert target.read_text(encoding="utf-8") == "ORIGINAL"
    assert "OVERWRITTEN" in questions[0]
    print("PASS  existing file: overwrite warning shown, kept when declined")


def test_yes_no_accepts_piped_answer_with_bom():
    for answer, expected in (("﻿y", True), ("﻿YES ", True), ("y", True), ("﻿n", False), ("", False)):
        with patch("builtins.input", return_value=answer), contextlib.redirect_stdout(io.StringIO()):
            assert pipeline._ask_yes_no("q? ") is expected, (answer, expected)
    print("PASS  yes/no prompt: a BOM in front of piped 'y' is ignored; 'n' and empty still decline")


def test_log_written_with_prompt_and_raw_output():
    log_dir = Path(tempfile.mkdtemp())
    _run(["write f", "--go"], log_dir=log_dir)
    logs = list(log_dir.glob("*.json"))
    assert len(logs) == 1, logs
    rec = json.loads(logs[0].read_text(encoding="utf-8"))
    assert rec["model"] == "coder-model:7b"
    assert rec["raw_output"] == RAW
    assert rec["prompt"].startswith("write f")
    print("PASS  one log file with model, prompt and raw output")


def test_log_and_output_hold_vram_and_hardware():
    log_dir = Path(tempfile.mkdtemp())
    _code, _ask, out = _run(["write f", "--go"], log_dir=log_dir)
    rec = json.loads(next(log_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert rec["details"] == FAKE_DETAILS, rec.get("details")
    assert "vram:        model 5200 MB on GPU of 5300 MB loaded; GPU 6100 / 16384 MB used (Fake GPU)" in out, out
    assert "load 10 ms" in out
    print("PASS  run log holds hardware, model digest and VRAM; the run prints a vram line")


def test_run_details_reads_runner_and_hardware_and_survives_ollama_down():
    with patch.object(pipeline.runner, "vram_from_ps", return_value=(5200, 5300)), \
         patch.object(pipeline.runner, "vram_nvidia_smi", return_value=6100), \
         patch.object(pipeline.runner, "model_digests", return_value={"m:7b": "abc123def456"}), \
         patch.object(pipeline.hardware, "collect", return_value={"gpu": None}):
        d = pipeline.run_details("m:7b")
    assert d == {"hardware": {"gpu": None}, "model_digest": "abc123def456", "gpu_used_mb": 6100,
                 "model_vram_mb": 5200, "model_size_mb": 5300}, d
    with patch.object(pipeline.runner, "vram_from_ps", return_value=None), \
         patch.object(pipeline.runner, "vram_nvidia_smi", return_value=None), \
         patch.object(pipeline.runner, "model_digests", side_effect=ConnectionRefusedError("down")), \
         patch.object(pipeline.hardware, "collect", return_value={"gpu": None}):
        d = pipeline.run_details("m:7b")
    assert d["model_digest"] is None and d["model_vram_mb"] is None and d["gpu_used_mb"] is None, d
    assert "model None MB on GPU" in pipeline.describe_details(d) and "GPU unknown" in pipeline.describe_details(d)
    print("PASS  run_details: VRAM from /api/ps and nvidia-smi, digest; None (no crash) when Ollama or GPU is unavailable")


def test_task_required_exactly_once():
    for argv in ([], ["write f", "--task-file", "x.txt"]):
        try:
            _run(argv)
        except SystemExit as e:
            assert e.code == 2
        else:
            raise AssertionError(f"expected usage error for {argv}")
    print("PASS  task text and --task-file: exactly one required")


# Shaped like the real recommender output on 2026-11-13.
MIXED_REPORT = {"roles": {
    "coder": {"status": "FINAL", "pick": "coder-model:7b", "pick_think": 0, "caveat": None},
    "planner": {"status": "PROVISIONAL", "pick": "old-planner:4b", "pick_think": 0,
                "caveat": "unvalidated (instrument audit failed, see planner_v2)"},
    "planner_v2": {"status": "NO_PICK", "pick": None},
    "critic": {"status": "NO_PICK", "pick": None},
}}


def test_stages_without_a_validated_pick_are_skipped():
    planner, coder, critic = pipeline.resolve_stages(MIXED_REPORT)
    assert [s["stage"] for s in (planner, coder, critic)] == ["planner", "coder", "critic"]
    assert planner["model"] is None and critic["model"] is None
    assert coder["model"] == "coder-model:7b" and coder["role"] == "coder"
    assert "planner_v2: NO_PICK" in planner["reason"] and "planner: PROVISIONAL" in planner["reason"]
    assert "old-planner:4b not used" in planner["reason"] and "unvalidated" in planner["reason"]
    assert critic["reason"] == "no validated pick (critic: NO_PICK)"
    print("PASS  NO_PICK and unvalidated PROVISIONAL roles give a skipped stage, with the reason")


def test_final_pick_with_caveat_is_not_used():
    report = {"roles": {"critic": {"status": "FINAL", "pick": "c:1b", "caveat": "unvalidated (x)"}}}
    assert pipeline.resolve_stage(report, "critic")["model"] is None
    report["roles"]["coder"] = {"status": "FINAL", "pick": "m", "caveat": "unvalidated (x)"}
    try:
        pipeline.resolve_coder(report)
    except SystemExit as e:
        assert "no FINAL coder pick" in str(e) and "unvalidated" in str(e)
    else:
        raise AssertionError("a coder pick with a caveat must not be used")
    print("PASS  a FINAL pick that carries a caveat is not used (stage skipped; coder exits)")


def test_planner_v2_preferred_then_legacy_planner():
    both = {"roles": {"planner_v2": {"status": "FINAL", "pick": "new:9b", "pick_think": 1},
                      "planner": {"status": "FINAL", "pick": "old:4b"}}}
    stage = pipeline.resolve_stage(both, "planner")
    assert (stage["model"], stage["role"], stage["think"]) == ("new:9b", "planner_v2", 1)
    legacy = {"roles": {"planner_v2": {"status": "NO_PICK", "pick": None},
                        "planner": {"status": "FINAL", "pick": "old:4b"}}}
    assert pipeline.resolve_stage(legacy, "planner")["role"] == "planner"
    assert pipeline.resolve_stage({"roles": {}}, "planner")["model"] is None
    print("PASS  planner stage: planner_v2 first, then planner, skipped when neither is validated")


def test_run_prints_stage_plan_and_calls_only_the_coder():
    log_dir = Path(tempfile.mkdtemp())
    code, ask, out = _run(["write f", "--go"], report=MIXED_REPORT, log_dir=log_dir)
    assert code == 0 and ask.call_count == 1 and ask.call_args[0][0] == "coder-model:7b"
    assert "planner  SKIPPED  no validated pick" in out and "critic   SKIPPED  no validated pick" in out
    assert "coder    coder-model:7b  [coder pick (FINAL)]" in out
    rec = json.loads(next(log_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert [(s["stage"], s["model"]) for s in rec["stages"]] == [
        ("planner", None), ("coder", "coder-model:7b"), ("critic", None)]
    print("PASS  run prints the stage plan, calls the coder once, and logs the stages")


def test_validated_pick_for_unbuilt_stage_is_reported_not_run():
    report = {"roles": {"coder": {"status": "FINAL", "pick": "coder-model:7b"},
                        "critic": {"status": "FINAL", "pick": "critic-model:8b"}}}
    code, ask, out = _run(["write f", "--go"], report=report)
    assert code == 0 and ask.call_count == 1 and ask.call_args[0][0] == "coder-model:7b"
    assert "critic   NOT RUN  critic-model:8b" in out and "no critic stage yet" in out
    print("PASS  a validated critic pick is reported as NOT RUN (stage not built), never called silently")


def test_model_override_reports_recommender_not_consulted():
    code, ask, out = _run(["write f", "--model", "other:1b"], report={"roles": {}})
    assert code == 2 and ask.call_count == 0
    assert out.count("SKIPPED  recommender not consulted (--model override)") == 2
    print("PASS  --model override: planner and critic shown as skipped, recommender not consulted")


def _tests_file(text="assert f() == 1\n") -> Path:
    path = Path(tempfile.mkdtemp()) / "tests.py"
    path.write_text(text, encoding="utf-8")
    return path


def test_tests_pass_runs_in_sandbox_and_is_logged():
    log_dir = Path(tempfile.mkdtemp())
    order = []
    with patch.object(pipeline.sandbox, "preflight", side_effect=lambda c: order.append("preflight") or "fake-box"), \
         patch.object(pipeline.sandbox, "active_label", return_value="fake-box"), \
         patch.object(pipeline.sandbox, "run_python", side_effect=lambda p, **k: _ran(p)) as box:
        code, ask, out = _run(["write f", "--go", "--tests", str(_tests_file())], log_dir=log_dir)
    assert code == 0 and ask.call_count == 1 and box.call_count == 1
    assert box.call_args[0][0].startswith("def f():\n    return 1\n\n\nassert f() == 1\n\n"), repr(box.call_args[0][0])
    assert "tests: PASS  [exit 0]  sandbox: fake-box" in out and "sandbox:     fake-box" in out
    rec = json.loads(next(log_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert rec["check"] == {"passed": True, "detail": "exit 0", "sandbox": "fake-box"}
    print("PASS  --tests: code + tests go to the sandbox once; PASS printed and logged; exit 0")


def test_tests_fail_gives_exit_1_and_warns_before_writing():
    asked = []
    target = Path(tempfile.mkdtemp()) / "out.py"
    err = "Traceback (most recent call last):\nAssertionError\n"
    with patch.object(pipeline.sandbox, "preflight", return_value="fake-box"), \
         patch.object(pipeline.sandbox, "active_label", return_value="fake-box"), \
         patch.object(pipeline.sandbox, "run_python", return_value=(1, "", err, False)):
        code, _ask, out = _run(["write f", "--go", "--tests", str(_tests_file()), "--out", str(target)],
                               confirm=lambda q: asked.append(q) or False)
    assert code == 1 and "tests: FAIL  [exit 1: AssertionError]" in out
    assert "WARNING: the tests FAILED" in out and len(asked) == 1 and not target.exists()
    print("PASS  --tests failing: exit 1, FAIL printed, warning shown before the write question")


def test_no_sandbox_exits_before_the_model_is_called():
    def unavailable(_choice):
        raise pipeline.sandbox.SandboxUnavailable("no sandbox available.")
    with patch.object(pipeline.sandbox, "preflight", side_effect=unavailable), \
         patch.object(pipeline, "ask_full") as ask:
        try:
            _run(["write f", "--go", "--tests", str(_tests_file())])
        except SystemExit as e:
            assert "--tests needs a sandbox" in str(e)
        else:
            raise AssertionError("expected exit when no sandbox is available")
    assert ask.call_count == 0
    print("PASS  --tests with no sandbox: exits before any model call; no host fallback")


def test_without_tests_nothing_is_executed():
    with patch.object(pipeline.sandbox, "preflight") as pre, patch.object(pipeline.sandbox, "run_python") as box:
        code, _ask, out = _run(["write f", "--go"])
    assert code == 0 and pre.call_count == 0 and box.call_count == 0
    assert "tests: not run (no --tests)" in out and "(not executed)" in out
    print("PASS  without --tests the sandbox is never touched and the code is not executed")


def test_tests_without_go_touches_nothing():
    with patch.object(pipeline.sandbox, "preflight") as pre:
        code, ask, out = _run(["write f", "--tests", str(_tests_file())])
    assert code == 2 and ask.call_count == 0 and pre.call_count == 0
    assert "run in the sandbox" in out
    print("PASS  --tests without --go: plan shown, no model call, no sandbox set-up")


def test_ollama_unreachable_gives_clear_error_and_no_log():
    log_dir = Path(tempfile.mkdtemp())
    with patch.object(pipeline, "ask_full", side_effect=ConnectionRefusedError("refused")):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                with patch.object(pipeline.recommend, "build_report", return_value=([], FINAL_REPORT, 0)), \
                     patch.object(pipeline, "LOG_DIR", log_dir):
                    pipeline.main(["write f", "--go"])
        except SystemExit as e:
            assert "could not get an answer from Ollama" in str(e) and "Is it running?" in str(e)
        else:
            raise AssertionError("expected a clean exit when Ollama is unreachable")
    assert list(log_dir.glob("*.json")) == []
    print("PASS  Ollama unreachable: one-line error, no traceback, no log written")


def test_live_tests_in_real_sandbox():
    try:
        label = pipeline.sandbox.preflight("auto")
    except pipeline.sandbox.SandboxUnavailable as e:
        print(f"SKIP  (no sandbox available: {str(e)[:80]})")
        return
    good = "```python\ndef f():\n    return 1\n```"
    bad = "```python\ndef f():\n    return 2\n```"
    code_good, _a, out_good = _run(["write f", "--go", "--tests", str(_tests_file())], ask_return=(good, 1.0, 1.0))
    code_bad, _a, out_bad = _run(["write f", "--go", "--tests", str(_tests_file())], ask_return=(bad, 1.0, 1.0))
    assert code_good == 0 and f"tests: PASS  [exit 0]  sandbox: {label}" in out_good, out_good[-200:]
    assert code_bad == 1 and "tests: FAIL  [exit 1: AssertionError]" in out_bad, out_bad[-200:]
    print(f"PASS  LIVE {label}: a correct answer passes the tests, a wrong one fails with exit 1")


def test_log_holds_tests_text_and_sha256():
    for text in ("assert f() == 1\n", "# café – ٥\nassert f() == 1\n"):
        log_dir = Path(tempfile.mkdtemp())
        with patch.object(pipeline.sandbox, "preflight", return_value="fake-box"), \
             patch.object(pipeline.sandbox, "active_label", return_value="fake-box"), \
             patch.object(pipeline.sandbox, "run_python", side_effect=lambda p, **k: _ran(p)):
            _run(["write f", "--go", "--tests", str(_tests_file(text))], log_dir=log_dir)
        rec = json.loads(next(log_dir.glob("*.json")).read_text(encoding="utf-8"))
        assert rec["tests_text"] == text, repr(rec["tests_text"])
        assert rec["tests_sha256"] == hashlib.sha256(text.encode("utf-8")).hexdigest()
        keys = list(rec)
        assert keys[keys.index("tests_file") + 1:keys.index("tests_file") + 3] == ["tests_text", "tests_sha256"], keys
    print("PASS  --tests run: log holds tests_text and its sha256, non-ASCII text round-trips")


def test_log_without_tests_has_no_tests_text():
    log_dir = Path(tempfile.mkdtemp())
    _run(["write f", "--go"], log_dir=log_dir)
    rec = json.loads(next(log_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert "tests_text" not in rec and "tests_sha256" not in rec, list(rec)
    assert rec["tests_file"] is None
    print("PASS  run without --tests: no tests_text or tests_sha256 in the log")


def _code_file(text="def f():\n    return 1\n") -> Path:
    path = Path(tempfile.mkdtemp()) / "code.py"
    path.write_text(text, encoding="utf-8")
    return path


def _run_check(argv, returncode=0, err=""):
    """Run main with --check and a fake sandbox. Returns (exit_code, build_report, ask, run_python, log_dir, stdout)."""
    log_dir = Path(tempfile.mkdtemp())
    out = io.StringIO()
    with patch.object(pipeline.recommend, "build_report") as rep, \
         patch.object(pipeline, "ask_full") as ask, \
         patch.object(pipeline, "LOG_DIR", log_dir), \
         patch.object(pipeline.sandbox, "preflight", return_value="fake-box"), \
         patch.object(pipeline.sandbox, "active_label", return_value="fake-box"), \
         patch.object(pipeline.sandbox, "run_python", side_effect=lambda p, **k: _ran(p, returncode, err)) as box, \
         contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = pipeline.main(argv)
    return code, rep, ask, box, log_dir, out.getvalue()


def test_check_only_pass_no_model_no_recommender_no_log():
    code, rep, ask, box, log_dir, out = _run_check(["--check", str(_code_file()), "--tests", str(_tests_file())])
    assert code == 0 and rep.call_count == 0 and ask.call_count == 0 and box.call_count == 1
    # the file runs as written: no strip_think, no fence extraction
    assert box.call_args[0][0].startswith("def f():\n    return 1\n\n\nassert f() == 1\n\n"), repr(box.call_args[0][0])
    assert out.strip() == "tests: PASS  [exit 0]  sandbox: fake-box", out
    assert list(log_dir.iterdir()) == []
    print("PASS  --check: file + tests run in the sandbox once; no model, no recommender, no log; exit 0")


def test_check_only_fail_exits_1():
    err = "Traceback (most recent call last):\nAssertionError\n"
    code, _rep, _ask, _box, log_dir, out = _run_check(
        ["--check", str(_code_file()), "--tests", str(_tests_file())], returncode=1, err=err)
    assert code == 1 and "tests: FAIL  [exit 1: AssertionError]  sandbox: fake-box" in out, out
    assert list(log_dir.iterdir()) == []
    print("PASS  --check failing: FAIL printed, exit 1, no log")


def test_check_only_rejects_go_task_file_and_missing_tests():
    code_file, tests_file = str(_code_file()), str(_tests_file())
    for argv in (["--check", code_file, "--tests", tests_file, "--go"],
                 ["--check", code_file, "--tests", tests_file, "--task-file", "x.txt"],
                 ["--check", code_file, "--tests", tests_file, "--model", "m:1b"],
                 ["--check", code_file, "--tests", tests_file, "--out", "o.py"],
                 ["--check", code_file]):
        try:
            _run_check(argv)
        except SystemExit as e:
            assert e.code == 2, (argv, e.code)
        else:
            raise AssertionError(f"expected usage error for {argv}")
    print("PASS  --check with --go, --task-file, --model or --out, or without --tests: usage error (exit 2)")


def test_live_check_only_in_real_sandbox():
    try:
        label = pipeline.sandbox.preflight("auto")
    except pipeline.sandbox.SandboxUnavailable as e:
        print(f"SKIP  (no sandbox available: {str(e)[:80]})")
        return
    results = []
    for body in ("def f():\n    return 1\n", "def f():\n    return 2\n"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pipeline.main(["--check", str(_code_file(body)), "--tests", str(_tests_file())])
        results.append((code, out.getvalue()))
    assert results[0][0] == 0 and f"tests: PASS  [exit 0]  sandbox: {label}" in results[0][1], results[0]
    assert results[1][0] == 1 and "tests: FAIL  [exit 1: AssertionError]" in results[1][1], results[1]
    print(f"PASS  LIVE --check {label}: correct file passes (exit 0), wrong file fails (exit 1)")


def test_live_code_that_stops_before_the_tests_fails():
    try:
        label = pipeline.sandbox.preflight("auto")
    except pipeline.sandbox.SandboxUnavailable as e:
        print(f"SKIP  (no sandbox available: {str(e)[:80]})")
        return
    for end in ("exit()", "raise SystemExit(0)", "import os; os._exit(0)"):
        check = pipeline.run_tests(f"def f():\n    return 2\n{end}\n", "assert f() == 1\n")
        assert (check["passed"], check["detail"]) == (False, "ended before the tests were done"), (end, check)
    check = pipeline.run_tests("def f():\n    return 1\nprint('no newline', end='')\n", "assert f() == 1\n")
    assert (check["passed"], check["detail"]) == (True, "exit 0"), check
    print(f"PASS  LIVE {label}: code that ends the program before the tests fails; code that prints still passes")


def _task_dir(task="write f", tests="assert f() == 1\n") -> Path:
    """A task folder inside its own temp parent, so nothing lands next to the system temp dir."""
    d = Path(tempfile.mkdtemp()) / "my_task"
    d.mkdir()
    if task is not None:
        (d / "task.txt").write_text(task, encoding="utf-8")
    if tests is not None:
        (d / "tests.py").write_text(tests, encoding="utf-8")
    return d


def _run_dir(argv, codes=(0,), confirm=lambda q: True, ollama_version="0.0-test", vram=(5200, 5300), **kw):
    """_run with a fake sandbox and fake run details; run_python returns the exit codes in order.

    Returns (exit, ask, run_python, stdout)."""
    results = iter(codes)
    details = {**FAKE_DETAILS, "hardware": {**FAKE_DETAILS["hardware"], "ollama_version": ollama_version},
               "model_vram_mb": vram[0], "model_size_mb": vram[1]}
    with patch.object(pipeline.sandbox, "preflight", return_value="fake-box"), \
         patch.object(pipeline.sandbox, "active_label", return_value="fake-box"), \
         patch.object(pipeline.sandbox, "run_python",
                      side_effect=lambda p, **k: _ran(p, next(results), "Traceback\nAssertionError\n")) as box:
        code, ask, out = _run(argv, confirm=confirm, details=details, **kw)
    return code, ask, box, out


def _usage_error(argv) -> str:
    """Run main expecting an argparse usage error (exit 2); return what it printed to stderr."""
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            pipeline.main(argv)
    except SystemExit as e:
        assert e.code == 2, (argv, e.code)
        return err.getvalue()
    raise AssertionError(f"expected usage error for {argv}")


def test_task_dir_reads_task_and_tests_and_writes_result():
    d = _task_dir(task="write f please")
    code, ask, box, out = _run_dir(["--task-dir", str(d), "--go"])
    assert code == 0 and ask.call_count == 1 and box.call_count == 1
    assert ask.call_args[0][1].startswith("write f please"), ask.call_args[0][1]
    assert "\n\nassert f() == 1\n\n" in box.call_args[0][0], repr(box.call_args[0][0])
    assert f"tests from {d / 'tests.py'}" in out
    assert (d / "result.py").read_text(encoding="utf-8") == "def f():\n    return 1\n"
    print("PASS  --task-dir: task.txt is the prompt, tests.py runs in the sandbox, result.py written")


def test_task_dir_missing_files_refused():
    for missing, d in (("task.txt", _task_dir(task=None)), ("tests.py", _task_dir(tests=None))):
        msg = _usage_error(["--task-dir", str(d), "--go"])
        assert f"{d / missing} is missing" in msg, msg
    print("PASS  --task-dir without task.txt or tests.py: usage error naming the missing file")


def test_task_dir_rejects_task_file_tests_out_and_check():
    d = str(_task_dir())
    for extra in (["--task-file", "x.txt"], ["--tests", "t.py"], ["--out", "o.py"]):
        msg = _usage_error(["--task-dir", d, "--go"] + extra)
        assert "--task-dir cannot be combined" in msg, msg
    assert "--check cannot be combined" in _usage_error(["--check", "c.py", "--tests", "t.py", "--task-dir", d])
    print("PASS  --task-dir with --task-file, --tests, --out or --check: usage error")


OLD_RESULT = "def f():\n    return 1  # hand-fixed\n"


def test_passing_result_is_not_overwritten_and_model_not_called():
    d = _task_dir()
    (d / "result.py").write_text(OLD_RESULT, encoding="utf-8")
    try:
        with patch.object(pipeline, "generate", side_effect=AssertionError("the model was called")):
            _run_dir(["--task-dir", str(d), "--go"], codes=(0,))
    except SystemExit as e:
        assert "already passes its tests" in str(e) and "--force" in str(e), str(e)
    else:
        raise AssertionError("expected refusal when result.py already passes")
    assert (d / "result.py").read_text(encoding="utf-8") == OLD_RESULT
    assert not (d / "result.prev.py").exists()
    print("PASS  result.py that passes: run refused before the model call, file untouched")


def test_force_replaces_passing_result_and_keeps_prev():
    d = _task_dir()
    (d / "result.py").write_text(OLD_RESULT, encoding="utf-8")
    code, ask, box, out = _run_dir(["--task-dir", str(d), "--go", "--force"], codes=(0, 0))
    assert code == 0 and ask.call_count == 1 and box.call_count == 2
    assert "PASSES its tests" in out
    assert (d / "result.prev.py").read_text(encoding="utf-8") == OLD_RESULT
    assert (d / "result.py").read_text(encoding="utf-8") == "def f():\n    return 1\n"
    print("PASS  --force: passing result.py replaced, old copy kept as result.prev.py")


def test_failing_result_is_copied_to_prev_then_overwritten():
    d = _task_dir()
    (d / "result.py").write_text("def f():\n    return 2\n", encoding="utf-8")
    code, ask, box, out = _run_dir(["--task-dir", str(d), "--go"], codes=(1, 0))
    assert code == 0 and ask.call_count == 1 and box.call_count == 2
    assert "FAILS its tests" in out
    assert (d / "result.prev.py").read_text(encoding="utf-8") == "def f():\n    return 2\n"
    assert (d / "result.py").read_text(encoding="utf-8") == "def f():\n    return 1\n"
    print("PASS  failing result.py: copied to result.prev.py, then overwritten")


def test_failing_result_kept_without_prev_when_write_declined():
    d = _task_dir()
    (d / "result.py").write_text("def f():\n    return 2\n", encoding="utf-8")
    _run_dir(["--task-dir", str(d), "--go"], codes=(1, 0), confirm=lambda q: False)
    assert (d / "result.py").read_text(encoding="utf-8") == "def f():\n    return 2\n"
    assert not (d / "result.prev.py").exists()
    print("PASS  write declined: result.py unchanged, no result.prev.py")


def test_force_and_no_log_need_task_dir():
    for flag in ("--force", "--no-log"):
        assert "--force and --no-log only apply with --task-dir" in _usage_error(["write f", "--go", flag])
    print("PASS  --force or --no-log without --task-dir: usage error")


def _log_rows(d: Path) -> list[str]:
    return (d.parent / "TASKS_LOG.md").read_text(encoding="utf-8").splitlines()


def test_task_log_created_with_header_then_appended():
    d = _task_dir()
    _run_dir(["--task-dir", str(d), "--go"], codes=(0,), ollama_version="0.12.3")
    log = d.parent / "TASKS_LOG.md"
    first = log.read_bytes()
    today = datetime.now().strftime("%Y-%m-%d")
    assert _log_rows(d) == ["| Date | Task folder | Model | First call | tok/s | VRAM MB | Ollama | Fix | Lesson |",
                            "|---|---|---|---|---|---|---|---|---|",
                            f"| {today} | my_task | coder-model:7b | PASS | 50.0 | 5200 | 0.12.3 |  |  |"], _log_rows(d)
    (d / "result.py").unlink()
    _run_dir(["--task-dir", str(d), "--go"], codes=(1,), ollama_version="0.12.3", vram=(3000, 5300))
    assert log.read_bytes().startswith(first) and b"\r" not in log.read_bytes()
    assert _log_rows(d)[3:] == [f"| {today} | my_task | coder-model:7b | FAIL | 50.0 | 3000 of 5300 (CPU offload) "
                                "| 0.12.3 |  |  |"], _log_rows(d)
    print("PASS  TASKS_LOG.md: created with a header, one row per run (PASS/FAIL, tok/s, VRAM, Ollama), "
          "CPU offload marked, earlier bytes kept")


def test_task_log_keeps_older_table_and_starts_new_header():
    d = _task_dir()
    old = "# Pipeline task log\n\n| Date | Task folder | Runs | First call | Fix | Tests | Lesson |\n|---|---|---|---|---|---|---|\n| x | y | 1 | pass | none | 3 | z |"
    (d.parent / "TASKS_LOG.md").write_bytes(old.encode("utf-8"))  # no trailing newline on purpose
    _run_dir(["--task-dir", str(d), "--go"], codes=(0,), ollama_version=None, vram=(None, None))
    text = (d.parent / "TASKS_LOG.md").read_text(encoding="utf-8")
    assert text.startswith(old + "\n\n| Date | Task folder | Model |"), repr(text)
    assert text.endswith(" | my_task | coder-model:7b | PASS | 50.0 | ? | ? |  |  |\n"), repr(text)
    print("PASS  TASKS_LOG.md with an older table: kept byte for byte, new header added below it; unknown VRAM/Ollama -> '?'")


def test_no_log_writes_no_task_row():
    d = _task_dir()
    code, _ask, _box, out = _run_dir(["--task-dir", str(d), "--go", "--no-log"], codes=(0,))
    assert code == 0 and not (d.parent / "TASKS_LOG.md").exists() and "task log" not in out
    print("PASS  --no-log: no TASKS_LOG.md row")


def test_no_task_row_without_go_or_when_refused():
    d = _task_dir()
    code, *_ = _run_dir(["--task-dir", str(d)])
    assert code == 2 and not (d.parent / "TASKS_LOG.md").exists()
    (d / "result.py").write_text(OLD_RESULT, encoding="utf-8")
    try:
        _run_dir(["--task-dir", str(d), "--go"], codes=(0,))
    except SystemExit:
        pass
    assert not (d.parent / "TASKS_LOG.md").exists()
    print("PASS  no TASKS_LOG.md row without --go or when a passing result.py refuses the run")


THINKING = ("Let me draft it.\n```python\ndef f():\n    return 2\n```\nWait, that is wrong.\n"
            "    ```python\n    def f():\n        return 1\n    ```\nAn example log line:\n```\n00:00:12 | x\n```\n"
            "Wait, check again. Wait, check again.")


def test_thinking_drafts_takes_last_closed_block_that_parses():
    assert pipeline.thinking_drafts(THINKING) == "def f():\n    return 1", repr(pipeline.thinking_drafts(THINKING))
    broken_last = THINKING + "\n```python\ndef f(:\n    return 3\n```\n"
    assert pipeline.thinking_drafts(broken_last) == "def f():\n    return 1", "a last block that does not parse is skipped"
    cut_off = THINKING + "\n```python\ndef f():\n    return 4\n"  # no closing fence: the context ran out
    assert pipeline.thinking_drafts(cut_off) == "def f():\n    return 1", "an unclosed block is never used"
    assert pipeline.thinking_drafts("```python\ndef f(:\n```") == ""
    assert pipeline.thinking_drafts("no code here") == "" and pipeline.thinking_drafts("") == ""
    print("PASS  thinking_drafts: the LAST closed Python block that parses, dedented; broken, unclosed and plain ``` blocks skipped; none -> ''")


def test_empty_answer_falls_back_to_thinking_drafts_and_says_so():
    d = _task_dir()
    log_dir = Path(tempfile.mkdtemp())
    code, _ask, box, out = _run_dir(["--task-dir", str(d), "--go"], codes=(0,), log_dir=log_dir,
                                    full=_full("", thinking=THINKING, done_reason="length", output_tokens=16019))
    program = box.call_args[0][0]
    assert program.startswith("def f():\n    return 1\n") and "return 2" not in program, repr(program)
    assert "NOTE:        the model's answer was empty (done_reason=length, 16019 tokens)" in out, out
    rec = json.loads(next(log_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert rec["raw_output"] == "" and rec["answer_source"] == "thinking draft" and rec["done_reason"] == "length"
    assert rec["thinking"] == THINKING and rec["output_tokens"] == 16019
    assert _log_rows(d)[2].split("|")[4].strip() == "PASS (from thinking)", _log_rows(d)
    assert (d / "result.py").read_text(encoding="utf-8") == "def f():\n    return 1\n"
    print("PASS  empty answer: code taken from the thinking drafts, NOTE printed, log and TASKS_LOG say 'from thinking'")


def test_real_answer_is_never_replaced_by_thinking():
    log_dir = Path(tempfile.mkdtemp())
    _run(["write f", "--go"], log_dir=log_dir, full=_full(RAW, thinking=THINKING))
    rec = json.loads(next(log_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert rec["answer_source"] == "answer" and rec["raw_output"] == RAW and rec["code"] == "def f():\n    return 1\n"
    print("PASS  non-empty answer: used as before, thinking drafts ignored")


def test_empty_answer_without_drafts_stays_empty():
    log_dir = Path(tempfile.mkdtemp())
    _code, _ask, out = _run(["write f", "--go"], log_dir=log_dir,
                            full=_full("", thinking="Wait. Wait.", done_reason="length"))
    rec = json.loads(next(log_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert rec["answer_source"] == "answer" and rec["code"] == "" and "NOTE:" not in out
    print("PASS  empty answer and no drafts in the thinking: empty code, no fallback claimed")


def test_thinking_drafts_needs_a_top_level_def_of_the_target():
    task = "Write a Python function compose_trs_matrix(translate, rotate_degrees, scale, rotate_order) that ..."
    assert pipeline.target_name(task) == "compose_trs_matrix" and pipeline.target_name("write f") is None
    thinking = ("```python\ndef target(x):\n    return x\n```\n"
                "```python\ndef helper(x):\n    return x * 2\n```\n"
                "```python\nclass A:\n    def target(self):\n        return 0\n```\n")
    assert pipeline.thinking_drafts(thinking, "target") == "def target(x):\n    return x"
    assert pipeline.thinking_drafts(thinking).startswith("class A:"), "no target: the last block that parses"
    assert pipeline.thinking_drafts(thinking, "missing") == ""
    print("PASS  thinking_drafts with a target: the last closed block that parses AND defines it at top level; none -> ''")


def test_empty_answer_with_no_draft_defining_target_is_fail_without_fallback():
    d = _task_dir(task="Write a Python function g(x) that returns x.", tests="assert g(1) == 1\n")
    log_dir = Path(tempfile.mkdtemp())
    code, _ask, _box, out = _run_dir(["--task-dir", str(d), "--go"], codes=(1,), log_dir=log_dir,
                                     full=_full("", thinking=THINKING, done_reason="length", output_tokens=16000))
    rec = json.loads(next(log_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert code == 1 and rec["answer_source"] == "answer" and rec["code"] == "" and "NOTE:" not in out, (code, rec["code"])
    assert _log_rows(d)[2].split("|")[4].strip() == "FAIL", _log_rows(d)
    print("PASS  empty answer whose thinking drafts define only f, task asks for g: FAIL, no fallback code used")


def test_escalate_saves_first_call_code_as_result_first():
    d = _task_dir()
    code, _ask, _box, out = _run_dir(["--task-dir", str(d), "--go", "--escalate", "big:9b"], codes=(1, 0),
                                     ask_error=[_full(WRONG), _full(RAW)])
    assert code == 0 and (d / "result.first.py").read_text(encoding="utf-8") == "def f():\n    return 2\n"
    assert (d / "result.py").read_text(encoding="utf-8") == "def f():\n    return 1\n" and "result.first.py" in out, out
    d = _task_dir()
    _run_dir(["--task-dir", str(d), "--go", "--escalate", "big:9b"], codes=(0,))
    assert not (d / "result.first.py").exists(), "no escalation, no result.first.py"
    print("PASS  --escalate: the failing first call's code is saved as result.first.py; none when the first call passes")


def test_ask_full_sends_the_same_request_as_runner_ask():
    reply = {"message": {"content": "x = 1", "thinking": "hmm"}, "eval_count": 100, "eval_duration": 2e9,
             "load_duration": 5e6, "prompt_eval_count": 7, "done_reason": "stop"}
    role = {"runtime": {"temperature": 0.3, "timeout_s": 77}, "requires": {"min_context": 4096}}
    for think in (None, False, True):
        with patch.object(pipeline.runner, "_post", return_value=reply) as post_a:
            assert pipeline.runner.ask("m", "p", role, think) == ("x = 1", 50.0, 5.0)
        with patch.object(pipeline.runner, "_post", return_value=reply) as post_b:
            full = pipeline.ask_full("m", "p", role, think)
        assert post_a.call_args == post_b.call_args, (post_a.call_args, post_b.call_args)
    assert full == {"content": "x = 1", "thinking": "hmm", "tps": 50.0, "load_ms": 5.0, "output_tokens": 100,
                    "prompt_tokens": 7, "done_reason": "stop"}, full
    print("PASS  pipeline.ask_full sends exactly runner.ask's request (think None/False/True) and keeps thinking, tokens, done_reason")


def test_thinking_drafts_fence_inside_a_string_does_not_close_the_block():
    thinking = ("Draft:\n```python\ndef f(s):\n    if s.startswith('```'):\n        return 1\n    return 0\n```\n"
                "Wait, check again.")
    assert pipeline.thinking_drafts(thinking, "f") == "def f(s):\n    if s.startswith('```'):\n        return 1\n    return 0"
    print("PASS  thinking_drafts: a ``` inside a string in the thinking text does not close the draft")


def test_extract_code_fences_close_only_as_whole_lines():
    q = "'''"
    # A fence inside a string literal (work5hard parse_file_blocks): runner.extract_code cuts there, this does not.
    inline = "```python\ndef f(s):\n    if s.startswith('```'):\n        return 1\n    return 0\n```\n"
    assert pipeline.extract_code(inline, "f") == "def f(s):\n    if s.startswith('```'):\n        return 1\n    return 0\n"
    assert "return 0" not in pipeline.runner.extract_code(inline), "the old cut this guards against"
    # A fence line inside a triple-quoted string: the first closing line cuts mid-string, so the later one wins.
    tq = f"```python\ndef f():\n    return {q}\n```\n{q}\n```\n"
    assert pipeline.extract_code(tq, "f") == f"def f():\n    return {q}\n```\n{q}\n"
    # Several blocks: the last one that parses and defines the target, not a later usage example.
    multi = ("```python\ndef f():\n    return 1\n```\nBetter:\n```python\ndef f():\n    return 2\n```\n"
             "Usage:\n```python\nprint(f())\n```\n")
    assert pipeline.extract_code(multi, "f") == "def f():\n    return 2\n"
    assert pipeline.extract_code(multi) == "print(f())\n", "no target: the last block that parses"
    # No block defines the target: the first block (it then fails its tests); no closed block: text unchanged.
    assert pipeline.extract_code(multi, "g") == "def f():\n    return 1\n"
    assert pipeline.extract_code("```python\ndef f(:\n") == "```python\ndef f(:\n"
    assert pipeline.extract_code("def f():\n    return 1") == "def f():\n    return 1"
    print("PASS  extract_code: fences close only as whole lines; last parsing block defining the target; fallbacks")


def test_live_last_draft_passes_in_real_sandbox():
    try:
        label = pipeline.sandbox.preflight("auto")
    except pipeline.sandbox.SandboxUnavailable as e:
        print(f"SKIP  (no sandbox available: {str(e)[:80]})")
        return
    check = pipeline.run_tests(pipeline.thinking_drafts(THINKING), "assert f() == 1\n")
    assert check["passed"], check
    print(f"PASS  LIVE {label}: the last closed draft that parses runs and passes")


def test_think_switch_turns_thinking_on_with_room_and_leaves_role_file_alone():
    role_bytes = pipeline.CODER_ROLE_PATH.read_bytes()
    log_dir = Path(tempfile.mkdtemp())
    _code, ask, out = _run(["write f", "--go", "--model", "m:9b", "--think"], log_dir=log_dir, report={"roles": {}})
    _model, _prompt, role, think = ask.call_args[0]
    assert think is True and role["runtime"]["timeout_s"] == 600 and role["requires"]["min_context"] == 16384, role
    assert "think=True" in out and "timeout_s=600, num_ctx=16384" in out and "changed by --think" in out, out
    rec = json.loads(next(log_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert rec["runtime"]["think"] is True and rec["num_ctx"] == 16384 and rec["settings_changed_by"], rec["runtime"]
    assert pipeline.CODER_ROLE_PATH.read_bytes() == role_bytes, "roles/coder.yaml changed"
    print("PASS  --think: thinking on, num_ctx 16384, timeout 600 s, shown and logged; roles/coder.yaml untouched")


def test_num_ctx_overrides_and_default_is_unchanged():
    _code, ask, out = _run(["write f", "--go", "--think", "--num-ctx", "32768"])
    assert ask.call_args[0][2]["requires"]["min_context"] == 32768 and ask.call_args[0][3] is True
    assert "num_ctx=32768" in out and "--num-ctx 32768" in out, out
    _code, ask, out = _run(["write f", "--go"])
    role = ask.call_args[0][2]
    assert ask.call_args[0][3] is False and role["requires"]["min_context"] == 8192 and role["runtime"]["timeout_s"] == 120
    assert "changed by" not in out and "num_ctx=8192" in out, out
    assert "--check cannot be combined" in _usage_error(["--check", "c.py", "--tests", "t.py", "--think"])
    print("PASS  --num-ctx overrides the context; without switches the role file's settings are used as before; --check rejects --think")


def test_timeout_switch_sets_call_timeout_and_thinking_keeps_600():
    role_bytes = pipeline.CODER_ROLE_PATH.read_bytes()
    log_dir = Path(tempfile.mkdtemp())
    _code, ask, out = _run(["write f", "--go", "--timeout", "300"], log_dir=log_dir)
    role = ask.call_args[0][2]
    assert role["runtime"]["timeout_s"] == 300 and ask.call_args[0][3] is False, role["runtime"]
    assert "timeout_s=300" in out and "changed by --timeout 300" in out, out
    rec = json.loads(next(log_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert rec["runtime"]["timeout_s"] == 300 and rec["settings_changed_by"] == ["--timeout 300"], rec
    d = _task_dir()
    _code, ask, _box, _out = _run_dir(["--task-dir", str(d), "--go", "--timeout", "300", "--escalate", "big:9b"],
                                      codes=(1, 0), ask_error=[_full(WRONG), _full(RAW)])
    first, second = (c[0][2]["runtime"]["timeout_s"] for c in ask.call_args_list)
    assert (first, second) == (300, 600), (first, second)
    _code, ask, _out = _run(["write f", "--go", "--timeout", "900", "--think"])
    assert ask.call_args[0][2]["runtime"]["timeout_s"] == 900
    assert "--timeout must be at least 1 second" in _usage_error(["write f", "--go", "--timeout", "0"])
    assert "--check cannot be combined" in _usage_error(["--check", "c.py", "--tests", "t.py", "--timeout", "300"])
    assert pipeline.CODER_ROLE_PATH.read_bytes() == role_bytes, "roles/coder.yaml changed"
    print("PASS  --timeout: first call 300 s, think-on step still 600 s (900 kept), logged; 0 and --check refused")


def _snapshot(d: Path) -> dict:
    return {p.name: p.read_bytes() for p in sorted(d.iterdir())}


def test_ollama_500_and_connection_error_give_error_row_and_change_no_files():
    errors = [urllib.error.HTTPError("http://localhost:11434/api/chat", 500, "Internal Server Error", None, None),
              ConnectionRefusedError(10061, "No connection could be made")]
    for err in errors:
        d = _task_dir()
        (d / "result.py").write_text("def f():\n    return 2\n", encoding="utf-8")  # existing failing result
        before = _snapshot(d)
        log_dir = Path(tempfile.mkdtemp())
        with patch.object(pipeline.hardware, "_ollama_version", return_value="0.40.16"):
            try:
                _run_dir(["--task-dir", str(d), "--go"], codes=(1,), log_dir=log_dir, ask_error=err)
            except SystemExit as e:
                msg = str(e)
            else:
                raise AssertionError(f"expected an exit for {err!r}")
        assert "could not get an answer from Ollama" in msg and "ERROR row added" in msg, msg
        assert _snapshot(d) == before, f"task folder changed after {err!r}: {sorted(_snapshot(d))}"
        assert list(log_dir.iterdir()) == [], "a JSON run log was written"
        today = datetime.now().strftime("%Y-%m-%d")
        assert _log_rows(d)[2:] == [f"| {today} | my_task | coder-model:7b | ERROR | - | - | 0.40.16 |  |  |"], _log_rows(d)
    print("PASS  HTTP 500 and connection refused: TASKS_LOG row says ERROR; result.py, folder and run logs unchanged")


def test_ollama_error_with_no_log_writes_no_row():
    d = _task_dir()
    try:
        _run_dir(["--task-dir", str(d), "--go", "--no-log"], ask_error=ConnectionRefusedError("refused"))
    except SystemExit as e:
        assert "ERROR row added" not in str(e), str(e)
    assert not (d.parent / "TASKS_LOG.md").exists()
    print("PASS  Ollama error with --no-log: no TASKS_LOG row")


WRONG = "```python\ndef f():\n    return 2\n```\n"


def test_escalate_asks_second_model_with_thinking_when_tests_fail():
    d = _task_dir()
    role_bytes = pipeline.CODER_ROLE_PATH.read_bytes()
    log_dir = Path(tempfile.mkdtemp())
    code, ask, box, out = _run_dir(["--task-dir", str(d), "--go", "--escalate", "big:9b"], codes=(1, 0),
                                   log_dir=log_dir, ask_error=[_full(WRONG), _full(RAW)])
    assert code == 0 and ask.call_count == 2 and box.call_count == 2, (code, ask.call_count, box.call_count)
    first, second = ask.call_args_list
    assert first[0][0] == "coder-model:7b" and first[0][3] is False, first
    model, _prompt, role, think = second[0]
    assert model == "big:9b" and think is True and role["requires"]["min_context"] == 16384, second
    assert "ESCALATE:" in out and "coder-model:7b failed the tests" in out, out
    today = datetime.now().strftime("%Y-%m-%d")
    assert _log_rows(d)[2:] == [f"| {today} | my_task | coder-model:7b | FAIL | 50.0 | 5200 | 0.0-test |  |  |",
                                f"| {today} | my_task | big:9b | PASS | 50.0 | 5200 | 0.0-test |  |  |"], _log_rows(d)
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(log_dir.glob("*.json"))]
    assert [r["model"] for r in recs] == ["coder-model:7b", "big:9b"], recs
    assert recs[0]["escalated_from"] is None and recs[1]["escalated_from"]["model"] == "coder-model:7b", recs[1]
    assert (d / "result.py").read_text(encoding="utf-8") == "def f():\n    return 1\n"
    assert pipeline.CODER_ROLE_PATH.read_bytes() == role_bytes, "roles/coder.yaml changed"
    print("PASS  --escalate: first answer fails, second model asked with thinking; two log rows; its code written")


def test_escalate_not_used_when_first_answer_passes_and_both_failing_exits_1():
    d = _task_dir()
    code, ask, _box, out = _run_dir(["--task-dir", str(d), "--go", "--escalate", "big:9b"], codes=(0,))
    assert code == 0 and ask.call_count == 1 and "ESCALATE:" not in out, out
    d = _task_dir()
    code, ask, _box, out = _run_dir(["--task-dir", str(d), "--go", "--escalate", "big:9b"], codes=(1, 1),
                                    ask_error=[_full(WRONG), _full(WRONG)])
    assert code == 1 and ask.call_count == 2 and "WARNING: the tests FAILED" in out, out
    print("PASS  --escalate: passing first answer asks no second model; both failing exits 1 with the warning")


def test_escalate_needs_tests_and_is_refused_by_check():
    assert "--escalate needs tests" in _usage_error(["write f", "--go", "--escalate", "big:9b"])
    assert "--check cannot be combined" in _usage_error(["--check", "c.py", "--tests", "t.py", "--escalate", "m"])
    print("PASS  --escalate without tests or with --check: usage error")


def test_escalate_ladder_stops_at_first_pass_with_each_steps_settings():
    d = _task_dir()
    log_dir = Path(tempfile.mkdtemp())
    argv = ["--task-dir", str(d), "--go", "--escalate", "big:9b,think-off", "big:9b,think-on", "huge:14b"]
    code, ask, box, out = _run_dir(argv, codes=(1, 0), log_dir=log_dir, ask_error=[_full(WRONG), _full(RAW)])
    assert code == 0 and ask.call_count == 2 and box.call_count == 2, (code, ask.call_count)
    model, _prompt, role, think = ask.call_args_list[1][0]
    assert model == "big:9b" and think is False, ask.call_args_list[1]
    assert role["requires"]["min_context"] == 8192 and role["runtime"]["timeout_s"] == 120, role
    assert "big:9b (thinking off) -> big:9b (thinking on) -> huge:14b (thinking on)" in out, out
    assert "step 2" not in out and len(_log_rows(d)) == 4, _log_rows(d)
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(log_dir.glob("*.json"))]
    assert recs[1]["escalated_from"]["step"] == 1 and recs[1]["runtime"]["think"] is False, recs[1]
    print("PASS  --escalate ladder: step 1 (think-off, role settings) passes, so steps 2 and 3 are never asked")


def test_escalate_ladder_runs_every_step_while_failing():
    d = _task_dir()
    argv = ["--task-dir", str(d), "--go", "--escalate", "big:9b,think-off", "big:9b,think-on"]
    code, ask, _box, out = _run_dir(argv, codes=(1, 1, 0), ask_error=[_full(WRONG), _full(WRONG), _full(RAW)])
    assert code == 0 and ask.call_count == 3, (code, ask.call_count)
    assert [c[0][3] for c in ask.call_args_list] == [False, False, True], ask.call_args_list
    assert ask.call_args_list[2][0][2]["requires"]["min_context"] == 16384
    assert [r.split("|")[4].strip() for r in _log_rows(d)[2:]] == ["FAIL", "FAIL", "PASS"], _log_rows(d)
    assert (d / "result.py").read_text(encoding="utf-8") == "def f():\n    return 1\n"
    print("PASS  --escalate ladder: fails twice, third model passes; three rows; the passing code is written")


def test_escalate_step_format_and_default_think_on():
    assert pipeline.parse_step("m:9b") == ("m:9b", True)
    assert pipeline.parse_step("m:9b,think-on") == ("m:9b", True)
    assert pipeline.parse_step("m:9b,think-off") == ("m:9b", False)
    for bad in ("m:9b,think", ",think-on", "m:9b,think-off,x"):
        assert "use MODEL, MODEL,think-on or MODEL,think-off" in _usage_error(
            ["write f", "--tests", "t.py", "--escalate", bad]), bad
    print("PASS  --escalate STEP: MODEL means thinking on (the old default); bad suffixes are usage errors")


def _bonsai_result(answer: str) -> dict:
    code = pipeline.extract_code(answer, None)
    details = {**FAKE_DETAILS, "model_vram_mb": 7500, "model_size_mb": 6872, "engine": "prism-test"}
    return {"raw": answer, "code": code, "tps": 33.0, "load_ms": 4600.0, "model_answer": answer, "thinking": "",
            "answer_source": "answer", "done_reason": "stop", "output_tokens": 100, "details": details}


def _qwen38_result(answer: str) -> dict:
    return {"raw": answer, "code": pipeline.extract_code(answer, None), "tps": 22.8, "load_ms": 3800.0,
            "model_answer": answer, "thinking": "", "answer_source": "answer", "done_reason": "stop",
            "output_tokens": 700}


def test_bare_escalate_is_the_e21_ladder_and_check_still_refuses_it():
    d = _task_dir()
    log_dir = Path(tempfile.mkdtemp())
    with patch.object(pipeline, "generate_bonsai", return_value=_bonsai_result(WRONG)) as bonsai, \
         patch.object(pipeline, "generate_qwen38", return_value=_qwen38_result(WRONG)) as qwen:
        code, ask, _box, out = _run_dir(["--task-dir", str(d), "--go", "--escalate"], codes=(1, 1, 1, 0),
                                        log_dir=log_dir, ask_error=[_full(WRONG), _full(RAW)])
    assert (code, ask.call_count, bonsai.call_count, qwen.call_count) == (0, 2, 1, 1), \
        (code, ask.call_count, bonsai.call_count, qwen.call_count)
    assert bonsai.call_args[0][1]["runtime"]["think"] is False and qwen.call_args[0][1]["runtime"]["think"] is False
    model, _prompt, _role, think = ask.call_args_list[1][0]
    assert (model, think) == ("qwen3.5:9b", True), (model, think)
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(log_dir.glob("*.json"))]
    assert [r["model"] for r in recs] == ["coder-model:7b", pipeline.BONSAI_MODEL, pipeline.QWEN38_MODEL,
                                          "qwen3.5:9b"], recs
    assert recs[1]["details"]["engine"] == "prism-test" and recs[3]["escalated_from"]["step"] == 3
    rows = (d.parent / "TASKS_LOG.md").read_text(encoding="utf-8")
    assert f"| {pipeline.BONSAI_MODEL} | FAIL | 33.0 | 7500 | prism-test |" in rows, rows
    assert f"| {pipeline.QWEN38_MODEL} | FAIL | 22.8 |" in rows, rows
    assert "--check cannot be combined" in _usage_error(["--check", "c.py", "--tests", "t.py", "--escalate"])
    print("PASS  bare --escalate: Bonsai think-off, Qwen3.8 IQ3 think-off, then qwen3.5:9b think-on")


def test_bare_escalate_stops_at_qwen38_when_it_passes():
    d = _task_dir()
    with patch.object(pipeline, "generate_bonsai", return_value=_bonsai_result(WRONG)), \
         patch.object(pipeline, "generate_qwen38", return_value=_qwen38_result(RAW)) as qwen:
        code, ask, _box, _out = _run_dir(["--task-dir", str(d), "--go", "--escalate"], codes=(1, 1, 0),
                                         ask_error=[_full(WRONG)])
    assert (code, ask.call_count, qwen.call_count) == (0, 1, 1), (code, ask.call_count, qwen.call_count)
    print("PASS  bare --escalate: a Qwen3.8 PASS ends the ladder before 9b think-on")


def test_qwen38_step_parsing():
    assert pipeline.parse_step("qwen38") == (pipeline.QWEN38_MODEL, False)
    assert pipeline.parse_step("qwen38,think-off") == (pipeline.QWEN38_MODEL, False)
    assert pipeline.parse_step(pipeline.QWEN38_MODEL) == (pipeline.QWEN38_MODEL, False)
    assert "thinking off only" in _usage_error(["write f", "--tests", "t.py", "--escalate", "qwen38,think-on"])
    print("PASS  --escalate qwen38: thinking off; qwen38,think-on is a usage error")


def _gen_qwen38(full=None, ps=None, digest="db3df2eacb09", loaded=("qwen3.5:9b",), ask_exc=None):
    """generate_qwen38 with Ollama faked: /api/ps lists `loaded` before the call and `ps` for Qwen after it."""
    size = 11266907174
    ps = (size, size) if ps is None else ps
    calls = {"unloaded": [], "ps": 0}

    def fake_ps():
        calls["ps"] += 1
        return {m: (1, 1) for m in loaded} if calls["ps"] == 1 else {pipeline.QWEN38_MODEL: ps}

    ask = patch.object(pipeline, "ask_full", side_effect=ask_exc) if ask_exc else \
        patch.object(pipeline, "ask_full", return_value=full or _full(RAW))
    with patch.object(pipeline.runner, "model_digests", return_value={pipeline.QWEN38_MODEL: digest + "ffff"}), \
         patch.object(pipeline, "_ollama_ps_bytes", side_effect=fake_ps), \
         patch.object(pipeline.runner, "unload_model", side_effect=lambda m: calls["unloaded"].append(m)), \
         patch.object(pipeline.runner, "wait_for_unload", return_value=1300), ask as a:
        r = pipeline.generate_qwen38("Write a Python function f() that returns 1.", {"runtime": {"think": True}})
    return r, a, calls


def test_generate_qwen38_unloads_others_asks_think_off_and_checks_gpu():
    r, ask, calls = _gen_qwen38()
    assert calls["unloaded"] == ["qwen3.5:9b"], calls
    model, _prompt, role, think = ask.call_args[0]
    assert (model, think, role["runtime"]["think"]) == (pipeline.QWEN38_MODEL, False, False)
    assert r["code"] == "def f():\n    return 1\n" and r["answer_source"] == "answer", r
    print("PASS  generate_qwen38: other models unloaded, thinking off sent, answer used")


def test_generate_qwen38_errors_on_digest_thinking_or_partial_gpu():
    for kw, needle in (({"digest": "000000000000"}, "digest"),
                       ({"full": _full(RAW, thinking="let me think")}, "thinking text"),
                       ({"ps": (9, 10)}, "100% on the GPU"),
                       ({"ask_exc": ValueError("bad json")}, "ValueError")):
        try:
            _gen_qwen38(**kw)
        except OSError as e:
            assert needle in str(e), (kw, e)
        else:
            raise AssertionError(f"expected OSError for {kw}")
    print("PASS  generate_qwen38: wrong digest, thinking text, partial GPU load or a non-OSError -> OSError")


def test_generate_qwen38_read_timeout_is_an_empty_answer():
    r, _ask, _calls = _gen_qwen38(ask_exc=TimeoutError("read"))
    assert r["code"] == "" and r["done_reason"] == "timeout", r
    print("PASS  generate_qwen38: a read timeout is an empty answer (tests fail, the ladder goes on)")


def test_bonsai_step_parsing():
    assert pipeline.parse_step("bonsai") == (pipeline.BONSAI_MODEL, False)
    assert pipeline.parse_step("bonsai,think-off") == (pipeline.BONSAI_MODEL, False)
    assert pipeline.parse_step(pipeline.BONSAI_MODEL) == (pipeline.BONSAI_MODEL, False)
    assert "thinking off only" in _usage_error(["write f", "--tests", "t.py", "--escalate", "bonsai,think-on"])
    print("PASS  --escalate bonsai: thinking off; bonsai,think-on is a usage error")


class _FakeRB:
    """Stands in for experiments/run_bonsai_hard_v3 in generate_bonsai: records calls, no server, no GPU."""
    MIB = 1024 * 1024
    GGUF_SHA256 = "3907dc1658db" + "0" * 52
    RELEASE_STAMP = "prism-test"

    def __init__(self, loaded=(), healthy=None, rendered=None, timed_out=False, ask_exc=None, rendered_exc=None):
        self.loaded, self.healthy, self.rendered, self.timed_out = list(loaded), healthy, rendered, timed_out
        self.ask_exc, self.rendered_exc = ask_exc, rendered_exc
        self.calls = []

    def ollama_loaded(self):
        return list(self.loaded)

    def start_server(self, log_path):
        self.calls.append("start")
        return "proc"

    def wait_healthy(self, proc):
        return self.healthy

    def rendered_prompt_problem(self, role):
        self.calls.append(("rendered", role["runtime"]["think"]))
        if self.rendered_exc:
            raise self.rendered_exc
        return self.rendered, ""

    def ask(self, task, role):
        self.calls.append("ask")
        if self.ask_exc:
            raise self.ask_exc
        if self.timed_out:
            return {}, 300.0, True
        return {"choices": [{"message": {"content": RAW}, "finish_reason": "stop"}],
                "usage": {"completion_tokens": 42}, "timings": {"predicted_per_second": 33.3}}, 2.0, False

    def stop_server(self, proc):
        self.calls.append("stop")

    parse_response = staticmethod(pipeline._bonsai().parse_response)  # the real parser, imported before any patch


def _gen_bonsai(rb, vram=(1300, 8800)):
    unloaded = []
    vr = iter([vram[1]])
    with patch.object(pipeline, "_bonsai", return_value=rb), \
         patch.object(pipeline, "bonsai_pins_problem", return_value=None), \
         patch.object(pipeline.runner, "unload_model", side_effect=lambda m: (unloaded.append(m), rb.loaded.clear())), \
         patch.object(pipeline.runner, "wait_for_unload", return_value=vram[0]), \
         patch.object(pipeline.runner, "vram_nvidia_smi", side_effect=lambda: next(vr)), \
         patch.object(pipeline.hardware, "collect", return_value={"gpu": {}}), \
         patch.object(pipeline, "LOG_DIR", Path(tempfile.mkdtemp())):
        return pipeline.generate_bonsai("Write a Python function f() that returns 1.", {"runtime": {"think": True}}), unloaded


def test_generate_bonsai_unloads_ollama_asks_think_off_and_stops_server():
    rb = _FakeRB(loaded=["qwen3.5:9b"])
    r, unloaded = _gen_bonsai(rb)
    assert unloaded == ["qwen3.5:9b"], unloaded
    assert rb.calls == ["start", ("rendered", False), "ask", "stop"], rb.calls
    assert r["code"] == "def f():\n    return 1\n" and r["tps"] == 33.3 and r["output_tokens"] == 42, r
    assert r["details"]["model_vram_mb"] == 7500 and r["details"]["engine"] == "prism-test", r["details"]
    print("PASS  generate_bonsai: Ollama unloaded, thinking off checked and sent, server stopped after the answer")


def test_generate_bonsai_refuses_partial_gpu_load_and_still_stops_server():
    for rb, vram in ((_FakeRB(), (1300, 5000)), (_FakeRB(healthy="not healthy"), (1300, 8800)),
                     (_FakeRB(rendered="opens a think block"), (1300, 8800))):
        try:
            _gen_bonsai(rb, vram)
        except OSError:
            assert rb.calls[-1] == "stop" and "ask" not in rb.calls, rb.calls
        else:
            raise AssertionError("expected OSError")
    print("PASS  generate_bonsai: partial GPU load, unhealthy server or thinking on -> OSError, server stopped, no ask")


def test_generate_bonsai_timeout_is_an_empty_answer():
    rb = _FakeRB(timed_out=True)
    r, _ = _gen_bonsai(rb)
    assert r["code"] == "" and r["done_reason"] == "timeout" and rb.calls[-1] == "stop", (r, rb.calls)
    print("PASS  generate_bonsai: a read timeout is an empty answer (tests fail, the ladder goes on)")


def test_generate_bonsai_non_oserror_becomes_oserror_and_stops_server():
    import json
    cases = ((_FakeRB(ask_exc=json.JSONDecodeError("Expecting value", "<html>", 0)), "JSONDecodeError"),
             (_FakeRB(rendered_exc=KeyError("prompt")), "KeyError"))
    for rb, name in cases:
        try:
            _gen_bonsai(rb)
        except OSError as e:
            assert str(e).startswith(name + ":"), e
            assert e.__cause__ is not None and not isinstance(e.__cause__, OSError), e.__cause__
            assert rb.calls[-1] == "stop", rb.calls
        else:
            raise AssertionError(f"expected OSError for {name}")
    print("PASS  generate_bonsai: a non-JSON reply or a malformed response -> OSError naming its type, server stopped")


def test_ollama_error_at_an_escalation_step_logs_error_and_stops():
    d = _task_dir()
    (d / "result.py").write_text("def f():\n    return 2\n", encoding="utf-8")
    log_dir = Path(tempfile.mkdtemp())
    err = urllib.error.HTTPError("http://localhost:11434/api/chat", 500, "Internal Server Error", None, None)
    calls = iter([_full(WRONG), err])

    def ask(*_a):
        item = next(calls)
        if isinstance(item, Exception):
            raise item
        return item

    argv = ["--task-dir", str(d), "--go", "--escalate", "big:9b", "huge:14b"]
    try:
        with patch.object(pipeline.hardware, "_ollama_version", return_value="0.0-test"):
            _run_dir(argv, codes=(1, 1), log_dir=log_dir, ask_error=ask)
    except SystemExit as e:
        msg = str(e)
    else:
        raise AssertionError("expected an exit when step 1 gets no answer")
    assert "could not get an answer from Ollama" in msg and "ERROR row added" in msg, msg
    today = datetime.now().strftime("%Y-%m-%d")
    assert _log_rows(d)[2:] == [f"| {today} | my_task | coder-model:7b | FAIL | 50.0 | 5200 | 0.0-test |  |  |",
                                f"| {today} | my_task | big:9b | ERROR | - | - | 0.0-test |  |  |"], _log_rows(d)
    assert (d / "result.py").read_text(encoding="utf-8") == "def f():\n    return 2\n"
    assert not (d / "result.prev.py").exists() and len(list(log_dir.glob("*.json"))) == 1
    print("PASS  HTTP 500 at escalation step 1: ERROR row, no later step, result.py untouched, no result.prev.py")


if __name__ == "__main__":
    tests = [
        test_no_go_calls_no_model,
        test_go_uses_recommender_pick_and_role_settings,
        test_code_extracted_and_think_stripped,
        test_no_final_pick_exits,
        test_model_override_skips_recommender,
        test_prompt_instruction_not_duplicated,
        test_out_not_written_when_declined,
        test_out_written_when_confirmed,
        test_existing_file_kept_when_declined,
        test_yes_no_accepts_piped_answer_with_bom,
        test_log_written_with_prompt_and_raw_output,
        test_log_and_output_hold_vram_and_hardware,
        test_run_details_reads_runner_and_hardware_and_survives_ollama_down,
        test_task_required_exactly_once,
        test_stages_without_a_validated_pick_are_skipped,
        test_final_pick_with_caveat_is_not_used,
        test_planner_v2_preferred_then_legacy_planner,
        test_run_prints_stage_plan_and_calls_only_the_coder,
        test_validated_pick_for_unbuilt_stage_is_reported_not_run,
        test_model_override_reports_recommender_not_consulted,
        test_tests_pass_runs_in_sandbox_and_is_logged,
        test_tests_fail_gives_exit_1_and_warns_before_writing,
        test_no_sandbox_exits_before_the_model_is_called,
        test_without_tests_nothing_is_executed,
        test_tests_without_go_touches_nothing,
        test_ollama_unreachable_gives_clear_error_and_no_log,
        test_live_tests_in_real_sandbox,
        test_check_only_pass_no_model_no_recommender_no_log,
        test_check_only_fail_exits_1,
        test_check_only_rejects_go_task_file_and_missing_tests,
        test_live_check_only_in_real_sandbox,
        test_live_code_that_stops_before_the_tests_fails,
        test_log_holds_tests_text_and_sha256,
        test_log_without_tests_has_no_tests_text,
        test_task_dir_reads_task_and_tests_and_writes_result,
        test_task_dir_missing_files_refused,
        test_task_dir_rejects_task_file_tests_out_and_check,
        test_passing_result_is_not_overwritten_and_model_not_called,
        test_force_replaces_passing_result_and_keeps_prev,
        test_failing_result_is_copied_to_prev_then_overwritten,
        test_failing_result_kept_without_prev_when_write_declined,
        test_force_and_no_log_need_task_dir,
        test_task_log_created_with_header_then_appended,
        test_task_log_keeps_older_table_and_starts_new_header,
        test_no_log_writes_no_task_row,
        test_no_task_row_without_go_or_when_refused,
        test_ollama_500_and_connection_error_give_error_row_and_change_no_files,
        test_ollama_error_with_no_log_writes_no_row,
        test_thinking_drafts_takes_last_closed_block_that_parses,
        test_empty_answer_falls_back_to_thinking_drafts_and_says_so,
        test_real_answer_is_never_replaced_by_thinking,
        test_empty_answer_without_drafts_stays_empty,
        test_thinking_drafts_needs_a_top_level_def_of_the_target,
        test_empty_answer_with_no_draft_defining_target_is_fail_without_fallback,
        test_escalate_saves_first_call_code_as_result_first,
        test_ask_full_sends_the_same_request_as_runner_ask,
        test_extract_code_fences_close_only_as_whole_lines,
        test_thinking_drafts_fence_inside_a_string_does_not_close_the_block,
        test_live_last_draft_passes_in_real_sandbox,
        test_think_switch_turns_thinking_on_with_room_and_leaves_role_file_alone,
        test_num_ctx_overrides_and_default_is_unchanged,
        test_timeout_switch_sets_call_timeout_and_thinking_keeps_600,
        test_escalate_asks_second_model_with_thinking_when_tests_fail,
        test_escalate_not_used_when_first_answer_passes_and_both_failing_exits_1,
        test_escalate_needs_tests_and_is_refused_by_check,
        test_escalate_ladder_stops_at_first_pass_with_each_steps_settings,
        test_escalate_ladder_runs_every_step_while_failing,
        test_escalate_step_format_and_default_think_on,
        test_bare_escalate_is_the_e21_ladder_and_check_still_refuses_it,
        test_bare_escalate_stops_at_qwen38_when_it_passes,
        test_bonsai_step_parsing,
        test_qwen38_step_parsing,
        test_generate_qwen38_unloads_others_asks_think_off_and_checks_gpu,
        test_generate_qwen38_errors_on_digest_thinking_or_partial_gpu,
        test_generate_qwen38_read_timeout_is_an_empty_answer,
        test_generate_bonsai_unloads_ollama_asks_think_off_and_stops_server,
        test_generate_bonsai_refuses_partial_gpu_load_and_still_stops_server,
        test_generate_bonsai_timeout_is_an_empty_answer,
        test_generate_bonsai_non_oserror_becomes_oserror_and_stops_server,
        test_ollama_error_at_an_escalation_step_logs_error_and_stops,
    ]
    passed = failed = 0
    print(SEP)
    for t in tests:
        try:
            t()
            passed += 1
        except AssertionError as e:
            failed += 1
            print(f"FAIL  {t.__name__}: {e}")
        except Exception as e:
            failed += 1
            print(f"FAIL  {t.__name__}: {type(e).__name__}: {e}")
    print(SEP)
    print(f"{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
