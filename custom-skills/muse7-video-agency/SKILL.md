---
name: Muse7 Video Agency
domain: creator_studio
description: Orchestrate end-to-end Shorts and MP4 video production via muse7agency studio brief, S00 HOST_SYSCALL_BATCH, FFmpeg render, and verified delivery.
---

# Muse7 Video Agency

Produce verified `.mp4` videos (`9:16` Shorts or `16:9` landscape), 6-tile contact sheets, and `publish_pack.md` inside `/home/hatch` using `muse7agency studio`.

## Workflow
1. **Author Structured Brief (`--spec-file`)**:
   - Write a JSON spec with `title`, `language` (`id` or `en`), `aspect_ratio`, `style_preset`, `character_preset`, `brief_6slot` (`hook_tension`, `audience_stakes`, `core_twist`, `proof_evidence`, `payoff_loop`), and `scenes` (`narration`, `visual_prompt`, `card_headline`, `card_subtext`, `duration_sec`).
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
