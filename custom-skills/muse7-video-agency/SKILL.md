---
name: Muse7 Video Agency
domain: creator_studio
description: Orchestrate Shorts and MP4 video production via muse7agency studio brief, S00 HOST_SYSCALL_BATCH, FFmpeg render, and delivery.
---

# Muse7 Video Agency

Produce verified `.mp4` videos (`9:16` Shorts or `16:9` landscape), 6-tile contact sheets, and `publish_pack.md` inside `/home/hatch` using `muse7agency studio`.

## Workflow
1. **Author Structured Brief (`--spec-file`)**:
   - Write a JSON spec with `title`, `language` (`id` or `en`), `aspect_ratio`, `style_preset`, `character_preset`, `brief_6slot` (`hook_tension`, `audience_stakes`, `core_twist`, `proof_evidence`, `payoff_loop`), and `scenes` (`narration`, `visual_prompt`, `card_headline`, `card_subtext`, `duration_sec`).
   - Sync TrendRadar first (`muse7agency trend sync --json`) and pick a numbered formula (`--formula F03` or `--market JP`); do not invent a hook outside that formula. Local `http://127.0.0.1:8000/data/formulas.json` wins when up, else hosted, else last cache.
   - Run `muse7agency studio brief --spec-file <path> --mode hybrid_ai|programmatic --json` (or `--prompt "..."` for quick offline drafts). Fix any `QA-01..QA-15` errors until `exit 0`.
2. **Greenlight Gate (1x Chat Confirmation)**:
   - Present the hook, scene breakdown, and asset mode to the user once for confirmation before spending image/render budget.
   - **Skip this gate** if the user already asked to render immediately in one pass ("langsung render").
3. **Coroutine Step (`studio step`) & `S00` 2-Phase `HOST_SYSCALL_BATCH`**:
   - Run `muse7agency studio step --episode <id> --json`.
   - For `programmatic` mode, it renders and delivers in one shell pass (`exit 0`).
   - For `hybrid_ai` mode, it pauses (`exit 10`) and writes `host_syscall_batch.json` (`<= 4` `media.generate_image` calls):
     - **Phase 1**: Call `media.generate_image` for `S00` (master anchor) and save `.webp` to `S00.output_path`.
     - **Phase 2 (same turn)**: Call up to 3 spoke scenes passing `$S00.snapshot_id` (1-hop continuity), save `.webp` files to each `output_path`. Never retry or bypass `403 video_not_available` on `media.generate_video`.
   - Run the batch's `resume_command` (`muse7agency studio step --episode <id> --reconcile-fallback --json`). Pass `--mark-refused S0X` if any image prompt was safety-refused (zero image retries; falls back to styled local card).
4. **Camera-Emotion Grammar & External Single-Clip Prompt Export (`studio export-prompt`)**:
   - Pick 1 concrete move per scene from `assets/camera_grammars/camera_4axis.json` (8 default editorial moves + 6 specialized video-gen moves: `static_lock_off`, `topdown_lock_off`, `slow_orbit`, `lateral_dolly`, `subtle_handheld`, `front_tracking`). Avoid vague buzzwords ("cinematic camera movement"); `QA-02` rejects ungrounded camera adjectives.
   - Export per-scene prompts (`prompts_external.json` with `camera_motion`, `emotion_intent`, `camera_directive`, `video_prompt`) via:
     `muse7agency studio export-prompt <id> --format external --json`
   - Export a 7-block single-clip video-gen prompt with an integer-tenths `0.1s` `[Dialogue Timeline]` (`<= 30s` stability cap, optional `--framing faceless_topdown`, `--product`, `--dimension-spec`, `--voice`, `--strict-cap`) via:
     `muse7agency studio export-prompt <id> --format single-clip --framing faceless_topdown --product "<item>" --strict-cap --json`
5. **Delivery & `A5` Gate**:
   - Present `~/workspace/your_files/<id>/<id>.mp4`, `<id>_sheet6.jpg`, and `publish_pack.md`.
   - Wait for explicit `A5` human confirmation before any external social posting.

## Realistic UGC Playbook
- **Photo-Reverse-Prompt (8-point, English, 350–450 words)**: Inspect person, hair/makeup, body/clothing, pose/action, camera, framing/scene, lighting/color, and imperfections. Write concrete positive prose (extend ceiling/floor for `9:16` without zooming or stretching) and end with `Final image in vertical 9:16 format.`. Note: using `"photorealistic"` triggers `QA-14` (`ai_disclosure='realistic_synthetic'`).
- **Anti-Drift Star Topology & `State A -> State B`**: Regenerate drifted faces or broken first frames directly from `S00` (never from clip `N+1` or multi-round edits). Chain frames only for sequential physical prop states (`State A -> State B`).
- **Word-Anchored Edit & Calibration Loop**: Anchor B-roll overlays and callouts to spoken words (not brittle timestamps), duck pre-speech inhales to low room tone with a `~0.2s` fade-up, and hold reveals `>= 2.5s`. After 2 clean consecutive videos, promote a step to self-review; 1 user rejection demotes it back. Persist distilled factual rules only via:
  `muse7agency mem-add --category ugc:rule:<slug> --content "..." --ttl-hours 720 --json`
  (never store raw scraped text or secrets).
- **Character Turnaround (`/ugc adjustview`)**: Generate paginated S00-anchored multi-angle character sheets (`assets/adjustview_catalog.json`, 6 categories / 108 views).
  Use `--pack starter` (12 views, 3 waves x 4) or `--pack all108` (108 views, 27 waves x 4), filter via `--category` or `--views AV003,AV049,AV108`, and pass `--export-gallery` to copy generated images to `~/workspace/your_files/character_views/<slug>/`.
  Never generate unanchored drifted views; keep every phase-2 call referencing `S00`.
- **Growth Lenses & Pre-Screen**: Run `studio growth hook|compliance|triage --json` (hook anti-patterns, BPOM/OJK/affiliate disclosure, weighted idea triage) and use `--strict-growth` on `studio lint`. Optimize 0-3s stakes, mid-video curiosity reset, and clean loop endings across 6 lenses (Hook, Retention, Compliance, Distribution, Outlier, Triage). Pre-screen scripts/offers via `/ugc testreview` before filming. Apply `short-form-evidence` claim labels (terverifikasi/sebagian/hipotesis), QA-SF01..08, and paired A/B/C experiments via `studio growth evidence|experiment --json`; never state open-loop/hybrid/persona hypotheses as algorithm law.
