"""E19: would Bonsai (think off) as ladder step 2 help on real tasks? Pre-registered in NOTES_PIPELINE_HARNESS.md
("E19 Bonsai ladder step, pre-registration", section 36). Experiment only: no task folder, TASKS_LOG.md or
results.db is written (EXPERIMENTS_LOG convention); the record is C:/Claude/logs/e19_bonsai_ladder_<stamp>.json.

Tasks: the 20 normal-size tasks (section 32) whose qwen3.5:9b first call failed. Each gets ONE Bonsai think-off call,
as a ladder step would make it: start llama-server, check it, ask, stop it. step_s is measured from just before the
server start to just after it stops, so it includes the swap cost a real ladder step pays.
Server, request, extraction and sandbox are run_bonsai_hard_v3's (section 34), except the timeout: 300 s, the
real-task --timeout (section 32).

Decision (python experiments/run_e19_bonsai_ladder.py --analyze LOG, read-only):
  R = Bonsai passes on the 6 tasks the old ladder sent to a hand fix.
  T_old = sum of the old think-on step times (OLD, from the run-log timestamps).
  T_new = sum of Bonsai step_s + OLD time of every task Bonsai fails (think-on would still run there).
  ADOPT the ladder 9b think-off -> Bonsai think-off -> 9b think-on -> hand fix if R >= 2 or T_new < T_old.
ERROR (any request-path failure except a read timeout): stop; --resume LOG re-runs that task only when told.
A task with a second ERROR counts as a Bonsai FAIL with step_s = 300.
Needs --go, a clean tree and the committed pre-registration. Run from the project root on Windows.
"""
import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline  # noqa: E402
import runner  # noqa: E402
import sandbox  # noqa: E402
import run_bonsai_hard_v3 as rb  # noqa: E402
import run_coder_hard_v3 as v3  # noqa: E402

TASK_ROOT = Path("C:/Claude/pipeline_tasks")
TIMEOUT_S = 300
PREREG = "E19 Bonsai ladder step, pre-registration"
PREREG_FILE = "NOTES_PIPELINE_HARNESS.md"
# task -> (sha256[:16] of task.txt, of tests.py), read 2026-12-01; tests.py equal to the old ladder runs' tests_sha256.
PINS = {
    "work/mesh_bounds": ("378584a2eccf1c02", "57b32af952491fe7"),
    "work/uv_tile_coords": ("7f42f0582e8d714c", "d0a09a16f92938ee"),
    "work/linear_rgb_to_hex": ("0c0b681c5ca894f0", "7d641fcee9d6fcfb"),
    "work6/authorship_overlap": ("74888e94c69b46f9", "4b0a88190ba0b51c"),
    "work6/chunk_fixed": ("ed277a4b10cc31ac", "59cd305d2c90dd43"),
    "work6/chunk_sentences": ("9d4b151734bbd1f9", "8ac2fd1533246062"),
    "work6/exoplanet_counts": ("afc3f8925a324c23", "ae2ac5d930471254"),
    "work6/split_sections": ("28ac143ac9ede5d5", "e4f4f3549830bdf8"),
    "work7/inventory_add": ("25da899491eb6c5f", "5d6ad20ac0ae3878"),
    "work7/invoice_fields": ("67bfb2b0327e635c", "153548f1a87427bc"),
    "work8/damage_events": ("d7dd2c89e15a3b40", "da3588c353f8d3e3"),
    "work8/leaderboard_ranks": ("8494c17cebcdb943", "a78e6a2ca8b28197"),
    "work8/mirror_names": ("e6ab098cce51bd79", "53db8202332ce928"),
    "work8/onboarding_risk_tier": ("02c10ef46d81a307", "1150825fb5e9d95f"),
    "work9/bounce_keys": ("75a3ab7181e9714f", "d4f05cdfbfb01611"),
    "work9/lod_targets": ("ea9589a63ccf3580", "44eca1e732ac7063"),
    "work9/nonzero_columns": ("e4986c0d455375e6", "5d031d83df34d3f0"),
    "work9/parse_chat_command": ("caef7fb7288ad601", "e6bc70ad6fc91687"),
    "work9/resolve_base_url": ("4d7b9b72be0a9cc9", "62c7bc7c45938c82"),
    "work9/smelt_plan": ("0d9fa38b28e4802c", "b68db7e28177af22"),
}
# Old ladder step 2 (qwen3.5:9b think-on 16K): seconds between the first call's and the escalation's run-log
# timestamps (runs/pipeline/*.json), and whether it passed.
OLD = {
    "work/mesh_bounds": (200.0, True), "work/uv_tile_coords": (135.2, True), "work/linear_rgb_to_hex": (139.9, True),
    "work6/authorship_overlap": (60.9, True), "work6/chunk_fixed": (116.6, False),
    "work6/chunk_sentences": (391.7, False), "work6/exoplanet_counts": (293.8, True),
    "work6/split_sections": (308.3, True), "work7/inventory_add": (374.4, False),
    "work7/invoice_fields": (232.3, True), "work8/damage_events": (226.0, True),
    "work8/leaderboard_ranks": (57.6, True), "work8/mirror_names": (150.6, True),
    "work8/onboarding_risk_tier": (330.1, True), "work9/bounce_keys": (30.6, False),
    "work9/lod_targets": (128.8, True), "work9/nonzero_columns": (231.0, True),
    "work9/parse_chat_command": (113.7, False), "work9/resolve_base_url": (258.3, False),
    "work9/smelt_plan": (348.4, True),
}
HAND_FIX = {t for t, (_s, ok) in OLD.items() if not ok}


