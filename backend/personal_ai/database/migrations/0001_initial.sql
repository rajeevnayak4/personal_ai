-- 0001_initial: core schema for My Personal AI.
-- Timestamps are ISO-8601 UTC strings. Large files (documents, models) live
-- in managed directories on disk; tables store paths and metadata only.

CREATE TABLE users (
    id            INTEGER PRIMARY KEY,
    display_name  TEXT    NOT NULL,
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE app_settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,              -- JSON-encoded
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE activity_logs (
    id          INTEGER PRIMARY KEY,
    timestamp   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    level       TEXT NOT NULL DEFAULT 'info' CHECK (level IN ('debug','info','warning','error')),
    category    TEXT NOT NULL,              -- e.g. system, settings, database, agent
    action      TEXT NOT NULL,
    detail      TEXT                        -- JSON-encoded, optional
);
CREATE INDEX idx_activity_logs_timestamp ON activity_logs(timestamp DESC);
CREATE INDEX idx_activity_logs_category  ON activity_logs(category);

CREATE TABLE conversations (
    id          INTEGER PRIMARY KEY,
    title       TEXT NOT NULL DEFAULT 'New conversation',
    model       TEXT,
    summary     TEXT,
    archived    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_conversations_updated ON conversations(updated_at DESC);

CREATE TABLE messages (
    id               INTEGER PRIMARY KEY,
    conversation_id  INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             TEXT NOT NULL CHECK (role IN ('system','user','assistant','tool')),
    content          TEXT NOT NULL,
    model            TEXT,
    metadata         TEXT,                  -- JSON: attachments, token counts, sources
    created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_messages_conversation ON messages(conversation_id, created_at);

CREATE TABLE memories (
    id             INTEGER PRIMARY KEY,
    category       TEXT NOT NULL CHECK (category IN ('personal','conversational','knowledge')),
    content        TEXT NOT NULL,
    source         TEXT NOT NULL,           -- e.g. user, conversation:12, document:4
    confidence     REAL NOT NULL DEFAULT 1.0 CHECK (confidence BETWEEN 0 AND 1),
    -- 'unconfirmed' memories are never treated as confirmed facts.
    status         TEXT NOT NULL DEFAULT 'unconfirmed'
                   CHECK (status IN ('confirmed','unconfirmed','outdated')),
    supersedes_id  INTEGER REFERENCES memories(id) ON DELETE SET NULL,
    is_sensitive   INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_memories_category ON memories(category, status);

CREATE TABLE knowledge_documents (
    id           INTEGER PRIMARY KEY,
    title        TEXT NOT NULL,
    file_path    TEXT NOT NULL,             -- inside the managed documents directory
    mime_type    TEXT,
    sha256       TEXT NOT NULL,             -- duplicate detection
    size_bytes   INTEGER NOT NULL,
    category     TEXT,
    summary      TEXT,
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending','indexing','indexed','failed')),
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE UNIQUE INDEX idx_documents_sha256 ON knowledge_documents(sha256);

CREATE TABLE document_chunks (
    id           INTEGER PRIMARY KEY,
    document_id  INTEGER NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
    chunk_index  INTEGER NOT NULL,
    content      TEXT NOT NULL,
    page         INTEGER,
    token_count  INTEGER,
    UNIQUE (document_id, chunk_index)
);

CREATE TABLE embeddings (
    id           INTEGER PRIMARY KEY,
    owner_type   TEXT NOT NULL CHECK (owner_type IN ('memory','chunk','message')),
    owner_id     INTEGER NOT NULL,
    model        TEXT NOT NULL,
    dimensions   INTEGER NOT NULL,
    vector       BLOB NOT NULL,             -- little-endian float32 array
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (owner_type, owner_id, model)
);

CREATE TABLE projects (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    description  TEXT,
    status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','completed','archived')),
    root_path    TEXT,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE tasks (
    id             INTEGER PRIMARY KEY,
    title          TEXT NOT NULL,
    notes          TEXT,
    status         TEXT NOT NULL DEFAULT 'todo' CHECK (status IN ('todo','in_progress','done','cancelled')),
    priority       TEXT NOT NULL DEFAULT 'none' CHECK (priority IN ('none','low','medium','high')),
    due_at         TEXT,
    recurrence     TEXT,                    -- RFC 5545 RRULE
    project_id     INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    completed_at   TEXT,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_tasks_status_due ON tasks(status, due_at);

CREATE TABLE reminders (
    id           INTEGER PRIMARY KEY,
    title        TEXT NOT NULL,
    remind_at    TEXT NOT NULL,
    recurrence   TEXT,
    task_id      INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
    delivered    INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_reminders_due ON reminders(delivered, remind_at);

CREATE TABLE agent_executions (
    id            INTEGER PRIMARY KEY,
    instruction   TEXT NOT NULL,
    plan          TEXT,                     -- JSON
    status        TEXT NOT NULL DEFAULT 'planned'
                  CHECK (status IN ('planned','awaiting_approval','running','succeeded','failed','cancelled')),
    result        TEXT,                     -- JSON: completed and failed steps
    started_at    TEXT,
    finished_at   TEXT,
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_agent_executions_created ON agent_executions(created_at DESC);

CREATE TABLE approval_requests (
    id             INTEGER PRIMARY KEY,
    execution_id   INTEGER REFERENCES agent_executions(id) ON DELETE CASCADE,
    action         TEXT NOT NULL,
    risk_level     TEXT NOT NULL CHECK (risk_level IN ('routine','sensitive','dangerous')),
    detail         TEXT,                    -- JSON
    status         TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','denied','expired')),
    decided_at     TEXT,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_approval_requests_status ON approval_requests(status);
