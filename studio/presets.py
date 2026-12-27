"""Lazy cartridge loader, user character overlays, and open-reference creative catalogs."""
import json
import logging
import random
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import Muse7Config, load_config
from core.taint_guard import TaintGuard
from studio.episodes import atomic_write_json

_LOGGER = logging.getLogger(__name__)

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
SAFE_CHARACTER_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
VALID_CUSTOM_CATALOG_KINDS: Tuple[str, ...] = ("wardrobe", "location", "weather", "twist")

LIKENESS_RE = re.compile(
    r"\b(?:"
    r"deepfake of|celebrity face of|exact face of|real face of|photorealistic celebrity|"
    r"mirip wajah artis|wajah asli presiden|wajah asli artis|"
    r"suara asli presiden|suara asli artis|clone voice of"
    r")\b",
    re.IGNORECASE,
)

TRADEMARK_IP_RE = re.compile(
    r"\b(?:"
    r"pixar|disney|dreamworks|ghibli|marvel|dc comics|"
    r"superman|batman|bat-man|spiderman|spider-man|ironman|iron man|hulk"
    r")\b",
    re.IGNORECASE,
)


def _resolve_assets_dir(assets_dir: Optional[Path] = None) -> Path:
    if assets_dir is not None:
        return Path(assets_dir).resolve()
    return Muse7Config().assets_dir.resolve()


def _resolve_data_dir(data_dir: Optional[Path] = None) -> Path:
    if data_dir is not None:
        return Path(data_dir).resolve()
    return load_config().data_dir.resolve()


def _safe_child(base: Path, rel_path: str) -> Path:
    candidate = Path(rel_path)
    if candidate.is_absolute():
        raise ValueError(f"Expected relative path under {base}, got {rel_path!r}")
    resolved_base = base.resolve()
    resolved_target = (resolved_base / candidate).resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise ValueError(f"Path traversal rejected: {rel_path!r}")
    return resolved_target


def _validate_creative_text(text: str, field_name: str) -> str:
    """Validate freeform or custom catalog text against TaintGuard, likeness, and trademark rules."""
    cleaned_ws = " ".join(str(text or "").split()).strip()
    if not cleaned_ws:
        return ""
    guard = TaintGuard()
    _, hits = guard.scrub_untrusted_text(cleaned_ws)
    if hits:
        raise ValueError(
            f"Unsafe {field_name} text blocked by TaintGuard: {', '.join(hits)}"
        )
    if LIKENESS_RE.search(cleaned_ws):
        raise ValueError(
            f"Blocked real-person likeness trigger in {field_name}: {cleaned_ws!r}"
        )
    if TRADEMARK_IP_RE.search(cleaned_ws):
        raise ValueError(
            f"Blocked trademarked studio/IP token in {field_name}: {cleaned_ws!r}"
        )
    return cleaned_ws


def _normalize_character_overlay(data: Dict[str, Any], slug: str, collides_builtin: bool) -> Dict[str, Any]:
    out = dict(data)
    out["id"] = str(out.get("id") or slug)
    out["kind"] = "character"
    out.setdefault("source", "user_overlay")
    if collides_builtin:
        out["collision_warning"] = (
            f"User character overlay {slug!r} shadows built-in preset {slug!r}."
        )
    return out


