CREATE TABLE scenarios (
    id TEXT PRIMARY KEY,
    study_id TEXT NOT NULL REFERENCES studies(id),
    saved_parent TEXT REFERENCES scenarios(id),
    snapshot TEXT NOT NULL,
    digest TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX scenario_history ON scenarios(study_id, created_at);
CREATE TRIGGER immutable_scenario BEFORE UPDATE ON scenarios
BEGIN
    SELECT RAISE(ABORT, 'Saved scenarios are immutable');
END;
CREATE TRIGGER keep_scenario BEFORE DELETE ON scenarios
BEGIN
    SELECT RAISE(ABORT, 'Saved scenarios are immutable');
END;
CREATE TABLE ranking_inputs (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    scenario_id TEXT NOT NULL,
    scenario_digest TEXT NOT NULL,
    mode TEXT NOT NULL CHECK(mode IN ('criticality','recovery'))
);
