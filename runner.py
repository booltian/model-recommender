#!/usr/bin/env python3
"""Role runner: score local Ollama models against a role file.

Usage:
    pip install pyyaml
    python runner.py roles/coder.yaml qwen2.5-coder:7b qwen3.5:9b
    python runner.py roles/coder.yaml qwen3.5:9b --runs 1 --no-think

Every model call and check result is stored in runs/results.db (SQLite).
Ranking uses task-level Wilson 95% CIs (n = tasks, not runs).
"""
import argparse
import hashlib
import json
import re
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yaml

import hardware
import sandbox
import store

OLLAMA = "http://localhost:11434"


# ---- Ollama helpers ----------------------------------------------------

def _post(path: str, body: dict, timeout: int) -> dict:
    req = urllib.request.Request(
        OLLAMA + path, json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _get(path: str, timeout: int = 10) -> dict:
    with urllib.request.urlopen(OLLAMA + path, timeout=timeout) as r:
        return json.load(r)


def model_digests() -> dict[str, str]:
    """model name → digest (truncated to 12 hex chars)."""
    models = _get("/api/tags")["models"]
    return {m["name"]: m["digest"][:12] for m in models}


def vram_nvidia_smi() -> Optional[int]:
    """Read current GPU memory used (MiB) via nvidia-smi. Returns None if unavailable."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0:
            line = result.stdout.strip().split("\n")[0].strip()
            return int(line)
        return None
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError):
        return None


def unload_model(model: str) -> None:
    """Ask Ollama to unload a model immediately (keep_alive=0 on a lightweight request)."""
    try:
        _post("/api/generate", {"model": model, "keep_alive": 0, "prompt": "", "stream": False},
              timeout=15)
    except Exception:
        pass


def wait_for_unload(timeout_s: float = 15.0, stable_window_s: float = 1.5) -> Optional[int]:
    """Poll nvidia-smi after unload until GPU memory stops dropping; return stable baseline MiB.

    Without this, reading the baseline immediately after unload_model() can catch memory
    still being freed, making the baseline too high and the delta too small.
    """
    prev = vram_nvidia_smi()
    if prev is None:
        return None
    stable_since = time.monotonic()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        time.sleep(0.5)
        curr = vram_nvidia_smi()
        if curr is None:
            return prev
        if prev - curr > 100:  # still dropping by >100 MiB; reset stable window
            stable_since = time.monotonic()
        elif time.monotonic() - stable_since >= stable_window_s:
            return curr  # stable for long enough
        prev = curr
    return prev  # timed out — use last known reading


def vram_from_ps(model: str) -> Optional[tuple[int, int]]:
    """Return (size_vram_mb, model_total_mb) from /api/ps, or None if not loaded.

    size_vram_mb   = GPU VRAM used (size_vram field)
    model_total_mb = total bytes loaded on CPU + GPU (size field)
    If size_vram_mb < model_total_mb * 0.95, the model is CPU-offloaded.
    """
    try:
        data = _get("/api/ps", timeout=5)
        for m in data.get("models", []):
            if m.get("name") == model or m.get("model") == model:
                size_vram = m.get("size_vram", 0) // (1024 * 1024)
                size_total = m.get("size", 0) // (1024 * 1024)
                return size_vram, size_total
    except OSError:
        pass
    return None


def _requires_dict(role: dict) -> dict:
    """Return role['requires'] as a dict, tolerating list / None / missing."""
    r = role.get("requires")
    return r if isinstance(r, dict) else {}


def ask(model: str, prompt: str, role: dict, think: Optional[bool]):
    rt = role.get("runtime", {})
    body = {
        "model": model,
        "stream": False,
        "messages": [{"role": "user", "content": prompt}],
        "options": {
            "temperature": rt.get("temperature", 0.2),
            "num_ctx": _requires_dict(role).get("min_context", 8192),
        },
    }
    if think is not None:
        body["think"] = think
    r = _post("/api/chat", body, rt.get("timeout_s", 120))
    dur = r.get("eval_duration", 0) / 1e9
    tps = r.get("eval_count", 0) / dur if dur else 0.0
    load_ms = r.get("load_duration", 0) / 1e6
    return r["message"]["content"], tps, load_ms


# ---- metadata helpers --------------------------------------------------

def _check_git_dirty(allow_dirty: bool = False) -> None:
    """Refuse to start a scored run if the working tree has uncommitted changes.

    Pass allow_dirty=True (--allow-dirty CLI flag) to override; a warning is
    printed so the dirty commit hash is still visible in runner_commit output.
    """
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode != 0 or not result.stdout.strip():
            return
        msg = (
            "Working tree has uncommitted changes — run_id will be stamped "
            f"'<hash>-dirty' and results may not be reproducible:\n{result.stdout.strip()}"
        )
        if allow_dirty:
            print(f"WARNING (--allow-dirty): {msg}", file=sys.stderr)
        else:
            print(
                f"ERROR: {msg}\n"
                "Commit or stash changes before running, or pass --allow-dirty to override.",
                file=sys.stderr,
            )
            sys.exit(1)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass  # git unavailable; skip check


def hash_file(path: Path) -> str:
    """SHA256 hex digest (first 16 chars) of a file's contents."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def git_commit() -> Optional[str]:
    """Return short git hash, appending '-dirty' if the working tree has changes."""
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
        if sha.returncode != 0:
            return None
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True, text=True, timeout=5,
        )
        suffix = "-dirty" if dirty.stdout.strip() else ""
        return sha.stdout.strip() + suffix
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None


