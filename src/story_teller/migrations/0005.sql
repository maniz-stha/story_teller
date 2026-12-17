CREATE TABLE IF NOT EXISTS split_exports (
    id INTEGER PRIMARY KEY,
    revision_id TEXT NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
    cuts_json TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','complete','failed')),
    error TEXT
);
