---
name: Muse7 Remake Viral
domain: creator_studio
description: Remake viral V2 from dissected source, F01-F12, Stage C. Query: remake viral.
---

# Muse7 Remake Viral

Chat: `/remake`. Terminal: `muse7agency remake search|dissect|plan|produce|gates|status --json`.
Onboard Mode 3 skips S00. Langkah 2 = topik + sumber + fidelity (`concept_1to1` default | `loose_formula`). Langkah 3 = audio + platform.

**Dissect first (fail-closed):** `remake dissect --source-video <mp4|url> --json`. Writes contact sheet + `source_visual_spec.json`. Caption/bio is not FACT. Plan/produce/gates HARD FAIL `REMAKE-SOURCE-UNVERIFIED` unless `--allow-unverified-source` (stamps WARN/BLOCKED, never PASS).

**Fidelity:** `concept_1to1` keeps lens/mood/overlay/audio vibe; change subject/language only. `loose_formula` borrows F01–F12 skeleton.

**Route:** stylized/fisheye/2D overlay/`concept_1to1` meme → `frame_sequence_tts` (S00-anchored pose keyframes + TTS audio, aliases: `frame_foto`, `cel_animation`, `flipbook`, zero AI video credits). Seedance is explicit user opt-in only (`user_opt_in=True`). Hard-block stock mashup (`REMAKE-ROUTE-MISMATCH`) unless `--force-stock-remix`. Real-world → `real_footage_remix`. Never Grok video. Ken Burns single-image slideshow stays blocked.

**Anti-meta:** F01–F12 internal (`audience_visible=false`). V2 is the audience video. `EGM-META` blocks tutorial V2 unless `--allow-meta-content`. Examples: `sketsa anak kost`, `review kopi susu`.

**QA:** Visual anchors from `source_visual_spec` (not `cat`/`video` alone). Wikimedia fail-closed (`REMAKE-WIKIMEDIA-BLOCKED`; `--allow-wikimedia-broll`). Full-bleed 9:16 crop; `QA-LETTERBOX-DETECTED` unless `--allow-letterbox`. Unmatched beats = `REMAKE-VISUAL-MISMATCH`. Multi-clip round-robin, ASS safe-zone, loudnorm + room-tone. Draft `/sosmed` (A5).
