#!/usr/bin/env python3
"""Generate planner v2 role YAML files from the frozen task file.

Reads tasks/software_planning_tasks_v2_batch1-8.yaml, filters by label,
embeds tasks into 3 role files, and writes them to roles/.

Usage:
    python scripts/make_planner_v2_roles.py --runner-commit HASH [--dry-run]

The --runner-commit argument must be the short hash from:
    git log -1 --format=%h -- runner.py
Run that command on the commit that introduced the guard/tie-margin changes
(commit a), then pass its output here (commit b uses the generated files).

Do NOT run this script on a dirty tree; the roles are only valid when both
the task file sha and the runner commit recorded in them are still current.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import yaml


class _QuotedStr(str):
    """Forces yaml.dump to emit this value with double-quote style."""


def _quoted_str_representer(dumper: yaml.Dumper, data: "_QuotedStr") -> yaml.ScalarNode:
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style='"')


yaml.add_representer(_QuotedStr, _quoted_str_representer)

TASK_FILE = Path("tasks/software_planning_tasks_v2_batch1-8.yaml")
TASK_SHA_EXPECTED = "5c2bd6f152666e5e"

ROLES_DIR = Path("roles")

# Roster comments (documentation only — not read by runner.py)
MAIN_THINK_OFF_ROSTER = "qwen3.5:9b, gemma4:e4b, granite4.1:8b, qwen2.5:7b, llama3.1:8b, mistral-nemo:12b, deepseek-coder:6.7b"
MAIN_THINK_ON_ROSTER = "qwen3.5:9b, gemma4:e4b, deepseek-r1:8b"
RESERVE_NOTE = "declared pick only — set registry.yaml declared_pick before running"

# Prompt appended to each task prompt (none for planner v2)
PROMPT_PREFIX = ""


def _hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _tasks_sha(tasks: list) -> str:
    return hashlib.sha256(
        json.dumps(tasks, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:16]


def _git_dirty() -> bool:
    try:
        r = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, timeout=10)
        return bool(r.stdout.strip())
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _build_task_entry(raw: dict) -> dict:
    """Convert a raw task from the YAML into a role-embedded task dict."""
    check = {
        "type": "plan_check_v2",
        "min_items": raw["min_items"],
        "max_items": raw["max_items"],
        "min_groups": raw["min_groups"],
        "concept_groups": raw["concept_groups"],
    }
    if raw.get("order_constraints"):
        check["order_constraints"] = raw["order_constraints"]
    return {
        "id": raw["id"],
        "prompt": raw["prompt"],
        "check": check,
    }


def make_roles(runner_commit: str, dry_run: bool = False) -> None:
    if _git_dirty():
        sys.exit("ERROR: working tree is dirty. Commit all changes before generating role files.")

    if not TASK_FILE.exists():
        sys.exit(f"ERROR: task file not found: {TASK_FILE}")

    actual_sha = _hash_file(TASK_FILE)
    if actual_sha != TASK_SHA_EXPECTED:
        sys.exit(f"ERROR: task file sha mismatch.\n  expected: {TASK_SHA_EXPECTED}\n  actual:   {actual_sha}")

    raw_tasks = yaml.safe_load(TASK_FILE.read_text(encoding="utf-8"))
    main_raw = [t for t in raw_tasks if t.get("label") == "MAIN"]
    reserve_raw = [t for t in raw_tasks if t.get("label") == "RESERVE"]

    if len(main_raw) != 30:
        sys.exit(f"ERROR: expected 30 MAIN tasks, found {len(main_raw)}")
    if len(reserve_raw) != 12:
        sys.exit(f"ERROR: expected 12 RESERVE tasks, found {len(reserve_raw)}")

    main_tasks = [_build_task_entry(t) for t in main_raw]
    reserve_tasks = [_build_task_entry(t) for t in reserve_raw]

    main_sha = _tasks_sha(main_tasks)
    reserve_sha = _tasks_sha(reserve_tasks)

    print(f"task_file:     {TASK_FILE}")
    print(f"task_sha:      {actual_sha}")
    print(f"main tasks:    {len(main_tasks)}  tasks_sha={main_sha}")
    print(f"reserve tasks: {len(reserve_tasks)}  tasks_sha={reserve_sha}")
    print(f"runner_commit: {runner_commit}")

    # ---- planner_v2.yaml (main_think_off) ----------------------------------
    pv2 = {
        "id": "planner_v2",
        "name": "Planner v2 (think-off)",
        "description": (
            f"Software planning evaluation (plan_check_v2). "
            f"Stage 1 of 2: think=false. Roster: {MAIN_THINK_OFF_ROSTER}."
        ),
        "requires": {
            "capabilities": ["text"],
            "min_context": 8192,
            "task_file": TASK_FILE.as_posix(),  # forward slashes: a path on Windows and on Linux
            "task_sha": _QuotedStr(actual_sha),
            "tasks_sha": _QuotedStr(main_sha),
            "runner_commit": _QuotedStr(runner_commit),
        },
        "runtime": {
            "think": False,
            "temperature": 0.4,
            "timeout_s": 180,
            "runs_per_task": 3,
        },
        "scoring": {
            "primary": "pass_rate",
            "floor": 0.5,
            "tie_margin": 2,
            "cost_rule": "tps_first",
        },
        "prompt_prefix": PROMPT_PREFIX,
        "tasks": main_tasks,
    }

    # ---- planner_v2_think.yaml (main_think_on) -----------------------------
    pv2_think = {
        "id": "planner_v2",
        "name": "Planner v2 (think-on)",
        "description": (
            f"Software planning evaluation (plan_check_v2). "
            f"Stage 2 of 2: think=true. Roster: {MAIN_THINK_ON_ROSTER}."
        ),
        "requires": {
            "capabilities": ["text"],
            "min_context": 8192,
            "task_file": TASK_FILE.as_posix(),  # forward slashes: a path on Windows and on Linux
            "task_sha": _QuotedStr(actual_sha),
            "tasks_sha": _QuotedStr(main_sha),
            "runner_commit": _QuotedStr(runner_commit),
        },
        "runtime": {
            "think": True,
            "temperature": 0.4,
            "timeout_s": 300,
            "runs_per_task": 3,
        },
        "scoring": {
            "primary": "pass_rate",
            "floor": 0.5,
            "tie_margin": 2,
            "cost_rule": "tps_first",
        },
        "prompt_prefix": PROMPT_PREFIX,
        "tasks": main_tasks,
    }

    # ---- planner_v2_reserve.yaml -------------------------------------------
    pv2_reserve = {
        "id": "planner_v2_reserve",
        "name": "Planner v2 Reserve",
        "description": (
            f"Software planning evaluation (plan_check_v2). "
            f"Reserve stage: 12 tasks, runs the declared pick only. "
            f"{RESERVE_NOTE}."
        ),
        "requires": {
            "capabilities": ["text"],
            "min_context": 8192,
            "reserve_for": "planner_v2",
            "task_file": TASK_FILE.as_posix(),  # forward slashes: a path on Windows and on Linux
            "task_sha": _QuotedStr(actual_sha),
            "tasks_sha": _QuotedStr(reserve_sha),
            "runner_commit": _QuotedStr(runner_commit),
        },
        "runtime": {
            "think": True,
            "temperature": 0.4,
            "timeout_s": 300,
            "runs_per_task": 3,
        },
        "reserve_confirmed_min": 5,
        "reserve_inconclusive_min": 3,
        "scoring": {
            "primary": "pass_rate",
            "floor": 0.5,
            "tie_margin": 2,
            "cost_rule": "tps_first",
        },
        "prompt_prefix": PROMPT_PREFIX,
        "tasks": reserve_tasks,
    }

    out = {
        "roles/planner_v2.yaml": pv2,
        "roles/planner_v2_think.yaml": pv2_think,
        "roles/planner_v2_reserve.yaml": pv2_reserve,
    }

    for path_str, data in out.items():
        p = Path(path_str)
        content = yaml.dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)
        if dry_run:
            print(f"\n--- {path_str} ({len(content)} bytes) ---")
            print(content[:300] + ("..." if len(content) > 300 else ""))
        else:
            p.write_text(content, encoding="utf-8-sig", newline="\r\n")  # .gitattributes pins these files to CRLF
            print(f"Wrote {p}  ({len(content)} bytes)")

    if dry_run:
        print("\n[DRY RUN — no files written]")
    else:
        print("\nDone. Verify:")
        print("  git status --porcelain  (should show 3 new files)")
        print("  python runner.py roles/planner_v2.yaml --dry-run")
        print("  python runner.py roles/planner_v2_think.yaml --dry-run")
        print("  python runner.py roles/planner_v2_reserve.yaml --dry-run")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runner-commit", required=True, metavar="HASH",
                    help="Short hash of the last commit touching runner.py (git log -1 --format=%%h -- runner.py)")
    ap.add_argument("--dry-run", action="store_true",
                    help="Print what would be written without writing files")
    args = ap.parse_args()
    make_roles(args.runner_commit, args.dry_run)
