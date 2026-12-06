"""Sliding-window rate limiting in Redis. Fails open if Redis is unavailable."""
import logging
import math
import time
import uuid

import redis

from app.auth import ApiError

log = logging.getLogger("uvicorn.error")

# (scope, max requests, window seconds). Checked in order; the first that is full
# rejects. Players retry wrong answers quickly, so the burst rules allow ~5/s.
SUBMIT_LIMITS = (
    ("user", 10, 2),     # burst per username
    ("user", 60, 60),    # sustained per username (a frantic 25 s question is ~30)
    ("ip", 20, 2),       # burst per IP (several players can share one IP)
    ("ip", 300, 60),     # sustained per IP
)
REDIS_TIMEOUT = 0.25     # seconds; keep a slow Redis from slowing submits
BACKOFF = 10             # after a Redis error, skip rate limiting for this long
SLOW_DOWN = "You're going a bit fast. Wait a moment and try again."

# Atomic check-and-add. Rejected requests are not recorded, so a burst does not
# extend its own lockout. Returns {1, 0} if allowed, {0, ms_until_free} if not.
_LUA = """
local key, now, window, limit = KEYS[1], tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
if redis.call('ZCARD', key) >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  return {0, math.ceil((tonumber(oldest[2]) + window - now) * 1000)}
end
redis.call('ZADD', key, now, ARGV[4])
redis.call('PEXPIRE', key, math.ceil(window * 1000))
return {1, 0}
"""


class RateLimiter:
    def __init__(self, url: str):
        self._r = redis.Redis.from_url(url, socket_connect_timeout=REDIS_TIMEOUT,
                                       socket_timeout=REDIS_TIMEOUT)
        self._script = self._r.register_script(_LUA)
        self._skip_until = 0.0

    def check(self, action: str, limits, **ids):
        """Raise ApiError(429) if any limit is exceeded. ids: scope -> value."""
        if time.monotonic() < self._skip_until:
            return
        try:
            now = time.time()
            for scope, limit, window in limits:
                key = f"rl:{action}:{scope}:{window}:{ids[scope]}"
                ok, wait_ms = self._script(keys=[key],
                                           args=[now, window, limit, uuid.uuid4().hex])
                if not ok:
                    raise ApiError(429, SLOW_DOWN, retry_after=max(1, math.ceil(wait_ms / 1000)))
        except ApiError:
            raise
        except Exception as e:                       # Redis down or slow: fail open
            self._skip_until = time.monotonic() + BACKOFF
            log.warning("rate limit skipped for %ss, Redis unavailable: %s", BACKOFF, e)
