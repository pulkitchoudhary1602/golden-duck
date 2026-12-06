-- 1. matches.stage: Cricsheet's info.event.stage ("Final", "Qualifier 1",
--    "Eliminator", ...); NULL for league matches. Filled by scripts/load_matches.py
--    (re-run it to backfill: it updates stage on matches already loaded).
--    Q4 (ipl-final-pom) reads it. Production gets it with the reference data.
-- 2. match_misses.mode: 'daily' or 'practice', like submissions and attempts.
-- Re-runnable.

ALTER TABLE matches ADD COLUMN IF NOT EXISTS stage TEXT;

ALTER TABLE match_misses ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'daily';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'match_misses_mode_check') THEN
        ALTER TABLE match_misses ADD CONSTRAINT match_misses_mode_check
            CHECK (mode IN ('daily', 'practice'));
    END IF;
END $$;
