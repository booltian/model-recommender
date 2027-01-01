"""Score qwen3.5:9b and the k = 3 challengers on roles/coder_hard_v3.yaml, as pre-registered in
NOTES_PIPELINE_HARNESS.md ("coder_hard_v3 tier run, pre-registration"). Option A wrapper: runner.py is not used for
requests or checks, so it stays pinned for planner_v2.

- Request: /api/chat, think off, temperature 0.2, num_ctx 8192, timeout 600 s, the same body shape as runner.ask
  (v2) and pipeline.ask_full. No model gets system text. A model whose Modelfile SYSTEM is non-empty
  (MODELFILE_SYSTEM, pre-registered) gets an empty system message first, so that default is not used; the others
  get [user] only.
- Code: pipeline.extract_code(runner.strip_think(answer), target); tests: pipeline.run_tests (sandbox).
- Order: one block per model (MODELS order); in a block, tasks in role-file order, runs 1-3 per task.
- Each block start (also the first block of a --resume): Ollama version, digest and Modelfile SYSTEM must match the
  pre-registered values; the model is loaded with the scored calls' options (600 s timeout); /api/ps must show it
  100% on the GPU (size_vram == size, exact bytes). Otherwise STOP with ERROR before any scored call.
- FAIL: a read timeout (600 s) after the request was sent, an empty answer, or code without the target function
  (failure_type says which). ERROR: any other exception in the request path, a connect-phase timeout included
  (urllib wraps it in URLError). An ERROR writes no row, is recorded in the log and in coder_v3_errors, and STOPs
  the run. --resume RUN_ID re-runs that call (only after the user says so). If the same call is ERROR again, its
  task is dropped for all models (coder_v3_dropped), the run stops, and a later --resume continues with the next
  task.
- --resume refuses (no calls) when the run's log is missing or HEAD differs from the run's start commit (kept in
  the log and in coder_v3_runs).
- Rows: runs/results.db (sandbox, extractor = pipeline.extract_code@<commit>, runner_commit = HEAD, wall_s,
  vram_gpu_mb from nvidia-smi after each call, vram_used_mb / model_total_mb from /api/ps).
  Extras (tokens, done_reason, errors, dropped tasks): C:/Claude/logs/coder_hard_v3_<run_id>.json
- --smoke --scratch-db PATH: block-start checks for all 4 models and one call each on SMOKE_TASK (not in the tier),
  rows into the scratch DB only. PASS needs exactly 4 rows and size_vram == size after each call (exit 1 if not).
Needs --go (rule 11), a clean tree with the pre-registration committed, and 1970efc (the extractor fix) in HEAD.
Run from the project root.
"""
import argparse
import json
import subprocess
import sys
import time
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hardware  # noqa: E402
import pipeline  # noqa: E402
import runner  # noqa: E402
import sandbox  # noqa: E402
import store  # noqa: E402

ROLE = Path("roles/coder_hard_v3.yaml")
ROLE_HASH = "dd8968b2d837029d"
MODELS = ["qwen3.5:9b", "qwen2.5-coder:14b", "phi4:14b", "codestral:22b"]
DIGESTS = {"qwen3.5:9b": "56671c2ab938", "qwen2.5-coder:14b": "9ec8897f747e",
           "phi4:14b": "ac896e5b8b34", "codestral:22b": "0898a8b286d5"}
# `ollama show --system <tag>` on 2026-11-23; a non-empty default is suppressed with an empty system message.
MODELFILE_SYSTEM = {"qwen3.5:9b": "", "phi4:14b": "", "codestral:22b": "",
                    "qwen2.5-coder:14b": "You are Qwen, created by Alibaba Cloud. You are a helpful assistant."}
OLLAMA_VERSION = "0.40.17"
LOAD_KEEP_ALIVE = "4h"
LOAD_TIMEOUT_S = 600
EXTRACTOR_FIX = "1970efc"
PREREG = "coder_hard_v3 tier run, pre-registration"
PREREG_FILE = "NOTES_PIPELINE_HARNESS.md"
LOGS = Path("C:/Claude/logs")
SMOKE_TASK = Path("C:/Claude/pipeline_tasks/work/camera_fov")
MIB = 1024 * 1024


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8")


def head_sha() -> str:
    return _git("rev-parse", "HEAD").stdout.strip()


def has_extractor_fix() -> bool:
    """`git merge-base --is-ancestor 1970efc HEAD`: exit 0 only when HEAD contains the fix."""
    return _git("merge-base", "--is-ancestor", EXTRACTOR_FIX, "HEAD").returncode == 0


def committed_prereg() -> str:
    return _git("show", f"HEAD:{PREREG_FILE}").stdout


def options(role: dict) -> dict:
    return {"temperature": role["runtime"]["temperature"], "num_ctx": role["requires"]["min_context"]}


