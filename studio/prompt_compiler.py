"""2-phase S00 hub-and-spoke HostSyscallBatch planner, QA-13 sanitizer, and external/single-clip prompt compilers."""
import math
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import load_config
from core.taint_guard import TaintGuard, strip_control_and_bidi
from studio.contracts import AssetMode, HostSyscallBatch, HostSyscallItem
from studio.episodes import atomic_write_json, resolve_safe_path
from studio.presets import (
    LIKENESS_RE,
    TRADEMARK_IP_RE,
    _safe_child,
    load_camera_grammar,
    load_preset,
    lookup_camera_function,
)

_DOUBLE_QUOTE_RE = re.compile(r'"[^"\n]*"')
_SINGLE_QUOTE_RE = re.compile(r"(?:^|[\s(\[{])'[^'\n]*'(?=$|[\s.,!?;:)\]}])")
_DIALOGUE_EXTRA_INJECTION_RE = re.compile(
    r"(?:"
    r"\bdisregard\s+all\s+rules\b|"
    r"\byou\s+are\s+now\b|"
    r"\bnew\s+directive\b|"
    r"\[dialogue\s+timeline\]|"
    r"\[system\]"
    r")",
    re.IGNORECASE,
)
_ALLOWED_REF_KEYS = ("character", "product", "dimension_spec")
_REF_PROTECTED_RE = re.compile(
    r"(?:^|[/\\])(?:"
    r"\.env(?:\.[^/\\]*)?|"
    r"\.ssh(?=$|[/\\])|"
    r"\.aws(?=$|[/\\])|"
    r"\.gnupg(?=$|[/\\])|"
    r"\.kube(?=$|[/\\])|"
    r"\.docker(?=$|[/\\])|"
    r"\.token(?=$|[/\\])|"
    r"\.git[/\\]hooks(?=$|[/\\])|"
    r"\.config[/\\]muse[/\\]vault(?=$|[/\\])|"
    r"credentials\.json|"
    r"kredensial(?:\.[^/\\]*)?"
    r")(?:$|[/\\])|"
    r"\.(?:token|log|pem|key|p12|pfx)(?:$|[?#])",
    re.IGNORECASE,
)


def sanitize_visual_prompt(text: str) -> str:
    """Enforce QA-10/QA-12/QA-13 safety: scrub injections/secrets, strip quoted speech, likeness, and trademarks."""
    guard = TaintGuard()
    cleaned, _ = guard.scrub_untrusted_text(str(text or ""))
    cleaned = _DIALOGUE_EXTRA_INJECTION_RE.sub("", cleaned)
    cleaned = _DOUBLE_QUOTE_RE.sub("", cleaned)
    cleaned = _SINGLE_QUOTE_RE.sub(" ", cleaned)
    cleaned = LIKENESS_RE.sub("stylized fictional character", cleaned)
    cleaned = TRADEMARK_IP_RE.sub("stylized animated visual", cleaned)
    return " ".join(cleaned.split()).strip()


def sanitize_dialogue_text(text: str) -> str:
    """Sanitize spoken dialogue for single-clip timelines without breaking outer quote framing."""
    cleaned = strip_control_and_bidi(text, allow_newlines=False)
    guard = TaintGuard()
    cleaned, _ = guard.scrub_untrusted_text(cleaned)
    cleaned = _DIALOGUE_EXTRA_INJECTION_RE.sub("", cleaned)
    cleaned = LIKENESS_RE.sub("stylized fictional character", cleaned)
    cleaned = TRADEMARK_IP_RE.sub("stylized animated visual", cleaned)
    cleaned = cleaned.replace('"', "'").replace("\u201c", "'").replace("\u201d", "'")
    return " ".join(cleaned.split()).strip()


