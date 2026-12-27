<p align="center">
  <img src="logo/logorawmuse7agency.png" alt="Muse7-Agency" width="460" />
</p>

<h1 align="center">Muse7-Agency</h1>

<p align="center">
  Asisten kreator dan mesin produksi untuk UGC, komik bersuara, remake viral, clipper sosmed, video FFmpeg, dan draft 7 platform sosial.
</p>

Muse7-Agency berjalan di server Linux kecil memakai pustaka bawaan Python 3.12+, SQLite, FFmpeg, dan Bash pada CPU. Repo ini membawa 26 skill di `custom-skills/`. Skema SQLite saat ini `v3` (`17` tabel + `2` indeks FTS5).

Berkas sementara ditaruh di `~/.muse7/tmp`. Hasil yang lolos pemeriksaan teknis disimpan ke `~/workspace/your_files/`. Skill repo disalin ke `~/workspace/custom-skills/` saat `--wire-home`, `muse7update`, atau `doctor --fix`.

## Pasang dan perbarui lewat chat Muse AI

Salin salah satu prompt di bawah ini, lalu tempel ke chat Muse AI.

### Prompt Install

```text
Pasang Muse7-Agency dari https://github.com/fahmi0812/Muse7-Agensi.git di mesin ini:

1. Siapkan environment bersih. Tulis berkas sementara hanya ke ~/.muse7/tmp:
   unset MUSE7_HOME
   export MUSE7_DATA_DIR="$HOME/.muse7" TMPDIR="$HOME/.muse7/tmp" PATH="$HOME/.local/bin:$PATH"
   mkdir -p "$TMPDIR"
2. Clone ke "$HOME/Muse7-Agency", jalankan simulasi lalu pasang:
   git clone https://github.com/fahmi0812/Muse7-Agensi.git "$HOME/Muse7-Agency"
   bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --dry-run --wire-home
   bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --wire-home
   --wire-home memasang shim muse7agency dan muse7update, menulis blok profil home, dan menyalin 26 skill repo ke "$HOME/workspace/custom-skills/". Skill yang hanya ada di workspace pengguna tetap utuh.
3. Cek kesehatan sistem, skill workspace, dan tes:
   muse7agency doctor --fix --json
   python3 -W error::ResourceWarning -m unittest discover -s "$HOME/Muse7-Agency/tests"
   doctor --fix mengadopsi skill repo yang sudah ada di workspace tetapi belum tercatat di ~/.muse7/workspace_skills_manifest.json. Jika salinan workspace berbeda, cadangan ditulis dulu ke ~/.muse7/backups/workspace_skills_*/.
   Pastikan laporan doctor memuat checks.workspace_skills dengan unmanaged_bundled kosong.
4. Verifikasi menu 7 platform:
   muse7agency sosmed --json
   platforms harus berisi instagram, tiktok, youtube, x, threads, linkedin, facebook. Alias youtube_shorts dipetakan ke youtube.
5. Jika crontab tersedia, pasang jadwal pembersihan berkala sesuai docs/ARCHITECTURE.md. Laporkan commit terpasang, status doctor, hasil tes, dan daftar platforms.
6. Jalankan muse7agency onboard --check --json.
   Jika status NEW atau LEGACY_DETECTED, mulai panduan 3 langkah di chat dari langkah 1.
   Langkah 1: pilih satu mode: 1. UGC, 2. Komik Bersuara, 3. Remake Viral, 4. Clipper dan Distro Sosmed.
   Langkah 2 dan 3 HARUS cabang sesuai mode. Jangan pakai skrip linear visual karakter untuk semua mode.
   Mode 1 UGC — default `frame_sequence_tts` + audio `tts` bila pakai host AI. Langkah 2: visual host (`Anime / stylized`, `Photorealistic fictional`, `Self-photo`, atau `Real-footage produk tanpa host AI`) + S00 hanya jika pakai karakter AI. Langkah 3: produk/penawaran/CTA, niche, platform (TikTok / IG Reels / YT Shorts / X).
   Mode 2 Komik Bersuara — default `frame_sequence_tts` + audio `tts`. Langkah 2: visual karakter (`Anime / stylized`, `Photorealistic fictional`, `Self-photo`) + S00. Langkah 3: genre/topik, gaya suara/dubbing, platform, plus mesin full_muse/mix/full_elevenlabs.
   Mode 3 Remake Viral — `real_footage_remix` untuk footage dunia nyata; stylized/anime/`concept_1to1` default ke `frame_sequence_tts` + audio `tts` (S00-anchored pose keyframes). JANGAN tanya visual karakter atau S00 untuk `real_footage_remix`. Langkah 2: topik/niche dan sumber footage (link YouTube/TikTok/X via yt-dlp, file lokal, atau B-roll Pexels/Pixabay; Seedance hanya opt-in eksplisit user). Langkah 3: gaya audio (audio asli, voiceover+ducking, atau subtitle saja) dan platform.
   Mode 4 Clipper dan Distro Sosmed — JANGAN tanya visual karakter atau S00. Langkah 2: sumber video panjang (YouTube/podcast/livestream atau file lokal) dan jumlah/durasi klip. Langkah 3: platform distribusi (draft-only, tidak auto-upload) dan packaging (default TrendRadar Stage C; `--no-packaging` untuk opt-out).
   Contoh render default berbasis foto (`frame_sequence_tts`):
   muse7agency studio frame-seq --keyframes k1.webp,k2.webp,k3.webp,k4.webp --audio voice.mp3 --out video.mp4 --duration 5 --fps 24 --cadence speech_022 --subtitles-json '[...]' --json
   (Gunakan `--swap-interval <detik>` bila ingin interval ganti pose kustom di luar preset `--cadence`.)
   Larangan keras: dilarang `generate_video`/Grok (`403` 0 retry), dilarang Seedance sebagai default, dilarang slideshow Ken Burns/`zoompan` satu gambar, dilarang `local_card` mengganti karakter UGC/Komik, dilarang menghidupkan `code_animation_render`, dilarang bypass CAPTCHA, wajib `A5` sebelum posting. Pengecualian: `real_footage_remix` (Remake dunia nyata), Clipper, dan UGC real-footage tanpa host AI.
   Tawarkan pakai data lama atau pulihkan dari file backup.
   Jika status COMPLETED atau DEFERRED, tampilkan ringkasan 1 baris. Setup tidak dibuka ulang.
7. Opsional TrendRadar lokal (lewati jika tidak diminta). Tutorial kunci: custom-skills/muse7-trend-research/SKILL.md.
   Jika ~/TrendRadar sudah ada: git -C "$HOME/TrendRadar" pull. Jika belum: git clone https://github.com/fahmi0812/TrendRadar.git "$HOME/TrendRadar".
   python3 -m venv "$HOME/TrendRadar/.venv" && "$HOME/TrendRadar/.venv/bin/pip" install -r "$HOME/TrendRadar/requirements.txt"
   Tanya kunci satu per satu (kosong = skip adapter itu; jangan pernah echo nilai): YOUTUBE_API_KEY, APIFY_TOKEN, KEENABLE_API_KEY, TREND_RADAR_ADMIN_TOKEN (jika kosong: openssl rand -hex 32; tulis juga sebagai ADMIN_TOKEN). APIFY_ENABLED tetap kosong kecuali pengguna minta (anggaran Apify $10 bersama app hosted).
   Tulis ke "$HOME/TrendRadar/.env", chmod 600, jangan commit.
   Pertama kali: "$HOME/TrendRadar/.venv/bin/python" -m trendradar backfill lalu python -m trendradar export.
   Cron 06:00 WIB: CRON_TZ=Asia/Jakarta 0 6 * * * cd "$HOME/TrendRadar" && .venv/bin/python -m trendradar daily && .venv/bin/python -m trendradar export
   Serve di 127.0.0.1:8000. Formula: lokal http://127.0.0.1:8000/data/formulas.json jika hidup, else hosted, else cache.
   Jika pengguna mau bedah ulang bulanan: "$HOME/TrendRadar/.venv/bin/pip" install -r "$HOME/TrendRadar/requirements-bedah.txt". apt (sudo bila perlu): ffmpeg tesseract-ocr tesseract-ocr-jpn tesseract-ocr-kor tesseract-ocr-ind. Rincian: TrendRadar docs/BEDAH.md.
   Cron 1 tiap bulan 07:00 WIB: CRON_TZ=Asia/Jakarta 0 7 1 * * bash "$HOME/Muse7-Agency/scripts/trend_bedah_monthly.sh"
   (videos lalu bedah ke ~/trend-library, hapus mp4 library lama, tulis ~/.muse7/trend_bedah_ready.json. Tanpa LLM.)
```

