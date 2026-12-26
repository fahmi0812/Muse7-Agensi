"""TrendRadar formulas.json ingest, SQLite cache, and brief formula selection."""
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core.db import SCHEMA_VERSION, connect_db, ensure_schema
from core.taint_guard import TaintGuard, check_captcha_text, check_json_depth
from studio.feedback import resolve_db_path
from tools.trend_host import HOSTED_FORMULAS_URL, LOCAL_FORMULAS_URL

DEFAULT_TREND_URL = HOSTED_FORMULAS_URL
LOCAL_TREND_URL = LOCAL_FORMULAS_URL
VALID_FORMULA_TYPES: Tuple[str, ...] = ("evergreen_upgrade", "current", "out_of_box")
VALID_MARKETS: Tuple[str, ...] = ("JP", "KR", "ID", "US", "CN", "GLOBAL")
VALID_ASPECTS: Tuple[str, ...] = ("9:16", "16:9")
VALID_AUDIO: Tuple[str, ...] = ("music_sfx", "voiceover", "mixed")
VALID_ENGINE_MODES: Tuple[str, ...] = ("full_muse", "mix", "full_elevenlabs")
STAGE_C_FORMULA_KEYS: Tuple[str, ...] = (
    "sfx_per_sec",
    "beat_sync_pct",
    "vfx_patterns",
    "sound_design",
)
CLASSY_ZOOM_MARKETS: frozenset = frozenset({"JP", "KR"})
CONTEST_SHAKE_FORMULAS: frozenset = frozenset({"F10", "F11", "F12"})
OPENING_CAMERA_ZOOM = "push_in_subtle"
OPENING_CAMERA_SHAKE = "subtle_handheld"
STAGE_C_CLIP_NOTES: Dict[str, str] = {
    "opening_0_3s": (
        "prefer zoom/push-in (classy JP/KR) or handheld shake (AI contest); never static"
    ),
    "sfx": "sparse bell_chime or diegetic; avoid whoosh/glitch/bass_drop",
    "cut_on_beat": "do not force cut-on-beat",
}
MAX_PAYLOAD_BYTES = 2 * 1024 * 1024
MAX_JSON_DEPTH = 16
FETCH_TIMEOUT_S = 15.0
_FORMULA_ID_RE = re.compile(r"^F[0-9]{2}$")
_FINDING_ID_RE = re.compile(r"^K[0-9]{2}$")
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?$")
_USER_AGENT = "Muse7-TrendRadar/1.0"

TREND_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS trend_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL,
    generated_at TEXT NOT NULL,
    source_page TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    sample_json TEXT NOT NULL DEFAULT '{}',
    findings_json TEXT NOT NULL DEFAULT '[]',
    anti_patterns_json TEXT NOT NULL DEFAULT '[]',
    limits_json TEXT NOT NULL DEFAULT '[]',
    payload_json TEXT NOT NULL,
    synced_at REAL NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS trend_formulas (
    formula_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    markets_json TEXT NOT NULL,
    platforms_json TEXT NOT NULL,
    aspect TEXT NOT NULL,
    duration_target REAL,
    duration_min REAL,
    duration_max REAL,
    first_cut_s REAL,
    shots INTEGER,
    motion_by_0_2s INTEGER NOT NULL DEFAULT 1,
    hook_0_3s TEXT NOT NULL DEFAULT '',
    structure_json TEXT NOT NULL DEFAULT '[]',
    audio TEXT NOT NULL DEFAULT '',
    narration INTEGER NOT NULL DEFAULT 0,
    on_screen_text TEXT NOT NULL DEFAULT '',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    examples_json TEXT NOT NULL DEFAULT '[]',
    ai_production TEXT NOT NULL DEFAULT '',
    formula_json TEXT NOT NULL,
    FOREIGN KEY (snapshot_id) REFERENCES trend_snapshots(snapshot_id)
);
"""


class TrendValidationError(ValueError):
    """Raised when formulas.json fails the published contract."""


class TrendFetchError(OSError):
    """Raised when the TrendRadar URL cannot be fetched."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "Redirects are disabled for TrendRadar fetch",
            headers,
            fp,
        )


def default_trend_url() -> str:
    return str(os.environ.get("MUSE7_TREND_URL") or DEFAULT_TREND_URL).strip() or DEFAULT_TREND_URL


def trend_source_urls(explicit: Optional[str] = None) -> List[str]:
    """Prefer local serve, then hosted app, unless --url overrides the chain."""
    if explicit and str(explicit).strip():
        return [str(explicit).strip()]
    ordered: List[str] = []
    for item in (LOCAL_TREND_URL, default_trend_url()):
        if item and item not in ordered:
            ordered.append(item)
    if HOSTED_FORMULAS_URL not in ordered:
        ordered.append(HOSTED_FORMULAS_URL)
    return ordered


