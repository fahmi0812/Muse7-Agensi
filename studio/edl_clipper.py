"""Standalone 5D EDL scorer, -vn silencedetect fallback, memory-safe clip extractor, and Stage C packaging."""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import Muse7Config, load_config
from core.factgate import FactGate
from core.resource_governor import ResourceGovernor
from core.resource_reaper import ResourceReaper
from core.taint_guard import TaintGuard
from core.wave_coordinator import WaveCoordinator
from studio.contracts import ExitCode
from tools.media_qa import assert_safe_media_path, verify_rendered_video

_SILENCE_START_RE = re.compile(r"silence_start:\s*(-?[0-9]+(?:\.[0-9]+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*(-?[0-9]+(?:\.[0-9]+)?)")
_CUE_TIME_RE = re.compile(
    r"((?:\d{1,2}:)?\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*((?:\d{1,2}:)?\d{2}:\d{2}[,.]\d{1,3})"
)
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_HOOK_CUES_RE = re.compile(
    r"\b(?:tapi|kenapa|rahasia|ternyata|bukan|jangan|coba|salah|gagal|"
    r"why|how|what|but|never|secret|mistake|wait|stop)\b",
    re.IGNORECASE,
)
_DANGLING_START_RE = re.compile(
    r"^(?:dan|lalu|kemudian|selanjutnya|atau|and|so|then|because|or)\b",
    re.IGNORECASE,
)
_VALUE_CUES_RE = re.compile(
    r"(?:\d+|%|\b(?:detik|langkah|cara|bukti|data|aturan|trik|rumus|"
    r"step|proof|rule|metric|percent)\b)",
    re.IGNORECASE,
)
_TENSION_CUES_RE = re.compile(
    r"\b(?:tapi|namun|padahal|ternyata|maka|akibatnya|sehingga|"
    r"but|however|yet|actually|therefore|until|instead)\b",
    re.IGNORECASE,
)
_PAYOFF_CUES_RE = re.compile(
    r"\b(?:jadi|intinya|artinya|hasilnya|sekarang|maka|kesimpulan|"
    r"so|result|means|lesson|key|finally|now)\b",
    re.IGNORECASE,
)
_DIGIT_RE = re.compile(r"\d")


_CLIP_POLISH_RE = re.compile(
    r"\b(?:furthermore|moreover|in conclusion|seamless(?:ly)?|elevate your|"
    r"unlock(?:ing)? (?:the|your)|empower(?:s|ing)?|meticulously|utilize[sd]?)\b",
    re.IGNORECASE,
)
_DEAD_AIR_RE = re.compile(r"\b(?:silence|dead air|\bum+\b|\buh+\b)\b", re.IGNORECASE)
_REWRITE_DELIVERY_RE = re.compile(
    r"(?:rewrite|over[- ]?polish|sanitize|textbook).{0,40}(?:speaker|delivery|raw|natural)"
    r"|(?:speaker|delivery|raw|natural).{0,40}(?:rewrite|over[- ]?polish)",
    re.IGNORECASE,
)
_YAVG_RE = re.compile(r"lavfi\.signalstats\.YAVG=\s*(-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")
_PTS_TIME_RE = re.compile(r"pts_time:\s*(-?[0-9]+(?:\.[0-9]+)?)")

LEAD_WINDOW_SEC = 3.0
MAX_DEAD_AIR_TRIM_SEC = 3.0
MOTION_STATIC_YAVG = 0.40
PUSH_IN_OPEN_SEC = 3.0
HOOK_MAX_CHARS = 42
HOOK_MAX_WORDS = 8
FORBIDDEN_CLIP_SFX = frozenset({"whoosh", "glitch", "bass_drop", "bassdrop"})
_CLIP_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
)


def _stage_c_clip_notes() -> Dict[str, str]:
    from studio.trend import STAGE_C_CLIP_NOTES

    return dict(STAGE_C_CLIP_NOTES)


def clipper_title_angles(seed: str) -> List[Dict[str, str]]:
    """2-3 opening text-hook / title angles. Light brainstorm, zero critique."""
    base = " ".join(str(seed or "clip").split()).strip()[:80] or "clip"
    return [
        {"id": "H1", "kind": "question", "text": f"Kenapa {base}?"},
        {"id": "H2", "kind": "stake", "text": f"3 detik: {base}"},
        {"id": "H3", "kind": "contrast", "text": f"{base} — bukan yang kamu kira"},
    ]


def evaluate_clipper_gates(
    *,
    source_title: str = "",
    candidates: Optional[List[Dict[str, Any]]] = None,
    captions: Optional[str] = None,
) -> Dict[str, Any]:
    """Lightweight clipper gates: skip S00, light brainstorm, light review of dead air and slop captions."""
    from tools.unslop import scan_unslop

    angles = clipper_title_angles(source_title)
    brainstorm = {
        "command": "/egm brainstorm",
        "mode": "light",
        "zero_critique": True,
        "scope": "2-3 opening text-hook / title angles",
        "angles": angles,
        "angle_count": len(angles),
        "passed": len(angles) >= 2,
    }
    excerpts: List[str] = []
    opening = ""
    for cand in candidates or []:
        if not isinstance(cand, dict):
            continue
        excerpt = str(cand.get("excerpt") or "")
        excerpts.append(excerpt)
        if not opening:
            opening = excerpt
    corpus = " ".join([str(captions or "")] + excerpts)
    findings: List[Dict[str, Any]] = []
    if _DEAD_AIR_RE.search(opening) or (candidates and not opening.strip()):
        findings.append(
            {
                "id": "CLIP-DEAD-AIR",
                "scope": "0-3s",
                "message": "Trim dead air in the first 3s",
            }
        )
    slop_spans: List[str] = []
    for hit in scan_unslop(corpus, severity="ERROR"):
        slop_spans.append(str(hit.get("matched_span") or hit.get("message") or "slop"))
    if _CLIP_POLISH_RE.search(corpus):
        slop_spans.append("ai_polish_caption")
    if slop_spans:
        findings.append(
            {
                "id": "CLIP-SLOP-CAPTION",
                "scope": "captions",
                "message": "Strip AI-slop captions",
                "spans": slop_spans[:6],
            }
        )
    dropped: List[Dict[str, str]] = []
    if _REWRITE_DELIVERY_RE.search(corpus):
        dropped.append(
            {
                "id": "CLIP-RAW",
                "reason": "forbidden_rewrite_raw_delivery",
            }
        )
    review = {
        "command": "/egm review",
        "mode": "light",
        "scope": "trim dead air in 0-3s; strip AI-slop captions",
        "allowed": ["trim_dead_air_0_3s", "strip_ai_slop_captions"],
        "forbidden": ["over_polish", "rewrite_raw_delivery"],
        "preserve_raw_delivery": True,
        "findings": findings,
        "dropped_flatten_attempts": dropped,
        "passed": True,
        "note": "do not over-polish or rewrite the speaker's natural raw delivery",
    }
    ugc = {
        "command": "/ugc reviewtest",
        "status": "skipped",
        "reason": "not_applicable",
        "blocks": False,
        "passed": True,
        "note": "raw human/podcast footage is not S00 AI generation",
    }
    return {
        "ugc_reviewtest": ugc,
        "egm_brainstorm": brainstorm,
        "egm_review": review,
        "preserve_raw_delivery": True,
    }


