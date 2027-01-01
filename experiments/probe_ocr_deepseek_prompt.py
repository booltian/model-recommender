"""Settle deepseek-ocr's prompt on the 3 probe images (amendment 50.B). Calls Ollama: needs --go. Not scored.

The smoke run showed deepseek-ocr answering "<|im_end|>" (a chat-template token) on r10 and an invented sentence before
correct code on s01 with the frozen prompt "Free OCR.". Its Ollama page lists other prompts and says the model is
sensitive to its input, so the prompt is chosen on 3 probe images outside the 45 scored items.

Candidates (its Ollama page, read 2026-12-03): "Free OCR.", "Extract the text in the image.",
"<|grounding|>OCR this image.". Each prompt is asked once per probe image with the role's request and options.
Rule (fixed before the probe): most probes passed (word F1 >= the role's pass_f1); tie -> higher mean F1;
tie -> "Free OCR." (the frozen prompt). The winner replaces deepseek-ocr's prompt in roles/ocr_v1.yaml in its own
commit (section 50.C). The other four models are not probed: their prompts gave usable answers in the smoke run.
Output: the table and C:\\Claude\\logs\\ocr_v1_deepseek_probe_<stamp>.json. No database rows.
Run from the project root: python3 experiments/probe_ocr_deepseek_prompt.py --go
"""
import argparse
import base64
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import ocr_check  # noqa: E402
import run_ocr_v1 as ro  # noqa: E402

MODEL = "deepseek-ocr:3b"
PROMPTS = ["Free OCR.", "Extract the text in the image.", "<|grounding|>OCR this image."]
PROBE = ROOT / "tasks" / "ocr_v1" / "probe.yaml"


def choose(scores: dict[str, list[float]], pass_f1: float) -> str:
    """scores[prompt] = F1 per probe, in probe order. The section 50.B rule."""
    def key(p):
        f = scores[p]
        return (-sum(x >= pass_f1 for x in f), -sum(f) / len(f), p != PROMPTS[0])
    return min(PROMPTS, key=key)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", help="required: this script calls Ollama")
    args = ap.parse_args(argv)
    if not args.go:
        print("Refusing: this script calls Ollama. Add --go (AGENTS.md rule 11).")
        return 1
    role = yaml.safe_load(ro.ROLE.read_text(encoding="utf-8"))
    probes = yaml.safe_load(PROBE.read_text(encoding="utf-8"))["items"]
    for it in probes:
        if ro.rn.sha16(ROOT / it["file"]) != it["sha256"]:
            print(f"Refusing: probe {it['id']} image differs from its pin")
            return 1
    try:
        ro.rn.check_digests({"models": {MODEL: role["models"][MODEL]}}, ro.rn.digests())
    except (ro.rn.RunError, OSError) as e:
        print(f"Refusing: {e}")
        return 1
    pass_f1, rt = role["scoring"]["pass_f1"], role["runtime"]
    ro.rn.unload_all()
    scores, answers = {}, {}
    for prompt in PROMPTS:
        scores[prompt] = []
        for it in probes:
            img = base64.b64encode((ROOT / it["file"]).read_bytes()).decode("ascii")
            try:
                res = ro.ask(MODEL, {"prompt": prompt}, img, rt["options"], rt["timeout_s"])
            except ro.rn.RunError as e:
                print(f"ERROR {prompt!r} {it['id']}: {e}")
                return 1
            f1 = ocr_check.word_f1(it["text"], res["answer"])["f1"]
            scores[prompt].append(f1)
            answers[f"{prompt} | {it['id']}"] = res["answer"][:500]
        f = scores[prompt]
        print(f"  {prompt!r:<36} passes {sum(x >= pass_f1 for x in f)}/{len(f)}  mean F1 {sum(f) / len(f):.3f}  "
              f"per probe {f}")
    ro.rn.unload_all()
    winner = choose(scores, pass_f1)
    print(f"DECISION: deepseek-ocr prompt = {winner!r}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ro.rn.LOG_DIR.mkdir(exist_ok=True)
    path = ro.rn.LOG_DIR / f"ocr_v1_deepseek_probe_{stamp}.json"
    path.write_text(json.dumps({"scores": scores, "winner": winner, "answers": answers}, indent=2), encoding="utf-8")
    print(f"log {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
