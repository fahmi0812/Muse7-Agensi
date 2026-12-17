#!/usr/bin/env bash
# Muse7-Agency Fail-Closed Deployment, Side-by-Side Cutover & Rollback Script
set -euo pipefail

ORIG_HOME="${HOME:-}"
DRY_RUN=0
LOCAL_CHECK=0
WIRE_HOME=0
NO_SHIM=0
ROLLBACK_CUTOVER=0
RESTORE_V1_DB=0
TARGET_DIR=""
DATA_DIR=""
HOME_DIR=""
HOME_DIR_EXPLICIT=0
TARGET_HOST=""

usage() {
    cat <<'EOF'
Usage: deploy_to_muse.sh [OPTIONS]
  --target DIR           Install/target engine directory (default: $HOME_DIR/Muse7-Agency)
  --dest DIR             Alias for --target
  --data-dir DIR         Runtime data directory (default: $HOME_DIR/.muse7)
  --home-dir DIR         User home directory to wire (default: $HOME)
  --wire-home            Wire home profile md files, workspace custom-skills, and shims
  --no-shim              Skip installing command shims
  --dry-run              Preview actions without modifying disk
  --local-check          Skip post-deploy init/doctor/wire-home checks
  --rollback-cutover     Roll back latest side-by-side cutover (keeps muse7.db by default)
  --restore-v1-db        With --rollback-cutover, snapshot v2 DB and restore v1 backup
  -h, --help             Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        --wire-home)
            WIRE_HOME=1
            shift
            ;;
        --no-shim)
            NO_SHIM=1
            shift
            ;;
        --local-check)
            LOCAL_CHECK=1
            shift
            ;;
        --rollback-cutover)
            ROLLBACK_CUTOVER=1
            shift
            ;;
        --restore-v1-db)
            RESTORE_V1_DB=1
            shift
            ;;
        --target|--dest)
            if [[ $# -lt 2 ]]; then
                echo "[ERROR] $1 requires a directory argument" >&2
                exit 2
            fi
            TARGET_DIR="$2"
            shift 2
            ;;
        --data-dir)
            if [[ $# -lt 2 ]]; then
                echo "[ERROR] --data-dir requires a directory argument" >&2
                exit 2
            fi
            DATA_DIR="$2"
            shift 2
            ;;
        --home-dir)
            if [[ $# -lt 2 ]]; then
                echo "[ERROR] --home-dir requires a directory argument" >&2
                exit 2
            fi
            HOME_DIR="$2"
            HOME_DIR_EXPLICIT=1
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        -*)
            echo "[ERROR] Unknown option: $1" >&2
            exit 2
            ;;
        *)
            if [[ -z "$TARGET_DIR" ]]; then
                TARGET_DIR="$1"
            elif [[ -z "$TARGET_HOST" ]]; then
                TARGET_HOST="$1"
            else
                echo "[ERROR] Unexpected positional argument: $1" >&2
                exit 2
            fi
            shift
            ;;
    esac
done

if [[ $RESTORE_V1_DB -eq 1 && $ROLLBACK_CUTOVER -eq 0 ]]; then
    echo "[ERROR] --restore-v1-db requires --rollback-cutover" >&2
    exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

if [[ -z "$HOME_DIR" ]]; then
    HOME_DIR="$ORIG_HOME"
fi
if [[ -z "$HOME_DIR" ]]; then
    HOME_DIR="$(python3 -c 'from pathlib import Path; print(Path.home())')"
fi
if [[ -z "$TARGET_DIR" ]]; then
    TARGET_DIR="$HOME_DIR/Muse7-Agency"
fi
if [[ -z "$DATA_DIR" ]]; then
    DATA_DIR="$HOME_DIR/.muse7"
fi

if [[ $HOME_DIR_EXPLICIT -eq 1 && "$HOME_DIR" != "$ORIG_HOME" ]]; then
    export MUSE7_NO_GLOBAL_SHIM="${MUSE7_NO_GLOBAL_SHIM:-1}"
fi

# Resolve canonical paths safely even when targets do not exist yet
TARGET_DIR_ABS="$(python3 -c 'import sys; from pathlib import Path; print(Path(sys.argv[1]).expanduser().resolve())' "$TARGET_DIR")"
DATA_DIR_ABS="$(python3 -c 'import sys; from pathlib import Path; print(Path(sys.argv[1]).expanduser().resolve())' "$DATA_DIR")"
HOME_DIR_ABS="$(python3 -c 'import sys; from pathlib import Path; print(Path(sys.argv[1]).expanduser().resolve())' "$HOME_DIR")"
REPO_ROOT_ABS="$(python3 -c 'import sys; from pathlib import Path; print(Path(sys.argv[1]).expanduser().resolve())' "$REPO_ROOT")"

if [[ $ROLLBACK_CUTOVER -eq 1 ]]; then
    echo "[ROLLBACK] DataDir: $DATA_DIR_ABS"
    echo "[ROLLBACK] HomeDir: $HOME_DIR_ABS"
    if [[ $DRY_RUN -eq 1 ]]; then
        echo "[ROLLBACK] Mode: DRY-RUN (no changes will be written)"
    fi

    HOME="$HOME_DIR_ABS" PYTHONPATH="$REPO_ROOT_ABS" python3 - "$DATA_DIR_ABS" "$HOME_DIR_ABS" "$REPO_ROOT_ABS" "$DRY_RUN" "$RESTORE_V1_DB" <<'PYEOF'
import json
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from tools.home_wiring import BEGIN_MARKER, END_MARKER, TARGET_FILES, _get_seed_prefix, sync_workspace_skills

data_dir = Path(sys.argv[1])
home_dir = Path(sys.argv[2])
repo_root = Path(sys.argv[3])
dry_run = sys.argv[4] == "1"
restore_v1 = sys.argv[5] == "1"

backups_dir = data_dir / "backups"
cutovers = sorted(backups_dir.glob("cutover_*.json")) if backups_dir.is_dir() else []
if not cutovers:
    print(f"[ERROR] No cutover metadata found in {backups_dir}", file=sys.stderr)
    sys.exit(1)

latest_cutover = cutovers[-1]
meta = json.loads(latest_cutover.read_text(encoding="utf-8"))
prev_home = meta.get("prev_muse7_home")
new_home = meta.get("new_muse7_home")
home_backup_dir = Path(meta["home_backup_dir"]) if meta.get("home_backup_dir") else None
manifest_path = Path(meta.get("manifest_path") or (data_dir / "workspace_skills_manifest.json"))

# 1. Restore home profile markdown files
for fname in TARGET_FILES:
    dst = home_dir / fname
    bkp = (home_backup_dir / fname) if home_backup_dir else None
    if bkp and bkp.is_file():
        print(f"[ROLLBACK] Restore {fname} from {bkp}")
        if not dry_run:
            shutil.copy2(bkp, dst)
    elif dst.is_file():
        txt = dst.read_text(encoding="utf-8")
        if BEGIN_MARKER in txt:
            cleaned = txt
            while True:
                b_idx = cleaned.find(BEGIN_MARKER)
                e_idx = cleaned.find(END_MARKER, b_idx + len(BEGIN_MARKER)) if b_idx != -1 else -1
                if b_idx != -1 and e_idx != -1:
                    span_end = e_idx + len(END_MARKER)
                    prefix = cleaned[:b_idx].rstrip("\n")
                    suffix = cleaned[span_end:].lstrip("\n")
                    cleaned = f"{prefix}\n\n{suffix}".strip() + "\n" if (prefix or suffix) else ""
                else:
                    break
            seed_prefix = _get_seed_prefix(fname).strip()
            if not cleaned.strip() or (seed_prefix and cleaned.strip() == seed_prefix):
                print(f"[ROLLBACK] Remove newly created {fname}")
                if not dry_run:
                    dst.unlink()
            elif cleaned != txt:
                print(f"[ROLLBACK] Unwire Muse7 block from {fname}")
                if not dry_run:
                    dst.write_text(cleaned, encoding="utf-8")

# 2. Repoint ~/.local/bin/muse7update and remove ~/.local/bin/muse7agency
local_bin = home_dir / ".local" / "bin"
agency_shim = local_bin / "muse7agency"
update_shim = local_bin / "muse7update"

if agency_shim.is_symlink() or agency_shim.is_file():
    print(f"[ROLLBACK] Remove shim {agency_shim}")
    if not dry_run:
        agency_shim.unlink()

if prev_home:
    prev_update_script = Path(prev_home) / "scripts" / "muse7update"
    if prev_update_script.is_file():
        print(f"[ROLLBACK] Repoint {update_shim} -> {prev_update_script}")
        if not dry_run:
            local_bin.mkdir(parents=True, exist_ok=True)
            if update_shim.is_symlink() or update_shim.is_file():
                update_shim.unlink()
            try:
                update_shim.symlink_to(prev_update_script)
            except OSError:
                update_shim.write_text(f'#!/usr/bin/env bash\nexec "{prev_update_script}" "$@"\n', encoding="utf-8")
                update_shim.chmod(0o755)
elif update_shim.is_symlink() or update_shim.is_file():
    print(f"[ROLLBACK] Remove {update_shim} (no previous engine)")
    if not dry_run:
        update_shim.unlink()

# 3. Roll back workspace custom-skills safely using manifest ownership
ws_skills_dir = Path(os.environ.get("MUSE7_WORKSPACE_SKILLS_DIR", home_dir / "workspace" / "custom-skills"))
src_skills = Path(new_home) / "custom-skills" if new_home else (repo_root / "custom-skills")
if manifest_path.is_file():
    rb_res = sync_workspace_skills(
        repo_skills_dir=src_skills,
        workspace_skills_dir=ws_skills_dir,
        manifest_path=manifest_path,
        dry_run=dry_run,
        rollback_only=True,
    )
    print(f"[ROLLBACK] Skills rollback: removed={len(rb_res['removed'])} skipped_preexisting={len(rb_res['skipped_preexisting'])} skipped_modified={len(rb_res['skipped_modified'])}")

# 4. Preserve muse7.db unless --restore-v1-db was explicitly requested
db_path = data_dir / "muse7.db"
if restore_v1:
    v1_path_raw = meta.get("v1_db_backup")
    v1_path = Path(v1_path_raw) if v1_path_raw else (backups_dir / "muse7.v1.pre-upgrade.db")
    if not v1_path.is_file():
        print(f"[ERROR] --restore-v1-db requested but v1 backup missing: {v1_path}", file=sys.stderr)
        sys.exit(1)
    v2_snapshot = backups_dir / "muse7.v2.pre-rollback.db"
    print(f"[ROLLBACK] Snapshotting current DB to {v2_snapshot} and restoring {v1_path}")
    if not dry_run:
        if db_path.is_file():
            tmp_v2 = backups_dir / f".muse7.v2.pre-rollback.{os.getpid()}.tmp"
            with closing(sqlite3.connect(str(db_path))) as src_conn, closing(sqlite3.connect(str(tmp_v2))) as dst_conn:
                src_conn.backup(dst_conn)
            os.replace(tmp_v2, v2_snapshot)
        tmp_restore = db_path.parent / f".muse7.restore.{os.getpid()}.tmp"
        with closing(sqlite3.connect(str(v1_path))) as v1_conn, closing(sqlite3.connect(str(tmp_restore))) as r_conn:
            v1_conn.backup(r_conn)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(db_path) + suffix)
            if sidecar.exists():
                sidecar.unlink()
        os.replace(tmp_restore, db_path)
else:
    print(f"[ROLLBACK] Preserved {db_path} (use --restore-v1-db to revert schema)")

print("[ROLLBACK] Cutover rollback completed.")
PYEOF
    exit 0
fi

echo "[DEPLOY] Source: $REPO_ROOT_ABS"
echo "[DEPLOY] Target: $TARGET_DIR_ABS"
echo "[DEPLOY] DataDir: $DATA_DIR_ABS"
echo "[DEPLOY] HomeDir: $HOME_DIR_ABS"
if [[ $DRY_RUN -eq 1 ]]; then
    echo "[DEPLOY] Mode: DRY-RUN (no changes will be written)"
fi

if [[ $DRY_RUN -eq 1 ]]; then
    if [[ "$REPO_ROOT_ABS" != "$TARGET_DIR_ABS" ]]; then
        if [[ -d "$TARGET_DIR_ABS" ]] && command -v rsync >/dev/null 2>&1; then
            rsync -aniv \
                --exclude="data/" \
                --exclude="*.db*" \
                --exclude=".env*" \
                --exclude="__pycache__/" \
                --exclude="*.pyc" \
                --exclude=".git/" \
                --exclude=".backups/" \
                --exclude="studio_runtime/" \
                --exclude="*.mp4" \
                --exclude="*.m4a" \
                "$REPO_ROOT_ABS/" "$TARGET_DIR_ABS/"
        else
            echo "[DEPLOY] DRY-RUN preview: would sync $REPO_ROOT_ABS -> $TARGET_DIR_ABS"
        fi
    fi

    if [[ $WIRE_HOME -eq 1 ]]; then
        CTL_PY="$TARGET_DIR_ABS/cli/muse7_ctl.py"
        DRY_MUSE_HOME="$TARGET_DIR_ABS"
        if [[ ! -f "$CTL_PY" ]]; then
            CTL_PY="$REPO_ROOT_ABS/cli/muse7_ctl.py"
            DRY_MUSE_HOME="$REPO_ROOT_ABS"
        fi
        echo "[DEPLOY] Running dry-run wire-home integration via $CTL_PY..."
        HOME="$HOME_DIR_ABS" MUSE7_HOME="$DRY_MUSE_HOME" MUSE7_DATA_DIR="$DATA_DIR_ABS" \
            python3 "$CTL_PY" wire-home --home-dir "$HOME_DIR_ABS" --muse7-home "$TARGET_DIR_ABS" --data-dir "$DATA_DIR_ABS" --dry-run --no-shim --json

        if [[ -d "$REPO_ROOT_ABS/custom-skills" ]]; then
            HOME="$HOME_DIR_ABS" PYTHONPATH="$REPO_ROOT_ABS" python3 - "$REPO_ROOT_ABS/custom-skills" "$HOME_DIR_ABS" "$DATA_DIR_ABS" <<'PYEOF'
import json
import os
import sys
from pathlib import Path
from tools.home_wiring import sync_workspace_skills

ws_dir = Path(os.environ.get("MUSE7_WORKSPACE_SKILLS_DIR", Path(sys.argv[2]) / "workspace" / "custom-skills"))
res = sync_workspace_skills(
    repo_skills_dir=Path(sys.argv[1]),
    workspace_skills_dir=ws_dir,
    manifest_path=Path(sys.argv[3]) / "workspace_skills_manifest.json",
    dry_run=True,
)
print(json.dumps({"skills_dry_run": res}, indent=2))
PYEOF
        fi
    fi
    echo "[DEPLOY] Dry-run completed successfully!"
    exit 0
fi

# 1. Prepare data/backups dir and capture pre-cutover state
mkdir -p "$DATA_DIR_ABS/backups"
chmod 0700 "$DATA_DIR_ABS/backups"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)_$$"
HOME_BACKUP_DIR="$DATA_DIR_ABS/backups/cutover_home_$TIMESTAMP"
mkdir -p "$HOME_BACKUP_DIR"

