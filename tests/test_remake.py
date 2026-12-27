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
    DEFAULT_PRODUCTION_ROUTE,
    GATE_SEQUENCE,
    MONID_RUN_URL,
    PRESERVE_CORE_LABEL,
    ROUTE_EXTERNAL_AI,
    ROUTE_REAL_FOOTAGE,
    ROUTE_STATIC_SLIDESHOW,
    detect_egm_meta,
    evaluate_egm_brainstorm,
    evaluate_egm_review,
    evaluate_ugc_reviewtest,
    lock_preserve_core,
    match_formula,
    monid_run,
    monid_status,
    plan_remake as _plan_remake_impl,
    produce_remake,
    resolve_production_route,
    run_gates as _run_gates_impl,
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


def _verified_source_spec(**overrides):
    spec = {
        "source_visual_verified": True,
        "visual_style": "real_world_single_shot",
        "camera_lens": "standard",
        "background_type": "real_room",
        "overlay_props": [],
        "audio_vibe": "natural_clip_audio",
        "mood": "neutral",
        "preserve_core_visual": "live-action room beat with desk lighting",
        "contact_sheet_path": "",
        "visual_anchors": ["desk_lighting", "live_action_room"],
        "qa_stamp": "PASS",
    }
    spec.update(overrides)
    return spec


def _stamp_verified(plan, **overrides):
    out = json.loads(json.dumps(plan))
    spec = _verified_source_spec(**overrides)
    out["source_visual_spec"] = spec
    out["source_visual_verified"] = True
    out["qa_stamp"] = "PASS"
    return out


def plan_remake(*args, **kwargs):
    kwargs.setdefault("allow_unverified_source", True)
    return _plan_remake_impl(*args, **kwargs)


