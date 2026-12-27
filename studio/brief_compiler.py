"""Host-LLM spec ingestion and deterministic bilingual offline brief compiler."""
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.taint_guard import TaintGuard
from registry.capability_registry import probe_ffmpeg_capabilities
from studio.contracts import AssetMode, Brief6Slot, CameraSpec, CaptionChunk, EpisodeState, SceneSpec
from studio.episodes import (
    clear_scene_renders,
    create_episode_workspace,
    normalize_episode_id,
    now_iso,
    save_episode,
)
from studio.hooks import get_hook_formula, select_hooks
from studio.trend import (
    TrendValidationError,
    formula_brief_overrides,
    select_formula,
)
from studio.linter import ID_STOPWORDS, EN_STOPWORDS, lint_episode
from studio.presets import (
    DEFAULT_STYLE_PRESET,
    compose_scene_context,
    get_active_character_id,
    load_camera_grammar,
    load_preset,
    resolve_playbook_fragment,
    save_custom_catalog_item,
)

_ID_FUNCTION_WORDS = frozenset(
    {
        "yang", "dan", "di", "ke", "untuk", "cara", "kenapa", "dari", "ini", "itu",
        "dengan", "pada", "adalah", "tidak", "bukan", "karena", "bagaimana", "tentang", "apa",
    }
)
_EN_FUNCTION_WORDS = frozenset(
    {
        "the", "and", "how", "why", "with", "from", "for", "that", "this", "what",
        "when", "is", "are", "of", "to", "in", "on", "does", "do", "into", "about",
    }
)
_REALISTIC_TOPIC_RE = re.compile(
    r"\b(?:"
    r"photorealistic|35mm documentary|real human|human interview|news anchor|"
    r"breaking news|berita terkini|finansial|saham|kripto|investasi|ekonomi|"
    r"sejarah|historical|finance|economy|documentary"
    r")\b",
    re.IGNORECASE,
)
_WORD_TOKEN_RE = re.compile(r"[a-z]+", re.IGNORECASE)
_CLEAN_QUOTE_RE = re.compile(r'["\']')


def detect_language(text: str) -> str:
    """Detect 'id' vs 'en' deterministically using bilingual function-word counts."""
    tokens = [tok.lower() for tok in _WORD_TOKEN_RE.findall(str(text or ""))]
    id_count = sum(1 for tok in tokens if tok in _ID_FUNCTION_WORDS)
    en_count = sum(1 for tok in tokens if tok in _EN_FUNCTION_WORDS)
    if en_count > id_count:
        return "en"
    return "id"


def _resolve_audio_mode(audio_path: Optional[Path], requested_mode: Optional[str] = None) -> str:
    if audio_path is not None:
        return "user_audio"
    req = str(requested_mode or "").strip().lower()
    if req == "lavfi_ambient":
        return "lavfi_ambient"
    if req in ("user_audio", "speech", "tts"):
        caps = probe_ffmpeg_capabilities()
        if caps.get("local_tts") or req == "user_audio":
            return req
    caps = probe_ffmpeg_capabilities()
    if caps.get("local_tts"):
        return "tts"
    return "lavfi_ambient"


def _wpm_ceiling(audio_mode: str) -> int:
    return 95 if str(audio_mode).lower() == "lavfi_ambient" else 135


def _scrub(guard: TaintGuard, text: Any) -> str:
    cleaned, _ = guard.scrub_untrusted_text(str(text or ""))
    return " ".join(cleaned.split()).strip()


def _sanitize_title(raw_title: str, fallback: str) -> str:
    title = " ".join(str(raw_title or "").split()).strip() or fallback
    # Prevent > 3 consecutive ALL-CAPS words (QA-06)
    words = title.split()
    caps_run = 0
    fixed_words: List[str] = []
    for w in words:
        if re.fullmatch(r"[A-Z]{2,}", w):
            caps_run += 1
            fixed_words.append(w.capitalize() if caps_run > 3 else w)
        else:
            caps_run = 0
            fixed_words.append(w)
    title = " ".join(fixed_words)
    # Keep at most 1 !/? cluster (QA-06)
    seen_punct = False
    out_chars: List[str] = []
    i = 0
    while i < len(title):
        if title[i] in "!?":
            j = i
            while j < len(title) and title[j] in "!?":
                j += 1
            if not seen_punct:
                out_chars.append(title[i])
                seen_punct = True
            i = j
        else:
            out_chars.append(title[i])
            i += 1
    title = "".join(out_chars).strip()
    if len(title) > 90:
        title = title[:87].rstrip() + "..."
    return title or "Studio Brief"


