"""SQLite results store for the model recommender.

One database: runs/results.db
Tables:
  hardware_profiles  — one row per machine snapshot
  run_logs           — one row per (role, model, task, run)

Ranking is task-level: per-task pass rate (majority of runs) feeds a
Wilson CI over n_tasks — not over raw runs — because runs within a task
are correlated (same prompt, same model state).
"""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DB_PATH = Path("runs") / "results.db"


def _utc_now() -> str:
    """UTC in SQLite's datetime() format. Inserts set logged_at explicitly: databases created before 2026-11-23
    keep the old column default datetime('now','utc'), which shifts the already-UTC 'now' by the local offset."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ---- schema ------------------------------------------------------------

def open_db(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(str(path))
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    _create_tables(db)
    _migrate(db)
    return db


def _create_tables(db: sqlite3.Connection) -> None:
    db.executescript("""
        CREATE TABLE IF NOT EXISTS hardware_profiles (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            collected_at    TEXT NOT NULL,
            gpu_name        TEXT,
            vram_mb         INTEGER,
            gpu_driver      TEXT,
            ram_gb          REAL,
            ollama_version  TEXT,
            cpu_busy_pct    REAL
        );

        CREATE TABLE IF NOT EXISTS run_logs (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            logged_at        TEXT NOT NULL DEFAULT (datetime('now')),
            -- identity
            role_id          TEXT NOT NULL,
            role_file_hash   TEXT,
            model            TEXT NOT NULL,
            model_digest     TEXT,
            task_id          TEXT NOT NULL,
            run              INTEGER NOT NULL,
            -- result
            passed           INTEGER NOT NULL,
            failure_type     TEXT,
            check_detail     TEXT,
            -- performance
            tps              REAL,
            load_ms          REAL,
            timed_out        INTEGER NOT NULL DEFAULT 0,
            vram_used_mb     INTEGER,
            -- context
            temperature      REAL,
            think            INTEGER,
            runner_commit    TEXT,
            driver_version   TEXT,
            hw_profile_id    INTEGER REFERENCES hardware_profiles(id),
            -- payloads
            output           TEXT,
            -- critic-role fields
            expected_verdict TEXT,
            is_stub          INTEGER NOT NULL DEFAULT 0,
            -- resumability
            run_id           TEXT,
            -- pinned context window
            num_ctx          INTEGER,
            -- stretch classification
            tier             TEXT,
            -- CPU offload detection (from /api/ps)
            model_total_mb   INTEGER,
            -- ground-truth VRAM from nvidia-smi (delta after model load)
            vram_gpu_mb      INTEGER
        );

        -- tasks dropped for ALL models of a run (coder_hard_v3: second ERROR on the same call)
        CREATE TABLE IF NOT EXISTS coder_v3_dropped (
            run_id   TEXT NOT NULL,
            task_id  TEXT NOT NULL,
            reason   TEXT,
            at_utc   TEXT NOT NULL,
            PRIMARY KEY (run_id, task_id)
        );

        -- coder_hard_v3: the commit a run started at (a resume must be at the same HEAD)
        CREATE TABLE IF NOT EXISTS coder_v3_runs (
            run_id        TEXT PRIMARY KEY,
            start_commit  TEXT NOT NULL,
            started_utc   TEXT NOT NULL
        );

        -- coder_hard_v3: every ERROR per call (the second for the same call drops the task)
        CREATE TABLE IF NOT EXISTS coder_v3_errors (
            run_id   TEXT NOT NULL,
            model    TEXT NOT NULL,
            task_id  TEXT NOT NULL,
            run      INTEGER NOT NULL,
            error    TEXT,
            at_utc   TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_run_logs_role_model
            ON run_logs(role_id, model);
        CREATE INDEX IF NOT EXISTS idx_run_logs_hash
            ON run_logs(role_file_hash);
    """)
    db.commit()


def _migrate(db: sqlite3.Connection) -> None:
    """Add columns introduced after initial schema without destroying existing data."""
    existing = {row[1] for row in db.execute("PRAGMA table_info(run_logs)")}
    additions = {
        "check_detail":    "TEXT",
        "failure_type":    "TEXT",
        "model_digest":    "TEXT",
        "role_file_hash":  "TEXT",
        "temperature":     "REAL",
        "think":           "INTEGER",
        "runner_commit":   "TEXT",
        "driver_version":  "TEXT",
        "vram_used_mb":    "INTEGER",
        "expected_verdict":"TEXT",
        "is_stub":         "INTEGER NOT NULL DEFAULT 0",
        "run_id":          "TEXT",
        "num_ctx":         "INTEGER",
        "tier":            "TEXT",
        "model_total_mb":  "INTEGER",
        "vram_gpu_mb":     "INTEGER",
        "evidence_ok":     "INTEGER",
        "sandbox":         "TEXT",   # which sandbox ran a python_tests check; NULL = none, or before this column
        "extractor":       "TEXT",   # code extractor of a python_tests row; NULL = runner.extract_code (all rows before it)
        "wall_s":          "REAL",   # wall-clock seconds of the model call; NULL before this column
    }
    for col, typ in additions.items():
        if col not in existing:
            db.execute(f"ALTER TABLE run_logs ADD COLUMN {col} {typ}")
    hw_cols = {row[1] for row in db.execute("PRAGMA table_info(hardware_profiles)")}
    if "cpu_busy_pct" not in hw_cols:  # CPU busy percent sampled before the run; NULL before this column
        db.execute("ALTER TABLE hardware_profiles ADD COLUMN cpu_busy_pct REAL")
    db.commit()

    # Dedup index on run_id — created here (after column migration) so it works on existing DBs
    db.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_run_dedup
            ON run_logs(run_id, model, task_id, run)
            WHERE run_id IS NOT NULL AND is_stub = 0
    """)
    db.commit()