### Prompt Update

```text
Perbarui atau tingkatkan Muse7-Agency dari https://github.com/fahmi0812/Muse7-Agensi.git:

1. Bersihkan environment: unset MUSE7_HOME, atur MUSE7_DATA_DIR="$HOME/.muse7", TMPDIR="$HOME/.muse7/tmp", PATH="$HOME/.local/bin:$PATH", lalu buat "$TMPDIR".
2. Cek "$HOME/Muse7-Agency" lebih dulu sebelum "$HOME/Muse_7":
   Jika "$HOME/Muse7-Agency/.git" ada: pastikan remote origin mengarah ke https://github.com/fahmi0812/Muse7-Agensi.git, lalu jalankan muse7update --check --json, muse7update --dry-run --json, dan muse7update --json.
   Jika "$HOME/Muse7-Agency" ada tanpa .git: pindahkan folder kode itu ke cadangan, biarkan ~/.muse7 tetap utuh, clone repo resmi ke "$HOME/Muse7-Agency", lalu jalankan bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --wire-home.
   Jika hanya "$HOME/Muse_7" yang ada: biarkan "$HOME/Muse_7" utuh sebagai cadangan. Hapus export MUSE7_HOME ke Muse_7 di ~/.bashrc atau ~/.profile bila ada. Clone repo resmi ke "$HOME/Muse7-Agency". Jalankan bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --dry-run --wire-home, lalu bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --wire-home. Perbarui jadwal cron lama bila masih merujuk ke Muse_7.
   Jika keduanya belum ada: jalankan langkah pemasangan baru ke "$HOME/Muse7-Agency".
3. muse7update --json melakukan fast-forward, wire-home, dan sinkron skill. Skill repo yang sebelumnya ditandai preexisting atau unmanaged, termasuk muse7-social-agent, muse7-manhwa-comic, dan muse7-remake-viral, diadopsi otomatis. Jika salinan workspace berbeda dari repo, cadangan ditulis dulu ke ~/.muse7/backups/workspace_skills_*/, lalu berkas workspace diganti versi repo. Skill yang hanya ada di workspace pengguna tetap utuh. Laporkan skills_sync.adopted, skills_sync.updated, skills_sync.installed, dan skills_sync.user_only dari keluaran JSON.
4. Jika muse7update berhenti dengan kode keluar 4, baca ~/.muse7/last_adaptation_packet.json untuk perbaikan ringan sesuai docs/ARCHITECTURE.md, atau kembalikan versi sebelumnya dengan muse7update --rollback --json.
5. Jalankan muse7agency doctor --fix --json dan python3 -W error::ResourceWarning -m unittest discover -s "$HOME/Muse7-Agency/tests". doctor --fix mengulang adopsi skill repo yang masih unmanaged. Pastikan checks.workspace_skills.unmanaged_bundled kosong. Lalu jalankan muse7agency sosmed --json dan pastikan platforms berisi 7 kunci: instagram, tiktok, youtube, x, threads, linkedin, facebook.
6. Laporkan jalur yang diambil, commit sebelum dan sesudah, skill yang diadopsi, status doctor, hasil tes, dan platforms.
7. Setelah tes selesai, jalankan muse7agency onboard --check --json.
   Jika status NEW atau LEGACY_DETECTED, mulai panduan 3 langkah di chat dari langkah 1.
   Langkah 1: pilih satu mode: 1. UGC, 2. Komik Bersuara, 3. Remake Viral, 4. Clipper dan Distro Sosmed.
   Langkah 2 dan 3 HARUS cabang sesuai mode. Jangan pakai skrip linear visual karakter untuk semua mode.
   Mode 1 UGC — default `frame_sequence_tts` + audio `tts` bila pakai host AI. Langkah 2: visual host (`Anime / stylized`, `Photorealistic fictional`, `Self-photo`, atau `Real-footage produk tanpa host AI`) + S00 hanya jika pakai karakter AI. Langkah 3: produk/penawaran/CTA, niche, platform (TikTok / IG Reels / YT Shorts / X).
   Mode 2 Komik Bersuara — default `frame_sequence_tts` + audio `tts`. Langkah 2: visual karakter (`Anime / stylized`, `Photorealistic fictional`, `Self-photo`) + S00. Langkah 3: genre/topik, gaya suara/dubbing, platform, plus mesin full_muse/mix/full_elevenlabs.
   Mode 3 Remake Viral — `real_footage_remix` untuk footage dunia nyata; stylized/anime/`concept_1to1` default ke `frame_sequence_tts` + audio `tts` (S00-anchored pose keyframes). JANGAN tanya visual karakter atau S00 untuk `real_footage_remix`. Langkah 2: topik/niche dan sumber footage (link YouTube/TikTok/X via yt-dlp, file lokal, atau B-roll Pexels/Pixabay; Seedance hanya opt-in eksplisit user). Langkah 3: gaya audio (audio asli, voiceover+ducking, atau subtitle saja) dan platform.
   Mode 4 Clipper dan Distro Sosmed — JANGAN tanya visual karakter atau S00. Langkah 2: sumber video panjang (YouTube/podcast/livestream atau file lokal) dan jumlah/durasi klip. Langkah 3: platform distribusi (draft-only, tidak auto-upload) dan packaging (default TrendRadar Stage C; `--no-packaging` untuk opt-out).
   Contoh render default berbasis foto (`frame_sequence_tts`):
   muse7agency studio frame-seq --keyframes k1.webp,k2.webp,k3.webp,k4.webp --audio voice.mp3 --out video.mp4 --duration 5 --fps 24 --cadence speech_022 --subtitles-json '[...]' --json
   (Gunakan `--swap-interval <detik>` bila ingin interval ganti pose kustom di luar preset `--cadence`.)
   Larangan keras: dilarang `generate_video`/Grok (`403` 0 retry), dilarang Seedance sebagai default, dilarang slideshow Ken Burns/`zoompan` satu gambar, dilarang `local_card` mengganti karakter UGC/Komik, dilarang menghidupkan `code_animation_render`, dilarang bypass CAPTCHA, wajib `A5` sebelum posting. Pengecualian: `real_footage_remix` (Remake dunia nyata), Clipper, dan UGC real-footage tanpa host AI.
   Tawarkan pakai data lama atau pulihkan dari file backup.
   Jika status COMPLETED atau DEFERRED, tampilkan ringkasan 1 baris. Setup tidak dibuka ulang.
8. Opsional TrendRadar lokal (lewati jika tidak diminta). Tutorial kunci: custom-skills/muse7-trend-research/SKILL.md.
   Jika ~/TrendRadar sudah ada: git -C "$HOME/TrendRadar" pull. Jika belum: clone https://github.com/fahmi0812/TrendRadar.git ke ~/TrendRadar.
   Perbarui venv + pip install -r requirements.txt. Tanya kunci satu per satu (kosong = skip; jangan echo): YOUTUBE_API_KEY, APIFY_TOKEN, KEENABLE_API_KEY, TREND_RADAR_ADMIN_TOKEN (generate: openssl rand -hex 32; tulis juga ADMIN_TOKEN). APIFY_ENABLED tetap kosong kecuali pengguna minta.
   Tulis ~/TrendRadar/.env, chmod 600. Jika baru clone: python -m trendradar backfill lalu export. Cron 06:00 WIB daily && export. Serve 127.0.0.1:8000.
   Jika pengguna mau bedah ulang: pip install -r requirements-bedah.txt; apt ffmpeg + tesseract-ocr jpn/kor/ind. Cron 1 tiap bulan 07:00 WIB: bash "$HOME/Muse7-Agency/scripts/trend_bedah_monthly.sh"
```

