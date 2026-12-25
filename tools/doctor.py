"""Doctor tool for Muse7-Agency: self-healing, resource/SQLite checks, and studio toolchain readiness."""
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import Muse7Config, load_config
from core.db import SCHEMA_VERSION, connect_db, ensure_schema
from core.dead_ends import DeadEndTracker
from core.resource_governor import ResourceGovernor
from core.resource_reaper import ResourceReaper
from memory.ledger_fts5 import MemoryStore
from registry.capability_registry import CapabilityRegistry, probe_ffmpeg_capabilities
from registry.skill_router import SkillRouter
from tools.home_wiring import inspect_workspace_skills, sync_workspace_skills
from tools.trend_host import ENV_KEY_NAMES, probe_trendradar
from tools.unslop import scan_unslop


def _detect_mount_fstype(target_path: Path) -> Tuple[str, bool]:
    """Return (fstype, is_tmpfs) for target_path by inspecting /proc/mounts."""
    resolved = str(Path(target_path).resolve())
    best_mount = ""
    best_fstype = "unknown"
    try:
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mnt = parts[1].replace("\\040", " ")
                fstype = parts[2]
                if mnt == "/":
                    matched = resolved.startswith("/")
                else:
                    matched = resolved == mnt or resolved.startswith(mnt.rstrip("/") + "/")
                if matched and len(mnt) > len(best_mount):
                    best_mount = mnt
                    best_fstype = fstype
    except OSError:
        best_fstype = "unknown"

    is_tmpfs = best_fstype == "tmpfs" or (
        best_fstype == "unknown" and resolved.startswith(("/tmp", "/var/tmp"))
    )
    return best_fstype, is_tmpfs


