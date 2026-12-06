-- Player-level tier overrides, flat-question control and the source of each tier.
-- Schema only; safe to re-run.

-- One player's tier on one axis, for every question on that axis. Applied after a
-- question's own override (question_answers.tier_override) and before the ranking.
CREATE TABLE IF NOT EXISTS player_tier_override (
    player_id   TEXT NOT NULL,
    axis        TEXT NOT NULL CHECK (axis IN ('batting', 'bowling', 'overall')),
    tier        TEXT NOT NULL CHECK (tier IN ('common', 'uncommon', 'rare', 'legendary')),
    note        TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (player_id, axis)
);

-- Expected share of Single answers if players answered in proportion to activity
-- (recomputed by assign_tiers.py). The rollout limits very flat questions per day.
ALTER TABLE questions ADD COLUMN IF NOT EXISTS expected_single_share REAL;

-- Where an answer's tier came from: rank, player_override or question_override.
ALTER TABLE answer_features ADD COLUMN IF NOT EXISTS tier_source TEXT;
