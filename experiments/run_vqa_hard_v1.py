"""The vqa_hard_v1 run (pre-registration: NOTES_PIPELINE_HARNESS.md section 53). Calls Ollama: needs --go.

Exactly the vqa_v1 procedure (experiments/run_vqa_v1.py, section 52) on roles/vqa_hard_v1.yaml: same prompt, same
/api/chat call, same scoring (vqa_check.passes), same ERROR / FAIL handling and failure types. Rows are saved under
role_id vqa_hard_v1; the log is vqa_hard_v1_RUN_ID.json in rn.LOG_DIR.

--smoke --scratch-db PATH: 3 items per model (h01, h15 and the largest real screenshot r02) into a scratch DB only.
Run from the project root: python3 experiments/run_vqa_hard_v1.py --go [--smoke --scratch-db PATH]
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import run_vqa_v1 as rv  # noqa: E402

ROLE = ROOT / "roles" / "vqa_hard_v1.yaml"
ROLE_ID = "vqa_hard_v1"
SMOKE_ITEMS = ("h01", "h15", "r02")


def main(argv=None) -> int:
    return rv.main(argv, role_path=ROLE, role_id=ROLE_ID, smoke_items=SMOKE_ITEMS,
                   analyzer="analyze_vqa_hard_v1.py")


if __name__ == "__main__":
    sys.exit(main())
