"""Apply the formula_hard_v1 pre-registered decision rule to one run. Read-only; no model calls.

Same rule shape as formula_v1 (section 55), frozen in roles/formula_hard_v1.yaml (section 56): sign test against the
incumbent gemma4:e4b, Holm 0.05 over the 4 challengers, more wins, passes >= incumbent + 4, passes >= floor_hits (30
of 60), ceiling ceil(0.9 n) = 54; pick the eligible challenger with most passes (tie -> smaller size), else the
incumbent if it reaches the floor, else NO PICK. Information: passes on generated (p..) and handwritten (h..) items.
Refuses (exit 1) on ERROR rows, a model without exactly one row per frozen item, or rows from another role hash.
Run from the project root: python3 experiments/analyze_formula_hard_v1.py RUN_ID [--db PATH] [--json]
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import analyze_vqa_v1 as av  # noqa: E402

ROLE = ROOT / "roles" / "formula_hard_v1.yaml"
ROLE_ID = "formula_hard_v1"
GEN_PREFIX = "p"


def main(argv=None) -> int:
    return av.main(argv, role_path=ROLE, role_id=ROLE_ID, gen_prefix=GEN_PREFIX)


if __name__ == "__main__":
    sys.exit(main())
