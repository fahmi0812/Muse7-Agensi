"""Transaction-safe SQLite v1 -> v2 migration tests."""
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.db import SCHEMA_VERSION, connect_db, ensure_schema
from core.factgate import FactGate
from memory.ledger_fts5 import MemoryStore
from registry.capability_registry import CapabilityRegistry
from registry.skill_router import SkillRouter

V1_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS evidence_ledger (
    evidence_id TEXT PRIMARY KEY,
    task_name TEXT NOT NULL,
    status TEXT NOT NULL,
    stdout_sha256 TEXT NOT NULL,
    watched_files_json TEXT NOT NULL,
    command_kind TEXT NOT NULL DEFAULT 'other',
    timestamp REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_entries (
    entry_id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    content TEXT NOT NULL,
    metadata_json TEXT,
    timestamp REAL NOT NULL,
    expires_at REAL,
    status TEXT NOT NULL DEFAULT 'active'
);

CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    entry_id UNINDEXED,
    content,
    category,
    tokenize="unicode61"
);

CREATE TRIGGER IF NOT EXISTS memory_ai AFTER INSERT ON memory_entries BEGIN
    INSERT INTO memory_fts(entry_id, content, category) VALUES (new.entry_id, new.content, new.category);
END;

CREATE TRIGGER IF NOT EXISTS memory_au AFTER UPDATE ON memory_entries BEGIN
    DELETE FROM memory_fts WHERE entry_id = old.entry_id;
    INSERT INTO memory_fts(entry_id, content, category) VALUES (new.entry_id, new.content, new.category);
END;

CREATE TRIGGER IF NOT EXISTS memory_ad AFTER DELETE ON memory_entries BEGIN
    DELETE FROM memory_fts WHERE entry_id = old.entry_id;
END;

