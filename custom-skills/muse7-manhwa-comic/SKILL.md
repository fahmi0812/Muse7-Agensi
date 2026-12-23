---
name: muse7_manhwa_comic
description: Produksi animasi manhwa/manga/manhua bersuara vertikal (motion comic) dengan cast terkunci, gate G1-G6, dan pilihan mesin Full Muse, Mix Muse+ElevenLabs, atau Full ElevenLabs.
---

# Muse7 Manhwa Comic — Sistem Produksi Komik Bersuara

Pakai skill ini saat user ingin membuat animasi manhwa, manga, manhua,
webtoon, atau komik bersuara vertikal. Di awal (onboarding / pertama kali
jalur ini dipilih) WAJIB tanya dua hal:

1. **Jalur kreator**: UGC saja, animasi manhwa/manga saja, atau keduanya.
2. **Alat storyboard** (sumbu terpisah dari mesin): `muse` (bawaan,
   gratis), `elevenlabs` (kredit; quote dulu), atau `canva` (Canva AI:
   layout panel/contact sheet rapi untuk presentasi storyboard). Cek
   konektor Canva benar-benar terhubung sebelum menjanjikannya; bila
   tidak, tawarkan connect atau fallback Muse. Canva adalah alat
   storyboard, bukan panel final — konsistensi wajah cast lebih lemah
   dari referensi Muse/ElevenLabs. Generate Canva yang memakan
   kuota/plan berbayar wajib disebut sebelum jalan, seperti ElevenLabs.
3. **Mesin produksi** (sesuaikan dengan yang user punya):
   - `full_muse` — gambar bawaan Muse + suara bawaan Muse, render lokal.
     Tanpa kredit ElevenLabs. Cocok untuk mulai dan konsep.
   - `mix` — konsep/character sheet/ekspresi di Muse (gratis), panel final
     dan/atau suara di ElevenLabs. Keseimbangan biaya vs kualitas.
   - `full_elevenlabs` — panel dan suara semua di ElevenLabs per mode
     low/normal/high. Kualitas maksimum, kredit terukur.

## Aturan keras

- **Quote sebelum generate berbayar**: cakupan, komponen, mode, model,
  jumlah item/karakter, kredit per komponen, total, saldo total, remaining
  sebelum, estimasi remaining sesudah. Tunggu persetujuan user; perubahan
  cakupan/mode/model/jumlah = quote ulang. Laporkan selisih estimasi vs
  aktual (teramati: estimasi konektor bisa 2x biaya aktual).
- **Panel full-bleed portrait 9:16** (720x1280), digenerate satu per satu.
  Dilarang storyboard sheet dipotong dan panel kecil berbingkai blur.
  Di ElevenLabs, `aspect_ratio: "9:16"` WAJIB di parameter node
  (`model_parameters`), bukan hanya di prompt — default konektor 16:9.
- **Video AI default OFF** (text/image-to-video, lip-sync) kecuali user
  menghidupkan eksplisit. File video dirender lokal (FFmpeg) dari
  panel + suara + subtitle.
- **Efek suara menyatu di artwork**: 2-3 garis lengkung kecil dekat mulut
  tokoh yang bicara; tokoh diam bersih. Bukan overlay, bukan balon kata.
- **Subtitle vertikal profesional**: satu elemen lower-middle
  (y 770-960 pada 720x1280), bold putih outline hitam 38-46px, maks
  2 baris x 20-26 karakter, frasa demi frasa, tanpa bar hitam.
- **Pagar IP**: referensi gaya (mis. dark manhwa ala hunter) diambil
  bahasanya saja — garis, bayangan, warna aksen. Dilarang desain tokoh,
  kostum, monster, logo, dan komposisi khas karya orang.

## Standar cast & format longterm

- Cast inti 5 (tokoh utama, partner penanya, rival, mentor, maskot) dengan
  gambar solo + sheet 6 ekspresi + suara terkunci; pendukung berulang 6-8;
  tamu genre 1-2 per arc. Per episode 2-3 tokoh bicara.
- Satu warna aksen per tokoh, siluet dan aksesori motif tetap.
- Format season mikro: 12 episode x 40-60 detik, arc 3-4 episode.
  Movie = kompilasi/spesial setelah retensi season terbukti.
- Mesin cerita contoh teruji: satu keanehan menempel pada tokoh yang
  menyembunyikan sesuatu, duel dialog, tiap episode menjawab pertanyaan
  kecil dan membuka yang lebih besar, lega sebagian wajib.

## Alur gate v9.2 (Manual episode 1, Otonom berikutnya)

G1 brief/arah/judul/platform · G2 naskah/storyboard/quote/plafon
(quote dasar + cadangan take ulang 30%; di dalam plafon tidak quote ulang)
· G3 character sheet + panel uji · G4 suara/table-read (selalu didengar
user) · G5 panel/contact sheet · G6 final/terbit (selalu persetujuan user).
Suara sebelum panel; visual dikunci sebelum produksi massal; maks take
awal + 2 ulang per beat lalu eskalasi; invalidasi hash per aset/beat.
Auto-approve hanya G5 mode otonom bila QC lulus. Publikasi selalu user.

## Mode ElevenLabs per beat (bila mesin mix/full_elevenlabs)

- low: gambar GPT Image 2, suara `eleven_v4_turbo`
- normal: gambar GPT Image 2.5 Flare, suara `eleven_multilingual_v2`
- high: gambar GPT Image 2.5 Sunburst, suara `eleven_v4`
Pilih model dari observasi arena/benchmark resmi + ketersediaan nyata di
konektor, lalu estimasi kredit. Verifikasi nama model di workspace user
sebelum quote; jangan mengarang tarif.

## QC wajib

UGC review test (simulasi tipe penonton: mute/scroll, fans genre, fans
dialog, genre sebelah, skip-prone) + EGM review (blocker/major/nit) pada
konsep, cover (uji thumbnail 300/150/90px), dan video final. Iterasi satu
variabel per putaran.
