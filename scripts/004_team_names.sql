-- Maps every team name that appears in Cricsheet to one current franchise name.
CREATE TABLE IF NOT EXISTS team_names (
    raw_name   TEXT PRIMARY KEY,
    franchise  TEXT NOT NULL
);

INSERT INTO team_names (raw_name, franchise) VALUES
    ('Chennai Super Kings',         'Chennai Super Kings'),
    ('Delhi Daredevils',            'Delhi Capitals'),
    ('Delhi Capitals',              'Delhi Capitals'),
    ('Deccan Chargers',             'Deccan Chargers'),
    ('Gujarat Lions',               'Gujarat Lions'),
    ('Gujarat Titans',              'Gujarat Titans'),
    ('Kings XI Punjab',             'Punjab Kings'),
    ('Punjab Kings',                'Punjab Kings'),
    ('Kochi Tuskers Kerala',        'Kochi Tuskers Kerala'),
    ('Kolkata Knight Riders',       'Kolkata Knight Riders'),
    ('Lucknow Super Giants',        'Lucknow Super Giants'),
    ('Mumbai Indians',              'Mumbai Indians'),
    ('Pune Warriors',               'Pune Warriors'),
    ('Rajasthan Royals',            'Rajasthan Royals'),
    ('Rising Pune Supergiant',      'Rising Pune Supergiant'),
    ('Rising Pune Supergiants',     'Rising Pune Supergiant'),
    ('Royal Challengers Bangalore', 'Royal Challengers Bengaluru'),
    ('Royal Challengers Bengaluru', 'Royal Challengers Bengaluru'),
    ('Sunrisers Hyderabad',         'Sunrisers Hyderabad')
ON CONFLICT (raw_name) DO NOTHING;