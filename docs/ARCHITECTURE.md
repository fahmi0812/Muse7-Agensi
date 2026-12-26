# Muse7-Agency Technical Architecture

## 1. Four-Layer Unidirectional DAG & Storage Boundaries

`tests/test_architecture_dag.py` enforces the 4-layer dependency DAG via Python AST inspection, zero `from __future__ import annotations`, zero top-level `PIL` imports, and `typing.get_type_hints()` compatibility across all public symbols:

```text
Layer 3: cli/muse7_ctl.py, scripts/{muse7agency, muse7update}
   |  (imports downward only)
   v
Layer 2: tools/* (including tools/capsule.py — zero studio/* imports),
         studio/{presets, hooks, episodes, brief_compiler,
                 prompt_compiler, linter, edl_clipper, footage_remix,
                 ffmpeg_renderer, delivery, onboarding, research,
                 growth, shortform, testreview, ugc_qc, remake, video_qa,
                 source_dissect, code_animation, feedback, analytics, critic, iterate}.py
   |  (L2 rules: home_wiring !-> self_updater; studio !-> office_humanizer;
   |             tools -> studio allowed only for tools.media_qa -> studio.contracts)
   v
Layer 1: core/{taint_guard, resource_governor, resource_reaper, dead_ends,
               factgate, wave_coordinator}.py,
         memory/ledger_fts5.py, registry/{capability_registry, skill_router}.py
   |
   v
Layer 0: core/config.py, core/db.py, studio/contracts.py  (stdlib only)
```

### Storage Separation
- **`$MUSE7_HOME` (`~/Muse7-Agency`)**: Immutable code, `assets/` JSON cartridges (`< 450 KB` total), `custom-skills/` (`26` skills, each `< 6,144` B, aggregate YAML frontmatter `< 4,800` B).
- **`$MUSE7_DATA_DIR` (`~/.muse7`)**: `muse7.db` (SQLite WAL), `tmp/` (`TMPDIR` for all workers, `0` B written to `/tmp`), `render.lock`, `active_workers.json`, `dead_ends.jsonl`, `backups/`, `onboarding.json`, `custom_catalog.json`, `characters/<slug>/{profile.json,s00.<ext>}`, `skills/<slug>/SKILL.md`, and `studio/episodes/{id}/`.
- **`~/workspace/your_files/`**: Final `FactGate`-attested deliverables staged atomically via `.tmp` + `fsync` + `os.replace`.

---

## 2. `episode.json` (`schema_version: "3.1"`) State Machine

`studio/episodes.py` validates every `episode.json` against `EPISODE_ROOT_KEYS`:
`schema_version`, `episode_id`, `title`, `topic`, `language`, `aspect_ratio`, `style_preset`, `character_preset`, `asset_mode`, `agency_state`, `hook_id`, `formula_id`, `target_duration_sec`, `locked_width`, `locked_height`, `audio_mode`, `audio_duration_sec`, `brief_6slot`, `scenes`, `host_batch`, `qa_summary`, `deliverables`, `updated_at`. `formula_id` is optional on older episode files (defaults to `""`).

```text
[*] --> INIT (studio brief)
INIT --> BRIEF_LINTED (QA-01..QA-15 passed; exit 0)
BRIEF_LINTED --> AWAITING_HOST_ASSETS (hybrid_ai; exit 10 + host_syscall_batch.json)
BRIEF_LINTED --> READY_TO_RENDER (programmatic)
AWAITING_HOST_ASSETS --> AWAITING_HOST_ASSETS (missing staged images, no fallback; exit 10)
AWAITING_HOST_ASSETS --> READY_TO_RENDER (staged images verified or --reconcile-fallback)
READY_TO_RENDER --> VERIFIED (per-scene render + stream-copy concat + verify_rendered_video pass)
READY_TO_RENDER --> FAILED_QA (defect remains after max_scene_retries=1 surgical local_card repair; exit 12)
VERIFIED --> DELIVERED (atomic staging + FactGate ATTESTED media_verify + prune renders/S*.mp4)
```