def hook_id_for_formula(formula_id: str) -> str:
    """Map F01..F12 onto research hook IDs H22..H33 without colliding with H01..H21."""
    clean = str(formula_id or "").strip().upper()
    if not _FORMULA_ID_RE.fullmatch(clean):
        raise TrendValidationError(f"Invalid formula id {formula_id!r}")
    return f"H{int(clean[1:]) + 21:02d}"


def map_audio_plan(formula: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Map formula.audio/narration onto existing audio_mode + engine_mode (no new ElevenLabs)."""
    if not isinstance(formula, dict):
        return {
            "audio": "",
            "narration": False,
            "audio_mode": "lavfi_ambient",
            "engine_mode": "full_muse",
            "voiceover": False,
        }
    audio = str(formula.get("audio") or "").strip().lower()
    if audio not in VALID_AUDIO:
        audio = "music_sfx"
    voiceover = audio == "voiceover"
    mixed = audio == "mixed"
    if audio == "music_sfx":
        return {
            "audio": audio,
            "narration": False,
            "audio_mode": "lavfi_ambient",
            "engine_mode": "full_muse",
            "voiceover": False,
        }
    if voiceover:
        return {
            "audio": audio,
            "narration": True,
            "audio_mode": "tts",
            "engine_mode": "mix",
            "voiceover": True,
        }
    return {
        "audio": audio,
        "narration": bool(mixed),
        "audio_mode": "tts",
        "engine_mode": "mix",
        "voiceover": mixed,
    }


def opening_camera_for_formula(formula: Optional[Dict[str, Any]]) -> str:
    """K04 classy JP/KR = zoom/push-in; K05 AI contest = handheld shake. Never static."""
    if not isinstance(formula, dict):
        return OPENING_CAMERA_ZOOM
    fid = str(formula.get("id") or "").strip().upper()
    blob = " ".join(
        [
            str(formula.get("sound_design") or ""),
            str(formula.get("ai_production") or ""),
            " ".join(str(x) for x in (formula.get("vfx_patterns") or [])),
        ]
    ).lower()
    contest = fid in CONTEST_SHAKE_FORMULAS or "aiwinter" in blob or "lomba ai" in blob
    if contest:
        return OPENING_CAMERA_SHAKE
    return OPENING_CAMERA_ZOOM


def opening_directive_for_formula(formula: Optional[Dict[str, Any]]) -> str:
    """Plain-language 0-3s camera rule for briefs and S01 visual prompts."""
    cam = opening_camera_for_formula(formula)
    markets = {
        str(item).strip().upper()
        for item in ((formula or {}).get("markets") or [])
        if str(item).strip()
    }
    if cam == OPENING_CAMERA_SHAKE:
        return "handheld camera shake in the first 3s, never static"
    if markets & CLASSY_ZOOM_MARKETS:
        return "zoom/push-in in the first 3s, never static"
    return "camera motion in the first 3s, never static"


def stage_c_audio_vfx(formula: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Surface optional Stage C fields plus derived opening camera. Missing keys stay None."""
    raw = formula if isinstance(formula, dict) else {}
    sfx = raw.get("sfx_per_sec")
    beat = raw.get("beat_sync_pct")
    patterns = raw.get("vfx_patterns")
    return {
        "sfx_per_sec": float(sfx) if isinstance(sfx, (int, float)) and not isinstance(sfx, bool) else None,
        "beat_sync_pct": float(beat) if isinstance(beat, (int, float)) and not isinstance(beat, bool) else None,
        "vfx_patterns": [str(item) for item in patterns] if isinstance(patterns, list) else [],
        "sound_design": str(raw.get("sound_design") or ""),
        "opening_camera": opening_camera_for_formula(raw),
        "opening_directive": opening_directive_for_formula(raw),
    }


def _schema_path() -> Path:
    return Path(__file__).resolve().parent.parent / "memory" / "schema.sql"


def _require_str(value: Any, field: str, allow_empty: bool = False) -> str:
    if isinstance(value, bool) or not isinstance(value, str):
        raise TrendValidationError(f"{field} must be a string")
    text = value.strip()
    if not text and not allow_empty:
        raise TrendValidationError(f"{field} must not be empty")
    return text


def _require_int(value: Any, field: str, minimum: Optional[int] = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TrendValidationError(f"{field} must be an integer")
    if minimum is not None and value < minimum:
        raise TrendValidationError(f"{field} must be >= {minimum}")
    return value


def _require_num(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TrendValidationError(f"{field} must be a number")
    return float(value)


def _optional_num(value: Any, field: str) -> Optional[float]:
    if value is None:
        return None
    return _require_num(value, field)


def _optional_int(value: Any, field: str) -> Optional[int]:
    if value is None:
        return None
    return _require_int(value, field, minimum=0)


def _scrub_text(value: Any, field: str, max_chars: int = 800) -> str:
    text = _require_str(value, field, allow_empty=True)
    check_captcha_text(text)
    cleaned, hits = TaintGuard().scrub_untrusted_text(text)
    if hits:
        raise TrendValidationError(f"{field} contains untrusted or secret text")
    compact = " ".join(cleaned.split()).strip()
    if len(compact) > max_chars:
        compact = compact[: max_chars - 3].rstrip() + "..."
    return compact


def _validate_evidence(raw: Any, field: str) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        raise TrendValidationError(f"{field} must be a list")
    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise TrendValidationError(f"{field}[{idx}] must be an object")
        out.append(
            {
                "metric": _scrub_text(item.get("metric"), f"{field}[{idx}].metric", 120),
                "value": _scrub_text(item.get("value"), f"{field}[{idx}].value", 120),
                "n": _require_int(item.get("n"), f"{field}[{idx}].n", minimum=0),
            }
        )
    return out


def _validate_examples(raw: Any, field: str) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        raise TrendValidationError(f"{field} must be a list")
    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise TrendValidationError(f"{field}[{idx}] must be an object")
        url = _require_str(item.get("url"), f"{field}[{idx}].url")
        if not (url.startswith("https://") or url.startswith("http://")):
            raise TrendValidationError(f"{field}[{idx}].url must be http(s)")
        views = item.get("views")
        likes = item.get("likes")
        if views is not None:
            views = _require_int(views, f"{field}[{idx}].views", minimum=0)
        if likes is not None:
            likes = _require_int(likes, f"{field}[{idx}].likes", minimum=0)
        out.append({"url": url, "views": views, "likes": likes})
    return out


def _validate_stage_c_fields(raw: Dict[str, Any], idx: int) -> Dict[str, Any]:
    """Optional Stage C audio/VFX keys. Absent or null is valid (older formula files)."""
    out: Dict[str, Any] = {}
    if "sfx_per_sec" in raw and raw.get("sfx_per_sec") is not None:
        sfx = _require_num(raw.get("sfx_per_sec"), f"formulas[{idx}].sfx_per_sec")
        if sfx < 0:
            raise TrendValidationError(f"formulas[{idx}].sfx_per_sec must be >= 0")
        out["sfx_per_sec"] = sfx
    if "beat_sync_pct" in raw and raw.get("beat_sync_pct") is not None:
        beat = _require_num(raw.get("beat_sync_pct"), f"formulas[{idx}].beat_sync_pct")
        if beat < 0 or beat > 100:
            raise TrendValidationError(f"formulas[{idx}].beat_sync_pct must be 0..100")
        out["beat_sync_pct"] = beat
    if "vfx_patterns" in raw and raw.get("vfx_patterns") is not None:
        patterns = raw.get("vfx_patterns")
        if not isinstance(patterns, list):
            raise TrendValidationError(f"formulas[{idx}].vfx_patterns must be a list")
        out["vfx_patterns"] = [
            _scrub_text(item, f"formulas[{idx}].vfx_patterns[{pi}]", 120)
            for pi, item in enumerate(patterns)
        ]
    if "sound_design" in raw and raw.get("sound_design") is not None:
        out["sound_design"] = _scrub_text(
            raw.get("sound_design"), f"formulas[{idx}].sound_design", 500
        )
    return out


def _validate_str_list(raw: Any, field: str, allowed: Optional[Sequence[str]] = None) -> List[str]:
    if not isinstance(raw, list) or not raw:
        raise TrendValidationError(f"{field} must be a non-empty list")
    out: List[str] = []
    for idx, item in enumerate(raw):
        text = _require_str(item, f"{field}[{idx!s}]")
        if allowed is not None and text not in allowed:
            raise TrendValidationError(f"{field}[{idx}] has unsupported value {text!r}")
        out.append(text)
    return out


def _validate_formula(raw: Any, idx: int) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise TrendValidationError(f"formulas[{idx}] must be an object")
    fid = _require_str(raw.get("id"), f"formulas[{idx}].id").upper()
    if not _FORMULA_ID_RE.fullmatch(fid):
        raise TrendValidationError(f"formulas[{idx}].id must match F00..F99")
    duration = raw.get("duration_s")
    if not isinstance(duration, dict):
        raise TrendValidationError(f"formulas[{idx}].duration_s must be an object")
    target = _require_num(duration.get("target"), f"formulas[{idx}].duration_s.target")
    dmin = _require_num(duration.get("min"), f"formulas[{idx}].duration_s.min")
    dmax = _require_num(duration.get("max"), f"formulas[{idx}].duration_s.max")
    if not (dmin <= target <= dmax) or target <= 0:
        raise TrendValidationError(f"formulas[{idx}].duration_s range is invalid")
    audio = _require_str(raw.get("audio"), f"formulas[{idx}].audio")
    if audio not in VALID_AUDIO:
        raise TrendValidationError(f"formulas[{idx}].audio must be one of {VALID_AUDIO}")
    narration = raw.get("narration")
    if not isinstance(narration, bool):
        raise TrendValidationError(f"formulas[{idx}].narration must be a boolean")
    motion = raw.get("motion_by_0_2s")
    if not isinstance(motion, bool):
        raise TrendValidationError(f"formulas[{idx}].motion_by_0_2s must be a boolean")
    ftype = _require_str(raw.get("type"), f"formulas[{idx}].type")
    if ftype not in VALID_FORMULA_TYPES:
        raise TrendValidationError(f"formulas[{idx}].type must be one of {VALID_FORMULA_TYPES}")
    aspect = _require_str(raw.get("aspect"), f"formulas[{idx}].aspect")
    if aspect not in VALID_ASPECTS:
        raise TrendValidationError(f"formulas[{idx}].aspect must be one of {VALID_ASPECTS}")
    structure = raw.get("structure")
    if not isinstance(structure, list) or not structure:
        raise TrendValidationError(f"formulas[{idx}].structure must be a non-empty list")
    struct_out = [_scrub_text(item, f"formulas[{idx}].structure[{si}]", 240) for si, item in enumerate(structure)]
    platforms = raw.get("platforms")
    if not isinstance(platforms, list) or not platforms:
        raise TrendValidationError(f"formulas[{idx}].platforms must be a non-empty list")
    plat_out = [_scrub_text(item, f"formulas[{idx}].platforms[{pi}]", 40) for pi, item in enumerate(platforms)]
    formula = {
        "id": fid,
        "name": _scrub_text(raw.get("name"), f"formulas[{idx}].name", 120),
        "type": ftype,
        "markets": _validate_str_list(raw.get("markets"), f"formulas[{idx}].markets", VALID_MARKETS),
        "platforms": plat_out,
        "aspect": aspect,
        "duration_s": {"target": target, "min": dmin, "max": dmax},
        "first_cut_s": _optional_num(raw.get("first_cut_s"), f"formulas[{idx}].first_cut_s"),
        "shots": _optional_int(raw.get("shots"), f"formulas[{idx}].shots"),
        "motion_by_0_2s": motion,
        "hook_0_3s": _scrub_text(raw.get("hook_0_3s"), f"formulas[{idx}].hook_0_3s", 400),
        "structure": struct_out,
        "audio": audio,
        "narration": narration,
        "on_screen_text": _scrub_text(raw.get("on_screen_text"), f"formulas[{idx}].on_screen_text", 240),
        "evidence": _validate_evidence(raw.get("evidence"), f"formulas[{idx}].evidence"),
        "examples": _validate_examples(raw.get("examples"), f"formulas[{idx}].examples"),
        "ai_production": _scrub_text(raw.get("ai_production"), f"formulas[{idx}].ai_production", 400),
    }
    formula.update(_validate_stage_c_fields(raw, idx))
    return formula


def validate_formulas_payload(data: Any) -> Dict[str, Any]:
    """Validate formulas.json against the published contract and return a sanitized copy."""
    if not isinstance(data, dict):
        raise TrendValidationError("payload must be a JSON object")
    schema_version = data.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != 1:
        raise TrendValidationError("schema_version must be 1")
    generated_at = _require_str(data.get("generated_at"), "generated_at")
    if not _ISO_RE.match(generated_at):
        raise TrendValidationError("generated_at must be an ISO-8601 timestamp")
    sample = data.get("sample")
    if not isinstance(sample, dict):
        raise TrendValidationError("sample must be an object")
    findings_raw = data.get("findings")
    if not isinstance(findings_raw, list):
        raise TrendValidationError("findings must be a list")
    findings: List[Dict[str, Any]] = []
    for idx, item in enumerate(findings_raw):
        if not isinstance(item, dict):
            raise TrendValidationError(f"findings[{idx}] must be an object")
        kid = _require_str(item.get("id"), f"findings[{idx}].id").upper()
        if not _FINDING_ID_RE.fullmatch(kid):
            raise TrendValidationError(f"findings[{idx}].id must match K00..K99")
        findings.append(
            {
                "id": kid,
                "text": _scrub_text(item.get("text"), f"findings[{idx}].text", 800),
                "evidence": _validate_evidence(item.get("evidence"), f"findings[{idx}].evidence"),
            }
        )
    formulas_raw = data.get("formulas")
    if not isinstance(formulas_raw, list) or not formulas_raw:
        raise TrendValidationError("formulas must be a non-empty list")
    formulas: List[Dict[str, Any]] = []
    seen: set = set()
    for idx, item in enumerate(formulas_raw):
        formula = _validate_formula(item, idx)
        if formula["id"] in seen:
            raise TrendValidationError(f"duplicate formula id {formula['id']}")
        seen.add(formula["id"])
        formulas.append(formula)
    anti_raw = data.get("anti_patterns")
    if anti_raw is None:
        anti_raw = []
    if not isinstance(anti_raw, list):
        raise TrendValidationError("anti_patterns must be a list")
    limits_raw = data.get("limits")
    if limits_raw is None:
        limits_raw = []
    if not isinstance(limits_raw, list):
        raise TrendValidationError("limits must be a list")
    return {
        "schema_version": 1,
        "generated_at": generated_at,
        "source_page": _scrub_text(data.get("source_page"), "source_page", 240),
        "sample": {
            "videos": _require_int(sample.get("videos"), "sample.videos", minimum=0),
            "visual_tagged": _require_int(sample.get("visual_tagged"), "sample.visual_tagged", minimum=0),
        },
        "findings": findings,
        "formulas": formulas,
        "anti_patterns": [
            _scrub_text(item, f"anti_patterns[{idx}]", 400) for idx, item in enumerate(anti_raw)
        ],
        "limits": [_scrub_text(item, f"limits[{idx}]", 640) for idx, item in enumerate(limits_raw)],
    }


def parse_formulas_bytes(raw: bytes) -> Dict[str, Any]:
    """Decode and validate a formulas.json body. Fail closed on bad data."""
    if not isinstance(raw, (bytes, bytearray)):
        raise TrendValidationError("payload must be bytes")
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise TrendValidationError(f"payload exceeds {MAX_PAYLOAD_BYTES} bytes")
    try:
        text = bytes(raw).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TrendValidationError("payload is not valid UTF-8") from exc
    check_captcha_text(text)
    check_json_depth(text, max_depth=MAX_JSON_DEPTH)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise TrendValidationError("payload is not valid JSON") from exc
    return validate_formulas_payload(data)


def _assert_safe_url(url: str) -> str:
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if (
        parsed.username is not None
        or parsed.password is not None
        or ".." in parsed.path
        or "%2e" in url.lower()
        or not host
    ):
        raise TrendFetchError("TrendRadar URL failed safety checks")
    if parsed.scheme == "https" and parsed.port in (None, 443):
        return url
    if parsed.scheme == "http" and host in ("127.0.0.1", "localhost") and parsed.port in (None, 80, 8000):
        return url
    raise TrendFetchError("TrendRadar URL failed safety checks (https, or http://127.0.0.1:8000)")


def fetch_formulas_json(
    url: Optional[str] = None,
    timeout: float = FETCH_TIMEOUT_S,
    fetcher: Optional[Callable[[str], bytes]] = None,
) -> bytes:
    """Fetch formulas.json. HTTPS hosts or local http://127.0.0.1:8000. Redirects disabled."""
    target = _assert_safe_url(str(url or default_trend_url()).strip())
    from urllib.parse import urlparse

    host = (urlparse(target).hostname or "").lower()
    if timeout == FETCH_TIMEOUT_S and host in ("127.0.0.1", "localhost"):
        timeout = 2.0
    if fetcher is not None:
        try:
            raw = fetcher(target)
        except TrendFetchError:
            raise
        except Exception as exc:
            raise TrendFetchError(f"TrendRadar fetch failed: {exc}") from exc
        if not isinstance(raw, (bytes, bytearray)):
            raise TrendFetchError("fetcher must return bytes")
        if len(raw) > MAX_PAYLOAD_BYTES:
            raise TrendFetchError("fetched payload exceeds size cap")
        return bytes(raw)
    opener = urllib.request.build_opener(_NoRedirectHandler)
    req = urllib.request.Request(target, headers={"User-Agent": _USER_AGENT})
    try:
        with opener.open(req, timeout=float(timeout)) as resp:
            chunks: List[bytes] = []
            total = 0
            while True:
                chunk = resp.read(16384)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > MAX_PAYLOAD_BYTES:
                    raise TrendFetchError("fetched payload exceeds size cap")
            return b"".join(chunks)
    except urllib.error.HTTPError as exc:
        try:
            exc.close()
        except Exception:
            pass
        raise TrendFetchError(f"TrendRadar fetch failed: {exc}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TrendFetchError(f"TrendRadar fetch failed: {exc}") from exc


def ensure_trend_tables(db_path: Optional[Path] = None, data_dir: Optional[Path] = None) -> Path:
    """Create additive v3 trend tables and formula_id columns on existing databases."""
    path = resolve_db_path(data_dir=data_dir, db_path=db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ensure_schema(path, _schema_path(), schema_version=SCHEMA_VERSION)
    with closing(connect_db(path)) as conn:
        conn.executescript(TREND_TABLES_SQL)
        for table in ("publish_metrics", "content_versions"):
            tables = {
                row["name"]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
            }
            if table not in tables:
                continue
            cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table});").fetchall()}
            if "formula_id" not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN formula_id TEXT NOT NULL DEFAULT '';")
        conn.commit()
    return path


def _row_formula(row: Any) -> Dict[str, Any]:
    data = json.loads(row["formula_json"])
    if not isinstance(data, dict):
        raise TrendValidationError("stored formula_json is not an object")
    return data


def load_current_snapshot(
    db_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    path = ensure_trend_tables(db_path=db_path, data_dir=data_dir)
    with closing(connect_db(path)) as conn:
        snap = conn.execute(
            """
            SELECT snapshot_id, schema_version, generated_at, source_page, source_url,
                   sample_json, findings_json, anti_patterns_json, limits_json,
                   payload_json, synced_at
            FROM trend_snapshots
            WHERE is_current = 1
            ORDER BY synced_at DESC
            LIMIT 1;
            """
        ).fetchone()
        if snap is None:
            return None
        rows = conn.execute(
            """
            SELECT formula_id, formula_json
            FROM trend_formulas
            WHERE snapshot_id = ?
            ORDER BY formula_id;
            """,
            (snap["snapshot_id"],),
        ).fetchall()
    payload = json.loads(snap["payload_json"])
    if not isinstance(payload, dict):
        return None
    payload["formulas"] = [_row_formula(row) for row in rows]
    payload["synced_at"] = float(snap["synced_at"])
    payload["source_url"] = str(snap["source_url"] or "")
    payload["snapshot_id"] = str(snap["snapshot_id"])
    return payload


def sync_formulas(
    payload: Dict[str, Any],
    db_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    source_url: str = "",
) -> Dict[str, Any]:
    """Replace the current TrendRadar snapshot. Idempotent for the same formula ids."""
    clean = validate_formulas_payload(payload)
    path = ensure_trend_tables(db_path=db_path, data_dir=data_dir)
    snapshot_id = f"trd_{uuid.uuid4().hex[:12]}"
    now = time.time()
    blob = json.dumps(clean, ensure_ascii=False, separators=(",", ":"))
    with closing(connect_db(path)) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute("DELETE FROM trend_formulas;")
            conn.execute("DELETE FROM trend_snapshots;")
            conn.execute(
                """
                INSERT INTO trend_snapshots (
                    snapshot_id, schema_version, generated_at, source_page, source_url,
                    sample_json, findings_json, anti_patterns_json, limits_json,
                    payload_json, synced_at, is_current
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1);
                """,
                (
                    snapshot_id,
                    1,
                    clean["generated_at"],
                    clean["source_page"],
                    str(source_url or ""),
                    json.dumps(clean["sample"], ensure_ascii=False),
                    json.dumps(clean["findings"], ensure_ascii=False),
                    json.dumps(clean["anti_patterns"], ensure_ascii=False),
                    json.dumps(clean["limits"], ensure_ascii=False),
                    blob,
                    now,
                ),
            )
            for formula in clean["formulas"]:
                dur = formula["duration_s"]
                conn.execute(
                    """
                    INSERT INTO trend_formulas (
                        formula_id, snapshot_id, name, type, markets_json, platforms_json,
                        aspect, duration_target, duration_min, duration_max, first_cut_s,
                        shots, motion_by_0_2s, hook_0_3s, structure_json, audio, narration,
                        on_screen_text, evidence_json, examples_json, ai_production, formula_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        formula["id"],
                        snapshot_id,
                        formula["name"],
                        formula["type"],
                        json.dumps(formula["markets"], ensure_ascii=False),
                        json.dumps(formula["platforms"], ensure_ascii=False),
                        formula["aspect"],
                        float(dur["target"]),
                        float(dur["min"]),
                        float(dur["max"]),
                        formula["first_cut_s"],
                        formula["shots"],
                        1 if formula["motion_by_0_2s"] else 0,
                        formula["hook_0_3s"],
                        json.dumps(formula["structure"], ensure_ascii=False),
                        formula["audio"],
                        1 if formula["narration"] else 0,
                        formula["on_screen_text"],
                        json.dumps(formula["evidence"], ensure_ascii=False),
                        json.dumps(formula["examples"], ensure_ascii=False),
                        formula["ai_production"],
                        json.dumps(formula, ensure_ascii=False),
                    ),
                )
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
    return {
        "status": "SYNCED",
        "snapshot_id": snapshot_id,
        "generated_at": clean["generated_at"],
        "source_url": str(source_url or ""),
        "formula_count": len(clean["formulas"]),
        "finding_count": len(clean["findings"]),
        "sample": clean["sample"],
        "offline": False,
    }


def sync_trend_radar(
    db_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    url: Optional[str] = None,
    input_path: Optional[Path] = None,
    fetcher: Optional[Callable[[str], bytes]] = None,
) -> Dict[str, Any]:
    """Fetch (or read) formulas.json, validate, and cache. Offline fallback uses last snapshot."""
    source_url = ""
    try:
        if input_path is not None:
            raw_path = Path(input_path)
            if not raw_path.is_file():
                raise TrendValidationError(f"TrendRadar input not found: {raw_path}")
            raw = raw_path.read_bytes()
            source_url = f"file:{raw_path.resolve()}"
            tried = [source_url]
        else:
            last_err: Optional[TrendFetchError] = None
            raw = b""
            fetched = False
            tried = list(trend_source_urls(url))
            for candidate in tried:
                try:
                    raw = fetch_formulas_json(candidate, fetcher=fetcher)
                    source_url = candidate
                    fetched = True
                    break
                except TrendFetchError as exc:
                    last_err = exc
            if not fetched:
                raise last_err or TrendFetchError("TrendRadar fetch failed")
        payload = parse_formulas_bytes(raw)
        result = sync_formulas(payload, db_path=db_path, data_dir=data_dir, source_url=source_url)
        result["formulas"] = [item["id"] for item in payload["formulas"]]
        result["tried_urls"] = tried
        return result
    except TrendValidationError:
        raise
    except TrendFetchError as exc:
        cached = load_current_snapshot(db_path=db_path, data_dir=data_dir)
        if cached is None:
            raise TrendFetchError(str(exc)) from exc
        return {
            "status": "OFFLINE_FALLBACK",
            "snapshot_id": cached.get("snapshot_id"),
            "generated_at": cached.get("generated_at"),
            "source_url": cached.get("source_url") or source_url,
            "formula_count": len(cached.get("formulas") or []),
            "finding_count": len(cached.get("findings") or []),
            "sample": cached.get("sample") or {},
            "offline": True,
            "error": str(exc),
            "formulas": [str(item.get("id") or "") for item in (cached.get("formulas") or [])],
            "tried_urls": list(trend_source_urls(url)) if input_path is None else [],
        }


def list_formulas(
    market: Optional[str] = None,
    formula_type: Optional[str] = None,
    aspect: Optional[str] = None,
    db_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    cached = load_current_snapshot(db_path=db_path, data_dir=data_dir)
    if cached is None:
        return []
    market_key = str(market or "").strip().upper()
    type_key = str(formula_type or "").strip()
    aspect_key = str(aspect or "").strip()
    out: List[Dict[str, Any]] = []
    for formula in cached.get("formulas") or []:
        if not isinstance(formula, dict):
            continue
        markets = formula.get("markets") or []
        if market_key and market_key not in markets and "GLOBAL" not in markets:
            continue
        if type_key and str(formula.get("type") or "") != type_key:
            continue
        if aspect_key and str(formula.get("aspect") or "") != aspect_key:
            continue
        item = dict(formula)
        item["hook_id"] = hook_id_for_formula(str(formula.get("id") or "F01"))
        item["audio_plan"] = map_audio_plan(formula)
        item["stage_c"] = stage_c_audio_vfx(formula)
        out.append(item)
    out.sort(key=lambda item: str(item.get("id") or ""))
    return out


def get_formula(
    formula_id: str,
    db_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    clean = str(formula_id or "").strip().upper()
    if not _FORMULA_ID_RE.fullmatch(clean):
        raise TrendValidationError(f"Unknown formula id {formula_id!r}")
    for formula in list_formulas(db_path=db_path, data_dir=data_dir):
        if str(formula.get("id") or "").upper() == clean:
            return formula
    raise TrendValidationError(f"Unknown formula id {formula_id!r} (sync TrendRadar first)")


def formula_outcome_boosts(
    db_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> Dict[str, int]:
    """follows+leads per formula_id from studio publish record. Empty on missing tables."""
    path = resolve_db_path(data_dir=data_dir, db_path=db_path)
    if not path.is_file():
        return {}
    try:
        ensure_trend_tables(db_path=path)
    except Exception:
        return {}
    boosts: Dict[str, int] = {}
    with closing(connect_db(path)) as conn:
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        }
        if "publish_metrics" not in tables:
            return {}
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(publish_metrics);").fetchall()}
        if "formula_id" not in cols:
            return {}
        rows = conn.execute(
            """
            SELECT formula_id, SUM(follows) AS follows, SUM(leads) AS leads
            FROM publish_metrics
            WHERE formula_id != ''
            GROUP BY formula_id;
            """
        ).fetchall()
    for row in rows:
        fid = str(row["formula_id"] or "").strip().upper()
        if not _FORMULA_ID_RE.fullmatch(fid):
            continue
        won = int(row["follows"] or 0) + int(row["leads"] or 0)
        if won > 0:
            boosts[fid] = won
    return boosts


def _evidence_n(formula: Dict[str, Any]) -> int:
    total = 0
    for item in formula.get("evidence") or []:
        if isinstance(item, dict):
            try:
                total += int(item.get("n") or 0)
            except (TypeError, ValueError):
                continue
    return total


def select_formula(
    market: Optional[str] = None,
    aspect: Optional[str] = None,
    objective: Optional[str] = None,
    formula_id: Optional[str] = None,
    db_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Pick the best-fitting cached formula, or a specific Fxx id."""
    if formula_id:
        return get_formula(formula_id, db_path=db_path, data_dir=data_dir)
    candidates = list_formulas(market=market, aspect=aspect, db_path=db_path, data_dir=data_dir)
    if not candidates:
        candidates = list_formulas(db_path=db_path, data_dir=data_dir)
    if not candidates:
        return None
    market_key = str(market or "").strip().upper()
    aspect_key = str(aspect or "").strip()
    obj = str(objective or "").strip().lower()
    type_bonus = {
        "follows": "current",
        "watch_complete": "current",
        "saves": "evergreen_upgrade",
        "replies": "out_of_box",
        "leads": "evergreen_upgrade",
        "clicks": "current",
    }
    wanted_type = type_bonus.get(obj, "current")
    type_rank = {"current": 3, "evergreen_upgrade": 2, "out_of_box": 1}
    outcomes = formula_outcome_boosts(db_path=db_path, data_dir=data_dir)

    def _score(formula: Dict[str, Any]) -> Tuple[int, int, str]:
        score = 0
        markets = formula.get("markets") or []
        if market_key and market_key in markets:
            score += 16
        elif "GLOBAL" in markets:
            score += 8
        if aspect_key and str(formula.get("aspect") or "") == aspect_key:
            score += 10
        ftype = str(formula.get("type") or "")
        if ftype == wanted_type:
            score += 6
        score += type_rank.get(ftype, 0)
        fid = str(formula.get("id") or "").upper()
        if outcomes.get(fid, 0) > 0:
            score += 32
        return (score, _evidence_n(formula), fid)

    ranked = sorted(candidates, key=_score, reverse=True)
    return ranked[0]


def formula_brief_overrides(formula: Dict[str, Any]) -> Dict[str, Any]:
    """Duration, S01, hook, and audio fields a brief compiler should apply."""
    dur = formula.get("duration_s") if isinstance(formula.get("duration_s"), dict) else {}
    target = float(dur.get("target") or 30.0)
    target = max(6.0, min(60.0, target))
    first_cut = formula.get("first_cut_s")
    if first_cut is None:
        s01 = round(min(3.5, max(1.0, target * 0.12)), 2)
    else:
        s01 = round(min(3.5, max(0.8, float(first_cut))), 2)
    shots = formula.get("shots")
    n_scenes = int(shots) if isinstance(shots, int) and shots >= 3 else max(3, round(target / 4.0))
    n_scenes = max(3, min(8, int(n_scenes)))
    plan = map_audio_plan(formula)
    stage_c = stage_c_audio_vfx(formula)
    return {
        "formula_id": str(formula.get("id") or ""),
        "hook_id": hook_id_for_formula(str(formula.get("id") or "F01")),
        "target_duration_sec": int(round(target)),
        "s01_duration_sec": s01,
        "n_scenes": n_scenes,
        "hook_0_3s": str(formula.get("hook_0_3s") or ""),
        "on_screen_text": str(formula.get("on_screen_text") or ""),
        "ai_production": str(formula.get("ai_production") or ""),
        "motion_by_0_2s": bool(formula.get("motion_by_0_2s")),
        "audio_mode": plan["audio_mode"],
        "engine_mode": plan["engine_mode"],
        "voiceover": plan["voiceover"],
        "structure": list(formula.get("structure") or []),
        "sfx_per_sec": stage_c["sfx_per_sec"],
        "beat_sync_pct": stage_c["beat_sync_pct"],
        "vfx_patterns": list(stage_c["vfx_patterns"]),
        "sound_design": stage_c["sound_design"],
        "opening_camera": stage_c["opening_camera"],
        "opening_directive": stage_c["opening_directive"],
    }
