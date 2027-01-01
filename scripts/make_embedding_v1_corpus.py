"""Build tasks/embedding_v1/corpus.jsonl from the project's own notes at a pinned commit. No model calls.

The embedding_v1 role asks: given a question about this project, does the model's top-k contain the note chunk
that answers it? The corpus is NOTES.md and NOTES_PIPELINE_HARNESS.md as they stood at COMMIT (read with
`git show`, so later edits to the notes never change it), cut into chunks small enough for every candidate:
nomic-embed-text-v2-moe reads at most 512 tokens, so a chunk holds at most MAX_WORDS words and MAX_CHARS
characters (run ids and hashes cost several tokens each; the runner also checks each model's prompt_eval_count).

Chunking (deterministic):
- Line endings normalised to LF. A line starting with '#' starts a section; its text is the chunk title.
- Inside a section, paragraphs (blank-line separated) are packed in order into chunks within both limits.
  A paragraph over a limit is cut at sentence ends ('. ', '; '), and a sentence still over it is cut by words.
- Chunks under MIN_WORDS words (lone table headers, '---') are dropped.
- id = <file stem>:<section number>:<chunk number in section>, e.g. NOTES_PIPELINE_HARNESS:44:2.

Run from the project root: python3 scripts/make_embedding_v1_corpus.py [--check]
--check rebuilds in memory and exits 1 unless the file on disk is byte-identical (frozen-corpus guard).
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

COMMIT = "5446c6d"
SOURCES = ["NOTES.md", "NOTES_PIPELINE_HARNESS.md"]
MAX_WORDS = 150
MAX_CHARS = 1100
MIN_WORDS = 12
OUT = Path("tasks/embedding_v1/corpus.jsonl")


def git_show(commit: str, path: str) -> str:
    r = subprocess.run(["git", "-c", "core.optionalLocks=false", "show", f"{commit}:{path}"],
                       capture_output=True, check=True)
    return r.stdout.decode("utf-8").replace("\r\n", "\n")


def _fits(words: list[str]) -> bool:
    return len(words) <= MAX_WORDS and len(" ".join(words)) <= MAX_CHARS


def _pack(pieces: list[str]) -> list[str]:
    """Pack pieces in order into chunks within both limits; a piece over a limit is cut by words first."""
    out, cur = [], []
    for piece in pieces:
        words = piece.split()
        while not _fits(words):  # one piece over a limit: cut off the longest head that fits
            if cur:
                out.append(" ".join(cur))
                cur = []
            n = 1
            while n < len(words) and _fits(words[:n + 1]):
                n += 1
            out.append(" ".join(words[:n]))
            words = words[n:]
        if cur and not _fits(cur + words):
            out.append(" ".join(cur))
            cur = []
        cur += words
    if cur:
        out.append(" ".join(cur))
    return out


def chunk_text(stem: str, text: str) -> list[dict]:
    """Sections by '#' lines, paragraphs packed within the limits; see the module docstring."""
    sections: list[tuple[str, list[str]]] = [("(top)", [])]
    for line in text.split("\n"):
        if line.startswith("#"):
            sections.append((line.lstrip("#").strip(), []))
        else:
            sections[-1][1].append(line)
    chunks = []
    for s_no, (title, lines) in enumerate(sections):
        paragraphs = [" ".join(p.split()) for p in "\n".join(lines).split("\n\n")]
        pieces = []
        for p in paragraphs:
            if p:
                pieces += [x for x in re.split(r"(?<=[.;])\s+", p) if x] if not _fits(p.split()) else [p]
        c_no = 0
        for body in _pack(pieces):
            if len(body.split()) < MIN_WORDS:
                continue
            chunks.append({"id": f"{stem}:{s_no}:{c_no}", "title": title, "text": body})
            c_no += 1
    return chunks


def build(commit: str = COMMIT) -> bytes:
    rows = []
    for src in SOURCES:
        rows += chunk_text(Path(src).stem, git_show(commit, src))
    lines = [json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="exit 1 unless the corpus on disk matches a rebuild")
    args = ap.parse_args(argv)
    data = build()
    sha = hashlib.sha256(data).hexdigest()[:16]
    n = data.count(b"\n")
    if args.check:
        ok = OUT.exists() and OUT.read_bytes() == data
        print(f"{'OK' if ok else 'MISMATCH'}  {OUT}  {n} chunks  sha256 {sha}  (commit {COMMIT})")
        return 0 if ok else 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(data)
    print(f"wrote {OUT}: {n} chunks, sha256 {sha} (commit {COMMIT})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