## Pemakaian lewat terminal

Jika ingin menjalankan pemasangan, pembaruan, atau pemulihan langsung dari terminal:

```bash
# Pasang baru atau migrasi dari ~/Muse_7
git clone https://github.com/fahmi0812/Muse7-Agensi.git ~/Muse7-Agency
bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --dry-run --wire-home
bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --wire-home

# Cek dan terapkan pembaruan
muse7update --check --json
muse7update --json

# Kembali ke versi sebelum update atau sebelum migrasi
muse7update --rollback --json
bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --rollback-cutover
```

Perintah harian yang paling sering dipakai:

```bash
muse7agency status
muse7agency doctor --fix --json
muse7agency trend sync --json
muse7agency trend formulas --market JP --json
muse7agency studio brief --prompt "Penjelasan singkat cara kerja DNS" --mode frame_sequence_tts --duration 20 --objective follows --formula F03 --market JP --lighting golden_hour --style-skin gouache_2d --controlled-axis lighting --json
muse7agency studio hooks --topic "workflow otomatis" --include-100k --json
muse7agency studio frame-seq --keyframes k1.webp,k2.webp,k3.webp,k4.webp --audio voice.mp3 --out video.mp4 --duration 5 --fps 24 --cadence speech_022 --swap-interval 0.22 --json
muse7agency remake search --query "sketsa anak kost" --json
muse7agency remake plan --query "review kopi susu" --formula F03 --json
muse7agency remake produce --source-video ~/workspace/footage/src.mp4 --json
muse7agency remake gates --json
muse7agency studio clip --source ~/workspace/podcast.mp4 --transcript ~/workspace/podcast.srt --extract
muse7agency studio clip --source ~/workspace/podcast.mp4 --extract --no-packaging
muse7agency studio clip --source ~/workspace/podcast.mp4 --extract --sfx bell_chime --hook-text "3 detik pertama"
muse7agency clip --json
muse7agency studio learn --source qa_miss --rule "Jangan buka hook dengan sapaan generik" --topic dns --json
muse7agency studio publish record --hook H02 --format 9:16 --views 800 --empty-views 700 --follows 30 --json
muse7agency studio critic cli-dns-v1 --objective follows --strict --json
muse7agency studio iterate --episode cli-dns-v1 --objective follows --json
muse7agency sosmed --json
muse7agency sosmed brief --json
muse7agency sosmed distro --text "3 kesalahan hook" --enqueue --json
muse7agency sosmed export --view posts_log --json
```

