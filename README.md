# Muse7-Agency

Zero-pip Python 3.12+ Stdlib · SQLite WAL/FTS5 · FFmpeg Local Micro-Renderer · POSIX Bash

**Muse7-Agency** adalah autonomous runtime harness dan engine produksi video `.mp4` berbasis Python 3.12+ standard library tanpa dependensi `pip` eksternal, dirancang untuk Linux VM terbatas (`/home/hatch` dengan tekanan memori `virtio_balloon`, limit CPU cgroup `1.5`-core, tanpa Chromium/Playwright lokal, dan tanpa GPU).

Dua pilar utama **Muse7-Agency**:
- **Core Runtime & Governance**: `TaintGuard` command/secret scrubbing, `ResourceGovernor` (`/proc/meminfo` & `PSI`), `ResourceReaper`, `WaveCoordinator` (`< 235 MiB` PGID RSS cap, `0 B` di `/tmp`), `DeadEndTracker`, `FactGate` SHA-256 execution witnesses, SQLite WAL + FTS5 memory ledger, serta bilingual (ID/EN) skill routing.
- **Creator Studio (`studio`)**: 10 visual presets, 5 character presets, 21 bilingual hook formulas, `QA-01..QA-15` anti-slop linter, orkestrasi 2-fase `S00` `HOST_SYSCALL_BATCH`, stateless per-scene `FFmpeg` micro-renderer, `5D EDL` long-to-Shorts clipper, fail-closed `media_qa`, dan pengiriman atomik ke `~/workspace/your_files/`.

---

## Prompt Siap Copy-Paste ke Chat Muse AI

### Prompt 1 — Install Baru `Muse7-Agency` (VM Bersih)

Gunakan prompt ini pada VM `/home/hatch` yang belum pernah menginstal `Muse 7` maupun `Muse7-Agency`. Salin seluruh blok di bawah lalu tempel ke chat Muse AI:

```text
Install dan konfigurasi Muse7-Agency dari repositori resmi https://github.com/fahmi0812/Muse7-Agensi.git pada VM ini dengan langkah fail-closed berikut:

1. Siapkan environment bersih (wajib zero scratch di /tmp):
   unset MUSE7_HOME
   export MUSE7_DATA_DIR="$HOME/.muse7"
   export TMPDIR="$HOME/.muse7/tmp"
   mkdir -p "$TMPDIR"

2. Clone langsung ke "$HOME/Muse7-Agency" agar metadata .git tetap utuh untuk muse7update di masa depan:
   git clone https://github.com/fahmi0812/Muse7-Agensi.git "$HOME/Muse7-Agency"

3. Preview terlebih dahulu lalu jalankan installer dan wiring home:
   bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --dry-run --wire-home
   bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --wire-home
   export PATH="$HOME/.local/bin:$PATH"

4. Jalankan verifikasi nyata (FACT) tanpa skip:
   muse7agency status --json
   muse7agency doctor --fix --json   (pastikan status HEALTHY)
   bash "$HOME/Muse7-Agency/hooks/mem_pressure_guard.sh"
   python3 -W error::ResourceWarning -m unittest discover -s "$HOME/Muse7-Agency/tests"

5. Jika perintah crontab tersedia, pasang cron Hybrid Auto-Diet mengarah ke $HOME/.local/bin/muse7agency (hindari duplikasi entri):
   - 0 */6 * * * $HOME/.local/bin/muse7agency reap --prune-memory >/dev/null 2>&1
   - 0 3 * * * $HOME/.local/bin/muse7agency reap --prune-memory --compact-sessions >/dev/null 2>&1

6. Laporkan hasil akhir secara ringkas berbasis FACT (commit HEAD, path binari shim, status doctor, exit code mem_pressure_guard, hasil unittest, dan status cron).
```

---

### Prompt 2 — Update / Upgrade Otomatis (Auto-Detect `Muse7-Agency` atau `Muse 7`)

Gunakan prompt serbaguna ini jika Anda sudah pernah menginstal `Muse7-Agency` (`~/Muse7-Agency`) maupun `Muse 7` (`~/Muse_7`). Urutan deteksi wajib memeriksa `~/Muse7-Agency` lebih dulu sebelum `~/Muse_7`. Salin seluruh blok di bawah lalu tempel ke chat Muse AI:

