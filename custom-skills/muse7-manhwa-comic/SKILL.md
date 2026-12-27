---
name: muse7_manhwa_comic
description: Komik bersuara vertikal, cast terkunci, gate G1-G6, mesin Full Muse/Mix/Full ElevenLabs.
---

# Muse7 Manhwa Comic — Produksi Komik Bersuara

Chat: `/komik setup` sesi baru, `/komik new "Judul"` judul baru (banyak judul), `/komik list`. Terminal: `muse7agency komik setup|new|list`. Pakai skill ini untuk animasi manhwa, manga, manhua, webtoon, atau komik bersuara vertikal. Onboard Langkah 1: 1. UGC, 2. Komik Bersuara, 3. Remake Viral, 4. Clipper. Mode 3/4 jangan tanya visual karakter/S00. Jika Komik:

1. **Visual** (Langkah 2): `anime` / `photorealistic_fictional` / `self_photo` + S00.
2. **Alat storyboard** (Langkah 3, terpisah dari mesin): `muse` (bawaan, gratis), `elevenlabs` (kredit; quote dulu), atau `canva` (layout panel/contact sheet). Cek konektor Canva sebelum menjanjikan; jika tidak ada, tawarkan connect atau fallback Muse. Canva = storyboard, bukan panel final. Generate Canva berbayar wajib disebut dulu.
3. **Mesin** (Langkah 3): `full_muse` (gambar+suara Muse, render lokal, 0 kredit ElevenLabs); `mix` (konsep/sheet di Muse, panel/suara final di ElevenLabs); `full_elevenlabs` (semua di ElevenLabs per mode low/normal/high).

## Aturan keras

- **Quote sebelum generate berbayar**: cakupan, komponen, mode, model, jumlah, kredit, total, saldo sebelum/sesudah. Tunggu setuju; ubah cakupan = quote ulang. Laporkan selisih estimasi vs aktual (bisa 2x).
- **Panel full-bleed 9:16** (720x1280) satu per satu; dilarang sheet dipotong/panel berbingkai blur. ElevenLabs wajib `aspect_ratio: "9:16"` di `model_parameters`.
- **Render default `frame_sequence_tts` + `tts` audio**: keyframe pose/ekspresi + TTS Indonesia + FFmpeg lokal. Dilarang `hybrid_ai` zoompan/Ken Burns, dilarang `local_card` mengganti tokoh. **Video AI default OFF** kecuali user aktifkan eksplisit.
- **SFX menyatu di artwork**: 2-3 garis lengkung dekat mulut bicara; tokoh diam bersih (bukan overlay/balon kata).
- **Subtitle**: lower-middle (y 770-960), bold putih outline hitam 38-46px, maks 2 baris x 20-26 kar, tanpa bar hitam.
- **Pagar IP**: gaya saja (garis, bayangan, aksen); dilarang salin tokoh, kostum, monster, logo, komposisi.

## Cast & format

Cast inti 5 + solo + sheet 6 ekspresi + suara terkunci; pendukung 6-8; tamu 1-2/arc. Per episode 2-3 bicara. Satu aksen warna/siluet/aksesori tetap. Season mikro: 12x40-60 dtk, arc 3-4. Movie = kompilasi pasca retensi terbukti. Cerita: keanehan pada tokoh yang bersembunyi, duel dialog, tiap ep jawab satu pertanyaan & buka yang lebih besar.

## Gate v9.2 (Manual ep.1, Otonom berikutnya)

G1 brief/judul/platform · G2 naskah/storyboard/quote/plafon (+30% retake) · G3 sheet+panel uji · G4 suara/table-read · G5 panel/contact sheet · G6 final/terbit (user). Suara sebelum panel; visual dikunci sebelum massal; maks take awal+2 ulang/beat; invalidasi hash. Auto-approve hanya G5 otonom bila QC lulus. Publish selalu user.

## ElevenLabs per beat (mix/full_elevenlabs)

- low: GPT Image 2, `eleven_v4_turbo` · normal: GPT Image 2.5 Flare, `eleven_multilingual_v2` · high: GPT Image 2.5 Sunburst, `eleven_v4`. Verifikasi nama model & tarif di workspace sebelum quote.

## QC

UGC review test (mute/scroll, fans genre, dialog, sebelah, skip-prone) + EGM review (blocker/major/nit) pada konsep, cover (300/150/90px), dan video final. Iterasi 1 variabel/putaran.

## Plan studio (studio/comic_plan.py)

Menu: Lanjutkan / Buat baru (1. UGC, 2. Komik Bersuara). Alur: fondasi (genre, penonton, bahasa, 9:16) -> judul (10 teks, 3 cover) -> grafis: 17 studio, WAJIB 10 foto key visual satu-satu (Pakai/Coba lain/Campur), desain TV cel-shading datar (tanpa glossy/gacha AI) -> dunia (bernomor) -> story bible -> karakter 3/5/8/custom SATU PER SATU + sheet lokasi -> storyboard 12 hal satu-satu -> season 12 + mesin + estimasi kredit (288 hal) -> SFX bernomor: 1 lokal, 2 ElevenLabs (quote), 3 bank gratis (Pixabay/Mixkit/Sonniss/Freesound CC0-BY/YT Audio), 4 mix (default 1+3) -> pilot 3 hal -> produksi (24 hal, 90 dtk; opening/recap/preview <=15 dtk; dialog 140-160 kata; SFX+ambience wajib) -> rilis (MP4+SRT, lisensi, label AI) -> Manual/Otonom (`/ugc reviewtest` avg>=7 hook>=7 + `/egm review` 0 blocker major<=2; rem kredit, maks 2 revisi). Lanjutan S2/OVA/Movie. Tanpa ZIP.
