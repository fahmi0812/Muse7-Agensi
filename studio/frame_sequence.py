"""Frame-sequence renderer for Muse7-Agensi: lip/pose switching over distinct keyframes with audio-synced scheduling."""
import hashlib
import math
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.resource_governor import ResourceGovernor
from core.resource_reaper import ResourceReaper
from core.taint_guard import TaintGuard
from core.wave_coordinator import WaveCoordinator
from studio.video_qa import detect_silence_intervals
from tools.media_qa import (
    assert_safe_media_path,
    probe_input_max_volume_db,
    verify_rendered_video,
)

_THUMB_SIZE = 128
_TILE_GRID = 8

FPS_PRESETS: Tuple[int, ...] = (24, 30, 60)
DEFAULT_FPS: int = 24
MAX_RECOMMENDED_FPS: int = 60
CADENCE_PRESETS: Dict[str, float] = {
    "speech_022": 0.22,
    "on_3s": 0.125,
    "on_2s": 0.083,
    "on_1s": 0.042,
}


def resolve_cadence_swap_interval(
    cadence: Optional[str] = None,
    swap_interval_sec: float = 0.22,
) -> float:
    """Resolve pose swap interval in seconds from a cadence preset name or explicit float."""
    if cadence is not None:
        key = str(cadence).strip()
        if key not in CADENCE_PRESETS:
            valid = ", ".join(CADENCE_PRESETS.keys())
            raise ValueError(f"Unknown cadence preset {cadence!r}; valid presets: {valid}")
        return float(CADENCE_PRESETS[key])
    val = float(swap_interval_sec)
    if val <= 0.0:
        raise ValueError(f"swap_interval_sec must be > 0, got {swap_interval_sec!r}")
    return val


def fps_warning_for(fps: int) -> Optional[str]:
    """Return warning message when FPS exceeds social/frame-sequence recommendations."""
    fps_i = int(fps)
    if fps_i > MAX_RECOMMENDED_FPS:
        return (
            f"fps={fps_i} exceeds MAX_RECOMMENDED_FPS={MAX_RECOMMENDED_FPS}; "
            "social platforms cap output at 30-60fps and high FPS bloats RSS/file size "
            "without adding expression to pose keyframes."
        )
    return None


def _resolve_data_dir(data_dir: Optional[Path] = None) -> Path:
    if data_dir is not None:
        return Path(data_dir).expanduser()
    env_dir = os.environ.get("MUSE7_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".muse7"


def _resolve_tmp_dir(data_dir: Optional[Path] = None, tmp_dir: Optional[Path] = None) -> Path:
    resolved = Path(tmp_dir).expanduser() if tmp_dir is not None else (_resolve_data_dir(data_dir) / "tmp")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def _make_coordinator(data_dir: Path) -> WaveCoordinator:
    return WaveCoordinator(
        data_dir=data_dir,
        governor=ResourceGovernor(),
        reaper=ResourceReaper(data_dir),
        taint_guard=TaintGuard(),
    )


def _ffmpeg_bin() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise RuntimeError("ffmpeg binary not found on PATH")
    return path


def _escape_concat_path(path: Path) -> str:
    raw = str(path).replace("'", "'\\''")
    return f"'{raw}'"


def _escape_ass_filter_path(path: Path) -> str:
    raw = str(path)
    raw = raw.replace("\\", "\\\\")
    raw = raw.replace(":", "\\:")
    raw = raw.replace("'", "\\'")
    raw = raw.replace("[", "\\[")
    raw = raw.replace("]", "\\]")
    return raw


def _escape_ass_text(text: str) -> str:
    out = str(text).replace("\\", "\\\\")
    out = out.replace("{", "\\{").replace("}", "\\}")
    out = out.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\N")
    return out


def _format_ass_time(sec: float) -> str:
    clamped = max(0.0, float(sec))
    total_cs = int(round(clamped * 100.0))
    hours = total_cs // 360000
    rem = total_cs % 360000
    minutes = rem // 6000
    rem = rem % 6000
    seconds = rem // 100
    centis = rem % 100
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}"


