---
name: Muse7 EDL Clipper
domain: creator_studio
description: Score and extract 5D EDL vertical 9:16 Shorts from long-form videos in ~/workspace/ with media_qa verification and FactGate attestation.
---

# Muse7 EDL Clipper

Turn long-form recordings uploaded to `~/workspace/` into verified `9:16` (or `16:9`) Shorts delivered to `~/workspace/your_files/`. Onboard Mode 4 skips character visual / S00: Langkah 2 is the long video source; Langkah 3 is draft-only distro + Stage C packaging (`--no-packaging` opt-out).

## Workflow
1. **Locate Source & Optional Transcript**:
   - Accept a user video in `~/workspace/` and an optional `.srt`, `.vtt`, or `.json` transcript.
   - Transcript text is scrubbed against prompt injection (`QA-10`) before scoring. If no transcript is given, `edl_clipper` automatically runs low-memory audio-only `-vn` `silencedetect` speech-window scoring.
2. **Score & Extract (`studio clip`)**:
   - Preview: `muse7agency studio clip --source <video> [--transcript <file>] --top-k 3 --json`.
   - Extract: `muse7agency studio clip --source <video> [--transcript <file>] --extract --top-k 3 --aspect 9:16 --json`
   - Input-seek (`-ss` before `-i`), `IoU <= 0.40` 5D EDL (`hook_strength`, `self_containment`, `value_density`, `tension_turn`, `payoff_closure`), `180x320` blur-pyramid `pillarbox` (or `crop`), single-thread `x264` (`< 235 MiB` PGID RSS), automatic `720p` step-down.
3. **TrendRadar Stage C packaging** (default on; opt out with `--no-packaging`):
   - Trim leading 0–3s dead air (`--no-trim-dead-air` to keep it). Preserve min duration.
   - If opening 0–3s is visually static (tripod/talking-head/screen), apply subtle `1.00x→1.06x` push-in. Dynamic openings stay unzoomed (`--no-push-in` to skip).
   - Burn a 1-line hook (0–3s, upper third, from excerpt or `--hook-text`) plus punchy transcript subs. Skip text if `drawtext`/fonts missing (`--no-hook-overlay` / `--no-subtitles`).
   - Natural audio. Never cut-on-beat, never `whoosh`/`glitch`/`bass_drop`. Optional `--sfx bell_chime` only when asked.
4. **Verify & Present**:
   - `verify_rendered_video`, 6-tile contact sheet, `media_verify` FactGate witness, atomic stage to `~/workspace/your_files/<clip_slug>/`.
   - Distro stays draft-only via `/sosmed`; human approves and posts (A5).
5. **Light creative gates** (`muse7agency clip --json`): skip `/ugc reviewtest` (`not_applicable`; raw footage is not S00). Light `/egm brainstorm`: 2–3 opening text-hook/title angles. Light `/egm review`: trim dead air in 0–3s and strip AI-slop captions only. Do not over-polish or rewrite the speaker's raw delivery.
