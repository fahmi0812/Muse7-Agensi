"""Remake Viral: discover a proven source, match F01-F12, plan an original V2, fail-closed gates."""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core.taint_guard import TaintGuard, check_captcha_text, check_json_depth
from studio.critic import evaluate_critic
from studio.episodes import atomic_write_json, now_iso
from studio.trend import (
    STAGE_C_CLIP_NOTES,
    formula_brief_overrides,
    get_formula,
    list_formulas,
    select_formula,
    stage_c_audio_vfx,
)
from studio.contracts import REMAKE_FIDELITIES
from studio.source_dissect import (
    RemakeClosedError,
    ROUTE_MISMATCH_CODE,
    SOURCE_UNVERIFIED_CODE,
    dissect_source_video,
    is_stylized_meme_spec,
    load_source_visual_spec,
    spec_is_verified,
    unverified_source_error,
    unverified_source_spec,
    visual_anchors_from_spec,
)
from studio.video_qa import evaluate_video_qa
from tools.media_qa import assert_safe_media_path
from tools.unslop import scan_unslop

MONID_RUN_URL = "https://api.monid.ai/v1/run"
MONID_PROVIDER = "sft"
MONID_ENDPOINTS: Dict[str, str] = {
    "tiktok_search": "/free/tiktok/search",
    "tiktok_video": "/free/tiktok/video",
    "tiktok_transcript": "/free/tiktok/transcript",
    "youtube_search": "/free/youtube/search",
    "youtube_transcript": "/free/youtube/transcript",
}
MONID_MAX_BYTES = 2 * 1024 * 1024
MONID_TIMEOUT_S = 15.0
MONID_JSON_DEPTH = 16
_USER_AGENT = "Muse7-Remake/1.0"
_FORMULA_ID_RE = re.compile(r"^F[0-9]{2}$")
_SPAM_SFX_RE = re.compile(r"\b(?:whoosh|glitch|bass[\s-]?drop)\b", re.IGNORECASE)
_STATIC_OPENING_RE = re.compile(r"\b(?:static|no camera|tanpa gerak|diam di tempat)\b", re.IGNORECASE)
_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_FLATTEN_RE = re.compile(
    r"\b(?:sanitize|sanitiz(?:e|ing)|textbook|flatten|tone\s*down|soften|"
    r"make\s+(?:it\s+)?safe|over[- ]?polish|rewrite(?: the)? (?:hook|charm|timing))\b",
    re.IGNORECASE,
)
_EXECUTION_DEFECT_RE = re.compile(
    r"\b(?:slop|static|plagiar|copy(?:ing)?|whoosh|glitch|bass[_ -]?drop|"
    r"payoff|confus(?:ed|ing)?)\b",
    re.IGNORECASE,
)
PRESERVE_CORE_LABEL = "Jiwa Viral"
MAX_PRESERVE_CORE = 2
GATE_SEQUENCE = ("egm_brainstorm", "egm_review", "ugc_reviewtest", "video_qa")
EGM_REVIEW_SCOPE = (
    "ai_slop",
    "static_0_3s",
    "confusing_payoff",
    "raw_copying",
    "meta_tutorial",
    "static_photo_fallback",
    "visual_anchor_mismatch",
)
ROUTE_REAL_FOOTAGE = "real_footage_remix"
ROUTE_EXTERNAL_AI = "external_full_motion_ai"
ROUTE_STYLIZED_COMPOSITE = "stylized_composite_1to1"
ROUTE_STATIC_SLIDESHOW = "static_photo_slideshow"
ROUTE_CODE_ANIMATION = "code_animation_render"
DEFAULT_PRODUCTION_ROUTE = ROUTE_REAL_FOOTAGE
SECONDARY_PRODUCTION_ROUTE = ROUTE_EXTERNAL_AI
FIDELITY_CONCEPT_1TO1 = "concept_1to1"
FIDELITY_LOOSE_FORMULA = "loose_formula"
DEFAULT_REMAKE_FIDELITY = FIDELITY_CONCEPT_1TO1
FORBIDDEN_VIDEO_ENGINES = frozenset({"grok_video", "generatevideo", "media.generate_video", "grok"})
_STATIC_ROUTE_IDS = frozenset(
    {ROUTE_STATIC_SLIDESHOW, "ken_burns", "gambar_bergerak", "photo_slideshow", "static_slideshow"}
)
_KEN_BURNS_RE = re.compile(
    r"\b(?:ken\s*burns|gambar bergerak|static(?: photo)? slideshow|photo slideshow|zoompan photos?)\b",
    re.IGNORECASE,
)
DEFAULT_AUDIENCE_TOPIC = "sketsa singkat"
_FORMULA_ID_TOKEN_RE = re.compile(r"\bF(?:0[1-9]|1[0-2])\b")
_META_SEED_RE = re.compile(r"^(?:hook|formula|viral|bedah|trendradar)$", re.IGNORECASE)
_EGM_META_RE = re.compile(
    r"(?:"
    r"bedah\s+hooks?|"
    r"bedah\s+konten\s+viral|"
    r"(?:kenapa|mengapa)\s+(?:video|konten)\s+ini\s+viral|"
    r"cara\s+bikin\s+konten\s+viral|"
    r"rahasia\s+hook|"
    r"rumus\s+viral|"
    r"formula\s+f(?:0[1-9]|1[0-2])\b|"
    r"\btrendradar\b|"
    r"why\s+this\s+(?:video\s+)?(?:went\s+)?viral|"
    r"how\s+to\s+make\s+a\s+viral\s+hook|"
    r"how\s+to\s+make\s+(?:a\s+)?viral\s+(?:video|content)|"
    r"viral\s+hook\s+(?:anatomy|analysis|breakdown|dissection)|"
    r"dissect(?:ing|ion)?\s+(?:the\s+)?(?:viral\s+)?hooks?"
    r")",
    re.IGNORECASE,
)

Fetcher = Callable[[str, bytes], bytes]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "Redirects are disabled for Monid fetch",
            headers,
            fp,
        )


def _redact(text: Any) -> str:
    out = str(text or "")
    key = os.environ.get("MONID_API_KEY")
    if key and str(key).strip():
        secret = str(key).strip()
        out = out.replace(secret, "[REDACTED]")
        out = out.replace(urllib.parse.quote(secret, safe=""), "[REDACTED]")
    return out


def _scrub_text(value: Any, field: str) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        return ""
    guard = TaintGuard()
    cleaned, hits = guard.scrub_untrusted_text(text)
    if hits:
        raise ValueError(f"Unsafe {field} blocked by TaintGuard: {', '.join(hits)}")
    check_captcha_text(cleaned)
    return cleaned


def _monid_key() -> str:
    return str(os.environ.get("MONID_API_KEY") or "").strip()


def monid_status() -> Dict[str, Any]:
    """Report Monid availability without echoing the key."""
    if not _monid_key():
        return {
            "status": "skipped",
            "configured": False,
            "fallback": "trendradar_manual",
            "reason": "MONID_API_KEY unset",
        }
    return {"status": "ready", "configured": True, "fallback": None}


def _post_monid(payload: Dict[str, Any], api_key: str, fetcher: Optional[Fetcher] = None) -> bytes:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > MONID_MAX_BYTES:
        raise ValueError("Monid request exceeds size cap")
    if fetcher is not None:
        raw = fetcher(MONID_RUN_URL, body)
        if not isinstance(raw, (bytes, bytearray)):
            raise OSError("Monid fetcher must return bytes")
        return bytes(raw)
    req = urllib.request.Request(
        MONID_RUN_URL,
        data=body,
        method="POST",
        headers={
            "User-Agent": _USER_AGENT,
            "Content-Type": "application/json",
            "Authorization": "Bearer " + api_key,
        },
    )
    opener = urllib.request.build_opener(_NoRedirectHandler)
    try:
        with opener.open(req, timeout=MONID_TIMEOUT_S) as resp:
            chunks: List[bytes] = []
            total = 0
            while True:
                chunk = resp.read(16384)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > MONID_MAX_BYTES:
                    raise OSError("Monid payload exceeds size cap")
            return b"".join(chunks)
    except urllib.error.HTTPError as exc:
        try:
            exc.close()
        except Exception:
            pass
        raise OSError(_redact(f"Monid fetch failed: {exc}")) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise OSError(_redact(f"Monid fetch failed: {exc}")) from None


