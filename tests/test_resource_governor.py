"""Tests for Resource Governor."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.resource_governor import GovDecision, ResourceGovernor


class TestResourceGovernor(unittest.TestCase):
    def test_governor_evaluation(self):
        gov = ResourceGovernor()
        decision = gov.evaluate()
        self.assertIsInstance(decision, GovDecision)
        self.assertIn(
            decision.action,
            ["ALLOW_PARALLEL", "SERIAL_ONLY", "THROTTLE_WAIT", "ABORT_PRESSURE"],
        )
        self.assertGreaterEqual(decision.self_rss_mib, 0.0)

    def test_custom_limits_mock(self):
        gov = ResourceGovernor(
            {
                "mem_abort_mib": 10,
                "mem_throttle_mib": 20,
                "mem_serial_mib": 50,
                "balloon_caution_mib": 4000,
                "psi_some_abort": 90.0,
                "psi_some_throttle": 80.0,
                "psi_some_serial": 70.0,
                "swap_abort_pct": 99.0,
                "max_parallel_workers": 3,
            }
        )
        gov.parse_meminfo = lambda: {
            "MemAvailable": 448.0,
            "MemTotal": 8192.0,
            "Balloon": 6140.0,
            "SwapTotal": 2048.0,
            "SwapFree": 1024.0,
        }
        gov.parse_psi_memory = lambda: 56.56

        decision = gov.evaluate()
        self.assertEqual(decision.action, "SERIAL_ONLY")
        self.assertEqual(decision.concurrency, 1)

    def test_process_group_rss_and_render_profile(self):
        gov = ResourceGovernor()
        pgid = os.getpgrp()
        rss = gov.get_process_group_rss_mib(pgid)
        self.assertGreater(rss, 0.0)
        self.assertEqual(gov.get_process_group_rss_mib(99999999), 0.0)

        gov.parse_meminfo = lambda: {
            "MemAvailable": 410.0,
            "MemTotal": 8192.0,
            "Balloon": 6140.0,
            "SwapTotal": 2048.0,
            "SwapFree": 1024.0,
        }
        gov.parse_psi_memory = lambda: 0.0
        w, h, threads, stepped = gov.select_render_profile("9:16", mem_render_720p_mib=430.0)
        self.assertEqual((w, h, threads, stepped), (720, 1280, 1, True))

        gov.parse_meminfo = lambda: {
            "MemAvailable": 900.0,
            "MemTotal": 8192.0,
            "Balloon": 0.0,
            "SwapTotal": 2048.0,
            "SwapFree": 2048.0,
        }
        w2, h2, threads2, stepped2 = gov.select_render_profile("16:9", mem_render_720p_mib=430.0)
        self.assertEqual((w2, h2, threads2, stepped2), (1920, 1080, 2, False))

        w3, h3, threads3, stepped3 = gov.select_render_profile("16:9", force_720p=True)
        self.assertEqual((w3, h3, threads3, stepped3), (1280, 720, 1, True))

    def test_self_rss_prefers_proc_vmrss_over_inherited_ru_maxrss(self):
        if not os.path.exists(f"/proc/{os.getpid()}/status"):
            return
        from unittest.mock import MagicMock, patch

        gov = ResourceGovernor()
        fake_usage = MagicMock()
        fake_usage.ru_maxrss = 512 * 1024  # 512 MiB inherited peak RSS
        with patch("core.resource_governor.resource.getrusage", return_value=fake_usage):
            rss = gov.get_self_rss_mib()
        self.assertGreater(rss, 0.0)
        self.assertLess(rss, 256.0)


if __name__ == "__main__":
    unittest.main()