---

## 3. Two-Phase `HOST_SYSCALL_BATCH` (`S00` Hub-and-Spoke)

Child subprocesses inside `muse.exec` cannot call outer Muse AI image tools directly. When `asset_mode == "hybrid_ai"`, `studio/prompt_compiler.py` writes `$episode_dir/host_syscall_batch.json` capped at `max_calls = 4`:

- **Phase 1 (`call_index = 1`, `phase = 1`)**: `target_id = "S00"`, `depends_on = null`, `tool = "media.generate_image"`, `output_path = ".../assets/S00.webp"` (master character & palette reference sheet).
- **Phase 2 (`call_index = 2..4`, `phase = 2`)**: Up to 3 hero scene spokes (`[0, len//2, len-1]` deduplicated) with `depends_on = "S00"`. The outer Muse AI agent passes Phase 1's returned `snapshot_id` directly (1-hop) to each Phase 2 call in the same turn, stages `.webp` files to each `output_path`, and runs `resume_command` (`muse7agency studio step --episode <id> --reconcile-fallback --json`).
- **Policy Lock**: `media.generate_video` is permanently locked (`status="BLOCKED_REGION", locked=1`) in SQLite `capabilities`; zero retries or workarounds are permitted.

---

## 4. `FFmpeg` Filtergraph & Memory Model

Designed for `/home/hatch` (`~400–480 MiB` idle `MemAvailable`, `1.5`-core CPU cgroup, `< 235 MiB` PGID RSS ceiling):

1. **Render Serialization & Preflight Step-Down**: `acquire_render_lock()` holds an exclusive `flock` on `$MUSE7_DATA_DIR/render.lock` (`ExitCode.RENDER_LOCK_BUSY = 11` on contention). `ResourceGovernor.select_render_profile()` steps down from `1080p` to `720p` (`threads=1`) when `MemAvailable < 430 MiB` or `--force-720p` is passed. `ResourceReaper` skips `$MUSE7_DATA_DIR/tmp` cleanup whenever `render.lock` is held.
2. **Master Audio First & Bresenham Frame Lock**: `build_master_audio()` builds 48 kHz stereo `audio/master_audio.m4a`:
   - `user_audio` / local `/opt/hatch/bin/tts`: `highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11` (`-16 LUFS`).
   - `lavfi_ambient` fallback: `110 Hz + 165 Hz` harmonic pad + filtered pink noise normalized to `-23 LUFS` (`I=-23:TP=-1.5:LRA=7`).
   - Cumulative Bresenham frame allocation against probed `audio_duration_sec` eliminates multi-scene A/V rounding drift.
3. **Stateless Per-Scene Micro-Renderer (`render_scene_microclip`)**:
   - Generates `1.28x` supersampled frames, optional overscanned `rotate`, `zoompan`, `eq` color grade, and a fail-closed 2-tier caption cascade (Tier 1A `ass` -> Tier 1B `drawtext` -> Tier 2 lazy-`PIL` RGBA overlay sprites with explicit `img.close(); del img; gc.collect()`).
   - Encodes audio-less (`-an`) H.264 BT.709 `tv` range (`keyint=30`, `-video_track_timescale 15360`), then concatenates with `master_audio.m4a` via `-c:v copy -c:a copy -movflags +faststart`.
   - `verify_rendered_video()` checks streams, `moov < mdat` faststart header, `|v_dur - a_dur| <= 0.15s`, `blackdetect`, `freezedetect`, `ebur128`, and a 6-tile contact sheet; on scene defect, repairs only offending scenes once (`max_scene_retries = 1`) with `local_card` + `push_in_subtle`.
