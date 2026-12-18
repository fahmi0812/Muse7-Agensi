"""2-phase S00 hub-and-spoke HostSyscallBatch planner, QA-13 sanitizer, and external prompt exporter."""
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import load_config
from core.taint_guard import TaintGuard
from studio.contracts import HostSyscallBatch, HostSyscallItem
from studio.episodes import atomic_write_json, resolve_safe_path
from studio.presets import LIKENESS_RE, TRADEMARK_IP_RE, _safe_child, load_preset

_DOUBLE_QUOTE_RE = re.compile(r'"[^"\n]*"')
_SINGLE_QUOTE_RE = re.compile(r"(?:^|[\s(\[{])'[^'\n]*'(?=$|[\s.,!?;:)\]}])")


def sanitize_visual_prompt(text: str) -> str:
    """Enforce QA-10/QA-12/QA-13 safety: scrub injections/secrets, strip quoted speech, likeness, and trademarks."""
    guard = TaintGuard()
    cleaned, _ = guard.scrub_untrusted_text(str(text or ""))
    cleaned = _DOUBLE_QUOTE_RE.sub("", cleaned)
    cleaned = _SINGLE_QUOTE_RE.sub(" ", cleaned)
    cleaned = LIKENESS_RE.sub("stylized fictional character", cleaned)
    cleaned = TRADEMARK_IP_RE.sub("stylized animated visual", cleaned)
    return " ".join(cleaned.split()).strip()


