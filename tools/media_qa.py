"""Fail-closed Media QA Inspector, ISO-BMFF Faststart Verifier, and Rendered Video Verifier."""
import json
import re
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from studio.contracts import MediaQAReport

_SENSITIVE_DOT_SEGMENTS = frozenset(
    {".ssh", ".aws", ".gnupg", ".kube", ".docker", ".netrc", ".npmrc", ".pypirc"}
)
_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_FFMPEG_PROTOCOL_PREFIX_RE = re.compile(
    r"^(?:http|https|ftp|rtmp|rtsp|concat|pipe|subfile|lavfi|data|file):",
    re.IGNORECASE,
)
_BLACK_PAIR_RE = re.compile(
    r"black_start:([0-9]+(?:\.[0-9]+)?)\s+black_end:([0-9]+(?:\.[0-9]+)?)"
)
_BLACK_START_RE = re.compile(r"black_start:([0-9]+(?:\.[0-9]+)?)")
_FREEZE_START_RE = re.compile(r"lavfi\.freezedetect\.freeze_start:\s*([0-9]+(?:\.[0-9]+)?)")
_FREEZE_END_RE = re.compile(r"lavfi\.freezedetect\.freeze_end:\s*([0-9]+(?:\.[0-9]+)?)")
_EBUR_I_SUMMARY_RE = re.compile(r"Integrated loudness:\s*\n\s*I:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*LUFS")
_EBUR_PEAK_SUMMARY_RE = re.compile(r"True peak:\s*\n\s*Peak:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dBFS")
_EBUR_I_LINE_RE = re.compile(r"\bI:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*LUFS")
_EBUR_TPK_LINE_RE = re.compile(r"\bTPK:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dBFS")
_VOLUMEDETECT_MAX_RE = re.compile(r"max_volume:\s*(-inf|-?[0-9]+(?:\.[0-9]+)?)\s*dB", re.IGNORECASE)


def assert_safe_media_path(path: Path) -> Path:
    """Reject leading dashes, non-local URLs/protocols, sensitive paths, and non-regular files."""
    if path is None:
        raise ValueError("Media path cannot be None")
    raw_str = str(path)
    if not raw_str or not raw_str.strip() or "\x00" in raw_str:
        raise ValueError(f"Invalid media path: {raw_str!r}")
    if raw_str.lstrip().startswith("-"):
        raise ValueError(f"Media path must not start with '-': {raw_str!r}")
    if _URL_SCHEME_RE.match(raw_str) or _FFMPEG_PROTOCOL_PREFIX_RE.match(raw_str):
        raise ValueError(f"Non-local URL or FFmpeg protocol rejected: {raw_str!r}")

    raw = Path(raw_str)
    resolved = raw.expanduser().resolve(strict=False)
    for candidate_parts in (raw.parts, resolved.parts):
        parts_low = [p.lower() for p in candidate_parts]
        for idx, low in enumerate(parts_low):
            if low.startswith(".env") or low == "kredensial" or low == "credentials.json":
                raise PermissionError(f"Access to secret/credential path denied: {path}")
            if low.endswith((".log", ".token")):
                raise PermissionError(f"Access to log/token path denied: {path}")
            if low in _SENSITIVE_DOT_SEGMENTS:
                raise PermissionError(f"Access to sensitive dot-directory/file denied: {path}")
            if low == ".git" and idx + 1 < len(parts_low) and parts_low[idx + 1] == "hooks":
                raise PermissionError(f"Access to .git/hooks path denied: {path}")

    if resolved.exists() and not resolved.is_file():
        raise ValueError(f"Media path is not a regular file: {resolved}")
    return resolved


