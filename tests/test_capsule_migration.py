"""Wave 4 tests for portable account-migration capsules, encryption, tar hardening, rollback, and CLI E2E."""
from contextlib import closing
import gc
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import Muse7Config
from core.db import SCHEMA_VERSION
from memory.ledger_fts5 import MemoryStore
from studio.onboarding import apply_onboarding_step, quick_roll_character
from studio.presets import load_locations_catalog, save_custom_catalog_item
from tools.capsule import export_capsule, import_capsule, inspect_capsule, probe_openssl_pbkdf2
from tools.home_wiring import extract_outside_marker_sections, wire_home_files
from tools.security_scanner import scan_path


def _make_cfg(root: Path, tag: str) -> Muse7Config:
    data_dir = root / f"data_{tag}"
    studio_dir = data_dir / "studio"
    your_files_dir = root / f"your_files_{tag}"
    with mock.patch.dict(
        os.environ,
        {
            "MUSE7_HOME": str(REPO_ROOT),
            "MUSE7_DATA_DIR": str(data_dir),
            "MUSE7_STUDIO_DIR": str(studio_dir),
            "MUSE7_YOUR_FILES_DIR": str(your_files_dir),
        },
        clear=False,
    ):
        cfg = Muse7Config()
    cfg.ensure_runtime_dirs()
    return cfg


def _minimal_png_bytes() -> bytes:
    import struct
    import zlib

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    idat = _chunk(b"IDAT", zlib.compress(b"\x00\x11\x22\x33"))
    iend = _chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + ihdr + idat + iend


def _write_tar_with_entries(tar_path: Path, entries: list) -> None:
    with tarfile.open(tar_path, "w:gz") as tf:
        for info, payload in entries:
            if payload is not None:
                tf.addfile(info, io.BytesIO(payload))
            else:
                tf.addfile(info)


