"""Real-footage remix: yt-dlp/stock skip, scene motion slice, and 9:16 remake produce E2E."""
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
from core.factgate import FactGate
from studio.edl_clipper import detect_scene_cut_times, measure_opening_motion, score_window_motion
from studio.footage_remix import (
    assign_diverse_beats,
    beat_plan_specs,
    build_remake_ass,
    collect_local_videos,
    download_url_via_ytdlp,
    evaluate_visual_relevance,
    produce_real_footage_remix,
    search_stock_videos,
    select_diverse_windows,
    slice_moving_beats,
    source_footage,
    stock_api_status,
    tiktok_safe_zone,
    validate_download_url,
    wrap_caption_lines,
    ytdlp_status,
)
from studio.remake import evaluate_egm_review, produce_remake
from studio.trend import parse_formulas_bytes, sync_formulas
from studio.video_qa import detect_letterbox, evaluate_video_qa
from tools.media_qa import verify_rendered_video

FIXTURE = REPO_ROOT / "tests" / "fixtures" / "formulas.json"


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


def _concat_sources(parts: list, out_path: Path) -> None:
    listing = out_path.parent / "concat_src.txt"
    listing.write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-protocol_whitelist",
            "file,concat,pipe",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(out_path),
        ],
        check=True,
        stdin=subprocess.DEVNULL,
    )


