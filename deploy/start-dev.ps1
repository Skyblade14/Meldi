# Meldi lokal starten (Windows, Entwicklung/Test).
#   .\deploy\start-dev.ps1 -HostName 192.168.8.10
# Voraussetzungen: uv, Node.js, caddy.exe im PATH oder unter deploy\bin\.
param(
    [string]$HostName = "localhost",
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

$caddyCmd = Get-Command caddy -ErrorAction SilentlyContinue
$caddy = if ($caddyCmd) { $caddyCmd.Source } else { "$root\deploy\bin\caddy.exe" }
$env:MELDI_HOST = $HostName
# Wie im Startfenster: CA von Caddy im Datenordner, der Server liefert ihr Root-Zertifikat unter /zertifikat aus.
# Schrägstriche: Im Caddyfile würden Backslashes sonst als Escape-Zeichen gelesen.
if (-not $env:MELDI_CADDY_DIR) { $env:MELDI_CADDY_DIR = "$root\data\caddy".Replace("\", "/") }
if (-not $env:MELDI_CA_ROOT) { $env:MELDI_CA_ROOT = "$env:MELDI_CADDY_DIR/pki/authorities/local/root.crt" }
$caddyProc = Start-Process -FilePath $caddy -ArgumentList "run", "--config", "$root\deploy\Caddyfile" -PassThru -NoNewWindow

Write-Host ""
Push-Location "$root\backend"
uv run meldi zugang --adresse "https://$HostName"   # Links mit Zugangscode, nicht weitergeben
Pop-Location
Write-Host ""

try {
    Push-Location "$root\backend"
    uv run uvicorn --factory app.main:create_app --host 127.0.0.1 --port 8000
} finally {
    Pop-Location
    Stop-Process -Id $caddyProc.Id -ErrorAction SilentlyContinue
}
