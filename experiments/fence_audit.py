"""Offline fence audit of coder-role rows in runs/results.db (read-only). No model calls.

Part a: per run_id, how many stored answers had runner.extract_code stop at a fence with more fences after it.
Part b (--rescore RUN_ID): re-extract affected answers with the outermost fence pair, re-run the role's tests
in the sandbox, and compare per model (runs and 2-of-3 task verdicts) before vs after.
Run from the project root: python3 experiments/fence_audit.py [--rescore RUN_ID]
Results 2026-11-23 (683a0e5): 0 of 984 coder rows cut inside a string; --rescore 20261122T202108Z_01abadfc: 0 affected.
"""
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import yaml  # noqa: E402

import runner  # noqa: E402
import sandbox  # noqa: E402

F = chr(96) * 3
PAT = re.compile(F + r"(?:python|py)?\s*\n(.*?)" + F, re.S)  # same regex as runner.extract_code


def classify(output: str) -> str:
    text = runner.strip_think(output or "")
    m = PAT.search(text)
    if not m:
        return "no_fence"
    rest = text[m.end():]
    if F not in rest:
        return "clean"
    close = m.end() - 3
    line_start = text.rfind(chr(10), 0, close) + 1
    return "cut_midline" if text[line_start:close].strip() else "more_blocks_linestart"


def outermost(output: str) -> str:
    text = runner.strip_think(output or "")
    a = text.find(F)
    a = text.find(chr(10), a) + 1
    b = text.rfind(F)
    return text[a:b]


def run_tests(code: str, tests: str) -> tuple[bool, str]:
    rc, _o, err, to = sandbox.run_python(code + chr(10) * 2 + tests + chr(10), timeout_s=10)
    if to:
        return False, "check timeout (10s)"
    if rc == 0:
        return True, "exit 0"
    last = err.strip().splitlines()[-1] if err.strip() else ""
    return False, f"exit {rc}: {last[:100]}"


def main() -> None:
    db = sqlite3.connect("file:runs/results.db?mode=ro", uri=True)
    rows = db.execute("select id, role_id, run_id, model, task_id, run, passed, output from run_logs "
                      "where role_id like 'coder%' and is_stub = 0 order by id").fetchall()
    counts = defaultdict(lambda: defaultdict(int))
    for _id, role, run_id, _m, _t, _r, _p, out in rows:
        counts[(role, run_id)][classify(out)] += 1
        counts[(role, run_id)]["total"] += 1
    print("PART A  role | run_id | total | clean | no_fence | cut_midline | more_blocks_linestart")
    for k, c in counts.items():
        print(f"  {k[0]} | {k[1]} | {c['total']} | {c['clean']} | {c['no_fence']} | {c['cut_midline']} | {c['more_blocks_linestart']}")

    if "--rescore" not in sys.argv:
        return
    target = sys.argv[sys.argv.index("--rescore") + 1]
    print("sandbox:", sandbox.preflight("windows"))
    role_id = next(k[0] for k in counts if k[1] == target)
    role = yaml.safe_load(Path(f"roles/{role_id}.yaml").read_text(encoding="utf-8"))
    tests = {t["id"]: t["check"]["tests"] for t in role["tasks"]}
    before = defaultdict(dict)
    after = defaultdict(dict)
    print(f"PART B  {target}: affected rows")
    for _id, role_r, run_id, model, task, run, passed, out in rows:
        if run_id != target:
            continue
        before[model][(task, run)] = bool(passed)
        after[model][(task, run)] = bool(passed)
        kind = classify(out)
        if kind in ("cut_midline", "more_blocks_linestart"):
            ok, detail = run_tests(outermost(out), tests[task])
            after[model][(task, run)] = ok
            print(f"  id {_id} {model} {task} r{run} {kind}: stored {'PASS' if passed else 'FAIL'} -> outermost {'PASS' if ok else 'FAIL'} ({detail})")
    print("PART B  per model: runs before -> after | tasks (>=2 of 3) before -> after")
    for model in before:
        def tally(d):
            per = defaultdict(int)
            for (t, _r), ok in d.items():
                per[t] += ok
            return sum(d.values()), len(d), sum(1 for v in per.values() if v >= 2), len(per), per
        rb, nb, tb, ntb, pb = tally(before[model])
        ra, na, ta, nta, pa = tally(after[model])
        flips = [t for t in pb if (pb[t] >= 2) != (pa[t] >= 2)]
        print(f"  {model}: runs {rb}/{nb} -> {ra}/{na} | tasks {tb}/{ntb} -> {ta}/{nta} | verdict flips: {flips or 'none'}")


if __name__ == "__main__":
    main()
