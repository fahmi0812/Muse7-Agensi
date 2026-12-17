"""Comprehensive audit test suite for Muse7-Agency core runtime."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.config import load_config
from core.resource_governor import ResourceGovernor
from core.resource_reaper import ResourceReaper
from core.taint_guard import TaintGuard
from memory.ledger_fts5 import MemoryStore
from registry.capability_registry import CapabilityRegistry
from registry.skill_router import SkillRouter


class TestMuse7FullAudit(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name)
        self.home_dir = Path(__file__).resolve().parent.parent

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_1_config_yaml_parsing(self):
        cfg = load_config(self.home_dir)
        self.assertIsInstance(cfg.autonomy.get("denied_commands"), list)
        self.assertGreater(len(cfg.autonomy["denied_commands"]), 0)
        self.assertIsInstance(cfg.autonomy.get("protected_paths"), list)
        self.assertGreater(len(cfg.autonomy["protected_paths"]), 0)
        self.assertIsInstance(cfg.autonomy.get("blocked_capabilities"), list)
        self.assertIn("media.generate_video", cfg.autonomy["blocked_capabilities"])

    def test_2_resource_governor_defaults(self):
        gov = ResourceGovernor()
        gov.parse_meminfo = lambda: {
            "MemAvailable": 448.0,
            "MemTotal": 8192.0,
            "Balloon": 6140.0,
            "SwapTotal": 2048.0,
            "SwapFree": 1024.0,
        }
        gov.parse_psi_memory = lambda: 0.0
        dec = gov.evaluate()
        self.assertEqual(dec.action, "SERIAL_ONLY")

        gov.parse_psi_memory = lambda: 56.56
        dec2 = gov.evaluate()
        self.assertEqual(dec2.action, "ABORT_PRESSURE")

    def test_3_memory_store_features(self):
        db_path = self.data_dir / "muse7.db"
        store = MemoryStore(db_path)

        store.add_entry("knowledge", "C++ systems architecture and optimization techniques", ttl_hours=10.0)
        store.add_entry("knowledge", "Android APK blueprint analysis and disassembling", ttl_hours=10.0)

        res = store.search("C++ / APK-parser: non-root")
        self.assertGreater(len(res), 0)

        pruned = store.prune_expired()
        self.assertEqual(pruned, 0)

        _, total = store.compact_sessions(older_than_hours=0.0)
        self.assertEqual(total, 2)
        stats = store.get_stats()
        self.assertEqual(stats["compacted"], 2)

    def test_4_capability_registry(self):
        db_path = self.data_dir / "muse7.db"
        reg = CapabilityRegistry(db_path)
        statuses = reg.probe_all(
            self.home_dir / "custom-skills",
            self.home_dir / "connectors",
            blocked_names=["media.generate_video"],
        )
        self.assertEqual(statuses.get("media.generate_video"), "BLOCKED_REGION")
        self.assertIn("binary:python3", statuses)

    def test_5_resource_reaper_state(self):
        reaper = ResourceReaper(self.data_dir)
        _, _, swap_delta, cum_swap = reaper.reap()
        self.assertIsInstance(swap_delta, float)
        self.assertIsInstance(cum_swap, float)

    def test_6_taint_guard_case_insensitive_and_bwrap(self):
        tg = TaintGuard(denied_commands=["swapoff"], protected_paths=[".env"])
        ok, _ = tg.evaluate_command("SWAPOFF -a")
        self.assertFalse(ok)

        ok2, _ = tg.evaluate_command("cat .env")
        self.assertFalse(ok2)

        with mock.patch("shutil.which", return_value="/usr/bin/bwrap"):
            bwrap_cmd = tg.wrap_with_bwrap(["ls"], self.home_dir, self.data_dir)
        self.assertIn("bwrap", bwrap_cmd)
        self.assertIn("--", bwrap_cmd)

    def test_7_skill_router_fts5_robust(self):
        db_path = self.data_dir / "muse7.db"
        syn_path = self.home_dir / "registry" / "synonyms_id_en.json"
        router = SkillRouter(db_path, syn_path)

        results = router.route("apk parser non root", top_k=3)
        self.assertGreater(len(results), 0)

    def test_8_cli_e2e_comprehensive(self):
        env = os.environ.copy()
        env["MUSE7_DATA_DIR"] = str(self.data_dir)
        ctl_path = self.home_dir / "cli" / "muse7_ctl.py"

        res = subprocess.run(["python3", str(ctl_path), "init"], env=env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0)

        res_st = subprocess.run(
            ["python3", str(ctl_path), "status", "--json"], env=env, capture_output=True, text=True
        )
        data = json.loads(res_st.stdout)
        expected_rc = {"ABORT_PRESSURE": 3, "THROTTLE_WAIT": 2, "SERIAL_ONLY": 0}.get(data["action"], 0)
        self.assertEqual(res_st.returncode, expected_rc)
        self.assertIn("capabilities", data)
        self.assertIn("memory_stats", data)
        self.assertEqual(data["capabilities"].get("media.generate_video"), "BLOCKED_REGION")

        res_rp = subprocess.run(
            ["python3", str(ctl_path), "reap", "--prune-memory", "--compact-sessions"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_rp.returncode, 0)

        hook_path = self.home_dir / "hooks" / "mem_pressure_guard.sh"
        res_hook = subprocess.run(["bash", str(hook_path)], env=env, capture_output=True, text=True)
        self.assertIn(res_hook.returncode, [0, 2])


if __name__ == "__main__":
    unittest.main()
