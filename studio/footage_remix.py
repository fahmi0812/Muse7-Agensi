"""Real-footage remix: source moving video, slice motion beats, assemble a 9:16 V2."""
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core.config import Muse7Config, load_config
from core.factgate import FactGate
from core.resource_governor import ResourceGovernor
from core.resource_reaper import ResourceReaper
from core.taint_guard import TaintGuard, check_captcha_text, check_json_depth
from core.wave_coordinator import WaveCoordinator
from studio.contracts import ExitCode
from studio.edl_clipper import (
    MOTION_STATIC_YAVG,
    _atomic_stage_file,
    annotate_clip_packaging,
    build_extract_audio_ffmpeg_command,
    build_extract_ffmpeg_command,
    detect_scene_cut_times,
    interval_iou,
    measure_opening_motion,
    probe_source_video,
    resolve_clip_overlay_font,
    resolve_clip_sfx,
    score_window_motion,
    select_clip_hook_text,
)
from studio.episodes import now_iso
from tools.media_qa import assert_safe_media_path, verify_rendered_video
from tools.social_ops import A5_NOTE

_LOGGER = logging.getLogger(__name__)

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".m4v")
MAX_DOWNLOAD_BYTES = 80 * 1024 * 1024
YTDLP_TIMEOUT_S = 60.0
STOCK_TIMEOUT_S = 20.0
STOCK_JSON_DEPTH = 16
BEAT_MIN_SEC = 1.5
BEAT_MAX_SEC = 3.5
SCENE_THRESHOLD = 0.30
DEFAULT_FOOTAGE_DIRNAME = "footage"
PEXELS_SEARCH_URL = "https://api.pexels.com/videos/search"
PIXABAY_SEARCH_URL = "https://pixabay.com/api/videos/"
_USER_AGENT = "Muse7-FootageRemix/1.0"
_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
CAPTION_MAX_LINE_CHARS = 24
CAPTION_MAX_LINES = 3
SAFE_ZONE_REF_W = 1080
SAFE_ZONE_REF_H = 1920
SAFE_ZONE_TOP_PX = 150
SAFE_ZONE_BOTTOM_PX = 260
SAFE_ZONE_X_PX = 70
AUDIO_FADE_SEC = 0.08
AUDIO_XFADE_SEC = 0.12
LOUDNESS_JUMP_LUFS = 12.0
VISUAL_MISMATCH_CODE = "REMAKE-VISUAL-MISMATCH"
WIKIMEDIA_BLOCKED_CODE = "REMAKE-WIKIMEDIA-BLOCKED"
GENERIC_ANCHOR_CODE = "REMAKE-GENERIC-ANCHOR"
FULL_BLEED_CROP_VF = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
ROLE_DURATION_RANGE = {
    "hook": (1.6, 2.2),
    "escalation": (1.8, 2.6),
    "reveal": (2.2, 3.0),
}
_HOOK_ROLE_RE = re.compile(r"\b(?:hook|open|cold[\s_-]?open|opening)\b", re.IGNORECASE)
_REVEAL_ROLE_RE = re.compile(
    r"\b(?:payoff|reveal|twist|punch(?:line)?|close|ending|cta|result|culprit)\b",
    re.IGNORECASE,
)
_GENERIC_ANCHOR_TOKS = frozenset(
    {
        "cat",
        "cats",
        "kucing",
        "dog",
        "dogs",
        "anjing",
        "video",
        "clip",
        "clips",
        "footage",
        "broll",
        "b_roll",
        "stock",
        "animal",
        "pet",
        "file",
        "media",
        "hello",
        "hi",
    }
)
_SPECIFIC_VISUAL_TOKS = frozenset(
    {
        "fisheye",
        "closeup",
        "white",
        "background",
        "hands",
        "cartoon",
        "overlay",
        "bowl",
        "empty",
        "kittens",
        "running",
        "masked",
        "studio",
        "waving",
    }
)
_ABSTRACT_ANCHOR_TOKS = frozenset(
    {
        "timing",
        "komedi",
        "comedy",
        "energy",
        "charm",
        "hook",
        "tension",
        "viral",
        "jiwa",
        "raw",
        "formula",
        "trendradar",
        "audience",
        "scene",
        "story",
        "short",
        "video",
        "remake",
        "sketch",
        "sketsa",
        "visual",
        "beat",
        "motion",
        "camera",
        "opening",
        "directive",
        "standard",
        "natural",
        "scene",
        "audio",
        "neutral",
    }
)
_CLASSIFICATION_ANCHOR_SKIP = frozenset(
    {
        "standard",
        "closeup",
        "real_room",
        "outdoor",
        "masked_clean",
        "real_world_single_shot",
        "real_world_multi_clip",
        "talking_head",
        "animation_2d_3d",
        "stylized_meme_composite",
        "natural_clip_audio",
        "voiceover",
        "natural",
        "clip",
        "audio",
        "scene",
        "neutral",
        "cute_wholesome",
        "funny_absurd",
        "dramatic",
        "tense",
    }
)
_WIKIMEDIA_RE = re.compile(r"wikimedia|commons\.wikimedia|upload\.wikimedia", re.IGNORECASE)
HttpGet = Callable[[str, Dict[str, str]], bytes]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise urllib.error.HTTPError(req.full_url, code, "Redirects are disabled", headers, fp)


def _redact(text: Any) -> str:
    out = str(text or "")
    for env_name in ("PEXELS_API_KEY", "PIXABAY_API_KEY", "MONID_API_KEY"):
        secret = str(os.environ.get(env_name) or "").strip()
        if not secret:
            continue
        out = out.replace(secret, "[REDACTED]")
        out = out.replace(urllib.parse.quote(secret, safe=""), "[REDACTED]")
    return out


def _env_key(name: str) -> str:
    return str(os.environ.get(name) or "").strip()


def stock_api_status() -> Dict[str, Any]:
    """Report Pexels/Pixabay availability without echoing keys."""
    pexels_on = bool(_env_key("PEXELS_API_KEY"))
    pixabay_on = bool(_env_key("PIXABAY_API_KEY"))
    return {
        "pexels": {
            "status": "ready" if pexels_on else "skipped",
            "configured": pexels_on,
            "reason": None if pexels_on else "PEXELS_API_KEY unset",
        },
        "pixabay": {
            "status": "ready" if pixabay_on else "skipped",
            "configured": pixabay_on,
            "reason": None if pixabay_on else "PIXABAY_API_KEY unset",
        },
    }


def validate_download_url(url: str) -> str:
    """Safe http(s) URL: no credentials, no traversal, TaintGuard + CAPTCHA scrub."""
    raw = " ".join(str(url or "").split()).strip()
    if not raw:
        raise ValueError("Download URL is empty")
    guard = TaintGuard()
    cleaned, hits = guard.scrub_untrusted_text(raw)
    if hits:
        raise ValueError(f"Unsafe URL blocked by TaintGuard: {', '.join(hits)}")
    check_captcha_text(cleaned)
    if not _URL_RE.match(cleaned):
        raise ValueError("Download URL must be http(s)")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.username or parsed.password or ".." in parsed.path:
        raise ValueError("Download URL failed safety checks")
    if not (parsed.hostname or "").strip():
        raise ValueError("Download URL host is missing")
    return cleaned


def default_footage_dir() -> Path:
    return Path.home() / "workspace" / DEFAULT_FOOTAGE_DIRNAME


def _safe_local_path(path: Path, *, allow_dir: bool = False) -> Path:
    raw = Path(path)
    raw_str = str(raw)
    if not raw_str.strip() or "\x00" in raw_str or raw_str.lstrip().startswith("-"):
        raise ValueError(f"Invalid local path: {raw_str!r}")
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw_str):
        raise ValueError(f"Non-local URL rejected: {raw_str!r}")
    resolved = raw.expanduser().resolve(strict=False)
    if allow_dir:
        from core.taint_guard import check_sensitive_path

        check_sensitive_path(resolved, label="footage path")
        return resolved
    return assert_safe_media_path(resolved)


def collect_local_videos(path: Path) -> List[Path]:
    """Collect local MP4/MOV/MKV/WebM files from a file or one-level directory."""
    target = _safe_local_path(Path(path), allow_dir=True)
    found: List[Path] = []
    if target.is_file():
        if target.suffix.lower() not in VIDEO_EXTS:
            raise ValueError(f"Unsupported video extension: {target.suffix}")
        found.append(assert_safe_media_path(target))
        return found
    if not target.is_dir():
        raise FileNotFoundError(f"Footage path not found: {target}")
    for child in sorted(target.iterdir()):
        if not child.is_file() or child.name.startswith("."):
            continue
        if child.suffix.lower() not in VIDEO_EXTS:
            continue
        found.append(assert_safe_media_path(child))
    return found


