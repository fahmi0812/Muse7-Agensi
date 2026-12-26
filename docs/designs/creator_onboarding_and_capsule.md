# Interactive Creator Onboarding, Open-Reference World & Wardrobe Engine, and Account-Migration Capsule

*   **Author:** fahmi0812
*   **Status:** Approved
*   **Date:** 2026-12-18

--------------------------------------------------------------------------------

## Overview

Muse7-Agency currently installs and updates cleanly on resource-constrained Linux VMs (`/home/hatch`), wires core agent markdown files (`AGENTS.md`, `IDENTITY.md`, `SOUL.md`, `MEMORY.md`), and renders `.mp4` videos through a deterministic CLI pipeline. However, once installation or an upgrade from legacy `Muse 7` finishes, the creator lands in an empty chat with no guided way to define their recurring UGC persona, visual identity, wardrobe, or shooting environments, and no single-command mechanism to pack their identity, reference photos, custom creative presets, and SQLite memory for migration to a new Muse AI account.

This design introduces three integrated capabilities that fit inside Muse7-Agency's existing runtime constraints (Python 3.12+ standard library, SQLite3, FFmpeg, Bash, zero `pip` dependencies, `< 235 MiB` PGID RSS, `0 B` on `/tmp`, and `< 4,096 B` core prompt files):

1.  **State-Aware Game-Style Onboarding (`muse7agency onboard`)**: Automatically opens a compact 5-step chat setup flow after a fresh install (`NEW`) or an upgrade from `~/Muse_7` (`LEGACY_DETECTED`), while emitting only a one-line status summary during routine `Muse7-Agency` updates (`COMPLETED`).
2.  **Multi-Character Overlay + Open-Reference Wardrobe, World, Weather & Surreal Creative Engine**: Stores user characters under `~/.muse7/characters/<slug>/` and user-invented outfits/worlds under `~/.muse7/custom_catalog.json` (never modifying repo `assets/`), supports three visual modes (`anime`, `photorealistic_fictional`, `self_photo`), and treats curated catalogs (4-region wardrobes for China, Korea, Japan, and America; home interiors, iconic destinations like Jeju Island, quiet hidden-gem nature like Finland forests and green mountain meadows, surreal/beyond-logic worlds, and orthogonal weather/lighting) as non-binding inspiration cards that always accept freeform custom prompts and `--surprise` / `--wild` creative cross-remixes.
3.  **Portable Account-Migration Capsule (`muse7agency capsule export|import`)**: Exports a consistent `sqlite3.backup()` snapshot of `muse7.db`, user-written `SOUL.md`/`IDENTITY.md`/`MEMORY.md`/`AGENTS.md` content, all character profiles and `S00` anchor photos, `~/.muse7/custom_catalog.json`, and user-authored skills into a SHA-256 verified `.tar.gz` archive in `~/workspace/your_files/` by default, with optional `--encrypt` password protection via FD-piped `openssl` + standard-library HMAC, pre-export secret scanning (`--redact-secrets`), cross-host path rewiring, and atomic rollback on failed imports.

## The Problem

Creators running Muse7-Agency for long-term daily affiliate and brand content face four concrete friction points today:

1.  **Cold-start gap after install or upgrade**: After running the README install or update prompt in Muse AI, the agent stops after printing `doctor` and test results. Creators must manually discover preset flags, write character descriptions repeatedly in every chat, or manually copy persona notes from an old `Muse 7` installation.
2.  **Static built-in character presets do not fit real creator workflows**: Built-in `assets/presets/char-*.json` files are read-only repo templates. Creators cannot easily configure a persistent persona (name, height/proportions, hair/face/anatomy details, voice style) across anime, fictional photorealistic, or real self-photo modes, nor switch smoothly between regional affiliate/professional outfits (China, Korea, Japan, America), cozy home interiors, quiet scenic spots (Jeju Island, Finland pine lakes, green mountain meadows), weather conditions, and surreal out-of-the-box concepts without editing repo files that later conflict during `muse7update`.
3.  **Template lock-in kills creative output**: Hardcoding a closed enum of characters, outfits, locations, or weather forces creators into repetitive visuals. Creators need fast reference cards when they want speed, plus unrestricted freeform input and a wildcard creative remix mode when they want original scenes beyond conventional logic.
4.  **Account portability is fragile and error-prone**: Moving to a new Muse AI account or Linux VM currently requires manually copying SQLite databases (risking WAL corruption), `SOUL.md`/`IDENTITY.md`/`MEMORY.md` (which embed old machine paths inside marker blocks), character reference images, and user skills, with no integrity verification, no accidental-secret scan, and no safe rollback if import fails.

## Goals

*   **Guided, non-intrusive onboarding**: Automatically trigger a resumable 5-step chat onboarding flow (`muse7agency onboard`) when state is `NEW` or `LEGACY_DETECTED` (upgrade from `Muse 7`), and restrict routine `Muse7-Agency` updates (`COMPLETED`) to a one-line status notice.
*   **Lossless legacy Soul preservation**: Detect upgraded `Muse 7` installations reliably even after `deploy_to_muse.sh --wire-home` has run, and convert legacy identity hints read-only without rewriting or deleting user-written prose outside markers in `~/SOUL.md`, `~/IDENTITY.md`, or `~/MEMORY.md`.
*   **Multi-character user overlays**: Support multiple creator characters per account under `~/.muse7/characters/<slug>/` across three visual modes (`anime`, `photorealistic_fictional`, `self_photo`) with locked `S00` reference portraits (and `PENDING_ANCHOR` fallback when host image generation is unavailable) without modifying repository files under `assets/`.
*   **Open-reference creative catalogs without enum lock-in**: Ship compact, lazy-loaded reference catalogs (`assets/wardrobe_catalog.json` and two-axis `assets/locations_catalog.json` covering Home Interiors, Iconic Scenic, Hidden-Gem Nature, and Surreal/Beyond-Logic × Weather/Time-of-Day/Lighting) while allowing unrestricted freeform custom values on every axis, procedural `--surprise` / `--wild` cross-mixes, and persistent user-invented items in `~/.muse7/custom_catalog.json`.
*   **Safe single-archive account migration**: Provide `muse7agency capsule export|import` creating a SHA-256 verified `.tar.gz` in `~/workspace/your_files/` by default, supporting optional authenticated `--encrypt` (`openssl` FD-pipe + stdlib HMAC), fail-closed secret scanning with `--redact-secrets`, tar-slip/symlink/bomb validation, cross-host marker stripping and rewiring, and automatic rollback from a pre-import snapshot on failure.
*   **Strict invariant compliance**: Preserve zero `pip` dependencies, SQLite `SCHEMA_VERSION = 2`, `episode.json` schema `v3.1`, the 4-layer DAG (`tests/test_architecture_dag.py`), `AGENTS.md + IDENTITY.md + autonomy.yaml < 4,096 B`, `custom-skills/` frontmatter `< 4,800 B` (zero new skill files), `assets/ < 450 KiB`, `0 B` on `/tmp`, `< 235 MiB` PGID RSS, zero `ResourceWarning`, and FactGate `ATTESTED` FACT.

## Non-Goals

