#!/usr/bin/env python3
"""Tests for runner.py timeout handling — no Ollama, no model calls.

Verifies that:
  1. socket.timeout (raised by urllib on HTTP timeout) is caught as a timed-out row.
  2. unload_model() + wait_for_unload() are called after a timeout.
  3. TimeoutError (Python's built-in) is also caught the same way.
  4. Generic exceptions are NOT treated as timeouts.

Run from project root:
    python tests/test_runner_timeout.py
    python -m pytest tests/test_runner_timeout.py -v
"""
import socket
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import runner
import store

SEP = "─" * 60


# ── helpers ──────────────────────────────────────────────────────────────────

def _make_db():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = Path(f.name)
    return store.open_db(path)


def _make_hw(db) -> int:
    return store.save_hw(db, {
        "collected_at": "2026-11-09T00:00:00+00:00",
        "gpu": {"name": "RTX Test", "vram_mb": 16384, "driver": "555.0"},
        "ram_gb": 32.0,
        "ollama_version": "0.9",
        "cpu_model": "Test CPU",
        "platform": "win32",
    })


_MINIMAL_ROLE = {
    "id": "coder",
    "tasks": [{"id": "task_a", "prompt": "Write a function.", "check": {"type": "python_tests", "tests": "assert True"}}],
    "runtime": {"timeout_s": 10, "temperature": 0.0},
    "requires": {"min_context": 2048},
}


def _run_with_mock_ask(exception, unload_mock, wait_mock):
    """Run run_model with ask() replaced by one that raises `exception`."""
    db = _make_db()
    hw_id = _make_hw(db)

    with patch.object(runner, "ask", side_effect=exception):
        with patch.object(runner, "unload_model", side_effect=unload_mock):
            with patch.object(runner, "wait_for_unload", side_effect=wait_mock):
                runner.run_model(
                    model="test-model",
                    role=_MINIMAL_ROLE,
                    runs=1,
                    think=None,
                    db=db,
                    hw_id=hw_id,
                    role_file_hash="aabbccdd",
                    model_digest=None,
                    temperature=0.0,
                    runner_commit=None,
                    driver_version=None,
                )

    rows = db.execute("SELECT timed_out, failure_type FROM run_logs").fetchall()
    db.close()
    return rows


# ── tests ─────────────────────────────────────────────────────────────────────

def test_socket_timeout_sets_timed_out_flag():
    """socket.timeout raised by ask() should be stored as timed_out=1."""
    rows = _run_with_mock_ask(socket.timeout("timed out"), MagicMock(), MagicMock())
    assert len(rows) == 1
    assert rows[0]["timed_out"] == 1, f"expected timed_out=1, got {rows[0]}"
    assert rows[0]["failure_type"] == "timeout", f"expected failure_type=timeout, got {rows[0]}"
    print("PASS  socket.timeout → timed_out=1, failure_type=timeout")


def test_timeout_error_sets_timed_out_flag():
    """Python's built-in TimeoutError should also be stored as timed_out=1."""
    rows = _run_with_mock_ask(TimeoutError("timeout"), MagicMock(), MagicMock())
    assert len(rows) == 1
    assert rows[0]["timed_out"] == 1, f"expected timed_out=1, got {rows[0]}"
    assert rows[0]["failure_type"] == "timeout", f"expected failure_type=timeout, got {rows[0]}"
    print("PASS  TimeoutError → timed_out=1, failure_type=timeout")


def test_socket_timeout_calls_unload_and_wait():
    """unload_model() and wait_for_unload() must be called after socket.timeout."""
    unload_mock = MagicMock()
    wait_mock = MagicMock(return_value=1000)
    _run_with_mock_ask(socket.timeout("timed out"), unload_mock, wait_mock)
    assert unload_mock.called, "unload_model was not called after socket.timeout"
    unload_mock.assert_called_with("test-model")
    assert wait_mock.called, "wait_for_unload was not called after socket.timeout"
    print("PASS  socket.timeout → unload_model() + wait_for_unload() called")


def test_timeout_error_calls_unload_and_wait():
    """unload_model() and wait_for_unload() must also be called after TimeoutError."""
    unload_mock = MagicMock()
    wait_mock = MagicMock(return_value=1000)
    _run_with_mock_ask(TimeoutError("timeout"), unload_mock, wait_mock)
    assert unload_mock.called, "unload_model was not called after TimeoutError"
    unload_mock.assert_called_with("test-model")
    assert wait_mock.called, "wait_for_unload was not called after TimeoutError"
    print("PASS  TimeoutError → unload_model() + wait_for_unload() called")


def test_generic_exception_does_not_set_timed_out():
    """A generic Exception should NOT set timed_out=1 (it's a model_error, not a timeout)."""
    rows = _run_with_mock_ask(ValueError("unexpected"), MagicMock(), MagicMock())
    assert len(rows) == 1
    assert rows[0]["timed_out"] == 0, f"expected timed_out=0 for ValueError, got {rows[0]}"
    assert rows[0]["failure_type"] == "model_error", f"expected model_error, got {rows[0]}"
    print("PASS  ValueError → timed_out=0, failure_type=model_error")


def test_generic_exception_does_not_call_unload():
    """unload_model() should NOT be called for a generic (non-timeout) exception."""
    unload_mock = MagicMock()
    wait_mock = MagicMock()
    _run_with_mock_ask(ValueError("unexpected"), unload_mock, wait_mock)
    assert not unload_mock.called, "unload_model should NOT be called for generic exceptions"
    assert not wait_mock.called, "wait_for_unload should NOT be called for generic exceptions"
    print("PASS  ValueError → unload_model() NOT called")


if __name__ == "__main__":
    tests = [
        test_socket_timeout_sets_timed_out_flag,
        test_timeout_error_sets_timed_out_flag,
        test_socket_timeout_calls_unload_and_wait,
        test_timeout_error_calls_unload_and_wait,
        test_generic_exception_does_not_set_timed_out,
        test_generic_exception_does_not_call_unload,
    ]
    passed = 0
    failed = 0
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
