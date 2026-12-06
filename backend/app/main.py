from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import psycopg2
import redis
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel, Field

from app.auth import ApiError, authorize, clean_username
from app.clock import GAME_TZ, day_closes_at, today
from app.config import DATABASE_URL as DB_DSN, REDIS_URL
from app.days import is_closed, resolve_play_date
from app.matcher import PlayerIndex
from app.practice import (SET_SIZE, START_LIMITS, categories, load_set, practice_result,
                          start_practice)
from app.ratelimit import SUBMIT_LIMITS, RateLimiter
from app.rollout import ensure_day
from app.submit import SubmitError, process_submission
from app.tiers import label

TIMER_SECONDS = 25
BIN_SIZE = 25  # width of each score bucket in the distribution
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def get_conn():
    return psycopg2.connect(DB_DSN)


def prepare_days():
    """Make sure today's and tomorrow's question sets exist. Safe to run any time."""
    conn = None
    try:
        conn = get_conn()
        for offset in (0, 1):
            n = ensure_day(conn, today() + timedelta(days=offset))
            if n:
                print(f"[rollout] scheduled {n} questions for {today() + timedelta(days=offset)}")
    except Exception as e:
        print(f"[rollout] failed: {e}")
    finally:
        if conn:
            conn.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.index = PlayerIndex(DB_DSN)  # load players and aliases once
    app.state.limiter = RateLimiter(REDIS_URL)
    prepare_days()
    sched = BackgroundScheduler(timezone=GAME_TZ)
    # Idempotent, so running it several times a day is harmless.
    sched.add_job(prepare_days, "cron", hour="0,12,23", minute=30,
                  id="prepare_days", replace_existing=True)
    sched.start()
    yield
    sched.shutdown(wait=False)


app = FastAPI(title="Golden Duck", lifespan=lifespan)


@app.exception_handler(ApiError)
def api_error(request: Request, e: ApiError):
    """Auth, validation and rate-limit errors: {"error": ..., "retry_after": N}."""
    body, headers = {"error": e.error}, {}
    if e.code:
        body["code"] = e.code
    if e.retry_after is not None:
        body["retry_after"] = e.retry_after
        headers["Retry-After"] = str(e.retry_after)
    return JSONResponse(body, status_code=e.status_code, headers=headers)


@app.get("/health")
def health():
    """Used by the host's health check: HTTP 503 when the database is unreachable.
    Redis being down stays 200 (rate limiting fails open). A few tiny queries only."""
    status = {"api": "ok", "db": "down", "redis": "down",
              "approved_questions": None, "today": today().isoformat(),
              "today_set": None}

    conn = None
    try:
        conn = psycopg2.connect(DB_DSN, connect_timeout=2)
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            status["db"] = "ok"
            cur.execute("SELECT COUNT(*) FROM questions "
                        "WHERE status = 'approved' AND is_active")
            status["approved_questions"] = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM daily_sets WHERE play_date = %s", (today(),))
            status["today_set"] = cur.fetchone()[0] > 0     # False until rollout runs
    except Exception:
        pass
    finally:
        if conn:
            conn.close()

    try:
        r = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=2)
        r.ping()
        status["redis"] = "ok"
    except Exception:
        pass

    return JSONResponse(status, status_code=200 if status["db"] == "ok" else 503)


def fetch_daily(conn, play_date):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT ds.position, q.question_id, q.prompt, q.answer_type "
            "FROM daily_sets ds JOIN questions q USING (question_id) "
            "WHERE ds.play_date = %s ORDER BY ds.position",
            (play_date,),
        )
        return cur.fetchall()


@app.get("/daily")
def daily(play_date: date | None = None):
    play_date = play_date or today()
    conn = get_conn()
    try:
        rows = fetch_daily(conn, play_date)
        if not rows and play_date == today():     # missed rollout: build it now
            ensure_day(conn, play_date)
            rows = fetch_daily(conn, play_date)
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
    username: str = Field(max_length=100)       # real rules: clean_username()
    question_id: int
    answer: str = Field(min_length=1, max_length=100)
    elapsed_ms: int = Field(ge=0)
    final: bool = False
    play_date: date | None = None   # daily: the set being played; omitted = today
    mode: Literal["daily", "practice"] = "daily"
    practice_set_id: int | None = None      # practice: the set being played


