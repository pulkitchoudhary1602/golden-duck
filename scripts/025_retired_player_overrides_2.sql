-- Reference data: second batch of tier overrides for well-known retired players
-- (decided 2026-12-06), and one-line reasons for the first batch (024).
-- Re-runnable and never undoes a later change made with scripts/set_player_tier.py:
-- inserts use ON CONFLICT DO NOTHING, and notes are only rewritten while they still
-- hold 024's original generic text. Player ids are Cricsheet registry ids; each name
-- was checked to match exactly one player.
-- After applying locally, run scripts/assign_tiers.py; production gets the table,
-- notes included, with the reference data.

-- Double on every axis where the player appears in approved questions.
-- Boundary on the batting axis only for the three Sri Lankan batters.
INSERT INTO player_tier_override (player_id, axis, tier, note) VALUES
    ('0c2730df', 'bowling', 'uncommon', 'retired India great, short IPL career'),
    ('0c2730df', 'overall', 'uncommon', 'retired India great, short IPL career'),
    ('39f01cdb', 'batting', 'uncommon', 'retired England star, short IPL career'),
    ('39f01cdb', 'overall', 'uncommon', 'retired England star, short IPL career'),
    ('dd09ff8e', 'overall', 'uncommon', 'retired Australia fast bowler, short IPL career'),
    ('d8699ab7', 'batting', 'uncommon', 'retired Australia opener, short IPL career'),
    ('d8699ab7', 'overall', 'uncommon', 'retired Australia opener, short IPL career'),
    ('7d415ea5', 'overall', 'uncommon', 'retired Australia captain, very short IPL career'),
    ('d18f9182', 'batting', 'rare',     'retired Sri Lanka great, few recent IPL balls'),
    ('6b71e6cf', 'batting', 'rare',     'retired Sri Lanka great, few recent IPL balls'),
    ('5bdcdb72', 'batting', 'rare',     'retired Sri Lanka opener, few recent IPL balls')
ON CONFLICT (player_id, axis) DO NOTHING;

-- One-line reasons for the first batch (024 wrote a generic note).
UPDATE player_tier_override o SET note = v.note
FROM (VALUES
    ('2b6e6dec', 'retired icon, title-winning captain, few recent IPL balls'),
    ('8ba8195d', 'retired icon, famous opener, few recent IPL balls'),
    ('1c914163', 'retired icon, World Cup star, few recent IPL balls'),
    ('bb18be76', 'retired icon, title-winning captain, short IPL career'),
    ('4ba44e19', 'retired icon, record Test wicket-taker, few recent IPL balls'),
    ('48fd7349', 'retired star opener, few recent IPL balls'),
    ('725529bc', 'retired India captain, short IPL career'),
    ('f233bbb4', 'retired Sri Lanka great, short IPL career')
) AS v(player_id, note)
WHERE o.player_id = v.player_id AND o.note LIKE '%: iconic retired player';
