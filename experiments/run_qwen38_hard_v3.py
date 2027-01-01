"""Score Qwen3.8-27B UD-IQ3_XXS (Unsloth GGUF, plain Ollama) on roles/coder_hard_v3.yaml, as pre-registered in
NOTES_PIPELINE_HARNESS.md ("qwen3.8 iq3 coder_hard_v3 run, pre-registration", section 39).

This is run_coder_hard_v3 with one model: its constants are replaced (model list, digest, Modelfile SYSTEM,
Ollama version, pre-registration heading) and its main() runs unchanged, so request body, block-start checks
(version, digest, SYSTEM, load, 100% GPU in exact bytes), outcome classes, ERROR/resume/drop rules, rows and logs
are the E18 ones. One guard is added: an answer that carries thinking text is an ERROR (thinking was not off).
Run from the project root on Windows: python experiments/run_qwen38_hard_v3.py --go [--smoke --scratch-db PATH]
"""
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_coder_hard_v3 as v3  # noqa: E402

# Filled in from `ollama list` / `ollama show` after the pull, before the commit (section 39, "Pins").
TAG = "hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_XXS"
DIGEST = "db3df2eacb09"
MODELFILE_SYSTEM = ""
OLLAMA_VERSION = "0.40.17"
PREREG = "qwen3.8 iq3 coder_hard_v3 run, pre-registration"

_original_ask = v3.ask


class ThinkingNotOff(RuntimeError):
    pass


def ask_no_thinking(model: str, task: dict, role: dict):
    """v3.ask, but a response with thinking text raises (an ERROR in score_call): think=false was not honoured."""
    r, seconds, timed_out = _original_ask(model, task, role)
    thinking = ((r or {}).get("message") or {}).get("thinking") or ""
    if thinking.strip():
        raise ThinkingNotOff(f"{len(thinking)} chars of thinking text returned with think=false")
    return r, seconds, timed_out


def configure() -> None:
    if "FILL" in TAG or "FILL" in DIGEST:
        sys.exit("ERROR: TAG and DIGEST are not pinned yet (section 39). No model called.")
    v3.MODELS = [TAG]
    v3.DIGESTS = {TAG: DIGEST}
    v3.MODELFILE_SYSTEM = {TAG: MODELFILE_SYSTEM}
    v3.OLLAMA_VERSION = OLLAMA_VERSION
    v3.PREREG = PREREG
    v3.ask = ask_no_thinking


def smoke_answer_problem(db_path: str) -> Optional[str]:
    """The smoke row must hold an answer: the model's stop list includes "<think>", so a template that still opens
    a think block would end the answer at once and score an empty FAIL instead of an ERROR."""
    import sqlite3
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:  # closed explicitly: Windows keeps an open SQLite file locked
        row = db.execute("SELECT failure_type, output FROM run_logs WHERE model = ? AND run_id LIKE 'smoke_%' "
                         "ORDER BY rowid DESC LIMIT 1", (TAG,)).fetchone()
    finally:
        db.close()
    if row is None:
        return "no smoke row"
    if row[0] in ("empty", "timeout") or not (row[1] or "").strip():
        return f"smoke answer is {row[0]} (empty or cut off): check the template and the <think> stop"
    return None


def main(argv: Optional[list] = None) -> None:
    configure()
    argv = sys.argv[1:] if argv is None else argv
    v3.main(argv)
    if "--smoke" in argv:
        problem = smoke_answer_problem(argv[argv.index("--scratch-db") + 1])
        if problem:
            sys.exit(f"SMOKE FAIL: {problem}")
        print("SMOKE answer check: non-empty answer, no thinking text.")


if __name__ == "__main__":
    main()
