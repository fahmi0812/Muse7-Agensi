"""Tests for /ugc adjustview catalog, S00-anchored wave planner, export safety, and CLI routing."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import Muse7Config, load_config
from studio.adjustview import (
    ADJUSTVIEW_CATEGORIES,
    ADJUSTVIEW_WAVE_SIZE,
    build_adjustview_prompt,
    build_adjustview_response,
    load_adjustview_catalog,
    select_adjustview_cards,
)
from studio.onboarding import apply_onboarding_step, quick_roll_character

_MIN_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)

_BANNED_QA08_TERMS = (
    "glossy",
    "dewy",
    "shiny",
    "crying",
    "disgusted frown",
    "nose-scrunch",
    "snapping fingers",
    "rapid page flipping",
    "pinching tiny",
    "threading a needle",
)


def _make_config(tmp_path: Path) -> Muse7Config:
    data_dir = tmp_path / "data"
    with mock.patch.dict(
        os.environ,
        {
            "MUSE7_HOME": str(REPO_ROOT),
            "MUSE7_DATA_DIR": str(data_dir),
            "MUSE7_STUDIO_DIR": str(data_dir / "studio"),
        },
        clear=False,
    ):
        cfg = load_config()
    cfg.ensure_runtime_dirs()
    return cfg


def _cli_env(tmp_path: Path) -> Dict[str, str]:
    env = dict(os.environ)
    env["MUSE7_DATA_DIR"] = str(tmp_path / "data")
    env["MUSE7_HOME"] = str(REPO_ROOT)
    return env


def _run_ctl(env: Dict[str, str], *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "cli" / "muse7_ctl.py"), *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


class TestAdjustView(unittest.TestCase):
    def test_catalog_integrity_and_qa08_safety(self):
        cat = load_adjustview_catalog(assets_dir=REPO_ROOT / "assets")
        self.assertEqual(cat["schema_version"], "1.0")
        cards = cat["cards"]
        self.assertEqual(len(cards), 108)

        ids = [c["id"] for c in cards]
        self.assertEqual(ids, [f"AV{i:03d}" for i in range(1, 109)])

        cat_counts: Dict[str, int] = {}
        starter_cats = set()
        starter_count = 0
        for card in cards:
            c_name = card["category"]
            cat_counts[c_name] = cat_counts.get(c_name, 0) + 1
            if card["pack_starter"]:
                starter_count += 1
                starter_cats.add(c_name)
            cue = card["prompt_cue"]
            self.assertNotIn('"', cue)
            self.assertNotIn("'", cue)
            cue_low = cue.lower()
            for banned in _BANNED_QA08_TERMS:
                self.assertNotIn(banned, cue_low, f"Banned QA-08 word {banned!r} in {card['id']}")

        self.assertEqual(
            cat_counts,
            {
                "face_framing": 20,
                "gestures_motion": 22,
                "camera_height_space": 20,
                "background_framing": 21,
                "light_shadow_scale": 24,
                "signature_pose": 1,
            },
        )
        self.assertEqual(starter_count, 12)
        self.assertEqual(starter_cats, set(ADJUSTVIEW_CATEGORIES))

    def test_missing_character_returns_character_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _make_config(tmp_path)
            res = build_adjustview_response(cfg, home_dir=tmp_path / "home")
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "CHARACTER_REQUIRED")
            self.assertEqual(res["trigger"], "/ugc adjustview")
            self.assertIn("setup", res["suggested_command"])

    def test_starter_and_all108_wave_pagination_and_locked_anchor(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            cfg = _make_config(tmp_path)

            src_img = tmp_path / "s00_src.png"
            src_img.write_bytes(_MIN_PNG)

            # Onboard a character with locked S00 anchor
            apply_onboarding_step(cfg, home_dir, 1, {"visual_mode": "self_photo"})
            apply_onboarding_step(
                cfg,
                home_dir,
                2,
                {
                    "name": "Raka Host",
                    "slug": "raka-host",
                    "anatomy_traits": {"height_cm": 175, "hair_overall": "short black hair"},
                },
            )
            apply_onboarding_step(cfg, home_dir, 3, {})
            apply_onboarding_step(cfg, home_dir, 4, {"anchor_source_path": str(src_img)})
            apply_onboarding_step(cfg, home_dir, 5, {"confirm": True})

            # Starter pack: 12 cards -> 3 waves x 4
            w1 = build_adjustview_response(cfg, pack="starter", wave=1, home_dir=home_dir)
            self.assertTrue(w1["ok"])
            self.assertEqual(w1["status"], "ADJUSTVIEW_READY")
            self.assertEqual(w1["visual_mode"], "self_photo")
            self.assertEqual(w1["anchor_status"], "LOCKED")
            self.assertIsNotNone(w1["anchor_image_path"])
            self.assertEqual(w1["total_selected_cards"], 12)
            self.assertEqual(w1["total_waves"], 3)
            self.assertEqual(len(w1["host_syscall_batch"]["calls"]), ADJUSTVIEW_WAVE_SIZE)
            self.assertIsNotNone(w1["cost_warning"])
            self.assertIn("--wave 2", w1["next_wave_command"])
            for call in w1["host_syscall_batch"]["calls"]:
                self.assertEqual(call["depends_on"], "S00")
                self.assertEqual(call["tool"], "media.generate_image")
                self.assertTrue(call["output_path"].startswith("characters/raka-host/views/"))
                self.assertEqual(call["anchor_image_path"], w1["anchor_image_path"])

            w3 = build_adjustview_response(cfg, pack="starter", wave=3, home_dir=home_dir)
            self.assertEqual(len(w3["host_syscall_batch"]["calls"]), 4)
            self.assertIsNone(w3["next_wave_command"])

            # All 108 pack: 108 cards -> 27 waves x 4
            all_w1 = build_adjustview_response(cfg, pack="all108", wave=1, home_dir=home_dir)
            self.assertEqual(all_w1["total_selected_cards"], 108)
            self.assertEqual(all_w1["total_waves"], 27)
            self.assertIn("108", all_w1["cost_warning"])
            all_w27 = build_adjustview_response(cfg, pack="all108", wave=27, home_dir=home_dir)
            self.assertEqual(len(all_w27["host_syscall_batch"]["calls"]), 4)
            self.assertIsNone(all_w27["next_wave_command"])

    def test_visual_modes_anime_and_photorealistic_prompts(self):
        cat = load_adjustview_catalog(assets_dir=REPO_ROOT / "assets")
        card = select_adjustview_cards(cat, view_ids=["AV108"])[0]

        anime_prompt = build_adjustview_prompt(
            card,
            {
                "visual_mode": "anime",
                "anchor_tokens": "cheerful anime host with blue hair",
                "wardrobe_tokens": ["cropped dark jacket"],
            },
            aspect_ratio="9:16",
        )
        self.assertIn("cel-shaded anime", anime_prompt.lower())
        self.assertIn("s00 master anchor", anime_prompt.lower())

        photo_prompt = build_adjustview_prompt(
            card,
            {
                "visual_mode": "photorealistic_fictional",
                "anchor_tokens": "calm fictional creator",
                "wardrobe_tokens": ["charcoal knit sweater"],
            },
            aspect_ratio="16:9",
        )
        self.assertIn("photorealistic", photo_prompt.lower())
        self.assertIn("16:9", photo_prompt)

    def test_fail_closed_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            cfg = _make_config(tmp_path)
            quick_roll_character(cfg, "anime-vtuber", "Mika", visual_mode="anime", slug="mika-test")

            with self.assertRaises(ValueError):
                build_adjustview_response(cfg, character_slug="../escape", home_dir=home_dir)
            with self.assertRaises(ValueError):
                build_adjustview_response(cfg, category="unknown_cat", home_dir=home_dir)
            with self.assertRaises(ValueError):
                build_adjustview_response(cfg, view_ids=["AV999"], home_dir=home_dir)
            with self.assertRaises(ValueError):
                build_adjustview_response(cfg, pack="starter", wave=4, home_dir=home_dir)
            with self.assertRaises(ValueError):
                build_adjustview_response(cfg, pack="starter", wave=True, home_dir=home_dir)

    def test_export_gallery_copies_regular_image_and_skips_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            cfg = _make_config(tmp_path)
            quick_roll_character(cfg, "affiliate-host", "Sora", visual_mode="photorealistic_fictional", slug="sora-test")

            views_dir = cfg.characters_dir / "sora-test" / "views"
            views_dir.mkdir(parents=True, exist_ok=True)
            real_png = views_dir / "AV001.png"
            real_png.write_bytes(_MIN_PNG)

            secret_target = tmp_path / "outside.png"
            secret_target.write_bytes(_MIN_PNG)
            link_png = views_dir / "AV002.png"
            os.symlink(secret_target, link_png)

            res = build_adjustview_response(
                cfg,
                character_slug="sora-test",
                view_ids=["AV001,AV002"],
                export_gallery=True,
                home_dir=home_dir,
            )
            self.assertEqual(len(res["exported_files"]), 1)
            self.assertTrue(res["exported_files"][0].endswith("character_views/sora-test/AV001.png"))
            self.assertTrue(Path(res["exported_files"][0]).is_file())

    def test_regression_symlinks_and_next_wave_shlex_escaping(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            cfg = _make_config(tmp_path)

            # 1. Symlinked character directory rejected fail-closed
            cfg.characters_dir.mkdir(parents=True, exist_ok=True)
            outside_char = tmp_path / "outside_char"
            outside_char.mkdir()
            (outside_char / "profile.json").write_text(json.dumps({"id": "sym-dir", "name": "Sym"}), encoding="utf-8")
            os.symlink(outside_char, cfg.characters_dir / "sym-dir")
            with self.assertRaises(ValueError):
                build_adjustview_response(cfg, character_slug="sym-dir", home_dir=home_dir)

            # 2. Symlinked profile.json rejected fail-closed
            sym_prof_dir = cfg.characters_dir / "sym-prof"
            sym_prof_dir.mkdir()
            outside_prof = tmp_path / "outside_profile.json"
            outside_prof.write_text(json.dumps({"id": "sym-prof", "name": "SymProf"}), encoding="utf-8")
            os.symlink(outside_prof, sym_prof_dir / "profile.json")
            with self.assertRaises(ValueError):
                build_adjustview_response(cfg, character_slug="sym-prof", home_dir=home_dir)

            # Prepare real character for export & next_wave tests
            quick_roll_character(cfg, "affiliate-host", "Lina", visual_mode="photorealistic_fictional", slug="lina-safe")
            views_dir = cfg.characters_dir / "lina-safe" / "views"
            views_dir.mkdir(parents=True, exist_ok=True)
            (views_dir / "AV001.png").write_bytes(_MIN_PNG)

            # 3. Symlinked destination ancestor rejected fail-closed
            your_files = home_dir / "workspace" / "your_files"
            your_files.mkdir(parents=True)
            outside_export = tmp_path / "outside_export"
            outside_export.mkdir()
            os.symlink(outside_export, your_files / "character_views")
            with self.assertRaises(ValueError):
                build_adjustview_response(
                    cfg,
                    character_slug="lina-safe",
                    view_ids=["AV001"],
                    export_gallery=True,
                    home_dir=home_dir,
                )

            # 4. Symlinked dest_file skipped without overwriting external target
            (your_files / "character_views").unlink()
            dest_slug_dir = your_files / "character_views" / "lina-safe"
            dest_slug_dir.mkdir(parents=True)
            sentinel = tmp_path / "sentinel.bin"
            sentinel.write_bytes(b"DO-NOT-OVERWRITE")
            os.symlink(sentinel, dest_slug_dir / "AV001.png")
            res_exp = build_adjustview_response(
                cfg,
                character_slug="lina-safe",
                view_ids=["AV001"],
                export_gallery=True,
                home_dir=home_dir,
            )
            self.assertEqual(res_exp["exported_files"], [])
            self.assertEqual(sentinel.read_bytes(), b"DO-NOT-OVERWRITE")

            # 5. next_wave_command normalizes comma/space-separated view IDs cleanly for shlex.split()
            res_nw = build_adjustview_response(
                cfg,
                character_slug="lina-safe",
                view_ids=["AV001, AV002, AV003, AV004, AV005"],
                wave=1,
                home_dir=home_dir,
            )
            self.assertIsNotNone(res_nw["next_wave_command"])
            tokens = shlex.split(res_nw["next_wave_command"])
            idx = tokens.index("--views")
            self.assertEqual(tokens[idx + 1], "AV001,AV002,AV003,AV004,AV005")

    def test_cli_adjustview_and_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            env = _cli_env(tmp_path)

            res_roll = _run_ctl(
                env,
                "onboard",
                "--quick-roll",
                "anime-vtuber",
                "--name",
                "Hana View",
                "--mode",
                "anime",
                "--slug",
                "hana-view",
                "--home-dir",
                str(home_dir),
                "--json",
            )
            self.assertEqual(res_roll.returncode, 0, msg=res_roll.stderr)

            res_av = _run_ctl(
                env,
                "ugc",
                "adjustview",
                "--pack",
                "starter",
                "--wave",
                "1",
                "--home-dir",
                str(home_dir),
                "--json",
            )
            self.assertEqual(res_av.returncode, 0, msg=res_av.stderr)
            av_data = json.loads(res_av.stdout)
            self.assertTrue(av_data["ok"])
            self.assertEqual(av_data["status"], "ADJUSTVIEW_READY")
            self.assertEqual(av_data["character_slug"], "hana-view")
            self.assertEqual(len(av_data["host_syscall_batch"]["calls"]), 4)
            self.assertEqual(av_data["anchor_status"], "PENDING_ANCHOR")
            self.assertTrue(av_data["warnings"])

            res_route = _run_ctl(env, "route", "/ugc adjustview", "--json")
            self.assertEqual(res_route.returncode, 0, msg=res_route.stderr)
            route_data = json.loads(res_route.stdout)
            self.assertTrue(route_data)
            top_text = json.dumps(route_data).lower()
            self.assertIn("muse7-video-agency", top_text)


if __name__ == "__main__":
    unittest.main()
