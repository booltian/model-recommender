"""tests/test_vqa_check.py -- deterministic image-question scoring (vqa_check.py, section 52). No model calls.

Run: python3 tests/test_vqa_check.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vqa_check import normalise, passes, verbose


class Normalise(unittest.TestCase):
    def test_case_space_and_edges(self):
        self.assertEqual(normalise("  **Export**. "), "export")
        self.assertEqual(normalise('"Save As"'), "save as")
        self.assertEqual(normalise("“Render”"), "render")

    def test_numbers(self):
        self.assertEqual(normalise("1,024"), "1024")
        self.assertEqual(normalise("12,345,678"), "12345678")
        self.assertEqual(normalise("42."), "42")
        self.assertEqual(normalise("3,14"), "3,14")  # not a thousands group: kept
        self.assertEqual(normalise("v1.2"), "v1.2")
        self.assertEqual(normalise("1e-5"), "1e-5")

    def test_percent_kept(self):
        self.assertEqual(normalise("42%"), "42%")


class Passes(unittest.TestCase):
    def test_exact_after_normalising(self):
        self.assertTrue(passes("**42**", ["42"]))
        self.assertTrue(passes("Export.", ["export"]))
        self.assertTrue(passes("42%", ["42", "42%"]))

    def test_no_containment(self):
        self.assertFalse(passes("The answer is 42", ["42"]))
        self.assertFalse(passes("42 or 43", ["42"]))
        self.assertFalse(passes("142", ["42"]))

    def test_empty_never_passes(self):
        self.assertFalse(passes("", ["42"]))
        self.assertFalse(passes("...", ["..."]))
        self.assertFalse(passes("42", [""]))

    def test_units_not_guessed(self):
        self.assertFalse(passes("42%", ["42"]))
        self.assertFalse(passes("grey", ["gray"]))


class Verbose(unittest.TestCase):
    def test_flags_extra_text_only(self):
        self.assertTrue(verbose("The answer is 42.", ["42"]))
        self.assertFalse(verbose("42", ["42"]))
        self.assertFalse(verbose("142", ["42"]))
        self.assertFalse(verbose("43", ["42"]))


if __name__ == "__main__":
    unittest.main()
