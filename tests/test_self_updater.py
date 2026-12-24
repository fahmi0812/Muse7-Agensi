"""Tests for Muse7-Agency Self-Updater Module (`test_self_updater.py`)."""
import json
import os
import subprocess
import sys
import tempfile
import typing
import unittest
from pathlib import Path

script_dir = Path(__file__).resolve().parent
muse7_root = script_dir.parent
if str(muse7_root) not in sys.path:
    sys.path.insert(0, str(muse7_root))

from tools.self_updater import (
    build_adaptation_packet,
    install_command_shim,
    rollback_update,
    run_self_update,
)


class TestSelfUpdater(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp_dir.name) / "home"
        self.home.mkdir(parents=True, exist_ok=True)
        self.data_dir = self.home / ".muse7"
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.bare_dir = Path(self.tmp_dir.name) / "bare_origin.git"
        self.bare_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "--bare", "-b", "main", str(self.bare_dir)], check=True, capture_output=True)

        self.repo_dir = Path(self.tmp_dir.name) / "repo"
        self.repo_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-b", "main", str(self.repo_dir)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo_dir), "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo_dir), "config", "user.email", "test@muse7.local"], check=True, capture_output=True)

        (self.repo_dir / "cli").mkdir(parents=True, exist_ok=True)
        (self.repo_dir / "scripts").mkdir(parents=True, exist_ok=True)
        (self.repo_dir / "hooks").mkdir(parents=True, exist_ok=True)
        (self.repo_dir / "tests").mkdir(parents=True, exist_ok=True)

        ctl_code = """#!/usr/bin/env python3
import sys, json
if len(sys.argv) > 1 and sys.argv[1] == "doctor":
    if "--json" in sys.argv:
        print(json.dumps({"overall_status": "HEALTHY", "checks": {"core": {"status": "HEALTHY"}}}))
    sys.exit(0)
if len(sys.argv) > 1 and sys.argv[1] == "update":
    print(json.dumps({"status": "OK", "exit_code": 0}))
    sys.exit(0)
if len(sys.argv) > 1 and sys.argv[1] == "init":
    print("Initialized")
    sys.exit(0)
print("Stub ctl")
sys.exit(0)
"""
        (self.repo_dir / "cli" / "muse7_ctl.py").write_text(ctl_code, encoding="utf-8")
        (self.repo_dir / "cli" / "__init__.py").write_text("# init", encoding="utf-8")

        (self.repo_dir / "scripts" / "muse7update").write_text(
            "#!/usr/bin/env bash\necho 'muse7update stub'\n", encoding="utf-8"
        )
        (self.repo_dir / "hooks" / "mem_pressure_guard.sh").write_text(
            "#!/usr/bin/env bash\nexit 0\n", encoding="utf-8"
        )
        (self.repo_dir / "tests" / "test_smoke.py").write_text(
            "import unittest\nclass TestSmoke(unittest.TestCase):\n    def test_smoke(self):\n        self.assertTrue(True)\n",
            encoding="utf-8",
        )

        subprocess.run(["git", "-C", str(self.repo_dir), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo_dir), "commit", "-m", "Initial commit"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo_dir), "remote", "add", "origin", str(self.bare_dir)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo_dir), "push", "-u", "origin", "main"], check=True, capture_output=True)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_check_up_to_date_and_update_available(self):
        res = run_self_update(
            muse7_home=self.repo_dir,
            data_dir=self.data_dir,
            home_dir=self.home,
            check_only=True,
            install_shim=False,
        )
        self.assertEqual(res["status"], "UP_TO_DATE")
        self.assertEqual(res["exit_code"], 0)

        repo2 = Path(self.tmp_dir.name) / "repo2"
        subprocess.run(["git", "clone", str(self.bare_dir), str(repo2)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.email", "test@muse7.local"], check=True, capture_output=True)

        (repo2 / "new_file.txt").write_text("update content", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo2), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "commit", "-m", "Remote update"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "push", "origin", "main"], check=True, capture_output=True)

        res_avail = run_self_update(
            muse7_home=self.repo_dir,
            data_dir=self.data_dir,
            home_dir=self.home,
            check_only=True,
            install_shim=False,
        )
        self.assertEqual(res_avail["status"], "UPDATE_AVAILABLE")

    def test_dry_run_no_mutations(self):
        repo2 = Path(self.tmp_dir.name) / "repo2_dry"
        subprocess.run(["git", "clone", str(self.bare_dir), str(repo2)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.email", "test@muse7.local"], check=True, capture_output=True)
        (repo2 / "feature.txt").write_text("feature", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo2), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "commit", "-m", "New feature"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "push", "origin", "main"], check=True, capture_output=True)

        res = run_self_update(
            muse7_home=self.repo_dir,
            data_dir=self.data_dir,
            home_dir=self.home,
            dry_run=True,
            install_shim=False,
        )
        self.assertEqual(res["status"], "DRY_RUN")
        self.assertFalse((self.repo_dir / "feature.txt").exists())

    def test_fast_forward_update_wires_home_shim_and_chmod(self):
        repo2 = Path(self.tmp_dir.name) / "repo2_ff"
        subprocess.run(["git", "clone", str(self.bare_dir), str(repo2)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.email", "test@muse7.local"], check=True, capture_output=True)
        (repo2 / "tool.txt").write_text("tool", encoding="utf-8")
        (repo2 / "custom-skills" / "demo-skill").mkdir(parents=True)
        (repo2 / "custom-skills" / "demo-skill" / "SKILL.md").write_text("# Demo Skill\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo2), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "commit", "-m", "FF commit"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "push", "origin", "main"], check=True, capture_output=True)

        os.environ["MUSE7_NO_GLOBAL_SHIM"] = "1"
        res = run_self_update(
            muse7_home=self.repo_dir,
            data_dir=self.data_dir,
            home_dir=self.home,
            install_shim=True,
        )
        self.assertEqual(res["status"], "OK")
        self.assertTrue((self.repo_dir / "tool.txt").exists())

        init_py = self.repo_dir / "cli" / "__init__.py"
        self.assertFalse(bool(init_py.stat().st_mode & 0o111))

        local_shim = self.home / ".local" / "bin" / "muse7update"
        self.assertTrue(local_shim.exists())

        ws_skill = self.home / "workspace" / "custom-skills" / "demo-skill" / "SKILL.md"
        self.assertTrue(ws_skill.is_file())

    def test_dirty_tree_auto_stash_and_pop_success(self):
        repo2 = Path(self.tmp_dir.name) / "repo2_stash"
        subprocess.run(["git", "clone", str(self.bare_dir), str(repo2)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.email", "test@muse7.local"], check=True, capture_output=True)
        (repo2 / "stash_update.txt").write_text("stash update", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo2), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "commit", "-m", "Remote change"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "push", "origin", "main"], check=True, capture_output=True)

        (self.repo_dir / "cli" / "muse7_ctl.py").write_text("# modified locally", encoding="utf-8")

        res = run_self_update(
            muse7_home=self.repo_dir,
            data_dir=self.data_dir,
            home_dir=self.home,
            install_shim=False,
        )
        self.assertEqual(res["status"], "OK")
        self.assertTrue((self.repo_dir / "stash_update.txt").exists())

    def test_dirty_tree_stash_conflict_needs_adaptation(self):
        ctl_path = self.repo_dir / "cli" / "muse7_ctl.py"
        ctl_path.write_text("# Conflicting local modification", encoding="utf-8")

        repo2 = Path(self.tmp_dir.name) / "repo2_conflict"
        subprocess.run(["git", "clone", str(self.bare_dir), str(repo2)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.email", "test@muse7.local"], check=True, capture_output=True)

        (repo2 / "cli" / "muse7_ctl.py").write_text("# Remote modification", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo2), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "commit", "-m", "Upstream conflict"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "push", "origin", "main"], check=True, capture_output=True)

        res = run_self_update(
            muse7_home=self.repo_dir,
            data_dir=self.data_dir,
            home_dir=self.home,
            install_shim=False,
        )
        self.assertEqual(res["status"], "NEEDS_ADAPTATION")
        self.assertIn("adaptation_packet", res)

    def test_failing_post_update_test_needs_adaptation_and_anti_spin(self):
        repo2 = Path(self.tmp_dir.name) / "repo2_fail"
        subprocess.run(["git", "clone", str(self.bare_dir), str(repo2)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.email", "test@muse7.local"], check=True, capture_output=True)

        bad_test = """import unittest
class TestBad(unittest.TestCase):
    def test_fail(self):
        self.fail("Intentional test failure with secret token SECRET_KEY_XYZ999")
"""
        (repo2 / "tests" / "test_bad.py").write_text(bad_test, encoding="utf-8")
        subprocess.run(["git", "-C", str(repo2), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "commit", "-m", "Failing test update"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "push", "origin", "main"], check=True, capture_output=True)

        res = run_self_update(
            muse7_home=self.repo_dir,
            data_dir=self.data_dir,
            home_dir=self.home,
            install_shim=False,
        )
        self.assertEqual(res["status"], "NEEDS_ADAPTATION")

        target_key_commit = "dummy_commit_xyz"
        packet = {}
        for _ in range(3):
            packet = build_adaptation_packet(
                self.repo_dir,
                self.data_dir,
                "post_update_checks",
                "Intentional test failure with api_key sk-proj-abcdefghijklmnopqrstuvwxyz0123456789",
                target_commit=target_key_commit,
            )

        self.assertTrue(packet["pivot_to_rollback"])
        self.assertNotIn("sk-proj-abcdefghijklmnopqrstuvwxyz0123456789", packet["error_summary"])

    def test_rollback_restores_prev_commit_and_preserves_untracked(self):
        res_rev = subprocess.run(
            ["git", "-C", str(self.repo_dir), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        )
        head1 = res_rev.stdout.strip()

        repo2 = Path(self.tmp_dir.name) / "repo2_rb"
        subprocess.run(["git", "clone", str(self.bare_dir), str(repo2)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.email", "test@muse7.local"], check=True, capture_output=True)
        (repo2 / "rollback_test.txt").write_text("rb", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo2), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "commit", "-m", "Commit to rollback"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "push", "origin", "main"], check=True, capture_output=True)

        run_self_update(muse7_home=self.repo_dir, data_dir=self.data_dir, home_dir=self.home, install_shim=False)
        self.assertTrue((self.repo_dir / "rollback_test.txt").exists())

        rb_res = rollback_update(muse7_home=self.repo_dir, data_dir=self.data_dir, home_dir=self.home, install_shim=False)
        self.assertEqual(rb_res["status"], "ROLLED_BACK")

        res_rev2 = subprocess.run(
            ["git", "-C", str(self.repo_dir), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        )
        head_after = res_rev2.stdout.strip()
        self.assertEqual(head_after, head1)

    def test_shim_bash_wrapper_and_cli_e2e(self):
        os.environ["MUSE7_NO_GLOBAL_SHIM"] = "1"
        shim_res = install_command_shim(self.repo_dir, home_dir=self.home, install_global=False)
        self.assertEqual(shim_res["status"], "OK")
        local_shim = Path(shim_res["local_shim"])
        self.assertTrue(local_shim.exists())

        local_shim.unlink(missing_ok=True)
        self.assertFalse(local_shim.exists())
        run_self_update(
            muse7_home=self.repo_dir,
            data_dir=self.data_dir,
            home_dir=self.home,
            check_only=False,
            install_shim=False,
            no_wire=False,
        )
        self.assertFalse(local_shim.exists())

        cli_py = self.repo_dir / "cli" / "muse7_ctl.py"
        env = dict(os.environ)
        env["MUSE7_HOME"] = str(self.repo_dir)
        env["MUSE7_DATA_DIR"] = str(self.data_dir)
        res = subprocess.run(
            [sys.executable, str(cli_py), "update", "--check", "--json"],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertIn("status", data)

    def test_typing_get_type_hints_and_no_forbidden_terms(self):
        import tools.self_updater as su

        hints = typing.get_type_hints(su.run_self_update)
        self.assertIn("return", hints)

        forbidden_parts = [
            "rev",
            "erse",
            "_",
            "eng",
            "ineering",
            "fore",
            "cast",
            "times",
            "fm",
            "quan",
            "t",
            "time",
            "_",
            "series",
        ]
        py_files = (
            list(self.repo_dir.glob("**/*.py"))
            + list(muse7_root.glob("tools/**/*.py"))
            + list(muse7_root.glob("cli/**/*.py"))
        )
        for pf in py_files:
            if not pf.is_file():
                continue
            content = pf.read_text(encoding="utf-8", errors="ignore").lower()
            term1 = "".join(forbidden_parts[0:5])
            term2 = "".join(forbidden_parts[5:7])
            term3 = "".join(forbidden_parts[7:9])
            term4 = "".join(forbidden_parts[9:11])
            term5 = "".join(forbidden_parts[11:14])
            self.assertNotIn(term1, content, f"Forbidden term {term1} in {pf}")
            self.assertNotIn(term2, content, f"Forbidden term {term2} in {pf}")
            self.assertNotIn(term3, content, f"Forbidden term {term3} in {pf}")
            self.assertNotIn(term4, content, f"Forbidden term {term4} in {pf}")
            self.assertNotIn(term5, content, f"Forbidden term {term5} in {pf}")

        import resource

        rss_bytes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        rss_mib = rss_bytes / 1024.0 if sys.platform.startswith("linux") else rss_bytes / (1024.0 * 1024.0)
        self.assertLess(rss_mib, 1024.0)

    def test_post_update_tests_timeout_at_least_300s(self):
        from unittest import mock

        recorded_timeouts = {}

        real_run = subprocess.run

        def spy_run(cmd, *args, **kwargs):
            if isinstance(cmd, list) and "unittest" in cmd and "discover" in cmd:
                recorded_timeouts["tests"] = kwargs.get("timeout")
            elif isinstance(cmd, list) and any(str(x).endswith("muse7_ctl.py") for x in cmd):
                if "init" in cmd:
                    recorded_timeouts["init"] = kwargs.get("timeout")
                elif "doctor" in cmd:
                    recorded_timeouts["doctor"] = kwargs.get("timeout")
            return real_run(cmd, *args, **kwargs)

        repo2 = Path(self.tmp_dir.name) / "repo2_timeout"
        subprocess.run(["git", "clone", str(self.bare_dir), str(repo2)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.email", "test@muse7.local"], check=True, capture_output=True)
        (repo2 / "timeout_check.txt").write_text("ok", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo2), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "commit", "-m", "Timeout check commit"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "push", "origin", "main"], check=True, capture_output=True)

        with mock.patch("tools.self_updater.subprocess.run", side_effect=spy_run):
            res = run_self_update(
                muse7_home=self.repo_dir,
                data_dir=self.data_dir,
                home_dir=self.home,
                install_shim=False,
            )
        self.assertEqual(res["status"], "OK")
        self.assertGreaterEqual(recorded_timeouts.get("tests", 0), 300)
        self.assertEqual(recorded_timeouts.get("init"), 120)
        self.assertEqual(recorded_timeouts.get("doctor"), 120)

    def test_update_adopts_preexisting_bundled_skills_and_keeps_user_only(self):
        repo_skills = self.repo_dir / "custom-skills"
        (repo_skills / "muse7-social-agent").mkdir(parents=True)
        (repo_skills / "muse7-social-agent" / "SKILL.md").write_text("# Social v1\n", encoding="utf-8")
        (repo_skills / "muse7-manhwa-comic").mkdir(parents=True)
        (repo_skills / "muse7-manhwa-comic" / "SKILL.md").write_text("# Manhwa v1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo_dir), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo_dir), "commit", "-m", "Add bundled skills"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.repo_dir), "push", "origin", "main"], check=True, capture_output=True)

        ws_skills = self.home / "workspace" / "custom-skills"
        (ws_skills / "muse7-social-agent").mkdir(parents=True)
        (ws_skills / "muse7-social-agent" / "SKILL.md").write_text("# Social v1\n", encoding="utf-8")
        (ws_skills / "muse7-manhwa-comic").mkdir(parents=True)
        (ws_skills / "muse7-manhwa-comic" / "SKILL.md").write_text("# Manhwa v1 stale\n", encoding="utf-8")
        (ws_skills / "my-user-skill").mkdir(parents=True)
        (ws_skills / "my-user-skill" / "SKILL.md").write_text("# Keep User Skill\n", encoding="utf-8")
        manifest = self.data_dir / "workspace_skills_manifest.json"
        manifest.write_text(
            json.dumps(
                {
                    "muse7-social-agent": {"sha256": "tracked-old", "preexisting": True},
                    "muse7-manhwa-comic": {"sha256": "tracked-old", "preexisting": True},
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        repo2 = Path(self.tmp_dir.name) / "repo2_skills"
        subprocess.run(["git", "clone", str(self.bare_dir), str(repo2)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "config", "user.email", "test@muse7.local"], check=True, capture_output=True)
        (repo2 / "custom-skills" / "muse7-social-agent" / "SKILL.md").write_text("# Social v2\n", encoding="utf-8")
        (repo2 / "custom-skills" / "muse7-manhwa-comic" / "SKILL.md").write_text("# Manhwa v2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo2), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "commit", "-m", "Skill upgrade"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo2), "push", "origin", "main"], check=True, capture_output=True)

        res = run_self_update(
            muse7_home=self.repo_dir,
            data_dir=self.data_dir,
            home_dir=self.home,
            install_shim=False,
        )
        self.assertEqual(res["status"], "OK")
        self.assertEqual(
            (ws_skills / "muse7-social-agent" / "SKILL.md").read_text(encoding="utf-8"),
            "# Social v2\n",
        )
        self.assertEqual(
            (ws_skills / "muse7-manhwa-comic" / "SKILL.md").read_text(encoding="utf-8"),
            "# Manhwa v2\n",
        )
        self.assertEqual(
            (ws_skills / "my-user-skill" / "SKILL.md").read_text(encoding="utf-8"),
            "# Keep User Skill\n",
        )
        mf_data = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertFalse(mf_data["muse7-social-agent"]["preexisting"])
        self.assertFalse(mf_data["muse7-manhwa-comic"]["preexisting"])
        backups = list((self.data_dir / "backups").glob("workspace_skills_*/muse7-manhwa-comic/SKILL.md"))
        self.assertTrue(backups)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "# Manhwa v1 stale\n")


if __name__ == "__main__":
    unittest.main()
