"""Apply the vqa_v1 pre-registered decision rule to one run. Read-only; no model calls.

The rule (roles/vqa_v1.yaml, NOTES_PIPELINE_HARNESS.md section 52) has the same shape as sections 46 and 50, so the
decision is analyze_embedding_v1.decide: sign test against the incumbent (gemma4:e4b), Holm over the 4 challengers,
more wins, passes >= incumbent + 4, passes >= floor_hits (20), ceiling ceil(0.9 n) = 36; pick the eligible
challenger with most passes (tie -> smaller size), else the incumbent if it reaches the floor, else NO PICK.
Information only: passes on generated (v..) and real (r..) items, verbose answers, timeouts, length stops, repeats.
Refuses (exit 1) on ERROR rows, a model without exactly one row per frozen item, or rows from another role hash.
Run from the project root: python3 experiments/analyze_vqa_v1.py RUN_ID [--db PATH] [--json]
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
import analyze_ocr_v1 as ao  # noqa: E402  (item_ids)
import store  # noqa: E402

ROLE = ROOT / "roles" / "vqa_v1.yaml"
ROLE_ID = "vqa_v1"


def load(db: sqlite3.Connection, run_id: str, role: dict, role_hash: str, role_id: str = ROLE_ID,
         gen_prefix: str = "v") -> tuple[dict, int, dict, dict]:
    """(passed per model, n, size_mb per model, information per model); exits 1 when the run cannot be analysed."""
    ids = ao.item_ids(role)
    errors = db.execute("SELECT COUNT(*) FROM coder_v3_errors WHERE run_id = ?", (run_id,)).fetchone()[0]
    if errors:
        sys.exit(f"ERROR: run {run_id} has {errors} ERROR rows; it stopped and cannot be analysed")
    passed, sizes, info = {}, {}, {}
    for model in role["models"]:
        rows = db.execute("SELECT task_id, passed, role_file_hash, model_total_mb, failure_type, wall_s FROM run_logs "
                          "WHERE run_id = ? AND model = ? AND role_id = ? AND is_stub = 0",
                          (run_id, model, role_id)).fetchall()
        if not rows:
            sys.exit(f"ERROR: run {run_id} has no rows for {model}")
        if sorted(r[0] for r in rows) != sorted(ids):
            sys.exit(f"ERROR: {model}: rows do not match the frozen items one to one ({len(rows)} rows)")
        if {r[2] for r in rows} != {role_hash}:
            sys.exit(f"ERROR: {model}: role file hash {sorted({str(r[2]) for r in rows})}, need {role_hash}")
        passed[model] = {r[0] for r in rows if r[1]}
        sizes[model] = max((r[3] or 0) for r in rows) or None
        walls = [r[5] for r in rows if r[5] is not None]
        info[model] = {"generated": sum(1 for r in rows if r[1] and r[0].startswith(gen_prefix)),
                       "real": sum(1 for r in rows if r[1] and not r[0].startswith(gen_prefix)),
                       **{k: sum(r[4] == k for r in rows) for k in ("verbose", "timeout", "length", "repeat")},
                       "mean_wall_s": round(sum(walls) / len(walls), 1) if walls else None}
    return passed, len(ids), sizes, info


def main(argv=None, role_path: Path = ROLE, role_id: str = ROLE_ID, gen_prefix: str = "v", skills: dict | None = None) -> int:
    """skills: {skill: item ids}, printed as passes per skill and model (information, not part of the rule)."""
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--db", default=str(store.DB_PATH))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    role = yaml.safe_load(role_path.read_text(encoding="utf-8"))
    role_hash = hashlib.sha256(role_path.read_bytes()).hexdigest()[:16]
    incumbent, challengers, floor_hits = ae.role_parts(role)
    db = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    passed, n, sizes, info = load(db, args.run_id, role, role_hash, role_id, gen_prefix)
    report = ae.decide(passed, n, incumbent, challengers, floor_hits, sizes)
    report["information"] = info
    if skills:
        report["skills"] = {m: {s: [len(passed[m] & ids), len(ids)] for s, ids in skills.items()} for m in passed}
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    n_gen = sum(1 for i in ao.item_ids(role) if i.startswith(gen_prefix))
    print(f"run {args.run_id}: n = {n} items, floor {floor_hits}, ceiling {report['ceiling']}, "
          f"margin needed {report['margin_needed']}, k = {report['k']}")
    for m, r in sorted(report["models"].items(), key=lambda kv: -kv[1]["passes"]):
        i = info[m]
        line = (f"  {m:<24} {r['passes']:>2}/{n} (generated {i['generated']}/{n_gen}, real {i['real']}/{n - n_gen})  "
                f"{i['mean_wall_s']} s/item  verbose {i['verbose']}  timeouts {i['timeout']}  length {i['length']}  "
                f"repeat {i['repeat']}")
        if "p_raw" in r:
            line += f"  W-L {r['wins']}-{r['losses']}  Holm {r['p_holm']:.4f}  eligible {r['eligible']}"
        else:
            line += "  incumbent"
        print(line)
        if skills:
            print("      " + "  ".join(f"{s} {got}/{of}" for s, (got, of) in report["skills"][m].items()))
    print(f"DECISION: {report['decision']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
