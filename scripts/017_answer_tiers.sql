-- Rule-based answer tiers (backend/app/tiers.py). Schema only; safe to re-run.
-- Tier keys: common, uncommon, rare, legendary. Axes: batting, bowling, overall.

-- Each player's tier on each axis, per tier_version (filled by assign_tiers.py).
CREATE TABLE IF NOT EXISTS player_tiers (
    player_id     TEXT NOT NULL,
    axis          TEXT NOT NULL CHECK (axis IN ('batting', 'bowling', 'overall')),
    tier          TEXT NOT NULL CHECK (tier IN ('common', 'uncommon', 'rare', 'legendary')),
    activity      INTEGER NOT NULL,
    rank          INTEGER,               -- NULL: no activity on this axis
    tier_version  TEXT NOT NULL,
    PRIMARY KEY (player_id, axis, tier_version)
);

-- Which axis a question's answers are ranked on (NULL until decided).
ALTER TABLE questions ADD COLUMN IF NOT EXISTS axis TEXT;
ALTER TABLE questions DROP CONSTRAINT IF EXISTS questions_axis_check;
ALTER TABLE questions ADD CONSTRAINT questions_axis_check
    CHECK (axis IS NULL OR axis IN ('batting', 'bowling', 'overall'));

-- A hand-set tier for one answer of one question (never global). Wins over the rules.
ALTER TABLE question_answers ADD COLUMN IF NOT EXISTS tier_override TEXT;
ALTER TABLE question_answers DROP CONSTRAINT IF EXISTS question_answers_tier_override_check;
ALTER TABLE question_answers ADD CONSTRAINT question_answers_tier_override_check
    CHECK (tier_override IS NULL OR tier_override IN ('common', 'uncommon', 'rare', 'legendary'));

-- Inputs for training a model later: one row per answer per tier_version.
CREATE TABLE IF NOT EXISTS answer_features (
    question_id   INTEGER NOT NULL REFERENCES questions(question_id) ON DELETE CASCADE,
    answer_key    TEXT NOT NULL,
    axis          TEXT NOT NULL,
    activity      INTEGER NOT NULL,
    rank_in_axis  INTEGER,               -- NULL: no activity on this axis
    tier          TEXT NOT NULL,         -- effective tier (override applied)
    is_override   BOOLEAN NOT NULL DEFAULT FALSE,
    tier_version  TEXT NOT NULL,
    computed_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (question_id, answer_key, tier_version)
);

-- The tier an answer was scored with (filled from stage 2 on; older rows stay NULL).
ALTER TABLE submissions ADD COLUMN IF NOT EXISTS tier TEXT;
ALTER TABLE submissions ADD COLUMN IF NOT EXISTS tier_version TEXT;
