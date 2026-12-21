"""Unit, regression, security, and CLI tests for studio.ugc_qc."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio.ugc_qc import (
    evaluate_ugc_qc,
    parse_ass_file,
    parse_srt_file,
    scan_frames_ocr,
    scan_placeholders,
)


def _clean_manifest() -> Dict[str, Any]:
    return {
        "manifest_version": "1.0",
        "video_sha256": "a" * 64,
        "platform": "tiktok",
        "resolution": {"width": 1080, "height": 1920},
        "compliance_category": "affiliate",
        "is_affiliate": True,
        "is_ai_demo": False,
        "caption": "Swatch resmi shade Rose 02 dari toko official. #affiliate #iklan",
        "product": {
            "name": {"value": "Lip Tint Demo", "verification_status": "verified", "source": "official_catalog"},
            "shade": {"value": "Rose 02", "verification_status": "verified", "source": "official_swatch"},
            "store": {"value": "Official Store", "verification_status": "verified", "source": "marketplace_api"},
            "price": {"value": "Rp59.000", "verification_status": "verified", "source": "marketplace_api"},
            "stock": {"value": "available", "verification_status": "verified", "source": "marketplace_api"},
            "commission": {"value": "10%", "verification_status": "verified", "source": "affiliate_portal"},
            "link": {"value": "https://example.com/item", "verification_status": "verified", "source": "affiliate_portal"},
            "bpom": {"value": "NA18240100001", "verification_status": "verified", "source": "cekbpom.pom.go.id"},
        },
        "assets": {
            "product_photo": {"official": True, "verification_status": "verified"},
            "swatch_chart": {"official": True, "verification_status": "verified"},
            "music": {
                "official": True,
                "verification_status": "verified",
                "license_proof": "tiktok_commercial_library_id_1234",
            },
        },
        "claims": [
            {
                "id": "claim_shade",
                "text": "Warna Rose 02 hasil dapat berbeda tergantung warna bibir",
                "appears_in_final": True,
                "verification_status": "verified",
                "source": "official_swatch",
                "checked_at": "2026-12-20T00:00:00Z",
                "is_price_snapshot": False,
            }
        ],
        "overlays": [
            {
                "id": "product_card_main",
                "kind": "product_card",
                "start_sec": 2.0,
                "end_sec": 6.0,
                "bbox": [100, 320, 720, 500],
                "text": "Lip Tint Demo\nShade: Rose 02",
                "info_lines": ["Lip Tint Demo", "Shade: Rose 02"],
            }
        ],
        "subtitles": [
            {
                "id": "sub_1",
                "start_sec": 2.0,
                "end_sec": 6.0,
                "bbox": [120, 1200, 860, 1340],
                "text": "Cek warna aslinya\ndi swatch resmi.",
                "line_count": 2,
            }
        ],
        "brand_signatures": ["saranghana, saranghanaku"],
        "dialogues": [
            {"timestamp_sec": 1.0, "text": "Aku coba shade Rose 02 sebelum berangkat."}
        ],
        "continuity_checks": [
            {"category": "face_age_body", "severity": "PASS", "note": "Consistent"},
            {"category": "hair_outfit_accessories", "severity": "PASS", "note": "Consistent"},
            {"category": "packaging_cap_label_applicator", "severity": "PASS", "note": "Consistent"},
            {"category": "props_set_mirror_hands_heels", "severity": "PASS", "note": "Consistent"},
            {"category": "skin_plastic_bokeh_morphing", "severity": "PASS", "note": "Natural"},
            {"category": "before_after_delta", "severity": "PASS", "note": "Clear baseline"},
        ],
        "before_after": {"has_demo": True, "baseline_distinct_verified": True},
    }


def _sarang_hana_fixture() -> Dict[str, Any]:
    """Synthetic metadata-only regression fixture for Sarang Hana 'Telat ke Pesta'."""
    return {
        "manifest_version": "1.0",
        "title": "Telat ke Pesta",
        "duration_sec": 30.0,
        "video_sha256": "cc2072898e8bbf92f82e4f4cb87927320952215a6d239c2cf406f93531feea19",
        "platform": "tiktok",
        "style_preset": "warm-documentary",
        "resolution": {"width": 1080, "height": 1920},
        "compliance_category": "affiliate",
        "is_affiliate": True,
        "is_ai_demo": True,
        "caption": "Telat ke pesta? Cek shade baru ini! #skincare #makeup",
        "product": {
            "name": {"value": "Sarang Hana Lip Cream", "verification_status": "verified", "source": "brief"},
            "shade": {"value": "Berry", "verification_status": "unverified", "source": ""},
            "store": {"value": "Official", "verification_status": "unverified", "source": ""},
            "price": {"value": "Rp49.000", "verification_status": "snapshot", "source": ""},
            "stock": {"value": "", "verification_status": "unverified", "source": ""},
            "commission": {"value": "", "verification_status": "unverified", "source": ""},
            "link": {"value": "", "verification_status": "unverified", "source": ""},
            "bpom": {"value": "NA18249999999", "verification_status": "unverified", "source": ""},
        },
        "assets": {
            "product_photo": {"official": True, "verification_status": "verified"},
            "swatch_chart": {"official": False, "verification_status": "unverified"},
            "music": {"official": True, "verification_status": "verified", "license_proof": "demo_lib"},
        },
        "claims": [
            {
                "id": "bpom_claim",
                "text": "BPOM NA18249999999",
                "appears_in_final": True,
                "verification_status": "unverified",
                "source": "",
                "checked_at": "",
            }
        ],
        "overlays": [
            {
                "id": "disc_top_bad",
                "kind": "text_overlay",
                "start_sec": 0.0,
                "end_sec": 3.0,
                "bbox": [0.08, 0.02, 0.65, 0.12],
                "text": "Simulasi AI affiliate demo",
                "is_disclosure": True,
                "font_size": 60,
                "border_px": 2,
                "bg_alpha": 0.80,
                "style": "boxed_outline",
            },
            {
                "id": "product_card_intro",
                "kind": "product_card",
                "start_sec": 4.0,
                "end_sec": 6.0,
                "bbox": [80, 320, 900, 760],
                "text": "Sarang Hana Lip Cream\nShade Berry",
                "info_lines": ["Sarang Hana Lip Cream", "Shade Berry"],
                "font_size": 36,
                "bg_alpha": 0.72,
                "border_px": 3,
            },
            {
                "id": "swatch_panel",
                "kind": "swatch_panel",
                "start_sec": 11.0,
                "end_sec": 18.0,
                "bbox": [80, 900, 900, 1480],
                "text": "[swatch resmi: tunggu verifikasi]",
                "is_large_panel": True,
            },
            {
                "id": "info_panel_extra",
                "kind": "info_panel",
                "start_sec": 12.0,
                "end_sec": 17.0,
                "bbox": [80, 300, 900, 820],
                "text": "BPOM NA18249999999",
                "is_large_panel": True,
            },
            {
                "id": "product_card_bottom",
                "kind": "product_card",
                "start_sec": 12.0,
                "end_sec": 18.0,
                "bbox": [90, 1520, 920, 1820],
                "text": "Sarang Hana\nHarga Rp49.000\nShade Berry\nStok terbatas",
                "info_lines": ["Sarang Hana", "Harga Rp49.000", "Shade Berry", "Stok terbatas"],
            },
            {
                "id": "end_card_tag_leak",
                "kind": "end_card",
                "start_sec": 25.0,
                "end_sec": 28.0,
                "bbox": [100, 620, 860, 880],
                "text": "saranghana, saranghanaku",
            },
            {
                "id": "brand_badge",
                "kind": "brand_label",
                "start_sec": 0.0,
                "end_sec": 30.0,
                "bbox": [60, 120, 460, 300],
                "text": "SARANG HANA",
                "persistent": True,
                "limited_to_intro_endcard": False,
            },
        ],
        "subtitles": [
            {
                "id": "sub_4_6",
                "start_sec": 4.0,
                "end_sec": 6.0,
                "bbox": [100, 1280, 880, 1420],
                "text": "Sarang Hana Lip Cream Shade Berry",
                "line_count": 1,
            },
            {
                "id": "sub_11_18",
                "start_sec": 11.0,
                "end_sec": 18.0,
                "bbox": [100, 1280, 880, 1460],
                "text": "Warnanya cakep banget buat pesta malam ini",
                "line_count": 2,
            },
            {
                "id": "sub_25_28",
                "start_sec": 25.0,
                "end_sec": 28.0,
                "bbox": [100, 1280, 880, 1420],
                "text": "saranghana, saranghanaku",
                "line_count": 1,
            },
        ],
        "brand_signatures": ["saranghana, saranghanaku"],
        "dialogues": [
            {"timestamp_sec": 25.0, "text": "Saranghana, saranghanaku!"}
        ],
        "continuity_checks": [
            {
                "category": "packaging_cap_label_applicator",
                "severity": "MAJOR",
                "timestamp_sec": 14.0,
                "note": "Cap shape changes between shots",
            }
        ],
        "before_after": {
            "has_demo": True,
            "baseline_distinct_verified": False,
            "timestamp_sec": 19.0,
            "note": "Lip baseline too similar to after shot",
        },
    }


def _mock_ocr_checked() -> Dict[str, Any]:
    return {
        "ocr_status": "CHECKED",
        "visual_text_verified": True,
        "frames_checked": 4,
        "reason": "",
        "findings": [],
        "extracted_texts": [],
    }


class TestUgcQc(unittest.TestCase):
    def test_01_subtitle_overlap_info_panel_blocker_repair_required(self):
        m = _clean_manifest()
        m["overlays"].append(
            {
                "id": "swatch_panel",
                "kind": "swatch_panel",
                "start_sec": 2.0,
                "end_sec": 5.0,
                "bbox": [100, 1100, 860, 1360],
                "text": "Swatch Rose 02",
            }
        )
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        self.assertEqual(res["qc_status"], "REPAIR_REQUIRED")
        self.assertTrue(
            any(f["code"] == "SUBTITLE_OVERLAY_OVERLAP" and f["severity"] == "BLOCKER" for f in res["findings"])
        )

    def test_02_placeholder_swatch_blocker(self):
        hits = scan_placeholders("[swatch resmi: tunggu verifikasi]", location="overlay:swatch")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["severity"], "BLOCKER")
        self.assertEqual(hits[0]["code"], "PLACEHOLDER_BRACKET")

    def test_03_placeholder_harga_blocker(self):
        hits = scan_placeholders("Harga promo hanya [HARGA]", location="overlay:price")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["severity"], "BLOCKER")
        self.assertIn("[HARGA]", hits[0]["message"])

    def test_04_unverified_bpom_in_overlay_blocked_unverified_claim(self):
        m = _clean_manifest()
        m["product"]["bpom"]["verification_status"] = "unverified"
        m["overlays"][0]["text"] = "Sudah BPOM NA18240100001"
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        self.assertEqual(res["qc_status"], "BLOCKED_UNVERIFIED_CLAIM")
        self.assertTrue(
            any(f["code"] == "BPOM_UNVERIFIED_IN_FINAL" and f["severity"] == "BLOCKER" for f in res["findings"])
        )

    def test_05_product_card_bottom_safe_zone_blocker(self):
        m = _clean_manifest()
        m["overlays"][0]["bbox"] = [100, 1500, 720, 1850]
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        self.assertEqual(res["qc_status"], "REPAIR_REQUIRED")
        self.assertTrue(
            any(f["code"] == "SAFE_ZONE_BOTTOM_VIOLATION" and f["severity"] == "BLOCKER" for f in res["findings"])
        )

    def test_06_large_persistent_brand_label_major(self):
        m = _clean_manifest()
        m["overlays"].append(
            {
                "id": "brand_persist",
                "kind": "brand_label",
                "start_sec": 0.0,
                "end_sec": 15.0,
                "bbox": [50, 220, 500, 420],
                "text": "BRAND",
                "persistent": True,
                "limited_to_intro_endcard": False,
            }
        )
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        self.assertEqual(res["qc_status"], "REPAIR_REQUIRED")
        self.assertTrue(
            any(f["code"] == "BRAND_LABEL_OVERSIZED_PERSISTENT" and f["severity"] == "MAJOR" for f in res["findings"])
        )

    def test_07_multiple_large_panels_concurrent_blocker(self):
        m = _clean_manifest()
        m["overlays"].append(
            {
                "id": "panel_a",
                "kind": "info_panel",
                "start_sec": 3.0,
                "end_sec": 6.0,
                "bbox": [80, 260, 860, 720],
                "text": "Info A",
                "is_large_panel": True,
            }
        )
        m["overlays"].append(
            {
                "id": "panel_b",
                "kind": "swatch_panel",
                "start_sec": 4.0,
                "end_sec": 7.0,
                "bbox": [80, 740, 860, 1180],
                "text": "Swatch B",
                "is_large_panel": True,
            }
        )
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        self.assertTrue(
            any(f["code"] == "TOO_MANY_LARGE_PANELS" and f["severity"] == "BLOCKER" for f in res["findings"])
        )

    def test_08_brand_chant_dialogue_without_reason_major(self):
        m = _clean_manifest()
        m["dialogues"] = [{"timestamp_sec": 5.0, "text": "Saranghana, saranghanaku!"}]
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        self.assertEqual(res["qc_status"], "REPAIR_REQUIRED")
        self.assertTrue(
            any(f["code"] == "BRAND_SIGNATURE_DIALOGUE_CHANT" and f["severity"] == "MAJOR" for f in res["findings"])
        )

    def test_09_missing_price_bpom_source_not_ready(self):
        m = _clean_manifest()
        m["product"]["price"]["source"] = ""
        m["product"]["bpom"]["source"] = ""
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        self.assertNotEqual(res["qc_status"], "READY_TO_POST")
        self.assertEqual(res["qc_status"], "BLOCKED_UNVERIFIED_CLAIM")

    def test_10_clean_manifest_with_ocr_checked_ready_to_post(self):
        m = _clean_manifest()
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        self.assertEqual(res["qc_status"], "READY_TO_POST")
        self.assertTrue(res["is_ready_to_post"])
        self.assertEqual(res["ready_label"], "READY_TO_POST")
        self.assertTrue(res["visual_text_verified"])

    def test_11_ocr_unavailable_not_ready_without_manual_confirm(self):
        m = _clean_manifest()
        with mock.patch("studio.ugc_qc.shutil.which", return_value=None):
            res = evaluate_ugc_qc(manifest_data=m)
            res_confirmed = evaluate_ugc_qc(manifest_data=m, confirm_manual_visual=True)
        self.assertEqual(res["ocr_status"], "UNAVAILABLE")
        self.assertFalse(res["visual_text_verified"])
        self.assertNotEqual(res["qc_status"], "READY_TO_POST")
        self.assertEqual(res["qc_status"], "REPAIR_REQUIRED")
        self.assertTrue(any("OCR_UNAVAILABLE" in lim for lim in res["limitations"]))

        self.assertEqual(res_confirmed["qc_status"], "READY_TO_POST")
        self.assertFalse(res_confirmed["visual_text_verified"])
        self.assertTrue(any("OCR_UNAVAILABLE" in lim for lim in res_confirmed["limitations"]))

    def test_12_sarang_hana_regression_fixture(self):
        with mock.patch("studio.ugc_qc.shutil.which", return_value=None):
            res = evaluate_ugc_qc(manifest_data=_sarang_hana_fixture())
        self.assertNotEqual(res["qc_status"], "READY_TO_POST")
        self.assertEqual(res["ready_label"], "NOT_READY")
        codes = {f["code"] for f in res["findings"]}
        self.assertIn("PLACEHOLDER_BRACKET", codes)
        self.assertIn("SUBTITLE_OVERLAY_OVERLAP", codes)
        self.assertIn("BPOM_UNVERIFIED_IN_FINAL", codes)
        self.assertIn("SAFE_ZONE_BOTTOM_VIOLATION", codes)
        self.assertIn("BRAND_LABEL_OVERSIZED_PERSISTENT", codes)
        self.assertIn("TEXT_COMPETITION_CLUTTER", codes)
        self.assertIn("BEFORE_AFTER_WEAK", codes)
        self.assertIn("CONTINUITY_ISSUE", codes)
        self.assertIn("BRAND_SIGNATURE_DIALOGUE_CHANT", codes)
        self.assertIn("RAW_TAG_LIST_LEAK", codes)
        self.assertIn("DUPLICATE_TEXT_SIMULTANEOUS", codes)
        self.assertIn("EMPTY_BOX_PADDING", codes)
        self.assertIn("OVERLAY_STYLE_MISMATCH", codes)
        self.assertIn("OVERSIZED_DISCLOSURE", codes)
        self.assertIn("SAFE_ZONE_TOP_VIOLATION", codes)

    def test_13_ass_override_tags_no_false_positive_and_srt_parsing(self):
        with tempfile.TemporaryDirectory() as td:
            ass_file = Path(td) / "clean.ass"
            ass_file.write_text(
                "[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:03.50,Default,,0,0,0,,{\\an2}{\\pos(540,1400)}Warna natural\\Ncek swatch resmi\n",
                encoding="utf-8",
            )
            events = parse_ass_file(ass_file)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["line_count"], 2)
            self.assertEqual(scan_placeholders(events[0]["text"], location=events[0]["location"]), [])

            srt_file = Path(td) / "clean.srt"
            srt_file.write_text(
                "1\n00:00:00,500 --> 00:00:02,000\n<i>Halo</i> semua\n<b>Rose 02</b>\n",
                encoding="utf-8",
            )
            cues = parse_srt_file(srt_file)
            self.assertEqual(len(cues), 1)
            self.assertEqual(cues[0]["line_count"], 2)
            self.assertNotIn("<i>", cues[0]["text"])
            self.assertEqual(scan_placeholders(cues[0]["text"], location=cues[0]["location"]), [])

    def test_14_symlink_manifest_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            real_path = Path(td) / "real.json"
            link_path = Path(td) / "link.json"
            real_path.write_text(json.dumps(_clean_manifest()), encoding="utf-8")
            os.symlink(real_path, link_path)
            with self.assertRaises(ValueError):
                evaluate_ugc_qc(manifest_path=link_path)

    def test_15_cli_studio_qc_exit_codes_and_deliver_gate(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            data_dir = td_path / "data"
            tmp_dir = data_dir / "tmp"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            env = dict(os.environ)
            env["MUSE7_DATA_DIR"] = str(data_dir)
            env["TMPDIR"] = str(tmp_dir)
            env.pop("MUSE7_HOME", None)

            fail_path = td_path / "fail_manifest.json"
            fail_path.write_text(json.dumps(_sarang_hana_fixture()), encoding="utf-8")
            proc_fail = subprocess.run(
                [sys.executable, str(REPO_ROOT / "cli" / "muse7_ctl.py"), "studio", "qc", "--manifest", str(fail_path), "--json"],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_fail.returncode, 12, proc_fail.stdout + proc_fail.stderr)
            payload_fail = json.loads(proc_fail.stdout)
            self.assertFalse(payload_fail["ok"])
            self.assertNotEqual(payload_fail["details"]["qc_status"], "READY_TO_POST")

            ok_path = td_path / "clean_manifest.json"
            ok_path.write_text(json.dumps(_clean_manifest()), encoding="utf-8")
            proc_ok = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "cli" / "muse7_ctl.py"),
                    "studio",
                    "qc",
                    "--manifest",
                    str(ok_path),
                    "--confirm-manual-visual",
                    "--json",
                ],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stdout + proc_ok.stderr)
            payload_ok = json.loads(proc_ok.stdout)
            self.assertTrue(payload_ok["ok"])
            self.assertEqual(payload_ok["details"]["qc_status"], "READY_TO_POST")

            from studio.delivery import deliver_episode

            with self.assertRaisesRegex(RuntimeError, "UGC_QC_BLOCKED"):
                deliver_episode(
                    "dummy-ep",
                    dest_dir=td_path / "out",
                    studio_dir=td_path / "studio",
                    db_path=data_dir / "muse7.db",
                    qc_manifest_path=fail_path,
                )

    def test_16_ass_preserves_raw_placeholder_braces(self):
        with tempfile.TemporaryDirectory() as td:
            ass_file = Path(td) / "mixed.ass"
            ass_file.write_text(
                "[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:03.50,Default,,0,0,0,,{\\an2}Promo {HARGA}\n",
                encoding="utf-8",
            )
            events = parse_ass_file(ass_file)
            self.assertEqual(len(events), 1)
            self.assertNotIn("\\an2", events[0]["text"])
            self.assertIn("{HARGA}", events[0]["text"])
            hits = scan_placeholders(events[0]["text"], location=events[0]["location"])
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["severity"], "BLOCKER")
            self.assertEqual(hits[0]["code"], "PLACEHOLDER_BRACE")
            self.assertEqual(hits[0]["matched_text"], "{HARGA}")

    def test_17_normalized_bbox_and_invalid_resolution(self):
        m = _clean_manifest()
        m["resolution"] = {"width": "bad", "height": 0}
        m["overlays"][0]["bbox"] = [0.1, 0.85, 0.9, 0.96]
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        codes = {f["code"] for f in res["findings"]}
        self.assertIn("SAFE_ZONE_BOTTOM_VIOLATION", codes)
        self.assertNotIn("SAFE_ZONE_TOP_VIOLATION", codes)

    def test_18_scan_frames_ocr_fail_closed_empty_and_error(self):
        with tempfile.TemporaryDirectory() as td:
            empty_dir = Path(td) / "empty"
            empty_dir.mkdir()
            with mock.patch("studio.ugc_qc.shutil.which", return_value="/usr/bin/tesseract"):
                res_empty = scan_frames_ocr(empty_dir)
            self.assertEqual(res_empty["ocr_status"], "SKIPPED")
            self.assertFalse(res_empty["visual_text_verified"])

            frames_dir = Path(td) / "frames"
            frames_dir.mkdir()
            (frames_dir / "f1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            fake_proc = subprocess.CompletedProcess(args=["tesseract"], returncode=1, stdout="", stderr="ocr error")
            with mock.patch("studio.ugc_qc.shutil.which", return_value="/usr/bin/tesseract"), mock.patch(
                "studio.ugc_qc.subprocess.run", return_value=fake_proc
            ):
                res_err = scan_frames_ocr(frames_dir)
            self.assertEqual(res_err["ocr_status"], "FAILED")
            self.assertFalse(res_err["visual_text_verified"])

    def test_19_non_dict_product_fields_blocked_unverified(self):
        m = _clean_manifest()
        m["product"] = {
            "name": "Lip Tint Demo",
            "shade": "Rose 02",
            "store": "Official Store",
            "price": "Rp 49.000",
            "stock": "ready",
            "commission": "10%",
            "link": "https://example.com/item",
            "bpom": "NA18240100001",
        }
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        self.assertEqual(res["qc_status"], "BLOCKED_UNVERIFIED_CLAIM")
        unver_fields = {f["location"] for f in res["findings"] if f["code"] == "PRODUCT_FIELD_UNVERIFIED"}
        self.assertIn("product.price", unver_fields)
        self.assertIn("product.bpom", unver_fields)
        self.assertIn("product.link", unver_fields)

    def test_20_sarang_hana_clean_repaired_timeline(self):
        m = _clean_manifest()
        m["style_preset"] = "warm-documentary"
        m["face_bbox"] = [280, 260, 760, 780]
        m["product"]["name"] = {
            "value": "Sarang Hana Lip Cream",
            "verification_status": "verified",
            "source": "official_catalog",
        }
        m["overlays"] = [
            {
                "id": "disc_pill",
                "kind": "text_overlay",
                "start_sec": 0.0,
                "end_sec": 3.0,
                "bbox": [80, 196, 360, 248],
                "text": "Ilustrasi AI",
                "is_disclosure": True,
                "font_size": 30,
                "border_px": 0,
                "bg_alpha": 0.30,
            },
            {
                "id": "product_card_repaired",
                "kind": "product_card",
                "start_sec": 4.0,
                "end_sec": 9.0,
                "bbox": [80, 860, 760, 1020],
                "text": "Sarang Hana Lip Cream\nShade Berry 04",
                "info_lines": ["Sarang Hana Lip Cream", "Shade Berry 04"],
                "font_size": 36,
                "border_px": 0,
                "bg_alpha": 0.34,
            },
            {
                "id": "swatch_clean",
                "kind": "swatch_panel",
                "start_sec": 11.0,
                "end_sec": 18.0,
                "bbox": [80, 840, 780, 1180],
                "text": "Rose 02, Berry 04, Nude 01",
                "border_px": 0,
                "bg_alpha": 0.32,
            },
            {
                "id": "end_card_clean",
                "kind": "end_card",
                "start_sec": 25.0,
                "end_sec": 29.0,
                "bbox": [100, 920, 760, 1020],
                "text": "Cek keranjang resmi",
                "font_size": 40,
                "border_px": 0,
                "bg_alpha": 0.34,
            },
        ]
        m["subtitles"] = [
            {
                "id": "sub_hook",
                "start_sec": 0.0,
                "end_sec": 3.0,
                "bbox": [100, 1260, 860, 1380],
                "text": "Telat ke pesta? Tinggal satu pulas.",
                "line_count": 1,
            },
            {
                "id": "sub_demo",
                "start_sec": 20.0,
                "end_sec": 21.0,
                "bbox": [100, 1260, 860, 1380],
                "text": "Hasil dapat berbeda di tiap warna bibir.",
                "line_count": 1,
            },
        ]
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        codes = {f["code"] for f in res["findings"]}
        for forbidden in (
            "RAW_TAG_LIST_LEAK",
            "DUPLICATE_TEXT_SIMULTANEOUS",
            "EMPTY_BOX_PADDING",
            "OVERLAY_STYLE_MISMATCH",
            "OVERSIZED_DISCLOSURE",
            "SUBTITLE_OVERLAY_OVERLAP",
            "SAFE_ZONE_BOTTOM_VIOLATION",
            "SAFE_ZONE_TOP_VIOLATION",
        ):
            self.assertNotIn(forbidden, codes, f"Unexpected {forbidden} in {res['findings']}")
        self.assertEqual(res["qc_status"], "READY_TO_POST")
        self.assertEqual(res["overlay_profile"], "frameless")
        self.assertTrue(res["face_bbox_provided"])
        self.assertTrue(res["face_clearance_verified"])

    def test_21_disclosure_duplicate_downgraded_to_minor(self):
        m = _clean_manifest()
        m["overlays"] = [
            {
                "id": "prod_card",
                "kind": "product_card",
                "start_sec": 2.0,
                "end_sec": 6.0,
                "bbox": [100, 320, 720, 480],
                "text": "Lip Tint Demo\nRose 02",
                "info_lines": ["Lip Tint Demo", "Rose 02"],
            }
        ]
        m["subtitles"] = [
            {
                "id": "sub_disc",
                "start_sec": 2.0,
                "end_sec": 6.0,
                "bbox": [120, 1200, 860, 1360],
                "text": "Simulasi AI untuk Lip Tint Demo",
                "line_count": 1,
            }
        ]
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        codes = {f["code"] for f in res["findings"]}
        self.assertNotIn("DUPLICATE_TEXT_SIMULTANEOUS", codes)
        self.assertTrue(
            any(
                f["code"] == "DUPLICATE_WITH_DISCLOSURE_KEEP_SUBTITLE" and f["severity"] == "MINOR"
                for f in res["findings"]
            )
        )

    def test_22_raw_tag_list_false_positive_guards(self):
        m = _clean_manifest()
        m["brand_signatures"] = ["saranghana, saranghanaku"]
        m["overlays"] = [
            {
                "id": "ov_shades",
                "kind": "text_overlay",
                "start_sec": 1.0,
                "end_sec": 3.0,
                "bbox": [80, 300, 760, 420],
                "text": "Rose 02, Berry 04, Nude 01",
            },
            {
                "id": "ov_names",
                "kind": "text_overlay",
                "start_sec": 4.0,
                "end_sec": 6.0,
                "bbox": [80, 300, 760, 420],
                "text": "Hana, Nadia, dan Mina",
            },
            {
                "id": "ov_claims",
                "kind": "text_overlay",
                "start_sec": 7.0,
                "end_sec": 9.0,
                "bbox": [80, 300, 760, 420],
                "text": "BPOM, Halal, Ringan",
            },
        ]
        m["subtitles"] = []
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        self.assertFalse(any(f["code"] == "RAW_TAG_LIST_LEAK" for f in res["findings"]), res["findings"])

    def test_23_face_bbox_absent_and_ocr_failed_limitations(self):
        m = _clean_manifest()
        m.pop("face_bbox", None)
        ocr_failed = {
            "ocr_status": "FAILED",
            "visual_text_verified": False,
            "frames_checked": 2,
            "reason": "tesseract crashed",
            "findings": [],
            "extracted_texts": [],
        }
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=ocr_failed):
            res = evaluate_ugc_qc(manifest_data=m)
        self.assertFalse(res["face_bbox_provided"])
        self.assertFalse(res["face_clearance_verified"])
        self.assertTrue(
            any("face_bbox tidak tersedia" in lim for lim in res["limitations"]),
            res["limitations"],
        )
        self.assertTrue(
            any("OCR gagal dieksekusi" in lim for lim in res["limitations"]),
            res["limitations"],
        )

    def test_24_facebook_safe_zone_and_top_tight_advisory(self):
        m = _clean_manifest()
        m["platform"] = "facebook"
        m["overlays"] = [
            {
                "id": "card_top_tight",
                "kind": "product_card",
                "start_sec": 2.0,
                "end_sec": 5.0,
                "bbox": [0.1, 0.105, 0.7, 0.22],
                "text": "Lip Tint Demo\nShade: Rose 02",
            }
        ]
        m["subtitles"] = [
            {
                "id": "sub_fb_bottom",
                "start_sec": 2.0,
                "end_sec": 5.0,
                "bbox": [0.1, 0.70, 0.7, 0.79],
                "text": "Cek warna resmi",
                "line_count": 1,
            }
        ]
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res = evaluate_ugc_qc(manifest_data=m)
        codes = {f["code"] for f in res["findings"]}
        self.assertIn("SAFE_ZONE_BOTTOM_VIOLATION", codes)
        self.assertIn("SAFE_ZONE_TOP_TIGHT", codes)
        self.assertNotIn("SAFE_ZONE_TOP_VIOLATION", codes)

    def test_25_missing_bbox_subtitle_face_occlusion_and_headline_top_zones(self):
        # (a) Overlay with missing bbox alongside face_bbox & product_bbox never crashes
        m_no_bbox = _clean_manifest()
        m_no_bbox["face_bbox"] = [280, 260, 760, 780]
        m_no_bbox["product_bbox"] = [300, 820, 700, 1180]
        m_no_bbox["overlays"] = [
            {
                "id": "ov_no_bbox",
                "kind": "text_overlay",
                "start_sec": 1.0,
                "end_sec": 3.0,
                "text": "Halo semua",
            }
        ]
        m_no_bbox["subtitles"] = []
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res_a = evaluate_ugc_qc(manifest_data=m_no_bbox)
        self.assertEqual(res_a["qc_status"], "READY_TO_POST")
        self.assertFalse(any(f["code"] in ("OCCLUDES_FACE", "OCCLUDES_PRODUCT") for f in res_a["findings"]))

        # (b) Subtitle with bbox overlapping face_bbox triggers OCCLUDES_FACE
        m_sub_face = _clean_manifest()
        m_sub_face["face_bbox"] = [280, 1100, 760, 1400]
        m_sub_face["overlays"] = []
        m_sub_face["subtitles"] = [
            {
                "id": "sub_face_hit",
                "start_sec": 1.0,
                "end_sec": 3.0,
                "bbox": [200, 1200, 800, 1340],
                "text": "Menutupi wajah",
                "line_count": 1,
            }
        ]
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res_b = evaluate_ugc_qc(manifest_data=m_sub_face)
        self.assertTrue(
            any(f["code"] == "OCCLUDES_FACE" and f["location"] == "sub_face_hit" for f in res_b["findings"]),
            res_b["findings"],
        )

        # (c) kind == "headline" reaches SAFE_ZONE_TOP_TIGHT (y1=0.105) & SAFE_ZONE_TOP_VIOLATION (y1=0.05)
        m_head = _clean_manifest()
        m_head["overlays"] = [
            {
                "id": "head_tight",
                "kind": "headline",
                "start_sec": 1.0,
                "end_sec": 3.0,
                "bbox": [0.1, 0.105, 0.7, 0.18],
                "text": "Judul Rapat",
            },
            {
                "id": "head_top_bad",
                "kind": "headline",
                "start_sec": 4.0,
                "end_sec": 6.0,
                "bbox": [0.1, 0.05, 0.7, 0.12],
                "text": "Judul Terlalu Atas",
            },
        ]
        m_head["subtitles"] = []
        with mock.patch("studio.ugc_qc.scan_frames_ocr", return_value=_mock_ocr_checked()):
            res_c = evaluate_ugc_qc(manifest_data=m_head)
        self.assertTrue(
            any(f["code"] == "SAFE_ZONE_TOP_TIGHT" and f["location"] == "head_tight" for f in res_c["findings"]),
            res_c["findings"],
        )
        self.assertTrue(
            any(f["code"] == "SAFE_ZONE_TOP_VIOLATION" and f["location"] == "head_top_bad" for f in res_c["findings"]),
            res_c["findings"],
        )


if __name__ == "__main__":
    unittest.main()
