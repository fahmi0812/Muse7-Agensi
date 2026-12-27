"""State-aware 3-step mode-aware creator onboarding, legacy Soul extractor, Quick-Roll, and safe photo ingest."""
import json
import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import Muse7Config
from core.taint_guard import TaintGuard
from studio.episodes import atomic_write_json, now_iso
from studio.presets import (
    LIKENESS_RE,
    SAFE_CHARACTER_SLUG_RE,
    TRADEMARK_IP_RE,
    compose_scene_context,
    _safe_child,
)
from tools.home_wiring import extract_outside_marker_sections

_LOGGER = logging.getLogger(__name__)

VALID_VISUAL_MODES: Tuple[str, ...] = ("anime", "photorealistic_fictional", "self_photo")
UGC_VISUAL_MODES: Tuple[str, ...] = VALID_VISUAL_MODES + ("real_footage_product",)
# Creator track chosen at install/onboarding: four first-class modes.
# Legacy values normalize via studio.comic_plan.normalize_track.
from studio.comic_plan import CREATOR_TRACKS as VALID_CREATOR_TRACKS
from studio.comic_plan import CREATOR_TRACK_LABELS, CREATOR_TRACK_WAKES
from studio.comic_plan import ONBOARDING_MAX_STEP
from studio.comic_plan import TRACKS_SKIP_CHARACTER_VISUAL
from studio.comic_plan import normalize_track as _normalize_track
from studio.comic_plan import track_needs_character_visual as _track_needs_character_visual
# Production engine for the manhwa/manga track, matched to what the user has:
# full_muse (built-in image+voice, no ElevenLabs credits), mix (Muse concept/
# sheets + ElevenLabs final panels and/or voice), full_elevenlabs (all paid).
VALID_ENGINE_MODES: Tuple[str, ...] = ("full_muse", "mix", "full_elevenlabs")
# Storyboard tool is a separate axis from the production engine.
VALID_STORYBOARD_TOOLS: Tuple[str, ...] = ("muse", "elevenlabs", "canva")
VALID_REMAKE_FOOTAGE_SOURCES: Tuple[str, ...] = (
    "frame_sequence_tts",
    "url",
    "local",
    "stock_broll",
    "ai_character_external",
)
VALID_REMAKE_AUDIO_STYLES: Tuple[str, ...] = (
    "original_audio",
    "voiceover_duck",
    "subs_only",
)
VALID_REMAKE_FIDELITY: Tuple[str, ...] = ("concept_1to1", "loose_formula")
VALID_ONBOARD_PLATFORMS: Tuple[str, ...] = ("tiktok", "ig_reels", "yt_shorts", "x")
VALID_CLIPPER_PACKAGING: Tuple[str, ...] = ("stage_c", "none")
_PLATFORM_ALIASES = {
    "instagram": "ig_reels",
    "ig": "ig_reels",
    "reels": "ig_reels",
    "instagram_reels": "ig_reels",
    "youtube": "yt_shorts",
    "yt": "yt_shorts",
    "shorts": "yt_shorts",
    "youtube_shorts": "yt_shorts",
    "twitter": "x",
}
MAX_PHOTO_BYTES = 5 * 1024 * 1024

_DEFAULT_MEMORY_SEED = (
    "## Preferences\n"
    "- Deliverables: attested `.mp4`, contact sheet, and `publish_pack.md` staged atomically to `~/workspace/your_files/`.\n"
    "- Memory ledger: store durable facts in `~/.muse7/muse7.db` (`mem-add` / `mem-search` / `mem-forget`)."
)

STARTER_ARCHETYPES: Dict[str, Dict[str, Any]] = {
    "affiliate-host": {
        "label": "Affiliate Product Host",
        "tagline": "Energetic creator presenting everyday tech, beauty, or home finds with crisp studio clarity.",
        "role": "Affiliate product demonstrator and host",
        "anchor_tokens": "friendly modern studio creator, clear expressive face, neat layered casual styling, natural posture",
        "wardrobe_tokens": ["clean oatmeal studio blazer over white tee"],
        "expression_range": ["warm welcoming smile", "curious product demo gaze", "confident recommendation nod"],
        "absence_lock": "no brand logos, no sunglasses, no cluttered background",
        "persona": {
            "voice_style": "ringkas, hangat, langsung menyorot manfaat nyata produk",
            "catchphrase": "Lihat detail pemakaiannya dulu sebelum check-out.",
            "worldview": "Produk bagus terasa jelas dari pemakaian hariannya.",
        },
        "defaults": {
            "wardrobe": "wardrobe-kr-seoul-blazer",
            "location": "loc-home-creator-desk",
            "weather": "clear_morning",
        },
    },
    "anime-vtuber": {
        "label": "Stylized Anime VTuber",
        "tagline": "Expressive cel-shaded anime host with signature hair accent and vibrant studio presence.",
        "role": "Anime creator host and commentator",
        "anchor_tokens": "clean anime cel-shaded character design, expressive bright eyes, neat asymmetric bangs with subtle hair clip, crisp studio lineart",
        "wardrobe_tokens": ["sleek dark-indigo cropped jacket with cyan piping over white shirt"],
        "expression_range": ["cheerful wink", "focused explanation", "amused surprise"],
        "absence_lock": "no real-world brand logos, no cluttered accessories, no watermark",
        "persona": {
            "voice_style": "lincah, jelas, ritme cepat tanpa basa-basi",
            "catchphrase": "Mari bedah intinya dalam satu menit.",
            "worldview": "Visual ekspresif bikin konsep teknis jadi ringan diikuti.",
        },
        "defaults": {
            "wardrobe": "wardrobe-jp-shibuya-creator",
            "location": "loc-home-creator-desk",
            "weather": "warm_night",
        },
    },
    "minimalist-reviewer": {
        "label": "Minimalist Desk Reviewer",
        "tagline": "Calm analytical creator testing tools and setups on a clean daylight desk.",
        "role": "Minimalist gear and workflow reviewer",
        "anchor_tokens": "calm minimalist creator, neat short hair, thin matte glasses, composed studio posture",
        "wardrobe_tokens": ["fine charcoal merino quarter-zip knit over light oxford collar"],
        "expression_range": ["calm thoughtful gaze", "measured analytical point", "subtle satisfied nod"],
        "absence_lock": "no flashy logos, no hats, no messy props",
        "persona": {
            "voice_style": "tenang, terukur, fokus pada kelebihan dan batas alat",
            "catchphrase": "Cukup pakai yang benar-benar terasa bedanya.",
            "worldview": "Alat yang tenang dan rapi mengalahkan fitur yang ramai.",
        },
        "defaults": {
            "wardrobe": "wardrobe-us-tech-founder",
            "location": "loc-home-sunlit-living",
            "weather": "overcast_soft",
        },
    },
    "travel-storyteller": {
        "label": "Quiet Travel Storyteller",
        "tagline": "Atmospheric outdoor narrator capturing hidden-gem landscapes and calm solo journeys.",
        "role": "Scenic travel narrator and visual essayist",
        "anchor_tokens": "approachable outdoor storyteller, natural wind-tousled hair, relaxed earth-tone layering, calm observational gaze",
        "wardrobe_tokens": ["warm taupe cotton mac coat over moss crewneck sweater"],
        "expression_range": ["serene horizon gaze", "gentle storytelling smile", "quiet reflective pause"],
        "absence_lock": "no tourist crowds, no brand badges, no harsh flash",
        "persona": {
            "voice_style": "puitis tipis, tenang, membawa penonton ke suasana tempat",
            "catchphrase": "Tempat paling tenang jarang masuk daftar populer.",
            "worldview": "Perjalanan terbaik memberi ruang bernapas di luar keramaian.",
        },
        "defaults": {
            "wardrobe": "wardrobe-jp-kyoto-haori",
            "location": "loc-hidden-finland-lake",
            "weather": "misty_dawn",
        },
    },
    "tech-explainer": {
        "label": "Forensic Tech Explainer",
        "tagline": "Sharp systems explainer breaking down engineering bottlenecks and benchmarks clearly.",
        "role": "Technical systems explainer and educator",
        "anchor_tokens": "sharp modern tech educator, crisp collar accent, attentive focused expression, clean silhouette",
        "wardrobe_tokens": ["structured navy single-breasted studio blazer over crisp white tee"],
        "expression_range": ["focused analytical look", "clear hand-diagram gesture", "decisive summary nod"],
        "absence_lock": "no novelty hats, no brand logos, no visual clutter",
        "persona": {
            "voice_style": "presisi, berbasis angka, runtut dari sebab ke akibat",
            "catchphrase": "Lihat bottleneck-nya sebelum menambah resource.",
            "worldview": "Setiap sistem yang lambat selalu punya satu batas terukur.",
        },
        "defaults": {
            "wardrobe": "wardrobe-us-studio-blazer",
            "location": "loc-home-creator-desk",
            "weather": "clear_morning",
        },
    },
    "surreal-artist": {
        "label": "Beyond-Logic Surreal Artist",
        "tagline": "Dreamlike visual storyteller placing calm human anchors inside impossible worlds.",
        "role": "Surreal visual concept creator",
        "anchor_tokens": "poised avant-garde creative anchor, calm expressive eyes, clean sculptural silhouette, timeless minimalist features",
        "wardrobe_tokens": ["ivory cross-collar modern wrap blazer with ink-black pleated trousers"],
        "expression_range": ["quiet wonder", "serene poise amid surreal motion", "curious upward glance"],
        "absence_lock": "no chaotic clutter, no brand logos, no distorted anatomy",
        "persona": {
            "voice_style": "imajinatif, jernih, kontras antara kalimat tenang dan visual mustahil",
            "catchphrase": "Bayangkan ruangnya dulu, logikanya menyusul.",
            "worldview": "Ide paling menempel lahir saat dunia nyata bertemu imajinasi tanpa batas.",
        },
        "defaults": {
            "wardrobe": "wardrobe-cn-modern-hanfu",
            "location": "loc-surreal-floating-teahouse",
            "weather": "aurora_surreal",
        },
    },
}


