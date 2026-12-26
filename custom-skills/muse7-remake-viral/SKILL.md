---
name: Muse7 Remake Viral
domain: creator_studio
description: Remake viral V2 via TrendRadar F01-F12, Stage C, EGM and UGC gates. Query: remake viral.
---

# Muse7 Remake Viral

Chat: `/remake`. Terminal: `muse7agency remake search|plan|gates|status --json`.
Pinjam kerangka sumber viral di belakang layar, tulis V2 asli untuk penonton.

**Anti-meta:** TrendRadar F01–F12 = bedah internal, bukan naskah. V2 = video viral untuk audiens (sketsa, demo produk, cerita, visual short), kategori/energi sama dengan sumber. Dilarang tutorial "bedah hook", "kenapa video ini viral", "cara bikin konten viral", kecuali pengguna minta edukasi kreator (`--allow-meta-content`).
Dilarang menyalin shot, naskah, audio, atau wajah.

## Alur
1. **Cari sumber**: TrendRadar lokal/hosted (`studio/trend.py`), URL/file manual, opsional Monid Free Social (`https://api.monid.ai/v1/run`, provider `sft`). `MONID_API_KEY` kosong = `skipped`, fallback TrendRadar + tautan manual. Jangan echo kuncinya.
2. **Bedah internal + kunci `preserve_core` (Jiwa Viral)** sebelum brainstorm/kritik: 1–2 elemen sakral (timing komedi, twist detik 2, energi mentah). Do-not-cut di semua gate. `--preserve-core`. Rumus F01–F12 tetap di `borrow` / `internal_blueprint` (`audience_visible: false`).
3. **`/egm brainstorm`**: divergen dulu, 0 kritik. 3 sudut V2 *untuk penonton* yang menjaga `preserve_core`. Bukan sudut "analisis hook".
4. **Rencana V2 penonton**: judul/hook/naskah dari topik nyata. Stage C 569 video: gerak 0–3s (`zoom/push-in` JP/KR, `shake` lomba AI; jangan statis); SFX hemat (`bell_chime`/diegetik; hindari `whoosh`/`glitch`/`bass_drop`); jangan paksa cut-on-beat.
5. **`/egm review` execution-only**: slop AI, opening 0–3s statis, payoff kacau, salinan mentah, plus `EGM-META` (blokir naskah meta). Dilarang merapikan/memotong `preserve_core` biar "aman" atau "textbook".
6. **`/ugc reviewtest`** HANYA jika `uses_s00_assets=True`. Jika False (faceless/motion/diagram): `skipped` `not_applicable`, tidak memblokir.
7. FFmpeg mastering + `video_qa.py` PASS.

```bash
muse7agency remake search --query "sketsa anak kost" --json
muse7agency remake plan --query "review kopi susu" --formula F03 --preserve-core "timing komedi" --json
muse7agency remake gates --json
```
