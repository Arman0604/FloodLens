CREATE TABLE disruption_batches (
    id TEXT PRIMARY KEY,
    scene_id TEXT NOT NULL REFERENCES scenes(id),
    parent_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX disruption_history ON disruption_batches(scene_id, parent_id);
CREATE TRIGGER immutable_batch BEFORE UPDATE ON disruption_batches
BEGIN
    SELECT RAISE(ABORT, 'Disruption simulations are immutable');
END;
CREATE TRIGGER keep_batch BEFORE DELETE ON disruption_batches
BEGIN
    SELECT RAISE(ABORT, 'Disruption simulations are immutable');
END;
