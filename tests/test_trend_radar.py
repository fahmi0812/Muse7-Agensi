"""TrendRadar formulas.json sync, URL fallback, brief selection, and doctor probe."""
import json
import os
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.db import SCHEMA_VERSION, connect_db, ensure_schema
from studio.brief_compiler import compile_from_prompt
from studio.contracts import AssetMode
from studio.hooks import load_hooks
from studio.analytics import record_publish_metrics
from studio.trend import (
    DEFAULT_TREND_URL,
    LOCAL_TREND_URL,
    OPENING_CAMERA_SHAKE,
    OPENING_CAMERA_ZOOM,
    STAGE_C_FORMULA_KEYS,
    TrendFetchError,
    TrendValidationError,
    fetch_formulas_json,
    formula_brief_overrides,
    hook_id_for_formula,
    list_formulas,
    map_audio_plan,
    opening_camera_for_formula,
    parse_formulas_bytes,
    select_formula,
    stage_c_audio_vfx,
    sync_trend_radar,
    trend_source_urls,
    validate_formulas_payload,
)
from tools.doctor import run_doctor
from tools.trend_host import (
    ENV_KEY_NAMES,
    finish_monthly_bedah,
    probe_bedah_deps,
    probe_trendradar,
)

FIXTURE = REPO_ROOT / "tests" / "fixtures" / "formulas.json"