```text
Periksa instalasi Muse di VM ini dan jalankan update atau upgrade ke Muse7-Agency (https://github.com/fahmi0812/Muse7-Agensi.git) dengan urutan deteksi WAJIB berikut (cek ~/Muse7-Agency lebih dulu sebelum ~/Muse_7):

0. Siapkan environment bersih:
   unset MUSE7_HOME
   export MUSE7_DATA_DIR="$HOME/.muse7"
   export TMPDIR="$HOME/.muse7/tmp"
   mkdir -p "$TMPDIR"
   export PATH="$HOME/.local/bin:$PATH"

1. CABANG A — Jika "$HOME/Muse7-Agency/.git" ADA (sudah memakai Muse7-Agency berbasis git):
   - Pastikan remote origin mengarah ke https://github.com/fahmi0812/Muse7-Agensi.git (perbaiki dengan git -C "$HOME/Muse7-Agency" remote set-url origin https://github.com/fahmi0812/Muse7-Agensi.git jika berbeda).
   - Jalankan:
     muse7update --check --json
   - Jika status UPDATE_AVAILABLE, jalankan:
     muse7update --dry-run --json
     muse7update --json
   - Jika muse7update keluar dengan exit code 4 (NEEDS_ADAPTATION):
     Baca "$HOME/.muse7/last_adaptation_packet.json" dan "$HOME/.muse7/dead_ends.jsonl".
     Jalankan Auto-Adaptation 1:1 (Prompt 4) untuk memulihkan dengan patch minimal; jika pivot_to_rollback=true atau tetap gagal, jalankan:
     muse7update --rollback --json

2. CABANG B — Jika "$HOME/Muse7-Agency" ADA tetapi TANPA ".git":
   - Jangan hapus "$HOME/.muse7/" (seluruh DB dan data runtime tetap aman).
   - Backup direktori kode non-git tersebut:
     BKP="$HOME/Muse7-Agency.nongit.bak"
     [ -e "$BKP" ] && BKP="$HOME/Muse7-Agency.nongit.bak.$(date +%Y%m%d_%H%M%S)"
     mv "$HOME/Muse7-Agency" "$BKP"
   - Clone ulang repositori resmi dan re-wire:
     git clone https://github.com/fahmi0812/Muse7-Agensi.git "$HOME/Muse7-Agency"
     bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --wire-home

3. CABANG C — Jika "$HOME/Muse7-Agency" BELUM ADA tetapi "$HOME/Muse_7" ADA (Upgrade Side-by-Side Muse 7 -> Muse7-Agency):
   - JANGAN ubah, timpa, atau hapus "$HOME/Muse_7" (tetap dipertahankan untuk rollback).
   - Pastikan MUSE7_HOME tidak terkunci ke Muse_7: jalankan unset MUSE7_HOME, dan bersihkan baris export MUSE7_HOME=...Muse_7 di ~/.bashrc atau ~/.profile jika ada.
   - Clone repositori resmi ke "$HOME/Muse7-Agency":
     git clone https://github.com/fahmi0812/Muse7-Agensi.git "$HOME/Muse7-Agency"
   - Preview lalu jalankan side-by-side cutover (membuat backup online muse7.v1.pre-upgrade.db, migrasi v1 -> v2, menjaga catatan user di ~/MEMORY.md, menghapus baris legacy browser-use di luar marker, menyinkronkan 24 skills tanpa menimpa skill user, dan memasang shim muse7agency serta muse7update):
     bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --dry-run --wire-home
     bash "$HOME/Muse7-Agency/scripts/deploy_to_muse.sh" --wire-home
   - Jika crontab -l tersedia dan ada entri lama yang menunjuk ke Muse_7/cli/muse7_ctl.py reap, perbarui agar memanggil $HOME/.local/bin/muse7agency reap (pertahankan jadwal 0 */6 * * * --prune-memory dan 0 3 * * * --prune-memory --compact-sessions).

4. CABANG D — Jika "$HOME/Muse7-Agency" dan "$HOME/Muse_7" KEDUANYA BELUM ADA:
   - Jalankan alur Install Baru (Prompt 1) langsung ke "$HOME/Muse7-Agency".

5. VERIFIKASI WAJIB (FACT) SETELAH SELESAI:
   muse7agency status --json
   muse7agency doctor --fix --json   (pastikan status HEALTHY)
   bash "$HOME/Muse7-Agency/hooks/mem_pressure_guard.sh"
   python3 -W error::ResourceWarning -m unittest discover -s "$HOME/Muse7-Agency/tests"

Laporkan cabang yang diambil (A/B/C/D), commit HEAD, status doctor, hasil unittest, dan status rollback point.
```

