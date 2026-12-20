# Design Spec: X Creator Intelligence Upgrades (Camera-Emotion Grammar, 7-Block Single-Clip Prompting & Offline Research Engine)

- **Status**: Approved
- **Scope**: Dual-target `camera_4axis.json` + `QA-02` camera concreteness lint, `compile_single_clip_prompt` (`studio export-prompt`), offline creative research engine (`studio/research.py`, `studio research`), `tools/skill_forge.py` hardening, and budget-safe skill/doc/synonym wiring.
- **Hard Invariants**: Zero `pip` packages (100% Python 3.12+ stdlib), zero `from __future__ import annotations`, zero top-level `PIL` imports, strict 4-layer unidirectional DAG (`tests/test_architecture_dag.py`), zero `except ...: pass`, zero `ResourceWarning`, `< 40 MiB` CLI self-RSS, `< 235 MiB` PGID RSS, `0` B on `/tmp`, unchanged `custom-skills/` YAML frontmatter aggregate (`4,407 B < 4,800 B`), `AGENTS.md <= 1,600 B`, total core `< 4,096 B`, `home_wiring` blocks `<= 3,800 B`.

---

## 1. Dual-Target Camera-Emotion Grammar (`assets/camera_grammars/camera_4axis.json`)

- **Structure**: 14 bounded camera moves:
  - `8` `cycle_default: true` editorial presets (`push_in_subtle`, `pull_out_reveal`, `pan_left_editorial`, `pan_right_editorial`, `drift_up_hero`, `drift_down_detail`, `dutch_micro_tension`, `static_breathing`) used by `_build_camera_cycle()` in `studio/brief_compiler.py`.
  - `6` `cycle_default: false` specialized video-gen presets (`static_lock_off`, `topdown_lock_off`, `slow_orbit`, `lateral_dolly`, `subtle_handheld`, `front_tracking`) selected explicitly via spec or framing.
- **Fields**: Every entry pairs FFmpeg 4-axis bounds (`zoom_start/end in [1.00, 1.25]`, `|pan| <= 0.12`, `|roll_deg| <= 3.0`, `min_zoom >= 1.08` when `|roll_deg| >= 0.1`, non-zero delta `>= 0.03` zoom or `>= 0.02` pan) with `emotion_intent`, `prompt_directive`, and `cycle_default`.
- **Hydration & Separation**:
  - `studio/brief_compiler.py`: `compile_from_spec()` merges omitted numeric camera fields from `camera_4axis.json` when a scene specifies `{"motion": "<preset>"}`.
  - `studio/linter.py`: `QA-02` rejects vague camera buzzwords (`"cinematic camera movement"`, `"gerakan sinematik"`, etc.) unless paired with a concrete camera move (`push-in`, `slow orbit`, `lateral dolly`, `static lock-off`, `top-down`, etc.), while never false-positiving on normal scene descriptions without camera phrasing.
  - `studio/prompt_compiler.py`: `compile_host_syscall_batch()` stays still-image-only (no video-motion directives); `export_external_prompts()` enriches each scene with `camera_motion`, `emotion_intent`, `camera_directive`, and `video_prompt`.

---

## 2. 7-Block Single-Clip Prompt Compiler (`studio/prompt_compiler.py`, `studio export-prompt`)

- **Blocks**: Compiles any validated episode into 7 explicit sections (`[1. Character & Voice]`, `[2. Scene & Physics]`, `[3. Lighting]`, `[4. Camera]`, `[5. Visual Timeline]`, `[6. Delivery Style]`, `[7. Negatives]`) plus `[Dialogue Timeline]` and optional `[Reference Assets]`.
- **Integer-Tenths (`0.1s`) Cumulative Timeline**: Computes cumulative tenths from raw scene durations (`total_tenths = max(len(scenes), round(total_raw * 10))`) so an exact `30.00s` 8-scene episode ends at `30.0s` (`over_30s_cap=False`) without floating-point accumulation drift.
- **30s Stability Cap**: Flags `over_30s_cap=True` with warning when `total_tenths > round(max_duration_sec * 10)`. CLI `studio export-prompt --format single-clip --strict-cap` exits `12` (`ExitCode.MEDIA_RENDER_OR_QA_FAILED`) with `status="SINGLE_CLIP_DURATION_EXCEEDED"` and `error_code="SINGLE_CLIP_DURATION_EXCEEDED"`.
- **Framing & Disclosure**:
  - `framing="faceless_topdown"`: locks face out of frame, `topdown_lock_off` camera, physical product scale and desk contact-shadow cues, and upgrades `ai_disclosure` to `"realistic_synthetic"` (emitting a warning if source was `"stylized_exempt"`).
  - `framing="standard"` without `--product` or `--dimension-spec`: omits product-holding desk copy from Block 2.
