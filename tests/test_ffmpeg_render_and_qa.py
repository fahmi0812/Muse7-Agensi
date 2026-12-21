"""Integration tests for FFmpeg micro-renderer, fail-closed media_qa, surgical retry, render.lock, and 2-tier captions."""
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import Muse7Config
from core.factgate import FactGate
from studio.brief_compiler import compile_from_spec
from studio.contracts import AssetMode, EpisodeState, ExitCode
from studio.episodes import create_episode_workspace, load_episode, save_episode
from studio.ffmpeg_renderer import (
    MediaRenderError,
    RenderLockBusyError,
    _render_caption_sprite_pil,
    _select_caption_tier,
    acquire_render_lock,
    build_master_audio,
    build_scene_ass,
    concat_and_verify_episode,
    escape_ass_text,
    render_scene_microclip,
    step_episode,
)
from tools.media_qa import assert_safe_media_path, inspect_media, verify_faststart_moov, verify_rendered_video


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _three_scene_spec() -> dict:
    return {
        "title": "Audit Memori Virtio Balloon di Linux",
        "topic": "virtio balloon memory pressure 430 MiB",
        "language": "id",
        "aspect_ratio": "9:16",
        "style_preset": "cyber-forensics",
        "audio_mode": "lavfi_ambient",
        "brief_6slot": {
            "hook_tension": "Satu driver kecil menahan RAM VM tanpa terlihat.",
            "audience_stakes": "Proses build melambat saat halaman masuk swap.",
            "core_twist": "Bukan RAM fisik habis, melainkan balloon host menahan.",
            "proof_evidence": "Ambang 430 MiB memicu step-down resolusi aman.",
            "payoff_loop": "Pantau MemAvailable sebelum menjalankan encoder berat.",
        },
        "scenes": [
            {
                "scene_id": "S01",
                "duration_sec": 3.0,
                "narration": "Driver kecil ini menahan RAM VM.",
                "visual_prompt": "Dark forensic memory telemetry chart",
                "card_headline": "RAM Tertahan",
                "card_subtext": "Cek driver balloon",
            },
            {
                "scene_id": "S02",
                "duration_sec": 3.0,
                "narration": "Batas 430 MiB memicu antrean swap.",
                "visual_prompt": "Amber threshold latency chart",
                "card_headline": "Ambang 430 MiB",
                "card_subtext": "Swap melambat",
            },
            {
                "scene_id": "S03",
                "duration_sec": 3.0,
                "narration": "Pantau memori agar proses tetap stabil.",
                "visual_prompt": "Green steady worker RSS chart",
                "card_headline": "Langkah Aman",
                "card_subtext": "Resolusi stabil",
            },
        ],
    }


