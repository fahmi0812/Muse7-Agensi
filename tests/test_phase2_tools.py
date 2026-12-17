"""Test suite for Muse7-Agency micro-tools and 24-skill integration."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from registry.skill_router import SkillRouter
from tools.artifact_inspector import inspect_artifact
from tools.cloud_offload import plan_offload
from tools.media_qa import inspect_media
from tools.office_humanizer import humanize_file
from tools.security_scanner import scan_path


class TestPhase2ToolsAndIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name)
        self.home_dir = Path(__file__).resolve().parent.parent

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_artifact_inspector_suite(self):
        py_file = self.data_dir / "sample.py"
        py_file.write_text(
            "import os\n\ndef sample_func(x):\n    return x * 2\n\nclass SampleClass:\n    pass\n",
            encoding="utf-8",
        )

        blue_py = inspect_artifact(py_file)
        self.assertEqual(blue_py["kind"], "python_source")
        self.assertIn("sample_func", blue_py["details"]["functions"])
        self.assertIn("SampleClass", blue_py["details"]["classes"])

        zip_path = self.data_dir / "test.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("AndroidManifest.xml", "<manifest/>")
            zf.writestr("classes.dex", b"dexdata")

        blue_zip = inspect_artifact(zip_path)
        self.assertEqual(blue_zip["kind"], "archive")
        self.assertTrue(blue_zip["details"]["manifest_xml"])
        self.assertTrue(blue_zip["details"]["classes_dex"])

    def test_security_scanner_suite(self):
        sec_dir = self.data_dir / "sec"
        sec_dir.mkdir()

        py_bad = sec_dir / "unsafe.py"
        py_bad.write_text("import os\nos.system('echo hi')\neval('1+1')\n", encoding="utf-8")

        sec_file = sec_dir / "config.py"
        sec_file.write_text("API_SECRET = 'super_secret_token_1234567890abcdefABCDEF'\n", encoding="utf-8")

        env_file = sec_dir / ".env"
        env_file.write_text("SECRET_KEY=do_not_read_content\n", encoding="utf-8")

        res = scan_path(sec_dir)
        self.assertGreater(res["risk_score"], 0.0)
        self.assertGreater(res["summary"]["critical"], 0)
        self.assertGreater(res["summary"]["high"], 0)

        cred_findings = [f for f in res["findings"] if f.get("category") == "credential_exposure"]
        self.assertGreater(len(cred_findings), 0)
        self.assertIn(".env", cred_findings[0]["file"])
        self.assertEqual(cred_findings[0]["line"], 0)

        for f in res["findings"]:
            if f.get("category") == "high_entropy_secret":
                self.assertIn("*", f["redacted_token"])

    def test_skill_router_idempotency_and_duplicates(self):
        db_path = self.data_dir / "muse7.db"
        syn_path = self.home_dir / "registry" / "synonyms_id_en.json"
        router = SkillRouter(db_path, syn_path)

        custom_dir = self.home_dir / "custom-skills"
        router.build_index(custom_dir)
        router.build_index(custom_dir)

        results = router.route("security vulnerability audit taint guard", top_k=10)
        skill_ids = [r["skill_id"] for r in results]
        self.assertEqual(len(skill_ids), len(set(skill_ids)))

    def test_media_qa_fail_closed_with_basic_info(self):
        dummy_media = self.data_dir / "dummy.mp4"
        dummy_media.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        res = inspect_media(dummy_media)
        self.assertIn("basic_file_info", res)
        self.assertEqual(res["status"], "FAIL")

    def test_office_humanizer_suite(self):
        doc_path = self.data_dir / "essay.txt"
        doc_path.write_text(
            "It is worth noting that in this digital era, we must delve deep into the tapestry "
            "of AI development. Furthermore, it is a testament to progress.",
            encoding="utf-8",
        )

        res = humanize_file(doc_path)
        self.assertEqual(res["status"], "SUCCESS")
        self.assertGreater(res["analysis"]["ai_tell_score"], 20)
        self.assertGreater(len(res["analysis"]["ai_tells_found"]), 0)

    def test_cloud_offload_matrix(self):
        p1 = plan_offload(
            task_type="heavy_ml",
            estimated_ram_mib=1800.0,
            needs_gpu=True,
            mem_available_mib=4000.0,
            gpu_endpoint="https://gpu.test/api",
        )
        self.assertEqual(p1["execution_plan"]["pathway"], "REMOTE_GPU_API")

        p2 = plan_offload(task_type="light", estimated_ram_mib=50.0, needs_gpu=False, mem_available_mib=4000.0)
        self.assertEqual(p2["execution_plan"]["pathway"], "LOCAL_STDLIB")

    def test_skill_router_custom_skills_indexing(self):
        db_path = self.data_dir / "muse7.db"
        syn_path = self.home_dir / "registry" / "synonyms_id_en.json"
        router = SkillRouter(db_path, syn_path)
        router.build_index(self.home_dir / "custom-skills")

        results = router.route("inspect binary apk disassembly", top_k=3)
        self.assertGreater(len(results), 0)

    def test_cli_phase2_subcommands_e2e(self):
        env = os.environ.copy()
        env["MUSE7_DATA_DIR"] = str(self.data_dir)
        ctl_path = self.home_dir / "cli" / "muse7_ctl.py"

        res_init = subprocess.run(["python3", str(ctl_path), "init"], env=env, capture_output=True, text=True)
        self.assertEqual(res_init.returncode, 0)

        res_status = subprocess.run(
            ["python3", str(ctl_path), "status", "--json"], env=env, capture_output=True, text=True
        )
        st_data = json.loads(res_status.stdout)
        expected_rc = {"ABORT_PRESSURE": 3, "THROTTLE_WAIT": 2, "SERIAL_ONLY": 0}.get(st_data["action"], 0)
        self.assertEqual(res_status.returncode, expected_rc)
        self.assertLess(st_data["self_rss_mib"], 40.0)

        res_route = subprocess.run(
            ["python3", str(ctl_path), "route", "security", "--json"], env=env, capture_output=True, text=True
        )
        self.assertEqual(res_route.returncode, 0)
        route_data = json.loads(res_route.stdout)
        self.assertGreater(len(route_data), 0)

        res_off = subprocess.run(
            [
                "python3",
                str(ctl_path),
                "offload-plan",
                "--task-type",
                "heavy_ml",
                "--ram-mib",
                "1800",
                "--needs-gpu",
                "--json",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_off.returncode, 0)
        off_data = json.loads(res_off.stdout)
        self.assertEqual(off_data["execution_plan"]["task_type"], "heavy_ml")


if __name__ == "__main__":
    unittest.main()
