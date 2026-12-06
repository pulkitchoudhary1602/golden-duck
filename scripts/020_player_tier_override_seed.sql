-- Reference data: the reviewed player-level tier overrides (decided 2026-12-06).
-- ON CONFLICT DO NOTHING: re-running never undoes a later change made with
-- scripts/set_player_tier.py. Player ids are Cricsheet registry ids.
INSERT INTO player_tier_override (player_id, axis, tier, note) VALUES
    ('db584dad', 'batting', 'common',   'Chris Gayle: household name; ranks low on recency'),
    ('db584dad', 'overall', 'common',   'Chris Gayle: household name; ranks low on recency'),
    ('c4487b84', 'batting', 'common',   'AB de Villiers: household name; ranks low on recency'),
    ('c4487b84', 'overall', 'common',   'AB de Villiers: household name; ranks low on recency'),
    ('a12e1d51', 'bowling', 'common',   'Lasith Malinga: household name; ranks low on recency'),
    ('0a509d6b', 'batting', 'uncommon', 'Rinku Singh: well known, few balls faced'),
    ('0a509d6b', 'overall', 'uncommon', 'Rinku Singh: well known, few balls faced')
ON CONFLICT (player_id, axis) DO NOTHING;