def split_captions(narration: str, duration_sec: float) -> List[CaptionChunk]:
    """Split scene narration into 1..4-word, <=28-char CaptionChunks with proportional timing."""
    words = [w.strip() for w in str(narration or "").split() if w.strip()]
    if not words or duration_sec <= 0.0:
        return []

    raw_chunks: List[str] = []
    buf: List[str] = []
    for w in words:
        safe_w = w[:28]
        candidate = " ".join(buf + [safe_w])
        if buf and (len(buf) >= 4 or len(candidate) > 28):
            raw_chunks.append(" ".join(buf))
            buf = [safe_w]
        else:
            buf.append(safe_w)
    if buf:
        raw_chunks.append(" ".join(buf))

    total_words = sum(len(c.split()) for c in raw_chunks) or 1
    chunks: List[CaptionChunk] = []
    cur_t = 0.0
    for idx, ctext in enumerate(raw_chunks):
        cwords = ctext.split()
        frac = len(cwords) / float(total_words)
        end_t = round(duration_sec, 3) if idx == len(raw_chunks) - 1 else round(min(duration_sec, cur_t + duration_sec * frac), 3)
        if end_t <= cur_t:
            end_t = round(min(duration_sec, cur_t + 0.05), 3)

        highlight = cwords[0]
        best_len = -1
        for cw in cwords:
            alpha = re.sub(r"[^a-zA-Z0-9]", "", cw).lower()
            if alpha and alpha not in ID_STOPWORDS and alpha not in EN_STOPWORDS and len(alpha) > best_len:
                best_len = len(alpha)
                highlight = cw
        chunks.append(
            CaptionChunk(
                text=ctext,
                start_sec=round(cur_t, 3),
                end_sec=end_t,
                highlight_word=highlight,
            )
        )
        cur_t = end_t
    return chunks


def _build_camera_cycle(grammar: Dict[str, Dict[str, Any]]) -> List[CameraSpec]:
    preferred = [
        "push_in_subtle",
        "pan_right_editorial",
        "pull_out_reveal",
        "drift_up_hero",
        "pan_left_editorial",
        "drift_down_detail",
        "dutch_micro_tension",
        "static_breathing",
    ]
    ordered: List[CameraSpec] = []
    for name in preferred:
        entry = grammar.get(name)
        if isinstance(entry, dict) and bool(entry.get("cycle_default", True)):
            ordered.append(CameraSpec.from_dict(entry))
    for name, entry in grammar.items():
        if name not in preferred and isinstance(entry, dict) and bool(entry.get("cycle_default", True)):
            ordered.append(CameraSpec.from_dict(entry))
    if not ordered:
        ordered = [
            CameraSpec("push_in_subtle", 1.0, 1.08, 0.0, 0.0, 0.0, 0.0, 0.0),
            CameraSpec("pull_out_reveal", 1.12, 1.02, 0.0, 0.0, 0.0, 0.0, 0.0),
        ]
    return ordered


