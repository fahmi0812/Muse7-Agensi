"""Expanded test suite for Muse7-Agency covering dead_ends.jsonl regular file, compaction, and run-gated E2E."""
from contextlib import closing
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.dead_ends import DeadEndTracker
from memory.ledger_fts5 import MemoryStore


class TestMuse7Iter2Audit(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name)
        self.home_dir = Path(__file__).resolve().parent.parent

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_1_dead_ends_is_regular_file(self):
        tracker = DeadEndTracker(self.data_dir, threshold=2)
        tracker.record_failure("test_task", "some error")

        dead_path = self.data_dir / "dead_ends.jsonl"
        self.assertTrue(dead_path.exists())
        self.assertTrue(dead_path.is_file())
        self.assertFalse(dead_path.is_dir())

    def test_2_session_compaction_uniqueness(self):
        db_path = self.data_dir / "muse7.db"
        store = MemoryStore(db_path)
        store.add_entry("test", "content 1", ttl_hours=10.0)

        store.compact_sessions(older_than_hours=0.0)
        store.add_entry("test", "content 2", ttl_hours=10.0)
        store.compact_sessions(older_than_hours=0.0)

        with closing(store._connect()) as conn:
            rows = conn.execute("SELECT session_id FROM session_summaries;").fetchall()
            session_ids = [r["session_id"] for r in rows]
            self.assertEqual(len(session_ids), 2)
            self.assertNotEqual(session_ids[0], session_ids[1])

    def test_3_run_gated_cli_e2e_scenarios(self):
        env = os.environ.copy()
        env["MUSE7_DATA_DIR"] = str(self.data_dir)
        ctl_path = self.home_dir / "cli" / "muse7_ctl.py"

        subprocess.run(["python3", str(ctl_path), "init"], env=env, capture_output=True, text=True)

        target_file = self.data_dir / "witness_target.txt"
        target_file.write_text("initial data", encoding="utf-8")
        worker_script = self.data_dir / "hello_worker.py"
        worker_script.write_text("print('HELLO_SUCCESS')\n", encoding="utf-8")

        res_succ = subprocess.run(
            [
                "python3",
                str(ctl_path),
                "run-gated",
                "--task-key",
                "t_succ",
                "--evidence-id",
                "ev_100",
                "--watch",
                str(target_file),
                "--",
                "python3",
                str(worker_script),
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_succ.returncode, 0)
        self.assertIn("HELLO_SUCCESS", res_succ.stdout)

        res_vf1 = subprocess.run(
            ["python3", str(ctl_path), "verify", "--evidence-id", "ev_100"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_vf1.returncode, 0)

        target_file.write_text("modified data", encoding="utf-8")
        res_vf2 = subprocess.run(
            ["python3", str(ctl_path), "verify", "--evidence-id", "ev_100"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_vf2.returncode, 1)

        res_fail = subprocess.run(
            [
                "python3",
                str(ctl_path),
                "run-gated",
                "--task-key",
                "t_fail",
                "--",
                "python3",
                "-c",
                "import sys; sys.exit(7)",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_fail.returncode, 7)
        dead_path = self.data_dir / "dead_ends.jsonl"
        self.assertTrue(dead_path.is_file())

        res_denied = subprocess.run(
            [
                "python3",
                str(ctl_path),
                "run-gated",
                "--task-key",
                "t_denied",
                "--",
                "swapoff",
                "-a",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_denied.returncode, 5)


if __name__ == "__main__":
    unittest.main()