*   Adding third-party Python packages (`cryptography`, mandatory `Pillow`, `pyyaml`, or TUI libraries).
*   Upgrading SQLite from `SCHEMA_VERSION = 2` to `v3` or bumping `episode.json` from `v3.1` to `v3.2`.
*   Restricting characters, outfits, locations, weather, or visual concepts to a closed list of built-in IDs.
*   Building an interactive terminal curses/TUI menu inside the CLI (Muse AI chat is the interactive layer).
*   Packing raw `.mp4`/`.m4a` video renders, `tmp/`, `backups/`, or `.git/` history into migration capsules.
*   Building a remote cloud sync backend, automated external upload, or bypassing `A5` human gates, `403 video_not_available`, or CAPTCHA blocks.
*   Adding new `custom-skills/` markdown files (only `225 B` remains under the `4,800 B` aggregate frontmatter cap).

## Open Questions

*   **Host local-file reference support for `S00` reuse**: Whether Muse AI's host `media.generate_image` tool accepts a saved local file path (`~/.muse7/characters/<slug>/s00.*`) directly in Phase 2 spokes or requires an in-session `snapshot_id`. The design handles both via opportunistic local-path attachment with automatic fallback to `anchor_tokens` text so episode generation never blocks.

## Critical User Journeys (CUJs)

### CUJ 1: Fresh Install Game-Style Character Setup
*   **Given**: A user runs the README install prompt on a clean Muse AI VM (`~/.muse7/onboarding.json` does not exist and no legacy `Muse 7` breadcrumbs exist).
*   **When**: Installation and `doctor` checks pass, and Muse AI executes `muse7agency onboard --check --json` as instructed by the install prompt.
*   **Then**: The CLI returns `state="NEW"` with Step 1 card JSON (plus a one-reply Quick-Roll option and a Restore-from-Capsule shortcut). Over up to 5 compact chat turns, the user picks visual mode (`anime`, `photorealistic_fictional`, or `self_photo`), sets identity/anatomy/persona traits, chooses optional starting wardrobe and world/weather/surreal references (or types freeform concepts), and locks an `S00` portrait (or defers as `PENDING_ANCHOR`). Muse7-Agency writes `~/.muse7/characters/<slug>/profile.json`, sets it as active, marks onboarding `COMPLETED`, and prints a ready-to-shoot summary.

### CUJ 2: Upgrade from Legacy `Muse 7` with Soul Preservation
*   **Given**: A user upgrades an existing `~/Muse_7` setup using the README update prompt; `deploy_to_muse.sh --wire-home` has already executed and preserved cutover backups (`cutover_*.json`, `cutover_home_*`, and outside-marker user text in `~/SOUL.md`, `~/IDENTITY.md`, and `~/MEMORY.md`).
*   **When**: Update finishes and Muse AI executes `muse7agency onboard --check --json`.
*   **Then**: The CLI inspects legacy breadcrumbs, returns `state="LEGACY_DETECTED"` with a read-only preview of detected legacy identity/notes, and offers `[1] Convert & Keep Soul`, `[2] Start Fresh`, or `[3] Skip`. Choosing `[1]` pre-fills the character draft from legacy hints while leaving every line outside markers in `~/SOUL.md`, `~/IDENTITY.md`, and `~/MEMORY.md` untouched.

### CUJ 3: Routine `Muse7-Agency` Update Without Disruption
*   **Given**: A user already completed or deferred onboarding (`~/.muse7/onboarding.json` is `COMPLETED` or `DEFERRED`) and runs the README update prompt for a newer commit of `Muse7-Agency`.
*   **When**: `muse7update` completes and Muse AI executes `muse7agency onboard --check --json`.
*   **Then**: The CLI returns `state="COMPLETED"` (or `"DEFERRED"`) with a one-line status payload showing the active character name and quick commands to switch character, remix outfits/worlds, or export a backup capsule—without reopening the 5-step wizard.

### CUJ 4: Open-Reference & Beyond-Logic Video Scene Remixing
*   **Given**: A creator has an active character in `~/.muse7/characters/<slug>/` and wants to produce a new affiliate or creative video.
*   **When**: The creator invokes `studio brief` using either catalog IDs (for example a Korean affiliate blazer + Finland pine lake + misty dawn), a `--surprise` / `--wild` procedural cross-mix, or completely freeform text (for example *"bioluminescent glass teahouse floating above snow clouds"*), and optionally saves that new custom item.
*   **Then**: `studio/presets.py` composes character anchor tokens with the requested wardrobe, location, weather/lighting, and surreal twist into `visual_prompt` while keeping `episode.json` strictly v3.1, enforces `ai_disclosure='realistic_synthetic'` (QA-14) when `photorealistic_fictional` or `self_photo` drives AI scenes, runs safety checks (`TaintGuard`, `LIKENESS_RE`, `TRADEMARK_IP_RE`), and optionally persists the user's new custom preset into `~/.muse7/custom_catalog.json`.

### CUJ 5: Full Account Migration Across Muse AI VMs via Capsule
*   **Given**: A creator wants to move their long-term setup (SQLite memory, `SOUL.md`/`IDENTITY.md`/`MEMORY.md`, all characters and `S00` photos, `~/.muse7/custom_catalog.json`, and user-created skills) to a new Muse AI account.
*   **When**: On the old VM the user runs `muse7agency capsule export` (default `.tar.gz` + `.sha256` delivered to `~/workspace/your_files/`, with optional `--encrypt` or `--redact-secrets`), downloads the archive, uploads it to the new Muse AI VM after installing `Muse7-Agency`, and runs `muse7agency capsule import <path> --mode replace`.
*   **Then**: The importer verifies integrity (and decrypts + verifies HMAC if encrypted), rejects unsafe tar members, snapshots the target VM first, restores the database via `sqlite3.backup()`, merges user prose outside markers, restores character overlays/photos/custom catalog/user skills, runs `wire_home_files()` + `init` to rewrite host paths cleanly, and rolls back automatically if any validation step fails.

## Technical Plan (Architecture)

### 1. Layer Placement and 4-Layer DAG Compliance

The design keeps all new modules strictly inside the existing 4-layer DAG enforced by `tests/test_architecture_dag.py`. Because `tools/*` cannot import `studio/*`, capsule export/import lives in `tools/capsule.py` (operating on filesystem artifacts and `core`/`tools` helpers only), while character overlays, open-reference catalogs, and onboarding orchestration live in `studio/` (which is permitted to import `tools.home_wiring`).

```text
Layer 3 (CLI & Entrypoints)
  cli/muse7_ctl.py  [onboard | capsule | studio presets/brief/catalog]
  README.md         [Install & Update chat prompts call: muse7agency onboard --check --json]
  AGENTS.md         [<= 150 B summary line for onboard & capsule]
       |
       +---------------------------------------+
       v                                       v
Layer 2 (Studio)                        Layer 2 (Tools - zero studio/* imports)
  studio/onboarding.py                    tools/capsule.py
    - state machine (NEW/LEGACY/DONE)       - export_capsule / import_capsule / inspect
    - legacy breadcrumb inspector           - sqlite3.backup() + streaming tarfile
    - 5-step JSON cards & Quick-Roll        - marker strip + destination wire_home_files
    - self_photo ingest (EXIF strip)        - optional FD-piped openssl + stdlib HMAC
  studio/presets.py                       tools/security_scanner.py
    - overlay loader (~/.muse7/characters)  - CRITICAL rule for capsule filenames
    - lazy catalog loaders (wardrobe/world) tools/home_wiring.py (reused)
    - compose_scene_context() + --surprise
  studio/brief_compiler.py & prompt_compiler.py & linter.py
    - open-reference prompt injection (episode.json stays v3.1)
    - opportunistic S00 local-path reuse + anchor_tokens fallback
    - auto QA-14 ai_disclosure for realistic/self_photo modes
       |                                       |
       +-------------------+-------------------+
                           v
Layer 1 (Guards & Ledger)
  core/taint_guard.py  |  memory/ledger_fts5.py  |  registry/capability_registry.py
                           v
Layer 0 (Config & DB - stdlib only)
  core/config.py (adds derived user data paths under MUSE7_DATA_DIR)
  core/db.py     (stays SCHEMA_VERSION = 2; reuses sqlite3.backup() pattern)
```

