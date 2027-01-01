#!/usr/bin/env python3
"""Tests for runner._check_git_dirty — no Ollama, no model calls.

Verifies that:
  1. A dirty working tree raises SystemExit(1) when allow_dirty=False.
  2. A dirty working tree prints a WARNING and does NOT raise when allow_dirty=True.
  3. A clean working tree passes silently regardless of allow_dirty.
  4. If git is unavailable, the check is skipped (no crash, no exit).

Run from project root:
    python tests/test_runner_dirty.py
    python -m pytest tests/test_runner_dirty.py -v
"""
import sys
import io
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import runner

SEP = "─" * 60


def _dirty_result():
    r = MagicMock()
    r.returncode = 0
    r.stdout = " M runner.py\n M NOTES.md\n"
    return r


def _clean_result():
    r = MagicMock()
    r.returncode = 0
    r.stdout = ""
    return r


def test_dirty_raises_without_flag():
    """Dirty tree + allow_dirty=False → SystemExit(1)."""
    with patch("runner.subprocess.run", return_value=_dirty_result()):
        try:
            runner._check_git_dirty(allow_dirty=False)
            assert False, "expected SystemExit"
        except SystemExit as e:
            assert e.code == 1, f"expected exit code 1, got {e.code}"
    print("PASS  dirty + allow_dirty=False → SystemExit(1)")


def test_dirty_warns_with_flag():
    """Dirty tree + allow_dirty=True → WARNING on stderr, no exit."""
    stderr_capture = io.StringIO()
    with patch("runner.subprocess.run", return_value=_dirty_result()):
        with patch("sys.stderr", stderr_capture):
            runner._check_git_dirty(allow_dirty=True)
    output = stderr_capture.getvalue()
    assert "WARNING" in output, f"expected WARNING in stderr, got: {output!r}"
    print("PASS  dirty + allow_dirty=True → WARNING, no exit")


def test_clean_passes_without_flag():
    """Clean tree + allow_dirty=False → no exit, no warning."""
    stderr_capture = io.StringIO()
    with patch("runner.subprocess.run", return_value=_clean_result()):
        with patch("sys.stderr", stderr_capture):
            runner._check_git_dirty(allow_dirty=False)
    assert stderr_capture.getvalue() == "", "expected no stderr output for clean tree"
    print("PASS  clean + allow_dirty=False → silent pass")


def test_clean_passes_with_flag():
    """Clean tree + allow_dirty=True → no exit, no warning."""
    stderr_capture = io.StringIO()
    with patch("runner.subprocess.run", return_value=_clean_result()):
        with patch("sys.stderr", stderr_capture):
            runner._check_git_dirty(allow_dirty=True)
    assert stderr_capture.getvalue() == "", "expected no stderr output for clean tree"
    print("PASS  clean + allow_dirty=True → silent pass")


def test_git_unavailable_skips():
    """FileNotFoundError (git not in PATH) → no crash, no exit."""
    with patch("runner.subprocess.run", side_effect=FileNotFoundError()):
        runner._check_git_dirty(allow_dirty=False)
    print("PASS  git unavailable → silent skip")


if __name__ == "__main__":
    tests = [
        test_dirty_raises_without_flag,
        test_dirty_warns_with_flag,
        test_clean_passes_without_flag,
        test_clean_passes_with_flag,
        test_git_unavailable_skips,
    ]
    passed = failed = 0
    print(SEP)
    for t in tests:
        try:
            t()
            passed += 1
        except AssertionError as e:
            print(f"FAIL  {t.__name__}: {e}")
            failed += 1
        except Exception as e:
            print(f"ERROR {t.__name__}: {type(e).__name__}: {e}")
            failed += 1
    print(SEP)
    print(f"{passed} passed, {failed} failed")
    if failed:
        sys.exit(1)
