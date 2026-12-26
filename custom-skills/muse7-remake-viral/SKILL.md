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

## Alur
1. **Cari sumber**: TrendRadar, URL/file, opsional Monid. `MONID_API_KEY` kosong = `skipped`.
2. **Kunci `preserve_core`** (1–2 elemen sakral, do-not-cut). `--preserve-core`.
3. **`/egm brainstorm`**: 3 sudut V2 penonton, 0 kritik.
4. **Produce V2**: `muse7agency remake produce --source-video <mp4> --json` (atau `--url`, `--footage-dir`, stock keys). FFmpeg scene-slice 1.5–3.5s, skor gerak `tblend` YAVG, rakit 9:16. Stage C: trim dead air 0–3s, push-in 1.00→1.06 hanya jika opening statis, hook 1 baris, subtitle, tanpa whoosh/glitch/bass_drop, tanpa cut-on-beat.
5. **`/egm review`**: slop, opening statis, payoff kacau, salinan, meta, plus blokir slideshow statis kecuali `--allow-static-slideshow`.
6. **`/ugc reviewtest`** hanya `uses_s00_assets=True`.
7. `verify_rendered_video` + contact sheet + FactGate. Draft `/sosmed` saja (A5).

```bash
muse7agency remake produce --source-video ~/workspace/footage/src.mp4 --json
```
