-- SQLite WAL + FTS5 v3 Schema for Muse7-Agency

PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS evidence_ledger (
    evidence_id TEXT PRIMARY KEY,
    task_name TEXT NOT NULL,
    status TEXT NOT NULL,
    stdout_sha256 TEXT NOT NULL,
    watched_files_json TEXT NOT NULL,
    command_kind TEXT NOT NULL DEFAULT 'other',
    command_summary TEXT NOT NULL DEFAULT '',
    exit_code INTEGER,
    duration_ms REAL,
    peak_rss_mib REAL,
    trace_id TEXT NOT NULL DEFAULT '',
    timestamp REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_entries (
    entry_id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    content TEXT NOT NULL,
    metadata_json TEXT,
    timestamp REAL NOT NULL,
    expires_at REAL,
    status TEXT NOT NULL DEFAULT 'active'
);

CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    entry_id UNINDEXED,
    content,
    category,
    tokenize="unicode61"
);

CREATE TRIGGER IF NOT EXISTS memory_ai AFTER INSERT ON memory_entries BEGIN
    INSERT INTO memory_fts(entry_id, content, category) VALUES (new.entry_id, new.content, new.category);
END;

CREATE TRIGGER IF NOT EXISTS memory_au AFTER UPDATE ON memory_entries BEGIN
    DELETE FROM memory_fts WHERE entry_id = old.entry_id;
    INSERT INTO memory_fts(entry_id, content, category) VALUES (new.entry_id, new.content, new.category);
END;

CREATE TRIGGER IF NOT EXISTS memory_ad AFTER DELETE ON memory_entries BEGIN
    DELETE FROM memory_fts WHERE entry_id = old.entry_id;
END;

