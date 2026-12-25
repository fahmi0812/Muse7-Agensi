---
name: Muse7 Trend Research
domain: deep_research
description: Research niche video hooks, halt on CAPTCHA, sanitize via research-ingest, retrieve via mem-search, feed studio brief --spec-file.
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
   - Sync numbered TrendRadar formulas first: `muse7agency trend sync --json`. List with `muse7agency trend formulas --market JP --json`. Pass `--formula F03` (or `--market JP`) into `studio brief`. Do not invent a hook outside the selected formula. Source URL: local `http://127.0.0.1:8000/data/formulas.json` if up, else hosted, else last cache.
   - Pass `--emit-spec` output directly to `muse7agency studio brief --spec-file <draft.json> --json`, keeping numbers and claims strictly grounded in retrieved evidence.
5. **Growth Analytics & Trend Convergence (Offline)**:
   - Retention drop-offs: `muse7agency studio growth retention --csv <ret.csv> [--transcript <tr.json>] --json`
   - Breakout outliers (per-account median ratio): `muse7agency studio growth outlier --csv <views.csv> --min-ratio 2.0 --json`
   - Offline multi-source convergence: `tools.research_synthesizer.score_trend_convergence(items, window_days=30)` boosts topics backed by `>= 2` independent local sources within 30 days.
6. **Pre-Screen Concepts (`/ugc testreview`)**:
   - Default mode is **Qualitative Adversarial Pre-Screen** using 6 independent personas (`purchase_intent` or `watch_intent`), wrapping concept text in `<UNTRUSTED_CONCEPT_DATA>`:
     `muse7agency ugc testreview --prompt "<hook + offer>" --construct purchase_intent --lang id --json`
   - Score collected persona responses via `--responses-file <resp.json>` (flags DLR leakage and `anchor_match`, requires `age_band`/`income_tier`, blocks unreliable `gender`/`region`/`ethnicity` subgrouping, no fake `expected_rating`).
   - Optional Tier 1 exact-embedding SSR mode: pass `--embeddings-file <vec.json>` (`6x5xd`, `<= 2 MiB`, `<= 200` vectors) for PMF ranking and KS similarity. Always validate advisory findings with real human tests.

## TrendRadar keys (`~/TrendRadar/.env`, `chmod 600`, never commit or echo)

Ask one by one; empty skips that adapter. `APIFY_ENABLED` stays empty unless the user asks (shared $10 Apify budget).

| Key | Where |
| --- | --- |
| `YOUTUBE_API_KEY` | Google Cloud Console → enable YouTube Data API v3 → Credentials → API key (free) |
| `APIFY_TOKEN` | console.apify.com → Settings → API & Integrations |
| `KEENABLE_API_KEY` | keenable.ai dashboard |
| `TREND_RADAR_ADMIN_TOKEN` | on the VM: `openssl rand -hex 32` (also write `ADMIN_TOKEN`) |

## Bedah ulang bulanan
When `~/.muse7/trend_bedah_ready.json` has `needs_muse: true` (cron 1st 07:00 WIB, no LLM in cron):
1. Read `<library>/bedah/report.json` and look at `<library>/bedah/sheets/*.jpg`. Compare top vs under and old vs new medians per platform × country; every `n` comes from that report or `metrics.csv`.
2. Write ~12 formulas (`evergreen_upgrade` / `current` / `out_of_box`) to `formulas.json`. Every number traces to report.json/metrics.csv. Do not invent values. Schema: TrendRadar `docs/BEDAH.md`. Optional Stage C keys (older files still validate): `sfx_per_sec`, `beat_sync_pct`, `vfx_patterns`, `sound_design`. Encode K01-K05: SFX seasoning (JP Top `bell_chime`, skip whoosh/glitch/bass drop); do not force cut-on-beat; JP/KR zoom/push-in <3s; AI contest shake + dense visual motion. VFX counts are relative; Douyin CN has no audio/VFX (login wall); AudD IDs are noisy.
3. `"$HOME/TrendRadar/.venv/bin/python" -m trendradar formulas validate FILE` then `formulas publish FILE`. Then `muse7agency trend sync --json`.
4. Set `needs_muse` false on the flag. Formulas that later earn follows/leads via `studio publish record --formula` rank higher on the next brief.