CREATE TABLE IF NOT EXISTS session_summaries (
    session_id TEXT PRIMARY KEY,
    summary_text TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS skills_index (
    skill_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'AVAILABLE'
);

CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(
    skill_id UNINDEXED,
    domain,
    name,
    description,
    tokenize="unicode61"
);

CREATE TRIGGER IF NOT EXISTS skills_ai AFTER INSERT ON skills_index BEGIN
    INSERT INTO skills_fts(skill_id, domain, name, description) VALUES (new.skill_id, new.domain, new.name, new.description);
END;

CREATE TRIGGER IF NOT EXISTS skills_au AFTER UPDATE ON skills_index BEGIN
    DELETE FROM skills_fts WHERE skill_id = old.skill_id;
    INSERT INTO skills_fts(skill_id, domain, name, description) VALUES (new.skill_id, new.domain, new.name, new.description);
END;

CREATE TRIGGER IF NOT EXISTS skills_ad AFTER DELETE ON skills_index BEGIN
    DELETE FROM skills_fts WHERE skill_id = old.skill_id;
END;

CREATE TABLE IF NOT EXISTS capabilities (
    capability_id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    details TEXT
);
"""


class TestDBV2Migration(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name)
        self.db_path = self.data_dir / "muse7.db"

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _build_v1_db(self) -> None:
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            conn.executescript(V1_SCHEMA_SQL)
            conn.execute(
                "INSERT INTO evidence_ledger (evidence_id, task_name, status, stdout_sha256, watched_files_json, command_kind, timestamp) "
                "VALUES ('ev_v1', 'legacy_task', 'ATTESTED', 'deadbeef', '{}', 'test', 100.0);"
            )
            conn.execute(
                "INSERT INTO memory_entries (entry_id, category, content, metadata_json, timestamp, expires_at, status) "
                "VALUES ('mem_v1', 'notes', 'Legacy v1 memory entry about virtio balloon', '{}', 100.0, NULL, 'active');"
            )
            conn.execute(
                "INSERT INTO capabilities (capability_id, type, name, status, details) "
                "VALUES ('media.generate_video', 'connector', 'media.generate_video', 'BLOCKED_REGION', 'legacy');"
            )
            conn.execute("PRAGMA user_version = 1;")
            conn.commit()

    def test_v1_to_v2_migration_and_write_once_backup(self):
        self._build_v1_db()

        store = MemoryStore(self.db_path)
        fg = FactGate(self.db_path)
        reg = CapabilityRegistry(self.db_path)
        router = SkillRouter(self.db_path, REPO_ROOT / "registry" / "synonyms_id_en.json")

        bkp = self.data_dir / "backups" / "muse7.v1.pre-upgrade.db"
        self.assertTrue(bkp.is_file())
        bkp_mtime_ns = bkp.stat().st_mtime_ns
        bkp_bytes = bkp.read_bytes()

        with closing(sqlite3.connect(str(bkp))) as bconn:
            ic = bconn.execute("PRAGMA integrity_check;").fetchone()[0]
            self.assertEqual(ic, "ok")
            bver = bconn.execute("PRAGMA user_version;").fetchone()[0]
            self.assertEqual(bver, 1)

        # Second ensure_schema must NOT overwrite the write-once v1 backup
        ensure_schema(self.db_path, REPO_ROOT / "memory" / "schema.sql", schema_version=SCHEMA_VERSION)
        self.assertEqual(bkp.stat().st_mtime_ns, bkp_mtime_ns)
        self.assertEqual(bkp.read_bytes(), bkp_bytes)

        with closing(connect_db(self.db_path)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version;").fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(conn.execute("PRAGMA integrity_check;").fetchone()[0], "ok")

            ev_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(evidence_ledger);").fetchall()
            }
            for col in (
                "command_kind",
                "command_summary",
                "exit_code",
                "duration_ms",
                "peak_rss_mib",
                "trace_id",
            ):
                self.assertIn(col, ev_cols)

            cap_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(capabilities);").fetchall()
            }
            self.assertIn("locked", cap_cols)

            tables = {
                r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
            }
            for creator_table in ("learned_rules", "publish_metrics", "content_versions"):
                self.assertIn(creator_table, tables)

            v1_ev = conn.execute(
                "SELECT evidence_id, task_name, status, command_kind FROM evidence_ledger WHERE evidence_id = 'ev_v1';"
            ).fetchone()
            self.assertEqual(v1_ev["task_name"], "legacy_task")
            self.assertEqual(v1_ev["command_kind"], "test")

        # Verify all stores operate cleanly on upgraded v2 DB
        status, _ = fg.verify_witness("ev_v1")
        self.assertEqual(status, "ATTESTED")

        hits = store.search("virtio balloon", limit=5)
        self.assertTrue(any(h["entry_id"] == "mem_v1" for h in hits))

        trend_id = store.add_entry(
            category="research:trend:linux",
            content="Linux ballooning memory spikes",
            ttl_hours=720.0,
        )
        other_id = store.add_entry(category="notes", content="Linux desktop setup", ttl_hours=24.0)
        trend_hits = store.search("linux", limit=10, category_prefix="research:trend:")
        self.assertTrue(any(h["entry_id"] == trend_id for h in trend_hits))
        self.assertFalse(any(h["entry_id"] == other_id for h in trend_hits))

        self.assertIn("media.generate_video", reg.get_summary())
        router.build_index(
            custom_skills_dir=self.data_dir / "no_skills",
            catalog_path=REPO_ROOT / "registry" / "skill_catalog.json",
        )
        self.assertGreater(len(router.route("pdf document", top_k=3)), 0)

    def test_v1_six_column_evidence_ledger_without_command_kind(self):
        legacy_db = self.data_dir / "legacy_6col.db"
        with closing(sqlite3.connect(str(legacy_db))) as conn:
            conn.execute(
                """
                CREATE TABLE evidence_ledger (
                    evidence_id TEXT PRIMARY KEY,
                    task_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stdout_sha256 TEXT NOT NULL,
                    watched_files_json TEXT NOT NULL,
                    timestamp REAL NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT INTO evidence_ledger VALUES ('ev_6', 't6', 'ATTESTED', 'abc', '{}', 1.0);"
            )
            conn.commit()

        fg = FactGate(legacy_db)
        status, _ = fg.verify_witness("ev_6")
        self.assertEqual(status, "ATTESTED")


if __name__ == "__main__":
    unittest.main()
