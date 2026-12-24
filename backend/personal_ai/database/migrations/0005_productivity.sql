-- 0005_productivity: tasks with dates and recurrence, reminders that fire, projects, goals, plans.

CREATE TABLE goals (
    id            INTEGER PRIMARY KEY,
    title         TEXT NOT NULL,
    notes         TEXT,
    kind          TEXT NOT NULL DEFAULT 'tasks' CHECK (kind IN ('tasks','numeric')),
    target_value  REAL,
    current_value REAL NOT NULL DEFAULT 0,
    unit          TEXT,
    target_date   TEXT,
    status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','achieved','abandoned')),
    project_id    INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- A task's due date is a local calendar date (YYYY-MM-DD); due_at is set too when it has a time (UTC).
ALTER TABLE tasks ADD COLUMN due_date TEXT;
ALTER TABLE tasks ADD COLUMN goal_id INTEGER REFERENCES goals(id) ON DELETE SET NULL;
ALTER TABLE tasks ADD COLUMN estimate_minutes INTEGER;
ALTER TABLE tasks ADD COLUMN source TEXT NOT NULL DEFAULT 'manual';   -- manual, typed (natural language), chat
ALTER TABLE tasks ADD COLUMN previous_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL;  -- earlier occurrence
CREATE INDEX idx_tasks_due_date ON tasks(status, due_date);
CREATE INDEX idx_tasks_project ON tasks(project_id, status);

ALTER TABLE reminders ADD COLUMN fired_at TEXT;
ALTER TABLE reminders ADD COLUMN dismissed INTEGER NOT NULL DEFAULT 0;

ALTER TABLE projects ADD COLUMN priority TEXT NOT NULL DEFAULT 'none'
    CHECK (priority IN ('none','low','medium','high'));
ALTER TABLE projects ADD COLUMN target_date TEXT;

-- Every recorded step towards a numeric goal (its history).
CREATE TABLE goal_progress (
    id          INTEGER PRIMARY KEY,
    goal_id     INTEGER NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    value       REAL NOT NULL,
    note        TEXT,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_goal_progress_goal ON goal_progress(goal_id, created_at);

-- Desktop notifications waiting to be shown (reminders that fired).
CREATE TABLE notifications (
    id           INTEGER PRIMARY KEY,
    kind         TEXT NOT NULL,
    title        TEXT NOT NULL,
    body         TEXT,
    reminder_id  INTEGER REFERENCES reminders(id) ON DELETE SET NULL,
    task_id      INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
    shown_at     TEXT,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_notifications_pending ON notifications(shown_at, id);

-- Daily, weekly and monthly plans (the user's focus plus an optional written plan).
CREATE TABLE plans (
    id          INTEGER PRIMARY KEY,
    period      TEXT NOT NULL CHECK (period IN ('day','week','month')),
    start_date  TEXT NOT NULL,
    focus       TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL DEFAULT '',
    model       TEXT,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (period, start_date)
);
