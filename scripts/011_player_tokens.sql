-- Username ownership: the first request that plays as a name claims it.
-- Only a SHA-256 hash of the player's random token is stored, never the token.
-- Existing users start unclaimed (NULL) and are claimed on their next request.
ALTER TABLE users ADD COLUMN IF NOT EXISTS token_hash TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ;
