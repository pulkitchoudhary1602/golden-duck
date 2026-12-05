CREATE TABLE IF NOT EXISTS deliveries (
    match_id       INTEGER NOT NULL REFERENCES matches(match_id),
    innings_no     SMALLINT NOT NULL,       -- 1, 2, (3, 4 for super overs)
    seq            INTEGER NOT NULL,        -- ball order within the innings
    over_no        SMALLINT NOT NULL,       -- 0-based
    batter_id      TEXT NOT NULL,
    bowler_id      TEXT NOT NULL,
    non_striker_id TEXT,
    runs_batter    SMALLINT NOT NULL,
    runs_extras    SMALLINT NOT NULL,
    runs_total     SMALLINT NOT NULL,
    extras_type    TEXT,                    -- e.g. 'wides', 'noballs', 'legbyes'
    is_wicket      BOOLEAN NOT NULL,
    player_out_id  TEXT,
    wicket_kind    TEXT,                    -- 'caught', 'bowled', 'run out', ...
    is_super_over  BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (match_id, innings_no, seq)
);

CREATE INDEX IF NOT EXISTS idx_deliveries_batter ON deliveries(batter_id);
CREATE INDEX IF NOT EXISTS idx_deliveries_bowler ON deliveries(bowler_id);