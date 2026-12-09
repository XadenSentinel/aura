# Désinstalleur d'Aura : enlève tout ce que l'installeur et Aura ont créé.
#   - ferme Aura et remet la barre des tâches Windows
#   - supprime la tâche « Aura » du Planificateur et le raccourci du dossier Démarrage
#   - supprime les raccourcis du menu Démarrer et le dossier %LOCALAPPDATA%\Aura
# Python et ses modules restent installés (d'autres programmes peuvent s'en servir).

$Host.UI.RawUI.WindowTitle = "Désinstallation d'Aura"
$cible = Join-Path $env:LOCALAPPDATA "Aura"
$menu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"

Write-Host ""
Write-Host "   ✦  A U R A   —   désinstallation" -ForegroundColor White
Write-Host ""
$r = Read-Host "   Enlever Aura de ce PC ? (o/n)"
if ($r -notmatch "^[oOyY]") { Write-Host "   Rien n'a été touché."; exit 0 }

# 1. Fermer Aura
$python = $null
Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*aura.py*" } |
    ForEach-Object {
        $python = $_.ExecutablePath
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
Start-Sleep -Milliseconds 1500

# 2. Remettre la barre des tâches comme avant (le « bouton panique » d'Aura)
$panique = Join-Path $cible "restaurer_barre.py"
if (Test-Path $panique) {
    if (-not $python) { $p = Get-Command python.exe -ErrorAction SilentlyContinue; if ($p) { $python = $p.Source } }
    if ($python) {
        $py = $python -replace "pythonw\.exe$", "python.exe"
        & $py $panique | Out-Null
    }
}
Write-Host "   OK  Aura fermé, barre des tâches remise" -ForegroundColor Green

# 3. Lancement automatique
schtasks /delete /tn Aura /f 2>$null | Out-Null
Remove-Item (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Aura.lnk") -ErrorAction SilentlyContinue
Write-Host "   OK  Plus de lancement avec Windows" -ForegroundColor Green

# 4. Raccourcis et fichiers
Remove-Item (Join-Path $menu "Aura.lnk") -ErrorAction SilentlyContinue
Remove-Item (Join-Path $menu "Désinstaller Aura.lnk") -ErrorAction SilentlyContinue
Set-Location $env:TEMP
Remove-Item $cible -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "   OK  Fichiers supprimés" -ForegroundColor Green
Write-Host ""
Write-Host "   Aura est désinstallé. À bientôt ✦" -ForegroundColor White
Write-Host ""
Read-Host "   Appuie sur Entrée pour fermer"
