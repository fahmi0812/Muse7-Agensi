---
name: media-creative-qa
domain: media_motion
description: Run fail-closed ffprobe/ffmpeg media QA, faststart moov checks, loudness/black/freeze detection, and 6-tile contact sheets.
---

# Media Creative QA Skill

Inspect rendered `.mp4` and audio streams with fail-closed `muse7agency studio verify-media` and `muse7agency media-qa`.

## Guidelines
- Verify `ffprobe` / `ffmpeg` availability and enforce local `file,pipe` protocol whitelisting.
- Reject missing/0-byte files, non-faststart (`moov` after `mdat`) MP4s, A/V drift `> 0.15s`, black windows `>= 0.5s`, frozen windows `>= 1.8s`, and out-of-band LUFS/true-peak levels.
- Always generate a 6-tile contact sheet (`_sheet6.jpg`) and use `-threads 1` to keep RSS well below `235 MiB`.
