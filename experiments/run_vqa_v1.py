"""The vqa_v1 run (pre-registration: NOTES_PIPELINE_HARNESS.md section 52). Calls Ollama: needs --go.

Same procedure as experiments/run_ocr_v1.py (section 50, with amendment 50.B), reusing its item loading and its
/api/chat call: for each model of roles/vqa_v1.yaml, in role order: unload every Ollama model; for each of the 40
items send one /api/chat request (the item's question, a newline, the role's answer_instruction, and the item's PNG;
the role's options; think false only where the role says so); score the answer with vqa_check.passes against the
item's accepted forms; then ask the first determinism_items items again and count identical answers (information).
ERROR (run stops): any Ollama HTTP error except the repeat-limit abort, a refused connection, a wrong digest, a model
not fully on the GPU after its first call, or thinking text in a reply. FAIL rows: wrong answer, read timeout,
repeat-limit abort. failure_type: pass, miss, verbose (an accepted form inside a longer answer), length, timeout,
repeat.

--smoke --scratch-db PATH: 3 items per model (v01, v19 and the largest screenshot r02) into a scratch DB only.
Run from the project root: python3 experiments/run_vqa_v1.py --go [--smoke --scratch-db PATH]
"""
import argparse
import base64
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import hardware  # noqa: E402
import run_ocr_v1 as ro  # noqa: E402  (load_items, ask)
import store  # noqa: E402
import vqa_check  # noqa: E402

rn = ro.rn
ROLE = ROOT / "roles" / "vqa_v1.yaml"
ROLE_ID = "vqa_v1"
SMOKE_ITEMS = ("v01", "v19", "r02")


def prompt_for(item: dict, role: dict) -> str:
    return f"{item['question']}\n{role['answer_instruction']}"


def run_model(model: str, fmt: dict, items: list[dict], role: dict, images: dict, check=vqa_check) -> dict:
    rt = role["runtime"]
    rn.unload_all()
    base = rn.gpu_used_mb()
    results, ps, used = {}, None, None

    def call(it):
        f = {"prompt": prompt_for(it, role)}
        if "think" in fmt:
            f["think"] = fmt["think"]
        res = ro.ask(model, f, images.get(it["id"]), rt["options"], rt["timeout_s"])
        if res.get("thinking_chars"):
            raise rn.RunError(f"{model}: thinking text returned although the role sends think false ({it['id']})")
        return res

    for n, it in enumerate(items):
        res = call(it)
        ok = check.passes(res["answer"], it["accepted"])
        results[it["id"]] = {**res, "passed": ok, "verbose": check.verbose(res["answer"], it["accepted"])}
        if n == 0:
            ps = rn.loaded().get(model)
            used = rn.gpu_used_mb()
            if not ps or ps[0] != ps[1]:
                raise rn.RunError(f"{model}: not fully on the GPU (/api/ps size_vram, size = {ps})")
    same = sum(call(it)["answer"] == results[it["id"]]["answer"] for it in items[:rt["determinism_items"]])
    return {"results": results, "same_answers": same, "size_vram_mb": ps[0] // 2**20, "size_mb": ps[1] // 2**20,
            "gpu_delta_mb": (used - base) if used is not None and base is not None else None,
            "passes": sum(r["passed"] for r in results.values())}


def failure_type(r: dict) -> str:
    if r["passed"]:
        return "pass"
    if r["timed_out"]:
        return "timeout"
    if r["done_reason"] == "repeat_limit":
        return "repeat"
    if r["done_reason"] == "length":
        return "length"
    return "verbose" if r.get("verbose") else "miss"


def save_rows(db, hw_id, run_id, model, digest, role_hash, commit, driver, role, res,
              role_id: str = ROLE_ID, check=vqa_check) -> None:
    opts = role["runtime"]["options"]
    for item_id, r in res["results"].items():
        detail = {"done_reason": r["done_reason"], "eval_count": r["eval_count"], "verbose": r.get("verbose")}
        store.save_run(db, hw_id, role_id=role_id, role_file_hash=role_hash, model=model, model_digest=digest,
                       task_id=item_id, run=0, passed=r["passed"], failure_type=failure_type(r),
                       check_detail=json.dumps(detail), tps=r["tps"], load_ms=0.0, timed_out=r["timed_out"],
                       vram_used_mb=res["size_vram_mb"], temperature=opts["temperature"],
                       think=role["models"][model].get("think"), runner_commit=commit, driver_version=driver,
                       output=r["answer"], num_ctx=opts["num_ctx"], tier=role_id, run_id=run_id,
                       model_total_mb=res["size_mb"], vram_gpu_mb=res["gpu_delta_mb"],
                       extractor=f"{check.__name__}@{commit}", wall_s=r["wall_s"])
    db.commit()


def main(argv=None, role_path: Path = ROLE, role_id: str = ROLE_ID, smoke_items: tuple = SMOKE_ITEMS,
         analyzer: str = "analyze_vqa_v1.py", check=vqa_check) -> int:
    """check: the module that scores the answers (passes and verbose); role packs bring their own (role_pack.py)."""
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
    role = yaml.safe_load(role_path.read_text(encoding="utf-8"))
    role_hash = rn.sha16(role_path)
    try:
        items = ro.load_items(role)
        have = rn.digests()
        rn.check_digests(role, have)
    except (rn.RunError, OSError) as e:
        print(f"Refusing before any call: {e}")
        return 1
    if args.smoke:
        items = [i for i in items if i["id"] in smoke_items]
    images = {i["id"]: base64.b64encode((ROOT / i["file"]).read_bytes()).decode("ascii") for i in items
              if i.get("file")}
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
            res = run_model(model, fmt, items, role, images, check)
        except (rn.RunError, OSError) as e:
            store.save_error(db, run_id, model, "*", 0, str(e))
            print(f"ERROR  {model}: {e}\nRun stopped; the analyzer refuses this run.")
            log["error"] = {"model": model, "message": str(e)}
            status = 1
            break
        save_rows(db, hw_id, run_id, model, have[model], role_hash, commit, driver, role, res, role_id, check)
        rs = res["results"].values()
        walls = [r["wall_s"] for r in rs]
        counts = {k: sum(failure_type(r) == k for r in rs) for k in ("verbose", "timeout", "length", "repeat")}
        log["models"][model] = {k: v for k, v in res.items() if k != "results"} | \
            {"mean_wall_s": round(sum(walls) / len(walls), 1), **counts}
        print(f"  {model:<24} pass {res['passes']:>2}/{len(items)}  {sum(walls) / len(walls):6.1f} s/item  "
              f"{res['size_mb']} MB  verbose {counts['verbose']}  timeouts {counts['timeout']}  "
              f"length {counts['length']}  repeat {counts['repeat']}  "
              f"same answer on re-ask {res['same_answers']}/{min(len(items), role['runtime']['determinism_items'])}")
    rn.unload_all()
    rn.LOG_DIR.mkdir(exist_ok=True)
    path = rn.LOG_DIR / f"{role_id}_{run_id}.json"
    path.write_text(json.dumps(log, indent=2), encoding="utf-8")
    print(f"log {path}")
    if args.smoke:
        print("SMOKE PASS" if status == 0 else "SMOKE FAIL")
    elif status == 0:
        print(f"next: python3 experiments/{analyzer} {run_id}")
    return status


if __name__ == "__main__":
    sys.exit(main())