def _runner_last_commit() -> Optional[str]:
    """Return the short hash of the last commit that touched runner.py."""
    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%h", "--", "runner.py"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return None


def _tasks_sha(tasks: list) -> str:
    """SHA256[:16] of the canonical JSON representation of the embedded task list."""
    return hashlib.sha256(
        json.dumps(tasks, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:16]


def _check_role_guards(role: dict) -> None:
    """Verify task_sha, tasks_sha, and runner_commit guards declared in role requires.

    Fields absent in requires → check skipped (existing roles unaffected).
    Any mismatch → sys.exit(1).
    """
    req = _requires_dict(role)

    task_file_rel = req.get("task_file")
    task_sha_expected = req.get("task_sha")
    if task_file_rel and task_sha_expected:
        task_path = Path(task_file_rel)
        if not task_path.exists():
            print(f"ERROR guard: task_file not found: {task_file_rel}", file=sys.stderr)
            sys.exit(1)
        actual = hash_file(task_path)
        if actual != task_sha_expected:
            print(f"ERROR guard: task_file sha mismatch for {task_file_rel}", file=sys.stderr)
            print(f"  expected: {task_sha_expected}", file=sys.stderr)
            print(f"  actual:   {actual}", file=sys.stderr)
            sys.exit(1)

    tasks_sha_expected = req.get("tasks_sha")
    if tasks_sha_expected is not None:
        actual = _tasks_sha(role.get("tasks", []))
        if str(actual) != str(tasks_sha_expected):
            print(f"ERROR guard: embedded tasks sha mismatch", file=sys.stderr)
            print(f"  expected: {tasks_sha_expected}", file=sys.stderr)
            print(f"  actual:   {actual}", file=sys.stderr)
            sys.exit(1)

    runner_commit_expected = req.get("runner_commit")
    if runner_commit_expected is not None:
        actual = _runner_last_commit()
        if str(actual) != str(runner_commit_expected):
            print(f"ERROR guard: runner.py commit mismatch", file=sys.stderr)
            print(f"  expected: {runner_commit_expected}", file=sys.stderr)
            print(f"  actual:   {actual}", file=sys.stderr)
            sys.exit(1)


def _reserve_verdict(passes: int, total: int, confirmed_min: int = 9, inconclusive_min: int = 6) -> str:
    """Return CONFIRMED / INCONCLUSIVE / DISCONFIRMED for a reserve-stage result.

    Defaults (9/6) are the original critic thresholds.  Pass explicit values
    for roles that pre-registered different thresholds (e.g. planner_v2: 5/3).
    """
    if passes >= confirmed_min:
        return "CONFIRMED"
    if passes >= inconclusive_min:
        return "INCONCLUSIVE"
    return "DISCONFIRMED"


def _check_reserve_declared_pick(role: dict, db) -> Optional[dict]:
    """Gate a reserve role on registry.yaml declared_pick + DB cross-check.

    Returns the declared_pick value (dict or str) if the role is a reserve and
    the check passes.  Returns None if the role is not a reserve role.
    Calls sys.exit(1) if the reserve check fails.

    Pass db=None to skip the DB cross-check (--dry-run mode).
    """
    req = _requires_dict(role)
    reserve_for = req.get("reserve_for")
    if not reserve_for:
        return None

    reg_path = Path("registry.yaml")
    if not reg_path.exists():
        print(f"ERROR reserve: registry.yaml not found", file=sys.stderr)
        sys.exit(1)
    reg = yaml.safe_load(reg_path.read_text(encoding="utf-8"))
    role_entry = (reg.get("roles") or {}).get(reserve_for)
    if role_entry is None:
        print(f"ERROR reserve: role '{reserve_for}' not found in registry.yaml", file=sys.stderr)
        sys.exit(1)
    declared = role_entry.get("declared_pick")
    if not declared:
        print(
            f"ERROR reserve: no declared_pick for role '{reserve_for}' in registry.yaml\n"
            f"  Complete stages main_think_off and main_think_on, then record the pick "
            f"in registry.yaml before running the reserve stage.",
            file=sys.stderr,
        )
        sys.exit(1)

    if db is not None:
        pick_model = declared if isinstance(declared, str) else declared.get("model")
        pick_think = declared.get("think") if isinstance(declared, dict) else None
        n_expected = role_entry.get("n_tasks_expected", 30)
        if pick_think is not None:
            row_count = db.execute(
                "SELECT COUNT(DISTINCT task_id) FROM run_logs "
                "WHERE role_id=? AND model=? AND think=? AND is_stub=0",
                (reserve_for, pick_model, int(pick_think)),
            ).fetchone()[0]
        else:
            row_count = db.execute(
                "SELECT COUNT(DISTINCT task_id) FROM run_logs WHERE role_id=? AND model=? AND is_stub=0",
                (reserve_for, pick_model),
            ).fetchone()[0]
        if row_count < n_expected:
            think_str = f" (think={pick_think})" if pick_think is not None else ""
            print(
                f"ERROR reserve: declared pick '{pick_model}'{think_str} has only "
                f"{row_count}/{n_expected} distinct tasks in DB for role '{reserve_for}'.\n"
                f"  Complete the main-stage run before running reserve.",
                file=sys.stderr,
            )
            sys.exit(1)

    return declared


# ---- check -------------------------------------------------------------

def strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def extract_code(text: str) -> str:
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, re.S)
    return m.group(1) if m else text


