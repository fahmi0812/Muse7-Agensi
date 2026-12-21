"""Character turnaround / multi-angle view generator (/ugc adjustview) anchored to S00."""
import json
import logging
import math
import os
import shlex
import stat
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_LOGGER = logging.getLogger(__name__)

from core.config import Muse7Config
from studio.onboarding import _detect_image_format, _list_user_characters, _read_onboarding_state
from studio.presets import SAFE_CHARACTER_SLUG_RE, _safe_child
from studio.prompt_compiler import (
    _resolve_locked_anchor,
    _summarize_anatomy_for_s00,
    sanitize_visual_prompt,
)

VALID_ADJUSTVIEW_PACKS: Tuple[str, ...] = ("starter", "all108")
VALID_ADJUSTVIEW_ASPECTS: Tuple[str, ...] = ("9:16", "16:9", "1:1")
ADJUSTVIEW_WAVE_SIZE = 4
ADJUSTVIEW_CATEGORIES: Tuple[str, ...] = (
    "face_framing",
    "gestures_motion",
    "camera_height_space",
    "background_framing",
    "light_shadow_scale",
    "signature_pose",
)

_EXPECTED_TOTAL_CARDS = 108
_EXPECTED_STARTER_COUNT = 12
_MAX_PROFILE_BYTES = 256 * 1024
_MAX_VIEW_IMAGE_BYTES = 20 * 1024 * 1024
_EXPECTED_CATEGORY_COUNTS: Dict[str, int] = {
    "face_framing": 20,
    "gestures_motion": 22,
    "camera_height_space": 20,
    "background_framing": 21,
    "light_shadow_scale": 24,
    "signature_pose": 1,
}
_REQUIRED_CARD_KEYS: Tuple[str, ...] = (
    "id",
    "number",
    "category",
    "label_id",
    "label_en",
    "pack_starter",
    "prompt_cue",
    "framing",
    "safety_notes",
)
_STYLE_MODIFIERS: Dict[str, str] = {
    "anime": "clean cel-shaded anime illustration style, crisp consistent lineart, flat harmonious shading",
    "photorealistic_fictional": "natural photorealistic editorial photography, balanced matte skin finish, crisp lens clarity",
    "self_photo": "authentic natural portrait photography preserving exact creator facial identity and proportions",
}


def _default_assets_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "assets"


