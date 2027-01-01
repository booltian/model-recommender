#!/usr/bin/env python3
"""Tests for the generated planner v2 role files.

Verifies that the generated YAML files have the correct structure, guard values,
task counts (30 MAIN / 12 RESERVE), think flags, and that regenerating them from
scripts/make_planner_v2_roles.py produces byte-identical output.

Skips all tests if the role files have not been generated yet.

Run from project root:
    python tests/test_planner_v2_role_files.py
"""
import sys
import hashlib
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import yaml

SEP = "─" * 60

TASK_FILE = Path("tasks/software_planning_tasks_v2_batch1-8.yaml")
PV2 = Path("roles/planner_v2.yaml")
PV2_THINK = Path("roles/planner_v2_think.yaml")
PV2_RESERVE = Path("roles/planner_v2_reserve.yaml")
SCRIPT = Path("scripts/make_planner_v2_roles.py")

REQUIRED_FILES = [PV2, PV2_THINK, PV2_RESERVE]

TASK_SHA_EXPECTED = "5c2bd6f152666e5e"
MAIN_TASK_COUNT = 30
RESERVE_TASK_COUNT = 12


def _skip_if_missing():
    missing = [str(p) for p in REQUIRED_FILES if not p.exists()]
    if missing:
        print(f"SKIP  role files not generated yet: {', '.join(missing)}")
        sys.exit(0)


