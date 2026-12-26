---
name: Creative Code-Motion Pipeline
domain: creative_motion
description: Build programmatic motion-graphics videos via muse7agency studio brief, FFmpeg micro-renderer, and 6-platform publish_pack.md.
---

# Creative Code-Motion Pipeline

Produce deterministic `.mp4` from code. Prefer `code_animation_render` (zero AI video credits). Never Grok GenerateVideo.

## Production (`code-anim`)
1. `muse7agency code-anim --engine kinetic_meme_2d|pixel_sim_explainer|threejs_retro_3d --aspect 9:16|1:1 --duration 5 --json`
2. Optional `--spec-file scene.json` (cues, `words` whisper JSON, `fisheye_strength`, palette, `subject_image`, `mesh_url` `.glb` `_unlit`/`_nofog`). `--dry-run` writes HTML + FFmpeg cmd.
3. Headless Chrome steps `window.__renderFrame(frame, fps)`; FFmpeg muxes H.264 `yuv420p` + AAC. Missing Chrome: set `MUSE7_CHROME`.
4. Mode 3: `remake produce --route code_animation_render --engine <id>`. Recommended on `animation_2d_3d` or engine tokens. Stylized-meme 1:1 still Seedance unless `--route` override.

## Fallback (no browser)
`studio brief --mode programmatic` then `studio step`. `motion-plan --engine <id>` prints the `code-anim` command. Verify `yuv420p` +faststart via `studio verify-media`.
