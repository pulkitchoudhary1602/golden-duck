# Deploying Golden Duck

Production runs on **Render**, in the Singapore region:

| Piece | Render service | Plan in `render.yaml` |
|---|---|---|
| API and page (this repo's `Dockerfile`) | Web service `golden-duck-api` | free |
| Postgres 16 | Database `golden-duck-db` | free |
| Redis (rate limits only) | Key Value `golden-duck-redis` | free |

**Why Render and not Railway:**
- One `render.yaml` Blueprint creates all three services and wires their URLs together.
- Render has free plans for a web service, Postgres and Key Value.
- Railway has no lasting free plan. It doesn't put the server to sleep, which is nicer, but you pay from day one.

If the free plan's sleeping (below) becomes a problem, move the web service to a paid plan.

> **Check Render's current free-plan limits before launch.** At the time of writing:
> - A free web service sleeps after about 15 minutes without traffic.
> - A free Postgres database expires after 30 days and has no backups.
>
> For a real launch, put the database on a paid plan.

Question generation and alias work stay local. Production never needs the `deliveries` table (see "Reference data" below).

---

## Environment variables

| Variable | Set by | Value |
|---|---|---|
| `DATABASE_URL` | Blueprint (from `golden-duck-db`) | Internal Postgres URL. `postgres://` is accepted too. |
| `REDIS_URL` | Blueprint (from `golden-duck-redis`) | Internal Key Value URL |
| `PORT` | Render | Don't set it yourself. The container listens on `$PORT` (8000 if unset). |

Nothing else is needed. With none of these set, the app uses the local Docker defaults (see `.env.example`).

The container runs:

```
uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1 --proxy-headers --forwarded-allow-ips='*'
```

- **One worker on purpose.** The scheduler (the daily question rollout) runs inside the API process. There is no end-of-day job any more: points are final at submit, and a day counts as final once it closes (00:10 IST next day).
- **Several instances are still safe.**
  - The rollout takes a Postgres advisory lock per day, then checks whether the day's set already exists.
  - This was tested by starting three containers at once on one database. Exactly one built each day's set; the other two did nothing.
- **Proxy headers:** `--proxy-headers` makes the per-IP rate limit see the player's IP instead of Render's proxy. It can be fooled by a faked header until the fix in "TODO after first deploy" below is in.

---

## Reference data: what production gets

`scripts\export_reference_data.ps1` dumps these tables from your local database:
- `players`, `aliases`, `matches`, `team_names`
- `questions` and `question_answers` (the import keeps only approved questions)
- `player_activity` and `player_season_activity` (activity per player, lifetime and per season)
- `player_tiers`, `player_tier_override` and `answer_features` (answer tiers; see "Answer tiers" below)

`questions` carries `axis` and `expected_single_share`, and `question_answers` carries `tier_override`, so those travel with them.

It never dumps player data: `users`, `submissions`, `attempts`, `match_misses`, `answer_stats`, `daily_sets`, `practice_sets` or `practice_set_questions`. `questions.category` (practice mode) travels with `questions`.

`deliveries` is left out by default. The API used `deliveries` for one thing only: each player's activity count, which breaks ties between players who share a surname. File 015 precomputes those counts into `player_activity`. The matcher reads them from there when `deliveries` is empty, and counts from `deliveries` when it is loaded (your local machine, unchanged). Both paths gave identical counts and identical match results in testing.

| Dump | Size | Gzipped |
|---|---|---|
| Without deliveries (default) | 1.8 MB | 0.3 MB |
| With deliveries (`-IncludeDeliveries`) | 25 MB | 2.2 MB |

Locally, `deliveries` takes up 46 MB including indexes.

---

## Numbered SQL files: exact order

Run them in this order. `scripts\apply_sql_files.ps1` does exactly this. Every file is safe to re-run.

| # | File | Kind |
|---|---|---|
| 1 | `001_core_schema.sql` | schema |
| 2 | `002_deliveries.sql` | schema (the table stays empty in production) |
| 3 | `003_game_schema.sql` | schema |
| 4 | `004_team_names.sql` | schema **and reference data** (19 team names; the import reloads them) |
| 5 | `005_question_01.sql` | **reference data** (seed question 1; the import replaces it) |
| 6 | `006_questions_02_07.sql` | **reference data** (seed questions 2–7; the import replaces them) |
| 7 | `007_fullnames_misses.sql` | schema |
| 8 | `008_attempts.sql` | schema |
| 9 | `009_question_bank.sql` | schema |
| 10 | `010_fame.sql` | schema |
| 11 | `011_player_tokens.sql` | schema |
| 12 | `012_username_ci.sql` | schema |
| 13 | `013_final_scoring.sql` | schema |
| 14 | `014_deliveries_batting_team.sql` | schema (new: the column existed locally but no file created it) |
| 15 | `015_player_activity.sql` | schema (it also refreshes the counts when `deliveries` has rows, i.e. locally only) |
| 16 | `016_player_activity_split.sql` | schema: `player_activity.batting` / `bowling` (refreshed from `deliveries` locally only) |
| 17 | `017_answer_tiers.sql` | schema: `player_tiers`, `questions.axis`, `question_answers.tier_override`, `answer_features`, `submissions.tier` / `tier_version` |
| 18 | `018_season_activity.sql` | schema: `player_season_activity`, `activity_recent` columns (refreshed from `deliveries` locally only) |
| 19 | `019_tier_overrides.sql` | schema: `player_tier_override`, `questions.expected_single_share`, `answer_features.tier_source` |
| 20 | `020_player_tier_override_seed.sql` | **reference data** (the first 7 reviewed player overrides; the import reloads the table from your local copy) |
| 21 | `021_drop_final_scoring.sql` | schema: drops `submissions.final_points` and `scored_days` (copies any finalized score into `points` first). Re-running 013 then 021 ends in the same state. |
| 22 | `022_practice.sql` | schema: `questions.category` (all existing questions backfilled as `ipl`), `practice_sets`, `practice_set_questions`, `mode` and `practice_set_id` on `submissions` and `attempts` (practice rows have no `play_date`) |
| 23 | `023_match_stage_miss_mode.sql` | schema: `matches.stage` (Cricsheet's "Final", "Qualifier 1", …; locally, re-run `scripts\load_matches.py` to fill it, and it travels with `matches` in the reference data), `match_misses.mode` (daily / practice) |
| 24 | `024_retired_player_overrides.sql` | **reference data** (tier overrides for 8 iconic retired players; ON CONFLICT DO NOTHING; the import reloads the table from your local copy). Run `assign_tiers.py` after applying it locally. |
| 25 | `025_retired_player_overrides_2.sql` | **reference data** (11 more overrides for 8 retired players, and one-line notes for 024's rows; ON CONFLICT DO NOTHING, and a note is only rewritten while it still has 024's original generic text; the import reloads the table from your local copy). Run `assign_tiers.py` after applying it locally. |

Files 016-020 are new with answer tiers. On an existing database (your local one) run `apply_sql_files.ps1`, then `assign_tiers.py` (below) before exporting.

When you add a file later, add it to `apply_sql_files.ps1` and to this table.

---

## First deploy, step by step

All commands run from the repo root in Windows PowerShell. Keep the local `goldenduck-db` container running: the scripts use its `psql` and `pg_dump`, so you don't need Postgres installed.

**1. Locally: bring your database up to date and export.**
```powershell
powershell -ExecutionPolicy Bypass -File scripts\apply_sql_files.ps1
powershell -ExecutionPolicy Bypass -File scripts\export_reference_data.ps1
```
Before exporting, make sure tiers are current: `backend\.venv\Scripts\python.exe scripts\assign_tiers.py` (needed after new deliveries, a change to `TIER_CUTS` or overrides; the export warns when an approved question has no `answer_features`). This writes `data\reference.sql`, about 1.8 MB. `data\` is git-ignored.

**2. Push the repo to GitHub** (you commit and push yourself).

**3. In the Render dashboard:**
1. Choose **New → Blueprint** and pick the repo. Render reads `render.yaml` and shows three resources; click **Apply**.
2. The first deploy of `golden-duck-api` will **fail or restart repeatedly**. That's expected: the database has no tables yet.
3. Open `golden-duck-db`, go to **Connect**, and copy the **External Database URL**.

**4. Create the schema and load the reference data:**
```powershell
$env:PROD_DB = "<External Database URL>"
powershell -ExecutionPolicy Bypass -File scripts\apply_sql_files.ps1 -DatabaseUrl $env:PROD_DB
powershell -ExecutionPolicy Bypass -File scripts\import_reference_data.ps1 -DatabaseUrl $env:PROD_DB
```
The import runs as a single transaction. It refuses if the database already has users or submissions, so it can't wipe a live game. When it finishes it prints row counts. They should equal what your local database holds, which this prints (run it locally, before or after the import):
```powershell
docker exec goldenduck-db psql -U app -d goldenduck -c "SELECT (SELECT COUNT(*) FROM players) AS players, (SELECT COUNT(*) FROM aliases) AS aliases, (SELECT COUNT(*) FROM questions WHERE status = 'approved') AS approved_questions, (SELECT COUNT(*) FROM player_activity) AS activity, (SELECT COUNT(*) FROM player_season_activity) AS season_activity, (SELECT COUNT(*) FROM player_tiers) AS player_tiers, (SELECT COUNT(*) FROM player_tier_override) AS player_overrides, (SELECT COUNT(*) FROM answer_features f JOIN questions q USING (question_id) WHERE q.status = 'approved') AS answer_features"
```
At the time of writing that was 964 players, 1740 aliases, about 377 approved questions, 804 activity rows, 3337 season activity rows, 2892 player_tiers, 34 player overrides and 6847 answer_features. `questions_without_axis` must be 0. (`answer_features` counts only approved questions, because the import drops the others.)

**5. Back in Render:** open `golden-duck-api` and choose **Manual Deploy → Deploy latest commit**, or **Restart**. The API loads players and aliases once at startup, so it must start *after* the import.

**6. Work through the go-live checklist below.**

---

## Free plan: sleeping and startup

On the free plan the service sleeps after a stretch without traffic. The next request wakes it.

**Render's wake-up:** starting the container can take up to about a minute (see Render's docs). During that time the page's first request just waits.

**Then the app's own startup runs:**
1. It loads the player and alias index (0.06 s locally from `player_activity`).
2. It builds today's and tomorrow's question sets if they're missing.

Measured locally, from start to a healthy `/health` takes about 3 s, in the container and from the venv alike; most of that is Python imports. On Render, with a shared CPU and the database over the network, expect a few seconds more.

**Scheduled jobs don't run while asleep, and nothing is lost:**
- **Missed rollout:** startup builds the sets, and `/daily` builds today's set if it's still missing.
- **Rate-limit counters** live in Redis, so they survive sleep.

---

## Go-live checklist

Replace `<url>` with the service URL, e.g. `https://golden-duck-api.onrender.com`.

1. **Environment variables:** on the `golden-duck-api` page, under **Environment**, `DATABASE_URL` and `REDIS_URL` are set by the Blueprint. Don't set `PORT`.
2. **Health:** `Invoke-RestMethod <url>/health` should return:
   - `db: ok`, `redis: ok`
   - `approved_questions` equal to your local count of approved questions (about 377 at the time of writing). Print the current number locally with:
     ```powershell
     docker exec goldenduck-db psql -U app -d goldenduck -tAc "SELECT COUNT(*) FROM questions WHERE status = 'approved'"
     ```
     It prints one number, e.g. `377`. If you approved questions after exporting, production has the count from the export, not the current one.
   - `today` set to today's IST date, and `today_set: True`

   If the database is unreachable, `/health` returns HTTP 503 and Render reports the service unhealthy.
3. **Today's set:** `(Invoke-RestMethod <url>/daily).questions.Count` should be 7.
4. **One test play:**
   1. Open `<url>` and play all 7 questions under the name `test_golive`.
   2. Each correct answer shows its tier and points (e.g. "Boundary, +80"), and the results table shows the same; there is no "Provisional" line any more.
   3. Optionally run the API tests against production: `backend\.venv\Scripts\python.exe scripts\try_auth.py <url>`. Expect 30/30. (`try_practice.py` needs direct database access and writes temporary questions: run it locally only.)
   4. Choose **Practice → IPL**, answer one question, and check the results card shows "Practice: IPL" with no percentile.
5. **Rate limit behind the proxy:** `backend\.venv\Scripts\python.exe scripts\try_proxy_ip.py <url>`
   - Round 1 must PASS (some 429s).
   - Round 2 shows WARN until the fix in "TODO after first deploy" is in.
6. **Day closing:** after 00:10 IST the next day, open the game again: the results card shows "Yesterday's final: N pts". Nothing runs at night; a day is final once it closes.
7. **Remove test players** (daily and practice answers, and their practice sets):
   1. Point the cleanup script at production; it's a dry run first: `$env:DATABASE_URL = $env:PROD_DB`, then `backend\.venv\Scripts\python.exe scripts\clean_test_data.py`
   2. Check the list, then run the same command with `--yes`.
   3. Afterwards: `Remove-Item Env:DATABASE_URL`, so local scripts point at your local database again.

---

## Rollback

- **Code:**
  - On the `golden-duck-api` page, open **Events**, pick the last good deploy and choose **Rollback**.
  - Or revert the commit and push.
- **Schema:** files 001–020, 022 and 023 only add tables or columns. **021 drops** `submissions.final_points` and `scored_days`, and 022 makes `play_date` nullable on `submissions` and `attempts`. Roll back code only and leave the schema alone, with these limits:
  - Code from before 021 (it reads `final_points` / `scored_days`) fails on this schema. To run it, re-apply `013_final_scoring.sql` first: it re-creates both, empty, and older code treats an empty `final_points` as "not finalized yet".
  - Code from before 022 still works: its daily writes get `mode = 'daily'` by default, and it never sees practice rows because they have no `play_date`.
  - Don't drop columns to "undo" a file.
- **Answer tiers:** code from before answer tiers is also from before 021, so see above; its finalize job would also rescore closed days from `answer_stats`.
- **Before risky changes:** take a backup. The free database has none.
  ```powershell
  docker exec goldenduck-db pg_dump $env:PROD_DB -Fc -f /tmp/prod.dump
  docker cp goldenduck-db:/tmp/prod.dump data\prod-backup.dump
  ```
  To restore into a new, empty database:
  ```powershell
  docker exec goldenduck-db pg_restore -d <url> --no-owner /tmp/prod.dump
  ```
- **Emergency stop:** **Suspend** the web service in Render. The data stays.

---

## TODO after first deploy: real client IP behind the proxy

**The problem.** With `--forwarded-allow-ips="*"`, uvicorn takes the client IP from the **leftmost** `X-Forwarded-For` entry, and any client can put a value there.

Each proxy *appends* the address it received the request from. So the header reads `<whatever the client sent>, <real client IP>, <proxy>, ...`. The real IP sits a fixed number of entries from the **right**, and that number depends on Render's proxy chain, so it has to be read off a live request.

Locally, `try_proxy_ip.py` showed that 40 requests with faked headers all got through, where plain requests got 20 × 429. Until this is fixed, a script can avoid the **per-IP** limit. The per-name limits, name ownership and the question and day checks still hold.

**Steps:**
1. **Confirm the problem on Render:** `backend\.venv\Scripts\python.exe scripts\try_proxy_ip.py <url>`
   - Round 1 should PASS.
   - Round 2 prints WARN if the problem is there.
2. **See the header Render passes on.**
   1. Temporarily add this as the first line of `submit()` in `backend/app/main.py`:
      ```python
      print("[xff]", request.headers.get("x-forwarded-for"), "| peer", request.client.host if request.client else None)
      ```
   2. Push and deploy.
   3. Open `<url>` in a browser and give one answer.
   4. In the Render logs, find the `[xff]` line.
   5. Look up your own public IP, e.g. by opening `https://api.ipify.org`.
3. **Read the hop count `N`:** your IP's position in that line, counting from the right, where the rightmost entry is 1.
   - Example: `[xff] 49.36.x.x, 10.201.3.4` means `N = 2`.
   - Run `try_proxy_ip.py` once more. In round 2 the logged lines start with `203.0.113.x`, and your IP should still be `N` entries from the right. If it is, the count is stable.
4. **Set the fix.** In `backend/app/main.py`:
   1. Add `TRUSTED_PROXY_HOPS = N` next to `TIMER_SECONDS`.
   2. In `submit()`, replace the line `ip = request.client.host if request.client else "unknown"` with:
      ```python
      hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
      ip = hops[-TRUSTED_PROXY_HOPS] if len(hops) >= TRUSTED_PROXY_HOPS else (
          request.client.host if request.client else "unknown")
      ```
   3. Remove the temporary `print`.

   The uvicorn flags can stay as they are; they only affect `request.client`, which is now the fallback.
5. **Check:** redeploy and run `try_proxy_ip.py <url>` again. Both rounds should PASS.

**Locally,** with no proxy and no `X-Forwarded-For` header, the fallback keeps today's behaviour. If you ever add a proxy in front (Cloudflare, say), `N` changes: repeat steps 2–5.

## Keeping a free web service awake

A free Render web service sleeps after about 15 minutes without traffic, and the next visitor waits for it to wake. While it sleeps, the rollout job waits too; it catches up on wake.

To keep it awake, ping `/health` from a free uptime monitor, such as UptimeRobot, cron-job.org or Better Stack:
- **URL:** `<url>/health`, method GET
- **Interval:** every 5 minutes (anything under ~14 minutes works)
- **Alert:** when the status isn't 200. `/health` returns 503 when the database is unreachable, so this also gives you database-down alerts.

Things to know:
- **Free hours:** Render's free plan has a monthly instance-hours allowance shared by all your free services (750 hours at the time of writing). One service running all month uses about 744 hours, so keep a second free service asleep, or the hours run out.
- **Load:** each ping is a few tiny database queries. 288 pings a day are negligible.
- **Terms:** check Render's current terms on keep-alive pings. If you'd rather not depend on this, a paid instance never sleeps.

## Switching the database to another provider

The app reads its database only from `DATABASE_URL`. Any **Postgres 16** works (Neon, Supabase, Railway, Aiven, a paid Render plan, and so on); no code changes are needed.

1. Create the new database and copy its connection URL.
   - If the provider requires TLS, add `?sslmode=require` to the URL.
   - `postgres://` and `postgresql://` both work.
2. Fill it, using one of these:
   - **No live players yet:** follow "First deploy" step 4 with the new URL, i.e. `apply_sql_files.ps1`, then `import_reference_data.ps1`.
   - **Live game:** copy everything, players included.
     1. Take the backup from "Rollback" (`pg_dump ... -Fc`).
     2. Restore it: `docker exec goldenduck-db pg_restore -d "<new url>" --no-owner /tmp/prod.dump`
     3. Then run `apply_sql_files.ps1 -DatabaseUrl "<new url>"`. It changes nothing if the schema is already current.
     4. Freeze writes during the copy by suspending the web service.
3. **Point the API at it:**
   1. In `render.yaml`, replace the `DATABASE_URL` entry's `fromDatabase:` block with `sync: false`, and delete the `databases:` section. Otherwise a Blueprint sync puts the Render URL back.
   2. On the `golden-duck-api` page, open **Environment** and set `DATABASE_URL` to the new URL. Saving it redeploys the service.
4. **Check:** run go-live checklist items 2 and 3 (`/health`, `/daily`).

**Connection poolers** (for example Supabase or Neon pooled URLs) are fine. The app opens a short-lived connection per request and uses only transaction-level advisory locks (`pg_advisory_xact_lock`), which work in transaction pooling mode.

`REDIS_URL` can be swapped the same way, to any Redis-compatible service. Only rate-limit counters live there, and if Redis is unreachable, rate limiting fails open.

## Answer tiers: how they are built and changed

Points come from the answer's tier, fixed at submit: Single 40, Double 60, Boundary 80, Maximum 100, so a day of 7 scores 280 to 700 when every answer is valid (points in `backend\app\scoring.py`, `TIER_POINTS`; labels in `backend\app\tiers.py`, `TIER_LABELS`). Production only reads the tables; all tier work happens locally, then travels with the reference data.

- **Effective tier**, first that applies: `question_answers.tier_override` (one answer to one question, `scripts\set_tier.py`), then `player_tier_override` for the question's axis (`scripts\set_player_tier.py`), then the ranked tier in `player_tiers`.
- **Ranked tier:** players ranked per axis (batting, bowling, overall) by recency-weighted activity (`player_activity` + `player_season_activity`, last 3 completed seasons), cut at `TIER_CUTS`.
- **Rebuild after changing deliveries, cuts or overrides:** `backend\.venv\Scripts\python.exe scripts\assign_tiers.py`. It rewrites `player_tiers`, `answer_features` and `questions.expected_single_share` and prints odd cases (famous players in Maximum, flat questions).
- **Calibrate from real play:** `scripts\tier_report.py` against production (`$env:DATABASE_URL = $env:PROD_DB`), read-only.
- **Getting a change to a live database:** the import refuses once players exist, so a tier change after launch needs the same upsert script as new questions (see the next section). Every submission stores its `tier` and `tier_version`, so past points never change.

## Known gap: adding questions after launch

The import is for a new database only; it refuses once players exist. Each day uses 7 approved questions, so the bank lasts its size divided by 7 in days before repeats begin (about 54 days with the 377 approved at the time of writing) (the 90-day cooldown then relaxes). Adding new questions to a live database will need a separate upsert script, which hasn't been built yet.
