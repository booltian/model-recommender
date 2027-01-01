"""Second answer per role: the best model that fits this GPU, from a harder declared tier. Read-only, no model calls.

recommend.py's registry pick is the fast default. A role's optional `best_fit` block in registry.yaml names a harder
tier, the default's run and the candidates' runs; this module applies the section 31 bar (NOTES_PIPELINE_HARNESS.md
section 44) to them:
- Task pass = at least 2 of 3 runs PASS. Tasks dropped in any listed run are left out for every model.
- Discordant task = exactly one of the candidate and the default passes. Exact two-sided sign test on the candidate's
  wins/losses; Holm step-down at 0.05 over all listed candidates (analyze_coder_hard_v3's sign_test_p and holm).
- Eligible = Holm-rejected AND more wins than losses AND tasks >= default tasks + 4 AND tasks >= ceil(9 n / 30)
  AND first-batch tasks >= the default's first-batch tasks.
- Fits = every row ran 100% on the GPU (vram_used_mb == model_total_mb) AND model_total_mb <= VRAM - headroom.
- Ceiling: best model >= ceil(27 n / 30) -> the tier cannot separate the models; the default stays.
- Best that fits = the eligible model that fits with the most tasks; tie -> smaller model_total_mb. None -> the default.
Refuses (available False, with the reason) on a wrong role-file hash, more than one sandbox label, an extractor commit
not listed in `extractor_commits`, or a model/task without runs 1-3.
"""
import math
import sqlite3
from pathlib import Path
from typing import Optional

import yaml

import store
from experiments.analyze_coder_hard_v3 import holm, sign_test_p

HERE = Path(__file__).resolve().parent
MARGIN = 4
RUNS = 3


class BestFitError(Exception):
    """The declared runs cannot be compared; the message says why."""


def _arm_rows(db: sqlite3.Connection, run_id: str, model: str) -> list[tuple]:
    return db.execute(
        "SELECT task_id, run, passed, sandbox, extractor, role_file_hash, vram_used_mb, model_total_mb, tps, wall_s "
        "FROM run_logs WHERE run_id = ? AND model = ? AND is_stub = 0", (run_id, model)).fetchall()


def load(db: sqlite3.Connection, cfg: dict) -> tuple[dict, dict, dict]:
    """(counts, batch_of, measures) for cfg's default and candidates. counts[model][task] = PASS runs (0-3);
    measures[model] = tps, mean wall_s, model_total_mb, full_gpu. Raises BestFitError when the rows cannot be compared."""
    role = yaml.safe_load((HERE / cfg["role_file"]).read_text(encoding="utf-8"))
    batch_all = {t["id"]: t["description"].split(".")[0] for t in role["tasks"]}
    arms = [cfg["default"]] + list(cfg["candidates"])
    rows = {a["model"]: _arm_rows(db, a["run_id"], a["model"]) for a in arms}
    empty = [m for m, r in rows.items() if not r]
    if empty:
        raise BestFitError(f"no rows for {empty}")
    allowed = {str(c) for c in cfg.get("extractor_commits", [])}
    sandboxes = set()
    for model, rs in rows.items():
        hashes = {str(r[5])[:len(str(cfg["role_file_hash"]))] for r in rs}
        if hashes != {str(cfg["role_file_hash"])}:
            raise BestFitError(f"{model}: role file hash {sorted(hashes)}, need {cfg['role_file_hash']}")
        sandboxes |= {r[3] for r in rs}
        extractors = {r[4] for r in rs}
        if len(extractors) != 1 or None in extractors:
            raise BestFitError(f"{model}: extractor labels {sorted(map(str, extractors))}; need exactly one")
        commit = extractors.pop().split("@", 1)[-1]
        if commit not in allowed:
            raise BestFitError(f"{model}: extractor commit {commit} is not in extractor_commits {sorted(allowed)}")
    if len(sandboxes) != 1 or None in sandboxes:
        raise BestFitError(f"sandbox labels {sorted(map(str, sandboxes))}; need exactly one")
    dropped = set().union(*(store.dropped_tasks(db, a["run_id"]) for a in arms))
    batch_of = {t: b for t, b in batch_all.items() if t not in dropped}
    counts, measures, missing = {}, {}, []
    for model, rs in rows.items():
        c, seen = {t: 0 for t in batch_of}, {t: set() for t in batch_of}
        for task, run, ok, *_ in rs:
            if task in batch_of:
                seen[task].add(run)
                c[task] += int(ok)
        missing += [(model, t) for t in batch_of if seen[t] != set(range(RUNS))]
        counts[model] = c
        kept = [r for r in rs if r[0] in batch_of]
        tps = [r[8] for r in kept if r[8]]
        walls = [r[9] for r in kept if r[9] is not None]
        totals = [r[7] for r in kept if r[7]]
        measures[model] = {
            "tps": round(sum(tps) / len(tps), 1) if tps else None,
            "mean_wall_s": round(sum(walls) / len(walls), 1) if walls else None,
            "model_total_mb": max(totals) if totals else None,
            "full_gpu": bool(kept) and all(r[6] is not None and r[6] == r[7] for r in kept),
        }
    if missing:
        raise BestFitError(f"incomplete blocks ({len(missing)} model/task pairs without runs 1-3), e.g. {missing[:3]}")
    return counts, batch_of, measures