def _slugify_name(raw_name: str, fallback: str = "creator-main") -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", str(raw_name or "").strip().lower()).strip("-_")
    slug = slug[:64].rstrip("-_")
    if slug and SAFE_CHARACTER_SLUG_RE.match(slug):
        return slug
    return fallback


def _scrub_and_check_text(value: Any, field_name: str, reject_unsafe: bool = True) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        return ""
    guard = TaintGuard()
    cleaned, hits = guard.scrub_untrusted_text(text)
    if hits:
        if reject_unsafe:
            raise ValueError(f"Unsafe {field_name} blocked by TaintGuard: {', '.join(hits)}")
        text = cleaned
    if LIKENESS_RE.search(text):
        if reject_unsafe:
            raise ValueError(f"Blocked real-person likeness trigger in {field_name}")
        text = LIKENESS_RE.sub("stylized fictional character", text)
    if TRADEMARK_IP_RE.search(text):
        if reject_unsafe:
            raise ValueError(f"Blocked trademark IP token in {field_name}")
        text = TRADEMARK_IP_RE.sub("stylized original design", text)
    return text


def _read_onboarding_state(config: Muse7Config) -> Optional[Dict[str, Any]]:
    path = config.onboarding_state_path
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError) as exc:
        _LOGGER.debug("Failed reading onboarding state %s: %s", path, exc)
        return None


def _write_onboarding_state(config: Muse7Config, state: Dict[str, Any]) -> None:
    atomic_write_json(config.onboarding_state_path, state)


def _parse_identity_hints(identity_text: str, soul_text: str) -> Tuple[Optional[str], Optional[str]]:
    detected_name: Optional[str] = None
    detected_role: Optional[str] = None
    heading_fallback: Optional[str] = None
    for src in (identity_text, soul_text):
        for line in src.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            m_name = re.match(r"^(?:-\s*)?(?:\*\*)?Name(?:\*\*)?\s*:\s*(.+)$", stripped, re.IGNORECASE)
            if m_name and not detected_name:
                cand = m_name.group(1).strip().strip("*").strip()
                if cand:
                    detected_name = cand
            m_role = re.match(r"^(?:-\s*)?(?:\*\*)?Role(?:\*\*)?\s*:\s*(.+)$", stripped, re.IGNORECASE)
            if m_role and not detected_role:
                cand = m_role.group(1).strip().strip("*").strip()
                if cand:
                    detected_role = cand
            if not heading_fallback and stripped.startswith("# "):
                heading = stripped[2:].strip()
                if heading and heading.lower() not in ("soul", "identity", "memory", "preferences"):
                    heading_fallback = heading
    return detected_name or heading_fallback, detected_role


def extract_legacy_soul_summary(home_dir: Path, data_dir: Path) -> Dict[str, Any]:
    """Read-only inspection of legacy Muse 7 breadcrumbs and outside-marker user prose."""
    resolved_home = Path(home_dir).resolve()
    resolved_data = Path(data_dir).resolve()
    breadcrumbs: List[str] = []

    legacy_dir = resolved_home / "Muse_7"
    if legacy_dir.exists():
        breadcrumbs.append("~/Muse_7")

    backups_dir = resolved_data / "backups"
    cutover_homes: List[Path] = []
    if backups_dir.is_dir():
        if any(backups_dir.glob("cutover_*.json")):
            breadcrumbs.append("cutover_*.json")
        if (backups_dir / "muse7.v1.pre-upgrade.db").exists():
            breadcrumbs.append("muse7.v1.pre-upgrade.db")
        cutover_homes = sorted(p for p in backups_dir.glob("cutover_home_*") if p.is_dir())
        if cutover_homes:
            breadcrumbs.append("cutover_home_*")

    sections: Dict[str, str] = {}
    if resolved_home.is_dir():
        sections = extract_outside_marker_sections(resolved_home)

    soul_text = sections.get("SOUL.md", "").strip()
    identity_text = sections.get("IDENTITY.md", "").strip()
    memory_text = sections.get("MEMORY.md", "").strip()

    if soul_text:
        breadcrumbs.append("outside_marker_SOUL.md")
    if memory_text and memory_text != _DEFAULT_MEMORY_SEED.strip():
        breadcrumbs.append("outside_marker_MEMORY.md")

    # Fallback read-only peek into legacy_dir or latest cutover_home_* if home_dir prose is empty
    fallback_dirs: List[Path] = []
    if legacy_dir.is_dir():
        fallback_dirs.append(legacy_dir)
    if cutover_homes:
        fallback_dirs.append(cutover_homes[-1])
    for fb_dir in fallback_dirs:
        fb_sections = extract_outside_marker_sections(fb_dir)
        if not soul_text and fb_sections.get("SOUL.md", "").strip():
            soul_text = fb_sections["SOUL.md"].strip()
        if not identity_text and fb_sections.get("IDENTITY.md", "").strip():
            identity_text = fb_sections["IDENTITY.md"].strip()
        if not memory_text and fb_sections.get("MEMORY.md", "").strip():
            memory_text = fb_sections["MEMORY.md"].strip()

    detected_name, detected_role = _parse_identity_hints(identity_text, soul_text)
    soul_excerpt = " ".join(soul_text.split())[:280].strip() if soul_text else ""
    mem_lines = [ln for ln in memory_text.splitlines() if ln.strip()]
    if memory_text.strip() == _DEFAULT_MEMORY_SEED.strip():
        mem_lines = []

    return {
        "detected": bool(breadcrumbs),
        "detected_name": detected_name,
        "detected_role": detected_role,
        "soul_excerpt": soul_excerpt,
        "memory_lines_count": len(mem_lines),
        "breadcrumbs": breadcrumbs,
    }


def _archetype_summaries() -> List[Dict[str, str]]:
    return [
        {"id": k, "label": str(v["label"]), "tagline": str(v["tagline"])}
        for k, v in STARTER_ARCHETYPES.items()
    ]


def _creator_track_cards() -> List[Dict[str, str]]:
    cards: List[Dict[str, str]] = []
    for track in VALID_CREATOR_TRACKS:
        card = {
            "id": track,
            "label": CREATOR_TRACK_LABELS[track],
            "wake": CREATOR_TRACK_WAKES[track],
        }
        if track == "remake_viral":
            card["note"] = (
                "Mode 3 dissect the source video first. Default fidelity is 1:1 concept "
                "& visual remake; stock remix is for real-world footage, not stylized memes. "
                "TrendRadar stays internal. Never a meta 'bedah hook' tutorial unless the user asks."
            )
            card["example_query"] = "sketsa anak kost"
        cards.append(card)
    return cards


def _safe_track(value: Any) -> str:
    try:
        return _normalize_track(value or "ugc")
    except ValueError:
        return "ugc"


def _quick_commands_for_track(track: str) -> List[str]:
    if track == "komik_bersuara":
        return [
            "muse7agency komik setup --json",
            'muse7agency komik new --title "..." --json',
            "muse7agency capsule export --json",
        ]
    if track == "remake_viral":
        return [
            'muse7agency remake search --query "sketsa anak kost" --json',
            "muse7agency remake dissect --source-video <mp4> --json",
            'muse7agency remake plan --query "review kopi susu" --formula F03 --json',
            "muse7agency remake produce --source-video <mp4> --json",
        ]
    if track == "clipper_sosmed":
        return [
            "muse7agency studio clip --source <video> --json",
            'muse7agency sosmed distro --text "..." --enqueue --json',
            "muse7agency sosmed --json",
        ]
    return [
        'muse7agency studio brief --prompt "..." --surprise --json',
        "muse7agency studio presets --kind character --json",
        "muse7agency capsule export --json",
    ]


