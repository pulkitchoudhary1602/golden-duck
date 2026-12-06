"""Database URL for the scripts: same variable and default as backend/app/config.py."""
import os

DEFAULT_DATABASE_URL = "postgresql://app:app@localhost:5432/goldenduck"

DB_DSN = os.environ.get("DATABASE_URL", "").strip() or DEFAULT_DATABASE_URL
if DB_DSN.startswith("postgres://"):          # some hosts use this prefix
    DB_DSN = "postgresql://" + DB_DSN[len("postgres://"):]
