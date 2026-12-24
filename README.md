<p align="center">
  <img src="logo/logorawmuse7agency.png" alt="Muse7-Agency" width="460" />
</p>

<h1 align="center">Muse7-Agency</h1>

<p align="center">
  Asisten kerja dan mesin produksi video berbasis Python standar dan FFmpeg untuk server Linux berkapasitas kecil.
</p>

Muse7-Agency menyatukan pengelolaan tugas agen harian dengan alur pembuatan video `.mp4` dalam satu repositori ringan. Seluruh program berjalan memakai pustaka bawaan Python 3.12+, SQLite, FFmpeg, dan Bash tanpa paket `pip` tambahan dan tanpa GPU.

Pemakaian memori dibatasi agar tetap aman di server kecil, dan berkas sementara ditaruh di `~/.muse7/tmp` sehingga `/tmp` tetap bersih. Hasil video yang lolos pemeriksaan teknis langsung disimpan ke `~/workspace/your_files/`.

## Pasang dan Perbarui lewat Chat Muse AI

Salin salah satu prompt di bawah ini, lalu tempel ke chat Muse AI.

### Prompt Install

```text
Pasang Muse7-Agency dari https://github.com/fahmi0812/Muse7-Agensi.git di mesin ini:

1. Siapkan environment bersih tanpa menulis ke /tmp:
   unset MUSE7_HOME
   export MUSE7_DATA_DIR="$HOME/.muse7" TMPDIR="$HOME/.muse7/tmp" PATH="$HOME/.local/bin:$PATH"
   mkdir -p "$TMPDIR"
2. Clone ke "$HOME/Muse7-Agency", jalankan simulasi lalu pasang:
   git clone https://github.com/fahmi0812/Muse7-Agensi.git "$HOME/Muse7-Agency"
   bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --dry-run --wire-home
   bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --wire-home
3. Cek kesehatan sistem dan jalankan tes:
   muse7agency doctor --fix --json
   python3 -W error::ResourceWarning -m unittest discover -s "$HOME/Muse7-Agency/tests"
4. Jika crontab tersedia, pasang jadwal pembersihan berkala sesuai docs/ARCHITECTURE.md, lalu laporkan commit terpasang, status doctor, dan hasil tes.
5. Jalankan muse7agency onboard --check --json. Jika status NEW atau LEGACY_DETECTED, langsung mulai panduan setup interaktif di chat dari langkah 1: tanya dulu mau buat apa — 1. UGC, 2. Komik Bersuara — dan bila memilih Komik Bersuara, tanya mesin produksinya sesuai yang ia punya (full_muse: gambar+suara bawaan Muse tanpa kredit ElevenLabs; mix: konsep/sheet di Muse, panel/suara final di ElevenLabs; full_elevenlabs: semua di ElevenLabs per mode low/normal/high), lalu lanjut setup karakter (atau tawarkan pakai data lama / pulihkan dari file backup); jika status COMPLETED atau DEFERRED, cukup tampilkan ringkasan 1 baris karakter aktif tanpa membuka ulang setup.
```

### Prompt Update

```text
Perbarui atau tingkatkan Muse7-Agency dari https://github.com/fahmi0812/Muse7-Agensi.git:

1. Bersihkan environment: unset MUSE7_HOME, atur MUSE7_DATA_DIR="$HOME/.muse7", TMPDIR="$HOME/.muse7/tmp", PATH="$HOME/.local/bin:$PATH", lalu buat "$TMPDIR".
2. Cek "$HOME/Muse7-Agency" lebih dulu sebelum "$HOME/Muse_7":
   - Jika "$HOME/Muse7-Agency/.git" ada: pastikan remote origin mengarah ke https://github.com/fahmi0812/Muse7-Agensi.git, lalu jalankan muse7update --check --json, muse7update --dry-run --json, dan muse7update --json.
   - Jika "$HOME/Muse7-Agency" ada tanpa .git: pindahkan folder kode itu ke cadangan (biarkan ~/.muse7 tetap utuh), clone repo resmi ke "$HOME/Muse7-Agency", lalu jalankan bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --wire-home.
   - Jika hanya "$HOME/Muse_7" yang ada: biarkan "$HOME/Muse_7" utuh sebagai cadangan, hapus export MUSE7_HOME ke Muse_7 di ~/.bashrc atau ~/.profile bila ada, clone repo resmi ke "$HOME/Muse7-Agency", jalankan bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --dry-run --wire-home dan bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --wire-home, serta perbarui jadwal cron lama bila masih merujuk ke Muse_7.
   - Jika keduanya belum ada: jalankan langkah pemasangan baru ke "$HOME/Muse7-Agency".
3. Jika muse7update berhenti dengan kode keluar 4, baca ~/.muse7/last_adaptation_packet.json untuk perbaikan ringan sesuai docs/ARCHITECTURE.md, atau kembalikan versi sebelumnya dengan muse7update --rollback --json.
4. Jalankan muse7agency doctor --fix --json dan python3 -W error::ResourceWarning -m unittest discover -s "$HOME/Muse7-Agency/tests", lalu laporkan jalur yang diambil serta hasilnya.
5. Setelah tes selesai, jalankan muse7agency onboard --check --json. Jika status NEW atau LEGACY_DETECTED, langsung mulai panduan setup interaktif di chat dari langkah 1: tanya dulu mau buat apa — 1. UGC, 2. Komik Bersuara — dan bila memilih Komik Bersuara, tanya mesin produksinya sesuai yang ia punya (full_muse: gambar+suara bawaan Muse tanpa kredit ElevenLabs; mix: konsep/sheet di Muse, panel/suara final di ElevenLabs; full_elevenlabs: semua di ElevenLabs per mode low/normal/high), lalu lanjut setup karakter (atau tawarkan pakai data lama / pulihkan dari file backup); jika status COMPLETED atau DEFERRED, cukup tampilkan ringkasan 1 baris karakter aktif tanpa membuka ulang setup.
```