def _clamp_onboarding_step(raw: Any) -> int:
    try:
        step = int(raw or 1)
    except (TypeError, ValueError):
        step = 1
    return max(1, min(ONBOARDING_MAX_STEP, step))


def _visual_needs_character(visual_mode: Any) -> bool:
    return str(visual_mode or "").strip() in VALID_VISUAL_MODES


def _allowed_visual_modes(track: str) -> Tuple[str, ...]:
    if track == "ugc":
        return UGC_VISUAL_MODES
    if track == "komik_bersuara":
        return VALID_VISUAL_MODES
    return ()


def _visual_mode_cards(track: str) -> List[Dict[str, str]]:
    cards = [
        {"id": "anime", "label": "Anime / stylized"},
        {"id": "photorealistic_fictional", "label": "Photorealistic fictional"},
        {"id": "self_photo", "label": "Self-photo"},
    ]
    if track == "ugc":
        cards.append(
            {"id": "real_footage_product", "label": "Real-footage produk tanpa host AI"}
        )
    return cards


def _engine_mode_cards() -> List[Dict[str, str]]:
    return [
        {"id": "full_muse", "label": "Full Muse (gambar+suara bawaan, tanpa kredit ElevenLabs)"},
        {"id": "mix", "label": "Mix Muse + ElevenLabs (konsep di Muse, panel/suara final di ElevenLabs)"},
        {"id": "full_elevenlabs", "label": "Full ElevenLabs (panel+suara di ElevenLabs per mode low/normal/high)"},
    ]


def _storyboard_tool_cards() -> List[Dict[str, str]]:
    return [
        {"id": "muse", "label": "Storyboard di Muse (bawaan, gratis)"},
        {"id": "elevenlabs", "label": "Storyboard di ElevenLabs (kredit, sebut quote dulu)"},
        {"id": "canva", "label": "Storyboard di Canva AI (layout rapi; cek konektor Canva dulu, bukan panel final)"},
    ]


def _platform_cards() -> List[Dict[str, str]]:
    return [
        {"id": "tiktok", "label": "TikTok"},
        {"id": "ig_reels", "label": "IG Reels"},
        {"id": "yt_shorts", "label": "YT Shorts"},
        {"id": "x", "label": "X"},
    ]


