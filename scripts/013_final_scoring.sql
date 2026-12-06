-- Superseded: 021_drop_final_scoring.sql drops both again (points are final at submit).
-- End-of-day rescoring.
-- submissions.points stays the provisional score shown at submit time (never overwritten);
-- final_points is filled in once the day is finalized (NULL until then).
ALTER TABLE submissions ADD COLUMN IF NOT EXISTS final_points INTEGER;

-- One row per finalized day. /result shows final points only for days listed here.
CREATE TABLE IF NOT EXISTS scored_days (
    play_date    DATE PRIMARY KEY,
    finalized_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    players      INTEGER NOT NULL,
    submissions  INTEGER NOT NULL
);
-- The rescoring query uses the existing idx_submissions_day (play_date, question_id).
