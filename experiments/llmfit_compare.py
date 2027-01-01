"""Same replies, two graders: llmfit's text patterns against real tests (NOTES_PIPELINE_HARNESS.md section 62).

`run` starts the real llmfit program (`llmfit bench --all --quality --routing --roles coding`) PASSES times. It talks
to Ollama through a small local proxy that lists only MODELS and keeps every full reply (llmfit itself keeps 150
characters). So the prompts, settings, points, speeds and picks are llmfit's own. `--share` (upload) is never used.
`grade` runs each saved reply's code against tasks/llmfit_coding_v1.yaml in the sandbox and applies the frozen rule.

Run from the project root:
  python3 experiments/llmfit_compare.py run --go     calls models, writes runs/llmfit_compare_<time>.json
  python3 experiments/llmfit_compare.py grade FILE   no model calls, writes the verdicts into FILE
"""
import argparse
import ast
import json
import os
import subprocess
import sys
import threading
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import mean, median
from typing import Callable

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hardware  # noqa: E402
import pipeline  # noqa: E402
import runner  # noqa: E402
import sandbox  # noqa: E402

TASKS = Path("tasks/llmfit_coding_v1.yaml")
PREREG = "62 llmfit comparison"
# model -> (digest, tasks passed of 30 on coder_hard_v3: sections 31 and 40)
MODELS = {
    "hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_XXS": ("db3df2eacb09", 23),
    "phi4:14b": ("ac896e5b8b34", 9),
    "qwen3.5:9b": ("56671c2ab938", 6),
    "qwen2.5-coder:14b": ("9ec8897f747e", 4),
    "codestral:22b": ("0898a8b286d5", 1),
}
NUM_CTX = 4096          # Ollama's own default on a 16 GB GPU; llmfit sends none, and the app's slider would win (62.A)
WARMUP = "Say hello."   # llmfit's first request to each model, not scored
PASSES = 5
HIGH = 0.8              # a reply "looks right" to llmfit at 80% of the prompt's highest possible score
MIN_BROKEN = 5          # fewer broken (model, prompt) pairs than this: no verdict on the grader
CEILING = 0.9           # AGENTS / NOTES ceiling rule


def serve(answer: Callable[[str, dict], dict]) -> ThreadingHTTPServer:
    """A local HTTP server on a free port whose JSON replies come from answer(path, request body)."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            try:
                status, reply = 200, answer(self.path, body)
            except Exception as e:  # llmfit gets an error, as it would from Ollama; run() then refuses the pass
                status, reply = 502, {"error": f"{type(e).__name__}: {e}"}
            data = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def llmfit_pass(server: ThreadingHTTPServer) -> dict:
    """One full llmfit coding benchmark over every model the server lists: llmfit's own JSON."""
    p = subprocess.run(["llmfit", "--no-dashboard", "bench", "--all", "--quality", "--routing", "--roles", "coding",
                        "--json"], capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "OLLAMA_HOST": f"127.0.0.1:{server.server_port}"})
    if p.returncode != 0:
        sys.exit(f"ERROR: llmfit exit {p.returncode}: {p.stderr.strip()[-500:]}")
    return json.loads(p.stdout)


def join(result: dict, calls: list[dict]) -> list[dict]:
    """llmfit's scores next to the full replies, matched by order and checked against llmfit's own 150-character preview."""
    rows = []
    for m in result["quality_results"]:
        replies = [c for c in calls if c["model"] == m["model"] and c["prompt"] != WARMUP]
        if len(replies) != len(m["test_results"]):
            sys.exit(f"ERROR: {m['model']}: {len(m['test_results'])} scores but {len(replies)} replies")
        for t, c in zip(m["test_results"], replies):
            if t["error"] or t["response_preview"] != c["response"][:150]:
                sys.exit(f"ERROR: {m['model']} {t['test_name']}: {t['error'] or 'score and reply do not belong together'}")
            rows.append({"model": m["model"], "task": t["test_name"], "llmfit": t["quality"],
                         "tps": round(t["tok_per_sec"], 1), **{k: v for k, v in c.items() if k != "model"}})
    return rows


