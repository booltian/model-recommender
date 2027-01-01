#!/usr/bin/env python3
"""fit_check.py -- measure real VRAM when the picked models are loaded together.

Protocol (single num_ctx config, one config at a time):
  1. Record initial baseline nvidia-smi. All subsequent baselines must stay
     within 150 MiB of this value or the run ABORTS.
  2. Load model A solo -> delta_A, tok/s_A, unload (with ollama stop fallback),
     confirm baseline.
  3. Load model B solo -> delta_B, tok/s_B, unload (with ollama stop fallback),
     confirm baseline.
  4. Load A + B together -> combined delta, ollama ps PROCESSOR, tok/s_A and
     tok/s_B in combined state.
  5. Unload both (with ollama stop fallback); confirm baseline.

Usage:
    python3 fit_check.py --go --ctx 8192   [--models A B] [--baseline-tol 150]

Requires --go (AGENTS.md rule 11). Logs to runs/fit_check.log (gitignored).
Nothing written to results.db; no tracked files touched.
"""
import argparse
import json
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import recommend

OLLAMA_API = "http://127.0.0.1:11434"  # not localhost: it resolves to ::1 first and Ollama listens on IPv4 only (2 s fallback)
REGISTRY_PATH = Path("registry.yaml")
LOG_PATH = Path("runs/fit_check.log")
GENERATION_PROMPT = "List three primary colours."
GENERATION_TOKENS = 48
SETTLE_SECS = 2.0

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _require_go(args: argparse.Namespace) -> None:
    if not args.go:
        print(
            "ERROR: --go flag required before loading any model.\n"
            "Review this script, then run: python3 fit_check.py --go --ctx <N>",
            file=sys.stderr,
        )
        sys.exit(1)


def _nvidia_smi_mib() -> Optional[int]:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True,
        )
        return int(out.strip())
    except Exception:
        return None


def _ollama_ps_text() -> str:
    try:
        return subprocess.check_output(["ollama", "ps"], text=True)
    except Exception as exc:
        return f"(ollama ps failed: {exc})"


def _loaded_model_names(ps_text: str) -> list[str]:
    """Parse model names from `ollama ps` output (skip header line)."""
    names = []
    for line in ps_text.splitlines()[1:]:
        line = line.strip()
        if line:
            names.append(line.split()[0])
    return names


