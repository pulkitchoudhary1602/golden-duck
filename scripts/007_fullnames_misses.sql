ALTER TABLE players ADD COLUMN IF NOT EXISTS full_name TEXT;

-- Answers that were not recognized. This is your alias to-do list.
CREATE TABLE IF NOT EXISTS match_misses (
    id           BIGSERIAL PRIMARY KEY,
    play_date    DATE NOT NULL,
    question_id  INTEGER NOT NULL,
    raw_answer   TEXT NOT NULL,
    status       TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);