"""Apply the section 39 rule: is Qwen3.8-27B UD-IQ3_XXS (plain Ollama) a stand-in for Bonsai on coder_hard_v3?
Read-only; no model calls.

Rows: the qwen3.8 model's rows of RUN_ID; Bonsai's rows of BONSAI_RUN_ID (section 35); qwen3.5:9b's rows of the
E18 run (information only). Task pass = 2 of 3 runs. Tasks dropped in any of the runs are left out for all.
- Non-inferior on tasks: Q tasks >= B tasks - MARGIN (2).
- Speed: Q mean wall_s <= SPEED_RATIO (1.25) x B mean wall_s.
- STAGE 2 (an E19-style real-task check, its own pre-registration) only if both hold; otherwise KEEP Bonsai.
- Information only: discordant tasks Q vs B with an exact two-sided sign test, and Q vs the 9b.
Refuses unless each run has one sandbox label (all equal) and one extractor label, the pipeline functions at each
extractor commit equal df3567c's, and every remaining (model, task) has runs 1-3.
Run from the project root: python experiments/analyze_qwen38_hard_v3.py RUN_ID [--db PATH] [--json]
"""
import argparse
import json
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
import run_qwen38_hard_v3 as rq  # noqa: E402

BONSAI_RUN_ID = "bonsai_20261201T225350Z_dd8968b2"
NINE_B = ("qwen3.5:9b", rb.BASE_RUN_ID)
MARGIN, SPEED_RATIO, RUNS = 2, 1.25, 3
BATCHES = av3.BATCHES


def _rows(db, run_id: str, model: str) -> list:
    return db.execute("SELECT task_id, run, passed, sandbox, extractor, wall_s FROM run_logs "
                      "WHERE run_id = ? AND model = ? AND is_stub = 0", (run_id, model)).fetchall()


def _one(rows: list, idx: int, what: str) -> str:
    labels = {r[idx] for r in rows}
    if len(labels) != 1 or None in labels:
        sys.exit(f"ERROR: {what} labels {sorted(map(str, labels))}; need exactly one")
    return labels.pop()


def decide(q: dict, b: dict, nine: dict, batch_of: dict, wall_q: float, wall_b: float) -> dict:
    """q / b / nine[task] = PASS runs (0-3) over the remaining tasks; wall_* = mean seconds per call."""
    tasks = sorted(batch_of)
    passed = {name: {t for t in tasks if c[t] >= 2} for name, c in (("q", q), ("b", b), ("9b", nine))}
    per_batch = {n: {bt: sum(1 for t in s if batch_of[t] == bt) for bt in BATCHES} for n, s in passed.items()}
    wins, losses = len(passed["q"] - passed["b"]), len(passed["b"] - passed["q"])
    cond = {"tasks_non_inferior": len(passed["q"]) >= len(passed["b"]) - MARGIN,
            "speed": wall_q <= SPEED_RATIO * wall_b}
    stage2 = all(cond.values())
    return {"n_tasks": len(tasks), "tasks": {n: len(s) for n, s in passed.items()}, "per_batch": per_batch,
            "runs_passed": {n: sum(c[t] for t in tasks) for n, c in (("q", q), ("b", b), ("9b", nine))},
            "mean_wall_s": {"q": round(wall_q, 1), "b": round(wall_b, 1)},
            "q_vs_b": {"q_only": sorted(passed["q"] - passed["b"]), "b_only": sorted(passed["b"] - passed["q"]),
                       "p_sign_test": av3.sign_test_p(wins, losses)},
            "q_vs_9b": {"q_only": len(passed["q"] - passed["9b"]), "9b_only": len(passed["9b"] - passed["q"]),
                        "p_sign_test": av3.sign_test_p(len(passed["q"] - passed["9b"]),
                                                       len(passed["9b"] - passed["q"]))},
            "needed": {"tasks": len(passed["b"]) - MARGIN, "mean_wall_s": round(SPEED_RATIO * wall_b, 1)},
            "conditions": cond, "stage2": stage2,
            "decision": ("STAGE 2: Qwen3.8 IQ3 goes on to a real-task check before it can replace Bonsai" if stage2
                         else "KEEP Bonsai in the ladder")}


def load(db, run_id: str):
    role = yaml.safe_load(rb.ROLE.read_text(encoding="utf-8"))
    batch_all = {t["id"]: t["description"].split(".")[0] for t in role["tasks"]}
    arms = {"q": _rows(db, run_id, rq.TAG), "b": _rows(db, BONSAI_RUN_ID, rb.MODEL_LABEL),
            "9b": _rows(db, NINE_B[1], NINE_B[0])}
    sandboxes = {n: _one(r, 3, f"{n} sandbox") for n, r in arms.items()}
    if len(set(sandboxes.values())) != 1:
        sys.exit(f"ERROR: sandbox labels differ: {sandboxes}")
    for n, r in arms.items():
        commit = _one(r, 4, f"{n} extractor").split("@", 1)[1]
        src = v3._git("show", f"{commit}:pipeline.py").stdout
        problem = rb.pipeline_unchanged_since(rb.BASE_COMMIT, src) if src else f"cannot read pipeline.py at {commit}"
        if problem:
            sys.exit(f"ERROR: {n}: {problem}")
    dropped = (store.dropped_tasks(db, run_id) | store.dropped_tasks(db, BONSAI_RUN_ID)
               | store.dropped_tasks(db, NINE_B[1]))
    batch_of = {t: bt for t, bt in batch_all.items() if t not in dropped}
    counts, missing = {}, []
    for n, rows in arms.items():
        c, seen = {t: 0 for t in batch_of}, {t: set() for t in batch_of}
        for task, run, ok, *_ in rows:
            if task in batch_of:
                seen[task].add(run)
                c[task] += int(ok)
        missing += [(n, t) for t in batch_of if seen[t] != set(range(RUNS))]
        counts[n] = c
    if missing:
        sys.exit(f"ERROR: incomplete blocks ({len(missing)} model/task pairs without runs 1-3), e.g. {missing[:3]}")
    walls = {n: [r[5] for r in rows if r[0] in batch_of] for n, rows in arms.items()}
    if any(w is None for n in ("q", "b") for w in walls[n]):
        sys.exit("ERROR: wall_s missing on some rows")
    mean = {n: sum(walls[n]) / len(walls[n]) for n in ("q", "b")}
    return counts, batch_of, mean, dropped


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--db", default=str(store.DB_PATH))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    db = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    counts, batch_of, mean, dropped = load(db, args.run_id)
    report = decide(counts["q"], counts["b"], counts["9b"], batch_of, mean["q"], mean["b"])
    report["dropped_tasks"] = sorted(dropped)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"run {args.run_id}: n = {report['n_tasks']} (dropped: {report['dropped_tasks'] or 'none'})")
    for n, label in (("q", rq.TAG), ("b", rb.MODEL_LABEL), ("9b", NINE_B[0])):
        wall = f", mean {report['mean_wall_s'][n]} s/call" if n in report["mean_wall_s"] else ""
        print(f"  {label:<44} tasks {report['tasks'][n]:>2} {report['per_batch'][n]}, "
              f"runs {report['runs_passed'][n]}/{RUNS * report['n_tasks']}{wall}")
    print(f"  needed: tasks >= {report['needed']['tasks']}, mean <= {report['needed']['mean_wall_s']} s; "
          f"conditions {report['conditions']}")
    print(f"  Q only: {report['q_vs_b']['q_only']}  B only: {report['q_vs_b']['b_only']}  "
          f"(p {report['q_vs_b']['p_sign_test']:.4f}, information only)")
    print(f"DECISION: {report['decision']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
