-- Keep prior studies and their job history intact but outside the Indian workspace.
CREATE VIEW india_studies AS
SELECT * FROM studies
WHERE seeded_demo = 0
  AND json_extract(payload, '$.synthetic') = 0
  AND json_extract(payload, '$.geography.country') = 'India';

CREATE VIEW india_jobs AS
SELECT jobs.rowid AS sequence, jobs.* FROM jobs
WHERE study_id IN (SELECT id FROM india_studies);
