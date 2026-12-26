---
name: Muse7 Remake Viral
domain: creator_studio
description: Remake viral V2 via TrendRadar F01-F12, Stage C, EGM and UGC gates. Query: remake viral.
---

# Muse7 Remake Viral

Chat: `/remake`. Terminal: `muse7agency remake search|plan|gates|status --json`.
Bedah sumber viral, pinjam kerangka (hook, pacing, visual beat), tulis V2 asli.
Dilarang menyalin shot, naskah, audio, atau wajah.

## Alur
1. **Cari sumber**: TrendRadar lokal/hosted (`studio/trend.py`), URL/file manual, opsional Monid Free Social (`https://api.monid.ai/v1/run`, provider `sft`). `MONID_API_KEY` kosong = `skipped`, fallback TrendRadar + tautan manual. Jangan echo kuncinya.
2. **Rencana V2**: cocokkan `F01`–`F12`. Stage C 569 video: gerak 0–3s (`zoom/push-in` JP/KR, `shake` lomba AI; jangan statis); SFX hemat (`bell_chime`/diegetik; hindari `whoosh`/`glitch`/`bass_drop`); jangan paksa cut-on-beat.
3. **Gate gagal-tertutup** sebelum kirim:
   - `/egm review full critic` — 0 Blocker, major `<= 2`, anti-slop
   - `/ugc reviewtest` — QC S00 jika aset karakter/produk dipakai
   - FFmpeg mastering + `video_qa.py` PASS

```bash
muse7agency remake search --query "hook produk" --json
muse7agency remake plan --query "hook produk" --formula F03 --json
muse7agency remake gates --json
```
