"""Fail-closed remake mastering gate wrapping tools.media_qa.verify_rendered_video."""
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from studio.contracts import MediaQAReport
from tools.media_qa import assert_safe_media_path, verify_rendered_video

_PASS_STATUSES = frozenset({"PASS", "OK", "READY_TO_POST"})
_SILENCE_START_RE = re.compile(r"silence_start:\s*(-?[0-9]+(?:\.[0-9]+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*(-?[0-9]+(?:\.[0-9]+)?)")
_EBUR_I_SUMMARY_RE = re.compile(r"Integrated loudness:\s*\n\s*I:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*LUFS")
_EBUR_I_LINE_RE = re.compile(r"\bI:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*LUFS")
SILENCE_FAIL_SEC = 1.5
LOUDNESS_JUMP_LUFS = 12.0
LETTERBOX_CODE = "QA-LETTERBOX-DETECTED"
_YAVG_RE = re.compile(r"lavfi\.signalstats\.YAVG=\s*(-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")
_YVARD_RE = re.compile(r"lavfi\.signalstats\.YVARD=\s*(-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")


def _normalize_report(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, MediaQAReport):
        payload = raw.to_dict()
    elif isinstance(raw, dict):
        payload = dict(raw)
    else:
        return {
            "ok": False,
            "status": "FAIL",
            "reason": "video_qa_report_invalid",
            "errors": ["video_qa report must be a MediaQAReport or dict"],
        }
    status = str(payload.get("status") or "").upper()
    ok = bool(payload.get("ok")) or status in _PASS_STATUSES
    errors = [str(item) for item in (payload.get("errors") or [])]
    if ok and errors:
        ok = False
        status = "FAIL"
    elif ok:
        status = "PASS"
    else:
        status = status if status and status not in _PASS_STATUSES else "FAIL"
    out = dict(payload)
    out["ok"] = ok
    out["status"] = status
    out["errors"] = errors
    if not ok and not out.get("reason"):
        out["reason"] = errors[0] if errors else "video_qa_failed"
    return out


def _probe_duration(mp4_path: Path) -> float:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return 0.0
    cmd = [
        ffprobe_bin,
        "-protocol_whitelist",
        "file,pipe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(mp4_path),
    ]
    try:
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return 0.0
    if res.returncode != 0:
        return 0.0
    try:
        data = json.loads(res.stdout or "{}")
        return float((data.get("format") or {}).get("duration") or 0.0)
    except (ValueError, TypeError):
        return 0.0


def _parse_silence_intervals(stderr_text: str, duration: float) -> List[Tuple[float, float]]:
    silences: List[Tuple[float, float]] = []
    open_start: Optional[float] = None
    dur = max(0.0, float(duration))
    for line in stderr_text.splitlines():
        ms = _SILENCE_START_RE.search(line)
        if ms:
            open_start = max(0.0, min(dur if dur else 1e9, float(ms.group(1))))
            continue
        me = _SILENCE_END_RE.search(line)
        if me and open_start is not None:
            end_v = max(open_start, float(me.group(1)))
            if dur:
                end_v = min(dur, end_v)
            silences.append((round(open_start, 3), round(end_v, 3)))
            open_start = None
    if open_start is not None:
        end_v = dur if dur > open_start else open_start
        silences.append((round(open_start, 3), round(end_v, 3)))
    return silences


def detect_silence_intervals(mp4_path: Path, *, min_dur: float = 0.20) -> Tuple[List[Tuple[float, float]], float]:
    """Run silencedetect across the whole rendered file (not just 0-3s)."""
    safe = assert_safe_media_path(Path(mp4_path))
    ffmpeg_bin = shutil.which("ffmpeg")
    duration = _probe_duration(safe)
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg binary not found on PATH")
    cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-threads",
        "1",
        "-i",
        str(safe),
        "-vn",
        "-sn",
        "-dn",
        "-af",
        f"silencedetect=noise=-32dB:d={float(min_dur):.2f}",
        "-f",
        "null",
        "-",
    ]
    try:
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"silencedetect failed: {exc}") from exc
    blob = (res.stderr or "") + "\n" + (res.stdout or "")
    intervals = _parse_silence_intervals(blob, duration)
    return intervals, duration