def monid_run(
    endpoint_key: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    fetcher: Optional[Fetcher] = None,
) -> Dict[str, Any]:
    """Call one Monid Free Social endpoint. Missing key degrades to skipped (no network)."""
    status = monid_status()
    if status["status"] == "skipped":
        return {**status, "endpoint": MONID_ENDPOINTS.get(endpoint_key, endpoint_key), "items": []}
    endpoint = MONID_ENDPOINTS.get(str(endpoint_key or "").strip())
    if not endpoint:
        raise ValueError(f"Unknown Monid endpoint {endpoint_key!r}")
    clean_params: Dict[str, Any] = {}
    for key, value in dict(params or {}).items():
        if value is None:
            continue
        if isinstance(value, (int, float, bool)):
            clean_params[str(key)] = value
        else:
            clean_params[str(key)] = _scrub_text(value, f"monid.{key}")
    payload = {"provider": MONID_PROVIDER, "endpoint": endpoint, "input": clean_params}
    try:
        raw = _post_monid(payload, _monid_key(), fetcher=fetcher)
    except (OSError, ValueError) as exc:
        return {
            "status": "error",
            "configured": True,
            "endpoint": endpoint,
            "items": [],
            "error": _redact(exc),
            "fallback": "trendradar_manual",
        }
    text = raw.decode("utf-8", errors="replace")
    check_captcha_text(text)
    check_json_depth(text, max_depth=MONID_JSON_DEPTH)
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        return {
            "status": "error",
            "configured": True,
            "endpoint": endpoint,
            "items": [],
            "error": _redact(f"Monid JSON decode failed: {exc}"),
            "fallback": "trendradar_manual",
        }
    items: List[Any]
    if isinstance(parsed, list):
        items = parsed
    elif isinstance(parsed, dict):
        raw_items = parsed.get("items") or parsed.get("data") or parsed.get("results") or []
        items = list(raw_items) if isinstance(raw_items, list) else [parsed]
    else:
        items = []
    return {
        "status": "ok",
        "configured": True,
        "endpoint": endpoint,
        "items": items[:25],
        "fallback": None,
    }


def _tokenize(blob: str) -> List[str]:
    return [tok for tok in re.findall(r"[a-z0-9]+", str(blob or "").lower()) if len(tok) >= 3]


def _formula_query_score(formula: Dict[str, Any], blob: str) -> int:
    tokens = set(_tokenize(blob))
    if not tokens:
        return 0
    hay = " ".join(
        [
            str(formula.get("id") or ""),
            str(formula.get("name") or ""),
            str(formula.get("hook_0_3s") or ""),
            str(formula.get("type") or ""),
            " ".join(str(x) for x in (formula.get("structure") or [])),
            " ".join(str(x) for x in (formula.get("markets") or [])),
            " ".join(str(x) for x in (formula.get("platforms") or [])),
            str(formula.get("sound_design") or ""),
        ]
    ).lower()
    score = 0
    for tok in tokens:
        if tok in hay:
            score += 2
    fid = str(formula.get("id") or "").upper()
    if fid.lower() in tokens:
        score += 12
    return score


