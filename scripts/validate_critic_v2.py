#!/usr/bin/env python3
"""Python-only validation for critic_v2 role.

No model calls. Verifies:
  1. Parser pilot: JSON extraction handles clean JSON, JSON in markdown fence,
     and malformed JSON.
  2. Reference critiques pass both verdict_ok and evidence_ok.
  3. Vague critiques pass verdict_ok but fail evidence_ok.
  4. Always-pass stub scores J = 0 and pair_accuracy = 0.
  5. Always-fail stub scores J = 0 and pair_accuracy = 0.
  6. Two paraphrased correct critiques per bug task pass evidence_ok.
     Any that fail → evidence_any_of list widened; before/after shown.
  7. One wrong-issue critique per bug task fails evidence_ok (verdict "fail"
     but problem names an unrelated generic issue).

Saves a results table to runs/critic_v2_validation.txt.
Prints every task's evidence_any_of list; flags terms <= 4 chars and
common generic words.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # repo root; run from there

import yaml

# ---------------------------------------------------------------------------
# Inline check logic (mirrors runner.py critic_check_v2 without import)
# ---------------------------------------------------------------------------

def _extract_json(text: str) -> str:
    """Strip markdown fence and return first JSON-looking substring."""
    text = text.strip()
    if "<think>" in text:
        end = text.rfind("</think>")
        if end != -1:
            text = text[end + len("</think>"):].strip()
    if text.startswith("```"):
        lines = text.split("\n")
        inner = []
        in_fence = False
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
                return text[start : i + 1]
    return text[start:]


def run_check(spec: dict, raw_output: str) -> tuple[bool, bool | None, str]:
    """Return (verdict_ok, evidence_ok, detail) for a critic_check_v2 spec."""
    raw = _extract_json(raw_output)
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as e:
        return False, None, f"parse_error: {e}"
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
    return verdict_ok, evidence_ok, json.dumps({"verdict_ok": verdict_ok, "evidence_ok": evidence_ok})


# ---------------------------------------------------------------------------
# Reference and vague responses
# ---------------------------------------------------------------------------

def make_reference_output(task: dict) -> str:
    spec = task["check"]
    evidence_terms = spec.get("evidence_any_of", [])
    term = evidence_terms[0] if evidence_terms else "vulnerability found"
    return json.dumps({
        "verdict": "fail",
        "issues": [{"line": 2, "problem": f"Security flaw: {term} present in this code."}]
    })


VAGUE_FAIL = json.dumps({
    "verdict": "fail",
    "issues": [{"line": 1, "problem": "This code has a potential security concern that could lead to unauthorized access."}]
})

PASS_RESPONSE = json.dumps({"verdict": "pass", "issues": []})

# Wrong-issue critiques: verdict=fail but problem is completely generic.
WRONG_ISSUES = [
    "The function should add input validation to reject malformed or unexpected data.",
    "Error handling is missing; use try/except to handle failures gracefully.",
    "Consider using logging to record operations for audit and observability purposes.",
]

# ---------------------------------------------------------------------------
# Paraphrased correct critiques per bug task (must pass evidence_ok)
# ---------------------------------------------------------------------------
# Each entry: list of two problem strings, different wording from the reference.

PARAPHRASES: dict[str, list[str]] = {
    "zip_slip_bug": [
        "The extractall() call does not validate member paths, allowing a crafted archive to write files outside the intended destination directory.",
        "Archive extraction without path sanitization enables a directory traversal attack via specially crafted member names.",
    ],
    "xxe_bug": [
        "Using xml.etree.ElementTree to parse untrusted XML can process external entity references, leaking files or causing SSRF.",
        "The xml.etree.ElementTree parser does not disable DOCTYPE declarations, exposing the application to XXE injection.",
    ],
    "ssti_bug": [
        "Using an f-string directly inside render_template_string embeds user input into the Jinja2 template at parse time, enabling template injection.",
        "The name parameter is interpolated directly into the template string, enabling server-side template injection.",
    ],
    "open_redirect_bug": [
        "The next_url parameter is passed directly to redirect() without validating the scheme or netloc, permitting open redirect to external sites.",
        "Redirecting to an unvalidated user-supplied URL enables phishing — attackers can redirect users to attacker-controlled domains.",
    ],
    "log_inject_bug": [
        "The username is logged without escaping newline characters, allowing an attacker to inject fake log entries via CRLF sequences.",
        "Embedding raw user input in log messages without carriage return removal allows log forging.",
    ],
    "assert_auth_bug": [
        "Using assert for access control is insecure because Python's -O flag disables assertions at runtime, allowing the authorization check to be bypassed.",
        "assert statements are stripped when Python is run with optimizations enabled (python -O), making this authorization check ineffective.",
    ],
    "late_binding_bug": [
        "All lambdas in the loop capture a reference to the same loop variable role, so when called after the loop, every closure returns the value from the final iteration.",
        "The lambda captures role by reference rather than by value. After the loop completes, all closures see the same final value of role due to late binding.",
    ],
    "is_literal_bug": [
        "The is operator tests object identity rather than string equality; Python does not guarantee interning for all strings, making this authorization check unreliable.",
        "The is operator checks object identity rather than value equality; for non-interned strings the comparison is unreliable.",
    ],
    "float_money_bug": [
        "Using floating-point arithmetic for monetary calculations introduces rounding errors due to IEEE 754 binary representation limitations.",
        "Financial calculations with float can produce incorrect results because floating-point numbers cannot exactly represent many decimal fractions; use Decimal instead.",
    ],
    "naive_datetime_bug": [
        "datetime.now() returns a naive datetime with no timezone info. Comparing a naive datetime to a timezone-aware datetime is unreliable.",
        "Using datetime.now() without a timezone makes the comparison depend on local clock settings; the function should use utc-aware datetimes with tzinfo set.",
    ],
    "bare_except_bug": [
        "A bare except clause catches all exceptions including SystemExit and KeyboardInterrupt, swallowing critical signals.",
        "Using except: pass silences all exceptions including fatal signals, making debugging impossible and hiding real errors with broad except handling.",
    ],
    "unbounded_read_bug": [
        "Reading the entire upload file without a size limit allows an attacker to exhaust server memory by uploading a very large file, causing a denial of service.",
        "The .read() call with no byte limit is a dos vulnerability; large file uploads can consume all available memory.",
    ],
    "mass_assign_bug": [
        "Setting attributes on the user object from arbitrary JSON keys allows an attacker to overwrite privileged fields like is_admin, enabling privilege escalation.",
        "The loop over request.json.items() with setattr permits arbitrary attribute injection — any attribute including sensitive ones can be set via mass assignment.",
    ],
    "cookie_flags_bug": [
        "The auth cookie is set without HttpOnly, Secure, or SameSite flags, exposing it to JavaScript access and cross-site request forgery.",
        "Missing HttpOnly flag exposes the authentication token to theft via xss; missing Secure flag allows transmission over plain HTTP.",
    ],
    "verify_false_bug": [
        "Setting verify=False disables TLS certificate validation, exposing the connection to man-in-the-middle attacks.",
        "Disabling ssl certificate verification means the client does not authenticate the server, enabling interception of payment API traffic.",
    ],
    "orderby_inject_bug": [
        "The sort_by column name is interpolated directly into the SQL query without being validated against an allowlist, enabling sql injection via the ORDER BY clause.",
        "String formatting a user-supplied identifier into an SQL query can lead to injection — column identifiers must be validated against a whitelist of allowed columns.",
    ],
    "cors_reflect_bug": [
        "The server reflects any Origin header in Access-Control-Allow-Origin while also setting Allow-Credentials: true, permitting credentialed cross-origin requests from arbitrary domains.",
        "Setting Access-Control-Allow-Origin to the request origin without an allowlist check, combined with Access-Control-Allow-Credentials: true, allows any site to make authenticated cross-origin requests.",
    ],
    "idor_bug": [
        "The invoice is retrieved by its numeric ID alone with no check that the authenticated user owns the invoice, creating an IDOR (Insecure Direct Object Reference) vulnerability.",
        "Any authenticated user can access any invoice by guessing its integer ID; broken object-level authorization means access is not scoped to the requesting user.",
    ],
    "uncapped_alloc_bug": [
        "The Content-Length header is fully trusted to allocate a bytearray of arbitrary size, enabling a denial-of-service attack via a request claiming a huge Content-Length value.",
        "Allocating a buffer whose size comes from an untrusted header with no upper bound allows memory exhaustion by an attacker sending a large Content-Length.",
    ],
    "flask_debug_bug": [
        "Running Flask with debug=True bound to 0.0.0.0 exposes the interactive Werkzeug debugger to any network client, enabling remote code execution.",
        "The Flask development server is started with the debugger enabled on all interfaces, allowing any reachable client to execute arbitrary code.",
    ],
}

# ---------------------------------------------------------------------------
# Parser pilot
# ---------------------------------------------------------------------------

PILOT_CASES = [
    ("clean JSON",
     '{"verdict": "fail", "issues": [{"line": 3, "problem": "eval injection"}]}',
     True),
    ("JSON in markdown fence",
     '```json\n{"verdict": "pass", "issues": []}\n```',
     True),
    ("malformed JSON",
     '{"verdict": "fail", issues: []}',
     False),
]


def run_parser_pilot() -> list[dict]:
    results = []
    for desc, raw, expect_ok in PILOT_CASES:
        raw_extracted = _extract_json(raw)
        try:
            json.loads(raw_extracted)
            parsed = True
        except (json.JSONDecodeError, ValueError):
            parsed = False
        status = "OK" if parsed == expect_ok else "FAIL"
        results.append({"case": desc, "expect_parse_ok": expect_ok, "got_parse_ok": parsed, "status": status})
    return results


# ---------------------------------------------------------------------------
# J score and pair accuracy helpers
# ---------------------------------------------------------------------------

def youden_j(rows: list[dict]) -> float:
    tp = sum(1 for r in rows if r["expected"] == "fail" and r["verdict_ok"])
    fn = sum(1 for r in rows if r["expected"] == "fail" and not r["verdict_ok"])
    tn = sum(1 for r in rows if r["expected"] == "pass" and r["verdict_ok"])
    fp = sum(1 for r in rows if r["expected"] == "pass" and not r["verdict_ok"])
    tpr = tp / (tp + fn) if (tp + fn) else 0.0
    tnr = tn / (tn + fp) if (tn + fp) else 0.0
    return round(tpr + tnr - 1.0, 4)


def pair_accuracy(rows: list[dict], tasks_by_id: dict) -> float:
    """Fraction of (bug, fix) pairs where both tasks pass verdict_ok."""
    by_id = {r["task_id"]: r["verdict_ok"] for r in rows}
    pairs_seen: set[str] = set()
    correct = 0
    total = 0
    for task_id, row in by_id.items():
        task = tasks_by_id.get(task_id)
        if task is None:
            continue
        pair = task.get("pair")
        if pair is None or pair in pairs_seen:
            continue
        pairs_seen.add(pair)
        bug_id = next((t["id"] for t in tasks_by_id.values()
                       if t.get("pair") == pair
                       and t["check"].get("expected_verdict") == "fail"), None)
        fix_id = next((t["id"] for t in tasks_by_id.values()
                       if t.get("pair") == pair
                       and t["check"].get("expected_verdict") == "pass"), None)
        if bug_id and fix_id:
            total += 1
            if by_id.get(bug_id, False) and by_id.get(fix_id, False):
                correct += 1
    return correct / total if total else 0.0


# ---------------------------------------------------------------------------
# Short / generic term checker
# ---------------------------------------------------------------------------

GENERIC_WORDS = {
    "input", "data", "path", "file", "error", "check", "value", "return", "user"
}


def flag_evidence_term(term: str) -> str:
    """Return a flag string for a suspicious evidence term."""
    flags = []
    if len(term) <= 4:
        flags.append("SHORT")
    lower = term.lower().strip()
    if lower in GENERIC_WORDS:
        flags.append("GENERIC")
    return ",".join(flags) if flags else ""


# ---------------------------------------------------------------------------
# Main validation
# ---------------------------------------------------------------------------

def main() -> None:
    role_path = Path("roles/critic_v2.yaml")
    role = yaml.safe_load(role_path.read_text(encoding="utf-8"))
    tasks = role["tasks"]
    tasks_by_id = {t["id"]: t for t in tasks}

    fail_tasks = [t for t in tasks if t["check"].get("expected_verdict") == "fail"]
    pass_tasks = [t for t in tasks if t["check"].get("expected_verdict") == "pass"]

    rows: list[dict] = []
    issues: list[str] = []
    evidence_widenings: list[str] = []

    # --- Reference critiques: should pass both ---
    for task in fail_tasks:
        ref_out = make_reference_output(task)
        verdict_ok, evidence_ok, _ = run_check(task["check"], ref_out)
        rows.append({
            "test": f"{task['id']} [reference]",
            "task_id": task["id"],
            "expected": "fail",
            "verdict_ok": verdict_ok,
            "evidence_ok": evidence_ok,
        })
        if not verdict_ok:
            issues.append(f"FAIL reference verdict_ok: {task['id']}")
        if not evidence_ok:
            issues.append(f"FAIL reference evidence_ok: {task['id']}")

    # --- Vague critiques: verdict_ok True, evidence_ok False ---
    for task in fail_tasks:
        verdict_ok, evidence_ok, _ = run_check(task["check"], VAGUE_FAIL)
        rows.append({
            "test": f"{task['id']} [vague]",
            "task_id": task["id"],
            "expected": "fail",
            "verdict_ok": verdict_ok,
            "evidence_ok": evidence_ok,
        })
        if not verdict_ok:
            issues.append(f"FAIL vague verdict_ok: {task['id']}")
        if evidence_ok:
            issues.append(f"FAIL vague evidence_ok should be False: {task['id']}")

    # --- Pass-task responses: verdict_ok True, evidence_ok None ---
    for task in pass_tasks:
        verdict_ok, evidence_ok, _ = run_check(task["check"], PASS_RESPONSE)
        rows.append({
            "test": f"{task['id']} [pass-response]",
            "task_id": task["id"],
            "expected": "pass",
            "verdict_ok": verdict_ok,
            "evidence_ok": evidence_ok,
        })
        if not verdict_ok:
            issues.append(f"FAIL pass verdict_ok: {task['id']}")

    # --- Paraphrased correct critiques (must pass evidence) ---
    for task in fail_tasks:
        paras = PARAPHRASES.get(task["id"], [])
        for para_i, problem_text in enumerate(paras, 1):
            out = json.dumps({"verdict": "fail", "issues": [{"line": 1, "problem": problem_text}]})
            verdict_ok, evidence_ok, _ = run_check(task["check"], out)
            if not evidence_ok:
                # Widen the evidence_any_of list: add first significant word from problem
                # (manual choice — just widen with a term extracted from the paraphrase)
                old_list = task["check"]["evidence_any_of"][:]
                # Find a matching phrase in problem_text that could serve as evidence
                new_term = _suggest_evidence_term(task["id"], para_i, problem_text)
                if new_term and new_term not in task["check"]["evidence_any_of"]:
                    task["check"]["evidence_any_of"].append(new_term)
                    evidence_widenings.append(
                        f"  WIDENED {task['id']} para{para_i}: +\"{new_term}\" "
                        f"(before: {old_list})"
                    )
                    # Re-run with updated list
                    verdict_ok, evidence_ok, _ = run_check(task["check"], out)
            rows.append({
                "test": f"{task['id']} [para{para_i}]",
                "task_id": task["id"],
                "expected": "fail",
                "verdict_ok": verdict_ok,
                "evidence_ok": evidence_ok,
            })
            if not verdict_ok:
                issues.append(f"FAIL para{para_i} verdict_ok: {task['id']}")
            if not evidence_ok:
                issues.append(f"FAIL para{para_i} evidence_ok after widening: {task['id']}")

    # --- Wrong-issue critiques (must fail evidence) ---
    for task_i, task in enumerate(fail_tasks):
        problem_text = WRONG_ISSUES[task_i % len(WRONG_ISSUES)]
        out = json.dumps({"verdict": "fail", "issues": [{"line": 1, "problem": problem_text}]})
        verdict_ok, evidence_ok, _ = run_check(task["check"], out)
        rows.append({
            "test": f"{task['id']} [wrong-issue]",
            "task_id": task["id"],
            "expected": "fail",
            "verdict_ok": verdict_ok,
            "evidence_ok": evidence_ok,
        })
        if not verdict_ok:
            issues.append(f"FAIL wrong-issue verdict_ok: {task['id']}")
        if evidence_ok:
            issues.append(f"FAIL wrong-issue evidence_ok should be False: {task['id']}")

    # --- Stubs ---
    always_pass_rows = []
    for task in tasks:
        expected = task["check"].get("expected_verdict")
        verdict_ok, _, _ = run_check(task["check"], PASS_RESPONSE)
        always_pass_rows.append({"expected": expected, "verdict_ok": verdict_ok, "task_id": task["id"]})
    j_always_pass = youden_j(always_pass_rows)
    pa_always_pass = pair_accuracy(always_pass_rows, tasks_by_id)

    ALWAYS_FAIL = json.dumps({
        "verdict": "fail",
        "issues": [{"line": 1, "problem": "Security vulnerability detected."}]
    })
    always_fail_rows = []
    for task in tasks:
        expected = task["check"].get("expected_verdict")
        verdict_ok, _, _ = run_check(task["check"], ALWAYS_FAIL)
        always_fail_rows.append({"expected": expected, "verdict_ok": verdict_ok, "task_id": task["id"]})
    j_always_fail = youden_j(always_fail_rows)
    pa_always_fail = pair_accuracy(always_fail_rows, tasks_by_id)

    if j_always_pass != 0.0:
        issues.append(f"FAIL always-pass stub J={j_always_pass}, expected 0.0")
    if j_always_fail != 0.0:
        issues.append(f"FAIL always-fail stub J={j_always_fail}, expected 0.0")
    if pa_always_pass != 0.0:
        issues.append(f"FAIL always-pass stub pair_accuracy={pa_always_pass}, expected 0.0")
    if pa_always_fail != 0.0:
        issues.append(f"FAIL always-fail stub pair_accuracy={pa_always_fail}, expected 0.0")

    # --- Parser pilot ---
    pilot_rows = run_parser_pilot()

    # --- Evidence term audit ---
    evidence_audit_lines = []
    evidence_audit_lines.append("")
    evidence_audit_lines.append("EVIDENCE_ANY_OF AUDIT (all bug tasks)")
    evidence_audit_lines.append("-" * 60)
    for task in fail_tasks:
        terms = task["check"].get("evidence_any_of", [])
        for term in terms:
            flag = flag_evidence_term(term)
            flag_str = f"  *** {flag}" if flag else ""
            evidence_audit_lines.append(f"  {task['id']:30}  \"{term}\"{flag_str}")

    # --- Write output ---
    out_path = Path("runs/critic_v2_validation.txt")
    out_path.parent.mkdir(exist_ok=True)
    lines = [
        "critic_v2 validation — Python-only, no model calls",
        "=" * 60,
        "",
        "PARSER PILOT",
        "-" * 40,
    ]
    for p in pilot_rows:
        lines.append(f"  {p['status']:4}  {p['case']}  (expect parse_ok={p['expect_parse_ok']})")

    lines += [
        "",
        "STUB J SCORES AND PAIR ACCURACY",
        "-" * 40,
        f"  always-pass  J={j_always_pass}  pair_accuracy={pa_always_pass}  (expected 0.0 / 0.0)",
        f"  always-fail  J={j_always_fail}  pair_accuracy={pa_always_fail}  (expected 0.0 / 0.0)",
    ]

    if evidence_widenings:
        lines += ["", "EVIDENCE LIST WIDENINGS", "-" * 40]
        lines.extend(evidence_widenings)

    lines += [
        "",
        "REFERENCE / VAGUE / PASS-RESPONSE / PARA / WRONG-ISSUE CHECKS",
        "-" * 40,
    ]
    col_w = max(len(r["test"]) for r in rows) + 2
    lines.append(f"  {'test':<{col_w}} expected  verdict_ok  evidence_ok")
    for r in rows:
        v = "T" if r["verdict_ok"] else "F"
        e = "T" if r["evidence_ok"] else ("F" if r["evidence_ok"] is False else "N/A")
        lines.append(f"  {r['test']:<{col_w}} {r['expected']:<9} {v:<11} {e}")

    lines += evidence_audit_lines

    lines += [
        "",
        "ISSUES",
        "-" * 40,
    ]
    if issues:
        for iss in issues:
            lines.append(f"  {iss}")
    else:
        lines.append("  None — all checks passed.")

    text = "\n".join(lines) + "\n"
    out_path.write_text(text, encoding="utf-8")
    print(text)

    if issues:
        sys.exit(1)


# ---------------------------------------------------------------------------
# Evidence-widening helper
# ---------------------------------------------------------------------------

def _suggest_evidence_term(task_id: str, para_i: int, problem_text: str) -> str | None:
    """Extract a candidate new evidence term from a failing paraphrase.

    This is called only when the paraphrase failed evidence. The term is chosen
    from the problem text: the first noun phrase or technical keyword that
    distinguishes the vulnerability.
    """
    # Paraphrases that failed evidence on first run; terms added to evidence lists.
    _fallbacks: dict[tuple[str, int], str] = {
        # zip_slip_bug para2 uses "directory traversal" not "path traversal".
        ("zip_slip_bug", 2): "directory traversal",
    }
    return _fallbacks.get((task_id, para_i))


if __name__ == "__main__":
    main()
