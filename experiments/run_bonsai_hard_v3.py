"""Score Ternary Bonsai 2 27B (PrismML, llama-server) on roles/coder_hard_v3.yaml, as pre-registered in
NOTES_PIPELINE_HARNESS.md ("bonsai coder_hard_v3 run, pre-registration", section 34). The incumbent's rows are not
re-run: qwen3.5:9b's 90 rows of the coder_hard_v3 run BASE_RUN_ID are the baseline
(experiments/analyze_bonsai_hard_v3.py). runner.py is not used for requests, so its planner_v2 pin holds.

- Server: this script starts the pinned llama-server.exe itself (SERVER_ARGS: all layers on the GPU, --fit off,
  one slot, 8192 context, PrismML's top-k/top-p/min-p) and stops it at the end. Ollama must have no model loaded.
- Request: POST /v1/chat/completions, [user] only (no system text), temperature 0.2, thinking off through
  chat_template_kwargs.enable_thinking = false, read timeout 600 s, no max_tokens (the 8192 slot is the cap).
- Code: pipeline.extract_code(runner.strip_think(answer), target); tests: pipeline.run_tests (sandbox). The
  pipeline functions used are checked byte-identical to BASE_COMMIT's, so the extractor matches the baseline's.
- Block start (also on --resume): server binary and release stamp, model file sha256, Ollama idle, server healthy,
  VRAM delta after load >= the model file size, rendered prompt has no system turn and an empty think block.
  Otherwise STOP with ERROR before any scored call.
- Outcome classes, ERROR handling, --resume refusals and the dropped-task rule are run_coder_hard_v3's (reused).
- Rows: runs/results.db, model MODEL_LABEL, digest = GGUF sha256[:12]. Extras: C:/Claude/logs/bonsai_hard_v3_<id>.json
- --smoke --scratch-db PATH: the block-start checks and one call on run_coder_hard_v3.SMOKE_TASK, scratch DB only.
  PASS needs exactly 1 row.
Needs --go (rule 11), a clean tree with the pre-registration committed. Run from the project root on Windows.
"""
import argparse
import ast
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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hardware  # noqa: E402
import pipeline  # noqa: E402
import runner  # noqa: E402
import sandbox  # noqa: E402
import store  # noqa: E402
import run_coder_hard_v3 as v3  # noqa: E402

ROLE = v3.ROLE
ROLE_HASH = v3.ROLE_HASH
BASE_RUN_ID = "20261123T220357Z_dd8968b2"
BASE_COMMIT = "df3567c"
PIPELINE_FUNCS = ("build_prompt", "target_name", "_parses_and_defines", "extract_code", "run_tests")
MODEL_LABEL = "ternary-bonsai-2-27b:pq2_0"
BONSAI = Path("C:/Claude/bonsai/Bonsai-demo")
GGUF = BONSAI / "models/bonsai2-gguf/27B/Ternary-Bonsai-2-27B-PQ2_0.gguf"
GGUF_SHA256 = "3907dc1658db1f78a9826bf8d5bcb8dc65db0d466388937af57f2294fae62ec1"
SERVER = BONSAI / "bin/cuda/llama-server.exe"
SERVER_SHA256 = "471456a570a3533379dd3c30a802636a60b3c0d07350223d668268397dbe1f0d"
RELEASE_STAMP = "prism-b12220-41c86f7 cuda-13.3"
HOST, PORT = "127.0.0.1", 8091
NUM_CTX = 8192
SERVER_ARGS = ["--host", HOST, "--port", str(PORT), "-ngl", "99", "--fit", "off", "-fa", "on", "-np", "1",
               "-c", str(NUM_CTX), "--jinja", "--top-k", "20", "--top-p", "0.95", "--min-p", "0.05"]
STARTUP_TIMEOUT_S = 300
PREREG = "bonsai coder_hard_v3 run, pre-registration"
PREREG_FILE = "NOTES_PIPELINE_HARNESS.md"
LOGS = v3.LOGS
MIB = 1024 * 1024
URL = f"http://{HOST}:{PORT}"


# ---- pins -----------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(16 * MIB), b""):
            h.update(chunk)
    return h.hexdigest()


def function_sources(source: str, names: tuple) -> dict:
    """name -> exact source text of each top-level function in `source`."""
    tree = ast.parse(source)
    out = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            out[node.name] = ast.get_source_segment(source, node)
    return out


