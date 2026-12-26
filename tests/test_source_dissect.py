"""Mode 3 source visual dissection: fail-closed spec, fidelity routing, QA anti-gaming."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import Muse7Config
from studio.delivery import compile_publish_pack
from studio.footage_remix import (
    GENERIC_ANCHOR_CODE,
    WIKIMEDIA_BLOCKED_CODE,
    evaluate_visual_relevance,
    source_footage,
)
from studio.remake import (
    ROUTE_EXTERNAL_AI,
    ROUTE_REAL_FOOTAGE,
    ROUTE_STYLIZED_COMPOSITE,
    plan_remake,
    produce_remake,
    recommend_production_route,
    run_gates,
)
from studio.source_dissect import (
    RemakeClosedError,
    ROUTE_MISMATCH_CODE,
    SOURCE_UNVERIFIED_CODE,
    classify_visual_profile,
    dissect_source_video,
)
from studio.trend import parse_formulas_bytes, sync_formulas
from studio.video_qa import LETTERBOX_CODE, detect_letterbox, evaluate_video_qa

FIXTURE = REPO_ROOT / "tests" / "fixtures" / "formulas.json"

HELLOPOBBY_SPEC = {
    "source_visual_verified": True,
    "visual_style": "stylized_meme_composite",
    "camera_lens": "fisheye_0.5x",
    "background_type": "solid_white",
    "overlay_props": ["2d_cartoon_hands", "top_text"],
    "audio_vibe": "cute_high_pitched_voice_plus_music_box",
    "mood": "cute_wholesome",
    "preserve_core_visual": (
        "fisheye 0.5x closeup subject on solid white with 2d cartoon hands overlay; "
        "cute wholesome; cute high pitched voice plus music box"
    ),
    "contact_sheet_path": "",
    "visual_anchors": ["fisheye_closeup", "white_background", "waving_2d_hands"],
    "qa_stamp": "PASS",
}


def _make_config(tmp_root: Path) -> Muse7Config:
    data_dir = tmp_root / "muse7_data"
    studio_dir = data_dir / "studio"
    with mock.patch.dict(
        os.environ,
        {
            "MUSE7_HOME": str(REPO_ROOT),
            "MUSE7_DATA_DIR": str(data_dir),
            "MUSE7_STUDIO_DIR": str(studio_dir),
            "TMPDIR": str(data_dir / "tmp"),
        },
        clear=False,
    ):
        cfg = Muse7Config()
    (data_dir / "tmp").mkdir(parents=True, exist_ok=True)
    return cfg


def _sync_fixture(cfg: Muse7Config) -> None:
    payload = parse_formulas_bytes(FIXTURE.read_bytes())
    sync_formulas(payload, data_dir=cfg.data_dir, source_url="fixture")


def _render_synth(out_path: Path, vf_src: str, duration_sec: float, freq: int = 440) -> None:
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        "-f",
        "lavfi",
        "-i",
        vf_src,
        "-f",
        "lavfi",
        "-i",
        f"sine=f={int(freq)}:r=48000:d={float(duration_sec):.3f}",
        "-t",
        f"{float(duration_sec):.3f}",
        "-c:v",
        "libx264",
        "-x264-params",
        "threads=1:lookahead-threads=1:sync-lookahead=0:rc-lookahead=8:ref=1:bframes=2",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)


def _render_letterboxed(out_path: Path, duration_sec: float = 2.0) -> None:
    """16:9 content padded into 9:16 with black bars (the hellopobby QA failure mode)."""
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=s=1280x720:r=30:d={float(duration_sec):.3f}",
        "-f",
        "lavfi",
        "-i",
        f"sine=f=440:r=48000:d={float(duration_sec):.3f}",
        "-t",
        f"{float(duration_sec):.3f}",
        "-vf",
        "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,format=yuv420p",
        "-c:v",
        "libx264",
        "-x264-params",
        "threads=1:lookahead-threads=1:sync-lookahead=0:rc-lookahead=8:ref=1:bframes=2",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)


def _render_full_bleed_crop(out_path: Path, duration_sec: float = 2.0) -> None:
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=s=1280x720:r=30:d={float(duration_sec):.3f}",
        "-f",
        "lavfi",
        "-i",
        f"sine=f=520:r=48000:d={float(duration_sec):.3f}",
        "-t",
        f"{float(duration_sec):.3f}",
        "-vf",
        "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,format=yuv420p",
        "-c:v",
        "libx264",
        "-x264-params",
        "threads=1:lookahead-threads=1:sync-lookahead=0:rc-lookahead=8:ref=1:bframes=2",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)


class TestSourceUnverifiedFailClosed(unittest.TestCase):
    def test_plan_produce_gates_fail_without_dissect(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            _sync_fixture(cfg)
            with self.assertRaises(RemakeClosedError) as plan_err:
                plan_remake(
                    {"title": "hello", "query": "hello", "kind": "query"},
                    formula_id="F03",
                    data_dir=cfg.data_dir,
                    persist=False,
                )
            self.assertEqual(plan_err.exception.code, SOURCE_UNVERIFIED_CODE)
            self.assertIn("dissect", str(plan_err.exception).lower())

            with self.assertRaises(RemakeClosedError) as prod_err:
                produce_remake(
                    {"original_v2": {"title": "hello", "structure": ["hook", "proof", "payoff"]}},
                    persist=False,
                    cfg=cfg,
                )
            self.assertEqual(prod_err.exception.code, SOURCE_UNVERIFIED_CODE)

            unverified = plan_remake(
                {"title": "hello", "query": "hello", "kind": "query"},
                formula_id="F03",
                data_dir=cfg.data_dir,
                persist=False,
                allow_unverified_source=True,
            )
            self.assertFalse(unverified["source_visual_verified"])
            self.assertEqual(unverified["qa_stamp"], "BLOCKED")
            gated = run_gates(
                unverified,
                video_qa_report={"ok": True, "status": "PASS", "errors": []},
                persist=False,
            )
            self.assertFalse(gated["ok"])
            self.assertEqual(gated["status"], "FAIL")
            self.assertEqual(gated["error_code"], SOURCE_UNVERIFIED_CODE)
            self.assertEqual(gated["qa_stamp"], "BLOCKED")
            self.assertNotEqual(gated["status"], "PASS")
            warned = run_gates(
                unverified,
                video_qa_report={"ok": True, "status": "PASS", "errors": []},
                allow_unverified_source=True,
                persist=False,
            )
            self.assertFalse(warned["ok"])
            self.assertIn(warned["qa_stamp"], ("WARN", "BLOCKED"))
            self.assertNotEqual(warned["status"], "PASS")

            pack = compile_publish_pack(
                {
                    "episode_id": "hello-unverified",
                    "title": "hello",
                    "topic": "hello",
                    "language": "id",
                    "source_visual_verified": False,
                    "qa_stamp": "PASS",
                    "brief_6slot": {
                        "hook_tension": "hello",
                        "payoff_loop": "hello",
                        "ai_disclosure": "stylized_exempt",
                    },
                }
            )
            self.assertIn("Gates: `BLOCKED`", pack)
            self.assertNotIn("Gates: `PASS`", pack)


class TestDissectSynthetic916(unittest.TestCase):
    def test_dissect_writes_contact_sheet_and_verified_spec(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            src = Path(td) / "portrait.mp4"
            dest = cfg.data_dir / "remake" / "dissect"
            _render_synth(src, "testsrc2=s=720x1280:r=30:d=2", 2.0, 440)
            spec = dissect_source_video(str(src), dest)
            self.assertTrue(spec["ok"])
            self.assertTrue(spec["source_visual_verified"])
            self.assertEqual(spec["qa_stamp"], "PASS")
            self.assertIn(spec["visual_style"], (
                "stylized_meme_composite",
                "real_world_single_shot",
                "real_world_multi_clip",
                "talking_head",
                "animation_2d_3d",
            ))
            sheet = Path(spec["contact_sheet_path"])
            self.assertTrue(sheet.is_file() and sheet.stat().st_size > 0)
            written = dest / "source_visual_spec.json"
            self.assertTrue(written.is_file())
            loaded = json.loads(written.read_text(encoding="utf-8"))
            self.assertTrue(loaded["source_visual_verified"])
            self.assertGreater(int(loaded.get("width") or 0), 0)
            self.assertGreater(int(loaded.get("height") or 0), 0)
            self.assertEqual(loaded["aspect_ratio"], "9:16")


class TestConcept1to1StylizedRoute(unittest.TestCase):
    def test_hellopobby_profile_blocks_stock_remix(self):
        classified = classify_visual_profile(
            {
                "mean_luma": 220.0,
                "edge_luma": 240.0,
                "center_luma": 160.0,
                "edge_var": 8.0,
                "center_var": 40.0,
                "edge_chroma": 25.0,
                "top_var": 28.0,
                "scene_cut_count": 0,
            }
        )
        self.assertEqual(classified["visual_style"], "stylized_meme_composite")
        self.assertEqual(classified["camera_lens"], "fisheye_0.5x")
        self.assertEqual(classified["background_type"], "solid_white")
        self.assertIn("2d_cartoon_hands", classified["overlay_props"])

        rec = recommend_production_route(HELLOPOBBY_SPEC, "concept_1to1")
        self.assertIn(rec["route"], (ROUTE_EXTERNAL_AI, ROUTE_STYLIZED_COMPOSITE))
        self.assertEqual(rec["secondary"], ROUTE_STYLIZED_COMPOSITE)
        self.assertTrue(rec["block_stock"])
        self.assertEqual(rec["engine"], "seedance_2_6")
        self.assertEqual(rec["code"], ROUTE_MISMATCH_CODE)
        self.assertIn(ROUTE_REAL_FOOTAGE, rec["forbidden"])
        self.assertIn("grok_video", rec["forbidden"])

        produced = produce_remake(
            {
                "original_v2": {
                    "title": "hello pobby",
                    "hook": "Hello",
                    "structure": ["hook", "gag", "payoff"],
                    "duration_sec": 8.0,
                },
                "source_visual_spec": HELLOPOBBY_SPEC,
                "source_visual_verified": True,
                "remake_fidelity": "concept_1to1",
            },
            persist=False,
        )
        self.assertFalse(produced["ok"])
        self.assertEqual(produced["status"], "needs_external_engine")
        self.assertIn(produced["production_route"], (ROUTE_EXTERNAL_AI, ROUTE_STYLIZED_COMPOSITE))
        self.assertEqual(produced["engine"], "seedance_2_6")
        self.assertIn(ROUTE_REAL_FOOTAGE, produced["forbidden"])
        self.assertIn("grok_video", produced["forbidden"])

        with self.assertRaises(RemakeClosedError) as ctx:
            produce_remake(
                {
                    "original_v2": {"title": "hello pobby", "structure": ["hook", "gag", "payoff"]},
                    "source_visual_spec": HELLOPOBBY_SPEC,
                    "source_visual_verified": True,
                    "remake_fidelity": "concept_1to1",
                    "production_route": ROUTE_REAL_FOOTAGE,
                },
                production_route=ROUTE_REAL_FOOTAGE,
                persist=False,
            )
        self.assertEqual(ctx.exception.code, ROUTE_MISMATCH_CODE)


class TestWikimediaBlocked(unittest.TestCase):
    def test_wikimedia_clip_fails_closed_by_default(self):
        plan = {
            "original_v2": {
                "title": "kucing oren mangkuk",
                "visual_anchors": ["empty_bowl", "running_kittens", "culprit_reveal"],
                "structure": ["hook", "suspect", "reveal"],
            }
        }
        wiki_clips = [
            {
                "path": "/clips/wikimedia_cat.mp4",
                "title": "Cat",
                "url": "https://commons.wikimedia.org/wiki/File:Cat.webm",
            }
        ]
        blocked = evaluate_visual_relevance(plan, wiki_clips)
        self.assertFalse(blocked["passed"])
        self.assertEqual(blocked["code"], WIKIMEDIA_BLOCKED_CODE)
        self.assertIn(WIKIMEDIA_BLOCKED_CODE, blocked["error"])
        self.assertEqual(blocked["visual_anchor_coverage"], 0.0)
        allowed = evaluate_visual_relevance(plan, wiki_clips, allow_wikimedia_broll=True, allow_unmatched_broll=True)
        self.assertTrue(allowed["passed"])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wiki = root / "wikimedia_cat.mp4"
            work = root / "work"
            work.mkdir()
            _render_synth(wiki, "testsrc2=s=320x180:r=30:d=1", 1.0, 180)
            with self.assertRaises(RuntimeError) as src_err:
                source_footage(
                    source_videos=[wiki],
                    work_dir=work,
                    use_stock=False,
                    ytdlp_which=lambda _n: None,
                )
            self.assertIn(WIKIMEDIA_BLOCKED_CODE, str(src_err.exception))
            with self.assertRaises(RuntimeError) as url_err:
                source_footage(
                    url="https://upload.wikimedia.org/wikipedia/commons/cat.webm",
                    work_dir=work,
                    use_stock=False,
                    ytdlp_which=lambda _n: None,
                )
            self.assertIn(WIKIMEDIA_BLOCKED_CODE, str(url_err.exception))


class TestLetterboxDetector(unittest.TestCase):
    def test_letterbox_fails_and_full_bleed_crop_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            boxed = root / "letterbox.mp4"
            clean = root / "fullbleed.mp4"
            _render_letterboxed(boxed)
            _render_full_bleed_crop(clean)
            detected = detect_letterbox(boxed)
            self.assertTrue(detected["detected"], detected)
            self.assertEqual(detected["code"], LETTERBOX_CODE)
            boxed_qa = evaluate_video_qa(mp4_path=boxed)
            self.assertFalse(boxed_qa["ok"])
            self.assertTrue(
                any(LETTERBOX_CODE in str(e) for e in boxed_qa.get("errors") or [])
                or LETTERBOX_CODE in str(boxed_qa.get("reason") or "")
            )
            allowed = evaluate_video_qa(mp4_path=boxed, allow_letterbox=True)
            self.assertTrue(allowed["ok"], allowed)
            clean_hit = detect_letterbox(clean)
            self.assertFalse(clean_hit.get("detected"), clean_hit)
            clean_qa = evaluate_video_qa(mp4_path=clean)
            self.assertTrue(clean_qa["ok"], clean_qa)


class TestGenericAnchorRejected(unittest.TestCase):
    def test_single_word_cat_cannot_score_coverage_one(self):
        plan = {
            "original_v2": {
                "title": "hello",
                "visual_anchors": ["cat"],
                "structure": ["hook", "gag", "payoff"],
            }
        }
        clips = [{"path": "/clips/cat.mp4", "title": "cat video"}]
        hit = evaluate_visual_relevance(plan, clips)
        self.assertFalse(hit["passed"])
        self.assertEqual(hit["code"], GENERIC_ANCHOR_CODE)
        self.assertEqual(hit["visual_anchor_coverage"], 0.0)
        self.assertTrue(hit["generic_anchor_rejected"])
        self.assertIn("cat", hit["error"])

        specific = {
            "original_v2": {
                "title": "hello",
                "visual_anchors": ["fisheye_closeup", "white_background", "waving_2d_hands"],
                "structure": ["hook", "gag", "payoff"],
            }
        }
        mapped = evaluate_visual_relevance(
            specific,
            [
                {"path": "/clips/fisheye_closeup.mp4"},
                {"path": "/clips/white_background.mp4"},
                {"path": "/clips/waving_2d_hands.mp4"},
            ],
        )
        self.assertTrue(mapped["passed"], mapped)
        self.assertGreaterEqual(mapped["visual_anchor_coverage"], 1.0)


if __name__ == "__main__":
    unittest.main()
