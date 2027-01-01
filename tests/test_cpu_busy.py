"""CPU busy sample in hardware.py and its column in store.py. No model calls."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hardware  # noqa: E402
import store  # noqa: E402


class CpuBusyTest(unittest.TestCase):
    def test_busy_pct(self):
        self.assertEqual(hardware.busy_pct((100, 1000), (130, 1100)), 70.0)
        self.assertEqual(hardware.busy_pct((0, 0), (50, 50)), 0.0)
        self.assertIsNone(hardware.busy_pct((5, 10), (5, 10)))

    def test_live_sample_in_range(self):
        pct = hardware._cpu_busy_pct(0.2)
        if pct is not None:  # None only where the platform gives no counters
            self.assertTrue(0.0 <= pct <= 100.0, pct)

    def test_summarize_flags_busy(self):
        base = {"gpu": None, "ram_gb": 32.0, "ollama_version": "x"}
        self.assertNotIn("CPU", hardware.summarize(base))
        self.assertIn("CPU busy 10%", hardware.summarize({**base, "cpu_busy_pct": 10.0}))
        self.assertNotIn("WARNING", hardware.summarize({**base, "cpu_busy_pct": 25.0}))
        self.assertIn("WARNING", hardware.summarize({**base, "cpu_busy_pct": 40.0}))

    def test_stored_and_migrated(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "r.db"
            old = sqlite3.connect(path)  # a database from before the column
            old.execute("CREATE TABLE hardware_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, collected_at TEXT NOT NULL,"
                        " gpu_name TEXT, vram_mb INTEGER, gpu_driver TEXT, ram_gb REAL, ollama_version TEXT)")
            old.commit()
            old.close()
            db = store.open_db(path)
            hw_id = store.save_hw(db, {"collected_at": "x", "gpu": {}, "cpu_busy_pct": 42.5})
            got = db.execute("SELECT cpu_busy_pct FROM hardware_profiles WHERE id = ?", (hw_id,)).fetchone()[0]
            db.close()
            self.assertEqual(got, 42.5)


if __name__ == "__main__":
    unittest.main()