def extract_json(text: str) -> str:
    m = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    if m:
        return m.group(1).strip()
    m = re.search(r'(\{[\s\S]*\}|\[[\s\S]*\])', text)
    return m.group(1) if m else text


def _evidence_term_matches(term: str, text: str) -> bool:
    """Return True iff term appears in text NOT preceded by [a-z0-9_].

    Uses a regex lookbehind so that e.g. 'entity' in 'identity' does not
    match (the 'd' before 'entity' is an [a-z] char).  The check is
    case-insensitive; both term and text should already be lowercased by
    the caller, but the function lowercases both defensively.
    """
    pattern = r"(?<![a-z0-9_])" + re.escape(term.lower())
    return bool(re.search(pattern, text.lower()))


def _plan_normalize(text: str) -> str:
    """Normalize plan text for plan_check_v2: lowercase, replace _ and - with spaces."""
    return re.sub(r"[_\-]", " ", text.lower())


def _plan_term_matches(term: str, norm_text: str) -> bool:
    """Match term against pre-normalized plan text (plan_check_v2 only).

    norm_text must already be lowercased with _ and - replaced by spaces
    (use _plan_normalize).  A term ending in * matches the prefix with any
    alphanumeric suffix.  Word boundary (lookbehind (?<![a-z0-9])) on the
    left side; right-side boundary applied for exact terms only.
    """
    t = term.lower()
    if t.endswith("*"):
        prefix = t[:-1]
        pattern = r"(?<![a-z0-9])" + re.escape(prefix) + r"[a-z0-9]*"
    else:
        pattern = r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])"
    return bool(re.search(pattern, norm_text))


