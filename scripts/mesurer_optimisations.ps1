# =====================================================================
# Mesure AVANT / APRÈS de toutes les optimisations et enregistre les résultats dans docs/mesures/.
# Lancer depuis le dossier du projet (PowerShell) :
#   powershell -ExecutionPolicy Bypass -File scripts\mesurer_optimisations.ps1
# Durée : 10 à 15 minutes (surtout la partie Data Lake). Les services doivent tourner (docker compose up -d).
# =====================================================================
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8      # accents corrects dans la sortie de Docker
New-Item -ItemType Directory -Force docs\mesures | Out-Null

function Save($name, $lines) {
    $lines | Out-File -Encoding utf8 "docs\mesures\$name.txt"
    $lines | ForEach-Object { Write-Host $_ }
}

Write-Host "`n[1/3] PostgreSQL : index et partitionnement (1 min)..." -ForegroundColor Magenta
docker cp db/perf/04_optimisations.sql market-postgres:/tmp/opt.sql | Out-Null
Save "postgres" (docker exec market-postgres sh -c 'psql -q -U $POSTGRES_USER -d $POSTGRES_DB -f /tmp/opt.sql')

Write-Host "`n[2/3] MongoDB : index du catalogue (30 s)..." -ForegroundColor Magenta
docker cp db/perf/05_mongo_index.js market-mongo:/tmp/m.js | Out-Null
Save "mongodb" (docker exec market-mongo sh -c 'mongosh --quiet -u $MONGO_INITDB_ROOT_USERNAME -p $MONGO_INITDB_ROOT_PASSWORD --authenticationDatabase admin /tmp/m.js')

Write-Host "`n[3/3] Data Lake : compaction Delta de raw/kafka/events (5 à 10 min)..." -ForegroundColor Magenta
Write-Host "      Le flux et le pipeline du lac sont mis en pause : un seul programme doit écrire dans la table."
docker compose build lakehouse | Out-Null
docker compose stop lake-stream lake-pipeline | Out-Null
Start-Sleep -Seconds 95                                        # le dernier micro-lot doit être vieux de plus de 90 s
$lake = docker compose run --rm lakehouse python -m lake.compaction | Where-Object { $_ -notmatch "WARN|SLF4J|Ivy|:: |artifact|resolving|confs|found |downloading|^\s*\||^\s*-{5,}" }
Save "datalake" $lake
Write-Host "      Redémarrage du flux et du pipeline (avec la compaction automatique et le garde-fou)..."
docker compose up -d lake-stream lake-pipeline | Out-Null

Write-Host "`nTerminé. Résultats : docs\mesures\postgres.txt, mongodb.txt, datalake.txt" -ForegroundColor Green