def load_adjustview_catalog(assets_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Load and strictly validate assets/adjustview_catalog.json (108 unique cards, 6 categories, 12 starter)."""
    eff_assets = Path(assets_dir).resolve() if assets_dir is not None else _default_assets_dir()
    catalog_path = _safe_child(eff_assets, "adjustview_catalog.json")
    if not catalog_path.is_file():
        raise FileNotFoundError(f"AdjustView catalog not found: {catalog_path}")

    raw = json.loads(catalog_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("AdjustView catalog root must be a JSON object")

    cards = raw.get("cards")
    if not isinstance(cards, list) or len(cards) != _EXPECTED_TOTAL_CARDS:
        count = len(cards) if isinstance(cards, list) else -1
        raise ValueError(
            f"AdjustView catalog must contain exactly {_EXPECTED_TOTAL_CARDS} cards, got {count}"
        )

    categories = raw.get("categories")
    if not isinstance(categories, list) or len(categories) != len(ADJUSTVIEW_CATEGORIES):
        raise ValueError(
            f"AdjustView catalog must declare exactly {len(ADJUSTVIEW_CATEGORIES)} categories"
        )
    cat_ids = tuple(str(c.get("id") or "") for c in categories if isinstance(c, dict))
    if set(cat_ids) != set(ADJUSTVIEW_CATEGORIES):
        raise ValueError(
            f"AdjustView categories mismatch: expected {ADJUSTVIEW_CATEGORIES}, got {cat_ids}"
        )

    seen_ids = set()
    seen_nums = set()
    cat_counts: Dict[str, int] = {cat: 0 for cat in ADJUSTVIEW_CATEGORIES}
    starter_count = 0

    for card in cards:
        if not isinstance(card, dict):
            raise ValueError("Every AdjustView card entry must be an object")
        for key in _REQUIRED_CARD_KEYS:
            if key not in card:
                raise ValueError(f"AdjustView card missing required key {key!r}")
        cid = str(card["id"])
        num = card["number"]
        if isinstance(num, bool) or not isinstance(num, int) or not (1 <= num <= _EXPECTED_TOTAL_CARDS):
            raise ValueError(f"Invalid card number {num!r} on {cid}")
        expected_id = f"AV{num:03d}"
        if cid != expected_id:
            raise ValueError(f"Card ID {cid!r} does not match expected {expected_id!r}")
        if cid in seen_ids or num in seen_nums:
            raise ValueError(f"Duplicate AdjustView card ID/number: {cid}")
        seen_ids.add(cid)
        seen_nums.add(num)

        cat = str(card["category"])
        if cat not in _EXPECTED_CATEGORY_COUNTS:
            raise ValueError(f"Unknown AdjustView category {cat!r} on {cid}")
        cat_counts[cat] += 1

        if not isinstance(card["pack_starter"], bool):
            raise ValueError(f"pack_starter must be boolean on {cid}")
        if card["pack_starter"]:
            starter_count += 1

    if cat_counts != _EXPECTED_CATEGORY_COUNTS:
        raise ValueError(
            f"AdjustView category counts mismatch: expected {_EXPECTED_CATEGORY_COUNTS}, got {cat_counts}"
        )
    if starter_count != _EXPECTED_STARTER_COUNT:
        raise ValueError(
            f"AdjustView catalog must mark exactly {_EXPECTED_STARTER_COUNT} pack_starter cards, got {starter_count}"
        )
    return raw


def select_adjustview_cards(
    catalog: Dict[str, Any],
    *,
    pack: str = "starter",
    category: Optional[str] = None,
    view_ids: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Filter catalog cards by explicit view_ids, category, or pack (fail-closed on unknown/empty)."""
    cards: List[Dict[str, Any]] = list(catalog.get("cards") or [])
    by_id: Dict[str, Dict[str, Any]] = {str(c["id"]).upper(): c for c in cards}

    if view_ids is not None and len(view_ids) > 0:
        selected: List[Dict[str, Any]] = []
        seen: set = set()
        for raw_id in view_ids:
            for part in str(raw_id or "").split(","):
                cid = part.strip().upper()
                if not cid:
                    continue
                if cid not in by_id:
                    raise ValueError(f"Unknown AdjustView card ID: {cid!r}")
                if cid not in seen:
                    seen.add(cid)
                    selected.append(by_id[cid])
        if not selected:
            raise ValueError("AdjustView selection via view_ids produced zero cards")
        return selected

    if category is not None and str(category).strip():
        clean_cat = str(category).strip().lower()
        if clean_cat not in ADJUSTVIEW_CATEGORIES:
            raise ValueError(
                f"Unknown AdjustView category {category!r}; choose from {ADJUSTVIEW_CATEGORIES}"
            )
        selected = [c for c in cards if str(c.get("category")) == clean_cat]
        if not selected:
            raise ValueError(f"No AdjustView cards found for category {clean_cat!r}")
        return selected

    clean_pack = str(pack or "starter").strip().lower()
    if clean_pack not in VALID_ADJUSTVIEW_PACKS:
        raise ValueError(
            f"Invalid AdjustView pack {pack!r}; choose from {VALID_ADJUSTVIEW_PACKS}"
        )
    if clean_pack == "starter":
        selected = [c for c in cards if c.get("pack_starter") is True]
    else:
        selected = list(cards)

    if not selected:
        raise ValueError(f"AdjustView selection for pack {clean_pack!r} produced zero cards")
    return selected


def build_adjustview_prompt(
    card: Dict[str, Any],
    char_profile: Dict[str, Any],
    *,
    aspect_ratio: str = "9:16",
) -> str:
    """Build a sanitized English image prompt anchored to the active character profile and S00."""
    if aspect_ratio not in VALID_ADJUSTVIEW_ASPECTS:
        raise ValueError(
            f"Invalid aspect_ratio {aspect_ratio!r}; choose from {VALID_ADJUSTVIEW_ASPECTS}"
        )

    visual_mode = str(char_profile.get("visual_mode") or "photorealistic_fictional").strip()
    style_mod = _STYLE_MODIFIERS.get(visual_mode, _STYLE_MODIFIERS["photorealistic_fictional"])
    anchor_tok = str(char_profile.get("anchor_tokens") or char_profile.get("base_appearance") or "").strip()
    anatomy_summary = _summarize_anatomy_for_s00(char_profile.get("anatomy_traits"))
    wardrobe = char_profile.get("wardrobe_tokens")
    wardrobe_first = str(wardrobe[0]).strip() if isinstance(wardrobe, list) and wardrobe else ""
    absence_lock = str(char_profile.get("absence_lock") or "").strip()
    prompt_cue = str(card.get("prompt_cue") or "").strip()

    parts = [
        style_mod,
        anchor_tok,
        anatomy_summary,
        f"wearing {wardrobe_first}" if wardrobe_first else "",
        prompt_cue,
        "keep identical face, hairstyle, proportions, and outfit from S00 master anchor",
        absence_lock,
        f"{aspect_ratio} vertical composition" if aspect_ratio == "9:16" else f"{aspect_ratio} composition",
        "no text overlays, no watermarks, no brand logos",
    ]
    return sanitize_visual_prompt(", ".join(p for p in parts if p))


def _read_regular_file_nofollow(path: Path, max_bytes: int) -> bytes:
    """Read a regular file safely without following symlinks, enforcing a hard byte limit."""
    if path.is_symlink():
        raise ValueError(f"Symlink rejected: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Non-regular file rejected: {path}")
        if st.st_size > max_bytes:
            raise ValueError(f"File exceeds size limit ({max_bytes} B): {path}")
        chunks: List[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"File exceeded size limit ({max_bytes} B) while reading: {path}")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _atomic_write_bytes_private(dest_dir: Path, filename: str, data: bytes) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    if dest_dir.is_symlink():
        raise ValueError(f"Destination directory became a symlink: {dest_dir}")
    dest_file = _safe_child(dest_dir, filename)
    if dest_file.is_symlink() or dest_file.is_dir():
        raise ValueError(f"Unsafe destination path rejected: {dest_file}")
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(dest_dir),
            prefix=f".{filename}.",
            suffix=".part",
            delete=False,
        ) as tf:
            tmp_path = tf.name
            os.chmod(tmp_path, 0o600)
            tf.write(data)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_path, dest_file)
        tmp_path = ""
        return dest_file
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError as exc:
                _LOGGER.debug("Failed removing temp file %s: %s", tmp_path, exc)


