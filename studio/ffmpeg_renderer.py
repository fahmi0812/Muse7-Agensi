"""Stateless per-scene FFmpeg micro-renderer, audio master, 2-tier caption cascade, and coroutine driver."""
import errno
import fcntl
import gc
import json
import logging
import math
import os
import re
import subprocess
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from core.config import Muse7Config, load_config
from core.resource_governor import ResourceGovernor
from core.resource_reaper import ResourceReaper
from core.taint_guard import TaintGuard
from core.wave_coordinator import WaveCoordinator
from registry.capability_registry import CapabilityRegistry, probe_ffmpeg_capabilities
from studio.contracts import (
    AssetMode,
    CameraSpec,
    EpisodeState,
    ExitCode,
    MediaQAReport,
    resolve_overlay_profile,
)
from studio.delivery import deliver_episode
from studio.episodes import (
    clear_scene_renders,
    create_episode_workspace,
    get_episode_dir,
    load_episode,
    now_iso,
    resolve_safe_path,
    save_episode,
)
from studio.linter import EN_STOPWORDS, ID_STOPWORDS, lint_episode
from studio.presets import load_camera_grammar, load_color_grade, load_preset
from studio.prompt_compiler import compile_host_syscall_batch
from tools.media_qa import assert_safe_media_path, verify_rendered_video

_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_DEFAULT_EDITORIAL_FONTS: Tuple[str, ...] = (
    "Plus Jakarta Sans",
    "Inter",
    "Montserrat",
    "Noto Sans",
    "Liberation Sans",
    "DejaVu Sans",
)
_CONTENT_WORD_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_DISCLOSURE_SAFETY_RE = re.compile(
    r"(?:simulasi\s+ai|demo\s+ai|konten\s+ai|ai-generated|dibuat\s+dengan\s+ai|"
    r"hasil\s+dapat\s+berbeda|tergantung|ilustrasi|\bbpom\b)",
    re.IGNORECASE,
)
_STOPWORDS_ALL = ID_STOPWORDS | EN_STOPWORDS


@lru_cache(maxsize=8)
def resolve_editorial_font(
    preferred: Optional[Tuple[str, ...]] = None,
    fallback_path: str = "",
) -> Tuple[str, str]:
    """Pure-Python font discovery scanning .ttf/.otf files without subprocess calls."""
    families = preferred if preferred else _DEFAULT_EDITORIAL_FONTS
    roots = [Path("/usr/share/fonts"), Path(os.path.expanduser("~/.local/share/fonts"))]
    font_files: List[Tuple[str, Path]] = []
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in filenames:
                low = fn.lower()
                if not (low.endswith(".ttf") or low.endswith(".otf")):
                    continue
                p = Path(dirpath) / fn
                norm_stem = re.sub(r"[^a-z0-9]+", "", p.stem.lower())
                font_files.append((norm_stem, p))

    def _weight_rank(stem: str) -> Tuple[int, int]:
        is_italic = 1 if ("italic" in stem or "oblique" in stem) else 0
        if "regular" in stem:
            return (is_italic, 0)
        if "medium" in stem:
            return (is_italic, 1)
        if "bold" in stem and "semibold" not in stem and "extrabold" not in stem:
            return (is_italic, 2)
        if "mono" in stem or "condensed" in stem or "narrow" in stem:
            return (is_italic, 4)
        return (is_italic, 3)

    for family in families:
        norm_fam = re.sub(r"[^a-z0-9]+", "", family.lower())
        if not norm_fam:
            continue
        matches = [(stem, p) for stem, p in font_files if norm_fam in stem]
        if matches:
            matches.sort(key=lambda item: (_weight_rank(item[0]), len(item[0]), str(item[1])))
            return (family, str(matches[0][1]))

    return ("DejaVu Sans", fallback_path)


def _hex_to_ass_color(hex_str: str, opacity: float = 1.0, fallback: str = "#FFFFFF") -> str:
    """Convert #RRGGBB (or #RGB) + opacity [0..1] into ASS &HAABBGGRR with inverted alpha."""
    raw = str(hex_str or "").strip().lstrip("#")
    if len(raw) == 3 and all(c in "0123456789abcdefABCDEF" for c in raw):
        raw = "".join(c * 2 for c in raw)
    if len(raw) != 6 or not all(c in "0123456789abcdefABCDEF" for c in raw):
        fb = str(fallback or "#FFFFFF").strip().lstrip("#")
        if len(fb) == 3 and all(c in "0123456789abcdefABCDEF" for c in fb):
            fb = "".join(c * 2 for c in fb)
        raw = fb if len(fb) == 6 else "FFFFFF"
    op = max(0.0, min(1.0, float(opacity)))
    aa = int(round((1.0 - op) * 255.0))
    rr = int(raw[0:2], 16)
    gg = int(raw[2:4], 16)
    bb = int(raw[4:6], 16)
    return f"&H{aa:02X}{bb:02X}{gg:02X}{rr:02X}"


def _content_tokens(text: str) -> set:
    return {
        tok
        for tok in _CONTENT_WORD_RE.findall(str(text or "").lower())
        if len(tok) >= 2 and tok not in _STOPWORDS_ALL
    }