def _mean_abs_diff_bytes(a: bytes, b: bytes) -> float:
    n = min(len(a), len(b))
    if n <= 0:
        return 0.0
    total = 0
    for idx in range(n):
        diff = a[idx] - b[idx]
        total += diff if diff >= 0 else -diff
    return float(total) / float(n)


def _tile_top2_avg_diff(a: bytes, b: bytes, size: int = _THUMB_SIZE, grid: int = _TILE_GRID) -> float:
    tile_sz = size // grid
    if tile_sz <= 0:
        return _mean_abs_diff_bytes(a, b)
    tile_means: List[float] = []
    tile_area = float(tile_sz * tile_sz)
    for ty in range(grid):
        y0 = ty * tile_sz
        for tx in range(grid):
            x0 = tx * tile_sz
            s = 0
            for dy in range(tile_sz):
                row_off = (y0 + dy) * size + x0
                for dx in range(tile_sz):
                    diff = a[row_off + dx] - b[row_off + dx]
                    s += diff if diff >= 0 else -diff
            tile_means.append(float(s) / tile_area)
    if not tile_means:
        return 0.0
    tile_means.sort(reverse=True)
    top_k = tile_means[:2]
    return sum(top_k) / float(len(top_k))


def recommended_keyframe_count(duration_sec: float) -> Tuple[int, int]:
    """Return recommended (min, max) distinct keyframe count for a target video duration."""
    dur = float(duration_sec)
    if dur <= 6.0:
        return (4, 6)
    if dur <= 12.0:
        return (6, 12)
    if dur <= 30.0:
        return (12, 20)
    return (
        min(24, max(12, int(dur * 0.5))),
        min(32, max(20, int(dur * 0.75))),
    )


def measure_distinct_keyframes(
    paths: Sequence[Path],
    *,
    min_mean_abs_diff: float = 2.0,
    min_tile_diff: float = 10.0,
) -> List[Path]:
    """Filter keyframes to visually distinct images using lazy PIL grayscale tiles or SHA-256 fallback."""
    validated: List[Path] = []
    for raw in paths:
        safe = assert_safe_media_path(Path(raw))
        if not safe.is_file() or safe.stat().st_size <= 0:
            raise ValueError(f"Keyframe missing or empty: {safe}")
        validated.append(safe)

    if not validated:
        return []

    pil_image: Any = None
    try:
        from PIL import Image  # type: ignore[import-not-found]

        pil_image = Image
    except ImportError:
        pil_image = None

    kept_paths: List[Path] = []
    if pil_image is None:
        seen_hashes: set = set()
        for path in validated:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest not in seen_hashes:
                seen_hashes.add(digest)
                kept_paths.append(path)
        return kept_paths

    kept_thumbs: List[bytes] = []
    for path in validated:
        with pil_image.open(path) as img:
            gray = img.convert("L")
            resized = gray.resize((_THUMB_SIZE, _THUMB_SIZE))
            thumb_bytes = resized.tobytes()

        is_distinct = True
        for prev in kept_thumbs:
            global_diff = _mean_abs_diff_bytes(thumb_bytes, prev)
            top2_diff = _tile_top2_avg_diff(thumb_bytes, prev, size=_THUMB_SIZE, grid=_TILE_GRID)
            if global_diff < float(min_mean_abs_diff) and top2_diff < float(min_tile_diff):
                is_distinct = False
                break

        if is_distinct:
            kept_paths.append(path)
            kept_thumbs.append(thumb_bytes)

    return kept_paths


def derive_speech_intervals(
    audio_path: Path,
    *,
    min_silence_dur: float = 0.20,
) -> Tuple[float, List[Tuple[float, float]]]:
    """Invert silencedetect intervals into active (start, end) speech windows."""
    silences, duration = detect_silence_intervals(Path(audio_path), min_dur=float(min_silence_dur))
    dur = float(duration)
    if dur <= 0.0:
        return (0.0, [])

    if not silences:
        return (dur, [(0.0, round(dur, 4))])

    ordered = sorted(
        (max(0.0, min(dur, float(s))), max(0.0, min(dur, float(e))))
        for s, e in silences
        if float(e) > float(s)
    )

    speech: List[Tuple[float, float]] = []
    cursor = 0.0
    for s_start, s_end in ordered:
        if s_start - cursor >= 0.05:
            speech.append((round(cursor, 4), round(s_start, 4)))
        if s_end > cursor:
            cursor = s_end
    if dur - cursor >= 0.05:
        speech.append((round(cursor, 4), round(dur, 4)))

    return (dur, speech)