def _normalize_platforms(raw: Any) -> List[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        items = [p.strip() for p in raw.replace(",", " ").split() if p.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(p).strip() for p in raw if str(p).strip()]
    else:
        raise ValueError("platforms must be a list or comma-separated string")
    out: List[str] = []
    for item in items:
        key = item.lower().replace("-", "_").replace(" ", "_")
        key = _PLATFORM_ALIASES.get(key, key)
        if key not in VALID_ONBOARD_PLATFORMS:
            raise ValueError(
                f"Invalid platform {item!r}; expected one of {VALID_ONBOARD_PLATFORMS}"
            )
        if key not in out:
            out.append(key)
    return out


def _frame_seq_fps_options() -> Dict[str, Any]:
    return {
        "default": 24,
        "options": [
            {"fps": 24, "label": "24fps — Sinematik / Anime / Cel Flipbook (Default)"},
            {"fps": 30, "label": "30fps — Sosmed Tajam / Talking-Head / Subtitle"},
            {"fps": 60, "label": "60fps — Opsional Motion Graphics / Aksi Cepat"},
        ],
        "avoid_note": "120fps tidak disarankan: platform membatasi 30-60fps, boros RSS/encode, dan tidak menambah ekspresi pada keyframe pose.",
    }


def _frame_seq_cadence_options() -> List[Dict[str, Any]]:
    return [
        {"id": "speech_022", "swap_interval_sec": 0.22, "label": "Natural Bicara ID (Default)"},
        {"id": "on_3s", "swap_interval_sec": 0.125, "label": "Anime On-Threes (8 pose/dtk)"},
        {"id": "on_2s", "swap_interval_sec": 0.083, "label": "Cel On-Twos (12 pose/dtk)"},
    ]


def _build_step_card(step: int, draft: Dict[str, Any]) -> Dict[str, Any]:
    track = _safe_track(draft.get("creator_track") or "ugc")
    if step <= 1:
        return {
            "step": 1,
            "title": "Pilih Mode",
            "prompt": (
                "Langkah 1 — mau buat apa? Pilih satu: "
                "1. UGC, 2. Komik Bersuara, 3. Remake Viral, 4. Clipper & Distro Sosmed."
            ),
            "ask_character_visual": False,
            "skip_s00": True,
            "creator_tracks": _creator_track_cards(),
        }
    if step == 2:
        if track == "remake_viral":
            return {
                "step": 2,
                "title": "Topik & Sumber Footage",
                "prompt": (
                    "Langkah 2 — topik/niche, sumber footage bergerak "
                    "(link YouTube/TikTok/X via yt-dlp, file/folder video lokal, "
                    "B-roll Pexels/Pixabay, atau frame_sequence_tts untuk stylized/anime "
                    "tanpa generate video), dan fidelity remake: "
                    "1:1 concept & visual (default jika ada video acuan) atau loose formula remix. "
                    "Opsional Seedance 2.6 hanya jika diminta eksplisit oleh user (opt-in)."
                ),
                "ask_character_visual": False,
                "skip_s00": True,
                "production_route": "real_footage_remix",
                "remake_fidelity": draft.get("remake_fidelity") or "concept_1to1",
                "fidelity_modes": [
                    {"id": "concept_1to1", "label": "1:1 Concept & Visual Remake"},
                    {"id": "loose_formula", "label": "Loose Formula Remix"},
                ],
                "footage_sources": [
                    {"id": "frame_sequence_tts", "label": "frame_sequence_tts (keyframe pose + TTS, tanpa generate video)"},
                    {"id": "url", "label": "Link video YouTube / TikTok / X (yt-dlp)"},
                    {"id": "local", "label": "File atau folder video lokal"},
                    {"id": "stock_broll", "label": "B-roll stock Pexels / Pixabay"},
                    {"id": "ai_character_external", "label": "Opt-in user: karakter AI eksternal (Seedance 2.6)"},
                ],
                "fps_options": _frame_seq_fps_options(),
                "cadence_options": _frame_seq_cadence_options(),
                "prefilled": {
                    "topic": draft.get("topic"),
                    "footage_source": draft.get("footage_source"),
                    "remake_fidelity": draft.get("remake_fidelity") or "concept_1to1",
                },
            }
        if track == "clipper_sosmed":
            return {
                "step": 2,
                "title": "Sumber Video Panjang",
                "prompt": (
                    "Langkah 2 — sumber video panjang (link YouTube/podcast/livestream "
                    "atau file video lokal) dan jumlah/durasi klip yang dicari."
                ),
                "ask_character_visual": False,
                "skip_s00": True,
                "prefilled": {
                    "source": draft.get("source") or draft.get("footage_url") or draft.get("footage_path"),
                    "clip_count": draft.get("clip_count"),
                    "clip_duration_sec": draft.get("clip_duration_sec"),
                },
            }
        needs_s00 = True
        prompt = (
            "Langkah 2 — visual karakternya mau yang mana? "
            "Anime / stylized, Photorealistic fictional, atau Self-photo. "
            "Kunci S00 jika pakai karakter AI."
        )
        if track == "ugc":
            prompt = (
                "Langkah 2 — visual karakter / host: Anime / stylized, "
                "Photorealistic fictional, Self-photo (default frame_sequence_tts + TTS), "
                "atau Real-footage produk tanpa host AI (tetap real footage). "
                "Setup S00 hanya jika pakai karakter AI."
            )
        return {
            "step": 2,
            "title": "Visual Karakter",
            "prompt": prompt,
            "ask_character_visual": True,
            "skip_s00": False,
            "needs_s00": needs_s00,
            "asset_mode": "frame_sequence_tts",
            "audio_mode": "tts",
            "fps_options": _frame_seq_fps_options(),
            "cadence_options": _frame_seq_cadence_options(),
            "visual_modes": _visual_mode_cards(track),
            "quick_roll_archetypes": _archetype_summaries() if track == "ugc" else [],
            "prefilled": {
                "name": draft.get("name"),
                "role": draft.get("role"),
                "visual_mode": draft.get("visual_mode"),
            },
        }
    # step >= 3
    platforms = _platform_cards()
    if track == "remake_viral":
        return {
            "step": 3,
            "title": "Audio & Platform",
            "prompt": (
                "Langkah 3 — gaya audio/narasi (audio asli klip, voiceover + ducking, "
                "atau teks/subtitle saja; default tts untuk frame_sequence_tts) dan target platform (TikTok / IG Reels / YT Shorts / X). "
                "Jika klip dari banyak sumber dengan nada interogasi/narasi, pilih voiceover + ducking "
                "(atau --bgm) supaya audio tidak loncat atau mati di ekor."
            ),
            "ask_character_visual": False,
            "skip_s00": True,
            "default_audio_mode": "tts",
            "fps_options": _frame_seq_fps_options(),
            "cadence_options": _frame_seq_cadence_options(),
            "audio_styles": [
                {"id": "original_audio", "label": "Audio asli klip"},
                {"id": "voiceover_duck", "label": "Voiceover + ducking"},
                {"id": "subs_only", "label": "Teks / subtitle saja"},
            ],
            "platforms": platforms,
        }
    if track == "clipper_sosmed":
        return {
            "step": 3,
            "title": "Distro & Packaging",
            "prompt": (
                "Langkah 3 — target platform distribusi (TikTok / IG Reels / YT Shorts / X; "
                "selalu draft-only, tidak auto-upload tanpa OK user) dan packaging "
                "(default TrendRadar Stage C; --no-packaging untuk opt-out)."
            ),
            "ask_character_visual": False,
            "skip_s00": True,
            "platforms": platforms,
            "packaging": [
                {"id": "stage_c", "label": "TrendRadar Stage C (default)"},
                {"id": "none", "label": "--no-packaging (raw cut + reframe)"},
            ],
            "draft_only": True,
            "forbidden_sfx": ["whoosh", "glitch", "bass_drop"],
            "cut_on_beat": False,
        }
    if track == "komik_bersuara":
        return {
            "step": 3,
            "title": "Genre, Suara & Platform",
            "prompt": (
                "Langkah 3 — genre / topik cerita, gaya suara / dubbing, target platform, "
                "plus mesin produksi (full_muse / mix / full_elevenlabs) dan alat storyboard."
            ),
            "ask_character_visual": False,
            "asset_mode": "frame_sequence_tts",
            "audio_mode": "tts",
            "fps_options": _frame_seq_fps_options(),
            "cadence_options": _frame_seq_cadence_options(),
            "platforms": platforms,
            "engine_modes": _engine_mode_cards(),
            "storyboard_tools": _storyboard_tool_cards(),
            "engine_prompt": "Pilih mesin produksi sesuai yang kamu punya: full_muse, mix, atau full_elevenlabs.",
            "comic_flow": "fondasi -> grafis -> judul -> story bible -> karakter -> season/mesin/estimasi -> pilot 3 halaman -> produksi -> rilis -> manual/otonom",
            "prefilled": {
                "genre": draft.get("genre"),
                "voice_style": (draft.get("persona") or {}).get("voice_style") if isinstance(draft.get("persona"), dict) else draft.get("voice_style"),
                "engine_mode": draft.get("engine_mode"),
                "storyboard_tool": draft.get("storyboard_tool"),
            },
        }
    return {
        "step": 3,
        "title": "Produk, Niche & Platform",
        "prompt": (
            "Langkah 3 — produk / penawaran / CTA, niche, dan target platform "
            "(TikTok / IG Reels / YT Shorts / X). Wardrobe/lokasi opsional."
        ),
        "ask_character_visual": False,
        "asset_mode": "frame_sequence_tts",
        "audio_mode": "tts",
        "fps_options": _frame_seq_fps_options(),
        "cadence_options": _frame_seq_cadence_options(),
        "platforms": platforms,
        "supports_freeform": True,
        "prefilled": {
            "product": draft.get("product"),
            "offer": draft.get("offer"),
            "cta": draft.get("cta"),
            "niche": draft.get("niche"),
        },
    }


def check_onboarding_state(config: Muse7Config, home_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Inspect onboarding.json and legacy breadcrumbs without mutating user files."""
    eff_home = Path(home_dir).resolve() if home_dir is not None else Path.home().resolve()
    state = _read_onboarding_state(config)

    if state is not None:
        status = str(state.get("status") or "").upper()
        active_char = state.get("active_character")
        if status in ("COMPLETED", "DEFERRED"):
            draft = state.get("draft") if isinstance(state.get("draft"), dict) else {}
            track = _safe_track(draft.get("creator_track") if isinstance(draft, dict) else "ugc")
            label = CREATOR_TRACK_LABELS.get(track, track)
            if status == "COMPLETED" and active_char:
                summary_line = f"Muse7-Agency ready — mode {label}, active character: {active_char}"
            elif status == "COMPLETED":
                summary_line = f"Muse7-Agency ready — mode {label}."
            else:
                summary_line = (
                    "Muse7-Agency onboarding deferred (DEFERRED). Run `muse7agency onboard --step 1` anytime."
                )
            return {
                "state": status,
                "active_character": active_char,
                "creator_track": track,
                "summary_line": summary_line,
                "quick_commands": _quick_commands_for_track(track),
                "open_wizard": False,
            }
        if status == "IN_PROGRESS":
            draft = state.get("draft") if isinstance(state.get("draft"), dict) else {}
            cur_step = _clamp_onboarding_step(state.get("current_step") or 1)
            return {
                "state": "IN_PROGRESS",
                "current_step": cur_step,
                "creator_track": _safe_track(draft.get("creator_track") if isinstance(draft, dict) else "ugc"),
                "draft": draft,
                "card": _build_step_card(cur_step, draft),
                "open_wizard": True,
            }

    legacy = extract_legacy_soul_summary(eff_home, config.data_dir)
    if legacy["detected"]:
        return {
            "state": "LEGACY_DETECTED",
            "legacy_summary": legacy,
            "options": [
                {"id": "1", "action": "convert_keep_soul", "label": "[1] Convert & Keep Soul"},
                {"id": "2", "action": "start_fresh", "label": "[2] Start Fresh"},
                {"id": "3", "action": "restore_capsule", "label": "[3] Restore from Capsule"},
                {"id": "4", "action": "skip", "label": "[4] Skip"},
            ],
            "open_wizard": True,
        }

    return {
        "state": "NEW",
        "current_step": 1,
        "card": _build_step_card(1, {}),
        "restore_capsule_hint": "muse7agency capsule import <path> --mode replace --json",
        "open_wizard": True,
    }


def _summarize_anatomy_traits(traits: Dict[str, Any]) -> str:
    parts: List[str] = []
    if traits.get("visual_age"):
        parts.append(str(traits["visual_age"]))
    if traits.get("height_cm"):
        parts.append(f"{traits['height_cm']}cm tall")
    if traits.get("body_build"):
        parts.append(str(traits["body_build"]))
    if traits.get("face_shape"):
        parts.append(f"{traits['face_shape']} face")
    if traits.get("eye_shape"):
        parts.append(f"{traits['eye_shape']} eyes")
    hair_bits = [
        str(traits[k])
        for k in ("hair_overall", "hair_front", "hair_side", "hair_back")
        if traits.get(k)
    ]
    if hair_bits:
        parts.append(" ".join(hair_bits))
    if traits.get("distinctive_features"):
        parts.append(str(traits["distinctive_features"]))
    return ", ".join(p for p in parts if p)


def _save_character_profile(config: Muse7Config, slug: str, profile: Dict[str, Any]) -> Path:
    char_dir = _safe_child(config.characters_dir, slug)
    char_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(char_dir, 0o700)
    prof_path = _safe_child(char_dir, "profile.json")
    atomic_write_json(prof_path, profile)
    return prof_path


def _build_profile_from_draft(draft: Dict[str, Any]) -> Dict[str, Any]:
    slug = str(draft.get("slug") or _slugify_name(str(draft.get("name") or "creator-main")))
    name = str(draft.get("name") or slug.replace("-", " ").title())
    visual_mode = str(draft.get("visual_mode") or "photorealistic_fictional")
    if visual_mode not in VALID_VISUAL_MODES:
        raise ValueError(f"Invalid visual_mode {visual_mode!r}")

    anatomy = dict(draft.get("anatomy_traits") or {})
    anatomy_summary = _summarize_anatomy_traits(anatomy)

    anchor_tokens = str(draft.get("anchor_tokens") or "").strip()
    if not anchor_tokens:
        if visual_mode == "self_photo":
            base_cue = "creator self portrait reference, consistent facial identity and proportions"
        elif visual_mode == "anime":
            base_cue = "clean cel-shaded anime character design, crisp expressive features"
        else:
            base_cue = "photorealistic fictional creator character, clear facial features, natural skin texture"
        anchor_tokens = f"{base_cue}, {anatomy_summary}" if anatomy_summary else base_cue

    persona_in = dict(draft.get("persona") or {})
    persona = {
        "voice_style": str(persona_in.get("voice_style") or "jelas, hangat, terstruktur"),
        "catchphrase": str(persona_in.get("catchphrase") or "Mari lihat poin utamanya secara langsung."),
        "worldview": str(persona_in.get("worldview") or "Visual konsisten membuat cerita lebih mudah dipercaya."),
    }

    defaults = dict(draft.get("defaults") or {})
    wardrobe_tokens = list(draft.get("wardrobe_tokens") or [])
    if not wardrobe_tokens:
        wardrobe_tokens = [str(defaults.get("wardrobe") or "clean modern studio attire")]

    absence_lock = str(
        draft.get("absence_lock")
        or "no brand logos, no distorted anatomy, no extra limbs, no watermark"
    )
    anchor_status = str(draft.get("anchor_status") or "PENDING_ANCHOR")
    anchor_relpath = draft.get("anchor_image_relpath")

    profile: Dict[str, Any] = {
        "id": slug,
        "kind": "character",
        "source": "user_overlay",
        "visual_mode": visual_mode,
        "creator_track": str(draft.get("creator_track") or "ugc"),
        "engine_mode": str(draft.get("engine_mode") or "mix"),
        "storyboard_tool": str(draft.get("storyboard_tool") or "muse"),
        "name": name,
        "tagline": str(draft.get("tagline") or f"{name} ({visual_mode})"),
        "role": str(draft.get("role") or "Recurring creator host"),
        "anchor_tokens": anchor_tokens,
        "wardrobe_tokens": wardrobe_tokens,
        "expression_range": list(
            draft.get("expression_range")
            or ["calm attentive gaze", "warm explanatory smile", "focused gesture"]
        ),
        "base_appearance": anchor_tokens,
        "appearance": anchor_tokens,
        "absence_lock": absence_lock,
        "anatomy_traits": anatomy,
        "persona": persona,
        "wardrobe_matrix": [
            {
                "slot": "slot_1",
                "outfit": wardrobe_tokens[0],
                "default_env": str(defaults.get("location") or "clean creator studio desk"),
            }
        ],
        "defaults": defaults,
        "anchor_status": anchor_status,
        "anchor_image_relpath": anchor_relpath,
        "prompt_modifier": f"consistent character design of {name}, {anchor_tokens}",
        "negative_prompt": "inconsistent face, extra limbs, distorted anatomy, brand logo, watermark",
    }
    if draft.get("legacy_soul_excerpt"):
        profile["legacy_soul_excerpt"] = str(draft["legacy_soul_excerpt"])
    return profile


def _in_progress_payload(
    config: Muse7Config,
    existing: Dict[str, Any],
    draft: Dict[str, Any],
    next_step: int,
) -> Dict[str, Any]:
    state_doc = {
        "status": "IN_PROGRESS",
        "current_step": next_step,
        "active_character": existing.get("active_character"),
        "draft": draft,
        "updated_at": now_iso(),
    }
    _write_onboarding_state(config, state_doc)
    return {
        "state": "IN_PROGRESS",
        "current_step": next_step,
        "creator_track": _safe_track(draft.get("creator_track")),
        "draft": draft,
        "card": _build_step_card(next_step, draft),
    }


def _merge_character_identity(draft: Dict[str, Any], payload: Dict[str, Any]) -> None:
    raw_name = payload.get("name") or draft.get("name")
    clean_name = _scrub_and_check_text(raw_name, "name")
    if clean_name:
        draft["name"] = clean_name
        raw_slug = payload.get("slug") or draft.get("slug")
        slug = str(raw_slug).strip() if raw_slug else _slugify_name(clean_name)
        if not SAFE_CHARACTER_SLUG_RE.match(slug):
            raise ValueError(f"Invalid character slug {slug!r}")
        draft["slug"] = slug
    if payload.get("tagline"):
        draft["tagline"] = _scrub_and_check_text(payload["tagline"], "tagline")
    if payload.get("role"):
        draft["role"] = _scrub_and_check_text(payload["role"], "role")
    if payload.get("anchor_tokens"):
        draft["anchor_tokens"] = _scrub_and_check_text(payload["anchor_tokens"], "anchor_tokens")
    if payload.get("absence_lock"):
        draft["absence_lock"] = _scrub_and_check_text(payload["absence_lock"], "absence_lock")
    raw_anatomy = payload.get("anatomy_traits")
    if isinstance(raw_anatomy, dict):
        clean_anatomy: Dict[str, Any] = {}
        for k, v in raw_anatomy.items():
            if v is None or v == "":
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                clean_anatomy[str(k)] = v
            else:
                clean_anatomy[str(k)] = _scrub_and_check_text(v, f"anatomy_traits.{k}")
        draft["anatomy_traits"] = clean_anatomy
    persona_in = dict(payload.get("persona") or {}) if isinstance(payload.get("persona"), dict) else {}
    for pkey in ("voice_style", "catchphrase", "worldview"):
        if payload.get(pkey) and pkey not in persona_in:
            persona_in[pkey] = payload[pkey]
    if persona_in:
        draft["persona"] = {
            str(k): _scrub_and_check_text(v, f"persona.{k}")
            for k, v in persona_in.items()
            if v is not None and str(v).strip()
        }


def _merge_scene_defaults(config: Muse7Config, draft: Dict[str, Any], payload: Dict[str, Any]) -> None:
    wardrobe = payload.get("wardrobe")
    location = payload.get("location")
    weather = payload.get("weather")
    twist = payload.get("twist") or payload.get("surreal_twist")
    if any(v is not None and str(v).strip() for v in (wardrobe, location, weather, twist)):
        compose_scene_context(
            wardrobe=str(wardrobe).strip() if wardrobe else None,
            location=str(location).strip() if location else None,
            weather=str(weather).strip() if weather else None,
            twist=str(twist).strip() if twist else None,
            data_dir=config.data_dir,
            assets_dir=config.assets_dir,
        )
    defaults: Dict[str, str] = dict(draft.get("defaults") or {}) if isinstance(draft.get("defaults"), dict) else {}
    if wardrobe and str(wardrobe).strip():
        defaults["wardrobe"] = str(wardrobe).strip()
    if location and str(location).strip():
        defaults["location"] = str(location).strip()
    if weather and str(weather).strip():
        defaults["weather"] = str(weather).strip()
    if twist and str(twist).strip():
        defaults["surreal_twist"] = str(twist).strip()
    if defaults:
        draft["defaults"] = defaults


def _lock_anchor_from_payload(config: Muse7Config, draft: Dict[str, Any], payload: Dict[str, Any]) -> None:
    slug = str(draft.get("slug") or _slugify_name(str(draft.get("name") or "creator-main")))
    draft["slug"] = slug
    src_path_raw = payload.get("anchor_source_path")
    if src_path_raw:
        ingest_res = ingest_self_photo(config, slug, Path(str(src_path_raw)))
        draft["anchor_status"] = ingest_res["anchor_status"]
        draft["anchor_image_relpath"] = ingest_res["anchor_image_relpath"]
    elif payload.get("defer_anchor") or "anchor_source_path" in payload:
        draft["anchor_status"] = "PENDING_ANCHOR"
        draft["anchor_image_relpath"] = None


def _merge_brief_fields(draft: Dict[str, Any], payload: Dict[str, Any]) -> None:
    for key in ("topic", "niche", "product", "offer", "cta", "genre"):
        if payload.get(key):
            draft[key] = _scrub_and_check_text(payload[key], key)
    if payload.get("platforms") is not None or payload.get("platform") is not None:
        draft["platforms"] = _normalize_platforms(payload.get("platforms", payload.get("platform")))


def _finalize_onboarding(
    config: Muse7Config,
    existing: Dict[str, Any],
    draft: Dict[str, Any],
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    if payload.get("confirm", True) is False:
        return _in_progress_payload(config, existing, draft, ONBOARDING_MAX_STEP)
    track = _safe_track(draft.get("creator_track"))
    active = existing.get("active_character")
    result: Dict[str, Any] = {
        "state": "COMPLETED",
        "current_step": ONBOARDING_MAX_STEP,
        "creator_track": track,
        "draft": draft,
        "next_card": None,
        "active_character": active,
    }
    if _track_needs_character_visual(track) and _visual_needs_character(draft.get("visual_mode")):
        if not draft.get("name"):
            raise ValueError("Cannot finalize onboarding without character 'name'")
        if not draft.get("slug"):
            draft["slug"] = _slugify_name(str(draft["name"]))
        if not draft.get("anchor_status"):
            draft["anchor_status"] = "PENDING_ANCHOR"
        profile = _build_profile_from_draft(draft)
        slug = str(profile["id"])
        prof_path = _save_character_profile(config, slug, profile)
        active = slug
        result["profile"] = profile
        result["profile_path"] = str(prof_path)
        result["active_character"] = slug
    state_doc = {
        "status": "COMPLETED",
        "current_step": ONBOARDING_MAX_STEP,
        "active_character": active,
        "draft": draft,
        "completed_at": now_iso(),
        "updated_at": now_iso(),
    }
    _write_onboarding_state(config, state_doc)
    return result


def apply_onboarding_step(
    config: Muse7Config,
    home_dir: Optional[Path],
    step: int,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    """Advance onboarding steps 1..3, persisting checkpointed draft state to onboarding.json."""
    if step not in (1, 2, 3):
        raise ValueError(f"Onboarding step must be 1..{ONBOARDING_MAX_STEP}, got {step!r}")
    if not isinstance(payload, dict):
        raise ValueError("Onboarding step payload must be a JSON object")

    eff_home = Path(home_dir).resolve() if home_dir is not None else Path.home().resolve()
    existing = _read_onboarding_state(config) or {}
    draft: Dict[str, Any] = dict(existing.get("draft") or {})

    if step == 1:
        track = _normalize_track(payload.get("creator_track") or draft.get("creator_track") or "ugc")
        draft["creator_track"] = track
        if "engine_mode" in payload or track == "komik_bersuara":
            engine_mode = str(payload.get("engine_mode") or draft.get("engine_mode") or "mix").strip()
            if engine_mode not in VALID_ENGINE_MODES:
                raise ValueError(f"Invalid engine_mode {engine_mode!r}; expected one of {VALID_ENGINE_MODES}")
            if track == "komik_bersuara":
                draft["engine_mode"] = engine_mode
        if "storyboard_tool" in payload or track == "komik_bersuara":
            storyboard_tool = str(
                payload.get("storyboard_tool") or draft.get("storyboard_tool") or "muse"
            ).strip()
            if storyboard_tool not in VALID_STORYBOARD_TOOLS:
                raise ValueError(
                    f"Invalid storyboard_tool {storyboard_tool!r}; expected one of {VALID_STORYBOARD_TOOLS}"
                )
            if track == "komik_bersuara":
                draft["storyboard_tool"] = storyboard_tool
        if track in TRACKS_SKIP_CHARACTER_VISUAL:
            draft.pop("visual_mode", None)
            if track == "remake_viral":
                draft["production_route"] = "real_footage_remix"
                draft["remake_fidelity"] = draft.get("remake_fidelity") or "concept_1to1"
        elif payload.get("visual_mode") or draft.get("visual_mode"):
            visual_mode = str(payload.get("visual_mode") or draft.get("visual_mode") or "").strip()
            allowed = _allowed_visual_modes(track)
            if visual_mode not in allowed:
                raise ValueError(f"Invalid visual_mode {visual_mode!r}; expected one of {allowed}")
            draft["visual_mode"] = visual_mode
        if payload.get("convert_legacy"):
            legacy = extract_legacy_soul_summary(eff_home, config.data_dir)
            if legacy.get("detected_name") and not draft.get("name"):
                draft["name"] = _scrub_and_check_text(legacy["detected_name"], "legacy.name", reject_unsafe=False)
            if legacy.get("detected_role") and not draft.get("role"):
                draft["role"] = _scrub_and_check_text(legacy["detected_role"], "legacy.role", reject_unsafe=False)
            if legacy.get("soul_excerpt"):
                draft["legacy_soul_excerpt"] = _scrub_and_check_text(
                    legacy["soul_excerpt"], "legacy.soul_excerpt", reject_unsafe=False
                )
        return _in_progress_payload(config, existing, draft, 2)

    track = _safe_track(draft.get("creator_track") or payload.get("creator_track") or "ugc")
    draft["creator_track"] = track

    if step == 2:
        if track == "remake_viral":
            _merge_brief_fields(draft, payload)
            src = payload.get("footage_source") or payload.get("source_kind")
            if src:
                key = str(src).strip().lower().replace("-", "_").replace(" ", "_")
                aliases = {
                    "youtube": "url",
                    "tiktok": "url",
                    "yt_dlp": "url",
                    "file": "local",
                    "folder": "local",
                    "pexels": "stock_broll",
                    "pixabay": "stock_broll",
                    "seedance": "ai_character_external",
                }
                key = aliases.get(key, key)
                if key not in VALID_REMAKE_FOOTAGE_SOURCES:
                    raise ValueError(
                        f"Invalid footage_source {src!r}; expected one of {VALID_REMAKE_FOOTAGE_SOURCES}"
                    )
                draft["footage_source"] = key
            for field in ("footage_url", "footage_path", "stock_query"):
                if payload.get(field):
                    draft[field] = _scrub_and_check_text(payload[field], field)
            if payload.get("production_route"):
                from studio.remake import resolve_production_route

                resolved = resolve_production_route(str(payload.get("production_route")))
                draft["production_route"] = resolved["route"]
            else:
                draft["production_route"] = draft.get("production_route") or "real_footage_remix"
            fid = payload.get("remake_fidelity") or payload.get("fidelity")
            if fid:
                key = str(fid).strip().lower().replace("-", "_").replace(" ", "_")
                aliases = {
                    "1to1": "concept_1to1",
                    "1_1": "concept_1to1",
                    "concept": "concept_1to1",
                    "loose": "loose_formula",
                    "formula": "loose_formula",
                    "remix": "loose_formula",
                }
                key = aliases.get(key, key)
                if key not in VALID_REMAKE_FIDELITY:
                    raise ValueError(
                        f"Invalid remake_fidelity {fid!r}; expected one of {VALID_REMAKE_FIDELITY}"
                    )
                draft["remake_fidelity"] = key
            else:
                draft["remake_fidelity"] = draft.get("remake_fidelity") or "concept_1to1"
            return _in_progress_payload(config, existing, draft, 3)

        if track == "clipper_sosmed":
            if payload.get("source") or payload.get("footage_url") or payload.get("footage_path"):
                raw_src = payload.get("source") or payload.get("footage_url") or payload.get("footage_path")
                draft["source"] = _scrub_and_check_text(raw_src, "source")
            if payload.get("clip_count") is not None:
                try:
                    count = int(payload.get("clip_count"))
                except (TypeError, ValueError) as exc:
                    raise ValueError("clip_count must be an integer") from exc
                if count < 1:
                    raise ValueError("clip_count must be >= 1")
                draft["clip_count"] = count
            if payload.get("clip_duration_sec") is not None:
                try:
                    dur = float(payload.get("clip_duration_sec"))
                except (TypeError, ValueError) as exc:
                    raise ValueError("clip_duration_sec must be a number") from exc
                if dur <= 0:
                    raise ValueError("clip_duration_sec must be positive")
                draft["clip_duration_sec"] = dur
            return _in_progress_payload(config, existing, draft, 3)

        allowed = _allowed_visual_modes(track)
        visual_mode = str(payload.get("visual_mode") or draft.get("visual_mode") or "").strip()
        if visual_mode not in allowed:
            raise ValueError(f"Step 2 requires visual_mode in {allowed}")
        draft["visual_mode"] = visual_mode
        if _visual_needs_character(visual_mode):
            _merge_character_identity(draft, payload)
            if not draft.get("name"):
                raise ValueError("Step 2 requires a non-empty character 'name'")
            _lock_anchor_from_payload(config, draft, payload)
            if not draft.get("anchor_status"):
                draft["anchor_status"] = "PENDING_ANCHOR"
        return _in_progress_payload(config, existing, draft, 3)

    # step == 3
    _merge_brief_fields(draft, payload)
    if track == "remake_viral":
        audio = payload.get("audio_style") or payload.get("audio")
        if audio:
            key = str(audio).strip().lower().replace("-", "_").replace(" ", "_")
            aliases = {
                "original": "original_audio",
                "native": "original_audio",
                "voiceover": "voiceover_duck",
                "vo": "voiceover_duck",
                "subs": "subs_only",
                "subtitle": "subs_only",
                "subtitles": "subs_only",
            }
            key = aliases.get(key, key)
            if key not in VALID_REMAKE_AUDIO_STYLES:
                raise ValueError(
                    f"Invalid audio_style {audio!r}; expected one of {VALID_REMAKE_AUDIO_STYLES}"
                )
            draft["audio_style"] = key
        return _finalize_onboarding(config, existing, draft, payload)

    if track == "clipper_sosmed":
        pack = payload.get("packaging")
        if pack is not None and str(pack).strip():
            key = str(pack).strip().lower().replace("-", "_").replace(" ", "_")
            aliases = {"no_packaging": "none", "raw": "none", "stagec": "stage_c"}
            key = aliases.get(key, key)
            if key not in VALID_CLIPPER_PACKAGING:
                raise ValueError(
                    f"Invalid packaging {pack!r}; expected one of {VALID_CLIPPER_PACKAGING}"
                )
            draft["packaging"] = key
        else:
            draft["packaging"] = draft.get("packaging") or "stage_c"
        draft["draft_only"] = True
        return _finalize_onboarding(config, existing, draft, payload)

    if track == "komik_bersuara":
        if "engine_mode" in payload or not draft.get("engine_mode"):
            engine_mode = str(payload.get("engine_mode") or draft.get("engine_mode") or "mix").strip()
            if engine_mode not in VALID_ENGINE_MODES:
                raise ValueError(f"Invalid engine_mode {engine_mode!r}; expected one of {VALID_ENGINE_MODES}")
            draft["engine_mode"] = engine_mode
        if "storyboard_tool" in payload or not draft.get("storyboard_tool"):
            storyboard_tool = str(
                payload.get("storyboard_tool") or draft.get("storyboard_tool") or "muse"
            ).strip()
            if storyboard_tool not in VALID_STORYBOARD_TOOLS:
                raise ValueError(
                    f"Invalid storyboard_tool {storyboard_tool!r}; expected one of {VALID_STORYBOARD_TOOLS}"
                )
            draft["storyboard_tool"] = storyboard_tool
        if payload.get("voice_style") or (isinstance(payload.get("persona"), dict) and payload["persona"].get("voice_style")):
            _merge_character_identity(draft, payload)
        return _finalize_onboarding(config, existing, draft, payload)

    _merge_scene_defaults(config, draft, payload)
    return _finalize_onboarding(config, existing, draft, payload)


def quick_roll_character(
    config: Muse7Config,
    archetype: str,
    name: str,
    visual_mode: str = "photorealistic_fictional",
    slug: Optional[str] = None,
    wardrobe: Optional[str] = None,
    location: Optional[str] = None,
    weather: Optional[str] = None,
) -> Dict[str, Any]:
    """Create and activate a ready-to-shoot character profile in one turn from a starter archetype."""
    clean_arch = str(archetype or "").strip().lower()
    if clean_arch not in STARTER_ARCHETYPES:
        raise ValueError(
            f"Unknown quick-roll archetype {archetype!r}; choose from {tuple(STARTER_ARCHETYPES.keys())}"
        )
    if visual_mode not in VALID_VISUAL_MODES:
        raise ValueError(f"Invalid visual_mode {visual_mode!r}; expected one of {VALID_VISUAL_MODES}")

    clean_name = _scrub_and_check_text(name, "name")
    if not clean_name:
        raise ValueError("Quick-roll requires a non-empty character name")

    eff_slug = str(slug).strip() if slug else _slugify_name(clean_name)
    if not SAFE_CHARACTER_SLUG_RE.match(eff_slug):
        raise ValueError(f"Invalid character slug {eff_slug!r}")

    template = STARTER_ARCHETYPES[clean_arch]
    defaults = dict(template["defaults"])
    if wardrobe is not None and str(wardrobe).strip():
        defaults["wardrobe"] = str(wardrobe).strip()
    if location is not None and str(location).strip():
        defaults["location"] = str(location).strip()
    if weather is not None and str(weather).strip():
        defaults["weather"] = str(weather).strip()

    compose_scene_context(
        wardrobe=defaults.get("wardrobe"),
        location=defaults.get("location"),
        weather=defaults.get("weather"),
        data_dir=config.data_dir,
        assets_dir=config.assets_dir,
    )

    anchor_tokens = str(template["anchor_tokens"])
    if visual_mode == "self_photo":
        anchor_tokens = "creator self portrait reference, consistent facial identity and proportions"
    elif visual_mode == "anime" and "anime" not in anchor_tokens.lower():
        anchor_tokens = f"cel-shaded anime character design, {anchor_tokens}"

    draft = {
        "slug": eff_slug,
        "name": clean_name,
        "visual_mode": visual_mode,
        "tagline": str(template["tagline"]),
        "role": str(template["role"]),
        "anchor_tokens": anchor_tokens,
        "wardrobe_tokens": list(template["wardrobe_tokens"]),
        "expression_range": list(template["expression_range"]),
        "absence_lock": str(template["absence_lock"]),
        "persona": dict(template["persona"]),
        "defaults": defaults,
        "anchor_status": "PENDING_ANCHOR",
        "anchor_image_relpath": None,
    }
    profile = _build_profile_from_draft(draft)
    profile["archetype"] = clean_arch
    prof_path = _save_character_profile(config, eff_slug, profile)

    state_doc = {
        "status": "COMPLETED",
        "current_step": ONBOARDING_MAX_STEP,
        "active_character": eff_slug,
        "draft": draft,
        "completed_at": now_iso(),
        "updated_at": now_iso(),
    }
    _write_onboarding_state(config, state_doc)

    return {
        "state": "COMPLETED",
        "archetype": clean_arch,
        "active_character": eff_slug,
        "profile": profile,
        "profile_path": str(prof_path),
    }


def _detect_image_format(raw: bytes) -> str:
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    raise ValueError("Unsupported image format; magic bytes must be JPEG, PNG, or WebP")


def _strip_jpeg_metadata(data: bytes) -> bytes:
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("Invalid JPEG header")
    out = bytearray(b"\xff\xd8")
    pos = 2
    n = len(data)
    while pos < n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            out.extend(b"\xff\xd9")
            break
        if marker == 0xDA:
            out.extend(b"\xff\xda")
            out.extend(data[pos:])
            break
        if marker == 0x00 or (0xD0 <= marker <= 0xD8):
            out.extend(bytes((0xFF, marker)))
            continue
        if pos + 2 > n:
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            raise ValueError("Corrupt JPEG segment length")
        # Strip APP1..APP15 (EXIF/XMP/ICC/IPTC) and COM comments; keep APP0 (JFIF) and image tables
        if not ((0xE1 <= marker <= 0xEF) or marker == 0xFE):
            out.extend(bytes((0xFF, marker)))
            out.extend(data[pos : pos + seg_len])
        pos += seg_len
    return bytes(out)


def _strip_png_metadata(data: bytes) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    if not data.startswith(sig):
        raise ValueError("Invalid PNG header")
    keep_chunks = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"sRGB"}
    out = bytearray(sig)
    pos = 8
    n = len(data)
    saw_ihdr = False
    saw_iend = False
    while pos + 12 <= n:
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_end = pos + 12 + length
        if chunk_end > n:
            raise ValueError("Corrupt PNG chunk length")
        if ctype == b"IHDR":
            saw_ihdr = True
        if ctype == b"IEND":
            saw_iend = True
        if ctype in keep_chunks:
            out.extend(data[pos:chunk_end])
        pos = chunk_end
        if ctype == b"IEND":
            break
    if not (saw_ihdr and saw_iend):
        raise ValueError("Incomplete PNG structure")
    return bytes(out)


def _strip_webp_metadata(data: bytes) -> bytes:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("Invalid WebP RIFF header")
    drop_chunks = {b"EXIF", b"XMP ", b"ICCP"}
    kept = bytearray()
    pos = 12
    n = len(data)
    while pos + 8 <= n:
        fourcc = data[pos : pos + 4]
        csize = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        payload_start = pos + 8
        payload_end = payload_start + csize
        if payload_end > n:
            raise ValueError("Corrupt WebP chunk length")
        pad = csize & 1
        next_pos = payload_end + pad
        if fourcc not in drop_chunks:
            payload = bytearray(data[payload_start:payload_end])
            if fourcc == b"VP8X" and len(payload) >= 1:
                # Clear ICCP (0x20), EXIF (0x08), XMP (0x04) flags in VP8X header
                payload[0] = payload[0] & (~0x2C & 0xFF)
            kept.extend(fourcc)
            kept.extend(struct.pack("<I", len(payload)))
            kept.extend(payload)
            if len(payload) & 1:
                kept.append(0)
        pos = next_pos
    riff_size = 4 + len(kept)
    return b"RIFF" + struct.pack("<I", riff_size) + b"WEBP" + bytes(kept)


def _strip_metadata_pure_python(raw: bytes, ext: str) -> bytes:
    if ext == "jpg":
        return _strip_jpeg_metadata(raw)
    if ext == "png":
        return _strip_png_metadata(raw)
    if ext == "webp":
        return _strip_webp_metadata(raw)
    raise ValueError(f"Unsupported image extension {ext!r}")


def _atomic_write_private_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def ingest_self_photo(config: Muse7Config, slug: str, source_path: Path) -> Dict[str, Any]:
    """Validate magic bytes, strip EXIF/GPS metadata, enforce <=5 MiB, and lock S00 portrait."""
    clean_slug = str(slug or "").strip()
    if not SAFE_CHARACTER_SLUG_RE.match(clean_slug):
        raise ValueError(f"Invalid character slug {slug!r}")

    src = Path(source_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Source photo not found: {src}")

    raw_bytes = src.read_bytes()
    ext = _detect_image_format(raw_bytes)
    processed: Optional[bytes] = None

    config.ensure_runtime_dirs()
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        with tempfile.TemporaryDirectory(dir=config.tmp_dir, prefix="s00_ingest_") as scratch:
            scratch_in = Path(scratch) / f"in.{ext}"
            scratch_out = Path(scratch) / f"out.{ext}"
            scratch_in.write_bytes(raw_bytes)
            cmd = [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(scratch_in),
                "-map_metadata",
                "-1",
                "-vf",
                "scale='min(1536,iw)':'min(1536,ih)':force_original_aspect_ratio=decrease",
                str(scratch_out),
            ]
            try:
                res = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=30,
                )
                if res.returncode == 0 and scratch_out.is_file() and scratch_out.stat().st_size > 0:
                    candidate = scratch_out.read_bytes()
                    if _detect_image_format(candidate) == ext:
                        processed = _strip_metadata_pure_python(candidate, ext)
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                _LOGGER.debug("FFmpeg photo strip fallback triggered: %s", exc)
                processed = None

    if processed is None:
        processed = _strip_metadata_pure_python(raw_bytes, ext)

    if len(processed) > MAX_PHOTO_BYTES:
        raise ValueError(
            f"Processed self_photo ({len(processed)} B) exceeds {MAX_PHOTO_BYTES} B limit"
        )

    char_dir = _safe_child(config.characters_dir, clean_slug)
    char_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(char_dir, 0o700)

    rel_name = f"s00.{ext}"
    dest = _safe_child(char_dir, rel_name)
    _atomic_write_private_bytes(dest, processed)

    prof_path = _safe_child(char_dir, "profile.json")
    if prof_path.is_file():
        profile = json.loads(prof_path.read_text(encoding="utf-8"))
        if isinstance(profile, dict):
            profile["anchor_status"] = "LOCKED"
            profile["anchor_image_relpath"] = rel_name
            atomic_write_json(prof_path, profile)

    return {
        "ok": True,
        "slug": clean_slug,
        "anchor_status": "LOCKED",
        "anchor_image_relpath": rel_name,
        "anchor_path": str(dest),
        "bytes": len(processed),
    }


def skip_onboarding(config: Muse7Config) -> Dict[str, Any]:
    """Mark onboarding status as DEFERRED atomically so routine updates stay quiet."""
    existing = _read_onboarding_state(config) or {}
    state_doc = {
        "status": "DEFERRED",
        "current_step": int(existing.get("current_step") or 1),
        "active_character": existing.get("active_character"),
        "draft": existing.get("draft") if isinstance(existing.get("draft"), dict) else {},
        "updated_at": now_iso(),
    }
    _write_onboarding_state(config, state_doc)
    return {
        "state": "DEFERRED",
        "open_wizard": False,
        "summary_line": "Onboarding skipped (DEFERRED). Run `muse7agency onboard --step 1` anytime.",
    }


def _list_user_characters(
    config: Muse7Config, active_character: Optional[str] = None
) -> List[Dict[str, Any]]:
    chars_root = config.characters_dir
    if not chars_root.is_dir():
        return []
    items: List[Dict[str, Any]] = []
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
        if not isinstance(raw, dict):
            continue
        slug = str(raw.get("id") or entry.name)
        items.append(
            {
                "slug": slug,
                "name": str(raw.get("name") or slug),
                "visual_mode": str(raw.get("visual_mode") or "photorealistic_fictional"),
                "anchor_status": str(raw.get("anchor_status") or "PENDING_ANCHOR"),
                "active": bool(active_character and slug == active_character),
            }
        )
    return items


def build_ugc_hub(config: Muse7Config, home_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Return /ugc Creator Hub payload: launch onboarding if incomplete, else return menu."""
    state_payload = check_onboarding_state(config, home_dir=home_dir)
    status = str(state_payload.get("state") or "").upper()
    if status in ("NEW", "LEGACY_DETECTED", "IN_PROGRESS"):
        return {
            "trigger": "/ugc",
            "action": "onboarding",
            "state": status,
            "onboarding": state_payload,
        }

    active_char = state_payload.get("active_character")
    characters = _list_user_characters(config, active_character=active_char)
    menu_options = [
        {
            "id": "1",
            "label": "[1] Buat video UGC baru",
            "command": 'muse7agency studio brief --prompt "..." --json',
        },
        {
            "id": "2",
            "label": "[2] Setup / tambah karakter (/ugc setup)",
            "command": "muse7agency ugc setup --json",
        },
        {
            "id": "3",
            "label": "[3] Acak ide baju/lokasi/cuaca/surealis (/ugc wild)",
            "command": "muse7agency ugc wild --json",
        },
        {
            "id": "4",
            "label": "[4] Backup & pindah akun (/ugc backup)",
            "command": "muse7agency ugc backup --json",
        },
        {
            "id": "5",
            "label": "[5] Adjust View (Semua Sisi Karakter)",
            "command": "muse7agency ugc adjustview --json",
        },
        {
            "id": "6",
            "label": "[6] Test Review (Uji Video, Ide & Affiliate)",
            "command": "muse7agency ugc testreview --json",
        },
        {
            "id": "7",
            "label": "[7] Animasi manhwa/manga bersuara (skill muse7_manhwa_comic)",
            "command": "muse7agency onboard --step 1 --json",
        },
    ]
    return {
        "trigger": "/ugc",
        "action": "menu",
        "state": status,
        "active_character": active_char,
        "characters_count": len(characters),
        "characters": characters,
        "menu_options": menu_options,
    }


def build_ugc_setup_entry(config: Muse7Config, home_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Return Step 1 RPG card, Quick-Roll options, and existing characters for /ugc setup."""
    state_payload = check_onboarding_state(config, home_dir=home_dir)
    active_char = state_payload.get("active_character")
    existing_chars = _list_user_characters(config, active_character=active_char)
    setup_draft = {"creator_track": "ugc"}
    return {
        "trigger": "/ugc setup",
        "action": "setup",
        "onboarding_state": state_payload.get("state"),
        "active_character": active_char,
        "current_step": 2,
        "card": _build_step_card(2, setup_draft),
        "visual_modes": list(UGC_VISUAL_MODES),
        "quick_roll_archetypes": _archetype_summaries(),
        "existing_characters": existing_chars,
        "existing_characters_count": len(existing_chars),
        "open_wizard": True,
        "ask_character_visual": True,
    }


def build_clipper_sosmed_hub(config: Muse7Config, home_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Return /clip + /sosmed first-class hub: EDL clipper wired to 7-platform drafts."""
    from studio.trend import STAGE_C_CLIP_NOTES
    from tools.social_ops import A5_NOTE, ALL_PLATFORMS

    from studio.edl_clipper import evaluate_clipper_gates

    state_payload = check_onboarding_state(config, home_dir=home_dir)
    creative_gates = evaluate_clipper_gates(source_title="clip")
    return {
        "trigger": "/clip",
        "action": "menu",
        "onboarding_state": state_payload.get("state"),
        "clip_command": "muse7agency studio clip --source <video> [--transcript <file>] --top-k 3 --json",
        "extract_command": "muse7agency studio clip --source <video> --extract --aspect 9:16 --json",
        "packaging": "TrendRadar Stage C on by default (dead-air trim, static push-in, hook/subs, natural audio); --no-packaging to opt out",
        "sosmed_command": 'muse7agency sosmed distro --text "..." --enqueue --json',
        "platforms": list(ALL_PLATFORMS),
        "a5": A5_NOTE,
        "stage_c_notes": dict(STAGE_C_CLIP_NOTES),
        "copy_policy": "drafts only; human approves and posts",
        "skip_character_visual": True,
        "skip_s00": True,
        "creative_gates": creative_gates,
        "ugc_reviewtest": creative_gates["ugc_reviewtest"],
        "egm_brainstorm": creative_gates["egm_brainstorm"],
        "egm_review": creative_gates["egm_review"],
        "preserve_raw_delivery": True,
    }