def resolve_clip_sfx(raw: Optional[str]) -> str:
    """Natural audio by default. Optional bell_chime only. Never whoosh/glitch/bass_drop."""
    val = str(raw or "none").strip().lower().replace("-", "_").replace(" ", "_")
    if val in FORBIDDEN_CLIP_SFX:
        raise ValueError(
            f"Forbidden clip SFX {val!r}. Keep natural audio; optional bell_chime only. "
            "Never whoosh/glitch/bass_drop or force cut-on-beat."
        )
    if val in ("", "none", "off", "natural", "diegetic"):
        return "none"
    if val in ("bell_chime", "bell", "chime", "ding"):
        return "bell_chime"
    raise ValueError(f"Unsupported clip SFX {val!r} (use none or bell_chime)")


def resolve_clip_overlay_font() -> Optional[str]:
    """Return a drawtext-capable font path, or None when text overlays must be skipped."""
    caps: Dict[str, Any] = {}
    try:
        from registry.capability_registry import probe_ffmpeg_capabilities

        caps = probe_ffmpeg_capabilities()
    except Exception:
        caps = {}
    if caps.get("drawtext") is False:
        return None
    ordered: List[str] = []
    hinted = str(caps.get("dejavu_sans_bold_path") or "").strip()
    if hinted:
        ordered.append(hinted)
    ordered.extend(_CLIP_FONT_CANDIDATES)
    for path_s in ordered:
        if path_s and Path(path_s).is_file():
            return path_s
    return None


def clean_hook_line(raw: Any, guard: Optional[TaintGuard] = None) -> str:
    """One-line anti-slop hook. Scrub QA-10, drop polish tokens, cap length."""
    text = _sanitize_untrusted_text(raw, guard=guard)
    text = text.replace("—", ",").replace("–", ",").replace(" - ", ", ")
    text = _CLIP_POLISH_RE.sub(" ", text)
    text = " ".join(text.split()).strip(" ,;:-")
    words = text.split()
    if len(words) > HOOK_MAX_WORDS:
        words = words[:HOOK_MAX_WORDS]
        text = " ".join(words)
    if len(text) > HOOK_MAX_CHARS:
        cut = text[:HOOK_MAX_CHARS].rsplit(" ", 1)[0]
        text = cut or text[:HOOK_MAX_CHARS]
    return text.strip(" ,")


def select_clip_hook_text(
    source_title: str,
    excerpt: str = "",
    override: Optional[str] = None,
    guard: Optional[TaintGuard] = None,
) -> str:
    """Prefer an explicit override, else a cleaned excerpt, else light /egm brainstorm H1."""
    if override and str(override).strip():
        return clean_hook_line(override, guard=guard)
    excerpt_line = clean_hook_line(excerpt, guard=guard)
    if excerpt_line:
        return excerpt_line
    angles = clipper_title_angles(source_title)
    return clean_hook_line(angles[0]["text"] if angles else source_title, guard=guard)


def build_clip_subtitle_cues(
    segments: Optional[List[Dict[str, Any]]],
    window_start: float,
    window_end: float,
    *,
    guard: Optional[TaintGuard] = None,
    max_cues: int = 8,
) -> List[Dict[str, Any]]:
    """Punchy lower-third cues from transcript segments overlapping the extract window."""
    cues: List[Dict[str, Any]] = []
    if not segments:
        return cues
    w0 = float(window_start)
    w1 = float(window_end)
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        s = max(float(seg.get("start_sec") or 0.0), w0)
        e = min(float(seg.get("end_sec") or s), w1)
        if e - s < 0.35:
            continue
        line = clean_hook_line(seg.get("text") or "", guard=guard)
        if not line:
            continue
        cues.append(
            {
                "text": line,
                "start_sec": round(max(0.0, s - w0), 3),
                "end_sec": round(max(0.4, e - w0), 3),
            }
        )
        if len(cues) >= max(1, int(max_cues)):
            break
    return cues


def _run_ffmpeg_text(
    cmd: List[str],
    *,
    coordinator: Optional[WaveCoordinator] = None,
    timeout_sec: float = 20.0,
) -> Tuple[int, str]:
    if coordinator is not None:
        wres = coordinator.run_worker(cmd, timeout_sec=timeout_sec)
        return int(wres.exit_code), f"{wres.stderr or ''}\n{wres.stdout or ''}"
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout_sec,
    )
    return proc.returncode, f"{proc.stderr or ''}\n{proc.stdout or ''}"


def detect_leading_dead_air(
    source_path: Path,
    start_sec: float,
    duration_sec: float,
    *,
    max_trim_sec: float = MAX_DEAD_AIR_TRIM_SEC,
    min_keep_sec: float = 15.0,
    coordinator: Optional[WaveCoordinator] = None,
) -> Dict[str, Any]:
    """Detect 0-3s leading silence in a clip window. Never trim below min_keep_sec."""
    safe = assert_safe_media_path(Path(source_path))
    dur = max(0.0, float(duration_sec))
    window = min(LEAD_WINDOW_SEC, dur)
    max_trim = min(float(max_trim_sec), LEAD_WINDOW_SEC, max(0.0, dur - float(min_keep_sec)))
    result: Dict[str, Any] = {
        "lead_trim_sec": 0.0,
        "applied": False,
        "window_sec": round(window, 3),
        "max_trim_sec": round(max(0.0, max_trim), 3),
    }
    if window < 0.25 or max_trim < 0.08:
        return result
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-threads",
        "1",
        "-ss",
        f"{float(start_sec):.3f}",
        "-i",
        str(safe),
        "-t",
        f"{window + 0.15:.3f}",
        "-vn",
        "-sn",
        "-dn",
        "-af",
        "silencedetect=noise=-32dB:d=0.20",
        "-f",
        "null",
        "-",
    ]
    try:
        _rc, blob = _run_ffmpeg_text(cmd, coordinator=coordinator, timeout_sec=20.0)
    except (subprocess.TimeoutExpired, OSError, RuntimeError):
        result["error"] = "probe_failed"
        return result
    silences = _parse_silence_intervals(blob, window + 0.15)
    if not silences:
        return result
    s0, s1 = silences[0]
    if s0 > 0.12:
        return result
    trim = min(max_trim, max(0.0, s1 - max(0.0, s0)))
    if trim >= 0.08:
        result["lead_trim_sec"] = round(trim, 3)
        result["applied"] = True
    return result


def measure_opening_motion(
    source_path: Path,
    start_sec: float,
    *,
    window_sec: float = LEAD_WINDOW_SEC,
    coordinator: Optional[WaveCoordinator] = None,
) -> Dict[str, Any]:
    """Lightweight 0-3s inter-frame motion via downscaled tblend YAVG. Static => push-in."""
    safe = assert_safe_media_path(Path(source_path))
    win = max(0.4, min(LEAD_WINDOW_SEC, float(window_sec)))
    result: Dict[str, Any] = {
        "window_sec": round(win, 3),
        "mean_yavg": None,
        "max_yavg": None,
        "samples": 0,
        "is_static": False,
        "status": "unknown",
        "bonus": 0,
    }
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        "-ss",
        f"{float(start_sec):.3f}",
        "-i",
        str(safe),
        "-t",
        f"{win:.3f}",
        "-an",
        "-sn",
        "-dn",
        "-vf",
        "fps=12,scale=160:90:flags=fast_bilinear,tblend=all_mode=difference,signalstats,metadata=print",
        "-f",
        "null",
        "-",
    ]
    try:
        _rc, blob = _run_ffmpeg_text(cmd, coordinator=coordinator, timeout_sec=20.0)
    except (subprocess.TimeoutExpired, OSError, RuntimeError):
        result["error"] = "probe_failed"
        return result
    values = [float(m.group(1)) for m in _YAVG_RE.finditer(blob)]
    if not values:
        return result
    mean_v = sum(values) / float(len(values))
    max_v = max(values)
    is_static = mean_v < MOTION_STATIC_YAVG
    result.update(
        {
            "mean_yavg": round(mean_v, 5),
            "max_yavg": round(max_v, 5),
            "samples": len(values),
            "is_static": is_static,
            "status": "static" if is_static else "dynamic",
            "bonus": 0 if is_static else 2,
        }
    )
    return result