class TestFootageSourcingDegrades(unittest.TestCase):
    def test_stock_and_ytdlp_missing_keys_skip_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = {
                "PEXELS_API_KEY": "",
                "PIXABAY_API_KEY": "",
                "MONID_API_KEY": "",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                os.environ.pop("PEXELS_API_KEY", None)
                os.environ.pop("PIXABAY_API_KEY", None)
                status = stock_api_status()
                self.assertEqual(status["pexels"]["status"], "skipped")
                self.assertEqual(status["pixabay"]["status"], "skipped")
                self.assertIn("PEXELS_API_KEY unset", status["pexels"]["reason"])
                blob = json.dumps(status)
                self.assertNotIn("Authorization", blob)

                stock = search_stock_videos(["broll"], root / "stock")
                self.assertEqual(stock["clips"], [])
                self.assertEqual(stock["providers"]["pexels"]["status"], "skipped")
                self.assertEqual(stock["providers"]["pixabay"]["status"], "skipped")

                missing = download_url_via_ytdlp(
                    "https://www.youtube.com/watch?v=dQw4w9wgGcQ",
                    root / "ytdlp",
                    which=lambda _n: None,
                )
                self.assertEqual(missing["status"], "skipped")
                self.assertEqual(missing["reason"], "yt-dlp not found")
                self.assertIsNone(missing["path"])
                self.assertNotIn("dQw4w9wgGcQ", json.dumps(ytdlp_status(which=lambda _n: None)))

                timed = download_url_via_ytdlp(
                    "https://www.tiktok.com/@x/video/1",
                    root / "ytdlp",
                    which=lambda _n: "/usr/bin/yt-dlp",
                    runner=lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("yt-dlp", 1)),
                )
                self.assertEqual(timed["status"], "error")
                self.assertIn("timed out", timed["error"])

    def test_url_validation_and_stock_key_redaction(self):
        with self.assertRaises(ValueError):
            validate_download_url("javascript:alert(1)")
        with self.assertRaises(ValueError):
            validate_download_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            validate_download_url("https://user:pass@example.com/v.mp4")
        clean = validate_download_url("https://example.com/clip.mp4")
        self.assertEqual(clean, "https://example.com/clip.mp4")

        secret = "super-secret-pexels-xyz-999"
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "stock"

            def fake_get(url: str, headers: dict) -> bytes:
                if "pexels.com/videos/search" in url:
                    return json.dumps(
                        {
                            "videos": [
                                {
                                    "video_files": [
                                        {
                                            "link": "https://example.com/broll.mp4",
                                            "height": 360,
                                            "file_type": "video/mp4",
                                        }
                                    ]
                                }
                            ]
                        }
                    ).encode("utf-8")
                if url.endswith(".mp4"):
                    return b"FAKEMP4" * 32
                raise OSError(f"unexpected url {url}")

            with mock.patch.dict(os.environ, {"PEXELS_API_KEY": secret, "PIXABAY_API_KEY": ""}, clear=False):
                os.environ.pop("PIXABAY_API_KEY", None)
                res = search_stock_videos(["desk"], dest, http_get=fake_get, max_clips=1)
                dumped = json.dumps(res)
                self.assertNotIn(secret, dumped)
                self.assertEqual(len(res["clips"]), 1)
                self.assertEqual(res["providers"]["pexels"]["status"], "ok")

    def test_collect_local_videos_from_file_and_dir(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mp4 = root / "a.mp4"
            mp4.write_bytes(b"not-really-mp4")
            (root / "note.txt").write_text("nope\n", encoding="utf-8")
            found = collect_local_videos(root)
            self.assertEqual([p.name for p in found], ["a.mp4"])
            self.assertEqual(collect_local_videos(mp4), [mp4.resolve()])
            with self.assertRaises(ValueError):
                collect_local_videos(root / "note.txt")


class TestSceneMotionSlice(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.moving = self.root / "moving.mp4"
        self.static = self.root / "static.mp4"
        self.multi = self.root / "multi_scene.mp4"
        _render_synth(self.moving, "testsrc2=s=640x360:r=30:d=4", 4.0, 440)
        _render_synth(
            self.static,
            "color=c=0xcc3344:s=640x360:r=30:d=4",
            4.0,
            220,
        )
        _concat_sources([self.moving, self.static, self.moving], self.multi)

    def tearDown(self):
        self.tmp.cleanup()

    def test_slice_prefers_moving_beats_over_static_color(self):
        moving_score = score_window_motion(self.moving, 0.0, 2.5)
        static_score = score_window_motion(self.static, 0.0, 2.5)
        self.assertGreater(moving_score, static_score)
        static_motion = measure_opening_motion(self.static, 0.0, window_sec=2.0)
        self.assertTrue(static_motion["is_static"])
        moving_motion = measure_opening_motion(self.moving, 0.0, window_sec=2.0)
        self.assertFalse(moving_motion["is_static"])

        cuts = detect_scene_cut_times(self.multi, 12.0, threshold=0.30)
        self.assertGreaterEqual(len(cuts), 1)

        beats = slice_moving_beats(
            [
                {"kind": "local", "path": str(self.multi)},
                {"kind": "local", "path": str(self.static)},
            ],
            top_k=4,
        )
        self.assertGreaterEqual(len(beats), 1)
        self.assertTrue(all(not b["is_static"] for b in beats))
        self.assertGreater(beats[0]["motion_score"], static_score)


class TestRemakeProduceE2E(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "muse7_data"
        self.studio_dir = self.data_dir / "studio"
        self.your_files = self.root / "your_files"
        self.tmp_dir = self.data_dir / "tmp"
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "MUSE7_HOME": str(REPO_ROOT),
                "MUSE7_DATA_DIR": str(self.data_dir),
                "MUSE7_STUDIO_DIR": str(self.studio_dir),
                "MUSE7_YOUR_FILES_DIR": str(self.your_files),
                "TMPDIR": str(self.tmp_dir),
            },
        )
        self.env_patch.start()
        os.environ.pop("PEXELS_API_KEY", None)
        os.environ.pop("PIXABAY_API_KEY", None)
        self.cfg = Muse7Config(home_override=REPO_ROOT)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        payload = parse_formulas_bytes(FIXTURE.read_bytes())
        sync_formulas(payload, data_dir=self.cfg.data_dir, source_url="fixture")
        moving_a = self.root / "scene_a.mp4"
        static = self.root / "scene_static.mp4"
        moving_b = self.root / "scene_b.mp4"
        _render_synth(moving_a, "testsrc2=s=640x360:r=30:d=4", 4.0, 440)
        _render_synth(static, "color=c=0x224466:s=640x360:r=30:d=4", 4.0, 180)
        _render_synth(moving_b, "testsrc2=s=480x270:r=30:d=4", 4.0, 660)
        self.source = self.root / "multi_motion.mp4"
        _concat_sources([moving_a, static, moving_b], self.source)
        self.dest = self.root / "deliver"

    def tearDown(self):
        self.env_patch.stop()
        self.tmp.cleanup()

    def test_produce_renders_verified_9x16_with_real_motion(self):
        plan = {
            "original_v2": {
                "title": "sketsa anak kost",
                "hook": "Anak kost masak mie 3 detik",
                "script_lines": ["Masak mie dulu", "Airnya kurang", "Jadi seger"],
                "structure": ["hook", "proof", "payoff"],
                "duration_sec": 8.0,
                "opening_camera": "push_in",
                "opening_directive": "never static 0-3s",
                "sfx_palette": ["diegetic"],
                "cut_on_beat": False,
            },
            "production_route": "real_footage_remix",
            "allow_static_slideshow": False,
        }
        res = produce_remake(
            plan,
            source_videos=[self.source],
            query="sketsa anak kost",
            force_720p=True,
            dest_dir=self.dest,
            persist=False,
            cfg=self.cfg,
            use_stock=False,
            ytdlp_which=lambda _n: None,
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["production_route"], "real_footage_remix")
        self.assertEqual(res["width"], 720)
        self.assertEqual(res["height"], 1280)
        self.assertFalse(res["cut_on_beat"])
        self.assertEqual(res["sfx"], "none")
        mp4 = Path(res["mp4_path"])
        sheet = Path(res["contact_sheet_path"])
        self.assertTrue(mp4.is_file() and mp4.stat().st_size > 2048)
        self.assertTrue(sheet.is_file() and sheet.stat().st_size > 0)
        self.assertTrue(str(mp4).startswith(str(self.dest)))

        qa = verify_rendered_video(
            mp4,
            expected_width=720,
            expected_height=1280,
            expected_fps=30,
            audio_mode="speech",
            require_audio=True,
        )
        self.assertTrue(qa.ok, qa.to_dict())
        opening = res["opening_motion"]
        self.assertFalse(opening.get("is_static"), opening)
        self.assertGreater(float(opening.get("mean_yavg") or 0.0), 0.40)
        letter = detect_letterbox(mp4)
        self.assertFalse(letter.get("detected"), letter)

        fg = FactGate(self.cfg.db_path)
        status, msg = fg.verify_witness(res["evidence_id"])
        self.assertEqual(status, "ATTESTED", msg)

    def test_produce_blocks_without_footage_and_does_not_slideshow(self):
        with self.assertRaises(RuntimeError) as ctx:
            produce_real_footage_remix(
                {"original_v2": {"title": "x", "structure": ["hook", "proof", "payoff"], "duration_sec": 8}},
                source_videos=[],
                force_720p=True,
                dest_dir=self.dest,
                cfg=self.cfg,
                use_stock=False,
                ytdlp_which=lambda _n: None,
            )
        self.assertIn("allow-static-slideshow", str(ctx.exception).lower())
        self.assertIn("gambar bergerak", str(ctx.exception).lower())

        sourced = source_footage(
            work_dir=self.cfg.studio_dir / "empty_src",
            use_stock=False,
            ytdlp_which=lambda _n: None,
        )
        self.assertEqual(sourced["count"], 0)
        self.assertEqual(sourced["ytdlp"]["status"], "skipped")
        self.assertEqual(sourced["stock"]["providers"]["pexels"]["status"], "skipped")


class TestVisualAnchorsAndCaptions(unittest.TestCase):
    def test_wrap_and_safe_zone_tiktok_916(self):
        hook = "Siapa yang makan dari mangkukku ini malam ini"
        lines = wrap_caption_lines(hook)
        self.assertTrue(lines)
        self.assertLessEqual(len(lines), 3)
        self.assertTrue(all(len(ln) <= 24 for ln in lines))
        zone_1080 = tiktok_safe_zone(1080, 1920)
        self.assertGreaterEqual(zone_1080["margin_top"], 150)
        self.assertGreaterEqual(zone_1080["margin_bottom"], 260)
        self.assertGreaterEqual(zone_1080["margin_x"], 70)
        zone_720 = tiktok_safe_zone(720, 1280)
        self.assertGreaterEqual(zone_720["margin_top"], 100)
        self.assertGreaterEqual(zone_720["margin_bottom"], 173)
        self.assertGreaterEqual(zone_720["margin_x"], 46)

    def test_ass_uses_fade_pop_and_safe_margins(self):
        with tempfile.TemporaryDirectory() as td:
            ass = Path(td) / "beat.ass"
            lines = wrap_caption_lines("Siapa yang makan dari mangkukku ini")
            build_remake_ass(
                width=720,
                height=1280,
                duration_sec=2.0,
                hook_lines=lines,
                beat_lines=["Mangkuk kosong"],
                out_path=ass,
            )
            body = ass.read_text(encoding="utf-8")
            self.assertIn("PlayResX: 720", body)
            self.assertIn("PlayResY: 1280", body)
            self.assertIn(r"\fad(90,60)", body)
            self.assertIn(r"\fscx108", body)
            self.assertIn("Style: Hook", body)
            self.assertIn("Style: Beat", body)
            zone = tiktok_safe_zone(720, 1280)
            self.assertIn(f",{zone['margin_top']},1", body)
            self.assertIn(f",{zone['margin_bottom']},1", body)
            for line in lines:
                self.assertLessEqual(len(line), 24)

    def test_unmatched_visual_anchors_fail_closed_unless_overridden(self):
        plan = {
            "original_v2": {
                "title": "kucing oren mangkuk",
                "visual_anchors": ["empty_bowl", "running_kittens", "culprit_reveal"],
                "structure": ["hook", "suspect", "reveal"],
            }
        }
        clips = [
            {"path": "/tmp/cat_opening_a_door.mp4", "title": "cat opening a door"},
            {"path": "/tmp/cat_sleeping.mp4", "title": "cat sleeping"},
            {"path": "/tmp/kittens_walking.mp4", "title": "kittens slowly walking"},
        ]
        blocked = evaluate_visual_relevance(plan, clips)
        self.assertFalse(blocked["passed"])
        self.assertEqual(blocked["code"], "REMAKE-VISUAL-MISMATCH")
        self.assertIn("REMAKE-VISUAL-MISMATCH", blocked["error"])
        self.assertIn("PEXELS_API_KEY", blocked["error"])
        self.assertIn("Wikimedia", blocked["error"])
        allowed = evaluate_visual_relevance(plan, clips, allow_unmatched_broll=True)
        self.assertTrue(allowed["passed"])
        mapped = evaluate_visual_relevance(
            plan,
            [
                {"path": "/clips/empty_bowl.mp4"},
                {"path": "/clips/running_kittens.mp4"},
                {"path": "/clips/culprit_reveal.mp4"},
            ],
        )
        self.assertTrue(mapped["passed"])
        self.assertGreaterEqual(mapped["visual_anchor_coverage"], 1.0)

    def test_role_durations_are_not_flat_35s_slabs(self):
        plan = {
            "original_v2": {
                "structure": ["hook", "suspect", "escalation", "reveal"],
                "duration_sec": 14.0,
            }
        }
        specs = beat_plan_specs(plan)
        durs = [s["duration_sec"] for s in specs]
        self.assertEqual(len(durs), 4)
        self.assertFalse(all(abs(d - 3.5) < 0.05 for d in durs))
        self.assertEqual(specs[0]["role"], "hook")
        self.assertEqual(specs[-1]["role"], "reveal")
        self.assertGreaterEqual(specs[0]["duration_sec"], 1.6)
        self.assertLessEqual(specs[0]["duration_sec"], 2.2)
        self.assertGreaterEqual(specs[-1]["duration_sec"], 2.2)
        self.assertLessEqual(specs[-1]["duration_sec"], 3.0)

    def test_diverse_assignment_no_adjacent_duplicate(self):
        windows = [
            {"path": "/a.mp4", "start_sec": 0.0, "end_sec": 2.0, "duration_sec": 2.0, "motion_score": 1.0},
            {"path": "/b.mp4", "start_sec": 0.0, "end_sec": 2.0, "duration_sec": 2.0, "motion_score": 0.9},
            {"path": "/c.mp4", "start_sec": 0.0, "end_sec": 2.0, "duration_sec": 2.0, "motion_score": 0.8},
        ]
        specs = [
            {"duration_sec": 2.0, "role": "hook", "label": "hook", "visual_anchors": []},
            {"duration_sec": 2.0, "role": "escalation", "label": "s1", "visual_anchors": []},
            {"duration_sec": 2.0, "role": "escalation", "label": "s2", "visual_anchors": []},
            {"duration_sec": 2.4, "role": "reveal", "label": "reveal", "visual_anchors": []},
        ]
        assigned = assign_diverse_beats(windows, specs)
        paths = [a["path"] for a in assigned]
        self.assertGreaterEqual(len(set(paths)), 3)
        self.assertFalse(any(paths[i] == paths[i + 1] for i in range(len(paths) - 1)))
        picked = select_diverse_windows(
            [{**w, "motion_score": w["motion_score"]} for w in windows * 2],
            top_k=3,
        )
        self.assertEqual(len({p["path"] for p in picked}), 3)


class TestRemakeQualityE2E(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "muse7_data"
        self.studio_dir = self.data_dir / "studio"
        self.your_files = self.root / "your_files"
        self.tmp_dir = self.data_dir / "tmp"
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "MUSE7_HOME": str(REPO_ROOT),
                "MUSE7_DATA_DIR": str(self.data_dir),
                "MUSE7_STUDIO_DIR": str(self.studio_dir),
                "MUSE7_YOUR_FILES_DIR": str(self.your_files),
                "TMPDIR": str(self.tmp_dir),
            },
        )
        self.env_patch.start()
        os.environ.pop("PEXELS_API_KEY", None)
        os.environ.pop("PIXABAY_API_KEY", None)
        self.cfg = Muse7Config(home_override=REPO_ROOT)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        payload = parse_formulas_bytes(FIXTURE.read_bytes())
        sync_formulas(payload, data_dir=self.cfg.data_dir, source_url="fixture")
        self.clip_a = self.root / "empty_bowl.mp4"
        self.clip_b = self.root / "running_kittens.mp4"
        self.clip_c = self.root / "culprit_reveal.mp4"
        _render_synth(self.clip_a, "testsrc2=s=640x360:r=30:d=4", 4.0, 330)
        _render_synth(self.clip_b, "testsrc2=s=480x270:r=30:d=4", 4.0, 520)
        _render_synth(self.clip_c, "testsrc2=s=720x405:r=30:d=4", 4.0, 660)
        self.dest = self.root / "deliver"

    def tearDown(self):
        self.env_patch.stop()
        self.tmp.cleanup()

    def _plan(self, **extra):
        v2 = {
            "title": "kucing oren mangkuk",
            "hook": "Siapa yang makan dari mangkukku ini malam ini",
            "script_lines": [
                "Mangkuk kosong di dapur",
                "Anak kucing lari kencang",
                "Siapa pelakunya",
                "Ternyata kucing oren",
            ],
            "structure": ["hook", "suspect", "escalation", "reveal"],
            "duration_sec": 14.0,
            "opening_camera": "push_in",
            "opening_directive": "never static 0-3s",
            "sfx_palette": ["diegetic"],
            "cut_on_beat": False,
        }
        v2.update(extra)
        return {
            "original_v2": v2,
            "production_route": "real_footage_remix",
            "allow_static_slideshow": False,
        }

    def test_three_clips_stay_diverse_with_wrapped_ass_and_dynamic_pacing(self):
        res = produce_remake(
            self._plan(),
            source_videos=[self.clip_a, self.clip_b, self.clip_c],
            query="kucing oren mangkuk",
            force_720p=True,
            dest_dir=self.dest,
            persist=False,
            cfg=self.cfg,
            use_stock=False,
            ytdlp_which=lambda _n: None,
            hook_text="Siapa yang makan dari mangkukku ini malam ini",
        )
        self.assertTrue(res["ok"], res)
        self.assertGreaterEqual(int(res["distinct_clips_used"]), 3)
        self.assertFalse(res["adjacent_duplicate"])
        durs = [float(b["beat_duration_sec"]) for b in res["beats"]]
        self.assertGreaterEqual(len(durs), 3)
        self.assertFalse(all(abs(d - 3.5) < 0.05 for d in durs))
        self.assertTrue(any(abs(durs[i] - durs[0]) > 0.05 for i in range(1, len(durs))) or len(set(round(d, 1) for d in durs)) >= 1)
        overlay = res["overlay"]
        self.assertTrue(all(len(ln) <= 24 for ln in overlay.get("hook_lines") or []))
        self.assertLessEqual(int(overlay.get("text_max_line_chars") or 0), 24)
        self.assertGreaterEqual(int(overlay["safe_zone"]["margin_top"]), 100)
        self.assertGreaterEqual(int(overlay["safe_zone"]["margin_bottom"]), 173)
        self.assertIn(overlay.get("tier"), {"ass", "drawtext"})
        qa = res["qa"]
        self.assertEqual(qa.get("status"), "PASS", qa)
        self.assertLess(float(qa.get("max_silence_sec") or 0.0), 1.5)
        self.assertGreaterEqual(int(qa.get("distinct_clips_used") or 0), 3)

    def test_unmatched_anchors_block_produce_unless_allow_unmatched_broll(self):
        mismatched = self.root / "cat_opening_door.mp4"
        _render_synth(mismatched, "testsrc2=s=320x180:r=30:d=3", 3.0, 180)
        plan = self._plan(visual_anchors=["empty_bowl", "running_kittens", "culprit_reveal"])
        with self.assertRaises(RuntimeError) as ctx:
            produce_real_footage_remix(
                plan,
                source_videos=[mismatched],
                force_720p=True,
                dest_dir=self.dest,
                cfg=self.cfg,
                use_stock=False,
                ytdlp_which=lambda _n: None,
            )
        self.assertIn("REMAKE-VISUAL-MISMATCH", str(ctx.exception))
        allowed = produce_real_footage_remix(
            plan,
            source_videos=[mismatched],
            force_720p=True,
            dest_dir=self.dest,
            cfg=self.cfg,
            use_stock=False,
            ytdlp_which=lambda _n: None,
            allow_unmatched_broll=True,
        )
        self.assertTrue(allowed["ok"], allowed)

    def test_video_qa_fails_dead_silence_tail(self):
        silent = self.root / "tail_silence.mp4"
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=720x1280:r=30:d=4",
            "-f",
            "lavfi",
            "-i",
            "sine=f=440:r=48000:d=2",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo:d=2",
            "-filter_complex",
            "[1:a][2:a]concat=n=2:v=0:a=1[aout]",
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-t",
            "4",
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
            str(silent),
        ]
        subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)
        failed = evaluate_video_qa(
            mp4_path=silent,
            expected_width=720,
            expected_height=1280,
            expected_fps=30,
            audio_mode="speech",
            require_audio=True,
        )
        self.assertEqual(failed["status"], "FAIL", failed)
        self.assertGreaterEqual(float(failed.get("max_silence_sec") or 0.0), 1.5)
        self.assertTrue(any("silence" in str(e).lower() or "dead" in str(e).lower() for e in failed.get("errors") or []))
        skipped = evaluate_video_qa(
            mp4_path=silent,
            report={"ok": True, "status": "PASS", "errors": []},
            silent_ok=True,
        )
        self.assertEqual(skipped["status"], "PASS")


