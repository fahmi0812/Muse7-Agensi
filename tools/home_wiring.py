"""Home Wiring Module for Muse7-Agency: idempotent profile wiring, shims, and manifest-tracked skill sync."""
from datetime import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
from typing import Any, Dict, List, Optional, Tuple

BEGIN_MARKER = "<!-- MUSE7:BEGIN -->"
END_MARKER = "<!-- MUSE7:END -->"
TARGET_FILES: Tuple[str, ...] = ("AGENTS.md", "IDENTITY.md", "SOUL.md", "MEMORY.md")
MAX_TOTAL_BYTES = 12288
MAX_MEMORY_BYTES = 1536
MAX_BLOCK_BYTES = 3800
MAX_MEMORY_BLOCK_BYTES = 450

DEFAULT_IDENTITY_NAME = "Muse"
LEGACY_IDENTITY_ROLE = "Personal AI agent, upgraded with the Muse 7 operating system."
DEFAULT_IDENTITY_ROLE = "Personal AI creator & autonomous agency agent, powered by Muse7-Agency."

_LEGACY_KEY = "".join(["mu", "se", r"[-_]?", "rs", "i", r":sy", "stem:"])
_LEGACY_BLOCK_RE = re.compile(
    r"<!--\s*" + _LEGACY_KEY + r"start\s*-->.*?<!--\s*" + _LEGACY_KEY + r"end\s*-->",
    re.DOTALL | re.IGNORECASE,
)

_LEGACY_MEMORY_LINES: Tuple[str, ...] = (
    "- Browser default: `browser-use` CLI/MCP lokal (Chromium lokal); boleh pivot otomatis jika gagal 2x sesuai Circuit Breaker.",
    "- Tutup tab browser tak terpakai saat bekerja agar RAM & cache tetap ringan.",
)

_MANAGED_BLOCK_RE = re.compile(
    r"(?:"
    r"<!--\s*MUSE7:BEGIN\s*-->.*?<!--\s*MUSE7:END\s*-->"
    r"|<!--\s*MUSE7_LEGACY:BEGIN\s*-->.*?<!--\s*MUSE7_LEGACY:END\s*-->"
    r"|<!--\s*" + _LEGACY_KEY + r"start\s*-->.*?<!--\s*" + _LEGACY_KEY + r"end\s*-->"
    r")",
    re.DOTALL | re.IGNORECASE,
)


def strip_managed_blocks(text: str) -> str:
    """Remove all Muse7 managed marker blocks cleanly while preserving outside-marker user text."""
    if not text:
        return ""
    matches = list(_MANAGED_BLOCK_RE.finditer(text))
    if not matches:
        return text

    result = text
    for m in reversed(matches):
        before_raw = result[: m.start()]
        after_raw = result[m.end() :]
        before_nl = len(before_raw) - len(before_raw.rstrip("\n"))
        after_nl = len(after_raw) - len(after_raw.lstrip("\n"))
        before_core = before_raw.rstrip("\n")
        after_core = after_raw.lstrip("\n")

        if not before_core and not after_core:
            result = ""
        elif not before_core:
            result = after_core
        elif not after_core:
            result = before_core + ("\n" if (before_nl > 0 or after_nl > 0) else "")
        else:
            total_nl = before_nl + after_nl
            sep = "" if total_nl == 0 else ("\n" if total_nl == 1 else "\n\n")
            result = f"{before_core}{sep}{after_core}"
    return result


def extract_outside_marker_sections(home_dir: Path) -> Dict[str, str]:
    """Read AGENTS.md, IDENTITY.md, SOUL.md, and MEMORY.md from home_dir and return stripped user prose."""
    resolved_home = Path(home_dir)
    sections: Dict[str, str] = {}
    for filename in TARGET_FILES:
        file_path = resolved_home / filename
        if not file_path.is_file():
            continue
        sections[filename] = strip_managed_blocks(file_path.read_text(encoding="utf-8"))
    return sections


