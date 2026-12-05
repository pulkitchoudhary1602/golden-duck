INSERT INTO questions (slug, prompt, answer_type, sql_query) VALUES
('ipl-5000-runs',
 'Name a batter who has scored 5,000 or more IPL runs.',
 'player',
 $q$
 SELECT d.batter_id AS answer_key, p.name AS display_name
 FROM deliveries d JOIN players p ON p.player_id = d.batter_id
 WHERE NOT d.is_super_over
 GROUP BY d.batter_id, p.name
 HAVING SUM(d.runs_batter) >= 5000
 $q$),

('ipl-150-wickets',
 'Name a bowler who has taken 150 or more IPL wickets.',
 'player',
 $q$
 SELECT d.bowler_id AS answer_key, p.name AS display_name
 FROM deliveries d JOIN players p ON p.player_id = d.bowler_id
 WHERE d.is_wicket AND NOT d.is_super_over
   AND d.wicket_kind NOT IN ('run out', 'retired hurt', 'retired out', 'obstructing the field')
 GROUP BY d.bowler_id, p.name
 HAVING COUNT(*) >= 150
 $q$),

('ipl-final-pom',
 'Name a player who has won Player of the Match in an IPL final.',
 'player',
 $q$
 SELECT DISTINCT p.player_id AS answer_key, p.name AS display_name
 FROM (
     SELECT DISTINCT ON (season) player_of_match_id
     FROM matches
     WHERE season <> '2026'
     ORDER BY season, match_date DESC, match_id DESC
 ) f
 JOIN players p ON p.player_id = f.player_of_match_id
 $q$),

('ipl-8-sixes-innings',
 'Name a batter who has hit 8 or more sixes in a single IPL innings.',
 'player',
 $q$
 SELECT c.batter_id AS answer_key, p.name AS display_name
 FROM (
     SELECT batter_id
     FROM deliveries
     WHERE runs_batter = 6 AND NOT is_super_over
     GROUP BY match_id, innings_no, batter_id
     HAVING COUNT(*) >= 8
 ) c
 JOIN players p ON p.player_id = c.batter_id
 GROUP BY c.batter_id, p.name
 $q$),

('ipl-5-wicket-haul',
 'Name a bowler who has taken 5 wickets in a single IPL innings.',
 'player',
 $q$
 SELECT c.bowler_id AS answer_key, p.name AS display_name
 FROM (
     SELECT bowler_id
     FROM deliveries
     WHERE is_wicket AND NOT is_super_over
       AND wicket_kind NOT IN ('run out', 'retired hurt', 'retired out', 'obstructing the field')
     GROUP BY match_id, innings_no, bowler_id
     HAVING COUNT(*) >= 5
 ) c
 JOIN players p ON p.player_id = c.bowler_id
 GROUP BY c.bowler_id, p.name
 $q$),

('ipl-golden-ducks',
 'Name a batter who has been out for a golden duck (first ball faced) in the IPL at least 3 times.',
 'player',
 $q$
 SELECT g.batter_id AS answer_key, p.name AS display_name
 FROM (
     SELECT batter_id, match_id, innings_no,
            ROW_NUMBER() OVER (PARTITION BY match_id, innings_no, batter_id ORDER BY seq) AS rn,
            is_wicket, player_out_id
     FROM deliveries
     WHERE NOT is_super_over
       AND (extras_type IS NULL OR extras_type NOT LIKE '%wides%')
 ) g
 JOIN players p ON p.player_id = g.batter_id
 WHERE g.rn = 1 AND g.is_wicket AND g.player_out_id = g.batter_id
 GROUP BY g.batter_id, p.name
 HAVING COUNT(*) >= 3
 $q$)
ON CONFLICT (slug) DO NOTHING;