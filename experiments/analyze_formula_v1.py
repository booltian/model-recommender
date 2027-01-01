"""Apply the formula_v1 pre-registered decision rule to one run. Read-only; no model calls.

Rule (roles/formula_v1.yaml, NOTES_PIPELINE_HARNESS.md section 55), same shape as sections 50 and 52, through
analyze_embedding_v1.decide: sign test against the incumbent, Holm 0.05 over the 5 challengers (55.A), more wins,
passes >= incumbent + 4, passes >= floor_hits (16 of 31), ceiling ceil(0.9 n) = 28; pick the eligible challenger
with most passes (tie -> smaller size), else the incumbent if it reaches the floor, else NO PICK.
Information: passes on generated (g..) and handwritten (w..) items, verbose answers, timeouts, length stops, repeats.
Refuses (exit 1) on ERROR rows, a model without exactly one row per frozen item, or rows from another role hash.
Run from the project root: python3 experiments/analyze_formula_v1.py RUN_ID [--db PATH] [--json]
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import analyze_vqa_v1 as av  # noqa: E402

ROLE = ROOT / "roles" / "formula_v1.yaml"
ROLE_ID = "formula_v1"
GEN_PREFIX = "g"


def main(argv=None) -> int:
    return av.main(argv, role_path=ROLE, role_id=ROLE_ID, gen_prefix=GEN_PREFIX)


if __name__ == "__main__":
    sys.exit(main())