def _export_existing_views(
    raw_char_dir: Path,
    slug: str,
    home_dir: Path,
) -> List[str]:
    if raw_char_dir.is_symlink():
        raise ValueError(f"Symlink character directory rejected: {slug!r}")
    views_dir = raw_char_dir / "views"
    if views_dir.is_symlink():
        raise ValueError(f"Symlink views directory rejected for character {slug!r}")
    if not views_dir.is_dir():
        return []

    base_home = home_dir.expanduser()
    cur = base_home
    for seg in ("workspace", "your_files", "character_views", slug):
        cur = cur / seg
        if cur.is_symlink():
            raise ValueError(f"Symlink destination ancestor rejected: {cur}")
    dest_root = cur

    exported: List[str] = []
    for entry in sorted(views_dir.iterdir()):
        if entry.is_symlink() or not entry.is_file():
            continue
        if entry.suffix.lower() not in (".png", ".webp", ".jpg", ".jpeg"):
            continue
        dest_candidate = dest_root / entry.name
        if dest_candidate.is_symlink() or dest_candidate.is_dir():
            continue
        try:
            raw = _read_regular_file_nofollow(entry, _MAX_VIEW_IMAGE_BYTES)
            _detect_image_format(raw)
        except (OSError, ValueError):
            continue
        dest_file = _atomic_write_bytes_private(dest_root, entry.name, raw)
        exported.append(str(dest_file))
    return exported


