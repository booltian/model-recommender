#!/usr/bin/env python3
"""recommend.py — print per-role model picks from the declared evaluation registry.

Usage:
    python3 recommend.py [--format text|md|json] [--json] [--out FILE] [--headroom MB] [--db PATH]

Reads:  registry.yaml, runs/results.db or else runs/scores.sql  (or --db)
Writes: nothing, except runs/scores.db when it has to use runs/scores.sql

Tie rule: n-margin. For the best non-partial model (highest k_tasks), every other
non-partial model is tied if n- <= round(0.06 * N), where:
  n- = tasks the best model passed that this model failed
  N  = number of tasks the best model scored (excludes stretch-tier)
The pick is the cheapest model in the tied group per the role's cost_rule.

declared_pick (optional registry field) is a cross-check only: if present, the tool
verifies it falls inside the computed tied group and exits non-zero if not. The
computed cost-rule pick is still printed as the authoritative pick.

prereg_role (optional registry field, a frozen role file): the pick is the pre-registered decision, recomputed from
the run's rows (experiments/analyze_vqa_v1.load + analyze_embedding_v1.decide), not the tie rule above. If it cannot
be recomputed the role is an ERROR; it never falls back to the tie rule.

Two answers per role: the pick above is the fast default. A role's optional best_fit
block adds the best model that fits this GPU, from a harder tier (best_fit.py,
NOTES_PIPELINE_HARNESS.md section 44). It never changes the pick or validated_picks.
"""
import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Callable, Optional

import yaml

import best_fit
import llmfit_wrap
from hardware import OLLAMA

HERE = Path(__file__).resolve().parent  # defaults resolve against the repo, not the current folder
REGISTRY_PATH = HERE / "registry.yaml"
DB_PATH = HERE / "runs" / "results.db"
SCORES_SQL = HERE / "runs" / "scores.sql"  # the same scores without the models' replies (scripts/export_scores.py)
DEFAULT_HEADROOM_MB = 1500

# Pre-registered tier shown in the coder section, display only. Never a registry.yaml role or run_id: the generic
# rule above would pick phi4:14b against the pre-registered decision (NOTES_PIPELINE_HARNESS.md section 31).
PREREG = {
    "tier": "coder_hard_v3",
    "role": "coder",
    "run_id": "20261123T220357Z_dd8968b2",
    "refs": "NOTES_PIPELINE_HARNESS.md section 30 (pre-registration), section 31 (result)",
}


# ── DB ────────────────────────────────────────────────────────────────────────

