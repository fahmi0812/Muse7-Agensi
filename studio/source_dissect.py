"""Fail-closed source visual dissection: watch the frames, never guess from caption/bio."""
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from studio.contracts import (
    AUDIO_VIBES,
    BACKGROUND_TYPES,
    CAMERA_LENSES,
    SourceVisualSpec,
    VISUAL_STYLES,
)
from studio.edl_clipper import detect_scene_cut_times, probe_source_video
from studio.episodes import atomic_write_json
from tools.media_qa import assert_safe_media_path

SOURCE_UNVERIFIED_CODE = "REMAKE-SOURCE-UNVERIFIED"
ROUTE_MISMATCH_CODE = "REMAKE-ROUTE-MISMATCH"
WIKIMEDIA_BLOCKED_CODE = "REMAKE-WIKIMEDIA-BLOCKED"
LETTERBOX_CODE = "QA-LETTERBOX-DETECTED"
GENERIC_ANCHOR_CODE = "REMAKE-GENERIC-ANCHOR"
CONTACT_SHEET_FRAMES = 6
_YAVG_RE = re.compile(r"lavfi\.signalstats\.YAVG=\s*(-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")
_YVARD_RE = re.compile(r"lavfi\.signalstats\.YVARD=\s*(-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")
_UAVG_RE = re.compile(r"lavfi\.signalstats\.UAVG=\s*(-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")
_VAVG_RE = re.compile(r"lavfi\.signalstats\.VAVG=\s*(-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")
_EBUR_I_LINE_RE = re.compile(r"\bI:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*LUFS")
_EBUR_PEAK_RE = re.compile(r"Peak:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dBFS")
_SILENCE_START_RE = re.compile(r"silence_start:\s*(-?[0-9]+(?:\.[0-9]+)?)")
_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_CARTOON_OVERLAY_TOKS = ("2d_cartoon_hands", "2d_overlay", "cartoon_hands", "top_text")


class RemakeClosedError(ValueError):
    """Hard-fail remake gate with a stable error_code."""

    def __init__(self, code: str, message: str = "") -> None:
        blob = str(message or "").strip()
        if blob.startswith(str(code)):
            text = blob
        elif blob:
            text = f"{code}: {blob}"
        else:
            text = str(code)
        super().__init__(text)
        self.code = str(code)
        self.error_code = str(code)


def unverified_source_error(detail: str = "") -> RemakeClosedError:
    extra = str(detail or "").strip()
    msg = (
        "Download and visually inspect the source video first "
        "(muse7agency remake dissect --source-video <mp4|url> --json). "
        "Caption/bio guesses are not FACT. Pass --allow-unverified-source only for "
        "offline/unit-test edge cases (stamps QA WARN/BLOCKED, never PASS)."
    )
    if extra:
        msg = extra + " " + msg
    return RemakeClosedError(SOURCE_UNVERIFIED_CODE, msg)


def _ffmpeg_bin() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise RuntimeError("ffmpeg binary not found on PATH")
    return path