def check(spec: dict, output: str) -> tuple[bool, str]:
    """Return (passed, detail_string)."""
    kind = spec["type"]

    if kind == "python_tests":
        # Model-written code runs only inside a sandbox (rule 2); sandbox.py picks the backend.
        program = extract_code(output) + "\n\n" + spec["tests"] + "\n"
        returncode, _stdout, stderr, timed_out = sandbox.run_python(program, timeout_s=10)
        if timed_out:
            return False, "check timeout (10s)"
        if returncode == 0:
            return True, "exit 0"
        first_err = stderr.strip().splitlines()[-1] if stderr.strip() else ""
        return False, f"exit {returncode}: {first_err[:120]}"

    if kind == "regex":
        m = re.search(spec["pattern"], output, re.S)
        if m:
            return True, f"matched: {m.group(0)[:80]!r}"
        return False, "no match"

    if kind == "plan_check":
        raw = extract_json(strip_think(output))
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as e:
            return False, f"json parse error: {e}"
        schema = spec.get("schema", {})
        root_key = schema.get("root_key", "steps")
        items = (data.get(root_key) if isinstance(data, dict)
                 else (data if isinstance(data, list) else None))
        if not isinstance(items, list):
            return False, f"root key '{root_key}' missing or not a list"
        min_items = schema.get("min_items", 1)
        if len(items) < min_items:
            return False, f"only {len(items)} items, need {min_items}"
        for item in items:
            if not isinstance(item, dict):
                return False, "item is not a dict"
            for field in schema.get("item_required", []):
                if field not in item:
                    return False, f"item missing field '{field}'"
        full_text = json.dumps(data).lower()
        for kw in spec.get("required_keywords", []):
            if kw.lower() not in full_text:
                return False, f"missing keyword '{kw}'"
        return True, "ok"

    if kind == "critic_check":
        raw = extract_json(strip_think(output))
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as e:
            return False, f"json parse error: {e}"
        expected = spec.get("expected_verdict", "fail")
        got = data.get("verdict", "").lower()
        if got != expected:
            return False, f"verdict mismatch: got '{got}' expected '{expected}'"
        if expected == "fail":
            full_text = json.dumps(data).lower()
            for kw in spec.get("required_keywords", []):
                if kw.lower() not in full_text:
                    return False, f"missing keyword '{kw}'"
        return True, f"verdict={expected} ok"

    if kind == "critic_check_v2":
        raw = extract_json(strip_think(output))
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as e:
            return False, json.dumps({"verdict_ok": False, "evidence_ok": None, "error": str(e)})
        expected = spec.get("expected_verdict", "fail")
        got = data.get("verdict", "").lower()
        verdict_ok = (got == expected)
        evidence_ok = None
        if expected == "fail":
            full_text = json.dumps(data).lower()
            evidence_ok = any(
                _evidence_term_matches(term, full_text)
                for term in spec.get("evidence_any_of", [])
            )
        detail = json.dumps({"verdict_ok": verdict_ok, "evidence_ok": evidence_ok})
        return verdict_ok, detail

    if kind == "plan_check_v2":
        raw = extract_json(strip_think(output))
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as e:
            return False, json.dumps({"verdict_ok": False, "evidence_ok": None,
                                      "error": str(e)})
        # verdict_ok: structural checks
        steps = data.get("steps") if isinstance(data, dict) else None
        if not isinstance(steps, list):
            return False, json.dumps({"verdict_ok": False, "evidence_ok": None,
                                      "error": "steps missing or not a list"})
        min_items = spec.get("min_items", 1)
        max_items = spec.get("max_items", 9999)
        if not (min_items <= len(steps) <= max_items):
            return False, json.dumps({"verdict_ok": False, "evidence_ok": None,
                                      "error": f"step count {len(steps)} not in [{min_items},{max_items}]"})
        for step in steps:
            if not isinstance(step, dict):
                return False, json.dumps({"verdict_ok": False, "evidence_ok": None,
                                          "error": "step is not a dict"})
            for field in ("id", "action", "description"):
                if field not in step:
                    return False, json.dumps({"verdict_ok": False, "evidence_ok": None,
                                              "error": f"step missing field '{field}'"})
        verdict_ok = True
        # Build per-step normalized text: action + " " + description, _ and - -> space
        step_texts = [
            _plan_normalize(step.get("action", "") + " " + step.get("description", ""))
            for step in steps
        ]
        full_text = " ".join(step_texts)
        # evidence_ok: concept group coverage
        concept_groups = spec.get("concept_groups", [])
        min_groups = spec.get("min_groups", 0)
        covered = 0
        all_must_covered = True
        for group in concept_groups:
            terms = group.get("terms", [])
            group_covered = any(_plan_term_matches(t, full_text) for t in terms)
            if group_covered:
                covered += 1
            if group.get("must", False) and not group_covered:
                all_must_covered = False
        evidence_ok: Optional[bool] = all_must_covered and (covered >= min_groups)
        # order constraints: before-step must appear earlier than after-step;
        # same-step match (b_idx == a_idx) is NOT a violation per spec.
        if evidence_ok:
            for constraint in spec.get("order_constraints", []):
                b_terms = constraint.get("before", [])
                a_terms = constraint.get("after", [])
                b_idx: Optional[int] = None
                a_idx: Optional[int] = None
                for idx, step_text in enumerate(step_texts):
                    if b_idx is None and any(_plan_term_matches(t, step_text) for t in b_terms):
                        b_idx = idx
                    if a_idx is None and any(_plan_term_matches(t, step_text) for t in a_terms):
                        a_idx = idx
                if b_idx is not None and a_idx is not None and b_idx > a_idx:
                    evidence_ok = False
                    break
        passed = verdict_ok and bool(evidence_ok)
        detail = json.dumps({"verdict_ok": verdict_ok, "evidence_ok": evidence_ok})
        return passed, detail

    raise NotImplementedError(f"check type not implemented: {kind}")


# ---- running -----------------------------------------------------------

