-- Usernames are unique regardless of case: "Tush" and "tush" are the same player.
-- users.username keeps the casing the player first typed (used for display).
--
-- Fails with "could not create unique index ... is duplicated" if two existing
-- users differ only by case. Find them first with:
--   SELECT lower(username), string_agg(username, ', ') FROM users
--   GROUP BY 1 HAVING COUNT(*) > 1;
CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower_key ON users (lower(username));
