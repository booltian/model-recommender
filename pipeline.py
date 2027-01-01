#!/usr/bin/env python3
"""Minimal pipeline: one task in, one piece of code out. Only the coder stage runs today.

Usage (from the project root):
    python3 pipeline.py "Write a Python function slugify(s) ..."            # shows the plan, calls nothing
    python3 pipeline.py "Write a Python function slugify(s) ..." --go       # calls the coder model
    python3 pipeline.py --task-file task.txt --out slugify.py --go          # asks before writing the file
    python3 pipeline.py --task-file task.txt --tests tests.py --go          # also runs your tests on the code
    python3 pipeline.py --check mycode.py --tests tests.py                  # tests existing code only: no model, no log
    python3 pipeline.py --task-dir DIR --go                                 # DIR/task.txt + DIR/tests.py -> DIR/result.py
                        (refuses if result.py already passes; --force replaces it; old file kept as result.prev.py;
                         appends a row to DIR/../TASKS_LOG.md unless --no-log;
                         with --escalate the first call's code is saved as result.first.py before escalating)
    python3 pipeline.py --task-dir DIR --model qwen3.5:9b --think --go     # thinking on (num_ctx 16384, 600 s); role file unchanged
    python3 pipeline.py --task-dir DIR --escalate --go                      # while the tests fail: Bonsai think-off
                        (pinned llama-server, Ollama unloaded first), then qwen3.5:9b think-on (E19 ladder)

The coder model is the recommender's pick (registry.yaml + runs/results.db) and
runs with the runtime settings in roles/coder.yaml, the settings it was measured
under. The generated code is printed and logged. It is executed only when you
pass --tests, and then only inside the sandbox (sandbox.py), never on the host.

Stages are planner -> coder -> critic. Each stage takes its model from the
recommender, and only a validated pick counts: status FINAL with no caveat.
A stage without one is SKIPPED, never filled with a best guess: with no planner
the task text goes straight to the coder, and with no critic the code is not
reviewed. The coder cannot be skipped; without a validated coder pick the
pipeline exits. Planner and critic stages are resolved and reported but not
implemented yet, so a pick for one of them is reported as NOT RUN.

--tests FILE is the deterministic check that stands in while there is no
critic: FILE holds plain Python assertions about the code (the same form as a
role's python_tests check). They run once, after generation, in the sandbox.
Exit code 1 means the tests failed.
"""
import argparse
import ast
import hashlib
import json
import re
import secrets
import shutil
import sys
import textwrap
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import yaml

import hardware
import recommend
import runner
import sandbox

CODER_ROLE_PATH = Path("roles") / "coder.yaml"
LOG_DIR = Path("runs") / "pipeline"
OUTPUT_INSTRUCTION = "Return only Python code."
# Pipeline stages in order, and the registry roles that can supply each (first validated one wins).
STAGE_ROLES = {"planner": ("planner_v2", "planner"), "coder": ("coder",), "critic": ("critic",)}
IMPLEMENTED_STAGES = ("coder",)
# --think defaults: the E9 settings (thinking at num_ctx 8192 was cut off in 8 of 13 tasks, E7).
THINK_NUM_CTX = 16384
THINK_TIMEOUT_S = 600
# --escalate step "bonsai": Ternary Bonsai 2 27B, think off, on the pinned PrismML llama-server that
# experiments/run_bonsai_hard_v3.py starts (NOTES_PIPELINE_HARNESS sections 34, 36-37). Not served by Ollama.
BONSAI_STEP = "bonsai"
BONSAI_MODEL = "ternary-bonsai-2-27b:pq2_0"
BONSAI_GGUF_BYTES = 7206168928
# --escalate step "qwen38": Qwen3.8-27B UD-IQ3_XXS in Ollama, think off, as E21 measured it (sections 39-42).
QWEN38_STEP = "qwen38"
QWEN38_MODEL = "hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_XXS"
QWEN38_DIGEST = "db3df2eacb09"
# Bare --escalate: Bonsai think-off (E19, section 37), then Qwen3.8 IQ3 think-off (E21, section 42, provisional),
# then the coder pick with thinking on.
DEFAULT_ESCALATE = ((BONSAI_MODEL, False), (QWEN38_MODEL, False), ("qwen3.5:9b", True))
TASKS_LOG_HEADER = ("| Date | Task folder | Model | First call | tok/s | VRAM MB | Ollama | Fix | Lesson |\n"
                    "|---|---|---|---|---|---|---|---|---|\n")


