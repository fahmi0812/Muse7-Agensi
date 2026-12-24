"""Tests for Wave 2 tools hardening and single-owner doctor diagnostics."""
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from core.config import Muse7Config
from core.resource_governor import GovDecision
from tools.artifact_inspector import inspect_artifact
from tools.cloud_offload import plan_offload
from tools.doctor import ResourceGovernor, run_doctor
from tools.office_humanizer import extract_text as humanize_office_file
from tools.security_scanner import scan_path as scan_security


class TestWave2Hardening(unittest.TestCase):
    def test_artifact_inspector_chunked_sha256_and_sample(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "test_art.bin"
            p.write_bytes(b"A" * (2 * 1024 * 1024))
            res = inspect_artifact(p)
            self.assertEqual(res["size_bytes"], 2 * 1024 * 1024)
            self.assertIn("sha256", res)
            self.assertIn("entropy", res)

    def test_security_scanner_skips_binary_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "binary_file.py"
            p.write_bytes(b"\x00\x01\x02\x03print('hacked')" + b"B" * 5000)
            res = scan_security(Path(tmpdir))
            findings = res.get("findings", [])
            self.assertTrue(not any("binary_file.py" in f.get("file", "") for f in findings))

    def test_office_humanizer_skips_oversized_zip_entry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            docx_path = Path(tmpdir) / "oversized.docx"
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("word/document.xml", b"<root>" + b"<t>hello</t>" * 5000000 + b"</root>")
            docx_path.write_bytes(buf.getvalue())

            res = humanize_office_file(docx_path)
            self.assertIn("error", res["metadata"])

    def test_cloud_offload_reads_real_governor_mem(self):
        plan = plan_offload("test_task", estimated_ram_mib=500.0, mem_available_mib=None)
        self.assertIn("decision", plan)
        self.assertIn("execution_plan", plan)

    def test_cloud_offload_uses_governor_evaluate_mem_available_mib(self):
        fake_decision = GovDecision(
            action="THROTTLE_WAIT",
            concurrency=1,
            reason="mock low memory",
            mem_available_mib=250.0,
            psi_some_avg10=0.0,
            swap_usage_pct=0.0,
            self_rss_mib=12.0,
        )
        with patch.object(ResourceGovernor, "evaluate", return_value=fake_decision) as mock_eval:
            offload_plan = plan_offload("test_task", estimated_ram_mib=500.0, mem_available_mib=None)
            local_plan = plan_offload("test_task", estimated_ram_mib=100.0, mem_available_mib=None)
        self.assertEqual(mock_eval.call_count, 2)
        self.assertEqual(offload_plan["decision"], "OFFLOAD_CLOUD")
        self.assertEqual(offload_plan["execution_plan"]["pathway"], "REMOTE_GPU_API")
        self.assertEqual(local_plan["decision"], "LOCAL")

    def test_doctor_readonly_healthy_and_studio_toolchain(self):
        fake_decision = GovDecision(
            action="SERIAL_ONLY",
            concurrency=1,
            reason="mock healthy",
            mem_available_mib=1024.0,
            psi_some_avg10=0.0,
            swap_usage_pct=0.0,
            self_rss_mib=12.0,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(
                os.environ,
                {
                    "MUSE7_DATA_DIR": tmpdir,
                    "MUSE7_WORKSPACE_SKILLS_DIR": str(Path(tmpdir) / "workspace_skills"),
                },
            ):
                with patch.object(ResourceGovernor, "evaluate", return_value=fake_decision):
                    cfg = Muse7Config()
                    report_fix = run_doctor(cfg=cfg, fix=True)
                    self.assertEqual(report_fix["overall_status"], "HEALTHY")
                    self.assertIn("studio_toolchain", report_fix["checks"])
                    self.assertTrue(report_fix["checks"]["studio_toolchain"]["ffmpeg_available"])
                    self.assertTrue(report_fix["checks"]["studio_toolchain"]["ffprobe_available"])
                    self.assertTrue(report_fix["checks"]["studio_toolchain"]["has_caption_tier"])
                    self.assertTrue(report_fix["checks"]["studio_toolchain"]["assets_within_budget"])

                    report_ro = run_doctor(cfg=cfg, fix=False)
                    self.assertIn("overall_status", report_ro)
                    self.assertEqual(report_ro["overall_status"], "HEALTHY")


if __name__ == "__main__":
    unittest.main()
