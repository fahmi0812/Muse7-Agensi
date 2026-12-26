---
name: Muse7 Remake Viral
domain: creator_studio
description: Remake viral V2 from real footage remix, TrendRadar F01-F12, Stage C. Query: remake viral.
---

# Muse7 Remake Viral

Chat: `/remake`. Terminal: `muse7agency remake search|plan|produce|gates|status --json`.
Onboard Mode 3 skips character visual / S00. Langkah 2 = topik + footage. Langkah 3 = audio + platform.
Default produce = **real_footage_remix** (yt-dlp / Pexels / Pixabay / local MP4). Secondary = Seedance 2.6. Never Grok video. Never default Ken Burns "gambar bergerak".

**Anti-meta:** F01–F12 = bedah internal (`audience_visible=false`). V2 = video viral untuk audiens. Dilarang tutorial "bedah hook" kecuali `--allow-meta-content`. `EGM-META` blocks meta V2. Examples: `sketsa anak kost`, `review kopi susu`.

## Visual-Beat Relevance
Each V2 beat carries `visual_anchors` from `preserve_core` + script (e.g. `empty_bowl`). Match clips by filename/title/tags/`--clip-map`. Unmatched footage = `REMAKE-VISUAL-MISMATCH` (fail-closed) unless `--allow-unmatched-broll`. Do not dump unrelated Wikimedia Commons clips when `PEXELS_API_KEY`/`PIXABAY_API_KEY` are unset. Ask for matching local/`yt-dlp` footage, stock keys, or Seedance 2.6.

## Alur
1. **Cari sumber**: TrendRadar, URL/file, opsional Monid. `MONID_API_KEY` kosong = `skipped`.
2. **Kunci `preserve_core`** (1–2 elemen sakral, do-not-cut). `--preserve-core`.
3. **`/egm brainstorm`**: 3 sudut V2 penonton, 0 kritik.
4. **Produce V2**: `muse7agency remake produce --source-video <mp4> --json` (repeatable). Multi-clip round-robin; no 4-beat collapse to 1 clip. Dynamic role pacing (not 3.5s slabs). ASS/SSA 9:16 safe-zone text (wrap <=24 chars). Per-clip loudnorm + 80ms fades + room-tone bed. Mixed sources: recommend `--voiceover` ducking or `--bgm`. Stage C: no whoosh/glitch/bass_drop, no cut-on-beat.
5. **`/egm review`**: slop, opening statis, payoff kacau, salinan, meta, visual mismatch, slideshow statis kecuali `--allow-static-slideshow`.
6. **`/ugc reviewtest`** hanya `uses_s00_assets=True`.
7. `video_qa` + FactGate: fail mid/tail silence >=1.5s, loudness cliffs, clip collapse. Draft `/sosmed` (A5).
