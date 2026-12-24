# Audit & Adaptasi Multi-Sosmed: instagram-agent-skill

Tanggal audit: 2026-12-23. Sumber:
`https://github.com/Jakeschincariol/instagram-agent-skill`, commit
`d03c56bb598be770c60b201f94237e5d1a4268a6`, lisensi MIT
(Copyright (c) 2026 Jake Schincariol). Clone audit di scratch
`~/.muse7/tmp/instagram-agent-skill-audit`; kode upstream **tidak
dieksekusi**, hanya dibaca dan dipindai statis.

## Inventaris

24 berkas, 183.282 B: 13 `skills/ig-*/SKILL.md`, 6 skrip Python
(`hookscore`, `beats`, `caption`, `humanize`, `detect`, `swipe`),
3 JSON data (`hooks`, `slop`, `rubric`), template `voice.md`,
plugin marketplace, README, LICENSE. Tanpa dependensi pihak ketiga;
impor Python hanya stdlib (`argparse/json/os/re/statistics/sys/
textwrap/unicodedata`).

## Temuan keamanan

- Tidak ada network, subprocess, `eval`/`exec`, akses kredensial, atau
  penghapusan berkas di 6 skrip. Risiko utama: baca path input bebas
  dan tulis `--out` bebas (humanize/swipe) tanpa batas ukuran.
- `muse7agency scan-sec` pada clone: 28 berkas, risk 48,0,
  0 critical/high, 16 medium `high_entropy_secret` yang setelah
  diperiksa adalah false positive pola regex, bukan rahasia.
- Isi skill justru melarang auto-post, otomasi komentar/DM, scraping,
  dan login atas nama pengguna. Tidak ditemukan prompt-injection yang
  meminta rahasia/eksekusi. Catatan: anjuran membaca akun secara manual
  tetap harus tunduk pada aturan tiap platform.
- Adaptasi memperketat: input maks 1 MiB, tanpa `--out` (stdout saja),
  tanpa network, posting hanya lewat connector resmi sesudah
  persetujuan eksplisit Fahmi (gate A5).

## Kualitas & bukti

Kelebihan: jujur soal batas. Skor hook diuji upstream pada 74 hook
YouTube Shorts: AUC 0,83 untuk menangkap hook sengaja buruk, tetapi
0,56 untuk membedakan hit/miss kreator yang sama (≈ koin); classifier
formula hanya menamai 49% hook nyata. Jadi skor dipakai sebagai
penyaring hook lemah, bukan peramal viral. Outlier terhadap median
akun sendiri adalah pola terkuat. Kelemahan: angka platform (mis.
batas tagar) cepat basi, leksikon Inggris-sentris, dan sebagian klaim
format tidak bersumber primer; karena itu semua batas di adaptasi
ditandai advisory dan wajib diverifikasi saat dipakai.

## Diadopsi vs ditolak

Diadopsi (ditulis ulang generik ID+EN, tanpa sample copy upstream):
13 mode, skor hook 5 cek, beat timing, caption lint multi-platform,
humanize/detect ringan, ranking outlier median akun, template voice.
Ditolak: penguncian Instagram, 13 folder skill terpisah, leksikon/
contoh upstream apa adanya, tulis berkas bebas, anjuran engagement
round sebagai kewajiban, dan klaim batas platform sebagai permanen.

## Pemetaan mode (IG -> semua sosmed)

| Upstream | Muse7 `muse7-social-agent` |
|---|---|
| ig-reel | short-video (Reels/TikTok/Shorts) |
| ig-viral | viral-research (semua platform) |
| ig-caption | caption (caption/deskripsi/post) |
| ig-carousel | carousel (slide/thread/kartu) |
| ig-story | story (story/status) |
| ig-profile | profile (bio/channel/halaman) |
| ig-plan | plan (kalender lintas platform) |
| ig-human | humanize (ID+EN) |
| ig-comment | comment (draft, bukan otomasi) |
| ig-reply | reply (triase komentar) |
| ig-dm | dm (draft, maks 2 follow-up) |
| ig-repurpose | repurpose (turunan per platform) |
| ig-audit | audit (outlier + sends/shares per reach) |

Platform: Instagram, TikTok, YouTube Shorts, X, Threads, LinkedIn, Facebook.
Satu ide inti ditulis ulang per platform; lihat matriks di
`custom-skills/muse7-social-agent/SKILL.md` dan alat
`tools/social_agent.py` + `tools/social_ops.py` (`radar`, `distro`,
`queue`, `desk`, `cuan`, `proof`).
