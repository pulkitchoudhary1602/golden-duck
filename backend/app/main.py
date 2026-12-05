from contextlib import asynccontextmanager
from datetime import date

import psycopg2
import redis
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.matcher import PlayerIndex
from app.submit import SubmitError, process_submission

DB_DSN = "postgresql://app:app@localhost:5432/goldenduck"
REDIS_URL = "redis://localhost:6379/0"
TIMER_SECONDS = 25


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.index = PlayerIndex(DB_DSN)  # load players and aliases once
    yield


app = FastAPI(title="Golden Duck", lifespan=lifespan)


def get_conn():
    return psycopg2.connect(DB_DSN)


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


@app.get("/daily")
def daily(play_date: date | None = None):
    play_date = play_date or date.today()
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT ds.position, q.question_id, q.prompt, q.answer_type "
                "FROM daily_sets ds JOIN questions q USING (question_id) "
                "WHERE ds.play_date = %s ORDER BY ds.position",
                (play_date,),
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    if not rows:
        raise HTTPException(status_code=404, detail="No questions scheduled for this date")

    return {
        "play_date": play_date.isoformat(),
        "timer_seconds": TIMER_SECONDS,
        "questions": [
            {"position": pos, "question_id": qid, "prompt": prompt, "answer_type": atype}
            for pos, qid, prompt, atype in rows
        ],
    }


class SubmitIn(BaseModel):
    username: str = Field(min_length=2, max_length=30)
    question_id: int
    answer: str = Field(min_length=1, max_length=100)
    elapsed_ms: int = Field(ge=0)


@app.post("/submit")
def submit(body: SubmitIn):
    conn = get_conn()
    try:
        return process_submission(
            conn, app.state.index, body.username.strip(), body.question_id,
            body.answer, body.elapsed_ms, date.today(),
        )
    except SubmitError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    finally:
        conn.close()