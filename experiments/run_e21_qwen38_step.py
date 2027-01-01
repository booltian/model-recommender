"""E21: would Qwen3.8-27B UD-IQ3_XXS (think off, plain Ollama) as ladder step 3, before 9b think-on, help on the real
tasks Bonsai failed in E19? Pre-registered in NOTES_PIPELINE_HARNESS.md ("E21 qwen3.8 ladder step, pre-registration",
section 41). Experiment only: no task folder, TASKS_LOG.md or results.db is written; the record is
C:/Claude/logs/e21_qwen38_step_<stamp>.json.

Tasks: the 4 E19 tasks where Bonsai failed (TASKS). One call each, as a ladder step would make it after Bonsai's
server has stopped: every Ollama model is unloaded first (not timed), then step_s runs from just before the request
(so it includes loading the 11 GB model) to the response. Request: pipeline.ask_full, the same /api/chat body as
the coder pick's, with roles/coder.yaml think off, temperature 0.2, num_ctx 8192 and the real-task timeout 300 s.
Code: pipeline.extract_code, tests: pipeline.run_tests (sandbox), outcome classes as run_coder_hard_v3.outcome.

Checks, ERROR (stop) if any fails: Ollama version, model digest, and after each call the model 100% on the GPU
(size_vram == size, exact bytes) and no thinking text. A read timeout is a FAIL with step_s = 300.

Decision (--analyze LOG, read-only): with Qwen3.8 inserted before 9b think-on, a task's time is Qwen's step_s plus,
if Qwen fails, the old think-on time (think-on still runs). T_new = sum of that; T_old = the old think-on times
(e19.OLD) of the 4 tasks = 1169.1 s. ADOPT the ladder 9b -> Bonsai -> Qwen3.8 -> 9b think-on -> hand fix if
T_new < T_old; otherwise KEEP. Solves cannot go down by construction (think-on still runs after a Qwen FAIL).
Needs --go, a clean tree and the committed pre-registration. Run from the project root on Windows.
"""
import argparse
import json
import socket
import sys
import time
import urllib.error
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
import run_bonsai_hard_v3 as rb  # noqa: E402
import run_coder_hard_v3 as v3  # noqa: E402
import run_e19_bonsai_ladder as e19  # noqa: E402
import run_qwen38_hard_v3 as rq  # noqa: E402

TASKS = ["work7/invoice_fields", "work8/onboarding_risk_tier", "work9/resolve_base_url", "work9/smelt_plan"]
TIMEOUT_S = 300
PREREG = "E21 qwen3.8 ladder step, pre-registration"
PREREG_FILE = "NOTES_PIPELINE_HARNESS.md"


def ladder_role() -> dict:
    role = yaml.safe_load(pipeline.CODER_ROLE_PATH.read_text(encoding="utf-8"))
    role["runtime"] = {**role["runtime"], "think": False, "timeout_s": TIMEOUT_S}
    assert role["requires"]["min_context"] == 8192 and role["runtime"]["temperature"] == 0.2
    return role


def unload_all() -> None:
    for name in rb.ollama_loaded():
        runner.unload_model(name)
    runner.wait_for_unload()
    if rb.ollama_loaded():
        raise RuntimeError(f"Ollama still has models loaded: {rb.ollama_loaded()}")


def one_step(task_id: str, role: dict) -> dict:
    d = e19.TASK_ROOT / task_id
    prompt = pipeline.build_prompt(d.joinpath("task.txt").read_text(encoding="utf-8"))
    tests = d.joinpath("tests.py").read_text(encoding="utf-8")
    unload_all()
    t0 = time.time()
    timed_out = False
    try:
        r = pipeline.ask_full(rq.TAG, prompt, role, False)
    except urllib.error.URLError:
        raise
    except (TimeoutError, socket.timeout):
        r, timed_out = {"content": "", "thinking": "", "output_tokens": None, "tps": 0.0, "done_reason": "timeout"}, True
    step_s = round(time.time() - t0, 1) if not timed_out else float(TIMEOUT_S)
    if (r.get("thinking") or "").strip():
        raise RuntimeError(f"{len(r['thinking'])} chars of thinking text with think=false")
    ps = v3.ps_bytes(rq.TAG)
    if not timed_out and not v3.fully_on_gpu(ps):
        raise RuntimeError(f"{rq.TAG} not 100% on the GPU (size_vram, size bytes = {ps})")
    target = pipeline.target_name(prompt)
    code = pipeline.extract_code(runner.strip_think(r["content"]), target)
    check = None if timed_out else pipeline.run_tests(code, tests)
    ok, failure = v3.outcome(r["content"], code, target, check, timed_out)
    return {"task": task_id, "passed": ok, "failure_type": failure, "detail": check["detail"] if check else None,
            "step_s": step_s, "load_ms": r.get("load_ms"), "output_tokens": r.get("output_tokens"),
            "tps": round(r.get("tps") or 0.0, 1), "done_reason": r.get("done_reason"), "size_vram_and_size": ps,
            "vram_gpu_mb": runner.vram_nvidia_smi(), "code": code, "answer": r["content"],
            "at": datetime.now(timezone.utc).isoformat()}


