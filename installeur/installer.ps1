# Installeur d'Aura : interface en marbre par-dessus Windows 11
# Ce que fait ce script, dans l'ordre :
#   1. Vérifie que Python 3 est là (sinon l'installe avec winget, juste pour toi, sans droits admin)
#   2. Copie Aura dans %LOCALAPPDATA%\Aura (tes réglages sont gardés si Aura était déjà installé)
#   3. Installe les modules Python nécessaires (PySide6, psutil, winrt)
#   4. Crée les raccourcis « Aura » et « Désinstaller Aura » dans le menu Démarrer
#   5. Lance Aura (qui se lancera ensuite tout seul avec Windows)
# Rien n'est écrit dans le registre. Pour tout enlever : « Désinstaller Aura ».

$ErrorActionPreference = "Stop"
$Host.UI.RawUI.WindowTitle = "Installation d'Aura"
$source = Join-Path $PSScriptRoot "aura"
# zip « Code > Download ZIP » de GitHub : les fichiers d'Aura sont juste au-dessus du dossier installeur
if (-not (Test-Path (Join-Path $source "aura.py")) -and (Test-Path (Join-Path $PSScriptRoot "..\aura.py"))) {
    $source = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
}
$cible = Join-Path $env:LOCALAPPDATA "Aura"
$menu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"

function Etape($texte) { Write-Host ""; Write-Host "  >> $texte" -ForegroundColor White }
function Ok($texte) { Write-Host "     OK  $texte" -ForegroundColor Green }
function Info($texte) { Write-Host "     $texte" -ForegroundColor Gray }
function Stop-Erreur($texte) {
    Write-Host ""; Write-Host "  !! $texte" -ForegroundColor Red; Write-Host ""
    exit 1
}

Write-Host ""
Write-Host "   ✦  A U R A   —   installation" -ForegroundColor White
Write-Host "   Ton Windows, en marbre." -ForegroundColor DarkGray

if (-not (Test-Path (Join-Path $source "aura.py"))) {
    Stop-Erreur "Le dossier 'aura' est introuvable à côté de ce fichier. Dézippe TOUT le zip avant de lancer l'installation."
}

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if ($admin) {
    Info "Tu as lancé l'installation en administrateur : pas besoin, mais ça marche quand même."
}

# ------------------------------------------------------------------ 1. Python
Etape "Recherche de Python 3"
function Trouver-Python {
    $candidats = @()
    foreach ($v in "313", "312", "311", "310") {
        $candidats += Join-Path $env:LOCALAPPDATA "Programs\Python\Python$v\python.exe"
        $candidats += Join-Path $env:ProgramFiles "Python$v\python.exe"
    }
    foreach ($c in $candidats) { if (Test-Path $c) { return $c } }
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        try { $chemin = (& py -3 -c "import sys; print(sys.executable)") 2>$null; if ($chemin -and (Test-Path $chemin)) { return $chemin } } catch {}
    }
    $p = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($p -and $p.Source -notlike "*WindowsApps*") { return $p.Source }   # WindowsApps = faux python du Store
    return $null
}
$python = Trouver-Python
if (-not $python) {
    Info "Python n'est pas installé : je l'installe (2-3 minutes)…"
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        Stop-Erreur "winget est introuvable. Installe Python 3.12 depuis https://www.python.org/downloads/ (coche 'Add python.exe to PATH'), puis relance l'installation."
    }
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
    $python = Trouver-Python
    if (-not $python) { Stop-Erreur "L'installation de Python a échoué. Installe Python 3.12 depuis python.org puis relance." }
}
$version = & $python -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ([version]$version -lt [version]"3.10") { Stop-Erreur "Python $version est trop vieux : il faut Python 3.10 ou plus récent." }
Ok "Python $version"
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = $python }

$requirements = Join-Path $PSScriptRoot "requirements.txt"
if (-not (Test-Path $requirements)) { $requirements = Join-Path $source "requirements.txt" }

# ------------------------------------------------------------------ 2. Fichiers
Etape "Copie d'Aura dans $cible"
# Aura déjà lancé ? On le ferme proprement (la barre Windows revient) avant de remplacer les fichiers.
Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*$cible\aura.py*" } |
    ForEach-Object { Info "Aura tourne déjà : je le ferme."; Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
New-Item -ItemType Directory -Force -Path $cible | Out-Null
$garder = @("config.json", "tableau.json", "volets.json", "ile.json", "remote.json", "stats_jeux.json", "discord.json")
Get-ChildItem $source -File | ForEach-Object {
    $dest = Join-Path $cible $_.Name
    if (($garder -contains $_.Name) -and (Test-Path $dest)) { Info "$($_.Name) gardé (tes réglages)"; return }
    Copy-Item $_.FullName $dest -Force
}
Copy-Item (Join-Path $PSScriptRoot "desinstaller.ps1") $cible -Force
Get-ChildItem $cible -File | Unblock-File -ErrorAction SilentlyContinue      # fichiers téléchargés : Windows les bloque sinon
Ok "Fichiers copiés"

# ------------------------------------------------------------------ 3. Modules Python
Etape "Installation des modules Python (PySide6, psutil, winrt) — peut prendre 1-2 minutes"
& $python -m pip install --user --upgrade --disable-pip-version-check -q -r $requirements
if ($LASTEXITCODE -ne 0) { Stop-Erreur "pip a échoué. Vérifie ta connexion Internet puis relance l'installation." }
Ok "Modules installés"

# ------------------------------------------------------------------ 4. Raccourcis
Etape "Raccourcis du menu Démarrer"
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut((Join-Path $menu "Aura.lnk"))
$lnk.TargetPath = $pythonw
$lnk.Arguments = "`"$cible\aura.py`""
$lnk.WorkingDirectory = $cible
$lnk.Description = "Aura : ton Windows, en marbre"
$lnk.Save()
$lnk = $shell.CreateShortcut((Join-Path $menu "Désinstaller Aura.lnk"))
$lnk.TargetPath = "powershell.exe"
$lnk.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$cible\desinstaller.ps1`""
$lnk.WorkingDirectory = $cible
$lnk.Save()
Ok "« Aura » et « Désinstaller Aura » ajoutés au menu Démarrer"

# ------------------------------------------------------------------ 5. Lancement
Etape "Lancement d'Aura"
if ($admin) {
    # lancé via l'Explorateur = sans droits admin (sinon le glisser-déposer vers Aura serait bloqué)
    Start-Process explorer.exe -ArgumentList "`"$(Join-Path $menu 'Aura.lnk')`""
} else {
    Start-Process $pythonw -ArgumentList "`"$cible\aura.py`"" -WorkingDirectory $cible
}
Ok "Aura démarre (il se lancera tout seul avec Windows)"

Write-Host ""
Write-Host "   C'est installé ✦" -ForegroundColor White
Write-Host "   • Clic droit sur le dock → « Réglages d'Aura » pour tout personnaliser" -ForegroundColor Gray
Write-Host "   • Clic droit sur le dock → « Quitter Aura » remet la barre Windows" -ForegroundColor Gray
Write-Host "   • Pour tout enlever : menu Démarrer → « Désinstaller Aura »" -ForegroundColor Gray
Write-Host ""