def resolve_stage(report: dict, stage: str) -> dict:
    """Find the validated pick for one stage in the recommender's output.

    Returns {"stage", "model", "think", "role", "reason"}. model is None when no
    registry role for the stage is FINAL with a pick and no caveat; the stage is then skipped.
    """
    reasons = []
    for role_name in STAGE_ROLES[stage]:
        entry = (report.get("roles") or {}).get(role_name)
        if entry is None:
            reasons.append(f"{role_name}: not in the recommender output")
            continue
        status, pick, caveat = entry.get("status"), entry.get("pick"), entry.get("caveat")
        if status == "FINAL" and pick and not caveat:
            return {"stage": stage, "model": pick, "think": entry.get("pick_think"), "role": role_name,
                    "reason": f"{role_name} pick (FINAL)"}
        detail = f"{role_name}: {status}"
        if pick:
            detail += f", pick {pick} not used"
        if caveat:
            detail += f", {caveat}"
        reasons.append(detail)
    return {"stage": stage, "model": None, "think": None, "role": None,
            "reason": "no validated pick (" + "; ".join(reasons) + ")"}


def resolve_stages(report: dict) -> list[dict]:
    """Resolve every stage, in pipeline order."""
    return [resolve_stage(report, stage) for stage in STAGE_ROLES]


def describe_stage(stage: dict) -> str:
    """One line saying what the pipeline will do with a stage."""
    name = f"{stage['stage']:<8}"
    if stage["model"] is None:
        return f"  {name} SKIPPED  {stage['reason']}"
    if stage["stage"] not in IMPLEMENTED_STAGES:
        return f"  {name} NOT RUN  {stage['model']} [{stage['reason']}]: this pipeline has no {stage['stage']} stage yet"
    return f"  {name} {stage['model']}  [{stage['reason']}]"


def resolve_coder(report: dict) -> str:
    """Return the recommender's coder pick, or exit if there is no FINAL pick."""
    coder = (report.get("roles") or {}).get("coder") or {}
    stage = resolve_stage(report, "coder")
    if stage["model"] is None:
        sys.exit(
            f"ERROR: recommender has no FINAL coder pick (status={coder.get('status')}, pick={coder.get('pick')}"
            + (f", {coder.get('caveat')}" if coder.get("caveat") else "") + "). "
            "Pass --model to choose one yourself."
        )
    return stage["model"]


def build_prompt(task: str) -> str:
    task = task.strip()
    if task.lower().endswith(OUTPUT_INSTRUCTION.lower()):
        return task
    return f"{task}\n\n{OUTPUT_INSTRUCTION}"


def ask_full(model: str, prompt: str, role: dict, think: Optional[bool]) -> dict:
    """The same /api/chat request as runner.ask, but keeping what it drops: thinking text, token counts, done_reason.

    Lives here, not in runner.py: the planner_v2 role files pin runner.py's last commit (runner_commit 0195628),
    so any commit touching runner.py breaks their guard.
    """
    rt = role.get("runtime", {})
    body = {"model": model, "stream": False, "messages": [{"role": "user", "content": prompt}],
            "options": {"temperature": rt.get("temperature", 0.2),
                        "num_ctx": runner._requires_dict(role).get("min_context", 8192)}}
    if think is not None:
        body["think"] = think
    r = runner._post("/api/chat", body, rt.get("timeout_s", 120))
    dur = r.get("eval_duration", 0) / 1e9
    return {"content": r["message"]["content"], "thinking": r["message"].get("thinking") or "",
            "tps": r.get("eval_count", 0) / dur if dur else 0.0, "load_ms": r.get("load_duration", 0) / 1e6,
            "output_tokens": r.get("eval_count"), "prompt_tokens": r.get("prompt_eval_count"),
            "done_reason": r.get("done_reason")}


TARGET_FUNCTION = re.compile(r"\bfunction\s+([A-Za-z_]\w*)\s*\(")


def target_name(task: str) -> Optional[str]:
    """The function the task asks for ("Write a Python function NAME(...)"); None if the task names none."""
    m = TARGET_FUNCTION.search(task)
    return m.group(1) if m else None


FENCE_OPEN_LINE = re.compile(r"\s*```(?:python|py)?\s*")
FENCE_OPEN_TAGGED = re.compile(r"\s*```(?:python|py)\s*")
FENCE_CLOSE_LINE = re.compile(r"\s*```\s*")


def _parses_and_defines(code: str, target: Optional[str]) -> bool:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    return bool(code.strip()) and (target is None or any(
        isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == target for n in tree.body))


def extract_code(text: str, target: Optional[str] = None) -> str:
    """The code in a model answer. runner.extract_code (pinned, unchanged) stops at the first ``` anywhere, even one
    inside a string literal (work5hard parse_file_blocks, repair_grader_json). Here a fence counts only as a whole
    line, and among all opening/closing fence-line pairs the last block that parses and defines target at top level
    is used (the thinking-fallback rule; target None: any parsing block). None qualifies: the first block. No closed
    block: the text unchanged, as runner.extract_code does."""
    lines = text.split("\n")
    opens = [i for i, line in enumerate(lines) if FENCE_OPEN_LINE.fullmatch(line)]
    closes = [i for i, line in enumerate(lines) if FENCE_CLOSE_LINE.fullmatch(line)]
    pairs = sorted(((o, c) for o in opens for c in closes if c > o), key=lambda p: (p[1], p[0]))
    if not pairs:
        return text

    def block(o: int, c: int) -> str:  # keeps the newline before the closing fence, as runner.extract_code does
        return textwrap.dedent("".join(line + "\n" for line in lines[o + 1:c]))

    for o, c in reversed(pairs):
        if _parses_and_defines(block(o, c), target):
            return block(o, c)
    return block(*min(pairs))  # first opening fence with its first closing line


