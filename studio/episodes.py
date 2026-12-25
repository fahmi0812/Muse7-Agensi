"""Atomic episode workspace manager and v3.1 schema validator for Muse7-Agency Studio."""
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional

from core.config import Muse7Config
from studio.contracts import AssetMode, EpisodeState

EPISODE_SCHEMA_VERSION = "3.1"
EPISODE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")
SCENE_ID_RE = re.compile(r"^S[0-9]{2,}$")
SECRET_SEGMENT_DENYLIST: FrozenSet[str] = frozenset({".env", "kredensial", "credentials.json"})

EPISODE_ROOT_KEYS: FrozenSet[str] = frozenset(
    {
        "schema_version",
        "episode_id",
        "title",
        "topic",
        "language",
        "aspect_ratio",
        "style_preset",
        "character_preset",
        "asset_mode",
        "agency_state",
        "hook_id",
        "formula_id",
        "target_duration_sec",
        "locked_width",
        "locked_height",
        "audio_mode",
        "audio_duration_sec",
        "brief_6slot",
        "scenes",
        "host_batch",
        "qa_summary",
        "deliverables",
        "updated_at",
    }
)

_BRIEF_6SLOT_KEYS: FrozenSet[str] = frozenset(
    {
        "hook_tension",
        "audience_stakes",
        "core_twist",
        "proof_evidence",
        "payoff_loop",
        "style_preset",
        "character_preset",
        "ai_disclosure",
        "pacing_wpm",
    }
)

_SCENE_KEYS: FrozenSet[str] = frozenset(
    {
        "scene_id",
        "duration_sec",
        "narration",
        "visual_prompt",
        "visual_source",
        "card_headline",
        "card_subtext",
        "camera",
        "captions",
        "target_frames",
    }
)


