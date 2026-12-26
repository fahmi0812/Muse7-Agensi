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
    clean_hook_line,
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
) -> Dict[str, Any]:
    """Collect combinable footage from URL, local files/dir, and optional stock APIs."""
    videos: List[Dict[str, Any]] = []
    notes: List[Dict[str, Any]] = []
    if url:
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
    selected: List[Dict[str, Any]] = []
    for win in pool:
        if any(
            s["path"] == win["path"] and interval_iou(win["start_sec"], win["end_sec"], s["start_sec"], s["end_sec"]) > 0.40
            for s in selected
        ):
            continue
        selected.append(win)
        if len(selected) >= max(1, int(top_k)):
            break
    return selected


def _beat_durations(plan: Optional[Dict[str, Any]]) -> List[float]:
    v2 = plan.get("original_v2") if isinstance(plan, dict) and isinstance(plan.get("original_v2"), dict) else {}
    structure = list(v2.get("structure") or [])
    total = float(v2.get("duration_sec") or 12.0)
    total = max(6.0, min(24.0, total))
    n = len(structure) if structure else int(round(total / 2.5))
    n = max(3, min(8, n))
    each = max(BEAT_MIN_SEC, min(BEAT_MAX_SEC, total / float(n)))
    return [round(each, 3)] * n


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
) -> Dict[str, Any]:
    """Slice moving source footage onto V2 beats and stage a verified 9:16 MP4."""
    resolved_cfg = cfg or load_config()
    limits = resolved_cfg.get_resource_limits()
    gov = ResourceGovernor(limits=limits)
    coord = _make_coordinator(resolved_cfg)
    v2 = plan.get("original_v2") if isinstance(plan, dict) and isinstance(plan.get("original_v2"), dict) else {}
    beat_durs = _beat_durations(plan)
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
        plan=plan,
        query=query,
        work_dir=work_dir,
        use_stock=use_stock,
        ytdlp_runner=ytdlp_runner,
        ytdlp_which=ytdlp_which,
        stock_http_get=stock_http_get,
    )
    if not sourced["videos"]:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise RuntimeError(
            "Mode 3 requires real moving footage (URL via yt-dlp, local video, footage dir, or stock APIs). "
            "Static Ken Burns photo slideshow (gambar bergerak) is blocked unless --allow-static-slideshow."
        )
    windows = slice_moving_beats(sourced["videos"], top_k=max(len(beat_durs), 4), coordinator=coord)
    moving = [w for w in windows if not w.get("is_static")]
    if not moving:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise RuntimeError("No moving beats found in source footage (all windows were static)")
    assigned: List[Dict[str, Any]] = []
    for idx, dur in enumerate(beat_durs):
        win = moving[idx % len(moving)]
        take = min(float(dur), float(win["duration_sec"]))
        assigned.append({**win, "beat_index": idx, "beat_duration_sec": round(take, 3)})

    w, h, threads, stepped_down = gov.select_render_profile(
        "9:16",
        force_720p=force_720p,
        mem_render_720p_mib=float(limits.get("mem_render_720p_mib", 430)),
    )
    font = resolve_clip_overlay_font()
    overlay_status = "ok" if font else "skipped"
    hook_line = select_clip_hook_text(
        str(v2.get("title") or slug_seed),
        str(v2.get("hook") or ""),
        override=hook_text,
    )
    script_lines = [str(x) for x in (v2.get("script_lines") or []) if str(x).strip()]
    if transcript_path is not None:
        from studio.edl_clipper import parse_transcript_segments

        segs = parse_transcript_segments(Path(transcript_path))
        script_lines = [str(s.get("text") or "") for s in segs if str(s.get("text") or "").strip()][:8]
    sfx_n = resolve_clip_sfx("none")
    timeout_base = float(limits.get("worker_timeout_s", 90))
    clip_paths: List[Path] = []
    packaged: List[Dict[str, Any]] = []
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
                "excerpt": hook_line if beat["beat_index"] == 0 else "",
            }
            annotate_clip_packaging(
                [cand],
                src,
                has_audio=has_audio,
                packaging=True,
                trim_dead_air=beat["beat_index"] == 0 and has_audio,
                push_in=beat["beat_index"] == 0,
                hook_overlay=beat["beat_index"] == 0,
                burn_subtitles=True,
                hook_text=hook_line if beat["beat_index"] == 0 else None,
                sfx=sfx_n,
                min_sec=BEAT_MIN_SEC,
                source_title=str(v2.get("title") or slug_seed),
                coordinator=coord,
            )
            pack = cand.get("packaging") if isinstance(cand.get("packaging"), dict) else {}
            if beat["beat_index"] == 0 and not font:
                pack["hook_overlay"] = False
                overlay_status = "skipped"
            line = clean_hook_line(script_lines[beat["beat_index"]]) if beat["beat_index"] < len(script_lines) else ""
            cues = []
            if line:
                cues = [{"text": line, "start_sec": 0.0, "end_sec": min(2.4, float(cand["extract_duration_sec"]))}]
            name = f"beat_{beat['beat_index'] + 1:02d}"
            work_mp4 = work_dir / f"{name}.mp4"
            overlay_dir = work_dir / f"{name}_overlay"
            audio_in: Optional[Path] = None
            start_s = float(cand.get("extract_start_sec", beat["start_sec"]))
            dur_s = float(cand.get("extract_duration_sec", beat["beat_duration_sec"]))
            timeout_s = max(timeout_base, dur_s * 3.0)
            if has_audio:
                work_audio = work_dir / f"{name}_audio.m4a"
                aud_cmd = build_extract_audio_ffmpeg_command(src, work_audio, start_sec=start_s, duration_sec=dur_s)
                aud_res = coord.run_worker(aud_cmd, timeout_sec=timeout_s)
                if aud_res.exit_code != 0 or not work_audio.is_file() or work_audio.stat().st_size == 0:
                    raise RuntimeError(f"{name} audio extract failed: {aud_res.stderr}")
                audio_in = work_audio
            cmd = build_extract_ffmpeg_command(
                src,
                work_mp4,
                start_sec=start_s,
                duration_sec=dur_s,
                width=w,
                height=h,
                threads=threads,
                reframe="pillarbox" if int(probe.get("width") or 0) > int(probe.get("height") or 0) else "crop",
                has_audio=has_audio,
                audio_input_path=audio_in,
                push_in=bool(pack.get("push_in")) and beat["beat_index"] == 0,
                hook_text=str(pack.get("hook_text") or "") or None if beat["beat_index"] == 0 else None,
                subtitle_cues=cues,
                overlay_dir=overlay_dir,
                sfx=sfx_n,
                font_path=font,
            )
            wres = coord.run_worker(cmd, timeout_sec=timeout_s)
            if wres.exit_code == -3:
                raise RuntimeError(f"{name} aborted under memory pressure: {wres.stderr}")
            if wres.exit_code != 0 or not work_mp4.is_file() or work_mp4.stat().st_size == 0:
                raise RuntimeError(f"{name} extract failed: {wres.stderr}")
            clip_paths.append(work_mp4)
            packaged.append({**beat, "packaging": pack, "extract_start_sec": start_s, "clip_path": str(work_mp4)})

        assembled = work_dir / "assembled.mp4"
        _concat_clips(clip_paths, assembled, coord, timeout_base)
        final_work = assembled
        if voiceover is not None:
            mixed = work_dir / "assembled_vo.mp4"
            final_work = _mix_voiceover(assembled, Path(voiceover), mixed, coord, timeout_base)
            audio_mode = "speech"
        else:
            audio_mode = "speech" if any((b.get("probe") or {}).get("has_audio") for b in assigned) else "lavfi_ambient"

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
        if not qa.ok:
            raise RuntimeError(f"Remake V2 failed QA: {qa.errors}")
        opening = measure_opening_motion(final_work, 0.0, window_sec=3.0, coordinator=coord)
        dest_root = Path(dest_dir) if dest_dir is not None else resolved_cfg.your_files_dir
        dest_slug = dest_root / slug
        dest_mp4 = _atomic_stage_file(final_work, dest_slug / f"{slug}.mp4")
        dest_sheet = _atomic_stage_file(sheet, dest_slug / f"{slug}_sheet6.jpg")
        fg = FactGate(resolved_cfg.db_path)
        evidence_id = f"remake_{slug}"
        fg.record_evidence(
            evidence_id=evidence_id,
            task_name=f"studio_remake:{slug}",
            status="ATTESTED",
            stdout=f"Real-footage remix V2 staged to {dest_slug}",
            watched_paths=[dest_mp4, dest_sheet],
            command_kind="media_verify",
            command_summary=f"remake produce {slug}",
            exit_code=0,
        )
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
            "overlay": {"hook": hook_line, "status": overlay_status},
            "mp4_path": str(dest_mp4.resolve()),
            "contact_sheet_path": str(dest_sheet.resolve()),
            "evidence_id": evidence_id,
            "qa": qa.to_dict(),
            "a5": A5_NOTE,
            "cut_on_beat": False,
            "sfx": sfx_n,
            "updated_at": now_iso(),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