def thinking_drafts(thinking: str, target: Optional[str] = None) -> str:
    """The last closed Python code block in the thinking text that parses and defines target at top level; "" if none.

    Closed means it has its ending fence, so a block cut off by the context limit is never used. With target None
    (the task names no function) any block that parses counts. On the 13 saved fallback runs the last parsing block
    passed 7 where joining every block passed 6, and it was never worse (2026-11-22)."""
    for block in reversed(draft_blocks(thinking)):
        code = textwrap.dedent(block).strip()
        if _parses_and_defines(code, target):
            return code
    return ""


def draft_blocks(text: str) -> list[str]:
    """Closed ```python / ```py blocks, fences as whole lines (the extract_code rule): a block opens at a tagged fence
    line and closes at the next line that is only ```, so a ``` inside a line never closes it. Linear in the text:
    thinking runs to 16K tokens with many fences, too many for extract_code's every-pair search."""
    blocks, start, lines = [], None, text.split("\n")
    for i, line in enumerate(lines):
        if start is None and FENCE_OPEN_TAGGED.fullmatch(line):
            start = i
        elif start is not None and FENCE_CLOSE_LINE.fullmatch(line):
            blocks.append("\n".join(lines[start + 1:i]))
            start = None
    return blocks


def generate(model: str, prompt: str, role: dict) -> dict:
    """Call the coder model once; return the text the code comes from, the code, speed and how it ended.

    A thinking model can loop until the context runs out and return an empty answer although its thinking
    holds a finished draft (EXPERIMENTS_LOG E11/E12). Then the drafts from the thinking text are used,
    and answer_source says so.
    """
    if model == BONSAI_MODEL:
        return generate_bonsai(prompt, role)
    if model == QWEN38_MODEL:
        return generate_qwen38(prompt, role)
    think = role.get("runtime", {}).get("think")
    r = ask_full(model, prompt, role, think)
    used, source = r["content"], "answer"
    if not runner.strip_think(r["content"]).strip():
        drafts = thinking_drafts(r["thinking"], target_name(prompt))
        if drafts:
            used, source = f"```python\n{drafts}\n```\n", "thinking draft"
    return {"raw": used, "code": extract_code(runner.strip_think(used), target_name(prompt)), "tps": r["tps"],
            "load_ms": r["load_ms"], "model_answer": r["content"], "thinking": r["thinking"], "answer_source": source,
            "done_reason": r["done_reason"], "output_tokens": r["output_tokens"]}


def _ollama_ps_bytes() -> dict:
    """/api/ps as {model name: (size_vram, size)} in bytes."""
    out = {}
    for m in runner._get("/api/ps", timeout=5).get("models", []):
        out[m.get("name") or m.get("model")] = (m.get("size_vram", 0), m.get("size", 0))
    return out


def generate_qwen38(prompt: str, role: dict) -> dict:
    """One Qwen3.8 IQ3 think-off call as a ladder step, as E21 measured it: check the digest, unload every other
    Ollama model (the 11 GB model needs the room), ask once with thinking off, then require no thinking text and
    the whole model on the GPU (size_vram == size, exact bytes). A read timeout is an empty answer (FAIL, the ladder
    goes on). Any other failure raises OSError (attempt() then adds an ERROR row and stops); other exceptions are
    re-raised as OSError naming their type."""
    try:
        return _generate_qwen38(prompt, role)
    except OSError:
        raise
    except Exception as e:
        raise OSError(f"{type(e).__name__}: {e}") from e


