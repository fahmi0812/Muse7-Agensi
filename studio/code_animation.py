"""Deterministic HTML/Canvas/WebGL code-animation producer: __renderFrame -> FFmpeg MP4."""
import base64
import hashlib
import html
import json
import os
import shutil
import socket
import struct
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from tools.media_qa import assert_safe_media_path, verify_rendered_video

ROUTE_CODE_ANIMATION = "code_animation_render"
ENGINE_KINETIC = "kinetic_meme_2d"
ENGINE_PIXEL = "pixel_sim_explainer"
ENGINE_RETRO = "threejs_retro_3d"
CODE_ANIMATION_ENGINES: Tuple[str, ...] = (ENGINE_KINETIC, ENGINE_PIXEL, ENGINE_RETRO)
ASPECTS: Tuple[str, ...] = ("9:16", "1:1", "16:9")
_RUNTIME_JS = Path(__file__).with_name("code_animation_runtime.js")
_SUBJECT_MAX_BYTES = 1_500_000
_ENGINE_HINTS: Dict[str, Tuple[str, ...]] = {
    ENGINE_KINETIC: (
        "kinetic_meme_2d",
        "kinetic_type",
        "kinetic_typography",
        "bubbly_type",
        "spring_type",
    ),
    ENGINE_PIXEL: (
        "pixel_sim_explainer",
        "pixel_art",
        "pixel",
        "terminal_hud",
        "time_lapse",
        "healing",
        "swarm",
        "nearest_neighbor",
    ),
    ENGINE_RETRO: (
        "threejs_retro_3d",
        "threejs",
        "webgl",
        "low_poly",
        "ps1",
        "retro_3d",
        "glb",
        "gltf",
    ),
}
_ROUTE_HINTS: Tuple[str, ...] = (
    "code_animation_render",
    "code_animation",
    "code_anim",
    "programmatic_animation",
    "html5_animation",
    "canvas_animation",
)
_MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


