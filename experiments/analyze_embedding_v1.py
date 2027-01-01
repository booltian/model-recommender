"""Apply the embedding_v1 pre-registered decision rule to one run. Read-only; no model calls.

Rule (roles/embedding_v1.yaml, NOTES_PIPELINE_HARNESS.md section 46):
- Per query: pass = a relevant chunk in the top k (stored as run_logs.passed, one row per model and query).
- Incumbent = the role's model with role: incumbent; challengers = the other models in the role (k_holm = their count).
- Discordant query = exactly one of challenger C and the incumbent passes. Exact two-sided sign test on C's
  wins/losses; Holm step-down at 0.05 over the challengers (analyze_coder_hard_v3.sign_test_p and holm).
- C eligible = Holm-rejected AND more wins than losses AND passes >= incumbent passes + MARGIN AND passes >= floor_hits.
- Ceiling: best model >= ceil(0.9 n) -> the set cannot separate the models; the incumbent stays.
- Pick: eligible challenger with most passes (tie -> smaller model_total_mb); none eligible -> the incumbent if it
  reaches floor_hits, else NO PICK.
Refuses (exit 1) when a model of the role has no rows, a model has not exactly one row per frozen query, the rows
carry another role hash, or ERROR rows exist for the run.
Run from the project root: python3 experiments/analyze_embedding_v1.py RUN_ID [--db PATH] [--json]
"""
import argparse
import json
import math
import sqlite3
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import embed_check  # noqa: E402
import store  # noqa: E402
from analyze_coder_hard_v3 import holm, sign_test_p  # noqa: E402

ROLE = ROOT / "roles" / "embedding_v1.yaml"
MARGIN = 4
ROLE_ID = "embedding_v1"


def role_parts(role: dict) -> tuple[str, list[str], int]:
    """(incumbent, challengers in role order, floor_hits)."""
    inc = [m for m, f in role["models"].items() if f.get("role") == "incumbent"]
    if len(inc) != 1:
        raise ValueError(f"role needs exactly one incumbent, has {inc}")
    return inc[0], [m for m in role["models"] if m != inc[0]], int(role["scoring"]["floor_hits"])


def decide(passed: dict[str, set], n: int, incumbent: str, challengers: list[str], floor_hits: int,
           size_mb: dict[str, int]) -> dict:
    """passed[model] = set of query ids passed; n = number of queries."""
    ceiling = math.ceil(0.9 * n)
    inc = passed[incumbent]
    report = {"n": n, "floor_hits": floor_hits, "ceiling": ceiling, "margin_needed": len(inc) + MARGIN,
              "k": len(challengers), "incumbent": incumbent, "models": {}}
    for m, s in passed.items():
        report["models"][m] = {"passes": len(s), "size_mb": size_mb.get(m)}
    pvals = {}
    for c in challengers:
        wins, losses = len(passed[c] - inc), len(inc - passed[c])
        pvals[c] = sign_test_p(wins, losses)
        report["models"][c].update(wins=wins, losses=losses, p_raw=pvals[c])
    rejected, adjusted = holm(pvals) if pvals else ({}, {})
    eligible = []
    for c in challengers:
        r = report["models"][c]
        cond = {"holm": rejected[c], "more_wins": r["wins"] > r["losses"],
                "margin": r["passes"] >= report["margin_needed"], "floor": r["passes"] >= floor_hits}
        r.update(p_holm=adjusted[c], conditions=cond, eligible=all(cond.values()))
        if r["eligible"]:
            eligible.append(c)
    best = max(len(s) for s in passed.values())
    report["ceiling_hit"] = best >= ceiling
    inc_ok = len(inc) >= floor_hits
    if report["ceiling_hit"]:
        report["pick"] = incumbent if inc_ok else None
        report["decision"] = f"ceiling: best model {best}/{n} >= {ceiling}; the set cannot separate the models"
    elif eligible:
        pick = min(eligible, key=lambda c: (-len(passed[c]), size_mb.get(c) or math.inf, c))
        report["pick"] = pick
        report["decision"] = f"{pick} replaces {incumbent} as the pick"
    elif inc_ok:
        report["pick"] = incumbent
        report["decision"] = f"no eligible challenger; {incumbent} stays the pick ({len(inc)}/{n} >= floor {floor_hits})"
    else:
        report["pick"] = None
        report["decision"] = f"NO PICK: no eligible challenger and {incumbent} is below the floor ({len(inc)} < {floor_hits})"
    return report


def load(db: sqlite3.Connection, run_id: str, role: dict, role_hash: str) -> tuple[dict, int, dict]:
    """(passed per model, n, size_mb per model) from the run's rows; exits 1 when the run cannot be analysed."""
    queries = embed_check.load_queries(ROOT / role["queries"]["path"])
    qids = {q["id"] for q in queries}
    errors = db.execute("SELECT COUNT(*) FROM coder_v3_errors WHERE run_id = ?", (run_id,)).fetchone()[0]
    if errors:
        sys.exit(f"ERROR: run {run_id} has {errors} ERROR rows; it stopped and cannot be analysed")
    passed, sizes = {}, {}
    for model in role["models"]:
        rows = db.execute("SELECT task_id, passed, role_file_hash, model_total_mb FROM run_logs "
                          "WHERE run_id = ? AND model = ? AND role_id = ? AND is_stub = 0",
                          (run_id, model, ROLE_ID)).fetchall()
        if not rows:
            sys.exit(f"ERROR: run {run_id} has no rows for {model}")
        ids = [r[0] for r in rows]
        if sorted(ids) != sorted(qids):
            sys.exit(f"ERROR: {model}: rows do not match the frozen queries one to one ({len(ids)} rows)")
        if {r[2] for r in rows} != {role_hash}:
            sys.exit(f"ERROR: {model}: role file hash {sorted({str(r[2]) for r in rows})}, need {role_hash}")
        passed[model] = {r[0] for r in rows if r[1]}
        sizes[model] = max((r[3] or 0) for r in rows) or None
    return passed, len(qids), sizes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--db", default=str(store.DB_PATH))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    role = yaml.safe_load(ROLE.read_text(encoding="utf-8"))
    role_hash = embed_check_hash(ROLE)
    incumbent, challengers, floor_hits = role_parts(role)
    db = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    passed, n, sizes = load(db, args.run_id, role, role_hash)
    report = decide(passed, n, incumbent, challengers, floor_hits, sizes)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"run {args.run_id}: n = {n} queries, floor {floor_hits}, ceiling {report['ceiling']}, "
          f"margin needed {report['margin_needed']}, k = {report['k']}")
    for m, r in sorted(report["models"].items(), key=lambda kv: -kv[1]["passes"]):
        line = f"  {m:<32} {r['passes']:>2}/{n}"
        if "p_raw" in r:
            line += (f"  W-L {r['wins']}-{r['losses']}  p {r['p_raw']:.4f}  Holm {r['p_holm']:.4f}  "
                     f"{r['conditions']}  eligible {r['eligible']}")
        else:
            line += "  incumbent"
        print(line)
    print(f"DECISION: {report['decision']}")
    return 0


def embed_check_hash(path: Path) -> str:
    """The runner's role_file_hash: sha256[:16] of the file bytes (runner.hash_file)."""
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


if __name__ == "__main__":
    sys.exit(main())
