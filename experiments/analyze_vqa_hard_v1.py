"""Apply the vqa_hard_v1 pre-registered decision rule to one run. Read-only; no model calls.

Same rule shape as vqa_v1 (section 52), frozen in roles/vqa_hard_v1.yaml (section 53): sign test against the
incumbent qwen3.5:9b, Holm over the 3 challengers, more wins, passes >= incumbent + 4, passes >= floor_hits (20),
ceiling ceil(0.9 n) = 36; pick the eligible challenger with most passes (tie -> smaller size), else the incumbent
if it reaches the floor, else NO PICK. Information: passes on generated (h..) and real (r..) items.
Refuses (exit 1) on ERROR rows, a model without exactly one row per frozen item, or rows from another role hash.
Run from the project root: python3 experiments/analyze_vqa_hard_v1.py RUN_ID [--db PATH] [--json]
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import analyze_vqa_v1 as av  # noqa: E402

ROLE = ROOT / "roles" / "vqa_hard_v1.yaml"
ROLE_ID = "vqa_hard_v1"
GEN_PREFIX = "h"


def main(argv=None) -> int:
    return av.main(argv, role_path=ROLE, role_id=ROLE_ID, gen_prefix=GEN_PREFIX)


if __name__ == "__main__":
    sys.exit(main())
