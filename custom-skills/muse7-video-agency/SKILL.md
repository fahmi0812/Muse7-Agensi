---
name: Muse7 Video Agency
domain: creator_studio
description: Orchestrate Shorts and MP4 video production via muse7agency studio brief, S00 HOST_SYSCALL_BATCH, FFmpeg render, and delivery.
---

# Muse7 Video Agency

Produce verified `.mp4` videos (`9:16` Shorts or `16:9` landscape), 6-tile contact sheets, and `publish_pack.md` inside `/home/hatch` using `muse7agency studio`.

## Workflow
1. **Author Structured Brief (`--spec-file`)**:
   - Write JSON spec: `title`, `language` (`id`|`en`), `aspect_ratio`, `style_preset`, `character_preset`, `brief_6slot` (`hook_tension`, `audience_stakes`, `core_twist`, `proof_evidence`, `payoff_loop`), and `scenes` (`narration`, `visual_prompt`, `card_headline`, `card_subtext`, `duration_sec`).
   - Sync TrendRadar (`muse7agency trend sync --json`) and pick a numbered formula (`--formula F03` or `--market JP`); local `http://127.0.0.1:8000/data/formulas.json` wins when up, else hosted, else cache.
   - Run `muse7agency studio brief --spec-file <path> --mode frame_sequence_tts|hybrid_ai|programmatic --json` (default: `frame_sequence_tts`; `hybrid_ai` is legacy read-only; `--prompt "..."` for offline drafts). Fix `QA-01..QA-15` until `exit 0`.
2. **Greenlight Gate (1x Chat Confirmation)**:
   - Confirm hook, scenes, and asset mode once before spending budget. Skip if user asked "langsung render".
3. **`frame_sequence_tts` (Default) & `studio step`**:
   - **TTS-first timing**: generate narration audio first so video duration follows audio.
   - **Phase 1/2 (`HOST_SYSCALL_BATCH`, `<= 4` `media.generate_image` calls/batch)**: generate master anchor `S00` (`.webp`), then edit distinct pose/expression/mouth keyframes anchored on `$S00.snapshot_id` (1-hop continuity).
   - **Assemble locally**:
     `muse7agency studio frame-seq --keyframes k1.webp,k2.webp,k3.webp,k4.webp --audio voice.mp3 --out video.mp4 --fps 24 --subtitles-json '[...]' --json`
   - **`studio step`**: run `muse7agency studio step --episode <id> --json`. `programmatic` renders in one pass (`exit 0`). For `hybrid_ai` (legacy read-only), `step` pauses (`exit 10`), writes `host_syscall_batch.json`, and resumes via `resume_command` (`--reconcile-fallback`, `--mark-refused S0X`).
4. **Hard Bans & Exceptions**:
   - **Forbidden**: `media.generate_video`/Grok (`403 video_not_available`, 0 retry), CAPTCHA bypass, single-image Ken Burns/`zoompan` slideshows, `local_card` replacing UGC/Komik characters, Seedance as default (explicit user opt-in only), reviving `code_animation_render`.
   - **Exceptions**: `real_footage_remix` for real-world Remake, Clipper, and real-footage UGC without an AI host.
5. **Camera-Emotion Grammar & Prompt Export (`studio export-prompt`)**:
   - Pick 1 concrete move/scene from `assets/camera_grammars/camera_4axis.json` (avoid buzzwords; `QA-02` rejects vague adjectives).
   - External per-scene: `muse7agency studio export-prompt <id> --format external --json`
   - Single-clip 7-block (`0.1s` `[Dialogue Timeline]`, `<= 30s`): `muse7agency studio export-prompt <id> --format single-clip --framing faceless_topdown --product "<item>" --strict-cap --json`
6. **Fail-Closed QA, Delivery & `A5` Gate**:
   - Verify rendered MP4 before delivery: `max_volume > -30 dB` pre-`loudnorm`, `lufs > -60`, pose-swap boundary motion check (no frozen duplicate frames), and 6-tile contact sheet.
   - Present `~/workspace/your_files/<id>/<id>.mp4`, `<id>_sheet6.jpg`, and `publish_pack.md`. Wait for explicit `A5` human confirmation before external posting.

## Realistic UGC Playbook
- **Photo-Reverse-Prompt (8-point, EN, 350-450w)**: Person, hair/makeup, body/clothing, pose/action, camera, framing/scene, lighting/color, imperfections. Positive prose, end with `Final image in vertical 9:16 format.`. `"photorealistic"` triggers `QA-14` (`ai_disclosure='realistic_synthetic'`).
- **Anti-Drift Star Topology**: Regenerate drifted faces directly from `S00` (never from clip `N+1`). Chain only sequential prop states (`State A -> State B`).
- **Word-Anchored Edit & Memory**: Anchor overlays to spoken words, duck inhales (`~0.2s` fade-up), hold reveals `>= 2.5s`. After 2 clean videos promote to self-review; 1 rejection demotes. Save distilled rules only via `muse7agency mem-add --category ugc:rule:<slug> --content "..." --ttl-hours 720 --json`.
- **Character Turnaround (`/ugc adjustview`)**: S00-anchored multi-angle sheets (`assets/adjustview_catalog.json`, 108 views). `--pack starter` (12 views, 3x4) or `--pack all108` (27x4), `--category`, `--views AV003,AV049,AV108`, `--export-gallery`.
- **Growth & Pre-Screen**: `studio growth hook|compliance|triage --json`, `--strict-growth` on `studio lint`, sparse SFX (`bell_chime`), pre-screen via `/ugc testreview`, `studio growth evidence|experiment --json` (QA-SF01..11; never claim open-loop/hybrid/persona as algorithm law).