def _ollama_load(model: str, num_ctx: int) -> None:
    payload = json.dumps({
        "model": model,
        "prompt": "",
        "stream": False,
        "keep_alive": "10m",
        "options": {"num_ctx": num_ctx},
    }).encode()
    req = urllib.request.Request(
        f"{OLLAMA_API}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        resp.read()


def _ollama_keepalive_zero(model: str) -> None:
    """Ask Ollama to unload by setting keep_alive=0."""
    payload = json.dumps({
        "model": model,
        "prompt": "",
        "stream": False,
        "keep_alive": "0",
    }).encode()
    req = urllib.request.Request(
        f"{OLLAMA_API}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        resp.read()


def _ollama_stop(model: str) -> tuple[bool, str]:
    """Run `ollama stop <model>` as a hard-stop fallback. Returns (success, stderr)."""
    try:
        result = subprocess.run(
            ["ollama", "stop", model],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return result.returncode == 0, result.stderr.strip()
    except Exception as exc:
        return False, str(exc)


def _ollama_generate(model: str, num_ctx: int) -> dict:
    """Run a short generation; return response dict (includes eval_count, eval_duration)."""
    payload = json.dumps({
        "model": model,
        "prompt": GENERATION_PROMPT,
        "stream": False,
        "keep_alive": "10m",
        "options": {
            "num_ctx": num_ctx,
            "num_predict": GENERATION_TOKENS,
        },
    }).encode()
    req = urllib.request.Request(
        f"{OLLAMA_API}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read())


def _tps(resp: dict) -> Optional[float]:
    ec = resp.get("eval_count")
    ed = resp.get("eval_duration")
    if ec and ed and ed > 0:
        return round(ec / (ed / 1e9), 1)
    return None


def _parse_processor(ps_text: str, model: str) -> str:
    """Extract PROCESSOR field for a model from `ollama ps` output."""
    base = model.split(":")[0].lower()
    for line in ps_text.splitlines()[1:]:
        if base in line.lower() or model.lower() in line.lower():
            parts = line.split()
            for i, p in enumerate(parts):
                if "%" in p or p.upper() in ("CPU", "GPU"):
                    proc = p
                    if i + 1 < len(parts) and parts[i + 1].upper() in ("GPU", "CPU"):
                        proc = p + " " + parts[i + 1]
                    return proc
    return "?"


def _picks_from_registry() -> list[str]:
    """Validated picks (FINAL, no caveat) from the same reader recommend.py uses, one entry per model."""
    if not REGISTRY_PATH.exists():
        sys.exit(f"ERROR: {REGISTRY_PATH} not found")
    _lines, report, _code = recommend.build_report(REGISTRY_PATH)
    return list(dict.fromkeys(recommend.validated_picks(report).values()))


# ---------------------------------------------------------------------------
# Unload a model with ollama stop fallback; report VRAM release
# ---------------------------------------------------------------------------

def unload_model(
    model: str,
    initial_baseline: int,
    tolerance_mib: int,
    emit,
) -> tuple[Optional[int], bool]:
    """Unload one model. Returns (post-unload nvidia-smi MiB, baseline_ok)."""
    before = _nvidia_smi_mib()
    emit(f"  unloading {model} (keep_alive=0) ...")
    _ollama_keepalive_zero(model)
    time.sleep(SETTLE_SECS)

    ps1 = _ollama_ps_text()
    still_loaded = _loaded_model_names(ps1)
    emit(f"  ollama ps after keep_alive=0: {still_loaded if still_loaded else '(empty)'}")

    after1 = _nvidia_smi_mib()
    if model.split(":")[0].lower() in [m.split(":")[0].lower() for m in still_loaded] or \
       model.lower() in [m.lower() for m in still_loaded]:
        emit(f"  {model} still in ollama ps -- running `ollama stop {model}` ...")
        ok, err = _ollama_stop(model)
        time.sleep(SETTLE_SECS)
        ps2 = _ollama_ps_text()
        still_loaded2 = _loaded_model_names(ps2)
        emit(f"  ollama stop {'succeeded' if ok else 'failed: ' + err}")
        emit(f"  ollama ps after stop: {still_loaded2 if still_loaded2 else '(empty)'}")
        after2 = _nvidia_smi_mib()
    else:
        after2 = after1

    drift = (after2 - initial_baseline) if after2 is not None else None
    baseline_ok = drift is not None and abs(drift) <= tolerance_mib

    # Report gemma VRAM release explicitly
    is_gemma = "gemma" in model.lower()
    if is_gemma:
        emit(
            f"  gemma4:e4b VRAM release: before={before} MiB -> after={after2} MiB"
            f"  (delta {(after2 - before):+d} MiB)" if (before is not None and after2 is not None)
            else f"  gemma4:e4b VRAM release: before={before} MiB -> after={after2} MiB"
        )

    status = "OK" if baseline_ok else f"WARN drift={drift:+d} MiB"
    emit(f"  post-unload nvidia-smi: {after2} MiB  baseline={initial_baseline} MiB  [{status}]")
    return after2, baseline_ok


# ---------------------------------------------------------------------------
# Baseline check guard
# ---------------------------------------------------------------------------

def check_baseline(current_mib: Optional[int], initial_mib: int, tolerance_mib: int, emit) -> None:
    """Abort if current VRAM is more than tolerance_mib above the initial baseline."""
    if current_mib is None:
        emit("ERROR: nvidia-smi unavailable -- cannot verify baseline.")
        sys.exit(1)
    drift = current_mib - initial_mib
    if abs(drift) > tolerance_mib:
        emit(
            f"ABORT: current nvidia-smi ({current_mib} MiB) is {drift:+d} MiB from initial "
            f"baseline ({initial_mib} MiB), exceeds tolerance of {tolerance_mib} MiB. "
            "Restart Ollama and confirm nvidia-smi is near baseline before retrying."
        )
        sys.exit(1)
    emit(f"  baseline check OK: {current_mib} MiB (drift {drift:+d} MiB, tolerance {tolerance_mib} MiB)")


# ---------------------------------------------------------------------------
# Single-config measurement
# ---------------------------------------------------------------------------

def measure_config(
    model_a: str,
    model_b: str,
    num_ctx: int,
    tolerance_mib: int,
    log,
) -> dict:
    def emit(msg: str) -> None:
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        print(line, flush=True)
        log.write(line + "\n")
        log.flush()

    emit(f"=== num_ctx={num_ctx} ===")

    # --- initial baseline ---
    initial_baseline = _nvidia_smi_mib()
    if initial_baseline is None:
        emit("ERROR: nvidia-smi unavailable.")
        sys.exit(1)
    emit(f"initial baseline: {initial_baseline} MiB")

    # --- model A solo ---
    emit(f"loading {model_a} solo ...")
    _ollama_load(model_a, num_ctx)
    time.sleep(SETTLE_SECS)
    after_a_load = _nvidia_smi_mib()
    delta_a = (after_a_load - initial_baseline) if after_a_load is not None else None
    emit(f"  {model_a} delta: {delta_a:+d} MiB" if delta_a is not None else f"  {model_a} delta: ?")

    emit(f"  generating on {model_a} solo ...")
    resp_a_solo = _ollama_generate(model_a, num_ctx)
    tps_a_solo = _tps(resp_a_solo)
    emit(f"  tok/s solo: {tps_a_solo}")

    post_unload_a, baseline_ok_a = unload_model(model_a, initial_baseline, tolerance_mib, emit)
    if not baseline_ok_a:
        check_baseline(post_unload_a, initial_baseline, tolerance_mib, emit)

    # --- model B solo ---
    # Re-read baseline after model A unloaded (must be within tolerance of initial)
    pre_b = _nvidia_smi_mib()
    emit(f"pre-B baseline: {pre_b} MiB")
    check_baseline(pre_b, initial_baseline, tolerance_mib, emit)

    emit(f"loading {model_b} solo ...")
    _ollama_load(model_b, num_ctx)
    time.sleep(SETTLE_SECS)
    after_b_load = _nvidia_smi_mib()
    delta_b = (after_b_load - pre_b) if after_b_load is not None and pre_b is not None else None
    emit(f"  {model_b} delta: {delta_b:+d} MiB" if delta_b is not None else f"  {model_b} delta: ?")

    emit(f"  generating on {model_b} solo ...")
    resp_b_solo = _ollama_generate(model_b, num_ctx)
    tps_b_solo = _tps(resp_b_solo)
    emit(f"  tok/s solo: {tps_b_solo}")

    post_unload_b, baseline_ok_b = unload_model(model_b, initial_baseline, tolerance_mib, emit)
    if not baseline_ok_b:
        check_baseline(post_unload_b, initial_baseline, tolerance_mib, emit)

    # --- combined ---
    pre_combined = _nvidia_smi_mib()
    emit(f"pre-combined baseline: {pre_combined} MiB")
    check_baseline(pre_combined, initial_baseline, tolerance_mib, emit)

    emit(f"loading {model_a} + {model_b} together ...")
    _ollama_load(model_a, num_ctx)
    _ollama_load(model_b, num_ctx)
    time.sleep(SETTLE_SECS)
    after_combined = _nvidia_smi_mib()
    combined_delta = (after_combined - pre_combined) if after_combined is not None and pre_combined is not None else None
    emit(f"  combined delta from pre-combined baseline: {combined_delta:+d} MiB" if combined_delta is not None else "  combined delta: ?")

    ps_text = _ollama_ps_text()
    emit(f"ollama ps (combined):\n{ps_text.rstrip()}")
    proc_a = _parse_processor(ps_text, model_a)
    proc_b = _parse_processor(ps_text, model_b)
    emit(f"  PROCESSOR {model_a}: {proc_a}")
    emit(f"  PROCESSOR {model_b}: {proc_b}")

    emit(f"  generating on {model_a} (combined) ...")
    resp_a_comb = _ollama_generate(model_a, num_ctx)
    tps_a_comb = _tps(resp_a_comb)
    emit(f"  tok/s combined: {tps_a_comb}")

    emit(f"  generating on {model_b} (combined) ...")
    resp_b_comb = _ollama_generate(model_b, num_ctx)
    tps_b_comb = _tps(resp_b_comb)
    emit(f"  tok/s combined: {tps_b_comb}")

    # --- unload both ---
    for m in [model_a, model_b]:
        _, _ = unload_model(m, initial_baseline, tolerance_mib, emit)

    final = _nvidia_smi_mib()
    drift = (final - initial_baseline) if final is not None else None
    baseline_final_ok = drift is not None and abs(drift) <= tolerance_mib
    status = "OK" if baseline_final_ok else f"WARN drift={drift:+d} MiB"
    emit(f"final nvidia-smi: {final} MiB  baseline={initial_baseline} MiB  [{status}]")

    sum_solo = (delta_a + delta_b) if (delta_a is not None and delta_b is not None) else None
    diff = (combined_delta - sum_solo) if (combined_delta is not None and sum_solo is not None) else None

    return {
        "num_ctx": num_ctx,
        "initial_baseline": initial_baseline,
        "delta_a": delta_a,
        "delta_b": delta_b,
        "sum_solo": sum_solo,
        "combined_delta": combined_delta,
        "diff": diff,
        "proc_a": proc_a,
        "proc_b": proc_b,
        "tps_a_solo": tps_a_solo,
        "tps_a_comb": tps_a_comb,
        "tps_b_solo": tps_b_solo,
        "tps_b_comb": tps_b_comb,
        "baseline_final_ok": baseline_final_ok,
        "baseline_drift": drift,
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Measure real combined VRAM for a single num_ctx config."
    )
    parser.add_argument(
        "--go", action="store_true",
        help="Required: authorises Ollama model loads (AGENTS.md rule 11).",
    )
    parser.add_argument(
        "--ctx", type=int, required=True,
        metavar="N",
        help="num_ctx to test (single config per run, e.g. 8192, 16384, 32768).",
    )
    parser.add_argument(
        "--models", nargs=2, metavar=("MODEL_A", "MODEL_B"),
        help="Two models to measure (default: the recommender's validated picks: FINAL, no caveat).",
    )
    parser.add_argument(
        "--baseline-tol", type=int, default=150, metavar="MIB",
        help="Max allowed drift from initial baseline before ABORT (default: 150 MiB).",
    )
    args = parser.parse_args()

    _require_go(args)

    LOG_PATH.parent.mkdir(exist_ok=True)
    log = LOG_PATH.open("a", encoding="utf-8")
    ts = datetime.now(timezone.utc).isoformat()
    log.write(f"\n\n=== fit_check run {ts}  ctx={args.ctx} ===\n")

    if args.models:
        model_a, model_b = args.models
    else:
        picks = _picks_from_registry()
        if len(picks) < 2:
            sys.exit(
                f"ERROR: need 2 validated picks (FINAL, no caveat); found {picks}. "
                "Use --models to specify."
            )
        model_a, model_b = picks[0], picks[1]

    print(f"fit_check.py  --  ctx={args.ctx}  tol={args.baseline_tol} MiB")
    print(f"Models: A={model_a}  B={model_b}")
    print(f"Log: {LOG_PATH}")
    print()

    # Pre-flight: confirm nvidia-smi is available and near a clean baseline
    pre_run = _nvidia_smi_mib()
    if pre_run is None:
        sys.exit("ERROR: nvidia-smi not available.")
    print(f"Pre-run nvidia-smi: {pre_run} MiB")

    # Check nothing is already loaded
    ps_initial = _ollama_ps_text()
    loaded_now = _loaded_model_names(ps_initial)
    if loaded_now:
        print(f"WARNING: models already loaded at start: {loaded_now}")
        print("Consider restarting Ollama for a clean baseline.")
    print()

    result = measure_config(model_a, model_b, args.ctx, args.baseline_tol, log)

    # --- summary ---
    def fmv(v) -> str:
        return f"{v:+d} MiB" if v is not None else "?"

    print()
    print("=" * 70)
    print(f"RESULT  ctx={args.ctx}")
    print("=" * 70)
    print(f"  initial baseline:    {result['initial_baseline']} MiB")
    print(f"  {model_a:<26} solo delta:  {fmv(result['delta_a'])}")
    print(f"  {model_b:<26} solo delta:  {fmv(result['delta_b'])}")
    print(f"  sum of solo deltas:          {fmv(result['sum_solo'])}")
    print(f"  combined delta:              {fmv(result['combined_delta'])}")
    print(f"  overhead (combined-sum):     {fmv(result['diff'])}")
    print(f"  PROCESSOR {model_a}:  {result['proc_a']}")
    print(f"  PROCESSOR {model_b}:  {result['proc_b']}")
    print(f"  tok/s {model_a}:    solo={result['tps_a_solo']}  combined={result['tps_a_comb']}")
    print(f"  tok/s {model_b}:    solo={result['tps_b_solo']}  combined={result['tps_b_comb']}")
    print(f"  final baseline:      {'OK' if result['baseline_final_ok'] else 'WARN drift=' + str(result['baseline_drift']) + ' MiB'}")
    print("=" * 70)
    print(f"\nLog written to {LOG_PATH}")

    log.write("\n=== DONE ===\n")
    log.close()


if __name__ == "__main__":
    main()
