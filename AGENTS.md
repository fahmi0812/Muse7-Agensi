# Muse7-Agency Operating Rules

- **Paths & Storage**: Code `.` (`$MUSE7_HOME`) | Data `~/.muse7` (`$MUSE7_DATA_DIR`) | Ledger `~/.muse7/muse7.db` | Scratch `TMPDIR=$MUSE7_DATA_DIR/tmp` (`0` B on `/tmp`).
- **Core Runtime (`cli/muse7_ctl.py` / `muse7agency`)**: `status`, `route`, `run-gated`, `verify [--diff --strict]` (`FactGate` `ATTESTED` FACT), `doctor --fix --json`, `wire-home`, `reap`, `mem-add`, `mem-search`, `mem-forget`, `dead-end-reset`, `scan-sec`, `forge-skill`, `acquire-skill`.
- **Creator Studio (`studio`)**: `studio brief` (`--spec-file` / `--prompt`), `studio lint` (`QA-01..QA-15`), `studio step` (coroutine `exit 10` + `host_syscall_batch.json` `<=4` calls anchored to `S00`), `studio render`, `studio clip` (`5D EDL`), `studio verify-media`, `studio deliver`, `studio research`, `studio export-prompt`.
- **Hard Policy Gates**: Zero retry/bypass on `403 video_not_available` (`capabilities.locked=1`); zero CAPTCHA bypass; human `A5` gate before external posting; final attested outputs delivered atomically to `~/workspace/your_files/`.
- **Resilience & Self-Update**: `DeadEndTracker` (fail 2x pivot, 3x skip, identical 2x abort); guard `hooks/mem_pressure_guard.sh` (`<235 MiB` PGID RSS); `muse7update --json` / `--rollback`.
- **Creator Hub**: `/ugc <cmd>` -> `muse7agency ugc <cmd> --json` (menu|setup|wild|adjustview|testreview|backup); `onboard --check --json`; `capsule export|import`.
- **Manhwa/Manga Comic**: skill `custom-skills/muse7-manhwa-comic/SKILL.md` (gate G1-G6, cast inti 5, panel 9:16 satu-satu, quote sebelum generate berbayar, video AI default OFF); onboarding langkah 1 menanyakan jalur kreator (UGC / manhwa-manga / keduanya) dan mesin (`full_muse` | `mix` | `full_elevenlabs`).
