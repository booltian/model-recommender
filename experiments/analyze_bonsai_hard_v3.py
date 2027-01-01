"""Apply the bonsai coder_hard_v3 pre-registered rule (NOTES_PIPELINE_HARNESS.md section 34). Read-only; no model
calls.

Baseline: qwen3.5:9b's rows of BASE_RUN_ID (the coder_hard_v3 run). Challenger: MODEL_LABEL's rows of RUN_ID.
- Task pass = at least 2 of 3 runs PASS. Tasks dropped in either run are left out for both; n = remaining tasks.
- Discordant task = exactly one of Bonsai and the 9b passes. Exact two-sided sign test; k = 1, so Holm is p < 0.05.
- Eligible = p < 0.05 AND more discordant wins than losses AND Bonsai tasks >= 9b tasks + 4 (absolute)
  AND Bonsai tasks >= ceil(9 n / 30) AND Bonsai work3hard tasks >= 9b work3hard tasks.
- Ceiling: best model >= ceil(27 n / 30) -> the tier cannot separate them, no change.
- Refuses (exit 1) unless each run has exactly one sandbox and one extractor label, the sandbox labels are equal,
  every remaining (model, task) has runs 1-3, and the pipeline functions at the challenger's extractor commit are
  identical to BASE_COMMIT's.
Run from the project root: python3 experiments/analyze_bonsai_hard_v3.py RUN_ID [--db PATH] [--json]
"""
import argparse
import json
import math
import sqlite3
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import store  # noqa: E402
import analyze_coder_hard_v3 as av3  # noqa: E402
import run_bonsai_hard_v3 as rb  # noqa: E402
import run_coder_hard_v3 as v3  # noqa: E402

INCUMBENT = "qwen3.5:9b"
ALPHA, MARGIN, RUNS = 0.05, 4, 3
BATCHES = av3.BATCHES


def decide(inc: dict, chal: dict, batch_of: dict) -> dict:
    """inc / chal[task] = PASS runs (0-3) over the remaining tasks; batch_of[task] = batch name."""
    tasks = sorted(batch_of)
    n = len(tasks)
    floor, ceiling = math.ceil(9 * n / 30), math.ceil(27 * n / 30)
    p_inc = {t for t in tasks if inc[t] >= 2}
    p_ch = {t for t in tasks if chal[t] >= 2}
    batch = {name: {b: sum(1 for t in s if batch_of[t] == b) for b in BATCHES}
             for name, s in (("inc", p_inc), ("chal", p_ch))}
    wins, losses = len(p_ch - p_inc), len(p_inc - p_ch)
    p = av3.sign_test_p(wins, losses)
    cond = {"p_below_alpha": p < ALPHA, "more_wins": wins > losses, "margin": len(p_ch) >= len(p_inc) + MARGIN,
            "floor": len(p_ch) >= floor, "work3hard": batch["chal"]["work3hard"] >= batch["inc"]["work3hard"]}
    report = {"n_tasks": n, "floor": floor, "ceiling": ceiling, "margin_needed": len(p_inc) + MARGIN, "k": 1,
              "incumbent": {"model": INCUMBENT, "tasks": len(p_inc), "per_batch": batch["inc"],
                            "runs_passed": sum(inc[t] for t in tasks), "runs_total": RUNS * n},
              "challenger": {"model": rb.MODEL_LABEL, "tasks": len(p_ch), "per_batch": batch["chal"],
                             "runs_passed": sum(chal[t] for t in tasks), "runs_total": RUNS * n,
                             "discordant_wins": wins, "discordant_losses": losses, "p_raw": p,
                             "conditions": cond, "eligible": all(cond.values())},
              "discordant_tasks": {"bonsai_only": sorted(p_ch - p_inc), "9b_only": sorted(p_inc - p_ch)}}
    best = max(len(p_inc), len(p_ch))
    report["ceiling_hit"] = best >= ceiling
    if report["ceiling_hit"]:
        report["decision"] = f"ceiling: best model {best}/{n} >= {ceiling}; no change"
    elif report["challenger"]["eligible"]:
        report["decision"] = f"{rb.MODEL_LABEL} is eligible: it beats {INCUMBENT} on the hard tier"
    else:
        report["decision"] = f"not eligible; {INCUMBENT} stays the hard-tier pick"
    return report


