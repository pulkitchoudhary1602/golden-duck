-- Deliveries faced + bowled per player. The matcher uses these counts to break ties
-- between players who share a name (e.g. a surname). Precomputed here so the
-- production database does not need the 295k-row deliveries table.
CREATE TABLE IF NOT EXISTS player_activity (
    player_id   TEXT PRIMARY KEY,
    deliveries  INTEGER NOT NULL
);

-- Refresh from deliveries when they are loaded (local machine). On a database without
-- deliveries (production) this does nothing, so re-running this file never wipes
-- imported counts. export_reference_data.ps1 runs it before every export.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM deliveries) THEN
        DELETE FROM player_activity;
        INSERT INTO player_activity (player_id, deliveries)
        SELECT pid, COUNT(*) FROM (
            SELECT batter_id AS pid FROM deliveries
            UNION ALL SELECT bowler_id FROM deliveries
        ) x
        GROUP BY pid;
    END IF;
END $$;