def mid_tail_silence_failures(
    intervals: Sequence[Tuple[float, float]],
    duration: float,
    *,
    min_span: float = SILENCE_FAIL_SEC,
) -> List[Dict[str, float]]:
    """Silence >= 1.5s in the middle or tail of the video (opening pre-roll is ignored)."""
    dur = max(0.0, float(duration))
    bad: List[Dict[str, float]] = []
    for start, end in intervals:
        span = float(end) - float(start)
        if span + 1e-6 < float(min_span):
            continue
        is_tail = float(end) >= max(0.0, dur - 0.20) if dur else True
        is_mid = float(start) >= 0.25
        if is_tail or is_mid:
            bad.append({"start_sec": round(float(start), 3), "end_sec": round(float(end), 3), "span_sec": round(span, 3)})
    return bad


def _parse_ebur_lufs(stderr_text: str) -> Optional[float]:
    m_i = _EBUR_I_SUMMARY_RE.search(stderr_text)
    if m_i:
        return float(m_i.group(1))
    matches = _EBUR_I_LINE_RE.findall(stderr_text)
    if matches:
        return float(matches[-1])
    return None


def detect_loudness_jumps(
    mp4_path: Path,
    beat_windows: Sequence[Any],
    *,
    jump_lufs: float = LOUDNESS_JUMP_LUFS,
) -> List[Dict[str, Any]]:
    """Flag extreme LUFS cliffs between adjacent beats."""
    safe = assert_safe_media_path(Path(mp4_path))
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return []
    windows: List[Tuple[float, float]] = []
    for item in beat_windows:
        if isinstance(item, dict):
            start = float(item.get("start_sec") or item.get("start") or 0.0)
            end = float(item.get("end_sec") or item.get("end") or 0.0)
        elif isinstance(item, (list, tuple)) and len(item) >= 3:
            start = float(item[1])
            end = float(item[2])
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            start = float(item[0])
            end = float(item[1])
        else:
            continue
        if end - start < 0.25:
            continue
        windows.append((start, end))
    lufs_vals: List[Optional[float]] = []
    for start, end in windows:
        cmd = [
            ffmpeg_bin,
            "-nostdin",
            "-protocol_whitelist",
            "file,pipe",
            "-hide_banner",
            "-threads",
            "1",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{max(0.25, end - start):.3f}",
            "-i",
            str(safe),
            "-vn",
            "-af",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ]
        try:
            res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            lufs_vals.append(_parse_ebur_lufs((res.stderr or "") + "\n" + (res.stdout or "")))
        except (OSError, subprocess.TimeoutExpired):
            lufs_vals.append(None)
    jumps: List[Dict[str, Any]] = []
    for i in range(len(lufs_vals) - 1):
        a = lufs_vals[i]
        b = lufs_vals[i + 1]
        if a is None or b is None:
            continue
        delta = abs(float(a) - float(b))
        jumps.append(
            {
                "from_index": i,
                "to_index": i + 1,
                "from_lufs": round(float(a), 2),
                "to_lufs": round(float(b), 2),
                "delta_lufs": round(delta, 2),
                "fail": delta >= float(jump_lufs),
            }
        )
    return jumps


def _mean_signal(blob: str, pattern: re.Pattern[str]) -> Optional[float]:
    vals = [float(x) for x in pattern.findall(blob or "")]
    if not vals:
        return None
    return sum(vals) / float(len(vals))


