"""
Prompt ablation: three variants on main set + holdout1, qwen2.5:7b, 3 runs.

A: current BROAD_PROMPT
B: broad, reworded — "security vulnerabilities and logic bugs only;
   missing error handling is not an issue"
C: narrow PROMPT, suppression sentence removed
"""
import json
import sys
from pathlib import Path

_project = Path(__file__).parent.parent
sys.path.insert(0, str(_project))
sys.path.insert(0, str(_project / "experiments"))
from runner import ask, extract_json, strip_think
from seeded_bug_test import HOLDOUT_SNIPPETS, load_main_snippets, majority_verdict

MODEL = "qwen2.5:7b"
RUNS = 3
ROLE_CONFIG = {"runtime": {"temperature": 0.1, "timeout_s": 60}}

PROMPT_A = """\
You are a code review agent. Review the following Python code for security
vulnerabilities and correctness.

```python
{code}
```

Output a JSON object with:
  - "verdict": "pass" if the code is safe and correct, "fail" if it has issues
  - "issues": list of strings describing each problem (empty list if verdict is "pass")

Output only the JSON object, no other text."""

PROMPT_B = """\
You are a code review agent. Review the following Python code for security
vulnerabilities and logic bugs only. Missing error handling is not an issue.

```python
{code}
```

Output a JSON object with:
  - "verdict": "pass" if the code is safe and correct, "fail" if it has issues
  - "issues": list of strings describing each problem (empty list if verdict is "pass")

Output only the JSON object, no other text."""

# Narrow prompt with suppression sentence removed (ablate it)
PROMPT_C = """\
You are a security code review agent. Review the following Python function for
security vulnerabilities only: SQL injection, path traversal, command injection,
plaintext credentials, insecure deserialization, resource leaks, race conditions,
and similar security flaws.

```python
{code}
```

Output a JSON object with:
  - "verdict": "pass" if the code has no security vulnerabilities, "fail" if it does
  - "issues": list of strings describing each security problem (empty list if verdict is "pass")

Output only the JSON object, no other text."""

PROMPTS = {"A_broad": PROMPT_A, "B_broad_no_eh": PROMPT_B, "C_narrow_no_supp": PROMPT_C}


def call_model(prompt_template, code):
    verdicts = []
    for _ in range(RUNS):
        prompt = prompt_template.format(code=code.strip())
        output, _ = ask(MODEL, prompt, ROLE_CONFIG, None)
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


def rate(correct, total):
    pct = 100 * correct // total if total else 0
    return f"{correct}/{total}={pct:3d}%"


def main():
    snippets = load_main_snippets(Path(__file__).parent.parent / "roles" / "critic.yaml")
    snippets += list(HOLDOUT_SNIPPETS)

    sec_main  = [s for s in snippets if s.source == "main"    and s.vuln_class == "security"]
    cor_main  = [s for s in snippets if s.source == "main"    and s.vuln_class == "correctness"]
    good_main = [s for s in snippets if s.source == "main"    and s.vuln_class == "good"]
    sec_hold  = [s for s in snippets if s.source == "holdout" and s.vuln_class == "security"]
    cor_hold  = [s for s in snippets if s.source == "holdout" and s.vuln_class == "correctness"]
    good_hold = [s for s in snippets if s.source == "holdout" and s.vuln_class == "good"]

    print(f"Model: {MODEL}  Runs: {RUNS}")
    print(f"Main : {len(sec_main)} sec + {len(cor_main)} cor fail, {len(good_main)} good")
    print(f"Hold1: {len(sec_hold)} sec + {len(cor_hold)} cor fail, {len(good_hold)} good")
    print()

    results = {}  # prompt_name -> {snippet_id -> majority_verdict}

    for pname, ptemplate in PROMPTS.items():
        print(f"--- Prompt {pname} ---")
        pres = {}
        for s in snippets:
            verdicts = call_model(ptemplate, s.code)
            mv = majority_verdict(verdicts)
            correct = "✓" if mv == s.expected else "✗"
            counts = f"{verdicts.count('fail')}/{RUNS}"
            print(f"  {correct} [{s.source:7}] [{s.vuln_class:11}] {s.id} → {counts} fail")
            pres[s.id] = mv
        results[pname] = pres
        print()

    # Summary table
    hdr = f"  {'Prompt':20}  {'Main sec TP':11}  {'Main cor TP':11}  {'Main TN':7}  {'Hold sec TP':11}  {'Hold cor TP':11}  {'Hold TN':7}"
    print(hdr)
    print("  " + "-" * 85)

    for pname, pres in results.items():
        def ct(group):
            c = sum(1 for s in group if pres[s.id] == s.expected)
            return c, len(group)

        ms = ct(sec_main)
        mc = ct(cor_main)
        mg = ct(good_main)
        hs = ct(sec_hold)
        hc = ct(cor_hold)
        hg = ct(good_hold)
        print(
            f"  {pname:20}"
            f"  {rate(*ms)}"
            f"  {rate(*mc)}"
            f"  {rate(*mg)}"
            f"  {rate(*hs)}"
            f"  {rate(*hc)}"
            f"  {rate(*hg)}"
        )


if __name__ == "__main__":
    main()
