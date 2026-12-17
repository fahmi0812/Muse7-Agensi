"""Capability Registry for Muse7-Agency: SQLite v2 capability locks and cached FFmpeg probe."""
import importlib.util
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.db import SCHEMA_VERSION, connect_db, ensure_schema

_FFMPEG_CAPS_CACHE: Optional[Dict[str, Any]] = None


def reset_ffmpeg_capabilities_cache() -> None:
    """Reset the in-process FFmpeg capability probe cache (used in tests)."""
    global _FFMPEG_CAPS_CACHE
    _FFMPEG_CAPS_CACHE = None


def probe_ffmpeg_capabilities() -> Dict[str, Any]:
    """Probe FFmpeg/ffprobe encoders, filters, font, PIL fallback, and local TTS once per process."""
    global _FFMPEG_CAPS_CACHE
    if _FFMPEG_CAPS_CACHE is not None:
        return dict(_FFMPEG_CAPS_CACHE)

    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    filters_out = ""
    encoders_out = ""

    if ffmpeg_path:
        try:
            res_f = subprocess.run(
                [ffmpeg_path, "-hide_banner", "-filters"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
            )
            filters_out = (res_f.stdout or "") + "\n" + (res_f.stderr or "")
        except Exception:
            filters_out = ""
        try:
            res_e = subprocess.run(
                [ffmpeg_path, "-hide_banner", "-encoders"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
            )
            encoders_out = (res_e.stdout or "") + "\n" + (res_e.stderr or "")
        except Exception:
            encoders_out = ""

    font_path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
    tts_path = Path("/opt/hatch/bin/tts")
    pil_available = False
    try:
        pil_available = importlib.util.find_spec("PIL") is not None
    except Exception:
        pil_available = False

    caps: Dict[str, Any] = {
        "ffmpeg": bool(ffmpeg_path),
        "ffprobe": bool(ffprobe_path),
        "ffmpeg_path": ffmpeg_path or "",
        "ffprobe_path": ffprobe_path or "",
        "libx264": "libx264" in encoders_out,
        "aac": " aac " in encoders_out or "\taac" in encoders_out or "aac\n" in encoders_out or " aac\t" in encoders_out or "aac" in encoders_out.splitlines() or (" aac " in encoders_out.replace("\t", " ")),
        "ass": " ass " in filters_out.replace("\t", " "),
        "drawtext": " drawtext " in filters_out.replace("\t", " "),
        "loudnorm": " loudnorm " in filters_out.replace("\t", " "),
        "ebur128": " ebur128 " in filters_out.replace("\t", " "),
        "blackdetect": " blackdetect " in filters_out.replace("\t", " "),
        "freezedetect": " freezedetect " in filters_out.replace("\t", " "),
        "dejavu_sans_bold": font_path.is_file(),
        "dejavu_sans_bold_path": str(font_path),
        "pil": pil_available,
        "local_tts": tts_path.is_file() and os.access(tts_path, os.X_OK),
        "local_tts_path": str(tts_path),
    }
    if encoders_out and not caps["aac"]:
        for line in encoders_out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "aac":
                caps["aac"] = True
                break
    for flt in ("ass", "drawtext", "loudnorm", "ebur128", "blackdetect", "freezedetect"):
        if filters_out and not caps[flt]:
            for line in filters_out.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1] == flt:
                    caps[flt] = True
                    break

    _FFMPEG_CAPS_CACHE = caps
    return dict(caps)


class CapabilityRegistry:
    """SQLite-backed capability probe and immutable policy lock registry."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        return connect_db(self.db_path)

    def init_schema(self) -> None:
        schema_path = Path(__file__).parent.parent / "memory" / "schema.sql"
        ensure_schema(self.db_path, schema_path, schema_version=SCHEMA_VERSION)

    def probe_binary(self, name: str) -> str:
        return "AVAILABLE" if shutil.which(name) else "MISSING"

    def probe_python_module(self, module_name: str) -> str:
        try:
            return "AVAILABLE" if importlib.util.find_spec(module_name) else "MISSING"
        except Exception:
            return "MISSING"

    def probe_skill_path(self, skill_md_path: Path) -> str:
        return "AVAILABLE" if skill_md_path.exists() else "MISSING"

    def probe_connector(self, connectors_dir: Path, connector_name: str) -> str:
        return "AVAILABLE" if (connectors_dir / f"{connector_name}.yaml").exists() else "CATALOG_ONLY"

    def probe_ffmpeg_capabilities(self) -> Dict[str, Any]:
        return probe_ffmpeg_capabilities()

    def is_capability_locked(self, name: str) -> bool:
        """Return True if capability_id or name has locked == 1 in SQLite."""
        self.init_schema()
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT locked FROM capabilities WHERE (capability_id = ? OR name = ?) AND locked = 1 LIMIT 1;",
                (name, name),
            ).fetchone()
            return row is not None

    def probe_all(
        self,
        skills_dir: Path,
        connectors_dir: Path,
        blocked_names: Optional[List[str]] = None,
        user_skills_dir: Optional[Path] = None,
    ) -> Dict[str, str]:
        self.init_schema()
        blocked = set(blocked_names if blocked_names is not None else ["media.generate_video"])
        catalog: Dict[str, Any] = {
            "binary:python3": ("binary", "python3"),
            "binary:ffmpeg": ("binary", "ffmpeg"),
            "binary:ffprobe": ("binary", "ffprobe"),
            "binary:sqlite3": ("binary", "sqlite3"),
            "binary:git": ("binary", "git"),
            "binary:bwrap": ("binary", "bwrap"),
            "python_module:sqlite3": ("python_module", "sqlite3"),
            "media.generate_video": ("connector", "media.generate_video"),
        }

        for bname in blocked:
            if bname not in catalog:
                catalog[bname] = ("connector", bname)

        skill_paths_map: Dict[str, Path] = {}
        dirs_to_scan: List[Path] = []
        if skills_dir and Path(skills_dir).exists():
            dirs_to_scan.append(Path(skills_dir))
        if user_skills_dir and Path(user_skills_dir).exists():
            dirs_to_scan.append(Path(user_skills_dir))

        for d in dirs_to_scan:
            for root, _, files in os.walk(d):
                if "SKILL.md" in files:
                    p = Path(root) / "SKILL.md"
                    slug = p.parent.name
                    cap_id = f"skill:{slug}"
                    if cap_id not in skill_paths_map:
                        skill_paths_map[cap_id] = p
                        catalog[cap_id] = ("skill", str(p))

        statuses: Dict[str, str] = {}
        with closing(self._connect()) as conn:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE;")
            try:
                locked_rows = {
                    r["capability_id"]: r["status"]
                    for r in conn.execute(
                        "SELECT capability_id, status FROM capabilities WHERE locked = 1;"
                    ).fetchall()
                }
                active_cap_ids = list(catalog.keys())

                for cap_id, (ctype, target) in catalog.items():
                    if cap_id in locked_rows:
                        statuses[cap_id] = locked_rows[cap_id]
                        continue

                    if cap_id in blocked or target in blocked:
                        status = "BLOCKED_REGION"
                        locked_val = 1
                    else:
                        locked_val = 0
                        if ctype == "binary":
                            status = self.probe_binary(target)
                        elif ctype == "python_module":
                            status = self.probe_python_module(target)
                        elif ctype == "skill":
                            status = self.probe_skill_path(Path(target))
                        elif ctype == "connector":
                            status = self.probe_connector(connectors_dir, target)
                        else:
                            status = "CATALOG_ONLY"

                    statuses[cap_id] = status
                    conn.execute(
                        """
                        INSERT INTO capabilities (capability_id, type, name, status, details, locked)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(capability_id) DO UPDATE SET
                            type = excluded.type,
                            name = excluded.name,
                            status = excluded.status,
                            details = excluded.details,
                            locked = excluded.locked
                        WHERE capabilities.locked = 0;
                        """,
                        (cap_id, ctype, target, status, "", locked_val),
                    )

                if active_cap_ids:
                    placeholders = ",".join(["?"] * len(active_cap_ids))
                    conn.execute(
                        f"DELETE FROM capabilities WHERE type = 'skill' AND locked = 0 AND capability_id NOT IN ({placeholders});",
                        active_cap_ids,
                    )
                else:
                    conn.execute("DELETE FROM capabilities WHERE type = 'skill' AND locked = 0;")

                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        return statuses

    def get_summary(self) -> Dict[str, str]:
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute("SELECT capability_id, status FROM capabilities;").fetchall()
                return {r["capability_id"]: r["status"] for r in rows}
        except Exception:
            return {}