class TestTrendRadarContract(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.raw = FIXTURE.read_bytes()
        self.payload = json.loads(self.raw.decode("utf-8"))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_fixture_validates_and_maps_hooks(self) -> None:
        clean = validate_formulas_payload(self.payload)
        self.assertEqual(clean["schema_version"], 1)
        self.assertEqual(len(clean["formulas"]), 12)
        self.assertEqual(hook_id_for_formula("F01"), "H22")
        self.assertEqual(hook_id_for_formula("F12"), "H33")
        plan = map_audio_plan(clean["formulas"][0])
        self.assertEqual(plan["engine_mode"], "full_muse")
        self.assertEqual(plan["audio_mode"], "lavfi_ambient")
        voice = map_audio_plan({"audio": "voiceover", "narration": True})
        self.assertEqual(voice["engine_mode"], "mix")
        self.assertEqual(voice["audio_mode"], "tts")
        finding_ids = [item["id"] for item in clean["findings"]]
        self.assertEqual(finding_ids, ["K01", "K02", "K03", "K04", "K05"])
        f01 = clean["formulas"][0]
        self.assertEqual(f01["id"], "F01")
        self.assertAlmostEqual(f01["sfx_per_sec"], 0.165)
        self.assertAlmostEqual(f01["beat_sync_pct"], 32.26)
        self.assertTrue(any("zoom/push-in" in p for p in f01["vfx_patterns"]))
        self.assertIn("bell", f01["sound_design"])

    def test_stage_c_fields_optional_on_older_formulas(self) -> None:
        legacy = json.loads(self.raw.decode("utf-8"))
        for formula in legacy["formulas"]:
            for key in STAGE_C_FORMULA_KEYS:
                formula.pop(key, None)
        clean = validate_formulas_payload(legacy)
        self.assertEqual(len(clean["formulas"]), 12)
        for formula in clean["formulas"]:
            for key in STAGE_C_FORMULA_KEYS:
                self.assertNotIn(key, formula)
        stage = stage_c_audio_vfx(clean["formulas"][0])
        self.assertIsNone(stage["sfx_per_sec"])
        self.assertIsNone(stage["beat_sync_pct"])
        self.assertEqual(stage["vfx_patterns"], [])
        self.assertEqual(stage["sound_design"], "")
        self.assertEqual(stage["opening_camera"], OPENING_CAMERA_ZOOM)

    def test_stage_c_invalid_ranges_rejected(self) -> None:
        bad_sfx = json.loads(self.raw.decode("utf-8"))
        bad_sfx["formulas"][0]["sfx_per_sec"] = -0.1
        with self.assertRaises(TrendValidationError):
            validate_formulas_payload(bad_sfx)
        bad_beat = json.loads(self.raw.decode("utf-8"))
        bad_beat["formulas"][0]["beat_sync_pct"] = 101
        with self.assertRaises(TrendValidationError):
            validate_formulas_payload(bad_beat)

    def test_stage_c_opening_camera_and_brief_overrides(self) -> None:
        clean = validate_formulas_payload(self.payload)
        by_id = {item["id"]: item for item in clean["formulas"]}
        self.assertEqual(opening_camera_for_formula(by_id["F01"]), OPENING_CAMERA_ZOOM)
        self.assertEqual(opening_camera_for_formula(by_id["F03"]), OPENING_CAMERA_ZOOM)
        self.assertEqual(opening_camera_for_formula(by_id["F10"]), OPENING_CAMERA_SHAKE)
        self.assertEqual(opening_camera_for_formula(by_id["F12"]), OPENING_CAMERA_SHAKE)
        overrides = formula_brief_overrides(by_id["F01"])
        self.assertAlmostEqual(overrides["sfx_per_sec"], 0.165)
        self.assertAlmostEqual(overrides["beat_sync_pct"], 32.26)
        self.assertEqual(overrides["opening_camera"], OPENING_CAMERA_ZOOM)
        self.assertIn("zoom/push-in", overrides["opening_directive"])
        contest = formula_brief_overrides(by_id["F10"])
        self.assertEqual(contest["opening_camera"], OPENING_CAMERA_SHAKE)
        self.assertIn("shake", contest["opening_directive"])

    def test_schema_version_true_is_rejected(self) -> None:
        bad = dict(self.payload)
        bad["schema_version"] = True
        with self.assertRaises(TrendValidationError):
            validate_formulas_payload(bad)
        with self.assertRaises(TrendValidationError):
            parse_formulas_bytes(b'{"schema_version": true, "generated_at": "2026-01-01T00:00:00Z"}')

    def test_url_safety_allows_loopback_http_only(self) -> None:
        with self.assertRaises(TrendFetchError):
            fetch_formulas_json("http://example.com/data/formulas.json")
        with self.assertRaises(TrendFetchError):
            fetch_formulas_json("http://127.0.0.1:9/data/formulas.json")
        with self.assertRaises(TrendFetchError):
            fetch_formulas_json("https://user:pass@trend.example/data/formulas.json")
        got = fetch_formulas_json(LOCAL_TREND_URL, fetcher=lambda url: self.raw)
        self.assertEqual(got, self.raw)

    def test_source_url_chain_prefers_local(self) -> None:
        chain = trend_source_urls()
        self.assertEqual(chain[0], LOCAL_TREND_URL)
        self.assertIn(DEFAULT_TREND_URL, chain)
        self.assertEqual(trend_source_urls("https://example.invalid/formulas.json"), [
            "https://example.invalid/formulas.json"
        ])

    def test_sync_prefers_local_then_hosted_then_cache(self) -> None:
        seen: list = []

        def local_ok(url: str) -> bytes:
            seen.append(url)
            if "127.0.0.1" in url:
                return self.raw
            raise AssertionError("hosted must not be fetched when local answers")

        first = sync_trend_radar(data_dir=self.data_dir, fetcher=local_ok)
        self.assertEqual(first["status"], "SYNCED")
        self.assertEqual(first["source_url"], LOCAL_TREND_URL)
        self.assertEqual(first["formula_count"], 12)
        self.assertEqual(seen[0], LOCAL_TREND_URL)

        seen.clear()

        def local_down_hosted_ok(url: str) -> bytes:
            seen.append(url)
            if "127.0.0.1" in url:
                raise OSError("connection refused")
            return self.raw

        second = sync_trend_radar(data_dir=self.data_dir, fetcher=local_down_hosted_ok)
        self.assertEqual(second["status"], "SYNCED")
        self.assertEqual(second["source_url"], DEFAULT_TREND_URL)
        self.assertEqual(seen[:2], [LOCAL_TREND_URL, DEFAULT_TREND_URL])

        seen.clear()

        def all_down(url: str) -> bytes:
            seen.append(url)
            raise OSError("offline")

        offline = sync_trend_radar(data_dir=self.data_dir, fetcher=all_down)
        self.assertEqual(offline["status"], "OFFLINE_FALLBACK")
        self.assertTrue(offline["offline"])
        self.assertEqual(offline["formula_count"], 12)
        self.assertGreaterEqual(len(seen), 1)

    def test_sync_from_input_and_select_by_market(self) -> None:
        result = sync_trend_radar(data_dir=self.data_dir, input_path=FIXTURE)
        self.assertEqual(result["status"], "SYNCED")
        items = list_formulas(market="KR", data_dir=self.data_dir)
        self.assertTrue(items)
        self.assertTrue(
            all("KR" in (item.get("markets") or []) or "GLOBAL" in (item.get("markets") or []) for item in items)
        )
        picked = select_formula(market="KR", aspect="9:16", data_dir=self.data_dir)
        self.assertIsNotNone(picked)
        self.assertIn("KR", picked["markets"])
        forced = select_formula(formula_id="F03", data_dir=self.data_dir)
        self.assertEqual(forced["id"], "F03")
        self.assertEqual(forced["hook_id"], "H24")
        self.assertAlmostEqual(forced["sfx_per_sec"], 0.0)
        self.assertIn("stage_c", forced)
        self.assertEqual(forced["stage_c"]["opening_camera"], OPENING_CAMERA_ZOOM)
        self.assertTrue(any("zoom/push-in" in p for p in forced["vfx_patterns"]))

    def test_select_ranks_formulas_with_follows_or_leads_higher(self) -> None:
        sync_trend_radar(data_dir=self.data_dir, input_path=FIXTURE)
        record_publish_metrics(
            "H29",
            "9:16",
            views=100,
            follows=12,
            leads=3,
            formula_id="F08",
            data_dir=self.data_dir,
        )
        picked = select_formula(market="JP", aspect="9:16", data_dir=self.data_dir)
        self.assertIsNotNone(picked)
        self.assertEqual(picked["id"], "F08")

    def test_brief_uses_formula_id_and_research_hooks(self) -> None:
        sync_trend_radar(data_dir=self.data_dir, input_path=FIXTURE)
        studio_dir = self.data_dir / "studio"
        ep = compile_from_prompt(
            "Cara rakit bento mini yang rapat di meja kayu",
            episode_id="trd-f01-brief",
            style_preset="line-diagram",
            asset_mode=AssetMode.PROGRAMMATIC,
            target_duration_sec=20,
            studio_dir=studio_dir,
            data_dir=self.data_dir,
            formula_id="F01",
            market="JP",
        )
        self.assertEqual(ep["formula_id"], "F01")
        self.assertEqual(ep["hook_id"], "H22")
        self.assertEqual(ep["audio_mode"], "lavfi_ambient")
        self.assertTrue(ep["qa_summary"]["passed"])
        s01 = ep["scenes"][0]
        self.assertEqual(s01["camera"]["motion"], OPENING_CAMERA_ZOOM)
        self.assertIn("zoom/push-in", s01["visual_prompt"])
        contest_ep = compile_from_prompt(
            "Kucing transformasi opening anime 90an di galaksi",
            episode_id="trd-f10-brief",
            style_preset="line-diagram",
            asset_mode=AssetMode.PROGRAMMATIC,
            target_duration_sec=20,
            studio_dir=studio_dir,
            data_dir=self.data_dir,
            formula_id="F10",
            market="JP",
        )
        self.assertEqual(contest_ep["formula_id"], "F10")
        self.assertEqual(contest_ep["scenes"][0]["camera"]["motion"], OPENING_CAMERA_SHAKE)
        self.assertIn("shake", contest_ep["scenes"][0]["visual_prompt"])
        hooks = load_hooks()
        self.assertEqual(len(hooks), 33)

    def test_ensure_schema_adds_trend_tables_on_existing_v3(self) -> None:
        db_path = self.data_dir / "muse7.db"
        ensure_schema(db_path, REPO_ROOT / "memory" / "schema.sql", schema_version=SCHEMA_VERSION)
        with closing(connect_db(db_path)) as conn:
            conn.execute("DROP TABLE IF EXISTS trend_formulas;")
            conn.execute("DROP TABLE IF EXISTS trend_snapshots;")
            conn.commit()
        from core.db import _SCHEMA_INIT_CACHE

        _SCHEMA_INIT_CACHE.clear()
        ensure_schema(db_path, REPO_ROOT / "memory" / "schema.sql", schema_version=SCHEMA_VERSION)
        with closing(connect_db(db_path)) as conn:
            tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';")}
            self.assertIn("trend_snapshots", tables)
            self.assertIn("trend_formulas", tables)
            pm_cols = {r["name"] for r in conn.execute("PRAGMA table_info(publish_metrics);")}
            self.assertIn("formula_id", pm_cols)


class TestTrendRadarDoctor(unittest.TestCase):
    def test_probe_reports_bools_and_never_leaks_secrets(self) -> None:
        secret = "trd_secret_do_not_leak_9f3a7c"
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "TrendRadar"
            home.mkdir()
            (home / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
            (home / ".env").write_text(
                f"YOUTUBE_API_KEY={secret}\nAPIFY_TOKEN=\nKEENABLE_API_KEY=abc\n"
                "TREND_RADAR_ADMIN_TOKEN=deadbeef\nAPIFY_ENABLED=\n",
                encoding="utf-8",
            )
            os.chmod(home / ".env", 0o600)
            probe = probe_trendradar(
                radar_home=home,
                fetcher=lambda url: (_ for _ in ()).throw(OSError("down")),
            )
            self.assertTrue(probe["installed"])
            self.assertFalse(probe["serving"])
            self.assertEqual(probe["keys"]["YOUTUBE_API_KEY"], True)
            self.assertEqual(probe["keys"]["APIFY_TOKEN"], False)
            self.assertEqual(probe["keys"]["KEENABLE_API_KEY"], True)
            self.assertEqual(probe["keys"]["TREND_RADAR_ADMIN_TOKEN"], True)
            self.assertEqual(probe["keys"]["APIFY_ENABLED"], False)
            dumped = json.dumps(probe)
            self.assertNotIn(secret, dumped)
            self.assertNotIn("deadbeef", dumped)
            self.assertNotIn("abc", dumped)
            for name in ENV_KEY_NAMES:
                self.assertIsInstance(probe["keys"][name], bool)
            self.assertIn("bedah", probe)
            self.assertIsInstance(probe["bedah"]["ready"], bool)
            for key, value in probe["bedah"]["deps"].items():
                self.assertIsInstance(value, bool, key)

    def test_doctor_json_includes_trendradar_without_secrets(self) -> None:
        secret = "doctor_must_not_print_this_token"
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "TrendRadar"
            home.mkdir()
            (home / "requirements.txt").write_text("x\n", encoding="utf-8")
            (home / ".env").write_text(f"YOUTUBE_API_KEY={secret}\n", encoding="utf-8")
            os.chmod(home / ".env", 0o600)
            with mock.patch.dict(
                os.environ,
                {
                    "MUSE7_DATA_DIR": tmp,
                    "MUSE7_WORKSPACE_SKILLS_DIR": str(Path(tmp) / "workspace_skills"),
                    "TREND_RADAR_HOME": str(home),
                },
            ):
                from core.config import Muse7Config
                from core.resource_governor import GovDecision, ResourceGovernor

                fake = GovDecision(
                    action="SERIAL_ONLY",
                    concurrency=1,
                    reason="mock healthy",
                    mem_available_mib=1024.0,
                    psi_some_avg10=0.0,
                    swap_usage_pct=0.0,
                    self_rss_mib=12.0,
                )
                with mock.patch.object(ResourceGovernor, "evaluate", return_value=fake):
                    report = run_doctor(cfg=Muse7Config(), fix=False)
            tr = report["checks"]["trendradar"]
            self.assertIn(tr["status"], ("OK", "WARN", "SKIP"))
            self.assertTrue(tr["installed"])
            self.assertIsInstance(tr["serving"], bool)
            self.assertEqual(tr["keys"]["YOUTUBE_API_KEY"], True)
            blob = json.dumps(report)
            self.assertNotIn(secret, blob)
            self.assertNotEqual(report["overall_status"], "UNHEALTHY")
            bedah = tr["bedah"]
            self.assertIsInstance(bedah["ready"], bool)
            self.assertIsInstance(bedah["deps"]["ffmpeg"], bool)
            self.assertIsInstance(bedah["deps"]["tesseract"], bool)
            self.assertIsInstance(bedah["deps"]["requirements_bedah"], bool)
            self.assertTrue(bedah["last_bedah_date"] is None or isinstance(bedah["last_bedah_date"], str))

    def test_missing_install_is_skip_not_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "no-radar"
            probe = probe_trendradar(radar_home=missing)
            self.assertFalse(probe["installed"])
            self.assertEqual(probe["status"], "SKIP")
            self.assertFalse(any(probe["keys"].values()))

    def test_bedah_deps_and_monthly_flag_without_leaking_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "TrendRadar"
            home.mkdir()
            (home / "requirements-bedah.txt").write_text("pillow\n", encoding="utf-8")
            data_dir = Path(tmp) / "muse7"
            lib_root = Path(tmp) / "trend-library"
            old = lib_root / "2026-01"
            latest = lib_root / "2026-12"
            (old / "clips").mkdir(parents=True)
            (latest / "bedah" / "sheets").mkdir(parents=True)
            (old / "clips" / "old.mp4").write_bytes(b"old")
            (old / "keep.csv").write_text("id\n", encoding="utf-8")
            (latest / "clips").mkdir(parents=True)
            (latest / "clips" / "new.mp4").write_bytes(b"new")
            (latest / "bedah" / "report.json").write_text("{}", encoding="utf-8")
            deps = probe_bedah_deps(
                radar_home=home,
                which=lambda name: "/bin/true" if name in ("ffmpeg", "tesseract") else None,
                tesseract_langs=lambda _bin: {"jpn", "kor", "ind"},
            )
            self.assertTrue(deps["ready"])
            self.assertTrue(deps["ffmpeg"])
            self.assertTrue(deps["requirements_bedah"])
            result = finish_monthly_bedah(
                library_dir=latest,
                data_dir=data_dir,
                library_root=lib_root,
                prune=True,
                status="READY",
            )
            self.assertEqual(result["pruned_mp4s"], 1)
            self.assertFalse((old / "clips" / "old.mp4").exists())
            self.assertTrue((old / "keep.csv").exists())
            self.assertTrue((latest / "clips" / "new.mp4").exists())
            flag = json.loads((data_dir / "trend_bedah_ready.json").read_text(encoding="utf-8"))
            self.assertTrue(flag["needs_muse"])
            self.assertEqual(flag["status"], "READY")
            probe = probe_trendradar(
                radar_home=home,
                data_dir=data_dir,
                library_root=lib_root,
                fetcher=lambda url: (_ for _ in ()).throw(OSError("down")),
                which=lambda name: "/bin/true" if name in ("ffmpeg", "tesseract") else None,
                tesseract_langs=lambda _bin: {"jpn", "kor", "ind"},
            )
            self.assertTrue(probe["bedah"]["ready"])
            self.assertEqual(probe["bedah"]["last_bedah_date"], flag["last_bedah_date"])
            self.assertNotIn("pillow", json.dumps(probe))


if __name__ == "__main__":
    unittest.main()