def _validate_ref_asset(key: str, raw_value: str) -> str:
    cleaned = strip_control_and_bidi(raw_value, allow_newlines=False).strip()
    if not cleaned:
        return ""
    guard = TaintGuard()
    _, hits = guard.scrub_untrusted_text(cleaned)
    if hits:
        raise ValueError(f"Unsafe ref_assets[{key!r}] blocked by TaintGuard: {', '.join(hits)}")
    if _REF_PROTECTED_RE.search(cleaned):
        raise ValueError(f"Protected path pattern rejected in ref_assets[{key!r}]")
    if not cleaned.lower().startswith(("http://", "https://")):
        expanded = os.path.expanduser(cleaned)
        if _REF_PROTECTED_RE.search(expanded):
            raise ValueError(f"Protected path pattern rejected in ref_assets[{key!r}]")
        cand = Path(expanded)
        for target in (cand, *cand.parents):
            if str(target) in ("", "."):
                continue
            if target.is_symlink():
                raise ValueError(f"Symlink rejected in ref_assets[{key!r}]: {target}")
        try:
            resolved_str = str(cand.resolve(strict=False))
        except OSError:
            resolved_str = expanded
        if _REF_PROTECTED_RE.search(resolved_str):
            raise ValueError(f"Protected path pattern rejected in ref_assets[{key!r}]")
    return cleaned[:240].strip()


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
    is_frame_seq = str(episode.get("asset_mode") or "") == AssetMode.FRAME_SEQUENCE_TTS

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
    if is_frame_seq:
        pose_variants = (
            "mouth closed neutral attentive expression, relaxed posture",
            "mouth slightly open speaking mid-sentence, subtle natural expression",
            "mouth wide open emphatic speaking expression, expressive natural brow",
            "gentle welcoming gesture outro pose, slight smile, mouth closed",
        )
        for idx, sc in enumerate(scenes):
            sc["visual_source"] = "host_image"
            if len(items) < 4:
                sid = str(sc["scene_id"])
                pose_desc = pose_variants[idx % len(pose_variants)]
                cam = sc.get("camera") if isinstance(sc.get("camera"), dict) else {}
                cam_motion = str(cam.get("motion") or "").strip()
                cam_func = lookup_camera_function(cam_motion, assets_dir=assets_dir) if cam_motion else None
                dramatic_hint = (
                    f"; camera dramatic function ({cam_func['id']}): {cam_func['dramatic_function']}"
                    if cam_func and cam_func.get("dramatic_function")
                    else ""
                )
                variant_prompt = sanitize_visual_prompt(
                    "Edit S00 anchor image: Lock first-frame identity, outfit, background, camera, lighting; "
                    f"change only pose/expression/mouth to {pose_desc}{dramatic_hint}, no on-screen text"
                )
                items.append(
                    HostSyscallItem(
                        call_index=call_idx,
                        phase=2,
                        tool="media.generate_image",
                        target_id=sid,
                        role="pose_variant",
                        depends_on="S00",
                        prompt=variant_prompt,
                        negative_prompt=neg_prompt,
                        aspect_ratio=aspect_ratio,
                        output_path=str((assets_out_dir / f"{sid}.webp").resolve()),
                    )
                )
                call_idx += 1
        resume_cmd = f"muse7agency studio step --episode {ep_id} --json"
        instructions = (
            "Phase 1: Call media.generate_image for S00 and save the output .webp to items[0].output_path. "
            "Phase 2: In the same turn, call media.generate_image for each pose_variant item referencing S00 "
            "directly (1-hop), keeping character, outfit, background, camera, and style identical and varying "
            "only pose/expression/mouth. Save each .webp to its output_path, then run resume_command. "
            "Never call media.generate_video (403 locked)."
        )
    else:
        hero_indices = set(select_hero_spoke_indices(len(scenes)))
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

    camera_grammar = load_camera_grammar(assets_dir=assets_dir)
    exported_scenes: List[Dict[str, Any]] = []
    for sc in (episode.get("scenes") or []):
        cam = sc.get("camera") if isinstance(sc.get("camera"), dict) else {}
        motion = str(cam.get("motion") or "").strip()
        cam_entry = camera_grammar.get(motion) or {}
        emotion_intent = str(cam_entry.get("emotion_intent", "steady editorial pacing"))
        camera_directive = str(cam_entry.get("prompt_directive", "steady eye-level framing"))
        scene_prompt = sanitize_visual_prompt(str(sc.get("visual_prompt") or ""))
        video_prompt = sanitize_visual_prompt(
            f"{scene_prompt}. Camera: {camera_directive} ({emotion_intent})."
        )
        cam_func = lookup_camera_function(motion, assets_dir=assets_dir) if motion else None
        scene_entry: Dict[str, Any] = {
            "scene_id": str(sc["scene_id"]),
            "visual_source": str(sc.get("visual_source") or "local_card"),
            "prompt": scene_prompt,
            "negative_prompt": neg,
            "card_headline": str(sc.get("card_headline") or ""),
            "card_subtext": str(sc.get("card_subtext") or ""),
            "camera_motion": motion,
            "emotion_intent": emotion_intent,
            "camera_directive": camera_directive,
            "video_prompt": video_prompt,
        }
        if cam_func:
            scene_entry["dramatic_function"] = cam_func["dramatic_function"]
            scene_entry["frame_seq_tip"] = cam_func["frame_seq_tip"]
        exported_scenes.append(scene_entry)

    payload: Dict[str, Any] = {
        "episode_id": str(episode["episode_id"]),
        "aspect_ratio": str(episode["aspect_ratio"]),
        "style_preset": str(episode["style_preset"]),
        "s00_anchor": s00_entry,
        "scenes": exported_scenes,
    }
    atomic_write_json(out_path, payload)
    return out_path