class CodeAnimationError(RuntimeError):
    """Fail-closed producer error with a stable error_code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code)
        self.error_code = str(code)


def _blob_tokens(spec: Dict[str, Any]) -> str:
    parts: List[str] = [
        str(spec.get("visual_style") or ""),
        str(spec.get("code_animation_engine") or spec.get("engine") or ""),
        str(spec.get("preserve_core_visual") or ""),
    ]
    for key in ("overlay_props", "visual_anchors"):
        for item in spec.get(key) or []:
            parts.append(str(item))
    return " ".join(parts).lower().replace("-", "_")


def recommend_code_animation_engine(spec: Optional[Dict[str, Any]] = None) -> str:
    """Pick kinetic_meme_2d / pixel_sim_explainer / threejs_retro_3d from spec tokens."""
    data = dict(spec or {})
    explicit = str(data.get("code_animation_engine") or data.get("engine") or "").strip().lower().replace("-", "_")
    if explicit in CODE_ANIMATION_ENGINES:
        return explicit
    blob = _blob_tokens(data)
    hits: List[Tuple[int, str]] = []
    for engine, toks in _ENGINE_HINTS.items():
        score = sum(1 for tok in toks if tok in blob)
        if score:
            hits.append((score, engine))
    if hits:
        hits.sort(key=lambda item: (-item[0], item[1]))
        return hits[0][1]
    if str(data.get("visual_style") or "") == "animation_2d_3d":
        return ENGINE_KINETIC
    return ENGINE_KINETIC


def is_code_animation_spec(spec: Optional[Dict[str, Any]] = None) -> bool:
    """True when dissection/plan tokens ask for the HTML/Canvas/WebGL producer."""
    data = dict(spec or {})
    explicit = str(data.get("code_animation_engine") or data.get("engine") or "").strip().lower().replace("-", "_")
    if explicit in CODE_ANIMATION_ENGINES:
        return True
    if str(data.get("visual_style") or "") == "animation_2d_3d":
        return True
    blob = _blob_tokens(data)
    if any(tok in blob for tok in _ROUTE_HINTS):
        return True
    for toks in _ENGINE_HINTS.values():
        if any(tok in blob for tok in toks):
            return True
    return False


def resolve_aspect(aspect: str, width: int = 0, height: int = 0) -> Tuple[str, int, int]:
    """Map 9:16 / 1:1 / 16:9 (or WxH) onto a 720-short-side canvas."""
    raw = str(aspect or "").strip().lower()
    if width > 0 and height > 0:
        if height > width * 1.4:
            label = "9:16"
        elif width > height * 1.4:
            label = "16:9"
        else:
            label = "1:1"
        return label, int(width), int(height)
    aliases = {
        "9:16": ("9:16", 720, 1280),
        "9x16": ("9:16", 720, 1280),
        "720x1280": ("9:16", 720, 1280),
        "1:1": ("1:1", 720, 720),
        "1x1": ("1:1", 720, 720),
        "720x720": ("1:1", 720, 720),
        "16:9": ("16:9", 1280, 720),
        "16x9": ("16:9", 1280, 720),
        "1280x720": ("16:9", 1280, 720),
    }
    if raw in aliases:
        return aliases[raw]
    return "9:16", 720, 1280


def _default_cues(engine: str) -> List[Dict[str, Any]]:
    if engine == ENGINE_KINETIC:
        return [
            {"text": "hellooo", "t": 0.45, "x": 0.72, "y": 0.16, "rot": -0.18},
            {"text": "hellooo", "t": 1.85, "x": 0.28, "y": 0.40, "rot": 0.14},
            {"text": "helooooo", "t": 3.15, "x": 0.62, "y": 0.22, "rot": -0.08},
            {"text": "hiiii", "t": 4.35, "x": 0.32, "y": 0.52, "rot": 0.12},
        ]
    if engine == ENGINE_PIXEL:
        return [
            {"text": "CLOT", "t": 0.4, "x": 0.72, "y": 0.36, "rot": 0.0},
            {"text": "PLATELETS", "t": 1.6, "x": 0.72, "y": 0.36, "rot": 0.0},
            {"text": "FIBROBLASTS", "t": 3.1, "x": 0.72, "y": 0.36, "rot": 0.0},
            {"text": "MATRIX", "t": 4.6, "x": 0.72, "y": 0.36, "rot": 0.0},
        ]
    return []


def _default_palette(engine: str) -> Dict[str, str]:
    if engine == ENGINE_PIXEL:
        return {
            "bg": "#0b1210",
            "tissue": "#2a4036",
            "wound": "#5a1424",
            "cell": "#ff6b8a",
            "hud": "#7CFF6B",
            "callout": "#ffe066",
        }
    if engine == ENGINE_RETRO:
        return {
            "sky_top": "#3a6fd8",
            "sky_bot": "#9ec7ff",
            "sun": "#FFF4A3",
            "fur": "#E88C45",
            "hat": "#D61919",
            "snow": "#FFFFFF",
            "ground": "#e8f4ff",
        }
    return {
        "bg": "#ffffff",
        "hand": "#FFD100",
        "drip": "#80FFEA",
        "text": "#ffffff",
        "stroke": "#000000",
        "fur": "#A3A3A3",
        "scarf": "#B91316",
    }


def parse_whisper_words(raw: Any) -> List[Dict[str, Any]]:
    """Normalize faster-whisper / whisperX word timestamps into [{word,start,end}]."""
    items: List[Any] = []
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        if isinstance(raw.get("words"), list):
            items = list(raw.get("words") or [])
        elif isinstance(raw.get("segments"), list):
            for seg in raw.get("segments") or []:
                if isinstance(seg, dict) and isinstance(seg.get("words"), list):
                    items.extend(seg.get("words") or [])
    out: List[Dict[str, Any]] = []
    for item in items[:96]:
        if not isinstance(item, dict):
            continue
        word = str(item.get("word") or item.get("text") or "").strip()[:24]
        if not word:
            continue
        start = max(0.0, float(item.get("start") or 0.0))
        end = max(start, float(item.get("end") or start + 0.28))
        out.append({"word": word, "start": round(start, 4), "end": round(end, 4)})
    return out


def _cues_as_words(cues: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    words: List[Dict[str, Any]] = []
    for cue in cues:
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        start = max(0.0, float(cue.get("t") or 0.0))
        words.append({"word": text, "start": start, "end": round(start + 0.45, 4)})
    return words


def default_scene_spec(
    engine: str = ENGINE_KINETIC,
    *,
    title: str = "code animation",
    duration_sec: float = 5.0,
    fps: int = 30,
    aspect: str = "9:16",
    width: int = 0,
    height: int = 0,
    cues: Optional[List[Dict[str, Any]]] = None,
    palette: Optional[Dict[str, str]] = None,
    subject_image: Optional[str] = None,
    mesh_url: Optional[str] = None,
    seed: int = 7,
    words: Optional[Any] = None,
    fisheye_strength: float = 0.42,
    affine: float = 0.85,
) -> Dict[str, Any]:
    """Build a parameterized JSON scene spec for one of the three engines."""
    eng = str(engine or ENGINE_KINETIC).strip().lower().replace("-", "_")
    if eng not in CODE_ANIMATION_ENGINES:
        raise ValueError(
            f"Unknown code-animation engine {engine!r}. Use one of: {', '.join(CODE_ANIMATION_ENGINES)}"
        )
    if eng == ENGINE_RETRO and not str(aspect or "").strip():
        aspect = "1:1"
    label, w, h = resolve_aspect(aspect, width, height)
    if eng == ENGINE_RETRO and label == "9:16" and width <= 0:
        label, w, h = resolve_aspect("1:1")
    dur = max(1.0, min(12.0, float(duration_sec)))
    rate = max(12, min(60, int(fps)))
    if eng == ENGINE_PIXEL:
        internal_w, internal_h = 180, 320
        if label == "1:1":
            internal_w, internal_h = 180, 180
        elif label == "16:9":
            internal_w, internal_h = 320, 180
    elif eng == ENGINE_RETRO:
        if label == "1:1":
            internal_w, internal_h = 240, 240
        elif label == "16:9":
            internal_w, internal_h = 320, 240
        else:
            internal_w, internal_h = 240, 426
    else:
        internal_w, internal_h = w, h
    cue_list = list(cues) if cues is not None else _default_cues(eng)
    word_list = parse_whisper_words(words) if words else []
    if eng == ENGINE_KINETIC and not word_list:
        word_list = _cues_as_words(cue_list)
    spec: Dict[str, Any] = {
        "engine": eng,
        "title": str(title or "code animation")[:80],
        "duration_sec": round(dur, 3),
        "fps": rate,
        "aspect": label,
        "width": int(w),
        "height": int(h),
        "internal_width": int(internal_w),
        "internal_height": int(internal_h),
        "cues": cue_list,
        "words": word_list,
        "fisheye_strength": max(0.05, min(1.4, float(fisheye_strength if fisheye_strength is not None else 0.42))),
        "affine": max(0.0, min(1.0, float(affine))),
        "palette": dict(palette) if palette else _default_palette(eng),
        "subject_image": str(subject_image or "") or None,
        "mesh_url": str(mesh_url or "") or None,
        "seed": int(seed),
        "production_route": ROUTE_CODE_ANIMATION,
    }
    return spec


def validate_scene_spec(raw: Any) -> Dict[str, Any]:
    """Fail-closed spec validation. Returns a normalized spec dict."""
    if not isinstance(raw, dict):
        raise ValueError("code-animation spec must be a JSON object")
    engine = str(raw.get("engine") or raw.get("code_animation_engine") or ENGINE_KINETIC)
    affine_raw = raw.get("affine")
    if affine_raw is True:
        affine_val = 0.85
    elif affine_raw is False:
        affine_val = 0.0
    else:
        affine_val = float(affine_raw if affine_raw is not None else 0.85)
    spec = default_scene_spec(
        engine,
        title=str(raw.get("title") or "code animation"),
        duration_sec=float(raw.get("duration_sec") or 5.0),
        fps=int(raw.get("fps") or 30),
        aspect=str(raw.get("aspect") or ""),
        width=int(raw.get("width") or 0),
        height=int(raw.get("height") or 0),
        cues=list(raw["cues"]) if isinstance(raw.get("cues"), list) else None,
        palette=dict(raw["palette"]) if isinstance(raw.get("palette"), dict) else None,
        subject_image=str(raw.get("subject_image") or "") or None,
        mesh_url=str(raw.get("mesh_url") or raw.get("glb") or "") or None,
        seed=int(raw.get("seed") or 7),
        words=raw.get("words")
        or raw.get("whisper")
        or raw.get("transcript")
        or ({"segments": raw.get("segments")} if isinstance(raw.get("segments"), list) else None),
        fisheye_strength=float(raw.get("fisheye_strength") if raw.get("fisheye_strength") is not None else 0.42),
        affine=affine_val,
    )
    cues_out: List[Dict[str, Any]] = []
    for item in spec["cues"]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()[:24]
        if not text:
            continue
        cues_out.append(
            {
                "text": text,
                "t": max(0.0, float(item.get("t") or 0.0)),
                "x": max(0.0, min(1.0, float(item.get("x") or 0.5))),
                "y": max(0.0, min(1.0, float(item.get("y") or 0.2))),
                "rot": max(-0.6, min(0.6, float(item.get("rot") or 0.0))),
            }
        )
    spec["cues"] = cues_out
    pal = spec["palette"]
    clean_pal: Dict[str, str] = {}
    for key, val in pal.items():
        token = str(val or "").strip()
        if token.startswith("#") and len(token) in (4, 7) and all(c in "0123456789abcdefABCDEF#" for c in token):
            clean_pal[str(key)] = token
    spec["palette"] = clean_pal or _default_palette(spec["engine"])
    return spec


def scene_spec_from_plan(
    plan: Optional[Dict[str, Any]] = None,
    source_visual_spec: Optional[Dict[str, Any]] = None,
    *,
    engine: Optional[str] = None,
) -> Dict[str, Any]:
    """Compile a remake plan + dissected spec into a code-animation scene spec."""
    plan_d = dict(plan or {})
    spec = dict(source_visual_spec or plan_d.get("source_visual_spec") or {})
    v2 = plan_d.get("original_v2") if isinstance(plan_d.get("original_v2"), dict) else {}
    requested = str(engine or plan_d.get("code_animation_engine") or "").strip()
    if requested:
        spec = dict(spec)
        spec["code_animation_engine"] = requested
    picked = recommend_code_animation_engine(spec)
    title = str(v2.get("title") or plan_d.get("title") or spec.get("preserve_core_visual") or "code animation")
    dur = float(v2.get("duration_sec") or spec.get("duration_sec") or 5.0)
    aspect = str(spec.get("aspect_ratio") or "9:16")
    cues = None
    lines = v2.get("script_lines") if isinstance(v2.get("script_lines"), list) else []
    if lines:
        cues = []
        for idx, line in enumerate(lines[:4]):
            cues.append(
                {
                    "text": str(line)[:24],
                    "t": 0.4 + idx * 1.2,
                    "x": 0.7 if idx % 2 == 0 else 0.3,
                    "y": 0.18 + (idx % 3) * 0.14,
                    "rot": -0.12 if idx % 2 == 0 else 0.12,
                }
            )
    return validate_scene_spec(
        default_scene_spec(
            picked,
            title=title[:80],
            duration_sec=dur,
            aspect=aspect,
            cues=cues,
            subject_image=str(plan_d.get("subject_image") or "") or None,
            words=plan_d.get("words") or spec.get("words") or v2.get("words"),
            fisheye_strength=float(spec.get("fisheye_strength") or plan_d.get("fisheye_strength") or 0.42),
            mesh_url=str(plan_d.get("mesh_url") or spec.get("mesh_url") or "") or None,
        )
    )


def _embed_subject(path_raw: Optional[str]) -> str:
    raw = str(path_raw or "").strip()
    if not raw:
        return ""
    path = assert_safe_media_path(Path(raw).expanduser())
    if not path.is_file():
        raise ValueError(f"subject_image not found: {path}")
    size = path.stat().st_size
    if size <= 0 or size > _SUBJECT_MAX_BYTES:
        raise ValueError(f"subject_image size {size} B exceeds {_SUBJECT_MAX_BYTES} B cap")
    mime = _MIME_BY_SUFFIX.get(path.suffix.lower(), "image/png")
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def _json_for_script(payload: Dict[str, Any]) -> str:
    blob = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    return blob.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def build_scene_html(spec: Dict[str, Any]) -> str:
    """Self-contained HTML scene. Requires window.__renderFrame(frame, fps)."""
    data = validate_scene_spec(spec)
    runtime = _RUNTIME_JS.read_text(encoding="utf-8")
    subject = _embed_subject(data.get("subject_image")) if data.get("subject_image") else ""
    scene = dict(data)
    scene.pop("subject_image", None)
    if subject:
        scene["subject_data_uri"] = subject
    title = html.escape(str(data.get("title") or "code animation"))
    w = int(data["width"])
    h = int(data["height"])
    iw = int(data["internal_width"])
    ih = int(data["internal_height"])
    return (
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"UTF-8\">"
        f"<title>{title}</title>"
        f"<style>html,body{{margin:0;padding:0;width:{w}px;height:{h}px;overflow:hidden;background:#000;}}"
        "canvas{image-rendering:pixelated;image-rendering:crisp-edges;}"
        f"#c{{position:absolute;left:0;top:0;width:{w}px;height:{h}px;display:block;}}"
        "#world,#buf,#hud{position:fixed;left:-10000px;top:0;}</style>"
        "</head><body>"
        f"<canvas id=\"c\" width=\"{w}\" height=\"{h}\"></canvas>"
        f"<canvas id=\"world\" width=\"{iw}\" height=\"{ih}\"></canvas>"
        f"<canvas id=\"buf\" width=\"{iw}\" height=\"{ih}\"></canvas>"
        f"<canvas id=\"hud\" width=\"{w}\" height=\"{h}\"></canvas>"
        f"<script>window.__SCENE={_json_for_script(scene)};</script>"
        f"<script>{runtime}</script>"
        "</body></html>"
    )


def build_audio_cmd(audio_path: str, duration_sec: float) -> List[str]:
    """Synthesize stereo AAC lavfi ambient at -23 LUFS (same bed as studio ffmpeg_renderer)."""
    dur = max(0.5, float(duration_sec))
    fade = max(0.0, dur - 0.4)
    fc = (
        f"[0:a]volume=0.12[s1];[1:a]volume=0.06[s2];"
        f"[2:a]lowpass=f=600,highpass=f=60,volume=0.25[air];"
        f"[s1][s2][air]amix=inputs=3:duration=shortest,lowpass=f=420,"
        f"afade=t=in:st=0:d=0.35,afade=t=out:st={fade:.3f}:d=0.4,"
        f"loudnorm=I=-23:TP=-1.5:LRA=7[aout]"
    )
    return [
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
        f"sine=f=110:r=48000:d={dur:.3f}",
        "-f",
        "lavfi",
        "-i",
        f"sine=f=165:r=48000:d={dur:.3f}",
        "-f",
        "lavfi",
        "-i",
        f"anoisesrc=color=pink:r=48000:a=0.02:d={dur:.3f}",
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
        str(audio_path),
    ]


def build_ffmpeg_mux_cmd(
    frames_pattern: str,
    audio_path: str,
    output_mp4: str,
    fps: int,
    duration_sec: float,
    width: int,
    height: int,
) -> List[str]:
    """H.264 yuv420p BT.709 tv + AAC +faststart mux from PNG sequence + AAC bed."""
    rate = max(1, int(fps))
    return [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        "1",
        "-framerate",
        str(rate),
        "-i",
        str(frames_pattern),
        "-i",
        str(audio_path),
        "-t",
        f"{max(0.5, float(duration_sec)):.3f}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "superfast",
        "-profile:v",
        "high",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
        "-color_range",
        "tv",
        "-x264-params",
        "keyint=30:scenecut=0",
        "-video_track_timescale",
        "15360",
        "-vf",
        f"scale={int(width)}:{int(height)}:flags=neighbor,format=yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output_mp4),
    ]


def _chrome_binary() -> Optional[str]:
    """Prefer the real Chrome binary; skip wrappers that pin --remote-debugging-port."""
    env = str(os.environ.get("MUSE7_CHROME") or "").strip()
    if env:
        return env
    for candidate in (
        "/opt/google/chrome/chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ):
        if Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    for name in ("google-chrome-stable", "chromium", "chromium-browser", "google-chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def probe_headless_browser() -> Dict[str, Any]:
    """Locate Chrome/Chromium + FFmpeg. Actionable error if either is missing."""
    chrome = _chrome_binary()
    ffmpeg = shutil.which("ffmpeg")
    missing: List[str] = []
    if not chrome:
        missing.append("headless Chrome/Chromium (set MUSE7_CHROME or install google-chrome)")
    if not ffmpeg:
        missing.append("ffmpeg on PATH")
    ok = not missing
    return {
        "ok": ok,
        "chrome": chrome,
        "ffmpeg": ffmpeg,
        "error": None
        if ok
        else (
            "code_animation_render needs " + " and ".join(missing) + ". "
            "Zero-AI-credit path; Grok GenerateVideo is forbidden."
        ),
    }


def _is_os_tmp(path: Path) -> bool:
    resolved = path.expanduser().resolve()
    return resolved == Path("/tmp") or str(resolved).startswith("/tmp/")


def _scratch_root(dest_dir: Optional[Path] = None) -> Path:
    if dest_dir is not None:
        root = Path(dest_dir) / "work"
        root.mkdir(parents=True, exist_ok=True)
        return root
    env = os.environ.get("MUSE7_DATA_DIR")
    if env:
        root = Path(env) / "tmp" / "code_anim"
    else:
        tmp = os.environ.get("TMPDIR")
        if tmp and not _is_os_tmp(Path(tmp)):
            root = Path(tmp) / "code_anim"
        else:
            root = Path.home() / ".muse7" / "tmp" / "code_anim"
    if _is_os_tmp(root):
        root = Path.home() / ".muse7" / "tmp" / "code_anim"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _mask_payload(payload: bytes) -> bytes:
    mask = os.urandom(4)
    return mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


def _ws_send_text(sock: socket.socket, text: str) -> None:
    data = text.encode("utf-8")
    n = len(data)
    hdr = bytearray([0x81])
    if n < 126:
        hdr.append(0x80 | n)
    elif n < 65536:
        hdr.append(0x80 | 126)
        hdr += struct.pack("!H", n)
    else:
        hdr.append(0x80 | 127)
        hdr += struct.pack("!Q", n)
    sock.sendall(bytes(hdr) + _mask_payload(data))


def _ws_recv_message(sock: socket.socket, leftover: bytes) -> Tuple[bytes, bytes]:
    buf = bytearray(leftover)

    def need(n: int) -> None:
        while len(buf) < n:
            chunk = sock.recv(65536)
            if not chunk:
                raise OSError("Chrome DevTools websocket closed")
            buf.extend(chunk)

    assembled = bytearray()
    while True:
        need(2)
        b0, b1 = buf[0], buf[1]
        del buf[:2]
        fin = b0 & 0x80
        opcode = b0 & 0x0F
        masked = b1 & 0x80
        length = b1 & 0x7F
        if length == 126:
            need(2)
            length = struct.unpack("!H", bytes(buf[:2]))[0]
            del buf[:2]
        elif length == 127:
            need(8)
            length = struct.unpack("!Q", bytes(buf[:8]))[0]
            del buf[:8]
        mask = None
        if masked:
            need(4)
            mask = bytes(buf[:4])
            del buf[:4]
        need(length)
        payload = bytes(buf[:length])
        del buf[:length]
        if mask:
            payload = bytes(payload[i] ^ mask[i % 4] for i in range(len(payload)))
        if opcode == 0x8:
            raise OSError("Chrome DevTools websocket close")
        if opcode == 0x9:
            continue
        assembled.extend(payload)
        if fin:
            return bytes(assembled), bytes(buf)


class _CdpSession:
    def __init__(self, sock: socket.socket, leftover: bytes) -> None:
        self.sock = sock
        self.leftover = leftover
        self._n = 0

    def call(self, method: str, params: Optional[Dict[str, Any]] = None, timeout_sec: float = 12.0) -> Dict[str, Any]:
        self._n += 1
        msg: Dict[str, Any] = {"id": self._n, "method": method}
        if params:
            msg["params"] = params
        _ws_send_text(self.sock, json.dumps(msg, separators=(",", ":")))
        self.sock.settimeout(float(timeout_sec))
        deadline = time.time() + float(timeout_sec)
        while time.time() < deadline:
            raw, self.leftover = _ws_recv_message(self.sock, self.leftover)
            data = json.loads(raw.decode("utf-8"))
            if data.get("id") != self._n:
                continue
            if "error" in data:
                raise RuntimeError(f"CDP {method} failed: {data['error']}")
            result = data.get("result")
            return result if isinstance(result, dict) else {}
        raise TimeoutError(f"CDP {method} timed out")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def _chrome_connect(chrome_bin: str, user_data: Path, width: int, height: int) -> Tuple[subprocess.Popen, _CdpSession]:
    env = os.environ.copy()
    tmpdir = str(Path.home() / ".muse7" / "tmp")
    if not _is_os_tmp(Path(tmpdir)):
        Path(tmpdir).mkdir(parents=True, exist_ok=True)
        env["TMPDIR"] = tmpdir
    cmd = [
        chrome_bin,
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--no-first-run",
        "--disable-extensions",
        "--disable-background-networking",
        "--hide-scrollbars",
        "--mute-audio",
        "--use-gl=angle",
        "--use-angle=swiftshader",
        "--enable-webgl",
        "--ignore-gpu-blocklist",
        "--remote-debugging-port=0",
        f"--user-data-dir={user_data}",
        f"--window-size={int(width)},{int(height)}",
        "about:blank",
    ]
    log_path = user_data / "chrome.stderr.log"
    log_fh = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=log_fh,
        stderr=log_fh,
        env=env,
    )
    setattr(proc, "_muse7_log", log_fh)
    port_file = user_data / "DevToolsActivePort"

    def _chrome_log() -> str:
        try:
            log_fh.flush()
            return log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
        except OSError:
            return ""

    try:
        deadline = time.time() + 12.0
        while time.time() < deadline:
            if port_file.is_file() and port_file.stat().st_size > 0:
                break
            if proc.poll() is not None:
                raise RuntimeError(
                    "Chrome exited before opening DevTools. " + (_chrome_log() or "no stderr")
                )
            time.sleep(0.05)
        else:
            raise RuntimeError("Chrome DevToolsActivePort was not created. " + _chrome_log())
        port = int(port_file.read_text(encoding="utf-8").splitlines()[0])
        pages: List[Dict[str, Any]] = []
        list_deadline = time.time() + 8.0
        while time.time() < list_deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1.0) as resp:
                    tabs = json.loads(resp.read().decode("utf-8"))
                pages = [t for t in tabs if isinstance(t, dict) and t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
                if pages:
                    break
            except (OSError, urllib.error.URLError, ValueError, json.JSONDecodeError):
                time.sleep(0.05)
        if not pages:
            raise RuntimeError("Chrome opened without a page DevTools websocket")
        wsurl = str(pages[0]["webSocketDebuggerUrl"])
        hostport, path = wsurl[5:].split("/", 1)
        host, port_s = hostport.split(":")
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host}:{port_s}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        ).encode("ascii")
        sock = socket.create_connection((host, int(port_s)), timeout=5.0)
        sock.sendall(req)
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError("Chrome websocket handshake EOF")
            buf += chunk
        header, leftover = buf.split(b"\r\n\r\n", 1)
        if b"101" not in header.split(b"\r\n", 1)[0]:
            sock.close()
            raise RuntimeError("Chrome websocket handshake rejected")
        session = _CdpSession(sock, leftover)
        session.call("Page.enable")
        session.call("Runtime.enable")
        session.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": int(width), "height": int(height), "deviceScaleFactor": 1, "mobile": False},
        )
        return proc, session
    except Exception:
        _stop_chrome(proc)
        raise


def _stop_chrome(proc: Optional[subprocess.Popen]) -> None:
    if proc is None:
        return
    try:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    finally:
        log_fh = getattr(proc, "_muse7_log", None)
        if log_fh is not None:
            try:
                log_fh.close()
            except OSError:
                pass
            setattr(proc, "_muse7_log", None)


def _run_cmd(cmd: Sequence[str], *, timeout_sec: float) -> None:
    proc = subprocess.run(
        list(cmd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=float(timeout_sec),
    )
    if proc.returncode != 0:
        blob = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"{cmd[0]} failed ({proc.returncode}): {blob[:800]}")


def produce_code_animation(
    spec: Optional[Dict[str, Any]] = None,
    *,
    dest_dir: Optional[Path] = None,
    output_mp4: Optional[Path] = None,
    dry_run: bool = False,
    keep_frames: bool = False,
    engine: Optional[str] = None,
) -> Dict[str, Any]:
    """Render a scene spec to H.264+AAC MP4 via headless Chrome frames + FFmpeg."""
    raw = dict(spec or {})
    if engine:
        raw["engine"] = engine
    scene = validate_scene_spec(raw)
    html_doc = build_scene_html(scene)
    fps = int(scene["fps"])
    dur = float(scene["duration_sec"])
    width = int(scene["width"])
    height = int(scene["height"])
    total_frames = max(1, int(round(dur * fps)))
    scene["duration_sec"] = round(total_frames / float(fps), 4)
    dur = float(scene["duration_sec"])
    work = _scratch_root(Path(dest_dir) if dest_dir is not None else None)
    stamp = hashlib.sha1(f"{scene['engine']}:{scene['title']}:{time.time()}".encode("utf-8")).hexdigest()[:10]
    job = work / f"job_{stamp}"
    job.mkdir(parents=True, exist_ok=True)
    html_path = job / "scene.html"
    frames_dir = job / "frames"
    audio_path = job / "master.m4a"
    mp4_path = Path(output_mp4) if output_mp4 is not None else (Path(dest_dir) / "code_animation.mp4" if dest_dir else job / "code_animation.mp4")
    frames_pattern = str(frames_dir / "frame_%05d.png")
    audio_cmd = build_audio_cmd(str(audio_path), dur)
    mux_cmd = build_ffmpeg_mux_cmd(frames_pattern, str(audio_path), str(mp4_path), fps, dur, width, height)
    payload: Dict[str, Any] = {
        "ok": True,
        "status": "DRY_RUN" if dry_run else "RENDERED",
        "production_route": ROUTE_CODE_ANIMATION,
        "engine": scene["engine"],
        "spec": {k: v for k, v in scene.items() if k != "subject_data_uri"},
        "html_path": str(html_path),
        "mp4": str(mp4_path),
        "fps": fps,
        "width": width,
        "height": height,
        "duration_sec": dur,
        "total_frames": total_frames,
        "audio_command": audio_cmd,
        "ffmpeg_command": mux_cmd,
        "forbidden": ["grok_video", "GenerateVideo", "media.generate_video"],
        "a5": "Draft saja. Posting hanya setelah persetujuan eksplisit (A5).",
    }
    html_path.write_text(html_doc, encoding="utf-8")
    if dry_run:
        return payload
    probe = probe_headless_browser()
    if not probe.get("ok"):
        raise CodeAnimationError("CODE-ANIM-BROWSER-MISSING", str(probe.get("error") or "browser missing"))
    chrome = str(probe["chrome"])
    frames_dir.mkdir(parents=True, exist_ok=True)
    _run_cmd(audio_cmd, timeout_sec=40.0)
    user_data = Path.home() / ".muse7" / "tmp" / "c" / stamp[:8]
    if _is_os_tmp(user_data):
        user_data = job / "c"
    if user_data.exists():
        shutil.rmtree(user_data, ignore_errors=True)
    user_data.mkdir(parents=True, exist_ok=True)
    proc: Optional[subprocess.Popen] = None
    session: Optional[_CdpSession] = None
    try:
        proc, session = _chrome_connect(chrome, user_data, width, height)
        tree = session.call("Page.getFrameTree")
        frame_id = str(((tree.get("frameTree") or {}).get("frame") or {}).get("id") or "")
        if not frame_id:
            raise RuntimeError("Chrome Page.getFrameTree returned no frameId")
        session.call("Page.setDocumentContent", {"frameId": frame_id, "html": html_doc})
        ready_deadline = time.time() + 2.5
        while time.time() < ready_deadline:
            ready = session.call(
                "Runtime.evaluate",
                {"expression": "typeof window.__ready==='function'?window.__ready():true", "returnByValue": True},
            )
            if ((ready.get("result") or {}).get("value")) is True:
                break
            time.sleep(0.04)
        check = session.call(
            "Runtime.evaluate",
            {"expression": "typeof window.__renderFrame", "returnByValue": True},
        )
        kind = str(((check.get("result") or {}).get("value")) or "")
        if kind != "function":
            raise RuntimeError("window.__renderFrame is not defined in the scene document")
        for idx in range(total_frames):
            session.call(
                "Runtime.evaluate",
                {
                    "expression": f"window.__renderFrame({idx},{fps})",
                    "returnByValue": True,
                },
            )
            shot = session.call(
                "Page.captureScreenshot",
                {
                    "format": "png",
                    "fromSurface": True,
                    "captureBeyondViewport": False,
                    "clip": {"x": 0, "y": 0, "width": width, "height": height, "scale": 1},
                },
                timeout_sec=20.0,
            )
            png = base64.b64decode(str(shot.get("data") or ""), validate=False)
            if len(png) < 32 or png[:8] != b"\x89PNG\r\n\x1a\n":
                raise RuntimeError(f"Chrome screenshot for frame {idx} was not a PNG")
            (frames_dir / f"frame_{idx + 1:05d}.png").write_bytes(png)
    finally:
        if session is not None:
            session.close()
        _stop_chrome(proc)
    mp4_path.parent.mkdir(parents=True, exist_ok=True)
    _run_cmd(mux_cmd, timeout_sec=90.0)
    sheet = mp4_path.with_name(mp4_path.stem + "_contact.jpg")
    qa = verify_rendered_video(
        mp4_path,
        expected_width=width,
        expected_height=height,
        expected_fps=fps,
        audio_mode="lavfi_ambient",
        contact_sheet_path=sheet,
        require_audio=True,
    )
    payload["qa"] = qa.to_dict()
    payload["contact_sheet"] = qa.contact_sheet_path
    payload["ok"] = bool(qa.ok)
    payload["status"] = "RENDERED" if qa.ok else "QA_FAIL"
    if not keep_frames:
        for png in frames_dir.glob("frame_*.png"):
            try:
                png.unlink()
            except OSError:
                pass
    if not qa.ok:
        raise CodeAnimationError("CODE-ANIM-QA-FAIL", "; ".join(qa.errors) or "verify_rendered_video failed")
    return payload


def hash_render_frames(
    spec: Optional[Dict[str, Any]] = None,
    *,
    frame: int = 11,
    engine: Optional[str] = None,
) -> Tuple[str, str]:
    """Render the same (frame, fps) twice in one Chrome session. Return SHA-256 hex of each PNG."""
    raw = dict(spec or {})
    if engine:
        raw["engine"] = engine
    scene = validate_scene_spec(raw)
    html_doc = build_scene_html(scene)
    probe = probe_headless_browser()
    if not probe.get("ok"):
        raise CodeAnimationError("CODE-ANIM-BROWSER-MISSING", str(probe.get("error") or "browser missing"))
    work = _scratch_root(None)
    stamp = hashlib.sha1(f"hash:{scene['engine']}:{frame}:{time.time()}".encode("utf-8")).hexdigest()[:8]
    user_data = Path.home() / ".muse7" / "tmp" / "c" / stamp
    if _is_os_tmp(user_data):
        user_data = work / f"c_{stamp}"
    if user_data.exists():
        shutil.rmtree(user_data, ignore_errors=True)
    user_data.mkdir(parents=True, exist_ok=True)
    proc: Optional[subprocess.Popen] = None
    session: Optional[_CdpSession] = None
    hashes: List[str] = []
    fps = int(scene["fps"])
    width = int(scene["width"])
    height = int(scene["height"])
    try:
        proc, session = _chrome_connect(str(probe["chrome"]), user_data, width, height)
        tree = session.call("Page.getFrameTree")
        frame_id = str(((tree.get("frameTree") or {}).get("frame") or {}).get("id") or "")
        if not frame_id:
            raise RuntimeError("Chrome Page.getFrameTree returned no frameId")
        session.call("Page.setDocumentContent", {"frameId": frame_id, "html": html_doc})
        time.sleep(0.15)
        kind = str(
            (
                (
                    session.call(
                        "Runtime.evaluate",
                        {"expression": "typeof window.__renderFrame", "returnByValue": True},
                    ).get("result")
                    or {}
                ).get("value")
            )
            or ""
        )
        if kind != "function":
            raise RuntimeError("window.__renderFrame is not defined")
        idx = max(0, int(frame))
        for _repeat in range(2):
            session.call(
                "Runtime.evaluate",
                {"expression": f"window.__renderFrame({idx},{fps})", "returnByValue": True},
            )
            shot = session.call(
                "Page.captureScreenshot",
                {
                    "format": "png",
                    "fromSurface": True,
                    "captureBeyondViewport": False,
                    "clip": {"x": 0, "y": 0, "width": width, "height": height, "scale": 1},
                },
                timeout_sec=20.0,
            )
            png = base64.b64decode(str(shot.get("data") or ""), validate=False)
            if len(png) < 32 or png[:8] != b"\x89PNG\r\n\x1a\n":
                raise RuntimeError("determinism screenshot was not a PNG")
            hashes.append(hashlib.sha256(png).hexdigest())
    finally:
        if session is not None:
            session.close()
        _stop_chrome(proc)
        shutil.rmtree(user_data, ignore_errors=True)
    if len(hashes) != 2:
        raise RuntimeError("determinism hash did not capture two frames")
    return hashes[0], hashes[1]
