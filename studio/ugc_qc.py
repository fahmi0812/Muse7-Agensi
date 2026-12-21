"""Deterministic UGC / affiliate short-form video pre-post QC gate (Layer 2)."""
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import load_config
from core.taint_guard import (
    check_no_symlinks,
    check_sensitive_path,
    read_safe_text_file,
    strip_control_and_bidi,
)
from studio.contracts import resolve_overlay_profile
from studio.episodes import atomic_write_json
from studio.growth import audit_compliance
from studio.linter import EN_STOPWORDS, ID_STOPWORDS

VALID_STATUSES: Tuple[str, ...] = (
    "READY_TO_POST",
    "REPAIR_REQUIRED",
    "BLOCKED_MISSING_ASSET",
    "BLOCKED_UNVERIFIED_CLAIM",
)

PLATFORM_SAFE_ZONES: Dict[str, Dict[str, float]] = {
    "tiktok": {"top": 0.10, "bottom": 0.22, "left": 0.06, "right": 0.15},
    "instagram": {"top": 0.10, "bottom": 0.22, "left": 0.06, "right": 0.15},
    "facebook": {"top": 0.10, "bottom": 0.22, "left": 0.06, "right": 0.14},
    "youtube_shorts": {"top": 0.10, "bottom": 0.22, "left": 0.06, "right": 0.15},
}

REQUIRED_PRODUCT_FIELDS: Tuple[str, ...] = (
    "name",
    "shade",
    "store",
    "price",
    "stock",
    "commission",
    "link",
    "bpom",
)

REQUIRED_CONTINUITY_CATEGORIES: Tuple[str, ...] = (
    "face_age_body",
    "hair_outfit_accessories",
    "packaging_cap_label_applicator",
    "props_set_mirror_hands_heels",
    "skin_plastic_bokeh_morphing",
    "before_after_delta",
)

_ASS_OVERRIDE_TAG_RE = re.compile(r"\{\\[^}]*\}")
_HTML_LIGHT_TAG_RE = re.compile(r"</?(?:i|b|u|s|em|strong|font|br)\b[^>]*>", re.IGNORECASE)
_SRT_TIMING_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)
_ASS_TIMING_RE = re.compile(r"(\d+):(\d{2}):(\d{2})\.(\d{2,3})")

_BRACKET_PLACEHOLDER_RE = re.compile(r"\[[^\]\n]{1,80}\]")
_BRACE_PLACEHOLDER_RE = re.compile(r"\{[A-Za-z0-9_:\s-]{1,60}\}")
_INTERNAL_TOKEN_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("TODO", re.compile(r"\btodo\b", re.IGNORECASE)),
    ("TBD", re.compile(r"\btbd\b", re.IGNORECASE)),
    ("FIXME", re.compile(r"\bfixme\b", re.IGNORECASE)),
    ("placeholder", re.compile(r"\bplaceholder\b", re.IGNORECASE)),
    ("tunggu verifikasi", re.compile(r"tunggu\s+verifikasi", re.IGNORECASE)),
    ("menunggu verifikasi", re.compile(r"menunggu\s+verifikasi", re.IGNORECASE)),
    ("isi harga", re.compile(r"isi\s+harga", re.IGNORECASE)),
    ("link final", re.compile(r"link\s+final", re.IGNORECASE)),
    ("lorem ipsum", re.compile(r"lorem\s+ipsum", re.IGNORECASE)),
    ("insert here", re.compile(r"insert\s+here", re.IGNORECASE)),
    ("draft only", re.compile(r"draft\s+only", re.IGNORECASE)),
    ("internal only", re.compile(r"internal\s+only", re.IGNORECASE)),
    ("system instruction", re.compile(r"system\s+instruction", re.IGNORECASE)),
    ("prompt:", re.compile(r"prompt\s*:", re.IGNORECASE)),
)

_ABSOLUTE_CLAIM_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("tahan_24_jam", re.compile(r"tahan\s+24\s*jam", re.IGNORECASE)),
    ("warna_pasti_sama", re.compile(r"warna\s+pasti\s+sama", re.IGNORECASE)),
    ("pasti_cocok_semua_kulit", re.compile(r"pasti\s+cocok\s+(?:di\s+)?semua\s+kulit", re.IGNORECASE)),
    ("seratus_persen_cocok", re.compile(r"100%\s*cocok", re.IGNORECASE)),
    ("dijamin_berhasil", re.compile(r"dijamin\s+berhasil", re.IGNORECASE)),
    ("anti_luntur_seharian", re.compile(r"anti\s+luntur\s+seharian", re.IGNORECASE)),
)

_QUALIFIED_WORDING_RE = re.compile(
    r"\b(?:hasil\s+dapat\s+berbeda|bisa\s+berbeda|tergantung|uji\s+coba|estimasi|sekitar|hingga|sesuai\s+kondisi|results?\s+may\s+vary|depends)\b",
    re.IGNORECASE,
)
_BPOM_IN_TEXT_RE = re.compile(r"\b(?:bpom|pom\s*na|na\s*\d{9,13})\b", re.IGNORECASE)
_AI_DISCLOSURE_RE = re.compile(
    r"(?:\bai\b|sintetis|synthetic|ilustrasi|simulasi|cek\s+swatch\s+resmi|official\s+swatch|bukan\s+hasil\s+asli)",
    re.IGNORECASE,
)
_PUNCT_RE = re.compile(r"[^a-z0-9\s]+")
_CONTENT_TOK_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_STOPWORDS_ALL = ID_STOPWORDS | EN_STOPWORDS
_OVERSIZED_DISC_RE = re.compile(
    r"\b(?:ai|simulasi|synthetic|sintetis|ilustrasi|affiliate)\b",
    re.IGNORECASE,
)
_LIST_CONNECTORS = frozenset({"dan", "and", "atau"})
_SLUG_TOKEN_RE = re.compile(r"^[a-z0-9_@#-]{4,}$")
_IMAGE_EXTS: Tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp")
_MAX_OCR_FRAMES = 12


