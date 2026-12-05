INSERT INTO questions (slug, prompt, answer_type, sql_query)
VALUES (
    'rcb-century-makers',
    'Name a batter who has scored an IPL century for RCB.',
    'player',
    $q$
    SELECT c.batter_id AS answer_key, p.name AS display_name
    FROM (
        SELECT d.batter_id
        FROM deliveries d
        JOIN team_names t ON t.raw_name = d.batting_team
        WHERE t.franchise = 'Royal Challengers Bengaluru'
          AND NOT d.is_super_over
        GROUP BY d.match_id, d.innings_no, d.batter_id
        HAVING SUM(d.runs_batter) >= 100
    ) c
    JOIN players p ON p.player_id = c.batter_id
    GROUP BY c.batter_id, p.name
    $q$
)
ON CONFLICT (slug) DO NOTHING;