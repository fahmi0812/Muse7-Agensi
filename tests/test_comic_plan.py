import unittest
from studio.comic_plan import (
    AUTONOMOUS_BRAKES, CREATOR_TRACKS, EPISODE_DEFAULTS, FLOW_STEPS,
    ONBOARDING_MAX_STEP, REVIEW_COMMANDS, SFX_SOURCES, STYLE_CATALOG,
    STUDIO_REFERENCES, TRACKS_NEED_CHARACTER_VISUAL, TRACKS_SKIP_CHARACTER_VISUAL,
    movie_scale, normalize_track, season_estimate, track_needs_character_visual,
)

class ComicPlanTest(unittest.TestCase):
    def test_tracks_and_legacy_alias(self):
        self.assertEqual(
            CREATOR_TRACKS,
            ("ugc", "komik_bersuara", "remake_viral", "clipper_sosmed"),
        )
        self.assertEqual(normalize_track("manhwa_manga_animation"), "komik_bersuara")
        self.assertEqual(normalize_track("remake"), "remake_viral")
        self.assertEqual(normalize_track("/clip"), "clipper_sosmed")
        with self.assertRaises(ValueError):
            normalize_track("nope")
        self.assertEqual(ONBOARDING_MAX_STEP, 3)
        self.assertEqual(TRACKS_NEED_CHARACTER_VISUAL, ("ugc", "komik_bersuara"))
        self.assertEqual(TRACKS_SKIP_CHARACTER_VISUAL, ("remake_viral", "clipper_sosmed"))
        self.assertTrue(track_needs_character_visual("ugc"))
        self.assertTrue(track_needs_character_visual("komik_bersuara"))
        self.assertFalse(track_needs_character_visual("remake_viral"))
        self.assertFalse(track_needs_character_visual("clipper_sosmed"))

    def test_defaults(self):
        self.assertEqual(EPISODE_DEFAULTS["format"], "9:16")
        self.assertEqual(EPISODE_DEFAULTS["story_seconds"], 90)
        self.assertEqual(EPISODE_DEFAULTS["pages"], 24)
        self.assertEqual(season_estimate(), {"episodes": 12, "pages": 288})

    def test_style_catalog_uses_descriptions_not_studios(self):
        labels = " ".join(s["label"] for s in STYLE_CATALOG).lower()
        for studio in ("ghibli", "mappa", "ufotable", "kyoto", "shaft", "madhouse"):
            self.assertNotIn(studio, labels)
        self.assertTrue(any(s.get("default") for s in STYLE_CATALOG))
        # every style is choosable by its studio references
        self.assertEqual(set(STUDIO_REFERENCES), {s["id"] for s in STYLE_CATALOG})
        self.assertIn("Studio Ghibli", STUDIO_REFERENCES["pastoral_lukis_hangat"])

    def test_review_loop_and_brakes(self):
        self.assertEqual(tuple(REVIEW_COMMANDS), (
            "/ugc reviewtest", "/egm brainstorm", "/egm review full critic"))
        self.assertEqual(AUTONOMOUS_BRAKES["max_revision_rounds"], 2)
        self.assertIn("story_bible", FLOW_STEPS)
        for step in ("pilih_dunia", "buat_karakter_satu_per_satu",
                     "storyboard_12_halaman"):
            self.assertIn(step, FLOW_STEPS)
        self.assertLess(FLOW_STEPS.index("pilih_dunia"),
                        FLOW_STEPS.index("buat_karakter_satu_per_satu"))
        self.assertLess(FLOW_STEPS.index("buat_karakter_satu_per_satu"),
                        FLOW_STEPS.index("storyboard_12_halaman"))
        self.assertLess(FLOW_STEPS.index("storyboard_12_halaman"),
                        FLOW_STEPS.index("produksi_episode"))
        self.assertIn("tes_pilot_3_halaman", FLOW_STEPS)
        self.assertIn("pilih_sumber_sfx", FLOW_STEPS)
        self.assertLess(FLOW_STEPS.index("season_mesin_estimasi"),
                        FLOW_STEPS.index("pilih_sumber_sfx"))
        self.assertEqual(sorted(SFX_SOURCES), [1, 2, 3, 4])

    def test_movie_scale(self):
        m = movie_scale(5)
        self.assertEqual(m["pages"], 80)
        self.assertEqual(m["dialogue_words"], (475, 500))
        with self.assertRaises(ValueError):
            movie_scale(0)

if __name__ == "__main__":
    unittest.main()

class ComicProjectsTest(unittest.TestCase):
    def test_many_titles(self):
        import tempfile
        from studio.comic_projects import create_project, list_projects
        with tempfile.TemporaryDirectory() as td:
            create_project(td, "NEMPEL: Ngaku Dulu")
            create_project(td, "Judul Kedua!")
            self.assertEqual([p["slug"] for p in list_projects(td)],
                             ["judul-kedua", "nempel-ngaku-dulu"])
            with self.assertRaises(ValueError):
                create_project(td, "Judul Kedua!")


class StudioCatalogTest(unittest.TestCase):
    def test_every_studio_has_10_examples(self):
        from studio.studio_catalog import STUDIO_CATALOG
        self.assertGreaterEqual(len(STUDIO_CATALOG), 15)
        for studio,(style,titles) in STUDIO_CATALOG.items():
            self.assertEqual(len(titles),10,studio)
