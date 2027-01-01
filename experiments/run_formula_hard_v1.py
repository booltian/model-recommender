"""The formula_hard_v1 run (pre-registration: NOTES_PIPELINE_HARNESS.md section 56). Calls Ollama: needs --go.

Exactly the formula_v1 procedure (experiments/run_formula_v1.py, section 55) on roles/formula_hard_v1.yaml: same
prompt, same /api/chat call, same ERROR / FAIL handling and failure types. Only the scoring differs: formula_check
with norm=normalise_spelling. Rows are saved under role_id formula_hard_v1; the log is formula_hard_v1_RUN_ID.json in
rn.LOG_DIR.

--smoke --scratch-db PATH: 3 items per model (printed p07, handwritten matrix h05 and cases h42) into a scratch DB only.
Run from the project root: python3 experiments/run_formula_hard_v1.py --go [--smoke --scratch-db PATH]
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import run_formula_v1 as rf  # noqa: E402

ROLE = ROOT / "roles" / "formula_hard_v1.yaml"
ROLE_ID = "formula_hard_v1"
SMOKE_ITEMS = ("p07", "h05", "h42")


def main(argv=None) -> int:
    return rf.main(argv, role_path=ROLE, role_id=ROLE_ID, smoke_items=SMOKE_ITEMS,
                   analyzer="analyze_formula_hard_v1.py", norm=rf.formula_check.normalise_spelling)


if __name__ == "__main__":
    sys.exit(main())