def build_body(model: str, prompt: str, role: dict) -> dict:
    """runner.ask's body (model, stream, messages, options, think); an empty system message first only for a model
    with a non-empty Modelfile SYSTEM."""
    messages = [{"role": "system", "content": ""}] if MODELFILE_SYSTEM[model] else []
    return {"model": model, "stream": False, "messages": messages + [{"role": "user", "content": prompt}],
            "options": options(role), "think": bool(role["runtime"]["think"])}


def load_body(model: str, role: dict) -> dict:
    """Load-only request at block start: no prompt, the scored calls' options (so they do not reload the model)."""
    return {"model": model, "prompt": "", "stream": False, "keep_alive": LOAD_KEEP_ALIVE, "options": options(role)}


def call_plan(tasks: list, dropped: set) -> list[tuple[str, int, int]]:
    """(model, task index, run) in run order: one block per model; dropped task ids are skipped."""
    return [(m, k, r) for m in MODELS for k, t in enumerate(tasks) if t["id"] not in dropped for r in range(3)]


def ps_bytes(model: str) -> Optional[tuple[int, int]]:
    """/api/ps (size_vram, size) in bytes for the model, or None if it is not loaded or /api/ps fails."""
    try:
        data = runner._get("/api/ps", timeout=5)
    except OSError:
        return None
    for m in data.get("models", []):
        if model in (m.get("name"), m.get("model")):
            return m.get("size_vram", 0), m.get("size", 0)
    return None


def fully_on_gpu(ps: Optional[tuple[int, int]]) -> bool:
    """'ollama ps' shows 100% GPU only when size_vram == size, compared in exact bytes."""
    return ps is not None and ps[1] > 0 and ps[0] == ps[1]


def outcome(answer: str, code: str, target: Optional[str], check: Optional[dict], timed_out: bool) -> tuple[bool, str]:
    """(passed, failure_type). Passing is decided by the tests alone; failure_type names the FAIL class."""
    if timed_out:
        return False, "timeout"
    if check and check["passed"]:
        return True, "pass"
    if not runner.strip_think(answer).strip():
        return False, "empty"
    if target and not pipeline._parses_and_defines(code, target):
        return False, "no_target"
    return False, "check_fail"


def record_error(log: dict, model: str, task_id: str, run: int, error: str, db=None, run_id: Optional[str] = None) -> bool:
    """Record an ERROR in the log and (with db) in coder_v3_errors; True when it is the second for this call, which
    drops the task for all models. The count is the larger of log and DB, so the drop survives a lost log. The drop
    is written to coder_v3_dropped, which recommend.py and the analysis read."""
    log.setdefault("errors", []).append({"model": model, "task": task_id, "run": run, "error": error,
                                         "at": datetime.now(timezone.utc).isoformat()})
    n = sum(1 for e in log["errors"] if (e["model"], e["task"], e["run"]) == (model, task_id, run))
    if db is not None:
        n = max(n, store.save_error(db, run_id, model, task_id, run, error[:300]))
    if n < 2:
        return False
    if task_id not in log.setdefault("dropped_tasks", []):
        log["dropped_tasks"].append(task_id)
    if db is not None:
        store.save_dropped(db, run_id, task_id, f"second ERROR at {model} run {run + 1}: {error}"[:300])
    return True


def ask(model: str, task: dict, role: dict) -> tuple[dict, float, bool]:
    """One scored call: (response, wall-clock seconds, timed_out). Only a read timeout after the request was sent
    is timed_out (FAIL). urllib wraps every connect-phase error, a connect timeout included, in URLError; that and
    any other exception propagate (ERROR)."""
    t0 = time.time()
    try:
        r = runner._post("/api/chat", build_body(model, task["prompt"], role), role["runtime"]["timeout_s"])
    except urllib.error.URLError:
        raise
    except TimeoutError:   # socket.timeout is TimeoutError since Python 3.10
        return {}, round(time.time() - t0, 1), True
    return r, round(time.time() - t0, 1), False


def start_block(model: str, role: dict) -> Optional[str]:
    """Version, digest, Modelfile SYSTEM, load and 100%-GPU checks; returns an ERROR text or None."""
    version = hardware._ollama_version()
    if version != OLLAMA_VERSION:
        return f"Ollama version {version!r}, expected {OLLAMA_VERSION}"
    digest = (runner.model_digests().get(model) or "")[:12]
    if digest != DIGESTS[model]:
        return f"{model} digest {digest!r}, expected {DIGESTS[model]}"
    system = (runner._post("/api/show", {"model": model}, 30).get("system") or "").strip()
    if system != MODELFILE_SYSTEM[model]:
        return f"{model} Modelfile SYSTEM {system[:60]!r} differs from the pre-registered {MODELFILE_SYSTEM[model][:60]!r}"
    runner._post("/api/generate", load_body(model, role), LOAD_TIMEOUT_S)
    ps = ps_bytes(model)
    if not fully_on_gpu(ps):
        return f"{model} is not 100% on the GPU (size_vram, size bytes = {ps})"
    return None