def run_model(
    model: str,
    role: dict,
    runs: int,
    think: Optional[bool],
    db,
    hw_id: int,
    *,
    role_file_hash: str,
    model_digest: Optional[str],
    temperature: float,
    runner_commit: Optional[str],
    driver_version: Optional[str],
    run_id: Optional[str] = None,
    num_ctx: int = 8192,
    baseline_vram_mb: Optional[int] = None,
    sandbox_label: Optional[str] = None,
) -> None:
    # nvidia-smi delta: captured once on first successful ask, reused for all rows.
    # None until the first generation completes.
    gpu_delta_mb: Optional[int] = None
    ps_warned = False

    for task in role["tasks"]:
        expected_verdict = task.get("check", {}).get("expected_verdict")
        tier = task.get("tier")
        for i in range(runs):
            if run_id:
                already = db.execute(
                    "SELECT 1 FROM run_logs WHERE run_id=? AND model=? AND task_id=? AND run=? AND is_stub=0 LIMIT 1",
                    (run_id, model, task["id"], i),
                ).fetchone()
                if already:
                    print(f"  {model:28} {task['id']:20} run {i + 1}: SKIP (resuming)")
                    continue

            timed_out = False
            check_detail = None
            evidence_ok: Optional[int] = None
            try:
                prompt_text = role.get("prompt_prefix", "") + task["prompt"]
                out, tps, load_ms = ask(model, prompt_text, role, think)
                ok, check_detail = check(task["check"], strip_think(out))
                if task.get("check", {}).get("type") in ("critic_check_v2", "plan_check_v2") and check_detail:
                    try:
                        cd = json.loads(check_detail)
                        ev = cd.get("evidence_ok")
                        evidence_ok = None if ev is None else int(ev)
                    except (json.JSONDecodeError, TypeError, ValueError):
                        pass
                ps = vram_from_ps(model)
                vram_mb = ps[0] if ps else None
                total_mb = ps[1] if ps else None
                # Capture nvidia-smi delta on first successful generation
                if gpu_delta_mb is None and baseline_vram_mb is not None:
                    post_smi = vram_nvidia_smi()
                    if post_smi is not None:
                        gpu_delta_mb = max(0, post_smi - baseline_vram_mb)
                        # Warn if /api/ps and nvidia-smi disagree by >25%
                        if vram_mb and not ps_warned:
                            ratio = abs(vram_mb - gpu_delta_mb) / max(vram_mb, gpu_delta_mb)
                            if ratio > 0.25:
                                print(f"  WARN: /api/ps VRAM ({vram_mb}MB) vs nvidia-smi delta "
                                      f"({gpu_delta_mb}MB) differ by {ratio:.0%} — "
                                      f"stored as vram_gpu_mb; ranking uses nvidia-smi")
                                ps_warned = True
            except NotImplementedError:
                raise
            except (TimeoutError, socket.timeout):
                out, tps, load_ms, ok, timed_out = "ERROR: timeout", 0.0, 0.0, False, True
                vram_mb, total_mb = None, None
                unload_model(model)
                wait_for_unload()
            except Exception as e:
                out, tps, load_ms, ok = f"ERROR: {e}", 0.0, 0.0, False
                vram_mb, total_mb = None, None

            if timed_out:
                failure_type = "timeout"
            elif out.startswith("ERROR:"):
                failure_type = "model_error"
            elif ok:
                failure_type = "pass"
            else:
                failure_type = "check_fail"

            store.save_run(
                db, hw_id,
                role_id=role["id"],
                role_file_hash=role_file_hash,
                model=model,
                model_digest=model_digest,
                task_id=task["id"],
                run=i,
                passed=ok,
                failure_type=failure_type,
                check_detail=check_detail,
                tps=round(tps, 1),
                load_ms=round(load_ms, 1),
                timed_out=timed_out,
                vram_used_mb=vram_mb,
                temperature=temperature,
                think=think,
                runner_commit=runner_commit,
                driver_version=driver_version,
                output=out,
                expected_verdict=expected_verdict,
                num_ctx=num_ctx,
                tier=tier,
                run_id=run_id,
                model_total_mb=total_mb,
                vram_gpu_mb=gpu_delta_mb,
                evidence_ok=evidence_ok,
                sandbox=sandbox_label if task.get("check", {}).get("type") == "python_tests" else None,
            )
            print(f"  {model:28} {task['id']:20} run {i + 1}: {'PASS' if ok else 'FAIL'}"
                  + (f"  [{check_detail[:60]}]" if check_detail and not ok else ""))


# ---- roster ------------------------------------------------------------