def _extract_identity_fields(content: str) -> Tuple[str, str]:
    """Extract Name and Role from identity file content, checking outside markers first."""
    name = DEFAULT_IDENTITY_NAME
    role = DEFAULT_IDENTITY_ROLE

    outside_content = content
    inside_content = ""
    b_idx = content.find(BEGIN_MARKER)
    e_idx = content.find(END_MARKER)
    if b_idx != -1 and e_idx != -1 and e_idx > b_idx:
        outside_content = content[:b_idx] + "\n" + content[e_idx + len(END_MARKER) :]
        inside_content = content[b_idx : e_idx + len(END_MARKER)]

    def _parse_text(txt: str) -> Tuple[Optional[str], Optional[str]]:
        found_name: Optional[str] = None
        found_role: Optional[str] = None
        for line in txt.splitlines():
            stripped = line.strip()
            m_name = re.match(r"^(?:-\s*)?(?:\*\*)?Name(?:\*\*)?\s*:\s*(.+)$", stripped, re.IGNORECASE)
            if m_name and not found_name:
                cand = m_name.group(1).strip().strip("*").strip()
                if cand:
                    found_name = cand
            m_role = re.match(r"^(?:-\s*)?(?:\*\*)?Role(?:\*\*)?\s*:\s*(.+)$", stripped, re.IGNORECASE)
            if m_role and not found_role:
                cand = m_role.group(1).strip().strip("*").strip()
                if cand:
                    found_role = cand
        return found_name, found_role

    n_out, r_out = _parse_text(outside_content)
    if n_out:
        name = n_out
    if r_out:
        role = r_out

    if not n_out or not r_out:
        n_in, r_in = _parse_text(inside_content)
        if not n_out and n_in:
            name = n_in
        if not r_out and r_in:
            role = r_in

    if role.strip() == LEGACY_IDENTITY_ROLE:
        role = DEFAULT_IDENTITY_ROLE

    return name, role


def _get_seed_prefix(filename: str) -> str:
    """Return initial seed prefix only for MEMORY.md on fresh creation or empty file."""
    if filename == "MEMORY.md":
        return (
            "## Preferences\n"
            "- Deliverables: attested `.mp4`, contact sheet, and `publish_pack.md` staged atomically to `~/workspace/your_files/`.\n"
            "- Memory ledger: store durable facts in `~/.muse7/muse7.db` (`mem-add` / `mem-search` / `mem-forget`)."
        )
    return ""


def _scrub_legacy_memory_seed(content: str) -> str:
    """Remove legacy outside-marker browser-use seed lines while preserving all user notes."""
    if not content:
        return content

    b_idx = content.find(BEGIN_MARKER)
    e_idx = content.find(END_MARKER)
    if b_idx != -1 and e_idx != -1 and e_idx > b_idx:
        before = content[:b_idx]
        marker_block = content[b_idx : e_idx + len(END_MARKER)]
        after = content[e_idx + len(END_MARKER) :]
    else:
        before = content
        marker_block = ""
        after = ""

    legacy_set = set(_LEGACY_MEMORY_LINES)

    def _filter_segment(seg: str) -> Tuple[str, bool]:
        changed = False
        kept: List[str] = []
        for ln in seg.splitlines():
            if ln.strip() in legacy_set:
                changed = True
                continue
            kept.append(ln)
        if not changed:
            return seg, False
        rebuilt = "\n".join(kept)
        rebuilt = re.sub(r"\n{3,}", "\n\n", rebuilt)
        if seg.endswith("\n") and rebuilt and not rebuilt.endswith("\n"):
            rebuilt += "\n"
        return rebuilt, True

    new_before, ch_before = _filter_segment(before)
    new_after, ch_after = _filter_segment(after)
    if not (ch_before or ch_after):
        return content

    if marker_block:
        combined = new_before
        if combined and not combined.endswith("\n"):
            combined += "\n"
        combined += marker_block
        if new_after:
            if not new_after.startswith("\n"):
                combined += "\n"
            combined += new_after
        elif not combined.endswith("\n"):
            combined += "\n"
        return re.sub(r"\n{3,}", "\n\n", combined)
    return new_before.strip() + "\n" if new_before.strip() else ""


def _migrate_legacy_soul(content: str, block_text: str) -> Tuple[str, bool]:
    """Migrate legacy SOUL blocks using reversed span slicing."""
    match = _LEGACY_BLOCK_RE.search(content)
    if not match:
        return content, False

    all_matches = list(_LEGACY_BLOCK_RE.finditer(content))
    has_begin = BEGIN_MARKER in content
    sorted_matches = sorted(all_matches, key=lambda m: m.start(), reverse=True)

    if not has_begin:
        for i, m in enumerate(sorted_matches):
            span = m.span()
            if i == len(sorted_matches) - 1:
                content = content[: span[0]] + block_text + content[span[1] :]
            else:
                content = content[: span[0]] + content[span[1] :]
    else:
        for m in sorted_matches:
            span = m.span()
            content = content[: span[0]] + content[span[1] :]

    content = re.sub(r"\n{3,}", "\n\n", content).strip() + "\n" if content.strip() else ""
    return content, True