4. **`5D EDL` Clipper (`studio/edl_clipper.py`)**:
   - Scores `.srt`/`.vtt`/`.json` transcripts (`QA-10` scrubbed) or `-vn` `silencedetect` speech windows with `IoU <= 0.40` non-overlap suppression.
   - Splits `-vn` audio `loudnorm` into an isolated pre-pass before input-seek (`-ss` before `-i`) video extraction, enforcing `-threads 1 -filter_threads 1 -filter_complex_threads 1`, `format=yuv420p` in the `180x320` blur-pyramid `pillarbox` graph, `-preset superfast`, and `-x264-params "threads=1:lookahead-threads=1:sync-lookahead=0:rc-lookahead=8:ref=1:bframes=2"` to stay well under the `235 MiB` PGID RSS cap at `1080x1920`.
   - Default TrendRadar Stage C packaging: trim 0–3s leading dead air; record opening motion (`tblend` YAVG) and apply `1.00x→1.06x` push-in only on static openings; 1-line upper-third hook + punchy subs when fonts/`drawtext` exist; natural audio (`bell_chime` only if `--sfx bell_chime`; never whoosh/glitch/bass_drop or cut-on-beat). `--no-packaging` restores raw cut + reframe.
5. **Real-Footage Remix (`studio/footage_remix.py`, `studio/source_dissect.py`, `muse7agency remake produce`)**:
   - Mode 3 requires `remake dissect` first (`source_visual_verified=true`). Caption/bio guesses fail closed (`REMAKE-SOURCE-UNVERIFIED`) unless `--allow-unverified-source` (stamps WARN/BLOCKED, never PASS).
   - Fidelity: `concept_1to1` (default for a specific source video) preserves lens/mood/overlay/audio vibe; `loose_formula` borrows F01–F12 skeleton only. Stylized/meme/fisheye/2D overlay 1:1 routes to Seedance 2.6 / `stylized_composite_1to1` and hard-blocks stock mashup (`REMAKE-ROUTE-MISMATCH`) unless `--force-stock-remix`.
   - Sources moving video via `yt-dlp`, optional Pexels/Pixabay (`PEXELS_API_KEY` / `PIXABAY_API_KEY` unset = `skipped`), or local files. Wikimedia Commons is fail-closed (`REMAKE-WIKIMEDIA-BLOCKED`) unless `--allow-wikimedia-broll`.
   - Visual-Beat Relevance Gate matches clips to `source_visual_spec` anchors; generic words (`cat`/`video`/`clip`) cannot score coverage 1.0. Unmatched core anchors fail with `REMAKE-VISUAL-MISMATCH` unless `--allow-unmatched-broll`.
   - Default reframe is full-bleed 9:16 crop (`scale=W:H:force_original_aspect_ratio=increase,crop=W:H`). `video_qa` fails `QA-LETTERBOX-DETECTED` on black/blurry bars unless `--allow-letterbox`. Static Ken Burns slideshow is blocked unless `--allow-static-slideshow`. Never Grok video.
6. **Code-Animation Render (`studio/code_animation.py`, `muse7agency code-anim`)**:
   - First-class Mode 3 route `code_animation_render` beside real-footage remix / Seedance / stylized composite / opt-in Ken Burns. Recommended when `visual_style=animation_2d_3d` or overlay/anchor tokens name an engine (`kinetic_meme_2d`, `pixel_sim_explainer`, `threejs_retro_3d`). Explicit `--route code_animation_render --engine …` always wins. Stylized-meme 1:1 still defaults to Seedance (`REMAKE-ROUTE-MISMATCH` on stock mashup). Never Grok `GenerateVideo`.
   - Self-contained HTML/JS scene with `window.__renderFrame(frame, fps)`. Headless Chrome DevTools captures PNG frames (software WebGL + 2D fallback); FFmpeg muxes H.264 `yuv420p` BT.709 tv + AAC lavfi ambient (`-23 LUFS`) `+faststart`. Missing Chrome/FFmpeg fail closed with an install hint. Zero pip / Remotion.
   - Engines: `kinetic_meme_2d` (barrel-fisheye photo or fallback, whisper word timestamps, waving 2D hands), `pixel_sim_explainer` (low-res tissue sim + full-res HUD overlay), `threejs_retro_3d` (PS1 vertex-snap/dither/fog/affine, nearest upscale, optional `.glb` `_unlit`/`_nofog` hook). `__renderFrame(frame,fps)` is a pure function of those args (seeded PRNG, no wall clock).