class TestCapsuleMigration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()
        gc.collect()

    def _populate_host_a(self, cfg_a: Muse7Config, home_a: Path) -> dict:
        home_a.mkdir(parents=True, exist_ok=True)
        wire_home_files(muse7_home=REPO_ROOT, home_dir=home_a, data_dir=cfg_a.data_dir)

        user_prose = {
            "SOUL.md": "# Soul Notes A\nKeep calm studio cadence.\n",
            "IDENTITY.md": "Name: Sora Host\nRole: Tech Creator\n",
            "MEMORY.md": "## Creator Notes\nPrefer misty dawn backgrounds.\n",
            "AGENTS.md": "## Custom Rule\nAlways double-check audio sync.\n",
        }
        for fname, extra_prose in user_prose.items():
            fp = home_a / fname
            fp.write_text(fp.read_text(encoding="utf-8") + "\n" + extra_prose, encoding="utf-8")

        store = MemoryStore(cfg_a.db_path)
        store.init_schema()
        store.add_entry("knowledge", "Host A durable fact alpha", ttl_hours=48.0)

        # Write a second row with autocheckpoint disabled so it resides in -wal before sqlite3.backup()
        with closing(sqlite3.connect(str(cfg_a.db_path))) as wal_conn:
            wal_conn.execute("PRAGMA wal_autocheckpoint = 0;")
            wal_conn.execute(
                "INSERT INTO memory_entries (entry_id, category, content, metadata_json, timestamp, expires_at, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?);",
                ("mem_wal_uncheckpointed", "knowledge", "Host A WAL-resident fact beta", "{}", 1000.0, None, "active"),
            )
            wal_conn.commit()

        s1 = apply_onboarding_step(cfg_a, home_a, 1, {"visual_mode": "photorealistic_fictional"})
        self.assertEqual(s1["current_step"], 2)
        quick_roll_character(cfg_a, "travel-storyteller", "Sora Host", visual_mode="photorealistic_fictional", slug="sora-host")
        char_dir = cfg_a.characters_dir / "sora-host"
        os.chmod(char_dir, 0o700)
        s00_path = char_dir / "s00.png"
        s00_path.write_bytes(_minimal_png_bytes())
        os.chmod(s00_path, 0o600)

        save_custom_catalog_item(
            kind="location",
            item_id="loc-custom-cedar-loft",
            label="Cedar Cloud Loft",
            prompt_tokens="minimalist cedar loft floating above misty pine ridge",
            extra={"category": "home_interior"},
            data_dir=cfg_a.data_dir,
        )

        skill_dir = cfg_a.user_skills_dir / "custom-caption-tuner"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: Custom Caption Tuner\ndomain: studio\ndescription: Tune subtitle timing.\n---\n\nRun checks.\n",
            encoding="utf-8",
        )
        return user_prose

    def test_default_export_and_cross_host_import_dry_run_merge_replace(self) -> None:
        home_a = self.root / "home_alpha_box"
        home_b = self.root / "home_beta_destination"
        cfg_a = _make_cfg(self.root, "a")
        cfg_b = _make_cfg(self.root, "b")
        user_prose = self._populate_host_a(cfg_a, home_a)

        repo_skill_snapshot = sorted(p.relative_to(REPO_ROOT).as_posix() for p in (REPO_ROOT / "custom-skills").rglob("*") if p.is_file())

        exp = export_capsule(cfg_a, home_dir=home_a)
        self.assertTrue(exp["ok"])
        capsule_path = Path(exp["capsule_path"])
        sha_path = Path(exp["sha256_path"])
        self.assertTrue(capsule_path.name.endswith(".tar.gz"))
        self.assertTrue(capsule_path.is_file())
        self.assertTrue(sha_path.is_file())
        self.assertEqual(stat.S_IMODE(capsule_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(sha_path.stat().st_mode), 0o600)

        insp = inspect_capsule(capsule_path, config=cfg_b)
        self.assertTrue(insp["ok"])
        self.assertFalse(insp["encrypted"])
        self.assertTrue(insp["sha256_verified"])
        self.assertIn("sora-host", insp["characters"])
        self.assertIn("custom-caption-tuner", insp["user_skills"])
        self.assertTrue(insp["has_db"])

        # Prepare Host B with colliding character + skill + existing user notes + DB row
        home_b.mkdir(parents=True, exist_ok=True)
        wire_home_files(muse7_home=REPO_ROOT, home_dir=home_b, data_dir=cfg_b.data_dir)
        (home_b / "SOUL.md").write_text(
            (home_b / "SOUL.md").read_text(encoding="utf-8") + "\nLocal Host B soul note.\n",
            encoding="utf-8",
        )
        store_b = MemoryStore(cfg_b.db_path)
        store_b.init_schema()
        store_b.add_entry("knowledge", "Host B existing memory row", ttl_hours=48.0)

        collide_char = cfg_b.characters_dir / "sora-host"
        collide_char.mkdir(parents=True, exist_ok=True)
        (collide_char / "profile.json").write_text(json.dumps({"id": "sora-host", "name": "Local B"}), encoding="utf-8")
        collide_skill = cfg_b.user_skills_dir / "custom-caption-tuner"
        collide_skill.mkdir(parents=True, exist_ok=True)
        (collide_skill / "SKILL.md").write_text("---\nname: Local B Skill\n---\nLocal.\n", encoding="utf-8")

        # 1) dry-run must report collisions without mutating Host B
        dry = import_capsule(cfg_b, home_b, capsule_path, mode="dry-run")
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["mode"], "dry-run")
        self.assertIn("sora-host", dry["collisions"]["characters"])
        self.assertIn("custom-caption-tuner", dry["collisions"]["user_skills"])
        self.assertEqual(
            json.loads((collide_char / "profile.json").read_text(encoding="utf-8"))["name"],
            "Local B",
        )

        # 2) merge keeps colliding local B items, merges DB + prose + custom catalog, rewires paths to data_b
        merged = import_capsule(cfg_b, home_b, capsule_path, mode="merge")
        self.assertTrue(merged["ok"])
        self.assertIn("sora-host", merged["collisions"]["characters"])
        self.assertIn("custom-caption-tuner", merged["collisions"]["user_skills"])
        self.assertGreaterEqual(merged["merged_memory_rows"], 2)
        self.assertEqual(
            json.loads((collide_char / "profile.json").read_text(encoding="utf-8"))["name"],
            "Local B",
        )
        soul_b_merged = (home_b / "SOUL.md").read_text(encoding="utf-8")
        agents_b_merged = (home_b / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("Local Host B soul note.", soul_b_merged)
        self.assertIn("Keep calm studio cadence.", soul_b_merged)
        self.assertIn(str(cfg_b.data_dir), agents_b_merged)
        self.assertNotIn(str(cfg_a.data_dir), agents_b_merged)
        self.assertNotIn(str(cfg_a.data_dir), soul_b_merged)

        # 3) replace restores Host A state cleanly with destination rewiring and permissions
        replaced = import_capsule(cfg_b, home_b, capsule_path, mode="replace")
        self.assertTrue(replaced["ok"])
        self.assertEqual(replaced["home_wiring_status"], "OK")
        self.assertIn(str(cfg_b.data_dir), (home_b / "AGENTS.md").read_text(encoding="utf-8"))

        with closing(sqlite3.connect(str(cfg_b.db_path))) as db_b:
            self.assertEqual(db_b.execute("PRAGMA integrity_check;").fetchone()[0].lower(), "ok")
            contents = {r[0] for r in db_b.execute("SELECT content FROM memory_entries;").fetchall()}
        self.assertIn("Host A durable fact alpha", contents)
        self.assertIn("Host A WAL-resident fact beta", contents)
        self.assertNotIn("Host B existing memory row", contents)

        outside_b = extract_outside_marker_sections(home_b)
        for fname, expected_prose in user_prose.items():
            full_text = (home_b / fname).read_text(encoding="utf-8")
            self.assertIn("<!-- MUSE7:BEGIN", full_text)
            self.assertNotIn(str(cfg_a.data_dir), full_text)
            self.assertIn(expected_prose.strip(), outside_b[fname])

        restored_char_dir = cfg_b.characters_dir / "sora-host"
        restored_s00 = restored_char_dir / "s00.png"
        self.assertEqual(stat.S_IMODE(restored_char_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(restored_s00.stat().st_mode), 0o600)
        self.assertTrue((cfg_b.data_dir / "onboarding.json").is_file())
        self.assertTrue((cfg_b.data_dir / "custom_catalog.json").is_file())
        self.assertTrue(any(loc["id"] == "loc-custom-cedar-loft" for loc in load_locations_catalog(data_dir=cfg_b.data_dir, assets_dir=REPO_ROOT / "assets")))
        self.assertIn(
            "Custom Caption Tuner",
            (cfg_b.user_skills_dir / "custom-caption-tuner" / "SKILL.md").read_text(encoding="utf-8"),
        )
        self.assertEqual(
            sorted(p.relative_to(REPO_ROOT).as_posix() for p in (REPO_ROOT / "custom-skills").rglob("*") if p.is_file()),
            repo_skill_snapshot,
        )

    def test_pre_export_secret_scan_and_nondestructive_redact(self) -> None:
        home_a = self.root / "home_secret_a"
        home_b = self.root / "home_secret_b"
        cfg_a = _make_cfg(self.root, "sec_a")
        cfg_b = _make_cfg(self.root, "sec_b")
        home_a.mkdir(parents=True)
        home_b.mkdir(parents=True)

        fake_openai = "sk-" + "testsecret1234567890abcdef"
        fake_gh = "ghp_" + "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
        (home_a / "SOUL.md").write_text(f"My soul note key={fake_openai}\n", encoding="utf-8")
        (home_a / "MEMORY.md").write_text(f"Token={fake_gh}\n", encoding="utf-8")

        store_a = MemoryStore(cfg_a.db_path)
        store_a.init_schema()
        store_a.add_entry("knowledge", f"Secret API {fake_openai}", ttl_hours=24.0)

        with self.assertRaises(ValueError):
            export_capsule(cfg_a, home_dir=home_a, redact_secrets=False)

        orig_soul = (home_a / "SOUL.md").read_text(encoding="utf-8")
        orig_mem = (home_a / "MEMORY.md").read_text(encoding="utf-8")

        exp = export_capsule(cfg_a, home_dir=home_a, redact_secrets=True)
        self.assertTrue(exp["ok"])
        self.assertTrue(exp["redacted_secrets"])
        self.assertGreaterEqual(exp["redacted_count"], 3)

        # Original local files and DB must remain untouched
        self.assertEqual((home_a / "SOUL.md").read_text(encoding="utf-8"), orig_soul)
        self.assertEqual((home_a / "MEMORY.md").read_text(encoding="utf-8"), orig_mem)
        self.assertIn(fake_openai, store_a.search("Secret API")[0]["content"])

        # Imported capsule contains [REDACTED], zero raw secrets
        imp = import_capsule(cfg_b, home_b, Path(exp["capsule_path"]), mode="replace")
        self.assertTrue(imp["ok"])
        soul_b = (home_b / "SOUL.md").read_text(encoding="utf-8")
        mem_b = (home_b / "MEMORY.md").read_text(encoding="utf-8")
        self.assertIn("[REDACTED]", soul_b)
        self.assertIn("[REDACTED]", mem_b)
        self.assertNotIn(fake_openai, soul_b)
        self.assertNotIn(fake_gh, mem_b)
        with closing(sqlite3.connect(str(cfg_b.db_path))) as db_b:
            row_txt = db_b.execute("SELECT content FROM memory_entries;").fetchone()[0]
        self.assertIn("[REDACTED]", row_txt)
        self.assertNotIn(fake_openai, row_txt)

    def test_encrypted_capsule_roundtrip_hmac_tamper_and_missing_openssl(self) -> None:
        probe = probe_openssl_pbkdf2()
        self.assertTrue(probe["available"])
        self.assertTrue(probe["pbkdf2_supported"])

        home_a = self.root / "home_enc_a"
        home_b = self.root / "home_enc_b"
        cfg_a = _make_cfg(self.root, "enc_a")
        cfg_b = _make_cfg(self.root, "enc_b")
        self._populate_host_a(cfg_a, home_a)

        passphrase = "muse7-strong-passphrase-2026"
        exp = export_capsule(cfg_a, home_dir=home_a, encrypt=True, passphrase=passphrase)
        enc_path = Path(exp["capsule_path"])
        self.assertTrue(enc_path.name.endswith(".muse7capsule.enc"))
        self.assertTrue(exp["encrypted"])

        # Wrong passphrase rejected BEFORE openssl decryption
        with mock.patch("tools.capsule._run_openssl_fd_pass") as mock_openssl:
            with self.assertRaises(ValueError):
                inspect_capsule(enc_path, config=cfg_b, passphrase="wrong-password")
            mock_openssl.assert_not_called()

        # 1-byte tampered ciphertext rejected by HMAC check BEFORE openssl decryption
        tampered_path = self.root / "tampered.muse7capsule.enc"
        raw_bytes = bytearray(enc_path.read_bytes())
        nl_idx = raw_bytes.index(b"\n")
        self.assertGreater(len(raw_bytes), nl_idx + 10)
        raw_bytes[nl_idx + 5] ^= 0xFF
        tampered_path.write_bytes(bytes(raw_bytes))
        with mock.patch("tools.capsule._run_openssl_fd_pass") as mock_openssl:
            with self.assertRaises(ValueError):
                import_capsule(cfg_b, home_b, tampered_path, mode="replace", passphrase=passphrase)
            mock_openssl.assert_not_called()

        # Valid passphrase decrypts and restores cleanly
        imp = import_capsule(cfg_b, home_b, enc_path, mode="replace", passphrase=passphrase)
        self.assertTrue(imp["ok"])
        self.assertTrue(imp["encrypted"])
        self.assertIn("Keep calm studio cadence.", (home_b / "SOUL.md").read_text(encoding="utf-8"))

        # Fail-closed when openssl binary missing or lacks -pbkdf2
        with mock.patch("tools.capsule.shutil.which", return_value=None):
            missing = probe_openssl_pbkdf2()
            self.assertFalse(missing["available"])
            with self.assertRaises(RuntimeError):
                export_capsule(cfg_a, home_dir=home_a, encrypt=True, passphrase=passphrase)

        fake_ver = subprocess.CompletedProcess(args=["openssl", "version"], returncode=0, stdout="OpenSSL 1.0.2", stderr="")
        fake_no_pbkdf2 = subprocess.CompletedProcess(args=["openssl"], returncode=1, stdout="", stderr="unknown option -pbkdf2")
        with mock.patch("tools.capsule.shutil.which", return_value="/usr/bin/openssl"), mock.patch(
            "tools.capsule.subprocess.run", side_effect=[fake_ver, fake_no_pbkdf2, fake_ver, fake_no_pbkdf2]
        ):
            no_pbkdf2 = probe_openssl_pbkdf2()
            self.assertFalse(no_pbkdf2["pbkdf2_supported"])
            with self.assertRaises(RuntimeError):
                export_capsule(cfg_a, home_dir=home_a, encrypt=True, passphrase=passphrase)

    def test_tar_hardening_rejects_malicious_archives(self) -> None:
        cfg = _make_cfg(self.root, "hardening")
        manifest_ok = json.dumps(
            {
                "capsule_schema_version": 1,
                "db_user_version": SCHEMA_VERSION,
                "files": {},
            }
        ).encode("utf-8")

        def _make_info(name: str, data: bytes = b"", ttype: bytes = tarfile.REGTYPE, linkname: str = "") -> tarfile.TarInfo:
            ti = tarfile.TarInfo(name=name)
            ti.type = ttype
            ti.linkname = linkname
            ti.size = len(data) if ttype == tarfile.REGTYPE else 0
            return ti

        # 1. Path traversal ../
        p_trav = self.root / "trav.tar.gz"
        _write_tar_with_entries(
            p_trav,
            [(_make_info("manifest.json", manifest_ok), manifest_ok), (_make_info("../evil.txt", b"x"), b"x")],
        )
        with self.assertRaises(ValueError):
            inspect_capsule(p_trav, config=cfg)

        # 2. Absolute path
        p_abs = self.root / "abs.tar.gz"
        _write_tar_with_entries(
            p_abs,
            [(_make_info("manifest.json", manifest_ok), manifest_ok), (_make_info("/etc/passwd", b"x"), b"x")],
        )
        with self.assertRaises(ValueError):
            inspect_capsule(p_abs, config=cfg)

        # 3. Symlink
        p_sym = self.root / "sym.tar.gz"
        _write_tar_with_entries(
            p_sym,
            [(_make_info("manifest.json", manifest_ok), manifest_ok), (_make_info("home/SOUL.md", ttype=tarfile.SYMTYPE, linkname="/etc/passwd"), None)],
        )
        with self.assertRaises(ValueError):
            inspect_capsule(p_sym, config=cfg)

        # 4. Hardlink
        p_lnk = self.root / "lnk.tar.gz"
        _write_tar_with_entries(
            p_lnk,
            [(_make_info("manifest.json", manifest_ok), manifest_ok), (_make_info("home/SOUL.md", ttype=tarfile.LNKTYPE, linkname="manifest.json"), None)],
        )
        with self.assertRaises(ValueError):
            inspect_capsule(p_lnk, config=cfg)

        # 5. File not registered in manifest.json
        p_unlisted = self.root / "unlisted.tar.gz"
        _write_tar_with_entries(
            p_unlisted,
            [(_make_info("manifest.json", manifest_ok), manifest_ok), (_make_info("data/unlisted.txt", b"surprise"), b"surprise")],
        )
        with self.assertRaises(ValueError):
            inspect_capsule(p_unlisted, config=cfg)

        # 6. db_user_version > SCHEMA_VERSION
        future_manifest = json.dumps(
            {
                "capsule_schema_version": 1,
                "db_user_version": SCHEMA_VERSION + 99,
                "files": {},
            }
        ).encode("utf-8")
        p_ver = self.root / "future_ver.tar.gz"
        _write_tar_with_entries(p_ver, [(_make_info("manifest.json", future_manifest), future_manifest)])
        with self.assertRaises(ValueError):
            inspect_capsule(p_ver, config=cfg)

        # 7. Size-bomb (> MAX_UNCOMPRESSED_BYTES)
        big_payload = b"A" * 2048
        p_bomb = self.root / "bomb.tar.gz"
        _write_tar_with_entries(
            p_bomb,
            [(_make_info("manifest.json", manifest_ok), manifest_ok), (_make_info("data/big.bin", big_payload), big_payload)],
        )
        with mock.patch("tools.capsule.MAX_UNCOMPRESSED_BYTES", 1024):
            with self.assertRaises(ValueError):
                inspect_capsule(p_bomb, config=cfg)

        # 8. Boolean schema/db version must be rejected (True == 1 in Python)
        bool_schema_manifest = json.dumps(
            {
                "capsule_schema_version": True,
                "db_user_version": SCHEMA_VERSION,
                "files": {},
            }
        ).encode("utf-8")
        p_bool_schema = self.root / "bool_schema.tar.gz"
        _write_tar_with_entries(p_bool_schema, [(_make_info("manifest.json", bool_schema_manifest), bool_schema_manifest)])
        with self.assertRaises(ValueError):
            inspect_capsule(p_bool_schema, config=cfg)

        bool_db_manifest = json.dumps(
            {
                "capsule_schema_version": 1,
                "db_user_version": True,
                "files": {},
            }
        ).encode("utf-8")
        p_bool_db = self.root / "bool_db.tar.gz"
        _write_tar_with_entries(p_bool_db, [(_make_info("manifest.json", bool_db_manifest), bool_db_manifest)])
        with self.assertRaises(ValueError):
            inspect_capsule(p_bool_db, config=cfg)

    def test_atomic_rollback_on_mid_import_failure(self) -> None:
        home_a = self.root / "home_rb_a"
        home_b = self.root / "home_rb_b"
        cfg_a = _make_cfg(self.root, "rb_a")
        cfg_b = _make_cfg(self.root, "rb_b")
        self._populate_host_a(cfg_a, home_a)
        exp = export_capsule(cfg_a, home_dir=home_a)
        capsule_path = Path(exp["capsule_path"])

        home_b.mkdir(parents=True)
        wire_home_files(muse7_home=REPO_ROOT, home_dir=home_b, data_dir=cfg_b.data_dir)
        orig_soul_b = (home_b / "SOUL.md").read_text(encoding="utf-8") + "\nOriginal Host B Soul.\n"
        (home_b / "SOUL.md").write_text(orig_soul_b, encoding="utf-8")

        store_b = MemoryStore(cfg_b.db_path)
        store_b.init_schema()
        store_b.add_entry("knowledge", "Host B baseline entry", ttl_hours=48.0)

        quick_roll_character(cfg_b, "minimalist-reviewer", "Host B Hero", slug="host-b-hero")

        with mock.patch("tools.capsule.wire_home_files", side_effect=RuntimeError("injected mid-import failure")):
            with self.assertRaises(RuntimeError) as ctx:
                import_capsule(cfg_b, home_b, capsule_path, mode="replace")
        self.assertIn("rolled_back=True", str(ctx.exception))

        # Verify snapshot dir created and all Host B state restored
        self.assertTrue(any(cfg_b.backups_dir.glob("pre_capsule_import_*")))
        self.assertEqual((home_b / "SOUL.md").read_text(encoding="utf-8"), orig_soul_b)
        self.assertTrue((cfg_b.characters_dir / "host-b-hero" / "profile.json").is_file())
        self.assertFalse((cfg_b.characters_dir / "sora-host").exists())
        with closing(sqlite3.connect(str(cfg_b.db_path))) as db_b:
            rows = {r[0] for r in db_b.execute("SELECT content FROM memory_entries;").fetchall()}
        self.assertEqual(rows, {"Host B baseline entry"})

    def test_zero_tmp_bytes_and_security_scanner_critical(self) -> None:
        home_a = self.root / "home_tmp_a"
        home_b = self.root / "home_tmp_b"
        cfg_a = _make_cfg(self.root, "tmp_a")
        cfg_b = _make_cfg(self.root, "tmp_b")
        self._populate_host_a(cfg_a, home_a)

        tmp_before = set(os.listdir("/tmp"))
        exp = export_capsule(cfg_a, home_dir=home_a)
        cap_path = Path(exp["capsule_path"])
        inspect_capsule(cap_path, config=cfg_b)
        import_capsule(cfg_b, home_b, cap_path, mode="replace")
        tmp_after = set(os.listdir("/tmp"))
        new_tmp_entries = [n for n in (tmp_after - tmp_before) if "muse7" in n.lower() or "capsule" in n.lower()]
        self.assertEqual(new_tmp_entries, [])

        scan_dir = self.root / "scan_cap"
        scan_dir.mkdir()
        (scan_dir / cap_path.name).write_bytes(b"\x1f\x8b\x08\x00")
        (scan_dir / "archive.muse7capsule.enc").write_bytes(b"M7CAP1\n")
        report = scan_path(scan_dir)
        cap_findings = [f for f in report["findings"] if f.get("category") == "capsule_exposure"]
        self.assertEqual(len(cap_findings), 2)
        self.assertTrue(all(f["severity"] == "CRITICAL" for f in cap_findings))

    def test_cli_e2e_onboard_studio_and_capsule_roundtrip(self) -> None:
        ctl = REPO_ROOT / "cli" / "muse7_ctl.py"
        home_a = self.root / "cli_home_a"
        home_b = self.root / "cli_home_b"
        data_a = self.root / "cli_data_a"
        data_b = self.root / "cli_data_b"
        home_a.mkdir()
        home_b.mkdir()
        (data_a / "tmp").mkdir(parents=True)
        (data_b / "tmp").mkdir(parents=True)

        env_a = os.environ.copy()
        env_a.update(
            {
                "HOME": str(home_a),
                "MUSE7_HOME": str(REPO_ROOT),
                "MUSE7_DATA_DIR": str(data_a),
                "MUSE7_STUDIO_DIR": str(data_a / "studio"),
                "MUSE7_YOUR_FILES_DIR": str(home_a / "workspace" / "your_files"),
                "TMPDIR": str(data_a / "tmp"),
            }
        )

        # 1. onboard --check -> NEW
        r_chk = subprocess.run([sys.executable, str(ctl), "onboard", "--check", "--home-dir", str(home_a), "--json"], env=env_a, capture_output=True, text=True)
        self.assertEqual(r_chk.returncode, 0, r_chk.stderr)
        self.assertEqual(json.loads(r_chk.stdout)["state"], "NEW")

        # 2. onboard --quick-roll -> COMPLETED (and verify --mode=anime equals-syntax flag)
        r_qr_anime = subprocess.run(
            [sys.executable, str(ctl), "onboard", "--quick-roll", "surreal-artist", "--name", "Anime Tester", "--mode=anime", "--json"],
            env=env_a,
            capture_output=True,
            text=True,
        )
        self.assertEqual(r_qr_anime.returncode, 0, r_qr_anime.stderr)
        qr_anime_data = json.loads(r_qr_anime.stdout)
        self.assertEqual(qr_anime_data["state"], "COMPLETED")
        self.assertEqual(qr_anime_data["profile"]["visual_mode"], "anime")

        r_qr = subprocess.run(
            [sys.executable, str(ctl), "onboard", "--quick-roll", "surreal-artist", "--name", "Lumen Aria", "--mode", "photorealistic_fictional", "--json"],
            env=env_a,
            capture_output=True,
            text=True,
        )
        self.assertEqual(r_qr.returncode, 0, r_qr.stderr)
        self.assertEqual(json.loads(r_qr.stdout)["state"], "COMPLETED")

        # 3. studio catalog --surprise --wild
        r_cat = subprocess.run(
            [sys.executable, str(ctl), "studio", "catalog", "--surprise", "--wild", "--seed", "7", "--json"],
            env=env_a,
            capture_output=True,
            text=True,
        )
        self.assertEqual(r_cat.returncode, 0, r_cat.stderr)
        cat_data = json.loads(r_cat.stdout)
        self.assertTrue(cat_data["ok"])
        self.assertIn("remix", cat_data["details"])

        # 4. studio brief --wardrobe --location --weather --twist
        r_brief = subprocess.run(
            [
                sys.executable,
                str(ctl),
                "studio",
                "brief",
                "--prompt",
                "Cara pencahayaan studio lembut memperbaiki kedalaman frame",
                "--wardrobe",
                "wardrobe-kr-seoul-blazer",
                "--location",
                "floating cedar greenhouse above alpine clouds",
                "--weather",
                "misty_dawn",
                "--twist",
                "gentle weightless tea steam spirals",
                "--id",
                "cli-cap-e2e",
                "--mode",
                "programmatic",
                "--duration",
                "12",
                "--json",
            ],
            env=env_a,
            capture_output=True,
            text=True,
        )
        self.assertEqual(r_brief.returncode, 0, r_brief.stderr)
        brief_data = json.loads(r_brief.stdout)
        self.assertTrue(brief_data["ok"])
        self.assertEqual(brief_data["status"], "BRIEF_LINTED")

        # Seed Host A memory & SOUL.md note
        (home_a / "SOUL.md").write_text("# Soul\nKeep studio calm.\n", encoding="utf-8")
        subprocess.run(
            [sys.executable, str(ctl), "mem-add", "--category", "knowledge", "--content", "CLI capsule test fact"],
            env=env_a,
            check=True,
            capture_output=True,
            text=True,
        )

        # 5. capsule export -> inspect -> import into Host B
        r_exp = subprocess.run(
            [sys.executable, str(ctl), "capsule", "export", "--home-dir", str(home_a), "--json"],
            env=env_a,
            capture_output=True,
            text=True,
        )
        self.assertEqual(r_exp.returncode, 0, r_exp.stderr)
        exp_json = json.loads(r_exp.stdout)
        self.assertTrue(exp_json["ok"])
        cap_file = exp_json["capsule_path"]

        env_b = os.environ.copy()
        env_b.update(
            {
                "HOME": str(home_b),
                "MUSE7_HOME": str(REPO_ROOT),
                "MUSE7_DATA_DIR": str(data_b),
                "MUSE7_STUDIO_DIR": str(data_b / "studio"),
                "MUSE7_YOUR_FILES_DIR": str(home_b / "workspace" / "your_files"),
                "TMPDIR": str(data_b / "tmp"),
            }
        )
        r_ins = subprocess.run([sys.executable, str(ctl), "capsule", "inspect", cap_file, "--json"], env=env_b, capture_output=True, text=True)
        self.assertEqual(r_ins.returncode, 0, r_ins.stderr)
        self.assertTrue(json.loads(r_ins.stdout)["sha256_verified"])

        r_imp = subprocess.run(
            [sys.executable, str(ctl), "capsule", "import", cap_file, "--mode", "replace", "--home-dir", str(home_b), "--json"],
            env=env_b,
            capture_output=True,
            text=True,
        )
        self.assertEqual(r_imp.returncode, 0, r_imp.stderr)
        self.assertTrue(json.loads(r_imp.stdout)["ok"])
        self.assertTrue((data_b / "characters" / "lumen-aria" / "profile.json").is_file())
        self.assertIn("Keep studio calm.", (home_b / "SOUL.md").read_text(encoding="utf-8"))
        with closing(sqlite3.connect(str(data_b / "muse7.db"))) as db_b:
            rows = {r[0] for r in db_b.execute("SELECT content FROM memory_entries;").fetchall()}
        self.assertIn("CLI capsule test fact", rows)


if __name__ == "__main__":
    unittest.main()
