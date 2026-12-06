"""Does the per-IP rate limit see the real client IP behind the host's proxy?

Usage:  python scripts\\try_proxy_ip.py https://your-app.onrender.com

Round 1 sends 40 answers at once, each under a different new name, so only the
per-IP limit (20 per 2 s) can stop them: expect some 429s. If none come back, the
app is not seeing one IP for you at all (check --proxy-headers).

Round 2 does the same, but each request also claims a made-up X-Forwarded-For
address. If round 2 gets no 429s, a client can dodge the per-IP limit by faking
that header. Per-name limits and name ownership still hold either way.

Names are test_proxy_<hex>, which clean_test_data.py removes. Answers are "-" with
final=false, so no submissions are stored.
"""
import json
import secrets
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
N = 40


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as r:   # first call may wake the host
        return json.loads(r.read())


def submit(qid, fake_ip=None):
    body = {"username": "test_proxy_" + secrets.token_hex(4), "question_id": qid,
            "answer": "-", "elapsed_ms": 500, "final": False}
    req = urllib.request.Request(BASE + "/submit", data=json.dumps(body).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    if fake_ip:
        req.add_header("X-Forwarded-For", fake_ip)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def burst(qid, spoof):
    fakes = [f"203.0.113.{i}" if spoof else None for i in range(N)]   # TEST-NET-3 range
    with ThreadPoolExecutor(max_workers=N) as pool:
        codes = list(pool.map(lambda ip: submit(qid, ip), fakes))
    return codes.count(200), codes.count(429), sorted(set(codes) - {200, 429})


def main():
    qid = get("/daily")["questions"][0]["question_id"]
    ok, limited, other = burst(qid, spoof=False)
    print(f"round 1 (plain):           {ok} ok, {limited} x 429, other {other}")
    first = limited > 0
    print("PASS  per-IP limit applies" if first else
          "FAIL  no 429s: the app does not see one IP for this client")
    time.sleep(2.5)                                    # let the 2-second window empty
    ok, limited, other = burst(qid, spoof=True)
    print(f"round 2 (fake X-Forwarded-For): {ok} ok, {limited} x 429, other {other}")
    second = limited > 0
    print("PASS  a faked X-Forwarded-For does not dodge the per-IP limit" if second else
          "WARN  a faked X-Forwarded-For dodges the per-IP limit (see docs/DEPLOY.md)")
    sys.exit(0 if first and second else 1)


if __name__ == "__main__":
    main()