def load_preset(
    preset_id: str,
    assets_dir: Optional[Path] = None,
    expected_kind: Optional[str] = None,
    data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Lazily load a style or character preset, prioritizing user overlays for characters."""
    clean_id = str(preset_id or "").strip()
    id_regex = SAFE_PRESET_ID_RE if expected_kind == "style" else SAFE_CHARACTER_SLUG_RE
    if not id_regex.match(clean_id):
        raise ValueError(f"Invalid preset_id {preset_id!r}")

    presets_root = _resolve_assets_dir(assets_dir) / "presets"
    builtin_target = _safe_child(presets_root, f"{clean_id}.json")

    if expected_kind in (None, "character"):
        chars_root = _resolve_data_dir(data_dir) / "characters"
        overlay_dir = _safe_child(chars_root, clean_id)
        overlay_target = _safe_child(overlay_dir, "profile.json")
        if overlay_target.is_file():
            raw = json.loads(overlay_target.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("kind", "character") != "character":
                raise ValueError(f"Invalid character overlay structure in {overlay_target}")
            return _normalize_character_overlay(raw, clean_id, builtin_target.is_file())

    if not SAFE_PRESET_ID_RE.match(clean_id) or not builtin_target.is_file():
        raise FileNotFoundError(f"Preset not found: {clean_id}")
    data = json.loads(builtin_target.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("kind") not in ("style", "character"):
        raise ValueError(f"Invalid preset structure in {builtin_target.name}")
    if expected_kind is not None and data.get("kind") != expected_kind:
        raise ValueError(
            f"Preset {clean_id!r} has kind={data.get('kind')!r}, expected {expected_kind!r}"
        )
    return data


def list_presets(
    kind: Optional[str] = None,
    assets_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """List valid style and/or character presets, merging user overlays with precedence."""
    if kind is not None and kind not in ("style", "character"):
        raise ValueError(f"Unknown preset kind {kind!r} (expected 'style' or 'character')")
    presets_root = _resolve_assets_dir(assets_dir) / "presets"

    order_index = {pid: idx for idx, pid in enumerate(PRESET_ORDER)}
    by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    builtin_char_ids: set = set()

    if presets_root.is_dir():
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
            pid = str(data.get("id") or path.stem)
            if item_kind == "character":
                builtin_char_ids.add(pid)
            if kind is not None and item_kind != kind:
                continue
            by_key[(item_kind, pid)] = data

    if kind in (None, "character"):
        chars_root = _resolve_data_dir(data_dir) / "characters"
        if chars_root.is_dir():
            for entry in sorted(chars_root.iterdir()):
                if not entry.is_dir() or not SAFE_CHARACTER_SLUG_RE.match(entry.name):
                    continue
                prof_path = _safe_child(entry, "profile.json")
                if not prof_path.is_file():
                    continue
                try:
                    raw = json.loads(prof_path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    _LOGGER.debug("Skipping unreadable character profile %s: %s", prof_path, exc)
                    continue
                if not isinstance(raw, dict) or raw.get("kind", "character") != "character":
                    continue
                slug = entry.name
                collides = slug in builtin_char_ids or (
                    presets_root.is_dir() and (presets_root / f"{slug}.json").is_file()
                )
                overlay = _normalize_character_overlay(raw, slug, collides)
                by_key[("character", str(overlay["id"]))] = overlay

    items = list(by_key.values())

    def _sort_key(item: Dict[str, Any]) -> Tuple[int, int, str]:
        pid = str(item.get("id") or "")
        ikind = str(item.get("kind") or "")
        kind_rank = 0 if ikind == "style" else 1
        style_rank = order_index.get(pid, len(PRESET_ORDER))
        return (kind_rank, style_rank, pid)

    items.sort(key=_sort_key)
    return items


def get_active_character_id(data_dir: Optional[Path] = None) -> Optional[str]:
    """Read `active_character` slug from `<data_dir>/onboarding.json` if present."""
    state_path = _resolve_data_dir(data_dir) / "onboarding.json"
    if not state_path.is_file():
        return None
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _LOGGER.debug("Unable to read %s: %s", state_path, exc)
        return None
    if not isinstance(data, dict):
        return None
    active = data.get("active_character")
    if isinstance(active, str):
        clean = active.strip()
        if clean and SAFE_CHARACTER_SLUG_RE.match(clean):
            return clean
    return None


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
    """Load the 14 bounded camera motion presets (8 default editorial cycle + 6 specialized video-gen moves) from `assets/camera_grammars/camera_4axis.json`."""
    grammars_root = _resolve_assets_dir(assets_dir) / "camera_grammars"
    target = _safe_child(grammars_root, "camera_4axis.json")
    if not target.is_file():
        raise FileNotFoundError(f"Camera grammar file not found: {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid camera_4axis.json structure")
    return data


def load_custom_catalog(data_dir: Optional[Path] = None) -> Dict[str, List[Dict[str, Any]]]:
    """Lazily load user-saved custom outfits, locations, weather, and twists from custom_catalog.json."""
    empty: Dict[str, List[Dict[str, Any]]] = {k: [] for k in VALID_CUSTOM_CATALOG_KINDS}
    path = _resolve_data_dir(data_dir) / "custom_catalog.json"
    if not path.is_file():
        return empty
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _LOGGER.debug("Failed to parse %s: %s", path, exc)
        return empty
    if not isinstance(raw, dict):
        return empty
    out: Dict[str, List[Dict[str, Any]]] = {}
    for kind in VALID_CUSTOM_CATALOG_KINDS:
        rows = raw.get(kind)
        if isinstance(rows, list):
            out[kind] = [dict(r) for r in rows if isinstance(r, dict) and r.get("id")]
        else:
            out[kind] = []
    return out


def save_custom_catalog_item(
    kind: str,
    item_id: str,
    label: str,
    prompt_tokens: str,
    negative_tokens: str = "",
    extra: Optional[Dict[str, Any]] = None,
    data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Validate and atomically persist a user-defined creative item to `<data_dir>/custom_catalog.json`."""
    clean_kind = str(kind or "").strip().lower()
    if clean_kind not in VALID_CUSTOM_CATALOG_KINDS:
        raise ValueError(
            f"Invalid custom catalog kind {kind!r}; expected one of {VALID_CUSTOM_CATALOG_KINDS}"
        )
    clean_id = str(item_id or "").strip()
    if not SAFE_CHARACTER_SLUG_RE.match(clean_id):
        raise ValueError(f"Invalid custom item_id {item_id!r}")

    clean_label = _validate_creative_text(label, f"{clean_kind}.label")
    clean_prompt = _validate_creative_text(prompt_tokens, f"{clean_kind}.prompt_tokens")
    clean_neg = _validate_creative_text(negative_tokens, f"{clean_kind}.negative_tokens")
    if not clean_label or not clean_prompt:
        raise ValueError("Custom catalog item requires non-empty label and prompt_tokens")

    item: Dict[str, Any] = {
        "id": clean_id,
        "label": clean_label,
        "prompt_tokens": clean_prompt,
        "negative_tokens": clean_neg,
        "source": "user_custom",
    }
    if isinstance(extra, dict):
        for k, v in extra.items():
            if k in ("id", "source"):
                continue
            if isinstance(v, str):
                item[k] = _validate_creative_text(v, f"{clean_kind}.{k}")
            else:
                item[k] = v

    if clean_kind == "weather":
        item.setdefault("lighting_tokens", clean_prompt)
        item.setdefault("atmosphere_tokens", "")

    resolved_data = _resolve_data_dir(data_dir)
    catalog = load_custom_catalog(data_dir=resolved_data)
    updated_rows = [r for r in catalog[clean_kind] if str(r.get("id")) != clean_id]
    updated_rows.append(item)
    catalog[clean_kind] = updated_rows

    atomic_write_json(resolved_data / "custom_catalog.json", catalog)
    return item


def _merge_catalog_items(custom_items: List[Dict[str, Any]], builtin_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set = set()
    merged: List[Dict[str, Any]] = []
    for src_tag, items in (("user_custom", custom_items), ("builtin", builtin_items)):
        for row in items:
            if not isinstance(row, dict):
                continue
            iid = str(row.get("id") or "").strip()
            if not iid or iid in seen:
                continue
            seen.add(iid)
            entry = dict(row)
            entry.setdefault("source", src_tag)
            merged.append(entry)
    return merged


def load_wardrobe_catalog(
    region: Optional[str] = None,
    tag: Optional[str] = None,
    data_dir: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Lazily load and merge custom + built-in wardrobe items with optional region/tag filtering."""
    custom = load_custom_catalog(data_dir=data_dir).get("wardrobe", [])
    builtin_path = _safe_child(_resolve_assets_dir(assets_dir), "wardrobe_catalog.json")
    builtin_items: List[Dict[str, Any]] = []
    if builtin_path.is_file():
        raw = json.loads(builtin_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("items"), list):
            builtin_items = raw["items"]

    merged = _merge_catalog_items(custom, builtin_items)
    reg_filter = str(region).strip().lower() if region else None
    tag_filter = str(tag).strip().lower() if tag else None

    filtered: List[Dict[str, Any]] = []
    for item in merged:
        if reg_filter and str(item.get("region") or "").strip().lower() != reg_filter:
            continue
        if tag_filter:
            tags = [str(t).strip().lower() for t in (item.get("tags") or [])]
            if tag_filter not in tags:
                continue
        filtered.append(item)
    return filtered


def load_locations_catalog(
    category: Optional[str] = None,
    data_dir: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Lazily load and merge custom + built-in locations with optional category filtering."""
    custom = load_custom_catalog(data_dir=data_dir).get("location", [])
    builtin_path = _safe_child(_resolve_assets_dir(assets_dir), "locations_catalog.json")
    builtin_items: List[Dict[str, Any]] = []
    if builtin_path.is_file():
        raw = json.loads(builtin_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("locations"), list):
            builtin_items = raw["locations"]

    merged = _merge_catalog_items(custom, builtin_items)
    cat_filter = str(category).strip().lower() if category else None
    if not cat_filter:
        return merged
    return [
        item for item in merged
        if str(item.get("category") or "").strip().lower() == cat_filter
    ]


def load_weather_catalog(
    data_dir: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Lazily load and merge custom + built-in orthogonal weather & atmosphere cues."""
    custom = load_custom_catalog(data_dir=data_dir).get("weather", [])
    builtin_path = _safe_child(_resolve_assets_dir(assets_dir), "locations_catalog.json")
    builtin_items: List[Dict[str, Any]] = []
    if builtin_path.is_file():
        raw = json.loads(builtin_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("weather_atmosphere"), list):
            builtin_items = raw["weather_atmosphere"]
    return _merge_catalog_items(custom, builtin_items)


def _weather_prompt_tokens(entry: Dict[str, Any]) -> str:
    parts = [
        str(entry.get("lighting_tokens") or "").strip(),
        str(entry.get("atmosphere_tokens") or "").strip(),
        str(entry.get("prompt_tokens") or "").strip(),
    ]
    seen: List[str] = []
    for p in parts:
        if p and p not in seen:
            seen.append(p)
    return ", ".join(seen)


def _join_unique_tokens(parts: List[str]) -> str:
    tokens: List[str] = []
    seen: set = set()
    for part in parts:
        for seg in str(part or "").split(","):
            clean = " ".join(seg.split()).strip()
            if clean and clean.lower() not in seen:
                seen.add(clean.lower())
                tokens.append(clean)
    return ", ".join(tokens)


def suggest_creative_remix(
    seed: Optional[int] = None,
    wild: bool = False,
    data_dir: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Generate a cross-regional wardrobe + location + weather creative remix."""
    eff_seed = int(seed) if seed is not None else random.SystemRandom().randint(1, 2_147_483_647)
    rng = random.Random(eff_seed)

    wardrobes = load_wardrobe_catalog(data_dir=data_dir, assets_dir=assets_dir)
    locations = load_locations_catalog(data_dir=data_dir, assets_dir=assets_dir)
    weathers = load_weather_catalog(data_dir=data_dir, assets_dir=assets_dir)

    if not wardrobes or not locations or not weathers:
        raise ValueError("Cannot generate creative remix: catalogs are empty")

    regions = sorted({str(w.get("region") or "custom") for w in wardrobes})
    chosen_region = rng.choice(regions)
    region_wardrobes = [w for w in wardrobes if str(w.get("region") or "custom") == chosen_region]
    chosen_wardrobe = rng.choice(region_wardrobes or wardrobes)

    if wild:
        wild_locs = [
            loc for loc in locations
            if str(loc.get("category") or "") in ("surreal_impossible", "hidden_gem_nature")
        ]
        chosen_location = rng.choice(wild_locs or locations)
        wild_weather_ids = {"aurora_surreal", "misty_dawn", "gentle_rain", "light_snow", "warm_night"}
        wild_weathers = [w for w in weathers if str(w.get("id") or "") in wild_weather_ids]
        chosen_weather = rng.choice(wild_weathers or weathers)
    else:
        chosen_location = rng.choice(locations)
        chosen_weather = rng.choice(weathers)

    prompt_parts = [
        f"wearing {chosen_wardrobe.get('prompt_tokens', '')}" if chosen_wardrobe.get("prompt_tokens") else "",
        f"set in {chosen_location.get('prompt_tokens', '')}" if chosen_location.get("prompt_tokens") else "",
        _weather_prompt_tokens(chosen_weather),
    ]
    if wild:
        prompt_parts.append("unexpected atmospheric depth, luminous dreamlike contrast")

    composed_prompt = _join_unique_tokens([p for p in prompt_parts if p])
    neg_prompt = _join_unique_tokens(
        [
            str(chosen_wardrobe.get("negative_tokens") or ""),
            str(chosen_location.get("negative_tokens") or ""),
            str(chosen_weather.get("negative_tokens") or ""),
        ]
    )

    return {
        "seed": eff_seed,
        "wild": bool(wild),
        "wardrobe": chosen_wardrobe,
        "location": chosen_location,
        "weather": chosen_weather,
        "composed_prompt_fragment": composed_prompt,
        "negative_fragment": neg_prompt,
    }


def _resolve_axis_value(
    raw_value: Optional[str],
    catalog_items: List[Dict[str, Any]],
    kind: str,
) -> Tuple[Optional[Dict[str, Any]], str, str, Optional[str], bool]:
    if raw_value is None:
        return None, "", "", None, False
    clean = str(raw_value).strip()
    if not clean:
        return None, "", "", None, False

    by_id = {str(item.get("id")): item for item in catalog_items if item.get("id")}
    if clean in by_id:
        entry = by_id[clean]
        p_tok = _weather_prompt_tokens(entry) if kind == "weather" else str(entry.get("prompt_tokens") or "")
        p_tok = _validate_creative_text(p_tok, f"{kind}.prompt_tokens")
        n_tok = _validate_creative_text(str(entry.get("negative_tokens") or ""), f"{kind}.negative_tokens")
        grade = str(entry.get("color_grade_hint") or "").strip() or None
        return entry, p_tok, n_tok, grade, False

    safe_freeform = _validate_creative_text(clean, kind)
    freeform_entry: Dict[str, Any] = {
        "id": None,
        "label": safe_freeform,
        "prompt_tokens": safe_freeform,
        "source": "freeform",
    }
    return freeform_entry, safe_freeform, "", None, True


def _truncate_prompt_fragment(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text[:max(0, max_chars)]
    clipped = text[:max_chars]
    last_comma = clipped.rfind(",")
    last_space = clipped.rfind(" ")
    cut = max(last_comma, last_space)
    if cut >= max(16, int(max_chars * 0.6)):
        return clipped[:cut].rstrip(" ,")
    return clipped.rstrip(" ,")


def compose_scene_context(
    character: Optional[str] = None,
    wardrobe: Optional[str] = None,
    location: Optional[str] = None,
    weather: Optional[str] = None,
    twist: Optional[str] = None,
    surprise: bool = False,
    wild: bool = False,
    seed: Optional[int] = None,
    data_dir: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
    max_tokens_chars: int = 480,
) -> Dict[str, Any]:
    """Compose wardrobe, location, weather, and twist context with zero enum lock-in."""
    char_data: Optional[Dict[str, Any]] = None
    if character:
        char_data = load_preset(
            str(character),
            assets_dir=assets_dir,
            expected_kind="character",
            data_dir=data_dir,
        )

    eff_wardrobe = wardrobe
    eff_location = location
    eff_weather = weather
    eff_twist = twist

    if char_data and not (surprise or wild):
        defaults = char_data.get("defaults")
        if isinstance(defaults, dict):
            if eff_wardrobe is None:
                eff_wardrobe = defaults.get("wardrobe")
            if eff_location is None:
                eff_location = defaults.get("location")
            if eff_weather is None:
                eff_weather = defaults.get("weather")
            if eff_twist is None:
                eff_twist = defaults.get("surreal_twist") or defaults.get("twist")

    if surprise or wild:
        remix = suggest_creative_remix(seed=seed, wild=wild, data_dir=data_dir, assets_dir=assets_dir)
        if eff_wardrobe is None:
            eff_wardrobe = str(remix["wardrobe"]["id"])
        if eff_location is None:
            eff_location = str(remix["location"]["id"])
        if eff_weather is None:
            eff_weather = str(remix["weather"]["id"])

    custom_cat = load_custom_catalog(data_dir=data_dir)
    wardrobe_items = load_wardrobe_catalog(data_dir=data_dir, assets_dir=assets_dir)
    location_items = load_locations_catalog(data_dir=data_dir, assets_dir=assets_dir)
    weather_items = load_weather_catalog(data_dir=data_dir, assets_dir=assets_dir)
    twist_items = custom_cat.get("twist", [])

    w_res, w_tok, w_neg, _, w_free = _resolve_axis_value(eff_wardrobe, wardrobe_items, "wardrobe")
    l_res, l_tok, l_neg, _, l_free = _resolve_axis_value(eff_location, location_items, "location")
    wt_res, wt_tok, wt_neg, grade_hint, wt_free = _resolve_axis_value(eff_weather, weather_items, "weather")
    tw_res, tw_tok, tw_neg, _, tw_free = _resolve_axis_value(eff_twist, twist_items, "twist")

    fragments: List[str] = []
    if w_tok:
        fragments.append(f"wearing {w_tok}")
    if l_tok:
        fragments.append(f"set in {l_tok}")
    if wt_tok:
        fragments.append(wt_tok)
    if tw_tok:
        fragments.append(tw_tok)

    raw_fragment = _join_unique_tokens(fragments)
    prompt_fragment = _truncate_prompt_fragment(raw_fragment, int(max_tokens_chars))
    negative_fragment = _join_unique_tokens([w_neg, l_neg, wt_neg, tw_neg])

    return {
        "prompt_fragment": prompt_fragment,
        "negative_fragment": negative_fragment,
        "resolved": {
            "character": char_data.get("id") if char_data else None,
            "wardrobe": w_res,
            "location": l_res,
            "weather": wt_res,
            "twist": tw_res,
        },
        "color_grade_hint": grade_hint,
        "used_freeform": bool(w_free or l_free or wt_free or tw_free),
        "safety_checked": True,
    }


def load_cinematography_playbook(assets_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Lazily load `assets/cinematography_playbook.json` without caching."""
    target = _safe_child(_resolve_assets_dir(assets_dir), "cinematography_playbook.json")
    if not target.is_file():
        raise FileNotFoundError(f"Cinematography playbook not found: {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid cinematography_playbook.json structure")
    return data


def resolve_playbook_fragment(
    *,
    lighting: Optional[str] = None,
    style_skin: Optional[str] = None,
    controlled_axis: Optional[str] = None,
    assets_dir: Optional[Path] = None,
) -> str:
    """Validate optional playbook selections and compile a concise prompt fragment."""
    norm_lighting = str(lighting).strip().lower() if lighting is not None else ""
    norm_skin = str(style_skin).strip().lower() if style_skin is not None else ""
    norm_axis = str(controlled_axis).strip().lower() if controlled_axis is not None else ""
    if not (norm_lighting or norm_skin or norm_axis):
        return ""

    playbook = load_cinematography_playbook(assets_dir=assets_dir)
    parts: List[str] = []

    if norm_lighting:
        setups = (
            playbook.get("lighting_roles", {}).get("setups", {})
            if isinstance(playbook.get("lighting_roles"), dict)
            else {}
        )
        if not isinstance(setups, dict) or norm_lighting not in setups:
            allowed = ", ".join(sorted(setups.keys())) if isinstance(setups, dict) else ""
            raise ValueError(
                f"Unknown lighting setup {lighting!r}; allowed keys: {allowed}"
            )
        desc = str(setups[norm_lighting]).strip().rstrip(".")
        parts.append(f"lighting setup ({norm_lighting}): {desc}")

    if norm_skin:
        skins = playbook.get("style_skins") or []
        skin_list = [str(s).strip().lower() for s in skins] if isinstance(skins, list) else []
        if norm_skin not in skin_list:
            allowed = ", ".join(skin_list)
            raise ValueError(
                f"Unknown style_skin {style_skin!r}; allowed keys: {allowed}"
            )
        parts.append(f"style skin: {norm_skin.replace('_', ' ')}")

    if norm_axis:
        axes = (
            playbook.get("controlled_comparison", {}).get("allowed_axes", [])
            if isinstance(playbook.get("controlled_comparison"), dict)
            else []
        )
        axis_list = [str(a).strip().lower() for a in axes] if isinstance(axes, list) else []
        if norm_axis not in axis_list:
            allowed = ", ".join(axis_list)
            raise ValueError(
                f"Unknown controlled_axis {controlled_axis!r}; allowed keys: {allowed}"
            )
        parts.append(
            f"controlled comparison: lock character/location/prompt/camera, vary only {norm_axis}"
        )

    return ", ".join(parts)


def lookup_camera_function(
    camera_motion_id: str,
    assets_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Return dramatic function metadata for a `camera_4axis.json` motion ID, if mapped."""
    clean_id = str(camera_motion_id or "").strip()
    if not clean_id:
        return None
    playbook = load_cinematography_playbook(assets_dir=assets_dir)
    cam_funcs = playbook.get("camera_functions")
    if not isinstance(cam_funcs, dict):
        return None
    for name, entry in cam_funcs.items():
        if not isinstance(entry, dict):
            continue
        mapped = entry.get("muse7_camera_4axis_map")
        if isinstance(mapped, list) and clean_id in mapped:
            return {
                "id": str(name),
                "dramatic_function": str(entry.get("dramatic_function") or ""),
                "frame_seq_tip": str(entry.get("frame_seq_tip") or ""),
            }
    return None
