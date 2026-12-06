-- Points are final at submit (answer tiers, 017), so the end-of-day finalize step
-- and its storage go: submissions.final_points and scored_days.
-- Re-runnable. 013 (earlier in the order) creates both again on a re-run; this file
-- then drops them again, so the end state is always the same.
--
-- Before dropping, keep the score each old row ended with: a row the old rarity
-- scoring finalized has final_points <> points (points was provisional). Rows from
-- answer tiers have final_points = points, and unfinalized rows have NULL.

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = 'public' AND table_name = 'submissions'
                 AND column_name = 'final_points') THEN
        UPDATE public.submissions SET points = final_points
        WHERE final_points IS NOT NULL AND final_points <> points;
        ALTER TABLE public.submissions DROP COLUMN final_points;
    END IF;
END $$;

DROP TABLE IF EXISTS public.scored_days;
