"""Tests for studio/growth.py, GROWTH-01..04 linter advisories, trend convergence, and CLI wiring."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from studio.growth import (
    analyze_retention_csv,
    audit_compliance,
    calculate_cuan_rubric,
    compute_outliers,
    preview_caption_fold,
    score_hook_bilingual,
)
from studio.linter import lint_episode, lint_publish_pack
from tools.research_synthesizer import score_trend_convergence

REPO_ROOT = Path(__file__).resolve().parent.parent


def _base_episode(
    *,
    language: str = "id",
    title: str = "Cara hemat 50rb belanja harian tanpa boncos",
    narration_s01: str = "Masih boncos 50rb tiap minggu gara-gara salah beli toner?",
    extra_narration: str = "Ini perbandingan nyata berdasarkan uji pemakaian 14 hari di rumah.",
    proof_evidence: str = "Uji pemakaian 14 hari hemat 50rb per minggu.",
) -> dict:
    return {
        "episode_id": "growth_test_ep",
        "title": title,
        "topic": "Perbandingan biaya perawatan harian",
        "language": language,
        "aspect_ratio": "9:16",
        "style_preset": "cyber-forensics",
        "character_preset": "char-host-analyst",
        "asset_mode": "programmatic",
        "audio_mode": "speech",
        "brief_6slot": {
            "hook_tension": narration_s01,
            "audience_stakes": "Dompet bocor tiap minggu kalau salah pilih produk.",
            "core_twist": "Bukan merek mahal, tapi ukuran botol dan frekuensi pakai.",
            "proof_evidence": proof_evidence,
            "payoff_loop": "Hitung biaya per mili sebelum kamu beli lagi.",
            "style_preset": "cyber-forensics",
            "ai_disclosure": "stylized_exempt",
        },
        "scenes": [
            {
                "scene_id": "S01",
                "duration_sec": 3.0,
                "narration": narration_s01,
                "visual_prompt": "Clean studio desk top-down lock-off shot comparing two unmarked bottles",
                "card_headline": "Hemat 50rb",
                "card_subtext": "Cek ukuran botol",
                "camera": {
                    "motion": "push_in_subtle",
                    "zoom_start": 1.0,
                    "zoom_end": 1.06,
                    "pan_x_start": 0.0,
                    "pan_x_end": 0.0,
                    "pan_y_start": 0.0,
                    "pan_y_end": 0.0,
                    "roll_deg": 0.0,
                },
                "captions": [],
            },
            {
                "scene_id": "S02",
                "duration_sec": 7.0,
                "narration": extra_narration,
                "visual_prompt": "Subtle handheld close-up of simple cost breakdown chart on table",
                "card_headline": "Uji 14 hari",
                "card_subtext": "Biaya per mili",
                "camera": {
                    "motion": "pull_out_reveal",
                    "zoom_start": 1.08,
                    "zoom_end": 1.0,
                    "pan_x_start": 0.0,
                    "pan_x_end": 0.0,
                    "pan_y_start": 0.0,
                    "pan_y_end": 0.0,
                    "roll_deg": 0.0,
                },
                "captions": [],
            },
        ],
    }


def _cli_env(tmp_path: Path) -> dict:
    data_dir = tmp_path / "muse7_data"
    tmp_dir = data_dir / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "MUSE7_HOME": str(REPO_ROOT),
            "MUSE7_DATA_DIR": str(data_dir),
            "MUSE7_STUDIO_DIR": str(data_dir / "studio"),
            "MUSE7_YOUR_FILES_DIR": str(tmp_path / "your_files"),
            "TMPDIR": str(tmp_dir),
        }
    )
    return env


def _run_ctl(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "cli" / "muse7_ctl.py"), *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


class TestHookScoring(unittest.TestCase):
    def test_dealbreakers_and_emoji_spam_capped(self):
        for bad in (
            "Halo guys hari ini kita bahas skincare murah",
            "Hey guys welcome back to my channel today",
            "Stop scrolling! Ini 3 alasan produk ini bagus",
            "🔥🔥🔥 Rahasia hemat 50rb tiap minggu buat kamu",
        ):
            res = score_hook_bilingual(bad, lang="id")
            self.assertLessEqual(res["score"], 45, msg=f"Expected cap <= 45 for {bad!r}, got {res}")
            self.assertGreater(len(res["dealbreakers"]), 0)

    def test_indonesian_pro_drop_slang_and_strong_hook(self):
        pro_drop = score_hook_bilingual("Masih boncos gocap beli toner alkohol?", lang="id")
        self.assertGreaterEqual(pro_drop["breakdown"]["address"], 16)
        self.assertGreaterEqual(pro_drop["score"], 70)
        self.assertIn(pro_drop["tier"], ("OK", "STRONG"))

        strong = score_hook_bilingual("Kamu buang Rp 50rb tiap minggu kalau salah beli serum ini", lang="id")
        self.assertGreaterEqual(strong["score"], 75)
        self.assertEqual(strong["tier"], "STRONG")
        self.assertEqual(strong["dealbreakers"], [])


class TestComplianceAudit(unittest.TestCase):
    def test_bpom_ojk_algospeak_zero_width_and_negation(self):
        bpom = audit_compliance("Serum ini menyembuhkan jerawat parah dalam 3 hari", category="skincare")
        self.assertEqual(bpom["overall_status"], "fail")
        self.assertEqual(bpom["states"]["regulatory_compliance"], "fail")

        ojk = audit_compliance("Ikuti kelas ini profit pasti dan auto kaya tanpa risiko", category="finance")
        self.assertEqual(ojk["overall_status"], "fail")
        self.assertTrue(len(ojk["findings"]) >= 1)

        algospeak = audit_compliance("Produk ini m.e.n.y.e.m.b.u.h.k.a.n penyakit dan pr0f1t p4st1!", category="general")
        self.assertEqual(algospeak["overall_status"], "fail")
        self.assertTrue(any(f["match_surface"] == "algospeak_folded" for f in algospeak["findings"]))

        zw = audit_compliance("Ini m\u200benyembuhkan penyakit dalam sehari", category="health")
        self.assertEqual(zw["overall_status"], "fail")

        negated = audit_compliance("Ini bukan obat mujarab yang langsung bereaksi", category="health")
        self.assertEqual(negated["overall_status"], "review_negated_context")
        self.assertTrue(any(f["negated_context"] for f in negated["findings"]))

        shb02 = audit_compliance("Klik link wa langsung transfer biar cepat", category="general")
        self.assertEqual(shb02["overall_status"], "fail")
        self.assertTrue(any(f["rule_id"] == "SHB-02" for f in shb02["findings"]))

    def test_regulated_zero_hit_is_unknown_and_affiliate_disclosure(self):
        zero_hit = audit_compliance("Teksturnya ringan dan cepat meresap di pagi hari.", category="skincare")
        self.assertEqual(zero_hit["states"]["regulatory_compliance"], "unknown")
        self.assertEqual(zero_hit["overall_status"], "unknown")

        missing_disc = audit_compliance("Cek keranjang kuning sekarang untuk promo hari ini!", category="general")
        self.assertTrue(any(f["rule_id"] == "AFF-DISC-01" for f in missing_disc["findings"]))

        with_disc = audit_compliance("Cek keranjang kuning sekarang #affiliate #iklan", category="general")
        self.assertFalse(any(f["rule_id"] == "AFF-DISC-01" for f in with_disc["findings"]))

    def test_rules_stale_warning_future_date(self):
        res = audit_compliance("Review singkat produk harian.", category="general", today_iso="2028-01-01")
        self.assertTrue(res["rules_stale_warning"])
        self.assertTrue(any("last reviewed" in w for w in res["warnings"]))


class TestRetentionAndOutliers(unittest.TestCase):
    def test_retention_csv_percent_seconds_transcript_and_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ret_pct = tmp_path / "ret_pct.csv"
            ret_pct.write_text(
                "video_position_pct,retention_pct\n0,100\n25,80\n50,45\n75,40\n100,30\n",
                encoding="utf-8",
            )
            res_pct = analyze_retention_csv(ret_pct)
            self.assertEqual(res_pct["position_unit"], "percent")
            self.assertEqual(res_pct["steepest_dropoffs"][0]["drop_pp"], 35.0)
            self.assertEqual(res_pct["steepest_dropoffs"][0]["from_pos"], 25.0)
            self.assertEqual(res_pct["steepest_dropoffs"][0]["to_pos"], 50.0)

            ret_sec = tmp_path / "ret_sec.csv"
            ret_sec.write_text(
                "second,retention_pct\n0,1.0\n5,0.85\n10,0.40\n15,0.35\n",
                encoding="utf-8",
            )
            tr = [
                {"start_sec": 0, "end_sec": 5, "text": "Opening hook"},
                {"start_sec": 5, "end_sec": 10, "text": "Long preamble section"},
                {"start_sec": 10, "end_sec": 15, "text": "Product payoff"},
            ]
            res_sec = analyze_retention_csv(ret_sec, transcript_rows=tr)
            self.assertEqual(res_sec["position_unit"], "seconds")
            self.assertEqual(res_sec["steepest_dropoffs"][0]["drop_pp"], 45.0)
            self.assertEqual(res_sec["steepest_dropoffs"][0]["transcript_text"], "Long preamble section")

            # Symlink rejected
            sym = tmp_path / "ret_sym.csv"
            os.symlink(ret_sec, sym)
            with self.assertRaises(ValueError):
                analyze_retention_csv(sym)

            # FIFO rejected
            fifo = tmp_path / "ret_fifo.csv"
            os.mkfifo(fifo)
            with self.assertRaises(ValueError):
                analyze_retention_csv(fifo)

            # CAPTCHA marker rejected (including zero-width / inline HTML obfuscation)
            cap = tmp_path / "ret_cap.csv"
            cap.write_text("second,retention_pct\n0,100\n5,Please verify you are human captcha\n", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                analyze_retention_csv(cap)
            self.assertTrue(str(ctx.exception).startswith("CAPTCHA_GATE_DETECTED:"))

            cap_obf = tmp_path / "ret_cap_obf.csv"
            cap_obf.write_text(
                "second,retention_pct\n0,100\n5,re<span>cap</span>t\u200bcha challenge\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as ctx_obf:
                analyze_retention_csv(cap_obf)
            self.assertTrue(str(ctx_obf.exception).startswith("CAPTCHA_GATE_DETECTED:"))

    def test_outliers_small_account_beats_large_and_edge_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_p = Path(tmp) / "views.csv"
            csv_p.write_text(
                "account,video_id,title,views\n"
                "small_creator,s1,Hook A,100\n"
                "small_creator,s2,Hook B,100\n"
                "small_creator,s3,Breakout,400\n"
                "big_creator,b1,Normal,100000\n"
                "big_creator,b2,Normal2,100000\n"
                "big_creator,b3,SlightlyUp,120000\n"
                "zero_creator,z1,Zero1,0\n"
                "zero_creator,z2,Zero2,0\n"
                "solo_creator,x1,OnlyOne,999\n",
                encoding="utf-8",
            )
            res = compute_outliers(csv_p, min_breakout_ratio=2.0)
            self.assertEqual(res["outliers"][0]["video_id"], "s3")
            self.assertEqual(res["outliers"][0]["breakout_ratio"], 4.0)
            self.assertNotIn("b3", [o["video_id"] for o in res["outliers"]])
            self.assertNotIn("x1", [o["video_id"] for o in res["outliers"]])
            solo = next(r for r in res["ranked"] if r["video_id"] == "x1")
            self.assertTrue(solo["single_video_account"])
            zero = next(r for r in res["ranked"] if r["video_id"] == "z1")
            self.assertEqual(zero["breakout_ratio"], 0.0)


class TestRubricFoldAndConvergence(unittest.TestCase):
    def test_cuan_rubric_goals_verdicts_and_needs_detail(self):
        scores_money = {
            "real_problem": 4,
            "money": 4,
            "adoption": 2,
            "immediate_appeal": 2,
            "fun": 1,
            "defensibility": 2,
            "simplicity": 2,
            "distribution": 2,
        }
        r_money = calculate_cuan_rubric(scores_money, goal="make_money")
        r_os = calculate_cuan_rubric(scores_money, goal="open_source")
        r_fun = calculate_cuan_rubric(scores_money, goal="fun")
        self.assertGreater(r_money["final_score"], r_os["final_score"])
        self.assertGreater(r_os["final_score"], r_fun["final_score"])
        self.assertEqual(r_money["verdict"], "SHIP")

        low_scores = {k: 1 for k in scores_money}
        self.assertEqual(calculate_cuan_rubric(low_scores, goal="make_money")["verdict"], "KILL")

        mid_scores = {k: 2 for k in scores_money}
        self.assertEqual(calculate_cuan_rubric(mid_scores, goal="make_money")["verdict"], "FIX")

        und = dict(scores_money, understandability=0.2)
        self.assertEqual(calculate_cuan_rubric(und, goal="make_money")["verdict"], "NEEDS_DETAIL")

    def test_preview_caption_fold_limits_and_hashtags(self):
        long_cap = "A" * 140 + " #a #b #c #d #e #f"
        ig = preview_caption_fold(long_cap, platform="instagram")
        tt = preview_caption_fold(long_cap, platform="tiktok")
        yt = preview_caption_fold(long_cap, platform="youtube")
        self.assertEqual(ig["fold_limit"], 125)
        self.assertEqual(tt["fold_limit"], 100)
        self.assertEqual(yt["fold_limit"], 60)
        self.assertTrue(ig["truncated"])
        self.assertFalse(ig["hashtag_hygiene_ok"])
        self.assertEqual(ig["hashtag_count"], 6)

    def test_score_trend_convergence_30d_cutoff_and_boost(self):
        now_ep = 1_760_000_000
        items = [
            {"topic": "topdown affiliate", "source": "tiktok", "timestamp_epoch": now_ep - 5 * 86400},
            {"topic": "topdown affiliate", "source": "youtube", "timestamp_epoch": now_ep - 10 * 86400},
            {"topic": "exact boundary", "source": "ig", "timestamp_epoch": now_ep - 30 * 86400},
            {"topic": "stale topic", "source": "ig", "timestamp_epoch": now_ep - 31 * 86400},
            {"topic": "single source", "source": "tiktok", "timestamp_epoch": now_ep - 2 * 86400},
        ]
        res = score_trend_convergence(items, window_days=30, now_epoch=now_ep)
        self.assertEqual(res["accepted_count"], 4)
        self.assertEqual(res["dropped_stale_count"], 1)
        top = res["topics"][0]
        self.assertEqual(top["topic"], "topdown affiliate")
        self.assertTrue(top["converged"])
        self.assertEqual(top["unique_sources"], 2)
        self.assertGreater(top["convergence_multiplier"], 1.0)
        topic_names = [t["topic"] for t in res["topics"]]
        self.assertIn("exact boundary", topic_names)
        self.assertNotIn("stale topic", topic_names)


class TestLinterGrowthAndCliE2E(unittest.TestCase):
    def test_linter_growth_01_to_04_warn_and_strict(self):
        ep = _base_episode(
            narration_s01="Halo guys ini produk yang menyembuhkan jerawat parah cek keranjang kuning",
            extra_narration="Cek keranjang kuning sekarang biar kamu dapat promo hari ini.",
        )
        rep_warn = lint_episode(ep, strict_growth=False)
        rule_ids = {f["rule_id"] for f in rep_warn["findings"]}
        self.assertIn("GROWTH-01", rule_ids)
        self.assertIn("GROWTH-02", rule_ids)
        self.assertIn("GROWTH-03", rule_ids)
        self.assertTrue(rep_warn["passed"])
        self.assertEqual(rep_warn["error_count"], 0)
        self.assertGreaterEqual(rep_warn["warn_count"], 3)

        # GROWTH-02 must NOT duplicate AFF-DISC-01
        g2_msgs = [f["message"] for f in rep_warn["findings"] if f["rule_id"] == "GROWTH-02"]
        self.assertFalse(any("AFF-DISC-01" in m for m in g2_msgs))

        rep_strict = lint_episode(ep, strict_growth=True)
        self.assertFalse(rep_strict["passed"])
        self.assertGreaterEqual(rep_strict["error_count"], 3)

        pp_text = (
            "## Caption\n"
            + ("Ini adalah caption panjang sekali untuk menguji batas lipatan Instagram " * 3)
            + "#satu #dua #tiga #empat #lima #enam\n"
        )
        pp_findings = lint_publish_pack(pp_text, language="id", ai_disclosure="stylized_exempt")
        g4 = [f for f in pp_findings if f["rule_id"] == "GROWTH-04"]
        self.assertEqual(len(g4), 1)
        self.assertEqual(g4[0]["severity"], "WARN")

        # compile_publish_pack() format with short Instagram Reels caption -> no false-positive GROWTH-04
        pp_compiled = (
            "# Paket Publikasi: Judul Uji Singkat\n\n"
            "- ID Episode: `ep_1`\n"
            "- Status Pengungkapan (`ai_disclosure`): `stylized_exempt`\n"
            "- Gerbang Manusia (`A5`): Wajib konfirmasi pengguna sebelum unggah.\n\n"
            "## Draf 6 Platform\n\n"
            "### 3. Instagram Reels\n"
            "- Keterangan: Hook singkat ini jelas dan padat untuk tes.\n\n"
            "### 6. LinkedIn\n"
            "- Catatan Profesional: " + ("Penjelasan panjang untuk LinkedIn. " * 6) + "\n"
        )
        g4_compiled = [
            f
            for f in lint_publish_pack(pp_compiled, language="id", ai_disclosure="stylized_exempt")
            if f["rule_id"] == "GROWTH-04"
        ]
        self.assertEqual(g4_compiled, [])

        # Markdown without any explicit caption block -> skip GROWTH-04 (no false positive)
        pp_no_cap = "# Catatan Internal\n\n" + ("Ini paragraf dokumentasi panjang tanpa blok caption. " * 6)
        g4_no_cap = [
            f
            for f in lint_publish_pack(pp_no_cap, language="id", ai_disclosure="stylized_exempt")
            if f["rule_id"] == "GROWTH-04"
        ]
        self.assertEqual(g4_no_cap, [])

    def test_cli_studio_growth_subcommands_and_captcha_exit4(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = _cli_env(tmp_path)

            r_hook = _run_ctl(env, "studio", "growth", "hook", "--text", "Masih boncos 50rb tiap minggu?", "--lang", "id", "--json")
            self.assertEqual(r_hook.returncode, 0, msg=r_hook.stderr)
            self.assertTrue(json.loads(r_hook.stdout)["ok"])

            r_comp = _run_ctl(env, "studio", "growth", "compliance", "--text", "Profit pasti auto kaya tanpa risiko", "--category", "finance", "--json")
            self.assertEqual(r_comp.returncode, 0, msg=r_comp.stderr)
            self.assertEqual(json.loads(r_comp.stdout)["details"]["overall_status"], "fail")

            ret_csv = tmp_path / "ret.csv"
            ret_csv.write_text("second,retention_pct\n0,100\n5,60\n10,50\n", encoding="utf-8")
            r_ret = _run_ctl(env, "studio", "growth", "retention", "--csv", str(ret_csv), "--json")
            self.assertEqual(r_ret.returncode, 0, msg=r_ret.stderr)
            self.assertEqual(json.loads(r_ret.stdout)["details"]["steepest_dropoffs"][0]["drop_pp"], 40.0)

            out_csv = tmp_path / "views.csv"
            out_csv.write_text("account,views\na,100\na,100\na,500\n", encoding="utf-8")
            r_out = _run_ctl(env, "studio", "growth", "outlier", "--csv", str(out_csv), "--min-ratio", "2.0", "--json")
            self.assertEqual(r_out.returncode, 0, msg=r_out.stderr)
            self.assertEqual(len(json.loads(r_out.stdout)["details"]["outliers"]), 1)

            tri_json = tmp_path / "triage.json"
            tri_json.write_text(
                json.dumps(
                    {
                        "scores": {
                            "real_problem": 4,
                            "money": 4,
                            "adoption": 3,
                            "immediate_appeal": 3,
                            "fun": 2,
                            "defensibility": 3,
                            "simplicity": 3,
                            "distribution": 3,
                        }
                    }
                ),
                encoding="utf-8",
            )
            r_tri = _run_ctl(env, "studio", "growth", "triage", "--spec-file", str(tri_json), "--goal", "make_money", "--json")
            self.assertEqual(r_tri.returncode, 0, msg=r_tri.stderr)
            self.assertEqual(json.loads(r_tri.stdout)["details"]["verdict"], "SHIP")

            cap_csv = tmp_path / "cap.csv"
            cap_csv.write_text("second,retention_pct\n0,100\n5,cloudflare turnstile verify you are human captcha\n", encoding="utf-8")
            r_cap = _run_ctl(env, "studio", "growth", "retention", "--csv", str(cap_csv), "--json")
            self.assertEqual(r_cap.returncode, 4, msg=r_cap.stdout)
            cap_env = json.loads(r_cap.stdout)
            self.assertEqual(cap_env["status"], "BLOCKED_CAPTCHA")


if __name__ == "__main__":
    unittest.main()
