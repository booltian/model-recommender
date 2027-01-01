"""The embedding_v1 run (pre-registration: NOTES_PIPELINE_HARNESS.md section 46). Calls Ollama: needs --go.

For each model of roles/embedding_v1.yaml, in role order:
  1. unload every loaded Ollama model, read the GPU baseline (nvidia-smi);
  2. embed the 563 corpus chunks (batches of BATCH, the model's document template) and the 41 queries (its query
     template) through /api/embed with truncate false, so an input over the model's context is an Ollama error,
     never a silent cut;
  3. determinism: embed the first query batch again; any of its first DET_N vectors differing by more than DET_TOL
     in any value is an ERROR (so one run per query is enough);
  4. memory: /api/ps size_vram == size (exact bytes), or ERROR (partial GPU load);
  5. rank all chunks per query by cosine (embed_check), one row per query to results.db: passed = a relevant chunk
     in the top k, check_detail = {"rank", "top": top-k ids}, wall_s = the model's total embedding seconds.
Any Ollama or check error writes an ERROR row (store.save_error) and stops the run; the analyzer refuses such a run.
Guards before any call: --go; clean git tree (rule 12); corpus, queries and role pins; validate() ok; every model's
/api/tags digest equals the role's pin.

--smoke --scratch-db PATH: same guards and per-model checks, but embeds only the SMOKE_CHUNKS longest chunks
(the context-limit risk) and 2 queries, into the scratch DB (runs/results.db refused); PASS = every model embedded
them with no error, full GPU and deterministic. Not scored.

Run from the project root: python3 experiments/run_embedding_v1.py --go [--smoke --scratch-db PATH]
Then: python3 experiments/analyze_embedding_v1.py RUN_ID
"""
import argparse
import hashlib
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import embed_check  # noqa: E402
import hardware  # noqa: E402
import runner  # noqa: E402
import store  # noqa: E402

ROLE = ROOT / "roles" / "embedding_v1.yaml"
OLLAMA = hardware.OLLAMA  # 127.0.0.1, not localhost (2 s ::1 fallback)
ROLE_ID = "embedding_v1"
BATCH = 16
DET_N = 5
DET_TOL = 1e-5
TIMEOUT_S = 300
SMOKE_CHUNKS = 20
LOG_DIR = ROOT.parent / "logs"  # C:\Claude\logs


class RunError(Exception):
    """Stops the run; recorded as an ERROR row."""


# ── Ollama ────────────────────────────────────────────────────────────────────

def _post(path: str, body: dict, timeout: float = TIMEOUT_S) -> dict:
    req = urllib.request.Request(OLLAMA + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _get(path: str, timeout: float = 10) -> dict:
    with urllib.request.urlopen(OLLAMA + path, timeout=timeout) as r:
        return json.load(r)


def digests() -> dict[str, str]:
    return {m["name"]: m["digest"][:12] for m in _get("/api/tags")["models"]}


def loaded() -> dict[str, tuple[int, int]]:
    """/api/ps as {name: (size_vram, size)} in bytes."""
    return {m["name"]: (m.get("size_vram", 0), m.get("size", 0)) for m in _get("/api/ps").get("models", [])}


def unload_all() -> None:
    """Unload every Ollama model and wait until its GPU memory is free, so a baseline read next is a true one.

    Never through /api/embed: without the model's num_ctx it reloads the model at Ollama's default context first."""
    for name in loaded():
        runner.unload_model(name)
    deadline = time.monotonic() + 30
    while loaded() and time.monotonic() < deadline:
        time.sleep(0.5)
    if loaded():
        raise RunError(f"models still loaded after unload: {sorted(loaded())}")
    runner.wait_for_unload()  # /api/ps is empty before the memory is


def gpu_used_mb() -> Optional[int]:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10)
        return int(out.stdout.strip().splitlines()[0]) if out.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None


def embed(model: str, inputs: list[str], options: Optional[dict] = None) -> tuple[list[list[float]], dict]:
    """Embeddings in input order, plus the response's timing fields. Ollama errors become RunError.

    options (e.g. {"num_ctx": 1024}) is sent as Ollama's request options; None sends none (the scored run of
    section 46 used none, so each model ran at its default context)."""
    vecs, meta = [], {"load_ms": 0.0, "prompt_eval_count": 0}
    for i in range(0, len(inputs), BATCH):
        part = inputs[i:i + BATCH]
        try:
            body = {"model": model, "input": part, "truncate": False, "keep_alive": "10m"}
            if options:
                body["options"] = options
            r = _post("/api/embed", body)
        except urllib.error.HTTPError as e:
            raise RunError(f"{model}: /api/embed HTTP {e.code}: {e.read()[:300]!r}") from e
        except (urllib.error.URLError, OSError) as e:
            raise RunError(f"{model}: /api/embed failed: {e}") from e
        got = r.get("embeddings") or []
        if len(got) != len(part):
            raise RunError(f"{model}: {len(got)} embeddings for {len(part)} inputs")
        vecs += got
        meta["load_ms"] += (r.get("load_duration") or 0) / 1e6
        meta["prompt_eval_count"] += r.get("prompt_eval_count") or 0
    return vecs, meta