PREV_MUSE7_HOME="$(HOME="$HOME_DIR_ABS" python3 - "$HOME_DIR_ABS" "$TARGET_DIR_ABS" "$DATA_DIR_ABS" <<'PYEOF'
import json
import os
import re
import sys
from pathlib import Path

home_dir = Path(sys.argv[1])
target_dir = Path(sys.argv[2]).resolve()
data_dir = Path(sys.argv[3])

def _detect_from_shim(shim_path: Path) -> str:
    if shim_path.is_symlink():
        try:
            resolved = shim_path.resolve()
            if resolved.name == "muse7update" and resolved.parent.name == "scripts":
                return str(resolved.parent.parent)
        except OSError:
            pass
    elif shim_path.is_file():
        txt = shim_path.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'exec\s+"?([^"\n]+?)/scripts/muse7update"?', txt)
        if m:
            return str(Path(m.group(1)).resolve())
    return ""

cand = _detect_from_shim(home_dir / ".local" / "bin" / "muse7update")
if cand and Path(cand).resolve() != target_dir:
    print(cand)
    sys.exit(0)

legacy_dir = home_dir / "Muse_7"
if legacy_dir.is_dir() and ((legacy_dir / "scripts" / "muse7update").is_file() or (legacy_dir / "cli" / "muse7_ctl.py").is_file()):
    print(str(legacy_dir.resolve()))
    sys.exit(0)