def now_iso() -> str:
    """Return current UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def normalize_episode_id(raw_id: Optional[str] = None, seed_text: str = "") -> str:
    """Normalize or generate an episode ID matching ^[a-z0-9][a-z0-9_-]{1,47}$."""
    if raw_id is not None and str(raw_id).strip() != "":
        candidate = str(raw_id).strip().lower()
        if not EPISODE_ID_RE.match(candidate):
            raise ValueError(
                f"Invalid episode_id {raw_id!r}: must match {EPISODE_ID_RE.pattern}"
            )
        return candidate

    seed = str(seed_text or "episode").strip()
    slug = re.sub(r"[^a-z0-9]+", "-", seed.lower()).strip("-_")
    prefix = slug[:24].rstrip("-_") or "ep"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:6]
    generated = f"{prefix}-{digest}"
    if not EPISODE_ID_RE.match(generated):
        generated = f"ep-{digest}"
    return generated


def resolve_safe_path(base: Path, rel_path: str, deny_secrets: bool = True) -> Path:
    """Resolve `rel_path` strictly inside `base`, rejecting traversal, absolutes, and secret files."""
    if not rel_path or "\x00" in rel_path:
        raise ValueError(f"Invalid relative path: {rel_path!r}")
    candidate = Path(rel_path)
    if candidate.is_absolute():
        raise ValueError(f"Absolute path rejected (must be relative to {base.name}/): {rel_path}")
    resolved_base = Path(base).resolve()
    resolved_target = (resolved_base / candidate).resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise ValueError(f"Path traversal rejected (outside {base.name}/): {rel_path}")
    if deny_secrets:
        for part in resolved_target.relative_to(resolved_base).parts:
            low = part.lower()
            if low in SECRET_SEGMENT_DENYLIST or low.startswith(".env") or low.endswith((".token", ".log")):
                raise PermissionError(f"Access to secret/log path denied: {rel_path}")
    return resolved_target


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text via sibling temporary file, fsync, and os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    """Atomically write JSON with indentation and trailing newline."""
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _episodes_root(studio_dir: Optional[Path] = None) -> Path:
    base = Path(studio_dir).resolve() if studio_dir is not None else Muse7Config().studio_dir.resolve()
    return (base / "episodes").resolve()


def get_episode_dir(episode_id: str, studio_dir: Optional[Path] = None) -> Path:
    """Return validated directory path for an episode."""
    clean_id = normalize_episode_id(episode_id)
    return resolve_safe_path(_episodes_root(studio_dir), clean_id)


def create_episode_workspace(episode_id: str, studio_dir: Optional[Path] = None) -> Path:
    """Create the episode directory and standard subdirectories (assets, audio, captions, renders, qa)."""
    ep_dir = get_episode_dir(episode_id, studio_dir=studio_dir)
    ep_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("assets", "audio", "captions", "renders", "qa"):
        (ep_dir / sub).mkdir(parents=True, exist_ok=True)
    return ep_dir


def validate_episode_schema(episode_data: Dict[str, Any]) -> Dict[str, Any]:
    """Validate an episode dict against the v3.1 schema contract (formula_id optional on old files)."""
    if not isinstance(episode_data, dict):
        raise ValueError("Episode payload must be a JSON object")

    keys = set(episode_data.keys())
    required = EPISODE_ROOT_KEYS - {"formula_id"}
    missing = sorted(required - keys)
    if missing:
        raise ValueError(f"Episode missing required keys: {', '.join(missing)}")
    extra = sorted(keys - EPISODE_ROOT_KEYS)
    if extra:
        raise ValueError(f"Episode contains unexpected keys: {', '.join(extra)}")
    if "formula_id" not in episode_data:
        episode_data["formula_id"] = ""

    if episode_data.get("schema_version") != EPISODE_SCHEMA_VERSION:
        raise ValueError(
            f"Invalid schema_version {episode_data.get('schema_version')!r} (expected {EPISODE_SCHEMA_VERSION!r})"
        )

    normalize_episode_id(str(episode_data.get("episode_id") or ""))

    for req_str in ("title", "topic", "style_preset", "audio_mode", "updated_at"):
        val = episode_data.get(req_str)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"Episode {req_str!r} must be a non-empty string")

    if episode_data.get("language") not in ("id", "en"):
        raise ValueError(f"Invalid language {episode_data.get('language')!r}")
    if episode_data.get("aspect_ratio") not in ("9:16", "16:9"):
        raise ValueError(f"Invalid aspect_ratio {episode_data.get('aspect_ratio')!r}")
    if episode_data.get("asset_mode") not in AssetMode.ALL:
        raise ValueError(f"Invalid asset_mode {episode_data.get('asset_mode')!r}")
    if episode_data.get("agency_state") not in EpisodeState.ALL:
        raise ValueError(f"Invalid agency_state {episode_data.get('agency_state')!r}")

    char_preset = episode_data.get("character_preset")
    if char_preset is not None and not isinstance(char_preset, str):
        raise ValueError("Episode 'character_preset' must be a string or null")

    hook_id = episode_data.get("hook_id")
    if hook_id is not None and not isinstance(hook_id, str):
        raise ValueError("Episode 'hook_id' must be a string or null")
    formula_id = episode_data.get("formula_id")
    if formula_id is None:
        episode_data["formula_id"] = ""
    elif not isinstance(formula_id, str):
        raise ValueError("Episode 'formula_id' must be a string")

    tdur = episode_data.get("target_duration_sec")
    if isinstance(tdur, bool) or not isinstance(tdur, (int, float)) or float(tdur) <= 0:
        raise ValueError(f"Invalid target_duration_sec {tdur!r}")

    for dim_key in ("locked_width", "locked_height"):
        dim_val = episode_data.get(dim_key)
        if dim_val is not None and (isinstance(dim_val, bool) or not isinstance(dim_val, int) or dim_val <= 0):
            raise ValueError(f"Invalid {dim_key} {dim_val!r}")

    adur = episode_data.get("audio_duration_sec")
    if adur is not None and (isinstance(adur, bool) or not isinstance(adur, (int, float)) or float(adur) < 0):
        raise ValueError(f"Invalid audio_duration_sec {adur!r}")

    brief = episode_data.get("brief_6slot")
    if not isinstance(brief, dict):
        raise ValueError("Episode 'brief_6slot' must be an object")
    if set(brief.keys()) != _BRIEF_6SLOT_KEYS:
        raise ValueError("Episode 'brief_6slot' keys mismatch contract")

    scenes = episode_data.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("Episode 'scenes' must be a non-empty list")
    for idx, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            raise ValueError(f"scenes[{idx}] must be an object")
        if set(sc.keys()) != _SCENE_KEYS:
            raise ValueError(f"scenes[{idx}] keys mismatch SceneSpec contract")
        sid = str(sc.get("scene_id") or "")
        if not SCENE_ID_RE.match(sid) or sid == "S00":
            raise ValueError(f"Invalid scene_id {sid!r} at index {idx}")
        sdur = sc.get("duration_sec")
        if isinstance(sdur, bool) or not isinstance(sdur, (int, float)) or float(sdur) <= 0:
            raise ValueError(f"Invalid duration_sec in {sid}")
        if sc.get("visual_source") not in ("host_image", "local_card"):
            raise ValueError(f"Invalid visual_source in {sid}: {sc.get('visual_source')!r}")
        if not isinstance(sc.get("camera"), dict):
            raise ValueError(f"camera in {sid} must be an object")
        if not isinstance(sc.get("captions"), list):
            raise ValueError(f"captions in {sid} must be a list")

    host_batch = episode_data.get("host_batch")
    if host_batch is not None and not isinstance(host_batch, dict):
        raise ValueError("Episode 'host_batch' must be an object or null")
    if not isinstance(episode_data.get("qa_summary"), dict):
        raise ValueError("Episode 'qa_summary' must be an object")
    if not isinstance(episode_data.get("deliverables"), dict):
        raise ValueError("Episode 'deliverables' must be an object")

    return episode_data


def load_episode(episode_id: str, studio_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Load and validate an episode.json by episode_id."""
    ep_dir = get_episode_dir(episode_id, studio_dir=studio_dir)
    ep_path = resolve_safe_path(ep_dir, "episode.json")
    if not ep_path.is_file():
        raise FileNotFoundError(f"Episode not found: {episode_id}")
    data = json.loads(ep_path.read_text(encoding="utf-8"))
    return validate_episode_schema(data)


