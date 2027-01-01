"""No-model validation of roles/coder_hard_v2.yaml: each task's reference.py must pass its tests and wrong.py must fail.

Uses the role file's own tests and runner.check (Windows sandbox). Writes runs/coder_hard_v2_validation.txt.
Run from the project root: python3 scripts/validate_coder_hard_v2.py. Exit 1 if any task is not OK.
"""
import sys
from datetime import date
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import runner  # noqa: E402
import sandbox  # noqa: E402

ROLE = Path("roles/coder_hard_v2.yaml")
SRC = Path(r"C:\Claude\pipeline_tasks\coder_hard_v2")
OUT = Path("runs/coder_hard_v2_validation.txt")


def main() -> int:
    label = sandbox.preflight("windows")
    role = yaml.safe_load(ROLE.read_text(encoding="utf-8"))
    lines = [
        "coder_hard_v2 reference/wrong-solution validation",
        f"role file: {ROLE}  role_file_hash {runner.hash_file(ROLE)}  tasks_sha {runner._tasks_sha(role['tasks'])}",
        f"run date:  {date.today().isoformat()}",
        f"sandbox:   {label}",
        "validator: scripts/validate_coder_hard_v2.py",
        "",
        "For each task: reference (known-good) must PASS all tests; wrong (plausible-bad) must FAIL at least one.",
        "",
        f"{'task':<22} {'ref->PASS':<10} {'wrong->FAIL':<12} status  wrong detail",
        "-" * 100,
    ]
    all_ok = True
    for task in role["tasks"]:
        d = SRC / task["id"]
        ref_ok, _ = runner.check(task["check"], (d / "reference.py").read_text(encoding="utf-8"))
        wrong_ok, wrong_detail = runner.check(task["check"], (d / "wrong.py").read_text(encoding="utf-8"))
        ok = ref_ok and not wrong_ok
        all_ok &= ok
        lines.append(f"{task['id']:<22} {'PASS' if ref_ok else 'FAIL':<10} {'FAIL' if not wrong_ok else 'PASS':<12} "
                     f"{'OK' if ok else 'BAD':<7} {wrong_detail[:50]}")
    lines += ["", f"RESULT: {'ALL' if all_ok else 'NOT ALL'} {len(role['tasks'])} TASKS OK"]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