cutovers = sorted((data_dir / "backups").glob("cutover_*.json"))
if cutovers:
    try:
        prev = json.loads(cutovers[-1].read_text(encoding="utf-8")).get("prev_muse7_home") or ""
        if prev and Path(prev).resolve() != target_dir:
            print(prev)
            sys.exit(0)
    except Exception:
        pass
print("")
PYEOF
)"

for cf in "AGENTS.md" "IDENTITY.md" "SOUL.md" "MEMORY.md"; do
    if [[ -f "$HOME_DIR_ABS/$cf" ]]; then
        cp -p "$HOME_DIR_ABS/$cf" "$HOME_BACKUP_DIR/$cf"
    fi
done

# 2. Sync repo files to TARGET_DIR without touching ~/Muse_7 or data/
if [[ "$REPO_ROOT_ABS" != "$TARGET_DIR_ABS" ]]; then
    mkdir -p "$TARGET_DIR_ABS"
    if command -v rsync >/dev/null 2>&1; then
        rsync -a \
            --exclude="data/" \
            --exclude="*.db*" \
            --exclude=".env*" \
            --exclude="__pycache__/" \
            --exclude="*.pyc" \
            --exclude=".git/" \
            --exclude=".backups/" \
            --exclude="studio_runtime/" \
            --exclude="*.mp4" \
            --exclude="*.m4a" \
            "$REPO_ROOT_ABS/" "$TARGET_DIR_ABS/"
    else
        python3 - "$REPO_ROOT_ABS" "$TARGET_DIR_ABS" <<'PYEOF'