def _trim_narration_to_wpm(scenes: List[SceneSpec], max_wpm: int) -> None:
    total_dur = sum(max(0.1, s.duration_sec) for s in scenes)
    max_total_words = max(len(scenes), int((total_dur * max_wpm) // 60))
    total_words = sum(len(s.narration.split()) for s in scenes)
    if total_words <= max_total_words:
        return
    ratio = max_total_words / float(max(total_words, 1))
    for sc in scenes:
        words = sc.narration.split()
        target_n = max(2, int(len(words) * ratio))
        if len(words) > target_n:
            sc.narration = " ".join(words[:target_n]).rstrip(",;:-") + "."


def _select_disclosure(
    style_data: Dict[str, Any],
    corpus: str,
    requested: Optional[str] = None,
    char_data: Optional[Dict[str, Any]] = None,
    asset_mode: str = AssetMode.DEFAULT,
) -> str:
    visual_mode = str(char_data.get("visual_mode") or "").strip().lower() if isinstance(char_data, dict) else ""
    char_needs_realistic = (
        visual_mode in ("photorealistic_fictional", "self_photo")
        and str(asset_mode).strip().lower() != AssetMode.PROGRAMMATIC
    )
    if (
        style_data.get("ai_disclosure_default") == "realistic_synthetic"
        or char_needs_realistic
        or _REALISTIC_TOPIC_RE.search(corpus)
    ):
        return "realistic_synthetic"
    if requested in ("stylized_exempt", "realistic_synthetic"):
        return requested
    return "stylized_exempt"


def _maybe_save_custom(save_custom: Any, data_dir: Optional[Path] = None) -> None:
    if save_custom is None:
        return
    entries = save_custom if isinstance(save_custom, list) else [save_custom]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        item_id = str(entry.get("id") or entry.get("item_id") or "").strip()
        save_custom_catalog_item(
            kind=str(entry.get("kind") or ""),
            item_id=item_id,
            label=str(entry.get("label") or item_id),
            prompt_tokens=str(entry.get("prompt_tokens") or ""),
            negative_tokens=str(entry.get("negative_tokens") or ""),
            extra=entry.get("extra") if isinstance(entry.get("extra"), dict) else None,
            data_dir=data_dir,
        )


def _resolve_trend_formula(
    formula_id: Optional[str],
    market: Optional[str],
    aspect_ratio: str,
    objective: Optional[str],
    data_dir: Optional[Path],
) -> Optional[Dict[str, Any]]:
    explicit = str(formula_id or "").strip()
    if data_dir is None and not explicit:
        return None
    try:
        return select_formula(
            market=market,
            aspect=aspect_ratio,
            objective=objective,
            formula_id=explicit or None,
            data_dir=data_dir,
        )
    except TrendValidationError:
        if explicit:
            raise
        return None


def _compute_pacing_wpm(scenes: Sequence[SceneSpec]) -> int:
    total_dur = sum(max(0.0, s.duration_sec) for s in scenes)
    total_words = sum(len(s.narration.split()) for s in scenes)
    if total_dur <= 0.0:
        return 0
    return int(round((total_words / total_dur) * 60.0))


def compile_from_spec(
    spec_data: Dict[str, Any],
    episode_id: Optional[str] = None,
    asset_mode: str = AssetMode.DEFAULT,
    aspect_ratio: Optional[str] = None,
    style_preset: Optional[str] = None,
    character_preset: Optional[str] = None,
    audio_path: Optional[Path] = None,
    studio_dir: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
    save: bool = True,
    wardrobe: Optional[str] = None,
    location: Optional[str] = None,
    weather: Optional[str] = None,
    twist: Optional[str] = None,
    surprise: bool = False,
    wild: bool = False,
    seed: Optional[int] = None,
    save_custom: Optional[Dict[str, Any]] = None,
    data_dir: Optional[Path] = None,
    formula_id: Optional[str] = None,
    market: Optional[str] = None,
    objective: Optional[str] = None,
    lighting: Optional[str] = None,
    style_skin: Optional[str] = None,
    controlled_axis: Optional[str] = None,
) -> Dict[str, Any]:
    """Ingest host-LLM structured JSON spec, enforce studio invariants, lint, and persist episode.json."""
    if not isinstance(spec_data, dict):
        raise ValueError("Spec payload must be a JSON object")
    if asset_mode not in AssetMode.ALL:
        raise ValueError(f"Invalid asset_mode {asset_mode!r}")

    eff_save_custom = save_custom if save_custom is not None else spec_data.get("save_custom")
    _maybe_save_custom(eff_save_custom, data_dir=data_dir)

    guard = TaintGuard()
    raw_title = _scrub(guard, spec_data.get("title") or "")
    raw_topic = _scrub(guard, spec_data.get("topic") or raw_title or "Studio topic")
    title = _sanitize_title(raw_title, raw_topic[:80])
    topic = raw_topic or title

    raw_lang = str(spec_data.get("language") or "auto").strip().lower()
    language = raw_lang if raw_lang in ("id", "en") else detect_language(f"{title} {topic}")

    resolved_aspect = str(aspect_ratio or spec_data.get("aspect_ratio") or "9:16")
    if resolved_aspect not in ("9:16", "16:9"):
        raise ValueError(f"Invalid aspect_ratio {resolved_aspect!r}")

    formula = _resolve_trend_formula(
        formula_id if formula_id is not None else spec_data.get("formula_id"),
        market if market is not None else spec_data.get("market"),
        resolved_aspect,
        objective if objective is not None else spec_data.get("objective"),
        data_dir,
    )
    formula_overrides = formula_brief_overrides(formula) if formula else None

    brief_in = spec_data.get("brief_6slot") if isinstance(spec_data.get("brief_6slot"), dict) else {}
    resolved_style = str(style_preset or spec_data.get("style_preset") or brief_in.get("style_preset") or DEFAULT_STYLE_PRESET)
    style_data = load_preset(resolved_style, assets_dir=assets_dir, expected_kind="style")

    resolved_char = character_preset if character_preset is not None else (
        spec_data.get("character_preset") or brief_in.get("character_preset")
    )
    if resolved_char is None and data_dir is not None and "character_preset" not in spec_data and "character_preset" not in brief_in:
        resolved_char = get_active_character_id(data_dir=data_dir)

    char_data: Optional[Dict[str, Any]] = None
    if resolved_char is not None:
        char_data = load_preset(
            str(resolved_char),
            assets_dir=assets_dir,
            expected_kind="character",
            data_dir=data_dir,
        )

    eff_wardrobe = wardrobe if wardrobe is not None else spec_data.get("wardrobe")
    eff_location = location if location is not None else spec_data.get("location")
    eff_weather = weather if weather is not None else spec_data.get("weather")
    eff_twist = twist if twist is not None else spec_data.get("twist")
    eff_surprise = bool(surprise or spec_data.get("surprise", False))
    eff_wild = bool(wild or spec_data.get("wild", False))
    eff_seed = seed if seed is not None else spec_data.get("seed")
    has_char_defaults = bool(
        char_data
        and isinstance(char_data.get("defaults"), dict)
        and any(str(v or "").strip() for v in char_data["defaults"].values())
    )
    context_fragment = ""
    if any([eff_wardrobe, eff_location, eff_weather, eff_twist, eff_surprise, eff_wild, has_char_defaults]):
        ctx = compose_scene_context(
            character=str(resolved_char) if resolved_char else None,
            wardrobe=str(eff_wardrobe) if eff_wardrobe else None,
            location=str(eff_location) if eff_location else None,
            weather=str(eff_weather) if eff_weather else None,
            twist=str(eff_twist) if eff_twist else None,
            surprise=eff_surprise,
            wild=eff_wild,
            seed=int(eff_seed) if eff_seed is not None else None,
            data_dir=data_dir,
            assets_dir=assets_dir,
        )
        context_fragment = _CLEAN_QUOTE_RE.sub("", _scrub(guard, ctx.get("prompt_fragment") or ""))

    eff_lighting = lighting if lighting is not None else spec_data.get("lighting")
    eff_style_skin = style_skin if style_skin is not None else spec_data.get("style_skin")
    eff_controlled_axis = controlled_axis if controlled_axis is not None else spec_data.get("controlled_axis")
    playbook_fragment = resolve_playbook_fragment(
        lighting=str(eff_lighting) if eff_lighting is not None else None,
        style_skin=str(eff_style_skin) if eff_style_skin is not None else None,
        controlled_axis=str(eff_controlled_axis) if eff_controlled_axis is not None else None,
        assets_dir=assets_dir,
    )

    ep_id = normalize_episode_id(episode_id or spec_data.get("episode_id"), seed_text=f"{title}:{topic}")
    requested_audio = spec_data.get("audio_mode")
    if formula_overrides and not requested_audio:
        requested_audio = formula_overrides["audio_mode"]
    audio_mode = _resolve_audio_mode(audio_path, requested_audio)
    if formula_overrides and formula_overrides["audio_mode"] == "lavfi_ambient" and audio_path is None:
        audio_mode = "lavfi_ambient"
    max_wpm = _wpm_ceiling(audio_mode)

    grammar = load_camera_grammar(assets_dir=assets_dir)
    cam_cycle = _build_camera_cycle(grammar)

    raw_scenes = spec_data.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ValueError("Spec must include a non-empty 'scenes' array")

    compiled_scenes: List[SceneSpec] = []
    prev_motion: Optional[str] = None
    for idx, rs in enumerate(raw_scenes):
        if not isinstance(rs, dict):
            raise ValueError(f"scenes[{idx}] must be an object")
        sid = str(rs.get("scene_id") or f"S{idx + 1:02d}")
        dur = float(rs.get("duration_sec") or (3.0 if idx == 0 else 4.0))
        if idx == 0:
            if formula_overrides:
                dur = min(3.5, max(0.8, float(formula_overrides["s01_duration_sec"])))
            else:
                dur = min(3.5, max(1.0, dur))
        else:
            dur = max(1.5, dur)
        narration = _scrub(guard, rs.get("narration") or "")
        visual_prompt = _CLEAN_QUOTE_RE.sub("", _scrub(guard, rs.get("visual_prompt") or f"{style_data['prompt_modifier']}, {topic}"))
        if context_fragment and context_fragment not in visual_prompt:
            visual_prompt = f"{visual_prompt}, {context_fragment}"
        if playbook_fragment and playbook_fragment not in visual_prompt:
            visual_prompt = f"{visual_prompt}, {playbook_fragment}"
        if idx == 0 and formula_overrides and formula_overrides.get("opening_directive"):
            extra = str(formula_overrides["opening_directive"])
            if extra and extra.lower() not in visual_prompt.lower():
                visual_prompt = f"{visual_prompt}, {extra}"
        card_headline = _scrub(guard, rs.get("card_headline") or sid)
        card_subtext = _scrub(guard, rs.get("card_subtext") or narration[:64])
        v_src = str(rs.get("visual_source") or ("local_card" if asset_mode == AssetMode.PROGRAMMATIC else "host_image"))
        if v_src not in ("host_image", "local_card"):
            v_src = "local_card"

        cam_in = rs.get("camera")
        user_cam = isinstance(cam_in, dict) and bool(cam_in.get("motion"))
        if user_cam and str(cam_in["motion"]) != prev_motion:
            motion_key = str(cam_in["motion"])
            merged_cam: Dict[str, Any] = {}
            if motion_key in grammar and isinstance(grammar[motion_key], dict):
                merged_cam.update(grammar[motion_key])
            merged_cam.update({k: v for k, v in cam_in.items() if v is not None})
            cam_spec = CameraSpec.from_dict(merged_cam)
        else:
            open_key = str((formula_overrides or {}).get("opening_camera") or "")
            if idx == 0 and open_key in grammar and isinstance(grammar[open_key], dict):
                cam_spec = CameraSpec.from_dict(grammar[open_key])
            else:
                cam_spec = cam_cycle[idx % len(cam_cycle)]
                if cam_spec.motion == prev_motion and len(cam_cycle) > 1:
                    cam_spec = cam_cycle[(idx + 1) % len(cam_cycle)]
        prev_motion = cam_spec.motion

        compiled_scenes.append(
            SceneSpec(
                scene_id=sid,
                duration_sec=round(dur, 2),
                narration=narration,
                visual_prompt=visual_prompt,
                visual_source=v_src,
                card_headline=card_headline,
                card_subtext=card_subtext,
                camera=cam_spec,
                captions=[],
                target_frames=0,
            )
        )

    _trim_narration_to_wpm(compiled_scenes, max_wpm=max_wpm)
    for sc in compiled_scenes:
        sc.captions = split_captions(sc.narration, sc.duration_sec)

    hook_tension = _scrub(guard, brief_in.get("hook_tension") or compiled_scenes[0].narration or topic)
    audience_stakes = _scrub(guard, brief_in.get("audience_stakes") or f"Impact on {topic}")
    core_twist = _scrub(guard, brief_in.get("core_twist") or f"Mechanism shift in {topic}")
    if " ".join(core_twist.lower().split()) == " ".join(hook_tension.lower().split()):
        core_twist = f"Twist: {core_twist}"
    proof_evidence = _scrub(guard, brief_in.get("proof_evidence") or f"Observed evidence for {topic}")
    payoff_loop = _scrub(guard, brief_in.get("payoff_loop") or f"Actionable takeaway on {topic}")

    corpus_for_disc = f"{title} {topic} {' '.join(s.visual_prompt for s in compiled_scenes)}"
    ai_disclosure = _select_disclosure(
        style_data,
        corpus_for_disc,
        brief_in.get("ai_disclosure"),
        char_data=char_data,
        asset_mode=asset_mode,
    )
    pacing_wpm = _compute_pacing_wpm(compiled_scenes)

    brief = Brief6Slot(
        hook_tension=hook_tension,
        audience_stakes=audience_stakes,
        core_twist=core_twist,
        proof_evidence=proof_evidence,
        payoff_loop=payoff_loop,
        style_preset=resolved_style,
        character_preset=str(resolved_char) if resolved_char else None,
        ai_disclosure=ai_disclosure,
        pacing_wpm=pacing_wpm,
    )

    total_duration = round(sum(s.duration_sec for s in compiled_scenes), 2)
    episode: Dict[str, Any] = {
        "schema_version": "3.1",
        "episode_id": ep_id,
        "title": title,
        "topic": topic,
        "language": language,
        "aspect_ratio": resolved_aspect,
        "style_preset": resolved_style,
        "character_preset": str(resolved_char) if resolved_char else None,
        "asset_mode": asset_mode,
        "agency_state": EpisodeState.INIT,
        "hook_id": spec_data.get("hook_id"),
        "formula_id": str((formula_overrides or {}).get("formula_id") or spec_data.get("formula_id") or ""),
        "target_duration_sec": total_duration,
        "locked_width": None,
        "locked_height": None,
        "audio_mode": audio_mode,
        "audio_duration_sec": None,
        "brief_6slot": brief.to_dict(),
        "scenes": [s.to_dict() for s in compiled_scenes],
        "host_batch": None,
        "qa_summary": {},
        "deliverables": {},
        "updated_at": now_iso(),
    }

    lint_report = lint_episode(episode, assets_dir=assets_dir, data_dir=data_dir)
    episode["qa_summary"] = lint_report
    episode["agency_state"] = EpisodeState.BRIEF_LINTED if lint_report["passed"] else EpisodeState.FAILED_QA

    if save:
        ep_dir = create_episode_workspace(ep_id, studio_dir=studio_dir)
        clear_scene_renders(ep_dir)
        save_episode(episode, studio_dir=studio_dir)

    return episode


def compile_from_spec_file(
    spec_path: Path,
    episode_id: Optional[str] = None,
    asset_mode: str = AssetMode.DEFAULT,
    aspect_ratio: Optional[str] = None,
    style_preset: Optional[str] = None,
    character_preset: Optional[str] = None,
    audio_path: Optional[Path] = None,
    studio_dir: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
    save: bool = True,
    wardrobe: Optional[str] = None,
    location: Optional[str] = None,
    weather: Optional[str] = None,
    twist: Optional[str] = None,
    surprise: bool = False,
    wild: bool = False,
    seed: Optional[int] = None,
    save_custom: Optional[Dict[str, Any]] = None,
    data_dir: Optional[Path] = None,
    formula_id: Optional[str] = None,
    market: Optional[str] = None,
    objective: Optional[str] = None,
    lighting: Optional[str] = None,
    style_skin: Optional[str] = None,
    controlled_axis: Optional[str] = None,
) -> Dict[str, Any]:
    """Load a host-LLM JSON spec file and compile it into a validated episode."""
    raw = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    return compile_from_spec(
        raw,
        episode_id=episode_id,
        asset_mode=asset_mode,
        aspect_ratio=aspect_ratio,
        style_preset=style_preset,
        character_preset=character_preset,
        audio_path=audio_path,
        studio_dir=studio_dir,
        assets_dir=assets_dir,
        save=save,
        wardrobe=wardrobe,
        location=location,
        weather=weather,
        twist=twist,
        surprise=surprise,
        wild=wild,
        seed=seed,
        save_custom=save_custom,
        data_dir=data_dir,
        formula_id=formula_id,
        market=market,
        objective=objective,
        lighting=lighting,
        style_skin=style_skin,
        controlled_axis=controlled_axis,
    )


def _strip_digits(text: str) -> str:
    return re.sub(r"\b\d+(?:[.,]\d+)?\b", "", text)


def _fit_beat_text(text: str, max_words: int) -> str:
    words = text.split()
    if len(words) <= max_words:
        return text
    trimmed = " ".join(words[: max(2, max_words)]).rstrip(",;:-")
    if not trimmed.endswith((".", "!", "?")):
        trimmed += "."
    return trimmed


def compile_from_prompt(
    prompt: str,
    episode_id: Optional[str] = None,
    style_preset: str = DEFAULT_STYLE_PRESET,
    character_preset: Optional[str] = "char-host-analyst",
    aspect_ratio: str = "9:16",
    target_duration_sec: int = 30,
    asset_mode: str = AssetMode.DEFAULT,
    lang: str = "auto",
    hook_id: Optional[str] = None,
    audio_path: Optional[Path] = None,
    studio_dir: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
    save: bool = True,
    wardrobe: Optional[str] = None,
    location: Optional[str] = None,
    weather: Optional[str] = None,
    twist: Optional[str] = None,
    surprise: bool = False,
    wild: bool = False,
    seed: Optional[int] = None,
    save_custom: Optional[Dict[str, Any]] = None,
    data_dir: Optional[Path] = None,
    formula_id: Optional[str] = None,
    market: Optional[str] = None,
    objective: Optional[str] = None,
    lighting: Optional[str] = None,
    style_skin: Optional[str] = None,
    controlled_axis: Optional[str] = None,
) -> Dict[str, Any]:
    """Offline deterministic bilingual brief compiler from a plain prompt string."""
    if asset_mode not in AssetMode.ALL:
        raise ValueError(f"Invalid asset_mode {asset_mode!r}")
    if aspect_ratio not in ("9:16", "16:9"):
        raise ValueError(f"Invalid aspect_ratio {aspect_ratio!r}")

    _maybe_save_custom(save_custom, data_dir=data_dir)

    guard = TaintGuard()
    clean_prompt = _scrub(guard, prompt)
    if not clean_prompt:
        raise ValueError("Prompt must not be empty")

    detected_lang = lang if lang in ("id", "en") else detect_language(clean_prompt)
    formula = _resolve_trend_formula(formula_id, market, aspect_ratio, objective, data_dir)
    formula_overrides = formula_brief_overrides(formula) if formula else None
    if formula_overrides:
        duration = max(6, min(60, int(formula_overrides["target_duration_sec"])))
    else:
        duration = max(6, min(60, int(target_duration_sec)))
    style_data = load_preset(style_preset, assets_dir=assets_dir, expected_kind="style")
    char_data: Optional[Dict[str, Any]] = None
    if character_preset:
        char_data = load_preset(
            character_preset,
            assets_dir=assets_dir,
            expected_kind="character",
            data_dir=data_dir,
        )

    has_char_defaults = bool(
        char_data
        and isinstance(char_data.get("defaults"), dict)
        and any(str(v or "").strip() for v in char_data["defaults"].values())
    )
    context_fragment = ""
    if any([wardrobe, location, weather, twist, surprise, wild, has_char_defaults]):
        ctx = compose_scene_context(
            character=character_preset,
            wardrobe=wardrobe,
            location=location,
            weather=weather,
            twist=twist,
            surprise=surprise,
            wild=wild,
            seed=seed,
            data_dir=data_dir,
            assets_dir=assets_dir,
        )
        context_fragment = _CLEAN_QUOTE_RE.sub("", _scrub(guard, ctx.get("prompt_fragment") or ""))

    playbook_fragment = resolve_playbook_fragment(
        lighting=lighting,
        style_skin=style_skin,
        controlled_axis=controlled_axis,
        assets_dir=assets_dir,
    )

    conversion_scores = None
    if data_dir is not None:
        from studio.analytics import conversion_score_map

        conversion_scores = conversion_score_map(format_name=aspect_ratio, data_dir=data_dir) or None
    if hook_id:
        hook_entry = get_hook_formula(hook_id, assets_dir=assets_dir)
    elif formula_overrides:
        try:
            hook_entry = get_hook_formula(str(formula_overrides["hook_id"]), assets_dir=assets_dir)
        except ValueError:
            hook_entry = select_hooks(
                topic=clean_prompt,
                lang=detected_lang,
                limit=3,
                assets_dir=assets_dir,
                conversion_scores=conversion_scores,
            )[0]
    else:
        hook_entry = select_hooks(
            topic=clean_prompt,
            lang=detected_lang,
            limit=3,
            assets_dir=assets_dir,
            conversion_scores=conversion_scores,
        )[0]

    if formula_overrides:
        n_scenes = int(formula_overrides["n_scenes"])
        s01_dur = float(formula_overrides["s01_duration_sec"])
    else:
        n_scenes = max(3, round(duration / 4.0))
        s01_dur = round(min(3.5, max(1.8, duration * 0.12)), 2)
    rem_dur = max(float(n_scenes - 1), float(duration) - s01_dur)
    each_rem = round(rem_dur / float(n_scenes - 1), 2)
    durations: List[float] = [s01_dur] + [each_rem for _ in range(n_scenes - 1)]
    residual = round(float(duration) - sum(durations), 2)
    durations[-1] = round(max(1.5, durations[-1] + residual), 2)

    topic_words = _strip_digits(clean_prompt).split()
    short_topic = " ".join(topic_words[:5]) or ("topik ini" if detected_lang == "id" else "this topic")
    title = _sanitize_title(clean_prompt, "Studio Brief")
    ep_id = normalize_episode_id(episode_id, seed_text=f"{clean_prompt}:{style_preset}:{detected_lang}")

    requested_audio = formula_overrides["audio_mode"] if formula_overrides else None
    audio_mode = _resolve_audio_mode(audio_path, requested_audio)
    if formula_overrides and formula_overrides["audio_mode"] == "lavfi_ambient" and audio_path is None:
        audio_mode = "lavfi_ambient"
    max_wpm = _wpm_ceiling(audio_mode)
    safe_target_wpm = max(45, max_wpm - 10)

    if detected_lang == "id":
        hook_text = f"Cek celah penting pada {short_topic} ini."
        if (
            formula_overrides
            and formula_overrides.get("hook_0_3s")
            and formula_overrides.get("audio_mode") != "lavfi_ambient"
        ):
            hook_text = str(formula_overrides["hook_0_3s"])
        stakes_text = f"Banyak yang keliru saat menilai {short_topic} di awal."
        twist_text = f"Padahal pemicu utama {short_topic} ada pada batas sistem."
        proof_text = f"Bukti pengukuran menunjukkan lonjakan terjadi saat beban melewati batas."
        payoff_text = f"Maka pantau metrik inti {short_topic} sebelum sistem melambat."
        beat_templates = [
            ("Titik Awal", hook_text),
            ("Risiko Nyata", stakes_text),
            ("Pemicu Utama", twist_text),
            ("Bukti Ukur", proof_text),
            ("Langkah Tepat", payoff_text),
        ]
        extra_beats = [
            ("Detail Mekanisme", f"Jalur data pada {short_topic} bergeser saat antrean penuh."),
            ("Dampak Lanjutan", f"Karena itu latensi naik dan waktu respons ikut tertahan."),
            ("Audit Cepat", f"Dengan pembacaan yang tepat, masalah ini bisa dicegah."),
        ]
    else:
        hook_text = f"Notice the hidden bottleneck inside {short_topic}."
        stakes_text = f"Most setups miss why {short_topic} slows down first."
        twist_text = f"The real shift in {short_topic} starts at the threshold."
        proof_text = f"Measured traces show latency spikes once pressure crosses the line."
        payoff_text = f"Track the core signal in {short_topic} before bottlenecks compound."
        beat_templates = [
            ("Opening Hook", hook_text),
            ("Core Stakes", stakes_text),
            ("Mechanism Shift", twist_text),
            ("Measured Proof", proof_text),
            ("Clear Payoff", payoff_text),
        ]
        extra_beats = [
            ("System Path", f"Queue pressure inside {short_topic} changes the active path."),
            ("Downstream Effect", f"Therefore response time degrades when the margin disappears."),
            ("Quick Audit", f"With clear telemetry, this failure pattern stops early."),
        ]

    # Map n_scenes onto causal progression: S01=Hook, S02=Stakes, middle=Twist/extra/Proof, last=Payoff
    ordered_beats: List[Tuple[str, str]] = [beat_templates[0], beat_templates[1]]
    middle_needed = max(0, n_scenes - 3)
    middle_pool = [beat_templates[2], beat_templates[3]] + extra_beats
    for m_idx in range(middle_needed):
        ordered_beats.append(middle_pool[m_idx % len(middle_pool)])
    ordered_beats.append(beat_templates[4])

    grammar = load_camera_grammar(assets_dir=assets_dir)
    cam_cycle = _build_camera_cycle(grammar)
    char_prefix = f"{char_data['name']} ({char_data['anchor_tokens']}), " if char_data else ""

    scenes: List[SceneSpec] = []
    for idx, (headline, raw_narr) in enumerate(ordered_beats):
        sid = f"S{idx + 1:02d}"
        dur = durations[idx]
        word_budget = max(3, int((dur * safe_target_wpm) // 60))
        narr = _fit_beat_text(raw_narr, word_budget)
        if idx == 0:
            v_directive = str(hook_entry.get("visual_directive") or "high-contrast opening focal detail")
            if formula_overrides and formula_overrides.get("motion_by_0_2s"):
                extra = str(formula_overrides.get("opening_directive") or "real motion in the first 0.2s")
                v_directive = f"real motion in the first 0.2s, {extra}, {v_directive}"
            base_v = f"{char_prefix}{style_data['prompt_modifier']}, {v_directive}, subject {short_topic}"
        else:
            base_v = f"{char_prefix}{style_data['prompt_modifier']}, {headline.lower()} visual for {short_topic}, clean composition"
        v_prompt = f"{base_v}, {context_fragment}, {aspect_ratio} framing" if context_fragment else f"{base_v}, {aspect_ratio} framing"
        if playbook_fragment:
            v_prompt = f"{v_prompt}, {playbook_fragment}"
        v_prompt = _CLEAN_QUOTE_RE.sub("", v_prompt)
        v_src = "local_card" if asset_mode == AssetMode.PROGRAMMATIC else "host_image"
        cam_spec = cam_cycle[idx % len(cam_cycle)]
        if idx == 0 and formula_overrides:
            open_key = str(formula_overrides.get("opening_camera") or "")
            if open_key in grammar and isinstance(grammar[open_key], dict):
                cam_spec = CameraSpec.from_dict(grammar[open_key])
        scenes.append(
            SceneSpec(
                scene_id=sid,
                duration_sec=dur,
                narration=narr,
                visual_prompt=v_prompt,
                visual_source=v_src,
                card_headline=headline,
                card_subtext=narr[:64],
                camera=cam_spec,
                captions=[],
                target_frames=0,
            )
        )

    _trim_narration_to_wpm(scenes, max_wpm=max_wpm)
    for sc in scenes:
        sc.captions = split_captions(sc.narration, sc.duration_sec)

    corpus_for_disc = f"{title} {clean_prompt} {' '.join(s.visual_prompt for s in scenes)}"
    ai_disclosure = _select_disclosure(
        style_data,
        corpus_for_disc,
        char_data=char_data,
        asset_mode=asset_mode,
    )
    brief = Brief6Slot(
        hook_tension=scenes[0].narration,
        audience_stakes=stakes_text,
        core_twist=twist_text,
        proof_evidence=proof_text,
        payoff_loop=payoff_text,
        style_preset=style_preset,
        character_preset=character_preset,
        ai_disclosure=ai_disclosure,
        pacing_wpm=_compute_pacing_wpm(scenes),
    )

    episode: Dict[str, Any] = {
        "schema_version": "3.1",
        "episode_id": ep_id,
        "title": title,
        "topic": clean_prompt,
        "language": detected_lang,
        "aspect_ratio": aspect_ratio,
        "style_preset": style_preset,
        "character_preset": character_preset,
        "asset_mode": asset_mode,
        "agency_state": EpisodeState.INIT,
        "hook_id": str(hook_entry.get("id") or "H01"),
        "formula_id": str((formula_overrides or {}).get("formula_id") or ""),
        "target_duration_sec": round(sum(s.duration_sec for s in scenes), 2),
        "locked_width": None,
        "locked_height": None,
        "audio_mode": audio_mode,
        "audio_duration_sec": None,
        "brief_6slot": brief.to_dict(),
        "scenes": [s.to_dict() for s in scenes],
        "host_batch": None,
        "qa_summary": {},
        "deliverables": {},
        "updated_at": now_iso(),
    }

    lint_report = lint_episode(episode, assets_dir=assets_dir, data_dir=data_dir)
    episode["qa_summary"] = lint_report
    episode["agency_state"] = EpisodeState.BRIEF_LINTED if lint_report["passed"] else EpisodeState.FAILED_QA

    if save:
        ep_dir = create_episode_workspace(ep_id, studio_dir=studio_dir)
        clear_scene_renders(ep_dir)
        save_episode(episode, studio_dir=studio_dir)

    return episode