---

### Prompt 3 — Update Cepat `Muse7-Agency` (Untuk Versi Update ke Depannya)

Gunakan prompt ringkas ini untuk pembaruan rutin pada VM yang sudah aktif menjalankan `Muse7-Agency`. Salin seluruh blok di bawah lalu tempel ke chat Muse AI:

```text
Perbarui Muse7-Agency di VM ini menggunakan runner resmi muse7update:

1. Siapkan environment bersih:
   unset MUSE7_HOME
   export MUSE7_DATA_DIR="$HOME/.muse7"
   export TMPDIR="$HOME/.muse7/tmp"
   mkdir -p "$TMPDIR"
   export PATH="$HOME/.local/bin:$PATH"

2. Cek ketersediaan pembaruan dan preview diff:
   muse7update --check --json
   muse7update --dry-run --json

3. Terapkan pembaruan (otomatis git fetch, auto-stash jika perlu, git pull --ff-only, refresh izin cli/__init__.py 0644, re-wire profil home, re-sync custom-skills, refresh shim, serta menjalankan init, doctor --fix, unittest, dan mem_pressure_guard):
   muse7update --json

4. Penanganan gagal:
   - Jika keluar dengan exit code 4 (NEEDS_ADAPTATION), baca "$HOME/.muse7/last_adaptation_packet.json" dan "$HOME/.muse7/dead_ends.jsonl", lalu jalankan alur Auto-Adaptation 1:1 (Prompt 4).
   - Jika adaptasi tidak memungkinkan atau perlu kembali ke versi sebelumnya, jalankan:
     muse7update --rollback --json

5. Laporkan commit sebelum dan sesudah, status doctor, dan hasil verifikasi FACT.
```

---

### Prompt 4 — Auto-Adaptation 1:1 (Saat Update Keluar `NEEDS_ADAPTATION` Exit `4`)

Gunakan prompt ini ketika `muse7update` berhenti dengan status `NEEDS_ADAPTATION` (`exit 4`) akibat perubahan lingkungan host atau konflik lokal. Salin seluruh blok di bawah lalu tempel ke chat Muse AI:

```text
muse7update berhenti dengan exit code 4 (NEEDS_ADAPTATION). Lakukan pemulihan Auto-Adaptation 1:1 dengan patch minimal tanpa mengubah tujuan maupun perilaku kontrak Muse7-Agency:

1. Inspeksi kegagalan terlebih dahulu:
   - Baca "$HOME/.muse7/last_adaptation_packet.json" dan "$HOME/.muse7/dead_ends.jsonl".
   - Periksa stage, error_summary, failed_checks, attempt_count, dan pivot_to_rollback.
   - Jika pivot_to_rollback bernilai true, hentikan percobaan patch dan langsung jalankan:
     muse7update --rollback --json

2. Terapkan patch minimal dengan menjaga seluruh invarian keras 1:1:
   - Zero mandatory external pip dependencies (100% Python 3.12+ stdlib + SQLite + FFmpeg + POSIX Bash).
   - Zero `from __future__ import annotations` dan zero top-level `import PIL`.
   - Patuhi arsitektur 4-layer DAG (Layer 0 <- Layer 1 <- Layer 2 <- Layer 3; tanpa reverse/cross-layer import).
   - `cli/__init__.py` wajib berizin 0644 (non-executable).
   - Zero forbidden substrings di `tools/` dan `cli/`.
   - Pertahankan budget memori & scratch: `rss_budget_mib: 235`, `self_rss_target_mib: 40`, `0 B` di `/tmp` (`TMPDIR=$HOME/.muse7/tmp`).
   - Pertahankan `FactGate` fail-closed, `FFmpeg` caption cascade (`ass -> drawtext -> pil`), zero retry pada `403 video_not_available`, dan zero CAPTCHA bypass.

3. Verifikasi ulang seluruh suite wajib lulus sebelum menyatakan pulih:
   python3 -W error::ResourceWarning -m unittest discover -s "$HOME/Muse7-Agency/tests"
   python3 "$HOME/Muse7-Agency/cli/muse7_ctl.py" doctor --fix --json   (wajib HEALTHY)
   bash "$HOME/Muse7-Agency/hooks/mem_pressure_guard.sh"

4. Jika salah satu cek masih gagal dan mendekati batas dead-end, segera rollback:
   muse7update --rollback --json

5. Laporkan FACT hasil audit packet, perubahan minimal yang diterapkan (atau status rollback), dan output verifikasi akhir.
```

