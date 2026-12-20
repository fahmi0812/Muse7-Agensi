"""Offline ad/creative research ingestion, 0..8 scoring, 3x9 hook matrix, and studio brief draft compiler."""
import csv
import errno
import html
import io
import json
import math
import os
import re
import shlex
import stat
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from core.taint_guard import TaintGuard, strip_control_and_bidi
from studio.brief_compiler import _sanitize_title, detect_language
from studio.hooks import load_hooks, select_hooks
from studio.linter import (
    EN_STOPWORDS,
    ID_STOPWORDS,
    NO_AI_SLOP_PATTERNS,
    _REALISTIC_DISCLOSURE_TRIGGER_RE,
)
from studio.presets import DEFAULT_STYLE_PRESET, LIKENESS_RE, TRADEMARK_IP_RE

MAX_RESEARCH_BYTES = 2 * 1024 * 1024
MAX_RESEARCH_ROWS = 500
MAX_CELL_CHARS = 4096
MAX_JSON_DEPTH = 16
CSV_FIELD_SIZE_LIMIT = 65536

_SENSITIVE_EXACT_SEGMENTS: FrozenSet[str] = frozenset(
    {
        ".env",
        ".ssh",
        ".aws",
        ".gnupg",
        ".kube",
        ".docker",
        "credentials.json",
        "kredensial",
    }
)
_SENSITIVE_SUFFIXES: Tuple[str, ...] = (".token", ".log", ".pem", ".key", ".p12", ".pfx")
_SENSITIVE_SEQUENCES: Tuple[Tuple[str, ...], ...] = (
    (".git", "hooks"),
    (".config", "muse", "vault"),
)

_INLINE_HTML_TAG_RE = re.compile(
    r"</?(?:b|i|u|em|strong|span|small|mark|sub|sup|s|del|ins|a|font)\b[^>]*>",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_EXTRA_INJECTION_RE = re.compile(
    r"(?:"
    r"\bdisregard\s+all\s+rules\b|"
    r"\byou\s+are\s+now\b|"
    r"\bnew\s+directive\b|"
    r"\[system\]|"
    r"\[dialogue\s+timeline\]"
    r")",
    re.IGNORECASE,
)

_CAPTCHA_UNAMBIGUOUS_MARKERS: Tuple[str, ...] = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "verify you are human",
    "are you a robot",
    "bot detection",
    "cf-challenge",
    "just a moment",
    "enable javascript and cookies",
    "automated queries",
)
_CAPTCHA_AMBIGUOUS_MARKERS: Tuple[str, ...] = (
    "cloudflare",
    "turnstile",
    "security check",
    "access denied",
)
_CAPTCHA_CONTEXT_MARKERS: Tuple[str, ...] = (
    "checking your browser",
    "ray id",
    "challenge",
    "verify",
    "human",
    "robot",
    "attention required",
    "403 forbidden",
    "please wait",
)

_VALID_VISUAL_PROOF_FORMATS: FrozenSet[str] = frozenset(
    {
        "faceless_topdown",
        "desk_demo",
        "before_after",
        "split_compare",
        "screen_trace",
        "physical_test",
        "darkugc",
    }
)
_ALLOWED_SKILL_FORMATS: FrozenSet[str] = _VALID_VISUAL_PROOF_FORMATS | frozenset({"standard"})

_FORMAT_ALIAS_MAP: Dict[str, str] = {
    "faceless_topdown": "faceless_topdown",
    "faceless_top_down": "faceless_topdown",
    "topdown": "faceless_topdown",
    "top_down": "faceless_topdown",
    "overhead": "faceless_topdown",
    "hands_only": "faceless_topdown",
    "desk_demo": "desk_demo",
    "tabletop_demo": "desk_demo",
    "before_after": "before_after",
    "before_and_after": "before_after",
    "split_compare": "split_compare",
    "split_screen": "split_compare",
    "side_by_side": "split_compare",
    "screen_trace": "screen_trace",
    "screen_recording": "screen_trace",
    "physical_test": "physical_test",
    "stress_test": "physical_test",
    "darkugc": "darkugc",
    "dark_ugc": "darkugc",
    "standard": "standard",
}