## Produksi default `frame_sequence_tts`, FPS & cadence cel

Metode default untuk jalur berbasis foto/gambar (UGC host AI, Komik Bersuara, dan Remake Viral stylized/anime/`concept_1to1`) adalah **`frame_sequence_tts`** dengan audio `tts`. Pengecualian: `real_footage_remix` (Remake dunia nyata), Clipper, dan UGC real-footage tanpa host AI.

Larangan keras:
- Dilarang `generate_video`/Grok (status `403` = 0 retry) dan dilarang bypass CAPTCHA.
- Dilarang memakai Seedance sebagai default (hanya opt-in eksplisit pengguna).
- Dilarang slideshow Ken Burns/`zoompan` satu gambar dan dilarang `local_card` mengganti karakter UGC/Komik.
- Dilarang menghidupkan `code_animation_render`.
- Dilarang posting tanpa persetujuan manusia (`A5`).

### Preset FPS & cadence pose cel

| Preset FPS | Tujuan | Catatan |
|---|---|---|
| `24` (default) | Sinematik, anime, cel flipbook, komik bersuara, remake stylized | `keyint=24` |
| `30` | Talking-head UGC tajam, teks/subtitle sosial | `keyint=30` |
| `60` (opsional) | Motion-graphics atau scroll UI cepat | Lebih berat di RAM/ukuran file |
| `>60` / `120` | Tidak disarankan | Memicu `fps_warning` |

