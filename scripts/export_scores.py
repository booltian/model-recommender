"""Write runs/scores.sql: the scores behind recommend.py's report, for copies of the repo without runs/results.db.

  python3 scripts/export_scores.py

Holds only the runs that registry.yaml names, and only the columns listed here. The models' replies (output) and the
check details stay out: they quote screenshots and hidden tests. Run it again after every registry change that adds a run.
"""
import contextlib
import sqlite3
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import recommend  # noqa: E402
import store  # noqa: E402

COLUMNS = ("id, logged_at, role_id, role_file_hash, model, model_digest, task_id, run, passed, failure_type, tps, load_ms, "
           "timed_out, vram_used_mb, temperature, think, runner_commit, driver_version, hw_profile_id, expected_verdict, "
           "is_stub, run_id, num_ctx, tier, model_total_mb, vram_gpu_mb, evidence_ok, sandbox, extractor, wall_s")
HW_COLUMNS = "id, collected_at, gpu_name, vram_mb, gpu_driver, ram_gb, ollama_version, cpu_busy_pct"


def export(source: sqlite3.Connection, run_ids: list[str]) -> str:
    """The SQL text that rebuilds the tables with the rows of run_ids."""
    marks = ",".join("?" * len(run_ids))
    with contextlib.closing(store.open_db(Path(":memory:"))) as out:
        out.execute("PRAGMA foreign_keys=OFF")
        for table, columns, where in (
                ("hardware_profiles", HW_COLUMNS, f"id IN (SELECT hw_profile_id FROM run_logs WHERE run_id IN ({marks}))"),
                ("run_logs", COLUMNS, f"is_stub = 0 AND run_id IN ({marks})"),
                ("coder_v3_dropped", "run_id, task_id, reason, at_utc", f"run_id IN ({marks})"),
                ("coder_v3_errors", "run_id, model, task_id, run, at_utc", f"run_id IN ({marks})")):
            rows = source.execute(f"SELECT {columns} FROM {table} WHERE {where} ORDER BY rowid", run_ids).fetchall()
            out.executemany(f"INSERT INTO {table} ({columns}) VALUES ({','.join('?' * len(columns.split(',')))})",
                            [tuple(r) for r in rows])
            print(f"{table}: {len(rows)} rows")
        out.commit()
        return "\n".join(out.iterdump()) + "\n"


if __name__ == "__main__":
    registry = yaml.safe_load(recommend.REGISTRY_PATH.read_text(encoding="utf-8"))
    with contextlib.closing(sqlite3.connect(recommend.DB_PATH.as_uri() + "?mode=ro", uri=True)) as db:
        text = export(db, recommend.shipped_run_ids(registry))
    recommend.SCORES_SQL.write_bytes(text.encode("utf-8"))
    print(f"{recommend.SCORES_SQL}: {len(text) // 1024} KB")
