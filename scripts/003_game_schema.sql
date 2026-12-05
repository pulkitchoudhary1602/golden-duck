-- A question you write by hand. sql_query is the SQL that computes its valid answers.
CREATE TABLE IF NOT EXISTS questions (
    question_id  SERIAL PRIMARY KEY,
    slug         TEXT UNIQUE NOT NULL,          -- e.g. 'ipl-orange-cap-winners'
    prompt       TEXT NOT NULL,
    answer_type  TEXT NOT NULL CHECK (answer_type IN ('player', 'team')),
    sql_query    TEXT,
    is_active    BOOLEAN NOT NULL DEFAULT TRUE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The valid answers for each question (computed from Cricsheet by sql_query).
-- answer_key is a player_id for player questions, or the team name for team questions.
CREATE TABLE IF NOT EXISTS question_answers (
    question_id   INTEGER NOT NULL REFERENCES questions(question_id) ON DELETE CASCADE,
    answer_key    TEXT NOT NULL,
    display_name  TEXT NOT NULL,
    PRIMARY KEY (question_id, answer_key)
);

-- Spellings that map to a canonical entity ("virat", "king kohli" -> Kohli's player_id).
-- Aliases belong to the entity, not to a question, so they are reused everywhere.
CREATE TABLE IF NOT EXISTS aliases (
    alias_id     SERIAL PRIMARY KEY,
    alias_norm   TEXT NOT NULL,                 -- lowercase, no punctuation or extra spaces
    answer_type  TEXT NOT NULL CHECK (answer_type IN ('player', 'team')),
    answer_key   TEXT NOT NULL,
    UNIQUE (alias_norm, answer_type, answer_key)
);
CREATE INDEX IF NOT EXISTS idx_aliases_lookup ON aliases(answer_type, alias_norm);

-- Which 7 questions run on which day.
CREATE TABLE IF NOT EXISTS daily_sets (
    play_date    DATE NOT NULL,
    position     SMALLINT NOT NULL CHECK (position BETWEEN 1 AND 7),
    question_id  INTEGER NOT NULL REFERENCES questions(question_id),
    PRIMARY KEY (play_date, position),
    UNIQUE (play_date, question_id)
);

CREATE TABLE IF NOT EXISTS users (
    user_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username    TEXT UNIQUE NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per user per question per day.
CREATE TABLE IF NOT EXISTS submissions (
    submission_id  BIGSERIAL PRIMARY KEY,
    user_id        UUID NOT NULL REFERENCES users(user_id),
    play_date      DATE NOT NULL,
    question_id    INTEGER NOT NULL REFERENCES questions(question_id),
    raw_answer     TEXT NOT NULL,
    matched_key    TEXT,                        -- NULL if nothing matched
    match_method   TEXT NOT NULL,               -- 'exact', 'alias', 'fuzzy', 'embedding', 'unmatched'
    match_score    REAL,
    is_valid       BOOLEAN NOT NULL DEFAULT FALSE,
    points         INTEGER NOT NULL DEFAULT 0,
    elapsed_ms     INTEGER,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, play_date, question_id)
);
CREATE INDEX IF NOT EXISTS idx_submissions_day ON submissions(play_date, question_id);

-- How many players gave each valid answer. This drives the rarity score.
-- (Per play_date so each day's rarity is separate.)
CREATE TABLE IF NOT EXISTS answer_stats (
    play_date    DATE NOT NULL,
    question_id  INTEGER NOT NULL REFERENCES questions(question_id),
    answer_key   TEXT NOT NULL,
    count        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (play_date, question_id, answer_key)
);