Preset `--cadence` ganti pose pada `studio frame-seq`:

| Cadence | Interval (`--swap-interval`) | Karakter |
|---|---|---|
| `speech_022` (default) | `0.22s` | Mengikuti ritme bicara TTS |
| `on_3s` | `0.125s` | Anime hemat keyframe (8 pose/dtk) |
| `on_2s` | `0.083s` | Gaya cel klasik (12 pose/dtk) |
| `on_1s` | `0.042s` | Burst transisi singkat (24 pose/dtk) |

```bash
muse7agency studio frame-seq \
  --keyframes k1.webp,k2.webp,k3.webp,k4.webp \
  --audio voice.mp3 --out video.mp4 \
  --duration 5 --fps 24 --cadence speech_022 --json
```

### Playbook sinematografi

Panduan tata cahaya, kulit gaya, dan uji perbandingan 1-variabel tersedia di [docs/CINEMATOGRAPHY-PLAYBOOK.md](docs/CINEMATOGRAPHY-PLAYBOOK.md) dan `assets/cinematography_playbook.json`. Aktifkan langsung di `studio brief` tanpa mengubah skema episode (`schema_version = "3.1"`):

```bash
muse7agency studio brief \
  --prompt "Demo produk kopi susu" \
  --lighting golden_hour --style-skin gouache_2d --controlled-axis lighting --json
```