def _in_speech(t_sec: float, intervals: Sequence[Tuple[float, float]]) -> bool:
    for start, end in intervals:
        if float(start) <= t_sec < float(end):
            return True
    return False


def build_pose_schedule(
    keyframe_paths: Sequence[Path],
    duration_sec: float,
    fps: int = 24,
    speech_intervals: Optional[Sequence[Tuple[float, float]]] = None,
    *,
    swap_interval_sec: float = 0.22,
) -> List[Dict[str, Any]]:
    """Build exact integer-frame pose swap schedule covering the entire timeline."""
    paths = [str(Path(p)) for p in keyframe_paths]
    if len(paths) < 2:
        raise ValueError("build_pose_schedule requires at least 2 distinct keyframes")
    dur = float(duration_sec)
    if dur <= 0.0:
        raise ValueError("duration_sec must be > 0")
    fps_i = int(fps)
    if fps_i <= 0:
        raise ValueError("fps must be > 0")

    total_frames = max(2, int(round(dur * fps_i)))
    if total_frames == 2:
        return [
            {
                "path": paths[0],
                "start_frame": 0,
                "end_frame": 1,
                "start_sec": 0.0,
                "end_sec": round(1.0 / fps_i, 6),
                "duration_sec": round(1.0 / fps_i, 6),
                "role": "intro",
            },
            {
                "path": paths[-1],
                "start_frame": 1,
                "end_frame": 2,
                "start_sec": round(1.0 / fps_i, 6),
                "end_sec": round(2.0 / fps_i, 6),
                "duration_sec": round(1.0 / fps_i, 6),
                "role": "outro",
            },
        ]

    edge_cap = min(int(round(0.25 * fps_i)), max(1, total_frames // 8))
    intro_frames = edge_cap
    outro_frames = edge_cap
    if intro_frames + outro_frames >= total_frames:
        intro_frames = 1
        outro_frames = 1

    mid_start = intro_frames
    mid_end = total_frames - outro_frames
    middle_pool = paths[1:-1] if len(paths) >= 3 else list(paths)

    swap_frames = max(2, int(round(float(swap_interval_sec) * fps_i)))
    hold_swap_period = max(2, int(round(1.3 * fps_i)))
    hold_blip_frames = min(swap_frames, max(2, hold_swap_period // 4))
    hold_pose = paths[0]
    alt_hold_pool = [p for p in paths if p != hold_pose] or [paths[-1]]

    frame_paths: List[str] = [""] * total_frames
    frame_roles: List[str] = [""] * total_frames

    for f in range(intro_frames):
        frame_paths[f] = paths[0]
        frame_roles[f] = "intro"

    speak_run = 0
    speak_idx = 0
    hold_run = 0
    hold_alt_idx = 0
    use_all_speech = speech_intervals is None
    active_intervals: Sequence[Tuple[float, float]] = speech_intervals or ()

    for f in range(mid_start, mid_end):
        t_mid = (f + 0.5) / float(fps_i)
        is_speaking = True if use_all_speech else _in_speech(t_mid, active_intervals)
        if is_speaking:
            if speak_run > 0 and speak_run % swap_frames == 0:
                speak_idx = (speak_idx + 1) % len(middle_pool)
            chosen = middle_pool[speak_idx]
            if len(middle_pool) > 1 and f > 0 and chosen == frame_paths[f - 1] and speak_run % swap_frames == 0:
                speak_idx = (speak_idx + 1) % len(middle_pool)
                chosen = middle_pool[speak_idx]
            frame_paths[f] = chosen
            frame_roles[f] = "speak"
            speak_run += 1
            hold_run = 0
        else:
            phase = hold_run % hold_swap_period
            if hold_run >= hold_swap_period and phase < hold_blip_frames:
                if phase == 0:
                    hold_alt_idx = (hold_alt_idx + 1) % len(alt_hold_pool)
                frame_paths[f] = alt_hold_pool[hold_alt_idx]
                frame_roles[f] = "hold"
            else:
                frame_paths[f] = hold_pose
                frame_roles[f] = "hold"
            hold_run += 1
            speak_run = 0

    for f in range(mid_end, total_frames):
        frame_paths[f] = paths[-1]
        frame_roles[f] = "outro"

    # Merge adjacent frames with the same path so every boundary is a real pose swap.
    schedule: List[Dict[str, Any]] = []
    run_start = 0
    for f in range(1, total_frames + 1):
        if f == total_frames or frame_paths[f] != frame_paths[run_start]:
            start_s = run_start / float(fps_i)
            end_s = f / float(fps_i)
            schedule.append(
                {
                    "path": frame_paths[run_start],
                    "start_frame": run_start,
                    "end_frame": f,
                    "start_sec": round(start_s, 6),
                    "end_sec": round(end_s, 6),
                    "duration_sec": round(end_s - start_s, 6),
                    "role": "outro" if f == total_frames else frame_roles[run_start],
                }
            )
            run_start = f

    return schedule


def write_simple_ass(
    subtitles: Sequence[Dict[str, Any]],
    out_path: Path,
    width: int,
    height: int,
) -> Path:
    """Write a UTF-8 ASS v4+ subtitle file tuned for portrait or landscape safe zones."""
    w = int(width)
    h = int(height)
    if w <= 0 or h <= 0:
        raise ValueError("Subtitle canvas width and height must be > 0")

    portrait = h > w
    if portrait:
        margin_v = int(0.28 * h)
        margin_l = int(0.08 * w)
        margin_r = int(0.15 * w)
        fontsize = max(24, int(h * 0.038))
    else:
        margin_v = int(0.08 * h)
        margin_l = int(0.06 * w)
        margin_r = int(0.06 * w)
        fontsize = max(22, int(h * 0.055))

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {w}\n"
        f"PlayResY: {h}\n"
        "ScaledBorderAndShadow: yes\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,DejaVu Sans,{fontsize},&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
        f"-1,0,0,0,100,100,0,0,1,3,1,2,{margin_l},{margin_r},{margin_v},1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    events: List[str] = []
    for idx, entry in enumerate(subtitles):
        if not isinstance(entry, dict):
            raise ValueError(f"Subtitle entry {idx} must be a dict")
        start = float(entry.get("start", -1.0))
        end = float(entry.get("end", -1.0))
        text = entry.get("text")
        if start < 0.0 or end <= start:
            raise ValueError(f"Subtitle entry {idx} has invalid timing ({start}, {end})")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"Subtitle entry {idx} has empty text")
        escaped = _escape_ass_text(text.strip())
        events.append(
            f"Dialogue: 0,{_format_ass_time(start)},{_format_ass_time(end)},Default,,0,0,0,,{escaped}"
        )

    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(header + "\n".join(events) + ("\n" if events else ""), encoding="utf-8")
    return dest


def _extract_gray_frame_raw(
    ffmpeg_bin: str,
    mp4_path: Path,
    time_sec: float,
    raw_out: Path,
    coordinator: WaveCoordinator,
    size: int = _THUMB_SIZE,
) -> Optional[bytes]:
    cmd = [
        ffmpeg_bin,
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
        str(mp4_path),
        "-ss",
        f"{max(0.0, float(time_sec)):.4f}",
        "-frames:v",
        "1",
        "-vf",
        f"scale={size}:{size},format=gray",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        str(raw_out),
    ]
    res = coordinator.run_worker(cmd, timeout_sec=30.0)
    if res.exit_code != 0 or not raw_out.is_file() or raw_out.stat().st_size == 0:
        return None
    return raw_out.read_bytes()


def verify_pose_motion(
    mp4_path: Path,
    schedule: Sequence[Dict[str, Any]],
    fps: int = 24,
    *,
    min_mean_abs_diff: float = 1.5,
    coordinator: Optional[WaveCoordinator] = None,
    tmp_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Verify rendered MP4 exhibits real frame deltas across scheduled pose swap boundaries."""
    safe_mp4 = assert_safe_media_path(Path(mp4_path))
    work_tmp = _resolve_tmp_dir(tmp_dir=tmp_dir)
    coord = coordinator if coordinator is not None else _make_coordinator(work_tmp.parent)
    ffmpeg_bin = _ffmpeg_bin()
    fps_f = float(max(1, int(fps)))

    candidates: List[float] = []
    for idx in range(len(schedule) - 1):
        curr = schedule[idx]
        nxt = schedule[idx + 1]
        if str(curr.get("path")) != str(nxt.get("path")):
            t_swap = float(nxt.get("start_sec", 0.0))
            if t_swap >= 1.5 / fps_f:
                candidates.append(t_swap)

    chosen: List[float] = []
    if len(candidates) <= 3:
        chosen = list(candidates)
    else:
        n = len(candidates)
        chosen = [candidates[0], candidates[n // 2], candidates[n - 1]]

    scratch: List[Path] = []
    swap_checks: List[Dict[str, Any]] = []
    errors: List[str] = []
    max_diff = 0.0

    if not chosen:
        errors.append("No eligible pose swap boundaries found in schedule")
        return {
            "ok": False,
            "swap_checks": [],
            "max_swap_diff": 0.0,
            "errors": errors,
        }

    try:
        for i, t_swap in enumerate(chosen):
            uid = uuid.uuid4().hex
            raw_a = work_tmp / f"pose_chk_{uid}_a.gray"
            raw_b = work_tmp / f"pose_chk_{uid}_b.gray"
            scratch.extend([raw_a, raw_b])
            t_before = max(0.0, t_swap - 1.0 / fps_f)
            t_after = t_swap + 1.0 / fps_f
            bytes_a = _extract_gray_frame_raw(ffmpeg_bin, safe_mp4, t_before, raw_a, coord)
            bytes_b = _extract_gray_frame_raw(ffmpeg_bin, safe_mp4, t_after, raw_b, coord)
            if bytes_a is None or bytes_b is None:
                errors.append(f"Failed to extract frames around swap boundary {i} ({t_swap:.3f}s)")
                continue
            diff = round(_mean_abs_diff_bytes(bytes_a, bytes_b), 4)
            if diff > max_diff:
                max_diff = diff
            swap_checks.append(
                {
                    "swap_sec": round(t_swap, 4),
                    "before_sec": round(t_before, 4),
                    "after_sec": round(t_after, 4),
                    "mean_abs_diff": diff,
                }
            )
    finally:
        for fpath in scratch:
            try:
                if fpath.exists():
                    fpath.unlink()
            except OSError:
                pass

    ok = len(swap_checks) > 0 and max_diff >= float(min_mean_abs_diff)
    if not ok and not errors:
        errors.append(
            f"Pose motion check failed: max_swap_diff={max_diff:.4f} < {float(min_mean_abs_diff):.4f}"
        )
    return {
        "ok": ok,
        "swap_checks": swap_checks,
        "max_swap_diff": round(max_diff, 4),
        "errors": errors,
    }


def build_keyframe_contact_sheet(
    paths: Sequence[Path],
    out_path: Path,
    *,
    coordinator: Optional[WaveCoordinator] = None,
    tmp_dir: Optional[Path] = None,
) -> Path:
    """Build a grid JPEG contact sheet from source keyframes via FFmpeg concat + tile."""
    if not paths:
        raise ValueError("build_keyframe_contact_sheet requires at least 1 keyframe path")
    safe_paths = [assert_safe_media_path(Path(p)) for p in paths]
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    work_tmp = _resolve_tmp_dir(tmp_dir=tmp_dir)
    coord = coordinator if coordinator is not None else _make_coordinator(work_tmp.parent)
    ffmpeg_bin = _ffmpeg_bin()

    n = len(safe_paths)
    cols = min(4, max(2, int(math.ceil(math.sqrt(float(n))))))
    rows = int(math.ceil(float(n) / float(cols)))

    concat_path = work_tmp / f"kf_sheet_{uuid.uuid4().hex}.txt"
    try:
        lines: List[str] = []
        for p in safe_paths:
            lines.append(f"file {_escape_concat_path(p)}")
            lines.append("duration 1.0")
        lines.append(f"file {_escape_concat_path(safe_paths[-1])}")
        concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        clean_cmd = [
            ffmpeg_bin,
            "-nostdin",
            "-protocol_whitelist",
            "file,pipe,concat",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-filter_threads",
            "1",
            "-filter_complex_threads",
            "1",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_path),
            "-vf",
            f"scale=360:360:force_original_aspect_ratio=decrease,pad=360:360:(ow-iw)/2:(oh-ih)/2,tile={cols}x{rows}",
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(dest),
        ]
        res = coord.run_worker(clean_cmd, timeout_sec=60.0)
        if res.exit_code != 0 or not dest.is_file() or dest.stat().st_size <= 0:
            raise RuntimeError(f"Keyframe contact sheet failed (exit {res.exit_code}): {res.stderr.strip()}")
        return dest
    finally:
        try:
            if concat_path.exists():
                concat_path.unlink()
        except OSError:
            pass


def render_frame_sequence(
    keyframes: Sequence[Path],
    audio_path: Path,
    out_path: Path,
    *,
    duration_sec: Optional[float] = None,
    fps: int = DEFAULT_FPS,
    width: int = 720,
    height: int = 1280,
    subtitles: Optional[Sequence[Dict[str, Any]]] = None,
    ass_path: Optional[Path] = None,
    contact_sheet_path: Optional[Path] = None,
    crossfade_frames: int = 2,
    swap_interval_sec: float = 0.22,
    cadence: Optional[str] = None,
    data_dir: Optional[Path] = None,
    min_audio_max_volume_db: float = -30.0,
) -> Dict[str, Any]:
    """Render an audio-synced MP4 from distinct keyframes via native FFmpeg concat + WaveCoordinator.

    Note: ``crossfade_frames`` is reserved for future blended transitions; v1 uses deterministic
    hard cel-cuts via the concat demuxer to stay within the 235 MiB RSS budget.
    """
    resolved_data = _resolve_data_dir(data_dir)
    tmp_dir = _resolve_tmp_dir(data_dir=resolved_data)
    coordinator = _make_coordinator(resolved_data)
    errors: List[str] = []
    scratch: List[Path] = []
    fps_i = int(fps)
    fps_warning = fps_warning_for(fps_i)
    resolved_swap_interval = float(swap_interval_sec)
    del crossfade_frames  # Concat demuxer uses deterministic hard cel-cuts to guarantee zero drift.

    def _fail(
        msg: str,
        *,
        distinct_count: int = 0,
        rec_range: Tuple[int, int] = (0, 0),
        tier_warning: Optional[str] = None,
        input_db: Optional[float] = None,
        qa_report: Optional[Dict[str, Any]] = None,
        pose_motion: Optional[Dict[str, Any]] = None,
        target_dur: float = 0.0,
        total_frames: int = 0,
        cs_out: Optional[str] = None,
    ) -> Dict[str, Any]:
        err_list = list(errors)
        if msg and msg not in err_list:
            err_list.append(msg)
        return {
            "ok": False,
            "out_path": str(out_path),
            "width": int(width),
            "height": int(height),
            "fps": fps_i,
            "fps_warning": fps_warning,
            "cadence_swap_interval_sec": resolved_swap_interval,
            "duration_sec": round(target_dur, 4),
            "total_frames": int(total_frames),
            "distinct_keyframes": int(distinct_count),
            "recommended_range": [rec_range[0], rec_range[1]],
            "tier_warning": tier_warning,
            "input_max_volume_db": input_db,
            "qa_report": qa_report,
            "pose_motion": pose_motion,
            "contact_sheet_path": cs_out,
            "errors": err_list,
        }

    try:
        resolved_swap_interval = resolve_cadence_swap_interval(
            cadence=cadence,
            swap_interval_sec=swap_interval_sec,
        )
    except ValueError as exc:
        return _fail(str(exc))

    try:
        safe_audio = assert_safe_media_path(Path(audio_path))
        safe_out = assert_safe_media_path(Path(out_path))
    except (ValueError, PermissionError) as exc:
        return _fail(str(exc))

    if not safe_audio.is_file() or safe_audio.stat().st_size <= 0:
        return _fail(f"Audio file missing or empty: {safe_audio}")

    input_db = probe_input_max_volume_db(safe_audio)
    if input_db is None or input_db <= float(min_audio_max_volume_db):
        return _fail(
            f"Input audio is silent or unreadable (max_volume_db={input_db}, min={min_audio_max_volume_db})",
            input_db=input_db,
        )

    try:
        distinct_paths = measure_distinct_keyframes(keyframes)
    except (ValueError, PermissionError, OSError) as exc:
        return _fail(f"Keyframe validation failed: {exc}", input_db=input_db)

    if len(distinct_paths) < 2:
        return _fail(
            f"Need at least 2 distinct keyframes, got {len(distinct_paths)}",
            distinct_count=len(distinct_paths),
            input_db=input_db,
        )

    try:
        probed_dur, speech_intervals = derive_speech_intervals(safe_audio)
    except (RuntimeError, ValueError, OSError) as exc:
        return _fail(f"Speech interval detection failed: {exc}", distinct_count=len(distinct_paths), input_db=input_db)

    target_dur = float(duration_sec) if duration_sec is not None else float(probed_dur)
    if target_dur <= 0.0:
        return _fail(
            f"Invalid target duration: {target_dur}",
            distinct_count=len(distinct_paths),
            input_db=input_db,
        )

    rec_min, rec_max = recommended_keyframe_count(target_dur)
    tier_warning: Optional[str] = None
    if len(distinct_paths) < rec_min:
        tier_warning = (
            f"Provided {len(distinct_paths)} distinct keyframes for {target_dur:.2f}s video; "
            f"recommended range is {rec_min}-{rec_max}."
        )

    try:
        schedule = build_pose_schedule(
            distinct_paths,
            target_dur,
            fps=fps_i,
            speech_intervals=speech_intervals if speech_intervals else None,
            swap_interval_sec=resolved_swap_interval,
        )
    except ValueError as exc:
        return _fail(
            str(exc),
            distinct_count=len(distinct_paths),
            rec_range=(rec_min, rec_max),
            tier_warning=tier_warning,
            input_db=input_db,
            target_dur=target_dur,
        )

    total_frames = int(schedule[-1]["end_frame"]) if schedule else 0
    exact_dur = total_frames / float(fps_i) if total_frames > 0 else target_dur

    uid = uuid.uuid4().hex
    concat_file = tmp_dir / f"frameseq_{uid}.txt"
    scratch.append(concat_file)
    effective_ass: Optional[Path] = None
    cs_out_str: Optional[str] = None

    try:
        lines: List[str] = []
        for entry in schedule:
            lines.append(f"file {_escape_concat_path(Path(entry['path']))}")
            lines.append(f"duration {float(entry['duration_sec']):.6f}")
        lines.append(f"file {_escape_concat_path(Path(schedule[-1]['path']))}")
        concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        if ass_path is not None:
            effective_ass = assert_safe_media_path(Path(ass_path))
        elif subtitles:
            effective_ass = tmp_dir / f"frameseq_{uid}.ass"
            write_simple_ass(subtitles, effective_ass, width=int(width), height=int(height))
            scratch.append(effective_ass)

        w = int(width)
        h = int(height)
        vf_parts: List[str] = [
            f"fps={fps_i}:round=near",
            f"scale={w}:{h}:force_original_aspect_ratio=increase",
            f"crop={w}:{h}",
            "setsar=1",
            (
                f"scale=w='trunc({w}*(1+0.05*min(t/{exact_dur:.4f},1))/2)*2':"
                f"h='trunc({h}*(1+0.05*min(t/{exact_dur:.4f},1))/2)*2':"
                "eval=frame:flags=fast_bilinear"
            ),
            f"crop={w}:{h}",
            "setsar=1",
        ]
        if effective_ass is not None:
            vf_parts.append(f"ass='{_escape_ass_filter_path(effective_ass)}'")
        vf_chain = ",".join(vf_parts)

        safe_out.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg_bin = _ffmpeg_bin()
        cmd = [
            ffmpeg_bin,
            "-nostdin",
            "-protocol_whitelist",
            "file,pipe,concat",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-filter_threads",
            "1",
            "-filter_complex_threads",
            "1",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_file),
            "-i",
            str(safe_audio),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-vf",
            vf_chain,
            "-af",
            f"highpass=f=80,apad=whole_dur={exact_dur:.4f},loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-x264-params",
            f"threads=1:lookahead-threads=1:rc-lookahead=2:ref=1:bframes=0:keyint={fps_i}:min-keyint={fps_i}:scenecut=0",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps_i),
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-b:a",
            "128k",
            "-t",
            f"{exact_dur:.4f}",
            "-movflags",
            "+faststart",
            str(safe_out),
        ]
        render_res = coordinator.run_worker(cmd, timeout_sec=120.0)
        if render_res.exit_code != 0 or not safe_out.is_file() or safe_out.stat().st_size <= 0:
            return _fail(
                f"FFmpeg render failed (exit {render_res.exit_code}): {render_res.stderr.strip()}",
                distinct_count=len(distinct_paths),
                rec_range=(rec_min, rec_max),
                tier_warning=tier_warning,
                input_db=input_db,
                target_dur=exact_dur,
                total_frames=total_frames,
            )

        if contact_sheet_path is not None:
            cs_path = build_keyframe_contact_sheet(
                distinct_paths,
                Path(contact_sheet_path),
                coordinator=coordinator,
                tmp_dir=tmp_dir,
            )
            cs_out_str = str(cs_path)

        qa_obj = verify_rendered_video(
            safe_out,
            expected_width=w,
            expected_height=h,
            expected_fps=fps_i,
            audio_mode="tts",
            require_audio=True,
        )
        qa_dict = qa_obj.to_dict() if hasattr(qa_obj, "to_dict") else dict(qa_obj)
        pose_motion = verify_pose_motion(
            safe_out,
            schedule,
            fps=fps_i,
            coordinator=coordinator,
            tmp_dir=tmp_dir,
        )

        if not bool(qa_dict.get("ok")):
            errors.extend([str(e) for e in (qa_dict.get("errors") or ["media_qa_failed"])])
        if not bool(pose_motion.get("ok")):
            errors.extend([str(e) for e in (pose_motion.get("errors") or ["pose_motion_failed"])])

        ok = bool(qa_dict.get("ok")) and bool(pose_motion.get("ok"))
        return {
            "ok": ok,
            "out_path": str(safe_out),
            "width": w,
            "height": h,
            "fps": fps_i,
            "fps_warning": fps_warning,
            "cadence_swap_interval_sec": resolved_swap_interval,
            "duration_sec": round(exact_dur, 4),
            "total_frames": total_frames,
            "distinct_keyframes": len(distinct_paths),
            "recommended_range": [rec_min, rec_max],
            "tier_warning": tier_warning,
            "input_max_volume_db": input_db,
            "qa_report": qa_dict,
            "pose_motion": pose_motion,
            "contact_sheet_path": cs_out_str,
            "errors": errors,
        }
    except Exception as exc:
        return _fail(
            f"render_frame_sequence error: {exc}",
            distinct_count=len(distinct_paths),
            rec_range=(rec_min, rec_max),
            tier_warning=tier_warning,
            input_db=input_db,
            target_dur=exact_dur,
            total_frames=total_frames,
            cs_out=cs_out_str,
        )
    finally:
        for fpath in scratch:
            try:
                if fpath.exists():
                    fpath.unlink()
            except OSError:
                pass
