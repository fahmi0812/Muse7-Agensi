"""code_animation_render: spec, engines, routing, FFmpeg command construction."""
import json
import os
import tempfile
import typing
import unittest
from pathlib import Path
from unittest import mock

from studio.code_animation import (
    CODE_ANIMATION_ENGINES,
    ENGINE_KINETIC,
    ENGINE_PIXEL,
    ENGINE_RETRO,
    ROUTE_CODE_ANIMATION,
    build_audio_cmd,
    build_ffmpeg_mux_cmd,
    build_scene_html,
    default_scene_spec,
    hash_render_frames,
    is_code_animation_spec,
    parse_whisper_words,
    produce_code_animation,
    recommend_code_animation_engine,
    scene_spec_from_plan,
    validate_scene_spec,
)
from studio.remake import (
    ROUTE_EXTERNAL_AI,
    ROUTE_REAL_FOOTAGE,
    ROUTE_STATIC_SLIDESHOW,
    ROUTE_STYLIZED_COMPOSITE,
    produce_remake,
    recommend_production_route,
    resolve_production_route,
)
from studio.source_dissect import ROUTE_MISMATCH_CODE
from tools.motion_pipeline import generate_motion_plan

REPO_ROOT = Path(__file__).resolve().parent.parent
HELLOPOBBY_SPEC = {
    "source_visual_verified": True,
    "visual_style": "stylized_meme_composite",
    "camera_lens": "fisheye_0.5x",
    "background_type": "solid_white",
    "overlay_props": ["2d_cartoon_hands", "top_text"],
    "audio_vibe": "cute_high_pitched_voice_plus_music_box",
    "mood": "cute_wholesome",
    "preserve_core_visual": "fisheye 0.5x closeup subject on solid white",
    "contact_sheet_path": "",
    "visual_anchors": ["fisheye_closeup", "white_background", "waving_2d_hands"],
    "qa_stamp": "PASS",
}


class TestSceneSpec(unittest.TestCase):
    def test_default_specs_all_engines(self) -> None:
        for engine in CODE_ANIMATION_ENGINES:
            spec = default_scene_spec(engine, title="demo", duration_sec=5.0, aspect="9:16")
            out = validate_scene_spec(spec)
            self.assertEqual(out["engine"], engine)
            self.assertEqual(out["production_route"], ROUTE_CODE_ANIMATION)
            self.assertGreaterEqual(out["width"], 720)
            self.assertGreaterEqual(out["height"], 720)
            self.assertEqual(out["fps"], 30)

    def test_aspect_1x1_and_916(self) -> None:
        square = validate_scene_spec(default_scene_spec(ENGINE_RETRO, aspect="1:1"))
        self.assertEqual((square["width"], square["height"]), (720, 720))
        vert = validate_scene_spec(default_scene_spec(ENGINE_PIXEL, aspect="9:16"))
        self.assertEqual((vert["width"], vert["height"]), (720, 1280))

    def test_rejects_unknown_engine(self) -> None:
        with self.assertRaises(ValueError):
            default_scene_spec("grok_video")

    def test_html_has_render_frame_and_escapes(self) -> None:
        spec = default_scene_spec(
            ENGINE_KINETIC,
            title="<script>alert(1)</script>",
            cues=[{"text": "<b>hi</b>", "t": 0.2, "x": 0.5, "y": 0.2, "rot": 0.1}],
        )
        blob = build_scene_html(spec)
        self.assertIn("window.__renderFrame", blob)
        self.assertIn("kinetic_meme_2d", blob)
        self.assertNotIn("<script>alert(1)</script>", blob)
        self.assertIn("&lt;script&gt;", blob)
        self.assertIn("\\u003cb\\u003ehi\\u003c/b\\u003e", blob)

    def test_each_engine_html_marks_runtime(self) -> None:
        for engine in CODE_ANIMATION_ENGINES:
            html_doc = build_scene_html(default_scene_spec(engine))
            self.assertIn("window.__renderFrame", html_doc)
            self.assertIn(engine, html_doc)
            self.assertIn("id=\"c\"", html_doc)
            self.assertIn("id=\"buf\"", html_doc)
            self.assertIn("id=\"world\"", html_doc)
            self.assertIn("id=\"hud\"", html_doc)
            self.assertIn("image-rendering:pixelated", html_doc)

    def test_ffmpeg_and_audio_commands(self) -> None:
        mux = build_ffmpeg_mux_cmd(
            "/safe/frames/frame_%05d.png",
            "/safe/master.m4a",
            "/safe/out.mp4",
            30,
            5.0,
            720,
            1280,
        )
        joined = " ".join(mux)
        self.assertIn("libx264", mux)
        self.assertIn("yuv420p", mux)
        self.assertIn("aac", mux)
        self.assertIn("+faststart", mux)
        self.assertIn("bt709", joined)
        self.assertNotIn("x11grab", joined)
        audio = build_audio_cmd("/safe/master.m4a", 5.0)
        audio_join = " ".join(audio)
        self.assertIn("sine=f=110", audio_join)
        self.assertIn("loudnorm=I=-23", audio_join)
        self.assertIn("aac", audio)

    def test_recommend_engines_from_tokens(self) -> None:
        self.assertEqual(
            recommend_code_animation_engine({"overlay_props": ["pixel_art", "terminal_hud"]}),
            ENGINE_PIXEL,
        )
        self.assertEqual(
            recommend_code_animation_engine({"visual_anchors": ["low_poly", "threejs"]}),
            ENGINE_RETRO,
        )
        self.assertEqual(
            recommend_code_animation_engine({"code_animation_engine": ENGINE_KINETIC}),
            ENGINE_KINETIC,
        )
        self.assertTrue(is_code_animation_spec({"visual_style": "animation_2d_3d"}))
        self.assertFalse(is_code_animation_spec(HELLOPOBBY_SPEC))

    def test_scene_from_plan(self) -> None:
        scene = scene_spec_from_plan(
            {
                "original_v2": {
                    "title": "heal loop",
                    "duration_sec": 6,
                    "script_lines": ["SLOW", "DAYS"],
                }
            },
            {"visual_style": "animation_2d_3d", "overlay_props": ["pixel_art"], "aspect_ratio": "9:16"},
        )
        self.assertEqual(scene["engine"], ENGINE_PIXEL)
        self.assertEqual(scene["title"], "heal loop")

    def test_whisper_words_and_fisheye(self) -> None:
        words = parse_whisper_words(
            {
                "segments": [
                    {
                        "words": [
                            {"word": "hellooo", "start": 0.4, "end": 0.9},
                            {"text": "hiiii", "start": 1.2, "end": 1.5},
                        ]
                    }
                ]
            }
        )
        self.assertEqual(len(words), 2)
        self.assertEqual(words[0]["word"], "hellooo")
        spec = validate_scene_spec(
            default_scene_spec(ENGINE_KINETIC, words=words, fisheye_strength=0.7, affine=0.5)
        )
        self.assertEqual(spec["words"][0]["word"], "hellooo")
        self.assertAlmostEqual(spec["fisheye_strength"], 0.7)
        self.assertAlmostEqual(spec["affine"], 0.5)
        kinetic = validate_scene_spec(default_scene_spec(ENGINE_KINETIC))
        self.assertGreaterEqual(len(kinetic["words"]), 1)

    def test_runtime_is_frame_pure(self) -> None:
        runtime = (REPO_ROOT / "studio" / "code_animation_runtime.js").read_text(encoding="utf-8")
        self.assertNotIn("Date.now", runtime)
        self.assertNotIn("Math.random", runtime)
        self.assertNotIn("requestAnimationFrame", runtime)
        self.assertNotIn("performance.now", runtime)
        self.assertIn("window.__renderFrame", runtime)
        self.assertIn("uBayer", runtime)
        self.assertIn("__applyGLBHints", runtime)
        self.assertIn("_unlit", runtime)
        self.assertIn("_nofog", runtime)