import os
import shutil
import sys
from pathlib import Path

src = Path(sys.argv[1])
dst = Path(sys.argv[2])
skip_dirs = {"data", "__pycache__", ".git", ".backups", "studio_runtime"}

for root, dirs, files in os.walk(src):
    root_p = Path(root)
    dirs[:] = [d for d in dirs if d not in skip_dirs]
    rel = root_p.relative_to(src)
    (dst / rel).mkdir(parents=True, exist_ok=True)
    for fn in files:
        if fn.endswith((".pyc", ".mp4", ".m4a")) or ".db" in fn or fn.startswith(".env"):
            continue
        shutil.copy2(root_p / fn, dst / rel / fn)
PYEOF
    fi
    echo "[DEPLOY] Synced repository to $TARGET_DIR_ABS"
else
    echo "[DEPLOY] Target equals source repo root; skipping sync copy."
fi

# 3. Enforce strict executable and non-executable permissions
if [[ -f "$TARGET_DIR_ABS/cli/__init__.py" ]]; then
    chmod 0644 "$TARGET_DIR_ABS/cli/__init__.py"
fi
if [[ -f "$TARGET_DIR_ABS/cli/muse7_ctl.py" ]]; then
    chmod 0755 "$TARGET_DIR_ABS/cli/muse7_ctl.py"
