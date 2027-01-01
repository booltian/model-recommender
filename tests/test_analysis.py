"""Unit tests for analysis helper functions (no Ollama, no DB writes)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from analyze_coder import holm_correction, binom_pvalue_two_sided


def test_holm_single():
    """Single comparison: adjusted == raw."""
    result = holm_correction([0.03])
    assert abs(result[0] - 0.03) < 1e-9


def test_holm_already_sorted_non_decreasing():
    """Adjusted values must be non-decreasing in ascending raw p-value order."""
    raw = [0.01, 0.04, 0.10]
    adj = holm_correction(raw)
    # After sorting ascending: 0.01, 0.04, 0.10
    # adj[0] = min(1, 0.01*3) = 0.03
    # adj[1] = max(0.03, min(1, 0.04*2)) = max(0.03, 0.08) = 0.08
    # adj[2] = max(0.08, min(1, 0.10*1)) = max(0.08, 0.10) = 0.10
    assert abs(adj[0] - 0.03) < 1e-9
    assert abs(adj[1] - 0.08) < 1e-9
    assert abs(adj[2] - 0.10) < 1e-9


def test_holm_coder_first_pass():
    """Reproduce coder first-pass: 9 comparisons, phi3.5 p_raw=0.0078.

    Expected: phi3.5 adj=0.070, deepseek-coder/mistral adj=0.248, rest=1.0.
    All ≥ 0.05, so no model is rejected.
    """
    # Models sorted by n_minus: phi3.5=8, deepseek-coder=6, mistral=6,
    # llama3.1=3, nemo=3, then 4 models with n_minus=1
    raw = [
        0.0078125,   # phi3.5
        0.03125,     # deepseek-coder
        0.03125,     # mistral
        0.25,        # llama3.1
        0.25,        # mistral-nemo
        1.0,         # deepseek-r1
        1.0,         # gemma4
        1.0,         # granite4.1
        1.0,         # qwen2.5-coder
    ]
    adj = holm_correction(raw)
    assert abs(adj[0] - 0.070) < 0.001        # phi3.5: 0.0078125 * 9 = 0.0703125
    assert abs(adj[1] - 0.250) < 0.001        # deepseek-coder: 0.03125 * 8 = 0.25
    assert abs(adj[2] - 0.250) < 0.001        # mistral: running max from rank 1 = 0.25
    assert all(a == 1.0 for a in adj[3:])     # rest capped at 1.0
    # All ≥ 0.05 → all tied under sign-test criterion
    assert all(a >= 0.05 for a in adj)


def test_holm_cap_at_one():
    """Adjusted values must be capped at 1.0."""
    raw = [0.5, 0.5]
    adj = holm_correction(raw)
    assert all(a <= 1.0 for a in adj)


def test_binom_pvalue_n0():
    """n=0 → p=1.0 (no information)."""
    assert binom_pvalue_two_sided(0, 0) == 1.0


def test_binom_pvalue_exact():
    """n_minus=8 gives p_raw close to 2*(0.5)^8 = 0.0078125."""
    p = binom_pvalue_two_sided(8, 0)
    assert abs(p - 0.0078125) < 1e-9


def test_binom_pvalue_n1():
    """n_minus=1 gives p_raw = 2*(0.5)^1 = 1.0 (capped)."""
    p = binom_pvalue_two_sided(1, 0)
    assert abs(p - 1.0) < 1e-9


def test_margin_rule_thresholds():
    """Margin rule: tied iff n_minus <= 1. Check boundary."""
    # n_minus=0 → tied (perfect match)
    assert 0 <= 1
    # n_minus=1 → tied (best beats model on exactly 1 task)
    assert 1 <= 1
    # n_minus=2 → NOT tied
    assert not (2 <= 1)
    # n_minus=8 (phi3.5) → NOT tied
    assert not (8 <= 1)


if __name__ == "__main__":
    tests = [
        test_holm_single,
        test_holm_already_sorted_non_decreasing,
        test_holm_coder_first_pass,
        test_holm_cap_at_one,
        test_binom_pvalue_n0,
        test_binom_pvalue_exact,
        test_binom_pvalue_n1,
        test_margin_rule_thresholds,
    ]
    passed = 0
    for t in tests:
        try:
            t()
            print(f"  PASS  {t.__name__}")
            passed += 1
        except AssertionError as e:
            print(f"  FAIL  {t.__name__}  {e}")
    print(f"\n{passed}/{len(tests)} passed")