---

## 5. `QA-01..QA-15` Deterministic Rulebook

All 15 rules in `studio/linter.py` default to `ERROR` severity, with targeted non-blocking advisory `severity="WARN"` checks under `QA-05` (per-scene `> 10.0s` / language-aware chars-per-sec Muse feasibility) and `QA-08` (realistic human UGC anti-artifact cues in `visual_prompt` only):
- `QA-01`: Zero matches against the 24 bilingual AI-slop regexes (`NO_AI_SLOP_PATTERNS`).
- `QA-02`: Non-zero camera motion delta (`|zoom_end-zoom_start| >= 0.03` or `|pan_end-pan_start| >= 0.02`), no consecutive identical `CameraSpec.motion`, and no vague camera buzzwords (`"cinematic camera movement"`, `"gerakan sinematik"`) without a concrete move.
- `QA-03`: Bounded 2D camera (`1.00 <= zoom <= 1.25`, `|pan_x|, |pan_y| <= 0.12`, `|roll_deg| <= 3.0`, `min_zoom >= 1.08` when `|roll_deg| >= 0.1`).
- `QA-04`: Hook scene `S01` `<= 3.5s` and all `Brief6Slot` fields populated.
- `QA-05`: Narration WPM `<= 95` in `lavfi_ambient` mode (or `<= 145` with speech audio).
- `QA-06`: Title `<= 90` chars, `<= 1` `!?` cluster, zero `> 3` consecutive ALL-CAPS words.
- `QA-07`: `HostSyscallBatch` has `<= 4` items and `depends_on in {None, "S00"}`.
- `QA-08`: Aspect ratio in `{"9:16", "16:9"}`.
- `QA-09`: Multi-scene episodes (`>= 3` scenes) have causal twist (`core_twist != hook_tension`).
- `QA-10`: Zero prompt-injection or secret hits via `TaintGuard.scrub_untrusted_text`.
- `QA-11`: Caption chunks have `1..4` words (`<= 28` chars) within `9:16`/`16:9` safe margins.
- `QA-12`: Zero quoted dialogue in `visual_prompt` and numeric claims after `S01` anchored to `proof_evidence`/`topic`/`title`.
- `QA-13`: Zero blocked celebrity likeness or trademarked IP tokens.
- `QA-14`: Valid `ai_disclosure` (`"stylized_exempt"` or `"realistic_synthetic"`, mandatory `"realistic_synthetic"` for realistic/news/finance/history topics and in `publish_pack.md`).
- `QA-15`: Stopword ratio matches `episode.language` (`"id"` or `"en"`).

---

## 6. SQLite `v3` Additive Schema (`memory/schema.sql`, `core/db.py`)

`core/db.py` (`SCHEMA_VERSION = 3`) opens SQLite with `WAL`, `busy_timeout=10000`, `synchronous=NORMAL`, `temp_store=FILE`, and `foreign_keys=ON`. When upgrading a `v1` database (`user_version < 2`), it writes a one-time online backup (`backups/muse7.v1.pre-upgrade.db`) before running additive `ALTER TABLE` statements inside `BEGIN IMMEDIATE`. A `v2` database (`user_version = 2`) writes `backups/muse7.v2.pre-upgrade.db` before `schema.sql` creates the creator tables:
- `evidence_ledger`: adds `command_kind`, `command_summary`, `exit_code`, `duration_ms`, `peak_rss_mib`, `trace_id` (enforcing `COMMAND_KIND_RANK`: `other=1 < media_verify=2 < test=3` and fail-closed SHA-256 verification).
- `capabilities`: adds `locked INTEGER NOT NULL DEFAULT 0` (making `media.generate_video = BLOCKED_REGION` immutable across resets).
- `memory_entries` + `memory_fts` (`unicode61`) & `skills_index` + `skills_fts` (`unicode61`): unchanged `v1` FTS5 tables and triggers, reused for `research:trend:*` ingestion and bilingual skill routing.
- `learned_rules`: structured hook/QA/critic misses (`source_kind`, `rule_text`, `pattern`, `topic_tags`, `hit_count`) reused by `studio learn|rules` and surfaced during `studio brief`.
- `publish_metrics`: per-post `views`, `empty_views`, `follows`, `meaningful_replies`, `leads`, `clicks` keyed by `hook_id` + `format`, plus optional `formula_id`.
- `content_versions`: parent/child episode lineage (`generation`, `objective`, `hook_id`, `formula_id`) for `studio iterate`.
- `trend_snapshots` + `trend_formulas`: cached TrendRadar `formulas.json` (additive `CREATE TABLE IF NOT EXISTS`; `SCHEMA_VERSION` stays `3`). Fetch prefers local `http://127.0.0.1:8000/data/formulas.json`, then `https://trend-radar-8cc6.apps.grok.bot/data/formulas.json`, then the last synced copy. `muse7agency doctor --json` reports `checks.trendradar` (`installed`, `serving`, key presence as booleans only).

