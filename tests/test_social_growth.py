"""Tests for the human-in-the-loop multi-social growth loop."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import social_growth as growth
from tools.social_ops import ALL_PLATFORMS, canonical_platform

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSocialGrowth(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "muse7.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_youtube_shorts_alias(self) -> None:
        self.assertEqual(canonical_platform("youtube_shorts"), "youtube")

    def test_four_tracker_views_roundtrip(self) -> None:
        post = growth.posts_add(
            "instagram", hook="3 kesalahan hook", url="https://example.com/p/1",
            fmt="carousel", metrics={"impressions": 800, "likes": 40,
                                     "comments_replies": 12, "saves_bookmarks": 9,
                                     "profile_visits": 20, "new_followers": 4},
            db_path=self.db)
        self.assertTrue(post["post_id"])
        listed_posts = growth.posts_list(db_path=self.db)
        self.assertEqual(listed_posts["count"], 1)
        self.assertEqual(listed_posts["items"][0]["impressions"], 800)

        rest = growth.growth_add("tiktok", followers=120, net_delta=0,
                                 manual_replies=0, rest_day=True,
                                 day="2026-12-24", db_path=self.db)
        self.assertTrue(rest["rest_day"])
        growth.growth_add("linkedin", followers=90, net_delta=3,
                          manual_replies=5, rest_day=False,
                          day="2026-12-24", db_path=self.db)
        days = growth.growth_list(day="2026-12-24", db_path=self.db)
        self.assertEqual(days["count"], 2)
        rest_row = [r for r in days["items"] if r["platform"] == "tiktok"][0]
        self.assertEqual(int(rest_row["rest_day"]), 1)

        peer = growth.peer_add("youtube_shorts", account="@peer",
                               hook="hook peer", impressions=1000,
                               comments_replies=80, db_path=self.db)
        self.assertEqual(peer["platform"], "youtube")
        self.assertGreater(peer["comment_ratio"], 0.05)
        peers = growth.peer_list(db_path=self.db)
        self.assertEqual(peers["count"], 1)

        draft = growth.draft_add("threads", body="Draft Threads siap edit.",
                                 hook="satu klaim", priority=80, db_path=self.db)
        self.assertEqual(draft["status"], "draft")
        bank = growth.draft_list(db_path=self.db)
        self.assertEqual(bank["count"], 1)
        self.assertEqual(bank["items"][0]["priority"], 80)

    def test_csv_export_all_views(self) -> None:
        growth.posts_add("x", hook="hook x", metrics={"impressions": 10}, db_path=self.db)
        growth.growth_add("x", followers=50, day="2026-12-24", db_path=self.db)
        growth.peer_add("facebook", account="@fbpeer", impressions=200,
                        comments_replies=10, db_path=self.db)
        growth.draft_add("instagram", body="siap edit", db_path=self.db)
        out_dir = Path(self.tmp.name) / "csv"
        for view in ("posts_log", "daily_growth", "peer_benchmarks", "draft_bank"):
            exported = growth.export_csv(view, db_path=self.db,
                                         out_path=out_dir / ("%s.csv" % view))
            self.assertEqual(exported["rows"], 1)
            self.assertIn(view.split("_")[0][:4], exported["csv"] + view)
            text = Path(exported["path"]).read_text(encoding="utf-8")
            self.assertTrue(text.splitlines()[0])
            self.assertGreaterEqual(len(text.splitlines()), 2)

    def test_morning_brief_rolls_up_all_platforms(self) -> None:
        for plat in ALL_PLATFORMS:
            growth.growth_add(plat, followers=100, net_delta=2, manual_replies=3,
                              rest_day=(plat == "facebook"),
                              day="2026-12-24", db_path=self.db)
        growth.posts_add("instagram", hook="carousel bukti",
                         metrics={"impressions": 300, "comments_replies": 11},
                         db_path=self.db)
        growth.draft_add("linkedin", body="catatan kerja", priority=90, db_path=self.db)
        brief = growth.morning_brief(db_path=self.db, day="2026-12-24")
        self.assertEqual(brief["coordinator"], 1)
        self.assertEqual(brief["platforms"], list(ALL_PLATFORMS))
        self.assertEqual(len(brief["growth_lines"]), 7)
        self.assertIn("facebook", brief["rest_days"])
        self.assertTrue(any("instagram" in line for line in brief["growth_lines"]))
        self.assertTrue(any("linkedin" in line for line in brief["growth_lines"]))
        self.assertEqual(brief["drafts_ready"][0]["platform"], "linkedin")
        self.assertIn("auto-reply", brief["human_rule"])

    def test_first_hour_ritual_is_manual_across_platforms(self) -> None:
        ritual = growth.first_hour_ritual("3 kesalahan hook")
        self.assertEqual(ritual["window_minutes"], 60)
        self.assertFalse(ritual["auto_reply"])
        kinds = {row["platform"]: row["kind"] for row in ritual["angles"]}
        self.assertEqual(kinds["instagram"], "comment")
        self.assertEqual(kinds["tiktok"], "comment")
        self.assertEqual(kinds["youtube"], "comment")
        self.assertEqual(kinds["linkedin"], "comment")
        self.assertEqual(kinds["facebook"], "comment")
        self.assertEqual(kinds["x"], "reply")
        self.assertEqual(kinds["threads"], "reply")
        self.assertTrue(all(row["human_sends"] for row in ritual["angles"]))

    def test_milestone_uses_sqlite_numbers_only(self) -> None:
        empty = growth.milestone_story(db_path=self.db, label="awal")
        self.assertIn("{{angka}}", empty["facts"])
        self.assertFalse(empty["invented_metrics"])
        self.assertIn("posts_log", empty["missing_sources"])

        growth.posts_add("tiktok", hook="bukti",
                         metrics={"impressions": 1500, "comments_replies": 33,
                                  "new_followers": 7},
                         db_path=self.db)
        growth.growth_add("tiktok", followers=210, net_delta=7,
                          day="2026-12-24", db_path=self.db)
        story = growth.milestone_story(db_path=self.db, label="210 followers")
        self.assertIn("impressions=1500", story["facts"])
        self.assertIn("comments=33", story["facts"])
        self.assertIn("tiktok=210", story["growth"])
        self.assertNotIn("impressions=9999", story["facts"])
        formats = story["formats"]
        self.assertEqual(len(formats["instagram_carousel"]), 5)
        self.assertIn("1500", formats["tiktok_45_60s"])
        self.assertIn("1500", formats["youtube_shorts_45_60s"])
        self.assertTrue(formats["x_thread"])
        self.assertIn("210", formats["linkedin_post"])
        self.assertIn("210", formats["threads_post"])
        self.assertIn("210", formats["facebook_post"])

    def test_cli_brief_and_export(self) -> None:
        env = os.environ.copy()
        env["MUSE7_DATA_DIR"] = self.tmp.name
        env["MUSE7_HOME"] = str(REPO_ROOT)
        add = subprocess.run(
            [sys.executable, "cli/muse7_ctl.py", "sosmed", "track",
             "--op", "growth-add", "--platform", "instagram",
             "--followers", "77", "--delta", "2", "--day", "2026-12-24", "--json"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=30, env=env,
        )
        self.assertEqual(add.returncode, 0, add.stderr)
        brief = subprocess.run(
            [sys.executable, "cli/muse7_ctl.py", "sosmed", "brief",
             "--day", "2026-12-24", "--json"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=30, env=env,
        )
        self.assertEqual(brief.returncode, 0, brief.stderr)
        payload = json.loads(brief.stdout)
        self.assertEqual(payload["coordinator"], 1)
        self.assertIn("instagram", payload["platforms"])
        exported = subprocess.run(
            [sys.executable, "tools/social_growth.py", "export",
             "--view", "daily_growth", "--db", str(self.db), "--json"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(exported.returncode, 0, exported.stderr)
        csv_payload = json.loads(exported.stdout)
        self.assertGreaterEqual(csv_payload["rows"], 1)
        self.assertIn("followers", csv_payload["csv"])


if __name__ == "__main__":
    unittest.main()
