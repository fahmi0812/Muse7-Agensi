---
name: Muse7 EDL Clipper
domain: creator_studio
description: Score and extract 5D EDL vertical 9:16 Shorts from long-form videos in ~/workspace/ with media_qa verification and FactGate attestation.
---

# Muse7 EDL Clipper

Turn long-form recordings uploaded to `~/workspace/` into verified `9:16` (or `16:9`) Shorts delivered to `~/workspace/your_files/`.

## Workflow
1. **Locate Source & Optional Transcript**:
   - Accept a user video in `~/workspace/` and an optional `.srt`, `.vtt`, or `.json` transcript.
   - Transcript text is scrubbed against prompt injection (`QA-10`) before scoring. If no transcript is given, `edl_clipper` automatically runs low-memory audio-only `-vn` `silencedetect` speech-window scoring.
2. **Score & Extract (`studio clip`)**:
   - Preview candidates only: `muse7agency studio clip --source <video> [--transcript <file>] --top-k 3 --json`.
   - Extract, verify, and deliver:
     `muse7agency studio clip --source <video> [--transcript <file>] --extract --top-k 3 --aspect 9:16 --json`
   - Uses input-seek (`-ss` before `-i`), non-overlapping `IoU <= 0.40` 5D EDL selection (`hook_strength`, `self_containment`, `value_density`, `tension_turn`, `payoff_closure`), `180x320` blur-pyramid `pillarbox` (or `crop`), single-thread `x264` memory caps (`< 235 MiB` PGID RSS), and automatic `720p` step-down under low `MemAvailable`.
3. **Verify & Present**:
   - Prefer a hook with 0-3s visual motion (JP/KR zoom/push-in; AI contest shake; never static) and sparse SFX (`bell_chime`/diegetic, not whoosh/glitch/bass_drop). Do not force cut-on-beat.
   - Every clip passes `verify_rendered_video`, generates a 6-tile contact sheet, records a `media_verify` `FactGate` witness, and stages atomically into `~/workspace/your_files/<clip_slug>/`.
   - Distro stays draft-only via `/sosmed`; human approves and posts (A5).
4. **Light creative gates** (`muse7agency clip --json`): skip `/ugc reviewtest` (`not_applicable`; raw footage is not S00). Light `/egm brainstorm`: 2–3 opening text-hook/title angles. Light `/egm review`: trim dead air in 0–3s and strip AI-slop captions only. Do not over-polish or rewrite the speaker's raw delivery.