---

## 7. Self-Update (`muse7update`), Cutover Rollback & Maintenance Cron

### 7.1 Self-Update Flow (`muse7update`)
- **Check**: `muse7update --check --json` inspects `origin` fast-forward status without mutating `$MUSE7_HOME`.
- **Dry-run**: `muse7update --dry-run --json` simulates the fast-forward update, skill sync, and post-update verification checks.
- **Apply**: `muse7update --json` performs a fast-forward update, runs `wire_home_files` / `sync_workspace_skills`, and verifies `doctor` and unit tests (`FactGate`-ready). Repo-bundled workspace skills previously marked preexisting are adopted (backup first when the workspace copy differs); user-only skills stay untouched. `doctor --fix` repairs the same unmanaged bundled-skill state.
- **Rollback**: `muse7update --rollback --json` restores the pre-update commit and re-runs home wiring.

### 7.2 Handling `exit code 4` (`NEEDS_ADAPTATION`)
When a pre/post-update check fails, `tools/self_updater.py` exits with code `4` (`NEEDS_ADAPTATION`) and writes `~/.muse7/last_adaptation_packet.json` alongside `~/.muse7/dead_ends.jsonl`:
1. Inspect `~/.muse7/last_adaptation_packet.json` and `~/.muse7/dead_ends.jsonl`.
2. Preserve all hard invariants when adapting:
   - `0` mandatory `pip` packages (100% Python 3.12+ stdlib + SQLite + FFmpeg + POSIX Bash), zero `from __future__ import annotations`, zero top-level `PIL` imports, and strict 4-layer DAG compliance.
   - `cli/__init__.py` file mode must remain `0644` (non-executable).
   - Memory/storage budgets: `rss_budget_mib: 235`, `self_rss_target_mib: 40`, and `0` B written to `/tmp` (`TMPDIR=$HOME/.muse7/tmp`).
   - Fail-closed `FactGate`, `FFmpeg` caption cascade (`ass -> drawtext -> pil`), zero retries on `403 video_not_available` (`capabilities.locked=1`), and zero CAPTCHA bypass.
3. If `pivot_to_rollback=true` (or adaptation repeats), immediately fall back to `muse7update --rollback --json`.

### 7.3 Cutover Rollback (`~/Muse_7` -> `~/Muse7-Agency`)
- **Code/shim rollback (preserves `muse7.db`)**:
  ```bash
  bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --rollback-cutover
  ```
- **Code/shim + database rollback**:
  ```bash
  bash ~/Muse7-Agency/scripts/deploy_to_muse.sh --rollback-cutover --restore-v1-db
  ```
  Snapshots the current database to `~/.muse7/backups/muse7.v2.pre-rollback.db` before restoring `~/.muse7/backups/muse7.v1.pre-upgrade.db`.