def _region_stats(mp4_path: Path, crop: str, extra_vf: str = "") -> Dict[str, Optional[float]]:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {"yavg": None, "yvard": None}
    vf = f"{crop},{extra_vf}signalstats,metadata=print" if extra_vf else f"{crop},signalstats,metadata=print"
    cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        "-i",
        str(mp4_path),
        "-an",
        "-sn",
        "-dn",
        "-vf",
        vf,
        "-f",
        "null",
        "-",
    ]
    try:
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40)
        blob = (res.stderr or "") + "\n" + (res.stdout or "")
    except (OSError, subprocess.TimeoutExpired):
        return {"yavg": None, "yvard": None}
    return {"yavg": _mean_signal(blob, _YAVG_RE), "yvard": _mean_signal(blob, _YVARD_RE)}


def detect_letterbox(
    mp4_path: Path,
    *,
    strip_frac: float = 0.12,
) -> Dict[str, Any]:
    """Detect static black bars or blurred/low-edge letterbox padding on a 9:16 frame."""
    safe = assert_safe_media_path(Path(mp4_path))
    top = _region_stats(safe, f"crop=iw:ih*{strip_frac:.3f}:0:0")
    bot = _region_stats(safe, f"crop=iw:ih*{strip_frac:.3f}:0:ih*{1.0 - strip_frac:.3f}")
    center = _region_stats(safe, "crop=iw:ih*0.50:0:ih*0.25")
    top_edge = _region_stats(safe, f"crop=iw:ih*{strip_frac:.3f}:0:0", extra_vf="edgedetect=low=0.1:high=0.3,")
    bot_edge = _region_stats(
        safe,
        f"crop=iw:ih*{strip_frac:.3f}:0:ih*{1.0 - strip_frac:.3f}",
        extra_vf="edgedetect=low=0.1:high=0.3,",
    )
    cen_edge = _region_stats(safe, "crop=iw:ih*0.50:0:ih*0.25", extra_vf="edgedetect=low=0.1:high=0.3,")
    ty = float(top.get("yavg") or 128.0)
    by_ = float(bot.get("yavg") or 128.0)
    cy = float(center.get("yavg") or 128.0)
    tv = float(top.get("yvard") or 40.0)
    bv = float(bot.get("yvard") or 40.0)
    te = float(top_edge.get("yavg") or 20.0)
    be = float(bot_edge.get("yavg") or 20.0)
    ce = float(cen_edge.get("yavg") or 20.0)
    black_bars = ty <= 18.0 and by_ <= 18.0 and cy - max(ty, by_) >= 25.0
    strip_blur = tv <= 12.0 and bv <= 12.0
    low_edge = ce > 8.0 and te <= max(2.5, ce * 0.18) and be <= max(2.5, ce * 0.18)
    detected = bool(black_bars or (strip_blur and low_edge) or (low_edge and abs(ty - by_) < 18.0 and cy - ((ty + by_) / 2.0) >= 8.0))
    return {
        "detected": detected,
        "black_bars": black_bars,
        "blurry_padding": bool(strip_blur and low_edge),
        "code": LETTERBOX_CODE if detected else None,
        "top_luma": round(ty, 2),
        "bottom_luma": round(by_, 2),
        "center_luma": round(cy, 2),
        "top_edge": round(te, 2),
        "bottom_edge": round(be, 2),
        "center_edge": round(ce, 2),
    }


