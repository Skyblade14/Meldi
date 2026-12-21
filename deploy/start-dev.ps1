# Meldi lokal starten (Windows, Entwicklung/Test), nur HTTP auf http://localhost:8000.
# Mikrofon geht im Browser nur ueber localhost oder HTTPS. Fuer den Handytest im WLAN siehe deploy/start-lan-test.sh.
# Voraussetzungen: uv, Node.js.
param(
    [switch]$SkipBuild
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

if (-not $SkipBuild) {
    Push-Location "$root\frontend"
    if (-not (Test-Path node_modules)) { npm ci }
    npm run build
    Pop-Location
}

Push-Location "$root\backend"
uv sync
uv run meldi demo   # legt Übungseinsatz + Demo-Benutzer an, falls nicht vorhanden
Pop-Location

Write-Host ""
Push-Location "$root\backend"
uv run meldi zugang --adresse "http://localhost:8000"   # Links mit Zugangscode, nicht weitergeben
Pop-Location
Write-Host ""

try {
    Push-Location "$root\backend"
    $env:MELDI_COOKIE_SECURE = "false"
    uv run uvicorn --factory app.main:create_app --host 127.0.0.1 --port 8000
} finally {
    Pop-Location
}