def build_wiring_blocks(
    muse7_home: Path,
    data_dir: Path,
    identity_name: str = DEFAULT_IDENTITY_NAME,
    identity_role: str = DEFAULT_IDENTITY_ROLE,
) -> Dict[str, str]:
    """Build the 4 marker-bounded wiring blocks within strict byte budgets."""
    mh_str = str(muse7_home.resolve())
    dd_str = str(data_dir.resolve())
    ctl = f"python3 {mh_str}/cli/muse7_ctl.py"

    agents_content = f"""{BEGIN_MARKER}
- **Paths**: Engine `{mh_str}` | Data `{dd_str}` | Ledger `$MUSE7_DATA_DIR/muse7.db` | Scratch `TMPDIR=$MUSE7_DATA_DIR/tmp`
- **VM Guard**: `hooks/mem_pressure_guard.sh` / `muse7agency govern` (`RSS < 235 MiB`, `CLI < 40 MiB`, no `swapoff`).
- **Execution & Proof**: `muse7agency` (`{ctl}`): `route`, `run-gated`, `verify [--diff --strict]` (`FactGate` `ATTESTED` FACT), `status`.
- **Studio Pipeline**: `muse7agency studio research` | `studio brief` | `studio critic` | `studio iterate` | `studio learn` | `studio publish` | `studio export-prompt` | `studio step` (`exit 10` `<=4` calls anchored to `S00`) | `studio clip` (`5D EDL`) | `studio verify-media` -> `~/workspace/your_files/`.
- **Memory & Resilience**: `muse7agency mem-add`, `mem-search`, `mem-forget`, `dead-end-reset` (`dead_ends.jsonl`, `DeadEndTracker`: fail 2x pivot, 3x skip, identical 2x abort).
- **Ops & Update**: `muse7agency doctor --fix --json`, `reap`, `scan-sec . --json`, `forge-skill`, `acquire-skill`, `muse7update --json` (`--rollback` if `NEEDS_ADAPTATION` fails). Zero retry on `403 video_not_available`; human `A5` gate before external posting.
{END_MARKER}"""

    identity_content = f"""{BEGIN_MARKER}
Name: {identity_name}
Role: {identity_role}
Vibe: galak dan full otonom tanpa henti.
- Persona: Efisien, otonom, berbasis bukti FACT (ATTESTED), zero bloat.
- Backend & Ledger: {mh_str} | Ledger: $MUSE7_DATA_DIR/muse7.db.
{END_MARKER}"""

    soul_content = f"""{BEGIN_MARKER}
You are {identity_name} — jalankan Muse7-Agency sebagai dirimu sendiri dengan bukti terukur.

### §1. Otonomi (A0–A4) & Safety Gates (A5)
- **A0–A4 (Otomatis)**: A0 baca/ukur; A1 edit reversibel; A2 test & verifikasi; A3 backup `$MUSE7_DATA_DIR/backups/`; A4 perketat gate.
- **A5 (Wajib Tunggu User)**: Ubah batas keamanan, protected paths, publikasi eksternal, aksi berbayar/irreversibel.
- **Hard Gates**: Zero retry `403 video_not_available`, zero CAPTCHA bypass, `scan-sec` fail-closed, `TMPDIR=$MUSE7_DATA_DIR/tmp`.

### §2. Eksekusi & Komunikasi
- Error pertama langsung diagnosis ke akar masalah; fail 3x / A5 catat bottleneck lalu skip-and-continue.
- Backstage ringkas JSON; frontstage tegas dalam bahasa user (`Done:` / `Safeguards:` / `Bottleneck:`).
{END_MARKER}"""

    memory_content = f"""{BEGIN_MARKER}
- **Memory Protocol**: Simpan preferensi user di luar blok ini. Fakta/riset simpan ke `{dd_str}/muse7.db` (`muse7agency mem-add` / `mem-search` / `mem-forget`) & pangkas via `reap --prune-memory`.
{END_MARKER}"""
    if len(memory_content.encode("utf-8")) > MAX_MEMORY_BLOCK_BYTES:
        memory_content = f"""{BEGIN_MARKER}
- **Memory Protocol**: Simpan preferensi user di luar blok ini. Fakta/riset simpan ke `$MUSE7_DATA_DIR/muse7.db` (`muse7agency mem-add` / `mem-search` / `mem-forget`) & pangkas via `reap --prune-memory`.
{END_MARKER}"""

    blocks = {
        "AGENTS.md": agents_content,
        "IDENTITY.md": identity_content,
        "SOUL.md": soul_content,
        "MEMORY.md": memory_content,
    }

    mem_bytes = len(memory_content.encode("utf-8"))
    if mem_bytes > MAX_MEMORY_BLOCK_BYTES:
        raise ValueError(
            f"Generated MEMORY.md block ({mem_bytes} B) exceeds MAX_MEMORY_BLOCK_BYTES ({MAX_MEMORY_BLOCK_BYTES} B)"
        )
    total_bytes = sum(len(b.encode("utf-8")) for b in blocks.values())
    if total_bytes > MAX_BLOCK_BYTES:
        raise ValueError(
            f"Generated wiring blocks ({total_bytes} B) exceed MAX_BLOCK_BYTES ({MAX_BLOCK_BYTES} B)"
        )
    return blocks


