"""Lazy cartridge loader for style presets, character presets, color grades, and 2D camera grammars."""
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import Muse7Config

DEFAULT_STYLE_PRESET = "cyber-forensics"
PRESET_ORDER: Tuple[str, ...] = (
    "cyber-forensics",
    "chalk-doodle",
    "paper-comic",
    "retro-console",
    "line-diagram",
    "clay-diorama",
    "micro-drama",
    "warm-documentary",
    "impasto-storybook",
    "editorial-map",
)
SAFE_PRESET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
SAFE_GRADE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _resolve_assets_dir(assets_dir: Optional[Path] = None) -> Path:
    if assets_dir is not None:
        return Path(assets_dir).resolve()
    return Muse7Config().assets_dir.resolve()


def _safe_child(base: Path, rel_path: str) -> Path:
    candidate = Path(rel_path)
    if candidate.is_absolute():
        raise ValueError(f"Expected relative path under {base}, got {rel_path!r}")
    resolved_base = base.resolve()
    resolved_target = (resolved_base / candidate).resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise ValueError(f"Path traversal rejected: {rel_path!r}")
    return resolved_target


def load_preset(
    preset_id: str,
    assets_dir: Optional[Path] = None,
    expected_kind: Optional[str] = None,
) -> Dict[str, Any]:
    """Lazily load and validate a single style or character preset JSON by ID."""
    clean_id = str(preset_id or "").strip()
    if not SAFE_PRESET_ID_RE.match(clean_id):
        raise ValueError(f"Invalid preset_id {preset_id!r}")
    presets_root = _resolve_assets_dir(assets_dir) / "presets"
    target = _safe_child(presets_root, f"{clean_id}.json")
    if not target.is_file():
        raise FileNotFoundError(f"Preset not found: {clean_id}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("kind") not in ("style", "character"):
        raise ValueError(f"Invalid preset structure in {target.name}")
    if expected_kind is not None and data.get("kind") != expected_kind:
        raise ValueError(
            f"Preset {clean_id!r} has kind={data.get('kind')!r}, expected {expected_kind!r}"
        )
    return data


def list_presets(
    kind: Optional[str] = None,
    assets_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """List valid style and/or character presets under `assets/presets/`."""
    if kind is not None and kind not in ("style", "character"):
        raise ValueError(f"Unknown preset kind {kind!r} (expected 'style' or 'character')")
    presets_root = _resolve_assets_dir(assets_dir) / "presets"
    if not presets_root.is_dir():
        return []

    order_index = {pid: idx for idx, pid in enumerate(PRESET_ORDER)}
    items: List[Dict[str, Any]] = []
    for path in sorted(presets_root.glob("*.json")):
        if not SAFE_PRESET_ID_RE.match(path.stem):
            continue
        safe_path = _safe_child(presets_root, path.name)
        data = json.loads(safe_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue
        item_kind = data.get("kind")
        if item_kind not in ("style", "character"):
            continue
        if kind is not None and item_kind != kind:
            continue
        items.append(data)

    def _sort_key(item: Dict[str, Any]) -> Tuple[int, int, str]:
        pid = str(item.get("id") or "")
        ikind = str(item.get("kind") or "")
        kind_rank = 0 if ikind == "style" else 1
        style_rank = order_index.get(pid, len(PRESET_ORDER))
        return (kind_rank, style_rank, pid)

    items.sort(key=_sort_key)
    return items


def load_color_grade(grade_id: str, assets_dir: Optional[Path] = None) -> Dict[str, float]:
    """Load FFmpeg eq color-grade parameters for a given color_grade_id."""
    clean_id = str(grade_id or "").strip()
    if not SAFE_GRADE_ID_RE.match(clean_id):
        raise ValueError(f"Invalid color_grade_id {grade_id!r}")
    presets_root = _resolve_assets_dir(assets_dir) / "presets"
    grades_path = _safe_child(presets_root, "color_grades.json")
    if not grades_path.is_file():
        raise FileNotFoundError(f"Color grades file not found: {grades_path}")
    grades = json.loads(grades_path.read_text(encoding="utf-8"))
    if not isinstance(grades, dict) or clean_id not in grades:
        raise KeyError(f"Unknown color_grade_id: {clean_id}")
    entry = grades[clean_id]
    return {
        "contrast": float(entry.get("contrast", 1.0)),
        "saturation": float(entry.get("saturation", 1.0)),
        "brightness": float(entry.get("brightness", 0.0)),
        "gamma": float(entry.get("gamma", 1.0)),
    }


def load_camera_grammar(assets_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Load the 8 bounded 2D camera motion presets from `assets/camera_grammars/camera_4axis.json`."""
    grammars_root = _resolve_assets_dir(assets_dir) / "camera_grammars"
    target = _safe_child(grammars_root, "camera_4axis.json")
    if not target.is_file():
        raise FileNotFoundError(f"Camera grammar file not found: {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid camera_4axis.json structure")
    return data
