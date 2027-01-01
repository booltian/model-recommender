#!/usr/bin/env python3
"""llmfit_wrap.py -- optional llmfit estimates next to the measured picks (NOTES_PIPELINE_HARNESS.md section 51).

llmfit (https://github.com/AlexsJones/llmfit, MIT, installed with `scoop install llmfit`) is an external command,
never a library or a requirement. Everything here returns None when it is missing or fails, so the recommender
works without it. Its numbers are estimates: they are shown beside the measured VRAM and never pick a model.

Only `llmfit plan <repo> --context N --quant Q --json` is used: the memory estimate for one exact model at the
pick's context and the quant Ollama reports. `llmfit recommend` is not used (its list was community fine-tunes,
mostly for vLLM); `llmfit bench` is never called (it runs models).

Usage:
    python3 llmfit_wrap.py snapshot [--db PATH]   # store estimates for the current picks (no model calls)
    python3 llmfit_wrap.py show [--db PATH]       # print what is stored

Units: llmfit reports GiB (it reports the 16380 MiB card as 16.0), so MB here = GiB x 1024, the same MiB as the
nvidia-smi figures in run_logs.
"""
import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import yaml

ROOT = Path(__file__).resolve().parent
NAMES_PATH = ROOT / "llmfit_names.yaml"
DB_PATH = ROOT / "runs" / "results.db"
OLLAMA = "http://127.0.0.1:11434"  # not localhost (hardware.py)
TIMEOUT_S = 60

Runner = Callable[[list], Optional[str]]  # argv after "llmfit" -> stdout, or None on any failure

SCHEMA = """
CREATE TABLE IF NOT EXISTS llmfit_estimates (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    logged_at       TEXT NOT NULL,
    hw_profile_id   INTEGER,
    llmfit_version  TEXT NOT NULL,
    role            TEXT,
    model           TEXT NOT NULL,
    repo            TEXT NOT NULL,
    quant           TEXT NOT NULL,
    num_ctx         INTEGER NOT NULL,
    min_vram_mb     INTEGER,
    rec_vram_mb     INTEGER,
    est_tps         REAL,
    fit_level       TEXT,
    raw_json        TEXT NOT NULL
);
"""


def load_names(path: Path = NAMES_PATH) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return dict(data.get("names") or {})


def gib_to_mb(gb) -> Optional[int]:
    return None if gb is None else int(round(float(gb) * 1024))


