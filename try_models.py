"""Which local model is best at YOUR tasks? One file with your tasks, one command.

  python3 try_models.py my_tasks.yaml                              shows what would run, calls no model
  python3 try_models.py my_tasks.yaml --go                         asks every model every task and gives the answer
  python3 try_models.py my_tasks.yaml --models A B C --current A   which models, and the one you use today

Copy examples/my_tasks.yaml and put your own questions in it: a short answer, or code with tests. Code from a model runs
only in the sandbox. Speed is shown and never counts. Every reply is saved next to your tasks file.

The rule: a model is better than your current one only when its lead is unlikely to be luck (sign test over the tasks
that only one of the two solves, Holm 0.05 over the other models), it solves at least 4 more tasks, and at least half of
all tasks. That is analyze_embedding_v1.decide, the rule of the role packs, with one difference: a proven lead counts
even when the best model solves 90% or more, because here the question is which model to use, not whether a benchmark is
hard enough. Without --current, the smallest model is the one to beat, so a bigger one has to earn its place.
"""
import argparse
import ast
import functools
import json
import math
import re
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "experiments"))
import analyze_embedding_v1 as ae  # noqa: E402
import hardware  # noqa: E402
import pipeline  # noqa: E402
import run_ocr_v1 as ro  # noqa: E402
import runner  # noqa: E402
import sandbox  # noqa: E402
import vqa_check  # noqa: E402

rn = ro.rn
OPTIONS = {"temperature": 0, "seed": 0, "num_ctx": 8192, "num_predict": 2048}  # as in role_packs/template/role.yaml
TIMEOUT_S = 300
SHORT = 'Work it out step by step if you need to. Then end with one line that has "Answer:" and only the answer.'
LEAD = re.compile(r"\W*?(-?)[$€£]?(\.(?=\d+(?!\w)))?\d")  # "- 5" is a list item, ".7z" a file type: no sign, no dot
ANSWER_LINE = re.compile(r"^\W*(?:final )?answer\W*:\s*(.+)", re.IGNORECASE | re.MULTILINE)
MAX_CHARS = 3 * (OPTIONS["num_ctx"] - OPTIONS["num_predict"])  # about 3 characters per token; Ollama cuts silently
MAX_MODELS = 5  # each extra model takes longer and makes the proof harder for all of them


def load_tasks(path: Path) -> list[dict]:
    """The tasks as {question, answer: [forms]} or {question, tests}; exits with every problem found."""
    try:  # BaseLoader keeps values as written: plain YAML turns 12:30 into 750 and yes into True
        data = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=yaml.BaseLoader)
    except (OSError, UnicodeDecodeError) as e:
        sys.exit(f"ERROR: cannot read {path}: {e}")
    except yaml.YAMLError as e:
        sys.exit(f"ERROR: cannot read {path}: {e}\nOften a question needs double quotes around it, for example when it "
                 "holds a colon.")
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, list) or not tasks:
        sys.exit(f"ERROR: {path} needs a list of tasks under 'tasks:'. See examples/my_tasks.yaml.")
    found = [f"task {n}: {p}" for n, t in enumerate(tasks, 1) for p in task_problems(t)]
    if found:
        sys.exit("\n".join(["ERROR: fix these first. No model was asked.", *found]))
    return tasks


def task_problems(t: dict) -> list[str]:
    """What is wrong with one task; turns a single answer into a list."""
    if not isinstance(t, dict) or not isinstance(t.get("question"), str) or not t["question"].strip():
        return ["needs a question"]
    if set(t) not in ({"question", "answer"}, {"question", "tests"}):
        return [f"needs a question and either answer or tests, nothing else; it has {', '.join(t)}"]
    if len(t["question"]) > MAX_CHARS:
        return [f"the question has {len(t['question'])} characters, at most {MAX_CHARS} fit"]
    if "answer" in t:
        t["answer"] = t["answer"] if isinstance(t["answer"], list) else [t["answer"]]
        return [f"the answer {a!r} has no letter or digit to compare" for a in t["answer"] or [""]
                if not isinstance(a, str) or not vqa_check.passes(a, [a])]
    try:
        ast.parse(t["tests"])
    except (SyntaxError, TypeError, ValueError) as e:
        return [f"the tests are not valid Python: {e}"]
    if run_tests("", t["tests"])[0]:
        return ["the tests pass without any code, so they check nothing"]
    return []


def run_tests(code: str, tests: str) -> tuple[bool, str]:
    """(passed, reason). Passing needs a secret line printed after the last test: exit() in the code ends with 0 too."""
    end = secrets.token_hex(16)
    status, out, err, timed_out = sandbox.run_python(f"{code}\n\n{tests}\nprint()\nprint({end!r})\n")
    if timed_out:
        return False, "stopped after 10 seconds"
    if status == 0:
        return (True, "solved") if end in out.split() else (False, "ended before the tests were done")
    return False, (err.strip().splitlines() or [f"exit {status}"])[-1][:120]