def decide(counts: dict, batch_of: dict, measures: dict, default: str, available_mb: int) -> dict:
    """The section 44 rule on counts (see the module docstring). default is the fast default's model name."""
    tasks = sorted(batch_of)
    n = len(tasks)
    first_batch = sorted(set(batch_of.values()))[0] if batch_of else None
    floor, ceiling = math.ceil(9 * n / 30), math.ceil(27 * n / 30)
    passed = {m: {t for t in tasks if counts[m][t] >= 2} for m in counts}
    inc = passed[default]
    candidates = [m for m in counts if m != default]
    report = {"n_tasks": n, "floor": floor, "ceiling": ceiling, "margin_needed": len(inc) + MARGIN,
              "k": len(candidates), "first_batch": first_batch, "available_mb": available_mb,
              "default": default, "models": {}}
    for m in counts:
        mb = measures[m]["model_total_mb"]
        report["models"][m] = {
            "tasks": len(passed[m]), "runs_passed": sum(counts[m][t] for t in tasks), "runs_total": RUNS * n,
            "first_batch_tasks": sum(1 for t in passed[m] if batch_of[t] == first_batch),
            **measures[m],
            "fits": bool(measures[m]["full_gpu"]) and mb is not None and mb <= available_mb,
        }
    pvals = {}
    for c in candidates:
        wins, losses = len(passed[c] - inc), len(inc - passed[c])
        pvals[c] = sign_test_p(wins, losses)
        report["models"][c].update(discordant_wins=wins, discordant_losses=losses, p_raw=pvals[c])
    rejected, adjusted = holm(pvals) if pvals else ({}, {})
    eligible = []
    for c in candidates:
        r = report["models"][c]
        cond = {"holm": rejected[c], "more_wins": r["discordant_wins"] > r["discordant_losses"],
                "margin": r["tasks"] >= report["margin_needed"], "floor": r["tasks"] >= floor,
                "first_batch": r["first_batch_tasks"] >= report["models"][default]["first_batch_tasks"]}
        r.update(p_holm=adjusted[c], conditions=cond, eligible=all(cond.values()))
        if r["eligible"] and r["fits"]:
            eligible.append(c)
    best = max(len(s) for s in passed.values())
    report["ceiling_hit"] = best >= ceiling
    if report["ceiling_hit"]:
        report["pick"] = default
        report["decision"] = f"ceiling: best model {best}/{n} >= {ceiling}; the fast default stays"
    elif eligible:
        pick = min(eligible, key=lambda c: (-len(passed[c]), report["models"][c]["model_total_mb"]))
        report["pick"] = pick
        report["decision"] = f"{pick} clears the bar against {default} and fits"
    else:
        report["pick"] = default
        report["decision"] = "no candidate clears the bar and fits; the fast default is also the best that fits"
    return report


def best_fit_block(db: sqlite3.Connection, cfg: dict, vram_total_mb: int, headroom_mb: int) -> dict:
    """load + decide, never raises: available False with the reason when the runs cannot be compared."""
    block = {"tier": cfg["tier"], "engine": cfg.get("engine"), "refs": cfg.get("refs"),
             "default_run_id": cfg["default"]["run_id"],
             "candidate_runs": {a["model"]: a["run_id"] for a in cfg["candidates"]},
             "excluded": cfg.get("excluded")}
    try:
        counts, batch_of, measures = load(db, cfg)
        report = decide(counts, batch_of, measures, cfg["default"]["model"], vram_total_mb - headroom_mb)
    except BestFitError as e:
        return {**block, "available": False, "reason": str(e)}
    except Exception as e:  # a broken role file or DB must not break the rest of the report
        return {**block, "available": False, "reason": f"{type(e).__name__}: {e}"}
    return {**block, "available": True, "report": report}


def short(model: str, width: int = 30) -> str:
    """Model name cut to width for the text table (the JSON keeps the full name)."""
    return model if len(model) <= width else "..." + model[-(width - 3):]


def pick_line(report: dict) -> tuple[str, Optional[str]]:
    """('Best that fits: MODEL ...', note) for the report header lines."""
    m = report["pick"]
    r = report["models"][m]
    head = f"{m}  {r['tasks']}/{report['n_tasks']} tasks, {r['tps']} tok/s, {r['model_total_mb']} MB"
    if m == report["default"]:
        return head, "same as the fast default"
    return head + f"  ({r['discordant_wins']}-{r['discordant_losses']} vs default, Holm p {r['p_holm']:.2g})", None
