"""Deterministic scoring for OCR roles (ocr_v1). Standard library only; no model calls here.

A model's transcription passes an item when its word-level F1 against the expected text is at least the role's
threshold (user decision 2026-12-03: words found, reading order ignored, pass at F1 >= 0.90). Order is ignored
because screenshots with columns or side-by-side panels can be read correctly in more than one order.

Normalisation, the same for the expected text and the answer:
- Unicode NFKC; curly quotes and dashes to ASCII.
- Markdown that OCR models add around text is removed: code fences, heading marks, list bullets at line start,
  table pipes and separator rows, and the emphasis markers ** __ ` (so "**Save**" counts as "Save").
- Split on whitespace; each token loses punctuation at its ends (so "closing?" == "closing", "[Save]" == "Save")
  but keeps it inside ("127.0.0.1", "qwen3-embedding:4b", "f(x)"). Tokens with no letter or digit are dropped.
- Case is kept: "Save" and "save" are different words (OCR should copy case).
F1 over multisets: precision = matched / answer words, recall = matched / expected words.
"""
import re
import unicodedata
from collections import Counter

ASCII_MAP = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                           "−": "-", " ": " ", "…": "..."})
_FENCE = re.compile(r"^\s*```.*$", re.M)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+", re.M)
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+", re.M)
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$", re.M)
_EMPH = re.compile(r"\*\*|__|`")
_EDGE = re.compile(r"^[^\w]+|[^\w]+$")


def normalise(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").translate(ASCII_MAP)
    t = _FENCE.sub(" ", t)
    t = _TABLE_SEP.sub(" ", t)
    t = _HEADING.sub("", t)
    t = _BULLET.sub("", t)
    t = _EMPH.sub("", t)
    return t.replace("|", " ")


def words(text: str) -> list[str]:
    out = []
    for raw in normalise(text).split():
        tok = _EDGE.sub("", raw)
        if any(ch.isalnum() for ch in tok):
            out.append(tok)
    return out


def word_f1(expected: str, answer: str) -> dict:
    """{precision, recall, f1, expected_words, answer_words, matched}; an empty answer scores 0."""
    e, a = Counter(words(expected)), Counter(words(answer))
    matched = sum((e & a).values())
    n_e, n_a = sum(e.values()), sum(a.values())
    p = matched / n_a if n_a else 0.0
    r = matched / n_e if n_e else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f1, 4),
            "expected_words": n_e, "answer_words": n_a, "matched": matched}


def passes(expected: str, answer: str, threshold: float) -> tuple[bool, dict]:
    s = word_f1(expected, answer)
    return s["f1"] >= threshold, s
