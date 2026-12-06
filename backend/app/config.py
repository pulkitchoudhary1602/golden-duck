"""Connection settings from the environment, with local-development defaults.

Nothing needs to be set locally: the defaults match docker-compose.yml.
"""
import os

DEFAULT_DATABASE_URL = "postgresql://app:app@localhost:5432/goldenduck"
DEFAULT_REDIS_URL = "redis://localhost:6379/0"


def database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip() or DEFAULT_DATABASE_URL
    # Some hosts (Heroku-style) hand out "postgres://"; normalise it.
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


def redis_url() -> str:
    return os.environ.get("REDIS_URL", "").strip() or DEFAULT_REDIS_URL


DATABASE_URL = database_url()
REDIS_URL = redis_url()