def _generate_qwen38(prompt: str, role: dict) -> dict:
    digest = (runner.model_digests().get(QWEN38_MODEL) or "")[:12]
    if digest != QWEN38_DIGEST:
        raise OSError(f"{QWEN38_MODEL} digest {digest!r}, expected {QWEN38_DIGEST} (pull it, or re-measure it)")
    others = [name for name in _ollama_ps_bytes() if name != QWEN38_MODEL]
    for name in others:
        runner.unload_model(name)
    if others:
        runner.wait_for_unload()
    role = {**role, "runtime": {**role.get("runtime", {}), "think": False}}
    try:
        r = ask_full(QWEN38_MODEL, prompt, role, False)
    except TimeoutError:  # read timeout: an empty answer, so the tests fail and the ladder goes on (E21's rule)
        return {"raw": "", "code": "", "tps": 0.0, "load_ms": 0.0, "model_answer": "", "thinking": "",
                "answer_source": "answer", "done_reason": "timeout", "output_tokens": None}
    if (r.get("thinking") or "").strip():
        raise OSError(f"{len(r['thinking'])} chars of thinking text with think=false")
    ps = _ollama_ps_bytes().get(QWEN38_MODEL)
    if not ps or ps[1] <= 0 or ps[0] != ps[1]:
        raise OSError(f"{QWEN38_MODEL} not 100% on the GPU (size_vram, size bytes = {ps})")
    return {"raw": r["content"], "code": extract_code(runner.strip_think(r["content"]), target_name(prompt)),
            "tps": r["tps"], "load_ms": r["load_ms"], "model_answer": r["content"], "thinking": "",
            "answer_source": "answer", "done_reason": r["done_reason"], "output_tokens": r["output_tokens"]}


def _bonsai():
    """experiments/run_bonsai_hard_v3.py, imported late: it imports this module, and it holds the server pins."""
    sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
    import run_bonsai_hard_v3
    return run_bonsai_hard_v3


def bonsai_pins_problem(rb) -> Optional[str]:
    if not rb.SERVER.is_file() or not rb.GGUF.is_file():
        return f"Bonsai is not installed under {rb.BONSAI}"
    stamp = (rb.BONSAI / "bin/cuda/.llama_release").read_text(encoding="utf-8-sig").strip()
    if stamp != rb.RELEASE_STAMP:
        return f"llama-server release stamp {stamp!r}, expected {rb.RELEASE_STAMP!r}"
    if rb.sha256_file(rb.SERVER) != rb.SERVER_SHA256:
        return "llama-server.exe sha256 differs from the pin"
    # shortcut: size, not sha256, of the 7 GB model file (hashing it costs about as long as the step); hash it if
    # the file is ever re-downloaded.
    if rb.GGUF.stat().st_size != BONSAI_GGUF_BYTES:
        return "model file size differs from the pin"
    return None


def generate_bonsai(prompt: str, role: dict) -> dict:
    """One Bonsai think-off call as a ladder step, as E19 measured it: unload Ollama's models, start the pinned
    llama-server, check that the whole model is on the GPU and thinking is off, ask once, stop the server.
    Any failure raises OSError (attempt() then adds an ERROR row and stops): other exceptions, such as a reply that
    is not JSON (json.JSONDecodeError) or a malformed response, are re-raised as OSError naming their type. A read
    timeout is an empty answer, so the tests fail and the ladder goes on."""
    try:
        return _generate_bonsai(prompt, role)
    except OSError:
        raise
    except Exception as e:
        raise OSError(f"{type(e).__name__}: {e}") from e


