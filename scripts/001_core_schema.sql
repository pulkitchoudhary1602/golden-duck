CREATE TABLE IF NOT EXISTS players (
    player_id  TEXT PRIMARY KEY,      -- Cricsheet registry id
    name       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS matches (
    match_id            INTEGER PRIMARY KEY,   -- the json file name
    season              TEXT,                  -- can be '2007/08'
    match_date          DATE,
    city                TEXT,
    venue               TEXT,
    team1               TEXT,
    team2               TEXT,
    toss_winner         TEXT,
    toss_decision       TEXT,
    winner              TEXT,                  -- NULL for ties and no results
    win_by_runs         INTEGER,
    win_by_wickets      INTEGER,
    player_of_match_id  TEXT REFERENCES players(player_id)
);

CREATE INDEX IF NOT EXISTS idx_matches_season ON matches(season);