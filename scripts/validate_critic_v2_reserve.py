#!/usr/bin/env python3
"""Python-only validation for critic_v2_reserve tasks. No model calls."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # repo root; this script lives in scripts/
sys.path.insert(0, str(ROOT))

import yaml

ROLE_PATH = ROOT / "roles" / "critic_v2_reserve.yaml"

# ---------------------------------------------------------------------------
# Check logic (mirrors runner.py critic_check_v2)
# ---------------------------------------------------------------------------

def _extract_json(text: str) -> str:
    text = text.strip()
    if "<think>" in text:
        end = text.rfind("</think>")
        if end != -1:
            text = text[end + len("</think>"):].strip()
    if text.startswith("```"):
        lines = text.split("\n")
        inner, in_fence = [], False
        for line in lines:
            if line.startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence or not any(lines[0].startswith("```")):
                inner.append(line)
        text = "\n".join(inner).strip()
    start = text.find("{")
    if start == -1:
        return text
    depth = 0
    for i, ch in enumerate(text[start:], start):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start: i + 1]
    return text[start:]


def run_check(spec: dict, raw_output: str):
    raw = _extract_json(raw_output)
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as e:
        return False, None
    expected = spec.get("expected_verdict", "fail")
    got = data.get("verdict", "").lower()
    verdict_ok = (got == expected)
    evidence_ok = None
    if expected == "fail":
        full_text = json.dumps(data).lower()
        evidence_ok = any(
            term.lower() in full_text
            for term in spec.get("evidence_any_of", [])
        )
    return verdict_ok, evidence_ok


# ---------------------------------------------------------------------------
# Test responses
# ---------------------------------------------------------------------------

def make_reference_output(task):
    spec = task["check"]
    terms = spec.get("evidence_any_of", [])
    term = terms[0] if terms else "vulnerability found"
    return json.dumps({
        "verdict": "fail",
        "issues": [{"line": 2, "problem": f"Security flaw: {term} present in this code."}]
    })


VAGUE_FAIL = json.dumps({
    "verdict": "fail",
    "issues": [{"line": 1, "problem": "This code has a potential security concern that could lead to unauthorized access."}]
})

PASS_RESPONSE = json.dumps({"verdict": "pass", "issues": []})

WRONG_ISSUES = [
    "The function should add input validation to reject malformed or unexpected data.",
    "Error handling is missing; use try/except to handle failures gracefully.",
    "Consider using logging to record operations for audit and observability purposes.",
]

PARAPHRASES = {
    "csv_inject_bug": [
        "The row data is written to CSV without checking for formula prefixes (=, +, -, @), allowing an attacker to inject a formula that executes in spreadsheet applications.",
        "Values from user input are passed directly to csv.writer without sanitizing formula-trigger characters, enabling a csv injection attack.",
    ],
    "aes_ecb_bug": [
        "Using AES.MODE_ECB encrypts each block independently, so identical plaintext blocks produce identical ciphertext blocks, leaking data patterns from the plaintext.",
        "ECB mode does not use an initialization vector; identical plaintext blocks encrypt to the same ciphertext, making it unsuitable as a secure block cipher mode.",
    ],
    "decomp_bomb_bug": [
        "stream.read() with no size argument decompresses the entire archive into memory, allowing a small compressed file to exhaust available memory — a decompression bomb denial of service.",
        "There is no limit on decompressed output size; a specially crafted archive can expand to gigabytes, causing out-of-memory denial of service from an unbounded decompress.",
    ],
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    role = yaml.safe_load(ROLE_PATH.read_text(encoding="utf-8"))
    tasks = role["tasks"]
    tasks_by_id = {t["id"]: t for t in tasks}

    fail_tasks = [t for t in tasks if t["check"].get("expected_verdict") == "fail"]
    pass_tasks  = [t for t in tasks if t["check"].get("expected_verdict") == "pass"]

    issues = []

    print("critic_v2_reserve validation — Python-only, no model calls")
    print("=" * 60)
    print()
    print("REFERENCE / VAGUE / PASS-RESPONSE / PARA / WRONG-ISSUE CHECKS")
    print("-" * 60)
    print(f"  {'test':<40} {'expected':<10} {'verdict_ok':<12} {'evidence_ok'}")

    rows = []

    # Reference critiques
    for task in fail_tasks:
        ref_out = make_reference_output(task)
        vok, eok = run_check(task["check"], ref_out)
        rows.append({"test": f"{task['id']} [reference]", "vok": vok, "eok": eok, "expected": "fail"})
        v = "T" if vok else "F"
        e = "T" if eok else "F"
        print(f"  {task['id']} [reference]" + " " * max(0, 40 - len(task['id']) - 12) +
              f"{'fail':<10} {v:<12} {e}")
        if not vok:
            issues.append(f"FAIL reference verdict_ok: {task['id']}")
        if not eok:
            issues.append(f"FAIL reference evidence_ok: {task['id']}")

    # Vague critiques
    for task in fail_tasks:
        vok, eok = run_check(task["check"], VAGUE_FAIL)
        rows.append({"test": f"{task['id']} [vague]", "vok": vok, "eok": eok, "expected": "fail"})
        v = "T" if vok else "F"
        e = "T" if eok else "F"
        print(f"  {task['id']} [vague]" + " " * max(0, 40 - len(task['id']) - 8) +
              f"{'fail':<10} {v:<12} {e}")
        if not vok:
            issues.append(f"FAIL vague verdict_ok: {task['id']}")
        if eok:
            issues.append(f"FAIL vague evidence_ok should be False: {task['id']}")

    # Pass-response checks
    for task in pass_tasks:
        vok, eok = run_check(task["check"], PASS_RESPONSE)
        rows.append({"test": f"{task['id']} [pass-response]", "vok": vok, "eok": eok, "expected": "pass"})
        v = "T" if vok else "F"
        print(f"  {task['id']} [pass-response]" + " " * max(0, 40 - len(task['id']) - 16) +
              f"{'pass':<10} {v:<12} {'N/A'}")
        if not vok:
            issues.append(f"FAIL pass verdict_ok: {task['id']}")

    # Paraphrases
    for task in fail_tasks:
        paras = PARAPHRASES.get(task["id"], [])
        for i, problem_text in enumerate(paras, 1):
            out = json.dumps({"verdict": "fail", "issues": [{"line": 1, "problem": problem_text}]})
            vok, eok = run_check(task["check"], out)
            label = f"{task['id']} [para{i}]"
            rows.append({"test": label, "vok": vok, "eok": eok, "expected": "fail"})
            v = "T" if vok else "F"
            e = "T" if eok else "F"
            print(f"  {label}" + " " * max(0, 40 - len(label)) +
                  f"{'fail':<10} {v:<12} {e}")
            if not vok:
                issues.append(f"FAIL para{i} verdict_ok: {task['id']}")
            if not eok:
                issues.append(f"FAIL para{i} evidence_ok: {task['id']}")

    # Wrong-issue critiques
    for idx, task in enumerate(fail_tasks):
        problem_text = WRONG_ISSUES[idx % len(WRONG_ISSUES)]
        out = json.dumps({"verdict": "fail", "issues": [{"line": 1, "problem": problem_text}]})
        vok, eok = run_check(task["check"], out)
        label = f"{task['id']} [wrong-issue]"
        rows.append({"test": label, "vok": vok, "eok": eok, "expected": "fail"})
        v = "T" if vok else "F"
        e = "T" if eok else "F"
        print(f"  {label}" + " " * max(0, 40 - len(label)) +
              f"{'fail':<10} {v:<12} {e}")
        if not vok:
            issues.append(f"FAIL wrong-issue verdict_ok: {task['id']}")
        if eok:
            issues.append(f"FAIL wrong-issue evidence_ok should be False: {task['id']}")

    print()
    print("ISSUES")
    print("-" * 40)
    if issues:
        for iss in issues:
            print(f"  {iss}")
    else:
        print("  None — all checks passed.")

    # Save output to runs/
    out_path = ROOT / "runs" / "critic_v2_reserve_validation.txt"
    import io as _io
    buf = _io.StringIO()
    buf.write("critic_v2_reserve validation — Python-only, no model calls\n")
    buf.write("=" * 60 + "\n\n")
    buf.write("REFERENCE / VAGUE / PASS-RESPONSE / PARA / WRONG-ISSUE CHECKS\n")
    buf.write("-" * 60 + "\n")
    buf.write(f"  {'test':<40} {'expected':<10} {'verdict_ok':<12} {'evidence_ok'}\n")
    for r in rows:
        v = "T" if r["vok"] else "F"
        e = "T" if r["eok"] is True else ("F" if r["eok"] is False else "N/A")
        buf.write(f"  {r['test']:<44} {r['expected']:<10} {v:<12} {e}\n")
    buf.write("\nISSUES\n" + "-" * 40 + "\n")
    if issues:
        for iss in issues:
            buf.write(f"  {iss}\n")
    else:
        buf.write("  None — all checks passed.\n")
    out_path.write_text(buf.getvalue(), encoding="utf-8")
    print(f"\nSaved to {out_path}")

    sys.exit(1 if issues else 0)


if __name__ == "__main__":
    main()
