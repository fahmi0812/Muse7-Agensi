"""Integration tests for /home/hatch side-by-side cutover, skill sync, and rollback."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from memory.ledger_fts5 import MemoryStore
from tools.home_wiring import BEGIN_MARKER, DEFAULT_IDENTITY_ROLE, END_MARKER, LEGACY_IDENTITY_ROLE


def _create_v1_database(db_path: Path) -> None:
    """Create a genuine v1 Muse 7 SQLite database (6-col evidence_ledger, no capabilities.locked)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE evidence_ledger (
                evidence_id TEXT PRIMARY KEY,
                task_name TEXT NOT NULL,
                status TEXT NOT NULL,
                stdout_sha256 TEXT NOT NULL,
                watched_files_json TEXT NOT NULL,
                timestamp REAL NOT NULL
            );
            CREATE TABLE memory_entries (
                entry_id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                content TEXT NOT NULL,
                metadata_json TEXT,
                timestamp REAL NOT NULL,
                expires_at REAL,
                status TEXT NOT NULL DEFAULT 'active'
            );
            CREATE VIRTUAL TABLE memory_fts USING fts5(
                entry_id UNINDEXED,
                content,
                category,
                tokenize="unicode61"
            );
            CREATE TRIGGER memory_ai AFTER INSERT ON memory_entries BEGIN
                INSERT INTO memory_fts(entry_id, content, category) VALUES (new.entry_id, new.content, new.category);
            END;
            CREATE TABLE session_summaries (
                session_id TEXT PRIMARY KEY,
                summary_text TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE skills_index (
                skill_id TEXT PRIMARY KEY,
                domain TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'AVAILABLE'
            );
            CREATE VIRTUAL TABLE skills_fts USING fts5(
                skill_id UNINDEXED,
                domain,
                name,
                description,
                tokenize="unicode61"
            );
            CREATE TABLE capabilities (
                capability_id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                name TEXT NOT NULL,
                status TEXT NOT NULL,
                details TEXT
            );
            INSERT INTO evidence_ledger (evidence_id, task_name, status, stdout_sha256, watched_files_json, timestamp)
            VALUES ('ev_v1', 'v1_task', 'ATTESTED', 'abc123', '{}', 1700000000.0);
            INSERT INTO memory_entries (entry_id, category, content, metadata_json, timestamp, expires_at, status)
            VALUES ('mem_v1', 'user', 'Pre-cutover v1 memory fact preserved', NULL, 1700000000.0, NULL, 'active');
            PRAGMA user_version = 1;
            """
        )
        conn.commit()


class TestDeployCutoverAndRollback(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "hatch_home"
        self.home.mkdir(parents=True)
        self.data_dir = self.home / ".muse7"
        self.legacy_muse = self.home / "Muse_7"
        self.new_muse = self.home / "Muse7-Agency"

        # 1. Legacy ~/Muse_7 tree + ~/.local/bin/muse7update symlink
        (self.legacy_muse / "scripts").mkdir(parents=True)
        (self.legacy_muse / "cli").mkdir(parents=True)
        legacy_update = self.legacy_muse / "scripts" / "muse7update"
        legacy_update.write_text("#!/usr/bin/env bash\necho 'legacy-muse7-update'\n", encoding="utf-8")
        legacy_update.chmod(0o755)
        (self.legacy_muse / "cli" / "muse7_ctl.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")

        local_bin = self.home / ".local" / "bin"
        local_bin.mkdir(parents=True)
        (local_bin / "muse7update").symlink_to(legacy_update)

        # 2. v1 muse7.db
        _create_v1_database(self.data_dir / "muse7.db")

        # 3. Pre-wired profile files including 1,650+ B user MEMORY.md with legacy browser-use lines & LEGACY_IDENTITY_ROLE
        self.user_note_pad = "User durable note: keep forensic contrast crisp. " + ("X" * 1650)
        self.orig_memory = (
            "## Preferences\n"
            "- Browser default: `browser-use` CLI/MCP lokal (Chromium lokal); boleh pivot otomatis jika gagal 2x sesuai Circuit Breaker.\n"
            "- Tutup tab browser tak terpakai saat bekerja agar RAM & cache tetap ringan.\n"
            f"- {self.user_note_pad}\n\n"
            f"{BEGIN_MARKER}\n- Old Muse 7 memory block\n{END_MARKER}\n"
        )
        self.orig_identity = f"{BEGIN_MARKER}\nName: Muse\nRole: {LEGACY_IDENTITY_ROLE}\n{END_MARKER}\n"
        self.orig_agents = f"# Custom Agents Header\n\n{BEGIN_MARKER}\n- Old Muse 7 agents block\n{END_MARKER}\n"
        self.orig_soul = f"# Custom Soul Header\n\n{BEGIN_MARKER}\nOld Muse 7 soul block\n{END_MARKER}\n"

        (self.home / "MEMORY.md").write_text(self.orig_memory, encoding="utf-8")
        (self.home / "IDENTITY.md").write_text(self.orig_identity, encoding="utf-8")
        (self.home / "AGENTS.md").write_text(self.orig_agents, encoding="utf-8")
        (self.home / "SOUL.md").write_text(self.orig_soul, encoding="utf-8")

        # 4. Pre-existing user skill in ~/workspace/custom-skills/my-user-skill/SKILL.md
        self.user_skill = self.home / "workspace" / "custom-skills" / "my-user-skill" / "SKILL.md"
        self.user_skill.parent.mkdir(parents=True)
        self.user_skill.write_text("---\nname: My User Skill\ndescription: Custom user playbook\n---\nKeep me.\n", encoding="utf-8")

        self.deploy_sh = REPO_ROOT / "scripts" / "deploy_to_muse.sh"

    def tearDown(self):
        self.tmp.cleanup()

    def test_side_by_side_cutover_and_safe_rollback(self):
        env = os.environ.copy()
        env["MUSE7_NO_GLOBAL_SHIM"] = "1"

        # 1. Execute side-by-side cutover
        res_cut = subprocess.run(
            [
                "bash",
                str(self.deploy_sh),
                "--target",
                str(self.new_muse),
                "--data-dir",
                str(self.data_dir),
                "--home-dir",
                str(self.home),
                "--wire-home",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_cut.returncode, 0, res_cut.stdout + "\n" + res_cut.stderr)

        # Legacy ~/Muse_7 must remain untouched
        self.assertIn("legacy-muse7-update", (self.legacy_muse / "scripts" / "muse7update").read_text(encoding="utf-8"))

        # v1 backup created & v2 migration applied
        v1_bkp = self.data_dir / "backups" / "muse7.v1.pre-upgrade.db"
        self.assertTrue(v1_bkp.is_file())
        with closing(sqlite3.connect(str(v1_bkp))) as b_conn:
            self.assertEqual(b_conn.execute("PRAGMA integrity_check;").fetchone()[0].lower(), "ok")
            self.assertEqual(b_conn.execute("PRAGMA user_version;").fetchone()[0], 1)

        with closing(sqlite3.connect(str(self.data_dir / "muse7.db"))) as v2_conn:
            self.assertEqual(v2_conn.execute("PRAGMA user_version;").fetchone()[0], 2)
            cap_cols = {r[1] for r in v2_conn.execute("PRAGMA table_info(capabilities);").fetchall()}
            self.assertIn("locked", cap_cols)
            mem_rows = v2_conn.execute("SELECT entry_id FROM memory_entries;").fetchall()
            self.assertIn("mem_v1", [r[0] for r in mem_rows])

        # MEMORY.md: legacy browser-use scrubbed, >1,650 B user notes intact
        mem_after = (self.home / "MEMORY.md").read_text(encoding="utf-8")
        self.assertNotIn("browser-use", mem_after)
        self.assertNotIn("Tutup tab browser tak terpakai", mem_after)
        self.assertIn(self.user_note_pad, mem_after)

        # IDENTITY.md: legacy Role upgraded
        id_after = (self.home / "IDENTITY.md").read_text(encoding="utf-8")
        self.assertIn(DEFAULT_IDENTITY_ROLE, id_after)
        self.assertNotIn(LEGACY_IDENTITY_ROLE, id_after)

        # Custom skills: user skill intact + 25 regular-file managed skills installed
        self.assertTrue(self.user_skill.is_file())
        self.assertIn("Keep me.", self.user_skill.read_text(encoding="utf-8"))
        ws_skills = self.home / "workspace" / "custom-skills"
        managed_dirs = [p for p in ws_skills.iterdir() if p.is_dir() and p.name != "my-user-skill"]
        self.assertEqual(len(managed_dirs), 25)
        for md in managed_dirs:
            sk_file = md / "SKILL.md"
            self.assertTrue(sk_file.is_file() and not sk_file.is_symlink())

        # Both shims installed and functional
        agency_shim = self.home / ".local" / "bin" / "muse7agency"
        update_shim = self.home / ".local" / "bin" / "muse7update"
        self.assertTrue(agency_shim.exists())
        self.assertTrue(update_shim.exists())
        self.assertEqual(agency_shim.resolve(), (self.new_muse / "scripts" / "muse7agency").resolve())
        self.assertEqual(update_shim.resolve(), (self.new_muse / "scripts" / "muse7update").resolve())

        shim_env = env.copy()
        shim_env["HOME"] = str(self.home)
        shim_env["MUSE7_DATA_DIR"] = str(self.data_dir)
        shim_env.pop("MUSE7_HOME", None)
        res_ag = subprocess.run([str(agency_shim), "route", "shorts", "--json"], env=shim_env, capture_output=True, text=True)
        self.assertEqual(res_ag.returncode, 0, res_ag.stderr)
        self.assertIn("muse7-video-agency", res_ag.stdout)

        res_up = subprocess.run([str(update_shim), "--help"], env=shim_env, capture_output=True, text=True)
        self.assertEqual(res_up.returncode, 0, res_up.stderr)

        # Cutover metadata exists
        cutovers = sorted((self.data_dir / "backups").glob("cutover_*.json"))
        self.assertGreaterEqual(len(cutovers), 1)
        meta = json.loads(cutovers[-1].read_text(encoding="utf-8"))
        self.assertEqual(meta["prev_muse7_home"], str(self.legacy_muse.resolve()))

        # 2. Add a post-cutover memory entry
        store = MemoryStore(self.data_dir / "muse7.db")
        post_id = store.add_entry("knowledge", "Post-cutover studio metric retained after rollback", ttl_hours=None)
        self.assertTrue(post_id)

        # 3. Rollback cutover (default: preserve muse7.db)
        res_rb = subprocess.run(
            [
                "bash",
                str(self.deploy_sh),
                "--rollback-cutover",
                "--data-dir",
                str(self.data_dir),
                "--home-dir",
                str(self.home),
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_rb.returncode, 0, res_rb.stdout + "\n" + res_rb.stderr)

        # Home profile files restored to Muse 7 originals
        self.assertEqual((self.home / "MEMORY.md").read_text(encoding="utf-8"), self.orig_memory)
        self.assertEqual((self.home / "IDENTITY.md").read_text(encoding="utf-8"), self.orig_identity)
        self.assertEqual((self.home / "AGENTS.md").read_text(encoding="utf-8"), self.orig_agents)
        self.assertEqual((self.home / "SOUL.md").read_text(encoding="utf-8"), self.orig_soul)

        # Shims repointed / removed
        self.assertFalse(agency_shim.exists() or agency_shim.is_symlink())
        self.assertEqual(update_shim.resolve(), (self.legacy_muse / "scripts" / "muse7update").resolve())

        # User skill preserved; 25 unmodified managed skills removed
        self.assertTrue(self.user_skill.is_file())
        remaining_managed = [p for p in ws_skills.iterdir() if p.is_dir() and p.name != "my-user-skill"]
        self.assertEqual(remaining_managed, [])

        # Post-cutover memory entry survived default rollback
        with closing(sqlite3.connect(str(self.data_dir / "muse7.db"))) as rb_conn:
            ids = {r[0] for r in rb_conn.execute("SELECT entry_id FROM memory_entries;").fetchall()}
            self.assertIn(post_id, ids)
            self.assertIn("mem_v1", ids)

        # 4. Rollback with --restore-v1-db snapshots muse7.v2.pre-rollback.db and restores v1 DB
        res_rb_v1 = subprocess.run(
            [
                "bash",
                str(self.deploy_sh),
                "--rollback-cutover",
                "--restore-v1-db",
                "--data-dir",
                str(self.data_dir),
                "--home-dir",
                str(self.home),
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_rb_v1.returncode, 0, res_rb_v1.stdout + "\n" + res_rb_v1.stderr)

        v2_snap = self.data_dir / "backups" / "muse7.v2.pre-rollback.db"
        self.assertTrue(v2_snap.is_file())
        with closing(sqlite3.connect(str(v2_snap))) as s_conn:
            self.assertEqual(s_conn.execute("PRAGMA user_version;").fetchone()[0], 2)
            snap_ids = {r[0] for r in s_conn.execute("SELECT entry_id FROM memory_entries;").fetchall()}
            self.assertIn(post_id, snap_ids)

        with closing(sqlite3.connect(str(self.data_dir / "muse7.db"))) as restored_conn:
            self.assertEqual(restored_conn.execute("PRAGMA user_version;").fetchone()[0], 1)
            restored_ids = {r[0] for r in restored_conn.execute("SELECT entry_id FROM memory_entries;").fetchall()}
            self.assertIn("mem_v1", restored_ids)
            self.assertNotIn(post_id, restored_ids)

    def test_fresh_install_rollback_removes_memory_marker_block(self):
        env = os.environ.copy()
        env["MUSE7_NO_GLOBAL_SHIM"] = "1"
        fresh_home = self.root / "fresh_home"
        fresh_home.mkdir(parents=True)
        fresh_data = fresh_home / ".muse7"
        fresh_target = fresh_home / "Muse7-Agency"

        res_cut = subprocess.run(
            [
                "bash",
                str(self.deploy_sh),
                "--target",
                str(fresh_target),
                "--data-dir",
                str(fresh_data),
                "--home-dir",
                str(fresh_home),
                "--wire-home",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_cut.returncode, 0, res_cut.stdout + "\n" + res_cut.stderr)
        mem_file = fresh_home / "MEMORY.md"
        self.assertTrue(mem_file.is_file())
        self.assertIn(BEGIN_MARKER, mem_file.read_text(encoding="utf-8"))

        res_rb = subprocess.run(
            [
                "bash",
                str(self.deploy_sh),
                "--rollback-cutover",
                "--data-dir",
                str(fresh_data),
                "--home-dir",
                str(fresh_home),
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_rb.returncode, 0, res_rb.stdout + "\n" + res_rb.stderr)

        for fname in ("AGENTS.md", "IDENTITY.md", "SOUL.md", "MEMORY.md"):
            p = fresh_home / fname
            if p.is_file():
                self.assertNotIn(BEGIN_MARKER, p.read_text(encoding="utf-8"))
        self.assertFalse(mem_file.exists())


if __name__ == "__main__":
    unittest.main()