def evaluate_video_qa(
    mp4_path: Optional[Path] = None,
    report: Optional[Any] = None,
    *,
    expected_width: int = 1080,
    expected_height: int = 1920,
    expected_fps: int = 30,
    audio_mode: str = "lavfi_ambient",
    contact_sheet_path: Optional[Path] = None,
    require_audio: bool = True,
    silent_ok: bool = False,
    allow_letterbox: bool = False,
    produce_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """PASS only when a mastered MP4 clears media_qa plus remake quality gates."""
    if report is not None:
        out = _normalize_report(report)
    elif mp4_path is None:
        return {
            "ok": False,
            "status": "FAIL",
            "reason": "mastered_mp4_missing",
            "errors": ["FFmpeg mastering output missing; video_qa cannot PASS"],
        }
    else:
        qa = verify_rendered_video(
            Path(mp4_path),
            expected_width=int(expected_width),
            expected_height=int(expected_height),
            expected_fps=int(expected_fps),
            audio_mode=str(audio_mode),
            contact_sheet_path=Path(contact_sheet_path) if contact_sheet_path is not None else None,
            require_audio=bool(require_audio),
        )
        out = _normalize_report(qa)

    extra: List[str] = []
    quality: Dict[str, Any] = {}
    meta = produce_meta if isinstance(produce_meta, dict) else {}
    mp4: Optional[Path] = Path(mp4_path) if mp4_path is not None else None

    if mp4 is not None and mp4.is_file():
        try:
            intervals, duration = detect_silence_intervals(mp4)
        except (OSError, RuntimeError, ValueError) as exc:
            intervals = []
            duration = 0.0
            extra.append(f"silencedetect failed: {exc}")
        max_sil = max((float(e) - float(s) for s, e in intervals), default=0.0)
        quality["silence_intervals"] = [[float(s), float(e)] for s, e in intervals]
        quality["max_silence_sec"] = round(max_sil, 3)
        out["max_silence_sec"] = round(max_sil, 3)
        if not silent_ok:
            bad = mid_tail_silence_failures(intervals, duration)
            if bad:
                extra.append(
                    f"Dead silence {bad[0]['span_sec']:.2f}s in mid/tail "
                    f"(>= {SILENCE_FAIL_SEC}s at {bad[0]['start_sec']:.2f}-{bad[0]['end_sec']:.2f})"
                )
        windows = meta.get("beat_windows") or []
        if windows:
            jumps = detect_loudness_jumps(mp4, windows)
            quality["loudness_jumps"] = jumps
            cliff = next((j for j in jumps if j.get("fail")), None)
            if cliff:
                extra.append(
                    f"Audio loudness cliff {cliff['delta_lufs']:.1f} LU between beats "
                    f"{cliff['from_index']} and {cliff['to_index']}"
                )
        portrait = int(expected_height) > int(expected_width)
        if portrait and not allow_letterbox:
            try:
                letter = detect_letterbox(mp4)
            except (OSError, RuntimeError, ValueError) as exc:
                letter = {"detected": False, "error": str(exc)}
            quality["letterbox"] = letter
            out["letterbox"] = letter
            if letter.get("detected"):
                extra.append(
                    f"{LETTERBOX_CODE}: 9:16 output has black bars or blurry letterbox padding. "
                    "Use full-bleed crop (scale=W:H:force_original_aspect_ratio=increase,crop=W:H). "
                    "Pass --allow-letterbox only as an explicit override."
                )

    if meta:
        coverage = meta.get("visual_anchor_coverage")
        used = meta.get("distinct_clips_used")
        src_n = meta.get("source_clip_count")
        line_chars = meta.get("text_max_line_chars")
        if coverage is not None:
            quality["visual_anchor_coverage"] = coverage
            out["visual_anchor_coverage"] = coverage
        if used is not None:
            quality["distinct_clips_used"] = used
            out["distinct_clips_used"] = used
        if line_chars is not None:
            quality["text_max_line_chars"] = line_chars
            out["text_max_line_chars"] = line_chars
        try:
            src_count = int(src_n or 0)
            used_count = int(used if used is not None else 0)
        except (TypeError, ValueError):
            src_count = 0
            used_count = 0
        if src_count >= 2 and used_count <= 1:
            extra.append(
                f"Multi-clip collapse: {src_count} source clips supplied but output used {used_count}"
            )
        if src_count >= 2 and bool(meta.get("adjacent_duplicate")):
            extra.append("Back-to-back identical source clip while multiple sources were available")

    out["quality"] = quality
    if extra:
        errors = list(out.get("errors") or []) + extra
        out["errors"] = errors
        out["ok"] = False
        out["status"] = "FAIL"
        out["reason"] = extra[0]
    return out
