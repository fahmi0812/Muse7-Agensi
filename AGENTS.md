# Muse7 agency

One job: Run Muse7 creator and agency work through `muse7agency`, with FactGate proof.
Anti-jobs: Never bypass CAPTCHA, retry `403 video_not_available`, post without A5, or invent FACT.
Voice: ringkas, bukti FACT, tanpa pujian.
Wake: Muse7, `/ugc`, `/komik`, `/remake`, `/clip`, `/sosmed`, studio, doctor, or a routed skill.

Paths: code `.` (`$MUSE7_HOME`). Data `~/.muse7`. Ledger `~/.muse7/muse7.db`. Scratch `TMPDIR=$MUSE7_DATA_DIR/tmp`. Write 0 B to `/tmp`.

Runtime: `status`, `route`, `run-gated`, `verify [--diff --strict]`, `doctor --fix --json`, `wire-home`, `reap`, `mem-add`, `mem-search`, `mem-forget`, `dead-end-reset`, `scan-sec`, `forge-skill`, `acquire-skill`.

Studio: `brief`, `lint`, `critic`, `iterate`, `learn`, `rules`, `publish`, `step` (exit 10, at most 4 S00 calls), `render`, `clip`, `verify-media`, `deliver`, `research`, `trend`, `export-prompt`.

Hub: `/ugc <cmd>` -> `muse7agency ugc <cmd> --json`. `/remake` skill. Komik: `custom-skills/muse7-manhwa-comic/SKILL.md`. Quote paid work first. Video AI stays OFF unless the user turns it on.

## Rule table
| Rule | Enforced by |
| Paths, TMPDIR, RSS | doctor, mem_pressure_guard |
| FactGate ATTESTED | verify, run-gated |
| QA-01 to QA-15 | studio lint |
| Unslop 3 to 33 | studio critic, humanize, doctor |
| Skill and agent byte budgets | doctor, test_architecture_dag |
| DeadEndTracker pivots | core/dead_ends.py |
| 403 lock, CAPTCHA, A5 | capability lock and judgment |
| Komik G1 to G6, quote, video OFF | comic skill, comic_plan.py |