def decide(results: dict) -> dict:
    missing = sorted(set(TASKS) - set(results))
    if missing:
        sys.exit(f"ERROR: no result for {missing}")
    t_old = sum(e19.OLD[t][0] for t in TASKS)
    t_new = sum(results[t]["step_s"] + (0.0 if results[t]["passed"] else e19.OLD[t][0]) for t in TASKS)
    passed = sorted(t for t in TASKS if results[t]["passed"])
    old_passed = {t for t in TASKS if e19.OLD[t][1]}
    adopt = t_new < t_old
    return {"qwen_passes": len(passed), "of": len(TASKS), "passed": passed,
            "rescued_hand_fix": sorted(set(passed) - old_passed), "T_old_s": round(t_old, 1),
            "T_new_s": round(t_new, 1), "solved_old": len(old_passed), "solved_new": len(old_passed | set(passed)),
            "adopt": adopt,
            "decision": ("ADOPT: 9b think-off -> Bonsai -> Qwen3.8 IQ3 think-off -> 9b think-on -> hand fix" if adopt
                         else "KEEP: 9b think-off -> Bonsai -> 9b think-on -> hand fix")}


def analyze(log_path: Path) -> int:
    log = json.loads(log_path.read_text(encoding="utf-8"))
    results = {e["task"]: e for e in log["results"]}
    for t in log.get("errored_twice", []):
        results[t] = {"passed": False, "step_s": float(TIMEOUT_S)}
    print(json.dumps(decide(results), indent=2))
    return 0


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--resume", type=Path, metavar="LOG")
    ap.add_argument("--analyze", type=Path, metavar="LOG")
    args = ap.parse_args(argv)
    if args.analyze:
        return analyze(args.analyze)
    if not args.go:
        sys.exit("ERROR: no model called. Add --go to run.")
    runner._check_git_dirty()
    if PREREG not in v3._git("show", f"HEAD:{PREREG_FILE}").stdout:
        sys.exit(f"ERROR: the pre-registration is not in the committed {PREREG_FILE}")
    problem = rb.pipeline_unchanged_since(rb.BASE_COMMIT, Path(pipeline.__file__).read_text(encoding="utf-8"))
    if problem:
        sys.exit(f"ERROR: {problem}")
    bad = [t for t in e19.pin_problems() if t in TASKS]
    if bad:
        sys.exit(f"ERROR: task files differ from the pins: {bad}")
    version = hardware._ollama_version()
    if version != rq.OLLAMA_VERSION:
        sys.exit(f"ERROR: Ollama version {version!r}, expected {rq.OLLAMA_VERSION}")
    digest = (runner.model_digests().get(rq.TAG) or "")[:12]
    if digest != rq.DIGEST:
        sys.exit(f"ERROR: {rq.TAG} digest {digest!r}, expected {rq.DIGEST}")
    role = ladder_role()
    label = sandbox.preflight("windows")
    if args.resume:
        log_path = args.resume
        log = json.loads(log_path.read_text(encoding="utf-8"))
        if log.get("start_commit") != v3.head_sha():
            sys.exit("ERROR: HEAD differs from the run's start commit; not resuming. No model called.")
        log.setdefault("resumed_at", []).append(datetime.now(timezone.utc).isoformat())
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        log_path = v3.LOGS / f"e21_qwen38_step_{stamp}.json"
        log = {"run_id": stamp, "start_commit": v3.head_sha(), "sandbox": label, "model": rq.TAG,
               "digest": rq.DIGEST, "timeout_s": TIMEOUT_S, "results": [], "errors": [], "errored_twice": []}
    save = lambda: log_path.write_text(json.dumps(log, indent=2), encoding="utf-8")  # noqa: E731
    save()
    print(f"E21 run {log['run_id']}  sandbox {label}  log {log_path}", flush=True)
    done = {e["task"] for e in log["results"]} | set(log["errored_twice"])
    for i, t in enumerate(TASKS, start=1):
        if t in done:
            continue
        try:
            e = one_step(t, role)
        except Exception as ex:
            err = f"{type(ex).__name__}: {ex}"
            log["errors"].append({"task": t, "error": err, "at": datetime.now(timezone.utc).isoformat()})
            if sum(1 for x in log["errors"] if x["task"] == t) >= 2:
                log["errored_twice"].append(t)
            save()
            sys.exit(f"STOP: ERROR at {t}: {err}. Resume only when told: --go --resume {log_path}")
        log["results"].append(e)
        save()
        print(f"{i}/4 {t:<28} {'PASS' if e['passed'] else 'FAIL'} {e['failure_type']:<10} "
              f"{e['output_tokens'] or 0:>5} tok  step {e['step_s']:>6.1f} s   old think-on "
              f"{e19.OLD[t][0]:>6.1f} s {'PASS' if e19.OLD[t][1] else 'FAIL'}", flush=True)
    for name in rb.ollama_loaded():
        runner.unload_model(name)
    print(f"done. Analyze: python experiments/run_e21_qwen38_step.py --analyze {log_path}")
    return analyze(log_path)


if __name__ == "__main__":
    sys.exit(main())