### 2. Storage Layout and Data Contracts

No SQLite schema migration (`SCHEMA_VERSION` remains `2`) and no episode schema break (`episode.json` remains `v3.1`). All mutable user creator state lives under `$MUSE7_DATA_DIR` (`~/.muse7/`), while read-only reference catalogs live in the repository under `assets/`:

```text
Repo (read-only during runtime, updated cleanly by muse7update):
  assets/presets/char-*.json          # Existing built-in character templates
  assets/wardrobe_catalog.json        # On-demand 4-region outfits (China/Korea/Japan/America)
  assets/locations_catalog.json       # Orthogonal Locations (Home/Iconic/Hidden-Gem/Surreal)
                                      # + Weather/Time-of-Day/Lighting axis

User Data ($MUSE7_DATA_DIR = ~/.muse7/, never touched by git pull):
  onboarding.json                     # Onboarding state, current_step, active_character, draft
  custom_catalog.json                 # User-saved freeform outfits, locations, weather, twists
  characters/<slug>/
    profile.json                      # Superset of char-*.json schema (mode 0o700 dir)
    s00.<ext>                         # Locked neutral-lighting portrait / self-photo (optional)
  skills/<slug>/SKILL.md              # User-authored skills (kept separate from repo skills)
  backups/pre_capsule_import_<ts>/    # Automatic rollback snapshot before capsule import
  tmp/                                # All staging/extraction scratch (0 B on /tmp)
```

#### Character Overlay Schema (`~/.muse7/characters/<slug>/profile.json`)
Extends the existing `assets/presets/char-*.json` fields (`id`, `kind="character"`, `name`, `tagline`, `role`, `anchor_tokens`, `wardrobe_tokens`, `expression_range`, `base_appearance`, `appearance`, `absence_lock`, `persona`, `wardrobe_matrix`, `prompt_modifier`, `negative_prompt`) with additive optional metadata:
*   `source`: `"user_overlay"` (takes precedence over built-in `assets/presets/` on slug lookup; emits a warning if a user slug collides with a built-in `char-*` ID).
*   `visual_mode`: `"anime"` | `"photorealistic_fictional"` | `"self_photo"`.
*   `anatomy_traits`: `{height_cm, body_build, visual_age, hair_front, hair_side, hair_back, hair_overall, eye_shape, face_shape, distinctive_features}` — inspired by modular character sheets; every field is optional and accepts freeform text.
*   `anchor_status`: `"LOCKED"` | `"PENDING_ANCHOR"`.
*   `anchor_image_relpath`: relative path inside the character folder (for example `"s00.jpg"`), never an absolute host path so it remains portable inside capsules.
*   `defaults`: optional `{wardrobe, location, weather, surreal_twist}` used only when a brief omits overrides.

#### Open-Reference Catalogs (`assets/wardrobe_catalog.json`, `assets/locations_catalog.json`, `~/.muse7/custom_catalog.json`)
*   **`wardrobe_catalog.json` (`<= 20 KiB`)**: Curated inspiration cards grouped by `region` (`china`, `korea`, `japan`, `america`) and tagged by `use_case` (`affiliate`, `professional`, `casual`). Each entry defines `id`, `label`, `region`, `tags`, `prompt_tokens`, and `negative_tokens`.
*   **`locations_catalog.json` (`<= 22 KiB`)**: Two orthogonal dictionaries so combinations never cause combinatorial file bloat:
    *   `locations`: entries across four categories — `home_interior` (creator desk studio, warm living room, sunlit kitchen/home cafe, minimalist bedroom, balcony), `iconic_scenic` (Jeju Island coastal cliffs/cafes, Seoul street, Tokyo alley, Shanghai skyline, California coast, Bali cliff), `hidden_gem_nature` (Finland pine forest & quiet lake, misty green mountain meadow, secluded Jeju basalt cove, quiet Alpine valley — each carrying crowd-free tokens such as `empty serene landscape, no tourist crowd`), and `surreal_impossible` (floating glass teahouse above aurora clouds, bioluminescent rain library, inverted waterfall atrium, zero-gravity sunlit conservatory).
    *   `weather_atmosphere`: orthogonal lighting/weather cues (`clear_morning`, `golden_hour`, `misty_dawn`, `overcast_soft`, `gentle_rain`, `light_snow`, `warm_night`, `aurora_surreal`) defining `lighting_tokens`, `atmosphere_tokens`, and `color_grade_hint`.
*   **Zero Enum Lock-In Rule**: Any parameter passed to `compose_scene_context(character, wardrobe, location, weather, twist, surprise)` resolves in order:
    1.  User custom catalog (`~/.muse7/custom_catalog.json`) matching ID.
    2.  Built-in repo catalog (`assets/*.json`) matching ID.
    3.  **Freeform creative text**: If the input is not a catalog ID, it is accepted directly as creative prompt text after running `TaintGuard`, `LIKENESS_RE`, and `TRADEMARK_IP_RE` safety filters.
*   **Creative Mixer (`--surprise` / `--wild`)**: Deterministically (seeded or random) cross-pairs items across regions, categories (including `hidden_gem_nature` and `surreal_impossible`), and weather cues, returning a transparent breakdown (`selected_ids`, `composed_prompt_fragment`, `negative_fragment`) so Muse AI can propose unexpected creative combinations in chat and let the user accept, reroll, or edit.

### 3. State-Aware Onboarding & Legacy Upgrade Flow

Because `scripts/deploy_to_muse.sh --wire-home` executes before the user talks to Muse AI in chat, `studio/onboarding.py:check_onboarding_state()` classifies the installation using both `~/.muse7/onboarding.json` and pre-wire legacy breadcrumbs:

```text
muse7agency onboard --check --json
  |
  +-- onboarding.json status == COMPLETED or DEFERRED?
  |     YES -> return 1-line summary (active_character + quick commands); do NOT open wizard
  |
  +-- onboarding.json status == IN_PROGRESS?
  |     YES -> return resume card for current_step
  |
  +-- Detect legacy Muse 7 breadcrumbs?
  |     (any of: ~/Muse_7 exists, ~/.muse7/backups/cutover_*.json exists,
  |      ~/.muse7/backups/muse7.v1.pre-upgrade.db exists, cutover_home_* exists,
  |      or non-empty user prose outside markers in ~/SOUL.md or ~/MEMORY.md)
  |     YES -> return state="LEGACY_DETECTED" + read-only summary of detected Soul/Memory
  |            Options: [1] Convert & Keep Soul (read-only extract), [2] Start Fresh,
  |                     [3] Restore from Capsule, [4] Skip (DEFERRED)
  |     NO  -> return state="NEW" + Step 1 RPG card + Quick-Roll + Restore-from-Capsule shortcut
```

