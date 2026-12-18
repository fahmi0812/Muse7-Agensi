"""Unit tests for Home Wiring module (`tools/home_wiring.py`) and `wire-home` CLI."""
import json
import os
import subprocess
import sys
import tempfile
import typing
import unittest
from pathlib import Path

from core.config import Muse7Config
from tools.home_wiring import (
    BEGIN_MARKER,
    DEFAULT_IDENTITY_ROLE,
    END_MARKER,
    LEGACY_IDENTITY_ROLE,
    MAX_BLOCK_BYTES,
    MAX_MEMORY_BLOCK_BYTES,
    MAX_MEMORY_BYTES,
    MAX_TOTAL_BYTES,
    build_wiring_blocks,
    extract_outside_marker_sections,
    install_command_shim,
    strip_managed_blocks,
    sync_workspace_skills,
    wire_home_files,
)


class TestHomeWiring(unittest.TestCase):
    def test_create_from_scratch(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "OK")
            self.assertTrue(res["within_budget"])
            for f in res["files"]:
                self.assertEqual(f["action"], "create")
                p = Path(f["path"])
                self.assertTrue(p.is_file())
                content = p.read_text(encoding="utf-8")
                self.assertIn(BEGIN_MARKER, content)
                self.assertIn(END_MARKER, content)

    def test_append_preserves_existing_and_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            agents_file = home / "AGENTS.md"
            agents_file.write_text("# Existing User Header\n\nSome custom agent notes.\n", encoding="utf-8")

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "OK")
            self.assertIsNotNone(res["backup_dir"])

            content = agents_file.read_text(encoding="utf-8")
            self.assertIn("# Existing User Header", content)
            self.assertIn("Some custom agent notes.", content)
            self.assertIn(BEGIN_MARKER, content)

            backup_file = Path(res["backup_dir"]) / "AGENTS.md"
            self.assertTrue(backup_file.is_file())
            self.assertIn("# Existing User Header", backup_file.read_text(encoding="utf-8"))

    def test_idempotent_rerun(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            res1 = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res1["status"], "OK")

            res2 = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res2["status"], "OK")
            for f in res2["files"]:
                self.assertEqual(f["action"], "unchanged")

    def test_update_existing_marker_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            agents_file = home / "AGENTS.md"
            agents_file.write_text(
                f"# User Notes\n\n{BEGIN_MARKER}\n- **Engine Path**: `/old/path`\n{END_MARKER}\n",
                encoding="utf-8",
            )

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "OK")

            content = agents_file.read_text(encoding="utf-8")
            self.assertIn("# User Notes", content)
            self.assertIn(str(muse7.resolve()), content)
            self.assertNotIn("/old/path", content)
            for f in res["files"]:
                if f["name"] == "AGENTS.md":
                    self.assertEqual(f["action"], "update")

    def test_dry_run_no_disk_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=True)
            self.assertEqual(res["status"], "DRY_RUN")
            for f in res["files"]:
                self.assertEqual(f["action"], "create")
                self.assertFalse(Path(f["path"]).exists())
            self.assertIsNone(res["backup_dir"])

    def test_unwire_restores_user_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            agents_file = home / "AGENTS.md"
            agents_file.write_text("# Top Header\n\nCustom text\n", encoding="utf-8")

            res1 = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res1["status"], "OK")

            res2 = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False, unwire=True)
            self.assertEqual(res2["status"], "OK")

            content = agents_file.read_text(encoding="utf-8")
            self.assertIn("# Top Header", content)
            self.assertIn("Custom text", content)
            self.assertNotIn(BEGIN_MARKER, content)

    def test_unpaired_marker_fails_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            agents_file = home / "AGENTS.md"
            agents_file.write_text(f"# Broken\n\n{BEGIN_MARKER}\nSome orphaned block\n", encoding="utf-8")

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "ERROR")
            for f in res["files"]:
                if f["name"] == "AGENTS.md":
                    self.assertEqual(f["action"], "error")
                    self.assertIsNotNone(f["error"])

    def test_budget_and_no_forbidden_terms(self):
        with tempfile.TemporaryDirectory() as tmp:
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            blocks = build_wiring_blocks(muse7, data)

            self.assertIn("muse7update", blocks["AGENTS.md"])
            self.assertIn("muse7agency", blocks["AGENTS.md"])
            self.assertIn("studio brief", blocks["AGENTS.md"])
            self.assertIn("studio step", blocks["AGENTS.md"])
            self.assertIn("studio clip", blocks["AGENTS.md"])

            total_bytes = sum(len(b.encode("utf-8")) for b in blocks.values())
            memory_bytes = len(blocks["MEMORY.md"].encode("utf-8"))

            self.assertLess(total_bytes, MAX_BLOCK_BYTES)
            self.assertLessEqual(memory_bytes, MAX_MEMORY_BLOCK_BYTES)
            self.assertLess(total_bytes, MAX_TOTAL_BYTES)
            self.assertLess(memory_bytes, MAX_MEMORY_BYTES)

            forbidden_part1 = "".join(["rev", "er", "se"])
            forbidden_part2 = "".join(["eng", "in", "ee", "ring"])
            forbidden_term = f"{forbidden_part1}_{forbidden_part2}"

            all_text = " ".join(blocks.values()).lower()
            self.assertNotIn(forbidden_term.replace("_", ""), all_text)
            self.assertNotIn(forbidden_term, all_text)

    def test_identity_preserves_custom_name_role_and_upgrades_legacy_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            identity_file = home / "IDENTITY.md"
            identity_file.write_text("Name: CustomMuse\nRole: Advanced Autonomous Co-Pilot\n", encoding="utf-8")

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "OK")

            content = identity_file.read_text(encoding="utf-8")
            self.assertIn("Name: CustomMuse", content)
            self.assertIn("Role: Advanced Autonomous Co-Pilot", content)
            self.assertIn("Vibe: galak dan full otonom tanpa henti.", content)
            self.assertIn("- Persona: Efisien, otonom, berbasis bukti FACT (ATTESTED), zero bloat.", content)
            self.assertIn("- Backend & Ledger:", content)

            # Exact legacy role inside/outside marker upgrades to DEFAULT_IDENTITY_ROLE
            identity_file.write_text(
                f"{BEGIN_MARKER}\nName: Muse\nRole: {LEGACY_IDENTITY_ROLE}\n{END_MARKER}\n",
                encoding="utf-8",
            )
            res_up = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res_up["status"], "OK")
            upgraded = identity_file.read_text(encoding="utf-8")
            self.assertIn(f"Role: {DEFAULT_IDENTITY_ROLE}", upgraded)
            self.assertNotIn(LEGACY_IDENTITY_ROLE, upgraded)

    def test_soul_seeds_intro_and_migrates_legacy_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            leg_key = "".join(["mu", "se", "rsi", ":system:"])
            legacy_soul_content = (
                f"# My Custom Journal\n\n<!-- {leg_key}start -->\n"
                f"legacy soul content to be removed\n<!-- {leg_key}end -->\n"
            )
            soul_file = home / "SOUL.md"
            soul_file.write_text(legacy_soul_content, encoding="utf-8")

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "OK")
            self.assertIsNotNone(res["backup_dir"])

            content = soul_file.read_text(encoding="utf-8")
            self.assertIn("# My Custom Journal", content)
            self.assertNotIn("legacy soul content to be removed", content)
            self.assertIn(BEGIN_MARKER, content)
            self.assertIn(END_MARKER, content)

            res2 = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res2["status"], "OK")
            for f in res2["files"]:
                if f["name"] == "SOUL.md":
                    self.assertEqual(f["action"], "unchanged")

    def test_memory_seeds_factual_preferences_and_scrubs_legacy_browser_use(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "OK")

            memory_file = home / "MEMORY.md"
            content = memory_file.read_text(encoding="utf-8")
            self.assertIn("~/workspace/your_files/", content)
            self.assertIn("muse7.db", content)
            self.assertNotIn("browser-use", content)
            self.assertIn(BEGIN_MARKER, content)
            self.assertLess(len(content.encode("utf-8")), MAX_MEMORY_BYTES)

            # Simulate pre-existing Muse 7 MEMORY.md with legacy Indonesian browser-use seed + user notes
            legacy_mem = (
                "## Preferences\n"
                "- Browser default: `browser-use` CLI/MCP lokal (Chromium lokal); boleh pivot otomatis jika gagal 2x sesuai Circuit Breaker.\n"
                "- Tutup tab browser tak terpakai saat bekerja agar RAM & cache tetap ringan.\n"
                "- User Custom Preference: Keep Indonesian cyber-forensics tone.\n\n"
                f"{BEGIN_MARKER}\n- old block\n{END_MARKER}\n"
            )
            memory_file.write_text(legacy_mem, encoding="utf-8")

            res_mig = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res_mig["status"], "OK")
            migrated = memory_file.read_text(encoding="utf-8")
            self.assertNotIn("browser-use", migrated)
            self.assertNotIn("Tutup tab browser tak terpakai", migrated)
            self.assertIn("Keep Indonesian cyber-forensics tone.", migrated)
            self.assertEqual(migrated.count(BEGIN_MARKER), 1)

    def test_zero_legacy_and_forbidden_terms(self):
        legacy_patterns = [
            "".join(["mu", "se", "rsi"]),
            "".join(["mu", "ser", "si"]),
            "".join(["mu", "se", "ci", "pher"]),
            "".join(["mu", "sec", "hip", "er"]),
            "".join(["rsi", "_", "cy", "cle"]),
            "".join(["rsi", "-", "lo", "op"]),
            "".join(["rsi", "/"]),
            "".join(["au", "ton", "omy", "_", "ga", "te"]),
            "".join(["dr", "ea", "min", "g", "_", "cr", "on"]),
        ]
        forbidden_patterns = [
            "".join(["re", "ver", "se", "_", "en", "gin", "eer", "ing"]),
            "".join(["fore", "ca", "st"]),
            "".join(["times", "fm"]),
            "".join(["qu", "an", "t"]),
            "".join(["time", "_", "se", "ri", "es"]),
        ]

        blocks = build_wiring_blocks(Path("/tmp/m7"), Path("/tmp/d7"))
        all_text = " ".join(blocks.values()).lower()

        for pat in legacy_patterns + forbidden_patterns:
            clean_pat = pat.replace("_", "").replace("-", "")
            self.assertNotIn(clean_pat, all_text.replace("_", "").replace("-", ""))

    def test_cli_wire_home_e2e(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            data = Path(tmp) / "data"
            home.mkdir()

            script_path = Path(__file__).resolve().parent.parent / "cli" / "muse7_ctl.py"

            env = dict(os.environ)
            env["MUSE7_DATA_DIR"] = str(data)
            env["MUSE7_NO_GLOBAL_SHIM"] = "1"

            cmd = [
                sys.executable,
                str(script_path),
                "wire-home",
                "--home-dir",
                str(home),
                "--json",
            ]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
            self.assertEqual(res.returncode, 0)
            self.assertIn("OK", res.stdout)

            cmd_unwire = [
                sys.executable,
                str(script_path),
                "wire-home",
                "--home-dir",
                str(home),
                "--unwire",
                "--json",
            ]
            res_unwire = subprocess.run(cmd_unwire, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
            self.assertEqual(res_unwire.returncode, 0)
            self.assertIn("OK", res_unwire.stdout)

    def test_typing_get_type_hints_py312(self):
        for fn in (build_wiring_blocks, wire_home_files, install_command_shim, sync_workspace_skills):
            hints = typing.get_type_hints(fn)
            self.assertIn("return", hints)

    def test_assertions_requirements_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "OK")

            agents_file = home / "AGENTS.md"
            self.assertIn("DeadEndTracker", agents_file.read_text(encoding="utf-8"))

            identity_file = home / "IDENTITY.md"
            self.assertIn("Name: Muse", identity_file.read_text(encoding="utf-8"))
            self.assertNotIn("`Name: Muse`", identity_file.read_text(encoding="utf-8"))

            leg_key = "".join(["mu", "se", "rsi", ":system:"])
            legacy_soul_content = f"# Custom\n\n<!-- {leg_key}start -->\nlegacy block\n<!-- {leg_key}end -->\n"
            soul_file = home / "SOUL.md"
            soul_file.write_text(legacy_soul_content, encoding="utf-8")

            res_mig = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res_mig["status"], "OK")
            self.assertNotIn("legacy block", soul_file.read_text(encoding="utf-8"))

            res_rerun = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res_rerun["status"], "OK")
            for f in res_rerun["files"]:
                if f["name"] == "SOUL.md":
                    self.assertEqual(f["action"], "unchanged")

            broken_file = home / "MEMORY.md"
            broken_file.write_text(f"{BEGIN_MARKER}\norphaned", encoding="utf-8")
            res_err = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res_err["status"], "ERROR")
            for f in res_err["files"]:
                if f["name"] == "MEMORY.md":
                    self.assertFalse(f["backed_up"])
            self.assertEqual(broken_file.read_text(encoding="utf-8"), f"{BEGIN_MARKER}\norphaned")

    def test_memory_user_preferences_survive_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            res1 = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res1["status"], "OK")

            memory_file = home / "MEMORY.md"
            orig_content = memory_file.read_text(encoding="utf-8")
            custom_line = "\n- Custom User Rule: always keep logs\n"
            memory_file.write_text(orig_content + custom_line, encoding="utf-8")

            res2 = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res2["status"], "OK")

            updated_content = memory_file.read_text(encoding="utf-8")
            self.assertIn("always keep logs", updated_content)
            self.assertEqual(updated_content.count(BEGIN_MARKER), 1)
            self.assertEqual(updated_content.count(END_MARKER), 1)

    def test_identity_outside_marker_wins_and_propagates_to_soul(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            identity_file = home / "IDENTITY.md"
            identity_file.write_text(
                f"Name: Nova\nRole: Chief Autonomous Engine\n\n{BEGIN_MARKER}\nName: Muse\nRole: Old\n{END_MARKER}\n",
                encoding="utf-8",
            )

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "OK")

            id_text = identity_file.read_text(encoding="utf-8")
            self.assertIn("Name: Nova", id_text)

            soul_file = home / "SOUL.md"
            soul_text = soul_file.read_text(encoding="utf-8")
            self.assertIn("You are Nova", soul_text)
            self.assertNotIn("You are Muse", soul_text)

    def test_unreadable_identity_returns_error_without_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            identity_file = home / "IDENTITY.md"
            identity_file.write_bytes(b"\xff\xfeinvalid")

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "ERROR")
            for f in res["files"]:
                if f["name"] == "IDENTITY.md":
                    self.assertEqual(f["action"], "error")
                    self.assertFalse(f["backed_up"])

    def test_multiple_markers_rejected_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            agents_file = home / "AGENTS.md"
            bad_content = f"Header\n\n{BEGIN_MARKER}\nblock1\n{END_MARKER}\n\n{BEGIN_MARKER}\nblock2\n{END_MARKER}\n"
            agents_file.write_text(bad_content, encoding="utf-8")

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "ERROR")
            for f in res["files"]:
                if f["name"] == "AGENTS.md":
                    self.assertEqual(f["action"], "error")
                    self.assertFalse(f["backed_up"])
            self.assertEqual(agents_file.read_text(encoding="utf-8"), bad_content)

    def test_actual_bytes_and_memory_over_budget_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            muse7 = Path(tmp) / "muse7"
            data = Path(tmp) / "data"
            home.mkdir()

            res = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res["status"], "OK")

            self.assertLess(res["total_block_bytes"], 3800)
            self.assertEqual(res["actual_memory_bytes"], len((home / "MEMORY.md").read_bytes()))
            expected_total = sum(
                len((home / f).read_bytes()) for f in ("AGENTS.md", "IDENTITY.md", "SOUL.md", "MEMORY.md")
            )
            self.assertEqual(res["actual_total_bytes"], expected_total)

            agents_content = (home / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("cli/muse7_ctl.py", agents_content)
            self.assertIn("mem-add", agents_content)
            self.assertIn("mem-search", agents_content)
            self.assertIn("mem-forget", agents_content)
            self.assertIn("dead-end-reset", agents_content)
            self.assertIn("hooks/mem_pressure_guard.sh", agents_content)

            memory_file = home / "MEMORY.md"
            extra_text = "\n" + ("A" * 1650) + "\n"
            memory_file.write_text(memory_file.read_text(encoding="utf-8") + extra_text, encoding="utf-8")

            res2 = wire_home_files(home_dir=home, muse7_home=muse7, data_dir=data, dry_run=False)
            self.assertEqual(res2["status"], "OK")
            self.assertTrue(res2["memory_over_budget"])
            self.assertFalse(res2["within_budget"])

    def test_sync_workspace_skills_protects_preexisting_and_user_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo_skills = root / "repo_skills"
            ws_skills = root / "ws_skills"
            manifest = root / "workspace_skills_manifest.json"

            # Repo has two skills: managed-one and user-owned
            (repo_skills / "managed-one").mkdir(parents=True)
            (repo_skills / "managed-one" / "SKILL.md").write_text("# Managed v1\n", encoding="utf-8")
            (repo_skills / "user-owned").mkdir(parents=True)
            (repo_skills / "user-owned" / "SKILL.md").write_text("# Repo Overwrite Attempt\n", encoding="utf-8")

            # User already authored user-owned before sync
            (ws_skills / "user-owned").mkdir(parents=True)
            (ws_skills / "user-owned" / "SKILL.md").write_text("# My Preexisting Skill\n", encoding="utf-8")

            res1 = sync_workspace_skills(repo_skills, ws_skills, manifest)
            self.assertEqual(res1["status"], "OK")
            self.assertIn("managed-one", res1["installed"])
            self.assertIn("user-owned", res1["skipped_preexisting"])

            managed_dst = ws_skills / "managed-one" / "SKILL.md"
            self.assertTrue(managed_dst.is_file() and not managed_dst.is_symlink())
            self.assertEqual(
                (ws_skills / "user-owned" / "SKILL.md").read_text(encoding="utf-8"),
                "# My Preexisting Skill\n",
            )
            mf_data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertFalse(mf_data["managed-one"]["preexisting"])
            self.assertTrue(mf_data["user-owned"]["preexisting"])

            # User edits managed-one -> future sync must NOT overwrite it
            managed_dst.write_text("# User Modified Managed\n", encoding="utf-8")
            (repo_skills / "managed-one" / "SKILL.md").write_text("# Managed v2\n", encoding="utf-8")
            res2 = sync_workspace_skills(repo_skills, ws_skills, manifest)
            self.assertIn("managed-one", res2["skipped_modified"])
            self.assertEqual(managed_dst.read_text(encoding="utf-8"), "# User Modified Managed\n")

            # Add an unmodified managed-two, then rollback_only -> removes managed-two, keeps user-owned & modified managed-one
            (repo_skills / "managed-two").mkdir(parents=True)
            (repo_skills / "managed-two" / "SKILL.md").write_text("# Managed Two\n", encoding="utf-8")
            sync_workspace_skills(repo_skills, ws_skills, manifest)
            self.assertTrue((ws_skills / "managed-two" / "SKILL.md").is_file())

            res_rb = sync_workspace_skills(repo_skills, ws_skills, manifest, rollback_only=True)
            self.assertIn("managed-two", res_rb["removed"])
            self.assertIn("managed-one", res_rb["skipped_modified"])
            self.assertIn("user-owned", res_rb["skipped_preexisting"])
            self.assertFalse((ws_skills / "managed-two" / "SKILL.md").exists())
            self.assertTrue(managed_dst.is_file())
            self.assertTrue((ws_skills / "user-owned" / "SKILL.md").is_file())

    def test_install_command_shim_installs_muse7update_and_muse7agency(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            (repo / "scripts").mkdir(parents=True)
            (repo / "scripts" / "muse7update").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (repo / "scripts" / "muse7agency").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            bin_dir = root / "bin"

            os.environ["MUSE7_NO_GLOBAL_SHIM"] = "1"
            res = install_command_shim(repo_dir=repo, bin_dir=bin_dir, install_global=False)
            self.assertEqual(res["status"], "OK")
            self.assertTrue((bin_dir / "muse7update").exists())
            self.assertTrue((bin_dir / "muse7agency").exists())

    def test_deep_paths_stay_within_memory_block_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            deep_home = Path(tmp) / ("nested_dir_" * 14) / "home"
            deep_muse = deep_home / "Muse7-Agency"
            deep_data = deep_home / ".muse7"
            blocks = build_wiring_blocks(deep_muse, deep_data)
            self.assertLessEqual(len(blocks["MEMORY.md"].encode("utf-8")), MAX_MEMORY_BLOCK_BYTES)
            self.assertIn("muse7.db", blocks["MEMORY.md"])

    def test_strip_managed_blocks_and_extract_outside_marker_sections(self):
        prose_before = "# My Soul\n\n\nCustom paragraph with internal spacing."
        prose_after = "Closing note\n"
        text = (
            f"{prose_before}\n\n"
            f"<!-- MUSE7_LEGACY:BEGIN -->\nold legacy block\n<!-- MUSE7_LEGACY:END -->\n\n"
            f"{BEGIN_MARKER}\nmanaged content\n{END_MARKER}\n\n"
            f"{prose_after}"
        )
        stripped = strip_managed_blocks(text)
        self.assertEqual(stripped, f"{prose_before}\n\n{prose_after}")
        self.assertEqual(strip_managed_blocks(f"{BEGIN_MARKER}\nonly managed\n{END_MARKER}\n"), "")
        self.assertEqual(strip_managed_blocks("Plain user notes\n\n\nKeep spacing\n"), "Plain user notes\n\n\nKeep spacing\n")

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            (home / "SOUL.md").write_text(
                f"Creator soul line\n\n{BEGIN_MARKER}\nmanaged\n{END_MARKER}\n",
                encoding="utf-8",
            )
            (home / "MEMORY.md").write_text(
                f"{BEGIN_MARKER}\nonly managed\n{END_MARKER}\n",
                encoding="utf-8",
            )
            sections = extract_outside_marker_sections(home)
            self.assertEqual(set(sections.keys()), {"SOUL.md", "MEMORY.md"})
            self.assertEqual(sections["SOUL.md"], "Creator soul line\n")
            self.assertEqual(sections["MEMORY.md"], "")

    def test_config_derived_creator_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            old_val = os.environ.get("MUSE7_DATA_DIR")
            os.environ["MUSE7_DATA_DIR"] = str(data_dir)
            try:
                cfg = Muse7Config()
                self.assertEqual(cfg.characters_dir, data_dir / "characters")
                self.assertEqual(cfg.onboarding_state_path, data_dir / "onboarding.json")
                self.assertEqual(cfg.custom_catalog_path, data_dir / "custom_catalog.json")
                self.assertEqual(cfg.user_skills_dir, data_dir / "skills")
            finally:
                if old_val is None:
                    os.environ.pop("MUSE7_DATA_DIR", None)
                else:
                    os.environ["MUSE7_DATA_DIR"] = old_val


if __name__ == "__main__":
    unittest.main()
