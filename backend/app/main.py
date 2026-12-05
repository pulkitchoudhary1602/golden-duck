import psycopg2
import redis
from fastapi import FastAPI

app = FastAPI(title="Golden Duck")

DB_DSN = "postgresql://app:app@localhost:5432/goldenduck"
REDIS_URL = "redis://localhost:6379/0"


@app.get("/health")
def health():
    status = {"api": "ok", "db": "down", "redis": "down"}

    try:
        conn = psycopg2.connect(DB_DSN, connect_timeout=2)
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        conn.close()
        status["db"] = "ok"
    except Exception:
        pass

    try:
        r = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=2)
        r.ping()
        status["redis"] = "ok"
    except Exception:
        pass

    return status