fi
if [[ -d "$TARGET_DIR_ABS/scripts" ]]; then
    find "$TARGET_DIR_ABS/scripts" -maxdepth 1 -type f -exec chmod 0755 {} +
fi
if [[ -d "$TARGET_DIR_ABS/hooks" ]]; then
    find "$TARGET_DIR_ABS/hooks" -maxdepth 1 -type f -exec chmod 0755 {} +
fi

# 4. Initialize SQLite v2 schema (creating v1 backup if applicable) and run doctor --fix
CTL_PY="$TARGET_DIR_ABS/cli/muse7_ctl.py"
if [[ ! -f "$CTL_PY" ]]; then
    echo "[ERROR] Missing CLI entrypoint: $CTL_PY" >&2
    exit 1
fi

if [[ $LOCAL_CHECK -eq 0 ]]; then
    echo "[DEPLOY] Initializing SQLite FTS5 skill index & capability registry..."
    HOME="$HOME_DIR_ABS" MUSE7_HOME="$TARGET_DIR_ABS" MUSE7_DATA_DIR="$DATA_DIR_ABS" \
        python3 "$CTL_PY" init --json

    echo "[DEPLOY] Running post-deploy health check via doctor --fix..."
    HOME="$HOME_DIR_ABS" MUSE7_HOME="$TARGET_DIR_ABS" MUSE7_DATA_DIR="$DATA_DIR_ABS" \
        python3 "$CTL_PY" doctor --fix --json
fi