@functools.cache
def sandbox_python() -> str:
    """The Python that runs the code, such as 3.11. It differs per computer, and models also write newer syntax."""
    return sandbox.run_python("import sys\nprint('%d.%d' % sys.version_info[:2])\n")[1].strip()


def prompt_for(task: dict) -> str:
    question = task["question"].strip()
    if "answer" in task:
        return f"{question}\n{SHORT}"
    return pipeline.build_prompt(f"{question}\nThe code has to run on Python {sandbox_python()}.")


def last_answer(text: str) -> str:
    """What follows the last "Answer:", or the last line of a reply that has none."""
    marked = ANSWER_LINE.findall(text)
    return marked[-1] if marked else (text.strip().splitlines() or [""])[-1]


def lead(text: str) -> tuple | None:
    """The minus sign and the dot a number starts with. vqa_check drops both, so "5" would pass for "-5" and ".5"."""
    m = LEAD.match(text.translate(vqa_check.ASCII_MAP))
    return m and m.groups()


def grade(task: dict, reply: dict) -> tuple[bool, str]:
    """(passed, reason) for one reply of ro.ask."""
    text = runner.strip_think(reply["answer"])
    cut = {"timeout": f"no answer in {TIMEOUT_S} seconds", "length": "the reply was too long and got cut off",
           "repeat_limit": "kept repeating itself"}.get(reply["done_reason"])
    if "answer" in task:
        text = last_answer(text)
        accepted = [a for a in task["answer"] if lead(a) == lead(text)]
        ok = not cut and vqa_check.passes(text, accepted)  # the last line of a cut reply is not its answer
        inside = vqa_check.verbose(text, task["answer"])
        why = "solved" if ok else "right answer inside extra text" if inside else "wrong answer"
    else:
        target = pipeline.target_name(task["question"])
        code = pipeline.extract_code(text, target)
        if pipeline._parses_and_defines(code, target):
            ok, why = run_tests(code, task["tests"])
        else:
            ok, why = False, "no working code" + (f" with a function {target}" if target else "")
    return ok, why if ok or not cut else cut


def chat_models() -> dict[str, dict]:
    """{name: {size, digest, thinks}} of the installed models that can chat, smallest first. Cloud models are left out:
    they would send your tasks to another computer."""
    out = {}
    for m in sorted(rn._get("/api/tags")["models"], key=lambda m: (m["size"], m["name"])):
        if m.get("remote_host") or m.get("remote_model"):
            continue
        can = rn._post("/api/show", {"model": m["name"]}, 30).get("capabilities") or []
        if "completion" in can:
            out[m["name"]] = {"size": m["size"], "digest": m["digest"][:12], "thinks": "thinking" in can}
    return out


def choose(installed: dict[str, dict], names: list[str] | None, current: str | None) -> tuple[dict[str, dict], str]:
    """(the models to test, the one to beat)."""
    listing = "\n".join(f"  {m:<44}{f['size'] / 1e9:5.1f} GB" for m, f in installed.items())

    def full(name: str) -> str:
        for n in (name, f"{name}:latest"):
            if n in installed:
                return n
        sys.exit(f"ERROR: {name} is not an installed chat model. Installed, smallest first:\n{listing}")

    wanted = {full(n) for n in names} if names else set(installed)
    if current:
        wanted.add(full(current))
    if len(wanted) < 2:
        sys.exit(f"ERROR: this compares models, so it needs at least 2. Installed, smallest first:\n{listing}")
    if not names and len(wanted) > MAX_MODELS:
        sys.exit(f"You have {len(installed)} chat models. Name 2 to {MAX_MODELS} of them with --models A B, smallest "
                 f"first:\n{listing}")
    models = {m: f for m, f in installed.items() if m in wanted}
    return models, full(current) if current else next(iter(models))


def wins_needed(others: int) -> int:
    """Tasks a model must solve that the current one fails, with none the other way round, to be called better."""
    w = ae.MARGIN
    while not all(ae.holm({m: ae.sign_test_p(w, 0) for m in range(others)})[0].values()):
        w += 1
    return w


def ask_model(model: str, thinks: bool, tasks: list[dict]) -> dict:
    """All replies of one model, graded: {on_gpu, replies}."""
    rn.unload_all()
    replies, on_gpu = [], None
    for t in tasks:
        r = ro.ask(model, {"prompt": prompt_for(t), **({"think": False} if thinks else {})}, None, OPTIONS, TIMEOUT_S)
        if on_gpu is None:
            vram, size = rn.loaded().get(model, (0, 0))
            on_gpu = round(100 * vram / size) if size else None
        ok, why = grade(t, r)
        replies.append({"passed": ok, "why": why, **r})
    return {"on_gpu": on_gpu, "replies": replies}


