"""Score the 4 coder_hard_v1 models on roles/coder_hard_v2.yaml, interleaved, as pre-registered in NOTES.md.

Same request and check as runner.py (runner.ask with the role's settings: think false, temperature 0.2,
num_ctx 8192, timeout 120 s; runner.check in the Windows sandbox), 3 runs per task, 144 calls.
Order: for task k the models rotate (start at model k mod 4); within a task, runs go r1 for all four, then r2, r3.
Before every call: all four digests are checked (a change stops the run), the previous model is unloaded and the
nvidia-smi baseline is read, so vram_gpu_mb is the per-call nvidia-smi delta (the registered VRAM measure).
Rows go to runs/results.db under one run_id, like runner.py; extras (tokens, done_reason, wall time, details) go to
C:\\Claude\\logs\\coder_hard_v2_<run_id>.json. A 120 s timeout is a failed row, as in runner.py. Any other Ollama
error writes no row, is logged as ERROR in the JSON, and stops the run; --resume RUN_ID continues it (only after
the user says so). Needs --go (rule 11). Run from the project root.
"""
import argparse
import json
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hardware  # noqa: E402
import pipeline  # noqa: E402
import runner  # noqa: E402
import sandbox  # noqa: E402
import store  # noqa: E402

ROLE = Path("roles/coder_hard_v2.yaml")
ROLE_HASH = "01abadfc60597c2f"
MODELS = ["qwen3.5:9b", "gemma4:e4b", "granite4.1:8b", "qwen2.5-coder:7b"]
DIGESTS = {"qwen3.5:9b": "56671c2ab938", "gemma4:e4b": "dc35e8d9c606",
           "granite4.1:8b": "444af1c4b2fe", "qwen2.5-coder:7b": "dae161e27b0e"}  # as in coder_hard_v1 rows
PREREG = "## coder_hard_v2 tier run (pre-registered 2026-11-22)"
LOGS = Path(r"C:\Claude\logs")


def call_order(n_tasks: int) -> list[tuple[int, int, str]]:
    """(task index, run, model) in run order."""
    order = []
    for k in range(n_tasks):
        rotated = MODELS[k % 4:] + MODELS[:k % 4]
        for run in range(3):
            order += [(k, run, m) for m in rotated]
    return order


