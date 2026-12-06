-- Split player_activity into balls batted and balls bowled, for the answer-tier axes
-- (batting, bowling, overall). deliveries (from 015) stays = batting + bowling, which
-- is what the matcher uses for tie-breaking, so matching is unchanged.
-- "Balls" counts every delivery row, as 015 does (wides and no-balls included).
ALTER TABLE player_activity ADD COLUMN IF NOT EXISTS batting INTEGER NOT NULL DEFAULT 0;
ALTER TABLE player_activity ADD COLUMN IF NOT EXISTS bowling INTEGER NOT NULL DEFAULT 0;

-- Refresh from deliveries when they are loaded (local machine). Does nothing on a
-- database without deliveries (production), so re-running never wipes imported data.
-- This supersedes 015's refresh: export_reference_data.ps1 runs this file. If you
-- re-run 015 on its own, re-run this one after it.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM deliveries) THEN
        DELETE FROM player_activity;
        INSERT INTO player_activity (player_id, deliveries, batting, bowling)
        SELECT pid, SUM(bat) + SUM(bowl), SUM(bat), SUM(bowl) FROM (
            SELECT batter_id AS pid, 1 AS bat, 0 AS bowl FROM deliveries
            UNION ALL SELECT bowler_id, 0, 1 FROM deliveries
        ) x
        GROUP BY pid;
    END IF;
END $$;
