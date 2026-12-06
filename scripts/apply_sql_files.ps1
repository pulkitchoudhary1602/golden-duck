<#
Apply the numbered SQL files, in order, to a database (normally a new production one).
Every file is safe to re-run (IF NOT EXISTS / ON CONFLICT DO NOTHING).

Usage (repo root, Windows PowerShell):
    powershell -ExecutionPolicy Bypass -File scripts\apply_sql_files.ps1 -DatabaseUrl "<external database URL>"
    powershell -ExecutionPolicy Bypass -File scripts\apply_sql_files.ps1      # local database

Runs psql inside the local goldenduck-db container (no local Postgres install needed).
Stops at the first file that fails.
#>
param(
    [string]$DatabaseUrl = "postgresql://app:app@localhost:5432/goldenduck",
    [string]$Container = "goldenduck-db"
)
$ErrorActionPreference = "Stop"

# The exact order. Keep in step with docs/DEPLOY.md when adding a file.
$files = @(
    "001_core_schema.sql",              # schema: players, matches
    "002_deliveries.sql",               # schema: deliveries (stays empty in production)
    "003_game_schema.sql",              # schema: questions, answers, aliases, daily sets, users, submissions, answer_stats
    "004_team_names.sql",               # schema + reference data (19 team names; reloaded by the import)
    "005_question_01.sql",              # reference data: seed question 1 (replaced by the import)
    "006_questions_02_07.sql",          # reference data: seed questions 2-7 (replaced by the import)
    "007_fullnames_misses.sql",         # schema: players.full_name, match_misses
    "008_attempts.sql",                 # schema: attempts
    "009_question_bank.sql",            # schema: question status/template/params/difficulty
    "010_fame.sql",                     # schema: questions.fame
    "011_player_tokens.sql",            # schema: users.token_hash, claimed_at
    "012_username_ci.sql",              # schema: case-insensitive unique usernames
    "013_final_scoring.sql",            # schema: submissions.final_points, scored_days
    "014_deliveries_batting_team.sql",  # schema: deliveries.batting_team
    "015_player_activity.sql",          # schema: player_activity (filled locally, imported in production)
    "016_player_activity_split.sql",    # schema: player_activity.batting/bowling (filled locally)
    "017_answer_tiers.sql",             # schema: player_tiers, questions.axis, tier_override, answer_features, submissions.tier
    "018_season_activity.sql",          # schema: player_season_activity (filled locally), activity_recent columns
    "019_tier_overrides.sql",           # schema: player_tier_override, questions.expected_single_share, answer_features.tier_source
    "020_player_tier_override_seed.sql", # reference data: reviewed player overrides (reloaded by the import)
    "021_drop_final_scoring.sql",       # schema: drops submissions.final_points and scored_days (points are final at submit)
    "022_practice.sql",                 # schema: questions.category, practice_sets, practice_set_questions, mode on submissions/attempts
    "023_match_stage_miss_mode.sql",    # schema: matches.stage (filled by load_matches.py), match_misses.mode
    "024_retired_player_overrides.sql", # reference data: 8 iconic retired players' tier overrides (reloaded by the import)
    "025_retired_player_overrides_2.sql" # reference data: 8 more retired players (11 overrides) + notes for 024's rows
)

foreach ($f in $files) {
    $path = Join-Path $PSScriptRoot $f
    Write-Host "== $f"
    docker cp $path "${Container}:/tmp/gd_apply.sql"
    if ($LASTEXITCODE -ne 0) { throw "Copying $f into $Container failed. Is it running?" }
    docker exec -e PGOPTIONS="-c client_min_messages=warning" $Container `
        psql $DatabaseUrl -v ON_ERROR_STOP=1 -q -f /tmp/gd_apply.sql
    if ($LASTEXITCODE -ne 0) { throw "$f failed; later files were not applied." }
}
docker exec $Container rm -f /tmp/gd_apply.sql | Out-Null
Write-Host "All $($files.Count) files applied."