# ---- writes ------------------------------------------------------------

def save_hw(db: sqlite3.Connection, profile: dict) -> int:
    gpu = profile.get("gpu") or {}
    cur = db.execute(
        """INSERT INTO hardware_profiles
               (collected_at, gpu_name, vram_mb, gpu_driver, ram_gb, ollama_version, cpu_busy_pct)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            profile.get("collected_at"),
            gpu.get("name"),
            gpu.get("vram_mb"),
            gpu.get("driver"),
            profile.get("ram_gb"),
            profile.get("ollama_version"),
            profile.get("cpu_busy_pct"),
        ),
    )
    db.commit()
    return cur.lastrowid


def save_run(
    db: sqlite3.Connection,
    hw_id: Optional[int],
    *,
    role_id: str,
    role_file_hash: Optional[str],
    model: str,
    model_digest: Optional[str],
    task_id: str,
    run: int,
    passed: bool,
    failure_type: str,
    check_detail: Optional[str],
    tps: float,
    load_ms: float,
    timed_out: bool,
    vram_used_mb: Optional[int],
    temperature: Optional[float],
    think: Optional[bool],
    runner_commit: Optional[str],
    driver_version: Optional[str],
    output: str,
    expected_verdict: Optional[str] = None,
    is_stub: bool = False,
    num_ctx: Optional[int] = None,
    tier: Optional[str] = None,
    run_id: Optional[str] = None,
    model_total_mb: Optional[int] = None,
    vram_gpu_mb: Optional[int] = None,
    evidence_ok: Optional[int] = None,
    sandbox: Optional[str] = None,
    extractor: Optional[str] = None,
    wall_s: Optional[float] = None,
) -> None:
    db.execute(
        """INSERT INTO run_logs (
               logged_at,
               role_id, role_file_hash,
               model, model_digest,
               task_id, run,
               passed, failure_type, check_detail,
               tps, load_ms, timed_out, vram_used_mb,
               temperature, think, runner_commit, driver_version,
               hw_profile_id, output,
               expected_verdict, is_stub,
               run_id, num_ctx, tier, model_total_mb, vram_gpu_mb,
               evidence_ok, sandbox, extractor, wall_s
           ) VALUES (
               ?,  ?,?,  ?,?,  ?,?,  ?,?,?,  ?,?,?,?,  ?,?,?,?,  ?,?,  ?,?,  ?,?,?,?,?,?,?,?,?
           )""",
        (
            _utc_now(),
            role_id, role_file_hash,
            model, model_digest,
            task_id, run,
            int(passed), failure_type, check_detail,
            tps, load_ms, int(timed_out), vram_used_mb,
            temperature, (None if think is None else int(think)),
            runner_commit, driver_version,
            hw_id, output,
            expected_verdict, int(is_stub),
            run_id, num_ctx, tier, model_total_mb, vram_gpu_mb,
            evidence_ok, sandbox, extractor, wall_s,
        ),
    )
    db.commit()


def save_dropped(db: sqlite3.Connection, run_id: str, task_id: str, reason: str) -> None:
    """Record a task dropped for all models of a run; a repeat for the same task is ignored."""
    db.execute("INSERT OR IGNORE INTO coder_v3_dropped (run_id, task_id, reason, at_utc) VALUES (?, ?, ?, ?)",
               (run_id, task_id, reason, _utc_now()))
    db.commit()


def dropped_tasks(db: sqlite3.Connection, run_id: str) -> set[str]:
    """Task ids dropped for a run; empty if the table does not exist (databases before it)."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='coder_v3_dropped'").fetchone():
        return set()
    return {r[0] for r in db.execute("SELECT task_id FROM coder_v3_dropped WHERE run_id = ?", (run_id,))}


