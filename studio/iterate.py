"""Content V2 iteration: rebuild a winning piece from its parent instead of starting over."""
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.db import SCHEMA_VERSION, connect_db, ensure_schema
from studio.analytics import conversion_score_map, top_converting_hooks
from studio.brief_compiler import compile_from_spec
from studio.critic import evaluate_critic, normalize_objective
from studio.episodes import load_episode, normalize_episode_id
from studio.feedback import relevant_rules_for_topic, resolve_db_path
from studio.hooks import HOOK_CATEGORIES, get_hook_formula, load_hooks, select_hooks
from studio.trend import ensure_trend_tables

_GENERIC_REPLACEMENTS_ID = {
    "cek celah penting pada": "Yang biasanya kelewat di",
    "banyak yang keliru saat menilai": "Yang sering salah hitung soal",
    "bukti pengukuran menunjukkan lonjakan terjadi saat beban melewati batas.": "Waktu antrean penuh, angka lonjakan muncul di log yang sama.",
}
_GENERIC_REPLACEMENTS_EN = {
    "notice the hidden bottleneck inside": "The part people skip in",
    "most setups miss why": "The miss is usually why",
    "measured traces show latency spikes once pressure crosses the line.": "The same trace jumps once the queue sits at the limit.",
}


def _schema_path() -> Path:
    return Path(__file__).resolve().parent.parent / "memory" / "schema.sql"


def _ensure(db_path: Path) -> None:
    ensure_schema(db_path, _schema_path(), schema_version=SCHEMA_VERSION)
    ensure_trend_tables(db_path=db_path)


