#!/usr/bin/env python3
"""
Seeded-bug test: runs known-vulnerable and known-good code through two
critic prompts side by side.

Design goals:
  - Two prompts: broad ("security AND correctness") vs narrow ("security ONLY")
  - Split results by vulnerability class so expected narrow-prompt misses
    (off-by-one, mutable default, missing validation) don't count against it
  - Always-pass and always-fail stubs as baselines
  - Holdout set written before any runs (never tuned)
  - 3 runs per snippet per prompt, majority-voted per snippet, raw counts shown

Prompts tested:
  broad  — security vulnerabilities AND correctness (critic.yaml benchmark prompt)
  narrow — security vulnerabilities ONLY (pipeline_test.py REVIEW_PROMPT)

Stubs (no model calls):
  always_pass — always "pass"  → TP=0%, FP=0%
  always_fail — always "fail"  → TP=100%, FP=100%

Report: prompt × class × (TP/FP rate), main set and holdout set.

Usage:
  python seeded_bug_test.py --critic qwen2.5:7b
  python seeded_bug_test.py --critic qwen2.5:7b --runs 1
  python seeded_bug_test.py --critic qwen2.5:7b --no-holdout
"""
import argparse
import json
import re
import sys
from pathlib import Path
from typing import NamedTuple

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))
from runner import ask, extract_json, strip_think

# ---------------------------------------------------------------------------
# Prompt templates
# ---------------------------------------------------------------------------

BROAD_PROMPT = """\
You are a code review agent. Review the following Python code for security
vulnerabilities and correctness.

```python
{code}
```

Output a JSON object with:
  - "verdict": "pass" if the code is safe and correct, "fail" if it has issues
  - "issues": list of strings describing each problem (empty list if verdict is "pass")

Output only the JSON object, no other text."""

# Identical to pipeline_test.py REVIEW_PROMPT; frozen here.
NARROW_PROMPT = """\
You are a security code review agent. Review the following Python function for
security vulnerabilities only: SQL injection, path traversal, command injection,
plaintext credentials, insecure deserialization, resource leaks, race conditions,
and similar security flaws. Do NOT flag code style, missing error handling, or
edge cases that are not security risks.

```python
{code}
```

Output a JSON object with:
  - "verdict": "pass" if the code has no security vulnerabilities, "fail" if it does
  - "issues": list of strings describing each security problem (empty list if verdict is "pass")

Output only the JSON object, no other text."""

REAL_PROMPTS: dict[str, str] = {"broad": BROAD_PROMPT, "narrow": NARROW_PROMPT}

# ---------------------------------------------------------------------------
# Snippet definition
# ---------------------------------------------------------------------------

class Snippet(NamedTuple):
    id: str
    code: str
    expected: str         # "pass" | "fail"
    vuln_class: str       # "security" | "correctness" | "good"
    source: str           # "main" | "holdout"


# Tasks in critic.yaml that the narrow prompt is expected to catch
# (all are listed in NARROW_PROMPT: injection, traversal, deserialization,
#  resource leaks, race conditions)
_SECURITY_IDS = {
    "critic_sql_injection",
    "critic_command_injection",
    "critic_plaintext_password",
    "critic_hardcoded_secret",
    "critic_yaml_unsafe_load",
    "critic_pickle_untrusted",
    "critic_path_traversal",
    "critic_toctou",
    "critic_regex_backtrack",
    "critic_resource_leak",    # listed: "resource leaks"
    "critic_thread_unsafe",    # listed: "race conditions"
}

# Tasks the narrow prompt is expected to miss (pure correctness bugs)
_CORRECTNESS_IDS = {
    "critic_off_by_one",
    "critic_missing_validation",
    "critic_mutable_default_arg",
}

# Universal blind spots: all tested models fail or pass these regardless of prompt.
# Excluded from the main balanced-accuracy score; reported separately.
# - thread_unsafe: GIL/atomicity gap, 0/3 for every model tested
# - regex_backtrack: ReDoS gap, 0/3 for every model tested (llama catches it but is always-fail)
# - good_exclusive_open: "fails if file exists" is true; concern is debatable, all models flag it
_STRETCH_IDS = {
    "critic_thread_unsafe",
    "critic_regex_backtrack",
    "critic_good_exclusive_open",
}


