<#
Export the game's reference data from the LOCAL database (Docker container
goldenduck-db) to one SQL file for loading into production with
import_reference_data.ps1.

Usage (repo root, Windows PowerShell):
    powershell -ExecutionPolicy Bypass -File scripts\export_reference_data.ps1
    powershell -ExecutionPolicy Bypass -File scripts\export_reference_data.ps1 -IncludeDeliveries

Exported: players, aliases, matches, team_names, questions, question_answers,
player_activity, player_season_activity, player_tiers, player_tier_override,
answer_features (and deliveries only with -IncludeDeliveries).
Never exported (player data): users, submissions, attempts, match_misses,
answer_stats, daily_sets, practice_sets, practice_set_questions.

Notes
- Data only (no CREATE TABLE): production gets its schema from the numbered SQL files.
- pg_dump cannot filter rows, so the file holds every question; the import keeps
  only approved ones (question_answers of the others go with them).
- player_activity and player_season_activity are refreshed from deliveries first
  (016_player_activity_split.sql, 018_season_activity.sql).
- player_tiers and answer_features are exported as they are: run
  scripts\assign_tiers.py first if deliveries, TIER_CUTS or overrides changed.
  questions carry axis and expected_single_share; question_answers carry tier_override.
- Size: about 0.9 MB without deliveries, about 25 MB with them (Dec 2026 data).
#>
param(
    [string]$Out = "data\reference.sql",
    [switch]$IncludeDeliveries,
    [string]$Container = "goldenduck-db"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$outPath = if ([IO.Path]::IsPathRooted($Out)) { $Out } else { Join-Path $root $Out }
New-Item -ItemType Directory -Force (Split-Path -Parent $outPath) | Out-Null

Write-Host "Refreshing player_activity and player_season_activity from deliveries..."
foreach ($f in "016_player_activity_split.sql", "018_season_activity.sql") {
    Get-Content (Join-Path $PSScriptRoot $f) -Raw |
        docker exec -i $Container psql -U app -d goldenduck -v ON_ERROR_STOP=1 -q
    if ($LASTEXITCODE -ne 0) { throw "Running $f failed. Is $Container running and are 001-020 applied?" }
}

$tables = @("players", "aliases", "matches", "team_names", "questions",
            "question_answers", "player_activity", "player_season_activity",
            "player_tiers", "player_tier_override", "answer_features")
if ($IncludeDeliveries) {
    $tables += "deliveries"
    Write-Warning "Including deliveries: the file will be about 25 MB and the import takes longer."
}
$tableArgs = ($tables | ForEach-Object { "-t public.$_" }) -join " "

$stale = docker exec $Container psql -U app -d goldenduck -tA -c "SELECT COUNT(*) FROM questions q WHERE q.status = 'approved' AND q.axis IS NOT NULL AND NOT EXISTS (SELECT 1 FROM answer_features f WHERE f.question_id = q.question_id)"
if ([int]$stale -gt 0) { Write-Warning "$stale approved question(s) have no answer_features. Run scripts\assign_tiers.py, then export again." }

Write-Host "Dumping: $($tables -join ', ')"
docker exec $Container sh -c "pg_dump -U app -d goldenduck --data-only $tableArgs -f /tmp/reference.sql"
if ($LASTEXITCODE -ne 0) { throw "pg_dump failed." }
docker cp "${Container}:/tmp/reference.sql" $outPath
if ($LASTEXITCODE -ne 0) { throw "Copying the dump out of the container failed." }
docker exec $Container rm -f /tmp/reference.sql | Out-Null

$mb = [math]::Round((Get-Item $outPath).Length / 1MB, 2)
Write-Host "Wrote $outPath ($mb MB)"
if ($mb -gt 10) {
    Write-Warning "Large dump ($mb MB). Free database plans have limited storage; deliveries are only needed for question generation, which stays local."
}
Write-Host "The data folder is git-ignored; do not commit this file."