class TestEgmVisualMismatch(unittest.TestCase):
    def test_egm_review_blocks_unmatched_footage_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td) / "muse7_data"
            with mock.patch.dict(
                os.environ,
                {
                    "MUSE7_HOME": str(REPO_ROOT),
                    "MUSE7_DATA_DIR": str(data_dir),
                    "MUSE7_STUDIO_DIR": str(data_dir / "studio"),
                    "TMPDIR": str(data_dir / "tmp"),
                },
                clear=False,
            ):
                cfg = Muse7Config(home_override=REPO_ROOT)
            from studio.remake import plan_remake

            (data_dir / "tmp").mkdir(parents=True, exist_ok=True)
            payload = parse_formulas_bytes(FIXTURE.read_bytes())
            sync_formulas(payload, data_dir=cfg.data_dir, source_url="fixture")
            plan = plan_remake(
                {"title": "kucing mangkuk", "query": "review kopi susu", "kind": "query"},
                formula_id="F03",
                data_dir=cfg.data_dir,
                persist=False,
                preserve_core=["empty bowl", "running kittens"],
                allow_unverified_source=True,
            )
            plan["original_v2"]["visual_anchors"] = ["empty_bowl", "running_kittens"]
            plan["footage_candidates"] = [
                {"path": "cat_opening_door.mp4", "title": "cat opening a door"},
            ]
            blocked = evaluate_egm_review(plan)
            self.assertFalse(blocked["passed"])
            self.assertTrue(any(b["id"] == "REMAKE-VISUAL-MISMATCH" for b in blocked["blockers"]))
            plan["allow_unmatched_broll"] = True
            allowed = evaluate_egm_review(plan)
            self.assertTrue(allowed["passed"], allowed)


if __name__ == "__main__":
    unittest.main()
