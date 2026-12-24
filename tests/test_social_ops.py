"""Tests for multi-social ops: radar, distro, queue, desk, cuan, proof."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import social_ops as ops

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSocialOps(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "muse7.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_all_seven_platforms_in_distro(self) -> None:
        result = ops.distro("3 kesalahan hook yang bikin penonton pergi")
        platforms = [row["platform"] for row in result["drafts"]]
        self.assertEqual(platforms, list(ops.ALL_PLATFORMS))
        self.assertEqual(result["count"], 7)
        drafts = [row["draft"] for row in result["drafts"]]
        self.assertEqual(len(set(drafts)), 7)
        self.assertIn("A5", result["a5"])

    def test_radar_quiet_when_below_bar(self) -> None:
        rows = [{
            "platform": "tiktok",
            "text": "halo",
            "mentions": 0,
            "engagement": 1,
            "age_hours": 400,
        }]
        result = ops.radar(rows, bar=90)
        self.assertEqual(result["status"], "QUIET")
        self.assertEqual(result["briefs"], [])

    def test_radar_briefs_when_signal_clears(self) -> None:
        rows = [{
            "platform": "x",
            "source": "@akun",
            "text": "3 kesalahan hook yang bikin kamu kehilangan penonton",
            "mentions": 12,
            "engagement": 2400,
            "age_hours": 6,
        }]
        result = ops.radar(rows, bar=40, keywords=["hook"])
        self.assertEqual(result["status"], "ACTION")
        self.assertGreaterEqual(result["cleared"], 1)
        self.assertEqual(result["briefs"][0]["platform"], "x")
        self.assertIn(result["briefs"][0]["angle"], ("reply", "quote"))

    def test_queue_roundtrip_sqlite(self) -> None:
        added = ops.queue_add("ide inti", "linkedin", draft="Catatan kerja.", db_path=self.db)
        listed = ops.queue_list(db_path=self.db)
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["items"][0]["item_id"], added["item_id"])
        self.assertEqual(listed["items"][0]["status"], "draft")
        updated = ops.queue_set_status(added["item_id"], "approved", db_path=self.db)
        self.assertEqual(updated["status"], "approved")

    def test_distro_enqueue_writes_seven_rows(self) -> None:
        packed = ops.distro_enqueue("Peluncuran komik bersuara", db_path=self.db)
        self.assertEqual(len(packed["queued"]), 7)
        listed = ops.queue_list(db_path=self.db)
        self.assertEqual(listed["count"], 7)

    def test_desk_pack_three_aspects(self) -> None:
        script = "Hook tiga detik. Isi bukti. Penutup balik ke hook."
        for aspect in ("9:16", "1:1", "16:9"):
            pack = ops.desk_pack(script, aspect=aspect, title="Hook komik",
                                 alt_text="Panel komik dengan teks hook")
            self.assertEqual(pack["aspect"], aspect)
            self.assertTrue(pack["timestamps"])
            self.assertTrue(pack["alt_text"])
            self.assertIn("instagram", pack["platforms"])
            self.assertIn("linkedin", pack["platforms"])

    def test_cuan_cadence_and_loop_closer(self) -> None:
        lead = ops.cuan_add("Sari", "instagram", intent="kolaborasi komik", db_path=self.db)
        self.assertEqual(lead["day0_draft"]["day_offset"], 0)
        self.assertEqual(lead["day0_draft"]["status"], "draft")
        due = ops.cuan_due(db_path=self.db)
        self.assertGreaterEqual(due["due_count"], 1)
        ops.cuan_advance(lead["lead_id"], db_path=self.db)
        ops.cuan_advance(lead["lead_id"], db_path=self.db)
        done = ops.cuan_advance(lead["lead_id"], db_path=self.db)
        self.assertEqual(done["status"], "waiting")
        loops = ops.cuan_due(db_path=self.db)
        self.assertGreaterEqual(loops["unclosed_count"], 1)
        closed = ops.cuan_close(lead["lead_id"], status="closed", db_path=self.db)
        self.assertEqual(closed["status"], "closed")
        after = ops.cuan_due(db_path=self.db)
        self.assertEqual(after["unclosed_count"], 0)

    def test_proof_never_invents_metrics(self) -> None:
        result = ops.proof_draft(
            "Klien selesai 3 episode komik. Revisi 1 putaran.",
            metrics={"views": 1200},
            client="Studio A",
        )
        self.assertEqual(result["verified_metrics"]["views"], 1200)
        self.assertIn("follows", result["missing_metrics"])
        self.assertIn("{{angka}}", result["case_study"])
        self.assertNotIn("follows=999", result["case_study"])
        labels = {h["label"] for h in result["hook_hypotheses"]}
        self.assertTrue(labels <= {"hipotesis", "sebagian", "terverifikasi"})

    def test_cli_distro_and_sosmed_menu(self) -> None:
        proc = subprocess.run(
            [sys.executable, "tools/social_ops.py", "distro",
             "--text", "Satu ide inti untuk semua sosmed", "--json"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["count"], 7)

        env = os.environ.copy()
        env["MUSE7_DATA_DIR"] = self.tmp.name
        env["MUSE7_HOME"] = str(REPO_ROOT)
        menu = subprocess.run(
            [sys.executable, "cli/muse7_ctl.py", "sosmed", "--json"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=30, env=env,
        )
        self.assertEqual(menu.returncode, 0, menu.stderr)
        data = json.loads(menu.stdout)
        self.assertIn("linkedin", data["platforms"])
        self.assertIn("radar", data["modes"])

    def test_caption_linkedin_limit(self) -> None:
        from tools.social_agent import caption_lint
        result = caption_lint("Catatan LinkedIn 3 bukti.", platform="linkedin")
        self.assertEqual(result["platform"], "linkedin")
        length = [c for c in result["checks"] if c["check"] == "length"][0]
        self.assertEqual(length["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
