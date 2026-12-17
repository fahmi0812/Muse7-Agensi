---
name: Creative Code-Motion Pipeline
domain: creative_motion
description: Build headless programmatic motion-graphics videos via muse7agency studio brief, FFmpeg micro-renderer, and 6-platform publish_pack.md.
---

# Creative Code-Motion Pipeline

Create deterministic motion-graphics `.mp4` videos and 6-platform distribution packs on headless `/home/hatch` VMs with zero browser or X11 dependencies.

## Execution Steps
1. Compile a programmatic brief via `muse7agency studio brief --mode programmatic` (`--spec-file` or `--prompt`, `--style`, `--aspect 9:16|16:9`, `--duration`).
2. Advance rendering via `muse7agency studio step --episode <id> --json` (uses `assets/` presets, `camera_4axis.json` 2D motion, `-23 LUFS` `lavfi_ambient` or `-16 LUFS` speech audio, and 2-tier `.ass`/`drawtext`/`PIL` captions).
3. Verify output streams (`-pix_fmt yuv420p`, BT.709 `tv`, `+faststart`) via fail-closed `muse7agency studio verify-media` and deliver `publish_pack.md` across YouTube Shorts, TikTok, Instagram Reels, Facebook Reels, X, and LinkedIn to `~/workspace/your_files/`.
4. Use `muse7agency motion-plan` when an SVG `window.seekTo(t)` preview storyboard is requested.
