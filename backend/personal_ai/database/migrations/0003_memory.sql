-- 0003_memory: metadata, links and search for the long-term memory system.

ALTER TABLE memories ADD COLUMN topic TEXT;
ALTER TABLE memories ADD COLUMN source_conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL;
ALTER TABLE memories ADD COLUMN source_message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL;
ALTER TABLE memories ADD COLUMN event_date TEXT;          -- YYYY-MM-DD for dated facts
ALTER TABLE memories ADD COLUMN last_used_at TEXT;        -- last time it was used in an answer
ALTER TABLE memories ADD COLUMN use_count INTEGER NOT NULL DEFAULT 0;

CREATE INDEX idx_memories_status ON memories(status, updated_at DESC);
CREATE INDEX idx_memories_supersedes ON memories(supersedes_id);

-- Connections between memories ("related" by meaning, or "supersedes").
CREATE TABLE memory_links (
    memory_id   INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    related_id  INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    relation    TEXT NOT NULL CHECK (relation IN ('related', 'supersedes')),
    score       REAL,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (memory_id, related_id)
);
CREATE INDEX idx_memory_links_related ON memory_links(related_id);

-- Keyword search (used alongside, or instead of, semantic search).
CREATE VIRTUAL TABLE memories_fts USING fts5(
    content, topic, content='memories', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER memories_fts_insert AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content, topic) VALUES (new.id, new.content, new.topic);
END;
CREATE TRIGGER memories_fts_delete AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, topic) VALUES ('delete', old.id, old.content, old.topic);
END;
CREATE TRIGGER memories_fts_update AFTER UPDATE OF content, topic ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, topic) VALUES ('delete', old.id, old.content, old.topic);
    INSERT INTO memories_fts(rowid, content, topic) VALUES (new.id, new.content, new.topic);
END;
INSERT INTO memories_fts(memories_fts) VALUES ('rebuild');

-- Embeddings belong to their owner; remove them together.
CREATE TRIGGER memories_embeddings_delete AFTER DELETE ON memories BEGIN
    DELETE FROM embeddings WHERE owner_type = 'memory' AND owner_id = old.id;
END;
CREATE TRIGGER memories_embeddings_stale AFTER UPDATE OF content ON memories BEGIN
    DELETE FROM embeddings WHERE owner_type = 'memory' AND owner_id = old.id;
END;
