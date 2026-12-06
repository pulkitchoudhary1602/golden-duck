-- Reference data: tier overrides for iconic retired players (decided 2026-12-06).
-- They rank low on recency-weighted activity but are household names.
-- (Notes were generic in the first version; 025 rewrites those rows.)
-- Same rules as 020: ON CONFLICT DO NOTHING, so re-running never undoes a later
-- change made with scripts/set_player_tier.py. Player ids are Cricsheet registry
-- ids; each name was checked to match exactly one player.
-- After applying locally, run scripts/assign_tiers.py (or set_player_tier.py) so
-- answer_features pick them up; production gets them with the reference data.
INSERT INTO player_tier_override (player_id, axis, tier, note) VALUES
    ('2b6e6dec', 'batting', 'common',   'retired icon, title-winning captain, few recent IPL balls'),
    ('2b6e6dec', 'overall', 'common',   'retired icon, title-winning captain, few recent IPL balls'),
    ('8ba8195d', 'batting', 'common',   'retired icon, famous opener, few recent IPL balls'),
    ('8ba8195d', 'overall', 'common',   'retired icon, famous opener, few recent IPL balls'),
    ('1c914163', 'batting', 'common',   'retired icon, World Cup star, few recent IPL balls'),
    ('1c914163', 'overall', 'common',   'retired icon, World Cup star, few recent IPL balls'),
    ('bb18be76', 'bowling', 'common',   'retired icon, title-winning captain, short IPL career'),
    ('bb18be76', 'overall', 'common',   'retired icon, title-winning captain, short IPL career'),
    ('4ba44e19', 'bowling', 'common',   'retired icon, record Test wicket-taker, few recent IPL balls'),
    ('4ba44e19', 'overall', 'common',   'retired icon, record Test wicket-taker, few recent IPL balls'),
    ('48fd7349', 'batting', 'uncommon', 'retired star opener, few recent IPL balls'),
    ('48fd7349', 'overall', 'uncommon', 'retired star opener, few recent IPL balls'),
    ('725529bc', 'batting', 'uncommon', 'retired India captain, short IPL career'),
    ('725529bc', 'overall', 'uncommon', 'retired India captain, short IPL career'),
    ('f233bbb4', 'batting', 'uncommon', 'retired Sri Lanka great, short IPL career'),
    ('f233bbb4', 'overall', 'uncommon', 'retired Sri Lanka great, short IPL career')
ON CONFLICT (player_id, axis) DO NOTHING;
