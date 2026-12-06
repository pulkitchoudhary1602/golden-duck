"""Username validation and ownership (a per-name secret token).

The first request that plays as a name gets a random token back once; the server
keeps only its SHA-256 hash. Later requests for that name must send the token in
the X-Player-Token header. Names created before this existed (token_hash NULL)
are claimed by their next request.
"""
import hashlib
import hmac
import re
import secrets

TOKEN_HEADER = "X-Player-Token"
NAME_MIN, NAME_MAX = 2, 24
NAME_RE = re.compile(r"[A-Za-z0-9_ .-]+")
NAME_RULE = f"Use {NAME_MIN}-{NAME_MAX} characters: letters, numbers, spaces, _ . -"
TAKEN = "That name is taken, pick another."


class ApiError(Exception):
    """Sent to the client as {"error": ..., "retry_after": N, "code": "..."}; retry_after
    and code only when set. code lets the page tell apart errors that share a status."""

    def __init__(self, status_code: int, error: str, retry_after: int | None = None,
                 code: str | None = None):
        self.status_code = status_code
        self.error = error
        self.retry_after = retry_after
        self.code = code


def clean_username(raw: str | None) -> str:
    name = (raw or "").strip()
    if not (NAME_MIN <= len(name) <= NAME_MAX) or not NAME_RE.fullmatch(name):
        raise ApiError(400, NAME_RULE)
    return name


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def authorize(cur, username: str, token: str | None, create: bool):
    """Return (user_id, new_token). new_token is set only when this request claimed
    the name; the caller must return it to the client. Run inside the caller's
    transaction so a claim is committed together with the request's own writes.
    Raises ApiError 401 (no token for a claimed name), 403 (wrong token) or
    404 (unknown name and create=False). `cur` may be a tuple or dict cursor."""
    if create:      # names are unique case-insensitively (index on lower(username))
        cur.execute(
            "INSERT INTO users (username) VALUES (%s) "
            "ON CONFLICT ((lower(username))) DO NOTHING",
            (username,),
        )
    cur.execute("SELECT user_id, token_hash FROM users "
                "WHERE lower(username) = lower(%s) FOR UPDATE", (username,))
    row = cur.fetchone()
    if row is None:
        raise ApiError(404, "Unknown user")
    user_id, stored = (row["user_id"], row["token_hash"]) if isinstance(row, dict) else row

    if stored is None:                       # new or pre-token name: claim it now
        new_token = secrets.token_urlsafe(32)
        cur.execute("UPDATE users SET token_hash = %s, claimed_at = now() "
                    "WHERE user_id = %s", (_hash(new_token), user_id))
        return user_id, new_token

    if not token:
        raise ApiError(401, TAKEN)
    if not hmac.compare_digest(stored, _hash(token)):
        raise ApiError(403, TAKEN)
    return user_id, None
