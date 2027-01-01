"""tests/test_embed_check.py -- embed_check.py, the embedding_v1 corpus generator and the draft role files.

No model calls, no Ollama needed.
Run: python3 tests/test_embed_check.py
"""
import hashlib
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import yaml

import embed_check as ec
import make_embedding_v1_corpus as mk

CORPUS = [
    {"id": "a:0:0", "title": "Sandbox", "text": "The container runs with no network and a read only root filesystem."},
    {"id": "a:1:0", "title": "Timestamps", "text": "Stored timestamps were five hours ahead because of the utc modifier."},
    {"id": "a:2:0", "title": "Ladder", "text": "The escalation ladder tries the ternary model before thinking mode."},
]


class TestFormatInput(unittest.TestCase):
    def test_templates(self):
        qwen = {"instruction": "Find the note", "query": "Instruct: {instruction}\nQuery:{text}", "document": "{text}"}
        self.assertEqual(ec.format_input(qwen, "query", "why?"), "Instruct: Find the note\nQuery:why?")
        self.assertEqual(ec.format_input(qwen, "document", "body"), "body")
        gemma = {"query": "task: search result | query: {text}", "document": "title: {title} | text: {text}"}
        self.assertEqual(ec.format_input(gemma, "document", "body"), "title: none | text: body")
        nomic = {"query": "search_query: {text}", "document": "search_document: {text}"}
        self.assertEqual(ec.format_input(nomic, "query", "q"), "search_query: q")

    def test_missing_template_sends_text_as_is(self):
        self.assertEqual(ec.format_input({}, "query", "plain"), "plain")


class TestRanking(unittest.TestCase):
    def test_cosine_order_and_id_tiebreak(self):
        docs = {"b": ec.normalise([1.0, 0.0]), "a": ec.normalise([1.0, 0.0]), "c": ec.normalise([0.0, 1.0])}
        self.assertEqual(ec.rank_by_cosine([2.0, 0.1], docs), ["a", "b", "c"])

    def test_length_mismatch_and_zero_vector_refused(self):
        with self.assertRaises(ValueError):
            ec.rank_by_cosine([1.0, 0.0, 0.0], {"a": [1.0, 0.0]})
        with self.assertRaises(ValueError):
            ec.normalise([0.0, 0.0])

    def test_hit_rank_and_score(self):
        ranked = ["x", "y", "z", "w"]
        self.assertEqual(ec.first_relevant_rank(ranked, ["z", "w"]), 3)
        self.assertIsNone(ec.first_relevant_rank(ranked, ["q"]))
        self.assertTrue(ec.hit_at_k(ranked, ["z"], 3))
        self.assertFalse(ec.hit_at_k(ranked, ["z"], 2))
        qs = [{"id": "q1", "relevant": ["x"]}, {"id": "q2", "relevant": ["z"]}, {"id": "q3", "relevant": ["none"]}]
        s = ec.score({"q1": ranked, "q2": ranked, "q3": ranked}, qs, k=2)
        self.assertEqual((s["hits"], s["n"]), (1, 3))
        self.assertAlmostEqual(s["mrr"], round((1 + 1 / 3) / 3, 4))
        self.assertEqual(s["per_query"]["q3"], {"hit": False, "rank": None})