def run_gates(plan, *args, **kwargs):
    if isinstance(plan, dict):
        spec = plan.get("source_visual_spec") if isinstance(plan.get("source_visual_spec"), dict) else {}
        if not spec.get("source_visual_verified"):
            plan = _stamp_verified(plan)
    return _run_gates_impl(plan, *args, **kwargs)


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
            remake_card = next(t for t in state["card"]["creator_tracks"] if t["id"] == "remake_viral")
            self.assertIn("bedah hook", remake_card["note"].lower())
            self.assertIn("internal", remake_card["note"].lower())
            self.assertEqual(remake_card["example_query"], "sketsa anak kost")
            self.assertFalse(state["card"].get("ask_character_visual"))
            self.assertNotIn("visual_modes", state["card"])
            self.assertNotIn("visual_modes", state)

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
            self.assertNotIn("visual_mode", remake["draft"])
            self.assertEqual(remake["draft"]["production_route"], "real_footage_remix")
            self.assertEqual(remake["draft"]["remake_fidelity"], "concept_1to1")
            self.assertFalse(remake["card"].get("ask_character_visual"))
            self.assertTrue(remake["card"].get("skip_s00"))
            clipper = apply_onboarding_step(
                cfg,
                Path(td),
                1,
                {"creator_track": "clipper_sosmed"},
            )
            self.assertEqual(clipper["draft"]["creator_track"], "clipper_sosmed")
            self.assertFalse(clipper["card"].get("ask_character_visual"))

    def test_mode1_and_mode2_ask_character_visual(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            ugc = apply_onboarding_step(cfg, Path(td), 1, {"creator_track": "ugc"})
            self.assertTrue(ugc["card"]["ask_character_visual"])
            self.assertIn("real_footage_product", [v["id"] for v in ugc["card"]["visual_modes"]])
            ugc2 = apply_onboarding_step(
                cfg,
                Path(td),
                2,
                {"visual_mode": "anime", "name": "Sora"},
            )
            self.assertIn("produk", ugc2["card"]["prompt"].lower())
            done = apply_onboarding_step(
                cfg,
                Path(td),
                3,
                {"product": "earbud", "cta": "cek link", "platforms": ["tiktok"]},
            )
            self.assertEqual(done["state"], "COMPLETED")
            self.assertEqual(done["active_character"], "sora")

            komik = apply_onboarding_step(cfg, Path(td), 1, {"creator_track": "komik_bersuara"})
            self.assertTrue(komik["card"]["ask_character_visual"])
            self.assertNotIn("real_footage_product", [v["id"] for v in komik["card"]["visual_modes"]])
            k2 = apply_onboarding_step(
                cfg, Path(td), 2, {"visual_mode": "photorealistic_fictional", "name": "Nara"}
            )
            self.assertIn("genre", k2["card"]["prompt"].lower())
            k3 = apply_onboarding_step(
                cfg,
                Path(td),
                3,
                {"genre": "slice of life", "platforms": ["yt_shorts"], "engine_mode": "full_muse"},
            )
            self.assertEqual(k3["state"], "COMPLETED")
            self.assertEqual(k3["draft"]["engine_mode"], "full_muse")

            faceless = apply_onboarding_step(cfg, Path(td), 1, {"creator_track": "ugc"})
            f2 = apply_onboarding_step(
                cfg, Path(td), 2, {"visual_mode": "real_footage_product"}
            )
            self.assertEqual(f2["current_step"], 3)
            f3 = apply_onboarding_step(
                cfg, Path(td), 3, {"product": "serum", "platforms": ["tiktok"]}
            )
            self.assertEqual(f3["state"], "COMPLETED")
            self.assertIsNone(f3.get("profile"))
            self.assertEqual(f3["draft"]["visual_mode"], "real_footage_product")

    def test_mode3_and_mode4_skip_character_visual_and_complete(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            remake = apply_onboarding_step(cfg, Path(td), 1, {"creator_track": "remake_viral"})
            prompt2 = remake["card"]["prompt"].lower()
            self.assertNotIn("anime / stylized", prompt2)
            self.assertNotIn("self-photo", prompt2)
            self.assertNotIn("s00", prompt2)
            self.assertIn("footage", prompt2)
            self.assertIn("fidelity", prompt2)
            r2 = apply_onboarding_step(
                cfg,
                Path(td),
                2,
                {
                    "topic": "sketsa anak kost",
                    "footage_source": "url",
                    "footage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    "remake_fidelity": "concept_1to1",
                },
            )
            self.assertFalse(r2["card"].get("ask_character_visual"))
            self.assertEqual(r2["draft"]["remake_fidelity"], "concept_1to1")
            self.assertIn("audio", r2["card"]["prompt"].lower())
            r3 = apply_onboarding_step(
                cfg,
                Path(td),
                3,
                {"audio_style": "original_audio", "platforms": ["tiktok", "ig_reels"]},
            )
            self.assertEqual(r3["state"], "COMPLETED")
            self.assertIsNone(r3.get("profile"))
            self.assertEqual(r3["draft"]["audio_style"], "original_audio")
            self.assertEqual(r3["draft"]["platforms"], ["tiktok", "ig_reels"])
            self.assertFalse((cfg.characters_dir).exists() and any(cfg.characters_dir.iterdir()))

            clip = apply_onboarding_step(cfg, Path(td), 1, {"creator_track": "clipper_sosmed"})
            self.assertIn("video panjang", clip["card"]["prompt"].lower())
            self.assertFalse(clip["card"].get("ask_character_visual"))
            c2 = apply_onboarding_step(
                cfg,
                Path(td),
                2,
                {"source": "/workspace/podcast.mp4", "clip_count": 3, "clip_duration_sec": 30},
            )
            self.assertIn("draft-only", c2["card"]["prompt"].lower())
            self.assertEqual(c2["card"]["forbidden_sfx"], ["whoosh", "glitch", "bass_drop"])
            c3 = apply_onboarding_step(
                cfg,
                Path(td),
                3,
                {"platforms": ["x", "yt_shorts"], "packaging": "stage_c"},
            )
            self.assertEqual(c3["state"], "COMPLETED")
            self.assertTrue(c3["draft"]["draft_only"])
            self.assertEqual(c3["draft"]["packaging"], "stage_c")
            self.assertIsNone(c3.get("profile"))

    def test_readme_onboarding_branches_instead_of_linear_character(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("Lanjut setup karakter.", readme)
        self.assertIn("JANGAN tanya visual karakter atau S00", readme)
        self.assertIn("real_footage_remix", readme)
        self.assertIn("Real-footage produk tanpa host AI", readme)

    def test_clipper_hub_is_draft_only_with_stage_c(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            hub = build_clipper_sosmed_hub(cfg, home_dir=Path(td))
            self.assertEqual(hub["trigger"], "/clip")
            self.assertIn("studio clip", hub["clip_command"])
            self.assertIn("sosmed distro", hub["sosmed_command"])
            self.assertEqual(hub["stage_c_notes"], dict(STAGE_C_CLIP_NOTES))
            self.assertTrue(hub["skip_character_visual"])
            self.assertTrue(hub["skip_s00"])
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
            self.assertFalse(plan["borrow"]["audience_visible"])
            self.assertFalse(plan["internal_blueprint"]["audience_visible"])
            self.assertTrue(plan["original_v2"]["audience_facing"])
            self.assertEqual(plan["borrow"]["hook_0_3s"], matched["hook_0_3s"])
            self.assertNotEqual(plan["original_v2"]["hook"], plan["borrow"]["hook_0_3s"])
            self.assertNotIn(plan["formula_name"].lower(), plan["original_v2"]["title"].lower())
            self.assertNotRegex(plan["original_v2"]["title"], r"\bF0[0-9]\b")
            self.assertNotIn("formula", plan["original_v2"]["title"].lower())
            self.assertEqual(plan["original_v2"]["title"].lower(), "emoji asmr")
            self.assertEqual(plan["production_route"], ROUTE_REAL_FOOTAGE)
            self.assertEqual(plan["remake_fidelity"], "concept_1to1")
            self.assertEqual(plan["secondary_route"], ROUTE_EXTERNAL_AI)
            self.assertFalse(plan["allow_static_slideshow"])
            self.assertIn(ROUTE_STATIC_SLIDESHOW, plan["forbidden_routes"])
            self.assertIn("grok_video", plan["forbidden_routes"])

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
            pitch_blob = " ".join(a["pitch"] for a in brainstorm["angles"]).lower()
            self.assertNotIn("bedah hook", pitch_blob)
            self.assertNotIn("trendradar", pitch_blob)
            self.assertNotIn("formula f0", pitch_blob)
            self.assertIn("desk lighting", pitch_blob)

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
                    "--allow-unverified-source",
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
            self.assertFalse(plan_data["borrow"]["audience_visible"])
            self.assertTrue(plan_data["original_v2"]["audience_facing"])
            self.assertNotIn(plan_data["formula_name"].lower(), plan_data["original_v2"]["title"].lower())
            self.assertNotEqual(plan_data["original_v2"]["hook"], plan_data["borrow"]["hook_tension"])
            self.assertFalse(plan_data["allow_meta_content"])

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
                    "--allow-unverified-source",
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
            self.assertEqual(gates.returncode, 1, msg=gates.stderr)
            gates_data = json.loads(gates.stdout)
            self.assertEqual(gates_data["status"], "FAIL")
            self.assertEqual(gates_data["error_code"], "REMAKE-SOURCE-UNVERIFIED")
            self.assertEqual(gates_data["qa_stamp"], "BLOCKED")
            self.assertFalse(gates_data["ok"])
            self.assertEqual(gates_data["gate_sequence"][0], "egm_brainstorm")
            self.assertTrue(gates_data["egm_brainstorm"]["passed"])
            self.assertEqual(gates_data["ugc_reviewtest"]["status"], "skipped")
            self.assertEqual(gates_data["ugc_reviewtest"]["reason"], "not_applicable")

            plan_meta_flag = subprocess.run(
                [
                    sys.executable,
                    str(ctl),
                    "remake",
                    "plan",
                    "--query",
                    "sketsa anak kost",
                    "--formula",
                    "F01",
                    "--allow-meta-content",
                    "--allow-unverified-source",
                    "--json",
                ],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(plan_meta_flag.returncode, 0, msg=plan_meta_flag.stderr)
            meta_flag_data = json.loads(plan_meta_flag.stdout)
            self.assertTrue(meta_flag_data["allow_meta_content"])
            self.assertEqual(meta_flag_data["original_v2"]["title"].lower(), "sketsa anak kost")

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

            static_cli = subprocess.run(
                [
                    sys.executable,
                    str(ctl),
                    "remake",
                    "produce",
                    "--allow-static-slideshow",
                    "--allow-unverified-source",
                    "--route",
                    "static_photo_slideshow",
                    "--json",
                ],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(static_cli.returncode, 1, msg=static_cli.stderr)
            static_data = json.loads(static_cli.stdout)
            self.assertFalse(static_data["ok"])
            self.assertEqual(static_data["status"], "static_slideshow_opt_in")
            self.assertEqual(static_data["production_route"], ROUTE_STATIC_SLIDESHOW)
            self.assertNotIn("PEXELS_API_KEY", static_cli.stdout)
            self.assertNotIn("PIXABAY_API_KEY", static_cli.stdout)


class TestRemakeProductionRoute(unittest.TestCase):
    def test_default_route_and_static_slideshow_block(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            _sync_fixture(cfg)
            plan = plan_remake(
                {"title": "desk hook", "query": "desk lighting", "kind": "query"},
                formula_id="F01",
                data_dir=cfg.data_dir,
                persist=False,
            )
            self.assertEqual(plan["production_route"], DEFAULT_PRODUCTION_ROUTE)
            self.assertEqual(resolve_production_route()["route"], ROUTE_REAL_FOOTAGE)
            with self.assertRaises(ValueError) as grok_err:
                resolve_production_route("grok_video")
            self.assertIn("Grok", str(grok_err.exception))
            with self.assertRaises(ValueError) as ken_err:
                resolve_production_route("ken_burns")
            self.assertIn("gambar bergerak", str(ken_err.exception).lower())
            opted = resolve_production_route("static_photo_slideshow", allow_static_slideshow=True)
            self.assertEqual(opted["route"], ROUTE_STATIC_SLIDESHOW)

            leaky = json.loads(json.dumps(plan))
            leaky["production_route"] = ROUTE_STATIC_SLIDESHOW
            blocked = evaluate_egm_review(leaky)
            self.assertFalse(blocked["passed"])
            self.assertTrue(any(b["id"] == "EGM-STATIC-SLIDESHOW" for b in blocked["blockers"]))

            ken = json.loads(json.dumps(plan))
            ken["original_v2"]["visual_mode"] = "Ken Burns gambar bergerak"
            ken_egm = evaluate_egm_review(ken)
            self.assertFalse(ken_egm["passed"])
            self.assertTrue(any(b["id"] == "EGM-STATIC-SLIDESHOW" for b in ken_egm["blockers"]))

            allowed_plan = json.loads(json.dumps(leaky))
            allowed_plan["allow_static_slideshow"] = True
            allowed_egm = evaluate_egm_review(allowed_plan)
            self.assertFalse(any(b["id"] == "EGM-STATIC-SLIDESHOW" for b in allowed_egm["blockers"]))

            produced = produce_remake(
                plan,
                production_route=ROUTE_STATIC_SLIDESHOW,
                allow_static_slideshow=True,
                allow_unverified_source=True,
                persist=False,
            )
            self.assertFalse(produced["ok"])
            self.assertEqual(produced["status"], "static_slideshow_opt_in")
            self.assertEqual(produced["production_route"], ROUTE_STATIC_SLIDESHOW)

            external = produce_remake(
                plan,
                production_route="seedance_2_6",
                allow_unverified_source=True,
                persist=False,
            )
            self.assertFalse(external["ok"])
            self.assertEqual(external["status"], "needs_external_engine")
            self.assertEqual(external["engine"], "seedance_2_6")
            self.assertIn("grok_video", external["forbidden"])


class TestRemakeAntiMeta(unittest.TestCase):
    def test_skill_and_examples_reject_meta_query(self):
        skill = (REPO_ROOT / "custom-skills" / "muse7-remake-viral" / "SKILL.md").read_text(encoding="utf-8")
        self.assertLess(len(skill.encode("utf-8")), 6144)
        self.assertIn("Anti-meta", skill)
        self.assertIn("sketsa anak kost", skill)
        self.assertIn("review kopi susu", skill)
        self.assertNotIn("hook produk", skill)
        self.assertIn("audience_visible", skill)
        self.assertIn("EGM-META", skill)
        self.assertIn("real_footage_remix", skill)
        self.assertIn("frame_sequence_tts", skill)
        self.assertIn("Ken Burns", skill)
        self.assertIn("Seedance", skill)
        self.assertIn("Wikimedia", skill)
        self.assertIn("REMAKE-VISUAL-MISMATCH", skill)
        self.assertIn("REMAKE-SOURCE-UNVERIFIED", skill)
        self.assertIn("concept_1to1", skill)
        self.assertNotIn("GenerateVideo", skill)

    def test_internal_blueprint_stays_hidden_from_original_v2(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            _sync_fixture(cfg)
            plan = plan_remake(
                {"title": "anak kost masak mie", "query": "sketsa anak kost", "kind": "query"},
                formula_id="F01",
                data_dir=cfg.data_dir,
                persist=False,
            )
            v2 = plan["original_v2"]
            borrow = plan["borrow"]
            blueprint = plan["internal_blueprint"]
            self.assertFalse(borrow["audience_visible"])
            self.assertFalse(blueprint["audience_visible"])
            self.assertTrue(v2["audience_facing"])
            self.assertEqual(v2["title"].lower(), "sketsa anak kost")
            self.assertNotIn("formula", v2["title"].lower())
            self.assertNotIn("F01", v2["title"])
            self.assertNotIn(plan["formula_name"], v2["title"])
            self.assertNotEqual(v2["hook"], borrow["hook_0_3s"])
            self.assertNotIn("F01", v2["hook"])
            self.assertNotIn("TrendRadar", v2["hook"])
            self.assertIn("sketsa anak kost", v2["hook"].lower())
            self.assertTrue(any("sketsa anak kost" in line.lower() for line in v2["script_lines"]))
            self.assertEqual(borrow["hook_0_3s"], blueprint["hook_0_3s"])
            self.assertIn("internal", borrow["notes"].lower())

            leaky = json.loads(json.dumps(plan))
            leaky["borrow"]["notes"] = "bedah hook konten viral TrendRadar formula F01"
            leaky["internal_blueprint"]["hook_0_3s"] = "rahasia hook rumus viral"
            self.assertEqual(detect_egm_meta(leaky), [])
            self.assertTrue(evaluate_egm_review(leaky)["passed"])

            hook_seed = plan_remake(
                {"query": "hook", "kind": "query"},
                formula_id="F01",
                data_dir=cfg.data_dir,
                persist=False,
            )
            self.assertNotEqual(hook_seed["original_v2"]["title"].lower(), "hook")
            self.assertEqual(hook_seed["original_v2"]["title"], "sketsa singkat")

            brainstorm = evaluate_egm_brainstorm(plan)
            self.assertEqual([a["name"] for a in brainstorm["angles"]], ["cold_open", "visual_first", "proof_then_twist"])
            blob = " ".join(a["pitch"] for a in brainstorm["angles"]).lower()
            self.assertIn("sketsa anak kost", blob)
            self.assertNotIn("bedah hook", blob)
            self.assertNotIn("why this went viral", blob)

    def test_egm_meta_blocks_id_and_en_unless_opt_in(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            _sync_fixture(cfg)
            plan = plan_remake(
                {"title": "review kopi susu", "query": "review kopi susu", "kind": "query"},
                formula_id="F01",
                preserve_core=["timing komedi"],
                data_dir=cfg.data_dir,
                persist=False,
            )
            self.assertTrue(evaluate_egm_review(plan)["passed"])
            self.assertEqual(detect_egm_meta(plan), [])

            id_draft = json.loads(json.dumps(plan))
            id_draft["original_v2"]["title"] = "Bedah hook konten viral"
            id_draft["original_v2"]["hook"] = "Kenapa video ini viral, rumus viral F03"
            id_draft["original_v2"]["script_lines"] = ["Cara bikin konten viral", "Rahasia hook TrendRadar"]
            id_egm = evaluate_egm_review(id_draft)
            self.assertFalse(id_egm["passed"])
            self.assertTrue(any(b["id"] == "EGM-META" for b in id_egm["blockers"]))
            id_hits = {h.lower() for h in detect_egm_meta(id_draft)}
            self.assertTrue(any("bedah hook" in h for h in id_hits))
            self.assertTrue(any("kenapa video ini viral" in h for h in id_hits))
            self.assertTrue(any("cara bikin konten viral" in h for h in id_hits))
            self.assertTrue(any("rahasia hook" in h for h in id_hits))
            self.assertTrue(any("trendradar" in h for h in id_hits) or "formula-id" in id_hits)

            en_draft = json.loads(json.dumps(plan))
            en_draft["original_v2"]["title"] = "Why this went viral"
            en_draft["original_v2"]["hook"] = "How to make a viral hook"
            en_draft["original_v2"]["script_lines"] = ["Dissecting the viral hook"]
            en_egm = evaluate_egm_review(en_draft)
            self.assertFalse(en_egm["passed"])
            self.assertTrue(any(b["id"] == "EGM-META" for b in en_egm["blockers"]))
            en_hits = {h.lower() for h in detect_egm_meta(en_draft)}
            self.assertTrue(any("why this went viral" in h for h in en_hits))
            self.assertTrue(any("how to make a viral hook" in h for h in en_hits))

            formula_draft = json.loads(json.dumps(plan))
            formula_draft["original_v2"]["title"] = "V2 formula F12"
            formula_egm = evaluate_egm_review(formula_draft)
            self.assertFalse(formula_egm["passed"])
            self.assertTrue(any(b["id"] == "EGM-META" for b in formula_egm["blockers"]))

            name_draft = json.loads(json.dumps(plan))
            name_draft["original_v2"]["title"] = f"V2 {plan['formula_name']}: hook"
            self.assertTrue(any(b["id"] == "EGM-META" for b in evaluate_egm_review(name_draft)["blockers"]))

            allowed = evaluate_egm_review(id_draft, allow_meta_content=True)
            self.assertFalse(any(b["id"] == "EGM-META" for b in allowed["blockers"]))
            self.assertTrue(allowed["passed"])
            self.assertTrue(allowed["allow_meta_content"])

            opted = json.loads(json.dumps(id_draft))
            opted["allow_meta_content"] = True
            inherited = evaluate_egm_review(opted)
            self.assertTrue(inherited["passed"])
            self.assertFalse(any(b["id"] == "EGM-META" for b in inherited["blockers"]))

            gated = run_gates(
                id_draft,
                video_qa_report={"ok": True, "status": "PASS", "errors": []},
                persist=False,
            )
            self.assertFalse(gated["ok"])
            self.assertTrue(any(b["id"] == "EGM-META" for b in gated["egm_review"]["blockers"]))

            gated_ok = run_gates(
                id_draft,
                video_qa_report={"ok": True, "status": "PASS", "errors": []},
                allow_meta_content=True,
                persist=False,
            )
            self.assertTrue(gated_ok["ok"])
            self.assertFalse(any(b["id"] == "EGM-META" for b in gated_ok["egm_review"]["blockers"]))


if __name__ == "__main__":
    unittest.main()