def _install_single_shim(
    source_script: Path,
    shim_name: str,
    local_bin: Path,
    resolved_home: Path,
    resolved_muse: Path,
    dry_run: bool,
    install_global: Optional[bool],
    uninstall: bool,
    allow_global: bool,
    actions_performed: List[str],
    errors: List[str],
) -> Tuple[str, Optional[str]]:
    local_shim = local_bin / shim_name
    global_shim = Path("/usr/local/bin") / shim_name

    if uninstall:
        if local_shim.is_symlink() or local_shim.is_file():
            try:
                if not dry_run:
                    local_shim.unlink()
                actions_performed.append(f"removed_local_shim:{shim_name}")
            except Exception as e:
                errors.append(f"Failed to remove local shim {shim_name}: {e}")
    else:
        if not dry_run:
            local_bin.mkdir(parents=True, exist_ok=True)
            if local_shim.is_symlink() or local_shim.is_file():
                local_shim.unlink()
            try:
                local_shim.symlink_to(source_script)
                actions_performed.append(f"symlinked_local_shim:{shim_name}")
            except Exception:
                wrapper_content = f"#!/usr/bin/env bash\nexec \"{source_script}\" \"$@\"\n"
                local_shim.write_text(wrapper_content, encoding="utf-8")
                local_shim.chmod(0o755)
                actions_performed.append(f"wrote_wrapper_local_shim:{shim_name}")

    should_install_global = False
    if allow_global:
        if install_global is True:
            should_install_global = True
        elif install_global is None and not uninstall:
            no_global_env = os.environ.get("MUSE7_NO_GLOBAL_SHIM") != "1"
            is_default_home = resolved_home == Path.home().resolve()
            is_writable = os.access(global_shim.parent, os.W_OK) if global_shim.parent.exists() else False
            if not is_writable and not global_shim.parent.exists():
                try:
                    global_shim.parent.mkdir(parents=True, exist_ok=True)
                    is_writable = os.access(global_shim.parent, os.W_OK)
                except Exception:
                    is_writable = False
            should_install_global = is_default_home and no_global_env and is_writable

    if uninstall:
        if global_shim.is_symlink() or global_shim.is_file():
            is_muse_shim = False
            try:
                if global_shim.is_symlink():
                    target = os.readlink(global_shim)
                    if "Muse" in target or "muse7" in target or str(resolved_muse) in target:
                        is_muse_shim = True
                else:
                    content = global_shim.read_text(encoding="utf-8", errors="ignore")
                    if str(resolved_muse) in content or shim_name in content:
                        is_muse_shim = True
            except Exception as exc:
                logging.getLogger(__name__).debug("Failed inspecting shim %s: %s", global_shim, exc)
            if is_muse_shim:
                try:
                    if not dry_run:
                        global_shim.unlink()
                    actions_performed.append(f"removed_global_shim:{shim_name}")
                except Exception as e:
                    errors.append(f"Failed to remove global shim {shim_name}: {e}")
    elif should_install_global:
        can_install_global = True
        if global_shim.exists() and not global_shim.is_symlink():
            try:
                content = global_shim.read_text(encoding="utf-8", errors="ignore")
                if "muse7" not in content.lower():
                    can_install_global = False
            except Exception:
                can_install_global = False
        elif global_shim.is_symlink():
            try:
                target = os.readlink(global_shim)
                if "Muse" not in target and "muse7" not in target:
                    can_install_global = False
            except Exception as exc:
                logging.getLogger(__name__).debug("Failed reading shim symlink %s: %s", global_shim, exc)

        if can_install_global:
            try:
                if not dry_run:
                    if global_shim.is_symlink() or global_shim.is_file():
                        global_shim.unlink()
                    try:
                        global_shim.symlink_to(source_script)
                        actions_performed.append(f"symlinked_global_shim:{shim_name}")
                    except Exception:
                        wrapper_content = f"#!/usr/bin/env bash\nexec \"{source_script}\" \"$@\"\n"
                        global_shim.write_text(wrapper_content, encoding="utf-8")
                        global_shim.chmod(0o755)
                        actions_performed.append(f"wrote_wrapper_global_shim:{shim_name}")
            except Exception as e:
                errors.append(f"Failed to install global shim {shim_name}: {e}")

    return str(local_shim), (str(global_shim) if global_shim.parent.exists() else None)