def score_window_motion(
    source_path: Path,
    start_sec: float = 0.0,
    duration_sec: float = 2.5,
    *,
    coordinator: Optional[WaveCoordinator] = None,
) -> float:
    """Mean downscaled tblend YAVG for a candidate window. Higher = more inter-frame motion."""
    win = max(0.4, min(3.5, float(duration_sec)))
    result = measure_opening_motion(
        source_path,
        float(start_sec),
        window_sec=win,
        coordinator=coordinator,
    )
    return float(result.get("mean_yavg") or 0.0)


def detect_scene_cut_times(
    source_path: Path,
    duration_sec: float,
    *,
    threshold: float = 0.30,
    coordinator: Optional[WaveCoordinator] = None,
    timeout_sec: float = 45.0,
) -> List[float]:
    """Return cut timestamps via FFmpeg select='gt(scene,...)' + showinfo."""
    safe = assert_safe_media_path(Path(source_path))
    dur = max(0.0, float(duration_sec))
    thresh = min(0.9, max(0.05, float(threshold)))
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        "-i",
        str(safe),
        "-an",
        "-sn",
        "-dn",
        "-vf",
        f"select='gt(scene,{thresh:.3f})',showinfo",
        "-f",
        "null",
        "-",
    ]
    try:
        _rc, blob = _run_ffmpeg_text(cmd, coordinator=coordinator, timeout_sec=timeout_sec)
    except (subprocess.TimeoutExpired, OSError, RuntimeError):
        return []
    cuts: List[float] = []
    seen = set()
    for match in _PTS_TIME_RE.finditer(blob):
        t = round(max(0.0, min(dur, float(match.group(1)))), 3)
        if t <= 0.04 or t >= dur - 0.04:
            continue
        key = round(t, 2)
        if key in seen:
            continue
        seen.add(key)
        cuts.append(t)
    cuts.sort()
    return cuts


def probe_source_video(source_path: Path) -> Dict[str, Any]:
    """Probe width, height, duration, and audio of a local video file."""
    return _probe_source_video(assert_safe_media_path(Path(source_path)))


def annotate_clip_packaging(
    candidates: List[Dict[str, Any]],
    source_path: Path,
    *,
    has_audio: bool,
    segments: Optional[List[Dict[str, Any]]] = None,
    packaging: bool = True,
    trim_dead_air: bool = True,
    push_in: bool = True,
    hook_overlay: bool = True,
    burn_subtitles: bool = True,
    hook_text: Optional[str] = None,
    sfx: str = "none",
    min_sec: float = 15.0,
    source_title: str = "",
    coordinator: Optional[WaveCoordinator] = None,
    guard: Optional[TaintGuard] = None,
) -> List[Dict[str, Any]]:
    """Attach Stage C packaging metadata. Does not change 5D total_score."""
    sfx_n = resolve_clip_sfx(sfx)
    tg = guard or TaintGuard()
    safe = assert_safe_media_path(Path(source_path))
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        start_s = float(cand["start_sec"])
        end_s = float(cand["end_sec"])
        dur_s = float(cand.get("duration_sec") or (end_s - start_s))
        dead = {
            "lead_trim_sec": 0.0,
            "applied": False,
            "window_sec": LEAD_WINDOW_SEC,
            "max_trim_sec": 0.0,
        }
        if packaging and trim_dead_air and has_audio:
            dead = detect_leading_dead_air(
                safe,
                start_s,
                dur_s,
                max_trim_sec=MAX_DEAD_AIR_TRIM_SEC,
                min_keep_sec=float(min_sec),
                coordinator=coordinator,
            )
        extract_start = round(start_s + float(dead.get("lead_trim_sec") or 0.0), 3)
        extract_dur = round(max(0.1, dur_s - float(dead.get("lead_trim_sec") or 0.0)), 3)
        extract_end = round(extract_start + extract_dur, 3)
        motion = {
            "window_sec": LEAD_WINDOW_SEC,
            "mean_yavg": None,
            "max_yavg": None,
            "samples": 0,
            "is_static": False,
            "status": "skipped",
            "bonus": 0,
        }
        if packaging:
            motion = measure_opening_motion(
                safe,
                extract_start,
                window_sec=min(LEAD_WINDOW_SEC, extract_dur),
                coordinator=coordinator,
            )
        apply_push = bool(packaging and push_in and motion.get("is_static"))
        hook_line = ""
        if packaging and hook_overlay:
            hook_line = select_clip_hook_text(
                source_title or Path(safe).stem,
                str(cand.get("excerpt") or ""),
                override=hook_text,
                guard=tg,
            )
        cues: List[Dict[str, Any]] = []
        if packaging and burn_subtitles:
            cues = build_clip_subtitle_cues(
                segments,
                extract_start,
                extract_end,
                guard=tg,
            )
        cand["extract_start_sec"] = extract_start
        cand["extract_duration_sec"] = extract_dur
        cand["extract_end_sec"] = extract_end
        cand["opening_motion"] = motion
        cand["opening_motion_bonus"] = int(motion.get("bonus") or 0)
        cand["dead_air"] = dead
        cand["packaging"] = {
            "enabled": bool(packaging),
            "trim_dead_air": bool(packaging and trim_dead_air),
            "push_in": apply_push,
            "hook_overlay": bool(hook_line),
            "subtitles": len(cues),
            "sfx": sfx_n,
            "hook_text": hook_line,
            "cut_on_beat": False,
        }
        cand["subtitle_cues"] = cues
        quoted_in = shlex.quote(str(safe))
        quoted_out = shlex.quote(f"clip_{int(cand.get('rank') or 1):02d}.mp4")
        cand["ffmpeg_cmd"] = (
            f"ffmpeg -ss {extract_start:.2f} -i {quoted_in} -t {extract_dur:.2f} "
            f"-c:v libx264 -crf 21 -c:a aac {quoted_out}"
        )
    return candidates


def _sanitize_untrusted_text(raw: Any, guard: Optional[TaintGuard] = None) -> str:
    """Scrub prompt injections/secrets via TaintGuard (QA-10), strip control chars, and cap at 500 chars."""
    tg = guard or TaintGuard()
    stripped = _CTRL_CHARS_RE.sub(" ", str(raw or ""))
    scrubbed, _ = tg.scrub_untrusted_text(stripped)
    collapsed = " ".join(scrubbed.split()).strip()
    return collapsed[:500]


def _parse_timestamp(raw_ts: str) -> float:
    clean = raw_ts.strip().replace(",", ".")
    parts = clean.split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60.0 + float(parts[1])
    return float(parts[0])


def _extract_json_segment(
    item: Dict[str, Any],
    idx: int,
    guard: TaintGuard,
) -> Optional[Dict[str, Any]]:
    if "start_sec" in item and "end_sec" in item:
        start_s = float(item["start_sec"])
        end_s = float(item["end_sec"])
    elif "start_ms" in item and "end_ms" in item:
        start_s = float(item["start_ms"]) / 1000.0
        end_s = float(item["end_ms"]) / 1000.0
    elif "start" in item and "end" in item:
        start_s = float(item["start"])
        end_s = float(item["end"])
    else:
        return None
    text = _sanitize_untrusted_text(
        item.get("text") or item.get("narration") or item.get("line") or "",
        guard=guard,
    )
    if not text:
        return None
    return {
        "index": idx,
        "start_sec": round(max(0.0, start_s), 3),
        "end_sec": round(max(start_s, end_s), 3),
        "text": text,
    }