class TestFFmpegRenderAndQA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "muse7_data"
        self.studio_dir = self.data_dir / "studio"
        self.your_files_dir = self.root / "your_files"
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "MUSE7_DATA_DIR": str(self.data_dir),
                "MUSE7_STUDIO_DIR": str(self.studio_dir),
                "MUSE7_YOUR_FILES_DIR": str(self.your_files_dir),
            },
        )
        self.env_patch.start()
        self.cfg = Muse7Config(home_override=REPO_ROOT)

    def tearDown(self):
        self.env_patch.stop()
        self.tmp.cleanup()

    def test_1_end_to_end_3scene_720p_render_deliver_and_zero_tmp(self):
        tmp_before = set(os.listdir("/tmp"))
        ep = compile_from_spec(
            _three_scene_spec(),
            episode_id="e2e_render_demo",
            asset_mode=AssetMode.PROGRAMMATIC,
            studio_dir=self.studio_dir,
            assets_dir=REPO_ROOT / "assets",
        )
        self.assertEqual(ep["agency_state"], EpisodeState.BRIEF_LINTED)

        res = step_episode(
            "e2e_render_demo",
            force_720p=True,
            dest_dir=self.your_files_dir,
            studio_dir=self.studio_dir,
            assets_dir=REPO_ROOT / "assets",
            db_path=self.cfg.db_path,
            cfg=self.cfg,
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["exit_code"], int(ExitCode.OK))
        self.assertEqual(res["agency_state"], EpisodeState.DELIVERED)

        dest_ep_dir = self.your_files_dir / "e2e_render_demo"
        mp4_path = dest_ep_dir / "e2e_render_demo.mp4"
        sheet_path = dest_ep_dir / "e2e_render_demo_sheet6.jpg"
        pack_path = dest_ep_dir / "publish_pack.md"

        self.assertTrue(mp4_path.is_file() and mp4_path.stat().st_size > 1024)
        self.assertTrue(sheet_path.is_file() and sheet_path.stat().st_size > 0)
        self.assertTrue(pack_path.is_file() and pack_path.stat().st_size > 0)
        self.assertTrue(verify_faststart_moov(mp4_path))

        qa_rep = verify_rendered_video(
            mp4_path,
            expected_width=720,
            expected_height=1280,
            expected_fps=30,
            audio_mode="lavfi_ambient",
            require_audio=True,
        )
        self.assertTrue(qa_rep.ok, qa_rep.to_dict())
        self.assertEqual(qa_rep.video_codec, "h264")
        self.assertEqual(qa_rep.pix_fmt, "yuv420p")
        self.assertEqual(qa_rep.audio_codec, "aac")
        self.assertLessEqual(qa_rep.av_drift_sec, 0.15)
        self.assertIsNotNone(qa_rep.integrated_lufs)
        self.assertGreaterEqual(qa_rep.integrated_lufs, -27.0)
        self.assertLessEqual(qa_rep.integrated_lufs, -19.0)

        # Verify BT.709 tv range via ffprobe
        probe = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=color_space,color_range",
                    "-of",
                    "json",
                    str(mp4_path),
                ],
                text=True,
            )
        )
        v_meta = probe["streams"][0]
        self.assertEqual(v_meta.get("color_space"), "bt709")
        self.assertEqual(v_meta.get("color_range"), "tv")

        # FactGate witness on final delivered paths with media_verify rank
        fg = FactGate(self.cfg.db_path)
        ev_status, ev_msg = fg.verify_witness("studio_e2e_render_demo")
        self.assertEqual(ev_status, "ATTESTED", ev_msg)
        self.assertFalse(fg.can_attest("studio_e2e_render_demo", "other")[0])

        # Intermediate scene clips pruned
        ep_dir = self.studio_dir / "episodes" / "e2e_render_demo"
        self.assertEqual(list((ep_dir / "renders").glob("S*.mp4")), [])

        tmp_after = set(os.listdir("/tmp"))
        self.assertEqual(tmp_after - tmp_before, set())

    def test_2_verify_rendered_video_rejects_black_frozen_truncated_and_unsafe(self):
        # Unsafe paths
        with self.assertRaises(ValueError):
            assert_safe_media_path(Path("-i"))
        with self.assertRaises(ValueError):
            assert_safe_media_path(Path("https://example.com/v.mp4"))
        with self.assertRaises(PermissionError):
            assert_safe_media_path(self.root / ".env")
        with self.assertRaises(ValueError):
            assert_safe_media_path(self.root)

        # Missing & truncated inspect_media fail-closed
        missing_res = inspect_media(self.root / "missing.mp4")
        self.assertEqual(missing_res["status"], "FAIL")
        self.assertFalse(missing_res["ok"])
        self.assertIn("basic_file_info", missing_res)

        trunc_mp4 = self.root / "truncated.mp4"
        trunc_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        trunc_rep = verify_rendered_video(trunc_mp4, 720, 1280)
        self.assertFalse(trunc_rep.ok)
        self.assertEqual(trunc_rep.status, "FAIL")

        # All-black MP4 rejected
        black_mp4 = self.root / "all_black.mp4"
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
                "-filter_threads",
                "1",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=720x1280:r=30:d=2.5",
                "-f",
                "lavfi",
                "-i",
                "sine=f=220:r=48000:d=2.5",
                "-af",
                "loudnorm=I=-23:TP=-1.5:LRA=7",
                "-c:v",
                "libx264",
                "-x264-params",
                "threads=1:lookahead-threads=1:sync-lookahead=0:rc-lookahead=8:ref=1:bframes=2",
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
                str(black_mp4),
            ],
            check=True,
        )
        black_rep = verify_rendered_video(black_mp4, 720, 1280, audio_mode="lavfi_ambient")
        self.assertFalse(black_rep.ok)
        self.assertGreater(len(black_rep.black_intervals), 0)

        # Frozen non-black MP4 rejected
        frozen_mp4 = self.root / "frozen.mp4"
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
                "-filter_threads",
                "1",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=720x1280:r=30:d=2.5",
                "-f",
                "lavfi",
                "-i",
                "sine=f=220:r=48000:d=2.5",
                "-af",
                "loudnorm=I=-23:TP=-1.5:LRA=7",
                "-c:v",
                "libx264",
                "-x264-params",
                "threads=1:lookahead-threads=1:sync-lookahead=0:rc-lookahead=8:ref=1:bframes=2",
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
                str(frozen_mp4),
            ],
            check=True,
        )
        frozen_rep = verify_rendered_video(frozen_mp4, 720, 1280, audio_mode="lavfi_ambient")
        self.assertFalse(frozen_rep.ok)
        self.assertGreater(len(frozen_rep.freeze_intervals), 0)

    def test_3_surgical_one_retry_black_s02_preserves_s01_hash(self):
        ep = compile_from_spec(
            _three_scene_spec(),
            episode_id="surgical_retry_ep",
            asset_mode=AssetMode.PROGRAMMATIC,
            studio_dir=self.studio_dir,
            assets_dir=REPO_ROOT / "assets",
        )
        ep_dir = create_episode_workspace("surgical_retry_ep", studio_dir=self.studio_dir)
        w, h = 720, 1280
        ep["locked_width"] = w
        ep["locked_height"] = h
        ep["agency_state"] = EpisodeState.READY_TO_RENDER

        master_audio, _, _ = build_master_audio(ep, ep_dir, cfg=self.cfg, fps=30)
        save_episode(ep, studio_dir=self.studio_dir)

        for sc in ep["scenes"]:
            render_scene_microclip(
                ep,
                sc,
                ep_dir,
                width=w,
                height=h,
                threads=1,
                fps=30,
                cfg=self.cfg,
                assets_dir=REPO_ROOT / "assets",
            )

        s01_path = ep_dir / "renders" / "S01.mp4"
        s02_path = ep_dir / "renders" / "S02.mp4"
        s01_hash_before = _file_sha256(s01_path)

        # Inject all-black S02 matching exact target_frames and codec profile
        s02_frames = int(ep["scenes"][1]["target_frames"])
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
                "-filter_threads",
                "1",
                "-f",
                "lavfi",
                "-i",
                f"color=c=black:s={w}x{h}:r=30",
                "-frames:v",
                str(s02_frames),
                "-r",
                "30",
                "-an",
                "-c:v",
                "libx264",
                "-x264-params",
                "threads=1:lookahead-threads=1:sync-lookahead=0:rc-lookahead=8:ref=1:bframes=2",
                "-profile:v",
                "high",
                "-level:v",
                "4.0",
                "-preset",
                "veryfast",
                "-pix_fmt",
                "yuv420p",
                "-colorspace",
                "bt709",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-color_range",
                "tv",
                "-video_track_timescale",
                "15360",
                str(s02_path),
            ],
            check=True,
        )

        rep = concat_and_verify_episode(
            ep,
            ep_dir,
            master_audio,
            width=w,
            height=h,
            threads=1,
            fps=30,
            cfg=self.cfg,
            assets_dir=REPO_ROOT / "assets",
            studio_dir=self.studio_dir,
        )
        self.assertTrue(rep.ok, rep.to_dict())
        self.assertEqual(_file_sha256(s01_path), s01_hash_before)

        reloaded = load_episode("surgical_retry_ep", studio_dir=self.studio_dir)
        self.assertEqual(reloaded["agency_state"], EpisodeState.VERIFIED)
        self.assertEqual(reloaded["scenes"][1]["visual_source"], "local_card")
        self.assertEqual(reloaded["scenes"][1]["camera"]["motion"], "push_in_subtle")

    def test_4_render_lock_contention_returns_exit_11(self):
        ep = compile_from_spec(
            _three_scene_spec(),
            episode_id="lock_contention_ep",
            asset_mode=AssetMode.PROGRAMMATIC,
            studio_dir=self.studio_dir,
            assets_dir=REPO_ROOT / "assets",
        )
        ep["agency_state"] = EpisodeState.READY_TO_RENDER
        save_episode(ep, studio_dir=self.studio_dir)
        ep_json_path = self.studio_dir / "episodes" / "lock_contention_ep" / "episode.json"
        before_json = ep_json_path.read_text(encoding="utf-8")

        self.cfg.render_lock_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.cfg.render_lock_path, "a+", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                with self.assertRaises(RenderLockBusyError):
                    with acquire_render_lock(self.cfg.render_lock_path, timeout_sec=0.2):
                        pass

                orig_acq = acquire_render_lock

                def _fast_timeout_lock(lp, timeout_sec=5.0):
                    return orig_acq(lp, timeout_sec=0.15)

                with mock.patch("studio.ffmpeg_renderer.acquire_render_lock", side_effect=_fast_timeout_lock):
                    res = step_episode(
                        "lock_contention_ep",
                        studio_dir=self.studio_dir,
                        assets_dir=REPO_ROOT / "assets",
                        db_path=self.cfg.db_path,
                        cfg=self.cfg,
                    )
                self.assertFalse(res["ok"])
                self.assertEqual(res["exit_code"], int(ExitCode.RENDER_LOCK_BUSY))
                self.assertEqual(ep_json_path.read_text(encoding="utf-8"), before_json)
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)

    def test_5_ass_escaping_and_caption_cascade_tiers_and_fail_closed(self):
        escaped = escape_ass_text(r"A {bold} \N C}")
        self.assertEqual(escaped, r"A \{bold\} \\N C\}")

        scene = {
            "scene_id": "S01",
            "captions": [
                {"text": r"Cek {tag} \x", "start_sec": 0.0, "end_sec": 1.5, "highlight_word": "Cek"}
            ],
        }
        ass_out = self.root / "captions" / "S01.ass"
        build_scene_ass(scene, 720, 1280, {"font_scale": 0.038, "outline_px": 4}, ass_out)
        ass_txt = ass_out.read_text(encoding="utf-8")
        self.assertIn(r"Cek \{tag\} \\x", ass_txt)

        # Tier selection & fail-closed
        self.assertEqual(_select_caption_tier({"ass": True, "drawtext": True, "pil": True}), "ass")
        self.assertEqual(_select_caption_tier({"ass": False, "drawtext": True, "pil": False}), "drawtext")
        self.assertEqual(_select_caption_tier({"ass": False, "drawtext": False, "pil": True}), "pil")
        with self.assertRaises(MediaRenderError) as ctx:
            _select_caption_tier({"ass": False, "drawtext": False, "pil": False})
        self.assertEqual(ctx.exception.exit_code, int(ExitCode.MEDIA_RENDER_OR_QA_FAILED))

        # Tier 1B real FFmpeg drawtext render when ass=False
        ep = compile_from_spec(
            _three_scene_spec(),
            episode_id="tier_drawtext_ep",
            asset_mode=AssetMode.PROGRAMMATIC,
            studio_dir=self.studio_dir,
            assets_dir=REPO_ROOT / "assets",
        )
        ep_dir = create_episode_workspace("tier_drawtext_ep", studio_dir=self.studio_dir)
        ep["scenes"][0]["target_frames"] = 45
        with mock.patch(
            "studio.ffmpeg_renderer.probe_ffmpeg_capabilities",
            return_value={
                "ffmpeg": True,
                "ffprobe": True,
                "libx264": True,
                "aac": True,
                "ass": False,
                "drawtext": True,
                "dejavu_sans_bold": Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf").is_file(),
                "dejavu_sans_bold_path": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "pil": False,
                "local_tts": False,
            },
        ):
            clip_dt = render_scene_microclip(
                ep,
                ep["scenes"][0],
                ep_dir,
                width=720,
                height=1280,
                cfg=self.cfg,
                assets_dir=REPO_ROOT / "assets",
            )
            self.assertTrue(clip_dt.is_file() and clip_dt.stat().st_size > 1024)
            self.assertTrue((ep_dir / "captions" / "S01_c0.txt").is_file())

        # Tier 2 PIL sprite close/cleanup verification (works with real or stub PIL)
        closed_flags = []

        class _StubImg:
            def save(self, out_p, format=None):
                Path(out_p).write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

            def close(self):
                closed_flags.append(True)

        class _StubDraw:
            def textbbox(self, xy, text, font=None):
                return (0, 0, 120, 32)

            def text(self, xy, text, font=None, fill=None):
                pass

        stub_image_mod = types.SimpleNamespace(new=lambda mode, size, color: _StubImg())
        stub_draw_mod = types.SimpleNamespace(Draw=lambda img: _StubDraw())
        stub_font_mod = types.SimpleNamespace(
            truetype=lambda p, s: object(),
            load_default=lambda: object(),
        )
        stub_pil_pkg = types.ModuleType("PIL")
        stub_pil_pkg.Image = stub_image_mod
        stub_pil_pkg.ImageDraw = stub_draw_mod
        stub_pil_pkg.ImageFont = stub_font_mod

        sprite_out = self.root / "captions" / "S01_c0.png"
        with mock.patch.dict(
            sys.modules,
            {
                "PIL": stub_pil_pkg,
                "PIL.Image": stub_image_mod,
                "PIL.ImageDraw": stub_draw_mod,
                "PIL.ImageFont": stub_font_mod,
            },
        ):
            res_sp = _render_caption_sprite_pil("Tes Tier 2", 720, 1280, sprite_out, font_size=32)
        self.assertEqual(res_sp, sprite_out)
        self.assertTrue(sprite_out.is_file())
        self.assertEqual(closed_flags, [True])


if __name__ == "__main__":
    unittest.main()