def client_ip(request: Request) -> str:
    # Behind a proxy, run uvicorn with --proxy-headers so this is the real client IP.
    return request.client.host if request.client else "unknown"


@app.post("/submit")
def submit(body: SubmitIn, request: Request,
           x_player_token: str | None = Header(default=None)):
    username = clean_username(body.username)
    app.state.limiter.check("submit", SUBMIT_LIMITS, user=username.lower(),
                            ip=client_ip(request))
    if body.mode == "practice":
        if body.practice_set_id is None:
            raise ApiError(400, "practice_set_id is required for practice answers.")
        play_date = None
    else:
        if body.practice_set_id is not None:
            raise ApiError(400, "practice_set_id is only for mode practice.")
        play_date = resolve_play_date(body.play_date)  # yesterday only until 00:10, else 409
    conn = get_conn()
    try:
        return process_submission(
            conn, app.state.index, username, body.question_id,
            body.answer, body.elapsed_ms, play_date, body.final, token=x_player_token,
            mode=body.mode, practice_set_id=body.practice_set_id,
        )
    except SubmitError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    finally:
        conn.close()


def answer_rows(rows):
    """Per-question result entries for /result (daily and practice alike)."""
    return [
        {
            "position": r["position"],
            "prompt": r["prompt"],
            "answered": r["raw_answer"] is not None,
            "your_answer": r["raw_answer"],
            "counted_as": r["counted_as"],                    # the accepted answer
            "match_method": r["match_method"],
            "is_valid": r["is_valid"],
            "points": r["points"] or 0,                       # final since submit
            "tier": r["tier"],                                # None: no valid answer
            "tier_label": label(r["tier"]),
        }
        for r in rows
    ]


@app.get("/result")
def result(username: str, play_date: date | None = None,
           practice_set_id: int | None = None,
           x_player_token: str | None = Header(default=None)):
    username = clean_username(username)
    play_date = play_date or today()
    conn = get_conn()
    try:
        with conn:                      # commit a first-time claim of an old name
            with conn.cursor() as cur:
                uid, new_token = authorize(cur, username, x_player_token, create=False)
                cur.execute("SELECT username FROM users WHERE user_id = %s", (uid,))
                username = cur.fetchone()[0]          # display casing (first typed)

        if practice_set_id is not None:   # practice: own answers only, no comparison
            p = practice_result(conn, practice_set_id, uid)
            answers = answer_rows(p.pop("rows"))
            return {"username": username, **p,
                    "total_points": sum(a["points"] for a in answers),
                    "answers": answers,
                    **({"player_token": new_token} if new_token else {})}

        # Points are final at submit time; a day is "final" once it has closed (no
        # more answers can arrive, so the percentile stops moving).
        final = is_closed(play_date)

        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT ds.position, q.prompt, s.raw_answer, s.matched_key, "
                "       COALESCE(p.full_name, p.name) AS counted_as, "
                "       s.match_method, s.is_valid, s.points, "
                "       s.tier "
                "FROM daily_sets ds "
                "JOIN questions q USING (question_id) "
                "LEFT JOIN submissions s ON s.question_id = ds.question_id "
                "     AND s.play_date = ds.play_date AND s.user_id = %s "
                "     AND s.mode = 'daily' "
                "LEFT JOIN players p ON p.player_id = s.matched_key "
                "WHERE ds.play_date = %s ORDER BY ds.position",
                (uid, play_date),
            )
            rows = cur.fetchall()
            n_questions = len(rows)
            my_total = sum((r["points"] or 0) for r in rows)

            # Compare with the other players who finished every question that day.
            cur.execute(
                "WITH t AS ("
                "  SELECT user_id, SUM(points)::int AS total FROM submissions "
                "  WHERE play_date = %s AND mode = 'daily' "
                "  GROUP BY user_id HAVING COUNT(*) = %s) "
                "SELECT COUNT(*) FILTER (WHERE user_id <> %s) AS others, "
                "       COUNT(*) FILTER (WHERE user_id <> %s AND total < %s) AS below, "
                "       COUNT(*) FILTER (WHERE user_id <> %s AND total = %s) AS ties "
                "FROM t",
                (play_date, n_questions, uid, uid, my_total, uid, my_total),
            )
            c = cur.fetchone()

            cur.execute(
                "WITH t AS ("
                "  SELECT SUM(points)::int AS total FROM submissions "
                "  WHERE play_date = %s AND mode = 'daily' "
                "  GROUP BY user_id HAVING COUNT(*) = %s) "
                "SELECT (total / %s) * %s AS start, COUNT(*) AS count "
                "FROM t GROUP BY 1 ORDER BY 1",
                (play_date, n_questions, BIN_SIZE, BIN_SIZE),
            )
            histogram = [{"start": r["start"], "count": r["count"]} for r in cur.fetchall()]
    finally:
        conn.close()

    others = c["others"]
    percentile = None
    if others > 0:
        percentile = round((c["below"] + 0.5 * c["ties"]) / others * 100)

    answers = answer_rows(rows)
    return {
        "username": username,
        "mode": "daily",
        "play_date": play_date.isoformat(),
        "final": final,
        "closes_at": day_closes_at(play_date).isoformat(),
        "total_points": my_total,
        "answers": answers,
        "percentile": percentile,
        "other_players": others,
        "bin_size": BIN_SIZE,
        "histogram": histogram,
        **({"player_token": new_token} if new_token else {}),
    }