## Pemakaian lewat Terminal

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
muse7agency doctor --fix
muse7agency studio brief --prompt "Penjelasan singkat cara kerja DNS" --mode programmatic --duration 20 --objective follows
muse7agency studio clip --source ~/workspace/podcast.mp4 --transcript ~/workspace/podcast.srt --extract
muse7agency studio learn --source qa_miss --rule "Jangan buka hook dengan sapaan generik" --topic dns --json
muse7agency studio publish record --hook H02 --format 9:16 --views 800 --empty-views 700 --follows 30 --json
muse7agency studio critic cli-dns-v1 --objective follows --strict --json
muse7agency studio iterate --episode cli-dns-v1 --objective follows --json
```

## Contoh Permintaan di Chat

Setelah terpasang, Anda bisa langsung menulis permintaan seperti contoh berikut:

- "Buatkan video 30 detik tentang cara kerja memori di Linux, siapkan ilustrasinya lalu render sampai jadi MP4."
- "Buatkan video penjelasan 20 detik bergaya diagram garis tentang kenapa swap memperlambat server, langsung render."
- "Potong ~/workspace/podcast.mp4 memakai ~/workspace/podcast.srt menjadi 3 klip vertikal terbaik dan kirim ke your_files."

### Perintah Cepat `/ugc` di Chat

- `/ugc` — buka menu kreator UGC (cek karakter aktif, buat video, ganti gaya/lokasi/cuaca, atau lanjut setup jika belum ada karakter)
- `/ugc setup` — buat atau tambah karakter UGC baru (anime, fiktif realistis, atau foto diri sendiri)
- `/ugc wild` — acak ide pakaian, lokasi, cuaca, dan konsep bebas di luar logika
- `/ugc adjustview` — siapkan referensi semua sisi & sudut karakter (`starter` 12 tampilan / `all108` 108 tampilan, 4 gambar per wave terkunci ke `S00`)
- `/ugc backup` — buat file backup `.tar.gz` untuk pindah ke akun Muse AI baru

### Perintah Cepat `/komik` di Chat (Komik Bersuara, Banyak Judul)

- `/komik setup` — **mulai sesi setup**: menu 1. UGC / 2. Komik Bersuara, lalu fondasi (genre, target penonton, bahasa, format 9:16 default) → pilih judul (tombol *Coba yang lain*) → **pilih grafis studio** dari katalog 17 studio × 10 contoh anime perwakilan, **wajib ditampilkan satu-satu sebagai foto terpisah** (1 foto key visual/poster per judul, 10 foto per studio berlabel nomor+judul, bukan daftar teks saja dan bukan digabung satu grid), lalu gaya studio terpilih diterapkan sebagai bahasa desain produksi anime TV (cel shading datar, kostum sederhana bisa digambar ulang, background painted sederhana terasa ditinggali, efek hanya saat aksi; dilarang splash art AI glossy/gacha) (Ghibli, ufotable, MAPPA, Kyoto Animation, Shaft, A-1, Trigger, Wit, Science SARU, CoMix Wave, CloverWorks, Madhouse, Bones, Toei, P.A. Works, David Production; nama studio untuk memilih, prompt generate memakai deskripsi gayanya) → **pilih dunia** (opsi bernomor, kunci dulu) → story bible → pilih karakter → **buat karakter satu per satu** (satu tokoh per giliran sampai dikunci, dilarang sekaligus jadi) → **storyboard 12 halaman utama ditampilkan satu-satu** untuk dinilai sebelum expand/render episode → season + mesin + estimasi kredit → **pilih sumber SFX bernomor: 1. lokal, 2. ElevenLabs, 3. free internet, 4. mix (sebut nomor kombinasinya, mis. mix 1+3)** → tes pilot 3 halaman → produksi episode
- `/komik new "Judul Baru"` — buat judul/seri baru; **bisa banyak judul**, tiap judul folder dan statusnya sendiri, tidak menimpa judul lama
- `/komik list` — daftar semua judul beserta statusnya (draft, storyboard, suara, render, final)
- Setelah episode/OVA selesai, Muse menanyakan lanjut **Manual atau Otonom**; mode Otonom wajib `/ugc reviewtest` + `/egm brainstorm` + `/egm review full critic` sebelum episode berikutnya

Di terminal setara dengan: `muse7agency komik setup`, `muse7agency komik new --title "Judul Baru"`, `muse7agency komik list`.

### Perintah Cepat `/sosmed` di Chat (Semua Sosmed)

Skill `muse7-social-agent` untuk Instagram, TikTok, YouTube Shorts, X, Threads, LinkedIn, dan Facebook:

- `/sosmed` — buka menu mode (termasuk radar, distro, queue, desk, cuan, proof, brief, track)
- `/sosmed <mode> ...` — jalankan satu mode, mis. `/sosmed caption tiktok ...` atau `/sosmed distro semua platform`
- `/auditsosmed [platform]` — jalan pintas audit akun/konten + profil; tanpa platform berarti semua sosmed
- `/sosmed radar` — triase sinyal lintas platform; diam jika tidak ada yang lolos ambang
- `/sosmed distro` — satu ide jadi draft native 7 platform + antrean SQLite
- `/sosmed desk` — paket klip/still/thumbnail 9:16, 1:1, 16:9
- `/sosmed cuan` — pelacak lead + follow-up Day 0/3/7, draft saja
- `/sosmed proof` — studi kasus dari catatan/metrik terverifikasi
- `/sosmed brief` — satu brief pagi lintas 7 platform
- `/sosmed track` — catat posts_log, daily_growth (termasuk rest day), peer_benchmarks, draft_bank
- `/sosmed ritual` — sudut komentar/balasan 60 menit pertama; manusia yang menulis dan mengirim
- `/sosmed milestone` — cerita progres dari angka SQLite, tanpa metrik karangan
- `/sosmed export --view posts_log` — CSV untuk Google Sheets

Semua hasil berupa draft: posting/komentar/DM/email hanya sesudah persetujuan eksplisit pengguna. CLI: `muse7agency sosmed <radar|distro|queue|desk|cuan|proof|brief|track|ritual|milestone|export> --json`. Alat lokal: `python3 tools/social_agent.py`, `python3 tools/social_ops.py`, dan `python3 tools/social_growth.py`.

## Backup & Pindah Akun

Untuk mencadangkan karakter, foto rujukan, catatan memori, dan gaya buatan sendiri ke akun Muse AI yang baru:

```bash
# Buat file backup .tar.gz + .sha256 di ~/workspace/your_files/
muse7agency capsule export --json

