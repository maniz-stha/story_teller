CREATE TABLE publications (
    revision_id TEXT PRIMARY KEY REFERENCES revisions(id) ON DELETE CASCADE,
    privacy TEXT NOT NULL CHECK (privacy IN ('public', 'unlisted', 'private')),
    session_url TEXT,
    video_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('starting', 'uploading', 'published', 'uncertain')),
    error TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