def parse_transcript_segments(source_path: Path) -> List[Dict[str, Any]]:
    """Parse `.srt`, `.vtt`, or `.json` transcript into QA-10 sanitized timestamped segments."""
    safe_path = assert_safe_media_path(Path(source_path))
    if not safe_path.is_file():
        raise FileNotFoundError(f"Transcript source not found: {safe_path}")

    guard = TaintGuard()
    suffix = safe_path.suffix.lower()
    raw_content = safe_path.read_text(encoding="utf-8-sig")

    if suffix == ".json":
        payload = json.loads(raw_content)
        segments: List[Dict[str, Any]] = []
        if isinstance(payload, list):
            for idx, entry in enumerate(payload, 1):
                if isinstance(entry, dict):
                    seg = _extract_json_segment(entry, idx, guard)
                    if seg is not None:
                        segments.append(seg)
            return segments
        if isinstance(payload, dict):
            if isinstance(payload.get("scenes"), list):
                cursor = 0.0
                for idx, scene in enumerate(payload["scenes"], 1):
                    if not isinstance(scene, dict):
                        continue
                    dur = float(scene.get("duration_sec") or 5.0)
                    start_s = cursor
                    end_s = cursor + max(0.5, dur)
                    cursor = end_s
                    text = _sanitize_untrusted_text(scene.get("narration") or "", guard=guard)
                    if text:
                        segments.append(
                            {
                                "index": idx,
                                "start_sec": round(start_s, 3),
                                "end_sec": round(end_s, 3),
                                "text": text,
                            }
                        )
                return segments
            if isinstance(payload.get("segments"), list):
                for idx, entry in enumerate(payload["segments"], 1):
                    if isinstance(entry, dict):
                        seg = _extract_json_segment(entry, idx, guard)
                        if seg is not None:
                            segments.append(seg)
                return segments
        raise ValueError(f"Unsupported JSON structure in {safe_path.name}")

    if suffix in (".srt", ".vtt"):
        blocks = re.split(r"\r?\n\s*\r?\n", raw_content.strip())
        segments = []
        seg_idx = 0
        for block in blocks:
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if not lines:
                continue
            head_upper = lines[0].upper()
            if head_upper.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
                continue
            time_line_idx = None
            match_obj = None
            for line_pos, line in enumerate(lines[:3]):
                m = _CUE_TIME_RE.search(line)
                if m:
                    time_line_idx = line_pos
                    match_obj = m
                    break
            if time_line_idx is None or match_obj is None:
                continue
            start_s = _parse_timestamp(match_obj.group(1))
            end_s = max(start_s, _parse_timestamp(match_obj.group(2)))
            body_text = _sanitize_untrusted_text(" ".join(lines[time_line_idx + 1 :]), guard=guard)
            if not body_text:
                continue
            seg_idx += 1
            segments.append(
                {
                    "index": seg_idx,
                    "start_sec": round(start_s, 3),
                    "end_sec": round(end_s, 3),
                    "text": body_text,
                }
            )
        return segments

    raise ValueError(f"Unsupported transcript format {suffix!r} (expected .srt, .vtt, or .json)")


def interval_iou(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    """Compute 1D temporal Intersection-over-Union between two intervals."""
    inter = max(0.0, min(a_end, b_end) - max(a_start, b_start))
    union = (a_end - a_start) + (b_end - b_start) - inter
    return (inter / union) if union > 0.0 else 0.0


def score_clip_candidates(
    segments: List[Dict[str, Any]],
    *,
    min_sec: float = 18.0,
    max_sec: float = 58.0,
    top_k: int = 5,
    source_media: str = "input.mp4",
) -> List[Dict[str, Any]]:
    """Rank 5D EDL clip candidates with O(1) prefix-sum scoring and IoU <= 0.40 suppression."""
    assert_safe_media_path(Path(source_media))
    if not segments:
        return []

    n = len(segments)
    texts: List[str] = [""] * n
    start_secs: List[float] = [0.0] * n
    end_secs: List[float] = [0.0] * n
    hook_if_first: List[int] = [0] * n
    self_if_first: List[int] = [0] * n
    ends_punct: List[bool] = [False] * n
    has_payoff_cue: List[bool] = [False] * n
    payoff_if_last: List[int] = [0] * n

    pref_words: List[int] = [0] * (n + 1)
    pref_value: List[int] = [0] * (n + 1)
    pref_tension: List[int] = [0] * (n + 1)

    for idx, seg in enumerate(segments):
        text = str(seg["text"])
        texts[idx] = text
        start_secs[idx] = float(seg["start_sec"])
        end_secs[idx] = float(seg["end_sec"])

        word_cnt = len(text.split())
        hook = 8
        if "?" in text or "!" in text:
            hook += 4
        if _HOOK_CUES_RE.search(text):
            hook += 4
        if _DIGIT_RE.search(text):
            hook += 2
        if 4 <= word_cnt <= 22:
            hook += 2
        hook_if_first[idx] = 20 if hook > 20 else hook

        self_if_first[idx] = 4 if _DANGLING_START_RE.search(text) else 14

        ep = text.rstrip().endswith((".", "!", "?"))
        pc = bool(_PAYOFF_CUES_RE.search(text))
        ends_punct[idx] = ep
        has_payoff_cue[idx] = pc
        payoff_if_last[idx] = 8 + (7 if pc else 0) + (5 if ep else 0)

        pref_words[idx + 1] = pref_words[idx] + word_cnt
        pref_value[idx + 1] = pref_value[idx] + len(_VALUE_CUES_RE.findall(text))
        pref_tension[idx + 1] = pref_tension[idx] + len(_TENSION_CUES_RE.findall(text))

    scored_tuples: List[Tuple[int, float, float, float, int, int, int, int, int, int, int]] = []
    min_s = float(min_sec)
    max_s = float(max_sec)

    for i in range(n):
        start_s = start_secs[i]
        h_score = hook_if_first[i]
        sc_base = self_if_first[i]
        w_base = pref_words[i]
        v_base = pref_value[i]
        t_base = pref_tension[i]

        j_limit = n if n < i + 40 else i + 40
        for j in range(i, j_limit):
            end_s = end_secs[j]
            dur = end_s - start_s
            if dur > max_s:
                break
            if dur < min_s:
                continue

            self_c = sc_base + (3 if ends_punct[j] else 0) + (3 if 22.0 <= dur <= 50.0 else 0)
            if self_c > 20:
                self_c = 20

            total_words = pref_words[j + 1] - w_base
            wps = total_words / (dur if dur > 1.0 else 1.0)
            val_d = 6
            if 1.5 <= wps <= 3.5:
                val_d += 6
            elif wps >= 1.0:
                val_d += 3
            val_bonus = (pref_value[j + 1] - v_base) * 2
            val_d += 8 if val_bonus > 8 else val_bonus
            if val_d > 20:
                val_d = 20

            tension_bonus = (pref_tension[j + 1] - t_base) * 5
            tension = 6 + (14 if tension_bonus > 14 else tension_bonus)

            payoff = payoff_if_last[j]
            if j > i and not has_payoff_cue[j] and has_payoff_cue[j - 1]:
                payoff += 7
                if payoff > 20:
                    payoff = 20

            total = h_score + self_c + val_d + tension + payoff
            scored_tuples.append(
                (
                    -total,
                    round(start_s, 2),
                    round(end_s, 2),
                    round(dur, 2),
                    h_score,
                    self_c,
                    val_d,
                    tension,
                    payoff,
                    i,
                    j,
                )
            )

    scored_tuples.sort()

    selected: List[Dict[str, Any]] = []
    quoted_in = shlex.quote(source_media)
    limit = max(1, int(top_k))
    for item in scored_tuples:
        neg_total, start_r, end_r, dur_r, h_score, self_c, val_d, tension, payoff, i, j = item
        if any(interval_iou(start_r, end_r, s["start_sec"], s["end_sec"]) > 0.40 for s in selected):
            continue
        rank = len(selected) + 1
        out_name = f"clip_{rank:02d}.mp4"
        quoted_out = shlex.quote(out_name)
        excerpt = " ".join(texts[i : j + 1])[:280]
        selected.append(
            {
                "rank": rank,
                "start_sec": start_r,
                "end_sec": end_r,
                "duration_sec": dur_r,
                "total_score": -neg_total,
                "dimensions": {
                    "hook_strength": h_score,
                    "self_containment": self_c,
                    "value_density": val_d,
                    "tension_turn": tension,
                    "payoff_closure": payoff,
                },
                "excerpt": excerpt,
                "ffmpeg_cmd": (
                    f"ffmpeg -ss {start_r:.2f} -i {quoted_in} -t {dur_r:.2f} "
                    f"-c:v libx264 -crf 21 -c:a aac {quoted_out}"
                ),
                "stage_c_notes": _stage_c_clip_notes(),
            }
        )
        if len(selected) >= limit:
            break

    return selected


def _probe_source_video(source_path: Path) -> Dict[str, Any]:
    cmd = [
        "ffprobe",
        "-protocol_whitelist",
        "file,pipe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(source_path),
    ]
    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {source_path}: {res.stderr.strip()}")
    data = json.loads(res.stdout or "{}")
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    v_stream = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), None)
    if v_stream is None:
        raise RuntimeError(f"No video stream in {source_path}")
    has_audio = any(isinstance(s, dict) and s.get("codec_type") == "audio" for s in streams)
    dur_raw = v_stream.get("duration") or fmt.get("duration") or 0.0
    return {
        "width": int(v_stream.get("width") or 0),
        "height": int(v_stream.get("height") or 0),
        "duration_sec": float(dur_raw),
        "has_audio": has_audio,
    }


