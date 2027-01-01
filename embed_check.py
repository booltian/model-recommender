"""Deterministic scoring for embedding (retrieval) roles. Standard library only; no model calls here.

A retrieval task is one query with the corpus chunk ids that answer it. A model passes a task when one of those
ids is in its top K by cosine similarity (hit@K). The role also reports MRR (mean of 1 / rank of the first
relevant id) as information.

Rule 4 for this check type ("a check nobody has seen fail is not a check"): validate() ranks every task with a
known-good ranking (the relevant ids first: every task must pass) and a known-bad one (the relevant ids last:
every task must fail), and runs a BM25 keyword baseline so a task set that plain keyword search already solves is
caught before any model is scored.
"""
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Optional

import yaml

_WORD = re.compile(r"[a-z0-9]+(?:[._:-][a-z0-9]+)*")
STOPWORDS = frozenset(
    "a an and are as at be by did do does for from had has have how i in is it its my of on or the that this "
    "to was we were what when where which who why with you your".split())


# ── Files ──────────────────────────────────────────────────────────────────────

def load_corpus(path: Path) -> list[dict]:
    """[{id, title, text}] from a JSONL file, in file order."""
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_queries(path: Path) -> list[dict]:
    """[{id, query, relevant: [chunk ids], ...}] from the role's queries YAML."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return data["queries"]


def format_input(fmt: dict, kind: str, text: str, title: Optional[str] = None) -> str:
    """The text a model is sent: the role file's per-model template for 'query' or 'document'.

    Templates use {text}, {title} and {instruction}; a missing template means the text as is."""
    template = fmt.get(kind) or "{text}"
    return template.format(text=text, title=title or "none", instruction=fmt.get("instruction", ""))


# ── Ranking and metrics ───────────────────────────────────────────────────────

def normalise(vec: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in vec))
    if n == 0:
        raise ValueError("zero vector")
    return [x / n for x in vec]


def rank_by_cosine(query_vec: list[float], doc_vecs: dict[str, list[float]]) -> list[str]:
    """Chunk ids by cosine similarity, best first; ties broken by id so the order is deterministic.

    doc_vecs must already be normalised (normalise()); query_vec is normalised here."""
    q = normalise(query_vec)
    if any(len(v) != len(q) for v in doc_vecs.values()):
        raise ValueError("query and document vectors differ in length")
    scored = [(-sum(a * b for a, b in zip(q, v)), cid) for cid, v in doc_vecs.items()]
    scored.sort()
    return [cid for _, cid in scored]


def first_relevant_rank(ranked: list[str], relevant: list[str]) -> Optional[int]:
    """1-based rank of the first relevant id, or None when none is ranked."""
    rel = set(relevant)
    for i, cid in enumerate(ranked, start=1):
        if cid in rel:
            return i
    return None


def hit_at_k(ranked: list[str], relevant: list[str], k: int) -> bool:
    r = first_relevant_rank(ranked, relevant)
    return r is not None and r <= k


def score(rankings: dict[str, list[str]], queries: list[dict], k: int) -> dict:
    """Per-query hit@k and rank, plus totals. rankings[query id] = ranked chunk ids."""
    per = {}
    for q in queries:
        r = first_relevant_rank(rankings[q["id"]], q["relevant"])
        per[q["id"]] = {"hit": r is not None and r <= k, "rank": r}
    n = len(queries)
    hits = sum(p["hit"] for p in per.values())
    mrr = sum(1 / p["rank"] for p in per.values() if p["rank"]) / n if n else 0.0
    return {"k": k, "n": n, "hits": hits, "hit_rate": hits / n if n else 0.0, "mrr": round(mrr, 4), "per_query": per}


# ── BM25 keyword baseline ─────────────────────────────────────────────────────

def tokens(text: str) -> list[str]:
    return [t for t in _WORD.findall(text.lower()) if t not in STOPWORDS]


def bm25_rankings(corpus: list[dict], queries: list[dict], k1: float = 1.5, b: float = 0.75) -> dict[str, list[str]]:
    """Okapi BM25 over title + text: the keyword-only baseline. Ties broken by id."""
    docs = {c["id"]: tokens(f"{c.get('title', '')} {c['text']}") for c in corpus}
    n = len(docs)
    avgdl = sum(len(t) for t in docs.values()) / n
    df = Counter(term for t in docs.values() for term in set(t))
    tf = {cid: Counter(t) for cid, t in docs.items()}
    out = {}
    for q in queries:
        terms = tokens(q["query"])
        scored = []
        for cid, counts in tf.items():
            s = 0.0
            for term in terms:
                f = counts.get(term, 0)
                if f:
                    idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
                    s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * len(docs[cid]) / avgdl))
            scored.append((-s, cid))
        scored.sort()
        out[q["id"]] = [cid for _, cid in scored]
    return out


# ── Validation (no model calls) ───────────────────────────────────────────────

def validate(corpus: list[dict], queries: list[dict], k: int, max_bm25_rate: float) -> dict:
    """Structural checks, the known-good / known-bad rankings, and the BM25 baseline.

    ok is True only when every check passes. lexical lists the queries BM25 already ranks at 1 (candidates to
    reword); they do not fail validation alone, but a BM25 hit@k rate above max_bm25_rate does."""
    ids = [c["id"] for c in corpus]
    problems = []
    if len(set(ids)) != len(ids):
        problems.append("duplicate chunk ids in the corpus")
    known = set(ids)
    qids = [q["id"] for q in queries]
    if len(set(qids)) != len(qids):
        problems.append("duplicate query ids")
    for q in queries:
        if not q.get("relevant"):
            problems.append(f"{q['id']}: no relevant ids")
        missing = [r for r in q.get("relevant", []) if r not in known]
        if missing:
            problems.append(f"{q['id']}: relevant ids not in the corpus: {missing}")
        if len(q.get("relevant", [])) > k:
            problems.append(f"{q['id']}: more relevant ids ({len(q['relevant'])}) than k ({k})")
    if problems:
        return {"ok": False, "problems": problems}
    good, bad = {}, {}
    for q in queries:
        rel = [r for r in ids if r in set(q["relevant"])]
        rest = [r for r in ids if r not in set(q["relevant"])]
        good[q["id"]], bad[q["id"]] = rel + rest, rest + rel
    good_s, bad_s = score(good, queries, k), score(bad, queries, k)
    bm = score(bm25_rankings(corpus, queries), queries, k)
    lexical = sorted(qid for qid, p in bm["per_query"].items() if p["rank"] == 1)
    checks = {"known_good_all_pass": good_s["hits"] == len(queries),
              "known_bad_all_fail": bad_s["hits"] == 0,
              "bm25_below_limit": bm["hit_rate"] <= max_bm25_rate}
    return {"ok": all(checks.values()), "problems": [], "checks": checks, "n_queries": len(queries),
            "n_chunks": len(ids), "k": k, "bm25": {"hits": bm["hits"], "hit_rate": round(bm["hit_rate"], 3),
                                                  "mrr": bm["mrr"], "max_rate": max_bm25_rate},
            "bm25_rank_1": lexical, "bm25_per_query": {q: p["rank"] for q, p in bm["per_query"].items()}}