def _roster() -> None:
    """Print models fitting in ≤12 GB (est. runtime VRAM = disk × 1.5) with per-role runtimes."""
    try:
        tags = _get("/api/tags")["models"]
    except OSError:
        sys.exit("Can't reach Ollama. Is it running?")

    VRAM_LIMIT_MB = 12 * 1024
    VRAM_FACTOR = 1.5
    # Skip non-plain-text and known non-coding models
    SKIP_PATTERNS = ["embed", "minilm", "nomic", "bge-", "e5-", "ocr", "whisper",
                     "vision", "translate"]
    AVG_OUTPUT_TOKENS = 200
    MAX_MODELS = 10

    def _family(name: str) -> str:
        n = name.lower().split(":")[0]
        if "qwen" in n and "coder" in n:  return "qwen-coder"
        if "qwen" in n:                   return "qwen"
        if "gemma" in n:                  return "gemma"
        if "deepseek" in n and "r1" in n: return "deepseek-r1"
        if "deepseek" in n:               return "deepseek-coder"
        if "mistral" in n and "nemo" in n: return "mistral-nemo"
        if "mistral" in n:                return "mistral"
        if "llama" in n:                  return "llama"
        if "phi" in n:                    return "phi"
        if "granite" in n:                return "granite"
        return n  # unique family (local custom models)

    all_eligible = []
    for m in tags:
        name = m["name"]
        if any(p in name.lower() for p in SKIP_PATTERNS):
            continue
        disk_mb = m.get("size", 0) // (1024 * 1024)
        est_vram_mb = int(disk_mb * VRAM_FACTOR)
        if est_vram_mb > VRAM_LIMIT_MB:
            continue
        all_eligible.append({"name": name, "disk_mb": disk_mb, "est_vram_mb": est_vram_mb})

    # One per family (keep largest that fits), then sort by size, cap at MAX_MODELS
    family_best: dict = {}
    for m in sorted(all_eligible, key=lambda x: x["disk_mb"], reverse=True):
        fam = _family(m["name"])
        if fam not in family_best:
            family_best[fam] = m
    eligible = sorted(family_best.values(), key=lambda x: x["disk_mb"])[:MAX_MODELS]

    roles_dir = Path("roles")
    role_infos = []
    for rf in sorted(roles_dir.glob("*.yaml")):
        if rf.stem in ("smoke", "smoke_timeout"):
            continue
        r = yaml.safe_load(rf.read_text(encoding="utf-8"))
        n_tasks = len([t for t in r.get("tasks", []) if t.get("tier") != "stretch"])
        runs = r.get("runtime", {}).get("runs_per_task", 1)
        role_infos.append({"id": r.get("id") or r.get("role_id") or rf.stem, "n_tasks": n_tasks, "runs": runs})

    db = store.open_db()
    role_ids = [ri["id"] for ri in role_infos]
    header_roles = "  ".join(f"{rid:>10}" for rid in role_ids)
    print(f"\n{'Model':<32} {'Disk':>6} {'EstVRAM':>8}  {header_roles}")
    sep_width = 32 + 6 + 8 + 4 + max(0, len(role_ids)) * 12
    print("-" * sep_width)

    for m in sorted(eligible, key=lambda x: x["disk_mb"]):
        name, disk_mb, est_vram_mb = m["name"], m["disk_mb"], m["est_vram_mb"]
        row = db.execute(
            "SELECT AVG(tps) as avg_tps FROM run_logs WHERE model=? AND tps > 0", (name,)
        ).fetchone()
        measured = row["avg_tps"] if row and row["avg_tps"] else None
        tps = measured if measured else max(5.0, 233600 / disk_mb) if disk_mb else 50.0
        tps_flag = "" if measured else "~"
        runtimes = [
            ri["n_tasks"] * ri["runs"] * AVG_OUTPUT_TOKENS / tps + 15
            for ri in role_infos
        ]
        rt_strs = "  ".join(f"{s:>8.0f}s" for s in runtimes)
        print(f"{name:<32} {disk_mb:>5}M  {est_vram_mb:>6}M  {rt_strs}  {tps_flag}{tps:.0f} tok/s")

    db.close()
    print(f"\nEst VRAM = disk × {VRAM_FACTOR}. Runtime = tasks × runs × {AVG_OUTPUT_TOKENS}tok / TPS + 15s load.")
    print(f"Roles: {', '.join(role_ids)}")
    if not eligible:
        print("No models fit in <=12 GB.")


# ---- main --------------------------------------------------------------

