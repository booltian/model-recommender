"""Read-only analysis of the coder first-pass rows.

Run from C:/Claude/model-recommender — no model calls, no DB writes.
Output is printed to stdout; redirect to runs/ for archival.
"""
import sqlite3
import sys
from math import comb
from pathlib import Path
from collections import defaultdict

# Ensure UTF-8 output even on Windows cp1252 terminals
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB = Path("runs/results.db")
ROLE_ID = "coder"
HASH = "728c4f26e691c62e"
BEST = "qwen3.5:9b"
# Registered first-pass run (3 runs/task). Re-measure is a replication only.
SCORED_RUN_ID = "20261109T212112Z_728c4f26"
REMEASURE_RUN_ID = "20261109T224701Z_728c4f26"


def majority_pass(db):
    """Return dict: model -> {task_id -> 0/1 (majority pass)}.

    Filters to SCORED_RUN_ID only so the re-measure does not dilute majority votes.
    """
    rows = db.execute(
        """SELECT model, task_id, passed FROM run_logs
            WHERE role_id=? AND role_file_hash=? AND run_id=? AND is_stub=0
              AND (tier IS NULL OR tier != 'stretch')""",
        (ROLE_ID, HASH, SCORED_RUN_ID),
    ).fetchall()
    counts = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for r in rows:
        counts[r[0]][r[1]][0] += r[2]
        counts[r[0]][r[1]][1] += 1
    result = {}
    for model, tasks in counts.items():
        result[model] = {tid: 1 if wins * 2 >= runs else 0
                         for tid, (wins, runs) in tasks.items()}
    return result


def binom_pvalue_two_sided(n, k_min, p=0.5):
    """Exact two-sided p-value: 2 * P(X <= k_min | Binomial(n, p))."""
    if n == 0:
        return 1.0
    one_tail = sum(comb(n, i) * (p ** i) * ((1 - p) ** (n - i)) for i in range(k_min + 1))
    return min(1.0, 2 * one_tail)


def holm_correction(pvalues: list[float]) -> list[float]:
    """Holm-Bonferroni adjusted p-values (step-down, non-decreasing).

    Sort ascending, multiply by remaining comparisons, enforce running max
    so adjusted values are non-decreasing along the sorted order.
    """
    m = len(pvalues)
    indexed = sorted(enumerate(pvalues), key=lambda x: x[1])
    adjusted = [0.0] * m
    running_max = 0.0
    for rank, (orig_idx, p) in enumerate(indexed):
        adj = min(1.0, p * (m - rank))
        running_max = max(running_max, adj)
        adjusted[orig_idx] = running_max
    return adjusted


def wilson_ci(k, n, z=1.96):
    if n == 0:
        return 0.0, 0.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z / denom * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5
    return max(0.0, centre - half), min(1.0, centre + half)