def ytdlp_status(which: Any = shutil.which) -> Dict[str, Any]:
    path = which("yt-dlp") if callable(which) else None
    if path:
        return {"status": "ready", "configured": True, "path": str(path)}
    return {
        "status": "skipped",
        "configured": False,
        "reason": "yt-dlp not found",
        "fallback": "local_or_stock",
    }


def download_url_via_ytdlp(
    url: str,
    dest_dir: Path,
    *,
    which: Any = shutil.which,
    runner: Any = subprocess.run,
    timeout_sec: float = YTDLP_TIMEOUT_S,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
) -> Dict[str, Any]:
    """Download one URL with yt-dlp. Missing binary or blocked hosts degrade cleanly."""
    clean = validate_download_url(url)
    status = ytdlp_status(which=which)
    if status["status"] != "ready":
        return {**status, "url_host": urllib.parse.urlparse(clean).hostname, "path": None}
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    out_tmpl = str(dest / "%(id)s.%(ext)s")
    mb = max(1, int(max_bytes / (1024 * 1024)))
    cmd = [
        str(status["path"]),
        "--no-playlist",
        "--no-mtime",
        "--restrict-filenames",
        "--socket-timeout",
        "20",
        "--retries",
        "2",
        "--max-filesize",
        f"{mb}M",
        "-f",
        "bv*[height<=720]+ba/b[height<=720]/b",
        "-o",
        out_tmpl,
        "--",
        clean,
    ]
    try:
        proc = runner(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=float(timeout_sec),
        )
        rc = int(getattr(proc, "returncode", 1) or 0)
        stderr = _redact(getattr(proc, "stderr", "") or "")
    except subprocess.TimeoutExpired:
        return {
            "status": "error",
            "configured": True,
            "error": f"yt-dlp timed out after {timeout_sec:.0f}s",
            "fallback": "local_or_stock",
            "path": None,
        }
    except (OSError, ValueError) as exc:
        return {
            "status": "error",
            "configured": True,
            "error": _redact(exc),
            "fallback": "local_or_stock",
            "path": None,
        }
    if rc != 0:
        return {
            "status": "error",
            "configured": True,
            "error": stderr.strip() or f"yt-dlp exited {rc}",
            "fallback": "local_or_stock",
            "path": None,
        }
    videos = [p for p in dest.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
    if not videos:
        return {
            "status": "error",
            "configured": True,
            "error": "yt-dlp produced no video file",
            "fallback": "local_or_stock",
            "path": None,
        }
    chosen = max(videos, key=lambda p: p.stat().st_mtime)
    if chosen.stat().st_size > max_bytes:
        chosen.unlink(missing_ok=True)
        return {
            "status": "error",
            "configured": True,
            "error": f"Downloaded file exceeds {mb} MiB cap",
            "fallback": "local_or_stock",
            "path": None,
        }
    return {
        "status": "ok",
        "configured": True,
        "path": str(assert_safe_media_path(chosen)),
        "fallback": None,
    }


def _http_get(url: str, headers: Dict[str, str], *, timeout_s: float = STOCK_TIMEOUT_S) -> bytes:
    req = urllib.request.Request(url, method="GET", headers=headers)
    opener = urllib.request.build_opener(_NoRedirectHandler)
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            chunks: List[bytes] = []
            total = 0
            while True:
                chunk = resp.read(16384)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise OSError("Download exceeds size cap")
            return b"".join(chunks)
    except urllib.error.HTTPError as exc:
        fp = getattr(exc, "fp", None)
        if fp is not None:
            try:
                fp.close()
            except OSError as close_exc:
                _LOGGER.debug("HTTPError fp close failed: %s", close_exc)
        raise OSError(_redact(f"HTTP fetch failed: {exc}")) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise OSError(_redact(f"HTTP fetch failed: {exc}")) from None


def _keywords_from_plan(plan: Optional[Dict[str, Any]], query: str = "") -> List[str]:
    v2 = plan.get("original_v2") if isinstance(plan, dict) and isinstance(plan.get("original_v2"), dict) else {}
    blob = " ".join(
        [
            query,
            str(v2.get("title") or ""),
            str(v2.get("hook") or ""),
            str(v2.get("premise") or ""),
            " ".join(str(x) for x in (v2.get("structure") or [])),
            " ".join(str(x) for x in (v2.get("script_lines") or [])),
        ]
    ).lower()
    toks = [t for t in _TOKEN_RE.findall(blob) if t not in {"the", "and", "for", "with", "this"}]
    uniq: List[str] = []
    seen = set()
    for tok in toks:
        if tok in seen:
            continue
        seen.add(tok)
        uniq.append(tok)
        if len(uniq) >= 6:
            break
    return uniq or ["broll", "motion"]


def _write_bytes(dest: Path, payload: bytes) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(payload)
    return dest


def _pick_pexels_mp4(item: Dict[str, Any]) -> Optional[str]:
    files = item.get("video_files") if isinstance(item.get("video_files"), list) else []
    ranked: List[Tuple[int, str]] = []
    for vf in files:
        if not isinstance(vf, dict):
            continue
        link = str(vf.get("link") or "").strip()
        if not link.lower().endswith(".mp4") and "mp4" not in str(vf.get("file_type") or "").lower():
            if not link:
                continue
        height = int(vf.get("height") or 0)
        ranked.append((height if height else 9999, link))
    ranked.sort()
    for height, link in ranked:
        if 240 <= height <= 720 or height == 9999:
            return link
    return ranked[0][1] if ranked else None


def _pick_pixabay_mp4(item: Dict[str, Any]) -> Optional[str]:
    videos = item.get("videos") if isinstance(item.get("videos"), dict) else {}
    for key in ("tiny", "small", "medium"):
        block = videos.get(key) if isinstance(videos.get(key), dict) else {}
        url = str(block.get("url") or "").strip()
        if url:
            return url
    return None


def search_stock_videos(
    keywords: Sequence[str],
    dest_dir: Path,
    *,
    http_get: Optional[HttpGet] = None,
    max_clips: int = 2,
) -> Dict[str, Any]:
    """Download short stock MP4s. Missing keys report skipped and never echo secrets."""
    status = stock_api_status()
    getter = http_get or (lambda url, headers: _http_get(url, headers))
    query = " ".join(str(k) for k in keywords if str(k).strip()) or "broll"
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    clips: List[Dict[str, Any]] = []
    reports: Dict[str, Any] = {"pexels": dict(status["pexels"]), "pixabay": dict(status["pixabay"])}

    def _one(provider: str, url: str, headers: Dict[str, str], picker: Any, items_key: str) -> None:
        if reports[provider]["status"] != "ready":
            return
        try:
            raw = getter(url, headers)
            text = raw.decode("utf-8", errors="replace")
            check_captcha_text(text)
            check_json_depth(text, max_depth=STOCK_JSON_DEPTH)
            parsed = json.loads(text)
        except (OSError, ValueError, UnicodeError) as exc:
            reports[provider] = {
                "status": "error",
                "configured": True,
                "error": _redact(exc),
            }
            return
        items = parsed.get(items_key) if isinstance(parsed, dict) else []
        if not isinstance(items, list):
            items = []
        reports[provider]["status"] = "ok"
        for item in items:
            if not isinstance(item, dict) or len(clips) >= max_clips:
                break
            link = picker(item)
            if not link:
                continue
            try:
                clean = validate_download_url(link)
                payload = getter(clean, {"User-Agent": _USER_AGENT})
            except (OSError, ValueError) as exc:
                reports[provider]["error"] = _redact(exc)
                continue
            out = dest / f"{provider}_{len(clips) + 1}.mp4"
            _write_bytes(out, payload)
            if out.stat().st_size == 0:
                out.unlink(missing_ok=True)
                continue
            clips.append({"provider": provider, "path": str(assert_safe_media_path(out))})

    pexels_key = _env_key("PEXELS_API_KEY")
    if pexels_key:
        pexels_url = PEXELS_SEARCH_URL + "?" + urllib.parse.urlencode({"query": query, "per_page": 3})
        _one("pexels", pexels_url, {"User-Agent": _USER_AGENT, "Authorization": pexels_key}, _pick_pexels_mp4, "videos")
    pixabay_key = _env_key("PIXABAY_API_KEY")
    if pixabay_key and len(clips) < max_clips:
        pix_url = PIXABAY_SEARCH_URL + "?" + urllib.parse.urlencode(
            {"key": pixabay_key, "q": query, "per_page": 3}
        )
        _one("pixabay", pix_url, {"User-Agent": _USER_AGENT}, _pick_pixabay_mp4, "hits")
    return {"ok": True, "query": query, "clips": clips, "providers": reports}


def source_footage(
    *,
    url: Optional[str] = None,
    source_videos: Optional[Sequence[Path]] = None,
    footage_dir: Optional[Path] = None,
    plan: Optional[Dict[str, Any]] = None,
    query: str = "",
    work_dir: Path,
    use_stock: bool = True,
    ytdlp_runner: Any = subprocess.run,
    ytdlp_which: Any = shutil.which,
    stock_http_get: Optional[HttpGet] = None,
    allow_wikimedia_broll: bool = False,
) -> Dict[str, Any]:
    """Collect combinable footage from URL, local files/dir, and optional stock APIs."""
    videos: List[Dict[str, Any]] = []
    notes: List[Dict[str, Any]] = []
    if url:
        if _WIKIMEDIA_RE.search(str(url)) and not allow_wikimedia_broll:
            raise RuntimeError(
                f"{WIKIMEDIA_BLOCKED_CODE}: Wikimedia/Commons URLs are blocked by default. "
                "Pass --allow-wikimedia-broll only as an explicit user override."
            )
        ytd = download_url_via_ytdlp(url, work_dir / "ytdlp", which=ytdlp_which, runner=ytdlp_runner)
        notes.append({"kind": "ytdlp", **{k: v for k, v in ytd.items() if k != "path" or ytd.get("path")}})
        if ytd.get("path"):
            videos.append({"kind": "ytdlp", "path": ytd["path"]})
    paths: List[Path] = []
    for raw in source_videos or []:
        paths.extend(collect_local_videos(Path(raw)))
    if footage_dir is not None:
        paths.extend(collect_local_videos(Path(footage_dir)))
    elif not paths and not url:
        default_dir = default_footage_dir()
        if default_dir.is_dir():
            try:
                paths.extend(collect_local_videos(default_dir))
            except (ValueError, FileNotFoundError, PermissionError) as exc:
                _LOGGER.debug("Default footage dir skipped: %s", exc)
    seen = set()
    for p in paths:
        key = str(p)
        if key in seen:
            continue
        seen.add(key)
        if _WIKIMEDIA_RE.search(key) and not allow_wikimedia_broll:
            raise RuntimeError(
                f"{WIKIMEDIA_BLOCKED_CODE}: Wikimedia/Commons clips are blocked by default. "
                "Pass --allow-wikimedia-broll only as an explicit user override."
            )
        videos.append({"kind": "local", "path": key})
    stock: Dict[str, Any] = {"clips": [], "providers": stock_api_status()}
    if use_stock:
        stock = search_stock_videos(
            _keywords_from_plan(plan, query),
            work_dir / "stock",
            http_get=stock_http_get,
        )
        for clip in stock.get("clips") or []:
            videos.append({"kind": "stock", "path": clip["path"], "provider": clip.get("provider")})
    return {
        "ok": True,
        "videos": videos,
        "ytdlp": notes[0] if notes else ytdlp_status(which=ytdlp_which),
        "stock": stock,
        "count": len(videos),
    }


def wrap_caption_lines(
    text: str,
    max_chars: int = CAPTION_MAX_LINE_CHARS,
    max_lines: int = CAPTION_MAX_LINES,
) -> List[str]:
    """Wrap hook/beat text to TikTok-safe line lengths (default 24 chars, 3 lines)."""
    words = " ".join(str(text or "").split()).split()
    if not words:
        return []
    lines: List[str] = []
    cur: List[str] = []
    limit = max(8, int(max_chars))
    for word in words:
        chunk = word if len(word) <= limit else word[:limit]
        cand = " ".join(cur + [chunk]) if cur else chunk
        if cur and len(cand) > limit:
            lines.append(" ".join(cur))
            cur = [chunk]
            if len(lines) >= max_lines:
                break
        else:
            cur = cur + [chunk]
    if cur and len(lines) < max_lines:
        lines.append(" ".join(cur))
    return [ln for ln in lines[:max_lines] if ln]


def tiktok_safe_zone(width: int, height: int) -> Dict[str, int]:
    """9:16 TikTok/Reels safe margins scaled from 1080x1920 (150/260/70)."""
    w = max(1, int(width))
    h = max(1, int(height))
    sx = w / float(SAFE_ZONE_REF_W)
    sy = h / float(SAFE_ZONE_REF_H)
    return {
        "margin_top": max(1, int(round(SAFE_ZONE_TOP_PX * sy))),
        "margin_bottom": max(1, int(round(SAFE_ZONE_BOTTOM_PX * sy))),
        "margin_x": max(1, int(round(SAFE_ZONE_X_PX * sx))),
        "width": w,
        "height": h,
    }


def clamp_caption_fontsize(width: int, height: int, n_lines: int, margin_x: int) -> int:
    usable_w = max(40, int(width) - 2 * int(margin_x))
    by_width = int(usable_w / max(8.0, CAPTION_MAX_LINE_CHARS * 0.55))
    by_height = int((int(height) * 0.18) / max(1, int(n_lines)))
    return max(22, min(56, by_width, by_height))


def beat_role_for_label(label: str, index: int, n_beats: int) -> str:
    blob = str(label or "")
    if index == 0 or _HOOK_ROLE_RE.search(blob):
        return "hook"
    if _REVEAL_ROLE_RE.search(blob) or index == max(0, int(n_beats) - 1):
        return "reveal"
    return "escalation"


def _anchor_id(text: str) -> str:
    toks = [t for t in _TOKEN_RE.findall(str(text or "").lower()) if t not in {"the", "and", "for", "with", "this"}]
    if not toks:
        return ""
    return "_".join(toks[:4])[:48]


def _is_concrete_anchor(anchor_id: str) -> bool:
    toks = [t for t in str(anchor_id or "").split("_") if t]
    if not toks:
        return False
    if all(t in _ABSTRACT_ANCHOR_TOKS or len(t) < 3 for t in toks):
        return False
    return any(t not in _ABSTRACT_ANCHOR_TOKS and len(t) >= 3 for t in toks)


def _is_specific_visual_anchor(anchor_id: str) -> bool:
    """Reject single generic words (cat/video/clip/footage/broll) as coverage 1.0."""
    toks = [t for t in str(anchor_id or "").split("_") if t and len(t) >= 3]
    if not toks:
        return False
    useful = [t for t in toks if t not in _ABSTRACT_ANCHOR_TOKS and t not in _GENERIC_ANCHOR_TOKS]
    if not useful:
        return False
    if any(t in _SPECIFIC_VISUAL_TOKS for t in toks):
        return True
    return len(useful) >= 2 or (len(useful) == 1 and len(useful[0]) >= 6)


def extract_visual_anchors(plan: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Collect per-beat visual_anchors from V2, preserve_core, and script."""
    plan_d = plan if isinstance(plan, dict) else {}
    v2 = plan_d.get("original_v2") if isinstance(plan_d.get("original_v2"), dict) else {}
    found: List[Dict[str, Any]] = []
    seen = set()

    def _add(raw: Any, *, required: bool, beat_index: Optional[int] = None, source: str) -> None:
        if isinstance(raw, (list, tuple)):
            for item in raw:
                _add(item, required=required, beat_index=beat_index, source=source)
            return
        aid = _anchor_id(raw)
        if not aid or aid in seen:
            return
        seen.add(aid)
        found.append(
            {
                "id": aid,
                "required": bool(required) and _is_concrete_anchor(aid),
                "beat_index": beat_index,
                "source": source,
            }
        )

    explicit = v2.get("visual_anchors")
    if explicit:
        _add(explicit, required=True, source="v2")
    beats = v2.get("beats") if isinstance(v2.get("beats"), list) else []
    for idx, beat in enumerate(beats):
        if not isinstance(beat, dict):
            continue
        _add(beat.get("visual_anchors"), required=True, beat_index=idx, source="beat")
    pc = plan_d.get("preserve_core") if isinstance(plan_d.get("preserve_core"), dict) else {}
    user_locked = bool(plan_d.get("preserve_core_user_supplied"))
    for item in pc.get("elements") or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "")
        required = user_locked or kind in {"visual_beat", "sacred", "object"}
        _add(item.get("text"), required=required, source="preserve_core")
    _add(v2.get("hook"), required=False, source="hook")
    _add(v2.get("script_lines"), required=False, source="script")
    return found


def attach_plan_visual_beats(
    plan: Dict[str, Any],
    *,
    user_preserve: bool = False,
    source_visual_spec: Optional[Dict[str, Any]] = None,
    remake_fidelity: Optional[str] = None,
) -> Dict[str, Any]:
    """Stamp role + visual_anchors onto original_v2 beats (planner side)."""
    out = dict(plan)
    v2 = dict(out.get("original_v2") if isinstance(out.get("original_v2"), dict) else {})
    structure = list(v2.get("structure") or [])
    n = len(structure) if structure else 4
    n = max(3, min(8, n))
    if not structure:
        structure = ["hook", "escalation", "reveal"] + ["beat"] * max(0, n - 3)
        structure = structure[:n]
    if user_preserve:
        out["preserve_core_user_supplied"] = True
    if source_visual_spec is not None:
        out["source_visual_spec"] = source_visual_spec
    if remake_fidelity:
        out["remake_fidelity"] = remake_fidelity
    out["original_v2"] = v2
    spec = source_visual_spec if isinstance(source_visual_spec, dict) else out.get("source_visual_spec")
    fidelity = str(remake_fidelity or out.get("remake_fidelity") or "")
    if isinstance(spec, dict) and spec.get("source_visual_verified") and fidelity != "loose_formula":
        spec_ids: List[str] = []
        extra = list(spec.get("overlay_props") or [])
        lens = str(spec.get("camera_lens") or "")
        bg = str(spec.get("background_type") or "")
        if "fisheye" in lens:
            extra.append(lens)
        if bg in ("solid_white", "masked_clean"):
            extra.append(bg)
        for raw in list(spec.get("visual_anchors") or []) + extra:
            aid = _anchor_id(raw)
            if not aid or aid in spec_ids or aid in _CLASSIFICATION_ANCHOR_SKIP:
                continue
            toks = {t for t in aid.split("_") if t}
            if toks and toks <= _CLASSIFICATION_ANCHOR_SKIP:
                continue
            if _is_specific_visual_anchor(aid):
                spec_ids.append(aid)
        if spec_ids:
            existing = list(v2.get("visual_anchors") or [])
            v2["visual_anchors"] = list(dict.fromkeys([_anchor_id(x) or str(x) for x in existing] + spec_ids))
            out["original_v2"] = v2
    anchors = extract_visual_anchors(out)
    required_ids = [a["id"] for a in anchors if a.get("required") and _is_specific_visual_anchor(a["id"])]
    if not required_ids:
        required_ids = [a["id"] for a in anchors if a.get("required")]
    beats: List[Dict[str, Any]] = []
    existing = v2.get("beats") if isinstance(v2.get("beats"), list) else []
    for idx, label in enumerate(structure[:n]):
        prev = existing[idx] if idx < len(existing) and isinstance(existing[idx], dict) else {}
        role = str(prev.get("role") or beat_role_for_label(str(label), idx, n))
        local = [str(x) for x in (prev.get("visual_anchors") or []) if str(x).strip()]
        if not local and required_ids:
            local = [required_ids[idx % len(required_ids)]]
        beats.append(
            {
                "id": str(prev.get("id") or f"b{idx + 1}"),
                "label": str(label),
                "role": role,
                "visual_anchors": local,
            }
        )
    v2["beats"] = beats
    if required_ids:
        v2["visual_anchors"] = required_ids
    out["original_v2"] = v2
    return out


def _clip_match_blob(clip: Dict[str, Any]) -> str:
    path = str(clip.get("path") or "")
    stem = Path(path).stem if path else ""
    parts = [
        path,
        stem,
        str(clip.get("title") or ""),
        str(clip.get("kind") or ""),
        str(clip.get("provider") or ""),
        str(clip.get("url") or ""),
        " ".join(str(t) for t in (clip.get("tags") or [])),
        " ".join(str(t) for t in (clip.get("matched_anchors") or [])),
        str((clip.get("metadata") or {}) if isinstance(clip.get("metadata"), dict) else ""),
    ]
    return " ".join(parts).lower()


def _looks_wikimedia_dump(clip: Dict[str, Any]) -> bool:
    return bool(_WIKIMEDIA_RE.search(_clip_match_blob(clip)))


def _clip_map_hits(clip: Dict[str, Any], clip_map: Optional[Dict[str, Any]]) -> List[str]:
    if not isinstance(clip_map, dict):
        return []
    blob = _clip_match_blob(clip)
    stem = Path(str(clip.get("path") or "")).stem.lower()
    hits: List[str] = []
    for key, raw_val in clip_map.items():
        key_s = str(key or "").strip().lower()
        vals: List[str]
        if isinstance(raw_val, (list, tuple)):
            vals = [str(v).strip().lower() for v in raw_val if str(v).strip()]
        else:
            vals = [str(raw_val).strip().lower()] if str(raw_val).strip() else []
        # Mapping may be clip->anchors or anchor->clips.
        if key_s and (key_s in blob or key_s in stem or stem in key_s or Path(key_s).stem == stem):
            hits.extend(vals or [key_s])
        for val in vals:
            if val and (val in blob or val in stem or stem in val or Path(val).stem == stem):
                hits.append(key_s or val)
    uniq: List[str] = []
    seen = set()
    for hit in hits:
        aid = _anchor_id(hit) or hit
        if aid and aid not in seen:
            seen.add(aid)
            uniq.append(aid)
    return uniq


def clip_matched_anchors(
    clip: Dict[str, Any],
    anchors: Sequence[str],
    clip_map: Optional[Dict[str, Any]] = None,
) -> List[str]:
    blob = _clip_match_blob(clip)
    mapped = set(_clip_map_hits(clip, clip_map))
    hits: List[str] = []
    for raw in anchors:
        aid = _anchor_id(raw) or str(raw).strip().lower()
        if not aid:
            continue
        toks = [t for t in aid.split("_") if t and t not in _ABSTRACT_ANCHOR_TOKS]
        if aid in mapped or aid.replace("_", " ") in blob or aid in blob.replace("-", "_"):
            hits.append(aid)
            continue
        if toks and all(tok in blob for tok in toks):
            hits.append(aid)
    return hits


def evaluate_visual_relevance(
    plan: Optional[Dict[str, Any]],
    clips: Sequence[Dict[str, Any]],
    *,
    clip_map: Optional[Dict[str, Any]] = None,
    allow_unmatched_broll: bool = False,
    allow_wikimedia_broll: bool = False,
    stock_status: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fail-closed coverage of required visual_anchors against candidate footage."""
    anchors_meta = extract_visual_anchors(plan)
    required = [a["id"] for a in anchors_meta if a.get("required")]
    v2 = plan.get("original_v2") if isinstance(plan, dict) and isinstance(plan.get("original_v2"), dict) else {}
    explicit = [_anchor_id(x) for x in (v2.get("visual_anchors") or []) if _anchor_id(x)]
    if explicit:
        required = list(dict.fromkeys(explicit + required))
    wiki_clips = [c for c in clips if isinstance(c, dict) and _looks_wikimedia_dump(c)]
    allow_wiki = bool(allow_wikimedia_broll)
    if wiki_clips and not allow_wiki:
        error = (
            f"{WIKIMEDIA_BLOCKED_CODE}: Wikimedia/Commons clips are blocked by default. "
            "Ask for matching local/yt-dlp footage, Pexels/Pixabay keys, or Seedance 2.6. "
            "Pass --allow-wikimedia-broll only as an explicit user override."
        )
        return {
            "ok": False,
            "passed": False,
            "code": WIKIMEDIA_BLOCKED_CODE,
            "error": error,
            "required_anchors": required,
            "covered_anchors": [],
            "missing_anchors": list(required),
            "visual_anchor_coverage": 0.0,
            "clips": [{"path": str(c.get("path") or ""), "wikimedia": True} for c in wiki_clips],
            "allow_unmatched_broll": bool(allow_unmatched_broll),
            "wikimedia_clips": len(wiki_clips),
            "generic_anchor_rejected": False,
        }
    if wiki_clips and not required:
        required = ["matched_story_beat"]
    matched_by_anchor: Dict[str, List[str]] = {a: [] for a in required}
    per_clip: List[Dict[str, Any]] = []
    for clip in clips:
        if not isinstance(clip, dict):
            continue
        hits = clip_matched_anchors(clip, required, clip_map=clip_map) if required else []
        if required == ["matched_story_beat"] and hits:
            hits = ["matched_story_beat"]
        elif required == ["matched_story_beat"]:
            hits = []
        path = str(clip.get("path") or "")
        for hit in hits:
            matched_by_anchor.setdefault(hit, []).append(path)
        per_clip.append({"path": path, "matched_anchors": hits, "wikimedia": _looks_wikimedia_dump(clip)})
    covered = [a for a in required if matched_by_anchor.get(a)]
    missing = [a for a in required if a not in covered]
    specific_required = [a for a in required if _is_specific_visual_anchor(a)]
    generic_only = bool(required) and not specific_required
    coverage = (float(len(covered)) / float(len(required))) if required else 1.0
    if generic_only:
        coverage = 0.0
    stock = stock_status if isinstance(stock_status, dict) else {}
    pexels_off = str((stock.get("pexels") or {}).get("status") or "") in {"skipped", ""}
    pixabay_off = str((stock.get("pixabay") or {}).get("status") or "") in {"skipped", ""}
    passed = True
    error = ""
    if generic_only:
        passed = False
        error = (
            f"{GENERIC_ANCHOR_CODE}: generic single-word anchors "
            f"({', '.join(required)}) cannot score visual_anchor_coverage=1.0. "
            "Require subject+action/setting anchors from source_visual_spec "
            "(e.g. fisheye_closeup, white_background, waving_2d_hands)."
        )
    elif required and missing and not allow_unmatched_broll:
        passed = False
        error = (
            f"{VISUAL_MISMATCH_CODE}: footage does not cover required visual_anchors "
            f"(missing: {', '.join(missing)}). "
            "Supply matching local footage or a yt-dlp source URL, configure "
            "PEXELS_API_KEY / PIXABAY_API_KEY, or switch to external full-motion AI "
            "(Seedance 2.6). Never dump unrelated Wikimedia Commons clips when stock "
            "API keys are missing. Pass --allow-unmatched-broll only as an explicit override."
        )
        if pexels_off and pixabay_off:
            error += " Stock APIs are currently skipped (keys unset)."
    return {
        "ok": passed,
        "passed": passed,
        "code": None if passed else (GENERIC_ANCHOR_CODE if generic_only else VISUAL_MISMATCH_CODE),
        "error": error,
        "required_anchors": required,
        "covered_anchors": covered,
        "missing_anchors": missing,
        "visual_anchor_coverage": round(coverage, 3),
        "clips": per_clip,
        "allow_unmatched_broll": bool(allow_unmatched_broll),
        "wikimedia_clips": len(wiki_clips),
        "generic_anchor_rejected": bool(generic_only),
    }


def build_remake_ass(
    *,
    width: int,
    height: int,
    duration_sec: float,
    hook_lines: Sequence[str],
    beat_lines: Sequence[str],
    out_path: Path,
    font_name: str = "DejaVu Sans",
    pop_hook: bool = True,
) -> Path:
    """Write TikTok/Reels safe-zone ASS with fade + optional hook scale pop."""
    from studio.ffmpeg_renderer import _format_ass_time, _hex_to_ass_color, escape_ass_text

    zone = tiktok_safe_zone(width, height)
    n_lines = max(1, len(hook_lines), len(beat_lines))
    font_size = clamp_caption_fontsize(width, height, n_lines, zone["margin_x"])
    primary = _hex_to_ass_color("#FFFFFF", 1.0)
    outline = _hex_to_ass_color("#000000", 0.55)
    back = _hex_to_ass_color("#000000", 0.42)
    dur = max(0.2, float(duration_sec))
    hook_end = min(dur, 2.2) if hook_lines else 0.0
    beat_start = 0.12 if not hook_lines else min(dur, max(0.35, hook_end * 0.45))
    hook_text = "\\N".join(escape_ass_text(str(x)) for x in hook_lines if str(x).strip())
    beat_text = "\\N".join(escape_ass_text(str(x)) for x in beat_lines if str(x).strip())
    hook_tags = r"{\fad(90,60)"
    if pop_hook:
        hook_tags += r"\t(0,110,\fscx108\fscy108)\t(110,200,\fscx100\fscy100)"
    hook_tags += "}"
    beat_tags = r"{\fad(90,60)}"
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {int(width)}",
        f"PlayResY: {int(height)}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Hook,{font_name},{font_size},{primary},{primary},{outline},{back},"
        f"1,0,0,0,100,100,0,0,3,2,2,8,{zone['margin_x']},{zone['margin_x']},{zone['margin_top']},1",
        f"Style: Beat,{font_name},{max(20, font_size - 4)},{primary},{primary},{outline},{back},"
        f"1,0,0,0,100,100,0,0,3,2,2,2,{zone['margin_x']},{zone['margin_x']},{zone['margin_bottom']},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if hook_text:
        lines.append(
            f"Dialogue: 0,{_format_ass_time(0.0)},{_format_ass_time(hook_end)},Hook,,0,0,0,,{hook_tags}{hook_text}"
        )
    if beat_text:
        lines.append(
            f"Dialogue: 0,{_format_ass_time(beat_start)},{_format_ass_time(dur)},Beat,,0,0,0,,{beat_tags}{beat_text}"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def _uniform_windows(duration_sec: float) -> List[Tuple[float, float]]:
    dur = max(0.0, float(duration_sec))
    windows: List[Tuple[float, float]] = []
    hop = 1.0
    t = 0.0
    while t + BEAT_MIN_SEC <= dur + 0.01:
        end = min(dur, t + BEAT_MAX_SEC)
        if end - t >= BEAT_MIN_SEC - 0.05:
            windows.append((round(t, 3), round(end, 3)))
        t += hop
    if not windows and dur > 0.4:
        windows.append((0.0, round(dur, 3)))
    return windows


def _windows_from_cuts(duration_sec: float, cuts: List[float]) -> List[Tuple[float, float]]:
    bounds = [0.0] + list(cuts) + [float(duration_sec)]
    windows: List[Tuple[float, float]] = []
    for i in range(len(bounds) - 1):
        start = float(bounds[i])
        end = float(bounds[i + 1])
        span = end - start
        if span < BEAT_MIN_SEC:
            continue
        if span <= BEAT_MAX_SEC + 0.05:
            windows.append((round(start, 3), round(end, 3)))
            continue
        t = start
        while t + BEAT_MIN_SEC <= end + 0.01:
            w_end = min(end, t + BEAT_MAX_SEC)
            if w_end - t >= BEAT_MIN_SEC - 0.05:
                windows.append((round(t, 3), round(w_end, 3)))
            t += 1.2
    return windows or _uniform_windows(duration_sec)


def slice_moving_beats(
    videos: Sequence[Dict[str, Any]],
    *,
    top_k: int = 6,
    coordinator: Optional[WaveCoordinator] = None,
) -> List[Dict[str, Any]]:
    """Scene-detect each source, score 1.5-3.5s windows, prefer real inter-frame motion."""
    raw: List[Dict[str, Any]] = []
    for item in videos:
        if not isinstance(item, dict):
            continue
        path = Path(str(item.get("path") or ""))
        if not path.is_file():
            continue
        safe = assert_safe_media_path(path)
        probe = probe_source_video(safe)
        dur = float(probe.get("duration_sec") or 0.0)
        cuts = detect_scene_cut_times(safe, dur, threshold=SCENE_THRESHOLD, coordinator=coordinator)
        fallback = "uniform" if len(cuts) < 2 else "scene"
        windows = _uniform_windows(dur) if fallback == "uniform" else _windows_from_cuts(dur, cuts)
        for start, end in windows:
            win_dur = max(0.4, end - start)
            motion = measure_opening_motion(safe, start, window_sec=min(3.0, win_dur), coordinator=coordinator)
            score = float(motion.get("mean_yavg") or score_window_motion(safe, start, win_dur, coordinator=coordinator))
            raw.append(
                {
                    "path": str(safe),
                    "kind": str(item.get("kind") or "local"),
                    "start_sec": start,
                    "end_sec": end,
                    "duration_sec": round(win_dur, 3),
                    "motion_score": round(score, 5),
                    "is_static": bool(motion.get("is_static") or score < MOTION_STATIC_YAVG),
                    "opening_motion": motion,
                    "cut_mode": fallback,
                    "scene_cuts": len(cuts),
                    "probe": probe,
                }
            )
    moving = [w for w in raw if not w["is_static"]]
    pool = moving if moving else raw
    pool.sort(key=lambda w: (-float(w["motion_score"]), w["start_sec"]))
    per_path: Dict[str, List[Dict[str, Any]]] = {}
    for win in pool:
        path = str(win.get("path") or "")
        bucket = per_path.setdefault(path, [])
        if any(
            interval_iou(win["start_sec"], win["end_sec"], s["start_sec"], s["end_sec"]) > 0.40
            for s in bucket
        ):
            continue
        bucket.append(win)
    flattened: List[Dict[str, Any]] = []
    for path in sorted(per_path, key=lambda p: -float(per_path[p][0]["motion_score"]) if per_path[p] else 0.0):
        flattened.extend(per_path[path])
    return select_diverse_windows(flattened, top_k=max(1, int(top_k)))


def select_diverse_windows(windows: Sequence[Dict[str, Any]], *, top_k: int) -> List[Dict[str, Any]]:
    """Round-robin across distinct source files; avoid adjacent reuse when possible."""
    by_path: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for win in windows:
        path = str(win.get("path") or "")
        if not path:
            continue
        if path not in by_path:
            by_path[path] = []
            order.append(path)
        by_path[path].append(win)
    if not order:
        return []
    n = max(1, int(top_k))
    selected: List[Dict[str, Any]] = []
    idx_at = {p: 0 for p in order}
    guard = 0
    while len(selected) < n and guard < n * max(4, len(order) + 1):
        guard += 1
        progressed = False
        for path in order:
            if len(selected) >= n:
                break
            slot = idx_at[path]
            if slot >= len(by_path[path]):
                continue
            prev = str(selected[-1]["path"]) if selected else ""
            others_left = any(idx_at[p] < len(by_path[p]) for p in order if p != path)
            if prev == path and others_left and len(order) >= 2:
                continue
            selected.append(by_path[path][slot])
            idx_at[path] = slot + 1
            progressed = True
        if progressed:
            continue
        for path in order:
            if len(selected) >= n:
                break
            if idx_at[path] >= len(by_path[path]):
                continue
            selected.append(by_path[path][idx_at[path]])
            idx_at[path] += 1
            progressed = True
        if not progressed:
            # Recycle from the start, still avoiding adjacent duplicates when >=2 sources.
            for path in order:
                if len(selected) >= n:
                    break
                prev = str(selected[-1]["path"]) if selected else ""
                if prev == path and len(order) >= 2:
                    continue
                selected.append(by_path[path][0])
            if len(selected) < n:
                selected.append(by_path[order[len(selected) % len(order)]][0])
    return selected[:n]


def assign_diverse_beats(
    windows: Sequence[Dict[str, Any]],
    beat_specs: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Map role-based beats onto windows without collapsing to one source clip."""
    pool = [w for w in windows if isinstance(w, dict) and w.get("path")]
    if not pool:
        return []
    assigned: List[Dict[str, Any]] = []
    unused = list(pool)
    distinct = {str(w["path"]) for w in pool}
    for idx, spec in enumerate(beat_specs):
        dur = float(spec.get("duration_sec") or BEAT_MIN_SEC)
        prev = str(assigned[-1]["path"]) if assigned else ""
        pick: Optional[Dict[str, Any]] = None
        for i, win in enumerate(unused):
            if len(distinct) >= 2 and prev and str(win["path"]) == prev:
                continue
            pick = unused.pop(i)
            break
        if pick is None:
            for win in pool:
                if len(distinct) >= 2 and prev and str(win["path"]) == prev:
                    continue
                pick = win
                break
        if pick is None:
            pick = pool[idx % len(pool)]
        take = min(dur, float(pick.get("duration_sec") or dur))
        take = max(BEAT_MIN_SEC - 0.2, take) if float(pick.get("duration_sec") or 0) >= BEAT_MIN_SEC else take
        assigned.append(
            {
                **pick,
                "beat_index": idx,
                "beat_role": str(spec.get("role") or "escalation"),
                "beat_label": str(spec.get("label") or ""),
                "visual_anchors": list(spec.get("visual_anchors") or []),
                "beat_duration_sec": round(take, 3),
            }
        )
    return assigned


def beat_plan_specs(plan: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Role-based beat durations (hook short, reveal longer) instead of equal 3.5s slabs."""
    v2 = plan.get("original_v2") if isinstance(plan, dict) and isinstance(plan.get("original_v2"), dict) else {}
    structure = list(v2.get("structure") or [])
    beats_in = v2.get("beats") if isinstance(v2.get("beats"), list) else []
    total = float(v2.get("duration_sec") or 12.0)
    total = max(6.0, min(24.0, total))
    n = len(beats_in) if beats_in else (len(structure) if structure else int(round(total / 2.4)))
    n = max(3, min(8, n))
    while len(structure) < n:
        structure.append("beat")
    specs: List[Dict[str, Any]] = []
    for idx in range(n):
        prev = beats_in[idx] if idx < len(beats_in) and isinstance(beats_in[idx], dict) else {}
        label = str(prev.get("label") or structure[idx] if idx < len(structure) else f"beat{idx + 1}")
        role = str(prev.get("role") or beat_role_for_label(label, idx, n))
        lo, hi = ROLE_DURATION_RANGE.get(role, ROLE_DURATION_RANGE["escalation"])
        mid = round((lo + hi) / 2.0, 3)
        specs.append(
            {
                "index": idx,
                "label": label,
                "role": role,
                "duration_sec": mid,
                "min_sec": lo,
                "max_sec": hi,
                "visual_anchors": list(prev.get("visual_anchors") or []),
            }
        )
    raw_sum = sum(float(s["duration_sec"]) for s in specs) or 1.0
    # Stretch toward the plan total but never flatten into identical 3.5s slabs.
    scale = min(1.35, max(0.85, total / raw_sum))
    for spec in specs:
        lo = float(spec["min_sec"])
        hi = float(spec["max_sec"])
        scaled = float(spec["duration_sec"]) * scale
        spec["duration_sec"] = round(max(lo, min(hi, scaled)), 3)
    return specs


def _beat_durations(plan: Optional[Dict[str, Any]]) -> List[float]:
    return [float(s["duration_sec"]) for s in beat_plan_specs(plan)]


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


def _render_roomtone_m4a(dest: Path, duration_sec: float, coord: WaveCoordinator, timeout_s: float) -> Path:
    """Subtle pink-noise room tone at ambient loudness. Fills silent heads/tails."""
    dur = max(0.25, float(duration_sec))
    dest.parent.mkdir(parents=True, exist_ok=True)
    fade_out_st = max(0.0, dur - 0.12)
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
        f"anoisesrc=color=pink:r=48000:a=0.018:d={dur:.3f}",
        "-f",
        "lavfi",
        "-i",
        f"sine=f=110:r=48000:d={dur:.3f}",
        "-filter_complex",
        "[0:a]highpass=f=80,lowpass=f=700,volume=0.55[n];"
        "[1:a]volume=0.04[h];"
        f"[n][h]amix=inputs=2:duration=first:dropout_transition=0,"
        f"afade=t=in:d=0.08,afade=t=out:st={fade_out_st:.3f}:d=0.12,"
        "loudnorm=I=-23:TP=-1.5:LRA=7,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[aout]",
        "-map",
        "[aout]",
        "-t",
        f"{dur:.3f}",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "48000",
        "-ac",
        "2",
        str(dest),
    ]
    wres = coord.run_worker(cmd, timeout_sec=timeout_s)
    if wres.exit_code != 0 or not dest.is_file() or dest.stat().st_size == 0:
        raise RuntimeError(f"Room-tone render failed: {wres.stderr}")
    return dest


def _concat_clips(clip_paths: Sequence[Path], out_mp4: Path, coord: WaveCoordinator, timeout_s: float) -> Path:
    concat_txt = out_mp4.parent / "concat.txt"
    lines = []
    for p in clip_paths:
        escaped = str(p).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    concat_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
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
        "-fflags",
        "+genpts",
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
        "-r",
        "30",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]
    wres = coord.run_worker(cmd, timeout_sec=timeout_s)
    if wres.exit_code != 0 or not out_mp4.is_file() or out_mp4.stat().st_size == 0:
        raise RuntimeError(f"Beat concat failed: {wres.stderr}")
    return out_mp4


def _mix_continuity_bed(
    video_mp4: Path,
    out_mp4: Path,
    coord: WaveCoordinator,
    timeout_s: float,
    *,
    duration_sec: float,
    bgm: Optional[Path] = None,
    speech: bool = True,
) -> Path:
    """Duck a quiet room-tone (or --bgm) bed under clip audio so tails never go dead-silent."""
    tone = video_mp4.parent / "roomtone_bed.m4a"
    _render_roomtone_m4a(tone, duration_sec, coord, timeout_s)
    inputs = ["-i", str(video_mp4), "-i", str(tone)]
    lufs = "-16" if speech else "-23"
    if bgm is not None:
        bgm_path = assert_safe_media_path(Path(bgm))
        inputs.extend(["-i", str(bgm_path)])
        fc = (
            "[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,volume=1.0[main];"
            "[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,volume=0.16[bed];"
            "[2:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,volume=0.22[bgm];"
            f"[main][bed][bgm]amix=inputs=3:duration=first:dropout_transition=0,"
            f"alimiter=limit=0.97,loudnorm=I={lufs}:TP=-1.5:LRA=11[aout]"
        )
    else:
        fc = (
            "[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,volume=1.0[main];"
            "[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,volume=0.16[bed];"
            f"[main][bed]amix=inputs=2:duration=first:dropout_transition=0,"
            f"alimiter=limit=0.97,loudnorm=I={lufs}:TP=-1.5:LRA=11[aout]"
        )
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
        *inputs,
        "-filter_complex",
        fc,
        "-map",
        "0:v:0",
        "-map",
        "[aout]",
        "-c:v",
        "copy",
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
        str(out_mp4),
    ]
    wres = coord.run_worker(cmd, timeout_sec=timeout_s)
    if wres.exit_code != 0 or not out_mp4.is_file() or out_mp4.stat().st_size == 0:
        raise RuntimeError(f"Continuity bed mix failed: {wres.stderr}")
    return out_mp4


def _mix_voiceover(
    video_mp4: Path,
    voiceover: Path,
    out_mp4: Path,
    coord: WaveCoordinator,
    timeout_s: float,
) -> Path:
    vo = assert_safe_media_path(Path(voiceover))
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
        str(video_mp4),
        "-i",
        str(vo),
        "-filter_complex",
        "[0:a]volume=0.38[bg];[1:a]highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[vo];"
        "[bg][vo]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=0.97[aout]",
        "-map",
        "0:v:0",
        "-map",
        "[aout]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    wres = coord.run_worker(cmd, timeout_sec=timeout_s)
    if wres.exit_code != 0 or not out_mp4.is_file() or out_mp4.stat().st_size == 0:
        raise RuntimeError(f"Voiceover mix failed: {wres.stderr}")
    return out_mp4


def produce_real_footage_remix(
    plan: Optional[Dict[str, Any]] = None,
    *,
    url: Optional[str] = None,
    source_videos: Optional[Sequence[Path]] = None,
    footage_dir: Optional[Path] = None,
    query: str = "",
    voiceover: Optional[Path] = None,
    transcript_path: Optional[Path] = None,
    hook_text: Optional[str] = None,
    force_720p: bool = False,
    dest_dir: Optional[Path] = None,
    cfg: Optional[Muse7Config] = None,
    ytdlp_runner: Any = subprocess.run,
    ytdlp_which: Any = shutil.which,
    stock_http_get: Optional[HttpGet] = None,
    use_stock: bool = True,
    allow_unmatched_broll: bool = False,
    silent_ok: bool = False,
    bgm: Optional[Path] = None,
    clip_map: Optional[Dict[str, Any]] = None,
    allow_wikimedia_broll: bool = False,
    allow_letterbox: bool = False,
) -> Dict[str, Any]:
    """Slice moving source footage onto V2 beats and stage a verified 9:16 MP4."""
    from studio.video_qa import evaluate_video_qa

    resolved_cfg = cfg or load_config()
    limits = resolved_cfg.get_resource_limits()
    gov = ResourceGovernor(limits=limits)
    coord = _make_coordinator(resolved_cfg)
    working_plan = attach_plan_visual_beats(dict(plan or {}))
    v2 = working_plan.get("original_v2") if isinstance(working_plan.get("original_v2"), dict) else {}
    beat_specs = beat_plan_specs(working_plan)
    slug_seed = str(v2.get("title") or query or "remake-v2")
    slug_base = re.sub(r"[^a-z0-9]+", "-", slug_seed.lower()).strip("-")[:24] or "remake-v2"
    slug_hash = hashlib.sha256(slug_seed.encode("utf-8")).hexdigest()[:6]
    slug = f"{slug_base}-{slug_hash}"
    work_dir = resolved_cfg.studio_dir / "remake" / slug / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    sourced = source_footage(
        url=url,
        source_videos=source_videos,
        footage_dir=footage_dir,
        plan=working_plan,
        query=query,
        work_dir=work_dir,
        use_stock=use_stock,
        ytdlp_runner=ytdlp_runner,
        ytdlp_which=ytdlp_which,
        stock_http_get=stock_http_get,
        allow_wikimedia_broll=allow_wikimedia_broll,
    )
    if not sourced["videos"]:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise RuntimeError(
            "Mode 3 requires real moving footage (URL via yt-dlp, local video, footage dir, or stock APIs). "
            "Static Ken Burns photo slideshow (gambar bergerak) is blocked unless --allow-static-slideshow."
        )
    visual = evaluate_visual_relevance(
        working_plan,
        sourced["videos"],
        clip_map=clip_map,
        allow_unmatched_broll=allow_unmatched_broll,
        allow_wikimedia_broll=allow_wikimedia_broll,
        stock_status=(sourced.get("stock") or {}).get("providers"),
    )
    if not visual["passed"]:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise RuntimeError(visual["error"])
    windows = slice_moving_beats(sourced["videos"], top_k=max(len(beat_specs), 4), coordinator=coord)
    moving = [w for w in windows if not w.get("is_static")]
    if not moving:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise RuntimeError("No moving beats found in source footage (all windows were static)")
    assigned = assign_diverse_beats(moving, beat_specs)
    if not assigned:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise RuntimeError("No moving beats found in source footage (all windows were static)")

    w, h, threads, stepped_down = gov.select_render_profile(
        "9:16",
        force_720p=force_720p,
        mem_render_720p_mib=float(limits.get("mem_render_720p_mib", 430)),
    )
    font = resolve_clip_overlay_font()
    overlay_status = "ok" if font else "skipped"
    caption_tier = "none"
    try:
        from registry.capability_registry import probe_ffmpeg_capabilities

        caps = probe_ffmpeg_capabilities()
        if caps.get("ass"):
            caption_tier = "ass"
        elif font and caps.get("drawtext") is not False:
            caption_tier = "drawtext"
    except Exception:
        caption_tier = "ass" if font else "none"
        caps = {}
    raw_hook = str(hook_text or v2.get("hook") or v2.get("title") or slug_seed)
    guard = TaintGuard()
    hook_clean, hook_hits = guard.scrub_untrusted_text(raw_hook)
    if hook_hits:
        hook_clean = select_clip_hook_text(str(v2.get("title") or slug_seed), str(v2.get("hook") or ""), override=hook_text)
    hook_clean = " ".join(str(hook_clean or "").split())
    hook_lines = wrap_caption_lines(hook_clean)
    script_lines = [str(x) for x in (v2.get("script_lines") or []) if str(x).strip()]
    if transcript_path is not None:
        from studio.edl_clipper import parse_transcript_segments

        segs = parse_transcript_segments(Path(transcript_path))
        script_lines = [str(s.get("text") or "") for s in segs if str(s.get("text") or "").strip()][:8]
    sfx_n = resolve_clip_sfx("none")
    timeout_base = float(limits.get("worker_timeout_s", 90))
    zone = tiktok_safe_zone(w, h)
    all_wrap_lines = list(hook_lines)
    clip_paths: List[Path] = []
    packaged: List[Dict[str, Any]] = []
    had_clip_audio = False
    used_roomtone = False
    try:
        for beat in assigned:
            src = Path(beat["path"])
            probe = beat.get("probe") or probe_source_video(src)
            has_audio = bool(probe.get("has_audio"))
            cand = {
                "rank": int(beat["beat_index"]) + 1,
                "start_sec": float(beat["start_sec"]),
                "end_sec": float(beat["start_sec"]) + float(beat["beat_duration_sec"]),
                "duration_sec": float(beat["beat_duration_sec"]),
                "excerpt": hook_clean if beat["beat_index"] == 0 else "",
            }
            annotate_clip_packaging(
                [cand],
                src,
                has_audio=has_audio,
                packaging=True,
                trim_dead_air=beat["beat_index"] == 0 and has_audio,
                push_in=beat["beat_index"] == 0,
                hook_overlay=False,
                burn_subtitles=False,
                hook_text=None,
                sfx=sfx_n,
                min_sec=BEAT_MIN_SEC,
                source_title=str(v2.get("title") or slug_seed),
                coordinator=coord,
            )
            pack = cand.get("packaging") if isinstance(cand.get("packaging"), dict) else {}
            beat_raw = script_lines[beat["beat_index"]] if beat["beat_index"] < len(script_lines) else ""
            beat_lines = wrap_caption_lines(beat_raw)
            all_wrap_lines.extend(beat_lines)
            name = f"beat_{beat['beat_index'] + 1:02d}"
            work_mp4 = work_dir / f"{name}.mp4"
            overlay_dir = work_dir / f"{name}_overlay"
            audio_in: Optional[Path] = None
            start_s = float(cand.get("extract_start_sec", beat["start_sec"]))
            dur_s = float(cand.get("extract_duration_sec", beat["beat_duration_sec"]))
            timeout_s = max(timeout_base, dur_s * 3.0)
            if has_audio:
                work_audio = work_dir / f"{name}_audio.m4a"
                aud_cmd = build_extract_audio_ffmpeg_command(
                    src,
                    work_audio,
                    start_sec=start_s,
                    duration_sec=dur_s,
                    fade_sec=AUDIO_FADE_SEC,
                )
                aud_res = coord.run_worker(aud_cmd, timeout_sec=timeout_s)
                if aud_res.exit_code != 0 or not work_audio.is_file() or work_audio.stat().st_size == 0:
                    raise RuntimeError(f"{name} audio extract failed: {aud_res.stderr}")
                audio_in = work_audio
                had_clip_audio = True
            else:
                work_audio = work_dir / f"{name}_roomtone.m4a"
                _render_roomtone_m4a(work_audio, dur_s, coord, timeout_s)
                audio_in = work_audio
                used_roomtone = True
                has_audio = True
            ass_path: Optional[Path] = None
            hook_for_draw: Optional[str] = None
            cues: List[Dict[str, Any]] = []
            if caption_tier == "ass" and (hook_lines or beat_lines):
                overlay_dir.mkdir(parents=True, exist_ok=True)
                ass_path = overlay_dir / "beat.ass"
                build_remake_ass(
                    width=w,
                    height=h,
                    duration_sec=dur_s,
                    hook_lines=hook_lines if beat["beat_index"] == 0 else [],
                    beat_lines=beat_lines,
                    out_path=ass_path,
                    font_name="DejaVu Sans",
                    pop_hook=beat["beat_index"] == 0,
                )
                overlay_status = "ok"
            elif caption_tier == "drawtext" and font:
                hook_for_draw = "\n".join(hook_lines) if beat["beat_index"] == 0 and hook_lines else None
                if beat_lines:
                    cues = [
                        {
                            "text": "\n".join(beat_lines),
                            "start_sec": 0.0,
                            "end_sec": min(2.4, dur_s),
                        }
                    ]
                overlay_status = "ok"
            elif hook_lines or beat_lines:
                overlay_status = "skipped"
            landscape = int(probe.get("width") or 0) > int(probe.get("height") or 0)
            reframe = "pillarbox" if (allow_letterbox and landscape) else "crop"
            cmd = build_extract_ffmpeg_command(
                src,
                work_mp4,
                start_sec=start_s,
                duration_sec=dur_s,
                width=w,
                height=h,
                threads=threads,
                reframe=reframe,
                has_audio=True,
                audio_input_path=audio_in,
                push_in=bool(pack.get("push_in")) and beat["beat_index"] == 0,
                hook_text=hook_for_draw,
                subtitle_cues=cues,
                overlay_dir=overlay_dir,
                sfx=sfx_n,
                font_path=font,
                ass_path=ass_path,
                audio_fade_sec=0.0,
            )
            wres = coord.run_worker(cmd, timeout_sec=timeout_s)
            if wres.exit_code == -3:
                raise RuntimeError(f"{name} aborted under memory pressure: {wres.stderr}")
            if (wres.exit_code != 0 or not work_mp4.is_file() or work_mp4.stat().st_size == 0) and ass_path is not None and font:
                caption_tier = "drawtext"
                hook_for_draw = "\n".join(hook_lines) if beat["beat_index"] == 0 and hook_lines else None
                cues = (
                    [{"text": "\n".join(beat_lines), "start_sec": 0.0, "end_sec": min(2.4, dur_s)}]
                    if beat_lines
                    else []
                )
                cmd = build_extract_ffmpeg_command(
                    src,
                    work_mp4,
                    start_sec=start_s,
                    duration_sec=dur_s,
                    width=w,
                    height=h,
                    threads=threads,
                    reframe=reframe,
                    has_audio=True,
                    audio_input_path=audio_in,
                    push_in=bool(pack.get("push_in")) and beat["beat_index"] == 0,
                    hook_text=hook_for_draw,
                    subtitle_cues=cues,
                    overlay_dir=overlay_dir,
                    sfx=sfx_n,
                    font_path=font,
                    ass_path=None,
                    audio_fade_sec=0.0,
                )
                wres = coord.run_worker(cmd, timeout_sec=timeout_s)
            if wres.exit_code == -3:
                raise RuntimeError(f"{name} aborted under memory pressure: {wres.stderr}")
            if wres.exit_code != 0 or not work_mp4.is_file() or work_mp4.stat().st_size == 0:
                raise RuntimeError(f"{name} extract failed: {wres.stderr}")
            clip_paths.append(work_mp4)
            packaged.append(
                {
                    **beat,
                    "packaging": pack,
                    "extract_start_sec": start_s,
                    "clip_path": str(work_mp4),
                    "caption_lines": beat_lines,
                    "caption_tier": caption_tier,
                }
            )

        assembled = work_dir / "assembled.mp4"
        _concat_clips(clip_paths, assembled, coord, timeout_base)
        total_dur = sum(float(b.get("beat_duration_sec") or 0.0) for b in assigned)
        probed_dur = float((probe_source_video(assembled) or {}).get("duration_sec") or 0.0)
        if probed_dur > total_dur:
            total_dur = probed_dur
        audio_mode = "speech" if (voiceover is not None or had_clip_audio) else "lavfi_ambient"
        bedded = work_dir / "assembled_bed.mp4"
        final_work = _mix_continuity_bed(
            assembled,
            bedded,
            coord,
            timeout_base,
            duration_sec=max(total_dur, 1.0),
            bgm=bgm,
            speech=audio_mode == "speech",
        )
        if voiceover is not None:
            mixed = work_dir / "assembled_vo.mp4"
            final_work = _mix_voiceover(final_work, Path(voiceover), mixed, coord, timeout_base)
            audio_mode = "speech"

        source_paths = [str(v.get("path")) for v in sourced["videos"] if isinstance(v, dict) and v.get("path")]
        used_paths = [str(b.get("path")) for b in assigned]
        distinct_clips_used = len(set(used_paths))
        adjacent_duplicate = any(used_paths[i] == used_paths[i + 1] for i in range(len(used_paths) - 1))
        text_max_line_chars = max((len(ln) for ln in all_wrap_lines), default=0)
        t_cursor = 0.0
        beat_windows: List[Tuple[str, float, float]] = []
        for beat in assigned:
            dur_b = float(beat.get("beat_duration_sec") or 0.0)
            beat_windows.append((str(beat.get("beat_index")), t_cursor, t_cursor + dur_b))
            t_cursor += dur_b
        produce_meta = {
            "source_clip_count": len(set(source_paths)),
            "distinct_clips_used": distinct_clips_used,
            "adjacent_duplicate": adjacent_duplicate,
            "visual_anchor_coverage": visual.get("visual_anchor_coverage"),
            "text_max_line_chars": text_max_line_chars,
            "beat_windows": beat_windows,
            "used_roomtone": used_roomtone,
        }
        sheet = work_dir / f"{slug}_sheet6.jpg"
        qa = verify_rendered_video(
            final_work,
            expected_width=w,
            expected_height=h,
            expected_fps=30,
            audio_mode=audio_mode,
            contact_sheet_path=sheet,
            require_audio=True,
        )
        vqa = evaluate_video_qa(
            mp4_path=final_work,
            report=qa,
            expected_width=w,
            expected_height=h,
            expected_fps=30,
            audio_mode=audio_mode,
            contact_sheet_path=sheet,
            require_audio=True,
            silent_ok=silent_ok,
            allow_letterbox=allow_letterbox,
            produce_meta=produce_meta,
        )
        if not vqa.get("ok"):
            raise RuntimeError(f"Remake V2 failed QA: {vqa.get('errors') or vqa.get('reason')}")
        opening = measure_opening_motion(final_work, 0.0, window_sec=3.0, coordinator=coord)
        dest_root = Path(dest_dir) if dest_dir is not None else resolved_cfg.your_files_dir
        dest_slug = dest_root / slug
        dest_mp4 = _atomic_stage_file(final_work, dest_slug / f"{slug}.mp4")
        dest_sheet = _atomic_stage_file(sheet, dest_slug / f"{slug}_sheet6.jpg")
        fg = FactGate(resolved_cfg.db_path)
        evidence_id = f"remake_{slug}"
        spec = working_plan.get("source_visual_spec") if isinstance(working_plan.get("source_visual_spec"), dict) else {}
        verified = bool(spec.get("source_visual_verified")) if spec else True
        quality = {
            "visual_anchor_coverage": visual.get("visual_anchor_coverage"),
            "distinct_clips_used": distinct_clips_used,
            "max_silence_sec": vqa.get("max_silence_sec"),
            "text_max_line_chars": text_max_line_chars,
            "source_visual_verified": bool(spec.get("source_visual_verified")) if spec else None,
        }
        fg.record_evidence(
            evidence_id=evidence_id,
            task_name=f"studio_remake:{slug}",
            status="ATTESTED" if verified else "BLOCKED",
            stdout=f"Real-footage remix V2 staged to {dest_slug} quality={json.dumps(quality)}",
            watched_paths=[dest_mp4, dest_sheet],
            command_kind="media_verify",
            command_summary=f"remake produce {slug}",
            exit_code=0,
        )
        disparate = len(set(source_paths)) >= 2 and voiceover is None
        return {
            "ok": True,
            "exit_code": int(ExitCode.OK),
            "production_route": "real_footage_remix",
            "slug": slug,
            "sources": sourced,
            "beats": packaged,
            "width": w,
            "height": h,
            "stepped_down_720p": stepped_down,
            "opening_motion": opening,
            "overlay": {
                "hook": hook_clean,
                "hook_lines": hook_lines,
                "status": overlay_status,
                "tier": caption_tier,
                "text_max_line_chars": text_max_line_chars,
                "safe_zone": zone,
            },
            "mp4_path": str(dest_mp4.resolve()),
            "contact_sheet_path": str(dest_sheet.resolve()),
            "evidence_id": evidence_id,
            "qa": vqa,
            "visual": visual,
            "quality": quality,
            "distinct_clips_used": distinct_clips_used,
            "adjacent_duplicate": adjacent_duplicate,
            "cut_on_beat": False,
            "sfx": sfx_n,
            "audio_guidance": {
                "recommend_voiceover_ducking": disparate,
                "note": (
                    "Mix from multiple footage sources. Prefer --voiceover with ducking or --bgm "
                    "so interrogation/narrative tone stays continuous."
                    if disparate
                    else "Clip audio was loudnormed per beat with 80ms edge fades and a room-tone bed."
                ),
            },
            "a5": A5_NOTE,
            "updated_at": now_iso(),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