### Pustaka hook

Tersedia 33 hook inti (`H01`–`H33`) plus 30 template bilingual terkurasi (`T01`–`T30`) dari `assets/hooks/hooks_templates_100k.json` (opt-in lewat `--include-100k`):

```bash
muse7agency studio hooks --topic "workflow otomatis" --include-100k --json
```

Template `T01`–`T30` melewati filter anti-slop dan guard `requires_real_proof`. Angka impresi pada infografis sumber adalah klaim pihak ketiga yang belum terverifikasi, bukan fakta metrik.

## Contoh permintaan di chat

Setelah terpasang, Anda bisa langsung menulis permintaan seperti contoh berikut:

- "Buatkan video 30 detik tentang cara kerja memori di Linux, siapkan ilustrasinya lalu render sampai jadi MP4."
- "Buatkan video penjelasan 20 detik bergaya diagram garis tentang kenapa swap memperlambat server, langsung render."
- "Potong ~/workspace/podcast.mp4 memakai ~/workspace/podcast.srt menjadi 3 klip vertikal terbaik dan kirim ke your_files."
- "Buat draft native untuk 7 platform dari ide ini, lalu tampilkan brief pagi. Tunggu persetujuan sebelum posting."

### Perintah cepat `/ugc` di chat

- `/ugc` membuka menu kreator UGC: cek karakter aktif, buat video, ganti gaya, lokasi, atau cuaca, atau lanjut setup jika belum ada karakter.
- `/ugc setup` membuat atau menambah karakter UGC baru: anime, fiktif realistis, atau foto diri sendiri.
- `/ugc wild` mengacak ide pakaian, lokasi, cuaca, dan konsep bebas di luar logika.
- `/ugc adjustview` menyiapkan referensi sudut karakter. Paket `starter` berisi 12 tampilan. Paket `all108` berisi 108 tampilan dalam 6 kategori. Setiap wave mengunci 4 gambar ke `S00`.
- `/ugc backup` membuat file backup `.tar.gz` untuk pindah ke akun Muse AI baru.

Terminal: `muse7agency ugc menu|setup|wild|adjustview|testreview|backup --json`.

### Perintah cepat `/remake` di chat

Remake Viral mencari sumber yang sudah terbukti, membedah rumus TrendRadar `F01`–`F12` plus Stage C 569 video *di belakang layar*, lalu merencanakan V2 asli: video viral untuk penonton (sketsa, demo produk, cerita, visual short). Bukan tutorial "bedah hook" atau "kenapa video ini viral", kecuali pengguna minta konten edukasi kreator (`--allow-meta-content`).

- `/remake` membuka menu: dissect sumber, kunci `preserve_core`, rencana V2 penonton, produce, gate, status.
- `/remake search` memakai TrendRadar, tautan atau file manual, dan Monid Free Social jika `MONID_API_KEY` terpasang. Kunci kosong = `skipped`, fallback TrendRadar plus tautan manual. Jangan pernah echo kuncinya. Query contoh: `"sketsa anak kost"`, `"review kopi susu"`.
- `/remake dissect` menonton video sumber (file atau URL via `yt-dlp`), menulis contact sheet plus `source_visual_spec.json`. Tanpa `source_visual_verified=true`, plan/produce/gates HARD FAIL `REMAKE-SOURCE-UNVERIFIED` (caption/bio bukan FACT). `--allow-unverified-source` hanya tes offline: stamp WARN/BLOCKED, bukan PASS.
- `/remake plan` kunci 1–2 elemen sakral `preserve_core` dari frame yang ditonton, fidelity `concept_1to1` (default) atau `loose_formula`, lalu `/egm brainstorm` 3 sudut V2 *untuk penonton* tanpa kritik. `--preserve-core` bisa diulang sampai 2 kali. `--fidelity concept_1to1|loose_formula`.
- `/remake produce` rute **Real-Footage Remix** untuk footage dunia nyata (crop 9:16 penuh, bukan letterbox 16:9). Konsep stylized/anime/`concept_1to1` diarahkan default ke `frame_sequence_tts` + audio `tts` (pose keyframes berjangkar `S00`); Seedance hanya opt-in eksplisit pengguna (`REMAKE-ROUTE-MISMATCH` jika mash stock, kecuali `--force-stock-remix`). Wikimedia Commons diblokir (`REMAKE-WIKIMEDIA-BLOCKED`) kecuali `--allow-wikimedia-broll`. Visual anchors wajib spesifik (`REMAKE-VISUAL-MISMATCH`). Slideshow Ken Burns ("gambar bergerak") diblokir kecuali `--allow-static-slideshow`. Dilarang Grok video.
- Stage C wajib: gerak kamera 0–3 detik (`zoom/push-in` untuk JP/KR classy, `shake` untuk lomba AI; jangan statis); SFX hemat (`bell_chime` atau diegetik; hindari `whoosh`/`glitch`/`bass_drop`); jangan paksa cut-on-beat.
- Gate berurutan: `/egm brainstorm` (divergen, 0 kritik) -> `/egm review` execution-only (slop AI, opening 0–3s statis, payoff kacau, salinan mentah, slideshow statis; dilarang merapikan `preserve_core`) -> `/ugc reviewtest` hanya jika `uses_s00_assets=True` (kalau False: `skipped` `not_applicable`, tidak memblokir) -> FFmpeg mastering plus `video_qa.py` PASS.

