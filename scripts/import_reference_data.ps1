<#
Load the file written by export_reference_data.ps1 into a NEW production database
whose schema was created with the numbered SQL files (001 ... 020, see docs\DEPLOY.md).

Usage (repo root, Windows PowerShell):
    powershell -ExecutionPolicy Bypass -File scripts\import_reference_data.ps1 -DatabaseUrl "<external database URL>"

Runs psql inside the local goldenduck-db container, so no local Postgres install is
needed; the container must be running and able to reach the internet.

All in one transaction:
  1. refuses if the target already has users or submissions (live data),
  2. empties the reference tables (and anything built on them, e.g. daily_sets that
     a first start made from the seed questions in 005/006),
  3. loads the file,
  4. deletes questions that are not approved (their answers and answer_features
     go with them).
The tier tables (player_tiers, player_tier_override, answer_features) come from the
file, so the seed rows of 020 are replaced by the local copy.
If any step fails, nothing changes.
#>
param(
    [Parameter(Mandatory = $true)][string]$DatabaseUrl,
    [string]$File = "data\reference.sql",
    [string]$Container = "goldenduck-db"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$filePath = if ([IO.Path]::IsPathRooted($File)) { $File } else { Join-Path $root $File }
if (-not (Test-Path $filePath)) { throw "No $filePath. Run scripts\export_reference_data.ps1 first." }

# pg_dump's file sets an empty search_path, so these name the schema explicitly.
$pre = @'
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.users) OR EXISTS (SELECT 1 FROM public.submissions) THEN
        RAISE EXCEPTION 'Refusing to import: this database already has players. The import replaces the reference tables and is only for a new database.';
    END IF;
END $$;
TRUNCATE public.players, public.aliases, public.matches, public.deliveries,
         public.team_names, public.questions, public.question_answers,
         public.player_activity, public.player_season_activity,
         public.player_tiers, public.player_tier_override, public.answer_features CASCADE;
'@
$post = @'
DELETE FROM public.questions WHERE status <> 'approved';
SELECT (SELECT COUNT(*) FROM public.players)          AS players,
       (SELECT COUNT(*) FROM public.aliases)          AS aliases,
       (SELECT COUNT(*) FROM public.matches)          AS matches,
       (SELECT COUNT(*) FROM public.deliveries)       AS deliveries,
       (SELECT COUNT(*) FROM public.team_names)       AS team_names,
       (SELECT COUNT(*) FROM public.questions)        AS approved_questions,
       (SELECT COUNT(*) FROM public.question_answers) AS question_answers,
       (SELECT COUNT(*) FROM public.player_activity)  AS player_activity,
       (SELECT COUNT(*) FROM public.player_season_activity) AS player_season_activity,
       (SELECT COUNT(*) FROM public.player_tiers)     AS player_tiers,
       (SELECT COUNT(*) FROM public.player_tier_override) AS player_tier_override,
       (SELECT COUNT(*) FROM public.answer_features)  AS answer_features,
       (SELECT COUNT(*) FROM public.questions WHERE axis IS NULL) AS questions_without_axis;
'@
$tmp = Join-Path ([IO.Path]::GetTempPath()) "gd_import"
New-Item -ItemType Directory -Force $tmp | Out-Null
$enc = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText((Join-Path $tmp "pre.sql"), $pre, $enc)
[IO.File]::WriteAllText((Join-Path $tmp "post.sql"), $post, $enc)

docker cp (Join-Path $tmp "pre.sql") "${Container}:/tmp/gd_pre.sql"
docker cp (Join-Path $tmp "post.sql") "${Container}:/tmp/gd_post.sql"
docker cp $filePath "${Container}:/tmp/gd_reference.sql"
if ($LASTEXITCODE -ne 0) { throw "Copying files into $Container failed. Is it running?" }

Write-Host "Importing $filePath ..."
docker exec -e PGOPTIONS="-c client_min_messages=warning" $Container psql $DatabaseUrl -v ON_ERROR_STOP=1 --single-transaction -q `
    -f /tmp/gd_pre.sql -f /tmp/gd_reference.sql -f /tmp/gd_post.sql
$code = $LASTEXITCODE
docker exec $Container rm -f /tmp/gd_pre.sql /tmp/gd_post.sql /tmp/gd_reference.sql | Out-Null
if ($code -ne 0) { throw "Import failed; nothing was changed (single transaction)." }
Write-Host "Import done. Restart the API (or redeploy) so it reloads players and aliases."