class TestMode3Routing(unittest.TestCase):
    def test_hellopobby_still_seedance(self) -> None:
        rec = recommend_production_route(HELLOPOBBY_SPEC, "concept_1to1")
        self.assertIn(rec["route"], (ROUTE_EXTERNAL_AI, ROUTE_STYLIZED_COMPOSITE))
        self.assertEqual(rec["engine"], "seedance_2_6")
        self.assertTrue(rec["block_stock"])
        self.assertEqual(rec["code"], ROUTE_MISMATCH_CODE)
        self.assertIn(ROUTE_REAL_FOOTAGE, rec["forbidden"])
        self.assertIn("grok_video", rec["forbidden"])

    def test_animation_2d_3d_recommends_code_anim(self) -> None:
        rec = recommend_production_route(
            {
                "source_visual_verified": True,
                "visual_style": "animation_2d_3d",
                "camera_lens": "standard",
                "background_type": "solid_white",
                "overlay_props": ["pixel_art", "terminal_hud"],
                "audio_vibe": "natural_clip_audio",
                "mood": "neutral",
                "preserve_core_visual": "pixel healing time-lapse",
                "qa_stamp": "PASS",
            },
            "concept_1to1",
        )
        self.assertEqual(rec["route"], ROUTE_CODE_ANIMATION)
        self.assertEqual(rec["engine"], ENGINE_PIXEL)
        self.assertFalse(rec["block_stock"])
        self.assertIn("grok_video", rec["forbidden"])

    def test_explicit_route_and_engine_alias(self) -> None:
        resolved = resolve_production_route("code_animation_render")
        self.assertEqual(resolved["route"], ROUTE_CODE_ANIMATION)
        self.assertIn(resolved["engine"], CODE_ANIMATION_ENGINES)
        aliased = resolve_production_route("threejs_retro_3d")
        self.assertEqual(aliased["route"], ROUTE_CODE_ANIMATION)
        self.assertEqual(aliased["engine"], ENGINE_RETRO)

    def test_grok_and_ken_burns_still_blocked(self) -> None:
        with self.assertRaises(ValueError) as grok_err:
            resolve_production_route("grok_video")
        self.assertIn("Grok", str(grok_err.exception))
        with self.assertRaises(ValueError) as ken_err:
            resolve_production_route("ken_burns")
        self.assertIn("gambar bergerak", str(ken_err.exception).lower())
        opted = resolve_production_route(ROUTE_STATIC_SLIDESHOW, allow_static_slideshow=True)
        self.assertEqual(opted["route"], ROUTE_STATIC_SLIDESHOW)

    def test_force_code_anim_on_stylized_spec(self) -> None:
        resolved = resolve_production_route(
            "code_animation_render",
            source_visual_spec=HELLOPOBBY_SPEC,
            remake_fidelity="concept_1to1",
        )
        self.assertEqual(resolved["route"], ROUTE_CODE_ANIMATION)
        self.assertEqual(resolved["engine"], ENGINE_KINETIC)

    def test_produce_remake_calls_code_anim(self) -> None:
        fake = {
            "ok": True,
            "status": "DRY_RUN",
            "production_route": ROUTE_CODE_ANIMATION,
            "engine": ENGINE_KINETIC,
        }
        with mock.patch("studio.code_animation.produce_code_animation", return_value=fake) as prod:
            out = produce_remake(
                {
                    "original_v2": {
                        "title": "hello",
                        "hook": "hi",
                        "structure": ["hook", "gag", "payoff"],
                        "duration_sec": 5.0,
                    },
                    "source_visual_spec": HELLOPOBBY_SPEC,
                    "source_visual_verified": True,
                    "remake_fidelity": "concept_1to1",
                },
                production_route=ROUTE_CODE_ANIMATION,
                persist=False,
            )
        self.assertEqual(out["production_route"], ROUTE_CODE_ANIMATION)
        self.assertTrue(prod.called)

    def test_dry_run_writes_html(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td)
            env = {"MUSE7_DATA_DIR": td, "TMPDIR": str(dest / "tmp")}
            (dest / "tmp").mkdir()
            with mock.patch.dict(os.environ, env, clear=False):
                res = produce_code_animation(
                    default_scene_spec(ENGINE_KINETIC, duration_sec=4.0, aspect="9:16"),
                    dest_dir=dest,
                    dry_run=True,
                )
            self.assertEqual(res["status"], "DRY_RUN")
            self.assertTrue(Path(res["html_path"]).is_file())
            html_doc = Path(res["html_path"]).read_text(encoding="utf-8")
            self.assertIn("window.__renderFrame", html_doc)
            self.assertIn("libx264", res["ffmpeg_command"])
            self.assertIn("yuv420p", res["ffmpeg_command"])

    def test_probe_missing_browser_message(self) -> None:
        with mock.patch("studio.code_animation._chrome_binary", return_value=None):
            from studio.code_animation import probe_headless_browser

            probe = probe_headless_browser()
        self.assertFalse(probe["ok"])
        self.assertIn("Chrome", probe["error"])
        self.assertIn("GenerateVideo", probe["error"])


