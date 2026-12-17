"""Tests for FactGate and DeadEndTracker."""
from contextlib import closing
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.db import connect_db
from core.dead_ends import DeadEndTracker
from core.factgate import (
    FactGate,
    classify_command,
    detect_command_forgery,
    is_trivial_command,
)


class TestFactGateAndDeadEnds(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name)
        self.db_path = self.data_dir / "muse7.db"
        self.factgate = FactGate(self.db_path)
        self.dead_ends = DeadEndTracker(self.data_dir, threshold=2)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_factgate_witness(self):
        test_file = self.data_dir / "sample.txt"
        test_file.write_text("initial content", encoding="utf-8")

        res = self.factgate.record_evidence(
            evidence_id="ev_001",
            task_name="test_task",
            status="ATTESTED",
            stdout="success output",
            watched_paths=[test_file],
        )
        self.assertEqual(res["status"], "ATTESTED")

        status, _ = self.factgate.verify_witness("ev_001")
        self.assertEqual(status, "ATTESTED")

        test_file.write_text("modified content", encoding="utf-8")
        status, _ = self.factgate.verify_witness("ev_001")
        self.assertEqual(status, "STALE")

    def test_dead_ends_pivot(self):
        task = "failing_task"
        should_piv, _ = self.dead_ends.should_pivot(task)
        self.assertFalse(should_piv)

        self.dead_ends.record_failure(task, "error 1")
        self.dead_ends.record_failure(task, "error 2")

        should_piv, msg = self.dead_ends.should_pivot(task)
        self.assertTrue(should_piv)
        self.assertIn("Failure threshold reached", msg)

    def test_detect_command_forgery(self):
        rejected = [
            ["sh", "-c", "pytest || true"],
            ["sh", "-c", "pytest; :"],
            ["bash", "-c", "pytest; exit 0"],
            ["sh", "-c", "pytest || echo ok"],
            ["sh", "-c", "! pytest"],
            ["sh", "-c", "pytest & wait"],
            ["sh", "-c", "pytest | tail -n 5"],
            ["sh", "-c", "pytest || (true)"],
            ["sh", "-c", "(pytest || true)"],
            ["sh", "-c", "pytest; (exit 0)"],
            ["sh", "-c", "exit $((0))"],
            ["sh", "-c", "pytest; exit $(( 0 ))"],
            ["sh", "-c", "bash -c 'pytest || true'"],
            ["sh", "-c", "exec bash -c 'pytest; exit 0'"],
        ]
        for cmd in rejected:
            msg = detect_command_forgery(cmd)
            self.assertIsNotNone(msg, f"Expected forgery rejection for {cmd}")

        allowed = [
            ["bash", "-c", "set -euo pipefail; pytest | tail -n 5"],
            ["pytest", "-k", "grep or echo"],
            ["sh", "-c", "bash -c 'set -o pipefail; pytest | tail -n 5'"],
        ]
        for cmd in allowed:
            self.assertIsNone(detect_command_forgery(cmd), f"Expected allow for {cmd}")

    def test_is_trivial_command_and_classify_command(self):
        test_cmds = [
            ["python3", "-W", "error::ResourceWarning", "-m", "unittest", "discover", "-s", "tests", "-v"],
            ["python3", "-Werror::ResourceWarning", "-m", "unittest"],
            ["python3", "-Wignore::DeprecationWarning", "-m", "unittest"],
            ["python3", "-Wonce", "-m", "unittest"],
            ["python3", "-Xtracemalloc", "-m", "unittest"],
            ["python3", "--check-hash-based-pycs=never", "-m", "unittest"],
            ["sh", "-c", "sh -c 'pytest'"],
        ]
        for unit_cmd in test_cmds:
            self.assertEqual(classify_command(unit_cmd), "test", f"Expected 'test' for {unit_cmd}")
            triv_unit, _ = is_trivial_command(unit_cmd)
            self.assertFalse(triv_unit, f"Expected non-trivial for {unit_cmd}")

        for cmd in [
            ["python3", "-c", "import sys; sys.exit(0)"],
            ["rg", "needle"],
            ["grep", "needle", "file.py"],
            ["echo", "ok"],
            ["sh", "-c", "sh -c 'echo ok'"],
            ["sh", "-c", "exec echo ok"],
            ["env", "-Secho ok"],
            ["node", "--eval=process.exit(0)"],
            ["perl", "-e", "exit 0"],
            ["ruby", "-e", "exit 0"],
            ["php", "-r", "exit(0);"],
            ["bun", "-e", "process.exit(0)"],
            ["deno", "eval", "Deno.exit(0)"],
        ]:
            triv, msg = is_trivial_command(cmd)
            self.assertTrue(triv, f"Expected trivial rejection for {cmd}")
            self.assertTrue(bool(msg))

        for cmd in [
            ["perl", "-MTest::More", "test.pl"],
            ["ruby", "-rset", "test.rb"],
            ["php", "-derror_reporting=0", "test.php"],
            ["deno", "test"],
        ]:
            triv, _ = is_trivial_command(cmd)
            self.assertFalse(triv, f"Expected non-trivial for {cmd}")

        self.assertEqual(classify_command(["python3", "verify_script.py"]), "other")
        self.assertEqual(classify_command(["muse7agency", "studio", "verify-media", "out.mp4"]), "media_verify")

    def test_high_watermark_anti_laundering(self):
        watched = self.data_dir / "target.py"
        watched.write_text("x = 1\n", encoding="utf-8")

        res1 = self.factgate.record_evidence("ev_hw", "t_test", "FAILED", "fail", [watched], command_kind="test")
        self.assertEqual(res1["command_kind"], "test")

        res2 = self.factgate.record_evidence("ev_hw", "t_other", "FAILED", "fail2", [watched], command_kind="other")
        self.assertEqual(res2["command_kind"], "test")
        ok_other, _ = self.factgate.can_attest("ev_hw", "other")
        self.assertFalse(ok_other)

        with self.assertRaises(ValueError):
            self.factgate.record_evidence("ev_hw", "t_other", "ATTESTED", "ok", [watched], command_kind="other")
        status_after, _ = self.factgate.verify_witness("ev_hw")
        self.assertEqual(status_after, "FAILED")

        res3 = self.factgate.record_evidence("ev_hw", "t_test2", "ATTESTED", "ok", [watched], command_kind="test")
        self.assertEqual(res3["status"], "ATTESTED")
        self.assertEqual(res3["command_kind"], "test")
        status_final, _ = self.factgate.verify_witness("ev_hw")
        self.assertEqual(status_final, "ATTESTED")

    def test_legacy_db_migration_adds_command_kind(self):
        legacy_db = self.data_dir / "legacy.db"
        with closing(sqlite3.connect(str(legacy_db))) as conn:
            conn.execute(
                """
                CREATE TABLE evidence_ledger (
                    evidence_id TEXT PRIMARY KEY,
                    task_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stdout_sha256 TEXT NOT NULL,
                    watched_files_json TEXT NOT NULL,
                    timestamp REAL NOT NULL
                );
            """
            )
            conn.execute(
                "INSERT INTO evidence_ledger (evidence_id, task_name, status, stdout_sha256, watched_files_json, timestamp) "
                "VALUES ('ev_old', 'old_task', 'ATTESTED', 'abc', '{}', 1.0);"
            )
            conn.commit()

        migrated_fg = FactGate(legacy_db)
        with closing(connect_db(legacy_db)) as conn:
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(evidence_ledger);").fetchall()}
            self.assertIn("command_kind", cols)
            row = conn.execute("SELECT command_kind FROM evidence_ledger WHERE evidence_id = 'ev_old';").fetchone()
            self.assertEqual(row["command_kind"], "other")

        status, _ = migrated_fg.verify_witness("ev_old")
        self.assertEqual(status, "ATTESTED")
        ok_att, _ = migrated_fg.can_attest("ev_old", "other")
        self.assertTrue(ok_att)

    def test_cli_run_gated_rejects_pre_exec_and_verify_global_fails_on_failed(self):
        repo_root = Path(__file__).resolve().parent.parent
        ctl_path = repo_root / "cli" / "muse7_ctl.py"
        cli_data = self.data_dir / "cli_data"
        cli_data.mkdir()
        env = os.environ.copy()
        env["MUSE7_DATA_DIR"] = str(cli_data)

        res_init = subprocess.run(["python3", str(ctl_path), "init"], env=env, capture_output=True, text=True)
        self.assertEqual(res_init.returncode, 0)

        marker = self.data_dir / "must_not_exist.txt"
        worker_py = self.data_dir / "worker.py"
        worker_py.write_text(
            f"from pathlib import Path\nPath({repr(str(marker))}).write_text('RAN', encoding='utf-8')\n",
            encoding="utf-8",
        )

        res_forgery = subprocess.run(
            [
                "python3",
                str(ctl_path),
                "run-gated",
                "--task-key",
                "t_forgery",
                "--evidence-id",
                "ev_forgery",
                "--",
                "sh",
                "-c",
                f"python3 {worker_py} || true",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_forgery.returncode, 5)
        self.assertFalse(marker.exists())

        res_trivial = subprocess.run(
            [
                "python3",
                str(ctl_path),
                "run-gated",
                "--task-key",
                "t_triv",
                "--evidence-id",
                "ev_triv",
                "--",
                "python3",
                "-c",
                f"open({repr(str(marker))}, 'w').write('RAN')",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_trivial.returncode, 5)
        self.assertFalse(marker.exists())

        failing_test = self.data_dir / "test_sample_fail.py"
        failing_test.write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_f(self):\n        self.fail('boom')\n",
            encoding="utf-8",
        )
        res_test_fail = subprocess.run(
            [
                "python3",
                str(ctl_path),
                "run-gated",
                "--task-key",
                "t_unit",
                "--evidence-id",
                "ev_unit",
                "--watch",
                str(failing_test),
                "--",
                "python3",
                "-m",
                "unittest",
                str(failing_test),
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(res_test_fail.returncode, 0)

        res_verify_fail = subprocess.run(["python3", str(ctl_path), "verify"], env=env, capture_output=True, text=True)
        self.assertEqual(res_verify_fail.returncode, 1)
        vf_rows = json.loads(res_verify_fail.stdout)
        self.assertIn(["ev_unit", "FAILED"], vf_rows)

        res_launder = subprocess.run(
            [
                "python3",
                str(ctl_path),
                "run-gated",
                "--task-key",
                "t_launder",
                "--evidence-id",
                "ev_unit",
                "--",
                "python3",
                str(worker_py),
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_launder.returncode, 5)
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
