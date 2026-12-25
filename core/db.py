"""SQLite WAL connection and transaction-safe v1 -> v3 schema migrator for Muse7-Agency."""
import logging
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Optional, Set, Tuple

SCHEMA_VERSION = 3

_SCHEMA_INIT_CACHE: Set[Tuple[str, int]] = set()

_EVIDENCE_LEDGER_ADDITIVE_COLS: Tuple[Tuple[str, str], ...] = (
    ("command_kind", "TEXT NOT NULL DEFAULT 'other'"),
    ("command_summary", "TEXT NOT NULL DEFAULT ''"),
    ("exit_code", "INTEGER"),
    ("duration_ms", "REAL"),
    ("peak_rss_mib", "REAL"),
    ("trace_id", "TEXT NOT NULL DEFAULT ''"),
)

_JOURNAL_PRAGMA_RE = re.compile(r"(?im)^\s*PRAGMA\s+journal_mode\s*=[^;]*;\s*$")

_TREND_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS trend_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL,
    generated_at TEXT NOT NULL,
    source_page TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    sample_json TEXT NOT NULL DEFAULT '{}',
    findings_json TEXT NOT NULL DEFAULT '[]',
    anti_patterns_json TEXT NOT NULL DEFAULT '[]',
    limits_json TEXT NOT NULL DEFAULT '[]',
    payload_json TEXT NOT NULL,
    synced_at REAL NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS trend_formulas (
    formula_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    markets_json TEXT NOT NULL,
    platforms_json TEXT NOT NULL,
    aspect TEXT NOT NULL,
    duration_target REAL,
    duration_min REAL,
    duration_max REAL,
    first_cut_s REAL,
    shots INTEGER,
    motion_by_0_2s INTEGER NOT NULL DEFAULT 1,
    hook_0_3s TEXT NOT NULL DEFAULT '',
    structure_json TEXT NOT NULL DEFAULT '[]',
    audio TEXT NOT NULL DEFAULT '',
    narration INTEGER NOT NULL DEFAULT 0,
    on_screen_text TEXT NOT NULL DEFAULT '',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    examples_json TEXT NOT NULL DEFAULT '[]',
    ai_production TEXT NOT NULL DEFAULT '',
    formula_json TEXT NOT NULL,
    FOREIGN KEY (snapshot_id) REFERENCES trend_snapshots(snapshot_id)
);
"""
_V3_FORMULA_ID_TABLES: Tuple[str, ...] = ("publish_metrics", "content_versions")


def connect_db(db_path: Path, timeout: float = 10.0) -> sqlite3.Connection:
    """Open an SQLite connection with WAL mode, busy timeout, temp_store=FILE, and foreign_keys=ON."""
    resolved = db_path.resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(resolved), timeout=timeout)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 10000;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA temp_store = FILE;")
        conn.execute("PRAGMA foreign_keys = ON;")
    except sqlite3.Error as exc:
        logging.getLogger(__name__).debug("SQLite pragma setup failed: %s", exc)
    return conn


def _default_schema_path() -> Path:
    return Path(__file__).resolve().parent.parent / "memory" / "schema.sql"


def _strip_journal_mode_pragmas(schema_sql: str) -> str:
    return _JOURNAL_PRAGMA_RE.sub("", schema_sql)


def _create_v1_backup_once(conn: sqlite3.Connection, db_path: Path) -> None:
    backups_dir = db_path.parent / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(backups_dir, 0o700)
    except OSError as exc:
        logging.getLogger(__name__).debug("Failed to chmod %s: %s", backups_dir, exc)
    bkp = backups_dir / "muse7.v1.pre-upgrade.db"
    if bkp.exists():
        return
    tmp_bkp = backups_dir / f".muse7.v1.pre-upgrade.{os.getpid()}.tmp"
    try:
        with closing(sqlite3.connect(str(tmp_bkp))) as bkp_conn:
            conn.backup(bkp_conn)
        os.replace(tmp_bkp, bkp)
    except Exception:
        try:
            if tmp_bkp.exists():
                tmp_bkp.unlink()
        except OSError as exc:
            logging.getLogger(__name__).debug("Failed to unlink temp backup %s: %s", tmp_bkp, exc)
        raise


def _create_v2_backup_once(conn: sqlite3.Connection, db_path: Path) -> None:
    backups_dir = db_path.parent / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(backups_dir, 0o700)
    except OSError as exc:
        logging.getLogger(__name__).debug("Failed to chmod %s: %s", backups_dir, exc)
    bkp = backups_dir / "muse7.v2.pre-upgrade.db"
    if bkp.exists():
        return
    tmp_bkp = backups_dir / f".muse7.v2.pre-upgrade.{os.getpid()}.tmp"
    try:
        with closing(sqlite3.connect(str(tmp_bkp))) as bkp_conn:
            conn.backup(bkp_conn)
        os.replace(tmp_bkp, bkp)
    except Exception:
        try:
            if tmp_bkp.exists():
                tmp_bkp.unlink()
        except OSError as exc:
            logging.getLogger(__name__).debug("Failed to unlink temp backup %s: %s", tmp_bkp, exc)
        raise


def _apply_additive_columns(conn: sqlite3.Connection, tables: Set[str]) -> None:
    if "evidence_ledger" not in tables and "capabilities" not in tables:
        return
    conn.execute("BEGIN IMMEDIATE;")
    try:
        if "evidence_ledger" in tables:
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(evidence_ledger);").fetchall()
            }
            for col_name, col_def in _EVIDENCE_LEDGER_ADDITIVE_COLS:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE evidence_ledger ADD COLUMN {col_name} {col_def};")

        if "capabilities" in tables:
            cap_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(capabilities);").fetchall()
            }
            if "locked" not in cap_cols:
                conn.execute(
                    "ALTER TABLE capabilities ADD COLUMN locked INTEGER NOT NULL DEFAULT 0;"
                )
        conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise


def _apply_v3_additive(conn: sqlite3.Connection) -> None:
    """Additive v3 tables/columns: TrendRadar cache and formula_id on publish/iterate rows."""
    conn.executescript(_TREND_TABLES_SQL)
    tables = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
    }
    for table in _V3_FORMULA_ID_TABLES:
        if table not in tables:
            continue
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table});").fetchall()}
        if "formula_id" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN formula_id TEXT NOT NULL DEFAULT '';")
    conn.commit()


def ensure_schema(
    db_path: Path,
    schema_path: Optional[Path] = None,
    schema_version: int = SCHEMA_VERSION,
) -> None:
    """Ensure schema is initialized and migrated safely up to schema_version."""
    resolved = db_path.resolve()
    target_schema = schema_path if schema_path is not None else _default_schema_path()
    cache_key = (str(resolved), schema_version)

    if cache_key in _SCHEMA_INIT_CACHE and resolved.exists() and resolved.stat().st_size > 0:
        with closing(connect_db(resolved)) as check_conn:
            ver_row = check_conn.execute("PRAGMA user_version;").fetchone()
            ver = int(ver_row[0]) if ver_row and ver_row[0] is not None else 0
            if ver >= schema_version:
                _apply_v3_additive(check_conn)
                return

    existed_nonempty = resolved.exists() and resolved.stat().st_size > 0

    with closing(connect_db(resolved)) as conn:
        row = conn.execute("PRAGMA user_version;").fetchone()
        current_ver = int(row[0]) if row and row[0] is not None else 0

        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        }

        if (
            schema_version >= 2
            and existed_nonempty
            and current_ver < 2
            and ("evidence_ledger" in tables or "memory_entries" in tables)
        ):
            _create_v1_backup_once(conn, resolved)

        if (
            schema_version >= 3
            and existed_nonempty
            and current_ver == 2
            and ("evidence_ledger" in tables or "memory_entries" in tables)
        ):
            _create_v2_backup_once(conn, resolved)

        if current_ver < schema_version:
            _apply_additive_columns(conn, tables)

        core_tables = {"memory_entries", "evidence_ledger", "skills_index", "capabilities"}
        tables_exist = bool(core_tables & tables)

        if current_ver < schema_version or not tables_exist:
            if target_schema.exists():
                raw_sql = target_schema.read_text(encoding="utf-8")
                cleaned_sql = _strip_journal_mode_pragmas(raw_sql)
                conn.executescript(cleaned_sql)
            conn.execute(f"PRAGMA user_version = {int(schema_version)};")
            conn.commit()
        _apply_v3_additive(conn)

    _SCHEMA_INIT_CACHE.add(cache_key)
