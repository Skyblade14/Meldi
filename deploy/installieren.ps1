# Meldi unter Windows installieren, aktualisieren oder auf die vorige Version zurueckstellen.
#   installieren.cmd                  installiert oder aktualisiert nach C:\Meldi
#   installieren.cmd -Zurueck         stellt die vorige Version wieder her
# Weitere Schalter: -Ziel <Ordner>, -Still (keine Rueckfragen).
# Der Installer laedt kein Sprachmodell. Das laedt das Startfenster auf Klick (meldi modell laden).
#
# Nur PowerShell 5.1 und nur ASCII in dieser Datei: PowerShell 5.1 liest Skripte ohne BOM als ANSI.
param(
    [string]$Ziel = "C:\Meldi",
    [switch]$Zurueck,
    [switch]$Still
)
$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

$Ziel = [IO.Path]::GetFullPath($Ziel)
$quelle = Split-Path -Parent $PSScriptRoot
$versionen = Join-Path $Ziel "versionen"
$aktiv = Join-Path $Ziel "aktiv"
$data = Join-Path $Ziel "data"
$einsaetze = Join-Path $data "einsaetze"
$sicherung = Join-Path $data "sicherung"
$vorigeDatei = Join-Path $Ziel "vorige-version.txt"
$marker = ".installiert"
$behalten = 3

function Meldung([string]$Text) {
    Write-Host $Text -ForegroundColor Green
}

function Lies-Version([string]$Ordner) {
    $datei = Join-Path $Ordner "VERSION"
    if (Test-Path -LiteralPath $datei) {
        return (Get-Content -LiteralPath $datei -Raw).Trim()
    }
    return $null
}

function Eingestellter-Port {
    # Wie lese_einstellungen und _port in backend/app/starter: Alles Unbrauchbare ergibt die Vorgabe.
    $datei = Join-Path $data "einstellungen.json"
    if (Test-Path -LiteralPath $datei) {
        try {
            $inhalt = Get-Content -LiteralPath $datei -Raw -Encoding UTF8 | ConvertFrom-Json
            $eintrag = $inhalt.PSObject.Properties["port"]
            if ($null -ne $eintrag) {
                $wert = $eintrag.Value
                if (($wert -is [int] -or $wert -is [long]) -and $wert -ge 1 -and $wert -le 65535) {
                    return [int]$wert
                }
            }
        } catch {
            # Kaputtes JSON: Meldi nimmt dann auch die Vorgabe.
        }
    }
    return 8000
}

function Pruefe-Nicht-Laufend {
    # Die Prozesse fallen auch auf, wenn der Port nach dem Start geaendert wurde.
    $wurzel = $Ziel.TrimEnd("\") + "\"
    foreach ($prozess in Get-Process) {
        $programm = $prozess.Path
        if ($programm -and $programm.StartsWith($wurzel, [StringComparison]::OrdinalIgnoreCase)) {
            throw "Meldi laeuft noch ($($prozess.ProcessName), PID $($prozess.Id)). Bitte zuerst das Startfenster schliessen."
        }
    }
    # Der Port deckt Prozesse anderer Benutzer ab, deren Pfad nicht lesbar ist.
    $port = Eingestellter-Port
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
        throw "Meldi laeuft noch (Port $port belegt). Bitte zuerst das Startfenster schliessen."
    }
}

function Starte-Programm([string]$Programm, [string[]]$Argumente, [string]$Ordner) {
    # uv schreibt den Fortschritt auf stderr. Mit "Stop" kann PowerShell 5.1 das als Fehler werten.
    $vorher = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    Push-Location -LiteralPath $Ordner
    try {
        & $Programm @Argumente
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
        $ErrorActionPreference = $vorher
    }
    if ($code -ne 0) {
        throw "$Programm endete mit Code $code"
    }
}

function Setze-Aktiv([string]$Ordner) {
    if (Test-Path -LiteralPath $aktiv) {
        # Nicht Remove-Item: PowerShell 5.1 kann dabei in das Ziel der Junction hineinloeschen.
        [IO.Directory]::Delete($aktiv, $false)
    }
    New-Item -ItemType Junction -Path $aktiv -Target $Ordner | Out-Null
}