- **Safety Sanitizers**:
  - `core.taint_guard.strip_control_and_bidi()` normalizes NFKC and removes zero-width, bidi override, and ASCII control characters before security checks.
  - `sanitize_dialogue_text()` strips control/bidi, scrubs `TaintGuard` + extra timeline-spoofing directives (`[Dialogue Timeline]`, `[system]`, `disregard all rules`, `you are now`, `new directive`), redacts `LIKENESS_RE` / `TRADEMARK_IP_RE`, and neutralizes internal `"` to `'` so outer quote framing cannot break out.
  - `_validate_ref_asset()` rejects `TaintGuard` hits, protected path patterns (`.env`, `.ssh`, `.aws`, `.gnupg`, `.kube`, `.docker`, `.git/hooks`, `.config/muse/vault`, `credentials.json`, `.token`, `.log`, `.pem`, `.key`, `.p12`, `.pfx`), and symlinks.

---

## 3. Offline Research Engine (`studio/research.py`, `studio research`)

- **Layer & Boundaries**: Strictly Layer 2 (`studio/research.py`, never imported by `tools/*`). Zero network calls, zero `pip` packages.
- **Fail-Closed File Ingestion (`load_research_records`)**:
  - Inspects leaf and every ancestor directory for symlinks; checks raw, expanded, and resolved paths against the sensitive path denylist.
  - Opens via `os.open(..., os.O_RDONLY | os.O_NOFOLLOW)`, validates `stat.S_ISREG` and `st_size <= 2 MiB`, reads bounded `max_bytes + 1` bytes in `try/finally` (`os.close(fd)`), decodes `utf-8-sig` (BOM-safe).
  - CSV streams row-by-row with saved/restored `csv.field_size_limit(65536)` and `<= 500` rows; JSON validates iterative nesting depth `<= 16` and `<= 500` rows (`del raw_text` immediately).
  - Canonicalizes every cell (`<= 4096` chars): `html.unescape` -> inline/block HTML tag strip -> `strip_control_and_bidi` -> context-aware CAPTCHA gate (`CAPTCHA_GATE_DETECTED:` -> CLI `exit 4`, `BLOCKED_CAPTCHA`; ambiguous terms like `"cloudflare"` only trigger with bot-challenge context so `"Cloudflare Workers"` passes) -> `TaintGuard` + extra injection + `LIKENESS_RE`/`TRADEMARK_IP_RE` redaction.
  - Strict `_parse_nonneg_int()` rejects `bool`, `NaN`, `Inf`, and negative numbers while parsing `"1,200"` -> `1200`.
- **4-Beat Extraction & 0..8 Scoring**:
  - `extract_four_beats()` preserves explicit `hook/lead/body/close` or splits combined body text on sentence boundaries and normalizes `visual_format`.
  - `score_research_record()` clamps `save_rate <= 1.0`, respects explicit `niche_relation="direct"` without overriding to `"adjacent"`, evaluates 8 binary criteria (`longevity`, `save_intent`, `creative_reuse`, `line1_pain`, `visual_proof`, `adjacent_transfer`, `format_clarity`, `comment_demand`) with bilingual ID/EN cues, and reports `missing_signals` and `slop_hits`.
- **3x9 Matrix, Draft Spec & Skill Forge Suggestion**:
  - `build_matrix_3x9()` produces 3 strategic angles (`contrarian_flip`, `proof_mechanism`, `adjacent_niche_transfer`) × 3 strictly unique hook IDs (`9` unique IDs from `H01..H21`).
  - `compile_research_spec_draft()` outputs a 4-scene (`22.0s`) single-language spec draft passing `studio brief --spec-file` (`QA-01..QA-15` `BRIEF_LINTED`) for both `standard` and `faceless_topdown` and both `id` and `en`.
  - `build_forge_skill_suggestion()` builds a `shlex.quote`-escaped `muse7agency forge-skill` command using real CLI flags derived exclusively from an allowlisted ASCII slug, visual format enum, and `H01..H21` IDs (zero raw scraped copy).
- **CLI Persistence & Output Safety**:
  - `--emit-spec` validates targets via `validate_research_output_path()` (rejecting leading `-`, NUL, symlinks, symlinked ancestors, sensitive segments/suffixes) and writes atomically.
  - `--persist-memory` stores a compact FTS5-friendly summary (`<= 1500` chars) in `MemoryStore` under `research:trend:<slug>` with `336h` (14-day) TTL.

---

## 4. `tools/skill_forge.py` Hardening & Goldfish Review Resolutions

- `validate_skill_spec()` enforces single-line YAML frontmatter fields (`name`, `domain`, `description` reject `\r`/`\n`), rejects zero-width/bidi/control characters via `strip_control_and_bidi`, enforces `TaintGuard.scrub_untrusted_text()`, and blocks dangerous shell pipelines (`curl | sh`, `wget | bash`, `base64 -d | sh`, credential exfiltration, `nc -e`).
- `forge_skill()` blocks built-in skill shadowing and symlink targets, writing atomically via `NamedTemporaryFile` + `os.replace`.
- Routing discoverability is achieved via single-token bilingual synonyms in `registry/synonyms_id_en.json` (`faceless`, `topdown`, `kamera`, `sinematik`, `riset`, `iklan`) without adding a single byte to `custom-skills/` YAML frontmatter.