def save_run_start(db: sqlite3.Connection, run_id: str, commit: str) -> None:
    """Record the commit a run started at; a resume never changes it."""
    db.execute("INSERT OR IGNORE INTO coder_v3_runs (run_id, start_commit, started_utc) VALUES (?, ?, ?)",
               (run_id, commit, _utc_now()))
    db.commit()


def run_start_commit(db: sqlite3.Connection, run_id: str) -> Optional[str]:
    row = db.execute("SELECT start_commit FROM coder_v3_runs WHERE run_id = ?", (run_id,)).fetchone()
    return row[0] if row else None


def save_error(db: sqlite3.Connection, run_id: str, model: str, task_id: str, run: int, error: str) -> int:
    """Record one ERROR; returns how many ERRORs this call (run_id, model, task, run) now has."""
    db.execute("INSERT INTO coder_v3_errors (run_id, model, task_id, run, error, at_utc) VALUES (?, ?, ?, ?, ?, ?)",
               (run_id, model, task_id, run, error, _utc_now()))
    db.commit()
    return db.execute("SELECT COUNT(*) FROM coder_v3_errors WHERE run_id=? AND model=? AND task_id=? AND run=?",
                      (run_id, model, task_id, run)).fetchone()[0]


# ---- statistics --------------------------------------------------------