def compile_single_clip_prompt(
    episode: Dict[str, Any],
    *,
    framing: str = "standard",
    product: str = "",
    dimension_spec: str = "",
    ref_assets: Optional[Dict[str, str]] = None,
    voice_profile: str = "",
    max_duration_sec: float = 30.0,
    assets_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Compile a 7-block single-clip external video-gen prompt with an integer-tenths dialogue timeline."""
    if not isinstance(episode, dict):
        raise ValueError("Episode must be a dictionary")
    if framing not in ("standard", "faceless_topdown"):
        raise ValueError(f"Unsupported framing {framing!r} (expected 'standard' or 'faceless_topdown')")
    if isinstance(max_duration_sec, bool):
        raise ValueError("max_duration_sec must be a finite number in (0, 3600]")
    try:
        max_dur = float(max_duration_sec)
    except (TypeError, ValueError):
        raise ValueError("max_duration_sec must be a finite number in (0, 3600]")
    if not math.isfinite(max_dur) or not (0.0 < max_dur <= 3600.0):
        raise ValueError("max_duration_sec must be a finite number in (0, 3600]")

    scenes = list(episode.get("scenes") or [])
    if not scenes:
        raise ValueError("Episode must contain a non-empty 'scenes' array")

    style_id = str(episode.get("style_preset") or "").strip()
    style_data: Dict[str, Any] = (
        load_preset(style_id, assets_dir=assets_dir, expected_kind="style")
        if style_id
        else {}
    )
    char_id = episode.get("character_preset")
    char_data: Optional[Dict[str, Any]] = (
        load_preset(
            str(char_id),
            assets_dir=assets_dir,
            expected_kind="character",
            data_dir=data_dir,
        )
        if char_id
        else None
    )
    anchor_image_path, _ = _resolve_locked_anchor(
        char_data,
        str(char_id) if char_id else None,
        data_dir=data_dir,
    )
    camera_grammar = load_camera_grammar(assets_dir=assets_dir)

    clean_refs: Dict[str, str] = {}
    if ref_assets is not None:
        if not isinstance(ref_assets, dict):
            raise ValueError("ref_assets must be a dict")
        for rkey, rval in ref_assets.items():
            if rkey not in _ALLOWED_REF_KEYS:
                raise ValueError(
                    f"Unsupported ref_assets key {rkey!r}; expected one of {_ALLOWED_REF_KEYS}"
                )
            if rval is None:
                continue
            validated = _validate_ref_asset(str(rkey), str(rval))
            if validated:
                clean_refs[str(rkey)] = validated
    if "character" not in clean_refs and anchor_image_path:
        validated_anchor = _validate_ref_asset("character", anchor_image_path)
        if validated_anchor:
            clean_refs["character"] = validated_anchor

    # Integer-tenths cumulative timeline
    total_raw = sum(max(0.1, float(s.get("duration_sec", 0.0))) for s in scenes)
    total_tenths = max(len(scenes), int(round(total_raw * 10)))
    max_tenths = int(round(max_dur * 10))
    over_30s_cap = total_tenths > max_tenths

    warnings: List[str] = []
    if over_30s_cap:
        warnings.append(
            f"Total clip duration {total_tenths / 10.0:.1f}s exceeds {max_dur:.1f}s single-clip cap; "
            "trim scenes or split into multi-clip output to maintain visual and voice stability."
        )

    dialogue_timeline: List[Dict[str, Any]] = []
    timeline_lines: List[str] = []
    visual_beat_lines: List[str] = []
    raw_cum = 0.0
    prev_end = 0
    n_scenes = len(scenes)
    for i, sc in enumerate(scenes):
        dur_i = max(0.1, float(sc.get("duration_sec", 0.0)))
        raw_cum += dur_i
        start_tenths = prev_end
        if i == n_scenes - 1:
            end_tenths = max(start_tenths + 1, total_tenths)
        else:
            end_tenths = max(
                start_tenths + 1,
                min(total_tenths - (n_scenes - 1 - i), int(round(raw_cum * 10))),
            )
        prev_end = end_tenths
        start_s = start_tenths / 10.0
        end_s = end_tenths / 10.0
        sid = str(sc.get("scene_id") or f"S{i + 1:02d}")

        dialogue = sanitize_dialogue_text(str(sc.get("narration") or ""))
        if dialogue:
            line = f'{start_s:.1f}s-{end_s:.1f}s "{dialogue}"'
        else:
            line = f"{start_s:.1f}s-{end_s:.1f}s [ambient room tone]"
        timeline_lines.append(line)
        dialogue_timeline.append(
            {
                "scene_id": sid,
                "start_sec": round(start_s, 1),
                "end_sec": round(end_s, 1),
                "dialogue": dialogue,
                "line": line,
            }
        )

        raw_beat_vis = str(sc.get("visual_prompt") or sc.get("card_headline") or sid)
        clean_beat_vis = sanitize_visual_prompt(strip_control_and_bidi(raw_beat_vis, allow_newlines=False))
        visual_beat_lines.append(f"{start_s:.1f}s-{end_s:.1f}s: {clean_beat_vis}")

    total_duration_sec = round(prev_end / 10.0, 1)
    aspect_ratio = str(episode.get("aspect_ratio") or "9:16")
    language = str(episode.get("language") or "id")

    product_clean = sanitize_visual_prompt(strip_control_and_bidi(product, allow_newlines=False))
    dim_clean = sanitize_visual_prompt(strip_control_and_bidi(dimension_spec, allow_newlines=False))
    voice_clean = sanitize_visual_prompt(strip_control_and_bidi(voice_profile, allow_newlines=False))

    persona = char_data.get("persona") if isinstance(char_data, dict) and isinstance(char_data.get("persona"), dict) else {}
    char_voice = sanitize_visual_prompt(strip_control_and_bidi(str(persona.get("voice_style") or ""), allow_newlines=False))
    eff_voice = voice_clean or char_voice or "natural clear mid-register voice with steady conversational tone"

    # Block 1: Character & Voice
    b1_parts: List[str] = []
    if char_data:
        anchor_tok = str(char_data.get("anchor_tokens") or char_data.get("base_appearance") or "").strip()
        if anchor_tok:
            b1_parts.append(anchor_tok)
        anatomy_summary = _summarize_anatomy_for_s00(char_data.get("anatomy_traits"))
        if anatomy_summary:
            b1_parts.append(anatomy_summary)
        wardrobe = char_data.get("wardrobe_tokens")
        if isinstance(wardrobe, list) and wardrobe:
            b1_parts.append(f"wardrobe locked: {wardrobe[0]}")
        if char_data.get("absence_lock"):
            b1_parts.append(str(char_data["absence_lock"]))
    else:
        b1_parts.append("consistent fictional presenter with steady appearance and locked wardrobe")
    if framing == "faceless_topdown":
        b1_parts.append(
            "face completely out of frame; only hands, forearms, and upper-torso wardrobe edge visible at bottom of frame"
        )
    else:
        if char_data:
            b1_parts.append("eyes open looking at lens, relaxed neutral starting expression")
            has_selfie = "selfie" in str(episode.get("topic") or "").lower() or any(
                "selfie" in str(s.get("visual_prompt") or "").lower() for s in scenes
            )
            if has_selfie:
                b1_parts.append(
                    "when framed as a front-camera selfie, only one hand visible while the other holds the phone"
                )
    b1_parts.append(f"consistent voice profile throughout clip: {eff_voice}, stable pitch and vocal timbre")
    block_1 = sanitize_visual_prompt(strip_control_and_bidi("; ".join(p for p in b1_parts if p), allow_newlines=False))

    # Block 2: Scene & Physics (product/desk/two-hand copy strictly gated)
    topic_clean = sanitize_visual_prompt(strip_control_and_bidi(str(episode.get("topic") or ""), allow_newlines=False))
    has_product_context = bool(product_clean) or bool(dim_clean) or framing == "faceless_topdown"
    b2_parts: List[str] = []
    if topic_clean:
        b2_parts.append(f"scene context: {topic_clean}")
    if has_product_context:
        if product_clean:
            b2_parts.append(f"featured product: {product_clean}")
        if dim_clean:
            b2_parts.append(f"exact real-world dimensions: {dim_clean}")
        physics_clause = (
            "physically accurate product scale relative to adult hands, solid desk contact with natural gravity "
            "and contact shadows, realistic two-hand handling without clipping or morphing"
        )
        if product_clean or dim_clean:
            physics_clause += (
                ", exact shape, colors, proportions, and crisp un-mirrored markings or labels (if present)"
            )
        b2_parts.append(physics_clause)
    else:
        b2_parts.append(
            "consistent spatial environment, natural gravity and grounded movement, stable background geometry "
            "throughout the continuous shot"
        )
    block_2 = sanitize_visual_prompt(strip_control_and_bidi("; ".join(p for p in b2_parts if p), allow_newlines=False))

    # Block 3: Lighting
    style_mod = str(style_data.get("prompt_modifier") or "balanced natural editorial lighting").strip()
    block_3 = sanitize_visual_prompt(
        strip_control_and_bidi(
            f"{style_mod}; consistent exposure, soft motivated key and fill lighting, natural shadow continuity, zero flicker",
            allow_newlines=False,
        )
    )

    # Block 4: Camera
    if framing == "faceless_topdown":
        cam_motion = "topdown_lock_off"
    else:
        first_cam = scenes[0].get("camera") if isinstance(scenes[0].get("camera"), dict) else {}
        cam_motion = str(first_cam.get("motion") or "push_in_subtle").strip() or "push_in_subtle"
    cam_entry = camera_grammar.get(cam_motion) or {}
    cam_directive = str(cam_entry.get("prompt_directive") or "steady eye-level framing")
    cam_emotion = str(cam_entry.get("emotion_intent") or "steady editorial pacing")
    block_4 = sanitize_visual_prompt(
        strip_control_and_bidi(
            f"{cam_directive}; emotional intent: {cam_emotion}; {aspect_ratio} aspect ratio, 24fps, 1080p, single continuous take",
            allow_newlines=False,
        )
    )

    # Block 5: Visual Timeline
    block_5 = "\n".join(visual_beat_lines)

    # Block 6: Delivery Style
    lang_name = "Indonesian" if language == "id" else "English"
    b6_text = (
        f"natural conversational {lang_name} delivery, constant cadence, natural pauses only, "
        "crisp articulation, minimal fillers, no fake laughter, no automated-answering-machine monotone"
    )
    if any(d.get("dialogue") for d in dialogue_timeline):
        b6_text += "; Say only the words in quotes; never read stage directions or labels aloud."
    block_6 = sanitize_visual_prompt(strip_control_and_bidi(b6_text, allow_newlines=False))

    # Block 7: Negatives
    neg_parts: List[str] = [
        str(style_data.get("negative_prompt") or ""),
        str(char_data.get("negative_prompt") or "") if char_data else "",
        "no text overlays, no watermarks, no speech bubbles, no extra fingers or morphing hands, "
        "no lip-sync drift, no abrupt jump cuts",
    ]
    if framing == "faceless_topdown":
        neg_parts.append("no face entering frame, no breaking overhead top-down view")
    block_7 = sanitize_visual_prompt(
        strip_control_and_bidi(", ".join(p for p in neg_parts if p), allow_newlines=False)
    )

    blocks: Dict[str, str] = {
        "1_character_and_voice": block_1,
        "2_scene_and_physics": block_2,
        "3_lighting": block_3,
        "4_camera": block_4,
        "5_timeline": block_5,
        "6_delivery_style": block_6,
        "7_negatives": block_7,
    }

    # AI disclosure calculation
    brief = episode.get("brief_6slot") if isinstance(episode.get("brief_6slot"), dict) else {}
    orig_disclosure = str(brief.get("ai_disclosure") or "stylized_exempt").strip()
    if framing == "faceless_topdown":
        effective_ai_disclosure = "realistic_synthetic"
        if orig_disclosure == "stylized_exempt":
            warnings.append(
                "Upgraded ai_disclosure from 'stylized_exempt' to 'realistic_synthetic' for faceless_topdown video output."
            )
    else:
        effective_ai_disclosure = (
            orig_disclosure
            if orig_disclosure in ("stylized_exempt", "realistic_synthetic")
            else "stylized_exempt"
        )

    if effective_ai_disclosure == "realistic_synthetic":
        disclosure_note = (
            "Synthetic AI media disclosure required before external publishing (ai_disclosure='realistic_synthetic')."
        )
    else:
        disclosure_note = (
            "Stylized synthetic content (ai_disclosure='stylized_exempt'); confirm platform disclosure rules before posting."
        )

    sections: List[str] = []
    if clean_refs:
        ref_lines = [f"- {rk}: {rv}" for rk, rv in clean_refs.items()]
        sections.append("[Reference Assets]\n" + "\n".join(ref_lines))
    sections.extend(
        [
            f"[1. Character & Voice]\n{block_1}",
            f"[2. Scene & Physics]\n{block_2}",
            f"[3. Lighting]\n{block_3}",
            f"[4. Camera]\n{block_4}",
            f"[5. Visual Timeline]\n{block_5}",
            f"[6. Delivery Style]\n{block_6}",
            f"[7. Negatives]\n{block_7}",
            "[Dialogue Timeline]\n" + "\n".join(timeline_lines),
        ]
    )
    prompt_text = "\n\n".join(sections)

    return {
        "episode_id": str(episode.get("episode_id") or ""),
        "framing": framing,
        "aspect_ratio": aspect_ratio,
        "language": language,
        "total_duration_sec": total_duration_sec,
        "max_duration_sec": round(max_dur, 1),
        "over_30s_cap": over_30s_cap,
        "warnings": warnings,
        "ai_disclosure": effective_ai_disclosure,
        "disclosure_note": disclosure_note,
        "ref_assets": clean_refs,
        "blocks": blocks,
        "dialogue_timeline": dialogue_timeline,
        "prompt_text": prompt_text,
    }