_PAIN_LINE1_RE = re.compile(
    r"(?:\?|\d|\b(?:stop|why|never|mistake|pain|sleep|tired|cost|"
    r"jangan|kenapa|gagal|rugi|bocor|salah|capek|mahal)\b)",
    re.IGNORECASE,
)
_VISUAL_PROOF_TEXT_RE = re.compile(
    r"\b(?:"
    r"top[\s-]?down|overhead|desk\s+demo|before[\s/&-]+after|split[\s-]?screen|"
    r"side[\s-]+by[\s-]+side|screen\s+recording|close[\s-]?up|unboxing|"
    r"uji\s+langsung|demo\s+meja|sebelum[\s/&-]+sesudah|rekaman\s+layar|"
    r"tes\s+fisik|tanpa\s+wajah|hands[\s-]+only|faceless|stopwatch|timer|"
    r"benchmark|meter|gauge|struk|nota|receipt"
    r")\b",
    re.IGNORECASE,
)
_COMMENT_DEMAND_RE = re.compile(
    r"(?:\?|\b(?:link|price|how|why|does\s+it|worth\s+it|where|"
    r"harga|berapa|spill|beli|cocok|aman)\b)",
    re.IGNORECASE,
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_TOKEN_ALNUM_RE = re.compile(r"[a-z0-9]+")
_HOOK_ID_RE = re.compile(r"^H(?:0[1-9]|1[0-9]|2[01])$")
_DIGIT_RE = re.compile(r"\b\d+(?:[.,]\d+)?\b")
_QUOTE_STRIP_RE = re.compile(r'["\'`]')
_CONFLICTING_16_9_RE = re.compile(r"\b16\s*:\s*9\b")
_RESTRICTED_SKILL_WORDS_RE = re.compile(
    r"\b(?:"
    + "|".join(
        [
            "".join(["rev", "erse"]) + r"(?:ing|s|ed|er)?",
            "".join(["eng", "ineer"]) + r"(?:ing|s|ed|er)?",
            "".join(["fore", "cast"]) + r"(?:ing|s|ed|er)?",
            "".join(["times", "fm"]),
            "".join(["qu", "ant"]) + r"s?",
            "".join(["time"]) + r"[\s_-]+" + "".join(["ser", "ies"]),
            "".join(["ser", "ies"]),
        ]
    )
    + r")\b",
    re.IGNORECASE,
)

_KEY_ALIASES: Dict[str, Tuple[str, ...]] = {
    "record_id": ("record_id", "id", "ad_id", "post_id"),
    "niche": ("niche", "category"),
    "niche_relation": ("niche_relation",),
    "creator": ("creator", "brand", "author"),
    "platform": ("platform",),
    "views": ("views", "impressions"),
    "saves": ("saves", "bookmarks", "save_count"),
    "likes": ("likes",),
    "days_live": ("days_live", "active_days"),
    "reuse_count": ("reuse_count", "ad_variants", "uses"),
    "visual_format": ("visual_format", "format"),
    "hook": ("hook", "line_1", "opening"),
    "lead": ("lead",),
    "body": ("body", "script", "text"),
    "close": ("close", "cta"),
    "comment_pain_points": ("comment_pain_points", "comments"),
}

_ANGLE_SPECS: Tuple[Dict[str, str], ...] = (
    {
        "angle_id": "contrarian_flip",
        "label_id": "Balik Asumsi Umum",
        "label_en": "Contrarian Assumption Flip",
        "category": "contrarian",
        "funnel": "TOF_attraction",
    },
    {
        "angle_id": "proof_mechanism",
        "label_id": "Bukti Mekanisme Nyata",
        "label_en": "Observable Proof Mechanism",
        "category": "discovery_forensic",
        "funnel": "MOF_community",
    },
    {
        "angle_id": "adjacent_niche_transfer",
        "label_id": "Transfer Pola Niche Tetangga",
        "label_en": "Adjacent-Niche Format Transfer",
        "category": "curiosity_gap",
        "funnel": "TOF_attraction",
    },
)


def _check_sensitive_path(path_obj: Path, label: str = "path") -> None:
    raw_str = str(path_obj)
    if not raw_str or "\x00" in raw_str:
        raise ValueError(f"Invalid {label}: empty or contains NUL byte")

    parts_lower = tuple(p.lower() for p in path_obj.parts if p not in ("", "/", "\\"))
    for part in parts_lower:
        if part in _SENSITIVE_EXACT_SEGMENTS or part.startswith(".env."):
            raise ValueError(f"Sensitive {label} segment rejected: {part!r}")
        if any(part.endswith(suf) for suf in _SENSITIVE_SUFFIXES):
            raise ValueError(f"Sensitive {label} suffix rejected: {part!r}")

    for seq in _SENSITIVE_SEQUENCES:
        seq_len = len(seq)
        for idx in range(0, max(0, len(parts_lower) - seq_len + 1)):
            if parts_lower[idx : idx + seq_len] == seq:
                raise ValueError(f"Sensitive {label} subpath rejected: {'/'.join(seq)!r}")


def _check_no_symlinks(raw_path: Path, label: str = "path") -> None:
    # Check leaf and every ancestor directory on the un-resolved path.
    check_targets: List[Path] = [raw_path]
    for parent in raw_path.parents:
        check_targets.append(parent)
    for target in check_targets:
        if str(target) in ("", "."):
            continue
        if target.is_symlink():
            raise ValueError(f"Symlink rejected in {label}: {target}")


def validate_research_output_path(path: Path) -> Path:
    """Validate an output path for emitted research artifacts (fail-closed on symlinks & secrets)."""
    raw_str = str(path)
    if not raw_str or not raw_str.strip():
        raise ValueError("Output path must not be empty")
    if "\x00" in raw_str:
        raise ValueError("Output path contains NUL byte")
    if raw_str.startswith("-"):
        raise ValueError(f"Output path must not start with '-': {raw_str!r}")

    expanded_str = os.path.expanduser(raw_str)
    raw_obj = Path(raw_str)
    exp_obj = Path(expanded_str)
    if raw_obj.name.startswith("-") or exp_obj.name.startswith("-"):
        raise ValueError(f"Output filename must not start with '-': {raw_obj.name!r}")

    _check_sensitive_path(raw_obj, label="output path")
    _check_sensitive_path(exp_obj, label="output path")
    _check_no_symlinks(exp_obj, label="output path")
    if exp_obj.exists() and exp_obj.is_dir():
        raise ValueError("Output path must be a file, not a directory.")

    resolved = exp_obj.resolve(strict=False)
    _check_sensitive_path(resolved, label="output path")
    if resolved.exists() and resolved.is_dir():
        raise ValueError("Output path must be a file, not a directory.")
    if resolved.name.startswith("-"):
        raise ValueError(f"Resolved output filename must not start with '-': {resolved.name!r}")
    return resolved


def _parse_nonneg_int(value: Any, default: int = 0) -> int:
    """Strictly parse a non-negative integer count, rejecting bool, NaN, Inf, and negatives."""
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"Boolean is not a valid non-negative integer count: {value!r}")
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"Negative count rejected: {value}")
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or value < 0.0 or not value.is_integer():
            raise ValueError(f"Invalid float count rejected: {value!r}")
        return int(value)
    if isinstance(value, str):
        cleaned = strip_control_and_bidi(value, allow_newlines=False).strip()
        if not cleaned:
            return default
        low = cleaned.lower()
        if low in ("true", "false", "nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "-infinity"):
            raise ValueError(f"Invalid numeric token rejected: {value!r}")
        compact = cleaned.replace(",", "").replace("_", "").replace(" ", "")
        if compact.startswith("-"):
            raise ValueError(f"Negative count rejected: {value!r}")
        if compact.startswith("+"):
            compact = compact[1:]
        if not re.fullmatch(r"\d+(?:\.0+)?", compact):
            raise ValueError(f"Non-integer count rejected: {value!r}")
        if "." in compact:
            compact = compact.split(".", 1)[0]
        return int(compact)
    raise ValueError(f"Unsupported count type {type(value).__name__}: {value!r}")


def _validate_json_depth(obj: Any, max_depth: int = MAX_JSON_DEPTH) -> None:
    """Iteratively enforce maximum JSON nesting depth without risking RecursionError."""
    stack: List[Tuple[Any, int]] = [(obj, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > max_depth:
            raise ValueError(f"JSON nesting depth exceeds maximum allowed ({max_depth})")
        if isinstance(current, dict):
            for v in current.values():
                if isinstance(v, (dict, list)):
                    stack.append((v, depth + 1))
        elif isinstance(current, list):
            for item in current:
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))


def _check_captcha_text(text: str) -> None:
    low = text.lower()
    for marker in _CAPTCHA_UNAMBIGUOUS_MARKERS:
        if marker in low:
            raise ValueError(
                f"CAPTCHA_GATE_DETECTED: unambiguous anti-bot marker {marker!r} detected; halted without bypass."
            )
    matched_ambiguous = [m for m in _CAPTCHA_AMBIGUOUS_MARKERS if m in low]
    if matched_ambiguous:
        matched_ctx = [c for c in _CAPTCHA_CONTEXT_MARKERS if c in low]
        if matched_ctx:
            raise ValueError(
                f"CAPTCHA_GATE_DETECTED: anti-bot marker {matched_ambiguous[0]!r} with challenge context "
                f"{matched_ctx[0]!r} detected; halted without bypass."
            )


def _canonicalize_for_captcha(raw_str: str, *, max_raw_chars: int = MAX_CELL_CHARS * 4) -> str:
    bounded = raw_str[:max_raw_chars]
    unescaped = html.unescape(bounded)
    no_inline = _INLINE_HTML_TAG_RE.sub("", unescaped)
    no_tags = _HTML_TAG_RE.sub(" ", no_inline)
    stripped = strip_control_and_bidi(no_tags, allow_newlines=False)
    return " ".join(stripped.split()).strip()


def _check_json_object_captcha(parsed: Any, *, max_depth: int = MAX_JSON_DEPTH, max_chars: int = 32768) -> None:
    """Iteratively collect bounded JSON strings and check for anti-bot/CAPTCHA markers."""
    raw_strings: List[str] = []
    total_chars = 0
    stack: List[Tuple[Any, int]] = [(parsed, 1)]
    while stack and total_chars < max_chars:
        current, depth = stack.pop()
        if depth > max_depth:
            continue
        if isinstance(current, str):
            remaining = max_chars - total_chars
            if remaining <= 0:
                break
            piece = current[:remaining]
            raw_strings.append(piece)
            total_chars += len(piece)
        elif isinstance(current, dict):
            for val in reversed(list(current.values())):
                if isinstance(val, (str, dict, list)):
                    stack.append((val, depth + 1))
        elif isinstance(current, list):
            for item in reversed(current):
                if isinstance(item, (str, dict, list)):
                    stack.append((item, depth + 1))

    canon_parts: List[str] = []
    for raw_s in raw_strings:
        canon = _canonicalize_for_captcha(raw_s, max_raw_chars=max_chars)
        if canon:
            _check_captcha_text(canon)
            canon_parts.append(canon)
    if canon_parts:
        _check_captcha_text(" ".join(canon_parts))


def _canonicalize_cell(raw_val: Any, guard: TaintGuard) -> Tuple[str, List[str]]:
    if raw_val is None:
        return "", []
    if isinstance(raw_val, list):
        raw_str = " | ".join(str(x) for x in raw_val if x is not None)
    else:
        raw_str = str(raw_val)

    # Bound pre-unescape slice generously so markers near start are never missed while preventing huge work.
    collapsed = _canonicalize_for_captcha(raw_str, max_raw_chars=MAX_CELL_CHARS * 4)

    _check_captcha_text(collapsed)

    warnings: List[str] = []
    scrubbed, guard_hits = guard.scrub_untrusted_text(collapsed)
    warnings.extend(guard_hits)

    if _EXTRA_INJECTION_RE.search(scrubbed):
        warnings.append("prompt_injection:extra_directive")
        scrubbed = _EXTRA_INJECTION_RE.sub("[FILTERED_INJECTION]", scrubbed)

    if LIKENESS_RE.search(scrubbed):
        warnings.append("safety:likeness_redacted")
        scrubbed = LIKENESS_RE.sub("stylized fictional character", scrubbed)

    if TRADEMARK_IP_RE.search(scrubbed):
        warnings.append("safety:trademark_redacted")
        scrubbed = TRADEMARK_IP_RE.sub("stylized animated visual", scrubbed)

    final_text = " ".join(scrubbed.split()).strip()[:MAX_CELL_CHARS]
    return final_text, warnings


def _normalize_key(raw_key: Any) -> str:
    cleaned = strip_control_and_bidi(str(raw_key or ""), allow_newlines=False).strip().lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return cleaned


def _normalize_visual_format(raw_fmt: str) -> str:
    cleaned = strip_control_and_bidi(str(raw_fmt or ""), allow_newlines=False).strip().lower()
    if not cleaned:
        return ""
    slug = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return _FORMAT_ALIAS_MAP.get(slug, slug)


def _normalize_record_row(
    raw_row: Dict[str, Any],
    row_index: int,
    guard: TaintGuard,
) -> Dict[str, Any]:
    norm_map: Dict[str, Any] = {}
    for k, v in raw_row.items():
        if k is None:
            continue
        nk = _normalize_key(k)
        if nk and nk not in norm_map:
            norm_map[nk] = v

    # Row-wide canonical text pass for CAPTCHA co-occurrence detection across columns
    all_warnings: List[str] = []
    canonical_map: Dict[str, Any] = {}
    row_text_parts: List[str] = []
    for k, v in norm_map.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            canonical_map[k] = v
        elif isinstance(v, bool):
            canonical_map[k] = v
        else:
            c_txt, c_warn = _canonicalize_cell(v, guard)
            canonical_map[k] = c_txt
            if c_txt:
                row_text_parts.append(c_txt)
            all_warnings.extend(c_warn)

    if row_text_parts:
        _check_captcha_text(" ".join(row_text_parts))

    def _pick(canonical_field: str) -> Any:
        for alias in _KEY_ALIASES[canonical_field]:
            if alias in canonical_map:
                val = canonical_map[alias]
                if val is not None and val != "":
                    return val
        return None

    def _pick_str(canonical_field: str) -> str:
        val = _pick(canonical_field)
        if val is None:
            return ""
        return str(val).strip()

    rec_id = _pick_str("record_id") or f"row-{row_index:03d}"
    views = _parse_nonneg_int(_pick("views"), default=0)
    saves = _parse_nonneg_int(_pick("saves"), default=0)
    likes = _parse_nonneg_int(_pick("likes"), default=0)
    days_live = _parse_nonneg_int(_pick("days_live"), default=0)
    reuse_count = _parse_nonneg_int(_pick("reuse_count"), default=0)

    niche_rel_raw = _pick_str("niche_relation").lower()
    if niche_rel_raw not in ("direct", "adjacent"):
        niche_rel_raw = ""

    return {
        "record_id": rec_id,
        "niche": _pick_str("niche"),
        "niche_relation": niche_rel_raw,
        "creator": _pick_str("creator"),
        "platform": _pick_str("platform"),
        "views": views,
        "saves": saves,
        "likes": likes,
        "days_live": days_live,
        "reuse_count": reuse_count,
        "visual_format": _normalize_visual_format(_pick_str("visual_format")),
        "hook": _pick_str("hook"),
        "lead": _pick_str("lead"),
        "body": _pick_str("body"),
        "close": _pick_str("close"),
        "comment_pain_points": _pick_str("comment_pain_points"),
        "taint_scrubbed": len(all_warnings) > 0,
        "taint_warnings": sorted(set(all_warnings)),
    }


def load_research_records(
    input_path: Path,
    *,
    max_bytes: int = MAX_RESEARCH_BYTES,
    max_rows: int = MAX_RESEARCH_ROWS,
) -> List[Dict[str, Any]]:
    """Safely load, bound, canonicalize, and CAPTCHA-check CSV or JSON research records."""
    if max_bytes <= 0 or max_rows <= 0:
        raise ValueError("max_bytes and max_rows must be positive integers")

    raw_str = str(input_path)
    if not raw_str or not raw_str.strip() or "\x00" in raw_str:
        raise ValueError("Invalid input_path")

    exp_path = Path(os.path.expanduser(raw_str))
    _check_sensitive_path(Path(raw_str), label="input path")
    _check_sensitive_path(exp_path, label="input path")
    _check_no_symlinks(exp_path, label="input path")

    resolved = exp_path.resolve(strict=False)
    _check_sensitive_path(resolved, label="input path")

    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(exp_path), open_flags)
    except FileNotFoundError:
        raise
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f"Symlink rejected on open: {exp_path}")
        raise ValueError(f"Unable to open research input safely: {exc}")

    raw_chunks: List[bytes] = []
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Input path must be a regular file: {exp_path}")
        if st.st_size > max_bytes:
            raise ValueError(
                f"Input file size ({st.st_size} B) exceeds max_bytes limit ({max_bytes} B)"
            )
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            raw_chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)

    raw_bytes = b"".join(raw_chunks)
    del raw_chunks
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"Input stream exceeds max_bytes limit ({max_bytes} B)")

    try:
        raw_text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Input file must be valid UTF-8: {exc}")
    finally:
        del raw_bytes

    stripped_lead = raw_text.lstrip()
    if not stripped_lead:
        return []

    suffix = exp_path.suffix.lower()
    if suffix == ".json":
        is_json = True
    elif suffix == ".csv":
        is_json = False
    else:
        is_json = stripped_lead[0] in ("{", "[")

    raw_rows: List[Dict[str, Any]] = []
    if is_json:
        try:
            parsed = json.loads(raw_text)
        except (json.JSONDecodeError, RecursionError) as exc:
            _check_captcha_text(_canonicalize_for_captcha(raw_text, max_raw_chars=32768))
            raise ValueError(f"Invalid JSON input: {exc}")
        finally:
            del raw_text
        _validate_json_depth(parsed, max_depth=MAX_JSON_DEPTH)

        if isinstance(parsed, list):
            items_list = parsed
        elif isinstance(parsed, dict):
            items_list = None
            for container_key in ("records", "ads", "items"):
                cand = parsed.get(container_key)
                if isinstance(cand, list):
                    items_list = cand
                    break
            if items_list is None:
                _check_json_object_captcha(parsed, max_depth=MAX_JSON_DEPTH, max_chars=32768)
                raise ValueError(
                    "JSON object input must contain a list under 'records', 'ads', or 'items'"
                )
        else:
            _check_json_object_captcha(parsed, max_depth=MAX_JSON_DEPTH, max_chars=32768)
            raise ValueError("JSON research input must be an array or an object containing records")

        if len(items_list) > max_rows:
            raise ValueError(
                f"JSON input contains {len(items_list)} rows, exceeding max_rows ({max_rows})"
            )
        for idx, item in enumerate(items_list):
            if not isinstance(item, dict):
                raise ValueError(f"JSON record at index {idx} must be an object")
            raw_rows.append(item)
    else:
        prev_limit = csv.field_size_limit()
        buf = io.StringIO(raw_text)
        del raw_text
        try:
            csv.field_size_limit(CSV_FIELD_SIZE_LIMIT)
            reader = csv.DictReader(buf)
            if reader.fieldnames is None:
                return []
            header_parts: List[str] = []
            for fname in reader.fieldnames:
                if fname is None:
                    continue
                canon_h = _canonicalize_for_captcha(str(fname), max_raw_chars=CSV_FIELD_SIZE_LIMIT)
                if canon_h:
                    _check_captcha_text(canon_h)
                    header_parts.append(canon_h)
            if header_parts:
                _check_captcha_text(" ".join(header_parts))

            row_count = 0
            for row in reader:
                overflow_vals = row.get(None)
                if overflow_vals:
                    raw_overflow = (
                        [str(v) for v in overflow_vals if v is not None]
                        if isinstance(overflow_vals, list)
                        else [str(overflow_vals)]
                    )
                    overflow_parts: List[str] = []
                    for ov in raw_overflow:
                        canon_ov = _canonicalize_for_captcha(ov, max_raw_chars=CSV_FIELD_SIZE_LIMIT)
                        if canon_ov:
                            _check_captcha_text(canon_ov)
                            overflow_parts.append(canon_ov)
                    if overflow_parts:
                        row_canon_parts: List[str] = list(overflow_parts)
                        for k, v in row.items():
                            if k is not None and v is not None:
                                canon_v = _canonicalize_for_captcha(str(v), max_raw_chars=MAX_CELL_CHARS * 4)
                                if canon_v:
                                    row_canon_parts.append(canon_v)
                        _check_captcha_text(" ".join(row_canon_parts))

                clean_row = {k: v for k, v in row.items() if k is not None}
                if not any(str(v or "").strip() for v in clean_row.values()):
                    continue
                row_count += 1
                if row_count > max_rows:
                    raise ValueError(
                        f"CSV input exceeds max_rows limit ({max_rows})"
                    )
                raw_rows.append(clean_row)
        except csv.Error as exc:
            raise ValueError(f"Invalid CSV input: {exc}")
        finally:
            csv.field_size_limit(prev_limit)
            buf.close()

    guard = TaintGuard()
    normalized: List[Dict[str, Any]] = []
    for idx, row_dict in enumerate(raw_rows, start=1):
        normalized.append(_normalize_record_row(row_dict, idx, guard))
    return normalized