---

## Manual CLI Setup, Update & Rollback

### Install Baru atau Side-by-Side Cutover

```bash
git clone https://github.com/fahmi0812/Muse7-Agensi.git ~/Muse7-Agency
bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --dry-run --wire-home
bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --wire-home
```

Saat dijalankan pada VM yang sebelumnya memakai `~/Muse_7`, `deploy_to_muse.sh --wire-home` memasang ke `~/Muse7-Agency` secara side-by-side **tanpa mengubah `~/Muse_7`**:
- Membuat backup online write-once dari ledger `v1` di `~/.muse7/backups/muse7.v1.pre-upgrade.db` dan menjalankan migrasi aditif SQLite `v1 -> v2`.
- Memperbarui blok `<!-- MUSE7:BEGIN -->` pada `~/AGENTS.md`, `~/IDENTITY.md`, `~/SOUL.md`, dan `~/MEMORY.md`, sambil mempertahankan seluruh catatan user dan membersihkan baris legacy `browser-use` di luar marker.
- Memasang shim `~/.local/bin/muse7agency` dan `~/.local/bin/muse7update`, serta menyalin 24 playbook `SKILL.md` terkelola sebagai file reguler ke `~/workspace/custom-skills/` yang dilacak oleh `~/.muse7/workspace_skills_manifest.json` (skill buatan user tidak pernah ditimpa).

### Update Rutin & Rollback `muse7update`

```bash
muse7update --check --json
muse7update --dry-run --json
muse7update --json
muse7update --rollback --json
```

### Rollback Cutover Side-by-Side

Untuk kembali ke instalasi `~/Muse_7` sebelumnya sambil tetap mempertahankan memori pasca-cutover dan capability locks:

```bash
bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --rollback-cutover
```

Untuk sekaligus mengembalikan `muse7.db` ke snapshot `v1` pra-upgrade (menyimpan `muse7.v2.pre-rollback.db` terlebih dahulu):

```bash
bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --rollback-cutover --restore-v1-db
```

---

## Prompt Buat Video di Chat Muse AI (CUJ 2–4)

- **CUJ 2 (AI-Illustrated Short Video)**:
  > *"Buatkan video 30 detik gaya cyber-forensics tentang cara kerja virtio balloon di Linux, pakai ilustrasi AI dan render sampai jadi MP4."*
- **CUJ 3 (Zero-API Offline Programmatic Motion Graphics)**:
  > *"Buatkan video explainer 20 detik mode programmatic gaya line-diagram tentang kenapa swap di Linux VM memicu latensi tinggi, langsung render."*
- **CUJ 4 (`5D EDL` Long-Video to Shorts Clipper)**:
  > *"Potong video ~/workspace/podcast.mp4 menggunakan ~/workspace/podcast.srt menjadi 3 Shorts vertikal 9:16 terbaik dan kirim ke your_files."*

---

## Ringkasan Arsitektur