*   **Live CLI contract (mode-aware, 3 langkah)**: Character visual / S00 is **not** asked on Langkah 1. Mode 3 (Remake Viral) and Mode 4 (Clipper) skip character visual entirely. See `studio/onboarding.py` and `studio/comic_plan.py` (`TRACKS_SKIP_CHARACTER_VISUAL`). Historical 5-step character wizard below is UGC/Komik identity lock folded into Langkah 2–3.
*   **Checkpointed CLI Contract**:
    *   `muse7agency onboard --check --json`: non-mutating status check triggered at the end of `README.md` install/update prompts.
    *   `muse7agency onboard --step <1..3> --input-json '<payload>' --json`: saves draft fields into `~/.muse7/onboarding.json`, returns the next mode-branched step card with compact options (never dumping whole catalogs into chat).
    *   `muse7agency onboard --quick-roll <archetype> --name <name> [--mode anime|photorealistic_fictional|self_photo] --json`: creates a complete starter character in one turn.
    *   `muse7agency onboard --ingest-photo <path> --slug <slug> --json`: validates JPEG/PNG/WebP magic bytes, strips EXIF/GPS metadata (via FFmpeg `-map_metadata -1` with pure-Python fallback if FFmpeg lacks codec), caps size to `<= 5 MiB` (resizing max edge to `1536 px` if needed), writes to `~/.muse7/characters/<slug>/s00.<ext>` (`0o600`), and sets `anchor_status="LOCKED"`.
    *   `muse7agency onboard --skip --json`: marks `status="DEFERRED"` so future updates do not nag.

### 4. Studio Prompt Composition & QA Integration

*   **`studio/brief_compiler.py`**: Accepts optional overrides (`character_id`, `wardrobe`, `location`, `weather`, `twist`, `surprise`, `save_custom`) from CLI flags or spec files. Calls `studio.presets.compose_scene_context(...)` to append resolved identity/wardrobe/world/weather/surreal tokens into each scene's `visual_prompt` while preserving the exact `v3.1` 22-key episode contract.
*   **`studio/prompt_compiler.py`**:
    *   Keeps `S00` identity-invariant (neutral lighting, face/hair/anatomy/absence-lock) while applying mutable wardrobe, location, weather/lighting, and surreal twist tokens to Phase 2 spoke prompts.
    *   When the active character has `anchor_status == "LOCKED"` and `s00.<ext>` exists on disk, attaches `anchor_image_path` metadata in `HostSyscallBatch` so Muse AI can pass the saved local reference when host `media.generate_image` supports local files (saving 1 image-gen call), with automatic fallback to `anchor_tokens` text if the host requires an in-session `snapshot_id`.
*   **`studio/linter.py`**: Automatically enforces `ai_disclosure="realistic_synthetic"` (QA-14) when `visual_mode` is `photorealistic_fictional` or `self_photo` and episode mode uses AI-generated visuals, while keeping `LIKENESS_RE` (QA-13) intact to block third-party celebrity impersonation.

### 5. Portable Account-Migration Capsule (`tools/capsule.py`)

```text
EXPORT (old Muse VM)                           IMPORT (new Muse VM)
--------------------                           --------------------
1. Scan SOUL/MEMORY/AGENTS/DB/user-skills      1. Inspect header: plain .tar.gz or encrypted
   via TaintGuard + security_scanner           2. If encrypted: probe openssl -pbkdf2, verify
   -> FAIL CLOSED if secret found                 stdlib HMAC-SHA256 BEFORE decrypting via FD
   -> or --redact-secrets writes clean copy    3. Verify .sha256 & manifest.json schema/version
2. Consistent DB snapshot via sqlite3.backup()    (fail closed if db_user_version > SCHEMA_VERSION)
3. Strip <!-- MUSE7:BEGIN/END --> blocks       4. Pre-validate every TarInfo member:
   from AGENTS/SOUL/IDENTITY/MEMORY               reject abs paths, '..', symlinks, hardlinks,
   (preserve 100% of user text outside markers)   devices, >500 files, >100 MiB uncompressed
4. Allowlist-pack characters/, s00.*,          5. Extract with filter="data" into
   custom_catalog.json, onboarding.json,          $MUSE7_DATA_DIR/tmp/capsule_import_<pid>/
   user skills (exclude tmp/, backups/, *.mp4)    and verify per-file SHA-256 against manifest
5. Write manifest.json + streaming .tar.gz     6. Snapshot destination VM to
   in $MUSE7_DATA_DIR/tmp/ -> optional            ~/.muse7/backups/pre_capsule_import_<ts>/
   --encrypt (FD-piped openssl + stdlib HMAC)  7. Apply DB via sqlite3.backup(), merge/replace
6. Atomic rename to ~/workspace/your_files/       user prose & overlays, run wire_home_files()
   + write .sha256 sidecar (mode 0o600)           + ensure_schema() + rebuild skills_index
                                               8. Any failure -> atomic rollback from snapshot
```

#### Capsule Archive Envelope & Encryption Details
*   **Default format**: `muse7_capsule_<YYYYMMDD_HHMMSS>.tar.gz` + `muse7_capsule_<YYYYMMDD_HHMMSS>.tar.gz.sha256` inside `~/workspace/your_files/`.
*   **Optional `--encrypt` format** (`muse7_capsule_<YYYYMMDD_HHMMSS>.muse7capsule.enc`):
    *   Header JSON line (`magic="M7CAP1"`, `kdf="pbkdf2-sha256"`, `iter=100000`, `salt_hex`, `mac_hex`) followed by ciphertext produced by `openssl enc -aes-256-cbc -pbkdf2 -iter 100000 -salt -pass fd:<n>` (using `pass_fds` pipe so the passphrase never appears in `/proc/<pid>/cmdline`).
    *   An Encrypt-then-MAC `hmac.HMAC(mac_key, header_canonical + ciphertext, hashlib.sha256)` derived via `hashlib.pbkdf2_hmac` with a domain-separated salt authenticates the archive before `openssl` decryption runs.
    *   If `--encrypt` is requested and `openssl` is absent or lacks `-pbkdf2`, export fails closed with an actionable error message.
*   **Import conflict modes**: `muse7agency capsule import <path> --mode <dry-run|merge|replace>` (default `dry-run` when target VM already has data unless `--mode` is explicitly specified):
    *   `dry-run`: verifies integrity and prints a diff summary (character count, DB rows, markdown sections, user skills) without modifying disk.
    *   `merge`: adds missing characters/custom catalog/user skills and appends non-duplicate memory entries while keeping existing local characters on slug collision (reported clearly).
    *   `replace`: replaces target DB, user markdown outside markers, characters, custom catalog, and user skills after creating `pre_capsule_import_<ts>/`, then runs `wire_home_files()` + `init`.

## Alternatives Considered

### Alternative A: Store Characters, Custom Catalogs, and Onboarding State in SQLite (`SCHEMA_VERSION = 3`)
*   **Pros**: Centralizes all mutable state inside `~/.muse7/muse7.db` with transactional SQL queries.
*   **Cons**: Requires a v2-to-v3 schema migration, duplicates the existing JSON preset format already used by `assets/presets/char-*.json`, complicates manual inspection/editing of character profiles, and adds rollback surface area to `deploy_to_muse.sh --rollback-cutover`.
*   **Reason for Rejection**: Rejected by author: keeping SQLite at `SCHEMA_VERSION = 2` and storing character overlays in `~/.muse7/characters/<slug>/profile.json` lets `studio/presets.py` reuse the existing `char-*.json` schema with zero database migration risk.