### 7.4 Maintenance `crontab` Schedule
```cron
0 */6 * * * MUSE7_DATA_DIR="$HOME/.muse7" $HOME/.local/bin/muse7agency reap --prune-memory >/dev/null 2>&1
0 3 * * * MUSE7_DATA_DIR="$HOME/.muse7" $HOME/.local/bin/muse7agency reap --prune-memory --compact-sessions >/dev/null 2>&1
0 7 1 * * CRON_TZ=Asia/Jakarta MUSE7_DATA_DIR="$HOME/.muse7" TMPDIR="$HOME/.muse7/tmp" bash $HOME/Muse7-Agency/scripts/trend_bedah_monthly.sh
```
Optional monthly TrendRadar bedah (1st 07:00 WIB): `videos` then `bedah` into `~/trend-library/<YYYY-MM>`, prune older libraries' mp4s, write `~/.muse7/trend_bedah_ready.json` (`needs_muse=true`, no LLM). Muse follows `custom-skills/muse7-trend-research/SKILL.md` "Bedah ulang bulanan".

---

## 8. Creator Onboarding, Open-Reference Catalogs & Account Migration Capsule

### 8.1 State-Aware Onboarding (`studio/onboarding.py`)
- `muse7agency onboard --check --json` inspects `$MUSE7_DATA_DIR/onboarding.json` and legacy `Muse 7` breadcrumbs (`~/Muse_7`, `cutover_*.json`, `muse7.v1.pre-upgrade.db`, `cutover_home_*`, and outside-marker user prose via `tools.home_wiring.extract_outside_marker_sections()`).
- States: `NEW` (Step 1 mode picker), `LEGACY_DETECTED` (read-only Soul/Memory preview with `[1] Convert & Keep Soul`, `[2] Start Fresh`, `[3] Restore from Capsule`, `[4] Skip`), `IN_PROGRESS` (resumes at `current_step` 1..3), and `COMPLETED`/`DEFERRED` (compact 1-line status summary without reopening the wizard).
- Three langkah, branched by mode. Langkah 1 is always the 4-mode picker (`ugc`, `komik_bersuara`, `remake_viral`, `clipper_sosmed`). Mode 1/2 Langkah 2 asks character visual (`anime`, `photorealistic_fictional`, `self_photo`; UGC also `real_footage_product`) and optional S00. Mode 3/4 skip character visual and S00: Remake Langkah 2 is topic + moving-footage source + fidelity (`concept_1to1` | `loose_formula`); Clipper Langkah 2 is long-form source + clip count. Langkah 3 is product/CTA (UGC), genre/voice (Komik), audio+platform (Remake), or distro+packaging (Clipper).
- Character overlays (Mode 1/2 only): EXIF/GPS stripped via FFmpeg `-map_metadata -1` with pure-Python JPEG/PNG/WebP fallback, `<= 5 MiB`, stored at `characters/<slug>/s00.<ext>` mode `0o600` inside `0o700` dir; or `PENDING_ANCHOR` when deferred.

### 8.2 User Overlays & Open-Reference Catalogs (`studio/presets.py`)
- Character overlays in `~/.muse7/characters/<slug>/profile.json` extend `assets/presets/char-*.json` and take precedence over built-in presets (emitting `collision_warning` if shadowing a built-in ID).
- Lazy on-demand catalogs: `assets/wardrobe_catalog.json` (4 regions: `china`, `korea`, `japan`, `america`) and `assets/locations_catalog.json` (two orthogonal axes: `locations` across `home_interior`, `iconic_scenic`, `hidden_gem_nature`, `surreal_impossible` × `weather_atmosphere`).
- Zero enum lock-in: `compose_scene_context()` resolves `~/.muse7/custom_catalog.json` -> built-in catalogs -> freeform text (screened by `TaintGuard`, `LIKENESS_RE`, and `TRADEMARK_IP_RE`), plus `--surprise`/`--wild` cross-mixing. `episode.json` remains strictly `schema_version: "3.1"`.

