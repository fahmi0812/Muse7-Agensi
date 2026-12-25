"""Short-form evidence pack: myth scan, brief QA, metrics, Wilcoxon, decisions, CLI."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from registry.skill_router import SkillRouter
from studio.delivery import compile_publish_pack
from studio.linter import lint_publish_pack
from studio.shortform import (
    compute_video_metrics,
    evaluate_paired_experiment,
    lint_shortform_brief,
    load_shortform_rules,
    render_metrics_template,
    scan_myth_claims,
    wilcoxon_signed_rank,
)


def _pair(i, cr_a=40.0, cr_b=47.0, ssr_a=10.0, ssr_b=15.0, r3s_a=70.0, r3s_b=71.0):
    def row(cr, ssr, r3s, views):
        return {
            "views": views,
            "qualified_views": 1000,
            "unique_viewers": 900,
            "complete_views": cr * 10,
            "avg_watch_time_sec": 18,
            "duration_sec": 30,
            "shares": ssr * 0.6,
            "saves": ssr * 0.4,
            "discovery_views": views * 0.8,
            "new_followers": 9,
            "r3s_pct": r3s,
            "r50_pct": 45,
        }

    return {
        "pair_id": f"P{i:02d}",
        "a": row(cr_a, ssr_a, r3s_a, 3000 + i * 10),
        "b": row(cr_b, ssr_b, r3s_b, 4200 + i * 10),
    }


class TestMythScan(unittest.TestCase):
    def test_myths_fail(self):
        cases = [
            "Amigdala hanya punya 3 detik untuk memutuskan swipe.",
            "Rewatch di atas 100% otomatis berarti kepuasan penonton.",
            "Testing pool TikTok itu 500 views pertama.",
            "Prediction error terbukti menaikkan retensi video pendek.",
            "Zeigarnik membuat open loop menahan retensi penonton.",
            "Open loop selalu membuat video viral.",
            "Cut on beat wajib untuk viral.",
            "SFX membuat viral di setiap video.",
            "Whoosh wajib di setiap edit.",
        ]
        for text in cases:
            res = scan_myth_claims(text)
            self.assertEqual(res["overall_status"], "fail", text)
            self.assertTrue(any(f["rule_id"] == "QA-SF03" for f in res["findings"]))

    def test_negated_audit_context_downgraded(self):
        res = scan_myth_claims("Bukan batas amigdala 3 detik; itu mitos antarmuka.")
        self.assertNotEqual(res["overall_status"], "fail")

    def test_clean_copy_passes(self):
        res = scan_myth_claims("Premis jelas di awal, payoff tuntas, alasan kirim konkret.")
        self.assertEqual(res["overall_status"], "pass")
        self.assertEqual(res["findings"], [])


class TestBriefQA(unittest.TestCase):
    def _good_brief(self):
        return {
            "evidence_status": "hipotesis",
            "platform_surface": "tiktok",
            "duration_bucket": "30-45",
            "duration_sec": 34,
            "premise_0_3s": "Kenapa baterai HP cepat drop setelah update",
            "salience": "Penonton baru update minggu ini",
            "importance": "Tahu setting yang harus dimatikan hari ini",
            "opening_mode": "open_loop_calibrated",
            "payoff_at_sec": 24,
            "share_reason": "Kirim ke teman yang baru update dan mengeluh baterai boros",
            "save_reason": "Checklist setting dipakai ulang tiap update",
            "experiment": {"id": "B", "pair_id": "P01", "arm": "B"},
        }

    def test_good_brief_passes(self):
        res = lint_shortform_brief(self._good_brief())
        self.assertTrue(res["passed"], res)

    def test_open_loop_without_salience_fails(self):
        brief = self._good_brief()
        brief["salience"] = ""
        brief["importance"] = ""
        res = lint_shortform_brief(brief)
        self.assertFalse(res["passed"])
        self.assertTrue(any(f["rule_id"] == "QA-SF02" for f in res["findings"]))

    def test_bucket_and_generic_share_flagged(self):
        brief = self._good_brief()
        brief["duration_sec"] = 12
        brief["share_reason"] = "share ke temanmu"
        res = lint_shortform_brief(brief)
        rules = {f["rule_id"] for f in res["findings"]}
        self.assertIn("QA-SF06", rules)
        self.assertIn("QA-SF04", rules)

    def test_stage_c_audio_vfx_gates(self):
        static = self._good_brief()
        static["market"] = "JP"
        static["opening_camera"] = "static lock-off"
        res = lint_shortform_brief(static)
        self.assertFalse(res["passed"])
        self.assertTrue(any(f["rule_id"] == "QA-SF09" for f in res["findings"]))

        zoom = self._good_brief()
        zoom["market"] = "JP"
        zoom["opening_camera"] = "push_in_subtle"
        self.assertTrue(lint_shortform_brief(zoom)["passed"])

        spam = self._good_brief()
        spam["sfx_spam"] = True
        spam["sfx_palette"] = "whoosh glitch bass drop"
        res = lint_shortform_brief(spam)
        self.assertFalse(res["passed"])
        rules = {f["rule_id"] for f in res["findings"]}
        self.assertIn("QA-SF10", rules)

        beat = self._good_brief()
        beat["force_cut_on_beat"] = True
        res = lint_shortform_brief(beat)
        self.assertFalse(res["passed"])
        self.assertTrue(any(f["rule_id"] == "QA-SF11" for f in res["findings"]))

        sparse = self._good_brief()
        sparse["market"] = "JP"
        sparse["opening_camera"] = "zoom/push-in"
        sparse["sound_design"] = "hindari whoosh; pakai bell_chime hemat"
        self.assertTrue(lint_shortform_brief(sparse)["passed"])


class TestMetricsAndWilcoxon(unittest.TestCase):
    def test_normalized_metrics(self):
        m = compute_video_metrics(_pair(1)["b"])
        self.assertEqual(m["cr_pct"], 47.0)
        self.assertEqual(m["apv_pct"], 60.0)
        self.assertEqual(m["ssr1000"], 15.0)
        self.assertEqual(m["fcr1000"], 10.0)
        self.assertEqual(m["discovery_share_pct"], 80.0)

    def test_missing_denominator_is_none_not_guess(self):
        m = compute_video_metrics({"views": 100})
        self.assertIsNone(m["cr_pct"])
        self.assertIsNone(m["ssr1000"])

    def test_wilcoxon_all_positive(self):
        res = wilcoxon_signed_rank([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
        self.assertEqual(res["n"], 10)
        self.assertLess(res["p_two_sided"], 0.01)

    def test_wilcoxon_zero_and_ties(self):
        self.assertEqual(wilcoxon_signed_rank([0, 0])["p_two_sided"], 1.0)
        res = wilcoxon_signed_rank([1, -1, 2, -2, 3])
        self.assertGreater(res["p_two_sided"], 0.05)


class TestExperimentDecisions(unittest.TestCase):
    def test_lolos_20_pairs(self):
        pairs = [_pair(i, cr_b=46.0 + (i % 3)) for i in range(20)]
        res = evaluate_paired_experiment(pairs, "B")
        self.assertEqual(res["decision"], "LOLOS", res["primary"])
        self.assertGreater(res["views"]["median_ratio"], 1.0)

    def test_belum_cukup_sampel(self):
        res = evaluate_paired_experiment([_pair(i) for i in range(10)], "B")
        self.assertEqual(res["decision"], "BELUM_CUKUP_SAMPEL")

    def test_guardrail_breach_fails_despite_cr_win(self):
        pairs = [_pair(i, r3s_b=60.0) for i in range(20)]
        res = evaluate_paired_experiment(pairs, "B")
        self.assertEqual(res["decision"], "GAGAL")
        self.assertTrue(res["guardrails"]["breaches"])

    def test_inkonklusif_when_no_effect(self):
        pairs = [_pair(i, cr_b=40.0, ssr_b=10.0, r3s_b=70.0) for i in range(20)]
        res = evaluate_paired_experiment(pairs, "A")
        self.assertEqual(res["decision"], "INKONKLUSIF")


class TestIntegration(unittest.TestCase):
    def test_rules_cartridge_and_skill_present(self):
        rules = load_shortform_rules()
        self.assertEqual(rules["rules_version"], "2026-12-25")
        statuses = {c["status"] for c in rules["claims"]}
        self.assertEqual(statuses, {"terverifikasi", "sebagian", "hipotesis"})
        claim_ids = {c["id"] for c in rules["claims"]}
        self.assertTrue({"SF-11", "SF-12", "SF-13", "SF-14", "SF-15"} <= claim_ids)
        qa_ids = {q["id"] for q in rules["qa_gates"]}
        self.assertTrue({"QA-SF09", "QA-SF10", "QA-SF11"} <= qa_ids)
        self.assertEqual(rules["trendradar_stage_c"]["sample_videos"], 569)
        skill = REPO_ROOT / "custom-skills" / "short-form-evidence" / "SKILL.md"
        self.assertTrue(skill.is_file())
        self.assertLess(skill.stat().st_size, 6144)

    def test_publish_pack_has_metrics_block_and_myth_warn(self):
        episode = {
            "episode_id": "demo-sf",
            "title": "Cara Kerja DNS",
            "topic": "DNS",
            "language": "id",
            "aspect_ratio": "9:16",
            "target_duration_sec": 30,
            "brief_6slot": {
                "hook_tension": "DNS lambat bikin semua aplikasi terasa lemot",
                "payoff_loop": "Ganti resolver dan ukur ulang",
                "ai_disclosure": "stylized_exempt",
                "evidence_status": "sebagian",
            },
        }
        pack = compile_publish_pack(episode)
        self.assertIn("Threads", pack)
        self.assertIn("LinkedIn", pack)
        self.assertIn("Metrik Video Pendek", pack)
        self.assertIn("evidence_status: sebagian", pack)
        findings = lint_publish_pack(
            "Amigdala hanya punya 3 detik untuk swipe.",
            language="id",
            ai_disclosure="stylized_exempt",
        )
        self.assertTrue(any(f["rule_id"] == "GROWTH-05" for f in findings))

    def test_skill_routed_for_evidence_queries(self):
        with tempfile.TemporaryDirectory() as td:
            router = SkillRouter(
                Path(td) / "muse7.db", REPO_ROOT / "registry" / "synonyms_id_en.json"
            )
            router.build_index(
                custom_skills_dir=REPO_ROOT / "custom-skills",
                catalog_path=REPO_ROOT / "registry" / "skill_catalog.json",
            )
            for query in (
                "shortform evidence wilcoxon experiment retention",
                "eksperimen bukti klaim retensi hipotesis",
            ):
                ids = [r["skill_id"] for r in router.route(query, top_k=5)]
                self.assertIn("short-form-evidence", ids, f"{query}: {ids}")

    def test_metrics_template_en(self):
        self.assertIn("Short-Form Metrics", render_metrics_template("hipotesis", "en"))

    def test_cli_growth_evidence_and_experiment(self):
        with tempfile.TemporaryDirectory() as td:
            spec = Path(td) / "pairs.json"
            spec.write_text(
                json.dumps(
                    {"experiment_id": "B", "pairs": [_pair(i) for i in range(20)]}
                ),
                encoding="utf-8",
            )
            env = {
                "PATH": "/usr/bin:/bin:/usr/local/bin",
                "HOME": td,
                "MUSE7_DATA_DIR": str(Path(td) / ".muse7"),
                "TMPDIR": str(Path(td) / ".muse7" / "tmp"),
            }
            Path(env["TMPDIR"]).mkdir(parents=True)
            for argv in (
                ["studio", "growth", "evidence", "--text", "Open loop selalu viral", "--json"],
                ["studio", "growth", "experiment", "--spec-file", str(spec), "--json"],
            ):
                proc = subprocess.run(
                    [sys.executable, str(REPO_ROOT / "cli" / "muse7_ctl.py"), *argv],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=60,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                payload = json.loads(proc.stdout)
                self.assertTrue(payload["ok"], payload)


if __name__ == "__main__":
    unittest.main()