### Alternative B: Closed Enum Allowlist for Characters, Outfits, Locations, and Weather
*   **Pros**: Guarantees every CLI flag maps to a pre-tested catalog ID with predictable token length.
*   **Cons**: Locks creators inside a static list of presets, blocks spontaneous surreal or beyond-logic concepts, and forces users to wait for repository updates whenever they want a new outfit, destination, or atmospheric idea.
*   **Reason for Rejection**: Rejected by author: built-in catalogs must act as inspiration references rather than hard walls; accepting freeform custom text (guarded only by `TaintGuard`, `LIKENESS_RE`, and `TRADEMARK_IP_RE`) alongside `--surprise`/`--wild` cross-mixing preserves creative freedom.

### Alternative C: Flat Pre-Multiplied Location × Weather Presets
*   **Pros**: Hand-tuned prompt phrasing for every single location-and-weather pair.
*   **Cons**: Causes combinatorial growth inside `assets/` (for example 25 locations × 8 weather moods = 200 entries), consumes byte budget quickly, and makes maintenance slow.
*   **Reason for Rejection**: Splitting `locations` (including `home_interior`, `iconic_scenic`, `hidden_gem_nature`, and `surreal_impossible`) and `weather_atmosphere` into two orthogonal maps in `assets/locations_catalog.json` produces hundreds of combinations from a compact `<= 22 KiB` file.

### Alternative D: Mandatory Capsule Encryption by Default, `openssl -k` CLI Flag, or Pure-Python Custom Cipher
*   **Pros**: Mandatory encryption prevents plaintext archives on disk; a pure-Python cipher avoids probing the `openssl` binary.
*   **Cons**: Mandatory encryption adds passphrase friction to routine personal `.tar.gz` backups; passing passwords via `openssl -k` exposes secrets in `/proc/<pid>/cmdline`; writing custom cryptography in pure Python introduces high security defect risk.
*   **Reason for Rejection**: Rejected by author: defaulting to `.tar.gz` + `.sha256` with fail-closed pre-export secret scanning (`--redact-secrets`) and optional `--encrypt` (FD-piped `openssl` AES-256-CBC + PBKDF2 wrapped in stdlib HMAC-SHA256) keeps daily account migration simple while offering authenticated encryption without `pip` when needed.

### Alternative E: Copy `AGENTS.md`, `SOUL.md`, `IDENTITY.md`, and `MEMORY.md` Verbatim Across Hosts
*   **Pros**: Slightly simpler export/import logic because marker blocks are not parsed.
*   **Cons**: Copies old host-specific paths (such as `/home/olduser/Muse7-Agency`) inside `<!-- MUSE7:BEGIN -->...<!-- MUSE7:END -->` blocks and leaves stale absolute paths inside `muse7.db` `skills_index`, breaking commands on the new VM.
*   **Reason for Rejection**: Stripping managed marker blocks during export/import preserves 100% of user-written prose outside markers while letting destination `wire_home_files()` + `init` generate accurate host paths.

### Alternative F: Bump `episode.json` to `v3.2`, Add New `custom-skills/`, and Place Onboarding in `tools/`
*   **Pros**: Exposes explicit `wardrobe_id`/`location_id`/`lighting_id` fields at the episode root and separates onboarding into a standalone skill file.
*   **Cons**: Breaks `studio/episodes.py:validate_episode_schema()` and existing v3.1 studio tests, breaches the `4,800 B` aggregate `custom-skills/` frontmatter ceiling (only `225 B` remaining), and violates `tests/test_architecture_dag.py` if `tools/onboarding.py` imports `studio/presets.py`.
*   **Reason for Rejection**: Rejected by author: keeping `episode.json` at `v3.1` (composing resolved tokens into `visual_prompt`), omitting new skill files, placing capsule logic in `tools/capsule.py`, and placing onboarding in `studio/onboarding.py` preserves all existing DAG, schema, and byte-budget invariants.

--------------------------------------------------------------------------------

## Non-Functional Requirements

*   **Security & Privacy**:
    *   All character directories use `0o700`; exported capsules and `s00.*` files use `0o600`.
    *   `self_photo` ingest strips EXIF/GPS/camera metadata and rejects non-image files by magic-byte inspection.
    *   Pre-export secret scan runs `TaintGuard` + `tools/security_scanner.py` and fails closed on detected credentials unless `--redact-secrets` is passed (which scrubs only the staged export copy).
    *   `.gitignore` excludes `*.muse7capsule*` and `*muse7_capsule*.tar.gz*`, and `tools/security_scanner.py` flags capsule filenames as `CRITICAL` in both `scan_path` and `scan_git_diff`.
    *   Tar extraction enforces member allowlist, `filter="data"`, zero symlinks/hardlinks/devices, `<= 500` members, and `<= 100 MiB` uncompressed ceiling.
*   **Performance, Memory & Byte Budgets**:
    *   Zero bytes written to `/tmp`; all staging uses `$MUSE7_DATA_DIR/tmp` with guaranteed cleanup (`finally`).
    *   Streaming `tarfile` + chunked SHA-256 hashing keeps capsule export/import peak RSS well below `235 MiB` (target `< 45 MiB`).
    *   New `assets/` JSON catalogs stay `<= 45 KiB` combined (total `assets/` `< 90 KiB`, far below the `450 KiB` cap).
    *   `AGENTS.md` addition stays `<= 150 B` (total `AGENTS.md` `<= 1,365 B` vs `1,600 B` cap; combined core files `<= 2,945 B` vs `4,096 B` cap).
    *   Zero new `custom-skills/` files (`4,575 / 4,800 B` aggregate frontmatter unchanged).
*   **Rollout, Compatibility & Rollback**:
    *   Backward compatible with existing `Muse 7` cutovers (`--rollback-cutover` unchanged), SQLite `SCHEMA_VERSION = 2`, and `episode.json` `v3.1`.
    *   Every `capsule import` creates `~/.muse7/backups/pre_capsule_import_<ts>/` before touching target state and rolls back atomically on any verification or apply error.
    *   Zero `from __future__ import annotations`; zero `ResourceWarning` under `python3 -W error::ResourceWarning`.

--------------------------------------------------------------------------------

### Additional Resources

*   [ARCHITECTURE.md](../ARCHITECTURE.md) — Muse7-Agency 4-layer DAG, runtime constraints, and module layout.
*   [REFERENCE-LEDGER.md](../REFERENCE-LEDGER.md) — Project reference ledger, schema contracts, and byte budgets.
*   [test_architecture_dag.py](../../tests/test_architecture_dag.py) — Automated DAG, byte-budget, and static hygiene verification.

### Future Improvements

*   **Lookbook multi-angle anchor sheets**: Allow a creator to attach optional side/full-body reference sheets alongside `s00.*` once host image generators consistently support multi-image conditioning.
*   **Scheduled automatic local capsules**: Optional weekly cron snippet exporting a redacted `.tar.gz` snapshot into `$MUSE7_DATA_DIR/backups/` with rolling retention.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

All changes below preserve zero `pip` dependencies, zero `from __future__ import annotations`, SQLite `SCHEMA_VERSION = 2`, `episode.json` `v3.1`, and the existing `tests/test_architecture_dag.py` rules without relaxing any invariant or byte budget.

### Target Files to Create/Modify