def open_db(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(str(path))
    db.row_factory = sqlite3.Row
    return db


def scores_db() -> Path:
    """results.db when it holds the registry's runs. Otherwise, as in a fresh copy, scores.db, made from scores.sql."""
    run_ids = _registry_run_ids(yaml.safe_load(REGISTRY_PATH.read_text()))
    if DB_PATH.exists():
        with contextlib.closing(sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            with contextlib.suppress(sqlite3.OperationalError):  # no tables yet
                marks = ",".join("?" * len(run_ids))
                if db.execute(f"SELECT 1 FROM run_logs WHERE run_id IN ({marks})", run_ids).fetchone():
                    return DB_PATH
    made = SCORES_SQL.with_suffix(".db")
    if not made.exists() or made.stat().st_mtime < SCORES_SQL.stat().st_mtime:
        new = made.with_suffix(".tmp")
        new.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(new)) as db:
            db.executescript(SCORES_SQL.read_text(encoding="utf-8"))
        new.replace(made)
    return made


def latest_hw(db: sqlite3.Connection) -> Optional[dict]:
    row = db.execute(
        "SELECT * FROM hardware_profiles ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def measured_on(db: sqlite3.Connection, run_ids: list[str]) -> list[dict]:
    """Distinct (gpu_name, vram_mb) of the hardware profiles behind the given runs' rows."""
    if not run_ids:
        return []
    marks = ",".join("?" * len(run_ids))
    rows = db.execute(
        f"SELECT DISTINCT h.gpu_name, h.vram_mb FROM run_logs r JOIN hardware_profiles h ON h.id = r.hw_profile_id "
        f"WHERE r.run_id IN ({marks}) AND r.is_stub = 0 ORDER BY h.vram_mb, h.gpu_name", run_ids).fetchall()
    return [{"gpu": r[0], "vram_mb": r[1]} for r in rows]


def pick_settings(db: sqlite3.Connection, settings: Optional[dict], pick_model: Optional[str]) -> Optional[dict]:
    """A role's adopted runtime settings for its pick (registry `pick_settings`), measured in their own run.

    Returns {model, num_ctx, run_id, vram_gpu_mb, rows, applied, reason}. applied is False (and the scored figures
    stand) when the settings name another model than the pick, or their run has no rows for it at that num_ctx."""
    if not settings:
        return None
    out = {"model": settings.get("model"), "num_ctx": settings.get("num_ctx"), "run_id": settings.get("run_id"),
           "refs": settings.get("refs"), "vram_gpu_mb": None, "rows": 0, "applied": False, "reason": None}
    if settings.get("model") != pick_model:
        out["reason"] = f"pick_settings are for {settings.get('model')}, not the pick {pick_model}; not applied"
        return out
    rows = db.execute("SELECT vram_gpu_mb, num_ctx FROM run_logs WHERE run_id = ? AND model = ? AND is_stub = 0",
                      (settings.get("run_id"), pick_model)).fetchall()
    ctxs = {r[1] for r in rows}
    vram = [r[0] for r in rows if r[0]]
    if not rows or ctxs != {settings.get("num_ctx")} or not vram:
        out["reason"] = (f"run {settings.get('run_id')} has {len(rows)} rows for {pick_model} with num_ctx "
                         f"{sorted(map(str, ctxs))} and {len(vram)} GPU readings; not applied")
        return out
    out.update(vram_gpu_mb=round(sum(vram) / len(vram)), rows=len(rows), applied=True)
    return out


def _registry_run_ids(registry: dict) -> list[str]:
    """Every run whose rows the report scores or compares: run_ids, plus best_fit's default and candidate runs."""
    ids: list[str] = []
    for cfg in registry["roles"].values():
        ids += cfg.get("run_ids") or []
        bf = cfg.get("best_fit")
        if bf:
            ids += [bf["default"]["run_id"]] + [c["run_id"] for c in bf["candidates"]]
    return list(dict.fromkeys(ids))


def shipped_run_ids(registry: dict) -> list[str]:
    """What scores.sql has to hold: every run above, plus the runs behind pick_settings."""
    settings = [cfg["pick_settings"]["run_id"] for cfg in registry["roles"].values() if cfg.get("pick_settings")]
    return list(dict.fromkeys(_registry_run_ids(registry) + settings))


def _best_fit_lines(out: "_Out", block: dict, licence: Optional[Callable[[str], str]]) -> None:
    tier = block["tier"]
    out.line(f"  BEST THAT FITS THIS GPU  (tier {tier}, {block.get('engine') or 'any'} models; {block.get('refs')})",
             md=[f"### Best that fits this GPU: {tier}", f"{block.get('engine') or 'any'} models; {block.get('refs')}"])
    if not block["available"]:
        out.line(f"  best_fit unavailable: {block['reason']}")
        return
    rep = block["report"]
    head, note = best_fit.pick_line(rep)
    d = rep["models"][rep["default"]]
    out.line(f"  Fast default:   {rep['default']}  {d['tasks']}/{rep['n_tasks']} tasks, {d['tps']} tok/s, "
             f"{d['model_total_mb']} MB")
    out.line(f"  Best that fits: {head}" + (f"  ({note})" if note else ""))
    if block.get("excluded"):
        out.line(f"  Left out: {block['excluded']}")
    rows: list[str] = []
    md_rows: list[list[str]] = []
    for m, r in sorted(rep["models"].items(), key=lambda kv: -kv[1]["tasks"]):
        elig = "default" if m == rep["default"] else ("yes" if r["eligible"] else "no")
        wl = f"{r['discordant_wins']}-{r['discordant_losses']}" if "discordant_wins" in r else "-"
        p_holm = f"{r['p_holm']:.2g}" if "p_holm" in r else "-"
        fits ="yes" if r["fits"] else ("no (partial GPU)" if not r["full_gpu"] else "no")
        mark = " <- best fit" if m == rep["pick"] else ""
        row = (f"    {best_fit.short(m):<30}  {r['tasks']:>2}/{rep['n_tasks']:<2}  {str(r['tps']):>5}  "
               f"{str(r['mean_wall_s']):>6}  {str(r['model_total_mb']):>6}  {fits:<4}  {elig:<8} {wl:<6} {p_holm}{mark}")
        md_row = [m, f"{r['tasks']}/{rep['n_tasks']}", str(r["tps"]), str(r["mean_wall_s"]),
                  str(r["model_total_mb"]), fits, elig, wl, p_holm + mark]
        if licence:
            r["licence"] = licence(m)
            md_row.append(r["licence"])
        rows.append(row)
        md_rows.append(md_row)
    out.table(f"    {'model':<30}  {'tasks':>5}  {'tok/s':>5}  {'s/call':>6}  {'MB':>6}  fits  eligible W-L    p_holm",
              rows, ["model", "tasks", "tok/s", "s/call", "model MB", "fits", "eligible", "W-L vs default", "p_holm"]
              + (["licence"] if licence else []), md_rows)
    if licence:
        for m in rep["models"]:
            out.line(f"    {best_fit.short(m):<30}  licence: {rep['models'][m]['licence']}", md=[])
    out.line(f"  Bar: Holm p < 0.05, more wins, >= {rep['margin_needed']} tasks (default + 4), >= {rep['floor']} "
             f"(floor), {rep['first_batch']} >= default's; fits = 100% on GPU and <= {rep['available_mb']} MB")
    out.line(f"  best_fit DECISION: {rep['decision']}")


# ── Statistics ────────────────────────────────────────────────────────────────

def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z / denom * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, centre - half), min(1.0, centre + half)


# ── Scoring ───────────────────────────────────────────────────────────────────

def _fetch_rows(db: sqlite3.Connection, run_ids: list[str]) -> list:
    """Fetch all non-stub, non-stretch rows for the given registered run_ids. Tasks dropped for a run
    (coder_v3_dropped: second ERROR on the same call) are left out for every model of that run."""
    placeholders = ",".join("?" * len(run_ids))
    has_dropped = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='coder_v3_dropped'").fetchone()
    not_dropped = ("AND NOT EXISTS (SELECT 1 FROM coder_v3_dropped d "
                   "WHERE d.run_id = run_logs.run_id AND d.task_id = run_logs.task_id)") if has_dropped else ""
    return db.execute(
        f"""SELECT model, task_id, run, passed, tps, vram_gpu_mb, model_total_mb,
                   vram_used_mb, runner_commit, expected_verdict, num_ctx, think
              FROM run_logs
             WHERE run_id IN ({placeholders})
               AND is_stub = 0
               AND (tier IS NULL OR tier != 'stretch')
               {not_dropped}""",
        run_ids,
    ).fetchall()


def _sandbox_labels(db: sqlite3.Connection, run_ids: list[str]) -> list[str]:
    """Distinct non-NULL sandbox labels among the rows _fetch_rows would score (NULL = no python_tests check)."""
    placeholders = ",".join("?" * len(run_ids))
    return [r[0] for r in db.execute(
        f"""SELECT DISTINCT sandbox FROM run_logs
             WHERE run_id IN ({placeholders})
               AND is_stub = 0
               AND (tier IS NULL OR tier != 'stretch')
               AND sandbox IS NOT NULL
             ORDER BY sandbox""",
        run_ids,
    ).fetchall()]


def _extractor_labels(db: sqlite3.Connection, run_ids: list[str]) -> list[str]:
    """Distinct code extractors among the scored python_tests rows (sandbox set). NULL means runner.extract_code,
    which every row before the extractor column used."""
    placeholders = ",".join("?" * len(run_ids))
    return [r[0] for r in db.execute(
        f"""SELECT DISTINCT COALESCE(extractor, 'runner.extract_code') FROM run_logs
             WHERE run_id IN ({placeholders})
               AND is_stub = 0
               AND (tier IS NULL OR tier != 'stretch')
               AND sandbox IS NOT NULL
             ORDER BY 1""",
        run_ids,
    ).fetchall()]


def _majority(passes: int, total: int) -> bool:
    return passes * 2 >= total


def _is_deepseek_r1(model: str) -> bool:
    return bool(re.search(r"deepseek.?r1", model, re.IGNORECASE))


def score_models(
    db: sqlite3.Connection,
    run_ids: list[str],
    is_critic: bool,
    n_tasks_expected: int,
) -> list[dict]:
    """Score models from exactly the registered run_ids.

    Returned dicts include task_pass_set (frozenset of task_ids passed) so the
    caller can compute n- margin ties.
    Sorted best-first: by J (critic) or k_tasks desc then ci_lo desc (others).
    """
    rows = _fetch_rows(db, run_ids)
    if not rows:
        return []

    by_model_task: dict = defaultdict(lambda: defaultdict(list))
    for row in rows:
        by_model_task[(row["model"], row["think"])][row["task_id"]].append(row)

    results = []
    for (model, think), tasks in by_model_task.items():
        task_pass: dict[str, bool] = {}
        task_verdict: dict[str, tuple[bool, str]] = {}
        tps_vals: list[float] = []
        vram_gpu_vals: list[int] = []
        total_mb_vals: list[int] = []
        runner_commits: set[str] = set()
        num_ctx_vals: list[int] = []

        for task_id, task_rows in tasks.items():
            passes = sum(r["passed"] for r in task_rows)
            flag = _majority(passes, len(task_rows))
            task_pass[task_id] = flag
            ev = task_rows[0]["expected_verdict"] or ""
            task_verdict[task_id] = (flag, ev)

            for r in task_rows:
                if r["tps"] and r["tps"] > 0:
                    tps_vals.append(r["tps"])
                if (r["vram_gpu_mb"] or 0) > 0:  # a negative nvidia-smi delta is a failed measurement
                    vram_gpu_vals.append(r["vram_gpu_mb"])
                elif r["model_total_mb"]:
                    total_mb_vals.append(r["model_total_mb"])
                if r["runner_commit"]:
                    runner_commits.add(r["runner_commit"])
                if r["num_ctx"]:
                    num_ctx_vals.append(r["num_ctx"])

        n = len(task_pass)
        k = sum(task_pass.values())
        lo, hi = wilson_ci(k, n)
        avg_tps = sum(tps_vals) / len(tps_vals) if tps_vals else 0.0
        avg_vram_gpu = sum(vram_gpu_vals) / len(vram_gpu_vals) if vram_gpu_vals else None
        avg_total = sum(total_mb_vals) / len(total_mb_vals) if total_mb_vals else None
        # Use mode (most common) num_ctx; fall back to max
        num_ctx = max(set(num_ctx_vals), key=num_ctx_vals.count) if num_ctx_vals else None

        entry: dict = {
            "model": model,
            "think": think,
            "n_tasks": n,
            "k_tasks": k,
            "rate": k / n if n else 0.0,
            "ci_lo": lo,
            "ci_hi": hi,
            "avg_tps": round(avg_tps, 1),
            "vram_gpu_mb": round(avg_vram_gpu) if avg_vram_gpu is not None else None,
            "model_total_mb": round(avg_total) if avg_total is not None else None,
            "dirty": any(c.endswith("-dirty") for c in runner_commits),
            "partial": n < n_tasks_expected,
            "below_floor": False,  # set by the role's floor filter
            "num_ctx": num_ctx,
            "task_pass_set": frozenset(t for t, f in task_pass.items() if f),
            "n_minus": None,     # filled in by compute_tied_group
            "tied": False,       # filled in by compute_tied_group
        }

        if is_critic:
            tp = fn = tn = fp = 0
            for _tid, (flag, ev) in task_verdict.items():
                if ev == "fail":
                    if flag:
                        tp += 1
                    else:
                        fn += 1
                elif ev == "pass":
                    if flag:
                        tn += 1
                    else:
                        fp += 1
            p_count = tp + fn
            n_neg = tn + fp
            tpr = tp / p_count if p_count else 0.0
            tnr = tn / n_neg if n_neg else 0.0
            entry["tpr"] = tpr
            entry["tnr"] = tnr
            entry["j"] = tpr + tnr - 1.0
            entry["n_fail_tasks"] = p_count
            entry["n_pass_tasks"] = n_neg

        results.append(entry)

    if is_critic:
        results.sort(key=lambda r: r["j"], reverse=True)
    else:
        results.sort(key=lambda r: (r["k_tasks"], r["ci_lo"]), reverse=True)

    return results


# ── Tie group (n- margin rule) ────────────────────────────────────────────────

def compute_tied_group(results: list[dict]) -> tuple[list[dict], int]:
    """Mark each non-partial model's n- vs best and determine the tied group.

    Tie rule: n- = tasks best passed that candidate failed.
    Margin = round(0.06 * N) where N = best model's n_tasks.
    Partial models are excluded from the tied group and get n_minus=None.

    Returns (tied_group, margin).
    """
    full = [r for r in results if not r.get("partial")]
    if not full:
        return [], 0

    best = full[0]
    best_pass = best["task_pass_set"]
    n_best = best["n_tasks"]
    margin = round(0.06 * n_best)

    best["n_minus"] = 0
    best["tied"] = True
    tied = [best]

    for r in full[1:]:
        n_minus = len(best_pass - r["task_pass_set"])
        r["n_minus"] = n_minus
        r["tied"] = n_minus <= margin
        if r["tied"]:
            tied.append(r)

    return tied, margin


CEILING_RATE = 0.9  # NOTES.md "Recommender design rule: task ceiling" (d80510a)


def at_ceiling(tied_group: list[dict]) -> bool:
    """True when the best model passes >= 90% of the tier's tasks: the tier cannot separate the models."""
    if not tied_group:
        return False
    best = tied_group[0]
    return best["n_tasks"] > 0 and best["k_tasks"] / best["n_tasks"] >= CEILING_RATE


# ── Pick selection ────────────────────────────────────────────────────────────

def select_pick(tied_group: list[dict], cost_rule: str) -> Optional[dict]:
    """Pick cheapest/fastest entry in the tied group per cost_rule. Returns full entry dict."""
    if not tied_group:
        return None
    pool = list(tied_group)
    if cost_rule == "vram_first":
        pool.sort(key=lambda r: (
            r["vram_gpu_mb"] or r["model_total_mb"] or float("inf"),
            -r["avg_tps"],
        ))
    else:  # tps_first
        pool.sort(key=lambda r: (
            -r["avg_tps"],
            r["vram_gpu_mb"] or r["model_total_mb"] or float("inf"),
        ))
    return pool[0]


def prereg_decision(db: sqlite3.Connection, run_ids: list[str], role_file: str) -> dict:
    """The frozen role file's own decision for its one run, with the analyzer's checks (role hash, one row per item)."""
    from experiments import analyze_vqa_v1 as av
    run_id, = run_ids
    raw = (HERE / role_file).read_bytes()
    role = yaml.safe_load(raw)
    incumbent, challengers, floor_hits = av.ae.role_parts(role)
    passed, n, sizes, _ = av.load(db, run_id, role, hashlib.sha256(raw).hexdigest()[:16], role["id"])
    return av.ae.decide(passed, n, incumbent, challengers, floor_hits, sizes)


# ── Licence ──────────────────────────────────────────────────────────────────

def fetch_licence(model: str, timeout: float = 5.0) -> str:
    """The licence's name from Ollama /api/show: the first of its first 10 non-empty lines containing 'licen' (any
    case), else its first non-empty line; a leading '# ' removed. 'unknown' when Ollama is unreachable, the model is
    not pulled, or there is no licence text; never raises (display only)."""
    req = urllib.request.Request(OLLAMA + "/api/show", data=json.dumps({"model": model}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            lic = json.loads(r.read()).get("license") or ""
    except Exception:
        return "unknown"
    if isinstance(lic, list):
        lic = "\n".join(map(str, lic))
    lines = [s.strip() for s in str(lic).splitlines() if s.strip()]
    if not lines:
        return "unknown"
    line = next((s for s in lines[:10] if "licen" in s.lower()), lines[0])
    return line[2:].strip() if line.startswith("# ") else line


# ── Pre-registered tier (display only) ───────────────────────────────────────

def preregistered_block(db_path: Path, cfg: dict) -> dict:
    """analyze_coder_hard_v3's own load() + decide() on cfg's run, read-only. Any SystemExit or exception becomes
    available=False with the reason. Display only: nothing here feeds a pick."""
    block = {"tier": cfg["tier"], "run_id": cfg["run_id"], "refs": cfg["refs"], "display_only": True}
    db_uri = Path(db_path).resolve().as_uri() + "?mode=ro"  # before the folder switch: db_path may be relative
    previous = os.getcwd()
    try:
        os.chdir(HERE)  # load() reads roles/coder_hard_v3.yaml relative to the folder
        try:
            from experiments import analyze_coder_hard_v3 as v3
            db = sqlite3.connect(db_uri, uri=True)
            try:
                counts, batch_of, dropped = v3.load(db, cfg["run_id"])
            finally:
                db.close()
        finally:
            os.chdir(previous)
        report = v3.decide(counts, batch_of)
        report["dropped_tasks"] = sorted(dropped)
    except SystemExit as e:
        return {**block, "available": False, "reason": str(e.code)}
    except Exception as e:
        return {**block, "available": False, "reason": f"{type(e).__name__}: {e}"}
    return {**block, "available": True, "report": report}


def _prereg_lines(out: "_Out", block: dict, licence: Optional[Callable[[str], str]]) -> None:
    tier = block["tier"]
    if not block["available"]:
        out.line(f"  {tier}: unavailable ({block['reason']})")
        return
    rep = block["report"]
    out.line(f"  Pre-registered tier {tier}: run {block['run_id']}, {block['refs']}",
             md=[f"### Pre-registered tier: {tier}", f"run {block['run_id']}, {block['refs']}"])
    out.line("  Display only; the pick above comes from the registry tier.")
    rows: list[str] = []
    md_rows: list[list[str]] = []
    for m, r in rep["models"].items():
        tasks = f"{r['tasks']}/{rep['n_tasks']}"
        elig = "incumbent" if "eligible" not in r else ("yes" if r["eligible"] else "no")
        p_holm = f"{r['p_holm']:.4f}" if "p_holm" in r else "-"
        wl = f"{r['discordant_wins']}-{r['discordant_losses']}" if "discordant_wins" in r else "-"
        row = f"    {m:<20}  {tasks:>6}  {elig:<9} {p_holm:<6}  {wl:<9}"
        md_rows.append([m, tasks, elig, p_holm, wl])
        if licence:
            r["licence"] = licence(m)
            row += f"  licence: {r['licence']}"
            md_rows[-1].append(r["licence"])
        rows.append(row)
    out.table(f"    {'model':<20}  {'tasks':>6}  {'eligible':<9} {'p_holm':<6}  W-L vs 9b", rows,
              ["model", "tasks", "eligible", "p_holm", "W-L vs 9b"] + (["licence"] if licence else []), md_rows)
    out.line(f"  margin needed: {rep['margin_needed']}")
    out.line(f"  {tier} DECISION: {rep['decision']}")


# ── Model family ─────────────────────────────────────────────────────────────

def model_family(model: str) -> str:
    name = model.split(":")[0].lower()
    return re.split(r"[\d]", name)[0].rstrip("-_.")


# ── Formatting ────────────────────────────────────────────────────────────────

_SEP = "-" * 68


def _vram_str(mb: Optional[int]) -> str:
    return f"{mb:6d}" if mb is not None else "     ?"


def _extra_flags(r: dict, status: str) -> list[str]:
    parts = []
    if r.get("dirty"):
        parts.append("DIRTY")
    if status == "PROVISIONAL":
        parts.append("PROV")
    if r.get("partial"):
        parts.append("PARTIAL")
        if _is_deepseek_r1(r["model"]):
            parts.append("(think:false not honored, ran with thinking on)")
    if r.get("below_floor"):
        parts.append("BELOW_FLOOR")
    return parts


class _Out:
    """The text report (lines exactly as before --format existed) and its Markdown twin, built side by side."""

    def __init__(self) -> None:
        self.text: list[str] = []
        self.md: list[str] = []

    def line(self, s: str, md=None) -> None:
        """A text line. Markdown gets the same line stripped, or md (a string or a list) instead; '' adds nothing."""
        self.text.append(s)
        for m in [s.strip()] if md is None else [md] if isinstance(md, str) else md:
            if m:
                self.md += [m, ""]

    def item(self, s: str) -> None:
        """A text line that is a list item in Markdown."""
        self.text.append(s)
        if s.strip():
            self.md.append("- " + s.strip())

    def table(self, header: str, rows: list[str], md_header: list[str], md_rows: list[list[str]]) -> None:
        self.text += [header] + rows
        self.md += ["| " + " | ".join(md_header) + " |", "|" + "---|" * len(md_header)]
        self.md += ["| " + " | ".join(r) + " |" for r in md_rows] + [""]

    def markdown(self) -> str:
        kept: list[str] = []
        for m in self.md:
            if m or (kept and kept[-1]):  # one blank line at most
                kept.append(m)
        return "\n".join(kept).rstrip("\n")


# ── Main report builder ───────────────────────────────────────────────────────

def validated_picks(report: dict) -> dict[str, str]:
    """Role -> pick for validated picks only: status FINAL, a pick, and no caveat (the rule pipeline.py applies).

    Consumers that need "the picks" (fit_check.py) read them here, never straight from registry.yaml, so a
    PROVISIONAL or caveated pick (such as the legacy planner's) is never used as if it were validated."""
    return {name: r["pick"] for name, r in report.get("roles", {}).items()
            if r.get("status") == "FINAL" and r.get("pick") and not r.get("caveat")}


def build_report(
    registry_path: Path = REGISTRY_PATH,
    db_path: Optional[Path] = None,
    headroom_mb: int = DEFAULT_HEADROOM_MB,
    licence_fn: Optional[Callable[[str], str]] = None,
) -> tuple[list[str], dict, int]:
    """Build text lines, JSON dict, and exit code (0 = OK, 1 = declared_pick error).

    licence_fn (model -> licence line, e.g. fetch_licence) adds licences; None (library callers) makes no lookups.
    Without db_path the scores come from scores_db()."""
    out, output, exit_code = _build(registry_path, db_path or scores_db(), headroom_mb, licence_fn)
    return out.text, output, exit_code


def _build(registry_path: Path, db_path: Path, headroom_mb: int,
           licence_fn: Optional[Callable[[str], str]] = None,
           prereg: Optional[dict] = None) -> tuple[_Out, dict, int]:
    """build_report with the Markdown twin kept (the _Out). prereg (e.g. PREREG) adds its display-only block after
    the table of prereg['role']; it never changes a pick. The DB connection is closed on return."""
    with contextlib.closing(open_db(db_path)) as db:
        return _build_db(db, registry_path, db_path, headroom_mb, licence_fn, prereg)


def _build_db(db: sqlite3.Connection, registry_path: Path, db_path: Path, headroom_mb: int,
              licence_fn: Optional[Callable[[str], str]], prereg: Optional[dict]) -> tuple[_Out, dict, int]:
    cache: dict[str, str] = {}

    def licence(model: str) -> str:
        if model not in cache:
            cache[model] = licence_fn(model)
        return cache[model]

    registry = yaml.safe_load(registry_path.read_text())
    hw = latest_hw(db)

    gpu_name = hw["gpu_name"] if hw else "unknown GPU"
    vram_total = hw["vram_mb"] if hw else 0

    out = _Out()
    output: dict = {"hardware": {"gpu": gpu_name, "vram_mb": vram_total}, "roles": {}}
    exit_code = 0

    out.line(f"recommend.py  --  {gpu_name}  ({vram_total} MB total VRAM)",
             md=f"# recommend.py -- {gpu_name} ({vram_total} MB total VRAM)")
    where = measured_on(db, _registry_run_ids(registry))
    sizes = sorted({w["vram_mb"] for w in where})
    where_str = "; ".join(f"{w['gpu']} {w['vram_mb']} MB" for w in where) or "unknown hardware"
    measured_note = f"All results measured on {where_str}. On a GPU with a different VRAM size, fit and picks are estimates."
    out.line(measured_note)
    output["measured_on"] = {"hardware": where, "vram_sizes_mb": sizes, "note": measured_note}
    out.line("")

    role_picks: dict[str, Optional[dict]] = {}
    extras: dict[str, dict] = {}

    for role_name, role_cfg in registry["roles"].items():
        status: str = role_cfg["status"]
        run_ids: list[str] = role_cfg["run_ids"]
        cost_rule: str = role_cfg.get("cost_rule", "vram_first")
        is_critic: bool = role_cfg.get("is_critic", False)
        floor: float = role_cfg.get("floor", 0.0)
        n_expected: int = role_cfg.get("n_tasks_expected", 0)
        declared_pick: Optional[str] = role_cfg.get("declared_pick")
        notes: str = (role_cfg.get("notes") or "").strip().replace("\n", " ")

        out.line(_SEP, md="")
        out.line(f"ROLE: {role_name.upper()}  |  status: {status}  |  cost: {cost_rule}",
                 md=[f"## {role_name.upper()}", f"status: {status} | cost: {cost_rule}"])
        out.line(f"runs: {', '.join(run_ids)}")
        if notes:
            out.line(f"note: {notes}")
        out.line("")
        # Every value printed for the role also goes into its JSON (merged after the loop; branches below 'continue').
        ex = extras[role_name] = {"run_ids": run_ids, "cost_rule": cost_rule, "notes": notes or None,
                                  "tie_margin": None, "no_pick_reason": None, "best_candidate_text": None,
                                  "declared_pick_note": None}

        if status == "NO_PICK":
            reason = (role_cfg.get("no_pick_reason") or "").strip() or "no model cleared the floor. See notes."
            out.line(f"  NO PICK -- {reason}")
            best_seen = (role_cfg.get("best_candidate_seen") or "").strip()
            ex.update(no_pick_reason=reason, best_candidate_text=best_seen or None)
            if best_seen:
                out.line(f"  Best candidate (informational only, NOT a pick): {best_seen}")
            output["roles"][role_name] = {"status": "NO_PICK", "pick": None, "results": []}
            if best_seen and licence_fn:
                bc = best_seen.split()[0]  # best_candidate_seen starts with the model name
                out.line(f"  {bc:<30}  licence: {licence(bc)}", md=f"licence ({bc}): {licence(bc)}")
                output["roles"][role_name]["best_candidate"] = {"model": bc, "licence": licence(bc)}
            out.line("")
            role_picks[role_name] = None
            continue

        labels = _sandbox_labels(db, run_ids)
        extractors = _extractor_labels(db, run_ids)
        msg = None
        if len(labels) > 1:
            msg = (
                f"ERROR: role '{role_name}' mixes rows from different sandboxes {labels}; results from "
                f"different sandboxes are not pooled (AGENTS.md rule 2). Register run_ids from one sandbox."
            )
        elif len(extractors) > 1:
            msg = (
                f"ERROR: role '{role_name}' mixes rows from different code extractors {extractors}; results from "
                f"different extractors are not pooled. Register run_ids from one extractor."
            )
        if msg:
            out.line(f"  {msg}")
            out.line("")
            role_picks[role_name] = None
            output["roles"][role_name] = {"status": "ERROR", "error": msg}
            exit_code = 1
            continue

        scored = score_models(db, run_ids, is_critic=is_critic, n_tasks_expected=n_expected)
        if not scored:
            out.line("  No results found for the registered run_ids.")
            ex["no_pick_reason"] = "No results found for the registered run_ids."
            out.line("")
            role_picks[role_name] = None
            output["roles"][role_name] = {"status": status, "pick": None, "results": []}
            continue
        if licence_fn:
            for r in scored:
                r["licence"] = licence(r["model"])

        # Apply floor filter (Youden's J for critic, pass-rate otherwise)
        if floor > 0:
            above_floor = (
                [r for r in scored if r["j"] >= floor] if is_critic
                else [r for r in scored if r["rate"] >= floor]
            )
            if not above_floor:
                for r in scored:
                    r["below_floor"] = True
                best = scored[0]
                metric = f"J={best['j']:.3f}" if is_critic else f"rate={best['rate']:.3f}"
                ex["no_pick_reason"] = f"no model cleared the floor ({floor}). Best: {best['model']} at {metric}"
                out.line(f"  NO PICK -- {ex['no_pick_reason']}")
                out.line("")
                role_picks[role_name] = None
                output["roles"][role_name] = {
                    "status": status, "pick": None,
                    "results": [_serialisable(r) for r in scored],
                }
                continue
            # Only above-floor models enter the tie computation; below-floor ones are flagged, not called PARTIAL
            for r in scored:
                if r not in above_floor:
                    r["below_floor"] = True
        else:
            above_floor = scored  # no floor: all models eligible

        # Recompute ties on the eligible set
        tied_group, margin = compute_tied_group(above_floor)
        ex["tie_margin"] = margin
        if tied_group:  # below-floor models with every task get their real n- against the best eligible model
            for r in scored:
                if r["below_floor"] and not r["partial"]:
                    r["n_minus"] = len(tied_group[0]["task_pass_set"] - r["task_pass_set"])
        pick_entry = select_pick(tied_group, cost_rule)
        pick_pool = tied_group
        decision = None
        prereg_role: Optional[str] = role_cfg.get("prereg_role")
        if prereg_role:
            try:
                decision = prereg_decision(db, run_ids, prereg_role)
            except (Exception, SystemExit) as e:
                msg = f"ERROR: role '{role_name}': the decision of {prereg_role} cannot be recomputed: {e}"
                out.line(f"  {msg}")
                out.line("")
                role_picks[role_name] = None
                output["roles"][role_name] = {"status": "ERROR", "error": msg}
                exit_code = 1
                continue
            ex.update(tie_margin=None, prereg_role=prereg_role, decision=decision["decision"])
            if decision["pick"] is None:
                ex["no_pick_reason"] = decision["decision"]
                out.line(f"  NO PICK -- {decision['decision']}")
                out.line("")
                role_picks[role_name] = None
                output["roles"][role_name] = {"status": status, "pick": None,
                                              "results": [_serialisable(r) for r in scored]}
                continue
            pick_entry = next(r for r in scored if r["model"] == decision["pick"])
            pick_pool = [pick_entry]
            for r in scored:
                r["tied"] = r is pick_entry
        pick_model = pick_entry["model"] if pick_entry else None
        pick_think = pick_entry.get("think") if pick_entry else None

        # declared_pick cross-check
        if declared_pick:
            if isinstance(declared_pick, str):
                # Legacy string format: match on model name only
                tied_names = {r["model"] for r in pick_pool}
                if declared_pick not in tied_names:
                    msg = (
                        f"ERROR: declared_pick '{declared_pick}' in registry is not in the "
                        f"computed tied group {sorted(tied_names)} for role '{role_name}'. "
                        f"Registry may be stale. Update declared_pick or investigate."
                    )
                    out.line(f"  {msg}")
                    output["roles"][role_name] = {"status": "ERROR", "error": msg}
                    exit_code = 1
                    continue
                if declared_pick != pick_model:
                    ex["declared_pick_note"] = (
                        f"[NOTE] declared_pick '{declared_pick}' is in the tied group "
                        f"but cost rule ({cost_rule}) picks '{pick_model}'. "
                        f"Using cost-rule pick."
                    )
                    out.line(f"  {ex['declared_pick_note']}")
            else:
                # Dict format: compare (model, think)
                decl_model = declared_pick.get("model", "")
                decl_think = declared_pick.get("think")
                tied_keys = {(r["model"], r.get("think")) for r in pick_pool}
                if (decl_model, decl_think) not in tied_keys:
                    msg = (
                        f"ERROR: declared_pick ({decl_model!r}, think={decl_think}) in registry "
                        f"is not in the computed tied group "
                        f"{sorted(str(k) for k in tied_keys)} for role '{role_name}'. "
                        f"Registry may be stale. Update declared_pick or investigate."
                    )
                    out.line(f"  {msg}")
                    output["roles"][role_name] = {"status": "ERROR", "error": msg}
                    exit_code = 1
                    continue
                if decl_model != pick_model or decl_think != pick_think:
                    ex["declared_pick_note"] = (
                        f"[NOTE] declared_pick ({decl_model!r}, think={decl_think}) is in "
                        f"the tied group but cost rule ({cost_rule}) picks "
                        f"({pick_model!r}, think={pick_think}). Using cost-rule pick."
                    )
                    out.line(f"  {ex['declared_pick_note']}")

        pick_data = next(
            (r for r in scored if r["model"] == pick_model and r.get("think") == pick_think),
            None,
        )

        prov = "  [PROVISIONAL]" if status == "PROVISIONAL" else ""
        dirty = "  [DIRTY]" if pick_data and pick_data.get("dirty") else ""
        caveat = role_cfg.get("pick_caveat", "")
        caveat_str = f"  {caveat}" if caveat else ""
        out.line(f"  Pick: {pick_model}{prov}{dirty}{caveat_str}")
        if decision:
            out.line(f"  Pre-registered rule ({prereg_role}): {decision['decision']}")
        else:
            out.line(f"  Tie rule: n- <= {margin}  (round(0.06 x {n_expected or 'N'}))")
        ceiling = not is_critic and at_ceiling(tied_group)
        if ceiling:
            best = tied_group[0]
            out.line(
                f"  [CEILING] best model passes {best['k_tasks']}/{best['n_tasks']} (>= 90%): this tier "
                f"cannot separate the models; it needs a harder tier before a pick is FINAL."
            )
        out.line("")

        # Frontier table
        rows: list[str] = []
        md_rows: list[list[str]] = []
        if is_critic:
            header = (
                f"  {'model':<30}  {'TPR':>5}  {'TNR':>5}  {'J':>6}  {'n-':>3}"
                f"  {'tok/s':>6}  {'vram_mb':>7}  flags"
            )
            md_header = ["model", "TPR", "TNR", "J", "n-", "tok/s", "vram_mb", "flags"]
            for r in scored:
                n_minus_str = f"{r['n_minus']:>3}" if r["n_minus"] is not None else "  ?"
                marker = " <- pick" if (r["model"] == pick_model and r.get("think") == pick_think) else (
                    " (tied)" if r["tied"] else ""
                )
                flags = " ".join(_extra_flags(r, status))
                rows.append(
                    f"  {r['model']:<30}  {r['tpr']:>5.3f}  {r['tnr']:>5.3f}"
                    f"  {r['j']:>6.3f}  {n_minus_str}"
                    f"  {r['avg_tps']:>6.1f}  {_vram_str(r['vram_gpu_mb']):>7}  {flags}{marker}"
                )
                md_rows.append([r["model"], f"{r['tpr']:.3f}", f"{r['tnr']:.3f}", f"{r['j']:.3f}",
                                n_minus_str.strip(), f"{r['avg_tps']:.1f}", _vram_str(r["vram_gpu_mb"]).strip(),
                                f"{flags}{marker}".strip()])
        else:
            header = (
                f"  {'model':<30}  {'k/n':>6}  {'rate':>5}  {'CI-95%':<16}"
                f"  {'n-':>3}  {'tok/s':>6}  {'vram_mb':>7}  {'ctx':>6}  flags"
            )
            md_header = ["model", "k/n", "rate", "CI-95%", "n-", "tok/s", "vram_mb", "ctx", "flags"]
            for r in scored:
                n_minus_str = f"{r['n_minus']:>3}" if r["n_minus"] is not None else "  ?"
                ctx_str = f"{r['num_ctx']}" if r["num_ctx"] else "?"
                marker = " <- pick" if (r["model"] == pick_model and r.get("think") == pick_think) else (
                    " (tied)" if r["tied"] else ""
                )
                flags = " ".join(_extra_flags(r, status))
                rows.append(
                    f"  {r['model']:<30}  {r['k_tasks']:>2}/{r['n_tasks']:<3}"
                    f"  {r['rate']:>5.3f}  [{r['ci_lo']:.2f}, {r['ci_hi']:.2f}]"
                    f"  {n_minus_str}  {r['avg_tps']:>6.1f}  {_vram_str(r['vram_gpu_mb']):>7}"
                    f"  {ctx_str:>6}  {flags}{marker}"
                )
                md_rows.append([r["model"], f"{r['k_tasks']}/{r['n_tasks']}", f"{r['rate']:.3f}",
                                f"[{r['ci_lo']:.2f}, {r['ci_hi']:.2f}]", n_minus_str.strip(), f"{r['avg_tps']:.1f}",
                                _vram_str(r["vram_gpu_mb"]).strip(), ctx_str, f"{flags}{marker}".strip()])
        if licence_fn:
            md_header.append("licence")
            for r, md_row in zip(scored, md_rows):
                md_row.append(r["licence"])
        out.table(header, rows, md_header, md_rows)
        if licence_fn:
            for m in dict.fromkeys(r["model"] for r in scored):  # think-off/on rows share one licence line
                out.line(f"  {m:<30}  licence: {licence(m)}", md=[])
        prereg_block = None
        if prereg and role_name == prereg["role"]:
            out.line("")
            prereg_block = preregistered_block(db_path, prereg)
            _prereg_lines(out, prereg_block, licence if licence_fn else None)
        best_fit_block = None
        if role_cfg.get("best_fit"):
            out.line("")
            best_fit_block = best_fit.best_fit_block(db, role_cfg["best_fit"], vram_total, headroom_mb)
            _best_fit_lines(out, best_fit_block, licence if licence_fn else None)
        out.line("")

        v = pick_data["vram_gpu_mb"] if pick_data else None
        t = pick_data["model_total_mb"] if pick_data else None
        ctx = pick_data["num_ctx"] if pick_data else None
        settings = pick_settings(db, role_cfg.get("pick_settings"), pick_model)
        if settings:
            if settings["applied"]:
                v, ctx = settings["vram_gpu_mb"], settings["num_ctx"]
                out.line(f"  Pick settings: num_ctx {ctx}, {v} MB on the GPU (run {settings['run_id']}, "
                         f"{settings['rows']} rows; {settings.get('refs') or 'see registry'}); used in COMBINATION FIT")
            else:
                out.line(f"  [NOTE] {settings['reason']}")
            out.line("")
        role_picks[role_name] = {
            "model": pick_model,
            "think": pick_think,
            "vram_mb": v or t,
            "num_ctx": ctx,
            "family": model_family(pick_model),
            "caveat": caveat,
        }
        output["roles"][role_name] = {
            "status": status,
            "pick": pick_model,
            "pick_think": pick_think,
            "caveat": caveat or None,     # e.g. "unvalidated (...)"; consumers must not treat such a pick as validated
            "ceiling": ceiling,           # best model >= 90% of tasks: the tier cannot separate the models
            "results": [_serialisable(r) for r in scored],
        }
        if prereg_block:
            output["roles"][role_name]["preregistered"] = prereg_block
        if settings:
            output["roles"][role_name]["pick_settings"] = settings
        if best_fit_block:  # second answer; never the pick, never in validated_picks
            output["roles"][role_name]["best_fit"] = best_fit_block
            output["roles"][role_name]["best_fit_pick"] = (
                best_fit_block["report"]["pick"] if best_fit_block["available"] else None)

    for role_name, ex in extras.items():
        output["roles"][role_name].update(ex)

    # ── Combination fit ───────────────────────────────────────────────────────
    out.line(_SEP, md="")
    out.line("COMBINATION FIT", md="## COMBINATION FIT")
    out.item("")

    available_mb = vram_total - headroom_mb

    # Count each unique model only once
    unique_model_vram: dict[str, Optional[int]] = {}
    unique_model_ctx: dict[str, Optional[int]] = {}
    for _rname, pick_info in role_picks.items():
        if pick_info and pick_info["model"]:
            m = pick_info["model"]
            if m not in unique_model_vram:
                unique_model_vram[m] = pick_info.get("vram_mb")
                unique_model_ctx[m] = pick_info.get("num_ctx")
    single = len(unique_model_vram) == 1  # nothing to load together: the dual-residency notes do not apply
    single_stmt = None
    if single:
        (m, v), = unique_model_vram.items()
        roles = ", ".join(r for r, p in role_picks.items() if p and p["model"] == m)
        label = "VRAM unknown" if v is None else ("fits" if v <= available_mb else "EXCEEDS LIMIT")
        single_stmt = f"Single pick ({roles}: {m}, {'?' if v is None else v} MB): {label}. No combination to measure."

    out.item(f"  Hardware:  {gpu_name}, {vram_total} MB")
    out.item(f"  Headroom:  {headroom_mb} MB  ->  {available_mb} MB available")
    if single:
        out.item(f"  {single_stmt}")
    if not single:
        out.item(
            "  ESTIMATE: sums per-model nvidia-smi deltas from separate single-model loads."
        )
        out.item(
            "  Dual residency VALIDATED at num_ctx 8192 and 16384 (fit_check 82b0379, d28e47c)."
        )
        out.item(
            "  32768 NOT validated: Ollama did not keep both models resident in two attempts"
            " (cause unexplained). Larger contexts raise VRAM."
        )
        out.item(
            "  Real combined load may differ (extra CUDA overhead, context-dependent VRAM)."
        )
    out.item("")

    has_no_pick = any(p is None for p in role_picks.values())
    default_total_mb: int = sum(v for v in unique_model_vram.values() if v is not None)
    all_vram_known = all(v is not None for v in unique_model_vram.values()) and bool(unique_model_vram)
    # Over the picks only. null with a reason when there is nothing to judge; fits_reason is null otherwise.
    if not unique_model_vram:
        fits, fits_reason = None, "no picks"
    elif not all_vram_known:
        fits, fits_reason = None, "VRAM data incomplete"
    else:
        fits, fits_reason = default_total_mb <= available_mb, None
    excluded_roles = [r for r, p in role_picks.items() if p is None]

    out.item("  Default combination (shared models counted once):")
    for rname, pick_info in role_picks.items():
        if pick_info:
            v = pick_info.get("vram_mb")
            ctx = pick_info.get("num_ctx")
            vstr = f"{v} MB" if v else "? MB"
            cstr = f", num_ctx {ctx}" if ctx else ""
            cav = f"  {pick_info['caveat']}" if pick_info.get("caveat") else ""
            out.item(f"    {rname:<12}  {pick_info['model']}  ({vstr}{cstr}){cav}")
        else:
            out.item(f"    {rname:<12}  NO PICK")

    out.item("")
    if has_no_pick:
        no_pick_roles = [r for r, p in role_picks.items() if p is None]
        out.item(
            f"  Unique-model VRAM total (excluding {', '.join(no_pick_roles)} NO PICK):"
            f" {default_total_mb} MB"
        )
        if all_vram_known or any(v is not None for v in unique_model_vram.values()):
            fit_label = "fits" if default_total_mb <= available_mb else "EXCEEDS LIMIT"
            out.item(
                f"  Estimated fit without {', '.join(no_pick_roles)}: {fit_label}"
            )
    elif all_vram_known:
        fit_label = "fits" if fits else "EXCEEDS LIMIT"
        out.item(f"  Unique-model VRAM total: {default_total_mb} MB  ->  {fit_label}")
    else:
        out.item("  (VRAM data incomplete -- fit check skipped)")

    # llmfit estimates (section 51): display only, beside the measured figure; never a pick or a fit input.
    estimates = llmfit_wrap.latest_estimates(db, hw["id"] if hw else None)
    llmfit_rows: dict = {}
    if estimates:
        ver = sorted({e["llmfit_version"] for e in estimates.values()})
        out.item("")
        out.item(f"  llmfit estimates (llmfit {', '.join(ver)}; estimates, not measured; never used for a pick):")
        for rname, pick_info in role_picks.items():
            if not pick_info:
                continue
            e = estimates.get((pick_info["model"], pick_info.get("num_ctx")))
            measured = pick_info.get("vram_mb")
            mstr = f"measured {measured} MB" if measured else "measured ?"
            if e is None:
                out.item(f"    {rname:<12}  {pick_info['model']}  no estimate stored  ({mstr})")
                llmfit_rows[rname] = None
                continue
            out.item(f"    {rname:<12}  {pick_info['model']}  est {e['min_vram_mb']}-{e['rec_vram_mb']} MB "
                     f"({e['repo']} {e['quant']}, num_ctx {e['num_ctx']})  {mstr}")
            llmfit_rows[rname] = {k: e[k] for k in ("repo", "quant", "num_ctx", "min_vram_mb", "rec_vram_mb",
                                                     "est_tps", "fit_level", "llmfit_version", "logged_at")}

    if not single:
        out.item(
            "  Note: gemma4:e4b measured ~6900 MB at num_ctx 131072 (default) vs ~4900 MB"
            " at 8192. Larger contexts raise VRAM substantially."
        )
        out.item(
            "  Run fit_check.py (with --go) to measure the two picks loaded together."
        )

    # Diversity check
    coder_pick = role_picks.get("coder")
    critic_pick = role_picks.get("critic")
    if coder_pick and critic_pick:
        if model_family(coder_pick["model"]) == model_family(critic_pick["model"]):
            out.item(
                f"  [DIVERSITY] critic ({critic_pick['model']}) and "
                f"coder ({coder_pick['model']}) share the same model family"
            )

    out.item("")

    output["combination_fit"] = {
        "headroom_mb": headroom_mb,
        "available_mb": available_mb,
        "default_total_mb": default_total_mb if unique_model_vram else None,
        "fits": fits,
        "fits_reason": fits_reason,
        "excluded_roles": excluded_roles,
        "default_picks": {r: ({"model": p["model"], "num_ctx": p.get("num_ctx"), "vram_mb": p.get("vram_mb")}
                              if p else None) for r, p in role_picks.items()},
        "llmfit_estimates": llmfit_rows or None,
        "note": single_stmt or "ESTIMATE: sum of per-model nvidia-smi deltas. Dual residency VALIDATED at num_ctx 8192 and 16384 (fit_check 82b0379, d28e47c). 32768 NOT validated: Ollama did not keep both models resident in two attempts (cause unexplained).",
    }

    return out, output, exit_code


def _serialisable(r: dict) -> dict:
    """Convert frozenset fields to lists for JSON."""
    out = dict(r)
    if "task_pass_set" in out:
        out["task_pass_set"] = sorted(out["task_pass_set"])
    return out


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Print per-role model picks from the declared evaluation registry."
    )
    parser.add_argument("--format", choices=["text", "md", "json"], default="text", help="Output format (default text)")
    parser.add_argument("--json", dest="format", action="store_const", const="json", help="Same as --format json")
    parser.add_argument("--out", type=Path, help="Write the report to FILE (UTF-8, LF) and print only its path")
    parser.add_argument(
        "--headroom", type=int, default=DEFAULT_HEADROOM_MB,
        help=f"VRAM headroom in MB (default {DEFAULT_HEADROOM_MB})"
    )
    parser.add_argument("--db", type=Path, help="Path to a scores database (default: runs/results.db, or the shipped "
                                                "runs/scores.sql in a copy without it)")
    args = parser.parse_args()

    if not REGISTRY_PATH.exists():
        sys.exit(f"ERROR: registry not found at {REGISTRY_PATH.resolve()}")
    args.db = args.db or scores_db()
    if not args.db.exists():
        sys.exit(f"ERROR: {args.db} not found")

    out, output, exit_code = _build(REGISTRY_PATH, args.db, args.headroom, licence_fn=fetch_licence, prereg=PREREG)
    lines = out.text

    if args.out:
        body = {"json": lambda: json.dumps(output, indent=2, default=str), "md": out.markdown,
                "text": lambda: "\n".join(lines)}[args.format]()
        args.out.write_bytes((body + "\n").encode("utf-8"))
        print(args.out)
    elif args.format == "md":
        text = out.markdown()
        try:
            print(text)
        except UnicodeEncodeError:
            sys.stdout.buffer.write(text.encode("utf-8") + b"\n")
    elif args.format == "json":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except AttributeError:
            pass
        print(json.dumps(output, indent=2, default=str))
    else:
        text = "\n".join(lines)
        try:
            print(text)
        except UnicodeEncodeError:
            sys.stdout.buffer.write(text.encode("utf-8"))
            sys.stdout.buffer.write(b"\n")

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
