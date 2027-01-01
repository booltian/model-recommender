#!/usr/bin/env python3
"""Tests that runner.py's printed output cannot end a run. No Ollama, no model calls.

Each test runs a child Python whose stdout is a cp1252 pipe (what a redirected
Windows console gives), with every Ollama call replaced.

Run from project root:
    python tests/test_runner_console.py
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).parent.parent.resolve()
SEP = "-" * 60

PRELUDE = f"""
import sys
sys.path.insert(0, {str(REPO)!r})
import runner, store, sandbox
"""


def _child(code: str, cwd: Path = REPO) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONIOENCODING="cp1252")
    env.pop("PYTHONUTF8", None)
    return subprocess.run([sys.executable, "-c", PRELUDE + code], capture_output=True, cwd=str(cwd), env=env)


def test_unencodable_text_is_escaped_not_fatal():
    r = _child("runner._safe_console()\nprint('detail: invalid character \\u2192 here')\n")
    assert r.returncode == 0, r.stderr.decode("cp1252", "replace")[-300:]
    assert b"\\u2192" in r.stdout, r.stdout
    print("PASS  after _safe_console(), a character cp1252 lacks prints as an escape")


def test_without_safe_console_the_same_print_fails():
    r = _child("print('detail: invalid character \\u2192 here')\n")
    assert r.returncode != 0 and b"UnicodeEncodeError" in r.stderr
    print("PASS  control: without _safe_console() the same print raises UnicodeEncodeError")


def test_run_survives_non_ascii_check_detail():
    with tempfile.TemporaryDirectory() as d:
        db_path = str(Path(d) / "t.db")
        code = f"""
from pathlib import Path
from unittest.mock import patch
runner._safe_console()
role = {{"id": "coder", "runtime": {{"timeout_s": 10, "temperature": 0.0}}, "requires": {{"min_context": 2048}},
        "tasks": [{{"id": "t1", "prompt": "p", "check": {{"type": "python_tests", "tests": "assert f() == 1"}}}}]}}
db = store.open_db(Path({db_path!r}))
hw = store.save_hw(db, {{"collected_at": "x", "gpu": {{}}, "ram_gb": 1.0, "ollama_version": "0"}})
detail = "SyntaxError: invalid character '\\u2192' (U+2192)"
with patch.object(runner, "ask", return_value=("x = 1", 1.0, 1.0)), \\
     patch.object(runner, "vram_from_ps", return_value=None), \\
     patch.object(sandbox, "run_python", return_value=(1, "", detail, False)):
    runner.run_model("m", role, 2, None, db, hw, role_file_hash="aabbccdd", model_digest=None,
                     temperature=0.0, runner_commit=None, driver_version=None)
print("rows", db.execute("select count(*) from run_logs").fetchone()[0])
db.close()
"""
        r = _child(code)
    assert r.returncode == 0, r.stderr.decode("cp1252", "replace")[-300:]
    assert b"rows 2" in r.stdout and b"\\u2192" in r.stdout, r.stdout
    print("PASS  a check detail with an unencodable character no longer ends the run (2 of 2 rows written)")


def test_roster_prints_with_role_id_files():
    with tempfile.TemporaryDirectory() as d:
        db_path = str(Path(d) / "t.db")
        code = f"""
from pathlib import Path
real_open = store.open_db
store.open_db = lambda path=None: real_open(Path({db_path!r}))
runner._get = lambda path, timeout=10: {{"models": [{{"name": "qwen2.5-coder:7b", "size": 4700 * 1024 * 1024}},
                                                    {{"name": "big-model:70b", "size": 40000 * 1024 * 1024}}]}}
sys.argv = ["runner.py", "--roster"]
runner.main()
"""
        r = _child(code)
    out = r.stdout.decode("cp1252", "replace")
    assert r.returncode == 0, r.stderr.decode("cp1252", "replace")[-300:]
    assert "qwen2.5-coder:7b" in out and "big-model" not in out
    assert "coder_hard" in out and "planner_v2" in out, out[-300:]   # both role files use role_id, not id
    print("PASS  --roster prints under cp1252, including roles whose file uses role_id instead of id")


def test_help_prints_under_cp1252():
    r = _child("sys.argv = ['runner.py', '--help']\nrunner.main()\n")
    assert r.returncode == 0 and b"--sandbox" in r.stdout, r.stderr.decode("cp1252", "replace")[-300:]
    print("PASS  --help prints under cp1252")


if __name__ == "__main__":
    tests = [
        test_unencodable_text_is_escaped_not_fatal,
        test_without_safe_console_the_same_print_fails,
        test_run_survives_non_ascii_check_detail,
        test_roster_prints_with_role_id_files,
        test_help_prints_under_cp1252,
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