# 5. Wire home profiles, sync 24 custom-skills with manifest, and install shims
MANIFEST_PATH="$DATA_DIR_ABS/workspace_skills_manifest.json"
if [[ $WIRE_HOME -eq 1 ]]; then
    echo "[DEPLOY] Running wire-home integration..."
    WIRE_ARGS=(
        wire-home
        --home-dir "$HOME_DIR_ABS"
        --muse7-home "$TARGET_DIR_ABS"
        --data-dir "$DATA_DIR_ABS"
        --json
    )
    if [[ $NO_SHIM -eq 1 ]]; then
        WIRE_ARGS+=(--no-shim)
    fi
    HOME="$HOME_DIR_ABS" MUSE7_HOME="$TARGET_DIR_ABS" MUSE7_DATA_DIR="$DATA_DIR_ABS" \
        python3 "$CTL_PY" "${WIRE_ARGS[@]}"

    if [[ -d "$TARGET_DIR_ABS/custom-skills" ]]; then
        echo "[DEPLOY] Syncing workspace custom-skills with ownership manifest..."
        HOME="$HOME_DIR_ABS" PYTHONPATH="$TARGET_DIR_ABS" python3 - "$TARGET_DIR_ABS/custom-skills" "$HOME_DIR_ABS" "$MANIFEST_PATH" <<'PYEOF'
import json
import os
import sys
from pathlib import Path
from tools.home_wiring import sync_workspace_skills

ws_dir = Path(os.environ.get("MUSE7_WORKSPACE_SKILLS_DIR", Path(sys.argv[2]) / "workspace" / "custom-skills"))
res = sync_workspace_skills(
    repo_skills_dir=Path(sys.argv[1]),
    workspace_skills_dir=ws_dir,
    manifest_path=Path(sys.argv[3]),
    dry_run=False,
)
print(json.dumps({"skills_sync": res}, indent=2))
if res.get("status") not in ("OK", "DRY_RUN"):
    sys.exit(1)
PYEOF
    fi
elif [[ $NO_SHIM -eq 0 ]]; then
    HOME="$HOME_DIR_ABS" PYTHONPATH="$TARGET_DIR_ABS" python3 - "$TARGET_DIR_ABS" "$HOME_DIR_ABS" <<'PYEOF'
import json
import sys
from pathlib import Path
from tools.home_wiring import install_command_shim

res = install_command_shim(muse7_home=Path(sys.argv[1]), home_dir=Path(sys.argv[2]), dry_run=False)
print(json.dumps({"shim": res}, indent=2))
if res.get("status") == "ERROR":
    sys.exit(1)
PYEOF
fi

# 6. Write cutover metadata JSON for --rollback-cutover
CUTOVER_META="$DATA_DIR_ABS/backups/cutover_$TIMESTAMP.json"
python3 - "$CUTOVER_META" "$TIMESTAMP" "$PREV_MUSE7_HOME" "$TARGET_DIR_ABS" "$HOME_BACKUP_DIR" "$DATA_DIR_ABS" "$MANIFEST_PATH" <<'PYEOF'
import json
import sys
from pathlib import Path

meta_path = Path(sys.argv[1])
ts = sys.argv[2]
prev_home = sys.argv[3] or None
new_home = sys.argv[4]
home_bkp = sys.argv[5]
data_dir = Path(sys.argv[6])
manifest_path = sys.argv[7]

v1_bkp = data_dir / "backups" / "muse7.v1.pre-upgrade.db"
payload = {
    "timestamp": ts,
    "prev_muse7_home": prev_home,
    "new_muse7_home": new_home,
    "home_backup_dir": home_bkp,
    "v1_db_backup": str(v1_bkp) if v1_bkp.is_file() else None,
    "manifest_path": manifest_path,
}
meta_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
print(f"[DEPLOY] Wrote cutover metadata: {meta_path}")
PYEOF

# 7. Optional remote push
if [[ -n "$TARGET_HOST" ]]; then
    echo "[DEPLOY] Pushing to remote host: $TARGET_HOST..."
    rsync -az --exclude="data/" --exclude="*.db*" --exclude=".env*" --exclude=".git/" "$TARGET_DIR_ABS/" "$TARGET_HOST:$TARGET_DIR_ABS/"
fi

echo "[DEPLOY] Deployment completed successfully!"