def decide(passed: dict[str, set], n: int, current: str, sizes: dict[str, int]) -> tuple[str | None, str]:
    """(model to use or None, the answer in words). passed[model] = the numbers of the tasks it solves."""
    others = [m for m in passed if m != current]
    r = ae.decide(passed, n, current, others, math.ceil(n / 2), sizes)
    got = {m: len(s) for m, s in passed.items()}
    better = [m for m in others if r["models"][m]["eligible"]]
    if better:
        pick = min(better, key=lambda m: (-got[m], sizes[m], m))
        return pick, (f"BETTER: use {pick}. It solves {got[pick]} of {n} tasks and {current} solves {got[current]}. "
                      "A lead like that is unlikely to be luck.")
    best = min(got, key=lambda m: (-got[m], sizes[m], m))
    keep = current if got[current] >= r["floor_hits"] else None
    if got[best] < r["floor_hits"]:
        return None, f"NONE IS GOOD ENOUGH: the best, {best}, solves {got[best]} of {n} tasks, less than half."
    if keep and r["ceiling_hit"]:
        return keep, (f"TOO EASY: {best} solves {got[best]} of {n} tasks, so they can't tell these models apart. "
                      f"Keep {current}, or add harder tasks.")
    if got[best] == got[current]:
        return keep, (f"NO PROVEN DIFFERENCE: no model solves more tasks than {current} ({got[current]} of {n}). "
                      "Keep it.")
    return keep, (f"NO PROVEN DIFFERENCE: {best} solves {got[best]} of {n} tasks and {current} solves {got[current]}, "
                  f"but that can still be luck. {f'Keep {current}, or add' if keep else 'Add'} tasks to settle it.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tasks", type=Path)
    ap.add_argument("--models", nargs="+", metavar="MODEL")
    ap.add_argument("--current", metavar="MODEL", help="the model you use today (default: the smallest)")
    ap.add_argument("--go", action="store_true", help="really ask the models")
    args = ap.parse_args(argv)
    try:
        tasks = load_tasks(args.tasks)
    except sandbox.SandboxUnavailable as e:
        sys.exit(f"ERROR: tasks with tests need a sandbox: {e}")
    try:
        models, current = choose(chat_models(), args.models, args.current)
    except OSError as e:
        sys.exit(f"ERROR: Ollama does not answer at {rn.OLLAMA}. Start it, then try again. ({e})")

    n, code, need = len(tasks), sum("tests" in t for t in tasks), wins_needed(len(models) - 1)
    print(f"{n} tasks ({n - code} short answers, {code} code), {len(models)} models, {n * len(models)} questions")
    for m, f in models.items():
        print(f"  {m:<44}{f['size'] / 1e9:5.1f} GB{'  the one to beat' if m == current else ''}")
    print(f"To be called better, a model must solve at least {need} tasks that {current} fails, and more if it also "
          f"fails tasks that {current} solves.")
    if n < need:
        print(f"NOTE: {n} tasks are too few to prove that. You will see scores, but no model can win.")
    if not args.go:
        print("No model was asked. Add --go to run.")
        return 0

    stamp = datetime.now(timezone.utc)
    out = args.tasks.with_name(f"{args.tasks.stem}_results_{stamp:%Y%m%dT%H%M%SZ}.json")
    data = {"tasks": tasks, "current": current, "options": OPTIONS, "hardware": hardware.collect(), "models": {}}
    print(f"\n{hardware.summarize(data['hardware'])}\nreplies: {out}\n")

    def save() -> None:
        out.write_text(json.dumps(data, indent=1), encoding="utf-8", newline="\n")

    save()  # before the first call, so that a folder that can't be written to stops the run now
    passed: dict[str, set] = {}
    for m, f in models.items():
        try:
            res = ask_model(m, f["thinks"], tasks)
        except (rn.RunError, OSError) as e:
            res = {"error": str(e)}
        data["models"][m] = {**f, **res}
        save()
        if "error" in res:
            print(f"  {m:<44}left out, it did not run: {res['error']}", flush=True)
            continue
        replies = res["replies"]
        passed[m] = {i for i, r in enumerate(replies, 1) if r["passed"]}
        print(f"  {m:<44}{len(passed[m]):>3} of {n}  {mean(r['wall_s'] for r in replies):5.1f} s per task  "
              f"{mean(r['tps'] for r in replies):5.1f} tokens/s  {res['on_gpu']}% on the GPU", flush=True)
        failed: dict[str, list[str]] = {}
        for i, r in enumerate(replies, 1):
            if not r["passed"]:
                failed.setdefault(r["why"], []).append(str(i))
        for why, numbers in failed.items():
            print(f"      task {', '.join(numbers)}: {why}")
        if any(r.get("thinking_chars") for r in replies):
            print("      it still thinks before it answers, which makes it slower")
    runner.unload_model(m)

    if current not in passed or len(passed) < 2:
        print(f"\nNO ANSWER: {current} and at least one other model have to run.")
        return 1
    data["use"], data["answer"] = decide(passed, n, current, {m: f["size"] for m, f in models.items()})
    save()
    nobody = [i for i in range(1, n + 1) if not any(i in s for s in passed.values())]
    if nobody:
        print(f"\nNo model solved task {', '.join(map(str, nobody))}. Check your own answer or tests there first.")
    print(f"\n{data['answer']}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # a piped Windows console cannot print every character
    sys.exit(main())
