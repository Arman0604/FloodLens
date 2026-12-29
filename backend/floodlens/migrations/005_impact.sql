CREATE TABLE road_measurements (
    id TEXT PRIMARY KEY,
    scene_id TEXT NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    digest TEXT NOT NULL
);
CREATE TABLE impact_applications (
    scenario_id TEXT PRIMARY KEY REFERENCES scenarios(id),
    measurement_id TEXT NOT NULL REFERENCES road_measurements(id),
    preview_digest TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TRIGGER immutable_impact BEFORE UPDATE ON impact_applications
BEGIN
    SELECT RAISE(ABORT, 'Impact decisions are immutable');
END;
