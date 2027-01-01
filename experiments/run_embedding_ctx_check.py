"""Context-size check for the embedding pick (pre-registration: NOTES_PIPELINE_HARNESS.md section 48). Needs --go.

Question: does qwen3-embedding:4b at num_ctx 1024 give the same results as the scored run (section 47, which used
Ollama's default context) while using little enough GPU memory to sit next to the coder pick?

What it does: the same guards as run_embedding_v1 (clean tree, role/corpus/queries pins, validation, digest), then
run_embedding_v1.run_model for qwen3-embedding:4b only, with options {"num_ctx": NUM_CTX}: every other model
unloaded, all 563 chunks and 41 queries, determinism re-check, 100% GPU check, truncate false (a chunk that does not
fit 1024 tokens is an Ollama error, so the run stops: KEEP). Rows go to results.db under run_id ctx1024_<stamp>_<role
hash>, role_id embedding_v1, num_ctx 1024. They are not in registry.yaml, so they change no pick.

Decision (fixed before the run):
- ADOPT num_ctx 1024 for the embedding pick if all three hold:
  (a) no ERROR;
  (b) the set of passed queries equals the scored run's for this model (BASELINE_RUN), query by query;
  (c) GPU delta (nvidia-smi after load minus before, as the scored run measured it) <= BUDGET_MB = 16380 - 1500
      headroom - 6607 (the coder pick's GPU delta) = 8273 MB, so both picks fit the recommender's budget together.
- Otherwise KEEP the default context. Information only, not part of the decision: how many queries keep the same
  top 5 and the same top 1, and /api/ps size before and after.
Run from the project root: python3 experiments/run_embedding_ctx_check.py --go
"""
import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import hardware  # noqa: E402
import run_embedding_v1 as rn  # noqa: E402
import store  # noqa: E402

MODEL = "qwen3-embedding:4b"
NUM_CTX = 1024
BASELINE_RUN = "20261203T232117Z_55438ebc"
BUDGET_MB = 16380 - 1500 - 6607  # 8273


def baseline(db: sqlite3.Connection) -> dict[str, dict]:
    """{query id: {"passed", "top"}} for MODEL in BASELINE_RUN."""
    rows = db.execute("SELECT task_id, passed, check_detail, vram_gpu_mb, model_total_mb FROM run_logs "
                      "WHERE run_id = ? AND model = ? AND is_stub = 0", (BASELINE_RUN, MODEL)).fetchall()
    return {r[0]: {"passed": bool(r[1]), "top": json.loads(r[2])["top"], "gpu_delta_mb": r[3], "size_mb": r[4]}
            for r in rows}


def decide(base: dict[str, dict], res: dict, k: int) -> dict:
    """The section 48 rule on a finished run_model result (no ERROR reached here)."""
    per = res["scored"]["per_query"]
    if set(per) != set(base):
        raise rn.RunError(f"query ids differ from the baseline ({len(per)} vs {len(base)})")
    new_pass = {q for q, p in per.items() if p["hit"]}
    old_pass = {q for q, b in base.items() if b["passed"]}
    same_top = sum(res["rankings"][q][:k] == base[q]["top"] for q in per)
    same_top1 = sum(res["rankings"][q][:1] == base[q]["top"][:1] for q in per)
    delta = res["gpu_delta_mb"]
    cond = {"same_passes": new_pass == old_pass, "fits_budget": delta is not None and delta <= BUDGET_MB}
    old_delta = next(iter(base.values()))["gpu_delta_mb"]
    old_size = next(iter(base.values()))["size_mb"]
    return {"conditions": cond, "adopt": all(cond.values()),
            "passes": (len(new_pass), len(old_pass)), "gained": sorted(new_pass - old_pass),
            "lost": sorted(old_pass - new_pass), "same_top5": same_top, "same_top1": same_top1, "n": len(per),
            "gpu_delta_mb": (delta, old_delta), "size_mb": (res["size_mb"], old_size), "budget_mb": BUDGET_MB,
            "decision": (f"ADOPT num_ctx {NUM_CTX} for {MODEL}" if all(cond.values())
                         else f"KEEP the default context for {MODEL}")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", help="required: this script calls Ollama")
    ap.add_argument("--db", type=Path, default=store.DB_PATH)
    args = ap.parse_args(argv)
    if not args.go:
        print("Refusing: this script calls Ollama. Add --go (AGENTS.md rule 11).")
        return 1
    if rn.git("status", "--porcelain"):
        print("Refusing: the git tree is not clean (AGENTS.md rule 12). Commit first.")
        return 1
    commit = rn.git("rev-parse", "--short", "HEAD")
    role = yaml.safe_load(rn.ROLE.read_text(encoding="utf-8"))
    role_hash, k = rn.sha16(rn.ROLE), role["scoring"]["k"]
    db = store.open_db(args.db)
    base = baseline(db)
    if len(base) != 41:
        print(f"Refusing: baseline run {BASELINE_RUN} has {len(base)} rows for {MODEL}, need 41.")
        return 1
    try:
        corpus, queries = rn.check_pins(role)
        have = rn.digests()
        rn.check_digests({"models": {MODEL: role["models"][MODEL]}}, have)
    except (rn.RunError, OSError) as e:
        print(f"Refusing before any embedding: {e}")
        return 1
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"ctx{NUM_CTX}_{stamp}_{role_hash[:8]}"
    profile = hardware.collect()
    hw_id = store.save_hw(db, profile)
    store.save_run_start(db, run_id, commit)
    print(f"run {run_id}  commit {commit}  {hardware.summarize(profile)}  {MODEL} at num_ctx {NUM_CTX}")
    log = {"run_id": run_id, "commit": commit, "model": MODEL, "num_ctx": NUM_CTX, "baseline": BASELINE_RUN}
    try:
        res = rn.run_model(MODEL, role["models"][MODEL], corpus, queries, k, options={"num_ctx": NUM_CTX})
        rep = decide(base, res, k)
    except (rn.RunError, OSError) as e:
        store.save_error(db, run_id, MODEL, "*", 0, str(e))
        print(f"ERROR  {e}\nDECISION: KEEP the default context for {MODEL} (an ERROR, condition a)")
        log["error"] = str(e)
        rep = None
    if rep:
        rn.save_rows(db, hw_id, run_id, MODEL, have[MODEL], role_hash, commit,
                     (profile.get("gpu") or {}).get("driver"), queries, k, res, num_ctx=NUM_CTX)
        log.update(report=rep, wall_s=res["wall_s"], drift=res["drift"])
        print(f"  passes {rep['passes'][0]}/{rep['n']} (scored run {rep['passes'][1]}); "
              f"gained {rep['gained'] or 'none'}, lost {rep['lost'] or 'none'}")
        print(f"  GPU delta {rep['gpu_delta_mb'][0]} MB (scored run {rep['gpu_delta_mb'][1]}; budget {BUDGET_MB}); "
              f"/api/ps size {rep['size_mb'][0]} MB (scored run {rep['size_mb'][1]})")
        print(f"  information: same top 5 on {rep['same_top5']}/{rep['n']}, same top 1 on {rep['same_top1']}/{rep['n']}; "
              f"{res['wall_s']} s")
        print(f"  conditions {rep['conditions']}")
        print(f"DECISION: {rep['decision']}")
    rn.unload_all()
    rn.LOG_DIR.mkdir(exist_ok=True)
    path = rn.LOG_DIR / f"embedding_{run_id}.json"
    path.write_text(json.dumps(log, indent=2), encoding="utf-8")
    print(f"log {path}")
    return 0 if rep else 1


if __name__ == "__main__":
    sys.exit(main())