def _rows(db, run_id: str, model: str) -> list:
    return db.execute("SELECT task_id, run, passed, sandbox, extractor FROM run_logs "
                      "WHERE run_id = ? AND model = ? AND is_stub = 0", (run_id, model)).fetchall()


def _one_label(rows: list, idx: int, what: str) -> str:
    labels = {r[idx] for r in rows}
    if len(labels) != 1 or None in labels:
        sys.exit(f"ERROR: {what} labels {sorted(map(str, labels))}; need exactly one")
    return labels.pop()


def load(db, run_id: str) -> tuple[dict, dict, dict, set]:
    role = yaml.safe_load(rb.ROLE.read_text(encoding="utf-8"))
    batch_of_all = {t["id"]: t["description"].split(".")[0] for t in role["tasks"]}
    base, chal = _rows(db, rb.BASE_RUN_ID, INCUMBENT), _rows(db, run_id, rb.MODEL_LABEL)
    s_base, s_chal = _one_label(base, 3, "baseline sandbox"), _one_label(chal, 3, "challenger sandbox")
    if s_base != s_chal:
        sys.exit(f"ERROR: sandbox {s_chal!r} differs from the baseline's {s_base!r}")
    _one_label(base, 4, "baseline extractor")
    ext = _one_label(chal, 4, "challenger extractor")
    commit = ext.split("@", 1)[1]
    src = v3._git("show", f"{commit}:pipeline.py").stdout
    problem = rb.pipeline_unchanged_since(rb.BASE_COMMIT, src) if src else f"cannot read pipeline.py at {commit}"
    if problem:
        sys.exit(f"ERROR: {problem}")
    dropped = store.dropped_tasks(db, rb.BASE_RUN_ID) | store.dropped_tasks(db, run_id)
    batch_of = {t: b for t, b in batch_of_all.items() if t not in dropped}
    counts, missing = {}, []
    for name, rows in (("inc", base), ("chal", chal)):
        c = {t: 0 for t in batch_of}
        seen = {t: set() for t in batch_of}
        for task, run, ok, _s, _e in rows:
            if task in batch_of:
                seen[task].add(run)
                c[task] += int(ok)
        missing += [(name, t) for t in batch_of if seen[t] != set(range(RUNS))]
        counts[name] = c
    if missing:
        sys.exit(f"ERROR: incomplete blocks ({len(missing)} model/task pairs without runs 1-3), e.g. {missing[:3]}")
    return counts["inc"], counts["chal"], batch_of, dropped


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--db", default=str(store.DB_PATH))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    db = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    inc, chal, batch_of, dropped = load(db, args.run_id)
    report = decide(inc, chal, batch_of)
    report["dropped_tasks"] = sorted(dropped)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"run {args.run_id} vs baseline {rb.BASE_RUN_ID}: n = {report['n_tasks']} tasks "
          f"(dropped: {report['dropped_tasks'] or 'none'}), floor {report['floor']}, ceiling {report['ceiling']}, "
          f"margin needed {report['margin_needed']}, k = 1")
    for key in ("incumbent", "challenger"):
        r = report[key]
        line = (f"  {r['model']:<28} tasks {r['tasks']:>2} ({', '.join(f'{b} {v}' for b, v in r['per_batch'].items())}), "
                f"runs {r['runs_passed']}/{r['runs_total']}")
        if key == "challenger":
            line += (f", discordant {r['discordant_wins']}-{r['discordant_losses']}, p {r['p_raw']:.4f}, "
                     f"{r['conditions']}, eligible {r['eligible']}")
        print(line)
    print(f"  bonsai only: {report['discordant_tasks']['bonsai_only']}")
    print(f"  9b only:     {report['discordant_tasks']['9b_only']}")
    print(f"DECISION: {report['decision']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