def forward(calls: list[dict]) -> Callable[[str, dict], dict]:
    """The proxy: /api/tags shows only MODELS; /api/generate goes to Ollama with NUM_CTX added and its reply is
    kept in calls."""
    def answer(path: str, body: dict) -> dict:
        if path == "/api/tags":
            tags = {m["name"]: m for m in runner._get(path)["models"]}
            return {"models": [tags[name] for name in MODELS]}
        if path != "/api/generate":
            raise ValueError(f"unexpected request {path}")
        r = runner._post(path, {**body, "options": {**body["options"], "num_ctx": NUM_CTX}}, 600)
        loaded = {m["name"]: (m.get("size_vram"), m.get("size")) for m in runner._get("/api/ps")["models"]}
        calls.append({"model": body["model"], "prompt": body["prompt"], "options": body["options"],
                      "response": r["response"], "done_reason": r.get("done_reason"), "tokens": r.get("eval_count"),
                      "size_vram_and_size": loaded.get(body["model"])})
        return r
    return answer


def run() -> Path:
    runner._check_git_dirty()
    notes = subprocess.run(["git", "show", "HEAD:NOTES_PIPELINE_HARNESS.md"], capture_output=True, text=True,
                           encoding="utf-8").stdout
    if f"## {PREREG}" not in notes:
        sys.exit(f"ERROR: section '{PREREG}' is not in the committed notes. No model called.")
    spec = yaml.safe_load(TASKS.read_text(encoding="utf-8"))
    version = subprocess.run(["llmfit", "--version"], capture_output=True, text=True).stdout.split()[-1]
    digests = runner.model_digests()
    ollama = hardware._ollama_version()
    if version != spec["llmfit_version"]:
        sys.exit(f"ERROR: llmfit {version}: not the version in section 62. No model called.")
    wrong = [m for m, (digest, _) in MODELS.items() if digests.get(m) != digest]
    if wrong:
        sys.exit(f"ERROR: missing or changed models: {wrong}. No model called.")

    out = Path(f"runs/llmfit_compare_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json")
    data = {"commit": runner.git_commit(), "llmfit": version, "ollama": ollama, "digests": {m: digests[m] for m in MODELS},
            "tasks_sha256": runner.hash_file(TASKS), "picks": [], "replies": []}
    calls: list[dict] = []
    server = serve(forward(calls))
    for n in range(PASSES):
        calls.clear()
        result = llmfit_pass(server)
        rows = join(result, calls)
        if len(rows) != len(MODELS) * len(spec["tasks"]):
            sys.exit(f"ERROR: pass {n + 1} has {len(rows)} replies, not {len(MODELS) * len(spec['tasks'])}")
        data["picks"].append(result["routing"][0])
        data["replies"] += [{"pass": n + 1, **row} for row in rows]
        out.write_text(json.dumps(data, indent=1), encoding="utf-8", newline="\n")
        print(f"pass {n + 1}/{PASSES}: llmfit picks {result['routing'][0]['model']}", flush=True)
    server.shutdown()
    return out


def check(reply: str, task: dict) -> tuple[bool, str]:
    """(passes, reason) for one reply: its code against the task's real tests, in the sandbox."""
    code = pipeline.extract_code(runner.strip_think(reply), task["target"])
    if not pipeline._parses_and_defines(code, task["target"]):
        return False, "no code that parses" + (f" and defines {task['target']}" if task["target"] else "")
    called = {getattr(n.func, "id", getattr(n.func, "attr", None)) for n in ast.walk(ast.parse(code))
              if isinstance(n, ast.Call)}
    banned = called & set(task.get("forbid", []))
    if banned:
        return False, f"calls {', '.join(sorted(banned))}, which the prompt rules out"
    r = pipeline.run_tests(f"CODE = {code!r}" if task.get("as_text") else code, task["tests"])
    return r["passed"], r["detail"]