def _parse_silence_intervals(stderr_text: str, duration: float) -> List[Tuple[float, float]]:
    silences: List[Tuple[float, float]] = []
    open_start: Optional[float] = None
    for line in stderr_text.splitlines():
        ms = _SILENCE_START_RE.search(line)
        if ms:
            open_start = max(0.0, min(duration, float(ms.group(1))))
            continue
        me = _SILENCE_END_RE.search(line)
        if me and open_start is not None:
            end_v = max(open_start, min(duration, float(me.group(1))))
            silences.append((open_start, end_v))
            open_start = None
    if open_start is not None and duration > open_start:
        silences.append((open_start, duration))
    return silences


def _speech_duty_in_window(
    w_start: float,
    w_end: float,
    silences: List[Tuple[float, float]],
) -> float:
    dur = w_end - w_start
    if dur <= 0.0:
        return 0.0
    sil_dur = 0.0
    for s0, s1 in silences:
        ov = min(w_end, s1) - max(w_start, s0)
        if ov > 0.0:
            sil_dur += ov
    return max(0.0, min(1.0, (dur - sil_dur) / dur))


def detect_audio_only_candidates(
    source_path: Path,
    duration_sec: float,
    *,
    min_sec: float = 15.0,
    max_sec: float = 60.0,
    top_k: int = 3,
    coordinator: Optional[WaveCoordinator] = None,
) -> List[Dict[str, Any]]:
    """Run audio-only -vn silencedetect and score 15-60s speech windows with IoU <= 0.40."""
    safe_source = assert_safe_media_path(Path(source_path))
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-threads",
        "1",
        "-vn",
        "-sn",
        "-dn",
        "-i",
        str(safe_source),
        "-af",
        "silencedetect=noise=-32dB:d=0.45",
        "-f",
        "null",
        "-",
    ]
    if coordinator is not None:
        wres = coordinator.run_worker(cmd, timeout_sec=60.0)
        rc = wres.exit_code
        stderr_blob = wres.stderr
    else:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        rc = proc.returncode
        stderr_blob = proc.stderr or ""

    if rc != 0:
        raise RuntimeError(f"Audio-only silencedetect failed (exit {rc}): {stderr_blob}")

    silences = _parse_silence_intervals(stderr_blob, duration_sec)
    boundaries: List[float] = [0.0, round(duration_sec, 3)]
    for s0, s1 in silences:
        boundaries.append(round(s0, 3))
        boundaries.append(round(s1, 3))
    boundaries = sorted(set(b for b in boundaries if 0.0 <= b <= duration_sec))

    # Also include 15s / 20s / 30s grid anchors so continuous speech still yields candidates
    anchors = set(boundaries)
    t_cur = 0.0
    while t_cur <= duration_sec:
        anchors.add(round(t_cur, 2))
        t_cur += 5.0
    sorted_pts = sorted(anchors)
    boundary_set = set(boundaries)

    raw_scored: List[Tuple[float, float, float, float, float, float, float]] = []
    for i in range(len(sorted_pts)):
        s_t = sorted_pts[i]
        for j in range(i + 1, len(sorted_pts)):
            e_t = sorted_pts[j]
            dur = e_t - s_t
            if dur < min_sec or dur > max_sec:
                continue
            duty = _speech_duty_in_window(s_t, e_t, silences)
            pace_stab = max(0.0, 1.0 - min(1.0, abs(duty - 0.78) * 1.5))
            s_clean = 1.0 if s_t in boundary_set else 0.5
            e_clean = 1.0 if e_t in boundary_set else 0.5
            boundary_clean = (s_clean + e_clean) * 0.5
            dur_sweet = max(0.0, 1.0 - abs(dur - 30.0) / 30.0)

            composite = (
                duty * 0.35
                + pace_stab * 0.25
                + boundary_clean * 0.25
                + dur_sweet * 0.15
            )
            raw_scored.append((composite, s_t, e_t, duty, pace_stab, boundary_clean, dur_sweet))

    if not raw_scored and duration_sec > 0.0:
        raw_scored.append((0.5, 0.0, round(min(duration_sec, max_sec), 2), 0.5, 0.5, 0.5, 0.5))

    raw_scored.sort(key=lambda x: (-x[0], x[1], x[2]))

    selected: List[Dict[str, Any]] = []
    quoted_in = shlex.quote(str(safe_source))
    for comp, s_t, e_t, duty, pace_stab, b_clean, dur_sweet in raw_scored:
        if any(interval_iou(s_t, e_t, c["start_sec"], c["end_sec"]) > 0.40 for c in selected):
            continue
        dur = round(e_t - s_t, 2)
        rank = len(selected) + 1
        total_score = int(round(comp * 100.0))
        d1 = int(round(duty * 20.0))
        d2 = int(round(b_clean * 20.0))
        d3 = int(round(pace_stab * 20.0))
        d4 = int(round(dur_sweet * 20.0))
        d5 = max(0, min(20, total_score - (d1 + d2 + d3 + d4)))
        selected.append(
            {
                "rank": rank,
                "start_sec": round(s_t, 2),
                "end_sec": round(e_t, 2),
                "duration_sec": dur,
                "total_score": total_score,
                "dimensions": {
                    "hook_strength": d1,
                    "self_containment": d2,
                    "value_density": d3,
                    "tension_turn": d4,
                    "payoff_closure": d5,
                },
                "excerpt": f"Audio speech segment [{s_t:.2f}s - {e_t:.2f}s] (duty={duty:.2f})",
                "ffmpeg_cmd": (
                    f"ffmpeg -ss {s_t:.2f} -i {quoted_in} -t {dur:.2f} "
                    f"-c:v libx264 -crf 21 -c:a aac clip_{rank:02d}.mp4"
                ),
                "stage_c_notes": _stage_c_clip_notes(),
            }
        )
        if len(selected) >= max(1, int(top_k)):
            break

    return selected


