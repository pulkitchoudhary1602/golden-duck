-- Practice mode: question categories, stored practice sets, and practice answers.
-- Re-runnable.
--
-- Practice answers live in submissions / attempts with mode = 'practice', their
-- practice_set_id, and play_date NULL. Every daily query filters on play_date, so a
-- practice row can never count towards a day's percentile, histogram, banner or
-- /status even without a mode filter. The existing UNIQUE (user_id, play_date,
-- question_id) ignores rows with NULL play_date; practice answers are unique per
-- (user_id, practice_set_id, question_id) instead.

-- 1. Categories. Every existing question is IPL (the column default backfills them).
ALTER TABLE questions ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT 'ipl';
UPDATE questions SET category = 'ipl' WHERE category IS NULL;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'questions_category_check') THEN
        ALTER TABLE questions ADD CONSTRAINT questions_category_check
            CHECK (category IN ('ipl', 't20i', 'odi', 'test', 'cross'));
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS idx_questions_category ON questions (category)
    WHERE status = 'approved';

-- 2. Practice sets: 7 (or fewer) questions drawn for one player, kept so a refresh
-- returns the same set.
CREATE TABLE IF NOT EXISTS practice_sets (
    practice_set_id BIGSERIAL PRIMARY KEY,
    user_id         UUID NOT NULL REFERENCES users (user_id),
    category        TEXT NOT NULL
        CHECK (category IN ('ipl', 't20i', 'odi', 'test', 'cross', 'all')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_practice_sets_user ON practice_sets (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS practice_set_questions (
    practice_set_id BIGINT NOT NULL REFERENCES practice_sets (practice_set_id) ON DELETE CASCADE,
    position        SMALLINT NOT NULL CHECK (position BETWEEN 1 AND 7),
    question_id     INTEGER NOT NULL REFERENCES questions (question_id),
    PRIMARY KEY (practice_set_id, position),
    UNIQUE (practice_set_id, question_id)
);

-- 3. mode on submissions and attempts; practice rows carry their set, not a day.
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['submissions', 'attempts'] LOOP
        EXECUTE format('ALTER TABLE %I ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT ''daily''', t);
        EXECUTE format('ALTER TABLE %I ADD COLUMN IF NOT EXISTS practice_set_id BIGINT '
                       'REFERENCES practice_sets (practice_set_id)', t);
        EXECUTE format('ALTER TABLE %I ALTER COLUMN play_date DROP NOT NULL', t);
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = t || '_mode_check') THEN
            EXECUTE format(
                'ALTER TABLE %I ADD CONSTRAINT %I CHECK ('
                ' (mode = ''daily'' AND play_date IS NOT NULL AND practice_set_id IS NULL) OR'
                ' (mode = ''practice'' AND play_date IS NULL AND practice_set_id IS NOT NULL))',
                t, t || '_mode_check');
        END IF;
    END LOOP;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS submissions_practice_unique
    ON submissions (user_id, practice_set_id, question_id) WHERE mode = 'practice';
CREATE INDEX IF NOT EXISTS idx_attempts_practice
    ON attempts (user_id, practice_set_id, question_id) WHERE mode = 'practice';