def verify_faststart_moov(path: Path) -> bool:
    """Parse top-level ISO-BMFF 8/16-byte box headers and confirm moov offset < mdat offset."""
    safe_path = assert_safe_media_path(Path(path))
    if not safe_path.is_file():
        return False
    file_size = safe_path.stat().st_size
    if file_size < 8:
        return False

    moov_offset: Optional[int] = None
    mdat_offset: Optional[int] = None
    offset = 0

    try:
        with open(safe_path, "rb") as fh:
            while offset + 8 <= file_size:
                fh.seek(offset)
                header = fh.read(8)
                if len(header) < 8:
                    break
                size32, box_type = struct.unpack(">I4s", header)
                if size32 == 1:
                    ext = fh.read(8)
                    if len(ext) < 8:
                        break
                    box_size = struct.unpack(">Q", ext)[0]
                    min_header = 16
                elif size32 == 0:
                    box_size = file_size - offset
                    min_header = 8
                else:
                    box_size = size32
                    min_header = 8

                if box_size < min_header or offset + box_size > file_size:
                    break

                if box_type == b"moov" and moov_offset is None:
                    moov_offset = offset
                elif box_type == b"mdat" and mdat_offset is None:
                    mdat_offset = offset

                if moov_offset is not None and mdat_offset is not None:
                    return moov_offset < mdat_offset

                offset += box_size
    except OSError:
        return False

    return moov_offset is not None and mdat_offset is not None and moov_offset < mdat_offset


def _parse_rational_fps(raw_rate: Any) -> Optional[float]:
    if raw_rate is None:
        return None
    text = str(raw_rate).strip()
    if not text or text.upper() == "N/A":
        return None
    if "/" in text:
        num_s, den_s = text.split("/", 1)
        try:
            num = float(num_s)
            den = float(den_s)
        except ValueError:
            return None
        if num <= 0.0 or den <= 0.0:
            return None
        val = num / den
    else:
        try:
            val = float(text)
        except ValueError:
            return None
    return val if 0.5 <= val <= 240.0 else None


def _parse_duration(val: Any) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.upper() == "N/A":
        return None
    try:
        parsed = float(s)
    except ValueError:
        return None
    return parsed if parsed > 0.0 else None


def _read_magic_header(path: Path) -> str:
    try:
        with open(path, "rb") as fh:
            return fh.read(16).hex()
    except OSError:
        return ""


def _parse_black_and_freeze(
    stderr_text: str,
    total_dur: float,
) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    black_intervals: List[Tuple[float, float]] = []
    open_black: Optional[float] = None
    for line in stderr_text.splitlines():
        m_pair = _BLACK_PAIR_RE.search(line)
        if m_pair:
            black_intervals.append((round(float(m_pair.group(1)), 3), round(float(m_pair.group(2)), 3)))
            open_black = None
            continue
        m_bs = _BLACK_START_RE.search(line)
        if m_bs and "black_end:" not in line:
            open_black = float(m_bs.group(1))
    if open_black is not None and total_dur > open_black:
        black_intervals.append((round(open_black, 3), round(total_dur, 3)))

    freeze_intervals: List[Tuple[float, float]] = []
    open_freeze: Optional[float] = None
    for line in stderr_text.splitlines():
        m_fs = _FREEZE_START_RE.search(line)
        if m_fs:
            open_freeze = float(m_fs.group(1))
            continue
        m_fe = _FREEZE_END_RE.search(line)
        if m_fe and open_freeze is not None:
            freeze_intervals.append((round(open_freeze, 3), round(float(m_fe.group(1)), 3)))
            open_freeze = None
    if open_freeze is not None and (total_dur - open_freeze) >= 1.8:
        freeze_intervals.append((round(open_freeze, 3), round(total_dur, 3)))

    return black_intervals, freeze_intervals


def _parse_ebur128(stderr_text: str) -> Tuple[Optional[float], Optional[float]]:
    lufs: Optional[float] = None
    tpk: Optional[float] = None
    m_i = _EBUR_I_SUMMARY_RE.search(stderr_text)
    if m_i:
        lufs = float(m_i.group(1))
    else:
        matches = _EBUR_I_LINE_RE.findall(stderr_text)
        if matches:
            lufs = float(matches[-1])

    m_p = _EBUR_PEAK_SUMMARY_RE.search(stderr_text)
    if m_p:
        tpk = float(m_p.group(1))
    else:
        matches_p = _EBUR_TPK_LINE_RE.findall(stderr_text)
        if matches_p:
            tpk = float(matches_p[-1])

    return lufs, tpk


def _parse_max_volume_db(stderr_text: str) -> Optional[float]:
    m = _VOLUMEDETECT_MAX_RE.search(stderr_text)
    if not m:
        return None
    raw = m.group(1).strip().lower()
    if raw == "-inf":
        return -99.0
    return float(raw)