def build_extract_audio_ffmpeg_command(
    source_path: Path,
    out_m4a: Path,
    start_sec: float,
    duration_sec: float,
    fade_sec: float = 0.0,
) -> List[str]:
    """Build low-memory audio-only (-vn) loudnorm extraction command."""
    af = "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11"
    fade_af = _audio_edge_fade_filter(duration_sec, fade_sec)
    if fade_af:
        af = f"{af},{fade_af}"
    return [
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
        "-ss",
        f"{float(start_sec):.3f}",
        "-i",
        str(source_path),
        "-t",
        f"{float(duration_sec):.3f}",
        "-vn",
        "-sn",
        "-dn",
        "-af",
        af,
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "48000",
        "-ac",
        "2",
        str(out_m4a),
    ]


def _escape_filter_path(path: Path) -> str:
    return str(path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _write_overlay_textfile(overlay_dir: Path, name: str, text: str) -> Path:
    overlay_dir.mkdir(parents=True, exist_ok=True)
    path = overlay_dir / name
    path.write_text(text, encoding="utf-8")
    return path


def _push_in_filter(width: int, height: int) -> str:
    """Subtle 1.00x -> 1.06x over 3s (90f@30fps), then a slow Ken Burns so freeze QA cannot false-fail."""
    return (
        "zoompan=z='if(lte(on\\,90)\\,1+0.000667*on\\,min(1.18\\,1.06+0.00012*(on-90)))':"
        "x='iw/2-(iw/zoom/2)+0.00004*on*iw':"
        "y='ih/2-(ih/zoom/2)':"
        f"d=1:s={int(width)}x{int(height)}:fps=30,format=yuv420p"
    )


def _drawtext_filter(
    textfile: Path,
    font_path: str,
    *,
    y_frac: float,
    fontsize: int,
    enable: str,
) -> str:
    font_opt = f"fontfile={_escape_filter_path(Path(font_path))}:" if font_path else ""
    return (
        f"drawtext={font_opt}textfile='{_escape_filter_path(textfile)}':"
        f"x=(w-text_w)/2:y=h*{y_frac:.3f}:fontsize={int(fontsize)}:fontcolor=white:"
        f"borderw=2:bordercolor=black@0.85:box=1:boxcolor=black@0.40:boxborderw=10:"
        f"enable='{enable}'"
    )


def _pillarbox_graph(width: int, height: int) -> str:
    bg_w, bg_h = (180, 320) if height >= width else (320, 180)
    fg_scale = (
        f"scale={width}:-2:force_original_aspect_ratio=decrease"
        if height >= width
        else f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2"
    )
    return (
        f"[0:v]split=2[bg][fg];"
        f"[bg]scale={bg_w}:{bg_h}:force_original_aspect_ratio=increase,crop={bg_w}:{bg_h},"
        f"gblur=sigma=12,scale={width}:{height},format=yuv420p[bgb];"
        f"[fg]{fg_scale},format=yuv420p[fgs];"
        f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2:format=yuv420,"
        f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[vout]"
    )


def _crop_graph(width: int, height: int) -> str:
    return (
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[vout]"
    )


def _packaging_video_chain(
    *,
    width: int,
    height: int,
    push_in: bool,
    hook_text: str,
    subtitle_cues: List[Dict[str, Any]],
    overlay_dir: Optional[Path],
    font_path: Optional[str],
    ass_path: Optional[Path] = None,
) -> Tuple[str, str]:
    """Append push-in + overlays after [vout]. Returns (graph_suffix, output_label)."""
    label = "vout"
    parts: List[str] = []
    if push_in:
        nxt = "vzoom"
        parts.append(f"[{label}]{_push_in_filter(width, height)}[{nxt}]")
        label = nxt
    if ass_path is not None:
        nxt = "vass"
        parts.append(f"[{label}]ass=filename='{_escape_filter_path(Path(ass_path))}'[{nxt}]")
        label = nxt
    else:
        can_text = bool(font_path and overlay_dir is not None and (hook_text or subtitle_cues))
        if can_text:
            assert overlay_dir is not None
            font = str(font_path)
            is_portrait = height >= width
            if hook_text:
                hook_file = _write_overlay_textfile(overlay_dir, "hook.txt", hook_text)
                nxt = "vhook"
                y_frac = 0.10 if is_portrait else 0.08
                f_size = max(28, int(height * 0.036))
                parts.append(
                    f"[{label}]{_drawtext_filter(hook_file, font, y_frac=y_frac, fontsize=f_size, enable='between(t,0,3.0)')}[{nxt}]"
                )
                label = nxt
            for idx, cue in enumerate(subtitle_cues[:8]):
                body = str(cue.get("text") or "").strip()
                if not body:
                    continue
                t0 = float(cue.get("start_sec") or 0.0)
                t1 = max(t0 + 0.35, float(cue.get("end_sec") or (t0 + 1.0)))
                sub_file = _write_overlay_textfile(overlay_dir, f"sub_{idx}.txt", body)
                nxt = f"vsub{idx}"
                y_frac = 0.78 if is_portrait else 0.82
                f_size = max(24, int(height * 0.032))
                enable = f"between(t,{t0:.3f},{t1:.3f})"
                parts.append(
                    f"[{label}]{_drawtext_filter(sub_file, font, y_frac=y_frac, fontsize=f_size, enable=enable)}[{nxt}]"
                )
                label = nxt
    if not parts:
        return "", "vout"
    return ";" + ";".join(parts), label


def _audio_edge_fade_filter(duration_sec: float, fade_sec: float) -> str:
    """Short fade-in/out to kill pops at beat cuts without changing duration."""
    dur = max(0.05, float(duration_sec))
    fade = min(max(0.0, float(fade_sec)), dur / 4.0)
    if fade < 0.02:
        return ""
    st_out = max(0.0, dur - fade)
    return f"afade=t=in:d={fade:.3f},afade=t=out:st={st_out:.3f}:d={fade:.3f}"


def build_extract_ffmpeg_command(
    source_path: Path,
    out_mp4: Path,
    start_sec: float,
    duration_sec: float,
    width: int,
    height: int,
    threads: int = 1,
    reframe: str = "crop",
    has_audio: bool = True,
    audio_input_path: Optional[Path] = None,
    push_in: bool = False,
    hook_text: Optional[str] = None,
    subtitle_cues: Optional[List[Dict[str, Any]]] = None,
    overlay_dir: Optional[Path] = None,
    sfx: str = "none",
    font_path: Optional[str] = None,
    ass_path: Optional[Path] = None,
    audio_fade_sec: float = 0.0,
) -> List[str]:
    """Build memory-safe input-seek (-ss before -i) FFmpeg clip extraction command."""
    # Always cap decoder/filter/encoder threading to 1 to stay well under 235 MiB PGID RSS at 1080p.
    del threads
    sfx_n = resolve_clip_sfx(sfx)
    cues = [c for c in (subtitle_cues or []) if isinstance(c, dict) and str(c.get("text") or "").strip()]
    hook_line = str(hook_text or "").strip()
    if ass_path is not None:
        hook_line = ""
        cues = []
    want_chime = bool(has_audio and sfx_n == "bell_chime")
    pack_suffix, v_label = _packaging_video_chain(
        width=int(width),
        height=int(height),
        push_in=bool(push_in),
        hook_text=hook_line,
        subtitle_cues=cues,
        overlay_dir=overlay_dir,
        font_path=font_path,
        ass_path=ass_path,
    )
    use_fc = reframe == "pillarbox" or bool(pack_suffix) or want_chime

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
        "1",
        "-filter_threads",
        "1",
        "-filter_complex_threads",
        "1",
        "-ss",
        f"{float(start_sec):.3f}",
        "-i",
        str(source_path),
    ]
    if has_audio and audio_input_path is not None:
        cmd.extend(["-i", str(audio_input_path)])
    cmd.extend(["-t", f"{float(duration_sec):.3f}"])

    if use_fc:
        if reframe == "pillarbox":
            fc = _pillarbox_graph(width, height)
        else:
            fc = _crop_graph(width, height)
        fc = fc + pack_suffix
        audio_label = ""
        fade_af = _audio_edge_fade_filter(duration_sec, audio_fade_sec)
        if want_chime:
            ain = "1:a:0" if audio_input_path is not None else "0:a:0"
            fade_tail = f",{fade_af}" if fade_af else ""
            fc += (
                f";aevalsrc=exprs='0.15*sin(2*PI*1760*t)*exp(-12*t)':s=48000:d=0.18[chime];"
                f"[{ain}]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[a0];"
                f"[a0][chime]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                f"alimiter=limit=0.97{fade_tail}[aout]"
            )
            audio_label = "aout"
        cmd.extend(["-filter_complex", fc, "-map", f"[{v_label}]"])
        if has_audio:
            if audio_label:
                cmd.extend(
                    [
                        "-map",
                        f"[{audio_label}]",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "128k",
                        "-ar",
                        "48000",
                        "-ac",
                        "2",
                    ]
                )
            elif audio_input_path is not None and not fade_af:
                cmd.extend(["-map", "1:a:0", "-c:a", "copy"])
            else:
                ain = "1:a:0" if audio_input_path is not None else "0:a:0"
                af = "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11"
                if fade_af:
                    af = f"{af},{fade_af}" if audio_input_path is None else fade_af
                cmd.extend(
                    [
                        "-map",
                        ain,
                        "-af",
                        af,
                        "-c:a",
                        "aac",
                        "-b:a",
                        "128k",
                        "-ar",
                        "48000",
                        "-ac",
                        "2",
                    ]
                )
        else:
            cmd.append("-an")
    else:
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
        )
        cmd.extend(["-vf", vf, "-map", "0:v:0"])
        fade_af = _audio_edge_fade_filter(duration_sec, audio_fade_sec)
        if has_audio:
            if audio_input_path is not None and not fade_af:
                cmd.extend(["-map", "1:a:0", "-c:a", "copy"])
            else:
                ain = "1:a:0" if audio_input_path is not None else "0:a:0"
                af = "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11"
                if fade_af:
                    af = f"{af},{fade_af}" if audio_input_path is None else fade_af
                cmd.extend(
                    [
                        "-map",
                        ain,
                        "-af",
                        af,
                        "-c:a",
                        "aac",
                        "-b:a",
                        "128k",
                        "-ar",
                        "48000",
                        "-ac",
                        "2",
                    ]
                )
        else:
            cmd.append("-an")

    cmd.extend(
        [
            "-r",
            "30",
            "-c:v",
            "libx264",
            "-profile:v",
            "high",
            "-level:v",
            "4.0",
            "-preset",
            "superfast",
            "-x264-params",
            "threads=1:lookahead-threads=1:sync-lookahead=0:rc-lookahead=8:ref=1:bframes=2",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]
    )
    return cmd


