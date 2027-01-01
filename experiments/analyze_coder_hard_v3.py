"""Apply the coder_hard_v3 pre-registered decision rule to one run's rows. Read-only; no model calls.

Rule (NOTES_PIPELINE_HARNESS.md, "coder_hard_v3 tier run, pre-registration"):
- Task pass = at least 2 of 3 runs PASS. Tasks dropped for the run (coder_v3_dropped) are left out for all models;
  n = remaining tasks.
- Discordant task = exactly one of C and the 9b passes. Exact two-sided sign test on C's discordant wins/losses.
- Holm step-down over the challengers actually run: sort p ascending, reject p_(i) < 0.05 / (k - i + 1),
  stop at the first non-rejection.
- C eligible = Holm-rejected AND more discordant wins than losses AND C tasks >= 9b tasks + 4 (absolute)
  AND C tasks >= ceil(9 n / 30) AND C work3hard tasks >= 9b work3hard tasks.
- Ceiling: best model >= ceil(27 n / 30) -> the tier cannot separate models, no pick change.
- Several eligible -> most tasks; tie -> lower fit_check solo delta (FIT_DELTA_MIB, pre-registered).
- Refuses (exit 1) on mixed extractor or sandbox labels, or a missing/incomplete model block.
Run from the project root: python3 experiments/analyze_coder_hard_v3.py RUN_ID [--db PATH] [--json]
"""
import argparse
import json
import math
import sqlite3
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import store  # noqa: E402

ROLE = Path("roles/coder_hard_v3.yaml")
INCUMBENT = "qwen3.5:9b"
CHALLENGERS = ["qwen2.5-coder:14b", "phi4:14b", "codestral:22b"]
FIT_DELTA_MIB = {"qwen2.5-coder:14b": 10037, "phi4:14b": 10388, "codestral:22b": 13959}
ALPHA, MARGIN, RUNS = 0.05, 4, 3
BATCHES = ("work3hard", "work4hard", "work5hard")


def sign_test_p(wins: int, losses: int) -> float:
    """Exact two-sided binomial sign test, p = 0.5, ties excluded."""
    n = wins + losses
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(wins, losses) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def holm(pvalues: dict) -> tuple[dict, dict]:
    """Step-down Holm at ALPHA: (rejected per name, adjusted p per name)."""
    order = sorted(pvalues, key=lambda m: pvalues[m])
    k = len(order)
    rejected, adjusted, running, stop = {}, {}, 0.0, False
    for i, m in enumerate(order, start=1):
        running = max(running, min(1.0, (k - i + 1) * pvalues[m]))
        adjusted[m] = running
        if not stop and pvalues[m] < ALPHA / (k - i + 1):
            rejected[m] = True
        else:
            stop = True
            rejected[m] = False
    return rejected, adjusted