def sha16(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def pin_problems() -> list:
    out = []
    for t, (task_sha, tests_sha) in PINS.items():
        d = TASK_ROOT / t
        if sha16(d / "task.txt") != task_sha or sha16(d / "tests.py") != tests_sha:
            out.append(t)
    return out


def ladder_role() -> dict:
    """roles/coder.yaml as the ladder loads it, think off, with the real-task timeout."""
    role = yaml.safe_load(pipeline.CODER_ROLE_PATH.read_text(encoding="utf-8"))
    role["runtime"] = {**role["runtime"], "think": False, "timeout_s": TIMEOUT_S}
    assert role["requires"]["min_context"] == rb.NUM_CTX and role["runtime"]["temperature"] == 0.2
    return role


def server_pins_problem() -> Optional[str]:
    """rb.start_block's file checks, once per run (the sha256 checks are not part of any step's time)."""
    stamp = (rb.BONSAI / "bin/cuda/.llama_release").read_text(encoding="utf-8-sig").strip()
    if stamp != rb.RELEASE_STAMP:
        return f"release stamp {stamp!r}"
    if rb.sha256_file(rb.SERVER) != rb.SERVER_SHA256:
        return "llama-server.exe sha256 differs"
    if rb.sha256_file(rb.GGUF) != rb.GGUF_SHA256:
        return "model file sha256 differs"
    return None


def one_step(task_id: str, role: dict, log_dir: Path, run_id: str) -> dict:
    """Start the server, check it, ask once, stop it. Raises on ERROR (with the server stopped)."""
    d = TASK_ROOT / task_id
    prompt = pipeline.build_prompt(d.joinpath("task.txt").read_text(encoding="utf-8"))
    tests = d.joinpath("tests.py").read_text(encoding="utf-8")
    loaded = rb.ollama_loaded()
    if loaded:
        raise RuntimeError(f"Ollama has models loaded: {loaded}")
    t0 = time.time()
    before = runner.vram_nvidia_smi()
    proc = rb.start_server(log_dir / f"e19_{run_id}_server.log")
    try:
        problem = rb.wait_healthy(proc)
        after = runner.vram_nvidia_smi()
        load_s = round(time.time() - t0, 1)
        if not problem and (before is None or after is None or after - before < rb.GGUF.stat().st_size // rb.MIB):
            problem = f"VRAM delta {before} -> {after} MiB below the model file size (not all on GPU)"
        if not problem:
            problem, _text = rb.rendered_prompt_problem(role)
        if problem:
            raise RuntimeError(problem)
        r, call_s, timed_out = rb.ask({"prompt": prompt}, role)
    finally:
        rb.stop_server(proc)
    step_s = round(time.time() - t0, 1)
    p = rb.parse_response(r)
    target = pipeline.target_name(prompt)
    code = pipeline.extract_code(runner.strip_think(p["answer"]), target)
    check = None if timed_out else pipeline.run_tests(code, tests)
    ok, failure = v3.outcome(p["answer"], code, target, check, timed_out)
    return {"task": task_id, "passed": ok, "failure_type": failure, "detail": check["detail"] if check else None,
            "step_s": step_s, "load_s": load_s, "call_s": call_s, "finish_reason": p["finish_reason"],
            "output_tokens": p["output_tokens"], "reasoning_chars": len(p["reasoning"]), "tps": p["tps"],
            "vram_before_mib": before, "vram_after_load_mib": after, "code": code, "answer": p["answer"],
            "at": datetime.now(timezone.utc).isoformat()}


def decide(results: dict) -> dict:
    """results[task] = {"passed": bool, "step_s": float} for all 20 tasks."""
    missing = sorted(set(OLD) - set(results))
    if missing:
        sys.exit(f"ERROR: no result for {len(missing)} tasks, e.g. {missing[:3]}")
    t_old = sum(s for s, _ok in OLD.values())
    t_new = sum(results[t]["step_s"] + (0.0 if results[t]["passed"] else OLD[t][0]) for t in OLD)
    rescued = sorted(t for t in HAND_FIX if results[t]["passed"])
    passed = sorted(t for t in OLD if results[t]["passed"])
    old_solved = {t for t, (_s, ok) in OLD.items() if ok}
    adopt = len(rescued) >= 2 or t_new < t_old
    return {"bonsai_passes": len(passed), "of": len(OLD), "passed": passed, "rescued_hand_fix": rescued,
            "R": len(rescued), "T_old_s": round(t_old, 1), "T_new_s": round(t_new, 1),
            "ladder_solved_old": len(old_solved), "ladder_solved_new": len(old_solved | set(passed)),
            "bonsai_failed_where_think_on_passed": sorted(old_solved - set(passed)),
            "adopt": adopt,
            "decision": ("ADOPT: 9b think-off -> Bonsai think-off -> 9b think-on -> hand fix" if adopt
                         else "KEEP: 9b think-off -> 9b think-on -> hand fix")}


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
    bad = pin_problems()
    if bad:
        sys.exit(f"ERROR: task files differ from the pins: {bad}")
    problem = server_pins_problem()
    if problem:
        sys.exit(f"ERROR: {problem}")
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
        log_path = v3.LOGS / f"e19_bonsai_ladder_{stamp}.json"
        log = {"run_id": stamp, "start_commit": v3.head_sha(), "sandbox": label, "model": rb.MODEL_LABEL,
               "server_args": rb.SERVER_ARGS, "timeout_s": TIMEOUT_S, "results": [], "errors": [],
               "errored_twice": []}
    save = lambda: log_path.write_text(json.dumps(log, indent=2), encoding="utf-8")  # noqa: E731
    save()
    print(f"E19 run {log['run_id']}  sandbox {label}  log {log_path}", flush=True)
    done = {e["task"] for e in log["results"]} | set(log["errored_twice"])
    for i, t in enumerate(OLD, start=1):
        if t in done:
            continue
        try:
            e = one_step(t, role, v3.LOGS, log["run_id"])
        except Exception as ex:   # read timeouts are not here: rb.ask returns them as timed_out (FAIL)
            err = f"{type(ex).__name__}: {ex}"
            log["errors"].append({"task": t, "error": err, "at": datetime.now(timezone.utc).isoformat()})
            if sum(1 for x in log["errors"] if x["task"] == t) >= 2:
                log["errored_twice"].append(t)
            save()
            sys.exit(f"STOP: ERROR at {t}: {err}. Resume only when told: --go --resume {log_path}")
        log["results"].append(e)
        save()
        print(f"{i:>2}/20 {t:<28} {'PASS' if e['passed'] else 'FAIL'} {e['failure_type']:<10} "
              f"{e['output_tokens'] or 0:>5} tok  step {e['step_s']:>6.1f} s (load {e['load_s']} s)  "
              f"old think-on {OLD[t][0]:>6.1f} s {'PASS' if OLD[t][1] else 'FAIL'}", flush=True)
    print(f"done. Analyze: python experiments/run_e19_bonsai_ladder.py --analyze {log_path}")
    return analyze(log_path)


if __name__ == "__main__":
    sys.exit(main())