def probe_input_max_volume_db(
    audio_path: Path,
    *,
    ffmpeg_bin: str = "ffmpeg",
    timeout_sec: float = 30.0,
) -> Optional[float]:
    """Probe input audio max_volume in dB via ffmpeg volumedetect (-99.0 for -inf, None if unreadable/no audio)."""
    safe_path = assert_safe_media_path(Path(audio_path))
    if not safe_path.is_file() or safe_path.stat().st_size == 0:
        return None
    resolved_bin = shutil.which(ffmpeg_bin) or ffmpeg_bin
    cmd = [
        resolved_bin,
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-i",
        str(safe_path),
        "-af",
        "volumedetect",
        "-f",
        "null",
        "-",
    ]
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return _parse_max_volume_db((res.stderr or "") + "\n" + (res.stdout or ""))


def _map_offending_scenes(
    intervals: List[Tuple[float, float]],
    scene_windows: Optional[List[Tuple[str, float, float]]],
) -> List[str]:
    if not intervals or not scene_windows:
        return []
    offending: List[str] = []
    seen = set()
    for sid, s_start, s_end in scene_windows:
        for i_start, i_end in intervals:
            overlap = min(i_end, s_end) - max(i_start, s_start)
            if overlap > 0.05 or (i_start < s_end and i_end > s_start and (i_end - i_start) > 0.0):
                if sid not in seen:
                    seen.add(sid)
                    offending.append(sid)
                break
    return offending