def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for k successes in n trials at 95% (z=1.96)."""
    if n == 0:
        return 0.0, 0.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z / denom * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5
    return max(0.0, centre - half), min(1.0, centre + half)


# ---- ranking -----------------------------------------------------------

def rank_models(
    db: sqlite3.Connection,
    role_id: str,
    min_pass_rate: float = 0.0,
    role_file_hash: Optional[str] = None,
    tie_margin_tasks: Optional[float] = None,
    cost_rule: str = "vram_first",
) -> list[dict]:
    """Rank models for role_id using task-level Wilson CIs (n = tasks).

    For each task a model "passes" when the majority of its runs pass.
    Wilson CI is computed over n_tasks, not over raw (task × run) rows.

    Tie rule (tie_margin_tasks=None): two models are tied when their 95% CIs overlap.
    Tie rule (tie_margin_tasks=N): n-margin — models are tied when
        cont_score_best - cont_score_candidate <= N, where cont_score is the sum
        of per-task pass rates over all tasks (range [0, n_tasks]).  With k>1
        repeats this stays on the [0, n_tasks] scale; with k=1 it equals n_passed.

    cost_rule="vram_first": pick = lowest VRAM (then highest tok/s) in top tied group.
    cost_rule="tps_first":  pick = highest tok/s in top tied group.
    """
    # Fetch all relevant rows (excluding stubs from ranking)
    if role_file_hash:
        rows = db.execute(
            """SELECT model, task_id, passed, tps, vram_used_mb, model_total_mb, vram_gpu_mb, think
                 FROM run_logs
                WHERE role_id = ? AND role_file_hash = ? AND is_stub = 0
                  AND (tier IS NULL OR tier != 'stretch')""",
            (role_id, role_file_hash),
        ).fetchall()
    else:
        rows = db.execute(
            """SELECT model, task_id, passed, tps, vram_used_mb, model_total_mb, vram_gpu_mb, think
                 FROM run_logs
                WHERE role_id = ? AND is_stub = 0
                  AND (tier IS NULL OR tier != 'stretch')""",
            (role_id,),
        ).fetchall()

    # Aggregate: (model, think, task_id) → (passes, runs)
    from collections import defaultdict
    task_counts: dict = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    model_tps: dict = defaultdict(list)
    model_vram: dict = defaultdict(list)
    model_total: dict = defaultdict(list)
    model_vram_gpu: dict = defaultdict(list)

    for row in rows:
        model = row["model"]
        think = row["think"]
        key = (model, think)
        task_id, passed, tps = row["task_id"], row["passed"], row["tps"]
        vram_used_mb = row["vram_used_mb"]
        model_total_mb = row["model_total_mb"]
        vram_gpu_mb = row["vram_gpu_mb"]
        task_counts[key][task_id][0] += passed
        task_counts[key][task_id][1] += 1
        if tps and tps > 0:
            model_tps[key].append(tps)
        if vram_used_mb:
            model_vram[key].append(vram_used_mb)
        if model_total_mb:
            model_total[key].append(model_total_mb)
        if vram_gpu_mb:
            model_vram_gpu[key].append(vram_gpu_mb)

    results = []
    for (model, think), tasks in task_counts.items():
        task_flags = [
            1 if passes * 2 >= runs else 0
            for passes, runs in tasks.values()
        ]
        # Continuous score: sum of per-task pass rates; range [0, n_tasks]
        cont_score = sum(
            passes / runs if runs > 0 else 0.0
            for passes, runs in tasks.values()
        )
        n = len(task_flags)
        k = sum(task_flags)
        lo, hi = wilson_ci(k, n)
        key = (model, think)
        avg_tps = sum(model_tps[key]) / len(model_tps[key]) if model_tps[key] else 0.0
        avg_vram = (sum(model_vram[key]) / len(model_vram[key])
                    if model_vram[key] else None)
        avg_total = (sum(model_total[key]) / len(model_total[key])
                     if model_total[key] else None)
        avg_vram_gpu = (sum(model_vram_gpu[key]) / len(model_vram_gpu[key])
                        if model_vram_gpu[key] else None)
        # CPU offload: GPU VRAM (/api/ps) < 95% of total loaded size (/api/ps)
        cpu_offload = (avg_vram is not None and avg_total is not None
                       and avg_vram < avg_total * 0.95)
        # Flag /api/ps disagreement with nvidia-smi (>25% relative difference)
        ps_smi_disagree = (
            avg_vram is not None and avg_vram_gpu is not None
            and abs(avg_vram - avg_vram_gpu) / max(avg_vram, avg_vram_gpu) > 0.25
        )
        rate = k / n if n else 0.0
        results.append({
            "model":           model,
            "think":           think,
            "n_tasks":         n,
            "k_tasks":         k,
            "rate":            rate,
            "ci_lo":           lo,
            "ci_hi":           hi,
            "cont_score":      cont_score,
            "avg_tps":         round(avg_tps, 1),
            "vram_used_mb":    round(avg_vram) if avg_vram else None,
            "model_total_mb":  round(avg_total) if avg_total else None,
            "vram_gpu_mb":     round(avg_vram_gpu) if avg_vram_gpu else None,
            "cpu_offload":     cpu_offload,
            "ps_smi_disagree": ps_smi_disagree,
            "recommended":     rate >= min_pass_rate,
            "tied_with_above": False,
            "is_pick":         False,
        })

    if tie_margin_tasks is not None:
        # n-margin tie rule: sort by continuous score, tie when score_best - score <= margin
        results.sort(key=lambda r: (r["recommended"], r["cont_score"]), reverse=True)
        recommended = [r for r in results if r["recommended"]]
        best_score = recommended[0]["cont_score"] if recommended else None
        for r in results:
            r["tied_with_above"] = False
        if best_score is not None:
            for r in recommended[1:]:
                r["tied_with_above"] = best_score - r["cont_score"] <= tie_margin_tasks
    else:
        # CI overlap tie rule (original)
        # Sort: recommended first, then by ci_lo desc
        results.sort(key=lambda r: (r["recommended"], r["ci_lo"]), reverse=True)
        # Ties are defined relative to the best (top recommended) model's CI.
        # Non-transitive: B ties A and C ties B does NOT imply C ties A.
        # Overlapping 95% CIs are a conservative tie rule — with ~15 tasks per role,
        # two models can differ meaningfully and still overlap. That bias is correct
        # here: when in doubt, include the cheaper model in the pick pool.
        recommended = [r for r in results if r["recommended"]]
        best_ci_lo = recommended[0]["ci_lo"] if recommended else None
        for r in results:
            r["tied_with_above"] = False
        if best_ci_lo is not None:
            for r in recommended[1:]:
                r["tied_with_above"] = r["ci_hi"] >= best_ci_lo

    # Mark pick in the top tied group
    # CPU-offloaded models are excluded from the VRAM/speed tiebreak because their
    # vram_used_mb (GPU only) is artificially low; use model_total_mb for fair comparison.
    if recommended:
        top_tied = [recommended[0]] + [r for r in recommended[1:] if r["tied_with_above"]]
        non_offload = [r for r in top_tied if not r["cpu_offload"]]
        pick_pool = non_offload if non_offload else top_tied
        if cost_rule == "tps_first":
            pick = max(pick_pool, key=lambda r: r["avg_tps"])
        else:
            # vram_first: priority: nvidia-smi ground truth → /api/ps total → /api/ps VRAM-only → unknown (inf)
            pick = min(
                pick_pool,
                key=lambda r: (
                    r["vram_gpu_mb"] or r["model_total_mb"] or r["vram_used_mb"] or float("inf"),
                    -r["avg_tps"],
                ),
            )
        pick["is_pick"] = True

    return results


def insert_stubs(
    db: sqlite3.Connection,
    hw_id: Optional[int],
    *,
    role_id: str,
    role_file_hash: Optional[str],
    tasks: list[dict],
    runner_commit: Optional[str] = None,
) -> None:
    """Insert always-pass and always-fail reference rows for the critic role.

    Both stubs score balanced_accuracy = 0, providing the floor.
    Call once per (role_id, role_file_hash) before ranking.
    Skips insertion if stubs already exist for this hash.
    """
    if role_file_hash:
        already = db.execute(
            "SELECT 1 FROM run_logs WHERE role_id=? AND role_file_hash=? AND is_stub=1 LIMIT 1",
            (role_id, role_file_hash),
        ).fetchone()
        if already:
            return

    for model_stub, verdict_when_called in [
        ("__always_fail__", "fail"),
        ("__always_pass__", "pass"),
    ]:
        for task in tasks:
            expected = task.get("check", {}).get("expected_verdict")
            if not expected:
                continue
            # always-fail flags everything → passes fail tasks, fails pass tasks
            # always-pass passes everything → fails fail tasks, passes pass tasks
            passed = (expected == verdict_when_called)
            db.execute(
                """INSERT INTO run_logs (
                       logged_at, role_id, role_file_hash, model, task_id, run,
                       passed, failure_type, check_detail,
                       tps, load_ms, timed_out,
                       runner_commit, hw_profile_id, output,
                       expected_verdict, is_stub
                   ) VALUES (?, ?,?,?,?,?,  ?,?,?,  ?,?,?,  ?,?,?,  ?,?)""",
                (
                    _utc_now(), role_id, role_file_hash, model_stub, task["id"], 0,
                    int(passed), ("pass" if passed else "check_fail"), "stub",
                    0.0, 0.0, 0,
                    runner_commit, hw_id, "",
                    expected, 1,
                ),
            )
    db.commit()


def youden_j(
    db: sqlite3.Connection,
    role_id: str,
    model: str,
    role_file_hash: Optional[str] = None,
) -> Optional[dict]:
    """Youden's J (= TPR + TNR − 1) for critic-role models.

    expected_verdict='fail' tasks: passed=1 is TP, passed=0 is FN
    expected_verdict='pass' tasks: passed=1 is TN, passed=0 is FP

    Returns j (Youden's J = TPR + TNR − 1) and balanced_acc (= (TPR + TNR) / 2).
    Both stubs score j = 0, balanced_acc = 0.5. Perfect scores: j = 1, balanced_acc = 1.
    """
    cond = "role_id = ? AND model = ? AND expected_verdict IS NOT NULL AND (tier IS NULL OR tier != 'stretch')"
    params: list = [role_id, model]
    if role_file_hash:
        cond += " AND role_file_hash = ?"
        params.append(role_file_hash)

    rows = db.execute(
        f"SELECT expected_verdict, passed FROM run_logs WHERE {cond}", params
    ).fetchall()
    if not rows:
        return None

    tp = fn = tn = fp = 0
    for row in rows:
        ev, passed = row["expected_verdict"], row["passed"]
        if ev == "fail":
            tp += passed
            fn += 1 - passed
        else:
            tn += passed
            fp += 1 - passed

    p = tp + fn
    n = tn + fp
    tpr = tp / p if p else 0.0
    tnr = tn / n if n else 0.0
    return {
        "tp": tp, "fn": fn, "tn": tn, "fp": fp,
        "tpr": tpr, "tnr": tnr,
        "j": tpr + tnr - 1,
        "balanced_acc": (tpr + tnr) / 2,
    }
