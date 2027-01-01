#!/usr/bin/env python3
"""Tests for runner._evidence_term_matches — no Ollama, no model calls.

Verifies lookbehind behaviour: a term preceded by [a-z0-9_] must NOT match.

Run from project root:
    python tests/test_evidence_match.py
    python -m pytest tests/test_evidence_match.py -v
"""
import sys
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from runner import _evidence_term_matches

SEP = "─" * 60


def _packed(text: str) -> str:
    """Wrap text in the same JSON envelope as the real check uses."""
    return json.dumps({"verdict": "fail", "issues": [{"line": 1, "problem": text}]}).lower()


def run_tests() -> tuple[int, int]:
    passed = failed = 0

    cases = [
        # (description, text, term, expected_bool)
        # --- lookbehind blocks ---
        ("identity must NOT match entity",
         _packed("identity"), "entity", False),
        ("insecure must NOT match secure",
         _packed("insecure"), "secure", False),
        ("insecure flag must NOT match secure flag",
         _packed("insecure flag"), "secure flag", False),
        ("beware must NOT match aware",
         _packed("beware"), "aware", False),
        # --- trivially absent (also must not match) ---
        ("beware must NOT match tz-aware",
         _packed("beware"), "tz-aware", False),
        ("insecure must NOT match secure flag",
         _packed("insecure"), "secure flag", False),
        # --- lookbehind allows ---
        ("enumerate MUST match enumerat",
         _packed("enumerate"), "enumerat", True),
        ("== instead MUST match ==",
         _packed("== instead of is"), "==", True),
        ("use == instead MUST match instead",
         _packed("use == instead of is"), "instead", True),
        # --- start-of-word (space or start of string) ---
        ("bypass at start MUST match bypass",
         _packed("bypass"), "bypass", True),
        ("denial in text MUST match denial",
         _packed("a denial of service"), "denial", True),
        # --- hyphen is not [a-z0-9_], so term after hyphen matches ---
        ("tz-aware MUST match aware",
         _packed("tz-aware datetime"), "aware", True),
    ]

    for desc, text, term, expected in cases:
        result = _evidence_term_matches(term, text)
        ok = result == expected
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] {desc}")
        if not ok:
            print(f"         term={term!r}  expected={expected}  got={result}")
        if ok:
            passed += 1
        else:
            failed += 1

    return passed, failed


if __name__ == "__main__":
    print(SEP)
    print("test_evidence_match")
    print(SEP)
    passed, failed = run_tests()
    print(SEP)
    print(f"{passed} passed, {failed} failed")
    sys.exit(0 if failed == 0 else 1)