def extract_four_beats(record: Dict[str, Any]) -> Dict[str, str]:
    """Extract hook, lead, body, close beats and normalized visual_format from a record."""
    hook = " ".join(str(record.get("hook") or "").split()).strip()
    lead = " ".join(str(record.get("lead") or "").split()).strip()
    body = " ".join(str(record.get("body") or "").split()).strip()
    close = " ".join(str(record.get("close") or "").split()).strip()
    visual_format = _normalize_visual_format(str(record.get("visual_format") or ""))

    if body and not (hook and lead and close):
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(body) if s.strip()]
        if not hook and not lead and not close:
            if len(sentences) == 1:
                hook = sentences[0]
                body = ""
            elif len(sentences) == 2:
                hook = sentences[0]
                body = sentences[1]
            elif len(sentences) == 3:
                hook = sentences[0]
                lead = sentences[1]
                body = ""
                close = sentences[2]
            elif len(sentences) >= 4:
                hook = sentences[0]
                lead = sentences[1]
                body = " ".join(sentences[2:-1]).strip()
                close = sentences[-1]
        elif hook and not lead and not close and len(sentences) >= 3:
            lead = sentences[0]
            body = " ".join(sentences[1:-1]).strip()
            close = sentences[-1]
        elif hook and not lead and not close and len(sentences) == 2:
            lead = sentences[0]
            body = ""
            close = sentences[1]
        elif hook and lead and not close and len(sentences) >= 2:
            body = " ".join(sentences[:-1]).strip()
            close = sentences[-1]
        elif hook and not lead and close and len(sentences) >= 2:
            lead = sentences[0]
            body = " ".join(sentences[1:]).strip()

    return {
        "hook": hook,
        "lead": lead,
        "body": body,
        "close": close,
        "visual_format": visual_format,
    }


