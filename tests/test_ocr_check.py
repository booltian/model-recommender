"""tests/test_ocr_check.py -- ocr_check.py and the ocr_v1 expected texts. No model calls.

Run: python3 tests/test_ocr_check.py
"""
import hashlib
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import yaml

import ocr_check as oc


class TestWords(unittest.TestCase):
    def test_edges_stripped_inside_kept(self):
        self.assertEqual(oc.words("Save changes before closing? [ Save ]"), ["Save", "changes", "before", "closing", "Save"])
        self.assertEqual(oc.words("OLLAMA = \"http://127.0.0.1:11434\""), ["OLLAMA", "http://127.0.0.1:11434"])
        self.assertEqual(oc.words("qwen3-embedding:4b f(x)"), ["qwen3-embedding:4b", "f(x"])

    def test_markdown_removed(self):
        md = "```text\n# Render Settings\n- **Diffuse:** 2\n| a | b |\n|---|---|\n| c | d |\n```"
        self.assertEqual(oc.words(md), ["Render", "Settings", "Diffuse", "2", "a", "b", "c", "d"])

    def test_case_kept_and_unicode_folded(self):
        self.assertEqual(oc.words("Save save “quoted” – x"), ["Save", "save", "quoted", "x"])

    def test_symbol_only_tokens_dropped(self):
        self.assertEqual(oc.words("*.* | --- = ->"), [])


class TestF1(unittest.TestCase):
    def test_order_ignored(self):
        self.assertEqual(oc.word_f1("a b c d", "d c b a")["f1"], 1.0)

    def test_missing_and_extra_words(self):
        s = oc.word_f1("one two three four", "one two three five six")
        self.assertEqual((s["matched"], s["precision"], s["recall"]), (3, 0.6, 0.75))
        self.assertAlmostEqual(s["f1"], round(2 * 0.6 * 0.75 / 1.35, 4))

    def test_multiset_counts(self):
        self.assertEqual(oc.word_f1("go go go", "go")["recall"], round(1 / 3, 4))

    def test_empty_answer_fails(self):
        ok, s = oc.passes("some text", "", 0.9)
        self.assertFalse(ok)
        self.assertEqual(s["f1"], 0.0)

    def test_threshold(self):
        ref = " ".join(f"w{i}" for i in range(20))
        self.assertTrue(oc.passes(ref, ref.replace("w19", "x"), 0.9)[0])        # 19/20: F1 0.95
        self.assertFalse(oc.passes(ref, ref.replace("w18 w19", "x y"), 0.95)[0])  # 18/20: F1 0.90


# The public copy leaves out real.yaml and its 15 screenshots.
SETS = [n for n in ("synthetic.yaml", "real.yaml") if (REPO / "tasks/ocr_v1" / n).exists()]


class TestExpectedTexts(unittest.TestCase):
    def items(self, name):
        return yaml.safe_load((REPO / "tasks/ocr_v1" / name).read_text(encoding="utf-8"))["items"]

    def test_every_item_scores_1_against_itself_and_has_words(self):
        for name in SETS:
            for it in self.items(name):
                self.assertGreater(len(oc.words(it["text"])), 3, it["id"])
                self.assertEqual(oc.word_f1(it["text"], it["text"])["f1"], 1.0, it["id"])

    def test_files_exist_and_synthetic_pins_match(self):
        for it in self.items("synthetic.yaml"):
            data = (REPO / it["file"]).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest()[:16], it["sha256"], it["id"])
        for name in SETS:
            for it in self.items(name):
                self.assertTrue((REPO / it["file"]).exists(), it["id"])

    def test_wrong_text_fails(self):  # rule 4: a check nobody has seen fail is not a check
        items = [it for name in SETS for it in self.items(name)]
        for a, b in zip(items, items[1:] + items[:1]):
            self.assertFalse(oc.passes(a["text"], b["text"], 0.9)[0], (a["id"], b["id"]))


if __name__ == "__main__":
    unittest.main()