# ── Guards ────────────────────────────────────────────────────────────────────

def sha16(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def git(*args: str) -> str:
    return subprocess.run(["git", "-c", "core.optionalLocks=false", *args], capture_output=True, text=True,
                          cwd=ROOT).stdout.strip()


def check_pins(role: dict) -> tuple[list[dict], list[dict]]:
    """Corpus, queries and validation; returns (corpus, queries) or raises RunError."""
    corpus_path, queries_path = ROOT / role["corpus"]["path"], ROOT / role["queries"]["path"]
    for path, pin in ((corpus_path, role["corpus"]["sha256"]), (queries_path, role["queries"]["sha256"])):
        if not pin or sha16(path) != pin:
            raise RunError(f"{path.name}: sha256 {sha16(path)} differs from the role's pin {pin}")
    corpus, queries = embed_check.load_corpus(corpus_path), embed_check.load_queries(queries_path)
    rep = embed_check.validate(corpus, queries, role["scoring"]["k"], role["validation"]["max_bm25_hit_rate"])
    if not rep["ok"]:
        raise RunError(f"validation failed: {rep.get('problems') or rep.get('checks')}")
    if rep["bm25"]["hits"] + 1 != role["scoring"]["floor_hits"]:
        raise RunError(f"floor_hits {role['scoring']['floor_hits']} != BM25 hits + 1 ({rep['bm25']['hits'] + 1})")
    return corpus, queries


def check_digests(role: dict, have: dict[str, str]) -> None:
    bad = {m: (f.get("digest"), have.get(m)) for m, f in role["models"].items() if have.get(m) != f.get("digest")}
    if bad:
        raise RunError(f"model digests differ from the role (pinned, found): {bad}")


# ── One model ─────────────────────────────────────────────────────────────────

def run_model(model: str, fmt: dict, corpus: list[dict], queries: list[dict], k: int,
              options: Optional[dict] = None) -> dict:
    """Embed, check and rank for one model; returns the rows to save and the measurements. options: see embed()."""
    unload_all()
    base = gpu_used_mb()
    t0 = time.monotonic()
    docs = [embed_check.format_input(fmt, "document", c["text"]) for c in corpus]
    qs = [embed_check.format_input(fmt, "query", q["query"]) for q in queries]
    dvec, dmeta = embed(model, docs, options)
    qvec, qmeta = embed(model, qs, options)
    wall = time.monotonic() - t0
    again, _ = embed(model, qs[:BATCH], options)  # the same first batch as above, so batch makeup cannot differ
    drift = max(abs(a - b) for v1, v2 in zip(qvec[:DET_N], again[:DET_N]) for a, b in zip(v1, v2))
    if drift > DET_TOL:
        raise RunError(f"{model}: embeddings not deterministic (max difference {drift:.2e} > {DET_TOL})")
    ps = loaded().get(model)
    if not ps or ps[0] != ps[1]:
        raise RunError(f"{model}: not fully on the GPU (/api/ps size_vram, size = {ps})")
    used = gpu_used_mb()
    doc_vecs = {c["id"]: embed_check.normalise(v) for c, v in zip(corpus, dvec)}
    rankings = {q["id"]: embed_check.rank_by_cosine(v, doc_vecs) for q, v in zip(queries, qvec)}
    scored = embed_check.score(rankings, queries, k)
    return {"rankings": rankings, "scored": scored, "wall_s": round(wall, 2), "drift": drift,
            "load_ms": dmeta["load_ms"] + qmeta["load_ms"], "tokens": dmeta["prompt_eval_count"] + qmeta["prompt_eval_count"],
            "size_vram_mb": ps[0] // 2**20, "size_mb": ps[1] // 2**20,
            "gpu_delta_mb": (used - base) if used is not None and base is not None else None, "dim": len(qvec[0])}


def save_rows(db, hw_id: int, run_id: str, model: str, digest: str, role_hash: str, commit: str, driver,
              queries: list[dict], k: int, res: dict, num_ctx: Optional[int] = None) -> None:
    for q in queries:
        p = res["scored"]["per_query"][q["id"]]
        top = res["rankings"][q["id"]][:k]
        store.save_run(db, hw_id, role_id=ROLE_ID, role_file_hash=role_hash, model=model, model_digest=digest,
                       task_id=q["id"], run=0, passed=p["hit"], failure_type="pass" if p["hit"] else "miss",
                       check_detail=json.dumps({"rank": p["rank"], "top": top}), tps=0.0, load_ms=res["load_ms"],
                       timed_out=False, vram_used_mb=res["size_vram_mb"], temperature=None, think=None,
                       runner_commit=commit, driver_version=driver, output=json.dumps(top), num_ctx=num_ctx,
                       tier=ROLE_ID, run_id=run_id, model_total_mb=res["size_mb"], vram_gpu_mb=res["gpu_delta_mb"],
                       extractor=f"embed_check@{commit}", wall_s=res["wall_s"])
    db.commit()


# ── Main ──────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", help="required: this script calls Ollama")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--scratch-db", type=Path)
    ap.add_argument("--db", type=Path, default=store.DB_PATH)
    args = ap.parse_args(argv)
    if not args.go:
        print("Refusing: this script calls Ollama. Add --go (AGENTS.md rule 11).")
        return 1
    if args.smoke and (not args.scratch_db or args.scratch_db.resolve() == Path(store.DB_PATH).resolve()):
        print("Refusing: --smoke needs --scratch-db PATH, and never runs/results.db.")
        return 1
    if git("status", "--porcelain"):
        print("Refusing: the git tree is not clean (AGENTS.md rule 12). Commit first.")
        return 1
    commit = git("rev-parse", "--short", "HEAD")
    role = yaml.safe_load(ROLE.read_text(encoding="utf-8"))
    role_hash, k = sha16(ROLE), role["scoring"]["k"]
    try:
        corpus, queries = check_pins(role)
        have = digests()
        check_digests(role, have)
    except (RunError, OSError) as e:
        print(f"Refusing before any embedding: {e}")
        return 1
    if args.smoke:
        longest = sorted(corpus, key=lambda c: (-len(c["text"]), c["id"]))[:SMOKE_CHUNKS]
        corpus, queries = longest, [dict(q, relevant=[longest[0]["id"]]) for q in queries[:2]]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{'smoke_' if args.smoke else ''}{stamp}_{role_hash[:8]}"
    db = store.open_db(args.scratch_db if args.smoke else args.db)
    profile = hardware.collect()
    hw_id = store.save_hw(db, profile)
    driver = (profile.get("gpu") or {}).get("driver")
    store.save_run_start(db, run_id, commit)
    print(f"run {run_id}  commit {commit}  {hardware.summarize(profile)}  {len(corpus)} chunks, {len(queries)} queries")
    log = {"run_id": run_id, "commit": commit, "role_hash": role_hash, "smoke": args.smoke, "models": {}}
    status = 0
    for model, fmt in role["models"].items():
        try:
            res = run_model(model, fmt, corpus, queries, k)
        except (RunError, OSError) as e:
            store.save_error(db, run_id, model, "*", 0, str(e))
            print(f"ERROR  {model}: {e}\nRun stopped; the analyzer refuses this run.")
            log["error"] = {"model": model, "message": str(e)}
            status = 1
            break
        save_rows(db, hw_id, run_id, model, have[model], role_hash, commit, driver, queries, k, res)
        s = res["scored"]
        log["models"][model] = {key: v for key, v in res.items() if key not in ("rankings", "scored")} | \
            {"hits": s["hits"], "mrr": s["mrr"]}
        print(f"  {model:<32} hit@{k} {s['hits']:>2}/{s['n']}  MRR {s['mrr']:.3f}  {res['wall_s']:>6.1f} s  "
              f"{res['size_mb']} MB  dim {res['dim']}  drift {res['drift']:.1e}")
    unload_all()
    LOG_DIR.mkdir(exist_ok=True)
    log_path = LOG_DIR / f"embedding_v1_{run_id}.json"
    log_path.write_text(json.dumps(log, indent=2), encoding="utf-8")
    print(f"log {log_path}")
    if args.smoke:
        print("SMOKE PASS" if status == 0 else "SMOKE FAIL")
    elif status == 0:
        print(f"next: python3 experiments/analyze_embedding_v1.py {run_id}")
    return status


if __name__ == "__main__":
    sys.exit(main())
