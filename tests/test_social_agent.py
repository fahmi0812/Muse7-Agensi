"""Tests for tools/social_agent.py (multi-platform, offline)."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import social_agent as sa

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSocialAgent(unittest.TestCase):
    def test_hookscore_indonesia_strong_beats_weak(self):
        rows = sa.hookscore([
            "Halo guys, di video ini aku mau cerita",
            "3 kesalahan hook yang bikin kamu kehilangan penonton",
        ])
        self.assertEqual(rows[0]["verdict"], "STRONG")
        self.assertIn("weak_opener", rows[1]["flags"])

    def test_hookscore_english_dealbreaker(self):
        row = sa.hookscore_one("Stop scrolling and follow for more tips")
        self.assertIn("dealbreaker_ask", row["flags"])

    def test_beats_flags_long_hook_and_no_loop(self):
        script = ("Kalimat pembuka ini sengaja dibuat sangat panjang sekali "
                  "supaya melewati tiga detik pertama penonton. "
                  "Isi berikutnya membahas hal lain. Penutupnya berbeda.")
        result = sa.beats(script, wpm=120, target=5)
        self.assertIn("hook_over_3s", result["flags"])
        self.assertIn("over_target", result["flags"])
        self.assertGreater(result["total_seconds"], 5)

    def test_caption_lint_non_instagram_platforms(self):
        for platform in ("tiktok", "youtube", "x", "threads", "linkedin", "facebook"):
            result = sa.caption_lint(
                "3 hook komik yang bekerja. Simpan ini. #komik #fyp",
                platform=platform, keywords=["komik"])
            self.assertEqual(result["platform"], platform)
            statuses = {c["check"]: c["status"] for c in result["checks"]}
            self.assertEqual(statuses["keyword:komik"], "PASS")
            self.assertEqual(statuses["filler_tags"], "WARN")

    def test_caption_lint_x_over_limit_fails(self):
        result = sa.caption_lint("a" * 300, platform="x")
        length = [c for c in result["checks"] if c["check"] == "length"][0]
        self.assertEqual(length["status"], "FAIL")

    def test_humanize_id_en_preserves_url(self):
        raw = "Di era digital ini\u200b, kami leverage https://example.com/a—b …"
        result = sa.humanize(raw)
        self.assertIn("https://example.com/a—b", result["text"])
        self.assertNotIn("\u200b", result["text"])
        self.assertGreaterEqual(result["invisible_removed"], 1)
        self.assertIn("leverage", result["phrases_replaced"])
        self.assertTrue(result["change_notes"])
        self.assertTrue(result["facts_preserved"])

    def test_detect_flags_slop_and_fingerprint(self):
        bad = sa.detect("In today's fast-paced world — seamless leverage …")
        good = sa.detect(
            "Kemarin 3 panel gagal. Hari ini aku perbaiki satu, "
            "lalu penonton bertahan sampai akhir karena payoff-nya jelas!")
        self.assertLess(bad["score"], good["score"])

    def test_swipe_outlier_vs_own_median(self):
        rows = [
            {"account": "@a", "platform": "tiktok", "views": 100,
             "hook": "biasa saja"},
            {"account": "@a", "platform": "tiktok", "views": 120,
             "hook": "biasa lagi"},
            {"account": "@a", "platform": "tiktok", "views": 1100,
             "hook": "3 kesalahan yang bikin kamu pergi?"},
            {"account": "@b", "platform": "youtube", "views": 5000,
             "hook": "video besar"},
            {"account": "@b", "platform": "youtube", "views": 5200,
             "hook": "video besar lain"},
        ]
        result = sa.swipe(rows)
        self.assertEqual(result["ranked"][0]["account"], "@a")
        self.assertGreater(result["ranked"][0]["ratio"], 5)

    def test_cli_caption_json(self):
        proc = subprocess.run(
            [sys.executable, "tools/social_agent.py", "caption",
             "--platform", "threads", "--text", "Hook 3 detik. Komentar ya.",
             "--json"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["platform"], "threads")

    def test_skill_file_multiplatform_and_budget(self):
        skill = REPO_ROOT / "custom-skills" / "muse7-social-agent" / "SKILL.md"
        raw = skill.read_text(encoding="utf-8")
        self.assertLess(skill.stat().st_size, 6144)
        for name in ("Instagram", "TikTok", "YouTube", "Threads", "LinkedIn", "Facebook"):
            self.assertIn(name, raw)
        self.assertIn("X, Threads", raw)
        for mode in ("radar", "distro", "desk", "cuan", "proof"):
            self.assertIn(mode, raw)


if __name__ == "__main__":
    unittest.main()