#### 1. `core/config.py` (Modify)
*   **Type / Scope**: Layer 0 Python configuration module.
*   **Proposed Changes**: Extend `Muse7Config` and `load_config()` with four additive path properties/attributes derived from `data_dir` (`$MUSE7_DATA_DIR`): `characters_dir` (`data_dir / "characters"`), `onboarding_state_path` (`data_dir / "onboarding.json"`), `custom_catalog_path` (`data_dir / "custom_catalog.json"`), and `user_skills_dir` (`data_dir / "skills"`). Keep all existing fields, environment variables, and defaults backward compatible.
*   **Rationale**: Centralizes all mutable user-overlay paths in Layer 0 so both `studio/` and `tools/capsule.py` share one path contract without cross-importing each other.

#### 2. `tools/home_wiring.py` (Modify)
*   **Type / Scope**: Layer 2 home-directory wiring utility.
*   **Proposed Changes**: Add a pure helper `strip_managed_blocks(text: str) -> str` that removes `<!-- MUSE7:BEGIN -->...<!-- MUSE7:END -->` blocks cleanly while returning 100% of outside-marker user text intact, plus `extract_outside_marker_sections(home_dir: Path) -> Dict[str, str]` for `AGENTS.md`, `IDENTITY.md`, `SOUL.md`, and `MEMORY.md`. Keep `wire_home_files()` and existing byte-budget constants unchanged.
*   **Rationale**: Reused by both `studio/onboarding.py` (read-only legacy `Muse 7` Soul preview) and `tools/capsule.py` (portable cross-host markdown export/import without carrying stale `/home/<olduser>` paths).

#### 3. `tools/security_scanner.py` (Modify)
*   **Type / Scope**: Layer 2 security and secret scanner.
*   **Proposed Changes**: Add a `CRITICAL` filename/path rule matching `*.muse7capsule*` and `*muse7_capsule*.tar.gz*` inside `scan_path()` and `scan_git_diff()`. Ensure `scan_path()` can also scan arbitrary text payloads (or expose `scan_text_for_secrets(text: str, label: str)`) so `tools/capsule.py` can reuse the exact same secret/entropy detectors before packaging.
*   **Rationale**: Prevents accidental commits of personal migration capsules to public Git repositories and centralizes pre-export credential scanning.

#### 4. `tools/capsule.py` (Create)
*   **Type / Scope**: Layer 2 account-migration backup/restore module (imports only `core.*`, `memory.*`, `registry.*`, `tools.home_wiring`, `tools.security_scanner` — zero `studio/*` imports).
*   **Proposed Changes**:
    *   `probe_openssl_pbkdf2() -> Dict[str, Any]`: checks `openssl` binary availability and `-pbkdf2` support without invoking shell interpolation.
    *   `export_capsule(config, home_dir, output_path=None, encrypt=False, passphrase=None, redact_secrets=False) -> Dict[str, Any]`:
        1. Scans `SOUL.md`, `IDENTITY.md`, `MEMORY.md`, `AGENTS.md` (outside markers), `memory_entries`, and user skills via `core.taint_guard` + `tools.security_scanner`. Fails closed if secrets are found unless `redact_secrets=True` (scrubbing only the staged copy in `$MUSE7_DATA_DIR/tmp/capsule_export_<pid>/`).
        2. Copies `muse7.db` atomically via `sqlite3.backup()`.
        3. Strips `<!-- MUSE7:BEGIN/END -->` blocks via `tools.home_wiring.strip_managed_blocks()`.
        4. Allowlist-packs `muse7.db`, stripped user markdowns, `onboarding.json`, `custom_catalog.json`, `characters/<slug>/` (`profile.json` + `s00.*`), and `skills/` (excluding `tmp/`, `backups/`, `*.mp4`, `*.m4a`, `__pycache__/`, `.git/`).
        5. Generates `manifest.json` (`capsule_schema_version=1`, `db_user_version=SCHEMA_VERSION`, `created_at`, per-file SHA-256 and byte sizes).
        6. Streams `.tar.gz` inside `$MUSE7_DATA_DIR/tmp/`, optionally encrypts via FD-piped `openssl enc -aes-256-cbc -pbkdf2 -iter 100000 -salt -pass fd:<n>` wrapped in a JSON-header + stdlib `hashlib.pbkdf2_hmac` / `hmac` Encrypt-then-MAC envelope (`.muse7capsule.enc`), atomically moves into `~/workspace/your_files/` (mode `0o600`), writes `.sha256` sidecar, and cleans up staging in `finally`.
    *   `inspect_capsule(capsule_path, passphrase=None) -> Dict[str, Any]`: validates checksum/envelope/HMAC and returns manifest summary without extracting to disk.
    *   `import_capsule(config, home_dir, capsule_path, mode="dry-run", passphrase=None) -> Dict[str, Any]`:
        1. Validates `.sha256` (if sidecar present) and verifies HMAC before decrypting when encrypted.
        2. Pre-validates every `TarInfo` member (rejects absolute paths, `..`, symlinks, hardlinks, FIFOs/devices, unlisted files, `> 500` members, `> 100 MiB` total uncompressed bytes) and extracts via Python 3.12 `filter="data"` into `$MUSE7_DATA_DIR/tmp/capsule_import_<pid>/`.
        3. Verifies every file SHA-256 and fails closed if `manifest.db_user_version > SCHEMA_VERSION` or unsupported `capsule_schema_version`.
        4. In `dry-run` mode, returns diff summary without touching target state.
        5. In `merge` or `replace` mode, creates `~/.muse7/backups/pre_capsule_import_<ts>/` snapshot first, applies DB (`sqlite3.backup()` for replace; deduplicated row merge for merge), restores user markdown prose outside markers, restores `characters/` (`0o700`, `s00.*` `0o600`), `custom_catalog.json`, `onboarding.json`, and user skills into `user_skills_dir` (never overwriting repo skills), then invokes `wire_home_files()`, `ensure_schema()`, and skills index / capability probe rebuild. Rolls back atomically from `pre_capsule_import_<ts>/` on any failure.
*   **Rationale**: Delivers portable, tamper-evident, cross-host account migration inside DAG Layer 2 (`tools/`) with zero `pip` dependencies and zero `/tmp` writes.

#### 5. `assets/wardrobe_catalog.json` (Create)
*   **Type / Scope**: Read-only on-demand JSON reference cartridge (`<= 20 KiB`).
*   **Proposed Changes**: Curated starter wardrobe entries across 4 regions (`china`, `korea`, `japan`, `america`) tagged by `affiliate`, `professional`, and `casual` (4–6 outfits per region, ~20 entries total). Each entry specifies `id`, `label`, `region`, `tags`, `prompt_tokens`, and `negative_tokens` free of brand trademarks or celebrity names.
*   **Rationale**: Gives creators fast regional styling inspiration for affiliate and professional UGC without loading catalog bytes into the default prompt.

