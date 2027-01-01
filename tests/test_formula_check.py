"""tests/test_formula_check.py -- the formula_v1 normaliser and exact-match scoring (section 55). No model calls.

Run: python3 tests/test_formula_check.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from formula_check import normalise, normalise_spelling, passes, verbose  # noqa: E402


class TestNormalise(unittest.TestCase):
    def test_whitespace_and_wrappers(self):
        key = r"x^2+3x-4"
        for a in (r"x^2 + 3x - 4", r"$x^2+3x-4$", r"$$ x^{2} + 3x - 4 $$", r"\[x^2+3x-4\]", r"\(x^2+3x-4\)",
                  "```latex\nx^2 + 3x - 4\n```", "```\nx^2+3x-4\n```"):
            self.assertEqual(normalise(a), normalise(key), a)

    def test_doctags_wrappers(self):
        key = r"\frac{k}{r}+x^{10}"
        body = r"\frac { k } { r } + x ^ { 1 0 }"
        for a in ("<formula>" + body + "</formula>", body + "</formula><end_of_utterance>", body + "<end_of_utterance",
                  "<formula><loc_45><loc_349><loc_110><loc_364>" + body + "</formula>",
                  "<loc_0><loc_0><loc_500><loc_500>" + body):
            self.assertTrue(passes(a, [key]), a)
        self.assertFalse(passes("<formula>x^3</formula>", ["x^2"]))
        self.assertFalse(passes("<formula></formula>", ["x"]))
        self.assertEqual(normalise("a<b>c"), "a<b>c")

    def test_left_right_displaystyle_dfrac(self):
        self.assertEqual(normalise(r"\left(1+\dfrac{1}{n}\right)^n"), normalise(r"(1+\frac{1}{n})^n"))
        self.assertEqual(normalise(r"\displaystyle\tfrac{a}{b}"), normalise(r"\frac{a}{b}"))
        self.assertEqual(normalise(r"\left.\frac{df}{dx}\right|_{x=0}"), normalise(r"\frac{df}{dx}|_{x=0}"))

    def test_arrows_are_not_left_right(self):
        self.assertEqual(normalise(r"x\rightarrow 0"), r"x\rightarrow0")
        self.assertEqual(normalise(r"a\leftarrow b"), r"a\leftarrow b")

    def test_spacing_commands(self):
        self.assertEqual(normalise(r"\int_0^\pi \sin x\,dx"), normalise(r"\int_{0}^{\pi}\sin x dx"))
        self.assertEqual(normalise(r"a\quad b\;c\!d\ e"), "abcde")

    def test_single_token_braces(self):
        self.assertEqual(normalise(r"x^{2}"), "x^2")
        self.assertEqual(normalise(r"x^{\alpha}"), r"x^\alpha")
        self.assertEqual(normalise(r"x^{10}"), "x^{10}")
        self.assertEqual(normalise(r"\frac{a}{b}"), r"\frac ab")
        self.assertEqual(normalise(r"\frac a b"), r"\frac ab")
        self.assertEqual(normalise(r"{{x}}"), "x")
        self.assertEqual(normalise(r"\{a\}"), r"\{a\}")

    def test_command_boundary_kept(self):
        self.assertNotEqual(normalise(r"\in t"), normalise(r"\int"))
        self.assertEqual(normalise(r"\sin   x"), r"\sin x")
        self.assertEqual(normalise(r"\sqrt{\alpha}"), r"\sqrt\alpha")

    def test_matrix_row_breaks_survive(self):
        key = r"\begin{pmatrix}1&2\\3&4\end{pmatrix}"
        for a in (r"\begin{pmatrix} 1 & 2 \\ 3 & 4 \end{pmatrix}", r"$$\begin{pmatrix}1 &2\\  3& 4\end{pmatrix}$$"):
            self.assertEqual(normalise(a), normalise(key), a)
        self.assertEqual(normalise(key), r"\begin{pmatrix}1&2\\3&4\end{pmatrix}")
        self.assertEqual(normalise(r"a\\(b)"), r"a\\(b)")
        self.assertNotEqual(normalise(r"1&2\\3&4"), normalise(r"1&23&4"))

    def test_case_kept(self):
        self.assertNotEqual(normalise("X^2"), normalise("x^2"))


class TestPasses(unittest.TestCase):
    def test_order_matters(self):
        self.assertFalse(passes("2^x", ["x^2"]))
        self.assertFalse(passes(r"\frac{b}{a}", [r"\frac{a}{b}"]))

    def test_no_equivalence_rules(self):
        self.assertFalse(passes(r"a\times b", [r"a\cdot b"]))
        self.assertTrue(passes(r"x\leq 1", [r"x\le 1", r"x\leq 1"]))

    def test_empty_never_passes(self):
        self.assertFalse(passes("", ["x"]))
        self.assertFalse(passes("$$", ["$"]))

    def test_verbose_is_information(self):
        self.assertTrue(verbose(r"The formula is $x^2+1$.", ["x^2+1"]))
        self.assertFalse(verbose("x^2+1", ["x^2+1"]))
        self.assertFalse(verbose("y", ["x^2+1"]))


class TestSpelling(unittest.TestCase):
    """normalise_spelling (formula_hard_v1, section 56): same formula, other LaTeX spelling."""

    def same(self, a, b):
        self.assertTrue(passes(a, [b], normalise_spelling), (a, normalise_spelling(a), normalise_spelling(b)))

    def differ(self, a, b):
        self.assertFalse(passes(a, [b], normalise_spelling), (a, normalise_spelling(a)))

    def test_grouping_braces(self):
        self.same(r"t = { \frac { - q \pm { \sqrt { q ^ { 2 } - 4 p r } } } { 2 p } }", r"t=\frac{-q\pm\sqrt{q^2-4pr}}{2p}")
        self.same(r"{\sqrt[3]{27}}=3", r"\sqrt[3]{27}=3")
        self.same(r"\alpha{xy}", r"\alpha xy")
        self.same(r"\frac{{a+b}}{c}", r"\frac{a+b}{c}")

    def test_braces_that_matter_stay(self):
        self.differ(r"x^{ab}", r"x^ab")
        self.differ(r"\frac{a+b}{c}", r"\frac a+bc")
        self.differ(r"\sqrt{x+1}", r"\sqrt x+1")
        self.differ(r"\overline{ab}", r"\overline ab")
        self.differ(r"\{a,b\}", "a,b")
        self.assertIn(r"{m\choose j}", normalise_spelling(r"1+{m \choose j}"))
        self.assertIn(r"{a\over b}", normalise_spelling(r"1+{a \over b}"))
        self.same(r"(x_i-{\overline{{x}}})^2", r"(x_i-\overline{x})^2")  # \overline is not \over (section 56.R)
        self.assertIn(r"{a+b}^2", normalise_spelling(r"{a+b}^2"))

    def test_operator_names_and_sizes(self):
        self.same(r"\operatorname* { l i m } _ { t \to 0 } t", r"\lim_{t\to 0}t")
        self.same(r"\operatorname{sin}x", r"\sin x")
        self.differ(r"\operatorname{foo}x", r"\sin x")
        self.same(r"\scriptstyle { \binom { m } { j } } = 1", r"\binom{m}{j}=1")
        self.same(r"\alpha\scriptscriptstyle x", r"\alpha x")

    def test_matrix_spellings(self):
        key = r"\begin{pmatrix}1&2\\3&4\end{pmatrix}"
        for a in (r"\left( \begin{array} { l l } { 1 } & { 2 } \\ { 3 } & { 4 } \end{array} \right)",
                  r"(\begin{matrix}1&2\\3&4\end{matrix})"):
            self.same(a, key)
        self.same(r"\left[\begin{array}{c}c\\7\end{array}\right]", r"\begin{bmatrix}c\\7\end{bmatrix}")
        self.same(r"\left|\begin{array}{rr}a&b\\c&d\end{array}\right|", r"\begin{vmatrix}a&b\\c&d\end{vmatrix}")
        self.differ(r"\begin{bmatrix}1&2\\3&4\end{bmatrix}", key)
        self.differ(r"\begin{matrix}1&2\\3&4\end{matrix}", key)
        self.differ(r"\begin{pmatrix}1&2\\3&9\end{pmatrix}", key)
        self.differ(r"\left(\begin{array}{c|c}1&2\\3&4\end{array}\right)", key)  # draws a line between the columns

    def test_wrong_formulas_still_fail(self):
        self.differ(r"\sqrt{a^2+b^2}", r"\sqrt{(a^2+b^2)}")
        self.differ(r"\frac{h}{2}", r"\frac{\hbar}{2}")
        self.differ(r"a\times b", r"a\cdot b")

    def test_broken_latex_is_left_alone(self):
        for a in (r"\frac{a}{b", "a}b", r"x^", r"\sqrt[3", "{", ""):
            self.assertEqual(normalise_spelling(a), normalise(a), a)
        for a in (chr(92) + "frac{", "{", chr(92) + "sqrt["):  # a model stuck in a loop must not stop the run
            self.assertFalse(passes(a * 2000, ["x"], normalise_spelling))

    def test_default_is_still_the_frozen_formula_v1_scoring(self):
        self.assertFalse(passes(r"{\frac{a}{b}}", [r"\frac{a}{b}"]))


if __name__ == "__main__":
    unittest.main()