def decide(counts: dict, batch_of: dict) -> dict:
    """counts[model][task] = PASS runs (0-3) over the remaining tasks; batch_of[task] = batch name."""
    tasks = sorted(batch_of)
    n = len(tasks)
    floor, ceiling = math.ceil(9 * n / 30), math.ceil(27 * n / 30)
    passed = {m: {t for t in tasks if counts[m][t] >= 2} for m in counts}
    per_batch = {m: {b: sum(1 for t in passed[m] if batch_of[t] == b) for b in BATCHES} for m in counts}
    inc = passed[INCUMBENT]
    challengers = [m for m in CHALLENGERS if m in counts]
    report = {"n_tasks": n, "floor": floor, "ceiling": ceiling, "margin_needed": len(inc) + MARGIN,
              "k": len(challengers), "models": {}}
    for m in counts:
        report["models"][m] = {"tasks": len(passed[m]), "per_batch": per_batch[m],
                               "runs_passed": sum(counts[m][t] for t in tasks), "runs_total": RUNS * n}
    pvals = {}
    for c in challengers:
        wins, losses = len(passed[c] - inc), len(inc - passed[c])
        pvals[c] = sign_test_p(wins, losses)
        report["models"][c].update(discordant_wins=wins, discordant_losses=losses, p_raw=pvals[c])
    rejected, adjusted = holm(pvals)
    eligible = []
    for c in challengers:
        r = report["models"][c]
        cond = {"holm": rejected[c], "more_wins": r["discordant_wins"] > r["discordant_losses"],
                "margin": r["tasks"] >= report["margin_needed"], "floor": r["tasks"] >= floor,
                "work3hard": per_batch[c]["work3hard"] >= per_batch[INCUMBENT]["work3hard"]}
        r.update(p_holm=adjusted[c], conditions=cond, eligible=all(cond.values()))
        if r["eligible"]:
            eligible.append(c)
    best = max(len(passed[m]) for m in counts)
    report["ceiling_hit"] = best >= ceiling
    if report["ceiling_hit"]:
        report["pick"], report["decision"] = INCUMBENT, f"ceiling: best model {best}/{n} >= {ceiling}; no pick change"
    elif eligible:
        pick = min(eligible, key=lambda c: (-len(passed[c]), FIT_DELTA_MIB[c]))
        report["pick"], report["decision"] = pick, f"{pick} replaces {INCUMBENT} as the hard-tier pick"
    else:
        report["pick"], report["decision"] = INCUMBENT, "no eligible challenger; no pick change"
    return report


def load(db: sqlite3.Connection, run_id: str) -> tuple[dict, dict, set]:
    """(counts, batch_of, dropped) from results.db rows of one run; exits 1 on mixed labels or missing blocks."""
    role = yaml.safe_load(ROLE.read_text(encoding="utf-8"))
    batch_of_all = {t["id"]: t["description"].split(".")[0] for t in role["tasks"]}
    dropped = store.dropped_tasks(db, run_id)
    rows = db.execute("SELECT model, task_id, run, passed, sandbox, extractor FROM run_logs "
                      "WHERE run_id = ? AND is_stub = 0", (run_id,)).fetchall()
    for col, idx in (("sandbox", 4), ("extractor", 5)):
        labels = {r[idx] for r in rows}
        if len(labels) != 1 or None in labels:
            sys.exit(f"ERROR: run {run_id} has {col} labels {sorted(map(str, labels))}; need exactly one")
    batch_of = {t: b for t, b in batch_of_all.items() if t not in dropped}
    counts = {m: {t: 0 for t in batch_of} for m in [INCUMBENT] + CHALLENGERS}
    seen = {m: {t: set() for t in batch_of} for m in counts}
    for model, task, run, ok, _s, _e in rows:
        if model in counts and task in batch_of:
            seen[model][task].add(run)
            counts[model][task] += int(ok)
    missing = [(m, t) for m in counts for t in batch_of if seen[m][t] != set(range(RUNS))]
    if missing:
        sys.exit(f"ERROR: run {run_id} has incomplete blocks ({len(missing)} model/task pairs without runs 1-3), "
                 f"e.g. {missing[:3]}")
    return counts, batch_of, dropped


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--db", default=str(store.DB_PATH))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    db = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    counts, batch_of, dropped = load(db, args.run_id)
    report = decide(counts, batch_of)
    report["dropped_tasks"] = sorted(dropped)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"run {args.run_id}: n = {report['n_tasks']} tasks (dropped: {report['dropped_tasks'] or 'none'}), "
          f"floor {report['floor']}, ceiling {report['ceiling']}, margin needed {report['margin_needed']}, k = {report['k']}")
    for m, r in report["models"].items():
        line = (f"  {m:<18} tasks {r['tasks']:>2} ({', '.join(f'{b} {v}' for b, v in r['per_batch'].items())}), "
                f"runs {r['runs_passed']}/{r['runs_total']}")
        if "p_raw" in r:
            line += (f", discordant {r['discordant_wins']}-{r['discordant_losses']}, p {r['p_raw']:.4f}, "
                     f"Holm p {r['p_holm']:.4f}, {r['conditions']}, eligible {r['eligible']}")
        print(line)
    print(f"DECISION: {report['decision']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