def step2_sign_test(db):
    print("=" * 70)
    print("STEP 2 — Paired sign test (informational) + margin tie rule (registered)")
    print("=" * 70)
    mp = majority_pass(db)

    if BEST not in mp:
        print(f"ERROR: best model {BEST} not found in DB")
        return

    best_tasks = mp[BEST]
    all_tasks = sorted(best_tasks.keys())
    n_total = len(all_tasks)
    best_k = sum(best_tasks.values())

    print(f"\nBest model: {BEST}  {best_k}/{n_total}")
    print(f"All tasks: {', '.join(all_tasks)}\n")

    models = [m for m in sorted(mp.keys()) if m != BEST]

    ci_data = {}
    for model, tasks in mp.items():
        k = sum(tasks.values())
        n = len(tasks)
        lo, hi = wilson_ci(k, n)
        ci_data[model] = (k, n, lo, hi)

    best_lo = ci_data[BEST][2]

    pvalues_raw = []
    rows_data = []
    for model in models:
        tasks = mp[model]
        n_plus = sum(1 for t in all_tasks if tasks.get(t, 0) == 1 and best_tasks.get(t, 0) == 0)
        n_minus = sum(1 for t in all_tasks if tasks.get(t, 0) == 0 and best_tasks.get(t, 0) == 1)
        n_disc = n_plus + n_minus
        k_min = min(n_plus, n_minus)
        p = binom_pvalue_two_sided(n_disc, k_min)
        pvalues_raw.append(p)
        k, n, lo, hi = ci_data[model]
        old_tied = "tie" if hi >= best_lo else "NOT tied"
        # Margin rule (registered 2026-11-09, chosen after seeing coder data):
        # "tied" = best beats model on at most 1 task (~6% of 17)
        margin_tied = "tie" if n_minus <= 1 else "NOT tied"
        rows_data.append({
            "model": model, "k": k, "n": n, "lo": lo, "hi": hi,
            "n_plus": n_plus, "n_minus": n_minus, "n_disc": n_disc,
            "p_raw": p, "old_tied": old_tied, "margin_tied": margin_tied,
        })

    pvalues_adj = holm_correction(pvalues_raw)
    for i, row in enumerate(rows_data):
        row["p_adj"] = pvalues_adj[i]
        # Sign-test tie for display only — not used for pick
        row["sign_tied"] = "tie" if row["p_adj"] >= 0.05 else "WORSE"

    rows_data.sort(key=lambda r: r["lo"], reverse=True)

    print(f"  {'model':28} {'k/n':>5}  {'95% CI':>13}  {'old rule':>10}  "
          f"{'n+':>3} {'n-':>3}  {'p_raw':>8} {'p_holm':>8}  {'sign':>6}  margin(<=1)")
    print("  " + "-" * 103)
    for row in rows_data:
        ci_str = f"[{row['lo']:.2f},{row['hi']:.2f}]"
        print(f"  {row['model']:28} {row['k']:>2}/{row['n']:<2}  {ci_str:>13}  "
              f"{row['old_tied']:>10}  "
              f"{row['n_plus']:>3} {row['n_minus']:>3}  "
              f"{row['p_raw']:>8.4f} {row['p_adj']:>8.4f}  "
              f"{row['sign_tied']:>6}  {row['margin_tied']}")

    bk, bn, blo, bhi = ci_data[BEST]
    bci = f"[{blo:.2f},{bhi:.2f}]"
    print(f"  {BEST:28} {bk:>2}/{bn:<2}  {bci:>13}  {'(best)':>10}  "
          f"{'—':>3} {'—':>3}  {'—':>8} {'—':>8}  {'—':>6}  (best)")

    n_old_tied = sum(1 for r in rows_data if r["old_tied"] == "tie")
    n_sign_tied = sum(1 for r in rows_data if r["sign_tied"] == "tie")
    n_margin_tied = sum(1 for r in rows_data if r["margin_tied"] == "tie")
    print(f"\nOld (CI overlap):              {n_old_tied}/9 models tied with best")
    print(f"Sign test (Holm α=0.05):        {n_sign_tied}/9 — informational only, not used for pick")
    print(f"Margin rule (n_minus ≤ 1, ~6%): {n_margin_tied}/9 models tied with best")
    print()
    print("Note: sign test is informational. With 17 tasks and 9 Holm-corrected comparisons,")
    print("even phi3.5 (8 discordant pairs, p_raw=0.0078) survives at p_holm=0.070 ≥ 0.05.")
    print("The margin rule (registered 2026-11-09, chosen after seeing coder data) is the")
    print("tie criterion used for pick. Planner/critic will use the same margin.")

    # Pass-vs-cost frontier for the margin-tied pool
    print("\n--- Pass-rate vs cost frontier (margin-tied models) ---")
    # Use vram_gpu_mb (nvidia-smi delta) where populated; fall back to /api/ps model_total_mb
    vram_rows = db.execute(
        """SELECT model,
                  AVG(vram_gpu_mb) as avg_vram_smi,
                  AVG(model_total_mb) as avg_total,
                  AVG(vram_used_mb) as avg_vram,
                  AVG(tps) as avg_tps
             FROM run_logs
            WHERE role_id=? AND role_file_hash=? AND is_stub=0
         GROUP BY model""",
        (ROLE_ID, HASH),
    ).fetchall()
    vram_map = {r[0]: {"avg_vram_smi": r[1], "avg_total": r[2], "avg_vram": r[3], "avg_tps": r[4]}
                for r in vram_rows}

    margin_tied_models = [r["model"] for r in rows_data if r["margin_tied"] == "tie"] + [BEST]
    candidate_pool = []
    for m in margin_tied_models:
        v = vram_map.get(m, {})
        vram_smi = v.get("avg_vram_smi")
        total = v.get("avg_total")
        vram = v.get("avg_vram")
        tps = v.get("avg_tps") or 0
        cost = vram_smi or total or vram or float("inf")
        cost_source = "smi" if vram_smi else ("api/ps" if total else "?")
        k_m = ci_data[m][0] if m in ci_data else 0
        n_m = ci_data[m][1] if m in ci_data else 0
        candidate_pool.append({"model": m, "cost_mb": cost, "cost_src": cost_source,
                                "tps": tps, "k": k_m, "n": n_m})

    # Pareto-optimal frontier: no other model is both cheaper AND passes more tasks
    candidate_pool.sort(key=lambda r: (r["cost_mb"], -r["tps"]))
    for c in candidate_pool:
        is_dominated = any(
            other["cost_mb"] <= c["cost_mb"] and other["k"] >= c["k"] and other is not c
            for other in candidate_pool
        )
        pick_flag = " ← PICK" if c == candidate_pool[0] else ""
        frontier_flag = " [frontier]" if not is_dominated else ""
        print(f"  {c['model']:28} cost={c['cost_mb']:>7.0f}MB [{c['cost_src']}]"
              f"  {c['k']:>2}/{c['n']:<2} tasks  tps={c['tps']:>6.1f}{pick_flag}{frontier_flag}")


