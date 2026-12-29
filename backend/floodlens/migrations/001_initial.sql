CREATE TABLE studies (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    digest TEXT NOT NULL UNIQUE,
    seeded_demo INTEGER NOT NULL DEFAULT 0 CHECK (seeded_demo IN (0,1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    study_id TEXT NOT NULL REFERENCES studies(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    input_digest TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','succeeded','failed')),
    attempt INTEGER NOT NULL DEFAULT 0,
    heartbeat REAL,
    progress INTEGER NOT NULL DEFAULT 0 CHECK(progress BETWEEN 0 AND 100),
    output_id TEXT REFERENCES outputs(id),
    error_code TEXT,
    message TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX job_queue ON jobs(state, created_at);
CREATE TABLE outputs (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id) ON DELETE CASCADE,
    result TEXT NOT NULL
);
CREATE TRIGGER immutable_output BEFORE UPDATE ON outputs
BEGIN
    SELECT RAISE(ABORT, 'Published output is immutable');
END;
CREATE TRIGGER immutable_study BEFORE UPDATE ON studies
BEGIN
    SELECT RAISE(ABORT, 'Published study is immutable');
END;
