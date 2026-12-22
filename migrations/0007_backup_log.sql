CREATE TABLE IF NOT EXISTS backup_log (
    at        TEXT NOT NULL,
    file      TEXT PRIMARY KEY,
    revision  INTEGER NOT NULL,
    bytes     INTEGER NOT NULL
);
