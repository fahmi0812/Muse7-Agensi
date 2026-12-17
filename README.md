# Muse7-Agency

![Muse7-Agency Logo](Logo/Muse7logo.png)

**Muse7-Agency** is a zero-`pip` Python 3.12+ standard-library autonomous runtime harness and `.mp4` video production engine built for constrained Linux VMs (`/home/hatch` under `virtio_balloon` memory pressure, `1.5`-core CPU cgroup throttle, no local Chromium/Playwright, and no GPU).

It unifies:
- **Core Runtime & Governance**: `TaintGuard` command/secret scrubbing, `ResourceGovernor` (`/proc/meminfo` & `PSI`), `ResourceReaper`, `WaveCoordinator` (`< 235 MiB` PGID RSS cap, `0 B` on `/tmp`), `DeadEndTracker`, `FactGate` SHA-256 execution witnesses, SQLite WAL + FTS5 memory ledger, and bilingual (ID/EN) skill routing.
- **Creator Studio (`studio`)**: 10 visual presets, 5 character presets, 21 bilingual hook formulas, `QA-01..QA-15` anti-slop linter, 2-phase `S00` `HOST_SYSCALL_BATCH` orchestration, stateless per-scene `FFmpeg` micro-renderer, `5D EDL` long-to-Shorts clipper, fail-closed `media_qa`, and atomic delivery into `~/workspace/your_files/`.

---

## One-Command Setup on `/home/hatch`

Clone directly to `~/Muse7-Agency` and run the fail-closed installer with home wiring:

```bash
git clone https://github.com/fahmi0812/Muse7-Agensi.git ~/Muse7-Agency && bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --wire-home
```

### Side-by-Side Upgrade from `~/Muse_7` & Safe Rollback

`deploy_to_muse.sh --wire-home` installs side-by-side into `~/Muse7-Agency` **without modifying `~/Muse_7`**:
- Creates a write-once online backup of an existing `v1` ledger at `~/.muse7/backups/muse7.v1.pre-upgrade.db` and applies additive `v1 -> v2` SQLite migrations.
- Updates `<!-- MUSE7:BEGIN -->` blocks inside `~/AGENTS.md`, `~/IDENTITY.md`, `~/SOUL.md`, and `~/MEMORY.md`, preserving all user notes and stripping legacy `browser-use` outside-marker lines.
- Installs `~/.local/bin/muse7agency` and `~/.local/bin/muse7update` shims, and copies 24 managed `SKILL.md` playbooks as regular files into `~/workspace/custom-skills/` tracked by `~/.muse7/workspace_skills_manifest.json` (user-authored skills are never overwritten).

To roll back to the previous `~/Muse_7` setup while keeping post-cutover memories and capability locks intact:

```bash
bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --rollback-cutover
```

To also revert `muse7.db` back to the `v1` pre-upgrade snapshot (first saving `muse7.v2.pre-rollback.db`):

```bash
bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --rollback-cutover --restore-v1-db
```

---

## Muse AI Chat Prompts (CUJ 2–4)

- **CUJ 2 (AI-Illustrated Short Video)**:
  > *"Buatkan video 30 detik gaya cyber-forensics tentang cara kerja virtio balloon di Linux, pakai ilustrasi AI dan render sampai jadi MP4."*
- **CUJ 3 (Zero-API Offline Programmatic Motion Graphics)**:
  > *"Buatkan video explainer 20 detik mode programmatic gaya line-diagram tentang kenapa swap di Linux VM memicu latensi tinggi, langsung render."*
- **CUJ 4 (`5D EDL` Long-Video to Shorts Clipper)**:
  > *"Potong video ~/workspace/podcast.mp4 menggunakan ~/workspace/podcast.srt menjadi 3 Shorts vertikal 9:16 terbaik dan kirim ke your_files."*

---

## Architecture Summary

| Layer | Modules | Responsibility |
| :--- | :--- | :--- |
| **Layer 3** | `cli/muse7_ctl.py`, `scripts/muse7agency`, `scripts/muse7update` | Unified CLI (`status`, `route`, `run-gated`, `verify`, `studio ...`) |
| **Layer 2** | `tools/*.py`, `studio/{presets,hooks,episodes,brief_compiler,prompt_compiler,linter,edl_clipper,ffmpeg_renderer,delivery}.py` | Diagnostics, home wiring, self-update, `QA-01..QA-15` planning, `FFmpeg` rendering, `5D EDL` clipping, atomic delivery |
| **Layer 1** | `core/{taint_guard,resource_governor,resource_reaper,dead_ends,factgate,wave_coordinator}.py`, `memory/ledger_fts5.py`, `registry/*` | Security scrubbing, RSS/PSI control, witnesses, FTS5 memory, capability locks, bilingual skill router |
| **Layer 0** | `core/config.py`, `core/db.py`, `studio/contracts.py` | Path config, SQLite WAL `v1 -> v2` migrator, stdlib dataclasses (`ExitCode`, `EpisodeState`, `CLIEnvelope`) |

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the state machine, `HOST_SYSCALL_BATCH` schema, `FFmpeg` memory model, `QA-01..QA-15` rules, and SQLite `v2` schema.

---

## CLI Command Reference

### Core Runtime (`muse7agency` / `python3 cli/muse7_ctl.py`)
- `init [--json]` — Initialize SQLite `v2` schema, FTS5 skill index, and capability probes (`media.generate_video` locked on region `403`).
- `status [--json]` / `govern` — Check self RSS (`< 40 MiB`), `MemAvailable`, `PSI`, swap %, and governor decision.
- `doctor --fix [--json]` — Self-heal DB/indexes, probe `FFmpeg`/`ffprobe`/caption tiers, check config/asset byte budgets.
- `route "<query>" [--top 5] [--json]` — Bilingual ID/EN BM25 skill routing across 24 local skills + external catalog.
- `run-gated --task-key <key> [--evidence-id <id> --watch <paths...>] -- <cmd>` — Run under `TaintGuard`, `WaveCoordinator`, and `FactGate`.
- `verify [--evidence-id <id> | --diff --strict] [--json]` — Verify SHA-256 execution witnesses or strict git diff hygiene.
- `mem-add`, `mem-search`, `mem-forget`, `reap`, `dead-end-reset`, `scan-sec`, `inspect`, `media-qa`, `humanize`, `research-ingest`, `forge-skill`, `acquire-skill`, `wire-home`, `update`.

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
