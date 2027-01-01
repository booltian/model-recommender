#!/usr/bin/env python3
"""Tests for runner._check_role_guards — no Ollama, no model calls.

Covers:
  - task_sha / tasks_sha / runner_commit guard checks
  - Fields absent → skipped (backward compat with existing roles)
  - Each guard type raises SystemExit(1) on mismatch
  - All three fields present and matching → passes silently

Run from project root:
    python tests/test_planner_v2_guards.py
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

TASK_FILE = "tasks/software_planning_tasks_v2_batch1-8.yaml"
TASK_SHA = "5c2bd6f152666e5e"


def _make_role(task_sha=None, tasks_sha=None, runner_commit=None, tasks=None):
    req = {}
    if task_sha is not None:
        req["task_file"] = TASK_FILE
        req["task_sha"] = task_sha
    if tasks_sha is not None:
        req["tasks_sha"] = tasks_sha
    if runner_commit is not None:
        req["runner_commit"] = runner_commit
    role = {"id": "test", "requires": req, "tasks": tasks or []}
    return role


def test_no_guard_fields_skips():
    """Role with no guard fields in requires → no sys.exit."""
    role = {"id": "test", "requires": {}, "tasks": []}
    with patch("runner.hash_file") as mock_hf:
        runner._check_role_guards(role)
    mock_hf.assert_not_called()
    print("PASS  no guard fields → skipped silently")


def test_task_sha_match_passes():
    """task_sha matching actual file → passes."""
    role = _make_role(task_sha=TASK_SHA)
    with patch("runner.hash_file", return_value=TASK_SHA):
        with patch("runner.Path") as mock_path_cls:
            mock_path = MagicMock()
            mock_path.exists.return_value = True
            mock_path_cls.return_value = mock_path
            runner._check_role_guards(role)
    print("PASS  task_sha match → passes")


def test_task_sha_mismatch_exits():
    """task_sha mismatch → SystemExit(1)."""
    role = _make_role(task_sha="wrongsha12345678")
    with patch("runner.hash_file", return_value=TASK_SHA):
        with patch("runner.Path") as mock_path_cls:
            mock_path = MagicMock()
            mock_path.exists.return_value = True
            mock_path_cls.return_value = mock_path
            try:
                runner._check_role_guards(role)
                assert False, "expected SystemExit"
            except SystemExit as e:
                assert e.code == 1, f"expected exit 1, got {e.code}"
    print("PASS  task_sha mismatch → SystemExit(1)")


def test_task_file_not_found_exits():
    """task_sha set but file not found → SystemExit(1)."""
    role = _make_role(task_sha=TASK_SHA)
    with patch("runner.Path") as mock_path_cls:
        mock_path = MagicMock()
        mock_path.exists.return_value = False
        mock_path_cls.return_value = mock_path
        try:
            runner._check_role_guards(role)
            assert False, "expected SystemExit"
        except SystemExit as e:
            assert e.code == 1, f"expected exit 1, got {e.code}"
    print("PASS  task_file not found → SystemExit(1)")


def test_tasks_sha_match_passes():
    """tasks_sha matching embedded tasks → passes."""
    tasks = [{"id": "t1", "check": {}}]
    expected_sha = runner._tasks_sha(tasks)
    role = _make_role(tasks_sha=expected_sha, tasks=tasks)
    runner._check_role_guards(role)
    print("PASS  tasks_sha match → passes")


def test_tasks_sha_mismatch_exits():
    """tasks_sha mismatch → SystemExit(1)."""
    tasks = [{"id": "t1", "check": {}}]
    role = _make_role(tasks_sha="wrongsha12345678", tasks=tasks)
    try:
        runner._check_role_guards(role)
        assert False, "expected SystemExit"
    except SystemExit as e:
        assert e.code == 1, f"expected exit 1, got {e.code}"
    print("PASS  tasks_sha mismatch → SystemExit(1)")


def test_runner_commit_match_passes():
    """runner_commit matching actual git log → passes."""
    role = _make_role(runner_commit="abc1234")
    with patch("runner._runner_last_commit", return_value="abc1234"):
        runner._check_role_guards(role)
    print("PASS  runner_commit match → passes")


def test_runner_commit_mismatch_exits():
    """runner_commit mismatch → SystemExit(1)."""
    role = _make_role(runner_commit="abc1234")
    with patch("runner._runner_last_commit", return_value="def5678"):
        try:
            runner._check_role_guards(role)
            assert False, "expected SystemExit"
        except SystemExit as e:
            assert e.code == 1, f"expected exit 1, got {e.code}"
    print("PASS  runner_commit mismatch → SystemExit(1)")


def test_all_three_present_and_matching():
    """All three guard fields present and matching → passes silently."""
    tasks = [{"id": "t1", "check": {}}]
    tasks_sha = runner._tasks_sha(tasks)
    role = _make_role(task_sha=TASK_SHA, tasks_sha=tasks_sha, runner_commit="abc1234", tasks=tasks)
    with patch("runner.hash_file", return_value=TASK_SHA):
        with patch("runner.Path") as mock_path_cls:
            mock_path = MagicMock()
            mock_path.exists.return_value = True
            mock_path_cls.return_value = mock_path
            with patch("runner._runner_last_commit", return_value="abc1234"):
                runner._check_role_guards(role)
    print("PASS  all three guards present and matching → passes")


def test_runner_commit_all_digit_mismatch_exits():
    """runner_commit with all-digit value (YAML parses as int) still exits on mismatch.

    Without the str() comparison fix, YAML int 0 is falsy and the guard
    would be silently skipped.  With the fix it fires correctly.
    """
    # Simulate YAML parsing "0000000" as integer 0
    role = _make_role(runner_commit=0)
    with patch("runner._runner_last_commit", return_value="4e20773"):
        try:
            runner._check_role_guards(role)
            assert False, "expected SystemExit — all-digit runner_commit must not bypass guard"
        except SystemExit as e:
            assert e.code == 1, f"expected exit 1, got {e.code}"
    print("PASS  all-digit runner_commit (YAML int 0) → still exits on mismatch")


def test_existing_roles_unaffected():
    """Existing role files (critic_v2, planner, coder) load without guard failure."""
    import yaml
    for role_file in ("roles/critic_v2.yaml", "roles/planner.yaml", "roles/coder.yaml"):
        p = Path(role_file)
        if not p.exists():
            print(f"SKIP  {role_file} not found")
            continue
        role = yaml.safe_load(p.read_text(encoding="utf-8"))
        runner._check_role_guards(role)
        print(f"PASS  {role_file} → no guard fields → skips cleanly")


if __name__ == "__main__":
    tests = [
        test_no_guard_fields_skips,
        test_task_sha_match_passes,
        test_task_sha_mismatch_exits,
        test_task_file_not_found_exits,
        test_tasks_sha_match_passes,
        test_tasks_sha_mismatch_exits,
        test_runner_commit_match_passes,
        test_runner_commit_mismatch_exits,
        test_runner_commit_all_digit_mismatch_exits,
        test_all_three_present_and_matching,
        test_existing_roles_unaffected,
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
