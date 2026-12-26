import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.config import Muse7Config
from studio.onboarding import apply_onboarding_step, check_onboarding_state

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_config(tmp_root: Path) -> Muse7Config:
    with mock.patch.dict(
        os.environ,
        {
            "MUSE7_HOME": str(REPO_ROOT),
            "MUSE7_DATA_DIR": str(tmp_root / "muse7_data"),
        },
        clear=False,
    ):
        return Muse7Config()


class ManhwaOnboardingTest(unittest.TestCase):
    def test_step1_card_asks_four_tracks_without_character_visual(self):
        with tempfile.TemporaryDirectory() as td:
            state = check_onboarding_state(_make_config(Path(td)), home_dir=Path(td))
            card = state["card"]
            self.assertEqual(
                [t["id"] for t in card["creator_tracks"]],
                ["ugc", "komik_bersuara", "remake_viral", "clipper_sosmed"],
            )
            self.assertFalse(card.get("ask_character_visual"))
            self.assertNotIn("visual_modes", card)
            self.assertNotIn("engine_modes", card)
            self.assertNotIn("visual_modes", state)

    def test_komik_branches_to_visual_then_engine(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            out = apply_onboarding_step(
                cfg, Path(td), 1,
                {
                    "visual_mode": "anime",
                    "creator_track": "komik_bersuara",
                    "engine_mode": "mix",
                    "storyboard_tool": "canva",
                },
            )
            self.assertEqual(out["draft"]["creator_track"], "komik_bersuara")
            self.assertEqual(out["draft"]["engine_mode"], "mix")
            self.assertEqual(out["draft"]["storyboard_tool"], "canva")
            self.assertTrue(out["card"]["ask_character_visual"])
            self.assertEqual([v["id"] for v in out["card"]["visual_modes"]], [
                "anime", "photorealistic_fictional", "self_photo",
            ])
            s2 = apply_onboarding_step(
                cfg, Path(td), 2, {"visual_mode": "anime", "name": "Nara"}
            )
            self.assertEqual(s2["current_step"], 3)
            self.assertFalse(s2["card"].get("ask_character_visual"))
            self.assertEqual(
                [e["id"] for e in s2["card"]["engine_modes"]],
                ["full_muse", "mix", "full_elevenlabs"],
            )
            self.assertEqual(
                [s["id"] for s in s2["card"]["storyboard_tools"]],
                ["muse", "elevenlabs", "canva"],
            )
            remake = apply_onboarding_step(
                cfg, Path(td), 1, {"creator_track": "remake", "visual_mode": "anime"}
            )
            self.assertEqual(remake["draft"]["creator_track"], "remake_viral")
            self.assertNotIn("visual_mode", remake["draft"])
            self.assertFalse(remake["card"].get("ask_character_visual"))
            for bad in ({"creator_track": "nope"}, {"engine_mode": "nope"},
                        {"storyboard_tool": "nope"}):
                with self.assertRaises(ValueError):
                    apply_onboarding_step(cfg, Path(td), 1, bad)


if __name__ == "__main__":
    unittest.main()
