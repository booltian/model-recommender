"""The ocr_v1 run (pre-registration: NOTES_PIPELINE_HARNESS.md section 50). Calls Ollama: needs --go.

For each model of roles/ocr_v1.yaml, in role order: unload every Ollama model; for each of the 45 items send one
/api/chat request (the model's prompt and the item's PNG, base64; the role's options; think false only where the
role says so); score the answer with ocr_check (word F1 >= pass_f1); then ask the first determinism_items items
again and count identical answers (information only). After the first call the model must be fully on the GPU
(/api/ps size_vram == size), else ERROR. A read timeout, and Ollama's "token repeat limit reached" abort (amendment
50.B: the model looped), are FAIL rows with an empty answer; any other Ollama HTTP error,
a refused connection or a wrong digest is an ERROR that stops the run (the analyzer refuses such a run).
Rows: one per (model, item) in results.db, role_id ocr_v1, passed, check_detail = F1, precision, recall,
done_reason; output = the answer; tps from eval_count / eval_duration; wall_s per call.
Guards before any call: --go; clean git tree; the two item files and every image match their pins; digests.

--smoke --scratch-db PATH: the same per-model checks on 2 items (s01 and the largest image, r10) into a scratch DB
only (runs/results.db refused). PASS = every model answered both with no ERROR and was fully on the GPU.
Run from the project root: python3 experiments/run_ocr_v1.py --go [--smoke --scratch-db PATH]
"""
import argparse
import base64
import json
import socket
import sys
import time
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import hardware  # noqa: E402
import ocr_check  # noqa: E402
import run_embedding_v1 as rn  # noqa: E402  (git, sha16, _post, digests, loaded, unload_all, gpu_used_mb, RunError)
import store  # noqa: E402

ROLE = ROOT / "roles" / "ocr_v1.yaml"
ROLE_ID = "ocr_v1"
SMOKE_ITEMS = ("s01", "r10")
REPEAT_ABORT = b"token repeat limit reached"  # Ollama's abort when a model repeats itself (amendment 50.B)


def load_items(role: dict) -> list[dict]:
    """All items in role order, each image checked against its pin; RunError on any mismatch."""
    items = []
    for spec in role["items"]:
        path = ROOT / spec["path"]
        if not spec.get("sha256") or rn.sha16(path) != spec["sha256"]:
            raise rn.RunError(f"{spec['path']}: sha256 {rn.sha16(path)} differs from the role's pin {spec.get('sha256')}")
        for it in yaml.safe_load(path.read_text(encoding="utf-8"))["items"]:
            img = ROOT / it["file"] if it.get("file") else None  # a role pack may have text-only items
            if img and rn.sha16(img) != it["sha256"]:
                raise rn.RunError(f"{it['id']}: image sha256 {rn.sha16(img)} differs from its pin {it['sha256']}")
            items.append(it)
    ids = [i["id"] for i in items]
    if len(set(ids)) != len(ids):
        raise rn.RunError("duplicate item ids")
    return items


