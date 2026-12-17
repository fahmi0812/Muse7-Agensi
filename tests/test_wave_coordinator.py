"""Tests for Wave Coordinator and run-gated CLI pressure exit-code mapping."""
import argparse
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.resource_governor import ResourceGovernor
from core.resource_reaper import ResourceReaper
from core.taint_guard import TaintGuard
from core.wave_coordinator import WaveCoordinator, WaveResult


class TestWaveCoordinator(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name)
        self.gov = ResourceGovernor()
        self.reaper = ResourceReaper(self.data_dir)
        self.tg = TaintGuard()
        self.coord = WaveCoordinator(self.data_dir, self.gov, self.reaper, self.tg)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_run_worker_success(self):
        res = self.coord.run_worker(["python3", "-c", "print('hello wave')"])
        self.assertIsInstance(res, WaveResult)
        self.assertEqual(res.exit_code, 0)
        self.assertIn("hello wave", res.stdout)

    def test_run_worker_timeout(self):
        res = self.coord.run_worker(["sleep", "5"], timeout_sec=0.2)
        self.assertEqual(res.exit_code, -999)

    def test_cmd_run_gated_passes_cwd_workspace_dir_and_maps_abort_pressure(self):
        from cli.muse7_ctl import cmd_run_gated

        fake_data_dir = Path(self.tmp_dir.name) / "isolated_home" / ".muse7"
        fake_data_dir.mkdir(parents=True, exist_ok=True)
        args = argparse.Namespace(
            task_key="test_cwd_workspace",
            evidence_id=None,
            timeout=5.0,
            bwrap=True,
            watch=None,
            cmd_args=["python3", "-c", "print('ok')"],
        )
        fake_coord = MagicMock()
        fake_coord.run_wave.return_value = [
            WaveResult(command=args.cmd_args, exit_code=0, stdout="", stderr="", duration_ms=1.0)
        ]

        with patch.dict(os.environ, {"MUSE7_DATA_DIR": str(fake_data_dir)}):
            with patch("core.wave_coordinator.WaveCoordinator", return_value=fake_coord) as mock_coord_cls:
                with self.assertRaises(SystemExit) as cm:
                    cmd_run_gated(args)

        self.assertEqual(cm.exception.code, 0)
        mock_coord_cls.assert_called_once()
        ws_passed = mock_coord_cls.call_args.kwargs.get("workspace_dir")
        self.assertEqual(ws_passed, Path.cwd())
        self.assertNotEqual(ws_passed, fake_data_dir.parent)

        # Verify WaveResult.exit_code == -3 maps to POSIX exit code 3
        fake_coord.run_wave.return_value = [
            WaveResult(command=args.cmd_args, exit_code=-3, stdout="", stderr="pressure abort", duration_ms=1.0)
        ]
        with patch.dict(os.environ, {"MUSE7_DATA_DIR": str(fake_data_dir)}):
            with patch("core.wave_coordinator.WaveCoordinator", return_value=fake_coord):
                with self.assertRaises(SystemExit) as cm_abort:
                    cmd_run_gated(args)
        self.assertEqual(cm_abort.exception.code, 3)


if __name__ == "__main__":
    unittest.main()