def select_hero_spoke_indices(num_scenes: int) -> List[int]:
    """Select up to 3 hero spoke scene indices [0, N//2, N-1] deduplicated in ascending order."""
    if num_scenes <= 0:
        return []
    raw = [0, num_scenes // 2, num_scenes - 1]
    seen = set()
    out: List[int] = []
    for idx in raw:
        if 0 <= idx < num_scenes and idx not in seen:
            seen.add(idx)
            out.append(idx)
    return out


def _summarize_anatomy_for_s00(anatomy_traits: Any) -> str:
    if not isinstance(anatomy_traits, dict):
        return ""
    bits: List[str] = []
    if anatomy_traits.get("visual_age"):
        bits.append(str(anatomy_traits["visual_age"]))
    if anatomy_traits.get("height_cm"):
        bits.append(f"{anatomy_traits['height_cm']}cm tall")
    if anatomy_traits.get("body_build"):
        bits.append(str(anatomy_traits["body_build"]))
    if anatomy_traits.get("face_shape"):
        bits.append(f"{anatomy_traits['face_shape']} face")
    if anatomy_traits.get("eye_shape"):
        bits.append(f"{anatomy_traits['eye_shape']} eyes")
    hair_bits = [
        str(anatomy_traits[k])
        for k in ("hair_overall", "hair_front", "hair_side", "hair_back")
        if anatomy_traits.get(k)
    ]
    if hair_bits:
        bits.append(" ".join(hair_bits))
    if anatomy_traits.get("distinctive_features"):
        bits.append(str(anatomy_traits["distinctive_features"]))
    return ", ".join(b for b in bits if b)


def _resolve_locked_anchor(
    char_data: Optional[Dict[str, Any]],
    char_id: Optional[str],
    data_dir: Optional[Path] = None,
) -> tuple:
    if not isinstance(char_data, dict):
        return None, None
    if str(char_data.get("anchor_status") or "").strip().upper() != "LOCKED":
        return None, None
    rel = str(char_data.get("anchor_image_relpath") or "").strip()
    slug = str(char_data.get("id") or char_id or "").strip()
    if not rel or not slug:
        return None, None
    eff_data_dir = Path(data_dir).resolve() if data_dir is not None else load_config().data_dir.resolve()
    try:
        char_dir = _safe_child(eff_data_dir / "characters", slug)
        anchor_file = _safe_child(char_dir, rel)
    except ValueError:
        return None, None
    if not anchor_file.is_file():
        return None, None
    hint = (
        "Locked S00 portrait available at anchor_image_path; reuse directly if host media.generate_image "
        "supports local file reference, otherwise generate S00 from anchor_tokens text and pass snapshot_id to phase-2 spokes."
    )
    return str(anchor_file), hint


def _build_s00_prompt(episode: Dict[str, Any], style_data: Dict[str, Any], char_data: Optional[Dict[str, Any]]) -> str:
    parts = [
        "Master character and palette reference sheet (no text, no speech bubbles), neutral studio lighting",
        str(style_data.get("prompt_modifier") or ""),
    ]
    if char_data:
        parts.append(str(char_data.get("anchor_tokens") or char_data.get("base_appearance") or ""))
        anatomy_summary = _summarize_anatomy_for_s00(char_data.get("anatomy_traits"))
        if anatomy_summary:
            parts.append(anatomy_summary)
        if char_data.get("source") != "user_overlay":
            wardrobe = char_data.get("wardrobe_tokens")
            if isinstance(wardrobe, list) and wardrobe:
                parts.append(str(wardrobe[0]))
        if char_data.get("absence_lock"):
            parts.append(str(char_data.get("absence_lock")))
    parts.append(f"{episode.get('aspect_ratio') or '9:16'} composition")
    return sanitize_visual_prompt(", ".join(p for p in parts if p))


def compile_host_syscall_batch(
    episode: Dict[str, Any],
    episode_dir: Path,
    assets_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> HostSyscallBatch:
    """Build a <=4-call 2-phase HostSyscallBatch anchored to S00 and persist host_syscall_batch.json."""
    ep_id = str(episode["episode_id"])
    ep_dir = Path(episode_dir).resolve()
    assets_out_dir = resolve_safe_path(ep_dir, "assets")
    assets_out_dir.mkdir(parents=True, exist_ok=True)
    batch_file = resolve_safe_path(ep_dir, "host_syscall_batch.json")

    style_data = load_preset(str(episode["style_preset"]), assets_dir=assets_dir, expected_kind="style")
    char_id = episode.get("character_preset")
    char_data = (
        load_preset(
            str(char_id),
            assets_dir=assets_dir,
            expected_kind="character",
            data_dir=data_dir,
        )
        if char_id
        else None
    )
    anchor_image_path, anchor_reuse_hint = _resolve_locked_anchor(
        char_data,
        str(char_id) if char_id else None,
        data_dir=data_dir,
    )
    aspect_ratio = str(episode.get("aspect_ratio") or "9:16")
    neg_prompt = sanitize_visual_prompt(
        ", ".join(
            p
            for p in (
                str(style_data.get("negative_prompt") or ""),
                str(char_data.get("negative_prompt") or "") if char_data else "",
                "text overlays, speech bubbles, watermark",
            )
            if p
        )
    )

    scenes: List[Dict[str, Any]] = list(episode.get("scenes") or [])
    hero_indices = set(select_hero_spoke_indices(len(scenes)))

    items: List[HostSyscallItem] = [
        HostSyscallItem(
            call_index=1,
            phase=1,
            tool="media.generate_image",
            target_id="S00",
            role="anchor",
            depends_on=None,
            prompt=_build_s00_prompt(episode, style_data, char_data),
            negative_prompt=neg_prompt,
            aspect_ratio=aspect_ratio,
            output_path=str((assets_out_dir / "S00.webp").resolve()),
        )
    ]

    fallback_scenes: List[str] = []
    call_idx = 2
    for idx, sc in enumerate(scenes):
        sid = str(sc["scene_id"])
        if idx in hero_indices and len(items) < 4:
            sc["visual_source"] = "host_image"
            raw_v = str(sc.get("visual_prompt") or "")
            spoke_prompt = sanitize_visual_prompt(
                f"{raw_v}, consistent character and palette with S00 anchor, no on-screen text"
            )
            items.append(
                HostSyscallItem(
                    call_index=call_idx,
                    phase=2,
                    tool="media.generate_image",
                    target_id=sid,
                    role="hero_spoke",
                    depends_on="S00",
                    prompt=spoke_prompt,
                    negative_prompt=neg_prompt,
                    aspect_ratio=aspect_ratio,
                    output_path=str((assets_out_dir / f"{sid}.webp").resolve()),
                )
            )
            call_idx += 1
        else:
            sc["visual_source"] = "local_card"
            fallback_scenes.append(sid)

    resume_cmd = f"muse7agency studio step --episode {ep_id} --reconcile-fallback --json"
    instructions = (
        "Phase 1: Call media.generate_image for S00 and save the output .webp to items[0].output_path. "
        "Phase 2: In the same turn, call media.generate_image for each phase-2 spoke passing S00's returned "
        "snapshot_id directly (1-hop), save each .webp to its output_path, then run resume_command. "
        "Never call media.generate_video (403 locked). If any spoke is refused, do not retry; resume_command "
        "automatically falls back to a styled local_card."
    )
    if anchor_image_path:
        instructions = (
            f"Locked S00 portrait available at {anchor_image_path}. If host media.generate_image supports local "
            "file reference, pass anchor_image_path directly for phase-2 spokes; otherwise follow Phase 1 S00 "
            "generation using items[0].prompt (anchor_tokens fallback). " + instructions
        )

    batch = HostSyscallBatch(
        schema_version="1.0",
        batch_id=f"batch_{ep_id}",
        episode_id=ep_id,
        batch_path=str(batch_file.resolve()),
        max_calls=4,
        items=items,
        card_fallback_scenes=fallback_scenes,
        resume_command=resume_cmd,
        instructions=instructions,
        anchor_image_path=anchor_image_path,
        anchor_reuse_hint=anchor_reuse_hint,
    )
    atomic_write_json(batch_file, batch.to_dict())
    return batch


def export_external_prompts(
    episode: Dict[str, Any],
    episode_dir: Path,
    assets_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> Path:
    """Export sanitized prompts for S00 and all scenes to prompts_external.json."""
    ep_dir = Path(episode_dir).resolve()
    out_path = resolve_safe_path(ep_dir, "prompts_external.json")
    style_data = load_preset(str(episode["style_preset"]), assets_dir=assets_dir, expected_kind="style")
    char_id = episode.get("character_preset")
    char_data = (
        load_preset(
            str(char_id),
            assets_dir=assets_dir,
            expected_kind="character",
            data_dir=data_dir,
        )
        if char_id
        else None
    )
    anchor_image_path, anchor_reuse_hint = _resolve_locked_anchor(
        char_data,
        str(char_id) if char_id else None,
        data_dir=data_dir,
    )
    neg = sanitize_visual_prompt(str(style_data.get("negative_prompt") or ""))

    s00_entry: Dict[str, Any] = {
        "target_id": "S00",
        "prompt": _build_s00_prompt(episode, style_data, char_data),
        "negative_prompt": neg,
    }
    if anchor_image_path:
        s00_entry["anchor_image_path"] = anchor_image_path
        s00_entry["anchor_reuse_hint"] = anchor_reuse_hint

    payload: Dict[str, Any] = {
        "episode_id": str(episode["episode_id"]),
        "aspect_ratio": str(episode["aspect_ratio"]),
        "style_preset": str(episode["style_preset"]),
        "s00_anchor": s00_entry,
        "scenes": [
            {
                "scene_id": str(sc["scene_id"]),
                "visual_source": str(sc.get("visual_source") or "local_card"),
                "prompt": sanitize_visual_prompt(str(sc.get("visual_prompt") or "")),
                "negative_prompt": neg,
                "card_headline": str(sc.get("card_headline") or ""),
                "card_subtext": str(sc.get("card_subtext") or ""),
            }
            for sc in (episode.get("scenes") or [])
        ],
    }
    atomic_write_json(out_path, payload)
    return out_path
