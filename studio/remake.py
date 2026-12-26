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


def _v2_title(source: Dict[str, Any], formula: Dict[str, Any]) -> str:
    src_title = str(source.get("title") or "").strip()
    fname = str(formula.get("name") or "formula").strip()
    seed = src_title or str(source.get("query") or "hook")
    return f"V2 {fname}: {seed}"[:120]


def plan_remake(
    source: Optional[Dict[str, Any]] = None,
    *,
    query: str = "",
    url: Optional[str] = None,
    source_file: Optional[Path] = None,
    formula_id: Optional[str] = None,
    market: Optional[str] = None,
    character_preset: Optional[str] = None,
    product_ref: Optional[str] = None,
    uses_character_assets: Optional[bool] = None,
    data_dir: Optional[Path] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """Build an original V2 plan: borrow skeleton, enforce Stage C, never copy the source."""
    src = dict(source or {})
    if url:
        src.update(_manual_url_source(url))
    if source_file is not None:
        src.update(_manual_file_source(Path(source_file)))
    if query and not src.get("query"):
        src["query"] = _scrub_text(query, "query")
    if not src.get("kind"):
        src["kind"] = "query" if src.get("query") else "unspecified"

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
    uses_assets = bool(
        uses_character_assets
        if uses_character_assets is not None
        else (character_preset or product_ref)
    )
    markets = {str(item).strip().upper() for item in (formula.get("markets") or []) if str(item).strip()}
    sfx_palette = ["bell_chime"] if markets & {"JP", "KR"} else ["diegetic", "bell_chime"]
    borrow = {
        "hook_tension": str(formula.get("hook_0_3s") or "Open with a concrete stake in the first 3s."),
        "pacing": list(formula.get("structure") or []),
        "visual_beat": str(stage_c.get("opening_directive") or STAGE_C_CLIP_NOTES["opening_0_3s"]),
        "copy_policy": "borrow structural skeleton only; never copy shots, script, audio, or likeness",
    }
    original_v2 = {
        "title": _v2_title(src, formula),
        "hook": borrow["hook_tension"],
        "opening_camera": stage_c["opening_camera"],
        "opening_directive": stage_c["opening_directive"],
        "sfx_palette": sfx_palette,
        "forbidden_sfx": ["whoosh", "glitch", "bass_drop"],
        "cut_on_beat": False,
        "structure": list(borrow["pacing"]),
        "duration_sec": overrides.get("target_duration_sec"),
    }
    plan = {
        "ok": True,
        "created_at": now_iso(),
        "source": src,
        "formula_id": str(formula.get("id") or ""),
        "formula_name": str(formula.get("name") or ""),
        "hook_id": overrides.get("hook_id"),
        "stage_c": {
            **stage_c,
            "sfx_rule": STAGE_C_CLIP_NOTES["sfx"],
            "cut_on_beat": STAGE_C_CLIP_NOTES["cut_on_beat"],
            "notes": dict(STAGE_C_CLIP_NOTES),
        },
        "borrow": borrow,
        "original_v2": original_v2,
        "anti_plagiarism": True,
        "uses_character_assets": uses_assets,
        "character_preset": str(character_preset or "") or None,
        "product_ref": str(product_ref or "") or None,
        "gates_required": ["egm_review", "ugc_reviewtest", "video_qa"],
    }
    if persist and data_dir is not None:
        _write_remake_state(Path(data_dir), {"plan": plan, "updated_at": now_iso()})
    return plan


def _plan_corpus(plan: Dict[str, Any]) -> str:
    v2 = plan.get("original_v2") if isinstance(plan.get("original_v2"), dict) else {}
    borrow = plan.get("borrow") if isinstance(plan.get("borrow"), dict) else {}
    return " ".join(
        [
            str(v2.get("title") or ""),
            str(v2.get("hook") or ""),
            str(borrow.get("hook_tension") or ""),
            str(borrow.get("copy_policy") or ""),
            " ".join(str(x) for x in (v2.get("sfx_palette") or [])),
            " ".join(str(x) for x in (v2.get("structure") or [])),
        ]
    )


def evaluate_egm_review(
    plan: Dict[str, Any],
    critic_report: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """EGM full critic: 0 Blockers, majors <= 2, anti-slop. Fail-closed."""
    blockers: List[Dict[str, str]] = []
    majors: List[Dict[str, str]] = []
    nits: List[Dict[str, str]] = []
    v2 = plan.get("original_v2") if isinstance(plan.get("original_v2"), dict) else {}
    src = plan.get("source") if isinstance(plan.get("source"), dict) else {}

    if not plan.get("anti_plagiarism"):
        blockers.append({"id": "EGM-COPY", "message": "Plan missing anti-plagiarism lock"})
    src_title = str(src.get("title") or "").strip()
    v2_title = str(v2.get("title") or "").strip()
    if src_title and v2_title and src_title.lower() == v2_title.lower():
        blockers.append({"id": "EGM-COPY", "message": "V2 title copies the source title"})

    cam = str(v2.get("opening_camera") or "").strip().lower()
    directive = str(v2.get("opening_directive") or "").strip()
    if not cam or cam in ("static", "none", "still", "no_motion"):
        blockers.append({"id": "EGM-STAGE-C", "message": "Opening 0-3s is static or missing camera motion"})
    elif _STATIC_OPENING_RE.search(directive) and not re.search(
        r"\b(?:never|not|jangan|bukan)\s+static\b", directive, re.IGNORECASE
    ):
        blockers.append({"id": "EGM-STAGE-C", "message": "Opening 0-3s is static or missing camera motion"})

    palette = " ".join(str(x) for x in (v2.get("sfx_palette") or []))
    if _SPAM_SFX_RE.search(palette):
        blockers.append({"id": "EGM-SFX", "message": "SFX palette includes whoosh/glitch/bass_drop"})
    if v2.get("cut_on_beat") is True:
        majors.append({"id": "EGM-BEAT", "message": "Plan forces cut-on-beat against Stage C K03"})

    corpus = _plan_corpus(plan)
    for hit in scan_unslop(corpus, severity="ERROR"):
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
            if sev == "ERROR" or sev == "BLOCKER":
                blockers.append(item)
            elif sev in ("WARN", "MAJOR"):
                majors.append(item)
            else:
                nits.append(item)

    passed = len(blockers) == 0 and len(majors) <= 2
    return {
        "command": "/egm review full critic",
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
    """S00 character/asset consistency QC when character or product assets are used."""
    uses_assets = bool(
        plan.get("uses_character_assets") or plan.get("character_preset") or plan.get("product_ref")
    )
    if not uses_assets:
        return {
            "command": "/ugc reviewtest",
            "passed": True,
            "status": "skipped",
            "reason": "no character/product assets",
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
) -> Dict[str, Any]:
    """Fail-closed remake gates: EGM + UGC reviewtest + FFmpeg mastering video_qa."""
    critic = critic_report
    if critic is None and isinstance(episode, dict):
        critic = evaluate_critic(episode, strict=True, data_dir=data_dir)
    egm = evaluate_egm_review(plan, critic)
    ugc = evaluate_ugc_reviewtest(
        plan,
        character_profile=character_profile,
        reviewtest_report=reviewtest_report,
    )
    vqa = evaluate_video_qa(mp4_path=mp4_path, report=video_qa_report)
    passed = bool(egm.get("passed") and ugc.get("passed") and vqa.get("ok"))
    payload = {
        "ok": passed,
        "status": "PASS" if passed else "FAIL",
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
    return {
        "ok": True,
        "has_plan": plan is not None,
        "has_gates": gates is not None,
        "plan": plan,
        "gates": gates,
        "monid": monid_status(),
        "updated_at": state.get("updated_at"),
    }


def build_remake_hub() -> Dict[str, Any]:
    return {
        "trigger": "/remake",
        "action": "menu",
        "commands": [
            "muse7agency remake search --query \"...\" --json",
            "muse7agency remake plan --query \"...\" --formula F03 --json",
            "muse7agency remake gates --json",
            "muse7agency remake status --json",
        ],
        "gates": [
            "/egm review full critic (0 Blockers, majors <= 2, anti-slop)",
            "/ugc reviewtest (S00 when character/product assets are used)",
            "FFmpeg mastering + video_qa.py PASS",
        ],
        "stage_c": dict(STAGE_C_CLIP_NOTES),
        "monid": monid_status(),
        "copy_policy": "borrow structural skeleton only; never copy shots, script, audio, or likeness",
    }
