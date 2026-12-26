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
from studio.edl_clipper import evaluate_clipper_gates
from studio.remake import (
    GATE_SEQUENCE,
    MONID_RUN_URL,
    PRESERVE_CORE_LABEL,
    evaluate_egm_brainstorm,
    evaluate_egm_review,
    evaluate_ugc_reviewtest,
    lock_preserve_core,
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
            self.assertEqual(hub["ugc_reviewtest"]["status"], "skipped")
            self.assertEqual(hub["ugc_reviewtest"]["reason"], "not_applicable")
            self.assertFalse(hub["ugc_reviewtest"]["blocks"])
            self.assertGreaterEqual(hub["egm_brainstorm"]["angle_count"], 2)
            self.assertLessEqual(hub["egm_brainstorm"]["angle_count"], 3)
            self.assertTrue(hub["egm_brainstorm"]["zero_critique"])
            self.assertEqual(hub["egm_review"]["mode"], "light")
            self.assertIn("rewrite_raw_delivery", hub["egm_review"]["forbidden"])
            self.assertTrue(hub["preserve_raw_delivery"])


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
            self.assertEqual(plan["preserve_core"]["label"], PRESERVE_CORE_LABEL)
            self.assertTrue(plan["preserve_core"]["do_not_cut"])
            self.assertGreaterEqual(len(plan["preserve_core"]["elements"]), 1)
            self.assertLessEqual(len(plan["preserve_core"]["elements"]), 2)
            self.assertFalse(plan["uses_s00_assets"])
            self.assertEqual(plan["gate_sequence"], list(GATE_SEQUENCE))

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
            self.assertEqual(clean["gate_sequence"], list(GATE_SEQUENCE))
            self.assertTrue(clean["egm_brainstorm"]["passed"])
            self.assertEqual(clean["egm_brainstorm"]["angle_count"], 3)
            self.assertTrue(clean["egm_brainstorm"]["zero_critique"])
            self.assertTrue(clean["egm_review"]["passed"])
            self.assertEqual(clean["egm_review"]["scope"], "execution")
            self.assertTrue(clean["egm_review"]["preserve_core_protected"])
            self.assertEqual(clean["ugc_reviewtest"]["status"], "skipped")
            self.assertEqual(clean["ugc_reviewtest"]["reason"], "not_applicable")
            self.assertFalse(clean["ugc_reviewtest"]["blocks"])
            self.assertEqual(clean["video_qa"]["status"], "PASS")
            self.assertTrue(clean["preserve_core"]["do_not_cut"])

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
            asset_plan["uses_s00_assets"] = True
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

    def test_preserve_core_and_mode3_gate_sequence(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            _sync_fixture(cfg)
            plan = plan_remake(
                {"title": "desk hook", "query": "desk lighting", "kind": "query"},
                formula_id="F01",
                preserve_core=["comedic timing", "visual twist at second 2"],
                data_dir=cfg.data_dir,
            )
            self.assertEqual(plan["preserve_core"]["label"], PRESERVE_CORE_LABEL)
            self.assertTrue(plan["preserve_core"]["do_not_cut"])
            texts = [e["text"] for e in plan["preserve_core"]["elements"]]
            self.assertEqual(texts, ["comedic timing", "visual twist at second 2"])
            for item in plan["preserve_core"]["elements"]:
                self.assertTrue(item["do_not_cut"])

            locked = lock_preserve_core(
                {"title": "raw energy burst"},
                {"hook_0_3s": "stake in 3s"},
                {"hook": "stake in 3s", "opening_directive": "push-in never static"},
            )
            self.assertGreaterEqual(len(locked["elements"]), 1)
            self.assertLessEqual(len(locked["elements"]), 2)

            brainstorm = evaluate_egm_brainstorm(plan)
            self.assertTrue(brainstorm["zero_critique"])
            self.assertEqual(brainstorm["command"], "/egm brainstorm")
            self.assertEqual(brainstorm["angle_count"], 3)
            self.assertTrue(all(a["keeps_preserve_core"] for a in brainstorm["angles"]))
            self.assertTrue(brainstorm["passed"])

            flatten_critic = {
                "findings": [
                    {
                        "rule_id": "CRITIC-SAFE",
                        "severity": "ERROR",
                        "message": "sanitize comedic timing to make it textbook safe",
                    },
                    {
                        "rule_id": "CRITIC-05",
                        "severity": "WARN",
                        "message": "weak hook; tone down visual twist at second 2",
                    },
                    {
                        "rule_id": "CRITIC-04",
                        "severity": "ERROR",
                        "message": "AI slop polish in the caption",
                    },
                ]
            }
            egm = evaluate_egm_review(plan, flatten_critic)
            self.assertEqual(egm["scope"], "execution")
            self.assertTrue(egm["preserve_core_protected"])
            dropped_ids = {item["id"] for item in egm["dropped_flatten_attempts"]}
            self.assertIn("CRITIC-SAFE", dropped_ids)
            self.assertIn("CRITIC-05", dropped_ids)
            self.assertTrue(any(b["id"] == "CRITIC-04" for b in egm["blockers"]))
            self.assertFalse(any("sanitize comedic timing" in b["message"] for b in egm["blockers"]))
            self.assertFalse(egm["passed"])

            faceless = run_gates(
                plan,
                video_qa_report={"ok": True, "status": "PASS", "errors": []},
                data_dir=cfg.data_dir,
                persist=False,
            )
            self.assertEqual(faceless["gate_sequence"], ["egm_brainstorm", "egm_review", "ugc_reviewtest", "video_qa"])
            self.assertTrue(faceless["egm_brainstorm"]["passed"])
            self.assertEqual(faceless["ugc_reviewtest"]["status"], "skipped")
            self.assertEqual(faceless["ugc_reviewtest"]["reason"], "not_applicable")
            self.assertTrue(faceless["ok"])

            s00_plan = json.loads(json.dumps(plan))
            s00_plan["uses_s00_assets"] = True
            s00_plan["character_preset"] = "sora-host"
            required = evaluate_ugc_reviewtest(s00_plan)
            self.assertFalse(required["passed"])
            self.assertTrue(required["s00_required"])
            self.assertTrue(required["blocks"])
            unlocked = evaluate_ugc_reviewtest(
                s00_plan,
                character_profile={"anchor_status": "LOCKED"},
                reviewtest_report={"status": "PASS", "ok": True},
            )
            self.assertTrue(unlocked["passed"])
            gated = run_gates(
                s00_plan,
                character_profile={"anchor_status": "LOCKED"},
                reviewtest_report={"status": "PASS", "ok": True},
                video_qa_report={"ok": True, "status": "PASS", "errors": []},
                persist=False,
            )
            self.assertTrue(gated["ok"])
            self.assertEqual(gated["ugc_reviewtest"]["status"], "PASS")

    def test_clipper_lightweight_gates_skip_s00_and_keep_raw_delivery(self):
        gates = evaluate_clipper_gates(
            source_title="podcast swap thrash",
            candidates=[{"excerpt": "Why does Linux swap thrashing happen?", "start_sec": 0.0}],
            captions="furthermore unlock your potential seamlessly",
        )
        self.assertEqual(gates["ugc_reviewtest"]["status"], "skipped")
        self.assertEqual(gates["ugc_reviewtest"]["reason"], "not_applicable")
        self.assertFalse(gates["ugc_reviewtest"]["blocks"])
        self.assertGreaterEqual(gates["egm_brainstorm"]["angle_count"], 2)
        self.assertLessEqual(gates["egm_brainstorm"]["angle_count"], 3)
        self.assertTrue(gates["egm_brainstorm"]["zero_critique"])
        self.assertTrue(gates["preserve_raw_delivery"])
        self.assertIn("rewrite_raw_delivery", gates["egm_review"]["forbidden"])
        self.assertIn("over_polish", gates["egm_review"]["forbidden"])
        self.assertTrue(gates["egm_review"]["preserve_raw_delivery"])
        self.assertTrue(any(f["id"] == "CLIP-SLOP-CAPTION" for f in gates["egm_review"]["findings"]))
        self.assertTrue(gates["egm_review"]["passed"])
        self.assertNotIn("rewrite", " ".join(f["message"] for f in gates["egm_review"]["findings"]).lower())

        dead = evaluate_clipper_gates(
            source_title="talk",
            candidates=[{"excerpt": "um uh dead air at the open", "start_sec": 0.0}],
        )
        self.assertTrue(any(f["id"] == "CLIP-DEAD-AIR" for f in dead["egm_review"]["findings"]))
        self.assertTrue(dead["egm_review"]["passed"])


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

            plan_core = subprocess.run(
                [
                    sys.executable,
                    str(ctl),
                    "remake",
                    "plan",
                    "--query",
                    "emoji asmr",
                    "--formula",
                    "F03",
                    "--preserve-core",
                    "comedic timing",
                    "--preserve-core",
                    "visual twist at second 2",
                    "--json",
                ],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(plan_core.returncode, 0, msg=plan_core.stderr)
            core_data = json.loads(plan_core.stdout)
            core_texts = [e["text"] for e in core_data["preserve_core"]["elements"]]
            self.assertEqual(core_texts, ["comedic timing", "visual twist at second 2"])
            self.assertFalse(core_data["uses_s00_assets"])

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
            self.assertEqual(gates_data["gate_sequence"][0], "egm_brainstorm")
            self.assertTrue(gates_data["egm_brainstorm"]["passed"])
            self.assertTrue(gates_data["egm_review"]["passed"])
            self.assertEqual(gates_data["ugc_reviewtest"]["status"], "skipped")
            self.assertEqual(gates_data["ugc_reviewtest"]["reason"], "not_applicable")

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
            self.assertEqual(hub_data["ugc_reviewtest"]["reason"], "not_applicable")
            self.assertTrue(hub_data["preserve_raw_delivery"])
            self.assertGreaterEqual(hub_data["egm_brainstorm"]["angle_count"], 2)


if __name__ == "__main__":
    unittest.main()