def smoke_task() -> dict:
    task = (SMOKE_TASK / "task.txt").read_text(encoding="utf-8")
    return {"id": "smoke_" + SMOKE_TASK.name, "prompt": pipeline.build_prompt(task),
            "check": {"type": "python_tests", "tests": (SMOKE_TASK / "tests.py").read_text(encoding="utf-8")}}


def scratch_path(arg: Optional[str]) -> Path:
    """--smoke needs its own DB; runs/results.db is refused."""
    if not arg:
        sys.exit("ERROR: --smoke needs --scratch-db PATH (smoke rows never go to runs/results.db)")
    path = Path(arg)
    if path.resolve() == store.DB_PATH.resolve():
        sys.exit("ERROR: --scratch-db must not be runs/results.db")
    return path


def score_call(db, hw_id, hw: dict, role: dict, model: str, task: dict, run: int, run_id: str,
               labels: dict, log: dict) -> Optional[dict]:
    """One call, its check, its row and log entry. Returns the entry; on an ERROR returns None (recorded)."""
    try:
        r, seconds, timed_out = ask(model, task, role)
    except Exception as e:   # every request-path failure except a read timeout is an ERROR
        err = f"{type(e).__name__}: {e}"
        log["_last_error_dropped"] = record_error(log, model, task["id"], run, err, db, run_id)
        log["_last_error"] = err
        return None
    vram_gpu = runner.vram_nvidia_smi()
    ps = ps_bytes(model)
    answer = (r.get("message") or {}).get("content", "")
    target = pipeline.target_name(task["prompt"])
    code = pipeline.extract_code(runner.strip_think(answer), target)
    check = None if timed_out else pipeline.run_tests(code, task["check"]["tests"])
    ok, failure = outcome(answer, code, target, check, timed_out)
    dur = (r.get("eval_duration") or 0) / 1e9
    tps = (r.get("eval_count") or 0) / dur if dur else 0.0
    store.save_run(
        db, hw_id, role_id=role["role_id"], role_file_hash=ROLE_HASH, model=model, model_digest=DIGESTS[model],
        task_id=task["id"], run=run, passed=ok, failure_type=failure,
        check_detail=check["detail"] if check else None, tps=round(tps, 1),
        load_ms=round((r.get("load_duration") or 0) / 1e6, 1), timed_out=timed_out,
        vram_used_mb=ps[0] // MIB if ps else None, temperature=role["runtime"]["temperature"], think=False,
        runner_commit=labels["commit"], driver_version=(hw.get("gpu") or {}).get("driver"), output=answer,
        num_ctx=role["requires"]["min_context"], run_id=run_id, model_total_mb=ps[1] // MIB if ps else None,
        vram_gpu_mb=vram_gpu, sandbox=labels["sandbox"], extractor=labels["extractor"], wall_s=seconds,
    )
    entry = {"model": model, "task": task["id"], "run": run, "seconds": seconds, "passed": ok, "failure_type": failure,
             "done_reason": r.get("done_reason"), "output_tokens": r.get("eval_count"),
             "prompt_tokens": r.get("prompt_eval_count"), "tps": round(tps, 1), "size_vram_and_size_bytes": ps,
             "on_gpu": fully_on_gpu(ps), "vram_gpu_mb": vram_gpu, "at": datetime.now(timezone.utc).isoformat()}
    log["calls"].append(entry)
    return entry


