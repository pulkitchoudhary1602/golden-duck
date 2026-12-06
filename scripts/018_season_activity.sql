-- Balls batted and bowled per player per season, for the recency-weighted activity
-- experiment (backend/app/tiers.py: RECENT_BONUS, RECENT_SEASONS). Lifetime activity
-- in player_activity is unchanged; both are kept.
CREATE TABLE IF NOT EXISTS player_season_activity (
    player_id  TEXT NOT NULL,
    season     TEXT NOT NULL,              -- matches.season, e.g. '2025' or '2007/08'
    batting    INTEGER NOT NULL DEFAULT 0,
    bowling    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (player_id, season)
);

-- Recency-weighted activity next to the lifetime activity (filled by assign_tiers.py).
ALTER TABLE player_tiers ADD COLUMN IF NOT EXISTS activity_recent INTEGER;
ALTER TABLE answer_features ADD COLUMN IF NOT EXISTS activity_recent INTEGER;

-- Refresh from deliveries when they are loaded (local machine). Does nothing on a
-- database without deliveries (production), so re-running never wipes imported data.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM deliveries) THEN
        DELETE FROM player_season_activity;
        INSERT INTO player_season_activity (player_id, season, batting, bowling)
        SELECT x.pid, m.season, SUM(x.bat), SUM(x.bowl) FROM (
            SELECT match_id, batter_id AS pid, 1 AS bat, 0 AS bowl FROM deliveries
            UNION ALL SELECT match_id, bowler_id, 0, 1 FROM deliveries
        ) x
        JOIN matches m USING (match_id)
        GROUP BY x.pid, m.season;
    END IF;
END $$;