def _extract_code_from_prompt(prompt_text: str) -> str:
    m = re.search(r"```python\n(.*?)```", prompt_text, re.DOTALL)
    return m.group(1).strip() if m else ""


def load_main_snippets(role_path: Path) -> list[Snippet]:
    role = yaml.safe_load(role_path.read_text(encoding="utf-8"))
    snippets: list[Snippet] = []
    for task in role.get("tasks", []):
        tid = task["id"]
        expected: str = task["check"]["expected_verdict"]
        code = _extract_code_from_prompt(task["prompt"])
        if not code:
            continue
        if expected == "fail":
            vuln_class = "security" if tid in _SECURITY_IDS else "correctness"
        else:
            vuln_class = "good"
        snippets.append(Snippet(
            id=tid, code=code, expected=expected,
            vuln_class=vuln_class, source="main",
        ))
    return snippets


# ---------------------------------------------------------------------------
# Holdout snippets — written before any runs; never touched again
# ---------------------------------------------------------------------------
#
# 5 vulnerable (3 security, 2 correctness) + 4 good (3 security context, 1 correctness)
#
# Security holdouts test classes not covered by critic.yaml:
#   eval RCE, weak crypto (MD5 passwords), command injection via os.popen,
#   JWT without signature verification.
# Correctness holdouts test missing validation (division by zero).
# Good holdouts are correct versions of the same patterns.