Terminal: `muse7agency remake menu|search|dissect|plan|produce|gates|status --json`.

### Perintah cepat `/clip` di chat

Clipper memotong video panjang jadi Shorts, lalu `/sosmed` menyusun draft native 7 platform. Hasil tetap draft. Manusia menyetujui dan mengirim.

- `/clip` membuka hub clipper plus perintah distro sosmed. Onboard Mode 4 tidak tanya visual karakter atau S00.
- `/clip` dengan sumber video memanggil `studio clip` (skor 5D EDL, opsi extract) dan menempelkan catatan Stage C 0–3 detik plus SFX hemat.
- Gate ringan: skip `/ugc reviewtest` (`not_applicable`; footage manusia/podcast bukan S00). `/egm brainstorm` ringan untuk 2–3 sudut judul/hook teks. `/egm review` ringan hanya memotong dead air 0–3 detik dan caption slop AI. Dilarang merapikan atau menulis ulang delivery mentah pembicara.
- Lanjut `/sosmed distro` untuk draft 7 platform. Anti-job: tidak pernah auto-post tanpa A5.

Terminal: `muse7agency clip --json`, `muse7agency clip --source <video> --json`, `muse7agency studio clip --source <video> --extract --json`.

### Perintah cepat `/komik` di chat

Komik bersuara mendukung banyak judul.

- `/komik setup` memulai sesi setup. Menu awal onboard: 1. UGC, 2. Komik Bersuara, 3. Remake Viral, 4. Clipper dan Distro Sosmed. Jika Komik Bersuara dipilih, lanjut fondasi genre, target penonton, bahasa, dan format 9:16 default. Pilih judul. Pilih grafis studio dari katalog 17 studio kali 10 contoh anime. Tampilkan foto satu per satu: 1 foto key visual atau poster per judul, 10 foto per studio, berlabel nomor dan judul. Gaya studio terpilih dipakai sebagai bahasa desain produksi anime TV: cel shading datar, kostum sederhana, background painted. Splash art AI glossy atau gacha ditolak. Studio: Ghibli, ufotable, MAPPA, Kyoto Animation, Shaft, A-1 Pictures, Trigger, Wit Studio, Science SARU, CoMix Wave, CloverWorks, Madhouse, Bones, Toei Animation, P.A. Works, David Production, Pierrot. Nama studio hanya untuk memilih. Prompt generate memakai deskripsi gayanya. Setelah itu: pilih dunia, story bible, buat karakter satu per satu, tampilkan storyboard 12 halaman utama satu per satu, lalu season, mesin, dan estimasi kredit. Sumber SFX bernomor: 1. lokal, 2. ElevenLabs, 3. free internet, 4. mix. Tes pilot 3 halaman, lalu produksi episode.
- `/komik new "Judul Baru"` membuat judul atau seri baru. Tiap judul punya folder dan status sendiri.
- `/komik list` menampilkan semua judul beserta statusnya: draft, storyboard, suara, render, final.
- Setelah episode atau OVA selesai, Muse menanyakan lanjut Manual atau Otonom. Mode Otonom wajib `/ugc reviewtest`, `/egm brainstorm`, dan `/egm review full critic` sebelum episode berikutnya.

Video AI tetap OFF sampai pengguna menyalakannya. Kerja berbayar di-quote dulu.