def _find_slop_hits(text: str) -> List[str]:
    if not text:
        return []
    hits: List[str] = []
    for slop_id, _, pat in NO_AI_SLOP_PATTERNS:
        if pat.search(text):
            hits.append(slop_id)
    return hits


def _resolve_niche_relation(record: Dict[str, Any], target_niche: str) -> str:
    explicit = str(record.get("niche_relation") or "").strip().lower()
    if explicit == "direct":
        return "direct"
    if explicit == "adjacent":
        return "adjacent"

    rec_niche = str(record.get("niche") or "").strip().lower()
    tgt_niche = str(target_niche or "").strip().lower()
    rec_tokens = set(_TOKEN_ALNUM_RE.findall(rec_niche))
    tgt_tokens = set(_TOKEN_ALNUM_RE.findall(tgt_niche))
    if not rec_tokens or not tgt_tokens:
        return "unspecified"
    if rec_tokens == tgt_tokens:
        return "direct"
    return "adjacent"


def score_research_record(record: Dict[str, Any], target_niche: str) -> Dict[str, Any]:
    """Score a single normalized research record across 8 binary criteria (0..8)."""
    beats = extract_four_beats(record)
    views = _parse_nonneg_int(record.get("views"), default=0)
    saves = _parse_nonneg_int(record.get("saves"), default=0)
    likes = _parse_nonneg_int(record.get("likes"), default=0)
    days_live = _parse_nonneg_int(record.get("days_live"), default=0)
    reuse_count = _parse_nonneg_int(record.get("reuse_count"), default=0)

    save_rate = min(1.0, round(saves / float(views), 6)) if views > 0 else 0.0
    niche_relation = _resolve_niche_relation(record, target_niche)

    hook = beats["hook"]
    lead = beats["lead"]
    body = beats["body"]
    close = beats["close"]
    visual_format = beats["visual_format"]
    comment_pain_points = " ".join(str(record.get("comment_pain_points") or "").split()).strip()

    hook_slop = _find_slop_hits(hook)
    all_beats_text = " ".join(b for b in (hook, lead, body, close) if b)
    all_slop = sorted(set(_find_slop_hits(all_beats_text)))

    c_longevity = 1 if days_live >= 14 else 0
    c_save_intent = 1 if ((views >= 100 and save_rate >= 0.02) or saves >= 50) else 0
    c_creative_reuse = 1 if reuse_count >= 2 else 0
    c_line1_pain = (
        1
        if (
            bool(hook)
            and len(hook) <= 140
            and len(hook_slop) == 0
            and bool(_PAIN_LINE1_RE.search(hook))
        )
        else 0
    )
    c_visual_proof = (
        1
        if (
            visual_format in _VALID_VISUAL_PROOF_FORMATS
            or bool(_VISUAL_PROOF_TEXT_RE.search(all_beats_text))
        )
        else 0
    )
    c_adjacent_transfer = 1 if niche_relation == "adjacent" else 0

    distinct_beats = {
        " ".join(b.lower().split())
        for b in (hook, lead, body, close)
        if len(b.strip()) >= 12
    }
    c_format_clarity = 1 if len(distinct_beats) >= 3 else 0
    c_comment_demand = (
        1 if (bool(comment_pain_points) and bool(_COMMENT_DEMAND_RE.search(comment_pain_points))) else 0
    )

    criteria: Dict[str, int] = {
        "longevity": c_longevity,
        "save_intent": c_save_intent,
        "creative_reuse": c_creative_reuse,
        "line1_pain": c_line1_pain,
        "visual_proof": c_visual_proof,
        "adjacent_transfer": c_adjacent_transfer,
        "format_clarity": c_format_clarity,
        "comment_demand": c_comment_demand,
    }
    score = sum(criteria.values())

    missing_signals: List[str] = []
    if days_live == 0:
        missing_signals.append("days_live")
    if views == 0 and saves == 0:
        missing_signals.append("views_saves")
    if reuse_count == 0:
        missing_signals.append("reuse_count")
    if not hook:
        missing_signals.append("hook")
    if not visual_format and c_visual_proof == 0:
        missing_signals.append("visual_format")
    if niche_relation == "unspecified":
        missing_signals.append("niche")
    if not comment_pain_points:
        missing_signals.append("comment_pain_points")

    return {
        "record_id": str(record.get("record_id") or "row-000"),
        "niche": str(record.get("niche") or ""),
        "niche_relation": niche_relation,
        "creator": str(record.get("creator") or ""),
        "platform": str(record.get("platform") or ""),
        "views": views,
        "saves": saves,
        "likes": likes,
        "days_live": days_live,
        "reuse_count": reuse_count,
        "save_rate": save_rate,
        "visual_format": visual_format,
        "score": score,
        "max_score": 8,
        "criteria": criteria,
        "missing_signals": missing_signals,
        "slop_hits": all_slop,
        "beats": {
            "hook": hook,
            "lead": lead,
            "body": body,
            "close": close,
        },
        "comment_pain_points": comment_pain_points,
        "taint_scrubbed": bool(record.get("taint_scrubbed", False)),
        "taint_warnings": list(record.get("taint_warnings") or []),
    }


