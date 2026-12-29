CREATE TABLE experiment_inputs (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    scenes TEXT NOT NULL,
    seed INTEGER NOT NULL,
    previous TEXT
);
CREATE TRIGGER immutable_experiment_input BEFORE UPDATE ON experiment_inputs
BEGIN
    SELECT RAISE(ABORT, 'Experiment inputs are immutable');
END;
