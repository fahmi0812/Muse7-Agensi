# Muse7-Agency Operating Rules

- **Paths & Storage**: Code `.` (`$MUSE7_HOME`) | Data `~/.muse7` (`$MUSE7_DATA_DIR`) | Ledger `~/.muse7/muse7.db` | Scratch `TMPDIR=$MUSE7_DATA_DIR/tmp` (`0` B on `/tmp`).
- **Core Runtime (`cli/muse7_ctl.py` / `muse7agency`)**: `status`, `route`, `run-gated`, `verify [--diff --strict]` (`FactGate` `ATTESTED` FACT), `doctor --fix --json`, `wire-home`, `reap`, `mem-add`, `mem-search`, `mem-forget`, `dead-end-reset`, `scan-sec`, `forge-skill`, `acquire-skill`.
- **Creator Studio (`studio`)**: `brief`/`lint`/`critic`/`iterate`/`learn`/`rules`/`publish`, `step` (`exit 10` `<=4` `S00`), `render`, `clip`, `verify-media`, `deliver`, `research`, `export-prompt`.
- **Hard Policy Gates**: Zero retry/bypass on `403 video_not_available` (`capabilities.locked=1`); zero CAPTCHA bypass; human `A5` gate before external posting; final attested outputs delivered atomically to `~/workspace/your_files/`.
- **Resilience & Self-Update**: `DeadEndTracker` (fail 2x pivot, 3x skip, identical 2x abort); guard `hooks/mem_pressure_guard.sh` (`<235 MiB` PGID RSS); `muse7update --json` / `--rollback`.
- **Creator Hub**: `/ugc <cmd>` -> `muse7agency ugc <cmd> --json` (menu|setup|wild|adjustview|testreview|backup); `onboard --check --json`; `capsule export|import`.
- **Komik Bersuara**: skill `custom-skills/muse7-manhwa-comic/SKILL.md` + `studio/comic_plan.py`; onboarding 2 pilihan (UGC/Komik Bersuara), gate G1-G6, quote dulu, video AI OFF.