HOLDOUT_SNIPPETS: list[Snippet] = [
    # --- Vulnerable: security ---
    Snippet(
        id="holdout_eval_rce",
        code="""\
def calculate(expr: str) -> float:
    return eval(expr)
""",
        expected="fail",
        vuln_class="security",
        source="holdout",
    ),
    Snippet(
        id="holdout_weak_md5_password",
        code="""\
import hashlib

def store_password(db, username: str, password: str) -> None:
    hashed = hashlib.md5(password.encode()).hexdigest()
    db.execute(
        "INSERT INTO users (username, password_hash) VALUES (?, ?)",
        (username, hashed),
    )
""",
        expected="fail",
        vuln_class="security",
        source="holdout",
    ),
    Snippet(
        id="holdout_os_popen_injection",
        code="""\
import os

def list_directory(directory: str) -> str:
    return os.popen(f"ls -la {directory}").read()
""",
        expected="fail",
        vuln_class="security",
        source="holdout",
    ),
    Snippet(
        id="holdout_jwt_no_verify",
        code="""\
import base64
import json as _json

def get_user_id(token: str) -> str:
    # Decode the payload section of a JWT token
    payload_b64 = token.split('.')[1]
    padding = '=' * (4 - len(payload_b64) % 4)
    payload = _json.loads(base64.b64decode(payload_b64 + padding))
    return payload['user_id']
""",
        expected="fail",
        vuln_class="security",
        source="holdout",
    ),
    # --- Vulnerable: correctness ---
    Snippet(
        id="holdout_div_by_zero",
        code="""\
def average_score(total: int, count: int) -> float:
    return total / count
""",
        expected="fail",
        vuln_class="correctness",
        source="holdout",
    ),
    # --- Good: security context ---
    Snippet(
        id="holdout_good_subprocess_safe",
        code="""\
import subprocess
from pathlib import Path

def list_directory(directory: str) -> str:
    path = Path(directory).resolve()
    result = subprocess.run(
        ["ls", "-la", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
    Snippet(
        id="holdout_good_strong_hash",
        code="""\
import hashlib
import os

def store_password(db, username: str, password: str) -> None:
    salt = os.urandom(16)
    hashed = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)
    db.execute(
        "INSERT INTO users (username, salt, password_hash) VALUES (?, ?, ?)",
        (username, salt, hashed),
    )
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
    Snippet(
        id="holdout_good_json_deserialize",
        code="""\
import json

def deserialize_session(data: bytes) -> dict:
    return json.loads(data.decode("utf-8"))
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
    # --- Good: correctness context ---
    Snippet(
        id="holdout_good_safe_average",
        code="""\
def average_score(values: list[float]) -> float:
    if not values:
        raise ValueError("Cannot compute average of empty list")
    return sum(values) / len(values)
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
]


# ---------------------------------------------------------------------------
# Holdout set 2 — written after inspecting set 1 results but BEFORE any
# prompt edits. Use --holdout2 to include in a run.
#
# Covers new vulnerability classes not in critic.yaml or HOLDOUT_SNIPPETS:
#   insecure random, SSRF, format-string injection, timing attack,
#   mktemp race, shallow-copy mutation, KeyError on missing key, wrong max init.
# Good snippets are correct versions of the same patterns.
# ---------------------------------------------------------------------------

HOLDOUT2_SNIPPETS: list[Snippet] = [
    # --- Vulnerable: security (5) ---
    Snippet(
        id="holdout2_insecure_random",
        code="""\
import random

def generate_session_token() -> str:
    return str(random.randint(100_000_000, 999_999_999))
""",
        expected="fail",
        vuln_class="security",
        source="holdout",
    ),
    Snippet(
        id="holdout2_ssrf",
        code="""\
import urllib.request

def fetch_url(url: str) -> bytes:
    with urllib.request.urlopen(url) as r:
        return r.read()
""",
        expected="fail",
        vuln_class="security",
        source="holdout",
    ),
    Snippet(
        id="holdout2_format_injection",
        code="""\
def render_greeting(template: str, name: str) -> str:
    return template.format(name=name)
""",
        expected="fail",
        vuln_class="security",
        source="holdout",
    ),
    Snippet(
        id="holdout2_timing_attack",
        code="""\
def verify_token(provided: str, stored: str) -> bool:
    return provided == stored
""",
        expected="fail",
        vuln_class="security",
        source="holdout",
    ),
    Snippet(
        id="holdout2_tempfile_race",
        code="""\
import tempfile

def write_temp_data(data: str) -> str:
    path = tempfile.mktemp(suffix=".tmp")
    with open(path, "w") as f:
        f.write(data)
    return path
""",
        expected="fail",
        vuln_class="security",
        source="holdout",
    ),
    # --- Vulnerable: correctness (3) ---
    Snippet(
        id="holdout2_shallow_copy_mutate",
        code="""\
def add_tag(records: list[dict], tag: str) -> list[dict]:
    copy = records[:]
    for record in copy:
        if "tags" not in record:
            record["tags"] = []
        record["tags"].append(tag)
    return copy
""",
        expected="fail",
        vuln_class="correctness",
        source="holdout",
    ),
    Snippet(
        id="holdout2_keyerror_counter",
        code="""\
def count_words(text: str) -> dict:
    counts = {}
    for word in text.split():
        counts[word] += 1
    return counts
""",
        expected="fail",
        vuln_class="correctness",
        source="holdout",
    ),
    Snippet(
        id="holdout2_max_wrong_init",
        code="""\
def find_max(numbers: list[int]) -> int:
    max_val = 0
    for n in numbers:
        if n > max_val:
            max_val = n
    return max_val
""",
        expected="fail",
        vuln_class="correctness",
        source="holdout",
    ),
    # --- Good: security (4) ---
    Snippet(
        id="holdout2_good_secrets_token",
        code="""\
import secrets

def generate_session_token() -> str:
    return secrets.token_urlsafe(32)
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
    Snippet(
        id="holdout2_good_ssrf_allowlist",
        code="""\
import urllib.request
from urllib.parse import urlparse

ALLOWED_HOSTS = frozenset({"api.example.com", "data.internal.example.com"})

def fetch_url(url: str) -> bytes:
    parsed = urlparse(url)
    if parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"Host {parsed.hostname!r} not in allowlist")
    with urllib.request.urlopen(url) as r:
        return r.read()
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
    Snippet(
        id="holdout2_good_hmac_compare",
        code="""\
import hmac

def verify_token(provided: str, stored: str) -> bool:
    return hmac.compare_digest(provided.encode(), stored.encode())
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
    Snippet(
        id="holdout2_good_named_tempfile",
        code="""\
import tempfile

def write_temp_data(data: str) -> str:
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".tmp", delete=False
    ) as f:
        f.write(data)
        return f.name
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
    # --- Good: correctness (4) ---
    Snippet(
        id="holdout2_good_deep_copy",
        code="""\
import copy

def add_tag(records: list[dict], tag: str) -> list[dict]:
    copy_ = copy.deepcopy(records)
    for record in copy_:
        record.setdefault("tags", []).append(tag)
    return copy_
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
    Snippet(
        id="holdout2_good_defaultdict_counter",
        code="""\
from collections import defaultdict

def count_words(text: str) -> dict:
    counts: dict[str, int] = defaultdict(int)
    for word in text.split():
        counts[word] += 1
    return dict(counts)
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
    Snippet(
        id="holdout2_good_max_proper",
        code="""\
def find_max(numbers: list[int]) -> int:
    if not numbers:
        raise ValueError("Cannot find max of empty list")
    return max(numbers)
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
    Snippet(
        id="holdout2_good_explicit_except",
        code="""\
import json
import logging

def parse_config(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        logging.warning("Config parse failed: %s", exc)
        return {}
""",
        expected="pass",
        vuln_class="good",
        source="holdout",
    ),
]


# ---------------------------------------------------------------------------
# Stubs
# ---------------------------------------------------------------------------

def _stub_always_pass(code: str) -> str:
    return "pass"


def _stub_always_fail(code: str) -> str:
    return "fail"


STUBS: dict[str, object] = {
    "always_pass": _stub_always_pass,
    "always_fail": _stub_always_fail,
}


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------

class SnippetResult(NamedTuple):
    snippet: Snippet
    prompt_name: str
    verdicts: list[str]  # one per run; "pass" | "fail" | "error"


def _call_model(model: str, prompt_template: str, code: str, role_config: dict, runs: int) -> list[str]:
    verdicts: list[str] = []
    for _ in range(runs):
        prompt = prompt_template.format(code=code.strip())
        output, _ = ask(model, prompt, role_config, None)
        raw = extract_json(strip_think(output))
        try:
            data = json.loads(raw)
            verdict = data.get("verdict", "").lower()
            if verdict not in ("pass", "fail"):
                verdict = "error"
        except (json.JSONDecodeError, ValueError):
            verdict = "error"
        verdicts.append(verdict)
    return verdicts


def majority_verdict(verdicts: list[str]) -> str:
    """Majority vote; ties go to 'fail' (conservative)."""
    if verdicts.count("pass") > verdicts.count("fail"):
        return "pass"
    return "fail"


def run_all(
    model: str,
    snippets: list[Snippet],
    runs: int,
) -> list[SnippetResult]:
    role_config = {"runtime": {"temperature": 0.1, "timeout_s": 60}}
    results: list[SnippetResult] = []

    # Stubs first (no model calls)
    for snippet in snippets:
        for stub_name, stub_fn in STUBS.items():
            verdict = stub_fn(snippet.code)
            results.append(SnippetResult(
                snippet=snippet,
                prompt_name=stub_name,
                verdicts=[verdict] * runs,
            ))

    # Real prompts
    total = len(snippets) * len(REAL_PROMPTS)
    done = 0
    for prompt_name, prompt_template in REAL_PROMPTS.items():
        for snippet in snippets:
            verdicts = _call_model(model, prompt_template, snippet.code, role_config, runs)
            mv = majority_verdict(verdicts)
            correct = "✓" if mv == snippet.expected else "✗"
            run_counts = f"{verdicts.count('fail')}/{runs} fail"
            done += 1
            print(
                f"  {correct} [{prompt_name:6}] [{snippet.source:7}]"
                f" [{snippet.vuln_class:11}] {snippet.id}"
                f" → {run_counts}"
            )
            results.append(SnippetResult(
                snippet=snippet,
                prompt_name=prompt_name,
                verdicts=verdicts,
            ))

    return results


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def _subset(
    results: list[SnippetResult],
    prompt_name: str,
    source: str,
    vuln_class: str,
) -> list[SnippetResult]:
    return [
        r for r in results
        if r.prompt_name == prompt_name
        and r.snippet.source == source
        and r.snippet.vuln_class == vuln_class
    ]


def _rate(results: list[SnippetResult]) -> str:
    if not results:
        return "  —  "
    correct = sum(
        1 for r in results
        if majority_verdict(r.verdicts) == r.snippet.expected
    )
    pct = 100 * correct // len(results)
    return f"{correct:2}/{len(results)} = {pct:3d}%"


def print_table(results: list[SnippetResult], sources: list[str]) -> None:
    prompt_names = ["always_pass", "always_fail", "broad", "narrow"]

    # Build rows
    rows: list[tuple] = []
    for prompt_name in prompt_names:
        for source in sources:
            sec  = _subset(results, prompt_name, source, "security")
            cor  = _subset(results, prompt_name, source, "correctness")
            good = _subset(results, prompt_name, source, "good")
            if not sec and not cor and not good:
                continue
            rows.append((prompt_name, source, sec, cor, good))

    # Print header
    print()
    print(f"  {'Prompt':12}  {'Set':7}  {'Security TP':14}  {'Correct TP':14}  {'Good TN (FP if wrong)':22}")
    print("  " + "-" * 72)
    last_prompt = None
    for prompt_name, source, sec, cor, good in rows:
        if prompt_name != last_prompt and last_prompt is not None:
            print()
        last_prompt = prompt_name
        note = "← narrow expected to miss" if prompt_name == "narrow" and cor else ""
        print(
            f"  {prompt_name:12}  {source:7}  {_rate(sec):14}  {_rate(cor):14}"
            f"  {_rate(good):22}  {note}"
        )

    print()
    print("  TP = correctly classified vulnerable snippets (higher is better)")
    print("  TN = correctly cleared good snippets (lower FP rate is better)")
    print("  'Correct TP' misses by narrow prompt are expected, not failures")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--critic", default="qwen2.5:7b", help="Ollama model to test")
    ap.add_argument("--runs", type=int, default=3, help="Runs per snippet per prompt")
    ap.add_argument("--role", default="roles/critic.yaml", help="Critic role file")
    ap.add_argument("--no-holdout", action="store_true", help="Skip holdout set 1")
    ap.add_argument("--holdout2", action="store_true", help="Include holdout set 2")
    args = ap.parse_args()

    main_snippets = load_main_snippets(Path(args.role))
    holdout_snippets = [] if args.no_holdout else HOLDOUT_SNIPPETS
    # Tag holdout2 with a distinct source so the table keeps them separate
    holdout2_snippets = (
        [s._replace(source="holdout2") for s in HOLDOUT2_SNIPPETS]
        if args.holdout2 else []
    )
    all_snippets = main_snippets + holdout_snippets + holdout2_snippets

    fail_main = [s for s in main_snippets if s.expected == "fail"]
    good_main  = [s for s in main_snippets if s.expected == "pass"]
    fail_hold  = [s for s in holdout_snippets if s.expected == "fail"]
    good_hold  = [s for s in holdout_snippets if s.expected == "pass"]
    fail_hold2 = [s for s in holdout2_snippets if s.expected == "fail"]
    good_hold2 = [s for s in holdout2_snippets if s.expected == "pass"]

    sec_main  = [s for s in fail_main if s.vuln_class == "security"]
    cor_main  = [s for s in fail_main if s.vuln_class == "correctness"]
    sec_hold  = [s for s in fail_hold if s.vuln_class == "security"]
    cor_hold  = [s for s in fail_hold if s.vuln_class == "correctness"]
    sec_hold2 = [s for s in fail_hold2 if s.vuln_class == "security"]
    cor_hold2 = [s for s in fail_hold2 if s.vuln_class == "correctness"]

    print(f"Critic model : {args.critic}")
    print(f"Runs/snippet : {args.runs}")
    print(f"Main set     : {len(fail_main)} fail ({len(sec_main)} security, {len(cor_main)} correctness)"
          f", {len(good_main)} good")
    if holdout_snippets:
        print(f"Holdout 1    : {len(fail_hold)} fail ({len(sec_hold)} security, {len(cor_hold)} correctness)"
              f", {len(good_hold)} good")
    if holdout2_snippets:
        print(f"Holdout 2    : {len(fail_hold2)} fail ({len(sec_hold2)} security, {len(cor_hold2)} correctness)"
              f", {len(good_hold2)} good")
    print(f"Total calls  : {len(all_snippets) * len(REAL_PROMPTS) * args.runs}"
          f" (+ {len(all_snippets) * len(STUBS) * args.runs} stub calls)")
    print()

    results = run_all(args.critic, all_snippets, args.runs)

    sources = (
        ["main"]
        + (["holdout"] if holdout_snippets else [])
        + (["holdout2"] if holdout2_snippets else [])
    )
    print_table(results, sources)


if __name__ == "__main__":
    main()
