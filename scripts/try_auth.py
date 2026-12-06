"""Check username ownership, rate limiting and name validation against a running API.

Usage:  python scripts\\try_auth.py [base_url]        (default http://127.0.0.1:8000)

It only sends the answer "-" with final=false, which the server treats as an
unmatched retry: no submission, no points, no answer_stats. It does create
users named test_auth_* (and match_misses rows); clean them up with
    python scripts\\clean_test_data.py --misses --yes
Exits 1 if any check fails.
"""
import json
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
failures = passes = 0


def call(method, path, body=None, token=None):
    """Return (status, json_body, headers)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Player-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}"), r.headers
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, json.loads(raw) if raw else {}, e.headers


def check(label, ok, extra=""):
    global failures, passes
    failures += not ok
    passes += bool(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  ({extra})" if extra else ""))


def new_name():
    return "test_auth_" + secrets.token_hex(3)        # 16 characters


def submit(qid, name, token=None):
    return call("POST", "/submit", {"username": name, "question_id": qid, "answer": "-",
                                    "elapsed_ms": 500, "final": False}, token)


def cooldown():
    time.sleep(2.2)          # let the 2-second burst windows empty between sections


def main():
    status, health, _ = call("GET", "/health")
    if status != 200:
        sys.exit(f"API not reachable at {BASE} (status {status})")
    status, daily, _ = call("GET", "/daily")
    qid = daily["questions"][0]["question_id"]
    print(f"API {BASE}  db={health.get('db')} redis={health.get('redis')}  question {qid}\n")

    # 1. ownership
    name = new_name()
    s, b, _ = submit(qid, name)
    token = b.get("player_token")
    check("first play claims the name and returns a token", s == 200 and bool(token),
          f"{s}, retry={b.get('retry')}")
    s, b, _ = submit(qid, name)
    check("same name without a token -> 401", s == 401 and "error" in b, f"{s} {b}")
    s, b, _ = submit(qid, name, token="wrong-" + secrets.token_hex(8))
    check("same name with a wrong token -> 403", s == 403 and "error" in b, f"{s} {b}")
    s, b, _ = submit(qid, name, token)
    check("right token works, no new token issued", s == 200 and "player_token" not in b, f"{s}")
    q = "/result?username=" + urllib.parse.quote(name)
    s, _, _ = call("GET", q, token=token)
    check("/result with the right token -> 200", s == 200, f"{s}")
    s, _, _ = call("GET", q, token="nope")
    check("/result with a wrong token -> 403", s == 403, f"{s}")
    s, _, _ = call("GET", "/result?username=" + new_name())
    check("/result for an unknown name -> 404", s == 404, f"{s}")
    s, _, _ = call("GET", "/daily")
    check("/daily stays public", s == 200, f"{s}")
    s, _, _ = call("GET", "/leaderboard")
    check("/leaderboard is gone", s == 404, f"{s}")

    # 1b. names are case-insensitive: "TEST_AUTH_x" is the same player as "test_auth_x"
    upper = name.upper()
    s, b, _ = submit(qid, upper)
    check("other casing without a token -> 401 (same player, not a new name)",
          s == 401, f"{s} {b}")
    s, b, _ = submit(qid, upper, token)
    check("other casing with the right token works, no new token", s == 200
          and "player_token" not in b, f"{s}")
    s, b, _ = call("GET", "/status?username=" + upper)
    check("/status keeps the casing first used", b.get("username") == name, f"{b}")
    s, b, _ = call("GET", "/result?username=" + upper, token=token)
    check("/result by other casing -> 200, shows first casing",
          s == 200 and b.get("username") == name, f"{s} {b.get('username')}")
    cooldown()

    # 2. normal fast play is allowed
    name = new_name()
    _, b, _ = submit(qid, name)
    token = b.get("player_token")
    codes = [submit(qid, name, token)[0] for _ in range(8)]
    check("8 rapid submits are allowed", codes == [200] * 8, f"{codes}")
    cooldown()

    # 3. a burst of 50 is limited
    name = new_name()
    _, b, _ = submit(qid, name)
    token = b.get("player_token")
    cooldown()
    with ThreadPoolExecutor(max_workers=25) as pool:
        results = list(pool.map(lambda _: submit(qid, name, token), range(50)))
    codes = [r[0] for r in results]
    limited = [r for r in results if r[0] == 429]
    check("burst of 50 gets 429s", len(limited) > 0,
          f"{codes.count(200)} ok, {len(limited)} x 429, other {sorted(set(codes) - {200, 429})}")
    if limited:
        _, body, headers = limited[0]
        check("429 body is {error, retry_after} with a Retry-After header",
              "error" in body and isinstance(body.get("retry_after"), int)
              and headers.get("Retry-After") is not None, f"{body}")
    cooldown()

    # 4. username validation
    for bad in ["a", "x" * 25, "bad<name>", "   ", "emoji🦆", "tab\tname"]:
        s1, b1, _ = call("GET", "/status?username=" + urllib.parse.quote(bad))
        s2, _, _ = submit(qid, bad)
        check(f"invalid username {bad!r} rejected", s1 == 400 and s2 == 400 and "error" in b1,
              f"/status {s1}, /submit {s2}")
    s, b, _ = call("GET", "/status?username=" + urllib.parse.quote("  test_trim  "))
    check("whitespace is trimmed", s == 200 and b.get("username") == "test_trim", f"{s} {b}")
    s, _, _ = call("GET", "/status?username=" + "y" * 24)
    check("24 characters is accepted", s == 200, f"{s}")
    cooldown()

    # 5. which day an answer counts for (end-of-day rescoring)
    today = date.fromisoformat(daily["play_date"])
    name = new_name()
    s, b, _ = submit(qid, name)
    token = b.get("player_token")
    s, b, _ = call("POST", "/submit", {"username": name, "question_id": qid, "answer": "-",
                                       "elapsed_ms": 500, "final": False,
                                       "play_date": daily["play_date"]}, token)
    check("play_date = today is accepted", s == 200, f"{s} {b}")
    old = (today - timedelta(days=2)).isoformat()
    s, b, _ = call("POST", "/submit", {"username": name, "question_id": qid, "answer": "-",
                                       "elapsed_ms": 500, "final": False, "play_date": old}, token)
    check("an answer for a closed day gets 409 with code day_closed",
          s == 409 and b.get("code") == "day_closed" and "error" in b, f"{s} {b}")
    s, b, _ = call("POST", "/submit", {"username": name, "question_id": qid, "answer": "-",
                                       "elapsed_ms": 500, "final": False,
                                       "play_date": (today + timedelta(days=1)).isoformat()}, token)
    check("an answer for tomorrow gets 400", s == 400, f"{s} {b}")
    s, b, _ = call("GET", f"/result?username={name}", token=token)
    answers = b.get("answers", [])
    check("/result today: final=false, finalizes_at set",
          s == 200 and b.get("final") is False and "finalizes_at" in b, f"{s}")
    check("/result answers carry points, tier and tier_label; no provisional_points",
          bool(answers) and all({"points", "tier", "tier_label"} <= set(a)
                                and "provisional_points" not in a for a in answers),
          f"{answers[:1]}")
    old_day = (today - timedelta(days=3)).isoformat()
    s, b, _ = call("GET", f"/result?username={name}&play_date={old_day}", token=token)
    check("/result for a closed day has final=true", s == 200 and b.get("final") is True,
          f"{s} {b.get('final')}")

    print(f"\n{passes}/{passes + failures} passed. {'ALL CHECKS PASSED' if not failures else f'{failures} CHECK(S) FAILED'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
