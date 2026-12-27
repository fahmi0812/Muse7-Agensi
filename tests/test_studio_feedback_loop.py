"""Tests for learned-rule feedback, conversion analytics, V2 iterate, and critic mode."""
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

from core.db import SCHEMA_VERSION, connect_db, ensure_schema
from studio.analytics import (
    conversion_breakdown,
    record_publish_metrics,
    top_converting_hooks,
)
from studio.brief_compiler import compile_from_prompt
from studio.contracts import AssetMode
from studio.critic import evaluate_critic
from studio.episodes import load_episode
from studio.feedback import (
    list_learned_rules,
    materialize_learned_skill,
    record_learned_rule,
    record_qa_findings,
    relevant_rules_for_topic,
)
from studio.hooks import select_hooks
from studio.iterate import get_content_version, iterate_episode, record_content_version
from studio.linter import lint_episode


class TestSchemaV3CreatorTables(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.db_path = self.data_dir / "muse7.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_fresh_schema_creates_creator_tables(self) -> None:
        ensure_schema(self.db_path, REPO_ROOT / "memory" / "schema.sql", schema_version=SCHEMA_VERSION)
        with closing(connect_db(self.db_path)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version;").fetchone()[0], 3)
            tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';")}
            for name in ("learned_rules", "publish_metrics", "content_versions"):
                self.assertIn(name, tables)

    def test_v2_upgrade_writes_backup_and_adds_tables(self) -> None:
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            conn.executescript((REPO_ROOT / "memory" / "schema.sql").read_text(encoding="utf-8"))
            conn.execute("DROP TABLE IF EXISTS learned_rules;")
            conn.execute("DROP TABLE IF EXISTS publish_metrics;")
            conn.execute("DROP TABLE IF EXISTS content_versions;")
            conn.execute("PRAGMA user_version = 2;")
            conn.commit()

        ensure_schema(self.db_path, REPO_ROOT / "memory" / "schema.sql", schema_version=SCHEMA_VERSION)
        backup = self.data_dir / "backups" / "muse7.v2.pre-upgrade.db"
        self.assertTrue(backup.is_file())
        with closing(sqlite3.connect(str(backup))) as bconn:
            self.assertEqual(bconn.execute("PRAGMA user_version;").fetchone()[0], 2)
        with closing(connect_db(self.db_path)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version;").fetchone()[0], 3)
            tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';")}
            self.assertIn("learned_rules", tables)


class TestLearnedRulesFeedback(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_record_dedup_and_topic_surface(self) -> None:
        first = record_learned_rule(
            "qa_miss",
            "QA-01: jangan pakai frasa di era digital pada hook DNS",
            pattern="QA-01",
            topic_tags="dns linux hook",
            data_dir=self.data_dir,
        )
        second = record_learned_rule(
            "qa_miss",
            "QA-01: jangan pakai frasa di era digital pada hook DNS",
            pattern="QA-01",
            topic_tags="dns linux hook",
            data_dir=self.data_dir,
        )
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(second["hit_count"], 2)
        relevant = relevant_rules_for_topic("penjelasan DNS linux", data_dir=self.data_dir)
        self.assertTrue(any(r["rule_id"] == first["rule_id"] for r in relevant))
        unrelated = relevant_rules_for_topic("resep rendang padang", data_dir=self.data_dir)
        self.assertEqual(unrelated, [])

    def test_rejects_unknown_source_and_empty_rule(self) -> None:
        with self.assertRaises(ValueError):
            record_learned_rule("other", "rule", data_dir=self.data_dir)
        with self.assertRaises(ValueError):
            record_learned_rule("hook_fail", "   ", data_dir=self.data_dir)

    def test_qa_findings_and_skill_materialize(self) -> None:
        recorded = record_qa_findings(
            [
                {
                    "rule_id": "QA-04",
                    "severity": "ERROR",
                    "message": "Opening scene duration exceeds 3.5s cap",
                    "fix_hint": "Shorten S01",
                },
                {
                    "rule_id": "GROWTH-01",
                    "severity": "WARN",
                    "message": "weak hook",
                    "fix_hint": "add stakes",
                },
            ],
            topic="swap linux",
            data_dir=self.data_dir,
        )
        self.assertEqual(len(recorded), 1)
        skill_path = materialize_learned_skill(data_dir=self.data_dir)
        text = skill_path.read_text(encoding="utf-8")
        self.assertIn("QA-04", text)
        self.assertLess(skill_path.stat().st_size, 6144)
        listed = list_learned_rules(topic="swap linux", data_dir=self.data_dir)
        self.assertGreaterEqual(len(listed), 1)


class TestConversionAnalytics(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_empty_views_are_separated_from_conversions(self) -> None:
        estimated = conversion_breakdown(1000, None, 10, 5, 2, 3)
        self.assertEqual(estimated["conversions"], 20)
        self.assertEqual(estimated["empty_views"], 980)
        self.assertEqual(estimated["empty_views_source"], "estimated")
        recorded = conversion_breakdown(1000, 900, 10, 5, 2, 3)
        self.assertEqual(recorded["empty_views"], 900)
        self.assertEqual(recorded["engaged_views"], 100)
        with self.assertRaises(ValueError):
            conversion_breakdown(10, 11, 0, 0, 0, 0)

    def test_top_converting_hooks_rank_rate_over_vanity_views(self) -> None:
        record_publish_metrics(
            hook_id="H01",
            format_name="9:16",
            views=10000,
            empty_views=9900,
            follows=5,
            clicks=5,
            objective="follows",
            data_dir=self.data_dir,
        )
        record_publish_metrics(
            hook_id="H07",
            format_name="9:16",
            views=400,
            empty_views=300,
            follows=40,
            meaningful_replies=20,
            leads=10,
            clicks=10,
            objective="follows",
            data_dir=self.data_dir,
        )
        top = top_converting_hooks(limit=2, format_name="9:16", data_dir=self.data_dir)
        self.assertEqual(top[0]["hook_id"], "H07")
        self.assertGreater(top[0]["conversion_rate"], top[1]["conversion_rate"])
        self.assertEqual(top[1]["hook_id"], "H01")
        self.assertGreater(top[1]["views"], top[0]["views"])

    def test_negative_metrics_rejected(self) -> None:
        with self.assertRaises(ValueError):
            record_publish_metrics("H01", "9:16", views=-1, data_dir=self.data_dir)
        with self.assertRaises(ValueError):
            record_publish_metrics("H01", "9:16", views=10, objective="viral", data_dir=self.data_dir)

    def test_select_hooks_boosts_converting_formula(self) -> None:
        ranked = select_hooks(
            topic="zzzz unrelated topic",
            lang="id",
            limit=1,
            conversion_scores={"H12": 0.8},
        )
        self.assertEqual(ranked[0]["id"], "H12")
        self.assertGreater(ranked[0]["conversion_rate"], 0.0)


class TestCriticAndIterate(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "data"
        self.studio_dir = self.root / "studio"
        self.data_dir.mkdir()
        self.studio_dir.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _compile_parent(self, episode_id: str = "dns-parent") -> dict:
        return compile_from_prompt(
            "Cara kerja DNS resolver di Linux saat cache kosong",
            episode_id=episode_id,
            style_preset="cyber-forensics",
            asset_mode=AssetMode.PROGRAMMATIC,
            target_duration_sec=20,
            studio_dir=self.studio_dir,
            data_dir=self.data_dir,
        )

    def test_critic_requires_objective_and_flags_safe_draft(self) -> None:
        parent = self._compile_parent("dns-parent")
        loose = evaluate_critic(parent, objective=None, strict=False, data_dir=self.data_dir)
        self.assertTrue(any(f["rule_id"] == "CRITIC-01" for f in loose["findings"]))
        self.assertTrue(any(f["rule_id"] == "CRITIC-03" for f in loose["findings"]))
        self.assertTrue(loose["passed"])
        strict = evaluate_critic(parent, objective=None, strict=True, data_dir=self.data_dir)
        self.assertFalse(strict["passed"])
        bound = evaluate_critic(parent, objective="follows", strict=False, data_dir=self.data_dir)
        self.assertEqual(bound["objective"], "follows")
        self.assertFalse(any(f["rule_id"] == "CRITIC-01" for f in bound["findings"]))

    def test_critic_flags_polished_ai_copy(self) -> None:
        parent = self._compile_parent("dns-polish")
        parent["scenes"][1]["narration"] = "Furthermore, this seamless framework will elevate your stack."
        parent["brief_6slot"]["audience_stakes"] = "Moreover, it is important to note the landscape of DNS."
        report = evaluate_critic(parent, objective="clicks", strict=True, learned_rules=[], data_dir=self.data_dir)
        self.assertTrue(any(f["rule_id"] == "CRITIC-04" for f in report["findings"]))
        self.assertFalse(report["passed"])

    def test_learned_rule_repeat_is_flagged(self) -> None:
        parent = self._compile_parent("dns-repeat")
        record_learned_rule(
            "critic_reject",
            "Jangan ulang hook generik Cek celah penting pada topik",
            pattern="Cek celah penting",
            topic_tags="dns resolver linux",
            severity="ERROR",
            data_dir=self.data_dir,
        )
        report = evaluate_critic(parent, objective="replies", strict=True, data_dir=self.data_dir)
        self.assertTrue(any(f["rule_id"] == "CRITIC-06" for f in report["findings"]))

    def test_iterate_links_parent_and_changes_hook(self) -> None:
        parent = self._compile_parent("dns-v1")
        self.assertTrue(parent["qa_summary"]["passed"], parent["qa_summary"])
        record_content_version(
            episode_id="dns-v1",
            generation=1,
            objective="follows",
            hook_id=str(parent.get("hook_id") or ""),
            format_name="9:16",
            data_dir=self.data_dir,
        )
        record_publish_metrics(
            hook_id="H02",
            format_name="9:16",
            views=500,
            empty_views=400,
            follows=40,
            objective="follows",
            data_dir=self.data_dir,
        )
        result = iterate_episode(
            "dns-v1",
            objective="follows",
            studio_dir=self.studio_dir,
            data_dir=self.data_dir,
        )
        child = result["episode"]
        self.assertEqual(result["parent_episode_id"], "dns-v1")
        self.assertEqual(result["generation"], 2)
        self.assertNotEqual(child["episode_id"], "dns-v1")
        self.assertEqual(set(child.keys()), set(parent.keys()))
        version = get_content_version(child["episode_id"], data_dir=self.data_dir)
        self.assertIsNotNone(version)
        self.assertEqual(version["parent_episode_id"], "dns-v1")
        self.assertEqual(version["generation"], 2)
        loaded = load_episode(child["episode_id"], studio_dir=self.studio_dir)
        self.assertEqual(loaded["schema_version"], "3.1")
        lint = lint_episode(loaded)
        self.assertTrue(lint["passed"], lint)
        self.assertNotEqual(
            " ".join(loaded["brief_6slot"]["core_twist"].lower().split()),
            " ".join(loaded["brief_6slot"]["hook_tension"].lower().split()),
        )


class TestStudioCliFeedbackLoop(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        self.data_dir.mkdir()
        self.env = os.environ.copy()
        self.env["MUSE7_HOME"] = str(REPO_ROOT)
        self.env["MUSE7_DATA_DIR"] = str(self.data_dir)
        self.env["TMPDIR"] = str(self.data_dir / "tmp")
        Path(self.env["TMPDIR"]).mkdir()
        self.ctl = REPO_ROOT / "cli" / "muse7_ctl.py"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["python3", "-W", "error::ResourceWarning", str(self.ctl), *args],
            env=self.env,
            capture_output=True,
            text=True,
        )

    def test_cli_learn_publish_brief_critic_iterate(self) -> None:
        learn = self._run(
            "studio",
            "learn",
            "--source",
            "hook_fail",
            "--rule",
            "Jangan buka hook DNS dengan sapaan halo guys",
            "--pattern",
            "halo guys",
            "--topic",
            "dns linux",
            "--json",
        )
        self.assertEqual(learn.returncode, 0, learn.stdout + learn.stderr)
        learn_env = json.loads(learn.stdout)
        self.assertTrue(learn_env["ok"])

        rules = self._run("studio", "rules", "--topic", "dns linux", "--json")
        self.assertEqual(rules.returncode, 0, rules.stdout + rules.stderr)
        rules_env = json.loads(rules.stdout)
        self.assertGreaterEqual(rules_env["details"]["count"], 1)

        pub = self._run(
            "studio",
            "publish",
            "record",
            "--hook",
            "H02",
            "--format",
            "9:16",
            "--views",
            "800",
            "--empty-views",
            "700",
            "--follows",
            "30",
            "--replies",
            "10",
            "--objective",
            "follows",
            "--json",
        )
        self.assertEqual(pub.returncode, 0, pub.stdout + pub.stderr)
        pub_env = json.loads(pub.stdout)
        self.assertEqual(pub_env["details"]["conversions"], 40)
        self.assertEqual(pub_env["details"]["empty_views"], 700)

        top = self._run("studio", "publish", "top", "--json")
        self.assertEqual(top.returncode, 0, top.stdout + top.stderr)
        top_env = json.loads(top.stdout)
        self.assertEqual(top_env["details"]["hooks"][0]["hook_id"], "H02")

        brief = self._run(
            "studio",
            "brief",
            "--prompt",
            "Cara kerja DNS resolver di Linux saat cache kosong",
            "--mode",
            "programmatic",
            "--duration",
            "20",
            "--id",
            "cli-dns-v1",
            "--objective",
            "follows",
            "--json",
        )
        self.assertEqual(brief.returncode, 0, brief.stdout + brief.stderr)
        brief_env = json.loads(brief.stdout)
        self.assertEqual(brief_env["details"]["objective"], "follows")
        self.assertIn("learned_rules", brief_env["details"])
        self.assertIn("top_converting_hooks", brief_env["details"])
        self.assertTrue(brief_env["details"]["top_converting_hooks"])
        self.assertIn("critic", brief_env["details"])

        critic = self._run("studio", "critic", "cli-dns-v1", "--objective", "follows", "--json")
        self.assertEqual(critic.returncode, 0, critic.stdout + critic.stderr)

        strict = self._run("studio", "critic", "cli-dns-v1", "--strict", "--no-record", "--json")
        self.assertNotEqual(strict.returncode, 0)

        iterated = self._run(
            "studio",
            "iterate",
            "--episode",
            "cli-dns-v1",
            "--objective",
            "follows",
            "--json",
        )
        self.assertEqual(iterated.returncode, 0, iterated.stdout + iterated.stderr)
        iter_env = json.loads(iterated.stdout)
        self.assertEqual(iter_env["details"]["parent_episode_id"], "cli-dns-v1")
        self.assertEqual(iter_env["details"]["generation"], 2)
        child_id = iter_env["details"]["episode"]["episode_id"]
        self.assertNotEqual(child_id, "cli-dns-v1")

        lint_fail = self._run("studio", "lint", "missing-episode", "--record-failures", "--json")
        self.assertNotEqual(lint_fail.returncode, 0)


class TestManhwaSkillBudget(unittest.TestCase):
    def test_manhwa_skill_under_6144_bytes(self) -> None:
        skill = REPO_ROOT / "custom-skills" / "muse7-manhwa-comic" / "SKILL.md"
        self.assertLess(skill.stat().st_size, 6144)
        text = skill.read_text(encoding="utf-8")
        self.assertIn("full_muse", text)
        self.assertIn("storyboard 12 hal", text)
        self.assertIn("dunia (bernomor)", text)


if __name__ == "__main__":
    unittest.main()
