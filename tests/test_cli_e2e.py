"""End-to-End Tests for Muse7-Agency Unified CLI and Hooks."""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path


class TestCliAndHooksE2E(unittest.TestCase):
    def setUp(self) -> None:
        self.muse7_root = Path(__file__).resolve().parent.parent
        self.ctl_path = self.muse7_root / "cli" / "muse7_ctl.py"
        self.hook_path = self.muse7_root / "hooks" / "mem_pressure_guard.sh"
        self.smoke_data_dir = self.muse7_root / "tests" / "smoke_data"
        self.env = os.environ.copy()
        self.env["MUSE7_DATA_DIR"] = str(self.smoke_data_dir)

    def tearDown(self) -> None:
        if self.smoke_data_dir.exists():
            shutil.rmtree(self.smoke_data_dir)

    def test_cli_init_and_status(self) -> None:
        res_init = subprocess.run(
            ["python3", str(self.ctl_path), "init"], env=self.env, capture_output=True, text=True
        )
        self.assertEqual(res_init.returncode, 0)

        res_st = subprocess.run(
            ["python3", str(self.ctl_path), "status", "--json"], env=self.env, capture_output=True, text=True
        )
        data = json.loads(res_st.stdout)
        expected_rc = {"ABORT_PRESSURE": 3, "THROTTLE_WAIT": 2, "SERIAL_ONLY": 0}.get(data["action"], 0)
        self.assertEqual(res_st.returncode, expected_rc)
        self.assertIn("self_rss_mib", data)
        self.assertLess(data["self_rss_mib"], 40.0)

    def test_cli_route(self) -> None:
        res_cat = subprocess.run(
            ["python3", str(self.ctl_path), "route", "tdd test unit", "--top", "5", "--json"],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_cat.returncode, 0)
        cat_data = json.loads(res_cat.stdout)
        self.assertGreater(len(cat_data), 0)
        self.assertEqual(cat_data[0]["domain"], "software_engineering")

        res_env = subprocess.run(
            ["python3", str(self.ctl_path), "route", "tdd test unit", "--top", "3", "--json", "--envelope"],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_env.returncode, 0)
        env_data = json.loads(res_env.stdout)
        self.assertTrue(env_data["ok"])
        self.assertIn("results", env_data["details"])

        if (self.muse7_root / "custom-skills" / "artifact-blueprint-diagnostics" / "SKILL.md").is_file():
            res_rt = subprocess.run(
                [
                    "python3",
                    str(self.ctl_path),
                    "route",
                    "artifact blueprint diagnostics binary APK",
                    "--top",
                    "5",
                    "--json",
                ],
                env=self.env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_rt.returncode, 0)
            data = json.loads(res_rt.stdout)
            self.assertGreater(len(data), 0)
            self.assertEqual(data[0]["domain"], "artifact_diagnostics")

    def test_cli_studio_planning_and_media_qa_fail_closed(self) -> None:
        res_presets = subprocess.run(
            ["python3", str(self.ctl_path), "studio", "presets", "--kind", "style", "--json"],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_presets.returncode, 0)
        p_data = json.loads(res_presets.stdout)
        self.assertTrue(p_data["ok"])
        self.assertGreaterEqual(p_data["details"]["count"], 10)

        res_hooks = subprocess.run(
            ["python3", str(self.ctl_path), "studio", "hooks", "--lang", "id", "--topic", "linux swap", "--json"],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_hooks.returncode, 0)
        h_data = json.loads(res_hooks.stdout)
        self.assertTrue(h_data["ok"])
        self.assertGreater(h_data["details"]["count"], 0)

        res_brief = subprocess.run(
            [
                "python3",
                str(self.ctl_path),
                "studio",
                "brief",
                "--prompt",
                "Cara kerja virtio balloon di Linux",
                "--id",
                "cli-smoke-ep",
                "--mode",
                "programmatic",
                "--duration",
                "12",
                "--json",
            ],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_brief.returncode, 0, msg=res_brief.stderr)
        b_data = json.loads(res_brief.stdout)
        self.assertTrue(b_data["ok"])
        self.assertEqual(b_data["status"], "BRIEF_LINTED")

        res_list = subprocess.run(
            ["python3", str(self.ctl_path), "studio", "list", "--json"],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_list.returncode, 0)
        l_data = json.loads(res_list.stdout)
        self.assertTrue(any(ep["episode_id"] == "cli-smoke-ep" for ep in l_data["details"]["episodes"]))

        res_mqa = subprocess.run(
            ["python3", str(self.ctl_path), "media-qa", str(self.smoke_data_dir / "missing.mp4"), "--json"],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_mqa.returncode, 1)
        self.assertEqual(json.loads(res_mqa.stdout)["status"], "FAIL")

    def test_mem_pressure_guard_hook(self) -> None:
        res_hook = subprocess.run(["bash", str(self.hook_path)], env=self.env, capture_output=True, text=True)
        self.assertIn(res_hook.returncode, [0, 2])

    def test_config_budget_size(self) -> None:
        agents = (self.muse7_root / "AGENTS.md").read_bytes()
        identity = (self.muse7_root / "IDENTITY.md").read_bytes()
        autonomy = (self.muse7_root / "autonomy.yaml").read_bytes()
        total_size = len(agents) + len(identity) + len(autonomy)
        self.assertLess(total_size, 4096)


if __name__ == "__main__":
    unittest.main()