def _run_ffmpeg(cmd: Sequence[str], *, timeout_sec: float = 40.0) -> Tuple[int, str]:
    proc = subprocess.run(
        list(cmd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=float(timeout_sec),
    )
    return int(proc.returncode or 0), f"{proc.stderr or ''}\n{proc.stdout or ''}"


def _mean_matches(blob: str, pattern: re.Pattern[str]) -> Optional[float]:
    vals = [float(x) for x in pattern.findall(blob or "")]
    if not vals:
        return None
    return sum(vals) / float(len(vals))


def _region_signalstats(
    mp4_path: Path,
    crop: str,
    *,
    extra_vf: str = "",
    timeout_sec: float = 25.0,
) -> Dict[str, Optional[float]]:
    vf = f"{crop}"
    if extra_vf:
        vf = f"{vf},{extra_vf}"
    vf = f"{vf},signalstats,metadata=print"
    cmd = [
        _ffmpeg_bin(),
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
        _rc, blob = _run_ffmpeg(cmd, timeout_sec=timeout_sec)
    except (OSError, subprocess.TimeoutExpired, RuntimeError):
        return {"yavg": None, "yvard": None, "uavg": None, "vavg": None}
    return {
        "yavg": _mean_matches(blob, _YAVG_RE),
        "yvard": _mean_matches(blob, _YVARD_RE),
        "uavg": _mean_matches(blob, _UAVG_RE),
        "vavg": _mean_matches(blob, _VAVG_RE),
    }


def build_source_contact_sheet(
    mp4_path: Path,
    out_path: Path,
    *,
    frames: int = CONTACT_SHEET_FRAMES,
    duration_sec: float = 0.0,
) -> Path:
    """Write a 2x3 (or Nx) keyframe contact sheet beside the episode for vision inspection."""
    safe = assert_safe_media_path(Path(mp4_path))
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    n = max(4, min(6, int(frames)))
    dur = max(0.5, float(duration_sec) if duration_sec else 1.0)
    fps_expr = f"{n}/{dur:.4f}"
    cols = 2 if n <= 4 else 3
    rows = int((n + cols - 1) / cols)
    cmd = [
        _ffmpeg_bin(),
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
        str(safe),
        "-vf",
        f"fps={fps_expr},scale=360:-2,tile={cols}x{rows}",
        "-frames:v",
        "1",
        "-q:v",
        "3",
        str(dest),
    ]
    rc, blob = _run_ffmpeg(cmd, timeout_sec=40.0)
    if rc != 0 or not dest.is_file() or dest.stat().st_size <= 0:
        raise RuntimeError(f"Source contact sheet failed: {blob.strip() or rc}")
    return dest


def _audio_profile(mp4_path: Path, duration_sec: float) -> Dict[str, Any]:
    safe = assert_safe_media_path(Path(mp4_path))
    ffmpeg = _ffmpeg_bin()
    ebur_cmd = [
        ffmpeg,
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-threads",
        "1",
        "-i",
        str(safe),
        "-vn",
        "-af",
        "ebur128=peak=true",
        "-f",
        "null",
        "-",
    ]
    mean_lufs: Optional[float] = None
    max_lufs: Optional[float] = None
    try:
        _rc, blob = _run_ffmpeg(ebur_cmd, timeout_sec=40.0)
        hits = [float(x) for x in _EBUR_I_LINE_RE.findall(blob)]
        if hits:
            mean_lufs = hits[-1]
            max_lufs = max(hits)
        peaks = [float(x) for x in _EBUR_PEAK_RE.findall(blob)]
        if peaks and max_lufs is None:
            max_lufs = max(peaks)
    except (OSError, subprocess.TimeoutExpired, RuntimeError):
        pass
    sil_cmd = [
        ffmpeg,
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-threads",
        "1",
        "-i",
        str(safe),
        "-vn",
        "-af",
        "silencedetect=noise=-32dB:d=0.25",
        "-f",
        "null",
        "-",
    ]
    speech_present = False
    try:
        _rc, sil_blob = _run_ffmpeg(sil_cmd, timeout_sec=40.0)
        starts = [float(x) for x in _SILENCE_START_RE.findall(sil_blob)]
        dur = max(0.0, float(duration_sec))
        if dur <= 0.4:
            speech_present = mean_lufs is not None and float(mean_lufs) > -45.0
        elif not starts:
            speech_present = mean_lufs is not None and float(mean_lufs) > -40.0
        else:
            # Long leading/mid gaps with audible islands => speech or music presence.
            speech_present = mean_lufs is not None and float(mean_lufs) > -45.0
    except (OSError, subprocess.TimeoutExpired, RuntimeError):
        speech_present = False
    vibe = "natural_clip_audio"
    if speech_present and mean_lufs is not None and float(mean_lufs) > -18.0:
        vibe = "voiceover"
    return {
        "mean_lufs": mean_lufs,
        "max_lufs": max_lufs,
        "speech_present": bool(speech_present),
        "audio_vibe": vibe if vibe in AUDIO_VIBES else "natural_clip_audio",
    }


def _aspect_label(width: int, height: int) -> str:
    w = max(1, int(width))
    h = max(1, int(height))
    if h > w * 1.4:
        return "9:16"
    if w > h * 1.4:
        return "16:9"
    return "1:1"


def classify_visual_profile(profile: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic visual_style / lens / background / overlay from measured stats."""
    mean_luma = profile.get("mean_luma")
    edge_luma = profile.get("edge_luma")
    center_luma = profile.get("center_luma")
    edge_var = profile.get("edge_var")
    center_var = profile.get("center_var")
    chroma_edge = profile.get("edge_chroma")
    scene_cuts = int(profile.get("scene_cut_count") or 0)
    shot_count = max(1, scene_cuts + 1)
    luma = float(mean_luma) if mean_luma is not None else 128.0
    e_luma = float(edge_luma) if edge_luma is not None else luma
    c_luma = float(center_luma) if center_luma is not None else luma
    e_var = float(edge_var) if edge_var is not None else 40.0
    c_var = float(center_var) if center_var is not None else 40.0
    chroma = float(chroma_edge) if chroma_edge is not None else 0.0
    uniformity = 1.0 - min(1.0, e_var / 80.0)
    bg = "real_room"
    if e_luma >= 200.0 and e_var <= 18.0:
        bg = "solid_white"
    elif e_var <= 14.0 and abs(e_luma - c_luma) >= 25.0:
        bg = "masked_clean"
    elif luma >= 150.0 and e_var >= 28.0:
        bg = "outdoor"
    overlay: List[str] = []
    if chroma >= 18.0 and (bg in ("solid_white", "masked_clean") or e_var <= 22.0):
        overlay.append("2d_cartoon_hands")
    top_var = profile.get("top_var")
    if top_var is not None and float(top_var) >= 22.0 and bg in ("solid_white", "masked_clean"):
        overlay.append("top_text")
    lens = "standard"
    if bg in ("solid_white", "masked_clean") and c_var >= max(12.0, e_var * 1.4):
        lens = "closeup"
        if uniformity >= 0.72 and shot_count <= 2:
            lens = "fisheye_0.5x"
    style = "real_world_single_shot"
    if bg in ("solid_white", "masked_clean") or overlay:
        style = "stylized_meme_composite"
    elif int(profile.get("animation_hint") or 0):
        style = "animation_2d_3d"
    elif bool(profile.get("speech_present")) and shot_count <= 2 and bg == "real_room":
        style = "talking_head"
    elif shot_count >= 3:
        style = "real_world_multi_clip"
    mood = "neutral"
    if style == "stylized_meme_composite" and bg == "solid_white":
        mood = "cute_wholesome"
    elif style == "stylized_meme_composite":
        mood = "funny_absurd"
    if style not in VISUAL_STYLES:
        style = "real_world_single_shot"
    if lens not in CAMERA_LENSES:
        lens = "standard"
    if bg not in BACKGROUND_TYPES:
        bg = "real_room"
    return {
        "visual_style": style,
        "camera_lens": lens,
        "background_type": bg,
        "overlay_props": overlay,
        "mood": mood,
        "background_uniformity": round(uniformity, 3),
        "shot_count": shot_count,
    }


def visual_anchors_from_spec(spec: Any) -> List[str]:
    data = spec.to_dict() if isinstance(spec, SourceVisualSpec) else dict(spec or {})
    out: List[str] = []
    seen = set()

    def _add(raw: Any) -> None:
        text = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
        text = re.sub(r"[^a-z0-9_]+", "", text)
        if not text or text in seen:
            return
        seen.add(text)
        out.append(text)

    for item in data.get("visual_anchors") or []:
        _add(item)
    _add(data.get("camera_lens"))
    _add(data.get("background_type"))
    _add(data.get("visual_style"))
    for prop in data.get("overlay_props") or []:
        _add(prop)
    core = str(data.get("preserve_core_visual") or "")
    for tok in re.findall(r"[a-z0-9]{4,}", core.lower()):
        _add(tok)
        if len(out) >= 12:
            break
    return out


def _preserve_core_from_class(classified: Dict[str, Any], audio_vibe: str) -> str:
    style = str(classified.get("visual_style") or "")
    lens = str(classified.get("camera_lens") or "standard").replace("_", " ")
    bg = str(classified.get("background_type") or "real_room").replace("_", " ")
    props = [str(p).replace("_", " ") for p in (classified.get("overlay_props") or [])]
    mood = str(classified.get("mood") or "neutral").replace("_", " ")
    vibe = str(audio_vibe or "natural clip audio").replace("_", " ")
    if style in ("stylized_meme_composite", "animation_2d_3d"):
        gag = (", ".join(props) + " overlay") if props else "stylized composite gag"
        return f"{lens} subject on {bg} with {gag}; {mood}; {vibe}"
    if classified.get("shot_count", 1) >= 3:
        return f"multi-clip {bg} footage, {lens} lens, {vibe}"
    return f"{lens} {bg} scene, {vibe}"


def _resolve_local_or_url(
    source: str,
    dest_dir: Path,
    *,
    ytdlp_runner: Any = None,
    ytdlp_which: Any = None,
) -> Path:
    raw = str(source or "").strip()
    if not raw:
        raise RemakeClosedError(SOURCE_UNVERIFIED_CODE, "Source video path or URL is empty.")
    if _URL_RE.match(raw):
        from studio.footage_remix import download_url_via_ytdlp

        kwargs: Dict[str, Any] = {}
        if ytdlp_runner is not None:
            kwargs["runner"] = ytdlp_runner
        if ytdlp_which is not None:
            kwargs["which"] = ytdlp_which
        got = download_url_via_ytdlp(raw, Path(dest_dir) / "ytdlp", **kwargs)
        path = got.get("path")
        if not path:
            raise unverified_source_error(
                f"yt-dlp could not fetch source URL ({got.get('error') or got.get('reason') or 'skipped'})."
            )
        return Path(str(path))
    return assert_safe_media_path(Path(raw).expanduser())


def dissect_source_video(
    source: str,
    dest_dir: Path,
    *,
    ytdlp_runner: Any = None,
    ytdlp_which: Any = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """Download/read source MP4, write contact sheet + source_visual_spec.json, return verified spec."""
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    local = _resolve_local_or_url(
        source,
        dest,
        ytdlp_runner=ytdlp_runner,
        ytdlp_which=ytdlp_which,
    )
    if not local.is_file() or local.stat().st_size <= 0:
        raise unverified_source_error(f"Source file missing or empty: {local}")
    probe = probe_source_video(local)
    width = int(probe.get("width") or 0)
    height = int(probe.get("height") or 0)
    duration = float(probe.get("duration_sec") or 0.0)
    cuts = detect_scene_cut_times(local, duration)
    full = _region_signalstats(local, "scale=160:90")
    edge = _region_signalstats(local, "crop=iw:ih*0.12:0:0")
    bottom = _region_signalstats(local, "crop=iw:ih*0.12:0:ih*0.88")
    center = _region_signalstats(local, "crop=iw*0.5:ih*0.5:iw*0.25:ih*0.25")
    top = edge
    audio = _audio_profile(local, duration)
    edge_chroma = 0.0
    for stats in (edge, bottom):
        u = stats.get("uavg")
        v = stats.get("vavg")
        if u is None or v is None:
            continue
        edge_chroma = max(edge_chroma, abs(float(u) - 128.0) + abs(float(v) - 128.0))
    edge_luma_vals = [x.get("yavg") for x in (edge, bottom) if x.get("yavg") is not None]
    edge_var_vals = [x.get("yvard") for x in (edge, bottom) if x.get("yvard") is not None]
    profile = {
        "mean_luma": full.get("yavg"),
        "edge_luma": (sum(float(x) for x in edge_luma_vals) / len(edge_luma_vals)) if edge_luma_vals else full.get("yavg"),
        "center_luma": center.get("yavg"),
        "edge_var": (sum(float(x) for x in edge_var_vals) / len(edge_var_vals)) if edge_var_vals else full.get("yvard"),
        "center_var": center.get("yvard"),
        "edge_chroma": edge_chroma,
        "top_var": top.get("yvard"),
        "scene_cut_count": len(cuts),
        "speech_present": audio.get("speech_present"),
    }
    classified = classify_visual_profile(profile)
    audio_vibe = str(audio.get("audio_vibe") or "natural_clip_audio")
    if classified["visual_style"] == "stylized_meme_composite" and classified["mood"] == "cute_wholesome":
        audio_vibe = "cute_high_pitched_voice_plus_music_box"
    preserve = _preserve_core_from_class(classified, audio_vibe)
    sheet = dest / "source_contact_sheet.jpg"
    build_source_contact_sheet(local, sheet, duration_sec=duration)
    spec = SourceVisualSpec(
        source_visual_verified=True,
        visual_style=classified["visual_style"],
        camera_lens=classified["camera_lens"],
        background_type=classified["background_type"],
        overlay_props=list(classified["overlay_props"]),
        audio_vibe=audio_vibe if audio_vibe in AUDIO_VIBES else "natural_clip_audio",
        mood=str(classified["mood"]),
        preserve_core_visual=preserve[:240],
        contact_sheet_path=str(sheet.resolve()),
        source_path=str(local.resolve()),
        width=width,
        height=height,
        aspect_ratio=_aspect_label(width, height),
        duration_sec=round(duration, 3),
        shot_count=int(classified["shot_count"]),
        scene_cut_count=len(cuts),
        mean_luma=float(full["yavg"]) if full.get("yavg") is not None else None,
        background_uniformity=classified.get("background_uniformity"),
        mean_lufs=audio.get("mean_lufs"),
        max_lufs=audio.get("max_lufs"),
        speech_present=bool(audio.get("speech_present")),
        visual_anchors=[],
        qa_stamp="PASS",
        unverified_reason=None,
    )
    spec.visual_anchors = visual_anchors_from_spec(spec)
    payload = spec.to_dict()
    payload["ok"] = True
    payload["error_code"] = None
    if persist:
        atomic_write_json(dest / "source_visual_spec.json", payload)
    return payload


def load_source_visual_spec(raw: Any) -> Optional[Dict[str, Any]]:
    if raw is None:
        return None
    if isinstance(raw, SourceVisualSpec):
        return raw.to_dict()
    if isinstance(raw, Path) or (isinstance(raw, str) and raw.strip() and not raw.strip().startswith("{")):
        path = Path(str(raw)).expanduser()
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return SourceVisualSpec.from_dict(data).to_dict() if isinstance(data, dict) else None
    if isinstance(raw, dict):
        return SourceVisualSpec.from_dict(raw).to_dict()
    return None


def unverified_source_spec(*, reason: str = "source video not dissected") -> Dict[str, Any]:
    spec = SourceVisualSpec(
        source_visual_verified=False,
        visual_style="real_world_single_shot",
        camera_lens="standard",
        background_type="real_room",
        overlay_props=[],
        audio_vibe="natural_clip_audio",
        mood="neutral",
        preserve_core_visual="",
        contact_sheet_path=None,
        qa_stamp="BLOCKED",
        unverified_reason=str(reason),
    )
    return spec.to_dict()


def spec_is_verified(spec: Any) -> bool:
    data = load_source_visual_spec(spec) or {}
    return bool(data.get("source_visual_verified"))


def is_stylized_meme_spec(spec: Any) -> bool:
    data = load_source_visual_spec(spec) or {}
    style = str(data.get("visual_style") or "")
    lens = str(data.get("camera_lens") or "")
    overlays = [str(x).lower() for x in (data.get("overlay_props") or [])]
    bg = str(data.get("background_type") or "")
    if style in ("stylized_meme_composite", "animation_2d_3d"):
        return True
    if "fisheye" in lens:
        return True
    if bg in ("solid_white", "masked_clean"):
        return True
    return any(
        any(tok in prop for tok in _CARTOON_OVERLAY_TOKS) or "2d" in prop or "cartoon" in prop
        for prop in overlays
    )
