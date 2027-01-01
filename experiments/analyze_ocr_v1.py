"""Apply the ocr_v1 pre-registered decision rule to one run. Read-only; no model calls.

The rule (roles/ocr_v1.yaml, NOTES_PIPELINE_HARNESS.md section 50) has the same shape as embedding_v1's, so the
decision is analyze_embedding_v1.decide: sign test against the incumbent (gemma4:e4b), Holm over the 4 challengers,
more wins, passes >= incumbent + 4, passes >= floor_hits (23), ceiling ceil(0.9 n); pick the eligible challenger with
most passes (tie -> smaller size), else the incumbent if it reaches the floor, else NO PICK.
Also printed (information only): per model and per half (synthetic / real) passes, timeouts and length stops.
Refuses (exit 1) on ERROR rows, a model without exactly one row per frozen item, or rows from another role hash.
Run from the project root: python3 experiments/analyze_ocr_v1.py RUN_ID [--db PATH] [--json]
"""
import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import analyze_embedding_v1 as ae  # noqa: E402
import store  # noqa: E402

ROLE = ROOT / "roles" / "ocr_v1.yaml"
ROLE_ID = "ocr_v1"


def item_ids(role: dict) -> list[str]:
    ids = []
    for spec in role["items"]:
        ids += [i["id"] for i in yaml.safe_load((ROOT / spec["path"]).read_text(encoding="utf-8"))["items"]]
    return ids


def load(db: sqlite3.Connection, run_id: str, role: dict, role_hash: str) -> tuple[dict, int, dict, dict]:
    """(passed per model, n, size_mb per model, information per model); exits 1 when the run cannot be analysed."""
    ids = item_ids(role)
    errors = db.execute("SELECT COUNT(*) FROM coder_v3_errors WHERE run_id = ?", (run_id,)).fetchone()[0]
    if errors:
        sys.exit(f"ERROR: run {run_id} has {errors} ERROR rows; it stopped and cannot be analysed")
    passed, sizes, info = {}, {}, {}
    for model in role["models"]:
        rows = db.execute("SELECT task_id, passed, role_file_hash, model_total_mb, failure_type, wall_s FROM run_logs "
                          "WHERE run_id = ? AND model = ? AND role_id = ? AND is_stub = 0",
                          (run_id, model, ROLE_ID)).fetchall()
        if not rows:
            sys.exit(f"ERROR: run {run_id} has no rows for {model}")
        if sorted(r[0] for r in rows) != sorted(ids):
            sys.exit(f"ERROR: {model}: rows do not match the frozen items one to one ({len(rows)} rows)")
        if {r[2] for r in rows} != {role_hash}:
            sys.exit(f"ERROR: {model}: role file hash {sorted({str(r[2]) for r in rows})}, need {role_hash}")
        passed[model] = {r[0] for r in rows if r[1]}
        sizes[model] = max((r[3] or 0) for r in rows) or None
        walls = [r[5] for r in rows if r[5] is not None]
        info[model] = {"synthetic": sum(1 for r in rows if r[1] and r[0].startswith("s")),
                       "real": sum(1 for r in rows if r[1] and r[0].startswith("r")),
                       "timeouts": sum(r[4] == "timeout" for r in rows), "length": sum(r[4] == "length" for r in rows),
                       "repeat": sum(r[4] == "repeat" for r in rows),
                       "mean_wall_s": round(sum(walls) / len(walls), 1) if walls else None}
    return passed, len(ids), sizes, info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--db", default=str(store.DB_PATH))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    role = yaml.safe_load(ROLE.read_text(encoding="utf-8"))
    role_hash = hashlib.sha256(ROLE.read_bytes()).hexdigest()[:16]
    incumbent, challengers, floor_hits = ae.role_parts(role)
    db = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    passed, n, sizes, info = load(db, args.run_id, role, role_hash)
    report = ae.decide(passed, n, incumbent, challengers, floor_hits, sizes)
    report["information"] = info
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"run {args.run_id}: n = {n} items, floor {floor_hits}, ceiling {report['ceiling']}, "
          f"margin needed {report['margin_needed']}, k = {report['k']}")
    for m, r in sorted(report["models"].items(), key=lambda kv: -kv[1]["passes"]):
        i = info[m]
        line = (f"  {m:<24} {r['passes']:>2}/{n} (generated {i['synthetic']}/30, real {i['real']}/15)  "
                f"{i['mean_wall_s']} s/item  timeouts {i['timeouts']}  length {i['length']}  repeat {i['repeat']}")
        if "p_raw" in r:
            line += f"  W-L {r['wins']}-{r['losses']}  Holm {r['p_holm']:.4f}  eligible {r['eligible']}"
        else:
            line += "  incumbent"
        print(line)
    print(f"DECISION: {report['decision']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
