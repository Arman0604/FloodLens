CREATE TABLE scenes (
  id TEXT PRIMARY KEY REFERENCES jobs(id),
  study_id TEXT NOT NULL REFERENCES studies(id),
  study_digest TEXT NOT NULL,
  header TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX study_scenes ON scenes(study_id,created_at);
CREATE TRIGGER immutable_scene BEFORE UPDATE ON scenes
BEGIN
  SELECT RAISE(ABORT, 'Scene inputs are immutable');
END;
