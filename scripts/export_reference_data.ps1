<#
Export the game's reference data from the LOCAL database (Docker container
goldenduck-db) to one SQL file for loading into production with
import_reference_data.ps1.

Usage (repo root, Windows PowerShell):
    powershell -ExecutionPolicy Bypass -File scripts\export_reference_data.ps1
    powershell -ExecutionPolicy Bypass -File scripts\export_reference_data.ps1 -IncludeDeliveries

Exported: players, aliases, matches, team_names, questions, question_answers,
player_activity (and deliveries only with -IncludeDeliveries).
Never exported: users, submissions, attempts, match_misses, answer_stats,
daily_sets, scored_days.

Notes
- Data only (no CREATE TABLE): production gets its schema from the numbered SQL files.
- pg_dump cannot filter rows, so the file holds every question; the import keeps
  only approved ones (question_answers of the others go with them).
- player_activity is refreshed from deliveries first (015_player_activity.sql).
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

Write-Host "Refreshing player_activity from deliveries..."
Get-Content (Join-Path $PSScriptRoot "015_player_activity.sql") -Raw |
    docker exec -i $Container psql -U app -d goldenduck -v ON_ERROR_STOP=1 -q
if ($LASTEXITCODE -ne 0) { throw "Refreshing player_activity failed. Is $Container running and is 015 applied?" }

$tables = @("players", "aliases", "matches", "team_names", "questions",
            "question_answers", "player_activity")
if ($IncludeDeliveries) {
    $tables += "deliveries"
    Write-Warning "Including deliveries: the file will be about 25 MB and the import takes longer."
}
$tableArgs = ($tables | ForEach-Object { "-t public.$_" }) -join " "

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