#### 6. `assets/locations_catalog.json` (Create)
*   **Type / Scope**: Read-only on-demand two-axis JSON reference cartridge (`<= 22 KiB`).
*   **Proposed Changes**: Two orthogonal sections:
    *   `locations`: entries across `home_interior` (creator desk studio, warm living room, sunlit kitchen/home cafe, minimalist bedroom, cozy balcony), `iconic_scenic` (Jeju Island coastal cliffs, Jeju seaside cafe, Seoul street, Tokyo lantern lane, Shanghai riverside, California coast, Bali cliff), `hidden_gem_nature` (Finland pine forest & quiet lake, Lapland birch lakeside, misty green mountain meadow, secluded Jeju basalt cove, quiet Alpine ridge — each including crowd-free tokens), and `surreal_impossible` (floating glass teahouse above aurora clouds, bioluminescent rain library, inverted waterfall atrium, zero-gravity botanical conservatory).
    *   `weather_atmosphere`: orthogonal mood/lighting axis (`clear_morning`, `golden_hour`, `misty_dawn`, `overcast_soft`, `gentle_rain`, `light_snow`, `warm_night`, `aurora_surreal`) with `lighting_tokens`, `atmosphere_tokens`, and `color_grade_hint`.
*   **Rationale**: Enables hundreds of grounded, hidden-gem, and surreal scene combinations with consistent lighting while keeping `assets/` far below the `450 KiB` cap.

#### 7. `studio/presets.py` (Modify)
*   **Type / Scope**: Layer 2 preset, overlay, and open-reference catalog resolver.
*   **Proposed Changes**:
    *   Update `load_preset()` and `list_presets()` to accept an optional `data_dir` (defaulting from `load_config()`) and check `~/.muse7/characters/<slug>/profile.json` overlays before `assets/presets/`, emitting a warning field if a user slug collides with a built-in `char-*` ID.
    *   Add lazy loaders: `load_wardrobe_catalog(region=None, tag=None, data_dir=None, assets_dir=None)`, `load_locations_catalog(category=None, data_dir=None, assets_dir=None)`, `load_weather_catalog(data_dir=None, assets_dir=None)`, `load_custom_catalog(data_dir=None)`, and `save_custom_catalog_item(kind, item_id, label, prompt_tokens, negative_tokens="", data_dir=None)`.
    *   Add `suggest_creative_remix(seed=None, wild=False, data_dir=None, assets_dir=None) -> Dict[str, Any]` (`--surprise` / `--wild`) that pairs cross-region outfits, locations (including `hidden_gem_nature` and `surreal_impossible`), and weather cues.
    *   Add pure `compose_scene_context(character=None, wardrobe=None, location=None, weather=None, twist=None, surprise=False, wild=False, seed=None, data_dir=None, assets_dir=None) -> Dict[str, Any]` resolving IDs (custom catalog -> built-in catalog) OR accepting unrestricted freeform creative text after safety screening (`TaintGuard`, `LIKENESS_RE`, `TRADEMARK_IP_RE`) with deterministic token-length capping.
*   **Rationale**: Unifies user overlays and open-reference composition inside the existing preset module without duplicating character infrastructure or bloating `prompt_compiler.py`.

#### 8. `studio/onboarding.py` (Create)
*   **Type / Scope**: Layer 2 (`studio/`) state-aware onboarding and photo-ingest module.
*   **Proposed Changes**:
    *   `extract_legacy_soul_summary(home_dir, data_dir) -> Dict[str, Any]`: detects legacy `Muse 7` breadcrumbs (`~/Muse_7`, `cutover_*.json`, `muse7.v1.pre-upgrade.db`, `cutover_home_*`, and outside-marker text via `tools.home_wiring.extract_outside_marker_sections()`) read-only without mutating user markdown.
    *   `check_onboarding_state(config, home_dir) -> Dict[str, Any]`: returns `NEW` (with Step 1 card + Quick-Roll + Restore-from-Capsule options), `LEGACY_DETECTED` (with read-only legacy preview and `[1] Convert & Keep Soul`, `[2] Start Fresh`, `[3] Restore from Capsule`, `[4] Skip`), `IN_PROGRESS` (resume card), or `COMPLETED`/`DEFERRED` (compact 1-line status summary only).
    *   `apply_onboarding_step(config, home_dir, step, payload) -> Dict[str, Any]`: advances steps 1–5, persists draft state to `~/.muse7/onboarding.json`, validates modular traits and visual modes (`anime`, `photorealistic_fictional`, `self_photo`), and finalizes `~/.muse7/characters/<slug>/profile.json` (`0o700` dir) + sets `active_character`.
    *   `quick_roll_character(config, archetype, name, visual_mode="photorealistic_fictional", slug=None) -> Dict[str, Any]`: one-turn starter character creation.
    *   `ingest_self_photo(config, slug, source_path) -> Dict[str, Any]`: checks JPEG/PNG/WebP magic bytes, strips EXIF/GPS metadata (FFmpeg `-map_metadata -1` with pure-Python strip fallback), enforces `<= 5 MiB` (resizing max edge `1536 px` if needed), writes `s00.<ext>` (`0o600`), and updates `anchor_status="LOCKED"`.
    *   `skip_onboarding(config) -> Dict[str, Any]`: marks status `DEFERRED`.
*   **Rationale**: Drives the RPG-style chat onboarding flow deterministically while handling legacy `Muse 7` cutover timing and self-photo privacy cleanly.

#### 9. `studio/brief_compiler.py` (Modify)
*   **Type / Scope**: Layer 2 episode brief compiler.
*   **Proposed Changes**: Extend `compile_from_spec()` and `compile_from_prompt()` with optional open-reference arguments (`wardrobe`, `location`, `weather`, `twist`, `surprise`, `wild`, `save_custom`). When provided (or when active user character defines defaults), invoke `studio.presets.compose_scene_context()` to inject resolved context tokens into each scene's `visual_prompt`. Automatically set `ai_disclosure="realistic_synthetic"` when `visual_mode` is `photorealistic_fictional` or `self_photo` and the episode uses AI visuals. Keep `episode.json` strictly on the `v3.1` 22-key contract.
*   **Rationale**: Wires open-reference character, wardrobe, world, weather, and surreal creative prompts directly into video production without breaking existing episode validation.

#### 10. `studio/prompt_compiler.py` (Modify)
*   **Type / Scope**: Layer 2 visual prompt and `HostSyscallBatch` compiler.
*   **Proposed Changes**: Keep `_build_s00_prompt()` focused on identity-invariant neutral-lighting traits (`anchor_tokens`, `anatomy_traits`, `absence_lock`) while letting Phase-2 spoke prompts carry mutable wardrobe, location, weather/lighting, and surreal context. In `compile_host_syscall_batch()`, if the selected character has `anchor_status == "LOCKED"` and a valid local `s00.*` file on disk, attach `anchor_image_path` metadata so Muse AI can reuse the saved portrait when supported, with automatic `anchor_tokens` text fallback.
*   **Rationale**: Maintains visual identity stability across wildly different locations, weather, and surreal concepts while opportunistically reducing image-generation quota usage.

#### 11. `studio/linter.py` (Modify)
*   **Type / Scope**: Layer 2 QA-01..QA-15 linter.
*   **Proposed Changes**: Ensure QA-14 (`_REALISTIC_DISCLOSURE_TRIGGER_RE` / `ai_disclosure`) treats user characters with `visual_mode in ("photorealistic_fictional", "self_photo")` as requiring `realistic_synthetic` disclosure when AI visuals are generated, while ensuring neutral `self_photo` phrasing does not trigger false positives on third-party celebrity `LIKENESS_RE` (QA-13).
*   **Rationale**: Aligns photorealistic and self-photo UGC modes with Muse7-Agency's existing disclosure and anti-impersonation gates.

