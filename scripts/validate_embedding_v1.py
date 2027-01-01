"""No-model validation of the embedding_v1 role: labels, known-good/known-bad rankings, BM25 baseline.

Run from the project root: python3 scripts/validate_embedding_v1.py [--out runs/embedding_v1_validation.txt]
Exit 0 only when embed_check.validate() says ok. For the label audit it also lists, per query, BM25's top 3
chunks: a chunk there that also answers the question but is not in `relevant` is a missing label.
"""
import argparse
import hashlib
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import embed_check  # noqa: E402

ROLE = Path("roles/embedding_v1.yaml")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, help="also write the report to this file")
    args = ap.parse_args(argv)
    role = yaml.safe_load(ROLE.read_text(encoding="utf-8"))
    corpus_path, queries_path = Path(role["corpus"]["path"]), Path(role["queries"]["path"])
    corpus_sha = hashlib.sha256(corpus_path.read_bytes()).hexdigest()[:16]
    corpus = embed_check.load_corpus(corpus_path)
    queries = embed_check.load_queries(queries_path)
    k = role["scoring"]["k"]
    rep = embed_check.validate(corpus, queries, k, role["validation"]["max_bm25_hit_rate"])
    lines = [f"embedding_v1 validation: corpus {corpus_path} sha256 {corpus_sha} "
             f"(role pins {role['corpus']['sha256']}), {len(corpus)} chunks, {len(queries)} queries, k = {k}"]
    if corpus_sha != role["corpus"]["sha256"]:
        rep["ok"] = False
        rep.setdefault("problems", []).append("corpus sha256 differs from the role file's pin")
    for p in rep.get("problems", []):
        lines.append(f"PROBLEM  {p}")
    if "checks" in rep:
        for name, ok in rep["checks"].items():
            lines.append(f"{'PASS' if ok else 'FAIL'}  {name}")
        bm = rep["bm25"]
        lines.append(f"BM25 keyword baseline: hit@{k} {bm['hits']}/{len(queries)} ({bm['hit_rate']:.3f}, "
                     f"limit {bm['max_rate']}), MRR {bm['mrr']}")
        lines.append(f"BM25 rank 1 (reword candidates): {', '.join(rep['bm25_rank_1']) or 'none'}")
        top = embed_check.bm25_rankings(corpus, queries)
        lines.append("")
        lines.append("Per query: BM25 rank of the first relevant chunk, and BM25's top 3 (for the label audit)")
        for q in queries:
            r = rep["bm25_per_query"][q["id"]]
            mark = [f"{c}{'*' if c in q['relevant'] else ''}" for c in top[q["id"]][:3]]
            lines.append(f"  {q['id']}  rank {r if r else '-':>4}  top3 {', '.join(mark)}")
    lines.append(f"RESULT: {'OK' if rep['ok'] else 'NOT OK'}")
    text = "\n".join(lines)
    print(text)
    if args.out:
        args.out.write_bytes((text + "\n").encode("utf-8"))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