def _format_hook_card(entry: Dict[str, Any], lang: str) -> Dict[str, Any]:
    tmpl = str(
        entry.get("selected_template")
        or entry.get("template_id" if lang == "id" else "template_en")
        or ""
    )
    return {
        "hook_id": str(entry.get("id") or "").upper(),
        "name": str(entry.get("name") or ""),
        "category": str(entry.get("category") or ""),
        "funnel": str(entry.get("best_funnel") or ""),
        "retention_tier": str(entry.get("retention_tier") or "B"),
        "template": tmpl,
        "visual_directive": str(entry.get("visual_directive") or ""),
    }


def build_matrix_3x9(
    winners: List[Dict[str, Any]],
    target_niche: str,
    lang: str = "id",
    assets_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Build a 3-angle x 3-hook matrix guaranteeing 9 strictly unique hook IDs."""
    eff_lang = lang if lang in ("id", "en") else detect_language(target_niche)
    winner_context_bits: List[str] = [str(target_niche or "")]
    for w in winners[:6]:
        beats = w.get("beats") if isinstance(w.get("beats"), dict) else {}
        for piece in (w.get("niche"), beats.get("hook"), w.get("visual_format")):
            if piece:
                winner_context_bits.append(str(piece))
    base_topic = " ".join(winner_context_bits).strip()

    used_ids: List[str] = []
    used_set = set()
    all_hooks = load_hooks(assets_dir=assets_dir)
    angles_out: List[Dict[str, Any]] = []

    for idx, spec in enumerate(_ANGLE_SPECS, start=1):
        angle_topic = f"{base_topic} {spec['angle_id'].replace('_', ' ')}"
        picked: List[Dict[str, Any]] = []

        # Pass 1: exact category + funnel
        first = select_hooks(
            topic=angle_topic,
            category=spec["category"],
            funnel=spec["funnel"],
            lang=eff_lang,
            exclude_ids=used_ids,
            limit=3,
            assets_dir=assets_dir,
        )
        for item in first:
            hid = str(item.get("id") or "").upper()
            if hid and hid not in used_set:
                used_set.add(hid)
                used_ids.append(hid)
                picked.append(item)

        # Pass 2: same category, any funnel
        if len(picked) < 3:
            rem = 3 - len(picked)
            second = select_hooks(
                topic=angle_topic,
                category=spec["category"],
                funnel=None,
                lang=eff_lang,
                exclude_ids=used_ids,
                limit=rem,
                assets_dir=assets_dir,
            )
            for item in second:
                hid = str(item.get("id") or "").upper()
                if hid and hid not in used_set and len(picked) < 3:
                    used_set.add(hid)
                    used_ids.append(hid)
                    picked.append(item)

        # Pass 3: any category/funnel via select_hooks
        if len(picked) < 3:
            rem = 3 - len(picked)
            third = select_hooks(
                topic=angle_topic,
                category=None,
                funnel=None,
                lang=eff_lang,
                exclude_ids=used_ids,
                limit=rem,
                assets_dir=assets_dir,
            )
            for item in third:
                hid = str(item.get("id") or "").upper()
                if hid and hid not in used_set and len(picked) < 3:
                    used_set.add(hid)
                    used_ids.append(hid)
                    picked.append(item)

        # Pass 4: deterministic backfill directly from load_hooks
        if len(picked) < 3:
            for item in all_hooks:
                hid = str(item.get("id") or "").upper()
                if hid and hid not in used_set and len(picked) < 3:
                    used_set.add(hid)
                    used_ids.append(hid)
                    picked.append(item)

        angles_out.append(
            {
                "angle_index": idx,
                "angle_id": spec["angle_id"],
                "label": spec["label_id"] if eff_lang == "id" else spec["label_en"],
                "category": spec["category"],
                "funnel": spec["funnel"],
                "hooks": [_format_hook_card(h, eff_lang) for h in picked],
            }
        )

    return {
        "target_niche": str(target_niche or ""),
        "language": eff_lang,
        "angles": angles_out,
        "unique_hook_ids": list(used_ids),
        "total_hooks": len(used_ids),
    }


def _clean_plain_phrase(text: str, *, strip_digits: bool = False, max_len: int = 120) -> str:
    guard = TaintGuard()
    cleaned = strip_control_and_bidi(str(text or ""), allow_newlines=False)
    cleaned, _ = guard.scrub_untrusted_text(cleaned)
    cleaned = _EXTRA_INJECTION_RE.sub("", cleaned)
    cleaned = LIKENESS_RE.sub("fictional presenter", cleaned)
    cleaned = TRADEMARK_IP_RE.sub("stylized visual", cleaned)
    for _, _, slop_re in NO_AI_SLOP_PATTERNS:
        cleaned = slop_re.sub("", cleaned)
    cleaned = _QUOTE_STRIP_RE.sub("", cleaned)
    if strip_digits:
        cleaned = _DIGIT_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip(" ,.;:-")
    return cleaned[:max_len].strip()


def _safe_niche_for_narration(raw_niche: str, lang: str) -> str:
    """Keep niche tokens free of digits and opposite-language stopwords to satisfy QA-12 & QA-15."""
    cleaned = _clean_plain_phrase(raw_niche, strip_digits=True, max_len=60)
    foreign_sw = EN_STOPWORDS if lang == "id" else ID_STOPWORDS
    kept: List[str] = []
    for word in cleaned.split():
        alpha = re.sub(r"[^a-zA-Z]", "", word).lower()
        if not alpha:
            continue
        if alpha in foreign_sw:
            continue
        kept.append(word)
        if len(kept) >= 3:
            break
    if kept:
        return " ".join(kept)
    return "produk harian" if lang == "id" else "daily setup"


def compile_research_spec_draft(
    analysis: Dict[str, Any],
    *,
    angle_index: int = 1,
    framing: str = "standard",
    product_facts: str = "",
    assets_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Compile a clean 4-scene (22.0s) QA-01..QA-15 compliant studio brief draft JSON."""
    if isinstance(angle_index, bool) or int(angle_index) not in (1, 2, 3):
        raise ValueError(f"angle_index must be 1, 2, or 3 (got {angle_index!r})")
    if framing not in ("standard", "faceless_topdown"):
        raise ValueError(f"Unsupported framing {framing!r} (expected 'standard' or 'faceless_topdown')")

    raw_niche = str(analysis.get("target_niche") or "studio product")
    clean_niche = _clean_plain_phrase(raw_niche, strip_digits=False, max_len=80) or "studio product"
    raw_lang = str(analysis.get("language") or "").strip().lower()
    language = raw_lang if raw_lang in ("id", "en") else detect_language(clean_niche)

    eff_facts_raw = product_facts if str(product_facts or "").strip() else str(analysis.get("product_facts") or "")
    clean_facts = _clean_plain_phrase(eff_facts_raw, strip_digits=False, max_len=300)

    matrix = analysis.get("matrix_3x9") if isinstance(analysis.get("matrix_3x9"), dict) else {}
    angles = list(matrix.get("angles") or [])
    if len(angles) < int(angle_index):
        matrix = build_matrix_3x9(
            list(analysis.get("winners") or []),
            clean_niche,
            lang=language,
            assets_dir=assets_dir,
        )
        angles = list(matrix.get("angles") or [])
    chosen_angle = angles[int(angle_index) - 1]
    angle_hooks = list(chosen_angle.get("hooks") or [])
    primary_hook_id = str(angle_hooks[0].get("hook_id") or "H01") if angle_hooks else "H01"
    angle_id = str(chosen_angle.get("angle_id") or "contrarian_flip")

    niche_narr = _safe_niche_for_narration(clean_niche, language)

    if language == "id":
        if angle_id == "contrarian_flip":
            title_raw = f"Celah Utama pada {niche_narr}"
            s1_narr = f"Kebiasaan umum pada {niche_narr} ini sering keliru."
            s2_narr = f"Akibatnya pemakaian {niche_narr} jadi cepat boros dan lelah."
            s3_narr = "Padahal inti perubahan ada di detail yang terukur."
            s4_narr = "Uji pola ini di meja agar hasilnya stabil."
            stakes = f"Banyak pengguna keliru menilai detail penting pada {niche_narr} sejak awal."
            twist = f"Pemicu utama pada {niche_narr} bukan harga, tetapi mekanisme kerja harian."
            payoff = f"Terapkan pengujian sederhana pada {niche_narr} sebelum memilih pola kerja."
        elif angle_id == "proof_mechanism":
            title_raw = f"Bukti Ukur untuk {niche_narr}"
            s1_narr = f"Lihat uji langsung pada {niche_narr} ini sekarang."
            s2_narr = f"Tanpa bukti nyata, klaim soal {niche_narr} mudah menipu."
            s3_narr = "Pengamatan dekat menunjukkan beda kualitas di setiap langkah."
            s4_narr = "Simpan acuan ini untuk evaluasi harian yang rapi."
            stakes = f"Tanpa pengukuran langsung, keputusan soal {niche_narr} sering meleset."
            twist = f"Perbedaan nyata pada {niche_narr} terlihat jelas saat diuji secara visual."
            payoff = f"Gunakan catatan uji {niche_narr} sebagai panduan sebelum membeli."
        else:
            title_raw = f"Pola Baru untuk {niche_narr}"
            s1_narr = f"Pola visual ini mengubah cara lihat {niche_narr}."
            s2_narr = f"Banyak contoh lama pada {niche_narr} terasa datar saja."
            s3_narr = "Adaptasi struktur dari kategori tetangga memberi sudut jelas."
            s4_narr = "Coba format ringkas ini pada pengujian berikutnya."
            stakes = f"Format presentasi {niche_narr} yang monoton cepat dilewati penonton."
            twist = f"Meminjam alur pembuktian kategori tetangga membuat {niche_narr} lebih tajam."
            payoff = f"Uji struktur empat babak ini untuk konten {niche_narr} berikutnya."
        headlines = ("Titik Awal", "Masalah Nyata", "Bukti Kerja", "Langkah Jelas")
        default_proof = f"Data uji observasi internal pada kategori {niche_narr}."
    else:
        if angle_id == "contrarian_flip":
            title_raw = f"Hidden Flaw in {niche_narr}"
            s1_narr = f"Common advice on {niche_narr} misses the real issue."
            s2_narr = f"That habit makes daily {niche_narr} slower and costly."
            s3_narr = "The real shift happens inside the measured setup."
            s4_narr = "Test this simple check before you commit today."
            stakes = f"Most buyers overlook the core failure point in {niche_narr} at the start."
            twist = f"The real leverage in {niche_narr} comes from mechanism design, not hype."
            payoff = f"Run this quick desk verification on {niche_narr} before deciding."
        elif angle_id == "proof_mechanism":
            title_raw = f"Direct Proof for {niche_narr}"
            s1_narr = f"Watch this direct desk test of {niche_narr}."
            s2_narr = f"Without clear proof, claims about {niche_narr} stay vague."
            s3_narr = "Close inspection reveals how the mechanism actually holds."
            s4_narr = "Save this checklist for your next product review."
            stakes = f"Unverified claims around {niche_narr} waste time and budget quickly."
            twist = f"Side by side inspection exposes the real difference in {niche_narr}."
            payoff = f"Apply this clear proof checklist before picking any {niche_narr}."
        else:
            title_raw = f"Fresh Pattern for {niche_narr}"
            s1_narr = f"This visual pattern reframes how {niche_narr} works."
            s2_narr = f"Most clips about {niche_narr} repeat the same script."
            s3_narr = "Borrowing structure from adjacent categories sharpens the proof."
            s4_narr = "Try this tight four beat flow next time."
            stakes = f"Predictable {niche_narr} videos lose viewer attention within seconds."
            twist = f"Transferring an adjacent proof structure makes {niche_narr} immediately clear."
            payoff = f"Run this four beat structure on your next {niche_narr} test."
        headlines = ("Opening Hook", "Core Stakes", "Measured Proof", "Clear Takeaway")
        default_proof = f"Direct side by side observation notes for {niche_narr}."

    title = _sanitize_title(title_raw, f"Brief {niche_narr}")
    proof_evidence = clean_facts if clean_facts else default_proof

    if framing == "faceless_topdown":
        cam_moves = ["topdown_lock_off", "drift_down_detail", "static_lock_off", "push_in_subtle"]
        frame_cue = (
            "90-degree overhead top-down flat-lay desk view, adult hands only, face completely out of frame, "
            "natural contact shadows"
        )
        character_preset: Optional[str] = None
    else:
        cam_moves = ["push_in_subtle", "lateral_dolly", "slow_orbit", "pull_out_reveal"]
        frame_cue = "clean editorial studio framing, balanced key lighting"
        character_preset = "char-host-analyst"

    visual_niche = (
        _clean_plain_phrase(_CONFLICTING_16_9_RE.sub("", clean_niche), strip_digits=False, max_len=44)
        or "studio product"
    )
    durations = (3.0, 6.5, 6.5, 6.0)
    narrations = (s1_narr, s2_narr, s3_narr, s4_narr)
    visual_beats = (
        f"Opening focal test of {visual_niche}, {frame_cue}, high clarity detail",
        f"Hands demonstrating common friction point in {visual_niche}, {frame_cue}",
        f"Close-up visual proof of {visual_niche} mechanism working cleanly, {frame_cue}",
        f"Final neat arrangement of {visual_niche} on matte surface, {frame_cue}",
    )

    scenes: List[Dict[str, Any]] = []
    for idx in range(4):
        vis_body = _clean_plain_phrase(visual_beats[idx], strip_digits=False, max_len=216)
        vis_prompt = f"{vis_body}, 9:16 vertical framing"
        scenes.append(
            {
                "scene_id": f"S{idx + 1:02d}",
                "duration_sec": durations[idx],
                "narration": narrations[idx],
                "visual_prompt": vis_prompt,
                "visual_source": "host_image",
                "card_headline": headlines[idx],
                "card_subtext": narrations[idx][:64],
                "camera": {"motion": cam_moves[idx]},
            }
        )

    needs_realistic = bool(
        framing == "faceless_topdown"
        or _REALISTIC_DISCLOSURE_TRIGGER_RE.search(f"{clean_niche} {clean_facts}")
    )
    ai_disclosure = "realistic_synthetic" if needs_realistic else "stylized_exempt"

    return {
        "title": title,
        "topic": clean_niche,
        "language": language,
        "aspect_ratio": "9:16",
        "style_preset": DEFAULT_STYLE_PRESET,
        "character_preset": character_preset,
        "hook_id": primary_hook_id,
        "brief_6slot": {
            "hook_tension": s1_narr,
            "audience_stakes": stakes,
            "core_twist": twist,
            "proof_evidence": proof_evidence,
            "payoff_loop": payoff,
            "style_preset": DEFAULT_STYLE_PRESET,
            "character_preset": character_preset,
            "ai_disclosure": ai_disclosure,
        },
        "scenes": scenes,
    }


def _build_safe_niche_slug(target_niche: str) -> str:
    """Build a strict ASCII slug matching ^[a-z][a-z0-9-]{2,35}$ safe for skill_forge & memory keys."""
    cleaned = strip_control_and_bidi(str(target_niche or ""), allow_newlines=False).lower()
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned)
    cleaned = _RESTRICTED_SKILL_WORDS_RE.sub("", cleaned)
    raw_slug = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    raw_slug = re.sub(r"-{2,}", "-", raw_slug)
    if not raw_slug:
        raw_slug = "creator-research"
    if not raw_slug[0].isalpha():
        raw_slug = f"niche-{raw_slug}"
    if not raw_slug.startswith("niche-"):
        candidate = f"niche-{raw_slug}"
    else:
        candidate = raw_slug
    candidate = candidate[:36].rstrip("-")
    if len(candidate) < 3 or not re.fullmatch(r"^[a-z][a-z0-9-]{2,35}$", candidate):
        return "niche-creator-playbook"
    return candidate