### 8.3 Portable Account-Migration Capsule (`tools/capsule.py`)
- Strictly Layer 2 `tools/` (zero `studio/*` imports) using `$MUSE7_DATA_DIR/tmp` for all staging (`0` B on `/tmp`).
- **Export (`muse7agency capsule export`)**: Scans outside-marker markdowns, `memory_entries`, and user skills via `tools.security_scanner.scan_text_for_secrets()` (fail closed on `HIGH`/`CRITICAL` unless `--redact-secrets` scrubs staged copies only), snapshots `muse7.db` via `sqlite3.backup()`, strips `<!-- MUSE7:BEGIN/END -->` blocks, allowlist-packs `db/`, `home/`, `data/{onboarding.json,custom_catalog.json,characters/,skills/}` (excluding `*.mp4`, `*.m4a`, `tmp/`, `backups/`, `.git`), builds `manifest.json` (`capsule_schema_version=1`, `db_user_version<=3`, per-file SHA-256), writes `.tar.gz` + `.sha256` sidecar (`0o600`) to `~/workspace/your_files/`. Optional `--encrypt` wraps the archive in a `M7CAP1` JSON header + FD-piped `openssl enc -aes-256-cbc -pbkdf2 -iter 100000` + stdlib `pbkdf2_hmac`/`hmac` Encrypt-then-MAC envelope.
- **Inspect & Import (`muse7agency capsule inspect|import`)**: Verifies `.sha256` sidecar, authenticates HMAC before `openssl -d`, pre-validates every `TarInfo` member (rejecting absolute paths, `..`, symlinks, hardlinks, devices/FIFOs, unlisted paths, `> 500` members, `> 100 MiB`), extracts with `filter="data"`, and verifies per-file SHA-256 against `manifest.json`. Supports `dry-run`, `merge`, and `replace` after creating `~/.muse7/backups/pre_capsule_import_<ts>/`, runs `wire_home_files()` + `ensure_schema()` + `SkillRouter.build_index()` + `CapabilityRegistry.probe_all()`, and rolls back atomically on any failure.

---

## 9. Creator Intelligence Upgrades (Camera-Emotion Grammar, Single-Clip Prompting & Offline Research)

### 9.1 Dual-Target Camera-Emotion Grammar (`assets/camera_grammars/camera_4axis.json`)
- Holds `14` bounded presets (`8` `cycle_default: true` editorial moves for automatic `brief_compiler` cycling + `6` `cycle_default: false` specialized video-gen moves: `static_lock_off`, `topdown_lock_off`, `slow_orbit`, `lateral_dolly`, `subtle_handheld`, `front_tracking`), each pairing bounded FFmpeg 4-axis parameters with `emotion_intent` and `prompt_directive`.
- `compile_from_spec()` hydrates omitted camera axes from `camera_4axis.json`, `compile_host_syscall_batch()` stays strictly still-image-only, and `export_external_prompts()` attaches `camera_motion`, `emotion_intent`, `camera_directive`, and `video_prompt`.

### 9.2 7-Block Single-Clip Prompt Compiler (`studio/prompt_compiler.py`, `studio export-prompt`)
- `compile_single_clip_prompt()` compiles any validated episode into a 7-block external video-gen prompt (`Character & Voice`, `Scene & Physics`, `Lighting`, `Camera`, `Visual Timeline`, `Delivery Style`, `Negatives`) plus an integer-tenths (`0.1s`) cumulative `[Dialogue Timeline]` with `<= 30.0s` cap detection (`--strict-cap` exits `12` with `SINGLE_CLIP_DURATION_EXCEEDED`).
- Supports `--framing faceless_topdown` (face out of frame, `topdown_lock_off`, physical scale/contact shadow lock, mandatory `ai_disclosure='realistic_synthetic'` upgrade) and strict `sanitize_dialogue_text()` / `ref_assets` path validation.

