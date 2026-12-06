ALTER TABLE questions
    ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'approved'
        CHECK (status IN ('draft', 'approved', 'rejected')),
    ADD COLUMN IF NOT EXISTS template TEXT,
    ADD COLUMN IF NOT EXISTS params JSONB,
    ADD COLUMN IF NOT EXISTS answer_count INTEGER,
    ADD COLUMN IF NOT EXISTS difficulty TEXT;

CREATE INDEX IF NOT EXISTS idx_questions_status ON questions(status);
