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

- **Quote sebelum generate berbayar**: cakupan, komponen, mode, model, jumlah, kredit per komponen, total, saldo, remaining sebelum/sesudah. Tunggu persetujuan; perubahan cakupan = quote ulang. Laporkan selisih estimasi vs aktual (estimasi konektor bisa 2x).
- **Panel full-bleed 9:16** (720x1280), satu per satu. Dilarang sheet dipotong atau panel kecil berbingkai blur. Di ElevenLabs, `aspect_ratio: "9:16"` WAJIB di `model_parameters`.
- **Video AI default OFF** kecuali user menghidupkan eksplisit. Video dirender lokal (FFmpeg) dari panel+suara+subtitle.
- **SFX menyatu di artwork**: 2-3 garis lengkung dekat mulut yang bicara; tokoh diam bersih. Bukan overlay/balon kata.
- **Subtitle**: satu elemen lower-middle (y 770-960), bold putih outline hitam 38-46px, maks 2 baris x 20-26 karakter, tanpa bar hitam.
- **Pagar IP**: ambil bahasa gaya saja (garis, bayangan, aksen). Dilarang desain tokoh, kostum, monster, logo, komposisi karya orang.

## Cast & format

Cast inti 5 (utama, partner, rival, mentor, maskot) + solo + sheet 6 ekspresi + suara terkunci; pendukung 6-8; tamu 1-2 per arc. Per episode 2-3 tokoh bicara. Satu aksen warna, siluet, aksesori tetap. Season mikro: 12 episode x 40-60 dtk, arc 3-4. Movie = kompilasi setelah retensi terbukti. Mesin cerita: keanehan menempel pada tokoh yang menyembunyikan sesuatu, duel dialog, tiap episode menjawab pertanyaan kecil dan membuka yang lebih besar.

## Gate v9.2 (Manual ep.1, Otonom berikutnya)

G1 brief/judul/platform · G2 naskah/storyboard/quote/plafon (cadangan take ulang 30%) · G3 sheet+panel uji · G4 suara/table-read (user dengar) · G5 panel/contact sheet · G6 final/terbit (persetujuan user). Suara sebelum panel; visual dikunci sebelum massal; maks take awal+2 ulang per beat; invalidasi hash per aset. Auto-approve hanya G5 otonom bila QC lulus. Publikasi selalu user.

## ElevenLabs per beat (mix/full_elevenlabs)

- low: GPT Image 2, suara `eleven_v4_turbo`
- normal: GPT Image 2.5 Flare, suara `eleven_multilingual_v2`
- high: GPT Image 2.5 Sunburst, suara `eleven_v4`
Pilih model dari observasi arena + ketersediaan konektor. Verifikasi nama model di workspace sebelum quote; jangan mengarang tarif.

## QC

UGC review test (mute/scroll, fans genre, fans dialog, genre sebelah, skip-prone) + EGM review (blocker/major/nit) pada konsep, cover (thumbnail 300/150/90px), dan video final. Iterasi satu variabel per putaran.

## Plan studio (studio/comic_plan.py)

Menu: Lanjutkan / Buat baru (1. UGC, 2. Komik Bersuara). Alur: fondasi (genre, penonton, bahasa, 9:16 default) -> judul (10 teks, cover 3 favorit) -> grafis studio: katalog 17 studio, WAJIB 10 foto key visual satu-satu (bukan daftar teks/grid), tombol Pakai ini/Coba yang lain/Campur; gaya = desain produksi anime TV (cel shading datar, kostum sederhana, background painted; dilarang splash art AI glossy/gacha) -> pilih dunia (opsi bernomor, kunci dulu) -> story bible -> karakter 3/5/8/custom -> buat karakter SATU PER SATU (dilarang cast sekaligus) + sheet lokasi -> storyboard 12 halaman satu-satu SEBELUM expand/suara/render -> season 12 + mesin + estimasi kredit (288 halaman) -> sumber SFX bernomor: 1 lokal, 2 ElevenLabs (quote), 3 free internet (cek lisensi), 4 mix (sebut nomor, default mix 1+3) -> pilot 3 halaman -> produksi (24 hal, 90 dtk; opening/recap/preview maks 15 dtk; dialog 140-160 kata; SFX+ambience wajib per beat). Bank SFX gratis: Pixabay & Mixkit (komersial, jangan jual file mentah), Sonniss GDC, Freesound (CC0/CC BY saja), YouTube Audio Library. Urutan mix: library lokal -> bank berlisensi -> sintesis -> ElevenLabs quote. Lalu rilis (opening/ending, recap, preview, thumbnail, caption, MP4+SRT; lisensi + label AI) -> Manual/Otonom. Otonom wajib `/ugc reviewtest` (rata-rata>=7, hook>=7) + `/egm brainstorm` + `/egm review full critic` (0 blocker, major<=2); rem kredit, maks 2 revisi. Lanjutan Season 2/OVA/Movie. UGC: platform, durasi, audiens, CTA, 3 hook, label AI/iklan. Hasil file langsung, tanpa ZIP.