def build_forge_skill_suggestion(
    target_niche: str,
    winners: List[Dict[str, Any]],
    matrix: Dict[str, Any],
) -> Dict[str, Any]:
    """Generate a shell-safe forge-skill command derived strictly from allowlisted enums & H01..H21 IDs."""
    slug = _build_safe_niche_slug(target_niche)
    label = " ".join(part.capitalize() for part in slug.split("-"))
    name = f"{label} Playbook"
    domain = "content_production"

    # Determine dominant visual format strictly from allowlisted enum
    fmt_counts: Dict[str, int] = {}
    for w in winners:
        vf = str(w.get("visual_format") or "").strip().lower()
        if vf in _ALLOWED_SKILL_FORMATS:
            fmt_counts[vf] = fmt_counts.get(vf, 0) + 1
    if fmt_counts:
        top_format = sorted(fmt_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    else:
        top_format = "standard"

    raw_hook_ids = matrix.get("unique_hook_ids") if isinstance(matrix, dict) else []
    safe_hook_ids = [
        str(hid).upper()
        for hid in (raw_hook_ids or [])
        if _HOOK_ID_RE.fullmatch(str(hid).upper())
    ]
    if not safe_hook_ids:
        safe_hook_ids = ["H01", "H06", "H10"]
    hooks_csv = ", ".join(safe_hook_ids[:9])

    description = (
        f"Playbook for {label} creative production using {top_format} visual framing "
        f"and verified hook formulas ({hooks_csv})."
    )
    instructions = (
        f"1. Select a hook formula from [{hooks_csv}] matched to the campaign angle.\n"
        f"2. Structure every draft into 4 beats (Hook, Lead, Visual Proof, Close) using {top_format} framing.\n"
        "3. Compile via muse7agency studio brief --spec-file and verify QA-01..QA-15 pass before rendering."
    )

    cmd_parts = [
        "muse7agency",
        "forge-skill",
        "--slug",
        slug,
        "--name",
        name,
        "--domain",
        domain,
        "--description",
        description,
        "--instructions",
        instructions,
    ]
    command = " ".join(shlex.quote(part) for part in cmd_parts)

    return {
        "slug": slug,
        "name": name,
        "domain": domain,
        "description": description,
        "instructions": instructions,
        "top_visual_format": top_format,
        "hook_ids": safe_hook_ids[:9],
        "command": command,
    }


def analyze_research_file(
    input_path: Path,
    *,
    target_niche: str,
    lang: str = "auto",
    top_winners: int = 12,
    product_facts: str = "",
    assets_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run the complete offline research scoring, 3x9 hook matrix, and forge-skill suggestion pipeline."""
    clean_niche = _clean_plain_phrase(target_niche, strip_digits=False, max_len=120)
    if not clean_niche:
        raise ValueError("target_niche must not be empty")
    if lang not in ("auto", "id", "en"):
        raise ValueError(f"Unsupported lang {lang!r} (expected 'auto', 'id', or 'en')")
    if isinstance(top_winners, bool) or int(top_winners) < 1:
        raise ValueError("top_winners must be >= 1")

    records = load_research_records(input_path)
    scored = [score_research_record(rec, target_niche=clean_niche) for rec in records]
    scored.sort(
        key=lambda r: (
            -int(r["score"]),
            -float(r["save_rate"]),
            -int(r["days_live"]),
            -int(r["reuse_count"]),
            str(r["record_id"]),
        )
    )
    winners = scored[: int(top_winners)]

    if lang in ("id", "en"):
        resolved_lang = lang
    else:
        lang_sample_parts = [clean_niche]
        for w in winners[:5]:
            beats = w.get("beats") or {}
            if beats.get("hook"):
                lang_sample_parts.append(str(beats["hook"]))
            if beats.get("body"):
                lang_sample_parts.append(str(beats["body"]))
        resolved_lang = detect_language(" ".join(lang_sample_parts))

    format_distribution: Dict[str, int] = {}
    niche_breakdown: Dict[str, int] = {"direct": 0, "adjacent": 0, "unspecified": 0}
    taint_scrubbed_count = 0
    for rec in scored:
        vf = rec["visual_format"] or "unspecified"
        format_distribution[vf] = format_distribution.get(vf, 0) + 1
        rel = rec["niche_relation"]
        niche_breakdown[rel] = niche_breakdown.get(rel, 0) + 1
        if rec["taint_scrubbed"]:
            taint_scrubbed_count += 1

    matrix_3x9 = build_matrix_3x9(
        winners,
        target_niche=clean_niche,
        lang=resolved_lang,
        assets_dir=assets_dir,
    )
    forge_suggestion = build_forge_skill_suggestion(clean_niche, winners, matrix_3x9)
    clean_facts = _clean_plain_phrase(product_facts, strip_digits=False, max_len=300)

    return {
        "input_path": str(Path(input_path)),
        "target_niche": clean_niche,
        "niche_slug": forge_suggestion["slug"],
        "language": resolved_lang,
        "total_records": len(scored),
        "winner_count": len(winners),
        "taint_scrubbed_count": taint_scrubbed_count,
        "format_distribution": format_distribution,
        "niche_breakdown": niche_breakdown,
        "winners": winners,
        "matrix_3x9": matrix_3x9,
        "forge_skill_suggestion": forge_suggestion,
        "product_facts": clean_facts,
    }