CREATE TABLE IF NOT EXISTS session_summaries (
    session_id TEXT PRIMARY KEY,
    summary_text TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS skills_index (
    skill_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'AVAILABLE'
);

CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(
    skill_id UNINDEXED,
    domain,
    name,
    description,
    tokenize="unicode61"
);

CREATE TRIGGER IF NOT EXISTS skills_ai AFTER INSERT ON skills_index BEGIN
    INSERT INTO skills_fts(skill_id, domain, name, description) VALUES (new.skill_id, new.domain, new.name, new.description);
END;

CREATE TRIGGER IF NOT EXISTS skills_au AFTER UPDATE ON skills_index BEGIN
    DELETE FROM skills_fts WHERE skill_id = old.skill_id;
    INSERT INTO skills_fts(skill_id, domain, name, description) VALUES (new.skill_id, new.domain, new.name, new.description);
END;

CREATE TRIGGER IF NOT EXISTS skills_ad AFTER DELETE ON skills_index BEGIN
    DELETE FROM skills_fts WHERE skill_id = old.skill_id;
END;

CREATE TABLE IF NOT EXISTS capabilities (
    capability_id TEXT PRIMARY KEY,
    type TEXT NOT NULL, -- binary, python_module, skill, connector
    name TEXT NOT NULL,
    status TEXT NOT NULL, -- AVAILABLE, CATALOG_ONLY, BLOCKED_REGION, MISSING
    details TEXT,
    locked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS learned_rules (
    rule_id TEXT PRIMARY KEY,
    source_kind TEXT NOT NULL,
    rule_text TEXT NOT NULL,
    pattern TEXT NOT NULL DEFAULT '',
    topic_tags TEXT NOT NULL DEFAULT '',
    severity TEXT NOT NULL DEFAULT 'WARN',
    hit_count INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL,
    last_seen_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS publish_metrics (
    post_id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL DEFAULT '',
    hook_id TEXT NOT NULL DEFAULT '',
    formula_id TEXT NOT NULL DEFAULT '',
    format TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT '',
    objective TEXT NOT NULL DEFAULT '',
    views INTEGER NOT NULL DEFAULT 0,
    empty_views INTEGER NOT NULL DEFAULT 0,
    follows INTEGER NOT NULL DEFAULT 0,
    meaningful_replies INTEGER NOT NULL DEFAULT 0,
    leads INTEGER NOT NULL DEFAULT 0,
    clicks INTEGER NOT NULL DEFAULT 0,
    published_at REAL,
    recorded_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS content_versions (
    version_id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL,
    parent_episode_id TEXT,
    generation INTEGER NOT NULL DEFAULT 1,
    objective TEXT NOT NULL DEFAULT '',
    hook_id TEXT NOT NULL DEFAULT '',
    formula_id TEXT NOT NULL DEFAULT '',
    format TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS social_queue (
    item_id TEXT PRIMARY KEY,
    idea TEXT NOT NULL,
    platform TEXT NOT NULL,
    format TEXT NOT NULL DEFAULT '',
    draft TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    due_at REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS social_leads (
    lead_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    channel TEXT NOT NULL,
    intent TEXT NOT NULL DEFAULT 'unknown',
    status TEXT NOT NULL DEFAULT 'open',
    notes TEXT NOT NULL DEFAULT '',
    last_touch_at REAL,
    next_due_at REAL,
    cadence_step INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS social_touches (
    touch_id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL,
    day_offset INTEGER NOT NULL,
    channel TEXT NOT NULL,
    draft TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at REAL NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES social_leads(lead_id)
);

CREATE TABLE IF NOT EXISTS posts_log (
    post_id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    format TEXT NOT NULL DEFAULT '',
    hook TEXT NOT NULL DEFAULT '',
    impressions INTEGER NOT NULL DEFAULT 0,
    likes INTEGER NOT NULL DEFAULT 0,
    comments_replies INTEGER NOT NULL DEFAULT 0,
    saves_bookmarks INTEGER NOT NULL DEFAULT 0,
    profile_visits INTEGER NOT NULL DEFAULT 0,
    new_followers INTEGER NOT NULL DEFAULT 0,
    published_at REAL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_growth (
    row_id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    platform TEXT NOT NULL,
    followers INTEGER NOT NULL DEFAULT 0,
    net_delta INTEGER NOT NULL DEFAULT 0,
    manual_replies INTEGER NOT NULL DEFAULT 0,
    rest_day INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    UNIQUE(day, platform)
);

CREATE TABLE IF NOT EXISTS peer_benchmarks (
    bench_id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    account TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    hook TEXT NOT NULL DEFAULT '',
    impressions INTEGER NOT NULL DEFAULT 0,
    comments_replies INTEGER NOT NULL DEFAULT 0,
    comment_ratio REAL NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    recorded_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS draft_bank (
    draft_id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    format TEXT NOT NULL DEFAULT '',
    hook TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 50,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS trend_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL,
    generated_at TEXT NOT NULL,
    source_page TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    sample_json TEXT NOT NULL DEFAULT '{}',
    findings_json TEXT NOT NULL DEFAULT '[]',
    anti_patterns_json TEXT NOT NULL DEFAULT '[]',
    limits_json TEXT NOT NULL DEFAULT '[]',
    payload_json TEXT NOT NULL,
    synced_at REAL NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS trend_formulas (
    formula_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    markets_json TEXT NOT NULL,
    platforms_json TEXT NOT NULL,
    aspect TEXT NOT NULL,
    duration_target REAL,
    duration_min REAL,
    duration_max REAL,
    first_cut_s REAL,
    shots INTEGER,
    motion_by_0_2s INTEGER NOT NULL DEFAULT 1,
    hook_0_3s TEXT NOT NULL DEFAULT '',
    structure_json TEXT NOT NULL DEFAULT '[]',
    audio TEXT NOT NULL DEFAULT '',
    narration INTEGER NOT NULL DEFAULT 0,
    on_screen_text TEXT NOT NULL DEFAULT '',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    examples_json TEXT NOT NULL DEFAULT '[]',
    ai_production TEXT NOT NULL DEFAULT '',
    formula_json TEXT NOT NULL,
    FOREIGN KEY (snapshot_id) REFERENCES trend_snapshots(snapshot_id)
);
