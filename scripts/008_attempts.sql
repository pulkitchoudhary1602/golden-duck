CREATE TABLE IF NOT EXISTS attempts (
    attempt_id   BIGSERIAL PRIMARY KEY,
    user_id      UUID NOT NULL REFERENCES users(user_id),
    play_date    DATE NOT NULL,
    question_id  INTEGER NOT NULL REFERENCES questions(question_id),
    raw_answer   TEXT NOT NULL,
    matched_key  TEXT,
    status       TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_attempts_lookup ON attempts(user_id, play_date, question_id);