def _make_finding(
    code: str,
    severity: str,
    category: str,
    message: str,
    *,
    timestamp_sec: Optional[float] = None,
    end_sec: Optional[float] = None,
    location: Optional[str] = None,
    repair_action: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    item: Dict[str, Any] = {
        "code": code,
        "severity": severity,
        "category": category,
        "message": message,
        "timestamp_sec": float(timestamp_sec) if timestamp_sec is not None else None,
        "end_sec": float(end_sec) if end_sec is not None else None,
        "location": location or "",
        "repair_action": repair_action or "",
    }
    if extra:
        item.update(extra)
    return item


def _parse_ass_time(raw: str) -> float:
    m = _ASS_TIMING_RE.match(raw.strip())
    if not m:
        return 0.0
    hh, mm, ss, frac = m.groups()
    denom = 100.0 if len(frac) == 2 else 1000.0
    return int(hh) * 3600 + int(mm) * 60 + int(ss) + int(frac) / denom


def _normalize_bbox(
    raw: Any,
    *,
    width: float = 1080.0,
    height: float = 1920.0,
) -> Optional[Dict[str, float]]:
    coords: Optional[Tuple[float, float, float, float]] = None
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            coords = (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
        except (TypeError, ValueError):
            return None
    elif isinstance(raw, dict):
        try:
            if all(k in raw for k in ("x1", "y1", "x2", "y2")):
                coords = (
                    float(raw["x1"]),
                    float(raw["y1"]),
                    float(raw["x2"]),
                    float(raw["y2"]),
                )
            elif all(k in raw for k in ("x", "y", "w", "h")):
                x = float(raw["x"])
                y = float(raw["y"])
                coords = (x, y, x + float(raw["w"]), y + float(raw["h"]))
        except (TypeError, ValueError):
            return None
    if coords is None or not all(math.isfinite(c) for c in coords):
        return None
    x1, y1, x2, y2 = coords
    if (
        width > 1.0
        and height > 1.0
        and all(0.0 <= c <= 1.0 for c in coords)
    ):
        x1, y1, x2, y2 = x1 * width, y1 * height, x2 * width, y2 * height
    return {"x1": x1, "y1": y1, "x2": x2, "y2": y2}


def _bbox_overlaps(a: Dict[str, float], b: Dict[str, float]) -> bool:
    return a["x1"] < b["x2"] and b["x1"] < a["x2"] and a["y1"] < b["y2"] and b["y1"] < a["y2"]


def _bbox_area(b: Dict[str, float]) -> float:
    return max(0.0, b["x2"] - b["x1"]) * max(0.0, b["y2"] - b["y1"])


def _time_overlaps(a_start: float, a_end: float, b_start: float, b_end: float) -> bool:
    return a_start < b_end and b_start < a_end


def _normalize_sig_text(text: str) -> str:
    lowered = strip_control_and_bidi(str(text or ""), allow_newlines=False).lower()
    stripped = _PUNCT_RE.sub(" ", lowered)
    return " ".join(stripped.split())


def _content_tokens(text: str) -> set:
    clean = strip_control_and_bidi(str(text or ""), allow_newlines=True).lower()
    return {
        tok
        for tok in _CONTENT_TOK_RE.findall(clean)
        if len(tok) >= 2 and tok not in _STOPWORDS_ALL
    }


def _extract_product_name_norm(manifest: Dict[str, Any]) -> str:
    product = manifest.get("product") if isinstance(manifest.get("product"), dict) else {}
    raw_name = product.get("name")
    val = raw_name.get("value") if isinstance(raw_name, dict) else raw_name
    norm = _normalize_sig_text(str(val or ""))
    return norm if len(norm) >= 4 else ""


def _safe_float(val: Any, default: float = 0.0) -> float:
    if isinstance(val, bool) or val is None:
        return default
    try:
        parsed = float(val)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def parse_ass_file(path: Path) -> List[Dict[str, Any]]:
    """Safely parse an ASS subtitle file and strip override tags before placeholder scanning."""
    raw = read_safe_text_file(Path(path), max_bytes=2 * 1024 * 1024)
    events: List[Dict[str, Any]] = []
    in_events = False
    field_order: List[str] = [
        "layer",
        "start",
        "end",
        "style",
        "name",
        "marginl",
        "marginr",
        "marginv",
        "effect",
        "text",
    ]
    for line_no, line in enumerate(raw.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            in_events = stripped.lower() == "[events]"
            continue
        if not in_events:
            continue
        if stripped.lower().startswith("format:"):
            cols = [c.strip().lower() for c in stripped.split(":", 1)[1].split(",")]
            if cols:
                field_order = cols
            continue
        if stripped.lower().startswith("dialogue:"):
            payload = stripped.split(":", 1)[1].lstrip()
            parts = payload.split(",", len(field_order) - 1)
            if len(parts) < len(field_order):
                continue
            row = dict(zip(field_order, parts))
            raw_text = row.get("text", "")
            no_tags = _ASS_OVERRIDE_TAG_RE.sub("", raw_text)
            normalized = no_tags.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
            lines = [ln for ln in normalized.split("\n") if ln.strip() != ""]
            events.append(
                {
                    "start_sec": _parse_ass_time(row.get("start", "0:00:00.00")),
                    "end_sec": _parse_ass_time(row.get("end", "0:00:00.00")),
                    "style": row.get("style", "").strip(),
                    "text": normalized.strip(),
                    "raw_text": raw_text,
                    "line_count": max(1, len(lines)) if normalized.strip() else 0,
                    "location": f"ass:line:{line_no}",
                }
            )
    return events


def parse_srt_file(path: Path) -> List[Dict[str, Any]]:
    """Safely parse an SRT subtitle file and strip light HTML formatting tags."""
    raw = read_safe_text_file(Path(path), max_bytes=2 * 1024 * 1024)
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", raw.strip()) if raw.strip() else []
    cues: List[Dict[str, Any]] = []
    for idx, block in enumerate(blocks, start=1):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip() != ""]
        if not lines:
            continue
        timing_idx = -1
        for i, ln in enumerate(lines):
            if _SRT_TIMING_RE.search(ln):
                timing_idx = i
                break
        if timing_idx < 0:
            continue
        m = _SRT_TIMING_RE.search(lines[timing_idx])
        if not m:
            continue
        h1, m1, s1, ms1, h2, m2, s2, ms2 = (int(g) for g in m.groups())
        start_sec = h1 * 3600 + m1 * 60 + s1 + ms1 / 1000.0
        end_sec = h2 * 3600 + m2 * 60 + s2 + ms2 / 1000.0
        cue_index = lines[0] if timing_idx > 0 and lines[0].isdigit() else str(idx)
        body_lines = [_HTML_LIGHT_TAG_RE.sub("", ln).strip() for ln in lines[timing_idx + 1 :]]
        non_empty = [ln for ln in body_lines if ln]
        cues.append(
            {
                "index": int(cue_index) if str(cue_index).isdigit() else idx,
                "start_sec": start_sec,
                "end_sec": end_sec,
                "text": "\n".join(non_empty),
                "line_count": len(non_empty),
                "location": f"srt:cue:{cue_index}",
            }
        )
    return cues


def scan_placeholders(
    text: str,
    *,
    location: str,
    timestamp_sec: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Scan sanitized text for bracket placeholders, template braces, and internal draft tokens."""
    clean = strip_control_and_bidi(str(text or ""), allow_newlines=True)
    if not clean:
        return []
    findings: List[Dict[str, Any]] = []
    seen: set = set()
    bracket_spans: List[Tuple[int, int]] = []

    for m in _BRACKET_PLACEHOLDER_RE.finditer(clean):
        tok = m.group(0)
        bracket_spans.append(m.span())
        key = ("PLACEHOLDER_BRACKET", tok.lower(), location)
        if key in seen:
            continue
        seen.add(key)
        findings.append(
            _make_finding(
                "PLACEHOLDER_BRACKET",
                "BLOCKER",
                "PLACEHOLDER",
                f"Unresolved bracket placeholder found: {tok}",
                timestamp_sec=timestamp_sec,
                location=location,
                repair_action=f"Replace or remove placeholder {tok} before posting.",
                extra={"matched_text": tok},
            )
        )

    for m in _BRACE_PLACEHOLDER_RE.finditer(clean):
        tok = m.group(0)
        key = ("PLACEHOLDER_BRACE", tok.lower(), location)
        if key in seen:
            continue
        seen.add(key)
        findings.append(
            _make_finding(
                "PLACEHOLDER_BRACE",
                "BLOCKER",
                "PLACEHOLDER",
                f"Unresolved template brace placeholder found: {tok}",
                timestamp_sec=timestamp_sec,
                location=location,
                repair_action=f"Replace or remove template variable {tok} before posting.",
                extra={"matched_text": tok},
            )
        )

    for label, pat in _INTERNAL_TOKEN_PATTERNS:
        for m in pat.finditer(clean):
            span = m.span()
            inside_bracket = any(b0 <= span[0] and span[1] <= b1 for b0, b1 in bracket_spans)
            if inside_bracket:
                continue
            tok = m.group(0)
            key = ("INTERNAL_DRAFT_TOKEN", label.lower(), location)
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                _make_finding(
                    "INTERNAL_DRAFT_TOKEN",
                    "BLOCKER",
                    "PLACEHOLDER",
                    f"Internal draft token found in final text: {tok}",
                    timestamp_sec=timestamp_sec,
                    location=location,
                    repair_action=f"Remove internal token {tok!r} and finalize copy.",
                    extra={"matched_text": tok},
                )
            )
    return findings


def scan_frames_ocr(frames_dir: Optional[Path]) -> Dict[str, Any]:
    """Run optional local Tesseract OCR on frame images to catch burned-in placeholders."""
    tesseract_bin = shutil.which("tesseract")
    if not tesseract_bin:
        return {
            "ocr_status": "UNAVAILABLE",
            "visual_text_verified": False,
            "frames_checked": 0,
            "reason": "tesseract binary not found on host; burned-in frame text not verified",
            "findings": [],
        }

    if frames_dir is None:
        return {
            "ocr_status": "SKIPPED",
            "visual_text_verified": False,
            "frames_checked": 0,
            "reason": "no ocr_frames_dir provided; burned-in frame text not verified",
            "findings": [],
        }

    fdir = Path(frames_dir)
    check_sensitive_path(fdir, label="ocr_frames_dir")
    check_no_symlinks(fdir, label="ocr_frames_dir")
    if not fdir.is_dir():
        return {
            "ocr_status": "SKIPPED",
            "visual_text_verified": False,
            "frames_checked": 0,
            "reason": f"ocr_frames_dir not found: {fdir}",
            "findings": [],
        }

    frames = sorted(
        p for p in fdir.iterdir() if p.is_file() and p.suffix.lower() in _IMAGE_EXTS
    )[:_MAX_OCR_FRAMES]

    if not frames:
        return {
            "ocr_status": "SKIPPED",
            "visual_text_verified": False,
            "frames_checked": 0,
            "reason": f"no image frames found in {fdir}; burned-in frame text not verified",
            "findings": [],
        }

    ocr_env = dict(os.environ)
    env_tmp = str(ocr_env.get("TMPDIR") or "").strip()
    if not env_tmp or env_tmp == "/tmp":
        fallback_tmp = load_config().tmp_dir
        fallback_tmp.mkdir(parents=True, exist_ok=True)
        ocr_env["TMPDIR"] = str(fallback_tmp)

    findings: List[Dict[str, Any]] = []
    extracted_texts: List[str] = []
    checked = 0
    succeeded = 0
    errors: List[str] = []
    for frame in frames:
        check_sensitive_path(frame, label="ocr_frame")
        check_no_symlinks(frame, label="ocr_frame")
        try:
            proc = subprocess.run(
                [tesseract_bin, str(frame), "stdout", "--oem", "1", "--psm", "6"],
                shell=False,
                timeout=10,
                capture_output=True,
                text=True,
                env=ocr_env,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            errors.append(f"{frame.name}: {exc}")
            continue
        checked += 1
        if proc.returncode != 0:
            err_msg = (proc.stderr or "").strip() or f"exit {proc.returncode}"
            errors.append(f"{frame.name}: {err_msg}")
            continue
        succeeded += 1
        if proc.stdout:
            ocr_text = proc.stdout.strip()
            if ocr_text:
                extracted_texts.append(ocr_text)
                findings.extend(
                    scan_placeholders(ocr_text, location=f"ocr:{frame.name}")
                )

    if succeeded == 0 or errors:
        return {
            "ocr_status": "FAILED",
            "visual_text_verified": False,
            "frames_checked": checked,
            "reason": "; ".join(errors) or "no frames successfully OCR-processed",
            "findings": findings,
            "extracted_texts": extracted_texts,
        }

    return {
        "ocr_status": "CHECKED",
        "visual_text_verified": True,
        "frames_checked": checked,
        "reason": "",
        "findings": findings,
        "extracted_texts": extracted_texts,
    }


def _collect_layout_items(
    manifest: Dict[str, Any],
    *,
    width: float = 1080.0,
    height: float = 1920.0,
) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for idx, raw in enumerate(manifest.get("overlays") or []):
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("kind") or raw.get("type") or "text_overlay").strip().lower()
        text = str(raw.get("text") or "")
        info_lines = raw.get("info_lines")
        if isinstance(info_lines, list):
            line_count = len([ln for ln in info_lines if str(ln).strip()])
        elif isinstance(raw.get("line_count"), int):
            line_count = int(raw["line_count"])
        else:
            line_count = len([ln for ln in text.splitlines() if ln.strip()]) if text else 0
        items.append(
            {
                "id": str(raw.get("id") or f"overlay_{idx}"),
                "kind": kind,
                "start_sec": _safe_float(raw.get("start_sec"), 0.0),
                "end_sec": _safe_float(raw.get("end_sec"), 0.0),
                "bbox": _normalize_bbox(raw.get("bbox"), width=width, height=height),
                "text": text,
                "line_count": line_count,
                "is_large_panel": bool(raw.get("is_large_panel", False)),
                "persistent": bool(raw.get("persistent", False)),
                "limited_to_intro_endcard": bool(raw.get("limited_to_intro_endcard", False)),
                "is_disclosure": bool(raw.get("is_disclosure", False)),
                "overflow": bool(raw.get("overflow", False)),
                "is_brand_label": bool(raw.get("is_brand_label", False)),
                "font_size": _safe_float(raw.get("font_size"), 0.0),
                "has_font_size": raw.get("font_size") is not None and not isinstance(raw.get("font_size"), bool),
                "border_px": _safe_float(raw.get("border_px"), 0.0),
                "has_border_px": raw.get("border_px") is not None and not isinstance(raw.get("border_px"), bool),
                "bg_alpha": _safe_float(raw.get("bg_alpha"), 0.0),
                "has_bg_alpha": raw.get("bg_alpha") is not None and not isinstance(raw.get("bg_alpha"), bool),
                "style": str(raw.get("style") or "").strip().lower(),
            }
        )

    for idx, raw in enumerate(manifest.get("subtitles") or []):
        if not isinstance(raw, dict):
            continue
        text = str(raw.get("text") or "")
        if isinstance(raw.get("line_count"), int):
            line_count = int(raw["line_count"])
        else:
            line_count = len([ln for ln in text.splitlines() if ln.strip()]) if text else 0
        items.append(
            {
                "id": str(raw.get("id") or f"sub_{idx}"),
                "kind": "subtitle",
                "start_sec": _safe_float(raw.get("start_sec"), 0.0),
                "end_sec": _safe_float(raw.get("end_sec"), 0.0),
                "bbox": _normalize_bbox(raw.get("bbox"), width=width, height=height),
                "text": text,
                "line_count": line_count,
                "is_large_panel": False,
                "persistent": False,
                "limited_to_intro_endcard": False,
                "is_disclosure": bool(raw.get("is_disclosure", False)),
                "overflow": bool(raw.get("overflow", False)),
                "is_brand_label": False,
                "font_size": _safe_float(raw.get("font_size"), 0.0),
                "has_font_size": raw.get("font_size") is not None and not isinstance(raw.get("font_size"), bool),
                "border_px": _safe_float(raw.get("border_px"), 0.0),
                "has_border_px": raw.get("border_px") is not None and not isinstance(raw.get("border_px"), bool),
                "bg_alpha": _safe_float(raw.get("bg_alpha"), 0.0),
                "has_bg_alpha": raw.get("bg_alpha") is not None and not isinstance(raw.get("bg_alpha"), bool),
                "style": str(raw.get("style") or "").strip().lower(),
            }
        )
    return items


def check_layout_and_safe_zones(
    manifest: Dict[str, Any],
    *,
    platform_override: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Validate overlay/subtitle overlaps, safe-zone margins, panel limits, and brand label size."""
    res = manifest.get("resolution") if isinstance(manifest.get("resolution"), dict) else {}
    raw_w = res.get("width") if "width" in res else manifest.get("width")
    raw_h = res.get("height") if "height" in res else manifest.get("height")
    width = _safe_float(raw_w, 1080.0)
    height = _safe_float(raw_h, 1920.0)
    if width <= 0.0:
        width = 1080.0
    if height <= 0.0:
        height = 1920.0
    frame_area = max(1.0, width * height)

    raw_platform = str(platform_override or manifest.get("platform") or "tiktok").strip().lower()
    if raw_platform not in PLATFORM_SAFE_ZONES:
        raw_platform = "tiktok"
    zones = PLATFORM_SAFE_ZONES[raw_platform]

    items = _collect_layout_items(manifest, width=width, height=height)
    findings: List[Dict[str, Any]] = []
    overlay_profile = resolve_overlay_profile(
        str(manifest.get("style_preset") or ""),
        str(manifest.get("visual_mood") or ""),
    )
    prod_name_norm = _extract_product_name_norm(manifest)

    face_bbox = _normalize_bbox(manifest.get("face_bbox"), width=width, height=height)
    product_bbox = _normalize_bbox(manifest.get("product_bbox"), width=width, height=height)

    important_text_kinds = {
        "subtitle",
        "product_card",
        "end_card",
        "cta",
        "swatch_panel",
        "info_panel",
        "text_overlay",
        "caption",
        "headline",
    }
    bottom_blocker_kinds = {"subtitle", "product_card", "end_card", "cta"}
    brand_kinds = {"brand_label", "logo", "watermark", "brand"}
    panel_overlay_kinds = {"info_panel", "swatch_panel", "product_card", "end_card", "text_overlay", "cta"}
    duplicate_card_kinds = {"product_card", "end_card", "info_panel"}
    top_tight_kinds = {"product_card", "end_card", "info_panel", "text_overlay", "caption", "headline"}

    for item in items:
        bbox = item["bbox"]
        kind = item["kind"]
        t0, t1 = item["start_sec"], item["end_sec"]
        item_id = item["id"]

        if kind == "subtitle" and item["line_count"] > 2:
            sev = "BLOCKER" if item["overflow"] else "MAJOR"
            findings.append(
                _make_finding(
                    "SUBTITLE_TOO_MANY_LINES",
                    sev,
                    "LAYOUT",
                    f"Subtitle {item_id!r} has {item['line_count']} lines (max 2).",
                    timestamp_sec=t0,
                    end_sec=t1,
                    location=item_id,
                    repair_action="Split or shorten subtitle to at most 2 concise lines.",
                )
            )

        if kind == "product_card" and item["line_count"] > 3:
            findings.append(
                _make_finding(
                    "PRODUCT_CARD_OVERLOADED",
                    "MAJOR",
                    "LAYOUT",
                    f"Product card {item_id!r} has {item['line_count']} info lines (max 3).",
                    timestamp_sec=t0,
                    end_sec=t1,
                    location=item_id,
                    repair_action="Trim product card to at most 3 core info lines.",
                )
            )

        is_brand = item["is_brand_label"] or kind in brand_kinds
        if is_brand:
            b_area = _bbox_area(bbox) if bbox else 0.0
            b_w = (bbox["x2"] - bbox["x1"]) if bbox else 0.0
            b_h = (bbox["y2"] - bbox["y1"]) if bbox else 0.0
            oversized = (
                b_area >= 0.03 * frame_area
                or b_w >= 0.28 * width
                or b_h >= 0.08 * height
            )
            bad_persist = item["persistent"] and not item["limited_to_intro_endcard"]
            if bad_persist or oversized:
                findings.append(
                    _make_finding(
                        "BRAND_LABEL_OVERSIZED_PERSISTENT",
                        "MAJOR",
                        "LAYOUT",
                        f"Brand label {item_id!r} is persistent or oversized for short-form UGC.",
                        timestamp_sec=t0,
                        end_sec=t1,
                        location=item_id,
                        repair_action="Shrink brand label below 3% frame area or limit to intro/end-card.",
                    )
                )

        if bbox is not None:
            if kind in important_text_kinds:
                if bbox["y2"] > height * (1.0 - zones["bottom"]):
                    sev = "BLOCKER" if kind in bottom_blocker_kinds else "MAJOR"
                    findings.append(
                        _make_finding(
                            "SAFE_ZONE_BOTTOM_VIOLATION",
                            sev,
                            "SAFE_ZONE",
                            f"Element {item_id!r} ({kind}) enters {raw_platform} bottom caption/cart safe zone.",
                            timestamp_sec=t0,
                            end_sec=t1,
                            location=item_id,
                            repair_action=f"Move {item_id} above y={int(height * (1.0 - zones['bottom']))}px.",
                        )
                    )
                if bbox["x2"] > width * (1.0 - zones["right"]):
                    findings.append(
                        _make_finding(
                            "SAFE_ZONE_RIGHT_VIOLATION",
                            "MAJOR",
                            "SAFE_ZONE",
                            f"Element {item_id!r} ({kind}) enters {raw_platform} right action-button safe zone.",
                            timestamp_sec=t0,
                            end_sec=t1,
                            location=item_id,
                            repair_action=f"Move {item_id} left of x={int(width * (1.0 - zones['right']))}px.",
                        )
                    )
                if bbox["y1"] < height * zones["top"]:
                    findings.append(
                        _make_finding(
                            "SAFE_ZONE_TOP_VIOLATION",
                            "MAJOR",
                            "SAFE_ZONE",
                            f"Element {item_id!r} ({kind}) enters {raw_platform} top UI safe zone.",
                            timestamp_sec=t0,
                            end_sec=t1,
                            location=item_id,
                            repair_action=f"Move {item_id} below y={int(height * zones['top'])}px.",
                        )
                    )
                elif (
                    kind in top_tight_kinds
                    and not item["is_disclosure"]
                    and height * zones["top"] <= bbox["y1"] < height * 0.12
                ):
                    findings.append(
                        _make_finding(
                            "SAFE_ZONE_TOP_TIGHT",
                            "MINOR",
                            "SAFE_ZONE",
                            f"Element {item_id!r} ({kind}) sits close to {raw_platform} top UI safe zone ({bbox['y1'] / height:.3f}).",
                            timestamp_sec=t0,
                            end_sec=t1,
                            location=item_id,
                            repair_action=f"Give top breathing room below y={int(height * 0.12)}px if practical.",
                        )
                    )

            if (
                kind != "subtitle"
                and kind != "swatch_panel"
                and item["has_bg_alpha"]
                and item["bg_alpha"] > 0.0
                and item["has_font_size"]
                and item["font_size"] > 0.0
            ):
                box_w_px = max(1.0, bbox["x2"] - bbox["x1"])
                box_h_px = bbox["y2"] - bbox["y1"]
                if box_h_px > 0.0:
                    fsize = item["font_size"]
                    chars_per_line = max(10, int(box_w_px / (fsize * 0.56)))
                    raw_lines = [ln for ln in item["text"].splitlines() if ln.strip()]
                    if raw_lines:
                        est_lines = sum(max(1, math.ceil(len(ln.strip()) / chars_per_line)) for ln in raw_lines)
                        expected_h = est_lines * fsize * 1.35 + 2.0 * max(12.0, fsize * 0.45)
                        if (expected_h / box_h_px) < 0.55:
                            findings.append(
                                _make_finding(
                                    "EMPTY_BOX_PADDING",
                                    "MAJOR",
                                    "LAYOUT",
                                    f"Overlay {item_id!r} has excessive empty box height (fill ratio {expected_h / box_h_px:.2f} < 0.55).",
                                    timestamp_sec=t0,
                                    end_sec=t1,
                                    location=item_id,
                                    repair_action="Tight-fit background box height to measured wrapped text lines.",
                                )
                            )

            if kind != "brand_label" and kind not in brand_kinds:
                if face_bbox is not None and _bbox_overlaps(bbox, face_bbox):
                    findings.append(
                        _make_finding(
                            "OCCLUDES_FACE",
                            "MAJOR",
                            "LAYOUT",
                            f"Overlay {item_id!r} ({kind}) overlaps protected face region.",
                            timestamp_sec=t0,
                            end_sec=t1,
                            location=item_id,
                            repair_action="Reposition overlay away from the presenter face.",
                        )
                    )
                if product_bbox is not None and _bbox_overlaps(bbox, product_bbox):
                    findings.append(
                        _make_finding(
                            "OCCLUDES_PRODUCT",
                            "MAJOR",
                            "LAYOUT",
                            f"Overlay {item_id!r} ({kind}) overlaps protected product region.",
                            timestamp_sec=t0,
                            end_sec=t1,
                            location=item_id,
                            repair_action="Reposition overlay away from the hero product.",
                        )
                    )

        if kind != "subtitle" and overlay_profile["mode"] == "frameless":
            bad_border = item["has_border_px"] and item["border_px"] > 0.0
            bad_style = item["style"] == "boxed_outline"
            bad_alpha = item["has_bg_alpha"] and item["bg_alpha"] >= 0.65
            if bad_border or bad_style or bad_alpha:
                findings.append(
                    _make_finding(
                        "OVERLAY_STYLE_MISMATCH",
                        "MAJOR",
                        "STYLE",
                        f"Overlay {item_id!r} uses boxed/heavy styling incompatible with frameless profile.",
                        timestamp_sec=t0,
                        end_sec=t1,
                        location=item_id,
                        repair_action="Switch overlay to frameless style (border_px=0, soft shadow, bg_alpha < 0.65).",
                    )
                )

        if kind != "subtitle":
            is_disc_item = item["is_disclosure"] or bool(_OVERSIZED_DISC_RE.search(item["text"]))
            if is_disc_item:
                too_tall_font = item["has_font_size"] and item["font_size"] >= 0.028 * height
                too_tall_box = bbox is not None and (bbox["y2"] - bbox["y1"]) >= 0.08 * height
                if too_tall_font or too_tall_box:
                    findings.append(
                        _make_finding(
                            "OVERSIZED_DISCLOSURE",
                            "MAJOR",
                            "LAYOUT",
                            f"Disclosure overlay {item_id!r} is oversized for a quiet micro-pill.",
                            timestamp_sec=t0,
                            end_sec=t1,
                            location=item_id,
                            repair_action="Reduce disclosure font below 2.8% frame height and box height below 8%.",
                        )
                    )

    for i in range(len(items)):
        a = items[i]
        if a["bbox"] is None:
            continue
        for j in range(i + 1, len(items)):
            b = items[j]
            if b["bbox"] is None:
                continue
            if not _time_overlaps(a["start_sec"], a["end_sec"], b["start_sec"], b["end_sec"]):
                continue
            if not _bbox_overlaps(a["bbox"], b["bbox"]):
                continue
            ov_start = max(a["start_sec"], b["start_sec"])
            ov_end = min(a["end_sec"], b["end_sec"])
            if a["kind"] == "subtitle" and b["kind"] in panel_overlay_kinds:
                hint = (
                    "Move, shorten, or hide subtitle during swatch panel interval."
                    if b["kind"] == "swatch_panel"
                    else f"Move, shorten, or hide subtitle during {b['id']} interval."
                )
                findings.append(
                    _make_finding(
                        "SUBTITLE_OVERLAY_OVERLAP",
                        "BLOCKER",
                        "LAYOUT",
                        f"Subtitle {a['id']!r} overlaps {b['kind']} {b['id']!r} ({ov_start:.1f}-{ov_end:.1f}s).",
                        timestamp_sec=ov_start,
                        end_sec=ov_end,
                        location=f"{a['id']}+{b['id']}",
                        repair_action=hint,
                    )
                )
            elif b["kind"] == "subtitle" and a["kind"] in panel_overlay_kinds:
                hint = (
                    "Move, shorten, or hide subtitle during swatch panel interval."
                    if a["kind"] == "swatch_panel"
                    else f"Move, shorten, or hide subtitle during {a['id']} interval."
                )
                findings.append(
                    _make_finding(
                        "SUBTITLE_OVERLAY_OVERLAP",
                        "BLOCKER",
                        "LAYOUT",
                        f"Subtitle {b['id']!r} overlaps {a['kind']} {a['id']!r} ({ov_start:.1f}-{ov_end:.1f}s).",
                        timestamp_sec=ov_start,
                        end_sec=ov_end,
                        location=f"{b['id']}+{a['id']}",
                        repair_action=hint,
                    )
                )
            elif a["kind"] in panel_overlay_kinds and b["kind"] in panel_overlay_kinds:
                findings.append(
                    _make_finding(
                        "OVERLAY_TEXT_OVERLAP",
                        "BLOCKER",
                        "LAYOUT",
                        f"Overlays {a['id']!r} and {b['id']!r} overlap ({ov_start:.1f}-{ov_end:.1f}s).",
                        timestamp_sec=ov_start,
                        end_sec=ov_end,
                        location=f"{a['id']}+{b['id']}",
                        repair_action="Separate overlay positions or stagger their timing.",
                    )
                )

    sub_items = [it for it in items if it["kind"] == "subtitle" and it["text"].strip()]
    card_items = [it for it in items if it["kind"] in duplicate_card_kinds and it["text"].strip()]
    dup_seen: set = set()
    for sub in sub_items:
        sub_toks = _content_tokens(sub["text"])
        sub_norm = _normalize_sig_text(sub["text"])
        sub_has_disclosure = (
            sub["is_disclosure"]
            or bool(_AI_DISCLOSURE_RE.search(sub["text"]))
            or bool(_QUALIFIED_WORDING_RE.search(sub["text"]))
            or bool(_BPOM_IN_TEXT_RE.search(sub["text"]))
        )
        for card in card_items:
            if not _time_overlaps(sub["start_sec"], sub["end_sec"], card["start_sec"], card["end_sec"]):
                continue
            card_toks = _content_tokens(card["text"])
            card_norm = _normalize_sig_text(card["text"])
            tok_dup = len(sub_toks) >= 2 and bool(card_toks) and (len(sub_toks & card_toks) / float(len(sub_toks))) >= 0.70
            prod_dup = bool(prod_name_norm) and prod_name_norm in sub_norm and prod_name_norm in card_norm
            if not (tok_dup or prod_dup):
                continue
            pair_key = (sub["id"], card["id"])
            if pair_key in dup_seen:
                continue
            dup_seen.add(pair_key)
            ov_start = max(sub["start_sec"], card["start_sec"])
            ov_end = min(sub["end_sec"], card["end_sec"])
            if sub_has_disclosure:
                findings.append(
                    _make_finding(
                        "DUPLICATE_WITH_DISCLOSURE_KEEP_SUBTITLE",
                        "MINOR",
                        "LAYOUT",
                        f"Subtitle {sub['id']!r} repeats card {card['id']!r} text but carries disclosure/qualified wording; keep subtitle.",
                        timestamp_sec=ov_start,
                        end_sec=ov_end,
                        location=f"{sub['id']}+{card['id']}",
                        repair_action="Do not delete spoken disclosure subtitle; shorten card copy instead if desired.",
                    )
                )
            else:
                findings.append(
                    _make_finding(
                        "DUPLICATE_TEXT_SIMULTANEOUS",
                        "BLOCKER",
                        "LAYOUT",
                        f"Subtitle {sub['id']!r} duplicates {card['kind']} {card['id']!r} simultaneously ({ov_start:.1f}-{ov_end:.1f}s).",
                        timestamp_sec=ov_start,
                        end_sec=ov_end,
                        location=f"{sub['id']}+{card['id']}",
                        repair_action="Suppress redundant subtitle while card is shown or diversify copy.",
                    )
                )

    time_points = sorted(
        {it["start_sec"] for it in items} | {it["end_sec"] for it in items}
    )
    large_panel_reported = False
    clutter_reported = False
    for k in range(len(time_points) - 1):
        p0, p1 = time_points[k], time_points[k + 1]
        if p1 <= p0:
            continue
        mid = (p0 + p1) / 2.0
        active = [it for it in items if it["start_sec"] <= mid < it["end_sec"]]
        large_panels = [
            it
            for it in active
            if it["is_large_panel"]
            or (it["bbox"] is not None and _bbox_area(it["bbox"]) >= 0.12 * frame_area)
        ]
        if len(large_panels) > 1 and not large_panel_reported:
            large_panel_reported = True
            names = ", ".join(it["id"] for it in large_panels)
            findings.append(
                _make_finding(
                    "TOO_MANY_LARGE_PANELS",
                    "BLOCKER",
                    "LAYOUT",
                    f"{len(large_panels)} large panels active simultaneously ({names}) at {p0:.1f}-{p1:.1f}s.",
                    timestamp_sec=p0,
                    end_sec=p1,
                    location=names,
                    repair_action="Show at most 1 large panel on screen at a time.",
                )
            )
        non_disc_text = [
            it
            for it in active
            if not it["is_disclosure"] and (it["text"].strip() or it["kind"] in important_text_kinds)
        ]
        if len(non_disc_text) > 3 and not clutter_reported:
            clutter_reported = True
            names = ", ".join(it["id"] for it in non_disc_text)
            findings.append(
                _make_finding(
                    "TEXT_COMPETITION_CLUTTER",
                    "MAJOR",
                    "LAYOUT",
                    f"{len(non_disc_text)} concurrent non-disclosure text elements ({names}) at {p0:.1f}-{p1:.1f}s.",
                    timestamp_sec=p0,
                    end_sec=p1,
                    location=names,
                    repair_action="Reduce simultaneous text elements to at most 3.",
                )
            )

    return findings


def _gather_final_texts(
    manifest: Dict[str, Any],
    extra_texts: Optional[List[str]] = None,
) -> List[str]:
    texts: List[str] = []
    for ov in manifest.get("overlays") or []:
        if isinstance(ov, dict) and ov.get("text"):
            texts.append(str(ov["text"]))
    for sub in manifest.get("subtitles") or []:
        if isinstance(sub, dict) and sub.get("text"):
            texts.append(str(sub["text"]))
    if manifest.get("caption"):
        texts.append(str(manifest["caption"]))
    if extra_texts:
        for t in extra_texts:
            if t:
                texts.append(str(t))
    return texts


def check_claims_factgate(
    manifest: Dict[str, Any],
    *,
    extra_texts: Optional[List[str]] = None,
    assets_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Verify product facts, official assets, claims, BPOM numbers, and bilingual compliance."""
    findings: List[Dict[str, Any]] = []
    final_texts = _gather_final_texts(manifest, extra_texts=extra_texts)
    combined_text = "\n".join(final_texts)

    category = str(manifest.get("compliance_category") or "affiliate").strip().lower()
    is_affiliate = bool(manifest.get("is_affiliate", True))
    if combined_text.strip():
        comp = audit_compliance(
            combined_text,
            category=category,
            is_affiliate=is_affiliate,
            assets_dir=assets_dir,
        )
        for cf in comp.get("findings") or []:
            if cf.get("status") == "fail":
                findings.append(
                    _make_finding(
                        f"COMPLIANCE_{cf.get('rule_id', 'RULE')}",
                        "MAJOR",
                        "COMPLIANCE",
                        f"Compliance flag {cf.get('rule_id')}: {cf.get('matched_text')}",
                        location="final_copy",
                        repair_action=str(cf.get("suggestion") or "Review copy for compliance."),
                    )
                )

    product = manifest.get("product") if isinstance(manifest.get("product"), dict) else {}
    for field_name in REQUIRED_PRODUCT_FIELDS:
        raw_val = product.get(field_name)
        if raw_val is None or raw_val == "":
            findings.append(
                _make_finding(
                    "PRODUCT_FIELD_UNVERIFIED",
                    "BLOCKER",
                    "UNVERIFIED_CLAIM",
                    f"Required product field {field_name!r} is missing (implicit unverified).",
                    location=f"product.{field_name}",
                    repair_action=f"Populate verified product.{field_name} with official source.",
                )
            )
            continue
        if isinstance(raw_val, dict):
            val = raw_val.get("value")
            vstat = str(raw_val.get("verification_status") or "").strip().lower()
            src = str(raw_val.get("source") or "").strip()
            if val is None or str(val).strip() == "":
                findings.append(
                    _make_finding(
                        "PRODUCT_FIELD_UNVERIFIED",
                        "BLOCKER",
                        "UNVERIFIED_CLAIM",
                        f"Product field {field_name!r} value is empty (implicit unverified).",
                        location=f"product.{field_name}",
                        repair_action=f"Fill product.{field_name}.value and verify with source.",
                    )
                )
            elif field_name == "price" and vstat == "snapshot":
                findings.append(
                    _make_finding(
                        "PRICE_SNAPSHOT_IN_FINAL",
                        "BLOCKER",
                        "UNVERIFIED_CLAIM",
                        "Product price uses a snapshot instead of a verified current source.",
                        location="product.price",
                        repair_action="Remove price snapshot from video or verify current price with timestamped source.",
                    )
                )
            elif vstat != "verified" or not src:
                findings.append(
                    _make_finding(
                        "PRODUCT_FIELD_UNVERIFIED",
                        "BLOCKER",
                        "UNVERIFIED_CLAIM",
                        f"Product field {field_name!r} is not verified (status={vstat!r}, source={bool(src)}).",
                        location=f"product.{field_name}",
                        repair_action=f"Set verification_status='verified' with non-empty source for product.{field_name}.",
                    )
                )
        else:
            findings.append(
                _make_finding(
                    "PRODUCT_FIELD_UNVERIFIED",
                    "BLOCKER",
                    "UNVERIFIED_CLAIM",
                    f"Product field {field_name!r} must be a verified object with source (got raw {type(raw_val).__name__}).",
                    location=f"product.{field_name}",
                    repair_action=f"Replace raw product.{field_name} value with {{value, verification_status='verified', source}}.",
                )
            )

    bpom_raw = product.get("bpom")
    bpom_verified = False
    if isinstance(bpom_raw, dict):
        bpom_verified = (
            str(bpom_raw.get("verification_status") or "").strip().lower() == "verified"
            and bool(str(bpom_raw.get("source") or "").strip())
            and bool(str(bpom_raw.get("value") or "").strip())
        )
    if _BPOM_IN_TEXT_RE.search(combined_text) and not bpom_verified:
        findings.append(
            _make_finding(
                "BPOM_UNVERIFIED_IN_FINAL",
                "BLOCKER",
                "UNVERIFIED_CLAIM",
                "BPOM reference/number appears in final text while product.bpom is unverified.",
                location="final_copy",
                repair_action="Remove BPOM claim from video/caption or verify BPOM number with official source.",
            )
        )

    assets = manifest.get("assets") if isinstance(manifest.get("assets"), dict) else {}
    for asset_key in ("product_photo", "swatch_chart", "music"):
        asset = assets.get(asset_key)
        if not isinstance(asset, dict):
            findings.append(
                _make_finding(
                    "MISSING_OFFICIAL_ASSET",
                    "BLOCKER",
                    "MISSING_ASSET",
                    f"Required official asset {asset_key!r} is missing from manifest.assets.",
                    location=f"assets.{asset_key}",
                    repair_action=f"Provide verified official asset metadata for assets.{asset_key}.",
                )
            )
            continue
        is_official = asset.get("official") is True
        vstat = str(asset.get("verification_status") or "").strip().lower()
        if not is_official or vstat != "verified":
            findings.append(
                _make_finding(
                    "MISSING_OFFICIAL_ASSET",
                    "BLOCKER",
                    "MISSING_ASSET",
                    f"Asset {asset_key!r} is not official/verified (official={is_official}, status={vstat!r}).",
                    location=f"assets.{asset_key}",
                    repair_action=f"Attach official verified {asset_key} before posting.",
                )
            )
        if asset_key == "music" and not str(asset.get("license_proof") or "").strip():
            findings.append(
                _make_finding(
                    "MISSING_MUSIC_LICENSE",
                    "BLOCKER",
                    "MISSING_ASSET",
                    "Music asset is missing license_proof.",
                    location="assets.music",
                    repair_action="Add commercial/platform music license proof.",
                )
            )

    claims = manifest.get("claims") if isinstance(manifest.get("claims"), list) else []
    verified_claim_texts: List[str] = []
    for idx, cl in enumerate(claims):
        if not isinstance(cl, dict):
            continue
        cl_id = str(cl.get("id") or f"claim_{idx}")
        cl_text = str(cl.get("text") or "")
        appears = bool(cl.get("appears_in_final", False))
        vstat = str(cl.get("verification_status") or "").strip().lower()
        source = str(cl.get("source") or "").strip()
        checked_at = str(cl.get("checked_at") or "").strip()
        is_snapshot = bool(cl.get("is_price_snapshot", False))
        if vstat == "verified" and source and checked_at:
            verified_claim_texts.append(cl_text.lower())
        if not appears:
            continue
        if is_snapshot:
            findings.append(
                _make_finding(
                    "PRICE_SNAPSHOT_IN_FINAL",
                    "BLOCKER",
                    "UNVERIFIED_CLAIM",
                    f"Claim {cl_id!r} displays a price snapshot in the final video.",
                    location=f"claims.{cl_id}",
                    repair_action="Remove static price snapshot or replace with verified live source notice.",
                )
            )
        elif vstat != "verified" or not source or not checked_at:
            findings.append(
                _make_finding(
                    "UNVERIFIED_CLAIM_IN_FINAL",
                    "BLOCKER",
                    "UNVERIFIED_CLAIM",
                    f"Claim {cl_id!r} appears in final video without verification (status={vstat!r}, source={bool(source)}, checked_at={bool(checked_at)}).",
                    location=f"claims.{cl_id}",
                    repair_action=f"Verify claim {cl_id!r} with source and checked_at, or remove from final video.",
                )
            )

    has_qualified = bool(_QUALIFIED_WORDING_RE.search(combined_text))
    for label, pat in _ABSOLUTE_CLAIM_PATTERNS:
        m = pat.search(combined_text)
        if not m:
            continue
        matched_low = m.group(0).lower()
        covered = any(matched_low in vt for vt in verified_claim_texts) and has_qualified
        if not covered:
            findings.append(
                _make_finding(
                    "ABSOLUTE_CLAIM_UNVERIFIED",
                    "BLOCKER",
                    "UNVERIFIED_CLAIM",
                    f"Unqualified absolute claim detected: {m.group(0)!r} ({label}).",
                    location="final_copy",
                    repair_action="Back claim with official source and add qualified wording, or soften claim.",
                )
            )

    if bool(manifest.get("is_ai_demo", False)) and not _AI_DISCLOSURE_RE.search(combined_text):
        findings.append(
            _make_finding(
                "AI_DEMO_DISCLOSURE_MISSING",
                "MAJOR",
                "DISCLOSURE",
                "AI demo video lacks AI disclosure or instruction to check official swatch.",
                location="final_copy",
                repair_action="Add clear AI illustration disclosure and official swatch check note.",
            )
        )

    return findings


def _has_raw_slug_tag_list(text: str) -> bool:
    """Detect comma-separated lowercase slug/handle lists sharing a >=4-char prefix (e.g. 'foo, foobar')."""
    clean = strip_control_and_bidi(str(text or ""), allow_newlines=True)
    for line in clean.splitlines():
        if "," not in line:
            continue
        raw_parts = [p.strip().rstrip("!?.:;").strip() for p in line.split(",")]
        parts = [p for p in raw_parts if p and p.lower() not in _LIST_CONNECTORS and p != "&"]
        if len(parts) < 2:
            continue
        # Exclude lines containing Title-Case items or connector prose lists
        slugs: List[str] = []
        for p in parts:
            if " " in p:
                continue
            if p != p.lower():
                continue
            if _SLUG_TOKEN_RE.match(p):
                slugs.append(p.lstrip("@#"))
        if len(slugs) >= 2:
            for i in range(len(slugs)):
                a = slugs[i]
                if len(a) < 4:
                    continue
                for j in range(i + 1, len(slugs)):
                    b = slugs[j]
                    if len(b) < 4:
                        continue
                    prefix_len = 0
                    for ca, cb in zip(a, b):
                        if ca == cb:
                            prefix_len += 1
                        else:
                            break
                    if prefix_len >= 4:
                        return True
    return False


def check_brand_signatures(manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flag brand chants in dialogue and raw comma-separated tag-list leaks in non-dialogue text."""
    raw_sigs = manifest.get("brand_signatures") if isinstance(manifest.get("brand_signatures"), list) else []
    dialogues = manifest.get("dialogues") if isinstance(manifest.get("dialogues"), list) else []

    norm_sigs: List[Tuple[str, str]] = []
    for s in raw_sigs:
        orig = str(s or "").strip()
        norm = _normalize_sig_text(orig)
        if norm:
            norm_sigs.append((orig, norm))

    findings: List[Dict[str, Any]] = []
    for idx, d in enumerate(dialogues):
        if not isinstance(d, dict):
            continue
        text = str(d.get("text") or "")
        norm_text = _normalize_sig_text(text)
        narrative_reason = str(d.get("narrative_reason") or "").strip()
        sig_mode = str(d.get("signature_mode") or "").strip().lower()
        mode_ok = sig_mode in ("jingle", "whisper", "endcard")
        if narrative_reason or mode_ok:
            continue
        for orig_sig, norm_sig in norm_sigs:
            if norm_sig in norm_text:
                findings.append(
                    _make_finding(
                        "BRAND_SIGNATURE_DIALOGUE_CHANT",
                        "MAJOR",
                        "BRAND_SIGNATURE",
                        f"Brand signature/chant {orig_sig!r} spoken in dialogue without narrative reason or requested jingle/whisper/endcard mode.",
                        timestamp_sec=d.get("timestamp_sec"),
                        location=f"dialogues[{idx}]",
                        repair_action="Remove chant from spoken dialogue or move to explicit jingle/whisper/endcard with narrative reason.",
                    )
                )
                break

    # Scan non-dialogue text surfaces for raw comma-separated tag-list leaks
    non_dlg_targets: List[Tuple[str, str, Optional[float]]] = []
    for idx, ov in enumerate(manifest.get("overlays") or []):
        if isinstance(ov, dict) and ov.get("text"):
            non_dlg_targets.append((f"overlay:{ov.get('id') or idx}", str(ov["text"]), ov.get("start_sec")))
    for idx, sub in enumerate(manifest.get("subtitles") or []):
        if isinstance(sub, dict) and sub.get("text"):
            non_dlg_targets.append((f"subtitle:{sub.get('id') or idx}", str(sub["text"]), sub.get("start_sec")))
    if manifest.get("caption"):
        non_dlg_targets.append(("manifest.caption", str(manifest["caption"]), None))

    multi_token_sigs = [(orig, norm) for orig, norm in norm_sigs if "," in orig or len(norm.split()) >= 2]
    for loc, txt, ts in non_dlg_targets:
        norm_txt = _normalize_sig_text(txt)
        sig_hit = None
        for orig_sig, norm_sig in multi_token_sigs:
            if "," in orig_sig and norm_sig and norm_sig in norm_txt:
                sig_hit = orig_sig
                break
        if sig_hit is not None or _has_raw_slug_tag_list(txt):
            matched_desc = repr(sig_hit) if sig_hit is not None else repr(txt.strip()[:60])
            findings.append(
                _make_finding(
                    "RAW_TAG_LIST_LEAK",
                    "BLOCKER",
                    "BRAND_SIGNATURE",
                    f"Raw comma-separated tag/signature list leaked in final text at {loc}: {matched_desc}",
                    timestamp_sec=ts,
                    location=loc,
                    repair_action="Remove raw tag/keyword list and replace with natural viewer-facing copy.",
                )
            )
    return findings


def evaluate_continuity(
    manifest: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Evaluate 6-category visual continuity checklist and before/after delta quality."""
    checks_in = manifest.get("continuity_checks") if isinstance(manifest.get("continuity_checks"), list) else []
    status_by_cat: Dict[str, str] = {cat: "PENDING" for cat in REQUIRED_CONTINUITY_CATEGORIES}
    notes_by_cat: Dict[str, List[str]] = {cat: [] for cat in REQUIRED_CONTINUITY_CATEGORIES}
    findings: List[Dict[str, Any]] = []

    for idx, item in enumerate(checks_in):
        if not isinstance(item, dict):
            continue
        cat = str(item.get("category") or "").strip().lower()
        sev = str(item.get("severity") or "INFO").strip().upper()
        note = str(item.get("note") or "").strip()
        passed = item.get("passed")
        ts = item.get("timestamp_sec")
        if cat in notes_by_cat and note:
            notes_by_cat[cat].append(note)
        is_fail = passed is False or sev in ("BLOCKER", "MAJOR", "FAIL")
        if is_fail:
            if cat in status_by_cat:
                status_by_cat[cat] = "FAIL"
            findings.append(
                _make_finding(
                    "CONTINUITY_ISSUE",
                    "BLOCKER" if sev == "BLOCKER" else "MAJOR",
                    "CONTINUITY",
                    f"Continuity issue ({cat or 'unknown'}): {note or 'flagged in continuity_checks'}",
                    timestamp_sec=ts,
                    location=f"continuity_checks[{idx}]",
                    repair_action="Regenerate or trim affected shot to fix continuity defect.",
                )
            )
        elif cat in status_by_cat and status_by_cat[cat] != "FAIL":
            status_by_cat[cat] = "PASS"

    before_after = manifest.get("before_after") if isinstance(manifest.get("before_after"), dict) else {}
    if bool(before_after.get("has_demo", False)) and before_after.get("baseline_distinct_verified") is not True:
        status_by_cat["before_after_delta"] = "FAIL"
        note = str(before_after.get("note") or "before/after demo lacks distinct verified baseline.")
        notes_by_cat["before_after_delta"].append(note)
        findings.append(
            _make_finding(
                "BEFORE_AFTER_WEAK",
                "MAJOR",
                "CONTINUITY",
                f"Before/after comparison is weak: {note}",
                timestamp_sec=before_after.get("timestamp_sec"),
                location="before_after",
                repair_action="Capture a distinct neutral baseline before product application.",
            )
        )
    elif bool(before_after.get("has_demo", False)) and before_after.get("baseline_distinct_verified") is True:
        if status_by_cat["before_after_delta"] != "FAIL":
            status_by_cat["before_after_delta"] = "PASS"

    checklist = [
        {
            "category": cat,
            "status": status_by_cat[cat],
            "notes": notes_by_cat[cat],
        }
        for cat in REQUIRED_CONTINUITY_CATEGORIES
    ]
    return checklist, findings


def evaluate_ugc_qc(
    manifest_path: Optional[Path] = None,
    *,
    manifest_data: Optional[Dict[str, Any]] = None,
    ass_path: Optional[Path] = None,
    srt_path: Optional[Path] = None,
    caption_text: Optional[str] = None,
    ocr_frames_dir: Optional[Path] = None,
    platform_override: Optional[str] = None,
    confirm_manual_visual: bool = False,
    output_path: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run full fail-closed UGC video QC evaluation on a manifest and optional subtitle/OCR inputs."""
    if manifest_data is not None:
        manifest = dict(manifest_data)
    elif manifest_path is not None:
        raw = read_safe_text_file(Path(manifest_path), max_bytes=2 * 1024 * 1024, max_json_depth=16)
        parsed = json.loads(raw.lstrip("\ufeff"))
        if not isinstance(parsed, dict):
            raise ValueError("QC manifest must be a JSON object")
        manifest = parsed
    else:
        raise ValueError("Either manifest_path or manifest_data must be provided")

    eff_assets_dir = assets_dir if assets_dir is not None else load_config().assets_dir
    findings: List[Dict[str, Any]] = []
    extra_texts: List[str] = []

    if caption_text:
        extra_texts.append(caption_text)
        findings.extend(scan_placeholders(caption_text, location="caption_arg"))

    if manifest.get("caption"):
        findings.extend(scan_placeholders(str(manifest["caption"]), location="manifest.caption"))

    for idx, ov in enumerate(manifest.get("overlays") or []):
        if isinstance(ov, dict) and ov.get("text"):
            findings.extend(
                scan_placeholders(
                    str(ov["text"]),
                    location=f"overlay:{ov.get('id') or idx}",
                    timestamp_sec=ov.get("start_sec"),
                )
            )
    for idx, sub in enumerate(manifest.get("subtitles") or []):
        if isinstance(sub, dict) and sub.get("text"):
            findings.extend(
                scan_placeholders(
                    str(sub["text"]),
                    location=f"subtitle:{sub.get('id') or idx}",
                    timestamp_sec=sub.get("start_sec"),
                )
            )
    for idx, dlg in enumerate(manifest.get("dialogues") or []):
        if isinstance(dlg, dict) and dlg.get("text"):
            findings.extend(
                scan_placeholders(
                    str(dlg["text"]),
                    location=f"dialogue:{idx}",
                    timestamp_sec=dlg.get("timestamp_sec"),
                )
            )

    if ass_path is not None:
        ass_events = parse_ass_file(Path(ass_path))
        for ev in ass_events:
            extra_texts.append(ev["text"])
            findings.extend(
                scan_placeholders(
                    ev["text"],
                    location=ev["location"],
                    timestamp_sec=ev["start_sec"],
                )
            )

    if srt_path is not None:
        srt_cues = parse_srt_file(Path(srt_path))
        for cue in srt_cues:
            extra_texts.append(cue["text"])
            findings.extend(
                scan_placeholders(
                    cue["text"],
                    location=cue["location"],
                    timestamp_sec=cue["start_sec"],
                )
            )

    ocr_result = scan_frames_ocr(ocr_frames_dir)
    ocr_status = str(ocr_result["ocr_status"])
    visual_text_verified = bool(ocr_result["visual_text_verified"])
    findings.extend(ocr_result.get("findings") or [])
    extra_texts.extend(ocr_result.get("extracted_texts") or [])

    findings.extend(check_layout_and_safe_zones(manifest, platform_override=platform_override))
    findings.extend(
        check_claims_factgate(manifest, extra_texts=extra_texts, assets_dir=eff_assets_dir)
    )
    findings.extend(check_brand_signatures(manifest))
    continuity_checklist, continuity_findings = evaluate_continuity(manifest)
    findings.extend(continuity_findings)

    limitations: List[str] = []
    repair_actions: List[str] = []
    for f in findings:
        act = str(f.get("repair_action") or "").strip()
        if act and act not in repair_actions:
            repair_actions.append(act)

    overlay_profile = resolve_overlay_profile(
        str(manifest.get("style_preset") or ""),
        str(manifest.get("visual_mood") or ""),
    )
    res_meta = manifest.get("resolution") if isinstance(manifest.get("resolution"), dict) else {}
    eff_w = _safe_float(res_meta.get("width") if "width" in res_meta else manifest.get("width"), 1080.0)
    eff_h = _safe_float(res_meta.get("height") if "height" in res_meta else manifest.get("height"), 1920.0)
    face_bbox_norm = _normalize_bbox(manifest.get("face_bbox"), width=eff_w if eff_w > 0 else 1080.0, height=eff_h if eff_h > 0 else 1920.0)
    face_bbox_provided = face_bbox_norm is not None
    face_clearance_verified = (
        face_bbox_provided
        and not any(f["code"] == "OCCLUDES_FACE" for f in findings)
    )

    if ocr_status == "UNAVAILABLE":
        limitations.append("OCR_UNAVAILABLE: burned-in visual text not verified")
    elif ocr_status == "SKIPPED":
        limitations.append("OCR_SKIPPED: burned-in visual text not verified")
    elif ocr_status == "FAILED":
        limitations.append("OCR gagal dieksekusi; teks visual ter-render belum terverifikasi")

    if not face_bbox_provided:
        limitations.append("face_bbox tidak tersedia; clearance wajah/rambut/tangan belum terverifikasi otomatis")

    if ocr_status != "CHECKED" and not confirm_manual_visual:
        repair_actions.append(
            "Inspect contact sheet visually or rerun with --confirm-manual-visual after verifying burned-in frame text."
        )

    has_missing_asset_blocker = any(
        f["severity"] == "BLOCKER" and f["category"] == "MISSING_ASSET" for f in findings
    )
    has_unverified_claim_blocker = any(
        f["severity"] == "BLOCKER" and f["category"] == "UNVERIFIED_CLAIM" for f in findings
    )
    has_other_blocker_or_major = any(
        f["severity"] in ("BLOCKER", "MAJOR") for f in findings
    )

    if has_missing_asset_blocker:
        qc_status = "BLOCKED_MISSING_ASSET"
    elif has_unverified_claim_blocker:
        qc_status = "BLOCKED_UNVERIFIED_CLAIM"
    elif has_other_blocker_or_major or (ocr_status != "CHECKED" and not confirm_manual_visual):
        qc_status = "REPAIR_REQUIRED"
    else:
        qc_status = "READY_TO_POST"

    summary_counts = {
        "BLOCKER": sum(1 for f in findings if f["severity"] == "BLOCKER"),
        "MAJOR": sum(1 for f in findings if f["severity"] == "MAJOR"),
        "MINOR": sum(1 for f in findings if f["severity"] == "MINOR"),
        "INFO": sum(1 for f in findings if f["severity"] == "INFO"),
    }

    result: Dict[str, Any] = {
        "qc_status": qc_status,
        "is_ready_to_post": qc_status == "READY_TO_POST",
        "ready_label": "READY_TO_POST" if qc_status == "READY_TO_POST" else "NOT_READY",
        "ocr_status": ocr_status,
        "visual_text_verified": visual_text_verified,
        "face_bbox_provided": face_bbox_provided,
        "face_clearance_verified": face_clearance_verified,
        "overlay_profile": overlay_profile["mode"],
        "confirm_manual_visual": bool(confirm_manual_visual),
        "limitations": limitations,
        "continuity_checklist": continuity_checklist,
        "contact_sheet_path": str(manifest.get("contact_sheet_path") or ""),
        "repair_actions": repair_actions,
        "findings": findings,
        "summary_counts": summary_counts,
        "manifest_version": str(manifest.get("manifest_version") or "1.0"),
        "video_sha256": str(manifest.get("video_sha256") or ""),
        "platform": str(platform_override or manifest.get("platform") or "tiktok").strip().lower(),
    }

    if output_path is not None:
        out = Path(output_path)
        check_sensitive_path(out, label="qc_output_path")
        check_no_symlinks(out, label="qc_output_path")
        atomic_write_json(out, result)

    return result
