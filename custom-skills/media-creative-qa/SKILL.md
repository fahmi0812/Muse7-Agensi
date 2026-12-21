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

## UGC & Affiliate Pre-Post QC (`studio qc`)
Run the deterministic validator `muse7agency studio qc --manifest <qc.json> --json` (and optional `--qc-manifest <qc.json>` on `studio deliver`) for requests such as:
- "cek video ini siap posting belum"
- "bedah AI slop video"
- "QC overlay/subtitle/layout video UGC"
- "repair video affiliate"
- pre-delivery gate for UGC/affiliate videos

Always invoke the validator instead of eyeballing claims/layout. Never label output `"final"` or `"siap posting"` unless `qc_status == "READY_TO_POST"`. Report `ocr_status: "UNAVAILABLE"` and `visual_text_verified: false` honestly whenever Tesseract is missing; require contact-sheet inspection or explicit `--confirm-manual-visual` before clearing that limitation.

## Product Anatomy QC (`--product-ref` / `--require-product-ref`)
Pass `--product-ref <ref.json>` (or `--require-product-ref` on `studio qc`, and optional `--product-ref` alongside `--qc-manifest` on `studio deliver`) to verify packaging geometry, applicator count/placement, finish/color, required labels, and cross-shot continuity against official product images.
- Missing or invalid official references return `NEEDS_PRODUCT_REFERENCE` and block `READY_TO_POST`.
- Anatomy failures emit `FAIL_PRODUCT_ANATOMY`, `FAIL_PRODUCT_LABEL`, `FAIL_PRODUCT_COLOR`, `FAIL_PRODUCT_CONTINUITY`, `OVERLAY_PRODUCT_CLIPPING`, or `PRODUCT_ANATOMY_UNINSPECTED` (not waivable by `--confirm-manual-visual`).
- When `generator_failures >= 2`, `escalate_to_compositing` becomes `true`: stop retrying AI generation and switch to a clean official product photo with compositing.