### 9.3 Offline Research Engine (`studio/research.py`, `studio research`)
- Strictly Layer 2 `studio/` (`0` network calls, `0` pip packages). Opens local CSV/JSON exports via `O_NOFOLLOW` + `fstat` (`<= 2 MiB`, `<= 500` rows, symlink/secret denylist, UTF-8 BOM & JSON depth `<= 16`), strips HTML/zero-width/bidi characters, enforces context-aware CAPTCHA halting (`exit 4`, `BLOCKED_CAPTCHA`), and runs `TaintGuard` + `LIKENESS_RE`/`TRADEMARK_IP_RE` scrubbing.
- Extracts 4 beats (`Hook/Lead/Body/Close`), scores `0..8` deterministically across 8 binary criteria (including bilingual ID/EN cues and non-overriding `niche_relation`), generates a 3-angle × 3-hook matrix (`9` unique `H01..H21` IDs), builds a shell-safe `forge_skill_suggestion`, optionally persists a 14-day FTS5 summary (`--persist-memory`), and emits QA-01..QA-15-ready `studio brief --spec-file` drafts (`--emit-spec`).

---

## 10. Failure Feedback, Conversion Analytics, V2 Iterate & Critic

### 10.1 Failure-to-Skill Loop (`studio/feedback.py`)
- `muse7agency studio learn --source hook_fail|qa_miss|critic_reject --rule "..." [--pattern] [--topic]` upserts `learned_rules` and rewrites `$MUSE7_DATA_DIR/skills/learned-failures/SKILL.md`.
- `studio lint --record-failures` stores ERROR findings; `studio critic --record` (default) stores critic findings.
- `studio brief` / `studio rules --topic` surface overlapping learned rules so the same miss is not repeated. `episode.json` stays `schema_version: "3.1"`.

### 10.2 Post-Publish Conversion Analytics (`studio/analytics.py`)
- `studio publish record` stores views separately from `empty_views` and real conversions (`follows`, `meaningful_replies`, `leads`, `clicks`). If `--empty-views` is omitted, empty views are estimated as `max(0, views - conversions)`.
- `studio publish top` ranks hooks by conversion rate, then conversion count, then lower empty-view rate. `studio brief` / `studio hooks` boost those converting formulas when metrics exist.

### 10.3 Content V2 Iterate (`studio/iterate.py`)
- `studio iterate --episode <parent>` compiles a new `episode.json` (`v3.1`) with a sharper hook and an overlooked angle, writes `content_versions.parent_episode_id`, and keeps the parent workspace intact.

### 10.4 Single-Objective Anti-Slop Critic (`studio/critic.py`)
- Bind one objective (`follows|replies|leads|clicks|watch_complete|saves`) via `studio brief --objective` or `studio critic --objective`.
- `CRITIC-01..06` flag a missing objective, competing CTAs, generic safe first-draft templates, over-polished AI copy without spoken voice, weak hooks, and repeated learned rules.
- Default critic findings are `WARN`; `--strict` / `studio brief --strict-critic` promotes them to `ERROR`.

---

## 11. Multi-Social Ops (`tools/social_ops.py`, `muse7agency sosmed`)

Draft-only workflows for Instagram, TikTok, YouTube Shorts, X, Threads, LinkedIn, and Facebook. Zero auto-post/comment/DM/email. `SCHEMA_VERSION` stays `3`; tables are additive `CREATE TABLE IF NOT EXISTS` in `memory/schema.sql` and `ensure_social_tables()` for existing v3 databases.

- `social_queue`: distro calendar (`draft|approved|scheduled|posted_manual|skipped`).
- `social_leads` + `social_touches`: cuan sequencer, cadence Day 0/3/7, loop closer for unclosed follow-ups.
- CLI: `muse7agency sosmed radar|distro|queue|desk|cuan|proof --json`. Chat: `/sosmed`.
- `radar` returns `QUIET` when no signal clears the bar. `proof` keeps missing metrics as `{{angka}}`.
- `desk` packages timestamps, captions, and alt-text for `9:16`, `1:1`, and `16:9`; render stays on `studio clip` / `studio render`.
- Growth loop (`tools/social_growth.py`): 1 coordinator `sosmed brief`; tracker views `posts_log`, `daily_growth` (`rest_day` is a normal row), `peer_benchmarks`, `draft_bank`; CSV export; first-hour manual ritual; milestone formatter reads SQLite only. Alias `youtube_shorts` maps to `youtube`.
