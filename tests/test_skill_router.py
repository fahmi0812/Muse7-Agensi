"""Tests for SkillRouter, Synonym Expansion, and Muse7-Agency custom skills."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from registry.skill_router import SkillRouter

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSkillRouter(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name)
        self.db_path = self.data_dir / "muse7.db"
        self.syn_path = REPO_ROOT / "registry" / "synonyms_id_en.json"
        self.router = SkillRouter(self.db_path, self.syn_path)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_routing_technical_queries(self):
        results1 = self.router.route("artifact blueprint diagnostics binary APK", top_k=5)
        self.assertGreater(len(results1), 0)
        self.assertIn("artifact-blueprint-diagnostics", [r["skill_id"] for r in results1])

        results2 = self.router.route("pemeriksaan keamanan dan kerentanan OWASP", top_k=5)
        self.assertGreater(len(results2), 0)
        self.assertIn("defensive-security-audit", [r["skill_id"] for r in results2])

        results3 = self.router.route("penyusunan skripsi laporan akademik", top_k=5)
        self.assertGreater(len(results3), 0)
        self.assertIn("docx-pro", [r["skill_id"] for r in results3])

    def test_cold_start_auto_index_and_synonyms(self):
        res = self.router.route("devops docker network", top_k=3)
        self.assertGreater(len(res), 0)

        res_id = self.router.route("jaringan server", top_k=3)
        self.assertGreater(len(res_id), 0)

        results = self.router.route("pdf document", top_k=5, include_catalog=True)
        self.assertGreater(len(results), 0)
        for item in results:
            if item["status"] == "CATALOG":
                self.assertIn("install_hint", item)

        self.assertEqual(self.router.route("???", top_k=3), [])
        self.assertEqual(self.router.route("   ", top_k=3), [])

    def test_stale_cleanup_on_skill_removal(self):
        temp_skill_dir = self.data_dir / "user_skills" / "temp-skill"
        temp_skill_dir.mkdir(parents=True, exist_ok=True)
        skill_md = temp_skill_dir / "SKILL.md"
        skill_md.write_text(
            "---\nname: Temp Skill\ndomain: general\ndescription: Temporary skill\n---\nRun temp task.",
            encoding="utf-8",
        )

        self.router.build_index(
            custom_skills_dir=self.data_dir / "custom",
            user_skills_dir=self.data_dir / "user_skills",
            catalog_path=REPO_ROOT / "registry" / "skill_catalog.json",
        )
        res_before = self.router.route("temp skill", top_k=5, include_catalog=True)
        self.assertTrue(any(r["skill_id"] == "temp-skill" and r["status"] == "AVAILABLE" for r in res_before))

        shutil.rmtree(temp_skill_dir)
        self.router.build_index(
            custom_skills_dir=self.data_dir / "custom",
            user_skills_dir=self.data_dir / "user_skills",
            catalog_path=REPO_ROOT / "registry" / "skill_catalog.json",
        )
        res_after = self.router.route("temp skill", top_k=5, include_catalog=True)
        self.assertFalse(any(r["skill_id"] == "temp-skill" for r in res_after))

    def test_catalog_only_routing(self):
        self.router.build_index()
        results = self.router.route("pdf document", catalog_only=True)
        self.assertGreater(len(results), 0)
        for r in results:
            self.assertEqual(r["status"], "CATALOG")

    def test_seven_l1_skills_routed(self):
        custom_skills_dir = REPO_ROOT / "custom-skills"
        catalog_path = REPO_ROOT / "registry" / "skill_catalog.json"
        self.router.build_index(custom_skills_dir=custom_skills_dir, catalog_path=catalog_path)

        queries = [
            ("egm goldfish design critique", "egm-goldfish-review"),
            ("loop design iterative ui", "loop-design-ui"),
            ("modern web popover container queries", "modern-web-guidance"),
            ("docs-pack living documentation prd", "docs-pack"),
            ("humanize prose eyd natural", "humanizer-id-en"),
            ("improve codebase architecture shallow deep modules", "improve-codebase-architecture"),
            ("simple codebase design yagni minimalism", "improve-codebase-architecture"),
        ]

        for query, expected_skill in queries:
            results = self.router.route(query, top_k=5)
            self.assertGreater(len(results), 0, f"Query '{query}' returned no results")
            skill_ids = [r["skill_id"] for r in results]
            self.assertIn(expected_skill, skill_ids)
            for r in results:
                if r["skill_id"] == expected_skill:
                    self.assertEqual(r["status"], "AVAILABLE")

    def test_26_skills_count_and_creator_social_skills_routed(self):
        custom_skills_dir = REPO_ROOT / "custom-skills"
        skill_files = sorted(custom_skills_dir.glob("*/SKILL.md"))
        self.assertEqual(len(skill_files), 26)
        slugs = {p.parent.name for p in skill_files}
        self.assertNotIn("simple-codebase-design", slugs)
        self.assertNotIn("software-architecture-superpowers", slugs)

        self.router.build_index(
            custom_skills_dir=custom_skills_dir,
            catalog_path=REPO_ROOT / "registry" / "skill_catalog.json",
        )

        creator_queries = [
            ("studio brief HOST_SYSCALL_BATCH S00 shorts mp4", "muse7-video-agency"),
            ("buat video shorts tiktok render mp4", "muse7-video-agency"),
            ("trend niche hook research-ingest mem-search", "muse7-trend-research"),
            ("riset tren hook video niche", "muse7-trend-research"),
            ("5D EDL clip long-form shorts 9:16", "muse7-edl-clipper"),
            ("potong video panjang jadi shorts klip edl", "muse7-edl-clipper"),
            ("caption tiktok hook reels semua sosmed", "muse7-social-agent"),
            ("instagram carousel caption audit", "muse7-social-agent"),
            ("youtube threads facebook social caption plan", "muse7-social-agent"),
            ("linkedin distro radar cuan semua sosmed", "muse7-social-agent"),
            ("remake viral v2 trendradar formula F03", "muse7-remake-viral"),
            ("bedah video viral jadi v2 original", "muse7-remake-viral"),
        ]

        for query, expected_skill in creator_queries:
            results = self.router.route(query, top_k=5)
            self.assertGreater(len(results), 0, f"Creator query '{query}' returned no results")
            skill_ids = [r["skill_id"] for r in results]
            self.assertIn(expected_skill, skill_ids, f"{expected_skill} missing for {query!r}: {skill_ids}")
            for r in results:
                if r["skill_id"] == expected_skill:
                    self.assertEqual(r["status"], "AVAILABLE")


if __name__ == "__main__":
    unittest.main()
