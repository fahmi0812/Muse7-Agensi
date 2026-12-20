---
name: Muse7 Trend Research
domain: deep_research
description: Research recent niche video hooks, halt on CAPTCHA, sanitize via research-ingest, retrieve via mem-search, and feed studio brief --spec-file.
---

# Muse7 Trend Research

Gather grounded niche video trends and hook mechanics without violating anti-bot boundaries or polluting prompt context.

## Workflow
1. **Bounded Niche Research**:
   - Inspect public niche discussions or user-provided URLs/notes for concrete hook openings, audience objections, and proof artifacts.
   - **Hard Stop on CAPTCHA**: On any CAPTCHA, Cloudflare Turnstile, or anti-bot wall, halt immediately (`BLOCKED_CAPTCHA`) with zero bypass or solver attempts.
2. **Sanitize & Persist (`research-ingest`)**:
   - Ingest raw findings via:
     `muse7agency research-ingest --url <url> --topic "trend:<niche>" --input <file> --json`
   - `TaintGuard` strips prompt injections and secrets, while `MemoryStore` stores entries with 30-day (`720h`) TTL under `research:trend:<niche>`.
3. **Offline Creative Research Engine (`studio research`)**:
   - Analyze user-provided CSV/JSON ad or creative exports (`<= 2 MiB`, `<= 500` rows, fail-closed on symlinks/secrets/CAPTCHA) with deterministic `0..8` scoring, 4-beat extraction (`Hook/Lead/Body/Close`), and a `3x9` angle-hook matrix (`9` unique `H01..H21` IDs):
     `muse7agency studio research --input <export.csv> --niche "<niche>" --product-facts "<verified facts>" --lang id --emit-spec <draft.json> --angle 1 --framing faceless_topdown --persist-memory --json`
   - On CAPTCHA markers, `studio research` halts immediately (`exit 4`, `BLOCKED_CAPTCHA`) without bypass.
   - Use `--persist-memory` to store a 14-day (`336h`) FTS5 summary under `research:trend:<slug>`, and review the shell-safe `forge_skill_suggestion` if the niche deserves a dedicated playbook skill.
4. **Retrieve & Feed Into Brief (`mem-search` -> `studio brief`)**:
   - Query stored patterns anytime via `muse7agency mem-search "trend <niche>" --json` and check proven hook structures via `muse7agency studio hooks --topic "<niche>" --json`.
   - Pass `--emit-spec` output directly to `muse7agency studio brief --spec-file <draft.json> --json`, keeping numbers and claims strictly grounded in retrieved evidence.