class TestBm25AndValidate(unittest.TestCase):
    def test_bm25_finds_the_keyword_match(self):
        ranks = ec.bm25_rankings(CORPUS, [{"id": "q", "query": "why were timestamps ahead?"}])
        self.assertEqual(ranks["q"][0], "a:1:0")

    def test_validate_ok_when_keywords_do_not_solve_it(self):
        qs = [{"id": "q1", "query": "what isolates generated programs", "relevant": ["a:0:0"]},
              {"id": "q2", "query": "clock offset bug", "relevant": ["a:1:0"]}]
        rep = ec.validate(CORPUS, qs, k=1, max_bm25_rate=0.5)
        self.assertTrue(rep["checks"]["known_good_all_pass"])
        self.assertTrue(rep["checks"]["known_bad_all_fail"])
        self.assertTrue(rep["ok"], rep)

    def test_validate_fails_a_keyword_set(self):
        qs = [{"id": "q1", "query": "container network root filesystem", "relevant": ["a:0:0"]},
              {"id": "q2", "query": "timestamps hours ahead utc", "relevant": ["a:1:0"]}]
        rep = ec.validate(CORPUS, qs, k=1, max_bm25_rate=0.5)
        self.assertFalse(rep["checks"]["bm25_below_limit"])
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["bm25_rank_1"], ["q1", "q2"])

    def test_validate_structural_problems(self):
        qs = [{"id": "q1", "query": "x", "relevant": ["missing:0:0"]},
              {"id": "q1", "query": "y", "relevant": []},
              {"id": "q3", "query": "z", "relevant": ["a:0:0", "a:1:0"]}]
        rep = ec.validate(CORPUS, qs, k=1, max_bm25_rate=1.0)
        self.assertFalse(rep["ok"])
        text = " ".join(rep["problems"])
        for part in ("duplicate query ids", "q1: no relevant ids", "not in the corpus", "more relevant ids"):
            self.assertIn(part, text)


class TestCorpusChunking(unittest.TestCase):
    def test_limits_ids_and_titles(self):
        long_sentence = " ".join(f"w{i}" for i in range(400)) + "."
        text = ("intro words " * 10) + "\n\n# First\n\n" + long_sentence + "\n\n## Second\n\ntiny\n\n" + \
               ("Short sentence here with a few words. " * 30)
        chunks = mk.chunk_text("F", text)
        for c in chunks:
            self.assertLessEqual(len(c["text"].split()), mk.MAX_WORDS)
            self.assertLessEqual(len(c["text"]), mk.MAX_CHARS)
            self.assertGreaterEqual(len(c["text"].split()), mk.MIN_WORDS)
        self.assertEqual(chunks[0]["id"], "F:0:0")
        self.assertEqual({c["title"] for c in chunks}, {"(top)", "First", "Second"})
        first = [c for c in chunks if c["title"] == "First"]
        self.assertEqual([c["id"] for c in first], [f"F:1:{i}" for i in range(len(first))])
        self.assertEqual(" ".join(c["text"] for c in first), long_sentence)  # nothing lost when cut by words

    def test_deterministic(self):
        text = "# A\n\n" + ("Alpha beta gamma delta. " * 80)
        self.assertEqual(mk.chunk_text("F", text), mk.chunk_text("F", text))


class TestRoleFiles(unittest.TestCase):
    role = yaml.safe_load((REPO / "roles/embedding_v1.yaml").read_text(encoding="utf-8"))

    def test_every_model_has_both_templates(self):
        for name, fmt in self.role["models"].items():
            self.assertIn("{text}", fmt["query"], name)
            self.assertIn("{text}", fmt["document"], name)
            if "{instruction}" in fmt["query"]:
                self.assertTrue(fmt.get("instruction"), name)

    def test_corpus_matches_its_pin(self):
        data = (REPO / self.role["corpus"]["path"]).read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest()[:16], self.role["corpus"]["sha256"])
        corpus = ec.load_corpus(REPO / self.role["corpus"]["path"])
        self.assertTrue(all(len(c["text"].split()) <= mk.MAX_WORDS and len(c["text"]) <= mk.MAX_CHARS
                            for c in corpus))

    def test_queries_validate(self):
        corpus = ec.load_corpus(REPO / self.role["corpus"]["path"])
        queries = ec.load_queries(REPO / self.role["queries"]["path"])
        self.assertEqual(len(queries), self.role["queries"]["n"])
        rep = ec.validate(corpus, queries, self.role["scoring"]["k"], self.role["validation"]["max_bm25_hit_rate"])
        self.assertTrue(rep["ok"], rep.get("problems") or rep.get("checks"))


if __name__ == "__main__":
    unittest.main()