def default_runner(argv: list) -> Optional[str]:
    exe = shutil.which("llmfit")
    if not exe:
        return None
    try:
        p = subprocess.run([exe] + argv, capture_output=True, text=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout if p.returncode == 0 else None


def version(run: Runner = default_runner) -> Optional[str]:
    out = run(["--version"])
    if not out:
        return None
    parts = out.strip().split()
    return parts[-1] if parts else None


def ollama_quant(tag: str, timeout: float = 10.0) -> Optional[str]:
    """Quantization Ollama reports for a tag (/api/show metadata; loads nothing)."""
    req = urllib.request.Request(OLLAMA + "/api/show", data=json.dumps({"model": tag}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return (json.loads(r.read()).get("details") or {}).get("quantization_level") or None
    except Exception:
        return None


def parse_plan(text: str) -> Optional[dict]:
    """The fields kept from `llmfit plan --json`; None if the output is not a plan."""
    try:
        d = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(d, dict) or "error" in d or "minimum" not in d:
        return None
    gpu = next((p for p in d.get("run_paths") or [] if p.get("path") == "gpu"), {})
    rec = (gpu.get("recommended") or d.get("recommended") or {}).get("vram_gb")
    return {
        "repo": d.get("model_name"),
        "quant": d.get("quantization"),
        "num_ctx": d.get("context"),
        "min_vram_mb": gib_to_mb((gpu.get("minimum") or d.get("minimum") or {}).get("vram_gb")),
        "rec_vram_mb": gib_to_mb(rec),
        "est_tps": gpu.get("estimated_tps"),
        "fit_level": gpu.get("fit_level"),
    }


def estimate(model: str, num_ctx: int, quant: Optional[str], names: dict,
             run: Runner = default_runner) -> Optional[dict]:
    """llmfit's plan for one Ollama tag at num_ctx; None when unmapped, no quant, or llmfit missing/failing."""
    repo = names.get(model)
    if not repo or not quant or not num_ctx:
        return None
    out = run(["plan", repo, "--context", str(int(num_ctx)), "--quant", quant, "--json"])
    plan = parse_plan(out) if out else None
    if plan is None:
        return None
    plan["raw_json"] = out
    return plan


def picks_from_report(report: dict) -> list:
    """(role, model, num_ctx) for every role with a pick, from recommend.build_report's JSON."""
    picks = (report.get("combination_fit") or {}).get("default_picks") or {}
    return [(role, p["model"], p.get("num_ctx")) for role, p in picks.items() if p and p.get("model")]


def snapshot(db: sqlite3.Connection, picks: list, names: dict, run: Runner = default_runner,
             quant_fn: Callable[[str], Optional[str]] = ollama_quant) -> dict:
    """Store one row per mapped pick; returns {"version", "stored", "skipped": [(model, reason)]}."""
    ver = version(run)
    if ver is None:
        return {"version": None, "stored": 0, "skipped": [(m, "llmfit not installed or failing") for _, m, _ in picks]}
    db.executescript(SCHEMA)
    hw = db.execute("SELECT id FROM hardware_profiles ORDER BY id DESC LIMIT 1").fetchone()
    hw_id = hw[0] if hw else None
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    stored, skipped = 0, []
    for role, model, ctx in picks:
        if model not in names:
            skipped.append((model, "no llmfit name in llmfit_names.yaml"))
            continue
        if not ctx:
            skipped.append((model, "num_ctx unknown"))
            continue
        quant = quant_fn(model)
        if not quant:
            skipped.append((model, "Ollama did not report a quantization"))
            continue
        est = estimate(model, ctx, quant, names, run)
        if est is None:
            skipped.append((model, "llmfit plan failed"))
            continue
        db.execute(
            "INSERT INTO llmfit_estimates (logged_at, hw_profile_id, llmfit_version, role, model, repo, quant, "
            "num_ctx, min_vram_mb, rec_vram_mb, est_tps, fit_level, raw_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (now, hw_id, ver, role, model, est["repo"] or names[model], quant, int(ctx), est["min_vram_mb"],
             est["rec_vram_mb"], est["est_tps"], est["fit_level"], est["raw_json"]))
        stored += 1
    db.commit()
    return {"version": ver, "stored": stored, "skipped": skipped}


def latest_estimates(db: sqlite3.Connection, hw_id: Optional[int] = None) -> dict:
    """(model, num_ctx) -> newest stored row as a dict, for hw_id (any profile when None). {} when none."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='llmfit_estimates'").fetchone():
        return {}
    q = ("SELECT model, num_ctx, repo, quant, min_vram_mb, rec_vram_mb, est_tps, fit_level, llmfit_version, "
         "logged_at FROM llmfit_estimates")
    args: tuple = ()
    if hw_id is not None:
        q += " WHERE hw_profile_id = ?"
        args = (hw_id,)
    out: dict = {}
    for r in db.execute(q + " ORDER BY id", args).fetchall():
        keys = ("model", "num_ctx", "repo", "quant", "min_vram_mb", "rec_vram_mb", "est_tps", "fit_level",
                "llmfit_version", "logged_at")
        row = dict(zip(keys, tuple(r)))
        out[(row["model"], row["num_ctx"])] = row  # later rows win
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["snapshot", "show"])
    ap.add_argument("--db", type=Path, default=DB_PATH)
    a = ap.parse_args()
    if a.command == "snapshot":
        from recommend import REGISTRY_PATH, build_report
        _, report, _ = build_report(REGISTRY_PATH, a.db)
        db = sqlite3.connect(str(a.db))
        try:
            res = snapshot(db, picks_from_report(report), load_names())
        finally:
            db.close()
        print(f"llmfit {res['version'] or 'not found'}: {res['stored']} estimate(s) stored")
        for m, why in res["skipped"]:
            print(f"  skipped {m}: {why}")
        sys.exit(0 if res["version"] else 1)
    db = sqlite3.connect(str(a.db))
    try:
        rows = latest_estimates(db)
    finally:
        db.close()
    if not rows:
        print("no llmfit estimates stored")
    for (m, ctx), r in sorted(rows.items()):
        print(f"{m:<26} num_ctx {ctx:<6} {r['repo']} {r['quant']}  est {r['min_vram_mb']}-{r['rec_vram_mb']} MB  "
              f"llmfit {r['llmfit_version']} ({r['logged_at']})")


if __name__ == "__main__":
    main()