def save_episode(episode: Dict[str, Any], studio_dir: Optional[Path] = None) -> Path:
    """Validate and atomically save episode.json inside the episode workspace."""
    if not str(episode.get("updated_at") or "").strip():
        episode["updated_at"] = now_iso()
    validate_episode_schema(episode)
    ep_dir = create_episode_workspace(str(episode["episode_id"]), studio_dir=studio_dir)
    ep_path = resolve_safe_path(ep_dir, "episode.json")
    atomic_write_json(ep_path, episode)
    return ep_path


def list_episodes(studio_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """List valid episodes sorted by updated_at descending."""
    root = _episodes_root(studio_dir)
    if not root.is_dir():
        return []
    rows: List[Dict[str, Any]] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or not EPISODE_ID_RE.match(entry.name):
            continue
        ep_file = entry / "episode.json"
        if not ep_file.is_file():
            continue
        try:
            data = json.loads(ep_file.read_text(encoding="utf-8"))
            validate_episode_schema(data)
        except Exception:
            continue
        rows.append(
            {
                "episode_id": data["episode_id"],
                "title": data["title"],
                "language": data["language"],
                "aspect_ratio": data["aspect_ratio"],
                "style_preset": data["style_preset"],
                "asset_mode": data["asset_mode"],
                "agency_state": data["agency_state"],
                "scene_count": len(data["scenes"]),
                "updated_at": data["updated_at"],
            }
        )
    rows.sort(key=lambda r: str(r.get("updated_at", "")), reverse=True)
    return rows


def clear_scene_renders(episode_dir: Path) -> int:
    """Remove intermediate renders/S*.mp4 clips and concat.txt when scenes or resolution change."""
    renders_dir = resolve_safe_path(Path(episode_dir), "renders")
    if not renders_dir.is_dir():
        return 0
    removed = 0
    for clip in sorted(renders_dir.glob("S*.mp4")):
        if clip.is_file():
            clip.unlink(missing_ok=True)
            removed += 1
    concat_txt = renders_dir / "concat.txt"
    if concat_txt.is_file():
        concat_txt.unlink(missing_ok=True)
    return removed