def build_adjustview_response(
    config: Muse7Config,
    *,
    character_slug: Optional[str] = None,
    pack: str = "starter",
    category: Optional[str] = None,
    view_ids: Optional[Sequence[str]] = None,
    wave: int = 1,
    aspect_ratio: str = "9:16",
    export_gallery: bool = False,
    home_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Assemble paginated S00-anchored AdjustView HostSyscallBatch response for /ugc adjustview."""
    if aspect_ratio not in VALID_ADJUSTVIEW_ASPECTS:
        raise ValueError(
            f"Invalid aspect_ratio {aspect_ratio!r}; choose from {VALID_ADJUSTVIEW_ASPECTS}"
        )
    if isinstance(wave, bool) or not isinstance(wave, int) or wave < 1:
        raise ValueError(f"wave must be an integer >= 1, got {wave!r}")

    clean_pack = str(pack or "starter").strip().lower()
    if clean_pack not in VALID_ADJUSTVIEW_PACKS:
        raise ValueError(
            f"Invalid AdjustView pack {pack!r}; choose from {VALID_ADJUSTVIEW_PACKS}"
        )
    clean_category: Optional[str] = None
    if category is not None and str(category).strip():
        clean_category = str(category).strip().lower()
        if clean_category not in ADJUSTVIEW_CATEGORIES:
            raise ValueError(
                f"Unknown AdjustView category {category!r}; choose from {ADJUSTVIEW_CATEGORIES}"
            )

    catalog = load_adjustview_catalog(assets_dir=config.assets_dir)
    selected_all = select_adjustview_cards(
        catalog,
        pack=clean_pack,
        category=clean_category,
        view_ids=view_ids,
    )

    state = _read_onboarding_state(config) or {}
    active_from_state = state.get("active_character")

    if character_slug is not None and str(character_slug).strip():
        eff_slug = str(character_slug).strip()
        if not SAFE_CHARACTER_SLUG_RE.match(eff_slug):
            raise ValueError(f"Invalid character slug: {eff_slug!r}")
    elif active_from_state and SAFE_CHARACTER_SLUG_RE.match(str(active_from_state)):
        eff_slug = str(active_from_state)
    else:
        user_chars = _list_user_characters(config, active_character=active_from_state)
        if user_chars:
            eff_slug = str(user_chars[0]["slug"])
        else:
            return {
                "ok": False,
                "status": "CHARACTER_REQUIRED",
                "trigger": "/ugc adjustview",
                "message": "Belum ada karakter aktif. Jalankan /ugc setup terlebih dahulu untuk membuat karakter.",
                "suggested_command": "muse7agency ugc setup --json",
            }

    if config.characters_dir.is_symlink():
        raise ValueError("Symlink characters directory rejected")
    raw_char_dir = config.characters_dir / eff_slug
    if raw_char_dir.is_symlink():
        raise ValueError(f"Symlink character directory rejected: {eff_slug!r}")
    raw_prof_path = raw_char_dir / "profile.json"
    if raw_prof_path.is_symlink():
        raise ValueError(f"Symlink profile.json rejected for character {eff_slug!r}")

    char_dir = _safe_child(config.characters_dir, eff_slug)
    _safe_child(char_dir, "profile.json")
    if not raw_prof_path.exists():
        return {
            "ok": False,
            "status": "CHARACTER_REQUIRED",
            "trigger": "/ugc adjustview",
            "character_slug": eff_slug,
            "message": f"Profil karakter '{eff_slug}' tidak ditemukan. Jalankan /ugc setup terlebih dahulu.",
            "suggested_command": "muse7agency ugc setup --json",
        }

    raw_prof_bytes = _read_regular_file_nofollow(raw_prof_path, _MAX_PROFILE_BYTES)
    char_profile = json.loads(raw_prof_bytes.decode("utf-8"))
    if not isinstance(char_profile, dict):
        raise ValueError(f"Invalid profile.json structure for character {eff_slug!r}")

    anchor_image_path, anchor_reuse_hint = _resolve_locked_anchor(
        char_profile,
        eff_slug,
        data_dir=config.data_dir,
    )
    anchor_status = "LOCKED" if anchor_image_path else "PENDING_ANCHOR"

    warnings: List[str] = []
    if anchor_status == "PENDING_ANCHOR":
        warnings.append(
            "Character S00 anchor is PENDING_ANCHOR. Lock an S00 portrait first (or generate S00 before phase-2 calls) for consistent multi-angle identity."
        )

    total_selected = len(selected_all)
    total_waves = max(1, math.ceil(total_selected / ADJUSTVIEW_WAVE_SIZE))
    if wave > total_waves:
        raise ValueError(
            f"Requested wave {wave} exceeds total_waves {total_waves} for {total_selected} selected card(s)"
        )

    start_idx = (wave - 1) * ADJUSTVIEW_WAVE_SIZE
    wave_cards = selected_all[start_idx : start_idx + ADJUSTVIEW_WAVE_SIZE]

    neg_prompt = sanitize_visual_prompt(
        ", ".join(
            p
            for p in (
                str(char_profile.get("negative_prompt") or ""),
                "inconsistent face, extra fingers, extra limbs, distorted anatomy, glossy oily skin, text overlays, watermark",
            )
            if p
        )
    )

    calls: List[Dict[str, Any]] = []
    compact_cards: List[Dict[str, Any]] = []
    for card in wave_cards:
        cid = str(card["id"])
        call_entry: Dict[str, Any] = {
            "target_id": cid,
            "tool": "media.generate_image",
            "depends_on": "S00",
            "output_path": f"characters/{eff_slug}/views/{cid}.png",
            "prompt": build_adjustview_prompt(card, char_profile, aspect_ratio=aspect_ratio),
            "negative_prompt": neg_prompt,
            "aspect_ratio": aspect_ratio,
        }
        if anchor_image_path:
            call_entry["anchor_image_path"] = anchor_image_path
        calls.append(call_entry)
        compact_cards.append(
            {
                "id": cid,
                "number": int(card["number"]),
                "category": str(card["category"]),
                "label_id": str(card["label_id"]),
                "label_en": str(card["label_en"]),
                "framing": str(card["framing"]),
            }
        )

    cost_warning: Optional[str] = None
    if total_selected > ADJUSTVIEW_WAVE_SIZE:
        if total_selected == _EXPECTED_TOTAL_CARDS:
            cost_warning = (
                f"Peringatan biaya/kuota: paket ini berisi {total_selected} gambar "
                f"({total_waves} wave x {ADJUSTVIEW_WAVE_SIZE} panggilan). Jalankan bertahap per wave."
            )
        else:
            cost_warning = (
                f"Peringatan biaya/kuota: pilihan ini berisi {total_selected} gambar "
                f"({total_waves} wave x {ADJUSTVIEW_WAVE_SIZE} panggilan)."
            )

    next_wave_command: Optional[str] = None
    if wave < total_waves:
        parts = [
            "muse7agency ugc adjustview",
            f"--pack {shlex.quote(clean_pack)}",
            f"--wave {wave + 1}",
            f"--aspect {shlex.quote(aspect_ratio)}",
            f"--character {shlex.quote(eff_slug)}",
        ]
        if clean_category:
            parts.append(f"--category {shlex.quote(clean_category)}")
        if view_ids:
            normalized_views = ",".join(str(c["id"]) for c in selected_all)
            if normalized_views:
                parts.append(f"--views {shlex.quote(normalized_views)}")
        parts.append("--json")
        next_wave_command = " ".join(parts)

    eff_home = Path(home_dir).expanduser() if home_dir is not None else Path.home().expanduser()
    exported_files: List[str] = []
    if export_gallery:
        exported_files = _export_existing_views(raw_char_dir, eff_slug, eff_home)

    catalog_summary: Dict[str, int] = dict(_EXPECTED_CATEGORY_COUNTS)
    batch_payload: Dict[str, Any] = {
        "schema_version": "1.0",
        "wave": wave,
        "total_waves": total_waves,
        "max_calls": ADJUSTVIEW_WAVE_SIZE,
        "anchor_status": anchor_status,
        "anchor_image_path": anchor_image_path,
        "anchor_reuse_hint": anchor_reuse_hint,
        "calls": calls,
    }

    return {
        "ok": True,
        "status": "ADJUSTVIEW_READY",
        "trigger": "/ugc adjustview",
        "character_slug": eff_slug,
        "character_name": str(char_profile.get("name") or eff_slug),
        "visual_mode": str(char_profile.get("visual_mode") or "photorealistic_fictional"),
        "anchor_status": anchor_status,
        "anchor_image_path": anchor_image_path,
        "pack": clean_pack,
        "category": clean_category,
        "aspect_ratio": aspect_ratio,
        "wave": wave,
        "total_waves": total_waves,
        "total_selected_cards": total_selected,
        "wave_size": ADJUSTVIEW_WAVE_SIZE,
        "catalog_summary": catalog_summary,
        "cost_warning": cost_warning,
        "next_wave_command": next_wave_command,
        "selected_cards": compact_cards,
        "host_syscall_batch": batch_payload,
        "warnings": warnings,
        "exported_files": exported_files,
    }