def check_digests() -> None:
    now = {m: (runner.model_digests().get(m) or "")[:12] for m in MODELS}
    if now != DIGESTS:
        sys.exit(f"STOP: a model digest changed or is missing: {now} (expected {DIGESTS})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--resume", metavar="RUN_ID")
    args = ap.parse_args()
    if not args.go:
        sys.exit("ERROR: no model called. Add --go to run (144 calls).")
    runner._check_git_dirty()
    if PREREG not in runner.subprocess.run(["git", "show", "HEAD:NOTES.md"], capture_output=True,
                                           text=True, encoding="utf-8").stdout:
        sys.exit("ERROR: the pre-registration is not in the committed NOTES.md")
    if runner.hash_file(ROLE) != ROLE_HASH:
        sys.exit(f"ERROR: {ROLE} hash is not {ROLE_HASH}")
    role = yaml.safe_load(ROLE.read_text(encoding="utf-8"))
    role["id"] = role["role_id"]
    tasks = role["tasks"]
    assert len(tasks) == 12 and role["runtime"]["think"] is False

    label = sandbox.preflight("windows")
    check_digests()
    hw = hardware.collect()
    db = store.open_db()
    hw_id = store.save_hw(db, hw)
    commit = runner.git_commit()
    run_id = args.resume or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + ROLE_HASH[:8]
    log_path = LOGS / f"coder_hard_v2_{run_id}.json"
    log = (json.loads(log_path.read_text(encoding="utf-8")) if args.resume and log_path.exists() else
           {"run_id": run_id, "commit": commit, "role_file_hash": ROLE_HASH, "digests": DIGESTS,
            "sandbox": label, "models": MODELS, "calls": []})
    if args.resume:
        log.setdefault("resumed_at", []).append(datetime.now(timezone.utc).isoformat())
    print(f"run_id {run_id}  commit {commit}  sandbox {label}  log {log_path}", flush=True)

    last = {}
    real_post = runner._post

    def post_keep(path, body, timeout):
        r = real_post(path, body, timeout)
        last.update(body=body, response=r)
        return r

    runner._post = post_keep
    prev = None
    for k, run, model in call_order(len(tasks)):
        task = tasks[k]
        if db.execute("SELECT 1 FROM run_logs WHERE run_id=? AND model=? AND task_id=? AND run=? AND is_stub=0",
                      (run_id, model, task["id"], run)).fetchone():
            continue
        check_digests()
        if prev:
            runner.unload_model(prev)
            baseline = runner.wait_for_unload()
        else:
            baseline = runner.vram_nvidia_smi()
        prev = model
        entry = {"model": model, "task": task["id"], "run": run, "started_at": datetime.now(timezone.utc).isoformat(),
                 "smi_baseline_mb": baseline}
        last.clear()
        t0 = time.time()
        timed_out = False
        try:
            out, tps, load_ms = runner.ask(model, task["prompt"], role, False)
        except (TimeoutError, socket.timeout):
            out, tps, load_ms, timed_out = "ERROR: timeout", 0.0, 0.0, True
        except OSError as e:
            entry.update(error=str(e), seconds=round(time.time() - t0, 1))
            log["calls"].append(entry)
            log_path.write_text(json.dumps(log, indent=2), encoding="utf-8")
            sys.exit(f"STOP: Ollama error at {model} {task['id']} run {run + 1}: {e}. "
                     f"No row written. Resume only when told: --resume {run_id}")
        seconds = round(time.time() - t0, 1)
        post_smi = runner.vram_nvidia_smi()
        gpu_delta = max(0, post_smi - baseline) if (post_smi is not None and baseline is not None) else None
        ps = runner.vram_from_ps(model)
        if timed_out:
            ok, detail, failure = False, None, "timeout"
            runner.unload_model(model)
        else:
            ok, detail = runner.check(task["check"], runner.strip_think(out))
            failure = "pass" if ok else "check_fail"
        store.save_run(
            db, hw_id, role_id=role["id"], role_file_hash=ROLE_HASH, model=model, model_digest=DIGESTS[model],
            task_id=task["id"], run=run, passed=ok, failure_type=failure, check_detail=detail,
            tps=round(tps, 1), load_ms=round(load_ms, 1), timed_out=timed_out,
            vram_used_mb=ps[0] if ps else None, temperature=role["runtime"]["temperature"], think=False,
            runner_commit=commit, driver_version=(hw.get("gpu") or {}).get("driver"), output=out,
            num_ctx=role["requires"]["min_context"], run_id=run_id, model_total_mb=ps[1] if ps else None,
            vram_gpu_mb=gpu_delta, sandbox=label,
        )
        r = last.get("response", {})
        entry.update(seconds=seconds, passed=ok, failure_type=failure, check_detail=detail, tps=round(tps, 1),
                     load_ms=round(load_ms, 1), done_reason=r.get("done_reason"), output_tokens=r.get("eval_count"),
                     prompt_tokens=r.get("prompt_eval_count"), options_sent=last.get("body", {}).get("options"),
                     think_sent=last.get("body", {}).get("think"), vram_gpu_mb=gpu_delta,
                     details=pipeline.run_details(model))
        log["calls"].append(entry)
        log_path.write_text(json.dumps(log, indent=2), encoding="utf-8")
        print(f"{k + 1:>2}/12 {task['id']:<20} r{run + 1} {model:<17} {'PASS' if ok else 'FAIL'} "
              f"{entry['done_reason'] or '-':<6} {entry['output_tokens'] or 0:>5} tok {seconds:>6.1f} s "
              f"smi {gpu_delta} [{(detail or failure)[:50]}]", flush=True)
    print(f"done  run_id {run_id}")


if __name__ == "__main__":
    main()