@app.get("/status")
def user_status(username: str, play_date: date | None = None):
    play_date = play_date or today()
    name = clean_username(username)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            # Names match case-insensitively; reply with the casing first used.
            cur.execute("SELECT username FROM users WHERE lower(username) = lower(%s)",
                        (name,))
            row = cur.fetchone()
            if row:
                name = row[0]
            cur.execute(
                "SELECT s.question_id FROM submissions s "
                "JOIN users u USING (user_id) "
                "WHERE lower(u.username) = lower(%s) AND s.play_date = %s "
                "  AND s.mode = 'daily'",
                (name, play_date),
            )
            answered = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()
    return {"username": name, "answered_question_ids": answered}


# ---------------- practice mode ----------------

@app.get("/practice/categories")
def practice_categories():
    """Categories with their approved question counts; available = enough for a set."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            return {"categories": categories(cur), "set_size": SET_SIZE}
    finally:
        conn.close()


class PracticeStartIn(BaseModel):
    username: str = Field(max_length=100)
    category: Literal["ipl", "t20i", "odi", "test", "cross", "all"]


@app.post("/practice/start")
def practice_start(body: PracticeStartIn, request: Request,
                   x_player_token: str | None = Header(default=None)):
    """A new practice set for this player (token like /submit; 1 per 10 s)."""
    username = clean_username(body.username)
    ip = client_ip(request)
    conn = get_conn()
    try:
        out = start_practice(
            conn, username, x_player_token, body.category,
            limit=lambda: app.state.limiter.check("practice_start", START_LIMITS,
                                                  user=username.lower(), ip=ip))
    finally:
        conn.close()
    return {**out, "timer_seconds": TIMER_SECONDS}


@app.get("/practice/{practice_set_id}")
def practice_get(practice_set_id: int, username: str,
                 x_player_token: str | None = Header(default=None)):
    """The stored set again (after a refresh), with the questions already answered."""
    username = clean_username(username)
    conn = get_conn()
    try:
        with conn:
            with conn.cursor() as cur:
                uid, new_token = authorize(cur, username, x_player_token, create=False)
                out = load_set(cur, practice_set_id, uid)
    finally:
        conn.close()
    return {**out, "timer_seconds": TIMER_SECONDS,
            **({"player_token": new_token} if new_token else {})}


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")