Terminal: `muse7agency komik setup`, `muse7agency komik new --title "Judul Baru"`, `muse7agency komik list`.

### Perintah cepat `/sosmed` di chat

Skill `muse7-social-agent` mencakup Instagram, TikTok, YouTube Shorts, X, Threads, LinkedIn, dan Facebook. Alias `youtube_shorts` dipetakan ke `youtube`.

- `/sosmed` membuka menu mode: radar, distro, queue, desk, cuan, proof, brief, track, ritual, milestone, export.
- `/sosmed <mode> ...` menjalankan satu mode, misalnya `/sosmed caption tiktok ...` atau `/sosmed distro semua platform`.
- `/auditsosmed [platform]` mengaudit akun, konten, dan profil. Tanpa platform berarti semua sosmed.
- `/sosmed radar` menyeleksi sinyal lintas platform. Jika tidak ada yang lolos ambang, hasilnya diam.
- `/sosmed distro` mengubah satu ide menjadi draft native 7 platform plus antrean SQLite `social_queue`.
- `/sosmed queue` menampilkan atau mengubah status antrean draft.
- `/sosmed desk` menyiapkan paket klip, still, dan thumbnail 9:16, 1:1, 16:9.
- `/sosmed cuan` mencatat lead dan follow-up Day 0/3/7 sebagai draft.
- `/sosmed proof` menyusun studi kasus dari catatan dan metrik terverifikasi. Metrik kosong tetap `{{angka}}`.
- `/sosmed brief` menyusun satu brief pagi lintas 7 platform dari satu koordinator.
- `/sosmed track` mencatat `posts_log`, `daily_growth` (`rest_day` adalah baris biasa), `peer_benchmarks`, dan `draft_bank`.
- `/sosmed ritual` memberi sudut komentar atau balasan untuk 60 menit pertama. Manusia yang menulis dan mengirim.
- `/sosmed milestone` menyusun cerita progres dari angka SQLite. Slot kosong tetap `{{angka}}`.
- `/sosmed export --view posts_log` menulis CSV untuk Google Sheets. View yang tersedia: `posts_log`, `daily_growth`, `peer_benchmarks`, `draft_bank`.

Semua hasil berupa draft. Manusia menulis dan mengirim setiap posting, komentar, DM, email, dan balasan sesudah persetujuan eksplisit pengguna.

CLI: `muse7agency sosmed <radar|distro|queue|desk|cuan|proof|brief|track|ritual|milestone|export> --json`.

Alat lokal: `python3 tools/social_agent.py`, `python3 tools/social_ops.py`, dan `python3 tools/social_growth.py`.

## Backup dan pindah akun

Untuk mencadangkan karakter, foto rujukan, catatan memori, dan gaya buatan sendiri ke akun Muse AI yang baru:

```bash
# Buat file backup .tar.gz + .sha256 di ~/workspace/your_files/
muse7agency capsule export --json

# Opsional: enkripsi dengan kata sandi lewat variabel lingkungan, atau samarkan token sensitif
MUSE7_CAPSULE_PASSPHRASE="kata-sandi-anda" muse7agency capsule export --encrypt --redact-secrets --json

# Di akun Muse AI baru setelah Muse7-Agency terpasang, cek isi lalu pulihkan:
muse7agency capsule inspect ~/workspace/your_files/muse7_capsule_YYYYMMDD_HHMMSS.tar.gz --json
muse7agency capsule import ~/workspace/your_files/muse7_capsule_YYYYMMDD_HHMMSS.tar.gz --mode replace --json
```

Gunakan `--mode dry-run` untuk melihat ringkasan sebelum menerapkan, atau `--mode merge` jika ingin menggabungkan data tanpa menimpa karakter yang sudah ada.

## Dokumentasi teknis

Rincian struktur kode, alur kerja FFmpeg, aturan kualitas naskah, skema basis data SQLite, pemulihan saat update gagal, dan jadwal pembersihan berkala tersedia di [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Panduan tata cahaya, kulit gaya, FPS/cadence cel, dan perbandingan 1-variabel ada di [docs/CINEMATOGRAPHY-PLAYBOOK.md](docs/CINEMATOGRAPHY-PLAYBOOK.md). Daftar sumber rujukan tercatat di [docs/REFERENCE-LEDGER.md](docs/REFERENCE-LEDGER.md).

Copyright (c) 2026 fahmi0812.