#### 12. `cli/muse7_ctl.py` (Modify)
*   **Type / Scope**: Layer 3 unified CLI entrypoint.
*   **Proposed Changes**:
    *   Add top-level `onboard` subparser (`--check`, `--step`, `--input-json`, `--quick-roll`, `--name`, `--mode`, `--ingest-photo`, `--slug`, `--skip`, `--json`).
    *   Add top-level `capsule` subparser with `export` (`--output`, `--encrypt`, `--passphrase-env`, `--redact-secrets`, `--json`), `import` (`path`, `--mode dry-run|merge|replace`, `--passphrase-env`, `--json`), and `inspect` (`path`, `--passphrase-env`, `--json`).
    *   Add `studio catalog` subcommand (`--wardrobe`, `--locations`, `--weather`, `--region`, `--category`, `--tag`, `--surprise`, `--wild`, `--save-custom`, `--json`) and extend `studio brief` with `--wardrobe`, `--location`, `--weather`, `--twist`, `--surprise`, `--wild`, and `--save-custom`.
*   **Rationale**: Exposes onboarding, open-reference creative remixing, and account migration through the standard `muse7agency` CLI with JSON output suitable for Muse AI chat orchestration.

#### 13. `.gitignore` (Modify)
*   **Type / Scope**: Repository Git ignore rules.
*   **Proposed Changes**: Append `*.muse7capsule*` and `*muse7_capsule*.tar.gz*`.
*   **Rationale**: First line of defense preventing migration capsules containing personal memories or self-photos from being staged in Git.

#### 14. `AGENTS.md` (Modify)
*   **Type / Scope**: Core agent operating instructions (hard cap `<= 1,600 B`, currently `1,211 B`).
*   **Proposed Changes**: Add one concise line (`<= 150 B`) documenting `onboard --check --json` (post-install/update character setup) and `capsule export|import` (portable backup/migration).
*   **Rationale**: Keeps Muse AI aware of both commands across sessions while staying well below the `1,600 B` file cap and `4,096 B` combined core-file cap.

#### 15. `README.md` (Modify)
*   **Type / Scope**: User-facing GitHub landing page and copy-paste Muse AI prompts.
*   **Proposed Changes**: Append one final step to both **Prompt Install** and **Prompt Update** instructing Muse AI to run `muse7agency onboard --check --json` and follow its returned state (`NEW`/`LEGACY_DETECTED` opens the guided game-style character setup in chat; `COMPLETED` shows a one-line status summary only). Add a short, plain-Indonesian **Backup & Pindah Akun** snippet (`muse7agency capsule export` / `import`) matching the existing zero-jargon style.
*   **Rationale**: Connects installation and upgrades directly to the automatic chat onboarding experience and gives users a copy-paste migration guide.

#### 16. `docs/ARCHITECTURE.md` (Modify)
*   **Type / Scope**: Technical architecture documentation.
*   **Proposed Changes**: Document `studio/onboarding.py`, `tools/capsule.py`, the `~/.muse7/` overlay layout (`characters/`, `onboarding.json`, `custom_catalog.json`), the two-axis open-reference catalog architecture, and the capsule manifest/envelope format.
*   **Rationale**: Keeps living architecture docs aligned with actual modules and data layouts.

#### 17. `tests/test_onboarding_and_catalogs.py` (Create)
*   **Type / Scope**: Unit and integration test suite.
*   **Proposed Changes**: Test `NEW`, `LEGACY_DETECTED` (including post-`wire_home_files` cutover breadcrumbs and read-only `SOUL.md` preservation), `IN_PROGRESS` resume, `COMPLETED` 1-line summary, and `DEFERRED` skip; test 5-step progression, Quick-Roll, all 3 visual modes (`anime`, `photorealistic_fictional`, `self_photo`), EXIF stripping + magic-byte rejection + `0o700`/`0o600` permissions, `PENDING_ANCHOR` fallback; test user overlay precedence over `assets/presets/`, open-reference freeform custom text (no enum rejection), `--surprise`/`--wild` cross-mixing, `~/.muse7/custom_catalog.json` persistence, `episode.json` v3.1 schema compliance, QA-14 auto-disclosure, and a catalog gate verifying every built-in wardrobe/location/weather entry passes `TaintGuard`, `LIKENESS_RE`, `TRADEMARK_IP_RE`, and byte budgets.
*   **Rationale**: Locks every onboarding transition, open-reference behavior, and privacy/lint invariant against regression.

#### 18. `tests/test_capsule_migration.py` (Create)
*   **Type / Scope**: Unit and end-to-end migration test suite.
*   **Proposed Changes**: Test default `.tar.gz` + `.sha256` export and cross-host `import` (`dry-run`, `merge`, `replace`) across two simulated home directories with different paths; verify WAL-mode `sqlite3.backup()` integrity, marker block stripping + destination `wire_home_files()` rewiring, outside-marker user prose preservation, character/`s00.*`/`custom_catalog.json`/user-skill restoration without overwriting repo skills; test fail-closed secret scan + non-destructive `--redact-secrets`; test optional `--encrypt` (FD-piped `openssl` + HMAC tamper and wrong-password rejection + mocked missing `openssl` fail-closed); test tar-slip (`../`), absolute path, symlink, hardlink, and size-bomb rejection; test automatic rollback from `pre_capsule_import_<ts>/` on injected mid-import failure; verify `0 B` on `/tmp` and `tools/security_scanner.py` `CRITICAL` capsule filename detection.
*   **Rationale**: Proves long-term portability, security hardening, and zero-data-loss rollback under real failure conditions.

### Verification Plan

*   **Compilation & Syntax**:
    *   `python3 -m py_compile core/*.py memory/*.py registry/*.py tools/*.py studio/*.py cli/*.py tests/*.py && bash -n scripts/deploy_to_muse.sh` -> exit `0`.
*   **Unit & Regression Tests (Zero `ResourceWarning`)**:
    *   `python3 -W error::ResourceWarning -m unittest discover -s tests -v` -> all existing `146` tests plus all new tests in `test_onboarding_and_catalogs.py` and `test_capsule_migration.py` pass with `0` failures, `0` errors, `0` skipped, and `0` `ResourceWarning`.
*   **DAG, Byte Budgets & Static Hygiene**:
    *   `python3 -m unittest tests/test_architecture_dag.py -v` -> confirms 4-layer DAG (`tools/capsule.py` has zero `studio/*` imports), zero `from __future__ import annotations`, `AGENTS.md <= 1,600 B`, combined core files `< 4,096 B`, `assets/ < 450 KiB`, and `custom-skills/` frontmatter `< 4,800 B`.
    *   `python3 cli/muse7_ctl.py verify --diff --strict --json` -> exit `0`, `"status": "CLEAN"`, `"findings": []`.
*   **Runtime Health, Memory & End-to-End Integration**:
    *   `python3 cli/muse7_ctl.py doctor --fix --json` -> `overall_status: "HEALTHY"`, `self_rss_mib < 40 MiB`.
    *   End-to-end CLI smoke in isolated temp `HOME` + `MUSE7_DATA_DIR`: run `onboard --check --json` (`NEW`), complete Quick-Roll + custom surreal location brief (`studio brief --surprise --wild`), export `.tar.gz` + `.sha256` capsule (`capsule export --json`), import into a second clean `HOME` (`capsule import --mode replace --json`), confirm restored character, SQLite memory, and `SOUL.md` user notes, and assert `0` bytes created in `/tmp` and peak PGID RSS `< 235 MiB`.

--------------------------------------------------------------------------------

*Drafted with EGM*