function Installiere-Abhaengigkeiten([string]$Ordner) {
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Ziel "python"
    $env:UV_CACHE_DIR = Join-Path $Ziel "uv-cache"
    $env:VIRTUAL_ENV = $null
    $env:UV_PYTHON = $null
    # --no-build: Auf dem ELW-Rechner wird nichts kompiliert, es kommen nur die Dateien mit den Hashes aus uv.lock.
    # --extra cohere immer: Jede Version hat ihr eigenes venv, und alle Sprachmodelle sollen ohne weiteren Schritt waehlbar sein.
    # --no-install-project: Die App laeuft aus dem Quellordner, sonst muesste uv ein Build-Werkzeug nachladen.
    $argumente = @("sync", "--frozen", "--no-dev", "--extra", "cohere", "--no-install-project", "--no-build", "--managed-python")
    Starte-Programm (Join-Path $Ordner "deploy\bin\uv.exe") $argumente (Join-Path $Ordner "backend")
}

function Schreibe-Einstellungen([string]$Ordner) {
    # Der Datenordner liegt ausserhalb der Versionen, sonst waeren die Einsaetze nach einem Update weg.
    # Schraegstriche und einfache Anfuehrungszeichen, damit die .env-Datei keine Backslash-Folgen auswertet.
    $pfad = $data.Replace("\", "/")
    [IO.File]::WriteAllText((Join-Path $Ordner "backend\.env"), "MELDI_DATA_DIR='$pfad'`r`n")
}

function Pruefe-VcRuntime {
    # torch (Spracherkennung mit Cohere) braucht die Visual-C++-Runtime. Fehlt sie, scheitert "import torch" mit WinError 126
    # und der Server startet ohne Spracherkennung. Wir weisen nur darauf hin: nichts herunterladen, nicht abbrechen.
    $system = Join-Path $env:SystemRoot "System32"
    $dateien = (Test-Path -LiteralPath (Join-Path $system "vcruntime140.dll")) -and (Test-Path -LiteralPath (Join-Path $system "msvcp140.dll"))
    $schluessel = Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" -ErrorAction SilentlyContinue
    $eingetragen = $null -ne $schluessel -and $schluessel.PSObject.Properties.Name -contains "Installed" -and $schluessel.Installed -eq 1
    if ($dateien -or $eingetragen) {
        return
    }
    Meldung "ACHTUNG: Die Microsoft Visual C++ Runtime (x64) fehlt."
    Meldung "Ohne sie kann das Sprachmodell nicht geladen werden (Meldung: Modell konnte nicht geladen werden, WinError 126)."
    Meldung "Bitte 'Microsoft Visual C++ Redistributable x64' von Microsoft installieren, dann Meldi neu starten."
    Meldung "Die Installation von Meldi wird fortgesetzt."
}

function Sichere-Einsaetze([string]$Version) {
    if (-not (Test-Path -LiteralPath $einsaetze)) {
        return
    }
    $zielOrdner = Join-Path (Join-Path $sicherung $Version) "einsaetze"
    if (Test-Path -LiteralPath $zielOrdner) {
        Remove-Item -LiteralPath $zielOrdner -Recurse -Force
    }
    # Vorlaeufige Uploads wurden nie abgesendet und muessen spurlos verschwinden, also nicht mitsichern.
    Get-ChildItem -LiteralPath $einsaetze -Recurse -File |
        Where-Object { $_.FullName -notmatch '\\vorlaeufig\\' } |
        ForEach-Object {
            $relativ = $_.FullName.Substring($einsaetze.Length + 1)
            $kopie = Join-Path $zielOrdner $relativ
            [IO.Directory]::CreateDirectory((Split-Path -Parent $kopie)) | Out-Null
            Copy-Item -LiteralPath $_.FullName -Destination $kopie
        }
}

function Lege-Verknuepfung-An {
    $backend = Join-Path $aktiv "backend"
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Meldi.lnk"))
    $link.TargetPath = Join-Path $backend ".venv\Scripts\pythonw.exe"
    $link.Arguments = '-c "from app.starter import main; main()"'
    $link.WorkingDirectory = $backend
    $link.Description = "Meldi Startfenster"
    $link.Save()
}

function Raeume-Auf {
    $aktuell = Lies-Version $aktiv
    $Vorige = ""
    if (Test-Path -LiteralPath $vorigeDatei) {
        $Vorige = (Get-Content -LiteralPath $vorigeDatei -Raw).Trim()
    }
    Get-ChildItem -LiteralPath $versionen -Directory |
        Sort-Object CreationTime -Descending |
        Select-Object -Skip $behalten |
        Where-Object { $_.Name -ne $aktuell -and $_.Name -ne $Vorige } |
        ForEach-Object {
            Remove-Item -LiteralPath $_.FullName -Recurse -Force
            $alt = Join-Path $sicherung $_.Name
            if (Test-Path -LiteralPath $alt) {
                Remove-Item -LiteralPath $alt -Recurse -Force
            }
        }
}

function Installieren {
    $version = Lies-Version $quelle
    if (-not $version) {
        throw "Keine VERSION-Datei gefunden. Bitte das entpackte Release-Paket verwenden."
    }
    Pruefe-Nicht-Laufend
    $bisher = Lies-Version $aktiv
    $ordner = Join-Path $versionen $version
    $fertig = Join-Path $ordner $marker
    [IO.Directory]::CreateDirectory($versionen) | Out-Null

    if ($ordner -eq $quelle) {
        throw "Bitte aus dem entpackten Release-Paket starten, nicht aus dem installierten Ordner."
    }
    if ((Test-Path -LiteralPath $fertig) -and $version -ne $bisher) {
        throw "Version $version ist schon vorhanden. Zum Zurueckgehen -Zurueck verwenden, denn aeltere Software versteht neuere Datenbanken nicht."
    }

    if (-not (Test-Path -LiteralPath $fertig)) {
        # Reste eines abgebrochenen Versuchs entfernen. Die bisherige Version bleibt bis zur Umstellung unberuehrt.
        if (Test-Path -LiteralPath $ordner) {
            Remove-Item -LiteralPath $ordner -Recurse -Force
        }
        # Aus dem Internet geladene Dateien sperrt Windows sonst beim Start.
        Get-ChildItem -LiteralPath $quelle -Recurse -File | Unblock-File
        Meldung "Installiere Meldi $version nach $ordner ..."
        Copy-Item -LiteralPath $quelle -Destination $ordner -Recurse
        Schreibe-Einstellungen $ordner
        Installiere-Abhaengigkeiten $ordner
        Pruefe-VcRuntime
    }

    if ($bisher -and $bisher -ne $version) {
        # Seit dem Start sind Minuten vergangen, Meldi kann inzwischen wieder laufen.
        Pruefe-Nicht-Laufend
        Meldung "Sichere die Datenbanken von Version $bisher ..."
        Sichere-Einsaetze $bisher
        [IO.File]::WriteAllText($vorigeDatei, $bisher)
    }
    # Erst jetzt: Bricht die Pruefung oder die Sicherung ab, installiert der naechste Aufruf die Version neu,
    # statt sie als "schon vorhanden" abzulehnen.
    [IO.File]::WriteAllText($fertig, $version)
    Setze-Aktiv $ordner
    Lege-Verknuepfung-An
    Raeume-Auf
    Meldung "Meldi $version ist installiert. Start ueber die Verknuepfung Meldi auf dem Desktop."
}

function Schema-Stand([string]$Ordner) {
    $migrationen = Get-ChildItem -LiteralPath (Join-Path $Ordner "backend\alembic\versions") -Filter "*.py" |
        Sort-Object Name | ForEach-Object { $_.Name }
    return ($migrationen -join "|")
}

function Zurueckstellen {
    Pruefe-Nicht-Laufend
    if (-not (Test-Path -LiteralPath $vorigeDatei)) {
        throw "Es gibt keine vorige Version, zu der zurueckgestellt werden kann."
    }
    $version = (Get-Content -LiteralPath $vorigeDatei -Raw).Trim()
    $ordner = Join-Path $versionen $version
    if (-not (Test-Path -LiteralPath (Join-Path $ordner $marker))) {
        throw "Version $version ist nicht mehr vollstaendig vorhanden."
    }

    # Ohne Schema-Aenderung passt die Datenbank weiter, und nichts seit dem Update geht verloren.
    if ((Schema-Stand $ordner) -ne (Schema-Stand $aktiv) -and (Test-Path -LiteralPath $einsaetze)) {
        $gesichert = Join-Path (Join-Path $sicherung $version) "einsaetze"
        if (-not (Test-Path -LiteralPath $gesichert)) {
            throw "Fuer Version $version gibt es keine Datenbank-Sicherung."
        }
        if (-not $Still) {
            $antwort = Read-Host "Die Datenbanken gehen auf den Stand vor dem Update zurueck. Fortfahren? (j/n)"
            if ($antwort -notmatch '^[jJ]') {
                throw "Abgebrochen."
            }
        }
        $aufheben = Join-Path $sicherung ("vor-rueckweg-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
        Move-Item -LiteralPath $einsaetze -Destination $aufheben
        Copy-Item -LiteralPath $gesichert -Destination $einsaetze -Recurse
        Meldung "Der neuere Stand der Datenbanken liegt unter $aufheben."
    }

    Setze-Aktiv $ordner
    Remove-Item -LiteralPath $vorigeDatei
    Meldung "Meldi $version ist wieder aktiv."
}

try {
    if ($Zurueck) {
        Zurueckstellen
    } else {
        Installieren
    }
    exit 0
} catch {
    Write-Host "FEHLER: $_" -ForegroundColor Red
    exit 1
}
