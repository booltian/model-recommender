#!/usr/bin/env python3
"""Tests for runner._requires_dict and --dry-run mode.

No Ollama calls; no model calls.

Run from project root:
    python tests/test_dry_run.py
"""
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import runner

# The planner_v2 roles pin the runner.py commit; the public copy does not have that history.
HAS_HISTORY = subprocess.run(["git", "cat-file", "-e", "0195628"], capture_output=True,
                             cwd=Path(__file__).parent).returncode == 0

SEP = "─" * 60

ROLE_FILES = [
    "roles/coder.yaml",
    "roles/coder_hard_v1.yaml",
    "roles/planner.yaml",
    "roles/critic.yaml",
    "roles/critic_holdout_v1.yaml",
    "roles/critic_v2.yaml",
    "roles/critic_v2_think.yaml",
    "roles/critic_v2_reserve.yaml",
    "roles/planner_v2.yaml",
    "roles/planner_v2_think.yaml",
    "roles/planner_v2_reserve.yaml",
]


# ── _requires_dict unit tests ────────────────────────────────────────────────

def test_requires_list():
    """requires: [] → empty dict."""
    role = {"requires": []}
    assert runner._requires_dict(role) == {}, "list should give {}"
    print("PASS  requires=[] → {}")


def test_requires_empty_dict():
    """requires: {} → empty dict."""
    role = {"requires": {}}
    assert runner._requires_dict(role) == {}, "empty dict should give {}"
    print("PASS  requires={} → {}")


def test_requires_none():
    """requires: null → empty dict."""
    role = {"requires": None}
    assert runner._requires_dict(role) == {}, "None should give {}"
    print("PASS  requires=None → {}")


def test_requires_missing():
    """key absent → empty dict."""
    role = {}
    assert runner._requires_dict(role) == {}, "missing key should give {}"
    print("PASS  requires missing → {}")


def test_requires_min_context():
    """requires: {min_context: 16384} → correct value."""
    role = {"requires": {"min_context": 16384}}
    result = runner._requires_dict(role).get("min_context", 8192)
    assert result == 16384, f"expected 16384, got {result}"
    print("PASS  requires={min_context: 16384} → 16384")


# ── --dry-run per role file ──────────────────────────────────────────────────

def _run_dry(role_file: str):
    """Run main() with --dry-run for the given role file. Returns stdout."""
    out = io.StringIO()
    with patch("runner._check_git_dirty"):
        with patch("sys.stdout", out):
            with patch("sys.argv", ["runner.py", role_file, "--dry-run", "--allow-dirty"]):
                try:
                    runner.main()
                except SystemExit as e:
                    if e.code not in (0, None):
                        raise AssertionError(f"SystemExit({e.code})") from e
    return out.getvalue()


def _make_dry_run_test(role_file):
    def test():
        if "planner_v2" in role_file and not HAS_HISTORY:
            raise unittest.SkipTest("needs commit 0195628 (not in the public copy)")
        output = _run_dry(role_file)
        assert "DRY RUN OK" in output, f"expected 'DRY RUN OK' in output, got:\n{output}"
        assert "role_id:" in output, f"expected 'role_id:' in output"
        assert "tasks:" in output, f"expected 'tasks:' in output"
        print(f"PASS  --dry-run {role_file}")
    test.__name__ = f"test_dry_run_{Path(role_file).stem}"
    return test


if __name__ == "__main__":
    tests = [
        test_requires_list,
        test_requires_empty_dict,
        test_requires_none,
        test_requires_missing,
        test_requires_min_context,
    ] + [_make_dry_run_test(f) for f in ROLE_FILES]

    passed = failed = 0
    print(SEP)
    for t in tests:
        try:
            t()
            passed += 1
        except unittest.SkipTest as e:
            print(f"SKIP  {t.__name__}: {e}")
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