def _filter_scene_captions(
    scene: Dict[str, Any],
    chunks: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Suppress duplicate or card-role captions transiently without ever dropping safety disclosures."""
    if not chunks:
        return []
    card_role = str(scene.get("card_role") or "").strip().lower()
    explicit_suppress = scene.get("suppress_captions") is True or card_role in (
        "product_card",
        "end_card",
        "info_panel",
    )
    card_text = f"{scene.get('card_headline') or ''} {scene.get('card_subtext') or ''}".strip()
    card_toks = _content_tokens(card_text)

    kept: List[Dict[str, Any]] = []
    for ch in chunks:
        raw_txt = str(ch.get("text") or "").strip()
        if not raw_txt:
            continue
        if _DISCLOSURE_SAFETY_RE.search(raw_txt):
            kept.append(ch)
            continue
        if explicit_suppress:
            continue
        sub_toks = _content_tokens(raw_txt)
        if len(sub_toks) >= 2 and card_toks:
            overlap = len(sub_toks & card_toks) / float(len(sub_toks))
            if overlap >= 0.70:
                continue
        kept.append(ch)
    return kept


class RenderLockBusyError(RuntimeError):
    """Raised when render.lock cannot be acquired before timeout."""


class MediaRenderError(RuntimeError):
    """Raised when rendering fails or caption tiers are unavailable."""

    def __init__(self, exit_code: int, message: str):
        self.exit_code = int(exit_code)
        super().__init__(message)


@contextmanager
def acquire_render_lock(lock_path: Path, timeout_sec: float = 5.0) -> Iterator[Path]:
    """Acquire an exclusive non-blocking flock on render.lock with bounded retry."""
    lp = Path(lock_path)
    lp.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lp, "a+", encoding="utf-8")
    deadline = time.monotonic() + max(0.0, float(timeout_sec))
    acquired = False
    try:
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    raise
                if time.monotonic() >= deadline:
                    raise RenderLockBusyError(f"Render lock busy: {lp}") from exc
                time.sleep(0.1)
        yield lp
    finally:
        if acquired:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError as exc:
                logging.getLogger(__name__).debug("Failed to unlock render lock %s: %s", lp, exc)
        fh.close()


def _is_valid_image_file(path: Path) -> bool:
    try:
        p = Path(path)
        if not p.is_file() or p.stat().st_size < 1024:
            return False
        with open(p, "rb") as fh:
            hdr = fh.read(12)
        if hdr.startswith(b"\x89PNG\r\n\x1a\n"):
            return True
        if hdr.startswith(b"\xff\xd8\xff"):
            return True
        if len(hdr) >= 12 and hdr[:4] == b"RIFF" and hdr[8:12] == b"WEBP":
            return True
        return False
    except OSError:
        return False


def reconcile_host_assets(
    episode: Dict[str, Any],
    episode_dir: Path,
    mark_refused: Optional[List[str]] = None,
    allow_card_fallback: bool = False,
) -> Dict[str, Any]:
    """Verify staged host_image magic bytes & size; apply 0-retry local_card fallback when permitted."""
    ep_dir = Path(episode_dir).resolve()
    refused = {s.strip().upper() for s in (mark_refused or []) if s and s.strip()}

    batch = episode.get("host_batch")
    if not isinstance(batch, dict):
        batch_file = resolve_safe_path(ep_dir, "host_syscall_batch.json")
        if batch_file.is_file():
            batch = json.loads(batch_file.read_text(encoding="utf-8"))

    item_map: Dict[str, str] = {}
    if isinstance(batch, dict):
        for it in batch.get("items") or []:
            if isinstance(it, dict) and it.get("target_id") and it.get("output_path"):
                item_map[str(it["target_id"])] = str(it["output_path"])

    missing: List[Dict[str, str]] = []
    fallback_applied: List[str] = []
    verified: List[str] = []

    for sc in episode.get("scenes") or []:
        if sc.get("visual_source") != "host_image":
            continue
        sid = str(sc.get("scene_id") or "")
        raw_out = item_map.get(sid)
        if raw_out:
            cand = Path(raw_out)
            img_path = cand if cand.is_absolute() else resolve_safe_path(ep_dir, raw_out)
        else:
            img_path = resolve_safe_path(ep_dir, f"assets/{sid}.webp")

        if sid.upper() in refused:
            sc["visual_source"] = "local_card"
            fallback_applied.append(sid)
            continue

        if _is_valid_image_file(img_path):
            verified.append(sid)
            continue

        if allow_card_fallback:
            sc["visual_source"] = "local_card"
            fallback_applied.append(sid)
        else:
            missing.append({"scene_id": sid, "expected_path": str(img_path)})

    return {
        "ready": len(missing) == 0,
        "verified": verified,
        "missing": missing,
        "fallback_applied": fallback_applied,
    }


def _make_coordinator(cfg: Muse7Config) -> WaveCoordinator:
    limits = cfg.get_resource_limits()
    gov = ResourceGovernor(limits=limits)
    reaper = ResourceReaper(cfg.data_dir)
    tg = TaintGuard(
        denied_commands=cfg.autonomy.get("denied_commands"),
        protected_paths=cfg.autonomy.get("protected_paths"),
    )
    return WaveCoordinator(
        data_dir=cfg.data_dir,
        governor=gov,
        reaper=reaper,
        taint_guard=tg,
        nice_level=int(limits.get("nice_level", 10)),
        workspace_dir=cfg.home,
        rss_budget_mib=float(limits.get("rss_budget_mib", 235)),
    )


def _probe_audio_duration(audio_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-protocol_whitelist",
        "file,pipe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=duration",
        "-of",
        "json",
        str(audio_path),
    ]
    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
    if res.returncode != 0:
        raise MediaRenderError(
            ExitCode.MEDIA_RENDER_OR_QA_FAILED,
            f"ffprobe failed on master audio {audio_path}: {res.stderr.strip()}",
        )
    data = json.loads(res.stdout or "{}")
    fmt_dur = (data.get("format") or {}).get("duration")
    for raw in [fmt_dur] + [s.get("duration") for s in (data.get("streams") or []) if isinstance(s, dict)]:
        if raw is not None and str(raw).upper() != "N/A":
            val = float(raw)
            if val > 0.0:
                return val
    raise MediaRenderError(ExitCode.MEDIA_RENDER_OR_QA_FAILED, f"Could not determine duration for {audio_path}")


def _probe_video_resolution(mp4_path: Path) -> Optional[Tuple[int, int]]:
    if not mp4_path.is_file() or mp4_path.stat().st_size <= 1024:
        return None
    cmd = [
        "ffprobe",
        "-protocol_whitelist",
        "file,pipe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "json",
        str(mp4_path),
    ]
    try:
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
        if res.returncode != 0:
            return None
        data = json.loads(res.stdout or "{}")
        streams = data.get("streams") or []
        if not streams:
            return None
        return int(streams[0]["width"]), int(streams[0]["height"])
    except Exception:
        return None


def _allocate_bresenham_frames(scenes: List[Dict[str, Any]], audio_sec: float, fps: int = 30) -> List[int]:
    n = len(scenes)
    if n == 0:
        return []
    total_frames = max(n * fps, round(audio_sec * fps))
    durs = [max(0.1, float(sc.get("duration_sec") or 3.0)) for sc in scenes]
    total_scene_dur = sum(durs)

    frames: List[int] = []
    cum_prev = 0
    cum_dur = 0.0
    for d in durs:
        cum_dur += d
        cum_i = round(total_frames * cum_dur / total_scene_dur)
        f_i = max(fps, cum_i - cum_prev)
        frames.append(f_i)
        cum_prev += f_i

    diff = sum(frames) - total_frames
    idx = n - 1
    while diff > 0 and idx >= 0:
        spare = frames[idx] - fps
        if spare > 0:
            take = min(spare, diff)
            frames[idx] -= take
            diff -= take
        idx -= 1
    if diff < 0:
        frames[-1] += (-diff)

    for sc, f_cnt in zip(scenes, frames):
        sc["target_frames"] = int(f_cnt)
    return frames


def build_master_audio(
    episode: Dict[str, Any],
    episode_dir: Path,
    audio_path: Optional[Path] = None,
    coordinator: Optional[WaveCoordinator] = None,
    cfg: Optional[Muse7Config] = None,
    fps: int = 30,
    allow_ambient_fallback: bool = True,
) -> Tuple[Path, float, str]:
    """Build loudness-normalized 48 kHz stereo master_audio.m4a and lock cumulative scene frames."""
    resolved_cfg = cfg or load_config()
    coord = coordinator or _make_coordinator(resolved_cfg)
    ep_dir = Path(episode_dir).resolve()
    master_m4a = resolve_safe_path(ep_dir, "audio/master_audio.m4a")
    master_m4a.parent.mkdir(parents=True, exist_ok=True)

    scenes: List[Dict[str, Any]] = list(episode.get("scenes") or [])
    total_dur = max(1.0, sum(float(sc.get("duration_sec") or 3.0) for sc in scenes))
    limits = resolved_cfg.get_resource_limits()
    timeout_s = float(limits.get("worker_timeout_s", 90))

    caps = probe_ffmpeg_capabilities()
    actual_mode = "lavfi_ambient"

    if audio_path is not None:
        safe_in = assert_safe_media_path(Path(audio_path))
        if not safe_in.is_file() or safe_in.stat().st_size == 0:
            raise FileNotFoundError(f"User audio file missing or empty: {safe_in}")
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-protocol_whitelist",
            "file,pipe",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-i",
            str(safe_in),
            "-af",
            "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(master_m4a),
        ]
        res = coord.run_worker(cmd, timeout_sec=timeout_s)
        if res.exit_code == -3:
            raise MediaRenderError(ExitCode.ABORT_PRESSURE, res.stderr)
        if res.exit_code != 0 or not master_m4a.is_file() or master_m4a.stat().st_size == 0:
            raise MediaRenderError(
                ExitCode.MEDIA_RENDER_OR_QA_FAILED,
                f"Failed to normalize user audio: {res.stderr}",
            )
        actual_mode = "user_audio"
    else:
        used_tts = False
        ep_audio_mode = str(episode.get("audio_mode") or "").strip().lower()
        if (
            ep_audio_mode in ("tts", "speech")
            and caps.get("local_tts")
            and not CapabilityRegistry(resolved_cfg.db_path).is_capability_locked("tts")
        ):
            raw_wav = resolve_safe_path(ep_dir, "audio/tts_raw.wav")
            full_text = " ".join(str(sc.get("narration") or "") for sc in scenes).strip()
            if full_text:
                tts_res = coord.run_worker(
                    [str(caps["local_tts_path"]), "--text", full_text, "--output", str(raw_wav)],
                    timeout_sec=timeout_s,
                )
                if tts_res.exit_code == 0 and raw_wav.is_file() and raw_wav.stat().st_size >= 1024:
                    norm_cmd = [
                        "ffmpeg",
                        "-nostdin",
                        "-protocol_whitelist",
                        "file,pipe",
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-threads",
                        "1",
                        "-i",
                        str(raw_wav),
                        "-af",
                        "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "128k",
                        "-ar",
                        "48000",
                        "-ac",
                        "2",
                        str(master_m4a),
                    ]
                    norm_res = coord.run_worker(norm_cmd, timeout_sec=timeout_s)
                    if norm_res.exit_code == 0 and master_m4a.is_file() and master_m4a.stat().st_size > 0:
                        actual_mode = "tts"
                        used_tts = True

        if not used_tts:
            if not allow_ambient_fallback:
                raise RuntimeError("TTS audio unavailable and allow_ambient_fallback=False for frame_sequence_tts")
            fade_out_st = max(0.0, total_dur - 0.4)
            fc = (
                f"[0:a]volume=0.12[s1];"
                f"[1:a]volume=0.06[s2];"
                f"[2:a]lowpass=f=600,highpass=f=60,volume=0.25[air];"
                f"[s1][s2][air]amix=inputs=3:duration=shortest,lowpass=f=420,"
                f"afade=t=in:st=0:d=0.35,afade=t=out:st={fade_out_st:.3f}:d=0.4,"
                f"loudnorm=I=-23:TP=-1.5:LRA=7[aout]"
            )
            amb_cmd = [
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
                f"sine=f=110:r=48000:d={total_dur:.3f}",
                "-f",
                "lavfi",
                "-i",
                f"sine=f=165:r=48000:d={total_dur:.3f}",
                "-f",
                "lavfi",
                "-i",
                f"anoisesrc=color=pink:r=48000:a=0.02:d={total_dur:.3f}",
                "-filter_complex",
                fc,
                "-map",
                "[aout]",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-ar",
                "48000",
                "-ac",
                "2",
                str(master_m4a),
            ]
            amb_res = coord.run_worker(amb_cmd, timeout_sec=timeout_s)
            if amb_res.exit_code == -3:
                raise MediaRenderError(ExitCode.ABORT_PRESSURE, amb_res.stderr)
            if amb_res.exit_code != 0 or not master_m4a.is_file() or master_m4a.stat().st_size == 0:
                raise MediaRenderError(
                    ExitCode.MEDIA_RENDER_OR_QA_FAILED,
                    f"Failed to synthesize lavfi ambient master audio: {amb_res.stderr}",
                )
            actual_mode = "lavfi_ambient"

    audio_sec = _probe_audio_duration(master_m4a)
    _allocate_bresenham_frames(scenes, audio_sec, fps=fps)
    episode["audio_mode"] = actual_mode
    episode["audio_duration_sec"] = round(audio_sec, 4)
    return master_m4a, audio_sec, actual_mode


def escape_ass_text(text: str) -> str:
    """Escape backslashes, ASS override braces, and newlines for safe .ass Dialogue lines."""
    cleaned = _CTRL_CHARS_RE.sub(lambda m: "\n" if m.group(0) == "\n" else " ", str(text or ""))
    escaped = cleaned.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    return escaped.replace("\n", "\\N").strip()


def _format_ass_time(sec: float) -> str:
    total_cs = max(0, int(round(sec * 100.0)))
    h = total_cs // 360000
    rem = total_cs % 360000
    m = rem // 6000
    rem = rem % 6000
    s = rem // 100
    cs = rem % 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ffmpeg_filter_path(path: Path) -> str:
    return str(path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def build_scene_ass(
    scene: Dict[str, Any],
    width: int,
    height: int,
    caption_style: Dict[str, Any],
    out_path: Path,
    overlay_profile: Optional[Dict[str, Any]] = None,
) -> Path:
    """Write a safe-zone ASS subtitle file for one scene with escaped override braces."""
    is_portrait = height > width
    margin_v = int(height * (0.28 if is_portrait else 0.14))
    margin_l = int(width * (0.08 if is_portrait else 0.10))
    margin_r = int(width * (0.15 if is_portrait else 0.10))
    font_size = max(24, int(height * float(caption_style.get("font_scale", 0.038))))

    if overlay_profile is None:
        font_name = "DejaVu Sans"
        primary_col = "&H00FFFFFF"
        secondary_col = "&H00FFFFFF"
        outline_col = "&H00000000"
        back_col = "&H64000000"
        outline_px = int(caption_style.get("outline_px", 4))
        shadow_px = 0
        blur_px = 0.0
        prof_fade_ms = 0
    else:
        font_name, _font_path = resolve_editorial_font()
        primary_hex = str(caption_style.get("primary_hex") or "#FFF9F5")
        highlight_hex = str(caption_style.get("highlight_hex") or "#EFE4DC")
        outline_hex = str(overlay_profile.get("outline_hex") or caption_style.get("outline_hex") or "#000000")
        outline_alpha = float(
            overlay_profile.get("outline_alpha", 0.60 if overlay_profile.get("mode") == "frameless" else 0.85)
        )
        bg_alpha = float(
            overlay_profile.get("bg_alpha_max", 0.38 if overlay_profile.get("mode") == "frameless" else 0.85)
        )
        primary_col = _hex_to_ass_color(primary_hex, 1.0, "#FFF9F5")
        secondary_col = _hex_to_ass_color(highlight_hex, 1.0, "#EFE4DC")
        outline_col = _hex_to_ass_color(outline_hex, outline_alpha, "#000000")
        back_col = _hex_to_ass_color("#000000", bg_alpha, "#000000")
        outline_px = int(overlay_profile.get("outline_px", caption_style.get("outline_px", 1)))
        shadow_px = int(overlay_profile.get("shadow_px", 2 if overlay_profile.get("mode") == "frameless" else 1))
        blur_px = float(overlay_profile.get("blur_px", 0.0))
        prof_fade_ms = int(overlay_profile.get("fade_ms", 250))

    lines: List[str] = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font_name},{font_size},{primary_col},{secondary_col},{outline_col},{back_col},"
        f"1,0,0,0,100,100,0,0,1,{outline_px},{shadow_px},2,{margin_l},{margin_r},{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    for chunk in scene.get("captions") or []:
        if not isinstance(chunk, dict):
            continue
        raw_txt = str(chunk.get("text") or "").strip()
        if not raw_txt:
            continue
        t0 = float(chunk.get("start_sec", 0.0))
        t1 = float(chunk.get("end_sec", 0.5))
        dur = max(0.0, t1 - t0)
        st = _format_ass_time(t0)
        en = _format_ass_time(t1)
        prefix = ""
        if overlay_profile is not None:
            tags: List[str] = []
            if blur_px > 0.0:
                tags.append(f"\\blur{blur_px:g}")
            if dur >= 0.05 and prof_fade_ms > 0:
                fade_ms = min(prof_fade_ms, int(dur * 350.0))
                if fade_ms > 0:
                    tags.append(f"\\fad({fade_ms},{fade_ms})")
            if tags:
                prefix = "{" + "".join(tags) + "}"
        lines.append(f"Dialogue: 0,{st},{en},Default,,0,0,0,,{prefix}{escape_ass_text(raw_txt)}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def _render_caption_sprite_pil(
    text: str,
    width: int,
    height: int,
    out_path: Path,
    font_size: int = 36,
) -> Optional[Path]:
    """Tier 2 lazy-PIL RGBA caption sprite renderer with explicit buffer release before ffmpeg."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None

    box_w = max(64, int(width * 0.76))
    box_h = max(32, int(height * 0.14))
    img = None
    try:
        img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if Path(font_path).is_file():
            font = ImageFont.truetype(font_path, max(16, font_size))
        else:
            font = ImageFont.load_default()

        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = max(4, (box_w - tw) // 2)
        ty = max(4, (box_h - th) // 2)
        for dx, dy in ((-2, -2), (2, -2), (-2, 2), (2, 2)):
            draw.text((tx + dx, ty + dy), text, font=font, fill=(0, 0, 0, 230))
        draw.text((tx, ty), text, font=font, fill=(255, 255, 255, 255))

        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, format="PNG")
    finally:
        if img is not None:
            img.close()
            del img
        gc.collect()
    return out_path


def _wrap_text(text: str, max_chars: int) -> str:
    words = str(text or "").split()
    if not words:
        return ""
    lines: List[str] = []
    cur: List[str] = []
    for w in words:
        cand = " ".join(cur + [w])
        if cur and len(cand) > max_chars:
            lines.append(" ".join(cur))
            cur = [w[:max_chars]]
        else:
            cur.append(w[:max_chars])
    if cur:
        lines.append(" ".join(cur))
    return "\n".join(lines[:4])


def _render_card_pil(
    scene: Dict[str, Any],
    style_data: Dict[str, Any],
    card_w: int,
    card_h: int,
    out_path: Path,
    overlay_profile: Optional[Dict[str, Any]] = None,
) -> Optional[Path]:
    """Optional lazy-PIL editorial card generator with tight-fit height and immediate memory cleanup."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None

    pal = style_data.get("palette_hex") or {}
    bg = str(pal.get("bg") or "#0B1020")
    fg = str(pal.get("fg") or "#F8FAFC")
    accent = str(pal.get("accent") or "#38BDF8")
    muted = str(pal.get("muted") or "#94A3B8")
    is_frameless = overlay_profile is not None and overlay_profile.get("mode") == "frameless"
    show_grid = (
        bool(overlay_profile.get("show_grid", False))
        if overlay_profile is not None
        else (str(style_data.get("card_layout") or "forensic_grid") == "forensic_grid")
    )
    bg_alpha = float(overlay_profile.get("bg_alpha_max", 0.38)) if is_frameless else 1.0

    def _hex_rgb(col: str, fb: Tuple[int, int, int]) -> Tuple[int, int, int]:
        c = str(col or "").strip().lstrip("#")
        if len(c) == 6 and all(ch in "0123456789abcdefABCDEF" for ch in c):
            return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
        return fb

    img = None
    base_rgba = None
    overlay_rgba = None
    merged_rgba = None
    composited = None
    try:
        img = Image.new("RGB", (card_w, card_h), bg)
        draw = ImageDraw.Draw(img)
        if show_grid:
            step = max(48, card_w // 12)
            for gx in range(0, card_w, step):
                draw.line([(gx, 0), (gx, card_h)], fill=muted, width=1)
            for gy in range(0, card_h, step):
                draw.line([(0, gy), (card_w, gy)], fill=muted, width=1)

        _, discovered_font = resolve_editorial_font(
            fallback_path="/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        )
        font_path = discovered_font if (discovered_font and Path(discovered_font).is_file()) else "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        head_fs = max(28, int(card_h * 0.045))
        sub_fs = max(20, int(card_h * 0.028))
        if Path(font_path).is_file():
            f_head = ImageFont.truetype(font_path, head_fs)
            f_sub = ImageFont.truetype(font_path, sub_fs)
        else:
            f_head = f_sub = ImageFont.load_default()

        headline = _wrap_text(str(scene.get("card_headline") or scene.get("scene_id") or ""), 22)
        subtext = _wrap_text(str(scene.get("card_subtext") or ""), 32)

        pad_x = int(card_w * 0.08)
        pad_y = int(card_h * 0.18)
        panel_w = int(card_w * 0.84)
        top_pad = max(32, int(head_fs * 0.75))
        bottom_pad = max(28, int(sub_fs * 0.90))
        gap_between = max(14, int(head_fs * 0.40)) if subtext else 0

        head_bbox = draw.multiline_textbbox((0, 0), headline, font=f_head) if headline else (0, 0, 0, 0)
        head_h = max(0, head_bbox[3] - head_bbox[1])
        sub_bbox = draw.multiline_textbbox((0, 0), subtext, font=f_sub) if subtext else (0, 0, 0, 0)
        sub_h = max(0, sub_bbox[3] - sub_bbox[1])
        panel_h = min(int(card_h * 0.62), top_pad + head_h + gap_between + sub_h + bottom_pad)

        if is_frameless:
            base_rgba = img.convert("RGBA")
            overlay_rgba = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
            ov_draw = ImageDraw.Draw(overlay_rgba)
            r, g, b = _hex_rgb(bg, (11, 16, 32))
            fill_alpha = max(20, min(255, int(round(bg_alpha * 255.0))))
            shadow_off = int(overlay_profile.get("shadow_px", 2)) + 4
            radius = max(12, int(card_w * 0.02))
            if hasattr(ov_draw, "rounded_rectangle"):
                ov_draw.rounded_rectangle(
                    [pad_x + shadow_off, pad_y + shadow_off, pad_x + panel_w + shadow_off, pad_y + panel_h + shadow_off],
                    radius=radius,
                    fill=(0, 0, 0, max(16, fill_alpha // 2)),
                )
                ov_draw.rounded_rectangle(
                    [pad_x, pad_y, pad_x + panel_w, pad_y + panel_h],
                    radius=radius,
                    fill=(r, g, b, fill_alpha),
                )
            else:
                ov_draw.rectangle([pad_x, pad_y, pad_x + panel_w, pad_y + panel_h], fill=(r, g, b, fill_alpha))
            merged_rgba = Image.alpha_composite(base_rgba, overlay_rgba)
            composited = merged_rgba.convert("RGB")
            draw_out = ImageDraw.Draw(composited)
            if headline:
                draw_out.multiline_text((pad_x + 32, pad_y + top_pad), headline, font=f_head, fill=fg)
            if subtext:
                draw_out.multiline_text(
                    (pad_x + 32, pad_y + top_pad + head_h + gap_between), subtext, font=f_sub, fill=muted
                )
            out_path.parent.mkdir(parents=True, exist_ok=True)
            composited.save(out_path, format="PNG")
        else:
            border_w = int(overlay_profile.get("border_px", 4)) if overlay_profile is not None else 4
            draw.rectangle([pad_x, pad_y, pad_x + panel_w, pad_y + panel_h], fill=bg, outline=accent, width=border_w)
            draw.rectangle([pad_x, pad_y, pad_x + panel_w, pad_y + 14], fill=accent)
            if headline:
                draw.multiline_text((pad_x + 32, pad_y + top_pad), headline, font=f_head, fill=fg)
            if subtext:
                draw.multiline_text(
                    (pad_x + 32, pad_y + top_pad + head_h + gap_between), subtext, font=f_sub, fill=muted
                )
            out_path.parent.mkdir(parents=True, exist_ok=True)
            img.save(out_path, format="PNG")
    finally:
        for obj in (composited, merged_rgba, overlay_rgba, base_rgba, img):
            if obj is not None:
                obj.close()
        del composited, merged_rgba, overlay_rgba, base_rgba, img
        gc.collect()
    return out_path


def _hex_to_ffmpeg(hex_str: str, fallback: str) -> str:
    clean = str(hex_str or fallback).strip().lstrip("#")
    if len(clean) == 6 and all(c in "0123456789abcdefABCDEF" for c in clean):
        return f"0x{clean}"
    return f"0x{fallback.lstrip('#')}"


def _render_card_ffmpeg(
    scene: Dict[str, Any],
    style_data: Dict[str, Any],
    card_w: int,
    card_h: int,
    ep_dir: Path,
    out_path: Path,
    caps: Dict[str, Any],
    overlay_profile: Optional[Dict[str, Any]] = None,
) -> Path:
    """Pure-FFmpeg lavfi editorial card generator with tight-fit height and high contrast under zoompan."""
    pal = style_data.get("palette_hex") or {}
    bg_col = _hex_to_ffmpeg(pal.get("bg", "#0B1020"), "#0B1020")
    fg_col = _hex_to_ffmpeg(pal.get("fg", "#F8FAFC"), "#F8FAFC")
    accent_col = _hex_to_ffmpeg(pal.get("accent", "#38BDF8"), "#38BDF8")
    muted_col = _hex_to_ffmpeg(pal.get("muted", "#94A3B8"), "#94A3B8")

    sid = str(scene.get("scene_id") or "S01")
    layout = str(style_data.get("card_layout") or "forensic_grid")
    is_frameless = overlay_profile is not None and overlay_profile.get("mode") == "frameless"
    show_grid = (
        bool(overlay_profile.get("show_grid", False))
        if overlay_profile is not None
        else (layout == "forensic_grid")
    )
    bg_alpha = float(overlay_profile.get("bg_alpha_max", 0.38)) if is_frameless else 0.18

    head_wrapped = _wrap_text(str(scene.get("card_headline") or sid), 22)
    sub_wrapped = _wrap_text(str(scene.get("card_subtext") or ""), 32)
    head_lines = [ln for ln in head_wrapped.split("\n") if ln.strip()] or [sid]
    sub_lines = [ln for ln in sub_wrapped.split("\n") if ln.strip()]

    head_fs = max(28, int(card_h * 0.044))
    sub_fs = max(20, int(card_h * 0.026))
    top_pad = max(36, int(head_fs * 0.85))
    bottom_pad = max(30, int(sub_fs * 1.1))
    head_block_h = len(head_lines) * int(head_fs * 1.25)
    sub_block_h = len(sub_lines) * int(sub_fs * 1.30)
    gap_between = max(16, int(head_fs * 0.45)) if sub_lines else 0

    px = int(card_w * 0.08)
    py = int(card_h * 0.18)
    pw = int(card_w * 0.84)
    ph = min(int(card_h * 0.62), top_pad + head_block_h + gap_between + sub_block_h + bottom_pad)

    filters: List[str] = []
    if show_grid:
        for frac in (0.25, 0.50, 0.75):
            filters.append(f"drawbox=x=0:y={int(card_h * frac)}:w={card_w}:h=2:color={muted_col}@0.28:t=fill")
            filters.append(f"drawbox=x={int(card_w * frac)}:y=0:w=2:h={card_h}:color={muted_col}@0.28:t=fill")
    elif not is_frameless and layout == "split_stat":
        filters.append(f"drawbox=x={px}:y={py + ph // 2}:w={pw}:h=4:color={accent_col}@0.80:t=fill")
    elif not is_frameless:
        filters.append(f"drawbox=x={px}:y={py - 18}:w={pw}:h=6:color={accent_col}@0.85:t=fill")
        filters.append(f"drawbox=x={px}:y={py + ph + 12}:w={pw}:h=6:color={accent_col}@0.85:t=fill")

    if is_frameless:
        filters.append(f"drawbox=x={px}:y={py}:w={pw}:h={ph}:color={muted_col}@{bg_alpha:.2f}:t=fill")
    else:
        border_px = int(overlay_profile.get("border_px", 4)) if overlay_profile is not None else 4
        filters.extend(
            [
                f"drawbox=x={px}:y={py}:w={pw}:h={ph}:color={muted_col}@0.18:t=fill",
                f"drawbox=x={px}:y={py}:w={pw}:h={ph}:color={accent_col}@0.85:t={max(1, border_px)}",
                f"drawbox=x={px}:y={py}:w={pw}:h=18:color={accent_col}:t=fill",
                f"drawbox=x={px + 28}:y={py + 36}:w={max(60, int(pw * 0.18))}:h=12:color={accent_col}:t=fill",
            ]
        )

    if caps.get("drawtext"):
        font_opt = f"fontfile={caps['dejavu_sans_bold_path']}:" if caps.get("dejavu_sans_bold") else ""
        head_txt = _CTRL_CHARS_RE.sub(" ", head_wrapped).strip() or sid
        sub_txt = _CTRL_CHARS_RE.sub(" ", sub_wrapped).strip()
        head_file = resolve_safe_path(ep_dir, f"assets/card_{sid}_head.txt")
        head_file.parent.mkdir(parents=True, exist_ok=True)
        head_file.write_text(head_txt, encoding="utf-8")
        filters.append(
            f"drawtext={font_opt}textfile='{_escape_ffmpeg_filter_path(head_file)}':"
            f"x={px + 32}:y={py + top_pad}:fontsize={head_fs}:fontcolor={fg_col}"
        )
        if sub_txt:
            sub_file = resolve_safe_path(ep_dir, f"assets/card_{sid}_sub.txt")
            sub_file.write_text(sub_txt, encoding="utf-8")
            filters.append(
                f"drawtext={font_opt}textfile='{_escape_ffmpeg_filter_path(sub_file)}':"
                f"x={px + 32}:y={py + top_pad + head_block_h + gap_between}:fontsize={sub_fs}:fontcolor={muted_col}"
            )

    out_path.parent.mkdir(parents=True, exist_ok=True)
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
        f"color=c={bg_col}:s={card_w}x{card_h}:d=1",
        "-vf",
        ",".join(filters),
        "-update",
        "1",
        "-frames:v",
        "1",
        str(out_path),
    ]
    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    if res.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        raise MediaRenderError(
            ExitCode.MEDIA_RENDER_OR_QA_FAILED,
            f"Failed to render editorial card for {sid}: {res.stderr.strip()}",
        )
    return out_path


def _select_caption_tier(caps: Dict[str, Any]) -> str:
    if caps.get("ass"):
        return "ass"
    if caps.get("drawtext"):
        return "drawtext"
    if caps.get("pil"):
        return "pil"
    raise MediaRenderError(
        ExitCode.MEDIA_RENDER_OR_QA_FAILED,
        "No text-rendering caption tier available (ass, drawtext, and PIL all unavailable; fail-closed).",
    )


def render_scene_microclip(
    episode: Dict[str, Any],
    scene: Dict[str, Any],
    episode_dir: Path,
    width: int,
    height: int,
    threads: int = 1,
    fps: int = 30,
    coordinator: Optional[WaveCoordinator] = None,
    cfg: Optional[Muse7Config] = None,
    assets_dir: Optional[Path] = None,
) -> Path:
    """Render one isolated audio-less scene micro-clip on persistent scratch via WaveCoordinator."""
    resolved_cfg = cfg or load_config()
    coord = coordinator or _make_coordinator(resolved_cfg)
    ep_dir = Path(episode_dir).resolve()
    sid = str(scene.get("scene_id") or "S01")
    out_mp4 = resolve_safe_path(ep_dir, f"renders/{sid}.mp4")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    existing_dims = _probe_video_resolution(out_mp4)
    if existing_dims == (int(width), int(height)):
        return out_mp4

    caps = probe_ffmpeg_capabilities()
    caption_tier = _select_caption_tier(caps)

    style_data = load_preset(str(episode["style_preset"]), assets_dir=assets_dir, expected_kind="style")
    grade = load_color_grade(str(style_data.get("color_grade_id") or "cyber_cool"), assets_dir=assets_dir)
    caption_style = dict(style_data.get("caption_style") or {})
    overlay_profile = resolve_overlay_profile(
        str(episode.get("style_preset") or ""),
        str(style_data.get("mood") or episode.get("visual_mood") or ""),
    )

    super_w = (int(width * 1.28) // 2) * 2
    super_h = (int(height * 1.28) // 2) * 2

    v_src = str(scene.get("visual_source") or "local_card")
    visual_path: Optional[Path] = None
    if v_src == "host_image":
        batch = episode.get("host_batch") or {}
        for it in batch.get("items") or []:
            if isinstance(it, dict) and it.get("target_id") == sid and it.get("output_path"):
                cand = Path(str(it["output_path"]))
                visual_path = cand if cand.is_absolute() else resolve_safe_path(ep_dir, str(cand))
                break
        if visual_path is None:
            visual_path = resolve_safe_path(ep_dir, f"assets/{sid}.webp")
        if not _is_valid_image_file(visual_path):
            raise FileNotFoundError(f"Staged host_image missing or invalid for {sid}: {visual_path}")
    else:
        card_png = resolve_safe_path(ep_dir, f"assets/card_{sid}.png")
        pil_card = _render_card_pil(
            scene, style_data, super_w, super_h, card_png, overlay_profile=overlay_profile
        )
        visual_path = pil_card if pil_card is not None else _render_card_ffmpeg(
            scene, style_data, super_w, super_h, ep_dir, card_png, caps, overlay_profile=overlay_profile
        )

    frames = int(scene.get("target_frames") or max(fps, round(float(scene.get("duration_sec") or 3.0) * fps)))
    cam = scene.get("camera") or {}
    z0 = float(cam.get("zoom_start", 1.0))
    z1 = float(cam.get("zoom_end", 1.06))
    px0 = float(cam.get("pan_x_start", 0.0))
    px1 = float(cam.get("pan_x_end", 0.0))
    py0 = float(cam.get("pan_y_start", 0.0))
    py1 = float(cam.get("pan_y_end", 0.0))
    roll_deg = float(cam.get("roll_deg", 0.0))

    denom = max(frames - 1, 1)
    rot_seg = f",rotate={math.radians(roll_deg):.5f}:ow=iw:oh=ih:c=black" if abs(roll_deg) >= 0.1 else ""
    base_vf = (
        f"scale={super_w}:{super_h}:force_original_aspect_ratio=increase,"
        f"crop={super_w}:{super_h}{rot_seg},"
        f"zoompan=z='{z0:.4f}+({z1 - z0:.4f})*on/{denom}':"
        f"x='iw/2-(iw/zoom/2)+({px0:.4f}+({px1 - px0:.4f})*on/{denom})*iw':"
        f"y='ih/2-(ih/zoom/2)+({py0:.4f}+({py1 - py0:.4f})*on/{denom})*ih':"
        f"d=1:s={width}x{height}:fps={fps},"
        f"eq=contrast={grade['contrast']}:saturation={grade['saturation']}:"
        f"brightness={grade['brightness']}:gamma={grade['gamma']}"
    )

    raw_chunks = [c for c in (scene.get("captions") or []) if isinstance(c, dict) and str(c.get("text") or "").strip()]
    chunks = _filter_scene_captions(scene, raw_chunks)
    extra_inputs: List[str] = []
    use_filter_complex = False
    vf_or_fc = ""

    if caption_tier == "ass" and chunks:
        ass_path = resolve_safe_path(ep_dir, f"captions/{sid}.ass")
        scene_for_ass = dict(scene)
        scene_for_ass["captions"] = chunks
        build_scene_ass(
            scene_for_ass, width, height, caption_style, ass_path, overlay_profile=overlay_profile
        )
        vf_or_fc = (
            f"{base_vf},ass=filename='{_escape_ffmpeg_filter_path(ass_path)}',"
            f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
        )
    elif caption_tier == "drawtext" and chunks:
        font_opt = f"fontfile={caps['dejavu_sans_bold_path']}:" if caps.get("dejavu_sans_bold") else ""
        y_frac = 0.66 if height > width else 0.80
        f_size = max(24, int(height * float(caption_style.get("font_scale", 0.038))))
        fade_s = float(overlay_profile.get("fade_ms", 250)) / 1000.0
        dt_filters: List[str] = []
        for k, ch in enumerate(chunks):
            txt_clean = _CTRL_CHARS_RE.sub(" ", str(ch.get("text") or "")).strip()
            txt_file = resolve_safe_path(ep_dir, f"captions/{sid}_c{k}.txt")
            txt_file.parent.mkdir(parents=True, exist_ok=True)
            txt_file.write_text(txt_clean, encoding="utf-8")
            t0 = float(ch.get("start_sec", 0.0))
            t1 = float(ch.get("end_sec", 0.5))
            dur = max(0.0, t1 - t0)
            alpha_opt = ""
            if dur >= 0.05 and fade_s > 0.0:
                f_val = min(fade_s, dur * 0.35)
                if f_val > 0.0:
                    alpha_opt = (
                        f":alpha='if(lt(t\\,{t0:.3f})\\,0\\,"
                        f"if(lt(t\\,{t0 + f_val:.3f})\\,(t-{t0:.3f})/{f_val:.3f}\\,"
                        f"if(gt(t\\,{t1 - f_val:.3f})\\,({t1:.3f}-t)/{f_val:.3f}\\,1)))'"
                    )
            dt_filters.append(
                f"drawtext={font_opt}textfile='{_escape_ffmpeg_filter_path(txt_file)}':"
                f"x=(w-text_w)/2:y=h*{y_frac}:fontsize={f_size}:fontcolor=white:"
                f"borderw={int(overlay_profile.get('outline_px', 1))}:bordercolor=black"
                f"{alpha_opt}:enable='between(t,{t0:.3f},{t1:.3f})'"
            )
        vf_or_fc = f"{base_vf},{','.join(dt_filters)},scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
    elif caption_tier == "pil" and chunks:
        f_size = max(24, int(height * float(caption_style.get("font_scale", 0.038))))
        y_frac = 0.62 if height > width else 0.78
        sprite_entries: List[Tuple[Path, float, float]] = []
        for k, ch in enumerate(chunks):
            txt_clean = _CTRL_CHARS_RE.sub(" ", str(ch.get("text") or "")).strip()
            sp_path = resolve_safe_path(ep_dir, f"captions/{sid}_c{k}.png")
            rendered_sp = _render_caption_sprite_pil(txt_clean, width, height, sp_path, font_size=f_size)
            if rendered_sp is None:
                raise MediaRenderError(
                    ExitCode.MEDIA_RENDER_OR_QA_FAILED,
                    "Tier 2 PIL caption sprite renderer unavailable (fail-closed).",
                )
            sprite_entries.append((rendered_sp, float(ch.get("start_sec", 0.0)), float(ch.get("end_sec", 0.5))))

        use_filter_complex = True
        fc_parts = [f"[0:v]{base_vf}[v0]"]
        prev_lbl = "v0"
        for idx_sp, (sp_p, t0, t1) in enumerate(sprite_entries, 1):
            extra_inputs.extend(["-i", str(sp_p)])
            next_lbl = f"v{idx_sp}"
            fc_parts.append(
                f"[{prev_lbl}][{idx_sp}:v]overlay=x=(W-w)/2:y=H*{y_frac}:enable='between(t,{t0:.3f},{t1:.3f})'[{next_lbl}]"
            )
            prev_lbl = next_lbl
        fc_parts.append(f"[{prev_lbl}]scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[vout]")
        vf_or_fc = ";".join(fc_parts)
    else:
        vf_or_fc = f"{base_vf},scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"

    cmd: List[str] = [
        "ffmpeg",
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        str(int(threads)),
        "-filter_threads",
        "1",
        "-filter_complex_threads",
        "1",
        "-loop",
        "1",
        "-framerate",
        str(fps),
        "-i",
        str(visual_path),
        *extra_inputs,
    ]
    if use_filter_complex:
        cmd.extend(["-filter_complex", vf_or_fc, "-map", "[vout]"])
    else:
        cmd.extend(["-vf", vf_or_fc])

    cmd.extend(
        [
            "-frames:v",
            str(frames),
            "-r",
            str(fps),
            "-an",
            "-c:v",
            "libx264",
            "-profile:v",
            "high",
            "-level:v",
            "4.0",
            "-preset",
            "veryfast",
            "-x264-params",
            f"threads={int(threads)}:lookahead-threads=1:rc-lookahead=10:ref=2:bframes=2:keyint=30:min-keyint=30:scenecut=0:colorprim=bt709:transfer=bt709:colormatrix=bt709:fullrange=off",
            "-crf",
            "21",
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
            str(out_mp4),
        ]
    )

    limits = resolved_cfg.get_resource_limits()
    scene_timeout = float(limits.get("render_scene_timeout_s", 60))
    res = coord.run_worker(cmd, timeout_sec=scene_timeout)
    if res.exit_code == -3:
        raise MediaRenderError(ExitCode.ABORT_PRESSURE, res.stderr)
    if res.exit_code != 0 or not out_mp4.is_file() or out_mp4.stat().st_size == 0:
        raise MediaRenderError(
            ExitCode.MEDIA_RENDER_OR_QA_FAILED,
            f"Scene {sid} render failed (exit {res.exit_code}): {res.stderr}",
        )
    return out_mp4


def _concat_scenes_and_mux(
    episode: Dict[str, Any],
    ep_dir: Path,
    master_audio: Path,
    coord: WaveCoordinator,
    timeout_s: float,
) -> Path:
    ep_id = str(episode["episode_id"])
    concat_txt = resolve_safe_path(ep_dir, "renders/concat.txt")
    final_mp4 = resolve_safe_path(ep_dir, f"renders/{ep_id}.mp4")

    concat_lines: List[str] = []
    for sc in episode.get("scenes") or []:
        sid = str(sc["scene_id"])
        clip_p = resolve_safe_path(ep_dir, f"renders/{sid}.mp4")
        if not clip_p.is_file() or clip_p.stat().st_size == 0:
            raise MediaRenderError(
                ExitCode.MEDIA_RENDER_OR_QA_FAILED,
                f"Scene clip missing for concat: {clip_p}",
            )
        escaped_p = str(clip_p).replace("'", "'\\''")
        concat_lines.append(f"file '{escaped_p}'")

    concat_txt.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    cmd = [
        "ffmpeg",
        "-nostdin",
        "-protocol_whitelist",
        "file,concat,pipe",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        "1",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_txt),
        "-i",
        str(master_audio),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        "-shortest",
        str(final_mp4),
    ]
    res = coord.run_worker(cmd, timeout_sec=timeout_s)
    if res.exit_code == -3:
        raise MediaRenderError(ExitCode.ABORT_PRESSURE, res.stderr)
    if res.exit_code != 0 or not final_mp4.is_file() or final_mp4.stat().st_size == 0:
        raise MediaRenderError(
            ExitCode.MEDIA_RENDER_OR_QA_FAILED,
            f"Stream-copy concat failed (exit {res.exit_code}): {res.stderr}",
        )
    return final_mp4


def _compute_scene_windows(scenes: List[Dict[str, Any]], fps: int = 30) -> List[Tuple[str, float, float]]:
    windows: List[Tuple[str, float, float]] = []
    cur_t = 0.0
    for sc in scenes:
        sid = str(sc["scene_id"])
        frames = int(sc.get("target_frames") or 0)
        dur = (frames / float(fps)) if frames > 0 else float(sc.get("duration_sec") or 3.0)
        windows.append((sid, round(cur_t, 4), round(cur_t + dur, 4)))
        cur_t += dur
    return windows


def concat_and_verify_episode(
    episode: Dict[str, Any],
    episode_dir: Path,
    master_audio: Path,
    width: int,
    height: int,
    threads: int = 1,
    fps: int = 30,
    coordinator: Optional[WaveCoordinator] = None,
    cfg: Optional[Muse7Config] = None,
    assets_dir: Optional[Path] = None,
    studio_dir: Optional[Path] = None,
) -> MediaQAReport:
    """Stream-copy concat scenes + audio, run fail-closed verify_rendered_video, and perform <=1 surgical repair."""
    resolved_cfg = cfg or load_config()
    coord = coordinator or _make_coordinator(resolved_cfg)
    ep_dir = Path(episode_dir).resolve()
    ep_id = str(episode["episode_id"])
    limits = resolved_cfg.get_resource_limits()
    timeout_s = float(limits.get("worker_timeout_s", 90))
    sheet_path = resolve_safe_path(ep_dir, f"qa/{ep_id}_sheet6.jpg")
    audio_mode = str(episode.get("audio_mode") or "lavfi_ambient")

    final_mp4 = _concat_scenes_and_mux(episode, ep_dir, master_audio, coord, timeout_s)
    scene_windows = _compute_scene_windows(episode["scenes"], fps=fps)
    report = verify_rendered_video(
        final_mp4,
        expected_width=width,
        expected_height=height,
        expected_fps=fps,
        audio_mode=audio_mode,
        contact_sheet_path=sheet_path,
        require_audio=True,
        scene_windows=scene_windows,
    )

    if not report.ok and report.offending_scenes:
        grammar = load_camera_grammar(assets_dir=assets_dir)
        push_in = CameraSpec.from_dict(
            grammar.get("push_in_subtle")
            or {
                "motion": "push_in_subtle",
                "zoom_start": 1.0,
                "zoom_end": 1.08,
                "pan_x_start": 0.0,
                "pan_x_end": 0.0,
                "pan_y_start": 0.0,
                "pan_y_end": 0.0,
                "roll_deg": 0.0,
            }
        ).to_dict()
        offending_set = set(report.offending_scenes)
        for sc in episode["scenes"]:
            sid = str(sc["scene_id"])
            if sid in offending_set:
                sc["visual_source"] = "local_card"
                sc["camera"] = dict(push_in)
                bad_clip = resolve_safe_path(ep_dir, f"renders/{sid}.mp4")
                bad_clip.unlink(missing_ok=True)
                render_scene_microclip(
                    episode,
                    sc,
                    ep_dir,
                    width=width,
                    height=height,
                    threads=threads,
                    fps=fps,
                    coordinator=coord,
                    cfg=resolved_cfg,
                    assets_dir=assets_dir,
                )

        final_mp4 = _concat_scenes_and_mux(episode, ep_dir, master_audio, coord, timeout_s)
        report = verify_rendered_video(
            final_mp4,
            expected_width=width,
            expected_height=height,
            expected_fps=fps,
            audio_mode=audio_mode,
            contact_sheet_path=sheet_path,
            require_audio=True,
            scene_windows=scene_windows,
        )

    qa_sum = dict(episode.get("qa_summary") or {})
    qa_sum["render_qa"] = report.to_dict()
    episode["qa_summary"] = qa_sum
    episode["agency_state"] = EpisodeState.VERIFIED if report.ok else EpisodeState.FAILED_QA
    episode["updated_at"] = now_iso()
    if studio_dir is not None:
        save_episode(episode, studio_dir=studio_dir)
    else:
        save_episode(episode)
    return report


def _collect_pose_keyframes(ep_dir: Path) -> List[Path]:
    """Collect pose keyframe image files in assets/, prioritizing S00.* first."""
    assets_root = ep_dir / "assets"
    if not assets_root.is_dir():
        return []
    exts = {".webp", ".png", ".jpg", ".jpeg"}
    found = [
        p for p in assets_root.iterdir()
        if p.is_file() and p.suffix.lower() in exts and p.stat().st_size > 0
    ]
    found.sort(key=lambda p: (0 if p.stem.upper() == "S00" or p.stem.upper().startswith("S00_") else 1, p.name.lower()))
    return found


def _build_scene_subtitles(scenes: List[Dict[str, Any]], total_duration_sec: float) -> List[Dict[str, Any]]:
    """Build subtitle cues [{"start", "end", "text"}] aligned to measured master audio duration."""
    if not scenes or total_duration_sec <= 0.0:
        return []
    raw_weights = [max(0.5, float(sc.get("duration_sec") or 3.0)) for sc in scenes]
    weight_sum = sum(raw_weights) or 1.0
    subtitles: List[Dict[str, Any]] = []
    cursor = 0.0
    for idx, (sc, w) in enumerate(zip(scenes, raw_weights)):
        text = str(sc.get("caption") or sc.get("narration") or "").strip()
        end = total_duration_sec if idx == len(scenes) - 1 else min(total_duration_sec, cursor + (w / weight_sum) * total_duration_sec)
        if text and end > cursor:
            subtitles.append({"start": round(cursor, 4), "end": round(end, 4), "text": text})
        cursor = end
    return subtitles


def step_episode(
    episode_id: str,
    audio_path: Optional[Path] = None,
    force_720p: bool = False,
    reconcile_fallback: bool = False,
    mark_refused: Optional[List[str]] = None,
    dest_dir: Optional[Path] = None,
    studio_dir: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    cfg: Optional[Muse7Config] = None,
    auto_deliver: bool = True,
) -> Dict[str, Any]:
    """Advance an episode through INIT -> BRIEF_LINTED -> AWAITING_HOST_ASSETS -> READY_TO_RENDER -> VERIFIED -> DELIVERED."""
    resolved_cfg = cfg or load_config()
    eff_studio_dir = Path(studio_dir) if studio_dir is not None else resolved_cfg.studio_dir
    eff_db_path = Path(db_path) if db_path is not None else resolved_cfg.db_path
    eff_assets_dir = Path(assets_dir) if assets_dir is not None else resolved_cfg.assets_dir

    episode = load_episode(episode_id, studio_dir=eff_studio_dir)
    ep_dir = create_episode_workspace(episode_id, studio_dir=eff_studio_dir)
    state = episode["agency_state"]
    asset_mode = str(episode.get("asset_mode") or AssetMode.DEFAULT)
    deprecation_warning = (
        "hybrid_ai is legacy; use frame_sequence_tts for new photo/character episodes"
        if asset_mode == AssetMode.HYBRID_AI
        else None
    )

    def _with_deprecation(payload: Dict[str, Any]) -> Dict[str, Any]:
        if deprecation_warning is not None:
            payload["deprecation_warning"] = deprecation_warning
        return payload

    if state == EpisodeState.DELIVERED:
        return _with_deprecation({
            "ok": True,
            "exit_code": int(ExitCode.OK),
            "episode_id": episode_id,
            "agency_state": state,
            "deliverables": episode.get("deliverables") or {},
        })

    if state == EpisodeState.FAILED_QA:
        return _with_deprecation({
            "ok": False,
            "exit_code": int(ExitCode.MEDIA_RENDER_OR_QA_FAILED),
            "episode_id": episode_id,
            "agency_state": state,
            "qa_summary": episode.get("qa_summary") or {},
        })

    if state == EpisodeState.INIT:
        rep = lint_episode(episode, assets_dir=eff_assets_dir, data_dir=resolved_cfg.data_dir)
        episode["qa_summary"] = rep
        if not rep["passed"]:
            episode["agency_state"] = EpisodeState.FAILED_QA
            episode["updated_at"] = now_iso()
            save_episode(episode, studio_dir=eff_studio_dir)
            return _with_deprecation({
                "ok": False,
                "exit_code": int(ExitCode.MEDIA_RENDER_OR_QA_FAILED),
                "episode_id": episode_id,
                "agency_state": EpisodeState.FAILED_QA,
                "qa_summary": rep,
            })
        state = EpisodeState.BRIEF_LINTED
        episode["agency_state"] = state
        episode["updated_at"] = now_iso()
        save_episode(episode, studio_dir=eff_studio_dir)

    if state == EpisodeState.BRIEF_LINTED:
        if asset_mode in (AssetMode.FRAME_SEQUENCE_TTS, AssetMode.HYBRID_AI):
            batch = compile_host_syscall_batch(
                episode,
                ep_dir,
                assets_dir=eff_assets_dir,
                data_dir=resolved_cfg.data_dir,
            )
            episode["host_batch"] = batch.to_dict()
            episode["agency_state"] = EpisodeState.AWAITING_HOST_ASSETS
            episode["updated_at"] = now_iso()
            save_episode(episode, studio_dir=eff_studio_dir)
            return _with_deprecation({
                "ok": False,
                "exit_code": int(ExitCode.AWAITING_HOST_ASSETS),
                "episode_id": episode_id,
                "agency_state": EpisodeState.AWAITING_HOST_ASSETS,
                "host_batch": episode["host_batch"],
                "message": "Paused at AWAITING_HOST_ASSETS; stage host images and re-run resume_command.",
            })
        state = EpisodeState.READY_TO_RENDER
        episode["agency_state"] = state
        episode["updated_at"] = now_iso()
        save_episode(episode, studio_dir=eff_studio_dir)

    if state == EpisodeState.AWAITING_HOST_ASSETS:
        is_frame_seq = asset_mode == AssetMode.FRAME_SEQUENCE_TTS
        rec = reconcile_host_assets(
            episode,
            ep_dir,
            mark_refused=mark_refused,
            allow_card_fallback=False if is_frame_seq else reconcile_fallback,
        )
        if not rec["ready"]:
            if is_frame_seq:
                pose_files = _collect_pose_keyframes(ep_dir)
                if len(pose_files) >= 2:
                    state = EpisodeState.READY_TO_RENDER
                    episode["agency_state"] = state
                    episode["updated_at"] = now_iso()
                    save_episode(episode, studio_dir=eff_studio_dir)
                else:
                    return _with_deprecation({
                        "ok": False,
                        "exit_code": int(ExitCode.AWAITING_HOST_ASSETS),
                        "episode_id": episode_id,
                        "agency_state": EpisodeState.AWAITING_HOST_ASSETS,
                        "missing_assets": rec["missing"],
                        "host_batch": episode.get("host_batch"),
                        "message": "frame_sequence_tts requires >= 2 distinct pose keyframe images (no local_card fallback).",
                    })
            else:
                if rec["fallback_applied"]:
                    episode["updated_at"] = now_iso()
                    save_episode(episode, studio_dir=eff_studio_dir)
                return _with_deprecation({
                    "ok": False,
                    "exit_code": int(ExitCode.AWAITING_HOST_ASSETS),
                    "episode_id": episode_id,
                    "agency_state": EpisodeState.AWAITING_HOST_ASSETS,
                    "missing_assets": rec["missing"],
                    "host_batch": episode.get("host_batch"),
                    "message": "Missing host assets; stage images or pass --reconcile-fallback.",
                })
        else:
            state = EpisodeState.READY_TO_RENDER
            episode["agency_state"] = state
            episode["updated_at"] = now_iso()
            save_episode(episode, studio_dir=eff_studio_dir)

    if state == EpisodeState.READY_TO_RENDER:
        if asset_mode == AssetMode.FRAME_SEQUENCE_TTS:
            from studio.frame_sequence import render_frame_sequence

            try:
                with acquire_render_lock(resolved_cfg.render_lock_path, timeout_sec=5.0):
                    aspect = str(episode.get("aspect_ratio") or "9:16").strip()
                    w, h = (1280, 720) if aspect == "16:9" else (720, 1280)
                    episode["locked_width"] = w
                    episode["locked_height"] = h
                    episode["updated_at"] = now_iso()
                    save_episode(episode, studio_dir=eff_studio_dir)

                    keyframes = _collect_pose_keyframes(ep_dir)
                    if len(keyframes) < 2:
                        return {
                            "ok": False,
                            "exit_code": int(ExitCode.AWAITING_HOST_ASSETS),
                            "episode_id": episode_id,
                            "agency_state": EpisodeState.AWAITING_HOST_ASSETS,
                            "message": "frame_sequence_tts requires >= 2 distinct pose keyframe images on disk.",
                        }

                    coord = _make_coordinator(resolved_cfg)
                    master_audio, audio_dur, _ = build_master_audio(
                        episode,
                        ep_dir,
                        audio_path=audio_path,
                        coordinator=coord,
                        cfg=resolved_cfg,
                        fps=24,
                        allow_ambient_fallback=False,
                    )
                    save_episode(episode, studio_dir=eff_studio_dir)

                    out_mp4 = resolve_safe_path(ep_dir, "renders/final.mp4")
                    sheet_path = resolve_safe_path(ep_dir, "renders/contact_sheet.jpg")
                    out_mp4.parent.mkdir(parents=True, exist_ok=True)
                    subtitles = _build_scene_subtitles(list(episode.get("scenes") or []), audio_dur)
                    fs_res = render_frame_sequence(
                        keyframes=keyframes,
                        audio_path=master_audio,
                        out_path=out_mp4,
                        duration_sec=audio_dur,
                        fps=24,
                        width=w,
                        height=h,
                        subtitles=subtitles or None,
                        contact_sheet_path=sheet_path,
                        data_dir=resolved_cfg.data_dir,
                    )
                    qa_sum = dict(episode.get("qa_summary") or {})
                    qa_sum["frame_sequence"] = fs_res
                    episode["qa_summary"] = qa_sum
                    episode["deliverables"] = {
                        "video_path": str(out_mp4),
                        "contact_sheet_path": fs_res.get("contact_sheet_path"),
                    }
                    episode["agency_state"] = EpisodeState.VERIFIED if fs_res.get("ok") else EpisodeState.FAILED_QA
                    episode["updated_at"] = now_iso()
                    save_episode(episode, studio_dir=eff_studio_dir)
                    if not fs_res.get("ok"):
                        return {
                            "ok": False,
                            "exit_code": int(ExitCode.MEDIA_RENDER_OR_QA_FAILED),
                            "episode_id": episode_id,
                            "agency_state": EpisodeState.FAILED_QA,
                            "report": fs_res,
                        }
                    state = EpisodeState.VERIFIED
            except RenderLockBusyError as exc:
                return {
                    "ok": False,
                    "exit_code": int(ExitCode.RENDER_LOCK_BUSY),
                    "episode_id": episode_id,
                    "agency_state": episode["agency_state"],
                    "message": str(exc),
                }
            except (MediaRenderError, RuntimeError) as exc:
                return {
                    "ok": False,
                    "exit_code": int(getattr(exc, "exit_code", ExitCode.MEDIA_RENDER_OR_QA_FAILED)),
                    "episode_id": episode_id,
                    "agency_state": episode["agency_state"],
                    "message": str(exc),
                }
        else:
            try:
                with acquire_render_lock(resolved_cfg.render_lock_path, timeout_sec=5.0):
                    limits = resolved_cfg.get_resource_limits()
                    gov = ResourceGovernor(limits=limits)
                    w, h, threads, _ = gov.select_render_profile(
                        str(episode["aspect_ratio"]),
                        force_720p=force_720p,
                        mem_render_720p_mib=float(limits.get("mem_render_720p_mib", 430)),
                    )
                    prev_w = episode.get("locked_width")
                    prev_h = episode.get("locked_height")
                    if prev_w is not None and prev_h is not None and (int(prev_w), int(prev_h)) != (w, h):
                        clear_scene_renders(ep_dir)
                    episode["locked_width"] = w
                    episode["locked_height"] = h
                    episode["updated_at"] = now_iso()
                    save_episode(episode, studio_dir=eff_studio_dir)

                    coord = _make_coordinator(resolved_cfg)
                    master_audio, _, _ = build_master_audio(
                        episode,
                        ep_dir,
                        audio_path=audio_path,
                        coordinator=coord,
                        cfg=resolved_cfg,
                        fps=30,
                    )
                    save_episode(episode, studio_dir=eff_studio_dir)

                    for sc in episode["scenes"]:
                        render_scene_microclip(
                            episode,
                            sc,
                            ep_dir,
                            width=w,
                            height=h,
                            threads=threads,
                            fps=30,
                            coordinator=coord,
                            cfg=resolved_cfg,
                            assets_dir=eff_assets_dir,
                        )

                    report = concat_and_verify_episode(
                        episode,
                        ep_dir,
                        master_audio,
                        width=w,
                        height=h,
                        threads=threads,
                        fps=30,
                        coordinator=coord,
                        cfg=resolved_cfg,
                        assets_dir=eff_assets_dir,
                        studio_dir=eff_studio_dir,
                    )
                    if not report.ok:
                        return _with_deprecation({
                            "ok": False,
                            "exit_code": int(ExitCode.MEDIA_RENDER_OR_QA_FAILED),
                            "episode_id": episode_id,
                            "agency_state": EpisodeState.FAILED_QA,
                            "report": report.to_dict(),
                        })
                    state = EpisodeState.VERIFIED
            except RenderLockBusyError as exc:
                return _with_deprecation({
                    "ok": False,
                    "exit_code": int(ExitCode.RENDER_LOCK_BUSY),
                    "episode_id": episode_id,
                    "agency_state": episode["agency_state"],
                    "message": str(exc),
                })
            except MediaRenderError as exc:
                return _with_deprecation({
                    "ok": False,
                    "exit_code": exc.exit_code,
                    "episode_id": episode_id,
                    "agency_state": episode["agency_state"],
                    "message": str(exc),
                })

    if state == EpisodeState.VERIFIED:
        if auto_deliver:
            deliv = deliver_episode(
                episode_id,
                dest_dir=dest_dir,
                studio_dir=eff_studio_dir,
                db_path=eff_db_path,
                cfg=resolved_cfg,
            )
            return _with_deprecation({
                "ok": True,
                "exit_code": int(ExitCode.OK),
                "episode_id": episode_id,
                "agency_state": EpisodeState.DELIVERED,
                "deliverables": deliv,
            })
        return _with_deprecation({
            "ok": True,
            "exit_code": int(ExitCode.OK),
            "episode_id": episode_id,
            "agency_state": EpisodeState.VERIFIED,
        })

    return _with_deprecation({
        "ok": False,
        "exit_code": int(ExitCode.GENERAL_ERROR),
        "episode_id": episode_id,
        "agency_state": state,
    })
