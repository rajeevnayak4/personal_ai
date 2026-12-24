-- 0004_knowledge: document library (Knowledge Base) and generated documents.

ALTER TABLE knowledge_documents ADD COLUMN original_name TEXT;
ALTER TABLE knowledge_documents ADD COLUMN file_type TEXT;            -- pdf, docx, xlsx, csv, text, markdown, code
ALTER TABLE knowledge_documents ADD COLUMN page_count INTEGER;
ALTER TABLE knowledge_documents ADD COLUMN char_count INTEGER;
ALTER TABLE knowledge_documents ADD COLUMN chunk_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE knowledge_documents ADD COLUMN error TEXT;                -- why indexing failed
ALTER TABLE knowledge_documents ADD COLUMN category_source TEXT;      -- 'auto' or 'user'
ALTER TABLE knowledge_documents ADD COLUMN fingerprint TEXT;          -- MinHash signature (JSON) for near-duplicates
ALTER TABLE knowledge_documents ADD COLUMN near_duplicate_of INTEGER REFERENCES knowledge_documents(id) ON DELETE SET NULL;
ALTER TABLE knowledge_documents ADD COLUMN near_duplicate_score REAL;

CREATE UNIQUE INDEX idx_knowledge_documents_sha ON knowledge_documents(sha256);
CREATE INDEX idx_knowledge_documents_created ON knowledge_documents(created_at DESC);

-- Where a passage came from: "page 3", "Sheet1, rows 2–41", "Experience".
ALTER TABLE document_chunks ADD COLUMN location TEXT;

CREATE VIRTUAL TABLE chunks_fts USING fts5(
    content, content='document_chunks', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER chunks_fts_insert AFTER INSERT ON document_chunks BEGIN
    INSERT INTO chunks_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER chunks_fts_delete AFTER DELETE ON document_chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, content) VALUES ('delete', old.id, old.content);
    DELETE FROM embeddings WHERE owner_type = 'chunk' AND owner_id = old.id;
END;

-- Conversations focused on particular documents ("Ask about this document").
CREATE TABLE conversation_documents (
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    document_id     INTEGER NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
    PRIMARY KEY (conversation_id, document_id)
);

-- Resumes, letters, reports and emails written from the user's own information.
CREATE TABLE generated_documents (
    id           INTEGER PRIMARY KEY,
    kind         TEXT NOT NULL CHECK (kind IN ('resume','cover_letter','report','email','other')),
    title        TEXT NOT NULL,
    instructions TEXT NOT NULL DEFAULT '',
    content      TEXT NOT NULL DEFAULT '',  -- Markdown
    sources      TEXT,                      -- JSON: memories and passages it was written from
    model        TEXT,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_generated_documents_updated ON generated_documents(updated_at DESC);