def decide(replies: list[dict], picks: list[str], max_score: dict[str, int]) -> dict:
    """The frozen rule of section 62 on graded replies ("passed" is set). A pair is one model on one prompt."""
    pairs: dict[tuple, list[dict]] = {}
    for r in replies:
        pairs.setdefault((r["model"], r["task"]), []).append(r)

    def looks_right(task: str, score: float) -> bool:
        return score >= HIGH * max_score[task]

    works = {k: sum(r["passed"] for r in v) * 2 > len(v) for k, v in pairs.items()}
    high = {k: looks_right(k[1], median(r["llmfit"] for r in v)) for k, v in pairs.items()}
    broken = [k for k in pairs if not works[k]]
    missed = [k for k in broken if high[k]]
    if len(broken) < MIN_BROKEN:
        grader = "too few broken answers to judge llmfit's grader"
    elif len(missed) * 2 == len(broken):
        grader = "llmfit's patterns miss half of the broken code"
    else:
        grader = f"llmfit's patterns {'miss' if len(missed) * 2 > len(broken) else 'catch'} most of the broken code"

    passes = {m: sum(r["passed"] for r in replies if r["model"] == m) for m in MODELS}
    per_model = len(replies) // len(MODELS)
    top = Counter(picks).most_common()
    pick = top[0][0] if len(top) == 1 or top[0][1] > top[1][1] else None
    bad = [r for r in replies if not r["passed"]]
    return {
        "grader": grader, "broken_pairs": broken, "missed_pairs": missed,
        "underrated_pairs": [k for k in pairs if works[k] and not high[k]],
        "broken_replies": len(bad), "missed_replies": sum(looks_right(r["task"], r["llmfit"]) for r in bad),
        "passes": passes, "per_model": per_model, "ceiling": max(passes.values()) >= CEILING * per_model,
        "pick": pick, "pick_counts": dict(top), "strongest": max(MODELS, key=lambda m: MODELS[m][1]),
    }


def grade(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    if runner.hash_file(TASKS) != data["tasks_sha256"]:
        sys.exit(f"ERROR: {TASKS} is not the file of the run")
    if len(data["picks"]) != PASSES:
        sys.exit(f"ERROR: the run stopped after {len(data['picks'])} of {PASSES} passes; it is not graded")
    tasks = {t["name"]: t for t in yaml.safe_load(TASKS.read_text(encoding="utf-8"))["tasks"]}
    data["sandbox"] = sandbox.preflight("windows" if sys.platform == "win32" else "auto")
    for r in data["replies"]:
        r["passed"], r["detail"] = check(r["response"], tasks[r["task"]])
    path.write_text(json.dumps(data, indent=1), encoding="utf-8", newline="\n")

    d = decide(data["replies"], [p["model"] for p in data["picks"]], {n: t["max_score"] for n, t in tasks.items()})
    print(f"{'model':<44}{'tests':>7}{'llmfit':>8}{'tok/s':>7}{'hard_v3':>9}{'picked':>8}")
    for m, (_, hard) in MODELS.items():
        rows = [r for r in data["replies"] if r["model"] == m]
        print(f"{m:<44}{d['passes'][m]:>4}/{d['per_model']}{mean(r['llmfit'] for r in rows):>7.1f}"
              f"{mean(r['tps'] for r in rows):>7.1f}{hard:>6}/30{d['pick_counts'].get(m, 0):>6}/{len(data['picks'])}")
    for m, t in d["broken_pairs"]:
        rows = [r for r in data["replies"] if (r["model"], r["task"]) == (m, t)]
        fails = [r["detail"] for r in rows if not r["passed"]]
        print(f"broken: {m} {t}: {len(fails)} of {len(rows)} fail, llmfit {median(r['llmfit'] for r in rows):g} of "
              f"{tasks[t]['max_score']}, {Counter(fails).most_common(1)[0][0]}")
    print(f"\n1 GRADER  {d['grader']}: {len(d['missed_pairs'])} of {len(d['broken_pairs'])} broken pairs score 80% or "
          f"more ({d['missed_replies']} of {d['broken_replies']} broken replies); {len(d['underrated_pairs'])} working "
          "pairs score less")
    match = "no single pick" if d["pick"] is None else "match" if d["pick"] == d["strongest"] else "no match"
    print(f"2 PICK    llmfit: {d['pick'] or d['pick_counts']}; most tasks on coder_hard_v3: {d['strongest']}: {match}")
    print(f"3 PROMPTS {'too easy to separate these models' if d['ceiling'] else 'not at the ceiling'} "
          f"(best {max(d['passes'].values())}/{d['per_model']})")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run").add_argument("--go", action="store_true")
    sub.add_parser("grade").add_argument("file", type=Path)
    args = ap.parse_args()
    if args.cmd == "grade":
        grade(args.file)
    elif args.go:
        print(f"wrote {run()}")
    else:
        sys.exit("ERROR: no model called. Add --go to run.")


if __name__ == "__main__":
    main()
