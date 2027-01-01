"""Deterministic scoring for image-question roles (vqa_v1, NOTES_PIPELINE_HARNESS.md section 52). Standard library
only; no model calls here.

Each item has one question and a list of accepted short answers (user decision 2026-12-04: short answer, list of
accepted forms). A model's answer passes when, after normalisation, it equals one of the accepted forms exactly.
No containment match: "the answer is probably 42 or 43" must not pass for "42".

Normalisation, the same for the answer and every accepted form:
- Unicode NFKC; curly quotes and dashes to ASCII.
- Markdown emphasis markers ** __ ` removed; surrounding whitespace removed; inner whitespace collapsed.
- Case-folded (a question answer is not a transcription: "Save" == "save").
- Punctuation and quotes at the ends removed ("42." == "42", '"Export"' == "export"); kept inside ("v1.2", "1e-5").
- Thousands separators between digits removed ("1,024" == "1024").
Units, synonyms and spellings ("42%" vs "42", "grey" vs "gray") are not guessed: the item lists them as accepted forms.
"""
import re
import unicodedata

ASCII_MAP = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-",
                           "—": "-", "−": "-", " ": " ", "…": "..."})
_EMPH = re.compile(r"\*\*|__|`")
_EDGE = re.compile(r"^[^\w]+|[^\w%]+$")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_SPACE = re.compile(r"\s+")


def normalise(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").translate(ASCII_MAP)
    t = _EMPH.sub("", t)
    t = _SPACE.sub(" ", t).strip().casefold()
    t = _THOUSANDS.sub("", t)
    prev = None
    while prev != t:  # strip edge punctuation repeatedly: '"42."' -> '42'
        prev = t
        t = _EDGE.sub("", t).strip()
    return t


def passes(answer: str, accepted: list) -> bool:
    """True when the normalised answer equals a normalised accepted form. An empty answer never passes."""
    a = normalise(answer)
    return bool(a) and a in {normalise(x) for x in accepted if normalise(x)}


def verbose(answer: str, accepted: list) -> bool:
    """Information only: the answer fails but an accepted form appears in it as whole words (extra text added)."""
    a = normalise(answer)
    if not a or passes(answer, accepted):
        return False
    for x in accepted:
        n = normalise(x)
        if n and re.search(r"(?<![\w])" + re.escape(n) + r"(?![\w])", a):
            return True
    return False