def match_formula(
    source: Optional[Dict[str, Any]] = None,
    *,
    query: str = "",
    formula_id: Optional[str] = None,
    market: Optional[str] = None,
    data_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Pick F01-F12 for a source. Explicit id wins; else score against cached TrendRadar formulas."""
    if formula_id:
        clean = str(formula_id).strip().upper()
        if not _FORMULA_ID_RE.fullmatch(clean):
            raise ValueError(f"Invalid formula_id {formula_id!r}")
        return get_formula(clean, data_dir=data_dir)
    src = source if isinstance(source, dict) else {}
    blob = " ".join(
        [
            query,
            str(src.get("title") or ""),
            str(src.get("query") or ""),
            str(src.get("platform") or ""),
            str(src.get("url") or ""),
            str(src.get("excerpt") or ""),
        ]
    )
    candidates = list_formulas(market=market, data_dir=data_dir)
    if not candidates:
        candidates = list_formulas(data_dir=data_dir)
    if not candidates:
        return select_formula(market=market, data_dir=data_dir)
    ranked = sorted(
        candidates,
        key=lambda item: (_formula_query_score(item, blob), str(item.get("id") or "")),
        reverse=True,
    )
    if blob.strip() and _formula_query_score(ranked[0], blob) > 0:
        return ranked[0]
    return select_formula(market=market, data_dir=data_dir) or ranked[0]


def _manual_url_source(url: str) -> Dict[str, Any]:
    clean = _scrub_text(url, "source.url")
    if not _URL_RE.match(clean):
        raise ValueError("Manual source URL must be http(s)")
    parsed = urllib.parse.urlparse(clean)
    if parsed.username or parsed.password or ".." in parsed.path:
        raise ValueError("Manual source URL failed safety checks")
    host = (parsed.hostname or "").lower()
    platform = "youtube" if "youtu" in host else ("tiktok" if "tiktok" in host else "web")
    return {"kind": "manual_url", "url": clean, "platform": platform, "title": host}


def _manual_file_source(path: Path) -> Dict[str, Any]:
    safe = assert_safe_media_path(Path(path))
    if not safe.is_file():
        raise FileNotFoundError(f"Source file not found: {safe}")
    return {"kind": "manual_file", "path": str(safe), "title": safe.stem, "platform": "file"}


def search_sources(
    query: Optional[str] = None,
    url: Optional[str] = None,
    source_file: Optional[Path] = None,
    market: Optional[str] = None,
    *,
    data_dir: Optional[Path] = None,
    monid_fetcher: Optional[Fetcher] = None,
) -> Dict[str, Any]:
    """Discover remake sources: TrendRadar formulas, optional Monid, and manual URL/file."""
    clean_query = _scrub_text(query, "query") if query else ""
    sources: List[Dict[str, Any]] = []
    if url:
        sources.append(_manual_url_source(url))
    if source_file is not None:
        sources.append(_manual_file_source(Path(source_file)))

    formulas = list_formulas(market=market, data_dir=data_dir)
    trend_hits: List[Dict[str, Any]] = []
    for formula in formulas:
        score = _formula_query_score(formula, clean_query) if clean_query else 1
        if not clean_query or score > 0:
            trend_hits.append(
                {
                    "kind": "trendradar",
                    "formula_id": str(formula.get("id") or ""),
                    "name": str(formula.get("name") or ""),
                    "score": score,
                    "hook_0_3s": str(formula.get("hook_0_3s") or ""),
                    "stage_c": stage_c_audio_vfx(formula),
                }
            )
    trend_hits.sort(key=lambda item: (-int(item["score"]), str(item["formula_id"])))

    monid = monid_status()
    monid_items: List[Dict[str, Any]] = []
    if clean_query:
        yt = monid_run("youtube_search", {"query": clean_query}, fetcher=monid_fetcher)
        tt = monid_run("tiktok_search", {"query": clean_query}, fetcher=monid_fetcher)
        monid = {
            "youtube": {k: yt[k] for k in ("status", "configured", "endpoint", "error", "fallback") if k in yt},
            "tiktok": {k: tt[k] for k in ("status", "configured", "endpoint", "error", "fallback") if k in tt},
            "status": yt.get("status") if yt.get("status") == tt.get("status") else "mixed",
            "configured": bool(yt.get("configured") or tt.get("configured")),
        }
        for platform, payload, kind in (
            ("youtube", yt, "monid_youtube"),
            ("tiktok", tt, "monid_tiktok"),
        ):
            for item in payload.get("items") or []:
                if not isinstance(item, dict):
                    continue
                monid_items.append(
                    {
                        "kind": kind,
                        "platform": platform,
                        "title": str(item.get("title") or item.get("desc") or "")[:180],
                        "url": str(item.get("url") or item.get("link") or "")[:300],
                    }
                )
                if len(monid_items) >= 12:
                    break
    else:
        monid = {**monid, "youtube": None, "tiktok": None}

    skipped = not bool((monid.get("configured") if isinstance(monid.get("configured"), bool) else False))
    return {
        "ok": True,
        "query": clean_query,
        "monid": monid,
        "monid_items": monid_items,
        "trendradar": trend_hits[:12],
        "sources": sources,
        "fallback": "trendradar_manual" if skipped or monid.get("status") in ("skipped", "error") else None,
    }


def _strip_formula_leaks(text: str, formula: Optional[Dict[str, Any]] = None) -> str:
    out = " ".join(str(text or "").split()).strip()
    if not out:
        return ""
    out = _FORMULA_ID_TOKEN_RE.sub(" ", out)
    if isinstance(formula, dict):
        fname = str(formula.get("name") or "").strip()
        if fname:
            out = re.sub(re.escape(fname), " ", out, flags=re.IGNORECASE)
        fid = str(formula.get("id") or "").strip()
        if fid:
            out = re.sub(r"\b" + re.escape(fid) + r"\b", " ", out, flags=re.IGNORECASE)
    return " ".join(out.split()).strip(" :-")


def _audience_topic(
    source: Optional[Dict[str, Any]] = None,
    formula: Optional[Dict[str, Any]] = None,
    *,
    source_visual_spec: Optional[Dict[str, Any]] = None,
    remake_fidelity: Optional[str] = None,
) -> str:
    spec = load_source_visual_spec(source_visual_spec) or {}
    fidelity = resolve_remake_fidelity(remake_fidelity, source=source)
    if fidelity == FIDELITY_CONCEPT_1TO1 and spec.get("preserve_core_visual"):
        cleaned = _strip_formula_leaks(spec.get("preserve_core_visual"), formula)
        if cleaned:
            return cleaned[:120]
    src = source if isinstance(source, dict) else {}
    for raw in (src.get("query"), src.get("title"), src.get("excerpt")):
        cleaned = _strip_formula_leaks(raw, formula)
        if cleaned and not _META_SEED_RE.fullmatch(cleaned):
            return cleaned[:120]
    return DEFAULT_AUDIENCE_TOPIC


def _v2_title(source: Dict[str, Any], formula: Optional[Dict[str, Any]] = None) -> str:
    topic = _audience_topic(source, formula)
    src_title = str(source.get("title") or "").strip()
    title = topic
    if src_title and title.lower() == src_title.lower():
        title = f"{topic} retake"
    return title[:120]


def _audience_premise(topic: str) -> str:
    return f"{topic}: a scene for the audience (sketch, demo, story, or visual short)."


def _audience_hook(topic: str) -> str:
    return f"{topic} starts mid-action."


def _audience_script_lines(topic: str) -> List[str]:
    return [
        f"Cold open on {topic}.",
        "Stay in the scene. No host intro.",
        "Land the twist, then cut.",
    ]


def _viewer_facing_blob(v2: Dict[str, Any]) -> str:
    script = v2.get("script_lines") if v2.get("script_lines") is not None else v2.get("script")
    if isinstance(script, (list, tuple)):
        script_blob = " ".join(str(x) for x in script)
    else:
        script_blob = str(script or "")
    return " ".join(
        [
            str(v2.get("title") or ""),
            str(v2.get("hook") or ""),
            str(v2.get("premise") or ""),
            script_blob,
        ]
    )


def _resolve_allow_meta(plan: Dict[str, Any], allow_meta_content: Optional[bool]) -> bool:
    if allow_meta_content is not None:
        return bool(allow_meta_content)
    return bool(plan.get("allow_meta_content"))


def resolve_remake_fidelity(
    requested: Optional[str] = None,
    *,
    plan: Optional[Dict[str, Any]] = None,
    source: Optional[Dict[str, Any]] = None,
) -> str:
    """Default concept_1to1 when the user points at a specific viral reference video."""
    raw = str(requested or "").strip()
    if not raw and isinstance(plan, dict):
        raw = str(plan.get("remake_fidelity") or "").strip()
    key = raw.lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "1to1": FIDELITY_CONCEPT_1TO1,
        "1_1": FIDELITY_CONCEPT_1TO1,
        "concept": FIDELITY_CONCEPT_1TO1,
        "visual_1to1": FIDELITY_CONCEPT_1TO1,
        "loose": FIDELITY_LOOSE_FORMULA,
        "formula": FIDELITY_LOOSE_FORMULA,
        "remix": FIDELITY_LOOSE_FORMULA,
    }
    key = aliases.get(key, key)
    if key in REMAKE_FIDELITIES:
        return key
    src = source if isinstance(source, dict) else (plan.get("source") if isinstance(plan, dict) else {}) or {}
    if src.get("url") or src.get("path") or src.get("kind") in {"manual_url", "manual_file"}:
        return FIDELITY_CONCEPT_1TO1
    return DEFAULT_REMAKE_FIDELITY


def recommend_production_route(
    source_visual_spec: Optional[Dict[str, Any]] = None,
    remake_fidelity: Optional[str] = None,
    *,
    force_stock_remix: bool = False,
) -> Dict[str, Any]:
    """Pick Seedance/stylized 1:1 vs real-footage remix from a watched source spec. Never Grok video."""
    from studio.code_animation import (
        CODE_ANIMATION_ENGINES,
        is_code_animation_spec,
        recommend_code_animation_engine,
    )

    fidelity = resolve_remake_fidelity(remake_fidelity)
    spec = load_source_visual_spec(source_visual_spec) or {}
    if isinstance(source_visual_spec, dict):
        for key in ("code_animation_engine", "engine"):
            if source_visual_spec.get(key):
                spec[key] = source_visual_spec[key]
    style = str(spec.get("visual_style") or "")
    stylized = is_stylized_meme_spec(spec)
    forbidden = ["grok_video", "GenerateVideo", ROUTE_STATIC_SLIDESHOW]
    if is_code_animation_spec(spec):
        engine = recommend_code_animation_engine(spec)
        if engine not in CODE_ANIMATION_ENGINES:
            engine = "kinetic_meme_2d"
        return {
            "route": ROUTE_CODE_ANIMATION,
            "secondary": ROUTE_STYLIZED_COMPOSITE,
            "alt_route": ROUTE_EXTERNAL_AI,
            "block_stock": False,
            "force_stock_remix": False,
            "forbidden": forbidden,
            "engine": engine,
            "code_animation_engine": engine,
            "note": (
                "Code-driven HTML/Canvas/WebGL animation (zero AI video credits). "
                f"Engine {engine}. Never Grok GenerateVideo."
            ),
        }
    if stylized and fidelity == FIDELITY_CONCEPT_1TO1:
        if force_stock_remix:
            return {
                "route": ROUTE_REAL_FOOTAGE,
                "secondary": ROUTE_EXTERNAL_AI,
                "alt_route": ROUTE_STYLIZED_COMPOSITE,
                "block_stock": False,
                "force_stock_remix": True,
                "forbidden": forbidden,
                "engine": None,
                "note": "User forced stock remix on a stylized 1:1 concept.",
            }
        return {
            "route": ROUTE_EXTERNAL_AI,
            "secondary": ROUTE_STYLIZED_COMPOSITE,
            "alt_route": ROUTE_STYLIZED_COMPOSITE,
            "block_stock": True,
            "force_stock_remix": False,
            "forbidden": forbidden + [ROUTE_REAL_FOOTAGE],
            "engine": "seedance_2_6",
            "code": ROUTE_MISMATCH_CODE,
            "note": (
                "Stylized/meme/fisheye 1:1 remake must not mash stock B-roll. "
                "Use Seedance 2.6 or stylized_composite_1to1. Pass --force-stock-remix to override."
            ),
        }
    if style in ("real_world_multi_clip", "real_world_single_shot", "talking_head") or not stylized:
        return {
            "route": ROUTE_REAL_FOOTAGE,
            "secondary": ROUTE_EXTERNAL_AI,
            "alt_route": None,
            "block_stock": False,
            "force_stock_remix": False,
            "forbidden": forbidden,
            "engine": None,
            "note": "Real-world footage remix (native 9:16 crop).",
        }
    return {
        "route": ROUTE_EXTERNAL_AI,
        "secondary": ROUTE_STYLIZED_COMPOSITE,
        "alt_route": ROUTE_STYLIZED_COMPOSITE,
        "block_stock": True,
        "forbidden": forbidden + [ROUTE_REAL_FOOTAGE],
        "engine": "seedance_2_6",
        "code": ROUTE_MISMATCH_CODE,
        "note": "Stylized concept routed to external full-motion AI.",
    }


def resolve_production_route(
    requested: Optional[str] = None,
    *,
    allow_static_slideshow: bool = False,
    plan: Optional[Dict[str, Any]] = None,
    source_visual_spec: Optional[Dict[str, Any]] = None,
    remake_fidelity: Optional[str] = None,
    force_stock_remix: bool = False,
) -> Dict[str, Any]:
    """Default Mode 3 to real-footage remix. Ken Burns slideshow is opt-in only. Never Grok video."""
    raw = str(requested or "").strip()
    if not raw and isinstance(plan, dict):
        raw = str(plan.get("production_route") or "").strip()
    key = raw.lower().replace("-", "_").replace(" ", "_")
    spec = source_visual_spec
    if spec is None and isinstance(plan, dict):
        spec = plan.get("source_visual_spec") if isinstance(plan.get("source_visual_spec"), dict) else None
    fidelity = resolve_remake_fidelity(remake_fidelity, plan=plan)
    rec = recommend_production_route(
        spec if isinstance(spec, dict) else None,
        fidelity,
        force_stock_remix=force_stock_remix or bool(isinstance(plan, dict) and plan.get("force_stock_remix")),
    )
    if key in FORBIDDEN_VIDEO_ENGINES or key in {"grok_video", "generate_video"}:
        raise ValueError("Grok video (GenerateVideo) is forbidden for Mode 3. Use real_footage_remix.")
    if key in _STATIC_ROUTE_IDS or (raw and _KEN_BURNS_RE.search(raw)):
        if not allow_static_slideshow and not (isinstance(plan, dict) and plan.get("allow_static_slideshow")):
            raise ValueError(
                "Static Ken Burns photo slideshow (gambar bergerak) is blocked in Mode 3. "
                "Pass --allow-static-slideshow to opt in, or use real_footage_remix."
            )
        return {
            "route": ROUTE_STATIC_SLIDESHOW,
            "secondary": SECONDARY_PRODUCTION_ROUTE,
            "allow_static_slideshow": True,
            "forbidden": ["grok_video", "GenerateVideo"],
            "recommended": rec,
        }
    from studio.code_animation import CODE_ANIMATION_ENGINES, recommend_code_animation_engine

    if key in (ROUTE_CODE_ANIMATION, "code_animation", "code_anim") or key in CODE_ANIMATION_ENGINES:
        engine = key if key in CODE_ANIMATION_ENGINES else recommend_code_animation_engine(
            spec if isinstance(spec, dict) else None
        )
        if engine not in CODE_ANIMATION_ENGINES:
            engine = "kinetic_meme_2d"
        return {
            "route": ROUTE_CODE_ANIMATION,
            "engine": engine,
            "code_animation_engine": engine,
            "secondary": ROUTE_STYLIZED_COMPOSITE,
            "allow_static_slideshow": False,
            "forbidden": ["grok_video", "GenerateVideo", ROUTE_STATIC_SLIDESHOW],
            "recommended": rec,
        }
    if key in (
        "external_full_motion_ai",
        "seedance",
        "seedance_2_6",
        "seedance26",
        ROUTE_STYLIZED_COMPOSITE,
        "stylized_composite",
    ):
        route = ROUTE_STYLIZED_COMPOSITE if "stylized" in key else ROUTE_EXTERNAL_AI
        return {
            "route": route,
            "engine": "seedance_2_6",
            "secondary": ROUTE_STYLIZED_COMPOSITE,
            "allow_static_slideshow": False,
            "forbidden": ["grok_video", "GenerateVideo"],
            "recommended": rec,
        }
    if key in (ROUTE_REAL_FOOTAGE, "real_footage", "stock_remix", "broll_remix"):
        if rec.get("block_stock") and not force_stock_remix:
            raise RemakeClosedError(
                ROUTE_MISMATCH_CODE,
                rec.get("note")
                or "Stock B-roll mashup is blocked for stylized 1:1 remakes. Pass --force-stock-remix.",
            )
        return {
            "route": ROUTE_REAL_FOOTAGE,
            "secondary": SECONDARY_PRODUCTION_ROUTE,
            "allow_static_slideshow": bool(allow_static_slideshow),
            "forbidden": ["grok_video", "GenerateVideo", ROUTE_STATIC_SLIDESHOW],
            "recommended": rec,
        }
    if rec.get("block_stock") and not force_stock_remix:
        return {
            "route": rec["route"],
            "engine": rec.get("engine"),
            "secondary": rec.get("secondary") or ROUTE_STYLIZED_COMPOSITE,
            "allow_static_slideshow": False,
            "forbidden": list(rec.get("forbidden") or ["grok_video", "GenerateVideo"]),
            "recommended": rec,
        }
    return {
        "route": rec.get("route") or DEFAULT_PRODUCTION_ROUTE,
        "secondary": rec.get("secondary") or SECONDARY_PRODUCTION_ROUTE,
        "allow_static_slideshow": bool(allow_static_slideshow),
        "forbidden": ["grok_video", "GenerateVideo", ROUTE_STATIC_SLIDESHOW],
        "engine": rec.get("engine"),
        "recommended": rec,
    }


def detect_egm_meta(plan: Dict[str, Any]) -> List[str]:
    """Return viewer-facing meta/tutorial hits. Internal blueprint is ignored."""
    v2 = plan.get("original_v2") if isinstance(plan.get("original_v2"), dict) else {}
    blob = _viewer_facing_blob(v2)
    hits: List[str] = []
    seen = set()
    for match in _EGM_META_RE.finditer(blob):
        token = match.group(0).strip()
        key = token.lower()
        if token and key not in seen:
            seen.add(key)
            hits.append(token)
    if _FORMULA_ID_TOKEN_RE.search(blob):
        hits.append("formula-id")
    title = str(v2.get("title") or "").strip()
    if title and _META_SEED_RE.fullmatch(title):
        hits.append(title)
    fname = str(plan.get("formula_name") or "").strip()
    if fname and len(fname) >= 4 and fname.lower() in title.lower():
        hits.append(fname)
    return hits


def _split_preserve_texts(raw: Any) -> List[str]:
    chunks: List[str] = []
    if raw is None:
        return chunks
    if isinstance(raw, (list, tuple)):
        for item in raw:
            chunks.extend(_split_preserve_texts(item))
        return chunks
    text = str(raw or "")
    for part in re.split(r"[;\n]+", text):
        cleaned = " ".join(part.split()).strip()
        if cleaned:
            chunks.append(cleaned)
    return chunks


def lock_preserve_core(
    source: Optional[Dict[str, Any]] = None,
    formula: Optional[Dict[str, Any]] = None,
    original_v2: Optional[Dict[str, Any]] = None,
    *,
    preserve_core: Any = None,
    source_visual_spec: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Lock 1-2 sacred source elements (Jiwa Viral) as do-not-cut before critique."""
    texts: List[str] = []
    seen = set()
    spec = load_source_visual_spec(source_visual_spec) or {}
    if spec_is_verified(spec) and spec.get("preserve_core_visual") and preserve_core is None:
        texts.append(_scrub_text(spec.get("preserve_core_visual"), "preserve_core")[:180])
        seen.add(texts[0].lower())
    for item in _split_preserve_texts(preserve_core):
        cleaned = _scrub_text(item, "preserve_core")
        key = cleaned.lower()
        if not cleaned or key in seen:
            continue
        seen.add(key)
        texts.append(cleaned)
        if len(texts) >= MAX_PRESERVE_CORE:
            break
    elements: List[Dict[str, Any]] = []
    if texts:
        kinds = ("sacred", "sacred")
        for idx, text in enumerate(texts):
            elements.append(
                {
                    "id": f"pc{idx + 1}",
                    "kind": kinds[idx],
                    "text": text[:180],
                    "do_not_cut": True,
                }
            )
    else:
        src = source if isinstance(source, dict) else {}
        form = formula if isinstance(formula, dict) else {}
        v2 = original_v2 if isinstance(original_v2, dict) else {}
        hook = str(form.get("hook_0_3s") or v2.get("hook") or "").strip()
        visual = str(v2.get("opening_directive") or form.get("hook_0_3s") or "").strip()
        if hook:
            elements.append(
                {
                    "id": "pc1",
                    "kind": "hook_tension",
                    "text": hook[:180],
                    "do_not_cut": True,
                }
            )
        if visual and visual.lower() not in seen:
            seen.add(visual.lower())
            if visual.lower() != hook.lower() and len(elements) < MAX_PRESERVE_CORE:
                elements.append(
                    {
                        "id": f"pc{len(elements) + 1}",
                        "kind": "visual_beat",
                        "text": visual[:180],
                        "do_not_cut": True,
                    }
                )
        if not elements:
            seed = str(src.get("title") or src.get("query") or "raw energy").strip() or "raw energy"
            elements.append(
                {
                    "id": "pc1",
                    "kind": "raw_energy",
                    "text": seed[:180],
                    "do_not_cut": True,
                }
            )
    return {
        "label": PRESERVE_CORE_LABEL,
        "do_not_cut": True,
        "elements": elements[:MAX_PRESERVE_CORE],
    }


def _preserve_core_texts(plan: Dict[str, Any]) -> List[str]:
    pc = plan.get("preserve_core") if isinstance(plan.get("preserve_core"), dict) else {}
    out: List[str] = []
    for item in pc.get("elements") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if text:
            out.append(text)
    return out


def _uses_s00_assets(plan: Dict[str, Any]) -> bool:
    if plan.get("uses_s00_assets") is not None:
        return bool(plan.get("uses_s00_assets"))
    return bool(
        plan.get("uses_character_assets") or plan.get("character_preset") or plan.get("product_ref")
    )


def _plan_dest_dir(data_dir: Optional[Path], src: Dict[str, Any]) -> Path:
    root = Path(data_dir) if data_dir is not None else Path.cwd() / ".muse7"
    slug = re.sub(r"[^a-z0-9]+", "-", str(src.get("title") or src.get("query") or "source").lower()).strip("-")[:24]
    slug = slug or "source"
    dest = root / "remake" / slug / "dissect"
    dest.mkdir(parents=True, exist_ok=True)
    return dest


def attach_source_visual_spec(
    plan: Dict[str, Any],
    spec: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    out = dict(plan)
    loaded = load_source_visual_spec(spec)
    if loaded is None:
        loaded = unverified_source_spec()
    out["source_visual_spec"] = loaded
    out["source_visual_verified"] = bool(loaded.get("source_visual_verified"))
    return out


def require_source_visual_verified(
    plan: Optional[Dict[str, Any]],
    *,
    allow_unverified_source: bool = False,
) -> Dict[str, Any]:
    plan_d = plan if isinstance(plan, dict) else {}
    spec = load_source_visual_spec(plan_d.get("source_visual_spec")) or {}
    if spec_is_verified(spec):
        return spec
    if allow_unverified_source or bool(plan_d.get("allow_unverified_source")):
        return spec if spec else unverified_source_spec(reason="allow_unverified_source")
    raise unverified_source_error()


def plan_remake(
    source: Optional[Dict[str, Any]] = None,
    *,
    query: str = "",
    url: Optional[str] = None,
    source_file: Optional[Path] = None,
    source_video: Optional[Path] = None,
    formula_id: Optional[str] = None,
    market: Optional[str] = None,
    character_preset: Optional[str] = None,
    product_ref: Optional[str] = None,
    uses_character_assets: Optional[bool] = None,
    uses_s00_assets: Optional[bool] = None,
    preserve_core: Any = None,
    allow_meta_content: bool = False,
    allow_static_slideshow: bool = False,
    production_route: Optional[str] = None,
    remake_fidelity: Optional[str] = None,
    source_visual_spec: Optional[Any] = None,
    allow_unverified_source: bool = False,
    force_stock_remix: bool = False,
    data_dir: Optional[Path] = None,
    persist: bool = True,
    ytdlp_runner: Any = None,
    ytdlp_which: Any = None,
    code_animation_engine: Optional[str] = None,
) -> Dict[str, Any]:
    """Build an original V2 plan: lock preserve_core, then borrow skeleton, never copy the source."""
    src = dict(source or {})
    if url:
        src.update(_manual_url_source(url))
    local_media = source_file if source_file is not None else source_video
    if local_media is not None:
        src.update(_manual_file_source(Path(local_media)))
    if query and not src.get("query"):
        src["query"] = _scrub_text(query, "query")
    if not src.get("kind"):
        src["kind"] = "query" if src.get("query") else "unspecified"

    spec = load_source_visual_spec(source_visual_spec) or load_source_visual_spec(src.get("source_visual_spec"))
    dissect_target = src.get("path") or (str(local_media) if local_media is not None else None) or src.get("url") or url
    if spec is None and dissect_target:
        dest = _plan_dest_dir(data_dir, src)
        spec = dissect_source_video(
            str(dissect_target),
            dest,
            ytdlp_runner=ytdlp_runner,
            ytdlp_which=ytdlp_which,
            persist=persist,
        )
    if spec is None:
        if not allow_unverified_source:
            raise unverified_source_error()
        spec = unverified_source_spec(reason="allow_unverified_source")
    elif not spec_is_verified(spec) and not allow_unverified_source:
        raise unverified_source_error()
    if code_animation_engine:
        spec["code_animation_engine"] = str(code_animation_engine)
        if not production_route:
            production_route = ROUTE_CODE_ANIMATION

    fidelity = resolve_remake_fidelity(remake_fidelity, source=src)
    rec = recommend_production_route(spec, fidelity, force_stock_remix=force_stock_remix)

    formula = match_formula(
        src,
        query=str(src.get("query") or query or ""),
        formula_id=formula_id,
        market=market,
        data_dir=data_dir,
    )
    if not isinstance(formula, dict):
        raise ValueError("No TrendRadar formula cached; run muse7agency trend sync --json or pass --formula Fxx")

    overrides = formula_brief_overrides(formula)
    stage_c = stage_c_audio_vfx(formula)
    if uses_s00_assets is not None:
        uses_assets = bool(uses_s00_assets)
    elif uses_character_assets is not None:
        uses_assets = bool(uses_character_assets)
    else:
        uses_assets = bool(character_preset or product_ref)
    markets = {str(item).strip().upper() for item in (formula.get("markets") or []) if str(item).strip()}
    sfx_palette = ["bell_chime"] if markets & {"JP", "KR"} else ["diegetic", "bell_chime"]
    hook_theory = str(formula.get("hook_0_3s") or "Open with a concrete stake in the first 3s.")
    topic = _audience_topic(src, formula, source_visual_spec=spec, remake_fidelity=fidelity)
    if fidelity == FIDELITY_CONCEPT_1TO1:
        copy_policy = (
            "1:1 concept & visual remake: preserve lens, framing, mood, overlay gag, and audio vibe; "
            "change only the specific subject/character/animal/language/execution. Never invent an unrelated plot."
        )
    else:
        copy_policy = "borrow structural skeleton only; never copy shots, script, audio, or likeness"
    borrow = {
        "audience_visible": False,
        "formula_id": str(formula.get("id") or ""),
        "formula_name": str(formula.get("name") or ""),
        "hook_tension": hook_theory,
        "hook_0_3s": hook_theory,
        "pacing": list(formula.get("structure") or []),
        "visual_beat": str(stage_c.get("opening_directive") or STAGE_C_CLIP_NOTES["opening_0_3s"]),
        "copy_policy": copy_policy,
        "notes": "TrendRadar dissection is internal behind-the-scenes; never shown to the audience",
        "remake_fidelity": fidelity,
    }
    original_v2 = {
        "title": _v2_title(src, formula),
        "premise": _audience_premise(topic),
        "hook": _audience_hook(topic),
        "script_lines": _audience_script_lines(topic),
        "audience_facing": True,
        "opening_camera": stage_c["opening_camera"],
        "opening_directive": stage_c["opening_directive"],
        "sfx_palette": sfx_palette,
        "forbidden_sfx": ["whoosh", "glitch", "bass_drop"],
        "cut_on_beat": False,
        "structure": list(borrow["pacing"]),
        "duration_sec": overrides.get("target_duration_sec"),
    }
    locked = lock_preserve_core(
        src,
        formula,
        original_v2,
        preserve_core=preserve_core if preserve_core is not None else src.get("preserve_core"),
        source_visual_spec=spec,
    )
    route_info = resolve_production_route(
        production_route,
        allow_static_slideshow=allow_static_slideshow,
        source_visual_spec=spec,
        remake_fidelity=fidelity,
        force_stock_remix=force_stock_remix,
    )
    verified = spec_is_verified(spec)
    qa_stamp = "PASS" if verified else "BLOCKED"
    plan = {
        "ok": True,
        "created_at": now_iso(),
        "source": src,
        "formula_id": str(formula.get("id") or ""),
        "formula_name": str(formula.get("name") or ""),
        "hook_id": overrides.get("hook_id"),
        "preserve_core": locked,
        "source_visual_spec": spec,
        "source_visual_verified": verified,
        "remake_fidelity": fidelity,
        "allow_unverified_source": bool(allow_unverified_source),
        "force_stock_remix": bool(force_stock_remix),
        "qa_stamp": qa_stamp,
        "recommended_route": rec,
        "stage_c": {
            **stage_c,
            "sfx_rule": STAGE_C_CLIP_NOTES["sfx"],
            "cut_on_beat": STAGE_C_CLIP_NOTES["cut_on_beat"],
            "notes": dict(STAGE_C_CLIP_NOTES),
        },
        "borrow": borrow,
        "internal_blueprint": dict(borrow),
        "original_v2": original_v2,
        "allow_meta_content": bool(allow_meta_content),
        "production_route": route_info["route"],
        "secondary_route": route_info["secondary"],
        "allow_static_slideshow": bool(route_info.get("allow_static_slideshow")),
        "forbidden_routes": list(route_info.get("forbidden") or []),
        "code_animation_engine": (
            str(route_info.get("code_animation_engine") or route_info.get("engine") or "")
            if route_info["route"] == ROUTE_CODE_ANIMATION
            else None
        ),
        "anti_plagiarism": True,
        "uses_s00_assets": uses_assets,
        "uses_character_assets": uses_assets,
        "character_preset": str(character_preset or "") or None,
        "product_ref": str(product_ref or "") or None,
        "gate_sequence": list(GATE_SEQUENCE),
        "gates_required": list(GATE_SEQUENCE),
        "preserve_core_user_supplied": preserve_core is not None or bool(src.get("preserve_core")),
        "spec_visual_anchors": visual_anchors_from_spec(spec),
    }
    from studio.footage_remix import attach_plan_visual_beats

    plan = attach_plan_visual_beats(
        plan,
        user_preserve=bool(plan.get("preserve_core_user_supplied")),
        source_visual_spec=spec,
        remake_fidelity=fidelity,
    )
    if persist and data_dir is not None:
        _write_remake_state(Path(data_dir), {"plan": plan, "updated_at": now_iso()})
    return plan


def _plan_corpus(plan: Dict[str, Any]) -> str:
    v2 = plan.get("original_v2") if isinstance(plan.get("original_v2"), dict) else {}
    borrow = plan.get("borrow") if isinstance(plan.get("borrow"), dict) else {}
    protected = {t.lower() for t in _preserve_core_texts(plan)}
    script = v2.get("script_lines") if v2.get("script_lines") is not None else v2.get("script")
    if isinstance(script, (list, tuple)):
        script_blob = " ".join(str(x) for x in script)
    else:
        script_blob = str(script or "")
    parts = [
        str(v2.get("title") or ""),
        str(v2.get("hook") or ""),
        str(v2.get("premise") or ""),
        script_blob,
        str(borrow.get("copy_policy") or ""),
        " ".join(str(x) for x in (v2.get("sfx_palette") or [])),
        " ".join(str(x) for x in (v2.get("structure") or [])),
    ]
    kept: List[str] = []
    for part in parts:
        low = part.lower()
        if low and low not in protected:
            kept.append(part)
    return " ".join(kept)


def evaluate_egm_brainstorm(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Diverge first: 3 audience-facing V2 angles that keep preserve_core. Zero critique."""
    elements = _preserve_core_texts(plan)
    core_join = "; ".join(elements) if elements else ""
    src = plan.get("source") if isinstance(plan.get("source"), dict) else {}
    v2 = plan.get("original_v2") if isinstance(plan.get("original_v2"), dict) else {}
    topic = _audience_topic(src)
    v2_title = str(v2.get("title") or "").strip()
    if v2_title and not _EGM_META_RE.search(v2_title) and not _META_SEED_RE.fullmatch(v2_title):
        topic = v2_title.replace(" retake", "").strip() or topic
    keep = core_join or "locked source charm"
    angles = [
        {
            "id": "A1",
            "name": "cold_open",
            "keeps_preserve_core": True,
            "pitch": f"Keep {keep}. Cold-open inside {topic}: first 3s is the scene itself.",
        },
        {
            "id": "A2",
            "name": "visual_first",
            "keeps_preserve_core": True,
            "pitch": f"Keep {keep}. Open on the visual of {topic}, then land the twist in-scene.",
        },
        {
            "id": "A3",
            "name": "proof_then_twist",
            "keeps_preserve_core": True,
            "pitch": f"Keep {keep}. One proof beat of {topic}, then the original twist.",
        },
    ]
    passed = len(elements) >= 1 and len(angles) == 3 and all(a["keeps_preserve_core"] for a in angles)
    return {
        "command": "/egm brainstorm",
        "mode": "diverge",
        "zero_critique": True,
        "passed": passed,
        "status": "READY" if passed else "FAIL",
        "angles": angles,
        "angle_count": len(angles),
        "preserve_core_intact": bool(elements),
        "note": "explore 3 audience-facing V2 angles; do not critique; do not cut preserve_core",
    }


def _finding_targets_preserve_core(message: str, core_texts: List[str]) -> bool:
    blob = str(message or "").lower()
    if not blob:
        return False
    for text in core_texts:
        token = text.lower().strip()
        if token and token in blob:
            return True
        for word in re.findall(r"[a-z0-9]{4,}", token):
            if word in blob:
                return True
    return False


def _is_flatten_finding(rule_id: str, message: str, core_texts: List[str]) -> bool:
    rid = str(rule_id or "").upper()
    msg = str(message or "")
    if rid in {"CRITIC-05"}:
        return True
    if _FLATTEN_RE.search(msg) and (not _EXECUTION_DEFECT_RE.search(msg) or _finding_targets_preserve_core(msg, core_texts)):
        return True
    if _finding_targets_preserve_core(msg, core_texts) and not _EXECUTION_DEFECT_RE.search(msg):
        return True
    return False


def evaluate_egm_review(
    plan: Dict[str, Any],
    critic_report: Optional[Dict[str, Any]] = None,
    *,
    allow_meta_content: Optional[bool] = None,
) -> Dict[str, Any]:
    """Execution-only critic: slop, static 0-3s, confusing payoff, copying, meta. Never cut preserve_core."""
    blockers: List[Dict[str, str]] = []
    majors: List[Dict[str, str]] = []
    nits: List[Dict[str, str]] = []
    dropped: List[Dict[str, str]] = []
    v2 = plan.get("original_v2") if isinstance(plan.get("original_v2"), dict) else {}
    src = plan.get("source") if isinstance(plan.get("source"), dict) else {}
    core_texts = _preserve_core_texts(plan)
    pc = plan.get("preserve_core") if isinstance(plan.get("preserve_core"), dict) else {}
    allow_meta = _resolve_allow_meta(plan, allow_meta_content)
    if not pc.get("do_not_cut") or not core_texts:
        blockers.append({"id": "EGM-CORE", "message": "preserve_core (Jiwa Viral) is missing or not locked do-not-cut"})

    if not plan.get("anti_plagiarism"):
        blockers.append({"id": "EGM-COPY", "message": "Plan missing anti-plagiarism lock"})
    src_title = str(src.get("title") or "").strip()
    v2_title = str(v2.get("title") or "").strip()
    if src_title and v2_title and src_title.lower() == v2_title.lower():
        blockers.append({"id": "EGM-COPY", "message": "V2 title copies the source title"})
    if not allow_meta:
        meta_hits = detect_egm_meta(plan)
        if meta_hits:
            blockers.append(
                {
                    "id": "EGM-META",
                    "message": (
                        "Viewer-facing V2 slipped into meta/tutorial commentary "
                        f"({', '.join(meta_hits[:4])}); TrendRadar bedah stays internal"
                    ),
                }
            )

    cam = str(v2.get("opening_camera") or "").strip().lower()
    directive = str(v2.get("opening_directive") or "").strip()
    if not cam or cam in ("static", "none", "still", "no_motion"):
        blockers.append({"id": "EGM-STAGE-C", "message": "Opening 0-3s is static or missing camera motion"})
    elif _STATIC_OPENING_RE.search(directive) and not re.search(
        r"\b(?:never|not|jangan|bukan)\s+static\b", directive, re.IGNORECASE
    ):
        blockers.append({"id": "EGM-STAGE-C", "message": "Opening 0-3s is static or missing camera motion"})

    route = str(plan.get("production_route") or "").strip().lower().replace("-", "_")
    visual_blob = " ".join(
        [
            route,
            str(plan.get("visual_mode") or ""),
            str(v2.get("visual_mode") or ""),
            str(v2.get("render_mode") or ""),
            " ".join(str(x) for x in (v2.get("visual_sources") or [])),
        ]
    )
    opted_static = bool(plan.get("allow_static_slideshow"))
    if (route in _STATIC_ROUTE_IDS or _KEN_BURNS_RE.search(visual_blob)) and not opted_static:
        blockers.append(
            {
                "id": "EGM-STATIC-SLIDESHOW",
                "message": (
                    "Mode 3 defaulted to a static Ken Burns photo slideshow (gambar bergerak). "
                    "Use real_footage_remix, or pass --allow-static-slideshow to opt in."
                ),
            }
        )

    spec = load_source_visual_spec(plan.get("source_visual_spec")) or {}
    fidelity = resolve_remake_fidelity(plan.get("remake_fidelity"), plan=plan)
    rec = recommend_production_route(
        spec,
        fidelity,
        force_stock_remix=bool(plan.get("force_stock_remix")),
    )
    if rec.get("block_stock") and route == ROUTE_REAL_FOOTAGE and not plan.get("force_stock_remix"):
        blockers.append(
            {
                "id": ROUTE_MISMATCH_CODE,
                "message": str(
                    rec.get("note")
                    or "Stock B-roll mashup is blocked for stylized 1:1 remakes. Pass --force-stock-remix."
                ),
            }
        )

    footage_candidates = plan.get("footage_candidates")
    if not isinstance(footage_candidates, list):
        produce = plan.get("produce") if isinstance(plan.get("produce"), dict) else {}
        sources = produce.get("sources") if isinstance(produce.get("sources"), dict) else {}
        footage_candidates = sources.get("videos") if isinstance(sources.get("videos"), list) else []
    if footage_candidates and not bool(plan.get("allow_unmatched_broll")):
        from studio.footage_remix import evaluate_visual_relevance

        vis = evaluate_visual_relevance(
            plan,
            footage_candidates,
            clip_map=plan.get("clip_map") if isinstance(plan.get("clip_map"), dict) else None,
            allow_unmatched_broll=False,
            allow_wikimedia_broll=bool(plan.get("allow_wikimedia_broll")),
            stock_status=plan.get("stock_status") if isinstance(plan.get("stock_status"), dict) else None,
        )
        if not vis.get("passed"):
            blockers.append(
                {
                    "id": str(vis.get("code") or "REMAKE-VISUAL-MISMATCH"),
                    "message": str(vis.get("error") or "Candidate footage does not cover required visual_anchors"),
                }
            )

    palette = " ".join(str(x) for x in (v2.get("sfx_palette") or []))
    if _SPAM_SFX_RE.search(palette):
        blockers.append({"id": "EGM-SFX", "message": "SFX palette includes whoosh/glitch/bass_drop"})
    if v2.get("cut_on_beat") is True:
        majors.append({"id": "EGM-BEAT", "message": "Plan forces cut-on-beat against Stage C K03"})

    structure = v2.get("structure") if isinstance(v2.get("structure"), list) else []
    payoff_blob = " ".join(str(x) for x in structure).lower()
    if not structure:
        majors.append({"id": "EGM-PAYOFF", "message": "Confusing payoff: V2 structure is empty"})
    elif not re.search(r"\b(?:payoff|reveal|twist|result|close|ending|cta)\b", payoff_blob):
        nits.append({"id": "EGM-PAYOFF", "message": "Payoff beat is implicit; keep it readable without flattening preserve_core"})

    corpus = _plan_corpus(plan)
    for hit in scan_unslop(corpus, severity="ERROR"):
        span = str(hit.get("matched_span") or hit.get("message") or "")
        if _finding_targets_preserve_core(span, core_texts) and not _EXECUTION_DEFECT_RE.search(span):
            dropped.append(
                {
                    "id": str(hit.get("rule_id") or "UNSLOP"),
                    "message": "dropped: would flatten preserve_core",
                }
            )
            continue
        blockers.append(
            {
                "id": str(hit.get("rule_id") or "UNSLOP"),
                "message": str(hit.get("message") or "anti-slop"),
            }
        )

    if isinstance(critic_report, dict):
        for finding in critic_report.get("findings") or []:
            if not isinstance(finding, dict):
                continue
            sev = str(finding.get("severity") or "").upper()
            item = {
                "id": str(finding.get("rule_id") or "CRITIC"),
                "message": str(finding.get("message") or sev),
            }
            if _is_flatten_finding(item["id"], item["message"], core_texts):
                dropped.append({**item, "reason": "preserve_core_do_not_cut"})
                continue
            if sev == "ERROR" or sev == "BLOCKER":
                blockers.append(item)
            elif sev in ("WARN", "MAJOR"):
                majors.append(item)
            else:
                nits.append(item)

    passed = len(blockers) == 0 and len(majors) <= 2
    return {
        "command": "/egm review full critic",
        "scope": "execution",
        "scope_defects": list(EGM_REVIEW_SCOPE),
        "preserve_core_protected": True,
        "allow_meta_content": allow_meta,
        "forbidden": "do not sanitize or cut preserve_core to make it safe or textbook",
        "dropped_flatten_attempts": dropped,
        "passed": passed,
        "blockers": blockers,
        "majors": majors,
        "nits": nits,
        "blocker_count": len(blockers),
        "major_count": len(majors),
        "anti_slop": len(blockers) == 0,
    }


def evaluate_ugc_reviewtest(
    plan: Dict[str, Any],
    *,
    character_profile: Optional[Dict[str, Any]] = None,
    reviewtest_report: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """S00 QC only when uses_s00_assets=True. Faceless remakes skip as not_applicable."""
    uses_assets = _uses_s00_assets(plan)
    if not uses_assets:
        return {
            "command": "/ugc reviewtest",
            "passed": True,
            "status": "skipped",
            "reason": "not_applicable",
            "blocks": False,
            "s00_required": False,
            "note": "faceless/motion/diagram/stylized remakes skip S00 reviewtest",
        }
    findings: List[str] = []
    profile = character_profile if isinstance(character_profile, dict) else {}
    if plan.get("character_preset"):
        anchor = str(profile.get("anchor_status") or "")
        if anchor != "LOCKED":
            findings.append("S00 character anchor is not LOCKED")
    if plan.get("product_ref") and not str(plan.get("product_ref") or "").strip():
        findings.append("product_ref empty")
    if reviewtest_report is None:
        findings.append("ugc reviewtest report missing")
    elif isinstance(reviewtest_report, dict):
        status = str(reviewtest_report.get("status") or "").upper()
        ok = bool(reviewtest_report.get("ok") or reviewtest_report.get("passed")) or status in {
            "PASS",
            "OK",
        }
        if not ok:
            findings.append("ugc reviewtest did not PASS")
    else:
        findings.append("ugc reviewtest report invalid")
    passed = not findings
    return {
        "command": "/ugc reviewtest",
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "findings": findings,
        "s00_required": True,
        "blocks": True,
        "reason": "uses_s00_assets",
    }


def run_gates(
    plan: Dict[str, Any],
    *,
    critic_report: Optional[Dict[str, Any]] = None,
    reviewtest_report: Optional[Dict[str, Any]] = None,
    video_qa_report: Optional[Dict[str, Any]] = None,
    character_profile: Optional[Dict[str, Any]] = None,
    mp4_path: Optional[Path] = None,
    episode: Optional[Dict[str, Any]] = None,
    data_dir: Optional[Path] = None,
    persist: bool = True,
    allow_meta_content: Optional[bool] = None,
    allow_unverified_source: bool = False,
    allow_letterbox: bool = False,
    silent_ok: bool = False,
) -> Dict[str, Any]:
    """Fail-closed sequence: brainstorm -> execution review -> conditional S00 -> video_qa."""
    critic = critic_report
    if critic is None and isinstance(episode, dict):
        critic = evaluate_critic(episode, strict=True, data_dir=data_dir)
    spec = load_source_visual_spec(plan.get("source_visual_spec")) or {}
    verified = spec_is_verified(spec)
    source_gate = {
        "passed": verified,
        "status": "PASS" if verified else "FAIL",
        "error_code": None if verified else SOURCE_UNVERIFIED_CODE,
        "source_visual_verified": verified,
        "qa_stamp": "PASS" if verified else "BLOCKED",
        "message": None if verified else str(unverified_source_error()),
    }
    brainstorm = evaluate_egm_brainstorm(plan)
    egm = evaluate_egm_review(plan, critic, allow_meta_content=allow_meta_content)
    if not verified:
        egm_blockers = list(egm.get("blockers") or [])
        egm_blockers.append(
            {
                "id": SOURCE_UNVERIFIED_CODE,
                "message": str(unverified_source_error()),
            }
        )
        egm = dict(egm)
        egm["blockers"] = egm_blockers
        egm["blocker_count"] = len(egm_blockers)
        egm["passed"] = False
    ugc = evaluate_ugc_reviewtest(
        plan,
        character_profile=character_profile,
        reviewtest_report=reviewtest_report,
    )
    vqa = evaluate_video_qa(
        mp4_path=mp4_path,
        report=video_qa_report,
        allow_letterbox=allow_letterbox,
        silent_ok=silent_ok,
    )
    ugc_ok = bool(ugc.get("passed")) or (
        ugc.get("status") == "skipped" and ugc.get("reason") == "not_applicable"
    )
    passed = bool(
        verified and brainstorm.get("passed") and egm.get("passed") and ugc_ok and vqa.get("ok")
    )
    stamp = "PASS" if passed else ("WARN" if (allow_unverified_source and not verified) else "FAIL")
    if not verified:
        stamp = "BLOCKED"
    payload = {
        "ok": passed,
        "status": "PASS" if passed else "FAIL",
        "error_code": None if passed else (SOURCE_UNVERIFIED_CODE if not verified else None),
        "gates_stamp": stamp,
        "qa_stamp": stamp,
        "source_visual_verified": verified,
        "source_visual_gate": source_gate,
        "gate_sequence": list(GATE_SEQUENCE),
        "preserve_core": plan.get("preserve_core"),
        "egm_brainstorm": brainstorm,
        "egm_review": egm,
        "ugc_reviewtest": ugc,
        "video_qa": vqa,
        "formula_id": plan.get("formula_id"),
        "updated_at": now_iso(),
    }
    if persist and data_dir is not None:
        _write_remake_state(
            Path(data_dir),
            {"plan": plan, "gates": payload, "updated_at": payload["updated_at"]},
        )
    return payload


def remake_state_path(data_dir: Path) -> Path:
    return Path(data_dir) / "remake" / "status.json"


def _write_remake_state(data_dir: Path, payload: Dict[str, Any]) -> None:
    path = remake_state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _read_remake_state(data_dir) or {}
    merged = dict(existing)
    merged.update(payload)
    atomic_write_json(path, merged)


def _read_remake_state(data_dir: Path) -> Optional[Dict[str, Any]]:
    path = remake_state_path(data_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def remake_status(data_dir: Path) -> Dict[str, Any]:
    state = _read_remake_state(data_dir) or {}
    plan = state.get("plan") if isinstance(state.get("plan"), dict) else None
    gates = state.get("gates") if isinstance(state.get("gates"), dict) else None
    produce = state.get("produce") if isinstance(state.get("produce"), dict) else None
    return {
        "ok": True,
        "has_plan": plan is not None,
        "has_gates": gates is not None,
        "has_produce": produce is not None,
        "plan": plan,
        "gates": gates,
        "produce": produce,
        "monid": monid_status(),
        "default_production_route": DEFAULT_PRODUCTION_ROUTE,
        "updated_at": state.get("updated_at"),
    }


def _stylized_composite_pack(plan: Dict[str, Any], spec: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "ok": False,
        "status": "needs_external_engine",
        "production_route": str(plan.get("production_route") or ROUTE_STYLIZED_COMPOSITE),
        "engine": "seedance_2_6",
        "forbidden": ["grok_video", "GenerateVideo", ROUTE_REAL_FOOTAGE],
        "source_visual_spec": spec,
        "prompt_pack": {
            "lens": spec.get("camera_lens"),
            "background": spec.get("background_type"),
            "overlay_props": list(spec.get("overlay_props") or []),
            "audio_vibe": spec.get("audio_vibe"),
            "mood": spec.get("mood"),
            "preserve_core_visual": spec.get("preserve_core_visual"),
            "visual_style": spec.get("visual_style"),
            "ffmpeg_blueprint": (
                "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920 "
                "+ overlay 2D props + cute-audio bed. Never letterbox 16:9 into 9:16."
            ),
            "seedance_prompt": spec.get("preserve_core_visual") or "",
        },
        "note": "Video AI stays OFF unless the user turns it on. Never Grok video.",
        "a5": "Draft saja. Posting hanya setelah persetujuan eksplisit (A5).",
    }


def produce_remake(
    plan: Optional[Dict[str, Any]] = None,
    *,
    query: str = "",
    url: Optional[str] = None,
    source_file: Optional[Path] = None,
    source_videos: Optional[List[Path]] = None,
    footage_dir: Optional[Path] = None,
    formula_id: Optional[str] = None,
    market: Optional[str] = None,
    voiceover: Optional[Path] = None,
    transcript_path: Optional[Path] = None,
    hook_text: Optional[str] = None,
    allow_static_slideshow: bool = False,
    production_route: Optional[str] = None,
    remake_fidelity: Optional[str] = None,
    force_720p: bool = False,
    dest_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    persist: bool = True,
    cfg: Any = None,
    ytdlp_runner: Any = None,
    ytdlp_which: Any = None,
    stock_http_get: Any = None,
    use_stock: bool = True,
    allow_unmatched_broll: bool = False,
    silent_ok: bool = False,
    bgm: Optional[Path] = None,
    clip_map: Optional[Dict[str, Any]] = None,
    allow_unverified_source: bool = False,
    force_stock_remix: bool = False,
    allow_wikimedia_broll: bool = False,
    allow_letterbox: bool = False,
    source_visual_spec: Optional[Any] = None,
    code_animation_engine: Optional[str] = None,
) -> Dict[str, Any]:
    """Produce Mode 3 V2 via real-footage remix. Static slideshow is opt-in only."""
    from studio.footage_remix import produce_real_footage_remix

    if data_dir is None and cfg is not None and getattr(cfg, "data_dir", None) is not None:
        data_dir = Path(cfg.data_dir)
    resolved_plan = dict(plan or {})
    locals_list: List[Path] = list(source_videos or [])
    if source_file is not None:
        locals_list.append(Path(source_file))
    first_local = locals_list[0] if locals_list else source_file
    if not resolved_plan:
        resolved_plan = plan_remake(
            query=query,
            url=url,
            source_file=first_local,
            formula_id=formula_id,
            market=market,
            allow_static_slideshow=allow_static_slideshow,
            production_route=production_route,
            remake_fidelity=remake_fidelity,
            source_visual_spec=source_visual_spec,
            allow_unverified_source=allow_unverified_source,
            force_stock_remix=force_stock_remix,
            data_dir=data_dir,
            persist=persist,
            ytdlp_runner=ytdlp_runner,
            ytdlp_which=ytdlp_which,
            code_animation_engine=code_animation_engine,
        )
    else:
        spec = load_source_visual_spec(source_visual_spec) or load_source_visual_spec(
            resolved_plan.get("source_visual_spec")
        )
        if spec is None:
            target = None
            if first_local is not None:
                target = str(first_local)
            elif url:
                target = url
            elif isinstance(resolved_plan.get("source"), dict):
                target = resolved_plan["source"].get("path") or resolved_plan["source"].get("url")
            if target:
                dest = _plan_dest_dir(data_dir, resolved_plan.get("source") or {"query": query})
                spec = dissect_source_video(
                    target,
                    dest,
                    ytdlp_runner=ytdlp_runner,
                    ytdlp_which=ytdlp_which,
                    persist=persist,
                )
        if spec is None:
            if not allow_unverified_source:
                raise unverified_source_error()
            spec = unverified_source_spec(reason="allow_unverified_source")
        resolved_plan = attach_source_visual_spec(resolved_plan, spec)
        if remake_fidelity:
            resolved_plan["remake_fidelity"] = resolve_remake_fidelity(remake_fidelity, plan=resolved_plan)
        resolved_plan["allow_unverified_source"] = bool(allow_unverified_source)
        resolved_plan["force_stock_remix"] = bool(force_stock_remix)
    spec = load_source_visual_spec(resolved_plan.get("source_visual_spec")) or {}
    engine_name = str(
        code_animation_engine
        or resolved_plan.get("code_animation_engine")
        or ""
    ).strip()
    if engine_name:
        spec["code_animation_engine"] = engine_name
        resolved_plan["code_animation_engine"] = engine_name
        if not production_route:
            production_route = ROUTE_CODE_ANIMATION
    if not spec_is_verified(spec) and not allow_unverified_source:
        raise unverified_source_error()
    fidelity = resolve_remake_fidelity(remake_fidelity, plan=resolved_plan)
    resolved_plan["remake_fidelity"] = fidelity
    route_info = resolve_production_route(
        production_route,
        allow_static_slideshow=allow_static_slideshow,
        plan=resolved_plan,
        source_visual_spec=spec,
        remake_fidelity=fidelity,
        force_stock_remix=force_stock_remix,
    )
    resolved_plan["production_route"] = route_info["route"]
    resolved_plan["allow_static_slideshow"] = bool(route_info.get("allow_static_slideshow"))
    rec = route_info.get("recommended") if isinstance(route_info.get("recommended"), dict) else recommend_production_route(
        spec, fidelity, force_stock_remix=force_stock_remix
    )
    if rec.get("block_stock") and route_info["route"] == ROUTE_REAL_FOOTAGE and not force_stock_remix:
        raise RemakeClosedError(
            ROUTE_MISMATCH_CODE,
            rec.get("note")
            or "Stock B-roll mashup is blocked for stylized 1:1 remakes. Pass --force-stock-remix.",
        )
    if route_info["route"] == ROUTE_STATIC_SLIDESHOW:
        payload = {
            "ok": False,
            "status": "static_slideshow_opt_in",
            "production_route": ROUTE_STATIC_SLIDESHOW,
            "error": (
                "Static Ken Burns slideshow opted in, but remake produce will not generate "
                "gambar bergerak. Use studio brief/step for photo cards, or supply real footage."
            ),
            "a5": "Draft saja. Posting hanya setelah persetujuan eksplisit (A5).",
        }
        if persist and data_dir is not None:
            _write_remake_state(Path(data_dir), {"plan": resolved_plan, "produce": payload, "updated_at": now_iso()})
        return payload
    if route_info["route"] == ROUTE_CODE_ANIMATION:
        from studio.code_animation import produce_code_animation, scene_spec_from_plan

        scene = scene_spec_from_plan(
            resolved_plan,
            spec,
            engine=str(route_info.get("code_animation_engine") or route_info.get("engine") or engine_name or ""),
        )
        dest = Path(dest_dir) if dest_dir is not None else (
            Path(data_dir) / "remake" / "code_anim" if data_dir is not None else None
        )
        payload = produce_code_animation(scene, dest_dir=dest)
        payload["production_route"] = ROUTE_CODE_ANIMATION
        payload["source_visual_spec"] = spec
        if persist and data_dir is not None:
            slim = {k: v for k, v in payload.items() if k not in {"audio_command", "ffmpeg_command"}}
            _write_remake_state(
                Path(data_dir),
                {"plan": resolved_plan, "produce": slim, "updated_at": now_iso()},
            )
        return payload
    if route_info["route"] in (ROUTE_EXTERNAL_AI, ROUTE_STYLIZED_COMPOSITE):
        payload = _stylized_composite_pack(resolved_plan, spec)
        payload["production_route"] = route_info["route"]
        payload["engine"] = route_info.get("engine") or "seedance_2_6"
        if persist and data_dir is not None:
            _write_remake_state(Path(data_dir), {"plan": resolved_plan, "produce": payload, "updated_at": now_iso()})
        return payload
    kwargs: Dict[str, Any] = {
        "plan": resolved_plan,
        "url": url or (resolved_plan.get("source") or {}).get("url"),
        "source_videos": locals_list or None,
        "footage_dir": footage_dir,
        "query": query or str((resolved_plan.get("source") or {}).get("query") or ""),
        "voiceover": voiceover,
        "transcript_path": transcript_path,
        "hook_text": hook_text,
        "force_720p": force_720p,
        "dest_dir": dest_dir,
        "use_stock": use_stock,
        "cfg": cfg,
        "allow_unmatched_broll": allow_unmatched_broll,
        "silent_ok": silent_ok,
        "bgm": bgm,
        "clip_map": clip_map,
        "allow_wikimedia_broll": allow_wikimedia_broll,
        "allow_letterbox": allow_letterbox,
    }
    if ytdlp_runner is not None:
        kwargs["ytdlp_runner"] = ytdlp_runner
    if ytdlp_which is not None:
        kwargs["ytdlp_which"] = ytdlp_which
    if stock_http_get is not None:
        kwargs["stock_http_get"] = stock_http_get
    result = produce_real_footage_remix(**kwargs)
    if persist and data_dir is not None:
        _write_remake_state(
            Path(data_dir),
            {"plan": resolved_plan, "produce": result, "updated_at": result.get("updated_at") or now_iso()},
        )
    return result


def build_remake_hub() -> Dict[str, Any]:
    return {
        "trigger": "/remake",
        "action": "menu",
        "commands": [
            "muse7agency remake search --query \"sketsa anak kost\" --json",
            "muse7agency remake dissect --source-video <mp4|url> --json",
            "muse7agency remake plan --query \"review kopi susu\" --formula F03 --preserve-core \"timing komedi\" --json",
            "muse7agency remake produce --source-video <mp4> --json",
            "muse7agency remake gates --json",
            "muse7agency remake status --json",
        ],
        "production_route": DEFAULT_PRODUCTION_ROUTE,
        "secondary_route": SECONDARY_PRODUCTION_ROUTE,
        "code_animation_route": ROUTE_CODE_ANIMATION,
        "code_animation_engines": ["kinetic_meme_2d", "pixel_sim_explainer", "threejs_retro_3d"],
        "remake_fidelity": DEFAULT_REMAKE_FIDELITY,
        "forbidden_routes": ["static_photo_slideshow", "grok_video", "GenerateVideo"],
        "skip_character_visual": True,
        "skip_s00": True,
        "preserve_core": {
            "label": PRESERVE_CORE_LABEL,
            "do_not_cut": True,
            "note": "lock 1-2 sacred source elements before brainstorm or critique",
        },
        "gate_sequence": [
            "remake dissect (source_visual_verified, fail-closed)",
            "dissect_lock_preserve_core",
            "/egm brainstorm (diverge, 3 audience-facing V2 angles, zero critique)",
            "/egm review (execution-only; never cut preserve_core; EGM-META blocks tutorial V2)",
            "/ugc reviewtest (only uses_s00_assets=True; else skipped not_applicable)",
            "real_footage_remix produce (yt-dlp / stock / local) + video_qa.py PASS",
            "code_animation_render produce (HTML/Canvas/WebGL __renderFrame + FFmpeg, zero AI video credits)",
        ],
        "gates": [
            "lock preserve_core (Jiwa Viral, do-not-cut)",
            "/egm brainstorm (3 audience-facing V2 angles, zero critique)",
            "/egm review full critic (execution-only: slop, static 0-3s, confusing payoff, copying, meta tutorial)",
            "/ugc reviewtest (S00 only when uses_s00_assets=True)",
            "FFmpeg mastering + video_qa.py PASS",
        ],
        "stage_c": dict(STAGE_C_CLIP_NOTES),
        "monid": monid_status(),
        "copy_policy": "borrow structural skeleton only; never copy shots, script, audio, or likeness",
        "audience_rule": (
            "V2 is the actual audience video (sketch, product demo, story, visual short). "
            "TrendRadar dissection stays internal. Never a meta tutorial unless --allow-meta-content."
        ),
    }