# Opsional: enkripsi dengan kata sandi (lewat variabel lingkungan) atau samarkan token sensitif
MUSE7_CAPSULE_PASSPHRASE="kata-sandi-anda" muse7agency capsule export --encrypt --redact-secrets --json

# Di akun Muse AI baru setelah Muse7-Agency terpasang, cek isi lalu pulihkan:
muse7agency capsule inspect ~/workspace/your_files/muse7_capsule_YYYYMMDD_HHMMSS.tar.gz --json
muse7agency capsule import ~/workspace/your_files/muse7_capsule_YYYYMMDD_HHMMSS.tar.gz --mode replace --json
```

Gunakan `--mode dry-run` untuk melihat ringkasan sebelum menerapkan, atau `--mode merge` jika ingin menggabungkan data tanpa menimpa karakter yang sudah ada.

## Dokumentasi Teknis dan Lisensi

Rincian struktur kode, alur kerja FFmpeg, aturan kualitas naskah, skema basis data SQLite, pemulihan saat update gagal, dan jadwal pembersihan berkala tersedia di [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Daftar sumber rujukan dan lisensi tercatat di [docs/REFERENCE-LEDGER.md](docs/REFERENCE-LEDGER.md).

Lisensi MIT. Copyright (c) 2026 fahmi0812.
