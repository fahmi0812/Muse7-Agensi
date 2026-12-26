"""Behavior tests for numbered unslop rules, critic evidence, humanize, and doctor structure checks."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import Muse7Config
from studio.critic import evaluate_critic
from tools.doctor import run_doctor
from tools.office_humanizer import analyze_humanizer, humanize_file
from tools.unslop import scan_unslop

REPO_ROOT = Path(__file__).resolve().parent.parent

RULE_VIOLATIONS = {
    3: "Ship the patch, ensuring the suite stays green.",
    5: "Experts believe the cache is warm.",
    7: "We delve into the crucial landscape.",
    8: "The linter serves as the gate.",
    9: "This is not just a linter, but a critic.",
    10: "Firstly open the file. Secondly scan it. Thirdly rewrite it.",
    12: "The kit works from startups to enterprises.",
    13: "The critic failed — rewrite the hook.",
    15: "Use **FactGate** and **QA-01** plus **S00** and **A5** now.",
    16: "**Performance:** Performance improved after the patch.",
    17: "# Fresh Context Design Review Notes",
    18: "Ship the cut 🚀 today.",
    19: "He said “ship it” after lunch.",
    20: "The patch landed. Let me know if you need more.",
    22: "Great question, the hook is late.",
    23: "In order to ship, rerun doctor.",
    24: "This might fail and could also stall.",
    25: "In conclusion, the work is done.",
    26: "Treat the harness as the control plane.",
    28: (
        "The critic scans every narration line in the episode corpus and then writes a long chain of extra clauses "
        "that keep going without a stop so the reader has to reread the same sentence twice before the point arrives "
        "and then the same paragraph adds another unused clause about timing, retries, and leftover notes."
    ),
    30: "The worker quickly quietly neatly dropped the frame.",
    31: "Utilize the local ffmpeg binary.",
    33: "Open the brief → then render the mp4, e.g. tonight.",
}

ID_VIOLATIONS = {
    9: "Ini tidak hanya linter tetapi juga critic.",
    23: "Perlu dicatat bahwa hook terlambat.",
}


def _rule_ids(findings):
    return {item["rule_id"] for item in findings}


class TestUnslopScanner(unittest.TestCase):
    def test_each_encoded_rule_fails_on_a_real_violation(self) -> None:
        for rule_num, text in RULE_VIOLATIONS.items():
            findings = scan_unslop(text)
            rule_id = f"UNSLOP-{rule_num:02d}"
            matched = [item for item in findings if item["rule_id"] == rule_id]
            self.assertTrue(matched, f"{rule_id} missed violation: {text!r} got {findings}")
            hit = matched[0]
            self.assertTrue(hit["matched_span"], hit)
            self.assertTrue(hit["fix_hint"], hit)
            self.assertEqual(hit["severity"], "ERROR")
            self.assertGreaterEqual(hit["end"], hit["start"])

    def test_indonesian_tells_fail(self) -> None:
        for rule_num, text in ID_VIOLATIONS.items():
            findings = scan_unslop(text)
            self.assertIn(f"UNSLOP-{rule_num:02d}", _rule_ids(findings), findings)

    def test_clean_fact_sentence_passes(self) -> None:
        findings = scan_unslop("Doctor reported HEALTHY. The suite ran 12 tests.")
        self.assertEqual(findings, [])

    def test_repo_agent_files_pass_unslop(self) -> None:
        for name in ("AGENTS.md", "IDENTITY.md"):
            text = (REPO_ROOT / name).read_text(encoding="utf-8")
            self.assertEqual(scan_unslop(text), [], name)


class TestHumanizerUnslopContract(unittest.TestCase):
    def test_humanize_keeps_legacy_keys_and_adds_findings(self) -> None:
        analysis = analyze_humanizer("We delve into the crucial landscape.")
        for key in (
            "word_count",
            "sentence_count",
            "avg_sentence_len",
            "ttr",
            "ai_tell_score",
            "ai_tells_found",
            "suggestions",
        ):
            self.assertIn(key, analysis)
        self.assertGreater(len(analysis["findings"]), 0)
        hit = analysis["findings"][0]
        self.assertIn("rule_id", hit)
        self.assertIn("matched_span", hit)
        self.assertIn("fix_hint", hit)
        self.assertIn("severity", hit)

    def test_humanize_file_reports_unslop_span(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "draft.txt"
            path.write_text("Utilize the seamless framework. Let me know if you want edits.", encoding="utf-8")
            res = humanize_file(path)
            self.assertEqual(res["status"], "SUCCESS")
            spans = [item["matched_span"].lower() for item in res["analysis"]["findings"]]
            self.assertTrue(any("utilize" in span for span in spans), spans)


class TestCriticUnslopEvidence(unittest.TestCase):
    def test_critic_emits_unslop_rule_id_and_span(self) -> None:
        episode = {
            "episode_id": "unslop-critic",
            "title": "DNS cache",
            "topic": "dns cache",
            "language": "en",
            "brief_6slot": {
                "hook_tension": "The resolver drops 3 queries.",
                "audience_stakes": "We delve into the crucial cache.",
                "core_twist": "TTL is 30 seconds.",
                "proof_evidence": "tcpdump shows 3 retries.",
                "payoff_loop": "Set TTL to 30.",
            },
            "scenes": [{"scene_id": "S01", "narration": "The resolver drops 3 queries in 2 seconds."}],
        }
        report = evaluate_critic(episode, objective="follows", strict=True, learned_rules=[])
        unslop = [item for item in report["findings"] if str(item["rule_id"]).startswith("UNSLOP-")]
        self.assertTrue(unslop, report["findings"])
        hit = unslop[0]
        self.assertTrue(hit.get("matched_span"))
        self.assertTrue(hit.get("fix_hint"))
        self.assertEqual(hit["severity"], "ERROR")
        self.assertFalse(report["passed"])
        self.assertTrue(report["unslop_hits"])


class TestDoctorStructureChecks(unittest.TestCase):
    def test_doctor_agent_files_and_skill_structure_pass_on_repo(self) -> None:
        from core.resource_governor import GovDecision

        decision = GovDecision(
            action="SERIAL_ONLY",
            concurrency=1,
            reason="mock healthy",
            mem_available_mib=1024.0,
            psi_some_avg10=0.0,
            swap_usage_pct=0.0,
            self_rss_mib=12.0,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"MUSE7_DATA_DIR": tmpdir}):
                with patch("tools.doctor.ResourceGovernor.evaluate", return_value=decision):
                    report = run_doctor(cfg=Muse7Config(), fix=False)
        self.assertEqual(report["checks"]["agent_files"]["status"], "OK", report["checks"]["agent_files"])
        self.assertEqual(report["checks"]["skill_structure"]["status"], "OK", report["checks"]["skill_structure"])
        self.assertEqual(report["checks"]["skill_structure"]["skill_count"], 26)

    def test_doctor_agent_files_fail_on_sloppy_agents(self) -> None:
        from core.resource_governor import GovDecision

        decision = GovDecision(
            action="SERIAL_ONLY",
            concurrency=1,
            reason="mock healthy",
            mem_available_mib=1024.0,
            psi_some_avg10=0.0,
            swap_usage_pct=0.0,
            self_rss_mib=12.0,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / "home"
            home.mkdir()
            (home / "AGENTS.md").write_text(
                "One job: x\nAnti-jobs: y\nVoice: z\nWake: w\n## Rule table\nWe delve into the landscape — now.\n",
                encoding="utf-8",
            )
            (home / "IDENTITY.md").write_text(
                "One job: x\nAnti-jobs: y\nVoice: z\nWake: w\n",
                encoding="utf-8",
            )
            (home / "autonomy.yaml").write_text((REPO_ROOT / "autonomy.yaml").read_text(encoding="utf-8"), encoding="utf-8")
            data_dir = Path(tmpdir) / "data"
            with patch.dict(os.environ, {"MUSE7_DATA_DIR": str(data_dir)}):
                with patch("tools.doctor.ResourceGovernor.evaluate", return_value=decision):
                    report = run_doctor(cfg=Muse7Config(home_override=home), fix=False)
            agent = report["checks"]["agent_files"]
            self.assertEqual(agent["status"], "UNHEALTHY", agent)
            spans = [item["matched_span"].lower() for item in agent["unslop_findings"]]
            self.assertTrue(any("delve" in span or "—" in span or "landscape" in span for span in spans), agent)

    def test_doctor_skill_structure_fails_on_oversize_skill(self) -> None:
        from core.resource_governor import GovDecision

        decision = GovDecision(
            action="SERIAL_ONLY",
            concurrency=1,
            reason="mock healthy",
            mem_available_mib=1024.0,
            psi_some_avg10=0.0,
            swap_usage_pct=0.0,
            self_rss_mib=12.0,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / "home"
            skill_dir = home / "custom-skills" / "too-big"
            skill_dir.mkdir(parents=True)
            body = "---\nname: Too big\ndescription: Oversized skill fixture.\n---\n" + ("word " * 2000)
            (skill_dir / "SKILL.md").write_text(body, encoding="utf-8")
            (home / "AGENTS.md").write_text((REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8"), encoding="utf-8")
            (home / "IDENTITY.md").write_text((REPO_ROOT / "IDENTITY.md").read_text(encoding="utf-8"), encoding="utf-8")
            (home / "autonomy.yaml").write_text((REPO_ROOT / "autonomy.yaml").read_text(encoding="utf-8"), encoding="utf-8")
            data_dir = Path(tmpdir) / "data"
            with patch.dict(os.environ, {"MUSE7_DATA_DIR": str(data_dir)}):
                with patch("tools.doctor.ResourceGovernor.evaluate", return_value=decision):
                    report = run_doctor(cfg=Muse7Config(home_override=home), fix=False)
            skill = report["checks"]["skill_structure"]
            self.assertEqual(skill["status"], "UNHEALTHY", skill)
            self.assertTrue(any("too-big" in issue for issue in skill["issues"]), skill)


if __name__ == "__main__":
    unittest.main()