def run_doctor(cfg: Optional[Muse7Config] = None, fix: bool = False) -> Dict[str, Any]:
    """Run core runtime and Creator Studio diagnostics, optionally applying self-healing fixes."""
    if cfg is None:
        cfg = load_config()

    checks: Dict[str, Any] = {}
    actions_taken: List[str] = []
    overall_status = "HEALTHY"

    if fix:
        try:
            db_path = cfg.db_path
            store = MemoryStore(db_path)
            store.init_schema()
            actions_taken.append("Initialized MemoryStore schema and WAL mode")

            from tools.social_ops import ensure_social_tables
            ensure_social_tables(db_path)
            actions_taken.append("Ensured social queue, leads, and growth tracker tables")

            router = SkillRouter(db_path, cfg.synonyms_path)
            router.build_index(cfg.skills_dir, cfg.user_skills_dir, cfg.catalog_path)
            actions_taken.append("Rebuilt SkillRouter index")

            cap_reg = CapabilityRegistry(db_path)
            cap_reg.probe_all(
                cfg.skills_dir,
                cfg.connectors_dir,
                blocked_names=cfg.autonomy.get("blocked_capabilities", ["media.generate_video"]),
                user_skills_dir=cfg.user_skills_dir,
            )
            actions_taken.append("Probed and updated CapabilityRegistry status")

            reaper = ResourceReaper(cfg.data_dir)
            reaper.reap(max_age_seconds=60)

            try:
                store.prune_expired()
            except TypeError:
                try:
                    store.prune_expired(0.0)
                except Exception as exc:
                    actions_taken.append(f"FAILED: prune_expired failed: {exc}")

            memory_cfg = cfg.autonomy.get("memory", {})
            compact_after = memory_cfg.get("compact_after_hours", 24.0)
            compact_threshold = memory_cfg.get("compact_active_threshold", 100)
            store.maybe_auto_compact(active_threshold=compact_threshold, older_than_hours=compact_after)
            actions_taken.append("Reaped temporary resources via ResourceReaper and compacted sessions")

            dead_ends_path = cfg.dead_ends_path
            if dead_ends_path.exists() and dead_ends_path.is_dir():
                shutil.rmtree(dead_ends_path)
            dead_ends_path.parent.mkdir(parents=True, exist_ok=True)
            if not dead_ends_path.exists():
                dead_ends_path.touch(exist_ok=True)
            DeadEndTracker(cfg.data_dir)
            actions_taken.append("Ensured dead_ends path exists as regular file")

            workspace_skills_dir = cfg.workspace_custom_skills_dir
            if workspace_skills_dir.is_dir():
                sync_res = sync_workspace_skills(
                    repo_skills_dir=cfg.skills_dir,
                    workspace_skills_dir=workspace_skills_dir,
                    manifest_path=cfg.data_dir / "workspace_skills_manifest.json",
                    dry_run=False,
                )
                adopted = list(sync_res.get("adopted") or [])
                updated = list(sync_res.get("updated") or [])
                installed = list(sync_res.get("installed") or [])
                detail_bits: List[str] = []
                if adopted:
                    detail_bits.append("adopted=" + ",".join(adopted))
                if updated:
                    detail_bits.append("updated=" + ",".join(updated))
                if installed:
                    detail_bits.append("installed=" + ",".join(installed))
                suffix = f" ({'; '.join(detail_bits)})" if detail_bits else ""
                actions_taken.append("Adopted and synced repo-bundled workspace skills" + suffix)
        except Exception as exc:
            actions_taken.append(f"FAILED: doctor fix routine failed: {exc}")

    gov = ResourceGovernor(cfg.get_resource_limits())
    decision = gov.evaluate()
    self_rss_mib = decision.self_rss_mib

    resources_ok = (decision.action != "ABORT_PRESSURE") and (self_rss_mib < 40.0)
    checks["resources"] = {
        "status": "OK" if resources_ok else "DEGRADED",
        "self_rss_mib": round(self_rss_mib, 2),
        "governor_allowed": decision.action != "ABORT_PRESSURE",
        "reason": decision.reason,
    }
    if not resources_ok:
        overall_status = "DEGRADED"

    data_dir_str = str(cfg.data_dir.resolve())
    in_tmp = data_dir_str.startswith("/tmp") or data_dir_str.startswith("/var/tmp")
    checks["data_dir"] = {
        "status": "WARN" if in_tmp else "OK",
        "path": data_dir_str,
        "warning": "Data directory located in /tmp" if in_tmp else None,
    }

    sqlite_ok = True
    sqlite_details: Dict[str, Any] = {}
    db_path = cfg.db_path
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        ensure_schema(db_path, schema_version=SCHEMA_VERSION)
        with closing(connect_db(db_path)) as conn:
            conn.row_factory = sqlite3.Row
            jm = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            ic = conn.execute("PRAGMA integrity_check;").fetchone()[0]
            user_ver = conn.execute("PRAGMA user_version;").fetchone()[0]
            tables = {
                r["name"]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
            }
            sqlite_details["journal_mode"] = str(jm).lower()
            sqlite_details["integrity_check"] = str(ic).lower()
            sqlite_details["user_version"] = int(user_ver or 0)
            sqlite_details["schema_version"] = int(SCHEMA_VERSION)
            missing_creator = [
                name
                for name in ("learned_rules", "publish_metrics", "content_versions")
                if name not in tables
            ]
            sqlite_details["missing_creator_tables"] = missing_creator
            sqlite_details["missing_social_tables"] = [
                name
                for name in (
                    "social_queue", "social_leads", "social_touches",
                    "posts_log", "daily_growth", "peer_benchmarks", "draft_bank",
                )
                if name not in tables
            ]
            sqlite_details["missing_trend_tables"] = [
                name
                for name in ("trend_snapshots", "trend_formulas")
                if name not in tables
            ]
            if str(ic).lower() != "ok" or str(jm).lower() != "wal":
                sqlite_ok = False
            if int(user_ver or 0) < int(SCHEMA_VERSION) or missing_creator:
                sqlite_ok = False
    except Exception as e:
        sqlite_ok = False
        sqlite_details["error"] = str(e)

    checks["sqlite"] = {
        "status": "OK" if sqlite_ok else "UNHEALTHY",
        "details": sqlite_details,
    }
    if not sqlite_ok:
        overall_status = "UNHEALTHY"

    try:
        trend_probe = probe_trendradar(data_dir=cfg.data_dir)
    except Exception:
        trend_probe = {
            "status": "SKIP",
            "installed": False,
            "serving": False,
            "keys": {name: False for name in ENV_KEY_NAMES},
            "home": "",
            "formulas_url_local": "",
            "formulas_url_hosted": "",
        }
    keys_presence = {
        str(name): bool(value)
        for name, value in dict(trend_probe.get("keys") or {}).items()
        if str(name) in ENV_KEY_NAMES
    }
    for name in ENV_KEY_NAMES:
        keys_presence.setdefault(name, False)
    raw_bedah = dict(trend_probe.get("bedah") or {})
    raw_deps = dict(raw_bedah.get("deps") or {})
    bedah_deps = {
        "ffmpeg": bool(raw_deps.get("ffmpeg")),
        "tesseract": bool(raw_deps.get("tesseract")),
        "tesseract_jpn": bool(raw_deps.get("tesseract_jpn")),
        "tesseract_kor": bool(raw_deps.get("tesseract_kor")),
        "tesseract_ind": bool(raw_deps.get("tesseract_ind")),
        "requirements_bedah": bool(raw_deps.get("requirements_bedah")),
    }
    last_bedah = raw_bedah.get("last_bedah_date")
    last_bedah_date = str(last_bedah)[:10] if last_bedah else None
    checks["trendradar"] = {
        "status": str(trend_probe.get("status") or "SKIP"),
        "installed": bool(trend_probe.get("installed")),
        "serving": bool(trend_probe.get("serving")),
        "keys": keys_presence,
        "home": str(trend_probe.get("home") or ""),
        "formulas_url_local": str(trend_probe.get("formulas_url_local") or ""),
        "formulas_url_hosted": str(trend_probe.get("formulas_url_hosted") or ""),
        "bedah": {
            "ready": bool(raw_bedah.get("ready")),
            "deps": bedah_deps,
            "last_bedah_date": last_bedah_date,
        },
    }

    dead_ends_ok = True
    dead_ends_path = cfg.dead_ends_path
    if dead_ends_path.exists() and dead_ends_path.is_dir():
        dead_ends_ok = False
    checks["dead_ends"] = {
        "status": "OK" if dead_ends_ok else "UNHEALTHY",
        "path": str(dead_ends_path),
        "is_regular_file": (not dead_ends_path.exists()) or dead_ends_path.is_file(),
    }
    if not dead_ends_ok:
        overall_status = "UNHEALTHY"

    cap_reg = CapabilityRegistry(db_path)
    blocked_caps = cfg.autonomy.get("blocked_capabilities", ["media.generate_video"])
    if fix:
        caps_probe = cap_reg.probe_all(
            cfg.skills_dir, cfg.connectors_dir, blocked_names=blocked_caps, user_skills_dir=cfg.user_skills_dir
        )
    else:
        caps_probe = cap_reg.get_summary()
        if not caps_probe:
            caps_probe = cap_reg.probe_all(
                cfg.skills_dir, cfg.connectors_dir, blocked_names=blocked_caps, user_skills_dir=cfg.user_skills_dir
            )

    bwrap_path = shutil.which("bwrap")
    gh_status = "NOT_CHECKED"
    try:
        res = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, timeout=5)
        gh_status = "LOGGED_IN" if res.returncode == 0 else "NOT_LOGGED_IN"
    except Exception:
        gh_status = "UNAVAILABLE"

    checks["capabilities"] = {
        "status": "OK",
        "probed_count": len(caps_probe),
        "bwrap_available": bwrap_path is not None,
        "github_cli_status": gh_status,
    }

    home_dir = cfg.home
    budget_files = [home_dir / "AGENTS.md", home_dir / "IDENTITY.md", home_dir / "autonomy.yaml"]
    total_bytes = 0
    file_sizes: Dict[str, int] = {}
    for bf in budget_files:
        if bf.exists() and bf.is_file():
            sz = bf.stat().st_size
            total_bytes += sz
            file_sizes[bf.name] = sz
        else:
            file_sizes[bf.name] = 0

    budget_ok = total_bytes < 4096
    checks["config_budget"] = {
        "status": "OK" if budget_ok else "UNHEALTHY",
        "total_bytes": total_bytes,
        "limit_bytes": 4096,
        "file_sizes": file_sizes,
    }
    if not budget_ok:
        overall_status = "UNHEALTHY"

    agent_file_limits = {"AGENTS.md": 1600, "IDENTITY.md": 450}
    agent_file_issues: List[str] = []
    agent_unslop: List[Dict[str, Any]] = []
    repo_agents = cfg.home / "AGENTS.md"
    repo_identity = cfg.home / "IDENTITY.md"
    for fname, limit in agent_file_limits.items():
        path = cfg.home / fname
        if not path.is_file():
            continue
        size = path.stat().st_size
        if size > limit:
            agent_file_issues.append(f"{fname} is {size} B (limit {limit} B)")
        text = path.read_text(encoding="utf-8")
        for hit in scan_unslop(text, severity="ERROR"):
            agent_unslop.append(
                {
                    "file": fname,
                    "rule_id": hit["rule_id"],
                    "matched_span": hit["matched_span"],
                    "fix_hint": hit["fix_hint"],
                    "severity": hit["severity"],
                }
            )
    if repo_agents.is_file() and repo_identity.is_file():
        agents_text = repo_agents.read_text(encoding="utf-8")
        identity_text = repo_identity.read_text(encoding="utf-8")
        for required in ("One job:", "Anti-jobs:", "Voice:", "Wake:"):
            if required not in agents_text:
                agent_file_issues.append(f"AGENTS.md missing {required}")
            if required not in identity_text:
                agent_file_issues.append(f"IDENTITY.md missing {required}")
        if "Rule table" not in agents_text and "Rule Table" not in agents_text:
            agent_file_issues.append("AGENTS.md missing Rule table")
    agent_ok = not agent_file_issues and not agent_unslop
    checks["agent_files"] = {
        "status": "OK" if agent_ok else "UNHEALTHY",
        "issues": agent_file_issues,
        "unslop_findings": agent_unslop,
    }
    if not agent_ok and (repo_agents.is_file() or repo_identity.is_file()):
        overall_status = "UNHEALTHY"

    skill_issues: List[str] = []
    fm_total = 0
    skill_count = 0
    skills_dir = cfg.skills_dir
    if skills_dir.is_dir():
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            skill_count += 1
            size = skill_md.stat().st_size
            if size >= 6144:
                skill_issues.append(f"{skill_md.parent.name} is {size} B (limit 6144 B)")
            raw = skill_md.read_text(encoding="utf-8")
            if not raw.startswith("---"):
                skill_issues.append(f"{skill_md.parent.name} missing YAML frontmatter")
                continue
            parts = raw.split("---", 2)
            if len(parts) < 3:
                skill_issues.append(f"{skill_md.parent.name} truncated YAML frontmatter")
                continue
            fm_total += len(parts[1].encode("utf-8"))
            fm = parts[1]
            if "name:" not in fm or "description:" not in fm:
                skill_issues.append(f"{skill_md.parent.name} frontmatter missing name or description")
        if fm_total >= 4800:
            skill_issues.append(f"aggregate skill frontmatter is {fm_total} B (limit 4800 B)")
    skill_ok = not skill_issues
    checks["skill_structure"] = {
        "status": "OK" if skill_ok else "UNHEALTHY",
        "skill_count": skill_count,
        "frontmatter_bytes": fm_total,
        "issues": skill_issues,
    }
    if not skill_ok:
        overall_status = "UNHEALTHY"

    workspace_skills_dir = cfg.workspace_custom_skills_dir
    if workspace_skills_dir.is_dir():
        ws_inspect = inspect_workspace_skills(
            repo_skills_dir=cfg.skills_dir,
            workspace_skills_dir=workspace_skills_dir,
            manifest_path=cfg.data_dir / "workspace_skills_manifest.json",
        )
        unmanaged = list(ws_inspect.get("unmanaged_bundled") or [])
        if unmanaged:
            ws_status = "UNHEALTHY" if fix else "DEGRADED"
            if fix:
                overall_status = "UNHEALTHY"
            elif overall_status == "HEALTHY":
                overall_status = "DEGRADED"
        else:
            ws_status = "OK"
        checks["workspace_skills"] = {
            "status": ws_status,
            "workspace_present": True,
            "unmanaged_bundled": unmanaged,
            "stale_bundled": list(ws_inspect.get("stale_bundled") or []),
            "managed_modified": list(ws_inspect.get("managed_modified") or []),
            "user_only": list(ws_inspect.get("user_only") or []),
            "needs_adopt": bool(unmanaged),
        }
    else:
        checks["workspace_skills"] = {
            "status": "OK",
            "workspace_present": False,
            "unmanaged_bundled": [],
            "stale_bundled": [],
            "managed_modified": [],
            "user_only": [],
            "needs_adopt": False,
        }

    ff_caps = probe_ffmpeg_capabilities()
    caption_tiers = [t for t in ("ass", "drawtext", "pil") if ff_caps.get(t)]
    has_caption_tier = len(caption_tiers) > 0
    tmp_fstype, tmp_is_tmpfs = _detect_mount_fstype(cfg.tmp_dir)

    assets_dir = cfg.assets_dir
    assets_bytes = 0
    if assets_dir.is_dir():
        assets_bytes = sum(p.stat().st_size for p in assets_dir.rglob("*") if p.is_file())
    assets_budget = 450 * 1024
    assets_ok = assets_bytes < assets_budget

    studio_warnings: List[str] = []
    if tmp_is_tmpfs:
        studio_warnings.append(f"TMPDIR {cfg.tmp_dir} resides on tmpfs ({tmp_fstype})")

    studio_ready = bool(ff_caps.get("ffmpeg")) and bool(ff_caps.get("ffprobe")) and has_caption_tier and assets_ok
    if not studio_ready:
        studio_status = "UNHEALTHY"
        overall_status = "UNHEALTHY"
    elif tmp_is_tmpfs:
        studio_status = "WARN"
    else:
        studio_status = "OK"

    checks["studio_toolchain"] = {
        "status": studio_status,
        "ffmpeg_available": bool(ff_caps.get("ffmpeg")),
        "ffprobe_available": bool(ff_caps.get("ffprobe")),
        "caption_tiers": caption_tiers,
        "has_caption_tier": has_caption_tier,
        "local_tts": bool(ff_caps.get("local_tts")),
        "tmp_dir": str(cfg.tmp_dir.resolve()),
        "tmp_fstype": tmp_fstype,
        "tmp_non_tmpfs": not tmp_is_tmpfs,
        "assets_bytes": assets_bytes,
        "assets_budget_bytes": assets_budget,
        "assets_within_budget": assets_ok,
        "warnings": studio_warnings,
    }

    return {
        "overall_status": overall_status,
        "checks": checks,
        "fix_applied": fix,
        "actions_taken": actions_taken,
    }