def pipeline_unchanged_since(base: str, current_source: str) -> Optional[str]:
    """None when every PIPELINE_FUNCS function in current_source equals its text at `base`; else the reason."""
    old = v3._git("show", f"{base}:pipeline.py").stdout
    if not old:
        return f"cannot read pipeline.py at {base}"
    a, b = function_sources(old, PIPELINE_FUNCS), function_sources(current_source, PIPELINE_FUNCS)
    for name in PIPELINE_FUNCS:
        if name not in a or a.get(name) != b.get(name):
            return f"pipeline.{name} differs from {base}"
    return None


# ---- request --------------------------------------------------------------

def build_body(prompt: str, role: dict) -> dict:
    """[user] only, temperature from the role, thinking off; samplers other than temperature come from SERVER_ARGS."""
    return {"messages": [{"role": "user", "content": prompt}], "stream": False,
            "temperature": role["runtime"]["temperature"],
            "chat_template_kwargs": {"enable_thinking": bool(role["runtime"]["think"])}}


def _post(path: str, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def ask(task: dict, role: dict) -> tuple[dict, float, bool]:
    """(response, wall-clock seconds, timed_out). Only a read timeout after the request was sent is timed_out (FAIL);
    URLError (connect-phase errors included) and every other exception propagate (ERROR)."""
    t0 = time.time()
    try:
        r = _post("/v1/chat/completions", build_body(task["prompt"], role), role["runtime"]["timeout_s"])
    except urllib.error.URLError:
        raise
    except TimeoutError:
        return {}, round(time.time() - t0, 1), True
    return r, round(time.time() - t0, 1), False


def parse_response(r: dict) -> dict:
    """answer, reasoning text, finish reason, output tokens and generation tok/s from an OpenAI-style response."""
    choice = (r.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    timings = r.get("timings") or {}
    return {"answer": msg.get("content") or "", "reasoning": msg.get("reasoning_content") or "",
            "finish_reason": choice.get("finish_reason"),
            "output_tokens": (r.get("usage") or {}).get("completion_tokens"),
            "prompt_tokens": (r.get("usage") or {}).get("prompt_tokens"),
            "tps": round(float(timings.get("predicted_per_second") or 0.0), 1)}


# ---- server ---------------------------------------------------------------

def ollama_loaded() -> list:
    """Models Ollama has loaded ([] when none or when Ollama is not running)."""
    try:
        return [m.get("name") for m in runner._get("/api/ps", timeout=5).get("models", [])]
    except OSError:
        return []


def start_server(log_path: Path) -> subprocess.Popen:
    log = open(log_path, "ab")
    return subprocess.Popen([str(SERVER), "-m", str(GGUF), *SERVER_ARGS], stdout=log, stderr=subprocess.STDOUT)


def wait_healthy(proc: subprocess.Popen) -> Optional[str]:
    deadline = time.time() + STARTUP_TIMEOUT_S
    while time.time() < deadline:
        if proc.poll() is not None:
            return f"llama-server exited during startup (code {proc.returncode})"
        try:
            with urllib.request.urlopen(URL + "/health", timeout=3) as r:
                if json.load(r).get("status") == "ok":
                    return None
        except (OSError, ValueError):
            pass
        time.sleep(2)
    return f"llama-server not healthy after {STARTUP_TIMEOUT_S} s"


def stop_server(proc: Optional[subprocess.Popen]) -> None:
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()


def rendered_prompt_problem(role: dict) -> tuple[Optional[str], str]:
    """(problem or None, rendered text) from /apply-template for a sample request."""
    body = build_body("Write a Python function f(x).", role)
    text = _post("/apply-template", {"messages": body["messages"],
                                     "chat_template_kwargs": body["chat_template_kwargs"]}, 30).get("prompt", "")
    if "system" in text.split("Write a Python function")[0].lower():
        return "rendered prompt has a system turn", text
    if "<think>" in text and "</think>" not in text:
        return "rendered prompt opens a think block (thinking not off)", text
    return None, text


def start_block(role: dict, log: dict, log_dir: Path, run_id: str) -> tuple[Optional[subprocess.Popen], Optional[str]]:
    """All block-start checks; starts the server. Returns (process, ERROR text or None)."""
    stamp = (BONSAI / "bin/cuda/.llama_release").read_text(encoding="utf-8-sig").strip()
    if stamp != RELEASE_STAMP:
        return None, f"release stamp {stamp!r}, expected {RELEASE_STAMP!r}"
    if sha256_file(SERVER) != SERVER_SHA256:
        return None, "llama-server.exe sha256 differs from the pinned value"
    if sha256_file(GGUF) != GGUF_SHA256:
        return None, "model file sha256 differs from the pinned value"
    loaded = ollama_loaded()
    if loaded:
        return None, f"Ollama has models loaded: {loaded} (stop them first)"
    before = runner.vram_nvidia_smi()
    proc = start_server(log_dir / f"bonsai_hard_v3_{run_id}_server.log")
    problem = wait_healthy(proc)
    if problem:
        return proc, problem
    after = runner.vram_nvidia_smi()
    model_mib = GGUF.stat().st_size // MIB
    log.setdefault("block_starts", []).append({"vram_before_mib": before, "vram_after_mib": after,
                                               "model_file_mib": model_mib,
                                               "at": datetime.now(timezone.utc).isoformat()})
    if before is None or after is None or after - before < model_mib:
        return proc, f"VRAM delta {before} -> {after} MiB is below the model file size {model_mib} MiB (not all on GPU)"
    problem, text = rendered_prompt_problem(role)
    log["block_starts"][-1]["rendered_prompt"] = text
    return proc, problem


# ---- scoring --------------------------------------------------------------

def score_call(db, hw_id, hw: dict, role: dict, task: dict, run: int, run_id: str, labels: dict,
               log: dict, model_mib: int) -> Optional[dict]:
    try:
        r, seconds, timed_out = ask(task, role)
    except Exception as e:   # every request-path failure except a read timeout is an ERROR
        err = f"{type(e).__name__}: {e}"
        log["_last_error_dropped"] = v3.record_error(log, MODEL_LABEL, task["id"], run, err, db, run_id)
        log["_last_error"] = err
        return None
    vram_gpu = runner.vram_nvidia_smi()
    p = parse_response(r)
    target = pipeline.target_name(task["prompt"])
    code = pipeline.extract_code(runner.strip_think(p["answer"]), target)
    check = None if timed_out else pipeline.run_tests(code, task["check"]["tests"])
    ok, failure = v3.outcome(p["answer"], code, target, check, timed_out)
    store.save_run(
        db, hw_id, role_id=role["role_id"], role_file_hash=ROLE_HASH, model=MODEL_LABEL,
        model_digest=GGUF_SHA256[:12], task_id=task["id"], run=run, passed=ok, failure_type=failure,
        check_detail=check["detail"] if check else None, tps=p["tps"], load_ms=0.0, timed_out=timed_out,
        vram_used_mb=None, temperature=role["runtime"]["temperature"], think=False, runner_commit=labels["commit"],
        driver_version=(hw.get("gpu") or {}).get("driver"), output=p["answer"], num_ctx=NUM_CTX, run_id=run_id,
        model_total_mb=model_mib, vram_gpu_mb=vram_gpu, sandbox=labels["sandbox"], extractor=labels["extractor"],
        wall_s=seconds,
    )
    entry = {"model": MODEL_LABEL, "task": task["id"], "run": run, "seconds": seconds, "passed": ok,
             "failure_type": failure, "finish_reason": p["finish_reason"], "output_tokens": p["output_tokens"],
             "prompt_tokens": p["prompt_tokens"], "reasoning_chars": len(p["reasoning"]), "tps": p["tps"],
             "vram_gpu_mb": vram_gpu, "at": datetime.now(timezone.utc).isoformat()}
    log["calls"].append(entry)
    return entry


def main(argv: Optional[list] = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--resume", metavar="RUN_ID")
    ap.add_argument("--smoke", action="store_true", help="checks + 1 call on the smoke task, scratch DB only")
    ap.add_argument("--scratch-db", metavar="PATH")
    args = ap.parse_args(argv)
    if not args.go:
        sys.exit("ERROR: no model called. Add --go to run.")
    if args.smoke and args.resume:
        sys.exit("ERROR: --smoke cannot be combined with --resume")
    if args.scratch_db and not args.smoke:
        sys.exit("ERROR: --scratch-db is only for --smoke")
    db_path = v3.scratch_path(args.scratch_db) if args.smoke else store.DB_PATH
    runner._check_git_dirty()
    if not v3.has_extractor_fix():
        sys.exit(f"ERROR: HEAD does not contain {v3.EXTRACTOR_FIX}")
    if PREREG not in v3._git("show", f"HEAD:{PREREG_FILE}").stdout:
        sys.exit(f"ERROR: the pre-registration is not in the committed {PREREG_FILE}")
    problem = pipeline_unchanged_since(BASE_COMMIT, Path(pipeline.__file__).read_text(encoding="utf-8"))
    if problem:
        sys.exit(f"ERROR: {problem}; rows would not be comparable with the baseline")
    if runner.hash_file(ROLE) != ROLE_HASH:
        sys.exit(f"ERROR: {ROLE} hash is not {ROLE_HASH}")
    role = yaml.safe_load(ROLE.read_text(encoding="utf-8"))
    runner._check_role_guards(role)
    tasks = [v3.smoke_task()] if args.smoke else role["tasks"]
    assert args.smoke or len(tasks) == 30
    assert role["runtime"]["think"] is False and role["runtime"]["timeout_s"] == 600
    assert role["requires"]["min_context"] == NUM_CTX

    head = v3.head_sha()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = args.resume or (f"smoke_bonsai_{stamp}" if args.smoke else f"bonsai_{stamp}_{ROLE_HASH[:8]}")
    log_path = LOGS / f"bonsai_hard_v3_{run_id}.json"
    if args.resume and not log_path.exists():
        sys.exit(f"ERROR: no log {log_path} for run {run_id}; not resuming. No model called.")
    db = store.open_db(db_path)
    if args.resume:
        log = json.loads(log_path.read_text(encoding="utf-8"))
        starts = {"log": log.get("start_commit"), "db": store.run_start_commit(db, run_id)}
        if any(c != head for c in starts.values()):
            sys.exit(f"ERROR: HEAD {head} differs from the run's start commit {starts}; not resuming. No model called.")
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
               "role_file_hash": ROLE_HASH, "model": MODEL_LABEL, "gguf_sha256": GGUF_SHA256,
               "server_sha256": SERVER_SHA256, "release": RELEASE_STAMP, "server_args": SERVER_ARGS,
               "base_run_id": BASE_RUN_ID, **labels, "calls": [], "errors": [], "dropped_tasks": []}

    def save_log() -> None:
        log_path.write_text(json.dumps(log, indent=2), encoding="utf-8")

    save_log()
    print(f"run_id {run_id}  db {db_path}  commit {commit}  sandbox {label}  log {log_path}", flush=True)
    dropped = set(log.get("dropped_tasks", [])) | store.dropped_tasks(db, run_id)
    plan = [(0, 0)] if args.smoke else [(k, r) for k, t in enumerate(tasks) if t["id"] not in dropped
                                       for r in range(3)]
    model_mib = GGUF.stat().st_size // MIB
    proc = None
    try:
        for k, run in plan:
            task = tasks[k]
            if db.execute("SELECT 1 FROM run_logs WHERE run_id=? AND model=? AND task_id=? AND run=? AND is_stub=0",
                          (run_id, MODEL_LABEL, task["id"], run)).fetchone():
                continue
            if proc is None:
                try:
                    proc, problem = start_block(role, log, LOGS, run_id)
                except Exception as e:
                    problem = f"block start failed: {type(e).__name__}: {e}"
                if problem:
                    log.setdefault("block_errors", []).append({"error": problem,
                                                              "at": datetime.now(timezone.utc).isoformat()})
                    save_log()
                    sys.exit(f"STOP (ERROR) at block start: {problem}. No scored call made.")
            entry = score_call(db, hw_id, hw, role, task, run, run_id, labels, log, model_mib)
            if entry is None:
                was_dropped, err = log.pop("_last_error_dropped"), log.pop("_last_error")
                save_log()
                if was_dropped:
                    sys.exit(f"STOP: second ERROR at {task['id']} run {run + 1}: {err}. Task dropped. "
                             f"Continue with the next task only when told: --resume {run_id}")
                sys.exit(f"STOP: ERROR at {task['id']} run {run + 1}: {err}. No row written. "
                         f"Resume only when told: --resume {run_id}")
            save_log()
            print(f"{k + 1:>2}/{len(tasks)} {task['id']:<24} r{run + 1} {'PASS' if entry['passed'] else 'FAIL'} "
                  f"{entry['failure_type']:<10} {entry['output_tokens'] or 0:>5} tok {entry['seconds']:>6.1f} s "
                  f"{entry['tps']:>5.1f} tok/s  vram {entry['vram_gpu_mb']}", flush=True)
    finally:
        stop_server(proc)
    if args.smoke:
        n = db.execute("SELECT COUNT(*) FROM run_logs WHERE run_id=?", (run_id,)).fetchone()[0]
        ok = n == 1
        print(f"SMOKE {'PASS' if ok else 'FAIL'}: {n} rows (need exactly 1). Not scored.")
        if not ok:
            sys.exit(1)
    print(f"done  run_id {run_id}  dropped tasks: {log.get('dropped_tasks') or 'none'}")


if __name__ == "__main__":
    main()
