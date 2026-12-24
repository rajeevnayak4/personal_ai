-- Phase 6: autonomous agents, computer automation and approvals.

-- Folders the agent may use. Routine work inside them runs without asking;
-- 'read' folders can be read and searched but not changed.
CREATE TABLE workspace_roots (
    id          INTEGER PRIMARY KEY,
    path        TEXT NOT NULL UNIQUE,
    label       TEXT,
    access      TEXT NOT NULL DEFAULT 'read' CHECK (access IN ('read', 'readwrite')),
    builtin     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- The Phase 1 placeholders were never used; recreate them with the statuses the agent needs.
DROP TABLE approval_requests;
DROP TABLE agent_executions;

CREATE TABLE agent_executions (
    id            INTEGER PRIMARY KEY,
    instruction   TEXT NOT NULL,
    goal          TEXT,
    status        TEXT NOT NULL DEFAULT 'planning' CHECK (status IN
                  ('planning', 'running', 'awaiting_approval', 'succeeded', 'partial', 'failed', 'cancelled')),
    model         TEXT,
    summary       TEXT,
    result        TEXT,                     -- JSON: counts and files touched
    error         TEXT,
    rounds        INTEGER NOT NULL DEFAULT 0,
    memory_id     INTEGER REFERENCES memories(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    started_at    TEXT,
    finished_at   TEXT,
    updated_at    TEXT
);
CREATE INDEX idx_agent_executions_created ON agent_executions(created_at DESC);

-- One row per planned step, in order. Inputs, risk assessment, outcome and verification.
CREATE TABLE agent_steps (
    id            INTEGER PRIMARY KEY,
    execution_id  INTEGER NOT NULL REFERENCES agent_executions(id) ON DELETE CASCADE,
    position      INTEGER NOT NULL,
    round         INTEGER NOT NULL DEFAULT 1,
    tool          TEXT NOT NULL,
    args          TEXT NOT NULL DEFAULT '{}',      -- JSON
    why           TEXT,
    capability    TEXT CHECK (capability IN ('read', 'write', 'execute', 'transmit', 'control', 'none')),
    risk          TEXT CHECK (risk IN ('routine', 'sensitive', 'dangerous', 'blocked')),
    risk_reason   TEXT,
    status        TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
                  ('pending', 'awaiting_approval', 'running', 'done', 'failed', 'skipped', 'denied', 'blocked')),
    output        TEXT,                             -- JSON
    error         TEXT,
    verified      INTEGER,                          -- 1 passed, 0 failed, NULL not checked
    verify_note   TEXT,
    attempts      INTEGER NOT NULL DEFAULT 0,
    started_at    TEXT,
    finished_at   TEXT,
    UNIQUE (execution_id, position)
);
CREATE INDEX idx_agent_steps_execution ON agent_steps(execution_id, position);

-- Every decision the user is asked to make, for agent steps and for direct actions
-- (such as applying a code change in the Developer Centre).
CREATE TABLE approval_requests (
    id             INTEGER PRIMARY KEY,
    execution_id   INTEGER REFERENCES agent_executions(id) ON DELETE CASCADE,
    step_id        INTEGER REFERENCES agent_steps(id) ON DELETE CASCADE,
    action         TEXT NOT NULL,
    risk_level     TEXT NOT NULL CHECK (risk_level IN ('routine', 'sensitive', 'dangerous')),
    reason         TEXT,
    detail         TEXT,                    -- JSON
    status         TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'denied', 'expired')),
    decided_at     TEXT,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_approval_requests_status ON approval_requests(status);
CREATE INDEX idx_approval_requests_execution ON approval_requests(execution_id);

-- Apps the user chose "Always allow" for. Critical actions (send, delete, pay, install…) still ask.
CREATE TABLE app_trust (
    app         TEXT PRIMARY KEY,           -- normalised name
    label       TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