def _tasks_sha(tasks: list) -> str:
    return hashlib.sha256(
        json.dumps(tasks, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:16]


def test_main_think_off_task_count():
    role = yaml.safe_load(PV2.read_text(encoding="utf-8"))
    n = len(role.get("tasks", []))
    assert n == MAIN_TASK_COUNT, f"expected {MAIN_TASK_COUNT} MAIN tasks, got {n}"
    print(f"PASS  planner_v2.yaml: {n} tasks")


def test_main_think_on_task_count():
    role = yaml.safe_load(PV2_THINK.read_text(encoding="utf-8"))
    n = len(role.get("tasks", []))
    assert n == MAIN_TASK_COUNT, f"expected {MAIN_TASK_COUNT} MAIN tasks, got {n}"
    print(f"PASS  planner_v2_think.yaml: {n} tasks")


def test_reserve_task_count():
    role = yaml.safe_load(PV2_RESERVE.read_text(encoding="utf-8"))
    n = len(role.get("tasks", []))
    assert n == RESERVE_TASK_COUNT, f"expected {RESERVE_TASK_COUNT} RESERVE tasks, got {n}"
    print(f"PASS  planner_v2_reserve.yaml: {n} tasks")


def test_think_off_flag():
    role = yaml.safe_load(PV2.read_text(encoding="utf-8"))
    think = role.get("runtime", {}).get("think")
    assert think is False, f"planner_v2: expected think=False, got {think!r}"
    print(f"PASS  planner_v2.yaml: think=False")


def test_think_on_flag():
    role = yaml.safe_load(PV2_THINK.read_text(encoding="utf-8"))
    think = role.get("runtime", {}).get("think")
    assert think is True, f"planner_v2_think: expected think=True, got {think!r}"
    print(f"PASS  planner_v2_think.yaml: think=True")


def test_guard_task_sha():
    for p in [PV2, PV2_THINK, PV2_RESERVE]:
        role = yaml.safe_load(p.read_text(encoding="utf-8"))
        req = role.get("requires", {})
        sha = req.get("task_sha")
        assert sha == TASK_SHA_EXPECTED, f"{p}: task_sha={sha!r}, expected {TASK_SHA_EXPECTED!r}"
    print(f"PASS  all 3 role files: task_sha={TASK_SHA_EXPECTED}")


def test_guard_tasks_sha_matches_embedded():
    for p in [PV2, PV2_THINK, PV2_RESERVE]:
        role = yaml.safe_load(p.read_text(encoding="utf-8"))
        req = role.get("requires", {})
        declared_sha = req.get("tasks_sha")
        actual_sha = _tasks_sha(role.get("tasks", []))
        assert declared_sha == actual_sha, (
            f"{p}: tasks_sha mismatch: declared={declared_sha!r}, actual={actual_sha!r}"
        )
    print(f"PASS  all 3 role files: tasks_sha matches embedded tasks")


def test_guard_runner_commit_set():
    for p in [PV2, PV2_THINK, PV2_RESERVE]:
        role = yaml.safe_load(p.read_text(encoding="utf-8"))
        rc = role.get("requires", {}).get("runner_commit")
        assert rc and len(rc) >= 7, f"{p}: runner_commit={rc!r} (expected short hash)"
    print(f"PASS  all 3 role files: runner_commit is set")


def test_reserve_has_reserve_for():
    role = yaml.safe_load(PV2_RESERVE.read_text(encoding="utf-8"))
    rf = role.get("requires", {}).get("reserve_for")
    assert rf == "planner_v2", f"reserve_for={rf!r}, expected 'planner_v2'"
    print(f"PASS  planner_v2_reserve.yaml: reserve_for=planner_v2")


def test_all_check_types_plan_check_v2():
    for p in REQUIRED_FILES:
        role = yaml.safe_load(p.read_text(encoding="utf-8"))
        for task in role.get("tasks", []):
            ct = task.get("check", {}).get("type")
            assert ct == "plan_check_v2", f"{p}: task {task.get('id')}: check type={ct!r}"
    print(f"PASS  all tasks in all 3 role files: check.type=plan_check_v2")


def test_main_tasks_disjoint_from_reserve():
    main_ids = {t["id"] for t in yaml.safe_load(PV2.read_text(encoding="utf-8"))["tasks"]}
    reserve_ids = {t["id"] for t in yaml.safe_load(PV2_RESERVE.read_text(encoding="utf-8"))["tasks"]}
    overlap = main_ids & reserve_ids
    assert not overlap, f"MAIN and RESERVE share tasks: {overlap}"
    print(f"PASS  MAIN and RESERVE task sets are disjoint ({len(main_ids)} + {len(reserve_ids)} = {len(main_ids)+len(reserve_ids)})")


def _git_dirty() -> bool:
    import subprocess
    try:
        r = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, timeout=10)
        return bool(r.stdout.strip())
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def test_regeneration_byte_identical():
    """Running make_planner_v2_roles.py with the same inputs produces byte-identical files."""
    import subprocess
    if not SCRIPT.exists():
        print(f"SKIP  script not found: {SCRIPT}")
        return
    if _git_dirty():
        print("SKIP  working tree is dirty — run after commit to verify regeneration")
        return

    pv2_rc = yaml.safe_load(PV2.read_text(encoding="utf-8"))["requires"]["runner_commit"]

    originals = {p: p.read_bytes() for p in REQUIRED_FILES}

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--runner-commit", pv2_rc],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise AssertionError(f"script failed: {result.stderr[:200]}")

    for p in REQUIRED_FILES:
        new_content = p.read_bytes()
        assert new_content == originals[p], (
            f"{p}: regenerated content differs from original "
            f"(orig {len(originals[p])} bytes, new {len(new_content)} bytes)"
        )
    print(f"PASS  regeneration produces byte-identical YAML for all 3 role files")


if __name__ == "__main__":
    _skip_if_missing()

    tests = [
        test_main_think_off_task_count,
        test_main_think_on_task_count,
        test_reserve_task_count,
        test_think_off_flag,
        test_think_on_flag,
        test_guard_task_sha,
        test_guard_tasks_sha_matches_embedded,
        test_guard_runner_commit_set,
        test_reserve_has_reserve_for,
        test_all_check_types_plan_check_v2,
        test_main_tasks_disjoint_from_reserve,
        test_regeneration_byte_identical,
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