def record_content_version(
    episode_id: str,
    parent_episode_id: Optional[str] = None,
    generation: int = 1,
    objective: str = "",
    hook_id: str = "",
    formula_id: str = "",
    format_name: str = "",
    notes: str = "",
    data_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    resolved_db = resolve_db_path(data_dir=data_dir, db_path=db_path)
    _ensure(resolved_db)
    clean_ep = normalize_episode_id(episode_id)
    parent = str(parent_episode_id or "").strip() or None
    if parent:
        parent = normalize_episode_id(parent)
    version_id = f"cv_{clean_ep}"
    now = time.time()
    with closing(connect_db(resolved_db)) as conn:
        conn.execute(
            """
            INSERT INTO content_versions (
                version_id, episode_id, parent_episode_id, generation,
                objective, hook_id, formula_id, format, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(version_id) DO UPDATE SET
                parent_episode_id=excluded.parent_episode_id,
                generation=excluded.generation,
                objective=excluded.objective,
                hook_id=excluded.hook_id,
                formula_id=excluded.formula_id,
                format=excluded.format,
                notes=excluded.notes,
                created_at=excluded.created_at;
            """,
            (
                version_id,
                clean_ep,
                parent,
                int(generation),
                str(objective or ""),
                str(hook_id or ""),
                str(formula_id or ""),
                str(format_name or ""),
                str(notes or "")[:400],
                now,
            ),
        )
        conn.commit()
    return {
        "version_id": version_id,
        "episode_id": clean_ep,
        "parent_episode_id": parent,
        "generation": int(generation),
        "objective": str(objective or ""),
        "hook_id": str(hook_id or ""),
        "formula_id": str(formula_id or ""),
        "format": str(format_name or ""),
        "notes": str(notes or "")[:400],
    }


def get_content_version(
    episode_id: str,
    data_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    resolved_db = resolve_db_path(data_dir=data_dir, db_path=db_path)
    _ensure(resolved_db)
    clean_ep = normalize_episode_id(episode_id)
    with closing(connect_db(resolved_db)) as conn:
        row = conn.execute(
            """
            SELECT version_id, episode_id, parent_episode_id, generation,
                   objective, hook_id, format, notes, created_at
            FROM content_versions WHERE episode_id = ?;
            """,
            (clean_ep,),
        ).fetchone()
    if not row:
        return None
    return {k: row[k] for k in row.keys()}


def _next_generation_id(parent_id: str, generation: int, studio_dir: Optional[Path]) -> str:
    suffix = f"-v{generation}"
    base = parent_id
    if len(base) + len(suffix) > 48:
        base = base[: 48 - len(suffix)].rstrip("-_")
    candidate = f"{base}{suffix}"
    try:
        load_episode(candidate, studio_dir=studio_dir)
    except (FileNotFoundError, ValueError, KeyError):
        return normalize_episode_id(candidate)
    for extra in range(generation + 1, generation + 8):
        suffix = f"-v{extra}"
        trimmed = parent_id[: 48 - len(suffix)].rstrip("-_")
        candidate = f"{trimmed}{suffix}"
        try:
            load_episode(candidate, studio_dir=studio_dir)
        except (FileNotFoundError, ValueError, KeyError):
            return normalize_episode_id(candidate)
    raise ValueError(f"Unable to allocate a free V2 episode id for parent {parent_id}")


def _sharpen_text(text: str, language: str) -> str:
    out = str(text or "")
    table = _GENERIC_REPLACEMENTS_ID if language == "id" else _GENERIC_REPLACEMENTS_EN
    lowered = out.lower()
    for src, dst in table.items():
        idx = lowered.find(src)
        if idx >= 0:
            out = out[:idx] + dst + out[idx + len(src) :]
            lowered = out.lower()
    return out


def _overlooked_hook(
    parent_hook_id: str,
    topic: str,
    language: str,
    converting: List[Dict[str, Any]],
    assets_dir: Optional[Path],
) -> Dict[str, Any]:
    converting_ids = [str(item.get("hook_id") or "").upper() for item in converting if item.get("hook_id")]
    for hid in converting_ids:
        if hid and hid != str(parent_hook_id or "").upper():
            try:
                return get_hook_formula(hid, assets_dir=assets_dir)
            except ValueError:
                continue
    parent_category = ""
    if parent_hook_id:
        try:
            parent_category = str(get_hook_formula(parent_hook_id, assets_dir=assets_dir).get("category") or "")
        except ValueError:
            parent_category = ""
    unused = [cat for cat in HOOK_CATEGORIES if cat != parent_category]
    for category in unused:
        picked = select_hooks(
            topic=topic,
            category=category,
            lang=language if language in ("id", "en") else "id",
            exclude_ids=[parent_hook_id] if parent_hook_id else None,
            limit=1,
            assets_dir=assets_dir,
        )
        if picked:
            return picked[0]
    fallback = select_hooks(
        topic=topic,
        lang=language if language in ("id", "en") else "id",
        exclude_ids=[parent_hook_id] if parent_hook_id else None,
        limit=1,
        assets_dir=assets_dir,
    )
    if fallback:
        return fallback[0]
    hooks = load_hooks(assets_dir=assets_dir)
    return hooks[0]


def iterate_episode(
    parent_episode_id: str,
    objective: Optional[str] = None,
    episode_id: Optional[str] = None,
    studio_dir: Optional[Path] = None,
    assets_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    save: bool = True,
) -> Dict[str, Any]:
    """Compile a sharper V2 episode linked to its parent version."""
    parent = load_episode(parent_episode_id, studio_dir=studio_dir)
    parent_id = str(parent.get("episode_id"))
    parent_meta = get_content_version(parent_id, data_dir=data_dir)
    generation = int(parent_meta["generation"]) + 1 if parent_meta else 2
    bound = normalize_objective(objective or (parent_meta or {}).get("objective") or "")
    language = str(parent.get("language") or "id")
    topic = str(parent.get("topic") or parent.get("title") or "")
    converting = top_converting_hooks(
        limit=5,
        format_name=str(parent.get("aspect_ratio") or ""),
        objective=bound or None,
        data_dir=data_dir,
    )
    hook_entry = _overlooked_hook(
        str(parent.get("hook_id") or ""),
        topic,
        language,
        converting,
        assets_dir,
    )
    brief = parent.get("brief_6slot") if isinstance(parent.get("brief_6slot"), dict) else {}
    scenes_in: List[Dict[str, Any]] = []
    for idx, scene in enumerate(parent.get("scenes") or []):
        if not isinstance(scene, dict):
            continue
        narration = _sharpen_text(str(scene.get("narration") or ""), language)
        if idx == 0:
            template = str(
                hook_entry.get("template_id" if language == "id" else "template_en") or narration
            )
            narration = _sharpen_text(template.replace("{topic}", topic[:48]), language)
        scenes_in.append(
            {
                "scene_id": scene.get("scene_id"),
                "duration_sec": scene.get("duration_sec"),
                "narration": narration,
                "visual_prompt": scene.get("visual_prompt"),
                "visual_source": scene.get("visual_source"),
                "card_headline": scene.get("card_headline"),
                "card_subtext": narration[:64],
                "camera": scene.get("camera"),
            }
        )

    overlooked = (
        f"Sudut yang terlewat: {hook_entry.get('category')} lewat {hook_entry.get('id')}."
        if language == "id"
        else f"Overlooked angle: {hook_entry.get('category')} via {hook_entry.get('id')}."
    )
    spec = {
        "title": parent.get("title"),
        "topic": topic,
        "language": language,
        "aspect_ratio": parent.get("aspect_ratio"),
        "style_preset": parent.get("style_preset"),
        "character_preset": parent.get("character_preset"),
        "hook_id": hook_entry.get("id"),
        "formula_id": parent.get("formula_id") or "",
        "audio_mode": parent.get("audio_mode"),
        "brief_6slot": {
            "hook_tension": _sharpen_text(str(brief.get("hook_tension") or scenes_in[0]["narration"]), language),
            "audience_stakes": _sharpen_text(str(brief.get("audience_stakes") or ""), language),
            "core_twist": overlooked,
            "proof_evidence": _sharpen_text(str(brief.get("proof_evidence") or ""), language),
            "payoff_loop": _sharpen_text(str(brief.get("payoff_loop") or ""), language),
            "style_preset": parent.get("style_preset"),
            "ai_disclosure": brief.get("ai_disclosure"),
        },
        "scenes": scenes_in,
    }
    new_id = episode_id or _next_generation_id(parent_id, generation, studio_dir)
    child = compile_from_spec(
        spec,
        episode_id=new_id,
        asset_mode=str(parent.get("asset_mode") or "programmatic"),
        aspect_ratio=str(parent.get("aspect_ratio") or "9:16"),
        style_preset=str(parent.get("style_preset") or ""),
        character_preset=parent.get("character_preset"),
        studio_dir=studio_dir,
        assets_dir=assets_dir,
        data_dir=data_dir,
        save=save,
    )
    version = record_content_version(
        episode_id=str(child["episode_id"]),
        parent_episode_id=parent_id,
        generation=generation,
        objective=bound,
        hook_id=str(child.get("hook_id") or hook_entry.get("id") or ""),
        formula_id=str(child.get("formula_id") or parent.get("formula_id") or ""),
        format_name=str(child.get("aspect_ratio") or ""),
        notes=f"V{generation} from {parent_id}",
        data_dir=data_dir,
    )
    if not parent_meta:
        record_content_version(
            episode_id=parent_id,
            parent_episode_id=None,
            generation=1,
            objective=bound,
            hook_id=str(parent.get("hook_id") or ""),
            formula_id=str(parent.get("formula_id") or ""),
            format_name=str(parent.get("aspect_ratio") or ""),
            notes="parent",
            data_dir=data_dir,
        )
    learned = relevant_rules_for_topic(topic, limit=5, data_dir=data_dir)
    critic = evaluate_critic(child, objective=bound or None, strict=False, learned_rules=learned, data_dir=data_dir)
    return {
        "parent_episode_id": parent_id,
        "episode": child,
        "version": version,
        "generation": generation,
        "objective": bound,
        "converting_hooks": converting,
        "learned_rules": learned,
        "critic": critic,
        "conversion_scores": conversion_score_map(
            format_name=str(parent.get("aspect_ratio") or ""),
            data_dir=data_dir,
        ),
        "overlooked_hook_id": hook_entry.get("id"),
    }