| Layer | Modul | Tanggung Jawab |
| :--- | :--- | :--- |
| **Layer 3** | `cli/muse7_ctl.py`, `scripts/muse7agency`, `scripts/muse7update` | Unified CLI (`status`, `route`, `run-gated`, `verify`, `update`, `studio ...`) |
| **Layer 2** | `tools/*.py`, `studio/{presets,hooks,episodes,brief_compiler,prompt_compiler,linter,edl_clipper,ffmpeg_renderer,delivery}.py` | Diagnostik, home wiring, self-update, perencanaan `QA-01..QA-15`, rendering `FFmpeg`, `5D EDL` clipping, pengiriman atomik |
| **Layer 1** | `core/{taint_guard,resource_governor,resource_reaper,dead_ends,factgate,wave_coordinator}.py`, `memory/ledger_fts5.py`, `registry/*` | Security scrubbing, kontrol RSS/PSI, witnesses, memori FTS5, capability locks, router skill bilingual |
| **Layer 0** | `core/config.py`, `core/db.py`, `studio/contracts.py` | Konfigurasi path, migrator SQLite WAL `v1 -> v2`, stdlib dataclasses (`ExitCode`, `EpisodeState`, `CLIEnvelope`) |

Lihat [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) untuk detail state machine, skema `HOST_SYSCALL_BATCH`, model memori `FFmpeg`, aturan `QA-01..QA-15`, dan skema SQLite `v2`, serta [docs/REFERENCE-LEDGER.md](docs/REFERENCE-LEDGER.md) untuk catatan provenance SPDX.

---

## Referensi CLI

### Core Runtime (`muse7agency` / `python3 cli/muse7_ctl.py`)
- `init [--json]` — Inisialisasi skema SQLite `v2`, indeks skill FTS5, dan probe kapabilitas (`media.generate_video` terkunci pada region `403`).
- `status [--json]` / `govern` — Cek self RSS (`< 40 MiB`), `MemAvailable`, `PSI`, swap %, dan keputusan governor.
- `doctor --fix [--json]` — Self-heal DB/indeks, probe `FFmpeg`/`ffprobe`/caption tiers, cek byte budget konfigurasi dan aset.
- `route "<query>" [--top 5] [--json]` — Routing skill bilingual ID/EN BM25 pada 24 skill lokal dan katalog eksternal.
- `run-gated --task-key <key> [--evidence-id <id> --watch <paths...>] -- <cmd>` — Eksekusi di bawah `TaintGuard`, `WaveCoordinator`, dan `FactGate`.
- `verify [--evidence-id <id> | --diff --strict] [--json]` — Verifikasi SHA-256 execution witnesses atau hygiene git diff ketat.
- `reap [--prune-memory] [--compact-sessions]` — Pembersihan proses yatim/tmp/GC serta pemangkasan & kompaksi memori berkala.
- `mem-add`, `mem-search`, `mem-forget`, `dead-end-reset`, `scan-sec`, `inspect`, `media-qa`, `humanize`, `research-ingest`, `forge-skill`, `acquire-skill`, `wire-home`, `update`.

### Creator Studio (`muse7agency studio ...`)
- `studio presets [--kind style|character] [--json]`
- `studio hooks [--topic TEXT] [--category C] [--funnel F] [--lang id|en] [--limit 3] [--json]`
- `studio brief (--spec-file PATH | --prompt TEXT) [--mode hybrid_ai|programmatic] [--style PRESET] [--aspect 9:16|16:9] [--duration 30] [--json]`
- `studio lint <episode_id> [--json]`
- `studio step --episode <id> [--audio PATH] [--force-720p] [--reconcile-fallback] [--mark-refused S01] [--json]`
- `studio render <episode_id> [--audio PATH] [--force-720p] [--json]`
- `studio verify-media <target.mp4> [--audio-mode speech|lavfi_ambient] [--sheet-out PATH] [--json]`
- `studio deliver <episode_id> [--dest-dir DIR] [--json]`
- `studio clip --source <video.mp4> [--transcript <file>] [--extract] [--top-k 3] [--aspect 9:16|16:9] [--reframe pillarbox|crop] [--json]`
- `studio list [--json]` / `studio show <episode_id> [--json]`

---

## Lisensi

Copyright (c) 2026 fahmi0812. Lisensi MIT.