def ask(model: str, fmt: dict, image_b64: Optional[str], options: dict, timeout: float) -> dict:
    """One /api/chat call: {answer, done_reason, eval_count, tps, wall_s, timed_out}. HTTP errors are RunError."""
    message = {"role": "user", "content": fmt["prompt"], **({"images": [image_b64]} if image_b64 else {})}
    body = {"model": model, "stream": False, "options": options, "keep_alive": "10m", "messages": [message]}
    if "think" in fmt:
        body["think"] = fmt["think"]
    t0 = time.monotonic()
    try:
        r = rn._post("/api/chat", body, timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = e.read()[:300]
        if REPEAT_ABORT in detail:  # 50.B: the model looped and Ollama cut it off: a FAIL for this item, not an ERROR
            return {"answer": "", "done_reason": "repeat_limit", "eval_count": 0, "tps": 0.0,
                    "wall_s": round(time.monotonic() - t0, 2), "timed_out": False}
        raise rn.RunError(f"{model}: /api/chat HTTP {e.code}: {detail!r}") from e
    except (socket.timeout, TimeoutError):
        return {"answer": "", "done_reason": "timeout", "eval_count": 0, "tps": 0.0,
                "wall_s": round(time.monotonic() - t0, 2), "timed_out": True}
    except (urllib.error.URLError, OSError) as e:
        raise rn.RunError(f"{model}: /api/chat failed: {e}") from e
    msg = r.get("message") or {}
    ec, ed = r.get("eval_count") or 0, r.get("eval_duration") or 0
    return {"answer": msg.get("content") or "", "thinking_chars": len(msg.get("thinking") or ""),
            "done_reason": r.get("done_reason"), "eval_count": ec, "tps": round(ec / (ed / 1e9), 1) if ed else 0.0,
            "wall_s": round(time.monotonic() - t0, 2), "timed_out": False}


def run_model(model: str, fmt: dict, items: list[dict], role: dict, images: dict[str, str]) -> dict:
    rt = role["runtime"]
    rn.unload_all()
    base = rn.gpu_used_mb()
    results, ps, used = {}, None, None
    for n, it in enumerate(items):
        res = ask(model, fmt, images[it["id"]], rt["options"], rt["timeout_s"])
        if res.get("thinking_chars"):
            raise rn.RunError(f"{model}: thinking text returned although the role does not ask for it ({it['id']})")
        ok, s = ocr_check.passes(it["text"], res["answer"], role["scoring"]["pass_f1"])
        results[it["id"]] = {**res, "passed": ok, "score": s}
        if n == 0:
            ps = rn.loaded().get(model)
            used = rn.gpu_used_mb()
            if not ps or ps[0] != ps[1]:
                raise rn.RunError(f"{model}: not fully on the GPU (/api/ps size_vram, size = {ps})")
    same = 0
    for it in items[:rt["determinism_items"]]:
        again = ask(model, fmt, images[it["id"]], rt["options"], rt["timeout_s"])
        same += again["answer"] == results[it["id"]]["answer"]
    return {"results": results, "same_answers": same, "size_vram_mb": ps[0] // 2**20, "size_mb": ps[1] // 2**20,
            "gpu_delta_mb": (used - base) if used is not None and base is not None else None,
            "passes": sum(r["passed"] for r in results.values())}


def save_rows(db, hw_id, run_id, model, digest, role_hash, commit, driver, role, res) -> None:
    opts = role["runtime"]["options"]
    for item_id, r in res["results"].items():
        failure = "pass" if r["passed"] else ("timeout" if r["timed_out"] else
                                              "length" if r["done_reason"] == "length" else
                                              "repeat" if r["done_reason"] == "repeat_limit" else "miss")
        detail = {**r["score"], "done_reason": r["done_reason"], "eval_count": r["eval_count"]}
        store.save_run(db, hw_id, role_id=ROLE_ID, role_file_hash=role_hash, model=model, model_digest=digest,
                       task_id=item_id, run=0, passed=r["passed"], failure_type=failure,
                       check_detail=json.dumps(detail), tps=r["tps"], load_ms=0.0, timed_out=r["timed_out"],
                       vram_used_mb=res["size_vram_mb"], temperature=opts["temperature"],
                       think=role["models"][model].get("think"), runner_commit=commit, driver_version=driver,
                       output=r["answer"], num_ctx=opts["num_ctx"], tier=ROLE_ID, run_id=run_id,
                       model_total_mb=res["size_mb"], vram_gpu_mb=res["gpu_delta_mb"],
                       extractor=f"ocr_check@{commit}", wall_s=r["wall_s"])
    db.commit()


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
    if rn.git("status", "--porcelain"):
        print("Refusing: the git tree is not clean (AGENTS.md rule 12). Commit first.")
        return 1
    commit = rn.git("rev-parse", "--short", "HEAD")
    role = yaml.safe_load(ROLE.read_text(encoding="utf-8"))
    role_hash = rn.sha16(ROLE)
    try:
        items = load_items(role)
        have = rn.digests()
        rn.check_digests(role, have)
    except (rn.RunError, OSError) as e:
        print(f"Refusing before any call: {e}")
        return 1
    if args.smoke:
        items = [i for i in items if i["id"] in SMOKE_ITEMS]
    images = {i["id"]: base64.b64encode((ROOT / i["file"]).read_bytes()).decode("ascii") for i in items}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{'smoke_' if args.smoke else ''}{stamp}_{role_hash[:8]}"
    db = store.open_db(args.scratch_db if args.smoke else args.db)
    profile = hardware.collect()
    hw_id = store.save_hw(db, profile)
    driver = (profile.get("gpu") or {}).get("driver")
    store.save_run_start(db, run_id, commit)
    print(f"run {run_id}  commit {commit}  {hardware.summarize(profile)}  {len(items)} items")
    log = {"run_id": run_id, "commit": commit, "role_hash": role_hash, "smoke": args.smoke, "models": {}}
    status = 0
    for model, fmt in role["models"].items():
        try:
            res = run_model(model, fmt, items, role, images)
        except (rn.RunError, OSError) as e:
            store.save_error(db, run_id, model, "*", 0, str(e))
            print(f"ERROR  {model}: {e}\nRun stopped; the analyzer refuses this run.")
            log["error"] = {"model": model, "message": str(e)}
            status = 1
            break
        save_rows(db, hw_id, run_id, model, have[model], role_hash, commit, driver, role, res)
        walls = [r["wall_s"] for r in res["results"].values()]
        timeouts = sum(r["timed_out"] for r in res["results"].values())
        lengths = sum(r["done_reason"] == "length" for r in res["results"].values())
        repeats = sum(r["done_reason"] == "repeat_limit" for r in res["results"].values())
        log["models"][model] = {k: v for k, v in res.items() if k != "results"} | \
            {"mean_wall_s": round(sum(walls) / len(walls), 1), "timeouts": timeouts, "length_stops": lengths,
             "repeat_aborts": repeats}
        print(f"  {model:<24} pass {res['passes']:>2}/{len(items)}  {sum(walls) / len(walls):6.1f} s/item  "
              f"{res['size_mb']} MB  timeouts {timeouts}  length {lengths}  repeat {repeats}  "
              f"same answer on re-ask {res['same_answers']}/{min(len(items), role['runtime']['determinism_items'])}")
    rn.unload_all()
    rn.LOG_DIR.mkdir(exist_ok=True)
    path = rn.LOG_DIR / f"ocr_v1_{run_id}.json"
    path.write_text(json.dumps(log, indent=2), encoding="utf-8")
    print(f"log {path}")
    if args.smoke:
        print("SMOKE PASS" if status == 0 else "SMOKE FAIL")
    elif status == 0:
        print(f"next: python3 experiments/analyze_ocr_v1.py {run_id}")
    return status


if __name__ == "__main__":
    sys.exit(main())
