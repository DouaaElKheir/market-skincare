# =====================================================================
# Test de charge : scalabilité horizontale et résistance à la panne du service Commandes.
# Lancer depuis le dossier du projet (PowerShell) :
#   powershell -ExecutionPolicy Bypass -File scripts\test_charge.ps1
# Durée : ~4 minutes. Outil : k6 (image Docker grafana/k6, téléchargée au premier lancement).
#   1. 1 instance du service Commandes      -> débit et latence de référence
#   2. 2 instances derrière Traefik         -> le débit doit augmenter
#   3. 2 instances, l'une est ARRÊTÉE en pleine charge -> Traefik la retire, les erreurs restent proches de 0
# =====================================================================
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
New-Item -ItemType Directory -Force docs\mesures | Out-Null
$vus = 30
$pw = ((Get-Content .env | Where-Object { $_ -match '^DEMO_PASSWORD=' }) -replace '^DEMO_PASSWORD=', '').Trim()
$net = docker inspect market-gateway -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{end}}'
$scripts = (Resolve-Path scripts\charge).Path

Write-Host "Préparation : 2e instance du service Commandes, rechargement de Traefik et Prometheus..." -ForegroundColor Magenta
docker compose up -d --build orders-service orders-service-2 | Out-Null
docker compose up -d gateway prometheus | Out-Null
docker compose restart gateway prometheus | Out-Null
Start-Sleep -Seconds 20

function Run-K6($label, $duration) {
    $out = docker run --rm --network $net -v "${scripts}:/scripts:ro" grafana/k6:latest run --quiet `
        -e DEMO_PASSWORD=$pw -e VUS=$vus -e DURATION=$duration -e LABEL=$label /scripts/orders.js 2>$null
    $line = $out | Where-Object { $_ -like 'RESULTAT *' } | Select-Object -Last 1
    if (-not $line) { Write-Host "  échec du test « $label » :" -ForegroundColor Red; $out | Select-Object -Last 15 | ForEach-Object { Write-Host "  $_" }; return $null }
    $r = $line.Substring(9) | ConvertFrom-Json
    Write-Host ("  {0,-42} {1,7} req/s   p50 {2,6} ms   p95 {3,6} ms   erreurs {4} %" -f $r.label, $r.requetes_par_s, $r.p50_ms, $r.p95_ms, $r.erreurs_pct)
    return $r
}

Write-Host "`nÉchauffement (10 s)..." -ForegroundColor Magenta
Run-K6 "echauffement" "10s" | Out-Null

Write-Host "`n[1/3] 1 instance" -ForegroundColor Magenta
docker stop market-orders-2 | Out-Null
Start-Sleep -Seconds 10                                  # Traefik retire l'instance arrêtée (contrôle de santé toutes les 3 s)
$r1 = Run-K6 "1 instance" "40s"

Write-Host "`n[2/3] 2 instances" -ForegroundColor Magenta
docker start market-orders-2 | Out-Null
Start-Sleep -Seconds 20                                  # démarrage + réintégration par Traefik
$r2 = Run-K6 "2 instances" "40s"

Write-Host "`n[3/3] 2 instances, l'une est arrêtée après 15 s de charge" -ForegroundColor Magenta
$job = Start-Job { Start-Sleep -Seconds 15; docker stop market-orders-2 | Out-Null }
$r3 = Run-K6 "2 instances, panne d'une instance a 15 s" "40s"
Wait-Job $job | Out-Null; Remove-Job $job
docker start market-orders-2 | Out-Null

$rows = @($r1, $r2, $r3) | Where-Object { $_ }
$txt = @("=== Test de charge : service Commandes (GET /orders, $vus utilisateurs virtuels sans pause, 40 s) ===",
         "scénario | requêtes/s | p50 (ms) | p95 (ms) | erreurs (%) | requêtes")
$rows | ForEach-Object { $txt += "{0} | {1} | {2} | {3} | {4} | {5}" -f $_.label, $_.requetes_par_s, $_.p50_ms, $_.p95_ms, $_.erreurs_pct, $_.requetes }
if ($r1 -and $r2 -and $r1.requetes_par_s -gt 0) { $txt += ("gain de débit 1 -> 2 instances : x{0:N2}" -f ($r2.requetes_par_s / $r1.requetes_par_s)) }
$txt | Out-File -Encoding utf8 docs\mesures\charge.txt
Write-Host ""; $txt | ForEach-Object { Write-Host $_ }
Write-Host "`nRésultats : docs\mesures\charge.txt" -ForegroundColor Green
