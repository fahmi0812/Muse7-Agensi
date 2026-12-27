"""Bilingual 21-hook cartridge loader and deterministic topic-scored selector."""
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.config import Muse7Config

HOOK_CATEGORIES: Tuple[str, ...] = (
    "curiosity_gap",
    "contrarian",
    "visual_shock",
    "stakes_risk",
    "discovery_forensic",
)
VALID_FUNNELS: Tuple[str, ...] = (
    "TOF_attraction",
    "MOF_community",
    "BOF_authority",
)
_TIER_RANK: Dict[str, int] = {"S": 3, "A": 2, "B": 1}
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


def _resolve_hooks_dir(assets_dir: Optional[Path] = None) -> Path:
    root = Path(assets_dir).resolve() if assets_dir is not None else Muse7Config().assets_dir.resolve()
    return (root / "hooks").resolve()


def _load_hook_array(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Invalid {path.name}: expected JSON array")
    return [dict(item) for item in data if isinstance(item, dict)]


def load_hook_templates_100k(assets_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Load curated de-slopped hook templates (T01..T30) from hooks_templates_100k.json."""
    path = _resolve_hooks_dir(assets_dir) / "hooks_templates_100k.json"
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("templates"), list):
        raise ValueError(f"Invalid {path.name}: expected JSON object with 'templates' list")
    out: List[Dict[str, Any]] = []
    seen = set()
    for entry in data["templates"]:
        if not isinstance(entry, dict):
            continue
        hid = str(entry.get("id", "")).strip().upper()
        if not hid or hid in seen:
            continue
        seen.add(hid)
        item = dict(entry)
        item["id"] = hid
        out.append(item)
    return out


def load_hooks(assets_dir: Optional[Path] = None, include_100k: bool = False) -> List[Dict[str, Any]]:
    """Load H01..H21 plus additive TrendRadar hooks (H22+) without replacing existing IDs."""
    hooks_dir = _resolve_hooks_dir(assets_dir)
    core_path = hooks_dir / "hooks_21.json"
    if not core_path.is_file():
        raise FileNotFoundError(f"Hooks cartridge not found: {core_path}")
    merged: List[Dict[str, Any]] = []
    seen = set()
    for path in (core_path, hooks_dir / "hooks_trend.json"):
        for entry in _load_hook_array(path):
            hid = str(entry.get("id", "")).upper()
            if not hid or hid in seen:
                continue
            seen.add(hid)
            out = dict(entry)
            out["id"] = hid
            merged.append(out)
    if include_100k:
        for entry in load_hook_templates_100k(assets_dir=assets_dir):
            hid = str(entry.get("id", "")).upper()
            if not hid or hid in seen:
                continue
            seen.add(hid)
            merged.append(entry)
    return merged


def get_hook_formula(hook_id: str, assets_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Return a single hook formula by ID (e.g. 'H01' or 'T22')."""
    clean_id = str(hook_id or "").strip().upper()
    if not clean_id:
        raise ValueError("Hook formula ID must not be empty")
    for entry in load_hooks(assets_dir=assets_dir):
        if str(entry.get("id", "")).upper() == clean_id:
            return entry
    if clean_id.startswith("T"):
        for entry in load_hook_templates_100k(assets_dir=assets_dir):
            if str(entry.get("id", "")).upper() == clean_id:
                return entry
    raise ValueError(f"Unknown hook formula ID {hook_id!r} (expected H01..H33 or T01..T30)")


def _keyword_overlap(topic_tokens: set, topic_lower: str, hook: Dict[str, Any]) -> int:
    keywords = hook.get("keywords") or []
    score = 0
    for raw_kw in keywords:
        kw = str(raw_kw or "").strip().lower()
        if not kw:
            continue
        if " " in kw:
            if kw in topic_lower:
                score += 1
        elif kw in topic_tokens:
            score += 1
    return score


def select_hooks(
    topic: str,
    category: Optional[str] = None,
    funnel: Optional[str] = None,
    lang: str = "id",
    exclude_ids: Optional[Sequence[str]] = None,
    limit: int = 3,
    assets_dir: Optional[Path] = None,
    conversion_scores: Optional[Dict[str, float]] = None,
    include_100k: bool = False,
) -> List[Dict[str, Any]]:
    """Rank hooks by overlap, conversion rate, retention tier, then hook id."""
    if category is not None and category not in HOOK_CATEGORIES:
        raise ValueError(f"Unknown hook category {category!r} (expected one of {HOOK_CATEGORIES})")
    if funnel is not None and funnel not in VALID_FUNNELS:
        raise ValueError(f"Unknown hook funnel {funnel!r} (expected one of {VALID_FUNNELS})")
    if lang not in ("id", "en"):
        raise ValueError(f"Unsupported lang {lang!r} (expected 'id' or 'en')")

    excluded = {str(item).strip().upper() for item in (exclude_ids or []) if str(item).strip()}
    topic_lower = str(topic or "").strip().lower()
    topic_tokens = set(_TOKEN_RE.findall(topic_lower))

    scored: List[Tuple[int, int, str, Dict[str, Any]]] = []
    for entry in load_hooks(assets_dir=assets_dir, include_100k=include_100k):
        hid = str(entry.get("id", "")).upper()
        if not hid or hid in excluded:
            continue
        if category is not None and entry.get("category") != category:
            continue
        if funnel is not None and entry.get("best_funnel") != funnel:
            continue
        overlap = _keyword_overlap(topic_tokens, topic_lower, entry)
        tier_rank = _TIER_RANK.get(str(entry.get("retention_tier", "B")), 1)
        conv = 0.0
        if conversion_scores:
            conv = float(conversion_scores.get(hid, 0.0) or 0.0)
        out = dict(entry)
        out["keyword_overlap"] = overlap
        out["conversion_rate"] = conv
        out["selected_template"] = out.get("template_id" if lang == "id" else "template_en", "")
        scored.append((overlap, conv, tier_rank, hid, out))

    scored.sort(key=lambda tup: (-tup[0], -tup[1], -tup[2], tup[3]))
    cap = max(1, int(limit))
    return [tup[4] for tup in scored[:cap]]
