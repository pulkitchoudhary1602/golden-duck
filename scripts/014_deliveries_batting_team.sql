-- deliveries.batting_team is written by load_deliveries.py and used by question SQL
-- (005 and generate_questions.py), but no earlier numbered file created it: the local
-- database got it by hand. This brings a fresh database in line. Schema only.
ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS batting_team TEXT;