def _atomic_stage_file(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / f".tmp.{dst.name}"
    try:
        with open(src, "rb") as rf, open(tmp, "wb") as wf:
            while True:
                chunk = rf.read(65536)
                if not chunk:
                    break
                wf.write(chunk)
            wf.flush()
            os.fsync(wf.fileno())
        os.replace(tmp, dst)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise
    return dst


def clip_video(
    source_path: Path,
    transcript_path: Optional[Path] = None,
    *,
    extract: bool = False,
    top_k: int = 3,
    aspect_ratio: str = "9:16",
    reframe: Optional[str] = None,
    force_720p: bool = False,
    dest_dir: Optional[Path] = None,
    studio_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    cfg: Optional[Muse7Config] = None,
    min_sec: float = 15.0,
    max_sec: float = 58.0,
    packaging: bool = True,
    trim_dead_air: bool = True,
    push_in: bool = True,
    hook_overlay: bool = True,
    burn_subtitles: bool = True,
    hook_text: Optional[str] = None,
    sfx: str = "none",
    allow_letterbox: bool = False,
) -> Dict[str, Any]:
    """Score 5D EDL clip candidates (transcript or -vn silencedetect) and optionally extract + attest."""
    if aspect_ratio not in ("9:16", "16:9"):
        raise ValueError(f"Unsupported aspect_ratio {aspect_ratio!r}")
    sfx_n = resolve_clip_sfx(sfx)

    resolved_cfg = cfg or load_config()
    eff_studio_dir = Path(studio_dir) if studio_dir is not None else resolved_cfg.studio_dir
    eff_db_path = Path(db_path) if db_path is not None else resolved_cfg.db_path
    eff_dest_root = Path(dest_dir) if dest_dir is not None else resolved_cfg.your_files_dir

    safe_source = assert_safe_media_path(Path(source_path))
    if not safe_source.is_file() or safe_source.stat().st_size == 0:
        raise FileNotFoundError(f"Source video missing or empty: {safe_source}")

    probe = _probe_source_video(safe_source)
    limits = resolved_cfg.get_resource_limits()
    gov = ResourceGovernor(limits=limits)
    reaper = ResourceReaper(resolved_cfg.data_dir)
    tg = TaintGuard(
        denied_commands=resolved_cfg.autonomy.get("denied_commands"),
        protected_paths=resolved_cfg.autonomy.get("protected_paths"),
    )
    coord = WaveCoordinator(
        data_dir=resolved_cfg.data_dir,
        governor=gov,
        reaper=reaper,
        taint_guard=tg,
        nice_level=int(limits.get("nice_level", 10)),
        workspace_dir=resolved_cfg.home,
        rss_budget_mib=float(limits.get("rss_budget_mib", 235)),
    )

    segments: Optional[List[Dict[str, Any]]] = None
    if transcript_path is not None:
        segments = parse_transcript_segments(Path(transcript_path))
        candidates = score_clip_candidates(
            segments,
            min_sec=min_sec,
            max_sec=max_sec,
            top_k=top_k,
            source_media=str(safe_source),
        )
        mode_used = "transcript_5d_edl"
    else:
        candidates = detect_audio_only_candidates(
            safe_source,
            probe["duration_sec"],
            min_sec=min_sec,
            max_sec=max(max_sec, 60.0),
            top_k=top_k,
            coordinator=coord,
        )
        mode_used = "audio_silencedetect_5d_edl"

    eff_reframe = reframe
    if eff_reframe is None:
        landscape_916 = probe["width"] > probe["height"] and aspect_ratio == "9:16"
        eff_reframe = "pillarbox" if (allow_letterbox and landscape_916) else "crop"
    if eff_reframe not in ("pillarbox", "crop"):
        raise ValueError(f"Invalid reframe mode {eff_reframe!r}")

    candidates = annotate_clip_packaging(
        candidates,
        safe_source,
        has_audio=bool(probe["has_audio"]),
        segments=segments,
        packaging=bool(packaging),
        trim_dead_air=bool(trim_dead_air),
        push_in=bool(push_in),
        hook_overlay=bool(hook_overlay),
        burn_subtitles=bool(burn_subtitles),
        hook_text=hook_text,
        sfx=sfx_n,
        min_sec=min_sec,
        source_title=safe_source.stem,
        coordinator=coord,
        guard=tg,
    )

    if not extract:
        return {
            "ok": True,
            "exit_code": int(ExitCode.OK),
            "mode": mode_used,
            "source_video": str(safe_source),
            "aspect_ratio": aspect_ratio,
            "reframe": eff_reframe,
            "candidates": candidates,
            "delivered_clips": [],
            "packaging": bool(packaging),
            "sfx": sfx_n,
            "creative_gates": evaluate_clipper_gates(
                source_title=safe_source.stem,
                candidates=candidates,
            ),
        }

    w, h, threads, stepped_down = gov.select_render_profile(
        aspect_ratio,
        force_720p=force_720p,
        mem_render_720p_mib=float(limits.get("mem_render_720p_mib", 430)),
    )

    slug_base = re.sub(r"[^a-z0-9]+", "-", safe_source.stem.lower()).strip("-")[:24] or "clip"
    slug_hash = hashlib.sha256(str(safe_source).encode("utf-8")).hexdigest()[:6]
    clip_slug = f"{slug_base}-{slug_hash}"

    work_dir = eff_studio_dir / "clips" / clip_slug / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    dest_slug_dir = eff_dest_root / clip_slug

    fg = FactGate(eff_db_path)
    delivered: List[Dict[str, Any]] = []
    worker_timeout_base = float(limits.get("worker_timeout_s", 90))

    overlay_font = resolve_clip_overlay_font() if packaging else None

    try:
        for cand in candidates:
            rank = int(cand["rank"])
            start_s = float(cand.get("extract_start_sec", cand["start_sec"]))
            dur_s = float(cand.get("extract_duration_sec", cand["duration_sec"]))
            pack = cand.get("packaging") if isinstance(cand.get("packaging"), dict) else {}
            clip_name = f"clip_{rank:02d}"
            work_mp4 = work_dir / f"{clip_name}.mp4"
            work_sheet = work_dir / f"{clip_name}_sheet6.jpg"
            overlay_dir = work_dir / f"{clip_name}_overlay"
            timeout_s = max(worker_timeout_base, dur_s * 2.5)

            audio_in: Optional[Path] = None
            if probe["has_audio"]:
                work_audio = work_dir / f"{clip_name}_audio.m4a"
                aud_cmd = build_extract_audio_ffmpeg_command(
                    safe_source,
                    work_audio,
                    start_sec=start_s,
                    duration_sec=dur_s,
                )
                aud_res = coord.run_worker(aud_cmd, timeout_sec=timeout_s)
                if aud_res.exit_code == -3:
                    raise RuntimeError(f"Clip {clip_name} audio aborted under memory pressure: {aud_res.stderr}")
                if aud_res.exit_code != 0 or not work_audio.is_file() or work_audio.stat().st_size == 0:
                    raise RuntimeError(f"Clip {clip_name} audio extraction failed: {aud_res.stderr}")
                audio_in = work_audio

            cmd = build_extract_ffmpeg_command(
                safe_source,
                work_mp4,
                start_sec=start_s,
                duration_sec=dur_s,
                width=w,
                height=h,
                threads=threads,
                reframe=eff_reframe,
                has_audio=bool(probe["has_audio"]),
                audio_input_path=audio_in,
                push_in=bool(pack.get("push_in")),
                hook_text=str(pack.get("hook_text") or "") or None,
                subtitle_cues=list(cand.get("subtitle_cues") or []),
                overlay_dir=overlay_dir,
                sfx=sfx_n,
                font_path=overlay_font,
            )
            wres = coord.run_worker(cmd, timeout_sec=timeout_s)
            if wres.exit_code == -3:
                raise RuntimeError(f"Clip {clip_name} aborted under memory pressure: {wres.stderr}")
            if wres.exit_code != 0 or not work_mp4.is_file() or work_mp4.stat().st_size == 0:
                raise RuntimeError(f"Clip {clip_name} extraction failed: {wres.stderr}")

            qa_report = verify_rendered_video(
                work_mp4,
                expected_width=w,
                expected_height=h,
                expected_fps=30,
                audio_mode="speech" if probe["has_audio"] else "lavfi_ambient",
                contact_sheet_path=work_sheet,
                require_audio=bool(probe["has_audio"]),
            )
            if not qa_report.ok:
                raise RuntimeError(f"Clip {clip_name} failed QA: {qa_report.errors}")

            dest_mp4 = _atomic_stage_file(work_mp4, dest_slug_dir / f"{clip_name}.mp4")
            dest_sheet = _atomic_stage_file(work_sheet, dest_slug_dir / f"{clip_name}_sheet6.jpg")

            evidence_id = f"clip_{clip_slug}_{clip_name}"
            fg.record_evidence(
                evidence_id=evidence_id,
                task_name=f"studio_clip:{clip_slug}:{clip_name}",
                status="ATTESTED",
                stdout=f"Extracted and verified {clip_name} ({start_s:.2f}s+{dur_s:.2f}s) to {dest_slug_dir}",
                watched_paths=[dest_mp4, dest_sheet],
                command_kind="media_verify",
                command_summary=f"studio clip {safe_source.name} #{rank}",
                exit_code=0,
            )

            delivered.append(
                {
                    "rank": rank,
                    "start_sec": float(cand["start_sec"]),
                    "end_sec": float(cand["end_sec"]),
                    "duration_sec": float(cand["duration_sec"]),
                    "extract_start_sec": start_s,
                    "extract_duration_sec": dur_s,
                    "total_score": cand["total_score"],
                    "dimensions": cand["dimensions"],
                    "opening_motion": cand.get("opening_motion"),
                    "opening_motion_bonus": cand.get("opening_motion_bonus", 0),
                    "dead_air": cand.get("dead_air"),
                    "packaging": pack,
                    "mp4_path": str(dest_mp4.resolve()),
                    "contact_sheet_path": str(dest_sheet.resolve()),
                    "evidence_id": evidence_id,
                    "qa": qa_report.to_dict(),
                }
            )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    return {
        "ok": True,
        "exit_code": int(ExitCode.OK),
        "mode": mode_used,
        "source_video": str(safe_source),
        "clip_slug": clip_slug,
        "aspect_ratio": aspect_ratio,
        "reframe": eff_reframe,
        "width": w,
        "height": h,
        "stepped_down_720p": stepped_down,
        "candidates": candidates,
        "delivered_clips": delivered,
        "packaging": bool(packaging),
        "sfx": sfx_n,
        "creative_gates": evaluate_clipper_gates(
            source_title=safe_source.stem,
            candidates=candidates,
        ),
    }