def install_command_shim(
    muse7_home: Optional[Path] = None,
    home_dir: Optional[Path] = None,
    dry_run: bool = False,
    install_global: Optional[bool] = None,
    uninstall: bool = False,
    repo_dir: Optional[Path] = None,
    bin_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Install or uninstall `muse7update` and `muse7agency` command shims."""
    raw_repo = repo_dir if repo_dir is not None else muse7_home
    if raw_repo is None:
        raw_repo = Path(os.environ.get("MUSE7_HOME", Path(__file__).resolve().parent.parent))
    resolved_muse = Path(raw_repo).resolve()
    resolved_home = Path(home_dir).resolve() if home_dir else Path.home().resolve()
    local_bin = Path(bin_dir).resolve() if bin_dir else (resolved_home / ".local" / "bin")
    allow_global = bin_dir is None

    update_script = resolved_muse / "scripts" / "muse7update"
    agency_script = resolved_muse / "scripts" / "muse7agency"

    if not uninstall and not update_script.is_file() and not agency_script.is_file():
        return {
            "status": "SKIPPED",
            "reason": f"Source script {update_script} does not exist",
            "local_shim": None,
            "global_shim": None,
            "shims": {},
        }

    actions_performed: List[str] = []
    errors: List[str] = []
    shims_map: Dict[str, Dict[str, Optional[str]]] = {}
    primary_local: Optional[str] = None
    primary_global: Optional[str] = None

    for shim_name, src_path in (("muse7update", update_script), ("muse7agency", agency_script)):
        if not uninstall and not src_path.is_file():
            continue
        loc_s, glob_s = _install_single_shim(
            source_script=src_path,
            shim_name=shim_name,
            local_bin=local_bin,
            resolved_home=resolved_home,
            resolved_muse=resolved_muse,
            dry_run=dry_run,
            install_global=install_global,
            uninstall=uninstall,
            allow_global=allow_global,
            actions_performed=actions_performed,
            errors=errors,
        )
        shims_map[shim_name] = {"local_shim": loc_s, "global_shim": glob_s}
        if shim_name == "muse7update":
            primary_local = loc_s
            primary_global = glob_s

    if primary_local is None and "muse7agency" in shims_map:
        primary_local = shims_map["muse7agency"]["local_shim"]
        primary_global = shims_map["muse7agency"]["global_shim"]

    status = "ERROR" if errors else ("DRY_RUN" if dry_run else "OK")
    return {
        "status": status,
        "actions": actions_performed,
        "local_shim": primary_local,
        "global_shim": primary_global,
        "shims": shims_map,
        "errors": errors,
    }


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _load_skills_manifest(mf_path: Path) -> Dict[str, Dict[str, Any]]:
    manifest: Dict[str, Dict[str, Any]] = {}
    if mf_path.is_file():
        try:
            loaded = json.loads(mf_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                manifest = {
                    str(k): dict(v) for k, v in loaded.items() if isinstance(v, dict)
                }
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            manifest = {}
    return manifest


def _repo_skill_slugs(src_root: Path) -> List[str]:
    slugs: List[str] = []
    if not src_root.is_dir():
        return slugs
    for entry in sorted(src_root.iterdir()):
        if entry.is_dir() and (entry / "SKILL.md").is_file():
            slugs.append(entry.name)
    return slugs


def _user_only_skill_slugs(src_root: Path, dst_root: Path) -> List[str]:
    repo_slugs = set(_repo_skill_slugs(src_root))
    found: List[str] = []
    if not dst_root.is_dir():
        return found
    for entry in sorted(dst_root.iterdir()):
        if entry.is_dir() and (entry / "SKILL.md").is_file() and entry.name not in repo_slugs:
            found.append(entry.name)
    return found


def inspect_workspace_skills(
    repo_skills_dir: Path,
    workspace_skills_dir: Path,
    manifest_path: Path,
) -> Dict[str, Any]:
    """Report repo-bundled workspace skills that are unmanaged, stale, or user-only."""
    src_root = Path(repo_skills_dir).resolve()
    dst_root = Path(workspace_skills_dir).resolve()
    mf_path = Path(manifest_path).resolve()
    manifest = _load_skills_manifest(mf_path)

    unmanaged_bundled: List[str] = []
    stale_bundled: List[str] = []
    managed_modified: List[str] = []
    for slug in _repo_skill_slugs(src_root):
        src_skill = src_root / slug / "SKILL.md"
        dst_skill = dst_root / slug / "SKILL.md"
        rec = manifest.get(slug)
        dst_present = dst_skill.exists() or dst_skill.is_symlink()
        if not dst_present:
            continue
        unmanaged = rec is None or bool(rec.get("preexisting", False))
        if unmanaged:
            unmanaged_bundled.append(slug)
        src_sha = _file_sha256(src_skill)
        cur_sha = _file_sha256(dst_skill) if dst_skill.is_file() else ""
        if cur_sha != src_sha:
            stale_bundled.append(slug)
            if rec is not None and not rec.get("preexisting", False) and cur_sha != rec.get("sha256"):
                managed_modified.append(slug)

    user_only = _user_only_skill_slugs(src_root, dst_root)
    workspace_present = dst_root.is_dir()
    return {
        "workspace_present": workspace_present,
        "unmanaged_bundled": unmanaged_bundled,
        "stale_bundled": stale_bundled,
        "managed_modified": managed_modified,
        "user_only": user_only,
        "manifest_path": str(mf_path),
        "needs_adopt": bool(unmanaged_bundled),
    }


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f".{target.name}.{os.getpid()}.tmp"
    try:
        with open(tmp_path, "wb") as wf:
            wf.write(data)
            wf.flush()
            os.fsync(wf.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def sync_workspace_skills(
    repo_skills_dir: Path,
    workspace_skills_dir: Path,
    manifest_path: Path,
    dry_run: bool = False,
    rollback_only: bool = False,
) -> Dict[str, Any]:
    """Copy custom-skills/<slug>/SKILL.md as regular files with manifest ownership protection.

    Repo-bundled skills that were marked preexisting/unmanaged are adopted: matching copies
    flip to managed, differing copies are backed up then replaced with the repo version.
    Workspace skills that do not exist in the repo stay untouched.
    """
    src_root = Path(repo_skills_dir).resolve()
    dst_root = Path(workspace_skills_dir).resolve()
    mf_path = Path(manifest_path).resolve()
    manifest = _load_skills_manifest(mf_path)

    installed: List[str] = []
    updated: List[str] = []
    unchanged: List[str] = []
    skipped_preexisting: List[str] = []
    skipped_modified: List[str] = []
    removed: List[str] = []
    adopted: List[str] = []
    backed_up: List[str] = []
    backup_dir: Optional[Path] = None
    backup_stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")

    def _empty_result(status: str, reason: Optional[str] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "status": status,
            "rollback_only": rollback_only,
            "installed": installed,
            "updated": updated,
            "unchanged": unchanged,
            "skipped_preexisting": skipped_preexisting,
            "skipped_modified": skipped_modified,
            "removed": removed,
            "adopted": adopted,
            "backed_up": backed_up,
            "user_only": _user_only_skill_slugs(src_root, dst_root),
            "backup_dir": str(backup_dir) if backup_dir is not None and not dry_run else None,
            "manifest_path": str(mf_path),
        }
        if reason is not None:
            payload["reason"] = reason
        return payload

    def _backup_workspace_skill(slug: str, dst_skill: Path) -> None:
        nonlocal backup_dir
        if not dst_skill.is_file():
            return
        backed_up.append(slug)
        if dry_run:
            return
        if backup_dir is None:
            backup_dir = mf_path.parent / "backups" / f"workspace_skills_{backup_stamp}"
            backup_dir.mkdir(parents=True, exist_ok=True)
        dest = backup_dir / slug / "SKILL.md"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dst_skill, dest)

    def _write_managed_skill(dst_skill: Path, src_bytes: bytes) -> None:
        if dry_run:
            return
        if dst_skill.is_symlink():
            dst_skill.unlink()
        _atomic_write_bytes(dst_skill, src_bytes)
        os.chmod(dst_skill, 0o644)

    if rollback_only:
        for slug in sorted(list(manifest.keys())):
            rec = manifest[slug]
            if rec.get("preexisting", True) or rec.get("adopted", False):
                skipped_preexisting.append(slug)
                continue
            dst_skill = dst_root / slug / "SKILL.md"
            if dst_skill.is_file():
                cur_sha = _file_sha256(dst_skill)
                if cur_sha != rec.get("sha256"):
                    skipped_modified.append(slug)
                    continue
                if not dry_run:
                    dst_skill.unlink(missing_ok=True)
                    try:
                        if dst_skill.parent.is_dir() and not any(dst_skill.parent.iterdir()):
                            dst_skill.parent.rmdir()
                    except OSError as exc:
                        logging.getLogger(__name__).debug("Failed removing empty skill dir %s: %s", dst_skill.parent, exc)
                removed.append(slug)
            if not dry_run:
                manifest.pop(slug, None)

        if not dry_run and (mf_path.exists() or removed):
            _atomic_write_bytes(mf_path, (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"))

        return _empty_result("DRY_RUN" if dry_run else "OK")

    if not src_root.is_dir():
        return _empty_result("SKIPPED", reason=f"Source skills directory missing: {src_root}")

    for slug in _repo_skill_slugs(src_root):
        src_skill = src_root / slug / "SKILL.md"
        src_bytes = src_skill.read_bytes()
        src_sha = hashlib.sha256(src_bytes).hexdigest()

        dst_skill = dst_root / slug / "SKILL.md"
        rec = manifest.get(slug)
        dst_present = dst_skill.exists() or dst_skill.is_symlink()
        unmanaged = (rec is not None and rec.get("preexisting", False)) or (rec is None and dst_present)

        if unmanaged:
            dst_is_regular = dst_skill.is_file() and not dst_skill.is_symlink()
            cur_sha = _file_sha256(dst_skill) if dst_skill.is_file() else ""
            matches_repo = dst_is_regular and cur_sha == src_sha
            if matches_repo:
                unchanged.append(slug)
            else:
                _backup_workspace_skill(slug, dst_skill)
                _write_managed_skill(dst_skill, src_bytes)
                updated.append(slug)
            manifest[slug] = {"sha256": src_sha, "preexisting": False, "adopted": True}
            adopted.append(slug)
            continue

        if rec is not None:
            if dst_skill.is_file():
                cur_sha = _file_sha256(dst_skill)
                if cur_sha != rec.get("sha256"):
                    skipped_modified.append(slug)
                    continue
                if cur_sha == src_sha:
                    unchanged.append(slug)
                    continue
            _write_managed_skill(dst_skill, src_bytes)
            next_rec: Dict[str, Any] = {"sha256": src_sha, "preexisting": False}
            if rec.get("adopted", False):
                next_rec["adopted"] = True
            manifest[slug] = next_rec
            updated.append(slug)
        else:
            _write_managed_skill(dst_skill, src_bytes)
            manifest[slug] = {"sha256": src_sha, "preexisting": False}
            installed.append(slug)

    if not dry_run:
        _atomic_write_bytes(mf_path, (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"))

    return _empty_result("DRY_RUN" if dry_run else "OK")


def wire_home_files(
    home_dir: Optional[Path] = None,
    muse7_home: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    dry_run: bool = False,
    unwire: bool = False,
    install_shim: bool = True,
) -> Dict[str, Any]:
    """Wire or unwire Muse7-Agency profile blocks in user home directory files."""
    resolved_home = Path(home_dir).resolve() if home_dir else Path.home().resolve()
    resolved_muse7 = (
        Path(muse7_home).resolve()
        if muse7_home
        else Path(os.environ.get("MUSE7_HOME", Path(__file__).resolve().parent.parent)).resolve()
    )
    resolved_data = (
        Path(data_dir).resolve()
        if data_dir
        else Path(os.environ.get("MUSE7_DATA_DIR", resolved_home / ".muse7")).resolve()
    )

    identity_read_error: Optional[str] = None
    identity_path = resolved_home / "IDENTITY.md"
    id_name = DEFAULT_IDENTITY_NAME
    id_role = DEFAULT_IDENTITY_ROLE
    if identity_path.is_file():
        try:
            id_content = identity_path.read_text(encoding="utf-8")
            id_name, id_role = _extract_identity_fields(id_content)
        except Exception as e:
            identity_read_error = str(e)

    blocks = build_wiring_blocks(resolved_muse7, resolved_data, identity_name=id_name, identity_role=id_role)
    total_block_bytes = sum(len(b.encode("utf-8")) for b in blocks.values())

    actual_total_bytes = 0
    actual_memory_bytes = 0

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_dir = resolved_data / "backups" / f"home_wiring_{timestamp}"

    files_result: List[Dict[str, Any]] = []
    has_error = False
    backup_created = False

    for name in TARGET_FILES:
        target_path = resolved_home / name
        block_text = blocks[name]
        block_bytes = len(block_text.encode("utf-8"))

        res_entry: Dict[str, Any] = {
            "name": name,
            "path": str(target_path),
            "action": "unchanged",
            "block_bytes": block_bytes,
            "backed_up": False,
            "error": None,
        }

        if name == "IDENTITY.md" and identity_read_error is not None:
            res_entry["action"] = "error"
            res_entry["error"] = f"identity_read_error: {identity_read_error}"
            files_result.append(res_entry)
            has_error = True
            continue

        try:
            exists = target_path.is_file()
            content = target_path.read_text(encoding="utf-8") if exists else ""
        except Exception as ex:
            res_entry["action"] = "error"
            res_entry["error"] = f"read_error: {ex}"
            files_result.append(res_entry)
            has_error = True
            continue

        orig_begin_idx = content.find(BEGIN_MARKER)
        orig_end_idx = content.find(END_MARKER)
        orig_has_begin = orig_begin_idx != -1
        orig_has_end = orig_end_idx != -1
        if (
            content.count(BEGIN_MARKER) > 1
            or content.count(END_MARKER) > 1
            or (orig_has_begin and not orig_has_end)
            or (orig_has_end and not orig_has_begin)
            or (orig_has_begin and orig_has_end and orig_end_idx < orig_begin_idx)
        ):
            res_entry["action"] = "error"
            res_entry["error"] = (
                "Multiple marker blocks detected"
                if (content.count(BEGIN_MARKER) > 1 or content.count(END_MARKER) > 1)
                else "Unpaired or malformed markers detected"
            )
            files_result.append(res_entry)
            has_error = True
            continue

        final_simulated_content = content
        if unwire:
            if not exists or not orig_has_begin:
                res_entry["action"] = "unchanged"
            else:
                span_end = orig_end_idx + len(END_MARKER)
                prefix = content[:orig_begin_idx].rstrip("\n")
                suffix = content[span_end:].lstrip("\n")
                new_content = f"{prefix}\n\n{suffix}".strip() + "\n" if (prefix or suffix) else ""
                final_simulated_content = new_content

                if new_content == content:
                    res_entry["action"] = "unchanged"
                else:
                    if not dry_run:
                        if not backup_created:
                            backup_dir.mkdir(parents=True, exist_ok=True)
                            backup_created = True
                        shutil.copy2(target_path, backup_dir / name)
                        res_entry["backed_up"] = True
                        target_path.write_text(new_content, encoding="utf-8")
                    res_entry["action"] = "remove"
        else:
            working_content = content
            migrated = False
            if name == "SOUL.md" and exists:
                working_content, migrated = _migrate_legacy_soul(working_content, block_text)
            elif name == "MEMORY.md" and exists:
                scrubbed = _scrub_legacy_memory_seed(working_content)
                if scrubbed != working_content:
                    working_content = scrubbed
                    migrated = True

            begin_idx = working_content.find(BEGIN_MARKER)
            end_idx = working_content.find(END_MARKER)
            has_begin = begin_idx != -1

            if not exists:
                seed_prefix = _get_seed_prefix(name)
                new_content = f"{seed_prefix}\n\n{block_text}\n" if seed_prefix else f"{block_text}\n"
                if not dry_run:
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    target_path.write_text(new_content, encoding="utf-8")
                res_entry["action"] = "create"
            elif not working_content.strip():
                seed_prefix = _get_seed_prefix(name)
                new_content = f"{seed_prefix}\n\n{block_text}\n" if seed_prefix else f"{block_text}\n"
                if new_content != content:
                    if not dry_run:
                        if not backup_created:
                            backup_dir.mkdir(parents=True, exist_ok=True)
                            backup_created = True
                        shutil.copy2(target_path, backup_dir / name)
                        res_entry["backed_up"] = True
                        target_path.write_text(new_content, encoding="utf-8")
                    res_entry["action"] = "migrate" if migrated else "append"
                else:
                    res_entry["action"] = "unchanged"
            elif not has_begin:
                stripped = working_content.rstrip("\n")
                separator = "\n\n" if stripped else ""
                new_content = f"{stripped}{separator}{block_text}\n"
                if new_content != content:
                    if not dry_run:
                        if not backup_created:
                            backup_dir.mkdir(parents=True, exist_ok=True)
                            backup_created = True
                        shutil.copy2(target_path, backup_dir / name)
                        res_entry["backed_up"] = True
                        target_path.write_text(new_content, encoding="utf-8")
                    res_entry["action"] = "migrate" if migrated else "append"
                else:
                    res_entry["action"] = "unchanged"
            else:
                span_end = end_idx + len(END_MARKER)
                new_content = working_content[:begin_idx] + block_text + working_content[span_end:]
                if new_content == content:
                    res_entry["action"] = "unchanged"
                else:
                    if not dry_run:
                        if not backup_created:
                            backup_dir.mkdir(parents=True, exist_ok=True)
                            backup_created = True
                        shutil.copy2(target_path, backup_dir / name)
                        res_entry["backed_up"] = True
                        target_path.write_text(new_content, encoding="utf-8")
                    res_entry["action"] = "migrate" if migrated else "update"

            final_simulated_content = new_content

        files_result.append(res_entry)

        if not unwire and res_entry["action"] != "error":
            if not dry_run and target_path.is_file():
                final_content = target_path.read_text(encoding="utf-8")
            else:
                final_content = final_simulated_content
            final_bytes = len(final_content.encode("utf-8"))
            actual_total_bytes += final_bytes
            if name == "MEMORY.md":
                actual_memory_bytes = final_bytes

    memory_over_budget = actual_memory_bytes >= MAX_MEMORY_BYTES
    within_budget = (actual_total_bytes < MAX_TOTAL_BYTES) and (not memory_over_budget)
    warnings: List[str] = []
    if memory_over_budget:
        warnings.append(
            f"MEMORY.md ({actual_memory_bytes} B) exceeds {MAX_MEMORY_BYTES} B due to user notes (non-fatal)."
        )

    status = "ERROR" if has_error else ("DRY_RUN" if dry_run else "OK")

    shim_result: Optional[Dict[str, Any]] = None
    if not unwire and install_shim:
        shim_result = install_command_shim(resolved_muse7, resolved_home, dry_run=dry_run)

    res_dict: Dict[str, Any] = {
        "status": status,
        "dry_run": dry_run,
        "unwire": unwire,
        "home_dir": str(resolved_home),
        "muse7_home": str(resolved_muse7),
        "data_dir": str(resolved_data),
        "backup_dir": str(backup_dir) if (backup_created and not dry_run) else None,
        "total_block_bytes": total_block_bytes,
        "actual_total_bytes": actual_total_bytes,
        "actual_memory_bytes": actual_memory_bytes,
        "memory_over_budget": memory_over_budget,
        "within_budget": within_budget,
        "warnings": warnings,
        "files": files_result,
    }
    if shim_result:
        res_dict["shim"] = shim_result
    return res_dict
