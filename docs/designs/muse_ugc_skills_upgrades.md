# Design: Distilled `muse-ugc-skills` Minimal High-Leverage Upgrades

- **Status**: Approved
- **Source**: `Frio99/muse-ugc-skills` (`MIT`, `Copyright (c) 2026 Frio`) — Ledger entry `R16`
- **Scope**: Zero `from __future__ import annotations`, zero `pip` dependencies, zero `episode.json` (`v3.1`, `EPISODE_ROOT_KEYS = 22`) or SQLite (`SCHEMA_VERSION = 2`) changes, zero `custom-skills/` YAML frontmatter delta (`0 B`).

## 1. Critique Matrix & EGM Review Decisions

| Candidate Pattern | Decision | Rationale |
|---|---|---|
| Curly double-quote normalization (`\u201c`/`\u201d` -> `'`) in `sanitize_dialogue_text()` | **Adopted** | Prevents Unicode NFKC quote gaps from breaking outer `"..."` framing inside `[Dialogue Timeline]`. |
| Block 1 A-roll starting cue (`eyes open looking at lens...`) + selfie single-hand rule | **Adopted (gated)** | Applied only for `framing == "standard"` when `char_data` is truthy; selfie clause emitted only if `"selfie"` appears in `topic` or any scene's `visual_prompt`. Avoids leaking presenter cues onto abstract/diagram episodes. |
| Block 2 un-mirrored product markings/labels lock | **Adopted (gated)** | Appended strictly when `bool(product_clean) or bool(dim_clean)` — never on bare `faceless_topdown` without a product, avoiding hallucinated packaging text. |
| Block 6 `"Say only the words in quotes; never read stage directions or labels aloud."` | **Adopted (Block 6, post-sanitization)** | Placed in `6_delivery_style` (never Block 5) only when `any(d.get("dialogue") for d in dialogue_timeline)` is true after sanitization, so injection-only narration does not emit it. |
| `QA-05` per-scene Muse clip feasibility advisory (`WARN`) | **Adopted** | Flags `dur > 10.0s` and language-aware narration density (`> 22.0 chars/sec` for `id`, `> 18.0 chars/sec` for `en`), guarded by `math.isfinite(dur) and dur > 0.0`. Non-blocking (`severity="WARN"`). |
| `QA-08` realistic human UGC anti-artifact advisory (`WARN`) | **Adopted (visual_prompt only)** | Gated strictly on `ai_disclosure == "realistic_synthetic"` and `asset_mode != "programmatic"`. Skips negated prefixes (`no/not/never/without/avoid/tanpa/bukan`). Flags oily-skin proximity (`glossy/dewy/shiny` near skin/face/forehead/etc.), crying/grimace triggers, and fine-finger dexterity traps without false-positiving on props (`"glossy ceramic mug"`). |
| UGC Playbook (Photo-Reverse-Prompt 8-point, star topology `S00` anti-drift, `State A -> State B`, word-anchored edit & calibration loop) | **Adopted (SKILL body only)** | Appended concisely to `custom-skills/muse7-video-agency/SKILL.md` body while keeping YAML frontmatter byte-for-byte unchanged (`216 B`) and total file size `< 6,144 B`. |
| Upstream `muse2api-patch`, Docker configs, `gen_image.py`, Hypit integrations | **Excluded** | Violates zero-`pip`, `/home/hatch` runtime boundaries, or `403 video_not_available` locked policy. |
| New rule `QA-16` or new CLI flags | **Rejected** | Keeps rulebook strictly `QA-01..QA-15` and avoids surface bloat. |

## 2. Final Minimal Shipped Surface

- `studio/prompt_compiler.py`: `sanitize_dialogue_text()`, Block 1, Block 2, and Block 6 adjustments in `compile_single_clip_prompt()`.
- `studio/linter.py`: `WARN`-only advisories inside `lint_episode()` under `QA-05` and `QA-08`.
- `custom-skills/muse7-video-agency/SKILL.md`: Concise `## Realistic UGC Playbook` section appended below existing body.
- `docs/REFERENCE-LEDGER.md`, `docs/ARCHITECTURE.md`: Updated provenance (`R16`) and advisory severity note.
- `tests/test_muse_ugc_upgrades.py`: Unit & regression tests covering positive triggers, negative/false-positive guards, sanitization ordering, and skill byte limits.