def main(argv: Optional[list] = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--resume", metavar="RUN_ID")
    ap.add_argument("--smoke", action="store_true", help="checks + 1 call per model on SMOKE_TASK, scratch DB only")
    ap.add_argument("--scratch-db", metavar="PATH")
    args = ap.parse_args(argv)
    if not args.go:
        sys.exit("ERROR: no model called. Add --go to run.")
    if args.smoke and args.resume:
        sys.exit("ERROR: --smoke cannot be combined with --resume")
    db_path = scratch_path(args.scratch_db) if args.smoke else store.DB_PATH
    if args.scratch_db and not args.smoke:
        sys.exit("ERROR: --scratch-db is only for --smoke")
    runner._check_git_dirty()
    if not has_extractor_fix():
        sys.exit(f"ERROR: HEAD does not contain {EXTRACTOR_FIX} (pipeline.extract_code fix)")
    if PREREG not in committed_prereg():
        sys.exit(f"ERROR: the pre-registration is not in the committed {PREREG_FILE}")
    if runner.hash_file(ROLE) != ROLE_HASH:
        sys.exit(f"ERROR: {ROLE} hash is not {ROLE_HASH}")
    role = yaml.safe_load(ROLE.read_text(encoding="utf-8"))
    runner._check_role_guards(role)
    tasks = [smoke_task()] if args.smoke else role["tasks"]
    assert args.smoke or len(tasks) == 30
    assert role["runtime"]["think"] is False and role["runtime"]["timeout_s"] == 600

    head = head_sha()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = args.resume or (f"smoke_{stamp}" if args.smoke else f"{stamp}_{ROLE_HASH[:8]}")
    log_path = LOGS / f"coder_hard_v3_{run_id}.json"
    if args.resume and not log_path.exists():
        sys.exit(f"ERROR: no log {log_path} for run {run_id}; not resuming. No model called.")
    db = store.open_db(db_path)
    if args.resume:
        log = json.loads(log_path.read_text(encoding="utf-8"))
        starts = {"log": log.get("start_commit"), "db": store.run_start_commit(db, run_id)}
        if any(c != head for c in starts.values()):
            sys.exit(f"ERROR: HEAD {head} differs from the run's start commit {starts}; not resuming. "
                     "No model called.")
        log.setdefault("resumed_at", []).append(datetime.now(timezone.utc).isoformat())
    else:
        log = None
        store.save_run_start(db, run_id, head)

    label = sandbox.preflight("windows")
    hw = hardware.collect()
    hw_id = store.save_hw(db, hw)
    commit = runner.git_commit()
    labels = {"commit": commit, "sandbox": label, "extractor": f"pipeline.extract_code@{commit}"}
    if log is None:
        log = {"run_id": run_id, "smoke": args.smoke, "db": str(db_path), "start_commit": head,
               "role_file_hash": ROLE_HASH, "digests": DIGESTS, "modelfile_system": MODELFILE_SYSTEM, **labels,
               "models": MODELS, "calls": [], "errors": [], "dropped_tasks": []}

    def save_log() -> None:
        log_path.write_text(json.dumps(log, indent=2), encoding="utf-8")

    save_log()
    print(f"run_id {run_id}  db {db_path}  commit {commit}  sandbox {label}  log {log_path}", flush=True)
    dropped = set(log.get("dropped_tasks", [])) | store.dropped_tasks(db, run_id)
    plan = [(m, 0, 0) for m in MODELS] if args.smoke else call_plan(tasks, dropped)
    current = None
    for model, k, run in plan:
        task = tasks[k]
        if db.execute("SELECT 1 FROM run_logs WHERE run_id=? AND model=? AND task_id=? AND run=? AND is_stub=0",
                      (run_id, model, task["id"], run)).fetchone():
            continue
        if model != current:
            if current:
                runner.unload_model(current)
                runner.wait_for_unload()
            try:
                problem = start_block(model, role)
            except Exception as e:
                problem = f"block start failed: {type(e).__name__}: {e}"
            if problem:
                log.setdefault("block_errors", []).append({"model": model, "error": problem,
                                                          "at": datetime.now(timezone.utc).isoformat()})
                save_log()
                sys.exit(f"STOP (ERROR) at the start of the {model} block: {problem}. No scored call made.")
            current = model
        entry = score_call(db, hw_id, hw, role, model, task, run, run_id, labels, log)
        if entry is None:
            dropped, err = log.pop("_last_error_dropped"), log.pop("_last_error")
            save_log()
            if dropped:
                sys.exit(f"STOP: second ERROR at {model} {task['id']} run {run + 1}: {err}. Task {task['id']} is "
                         f"dropped for all models. Continue with the next task only when told: --resume {run_id}")
            sys.exit(f"STOP: ERROR at {model} {task['id']} run {run + 1}: {err}. No row written. "
                     f"Resume only when told: --resume {run_id}")
        save_log()
        print(f"{model:<18} {k + 1:>2}/{len(tasks)} {task['id']:<24} r{run + 1} {'PASS' if entry['passed'] else 'FAIL'} "
              f"{entry['failure_type']:<10} {entry['output_tokens'] or 0:>5} tok {entry['seconds']:>6.1f} s "
              f"gpu {'100%' if entry['on_gpu'] else entry['size_vram_and_size_bytes']}", flush=True)
    if current:
        runner.unload_model(current)
    if args.smoke:
        n = db.execute("SELECT COUNT(*) FROM run_logs WHERE run_id=?", (run_id,)).fetchone()[0]
        on_gpu = len(log["calls"]) == len(MODELS) and all(c["on_gpu"] for c in log["calls"])
        ok = n == len(MODELS) and on_gpu
        print(f"SMOKE {'PASS' if ok else 'FAIL'}: {n} rows (need exactly {len(MODELS)}), size_vram == size after "
              f"every call: {on_gpu}. Not scored.")
        if not ok:
            sys.exit(1)
    print(f"done  run_id {run_id}  dropped tasks: {log.get('dropped_tasks') or 'none'}")


if __name__ == "__main__":
    main()