def _safe_console() -> None:
    """Keep printing from ending a run: a character the console encoding lacks is shown as an escape.

    Model output reaches print() through check details, and a piped Windows console is cp1252.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")


def main() -> None:
    _safe_console()
    ap = argparse.ArgumentParser()
    ap.add_argument("role", nargs="?", help="path to role YAML")
    ap.add_argument("models", nargs="*", help="Ollama model names")
    ap.add_argument("--runs", type=int, help="override runs_per_task")
    ap.add_argument("--no-think", action="store_true",
                    help="send think=false (for reasoning models)")
    ap.add_argument("--resume", metavar="RUN_ID",
                    help="resume an interrupted run; skip rows already in DB for this run_id")
    ap.add_argument("--roster", action="store_true",
                    help="print eligible models (<=12 GB est. VRAM) with per-role runtime estimates")
    ap.add_argument("--allow-dirty", action="store_true",
                    help="run even if the working tree has uncommitted changes (prints a warning)")
    ap.add_argument("--sandbox", choices=sandbox.CHOICES, default="auto",
                    help="where python_tests checks run model-written code: auto = Docker when "
                         "available, otherwise the built-in Windows or Linux sandbox (default: auto)")
    ap.add_argument("--dry-run", action="store_true",
                    help="parse and validate the role file, print config, then exit 0 (no Ollama calls)")
    args = ap.parse_args()

    if args.roster:
        _roster()
        return

    if not args.role:
        ap.error("role is required (or use --roster)")
    if not args.models and not args.dry_run:
        ap.error("at least one model is required (or use --roster or --dry-run)")

    _check_git_dirty(allow_dirty=args.allow_dirty)

    role_path = Path(args.role)
    role = yaml.safe_load(role_path.read_text(encoding="utf-8"))
    if "id" not in role and "role_id" in role:
        role["id"] = role["role_id"]
    if "name" not in role and "description" in role:
        role["name"] = role["description"]
    runs = args.runs or role.get("runtime", {}).get("runs_per_task", 1)
    rt = role.get("runtime", {})
    temperature = rt.get("temperature", 0.2)

    role_think = rt.get("think")
    if args.no_think:
        think = False
    elif role_think is not None:
        think = role_think
    else:
        think = None

    role_file_hash = hash_file(role_path)
    num_ctx_dry = _requires_dict(role).get("min_context", 8192)

    _check_role_guards(role)

    if args.dry_run:
        print(f"DRY RUN OK  {role_path}")
        print(f"  role_id:       {role.get('id', role.get('role_id', '?'))}")
        print(f"  tasks:         {len(role.get('tasks', []))}")
        print(f"  runs_per_task: {runs}")
        print(f"  think:         {think}")
        print(f"  temperature:   {temperature}")
        print(f"  num_ctx:       {num_ctx_dry}")
        print(f"  role_hash:     {role_file_hash}")
        sc = role.get("scoring", {})
        tie_margin = sc.get("tie_margin")
        if tie_margin is not None:
            print(f"  tie_margin:    {tie_margin} (unit: tasks; ties when k_best - k <= {tie_margin})")
        cost_rule = sc.get("cost_rule", "vram_first")
        print(f"  cost_rule:     {cost_rule}")
        req = _requires_dict(role)
        for field in ("task_file", "task_sha", "tasks_sha", "runner_commit"):
            v = req.get(field)
            if v is not None:
                print(f"  {field:<16} {v}")
        reserve_for = req.get("reserve_for")
        if reserve_for:
            reg_path = Path("registry.yaml")
            if reg_path.exists():
                reg = yaml.safe_load(reg_path.read_text(encoding="utf-8"))
                dp = (reg.get("roles") or {}).get(reserve_for, {}).get("declared_pick")
                if dp:
                    pick_model = dp if isinstance(dp, str) else dp.get("model", "?")
                    print(f"  reserve_for:   {reserve_for} (declared_pick: {pick_model})")
                else:
                    print(f"  reserve_for:   {reserve_for} (NO declared_pick — reserve would refuse to run)")
            else:
                print(f"  reserve_for:   {reserve_for} (registry.yaml not found)")
        return

    sandbox_label: Optional[str] = None
    if any(t.get("check", {}).get("type") == "python_tests" for t in role.get("tasks", [])):
        try:
            sandbox_label = sandbox.preflight(args.sandbox)
        except sandbox.SandboxUnavailable as e:
            sys.exit(f"ERROR: this role runs model-written code, which needs a sandbox. {e}")
        print(f"Sandbox: {sandbox_label}"
              + (f"  (Docker not used: {sandbox.fallback_reason[:120]})" if sandbox.fallback_reason else ""))

    try:
        digests = model_digests()
    except OSError:
        sys.exit("Can't reach Ollama at " + OLLAMA + ". Is it running?")

    hw_profile = hardware.collect()
    driver_version = (hw_profile.get("gpu") or {}).get("driver")
    print(f"Hardware: {hardware.summarize(hw_profile)}\n")

    num_ctx = num_ctx_dry
    run_id = args.resume or (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + role_file_hash[:8]
    )
    commit = git_commit()
    db = store.open_db()
    hw_id = store.save_hw(db, hw_profile)

    reserve_declared = _check_reserve_declared_pick(role, db)

    # Override think and timeout_s from reserve declared_pick dict
    if reserve_declared and isinstance(reserve_declared, dict):
        res_think = reserve_declared.get("think")
        if res_think is not None:
            think = bool(res_think)
            if think:
                rt_timeout = role.get("runtime", {}).get("timeout_s", 0) or 0
                role.setdefault("runtime", {})["timeout_s"] = max(300, rt_timeout)

    # Insert always-fail/always-pass stubs for critic-role evaluations (skips if already present)
    critic_tasks = [t for t in role.get("tasks", []) if t.get("check", {}).get("expected_verdict")]
    if critic_tasks:
        store.insert_stubs(db, hw_id, role_id=role["id"], role_file_hash=role_file_hash,
                           tasks=critic_tasks, runner_commit=commit)
        print(f"Stubs: __always_fail__ + __always_pass__ inserted for {len(critic_tasks)} tasks  "
              f"[store.insert_stubs -> runs/results.db]")

    print(f"run_id: {run_id}  (--resume {run_id} to continue)\n")

    prev_model: Optional[str] = None
    for m in args.models:
        # Unload previous model, then poll until GPU memory stabilises before reading baseline.
        # Polling prevents a too-high baseline (and therefore too-small delta) from a race
        # between the unload request completing and memory actually being freed.
        if prev_model:
            unload_model(prev_model)
            baseline_vram = wait_for_unload()
        else:
            baseline_vram = vram_nvidia_smi()
        digest = digests.get(m) or digests.get(m + ":latest")
        print(f"\n{m}  ({digest or 'digest unknown'})"
              + (f"  [smi baseline {baseline_vram}MiB]" if baseline_vram is not None else ""))
        run_model(
            m, role, runs, think, db, hw_id,
            role_file_hash=role_file_hash,
            model_digest=digest,
            temperature=temperature,
            runner_commit=commit,
            driver_version=driver_version,
            run_id=run_id,
            num_ctx=num_ctx,
            baseline_vram_mb=baseline_vram,
            sandbox_label=sandbox_label,
        )
        prev_model = m

    sc = role.get("scoring", {})
    min_pass = sc.get("min_pass_rate", 0.0)
    tie_margin_tasks = sc.get("tie_margin")
    cost_rule = sc.get("cost_rule", "vram_first")
    ranked = store.rank_models(
        db, role["id"],
        min_pass_rate=min_pass,
        role_file_hash=role_file_hash,
        tie_margin_tasks=tie_margin_tasks,
        cost_rule=cost_rule,
    )

    print(f"\nRole: {role['name']}  ({runs} runs/task | role hash {role_file_hash})\n")
    tie_rule_desc = (
        f"n-margin <= {tie_margin_tasks} tasks" if tie_margin_tasks is not None
        else "95% CI overlap"
    )
    print(f"{'model':28} {'tasks':>6} {'95% CI':>13} {'tok/s':>7}  verdict")
    for r in ranked:
        ci_str = f"[{r['ci_lo']:.2f},{r['ci_hi']:.2f}]"
        flags = []
        if r["is_pick"]:
            flags.append("PICK")
        if r["tied_with_above"]:
            flags.append("tie")
        if r.get("cpu_offload"):
            flags.append("CPU-offload")
        if r.get("ps_smi_disagree"):
            flags.append("VRAM?")
        if not r["recommended"]:
            flags.append("below threshold")
        flag_str = " (" + ", ".join(flags) + ")" if flags else ""
        print(f"{r['model']:28} {r['k_tasks']:>2}/{r['n_tasks']:<3}  "
              f"{ci_str:>13} {r['avg_tps']:>7.1f}  recommended{flag_str}"
              if r["recommended"] else
              f"{r['model']:28} {r['k_tasks']:>2}/{r['n_tasks']:<3}  "
              f"{ci_str:>13} {r['avg_tps']:>7.1f}  below threshold{flag_str}")
    print(f"\nTie rule: {tie_rule_desc}. PICK = {cost_rule} in top tied group.")

    if reserve_declared:
        total_reserve = len(role.get("tasks", []))
        pick_model = (
            reserve_declared if isinstance(reserve_declared, str)
            else reserve_declared.get("model", "?")
        )
        passes = next((r["k_tasks"] for r in ranked if r["model"] == pick_model), 0)
        confirmed_min = role.get("reserve_confirmed_min", 9)
        inconclusive_min = role.get("reserve_inconclusive_min", 6)
        rv = _reserve_verdict(passes, total_reserve, confirmed_min, inconclusive_min)
        print(f"\nReserve verdict: {rv}  ({passes}/{total_reserve})")
        print(f"  Thresholds: CONFIRMED >={confirmed_min}/{total_reserve}, "
              f"INCONCLUSIVE {inconclusive_min}-{confirmed_min - 1}/{total_reserve}, "
              f"DISCONFIRMED <={inconclusive_min - 1}/{total_reserve}")

    stretch_tasks = [t for t in role.get("tasks", []) if t.get("tier") == "stretch"]
    if stretch_tasks:
        print(f"\nStretch tasks (excluded from ranking — all models expected to fail or pass regardless of prompt):")
        print(f"  {'model':28} {'task_id':34} result")
        for m in args.models:
            for task in stretch_tasks:
                rows = db.execute(
                    "SELECT passed FROM run_logs WHERE role_id=? AND model=? AND task_id=? AND is_stub=0",
                    (role["id"], m, task["id"]),
                ).fetchall()
                if rows:
                    passes = sum(r["passed"] for r in rows)
                    total = len(rows)
                    result = "pass" if passes == total else "fail" if passes == 0 else f"{passes}/{total}"
                    print(f"  {m:28} {task['id']:34} {result}")

    db.close()
    print(f"\nResults in: {store.DB_PATH}")


if __name__ == "__main__":
    main()
