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
3. **Retrieve & Feed Into Brief (`mem-search` -> `studio brief`)**:
   - Query stored patterns anytime via `muse7agency mem-search "trend <niche>" --json` and check proven hook structures via `muse7agency studio hooks --topic "<niche>" --json`.
   - Map verified findings into `brief_6slot` (`hook_tension`, `proof_evidence`) inside a `--spec-file` JSON for `muse7agency studio brief`, keeping numbers and claims strictly grounded in retrieved evidence.
