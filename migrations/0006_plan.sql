-- One plan, one row. Every change writes a new revision and keeps the full
-- state after it, so any earlier plan can be restored.
CREATE TABLE IF NOT EXISTS plan_state (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    revision    INTEGER NOT NULL,
    state       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plan_change (
    revision    INTEGER PRIMARY KEY,
    at          TEXT NOT NULL,
    role        TEXT NOT NULL,
    op          TEXT NOT NULL,
    kind        TEXT NOT NULL,
    note        TEXT NOT NULL,
    moves       TEXT NOT NULL,
    state       TEXT NOT NULL,
    request_id  TEXT UNIQUE,
    undone_by   INTEGER
);

CREATE TABLE IF NOT EXISTS access_key (
    role        TEXT PRIMARY KEY,
    key         TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL
);