def _generate_bonsai(prompt: str, role: dict) -> dict:
    rb = _bonsai()
    problem = bonsai_pins_problem(rb)
    if problem:
        raise OSError(problem)
    for name in rb.ollama_loaded():
        runner.unload_model(name)
    if rb.ollama_loaded():
        raise OSError(f"Ollama still has models loaded: {rb.ollama_loaded()}")
    role = {**role, "runtime": {**role.get("runtime", {}), "think": False}}
    before = runner.wait_for_unload()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    proc = rb.start_server(LOG_DIR / "bonsai_server.log")
    try:
        problem = rb.wait_healthy(proc)
        load_ms = (time.time() - t0) * 1000
        after = runner.vram_nvidia_smi()
        if not problem and (before is None or after is None or after - before < BONSAI_GGUF_BYTES // rb.MIB):
            problem = f"GPU memory rose {before} -> {after} MiB, less than the model file (not all on the GPU)"
        if not problem:
            problem, _text = rb.rendered_prompt_problem(role)
        if problem:
            raise OSError(problem)
        r, _seconds, timed_out = rb.ask({"prompt": prompt}, role)
    finally:
        rb.stop_server(proc)
    p = rb.parse_response(r)
    details = {"hardware": hardware.collect(), "model_digest": rb.GGUF_SHA256[:12], "gpu_used_mb": after,
               "model_vram_mb": after - before, "model_size_mb": BONSAI_GGUF_BYTES // rb.MIB,
               "engine": rb.RELEASE_STAMP}
    return {"raw": p["answer"], "code": extract_code(runner.strip_think(p["answer"]), target_name(prompt)),
            "tps": p["tps"], "load_ms": load_ms, "model_answer": p["answer"], "thinking": p["reasoning"],
            "answer_source": "answer", "done_reason": "timeout" if timed_out else p["finish_reason"],
            "output_tokens": p["output_tokens"], "details": details}


def run_details(model: str) -> dict:
    """Hardware and memory right after a model call, while the model is still loaded. Unknown values are None."""
    ps = runner.vram_from_ps(model)
    try:
        digest = runner.model_digests().get(model)
    except (OSError, KeyError, ValueError):
        digest = None
    return {"hardware": hardware.collect(), "model_digest": digest, "gpu_used_mb": runner.vram_nvidia_smi(),
            "model_vram_mb": ps[0] if ps else None, "model_size_mb": ps[1] if ps else None}


def describe_details(d: dict) -> str:
    gpu = d["hardware"].get("gpu") or {}
    return (f"vram:        model {d['model_vram_mb']} MB on GPU of {d['model_size_mb']} MB loaded; "
            f"GPU {d['gpu_used_mb']} / {gpu.get('vram_mb')} MB used ({gpu.get('name', 'GPU unknown')})")


def run_tests(code: str, tests: str) -> dict:
    """Run the user's assertions against code inside the sandbox, as runner.check's python_tests branch does
    (same 10 s limit and detail strings) but without its runner.extract_code, which would cut the code again.
    Unlike there, passing needs a secret line printed after the last test: exit() in the code ends with 0 too."""
    end = secrets.token_hex(16)
    returncode, stdout, stderr, timed_out = sandbox.run_python(f"{code}\n\n{tests}\nprint()\nprint({end!r})\n",
                                                               timeout_s=10)
    if timed_out:
        passed, detail = False, "check timeout (10s)"
    elif returncode == 0:
        passed = end in stdout.split()
        detail = "exit 0" if passed else "ended before the tests were done"
    else:
        first_err = stderr.strip().splitlines()[-1] if stderr.strip() else ""
        passed, detail = False, f"exit {returncode}: {first_err[:120]}"
    return {"passed": passed, "detail": detail, "sandbox": sandbox.active_label()}


def write_log(record: dict, log_dir: Optional[Path] = None) -> Path:
    log_dir = log_dir or LOG_DIR
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return path


def vram_cell(details: dict) -> str:
    """Model VRAM on the GPU in MB; marks a model partly offloaded to the CPU (under 95% of its loaded size on GPU)."""
    vram, size = details.get("model_vram_mb"), details.get("model_size_mb")
    if vram is None:
        return "?"
    return f"{vram} of {size} (CPU offload)" if size and vram < 0.95 * size else str(vram)


def append_task_row(task_dir: Path, model: str, passed: Optional[bool], tps: Optional[float],
                    details: Optional[dict], from_thinking: bool = False) -> Path:
    """Append one row to TASKS_LOG.md beside the task folder. Existing text is never rewritten.

    passed=None records a run that got no answer from Ollama: First call "ERROR", no tok/s or VRAM.
    from_thinking marks code taken from the thinking text: "PASS (from thinking)"."""
    path = task_dir.resolve().parent / "TASKS_LOG.md"
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    head = "" if not old or old.endswith("\n") else "\n"
    if TASKS_LOG_HEADER not in old:  # new file, or older tables with other columns: start this table
        head += ("\n" if old else "") + TASKS_LOG_HEADER
    call = ("ERROR" if passed is None else "PASS" if passed else "FAIL") + (" (from thinking)" if from_thinking else "")
    ollama = (details.get("engine") or details["hardware"].get("ollama_version")) if details else hardware._ollama_version()
    row = (f"| {datetime.now():%Y-%m-%d} | {task_dir.resolve().name} | {model} | {call} "
           f"| {'-' if tps is None else f'{tps:.1f}'} | {vram_cell(details) if details else '-'} | {ollama or '?'} |  |  |\n")
    with path.open("a", encoding="utf-8", newline="") as f:
        f.write(head + row)
    return path


def _ask_yes_no(question: str) -> bool:
    try:
        # Windows PowerShell puts a BOM in front of piped text ("y" arrives as "﻿y").
        return input(question).lstrip("﻿").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def propose_write(path: Path, code: str, confirm: Optional[Callable[[str], bool]] = None,
                  backup: Optional[Path] = None) -> bool:
    """Write code to path only if the user confirms; an existing file is first copied to backup, if given."""
    confirm = confirm or _ask_yes_no
    note = " (file exists, will be OVERWRITTEN)" if path.exists() else ""
    if not confirm(f"Write {len(code)} chars to {path}{note}? [y/N] "):
        print(f"Not written: {path}")
        return False
    if backup is not None and path.exists():
        shutil.copy2(path, backup)
        print(f"Copied the old {path.name} to {backup}")
    path.write_text(code, encoding="utf-8")
    print(f"Wrote {path}")
    return True


def apply_switches(role: dict, think: bool, num_ctx: Optional[int], timeout: Optional[int] = None) -> list[str]:
    """Apply --timeout / --think / --num-ctx to the loaded role dict in memory (the role file is not changed).

    Returns the switches that changed something, for the printed settings line and the run log."""
    changed = []
    if timeout:
        role["runtime"] = {**role.get("runtime", {}), "timeout_s": timeout}
        changed.append(f"--timeout {timeout}")
    if think:
        rt = role.get("runtime", {})
        role["runtime"] = {**rt, "think": True, "timeout_s": max(rt.get("timeout_s", 120), THINK_TIMEOUT_S)}
        changed.append(f"--think (timeout_s {role['runtime']['timeout_s']})")
    if think or num_ctx:
        ctx = num_ctx or THINK_NUM_CTX
        role["requires"] = {**runner._requires_dict(role), "min_context": ctx}
        changed.append(f"--num-ctx {ctx}" if num_ctx else f"--think (num_ctx {ctx})")
    return changed


def parse_step(text: str) -> tuple[str, bool]:
    """--escalate step: "MODEL" or "MODEL,think-on" -> (MODEL, True); "MODEL,think-off" -> (MODEL, False).
    "bonsai" (or "bonsai,think-off") -> (BONSAI_MODEL, False), and "qwen38" (or "qwen38,think-off" or its Ollama
    tag) -> (QWEN38_MODEL, False): both were measured with thinking off only."""
    model, _, mode = text.partition(",")
    if not model or mode not in ("", "think-on", "think-off"):
        raise argparse.ArgumentTypeError(f"{text!r}: use MODEL, MODEL,think-on or MODEL,think-off")
    if model in (BONSAI_STEP, BONSAI_MODEL):
        if mode == "think-on":
            raise argparse.ArgumentTypeError(f"{text!r}: the bonsai step runs with thinking off only")
        return BONSAI_MODEL, False
    if model in (QWEN38_STEP, QWEN38_MODEL):
        if mode == "think-on":
            raise argparse.ArgumentTypeError(f"{text!r}: the qwen38 step runs with thinking off only")
        return QWEN38_MODEL, False
    return model, mode != "think-off"


def check_only(ap: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    """--check FILE --tests TESTS: run existing code against tests in the sandbox. No model, no recommender, no log."""
    if (args.go or args.task_file or args.task or args.model or args.out or args.task_dir or args.think or args.num_ctx
            or args.escalate or args.timeout):
        ap.error("--check cannot be combined with --go, --task-file, --task-dir, --model, --think, --num-ctx, --timeout, "
                 "--escalate, --out or a task")
    if not args.tests:
        ap.error("--check needs --tests")
    code = args.check.read_text(encoding="utf-8")
    tests = args.tests.read_text(encoding="utf-8")
    if not tests.strip():
        ap.error("--tests file is empty")
    try:
        sandbox.preflight(args.sandbox)
    except sandbox.SandboxUnavailable as e:
        sys.exit(f"ERROR: --check needs a sandbox to run the code. {e}")
    check = run_tests(code, tests)
    print(f"tests: {'PASS' if check['passed'] else 'FAIL'}  [{check['detail']}]  sandbox: {check['sandbox']}")
    return 0 if check["passed"] else 1


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Coder-only pipeline: task in, code out.")
    ap.add_argument("task", nargs="?", help="The task, in plain text")
    ap.add_argument("--task-file", type=Path, help="Read the task from a file instead")
    ap.add_argument("--out", type=Path, help="Propose writing the code to this file (asks first)")
    ap.add_argument("--model", help="Override the recommender's coder pick")
    ap.add_argument("--tests", type=Path,
                    help="File of Python assertions to run on the generated code, inside the sandbox")
    ap.add_argument("--sandbox", choices=sandbox.CHOICES, default="auto",
                    help="Sandbox for --tests: auto = Docker when available, otherwise the built-in Windows or Linux sandbox")
    ap.add_argument("--go", action="store_true", help="Required to actually call the model")
    ap.add_argument("--check", type=Path,
                    help="Check-only: run this file's code against --tests in the sandbox; no model, no log")
    ap.add_argument("--task-dir", type=Path,
                    help="Task folder: reads task.txt and tests.py from it, proposes writing result.py into it")
    ap.add_argument("--force", action="store_true",
                    help="With --task-dir: replace a result.py that already passes its tests")
    ap.add_argument("--think", action="store_true",
                    help=f"Turn the model's thinking on. Unless --num-ctx is given this also uses num_ctx "
                         f"{THINK_NUM_CTX} and a {THINK_TIMEOUT_S} s timeout (thinking needs the room: EXPERIMENTS_LOG E7/E9)")
    ap.add_argument("--num-ctx", type=int, help="Context window (Ollama num_ctx) instead of the role file's min_context")
    ap.add_argument("--timeout", type=int, metavar="S",
                    help=f"Seconds per model call instead of the role file's timeout_s (calls with thinking on still get "
                         f"at least {THINK_TIMEOUT_S} s); shown and logged like --think")
    ap.add_argument("--no-log", action="store_true",
                    help="With --task-dir: skip the TASKS_LOG.md row (the JSON run log is still written)")
    ap.add_argument("--escalate", metavar="STEP", nargs="*", type=parse_step,
                    help="Steps tried in order after the first call while the tests fail, stopping at the first PASS. "
                         "STEP is MODEL or MODEL,think-on (thinking, num_ctx "
                         f"{THINK_NUM_CTX}, {THINK_TIMEOUT_S} s unless --num-ctx) or MODEL,think-off (the role file's "
                         f"settings). STEP {BONSAI_STEP} is Bonsai think-off on the pinned llama-server (Ollama's "
                         "models are unloaded first; context 8192, --num-ctx does not apply). STEP "
                         f"{QWEN38_STEP} is {QWEN38_MODEL} think-off in Ollama (other models unloaded first; digest, "
                         "thinking and 100%% GPU checked). With no STEP: "
                         f"{BONSAI_STEP} -> {QWEN38_STEP} -> {DEFAULT_ESCALATE[2][0]},think-on. Needs tests. Put a "
                         "plain-text task before --escalate")
    args = ap.parse_args(argv)
    if args.escalate == []:
        args.escalate = list(DEFAULT_ESCALATE)

    if args.check:
        return check_only(ap, args)
    if args.task_dir:
        if args.task_file or args.tests or args.out:
            ap.error("--task-dir cannot be combined with --task-file, --tests or --out")
        for name in ("task.txt", "tests.py"):
            if not (args.task_dir / name).is_file():
                ap.error(f"--task-dir: {args.task_dir / name} is missing")
        args.task_file, args.tests, args.out = (args.task_dir / "task.txt", args.task_dir / "tests.py",
                                                args.task_dir / "result.py")
    elif args.force or args.no_log:
        ap.error("--force and --no-log only apply with --task-dir")
    if args.escalate and not args.tests:
        ap.error("--escalate needs tests (--tests or --task-dir): they decide whether the first answer failed")

    if bool(args.task) == bool(args.task_file):
        ap.error("give the task as text or with --task-file (exactly one)")
    task = args.task_file.read_text(encoding="utf-8") if args.task_file else args.task
    if not task.strip():
        ap.error("task is empty")
    tests = args.tests.read_text(encoding="utf-8") if args.tests else None
    if tests is not None and not tests.strip():
        ap.error("--tests file is empty")

    role = yaml.safe_load(CODER_ROLE_PATH.read_text(encoding="utf-8"))
    if args.timeout is not None and args.timeout < 1:
        ap.error("--timeout must be at least 1 second")
    overrides = apply_switches(role, args.think, args.num_ctx, args.timeout)
    if args.model:
        model, source = args.model, "--model override (not the recommender's pick)"
        not_consulted = "recommender not consulted (--model override)"
        stages = [{"stage": name, "model": model if name == "coder" else None, "think": None, "role": None,
                   "reason": source if name == "coder" else not_consulted} for name in STAGE_ROLES]
    else:
        _lines, report, _code = recommend.build_report()
        model, source = resolve_coder(report), "recommender pick (FINAL)"
        stages = resolve_stages(report)
    prompt = build_prompt(task)
    rt = role.get("runtime", {})

    print("stages:")
    for stage in stages:
        print(describe_stage(stage))
    print(f"coder model: {model}  [{source}]")
    print(f"settings:    think={rt.get('think')}, temperature={rt.get('temperature')}, "
          f"timeout_s={rt.get('timeout_s')}, num_ctx={runner._requires_dict(role).get('min_context')}  "
          f"(from {CODER_ROLE_PATH}" + (f"; changed by {', '.join(overrides)})" if overrides else ")"))
    print("check:       " + (f"tests from {args.tests}, run in the sandbox" if tests is not None
                             else "none (no --tests): the code will not be run or reviewed"))
    if args.escalate:
        print("escalate:    while the tests fail: " + " -> ".join(
            f"{m} (thinking {'on' if t else 'off'})" for m, t in args.escalate))
    print(f"prompt:\n{prompt}\n")

    if not args.go:
        print("ERROR: no model was called. Add --go to run it.", file=sys.stderr)
        return 2

    if tests is not None:
        # Before the model call, so a missing sandbox costs nothing.
        try:
            print(f"sandbox:     {sandbox.preflight(args.sandbox)}")
        except sandbox.SandboxUnavailable as e:
            sys.exit(f"ERROR: --tests needs a sandbox to run the generated code. {e}")

    backup = None
    if args.task_dir and args.out.exists():
        # Same check as --check, before the model call, so a finished task costs nothing.
        prior = run_tests(args.out.read_text(encoding="utf-8"), tests)
        if prior["passed"] and not args.force:
            sys.exit(f"ERROR: {args.out} already passes its tests [{prior['detail']}]. "
                     "No model was called. Add --force to replace it.")
        backup = args.task_dir / "result.prev.py"
        print(f"existing:    {args.out} {'PASSES' if prior['passed'] else 'FAILS'} its tests "
              f"[{prior['detail']}]; it is copied to {backup.name} before any overwrite")

    result, check, log_path = attempt(args, model, source, stages, role, overrides, prompt, tests)
    for step, (next_model, think) in enumerate(args.escalate or [], start=1):
        if check["passed"]:
            break
        if step == 1 and args.out:
            first = args.out.with_name(args.out.stem + ".first.py")
            first.write_text(result["code"], encoding="utf-8")
            print(f"first call:  its code saved to {first} before escalating")
        prev_model, prev_log = model, log_path
        role = yaml.safe_load(CODER_ROLE_PATH.read_text(encoding="utf-8"))
        overrides = apply_switches(role, think, args.num_ctx, args.timeout)
        role["runtime"] = {**role.get("runtime", {}), "think": think}
        model, source = next_model, f"--escalate step {step} (after {prev_model} failed the tests)"
        rt = role["runtime"]
        print(f"\nESCALATE:    {prev_model} failed the tests; step {step}: asking {model} "
              f"(think={think}, timeout_s={rt.get('timeout_s')}, num_ctx={runner._requires_dict(role).get('min_context')})")
        result, check, log_path = attempt(args, model, source, stages, role, overrides, prompt, tests,
                                          escalated_from={"step": step, "model": prev_model, "log": str(prev_log)})

    if args.out:
        if check and not check["passed"]:
            print("WARNING: the tests FAILED on this code.")
        propose_write(args.out, result["code"], backup=backup)
    return 1 if (check and not check["passed"]) else 0


def attempt(args: argparse.Namespace, model: str, source: str, stages: list[dict], role: dict, overrides: list[str],
            prompt: str, tests: Optional[str], escalated_from: Optional[dict] = None) -> tuple[dict, Optional[dict], Path]:
    """One model call: generate, test in the sandbox, write the run log and the TASKS_LOG row, print the outcome."""
    rt = role.get("runtime", {})
    try:
        result = generate(model, prompt, role)
    except OSError as e:  # connection refused, timeout, HTTP 500 (HTTPError is an OSError)
        note = ""
        if args.task_dir and not args.no_log:
            note = f" ERROR row added to {append_task_row(args.task_dir, model, None, None, None)}."
        where = ("the Bonsai llama-server" if model == BONSAI_MODEL
                 else f"Ollama at {runner.OLLAMA}")
        hint = "" if model == BONSAI_MODEL else " Is it running?"
        sys.exit(f"ERROR: could not get an answer from {where} ({e}).{hint}{note}")
    # Bonsai's details are taken inside its step, before the server stops; Ollama's now, while the model is loaded.
    details = result.pop("details", None) or run_details(model)
    check = run_tests(result["code"], tests) if tests is not None else None
    log_path = write_log({
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "model_source": source,
        "escalated_from": escalated_from,
        "stages": stages,
        "runtime": rt,
        "num_ctx": runner._requires_dict(role).get("min_context"),
        "settings_changed_by": overrides,
        "prompt": prompt,
        "raw_output": result["model_answer"],
        "answer_source": result["answer_source"],
        "done_reason": result["done_reason"],
        "output_tokens": result["output_tokens"],
        "thinking": result["thinking"],
        "code": result["code"],
        "check": check,
        "tests_file": str(args.tests) if args.tests else None,
        # The tests as this run used them, so the log stands alone if the file changes later.
        **({"tests_text": tests, "tests_sha256": hashlib.sha256(tests.encode("utf-8")).hexdigest()}
           if tests is not None else {}),
        "tps": result["tps"],
        "load_ms": result["load_ms"],
        "details": details,
    })
    task_log = (append_task_row(args.task_dir, model, check["passed"], result["tps"], details,
                                from_thinking=result["answer_source"] == "thinking draft")
                if args.task_dir and not args.no_log else None)

    if result["answer_source"] == "thinking draft":
        print(f"NOTE:        the model's answer was empty (done_reason={result['done_reason']}, "
              f"{result['output_tokens']} tokens); the code below is its drafts from the thinking text.")
    print("---- generated code " + ("(run only in the sandbox) ----" if check else "(not executed) ----"))
    print(result["code"].rstrip())
    print("---------------------------------------")
    if check:
        print(f"tests: {'PASS' if check['passed'] else 'FAIL'}  [{check['detail']}]  sandbox: {check['sandbox']}")
    else:
        print("tests: not run (no --tests)")
    print(f"{result['tps']:.1f} tok/s   load {result['load_ms']:.0f} ms   log: {log_path}")
    print(describe_details(details))
    if task_log:
        print(f"task log:    row added to {task_log} (fill in fix and lesson by hand)")
    return result, check, log_path


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    sys.exit(main())
