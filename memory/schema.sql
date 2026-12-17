-- SQLite WAL + FTS5 v2 Schema for Muse7-Agency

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