def step3_outputs(db):
    print("\n" + "=" * 70)
    print("STEP 3 — Failing outputs and timeout rows")
    print("=" * 70)

    print("""
Task fairness assessment:
  parse_duration: Fair. Tests "1h30m", "45s", "2h" → seconds. The ValueError
    'invalid literal for int() with base 10' means models return "30m" to int()
    without stripping the unit. The task includes the unit letter in the string
    to test proper parsing. Fair.

  fix_off_by_one: Fair. The buggy code is `items[len(items) - n - 1:]`. The fix
    is `items[len(items) - n:]`. Key edge case: last_n([1,2,3], 0) == []. Simple
    `items[-n:]` fails this (items[-0:] = items[0:] = all items). The task
    correctly requires handling n=0. Fair.

  merge_intervals: Fair. Tests merging of (start,end) TUPLES. The error
    'TypeError: tuple object does not support item assignment' means models wrote
    code like `intervals[i][1] = new_end` treating tuples as mutable lists. The
    prompt says "returns a NEW list", so mutation isn't intended. Fair.
""")

    # phi3.5 failing outputs — confirm name-mangling hypothesis
    print("-" * 70)
    print("phi3.5:latest — failing outputs (checking for name-mangling pattern)")
    print("-" * 70)
    phi_fails = db.execute(
        """SELECT task_id, run, output, check_detail, failure_type, timed_out
             FROM run_logs
            WHERE model='phi3.5:latest' AND passed=0 AND is_stub=0
              AND role_id=? AND role_file_hash=?
            ORDER BY task_id, run
            LIMIT 6""",
        (ROLE_ID, HASH),
    ).fetchall()

    shown = 0
    for r in phi_fails:
        if shown >= 2:
            break
        print(f"\n  task_id={r['task_id']}  run={r['run']}  failure_type={r['failure_type']}")
        print(f"  check_detail: {r['check_detail']}")
        # Find the specific mangled function name line in the output
        lines = r['output'].splitlines()
        mangled_lines = [ln for ln in lines
                         if any(pat in ln for pat in
                                ["todict", "worddict", "dict(", "NameError", "dict ="])]
        if mangled_lines:
            print("  Mangled-name lines found in output:")
            for ln in mangled_lines[:5]:
                print(f"    {ln}")
        else:
            print(f"  Output (first 500 chars):")
            print("  " + "\n  ".join(r['output'][:500].splitlines()))
        shown += 1

    print("\n  All phi3.5 failing tasks:")
    phi_summary = db.execute(
        """SELECT task_id, run, check_detail FROM run_logs
            WHERE model='phi3.5:latest' AND passed=0 AND is_stub=0
              AND role_id=? AND role_file_hash=?
            ORDER BY task_id, run""",
        (ROLE_ID, HASH),
    ).fetchall()
    for r in phi_summary:
        print(f"    {r['task_id']:25} run {r['run']}  {(r['check_detail'] or '')[:80]}")

    # deepseek-r1 timeout rows
    print("\n" + "-" * 70)
    print("deepseek-r1:8b — camel_to_snake all runs")
    print("-" * 70)
    camel_rows = db.execute(
        """SELECT run, check_detail, failure_type, timed_out, load_ms, think
             FROM run_logs
            WHERE model='deepseek-r1:8b' AND task_id='camel_to_snake'
              AND is_stub=0 AND role_id=? AND role_file_hash=?
            ORDER BY run""",
        (ROLE_ID, HASH),
    ).fetchall()
    for r in camel_rows:
        print(f"  run={r['run']}  timed_out={r['timed_out']}  failure_type={r['failure_type']}"
              f"  load_ms={r['load_ms']}  check_detail={r['check_detail']!r}  think={r['think']}")

    think_vals = db.execute(
        """SELECT DISTINCT think FROM run_logs
            WHERE model='deepseek-r1:8b' AND is_stub=0 AND role_id=?""",
        (ROLE_ID,),
    ).fetchall()
    print(f"\n  Distinct `think` values for deepseek-r1:8b: {[r[0] for r in think_vals]}")
    print("  think=0 means runner sent think:false; does NOT prove model honored it.")
    print("  Newer Ollama puts reasoning in a separate response field, not <think> tags.")
    print("  Average output length is ~1654 chars vs ~300 for other models — consistent")
    print("  with extended internal reasoning, but a direct timed call is needed to confirm.")
    print("  The timeout explanation (>120s reasoning) is a plausible guess, not confirmed.")


def main():
    if not DB.exists():
        sys.exit(f"DB not found: {DB}")
    db = sqlite3.connect(str(DB))
    db.row_factory = sqlite3.Row

    total = db.execute("SELECT COUNT(*) FROM run_logs WHERE is_stub=0").fetchone()[0]
    print(f"DB: {DB}  total non-stub rows: {total}")
    print(f"role_id={ROLE_ID!r}  role_file_hash={HASH!r}  best={BEST!r}\n")

    step2_sign_test(db)
    step3_outputs(db)

    db.close()


if __name__ == "__main__":
    main()
