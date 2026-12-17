---
name: code-factgate
domain: software_engineering
description: Enforce deterministic FactGate witness verification, anti-forgery, anti-laundering, and strict diff hygiene.
---

# Code FactGate Skill

Run verification gates with cryptographic witness tracking and zero-trust diff checks before claiming completion.

## Execution & Anti-Forgery (`run-gated`)
- Always attach `--evidence-id <id> --watch <files>` when proving code changes via `python3 cli/muse7_ctl.py run-gated`.
- Shell masking (`|| true`, `; :`, `; exit 0`, `! cmd`, `& wait`) and pipes without active `pipefail` are rejected (`exit 5`).
- Trivial/read-only commands (`rg`, `grep`, `echo`, `--version`, inline `python -c` / `node -e`) cannot attest evidence (`exit 5`).
- High-watermark anti-laundering: once `evidence_id` records a `test` failure (`FAILED`), only a passing `test` command can recover it to `ATTESTED`.

## Diff Hygiene & Regression Rules
- Before finalizing any code edit, run `python3 cli/muse7_ctl.py verify --diff --strict --json`.
- Fix any newly added lint/type suppressions or swallowed exceptions; review `+added / -deleted` net delta to avoid bloat.
- Whenever fixing a bug or hitting a `DeadEndTracker` trigger, add a deterministic regression test ("Never Correct Twice").
- Verify all witness entries pass (`python3 cli/muse7_ctl.py verify`, exit `0`; fails on `STALE`, `FAILED`, or `BLOCKED`).