class TestMotionPlanWiring(unittest.TestCase):
    def test_engine_points_at_code_anim_cli(self) -> None:
        plan = generate_motion_plan(title="pixel heal", duration_sec=5.0, engine=ENGINE_PIXEL)
        self.assertEqual(plan["code_animation_engine"], ENGINE_PIXEL)
        self.assertIn("code-anim", plan["ffmpeg_command"])
        self.assertIn(ENGINE_PIXEL, plan["ffmpeg_command"])
        self.assertIn("window.__renderFrame", plan["scene_script"])

    def test_type_hints_public(self) -> None:
        typing.get_type_hints(validate_scene_spec)
        typing.get_type_hints(produce_code_animation)
        typing.get_type_hints(build_scene_html)
        typing.get_type_hints(recommend_code_animation_engine)


class TestFrameDeterminism(unittest.TestCase):
    def test_same_frame_hashes_equal(self) -> None:
        from studio.code_animation import probe_headless_browser

        probe = probe_headless_browser()
        if not probe.get("ok"):
            self.skipTest("headless Chrome/FFmpeg missing")
        for engine in CODE_ANIMATION_ENGINES:
            spec = default_scene_spec(engine, duration_sec=4.0, title="hash")
            first, second = hash_render_frames(spec, frame=9)
            self.assertEqual(first, second, msg=f"{engine} frame 9 hash mismatch")
            self.assertEqual(len(first), 64)


class TestSkillBudgets(unittest.TestCase):
    def test_skills_still_under_byte_cap(self) -> None:
        for slug in ("creative-code-motion", "muse7-remake-viral"):
            path = REPO_ROOT / "custom-skills" / slug / "SKILL.md"
            raw = path.read_text(encoding="utf-8")
            self.assertLess(len(raw.encode("utf-8")), 6144)
            self.assertIn("code_animation_render", raw)


if __name__ == "__main__":
    unittest.main()