def inspect_media(
    file_path: Path,
    check_black: bool = False,
    contact_sheet: Optional[Path] = None,
    cols: int = 4,
    rows: int = 3,
) -> Dict[str, Any]:
    """Inspect media file via ffprobe/ffmpeg, always populating basic_file_info and failing closed."""
    target = assert_safe_media_path(Path(file_path))
    exists = target.is_file()
    size_bytes = target.stat().st_size if exists else 0
    basic_info = {
        "file_name": target.name,
        "size_bytes": size_bytes,
        "suffix": target.suffix,
        "exists": exists,
        "magic_header": _read_magic_header(target) if exists else "",
    }

    ffprobe_bin = shutil.which("ffprobe")
    ffmpeg_bin = shutil.which("ffmpeg")
    errors: List[str] = []
    diagnostics: List[str] = []

    if not exists or size_bytes == 0:
        errors.append("Media file is missing or empty (0 bytes).")
        return {
            "status": "FAIL",
            "ok": False,
            "ffmpeg_available": ffmpeg_bin is not None,
            "ffprobe_available": ffprobe_bin is not None,
            "basic_file_info": basic_info,
            "probe_data": {},
            "diagnostics": diagnostics,
            "errors": errors,
        }

    if not ffprobe_bin or not ffmpeg_bin:
        errors.append("ffmpeg or ffprobe binary not found on PATH.")
        return {
            "status": "FAIL",
            "ok": False,
            "ffmpeg_available": ffmpeg_bin is not None,
            "ffprobe_available": ffprobe_bin is not None,
            "basic_file_info": basic_info,
            "probe_data": {},
            "diagnostics": diagnostics,
            "errors": errors,
        }

    probe_data: Dict[str, Any] = {}
    probe_cmd = [
        ffprobe_bin,
        "-protocol_whitelist",
        "file,pipe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(target),
    ]
    try:
        res = subprocess.run(probe_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
        if res.returncode != 0:
            errors.append(f"ffprobe exited with {res.returncode}: {res.stderr.strip()}")
        else:
            probe_data = json.loads(res.stdout or "{}")
    except Exception as exc:
        errors.append(f"ffprobe execution failed: {exc}")

    streams = probe_data.get("streams") if isinstance(probe_data, dict) else None
    if not isinstance(streams, list) or len(streams) == 0:
        errors.append("ffprobe returned 0 media streams.")

    if errors:
        return {
            "status": "FAIL",
            "ok": False,
            "ffmpeg_available": True,
            "ffprobe_available": True,
            "basic_file_info": basic_info,
            "probe_data": probe_data,
            "diagnostics": diagnostics,
            "errors": errors,
        }

    if check_black:
        bcmd = [
            ffmpeg_bin,
            "-nostdin",
            "-protocol_whitelist",
            "file,pipe",
            "-hide_banner",
            "-threads",
            "1",
            "-i",
            str(target),
            "-vf",
            "blackdetect=d=0.5:pix_th=0.10",
            "-f",
            "null",
            "-",
        ]
        try:
            bres = subprocess.run(bcmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            black_out = (bres.stderr or "") + "\n" + (bres.stdout or "")
            if "black_start" in black_out:
                diagnostics.append("Black segments detected in video stream.")
                errors.append("Black segments detected in video stream.")
        except Exception as exc:
            errors.append(f"blackdetect failed: {exc}")

    if contact_sheet is not None:
        cs_path = assert_safe_media_path(Path(contact_sheet))
        cs_path.parent.mkdir(parents=True, exist_ok=True)
        fmt_dur = _parse_duration((probe_data.get("format") or {}).get("duration")) or 5.0
        total_tiles = max(1, int(cols) * int(rows))
        fps_expr = f"{total_tiles}/{max(fmt_dur, 0.5):.4f}"
        ccmd = [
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
            str(target),
            "-vf",
            f"fps={fps_expr},scale=360:-2,tile={int(cols)}x{int(rows)}",
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(cs_path),
        ]
        try:
            cres = subprocess.run(ccmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            if cres.returncode == 0 and cs_path.is_file() and cs_path.stat().st_size > 0:
                diagnostics.append(f"Contact sheet rendered to {cs_path}")
            else:
                errors.append(f"Contact sheet generation failed: {cres.stderr.strip()}")
        except Exception as exc:
            errors.append(f"Contact sheet generation error: {exc}")

    ok = len(errors) == 0
    return {
        "status": "SUCCESS" if ok else "FAIL",
        "ok": ok,
        "ffmpeg_available": True,
        "ffprobe_available": True,
        "basic_file_info": basic_info,
        "probe_data": probe_data,
        "diagnostics": diagnostics,
        "errors": errors,
    }


def verify_rendered_video(
    mp4_path: Path,
    expected_width: int,
    expected_height: int,
    expected_fps: int = 30,
    audio_mode: str = "lavfi_ambient",
    contact_sheet_path: Optional[Path] = None,
    require_audio: bool = True,
    scene_windows: Optional[List[Tuple[str, float, float]]] = None,
) -> MediaQAReport:
    """Fail-closed verification of encoded MP4: streams, faststart moov, black/freeze, ebur128, and contact sheet."""
    safe_mp4 = assert_safe_media_path(Path(mp4_path))
    safe_sheet = assert_safe_media_path(Path(contact_sheet_path)) if contact_sheet_path is not None else None
    errors: List[str] = []

    def _fail_report(
        *,
        width: int = 0,
        height: int = 0,
        fps: float = 0.0,
        v_codec: str = "",
        pix_fmt: str = "",
        a_codec: str = "",
        v_dur: float = 0.0,
        a_dur: float = 0.0,
        av_drift: float = 0.0,
        faststart: bool = False,
        lufs: Optional[float] = None,
        tpk: Optional[float] = None,
        blacks: Optional[List[Tuple[float, float]]] = None,
        freezes: Optional[List[Tuple[float, float]]] = None,
        offending: Optional[List[str]] = None,
        cs_out: Optional[str] = None,
        max_vol_db: Optional[float] = None,
    ) -> MediaQAReport:
        return MediaQAReport(
            ok=False,
            status="FAIL",
            width=width,
            height=height,
            fps=fps,
            video_codec=v_codec,
            pix_fmt=pix_fmt,
            audio_codec=a_codec,
            video_duration_sec=round(v_dur, 4),
            audio_duration_sec=round(a_dur, 4),
            av_drift_sec=round(av_drift, 4),
            faststart_moov=faststart,
            integrated_lufs=lufs,
            true_peak_dbtp=tpk,
            black_intervals=list(blacks or []),
            freeze_intervals=list(freezes or []),
            offending_scenes=list(offending or []),
            contact_sheet_path=cs_out,
            errors=list(errors),
            max_volume_db=max_vol_db,
        )

    if not safe_mp4.is_file() or safe_mp4.stat().st_size == 0:
        errors.append(f"Rendered MP4 missing or empty: {safe_mp4}")
        return _fail_report()

    ffprobe_bin = shutil.which("ffprobe")
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffprobe_bin or not ffmpeg_bin:
        errors.append("ffmpeg or ffprobe binary not found on PATH")
        return _fail_report()

    probe_cmd = [
        ffprobe_bin,
        "-protocol_whitelist",
        "file,pipe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(safe_mp4),
    ]
    try:
        pres = subprocess.run(probe_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
    except Exception as exc:
        errors.append(f"ffprobe failed: {exc}")
        return _fail_report()

    if pres.returncode != 0:
        errors.append(f"ffprobe exited with {pres.returncode}: {pres.stderr.strip()}")
        return _fail_report()

    try:
        pdata = json.loads(pres.stdout or "{}")
    except ValueError as exc:
        errors.append(f"ffprobe JSON invalid: {exc}")
        return _fail_report()

    fmt_info = pdata.get("format") or {}
    streams = pdata.get("streams") or []
    if not isinstance(streams, list) or not streams:
        errors.append("MP4 contains 0 streams")
        return _fail_report()

    v_stream = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"), None)

    if v_stream is None:
        errors.append("Missing video stream")
        return _fail_report()

    width = int(v_stream.get("width") or 0)
    height = int(v_stream.get("height") or 0)
    v_codec = str(v_stream.get("codec_name") or "")
    pix_fmt = str(v_stream.get("pix_fmt") or "")
    fps = _parse_rational_fps(v_stream.get("avg_frame_rate")) or _parse_rational_fps(v_stream.get("r_frame_rate")) or 0.0
    v_dur = _parse_duration(v_stream.get("duration")) or _parse_duration(fmt_info.get("duration")) or 0.0

    a_codec = str(a_stream.get("codec_name") or "") if a_stream else ""
    a_channels = int(a_stream.get("channels") or 0) if a_stream else 0
    a_dur = (_parse_duration(a_stream.get("duration")) or _parse_duration(fmt_info.get("duration")) or 0.0) if a_stream else 0.0
    av_drift = abs(v_dur - a_dur) if (v_dur > 0.0 and a_dur > 0.0) else 0.0
    faststart = verify_faststart_moov(safe_mp4)

    if v_codec != "h264":
        errors.append(f"Unexpected video codec {v_codec!r} (expected 'h264')")
    if pix_fmt != "yuv420p":
        errors.append(f"Unexpected pix_fmt {pix_fmt!r} (expected 'yuv420p')")
    if (width, height) != (int(expected_width), int(expected_height)):
        errors.append(f"Dimension mismatch {width}x{height} (expected {expected_width}x{expected_height})")
    if fps <= 0.0 or abs(fps - float(expected_fps)) > 1.0:
        errors.append(f"FPS mismatch {fps:.2f} (expected {expected_fps})")
    if v_dur <= 0.0:
        errors.append("Video duration is <= 0")
    if not faststart:
        errors.append("MP4 faststart check failed (moov box must precede mdat box)")

    if require_audio:
        if a_stream is None:
            errors.append("Missing required audio stream")
        else:
            if a_codec != "aac":
                errors.append(f"Unexpected audio codec {a_codec!r} (expected 'aac')")
            if a_channels != 2:
                errors.append(f"Expected stereo audio (channels=2), got {a_channels}")
            if a_dur <= 0.0:
                errors.append("Audio duration is <= 0")
            elif av_drift > 0.15:
                errors.append(f"A/V duration drift {av_drift:.3f}s exceeds 0.15s cap")
    elif a_stream is not None and a_dur > 0.0 and av_drift > 0.15:
        errors.append(f"A/V duration drift {av_drift:.3f}s exceeds 0.15s cap")

    # Pass 1: diagnostic null decode (blackdetect + freezedetect + ebur128)
    pass1_cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-threads",
        "1",
        "-i",
        str(safe_mp4),
        "-vf",
        "blackdetect=d=0.5:pix_th=0.10,freezedetect=n=0.003:d=1.8",
    ]
    if a_stream is not None:
        pass1_cmd.extend(["-af", "ebur128=peak=true,volumedetect"])
    pass1_cmd.extend(["-f", "null", "-"])

    black_intervals: List[Tuple[float, float]] = []
    freeze_intervals: List[Tuple[float, float]] = []
    lufs: Optional[float] = None
    tpk: Optional[float] = None
    max_vol_db: Optional[float] = None

    try:
        p1 = subprocess.run(pass1_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        if p1.returncode != 0:
            errors.append(f"Diagnostic decode failed (exit {p1.returncode}): {p1.stderr.strip()}")
        else:
            stderr_blob = p1.stderr or ""
            black_intervals, freeze_intervals = _parse_black_and_freeze(stderr_blob, v_dur)
            if a_stream is not None:
                lufs, tpk = _parse_ebur128(stderr_blob)
                max_vol_db = _parse_max_volume_db(stderr_blob)
    except Exception as exc:
        errors.append(f"Diagnostic decode error: {exc}")

    bad_black = [iv for iv in black_intervals if (iv[1] - iv[0]) >= 0.5 or iv[0] < 0.2]
    if bad_black:
        errors.append(f"Black frame intervals detected: {bad_black}")
    bad_freeze = [iv for iv in freeze_intervals if (iv[1] - iv[0]) >= 1.8]
    if bad_freeze:
        errors.append(f"Frozen frame intervals detected: {bad_freeze}")

    mode_norm = str(audio_mode or "lavfi_ambient").strip().lower()
    if require_audio and a_stream is not None:
        if mode_norm in ("speech", "user_audio", "tts"):
            if lufs is None or lufs <= -60.0 or max_vol_db is None or max_vol_db <= -30.0:
                errors.append(
                    f"Silent or unreadable {mode_norm} audio stream "
                    f"(lufs={lufs}, max_volume_db={max_vol_db})"
                )
        elif lufs is None or lufs <= -60.0:
            errors.append(
                f"Silent or unreadable {mode_norm} audio stream "
                f"(lufs={lufs}, max_volume_db={max_vol_db})"
            )

    if a_stream is not None and lufs is not None and lufs > -60.0:
        if mode_norm in ("speech", "user_audio", "tts"):
            if not (-20.0 <= lufs <= -12.0):
                errors.append(f"Speech loudness {lufs:.2f} LUFS outside [-20.0, -12.0]")
        else:
            if not (-27.0 <= lufs <= -19.0):
                errors.append(f"Ambient loudness {lufs:.2f} LUFS outside [-27.0, -19.0]")
    if a_stream is not None and tpk is not None and tpk > -0.5:
        errors.append(f"True peak {tpk:.2f} dBTP exceeds -0.5 dBTP ceiling")

    offending_scenes = _map_offending_scenes(bad_black + bad_freeze, scene_windows)

    # Pass 2: 6-tile single-output contact sheet
    cs_str: Optional[str] = None
    if safe_sheet is not None and v_dur > 0.0:
        safe_sheet.parent.mkdir(parents=True, exist_ok=True)
        tile_grid = "2x3" if int(expected_height) > int(expected_width) else "3x2"
        fps_expr = f"6/{max(v_dur, 0.5):.4f}"
        cs_cmd = [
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
            str(safe_mp4),
            "-vf",
            f"fps={fps_expr},scale=360:-2,tile={tile_grid}",
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(safe_sheet),
        ]
        try:
            cs_res = subprocess.run(cs_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            if cs_res.returncode != 0 or not safe_sheet.is_file() or safe_sheet.stat().st_size == 0:
                errors.append(f"Contact sheet generation failed: {cs_res.stderr.strip()}")
            else:
                cs_str = str(safe_sheet)
        except Exception as exc:
            errors.append(f"Contact sheet generation error: {exc}")

    ok = len(errors) == 0
    return MediaQAReport(
        ok=ok,
        status="PASS" if ok else "FAIL",
        width=width,
        height=height,
        fps=round(fps, 3),
        video_codec=v_codec,
        pix_fmt=pix_fmt,
        audio_codec=a_codec,
        video_duration_sec=round(v_dur, 4),
        audio_duration_sec=round(a_dur, 4),
        av_drift_sec=round(av_drift, 4),
        faststart_moov=faststart,
        integrated_lufs=round(lufs, 2) if lufs is not None else None,
        true_peak_dbtp=round(tpk, 2) if tpk is not None else None,
        black_intervals=black_intervals,
        freeze_intervals=freeze_intervals,
        offending_scenes=offending_scenes,
        contact_sheet_path=cs_str,
        errors=errors,
        max_volume_db=round(max_vol_db, 2) if max_vol_db is not None else None,
    )
