"""Remake Viral: four-mode onboarding, Monid fallback, plan, and fail-closed gates."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.config import Muse7Config
from studio.onboarding import (
    apply_onboarding_step,
    build_clipper_sosmed_hub,
    check_onboarding_state,
)
from studio.remake import (
    MONID_RUN_URL,
    evaluate_egm_review,
    evaluate_ugc_reviewtest,
    match_formula,
    monid_run,
    monid_status,
    plan_remake,
    run_gates,
    search_sources,
)
from studio.trend import parse_formulas_bytes, sync_formulas, STAGE_C_CLIP_NOTES
from studio.video_qa import evaluate_video_qa

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "formulas.json"


def _make_config(tmp_root: Path) -> Muse7Config:
    data_dir = tmp_root / "muse7_data"
    studio_dir = data_dir / "studio"
    with mock.patch.dict(
        os.environ,
        {
            "MUSE7_HOME": str(REPO_ROOT),
            "MUSE7_DATA_DIR": str(data_dir),
            "MUSE7_STUDIO_DIR": str(studio_dir),
        },
        clear=False,
    ):
        return Muse7Config()


def _sync_fixture(cfg: Muse7Config) -> None:
    payload = parse_formulas_bytes(FIXTURE.read_bytes())
    sync_formulas(payload, data_dir=cfg.data_dir, source_url="fixture")


class TestFourModeOnboarding(unittest.TestCase):
    def test_step1_card_lists_four_tracks(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            state = check_onboarding_state(_make_config(home), home_dir=home)
            self.assertEqual(state["state"], "NEW")
            self.assertEqual(
                [t["id"] for t in state["card"]["creator_tracks"]],
                ["ugc", "komik_bersuara", "remake_viral", "clipper_sosmed"],
            )
            self.assertEqual(
                [t["wake"] for t in state["card"]["creator_tracks"]],
                ["/ugc", "/komik", "/remake", "/clip + /sosmed"],
            )

    def test_step1_stores_remake_and_clipper_tracks(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            remake = apply_onboarding_step(
                cfg,
                Path(td),
                1,
                {"visual_mode": "anime", "creator_track": "remake_viral"},
            )
            self.assertEqual(remake["draft"]["creator_track"], "remake_viral")
            clipper = apply_onboarding_step(
                cfg,
                Path(td),
                1,
                {"creator_track": "clipper_sosmed"},
            )
            self.assertEqual(clipper["draft"]["creator_track"], "clipper_sosmed")

    def test_clipper_hub_is_draft_only_with_stage_c(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            hub = build_clipper_sosmed_hub(cfg, home_dir=Path(td))
            self.assertEqual(hub["trigger"], "/clip")
            self.assertIn("studio clip", hub["clip_command"])
            self.assertIn("sosmed distro", hub["sosmed_command"])
            self.assertEqual(hub["stage_c_notes"], dict(STAGE_C_CLIP_NOTES))
            self.assertIn("draft", hub["a5"].lower())
            self.assertEqual(len(hub["platforms"]), 7)


class TestMonidClient(unittest.TestCase):
    def test_missing_key_skips_without_network(self):
        with mock.patch.dict(os.environ, {"MONID_API_KEY": ""}, clear=False):
            status = monid_status()
            self.assertEqual(status["status"], "skipped")
            self.assertFalse(status["configured"])
            self.assertEqual(status["fallback"], "trendradar_manual")
            called = {"n": 0}

            def boom(_url: str, _body: bytes) -> bytes:
                called["n"] += 1
                raise AssertionError("network must not run when key is unset")

            res = monid_run("tiktok_search", {"query": "hook"}, fetcher=boom)
            self.assertEqual(res["status"], "skipped")
            self.assertEqual(res["items"], [])
            self.assertEqual(called["n"], 0)

    def test_search_fallback_and_mocked_monid(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            _sync_fixture(cfg)
            with mock.patch.dict(os.environ, {"MONID_API_KEY": ""}, clear=False):
                skipped = search_sources(query="emoji macro asmr", data_dir=cfg.data_dir)
            self.assertEqual(skipped["fallback"], "trendradar_manual")
            self.assertGreaterEqual(len(skipped["trendradar"]), 1)
            self.assertTrue(any(hit["formula_id"] == "F03" for hit in skipped["trendradar"]))

            secret = "mnid_test_secret_do_not_echo"
            seen = {"n": 0}

            def fake_fetch(url: str, body: bytes) -> bytes:
                seen["n"] += 1
                self.assertEqual(url, MONID_RUN_URL)
                self.assertNotIn(secret.encode("utf-8"), body)
                payload = json.loads(body.decode("utf-8"))
                self.assertEqual(payload["provider"], "sft")
                self.assertIn(payload["endpoint"], ("/free/youtube/search", "/free/tiktok/search"))
                return json.dumps(
                    {"items": [{"title": "Original hook demo", "url": "https://www.youtube.com/watch?v=abc"}]}
                ).encode("utf-8")

            with mock.patch.dict(os.environ, {"MONID_API_KEY": secret}, clear=False):
                found = search_sources(
                    query="hook produk",
                    url="https://www.youtube.com/watch?v=manual1",
                    data_dir=cfg.data_dir,
                    monid_fetcher=fake_fetch,
                )
                blob = json.dumps(found)
            self.assertNotIn(secret, blob)
            self.assertGreaterEqual(seen["n"], 1)
            self.assertEqual(found["sources"][0]["kind"], "manual_url")
            self.assertTrue(any(item["kind"].startswith("monid_") for item in found["monid_items"]))


class TestRemakePlanAndGates(unittest.TestCase):
    def test_plan_matches_formula_and_stage_c(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            _sync_fixture(cfg)
            matched = match_formula(
                {"title": "emoji macro asmr progress", "query": "emoji asmr"},
                data_dir=cfg.data_dir,
            )
            self.assertIsNotNone(matched)
            self.assertEqual(matched["id"], "F03")
            plan = plan_remake(
                {"title": "emoji macro asmr progress", "query": "emoji asmr", "kind": "query"},
                formula_id="F03",
                data_dir=cfg.data_dir,
            )
            self.assertEqual(plan["formula_id"], "F03")
            self.assertTrue(plan["anti_plagiarism"])
            self.assertNotEqual(plan["original_v2"]["title"].lower(), "emoji macro asmr progress")
            self.assertFalse(plan["original_v2"]["cut_on_beat"])
            self.assertNotIn("whoosh", " ".join(plan["original_v2"]["sfx_palette"]).lower())
            self.assertIn("push_in", plan["original_v2"]["opening_camera"])
            self.assertIn("3s", plan["stage_c"]["opening_directive"])

    def test_egm_and_reviewtest_and_video_qa_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            _sync_fixture(cfg)
            plan = plan_remake(
                {"title": "desk hook", "query": "desk lighting", "kind": "query"},
                formula_id="F01",
                data_dir=cfg.data_dir,
            )
            clean = run_gates(
                plan,
                video_qa_report={"ok": True, "status": "PASS", "errors": []},
                data_dir=cfg.data_dir,
            )
            self.assertTrue(clean["ok"])
            self.assertEqual(clean["status"], "PASS")
            self.assertTrue(clean["egm_review"]["passed"])
            self.assertEqual(clean["ugc_reviewtest"]["status"], "skipped")
            self.assertEqual(clean["video_qa"]["status"], "PASS")

            copy_plan = json.loads(json.dumps(plan))
            copy_plan["anti_plagiarism"] = False
            copy_plan["original_v2"]["title"] = "desk hook"
            egm = evaluate_egm_review(copy_plan)
            self.assertFalse(egm["passed"])
            self.assertGreaterEqual(egm["blocker_count"], 1)

            spam = json.loads(json.dumps(plan))
            spam["original_v2"]["sfx_palette"] = ["whoosh", "glitch"]
            self.assertFalse(evaluate_egm_review(spam)["passed"])

            critic_fail = {
                "findings": [
                    {"rule_id": "CRITIC-04", "severity": "ERROR", "message": "AI polish"},
                    {"rule_id": "CRITIC-03", "severity": "WARN", "message": "safe draft"},
                    {"rule_id": "CRITIC-02", "severity": "WARN", "message": "stacked CTA"},
                    {"rule_id": "CRITIC-05", "severity": "WARN", "message": "weak hook"},
                ]
            }
            too_many_majors = evaluate_egm_review(plan, critic_fail)
            self.assertFalse(too_many_majors["passed"])
            self.assertGreaterEqual(too_many_majors["blocker_count"], 1)
            self.assertGreaterEqual(too_many_majors["major_count"], 2)

            asset_plan = json.loads(json.dumps(plan))
            asset_plan["uses_character_assets"] = True
            asset_plan["character_preset"] = "sora-host"
            ugc_miss = evaluate_ugc_reviewtest(asset_plan)
            self.assertFalse(ugc_miss["passed"])
            ugc_unlocked = evaluate_ugc_reviewtest(
                asset_plan,
                character_profile={"anchor_status": "PENDING_ANCHOR"},
                reviewtest_report={"status": "PASS", "passed": True},
            )
            self.assertFalse(ugc_unlocked["passed"])
            ugc_ok = evaluate_ugc_reviewtest(
                asset_plan,
                character_profile={"anchor_status": "LOCKED"},
                reviewtest_report={"status": "PASS", "ok": True},
            )
            self.assertTrue(ugc_ok["passed"])

            gated = run_gates(
                asset_plan,
                character_profile={"anchor_status": "LOCKED"},
                reviewtest_report={"status": "PASS", "ok": True},
                video_qa_report={"ok": True, "status": "PASS", "errors": []},
                data_dir=cfg.data_dir,
            )
            self.assertTrue(gated["ok"])

            no_master = run_gates(plan, data_dir=cfg.data_dir, persist=False)
            self.assertFalse(no_master["ok"])
            self.assertEqual(no_master["video_qa"]["reason"], "mastered_mp4_missing")
            self.assertEqual(evaluate_video_qa(report={"ok": True, "status": "PASS"})["status"], "PASS")


class TestRemakeCli(unittest.TestCase):
    def test_cli_search_plan_gates_json(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_config(tmp)
            _sync_fixture(cfg)
            env = os.environ.copy()
            env.update(
                {
                    "MUSE7_HOME": str(REPO_ROOT),
                    "MUSE7_DATA_DIR": str(cfg.data_dir),
                    "MUSE7_STUDIO_DIR": str(cfg.studio_dir),
                    "TMPDIR": str(cfg.data_dir / "tmp"),
                }
            )
            env.pop("MONID_API_KEY", None)
            (cfg.data_dir / "tmp").mkdir(parents=True, exist_ok=True)
            ctl = REPO_ROOT / "cli" / "muse7_ctl.py"

            search = subprocess.run(
                [sys.executable, str(ctl), "remake", "search", "--query", "emoji asmr", "--json"],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(search.returncode, 0, msg=search.stderr)
            search_data = json.loads(search.stdout)
            self.assertEqual(search_data["fallback"], "trendradar_manual")
            self.assertNotIn("MONID_API_KEY", search.stdout)

            plan = subprocess.run(
                [
                    sys.executable,
                    str(ctl),
                    "remake",
                    "plan",
                    "--query",
                    "emoji asmr",
                    "--formula",
                    "F03",
                    "--json",
                ],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(plan.returncode, 0, msg=plan.stderr)
            plan_data = json.loads(plan.stdout)
            self.assertEqual(plan_data["formula_id"], "F03")

            gates = subprocess.run(
                [
                    sys.executable,
                    str(ctl),
                    "remake",
                    "gates",
                    "--video-qa-json",
                    json.dumps({"ok": True, "status": "PASS", "errors": []}),
                    "--json",
                ],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(gates.returncode, 0, msg=gates.stderr)
            gates_data = json.loads(gates.stdout)
            self.assertEqual(gates_data["status"], "PASS")
            self.assertTrue(gates_data["egm_review"]["passed"])
            self.assertEqual(gates_data["ugc_reviewtest"]["status"], "skipped")

            hub = subprocess.run(
                [sys.executable, str(ctl), "clip", "--json"],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(hub.returncode, 0, msg=hub.stderr)
            hub_data = json.loads(hub.stdout)
            self.assertEqual(hub_data["trigger"], "/clip")
            self.assertEqual(len(hub_data["platforms"]), 7)


if __name__ == "__main__":
    unittest.main()
