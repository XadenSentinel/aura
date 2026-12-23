# -*- coding: utf-8 -*-
"""
tableau_de_bord.py — L'écran d'accueil d'Aura : il REMPLACE le bureau Windows, en permanence.

  • Il est toujours là, sous toutes tes fenêtres (comme le fond d'écran), sur l'écran principal
    (réglage "accueil_tous_les_ecrans": true pour l'avoir sur chaque écran).
  • Win + D → toutes les fenêtres se réduisent et l'accueil apparaît ; Win + D encore → elles reviennent.
  • Win + Q, ou le bouton grille du dock → pareil, et la recherche est prête à taper.

Dedans, 3 colonnes :
  • Gauche : l'heure, puis un rectangle par catégorie d'applis (clic = afficher cette catégorie).
  • Milieu : recherche web (s'ouvre dans Edge), recherche d'applis, puis la grille d'applis.
  • Droite : performances (processeur, mémoire, carte graphique, réseau, disque) et le gestionnaire
    de tâches maison (clic sur une ligne → Fermer / Forcer). Voir surveillance.py.
  • Clic sur une appli → elle se lance. Glisse une appli sur un rectangle → elle change de catégorie.
  • Clic droit sur une appli → Ouvrir, Épingler au dock, Favoris du volet, Déplacer vers…, Masquer.
  • Clic droit sur un onglet → Renommer, Décaler, Supprimer. Bouton « + » au bout des onglets.
  • Les petits outils Windows (désinstalleurs, « À propos », outils d'admin…) sont cachés,
    mais la recherche les trouve quand même.

Le rangement est enregistré dans tableau.json. Rien n'est modifié dans Windows : tes icônes
de bureau sont toujours là, juste derrière. Quitter Aura = ton bureau normal revient.
"""

import base64
import ctypes
import json
import logging
import os
import re
import subprocess
import threading
import time
import urllib.parse

from PySide6.QtCore import (QEasingCurve, QObject, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal)
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QIcon, QLinearGradient, QPainter,
                           QPainterPath, QPen, QImageReader, QPixmap, QRadialGradient, QRegion)
from PySide6.QtWidgets import QApplication, QInputDialog, QLineEdit, QMenu, QWidget

import theme
from menus import MenuMarbre
import windows_api as wa
from dock import charger_icone, JOURS, MOIS
from lanceur import STYLE_MENU, lire_applis
import accueil_plus

log = logging.getLogger("aura")
DOSSIER = os.path.dirname(os.path.abspath(__file__))
FICHIER_TABLEAU = os.path.join(DOSSIER, "tableau.json")

BLANC = theme.encre_douce(240)
GRIS = theme.gris(150)
GRIS_PALE = theme.gris(80)


def police(px, gras=False, fin=False):
    f = QFont()
    f.setFamilies(["Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI"])
    f.setPixelSize(int(px))
    f.setWeight(QFont.Weight.DemiBold if gras else (QFont.Weight.Light if fin else QFont.Weight.Normal))
    return f


# ==========================================================================
# 1. Rangement automatique : des mots-clés → une catégorie
# ==========================================================================
CATEGORIES_DEFAUT = [
    ("jeux", "Jeux"),
    ("internet", "Internet"),
    ("discussion", "Discussion"),
    ("creation", "Création & stream"),
    ("multimedia", "Musique & vidéo"),
    ("atelier", "Atelier & automatisme"),
    ("dev", "Développement & IA"),
    ("bureau", "Bureautique"),
    ("outils", "Outils & matériel"),
    ("systeme", "Système"),
    ("autres", "Autres"),
]

MOTS_CLES = {
    "jeux": ["steam", "epic games", "riot", "valorant", "league of legends", "battle.net", "ubisoft", "uplay",
             "ea app", "origin", "gog galaxy", "minecraft", "fortnite", "rockstar", "xbox", "playnite",
             "heroic", "curseforge", "overwolf", "faceit", "lunar client", "roblox", "genshin", "hoyoplay",
             "warframe", "wargaming", "launcher", "trackmania", "rocket league", "counter-strike", "apex"],
    "internet": ["chrome", "firefox", "edge", "brave", "opera", "vivaldi", "arc", "tor browser", "navigateur",
                 "zen browser", "librewolf", "qbittorrent", "utorrent", "jdownloader", "filezilla"],
    "discussion": ["discord", "whatsapp", "telegram", "teams", "slack", "signal", "messenger", "zoom", "skype",
                   "teamspeak", "mumble", "guilded", "element"],
    "creation": ["obs", "streamlabs", "photoshop", "premiere", "after effects", "davinci", "resolve", "blender",
                 "gimp", "krita", "audacity", "capcut", "canva", "elgato", "stream deck", "voicemeeter",
                 "broadcast", "shotcut", "handbrake", "paint", "lightroom", "illustrator", "figma", "fl studio",
                 "ableton", "reaper", "vegas", "kdenlive", "inkscape", "affinity", "streamer.bot", "mix it up",
                 "touch portal", "shadowplay", "medal", "outplayed", "clipchamp", "photos"],
    "multimedia": ["spotify", "vlc", "deezer", "netflix", "prime video", "disney", "youtube", "plex", "itunes",
                   "apple music", "films", "lecteur multimédia", "media player", "groove", "tidal", "kodi",
                   "mpc-hc", "potplayer", "musique", "crunchyroll", "twitch"],
    "atelier": ["siemens", "tia portal", "step 7", "step7", "wincc", "codesys", "schneider", "somachine",
                "ecostruxure", "unity pro", "control expert", "sysmac", "omron", "rockwell", "studio 5000",
                "rslogix", "rslinx", "autocad", "solidworks", "fusion 360", "eplan", "sketchup", "freecad",
                "kicad", "proteus", "labview", "factory io", "factory i/o", "festo", "fluidsim", "automgen", "zelio",
                "machine expert", "sinamics", "startdrive", "connected components", "twincat", "beckhoff",
                "mitsubishi", "gx works", "wonderware", "ignition", "pcschematic", "qelectrotech", "prosim",
                "cura", "prusa", "bambu", "lightburn"],
    "dev": ["visual studio", "vs code", "code", "python", "idle", "git", "pycharm", "intellij", "node",
            "powershell", "terminal", "invite de commandes", "command prompt", "wsl", "ubuntu", "docker",
            "postman", "notepad++", "sublime", "arduino", "claude", "chatgpt", "copilot", "cursor", "ollama",
            "lm studio", "github", "android studio", "jupyter", "anaconda", "windsurf", "putty", "winscp"],
    "bureau": ["word", "excel", "powerpoint", "outlook", "onenote", "access", "publisher", "libreoffice",
               "openoffice", "acrobat", "pdf", "notion", "obsidian", "bloc-notes", "notepad", "calculatrice",
               "calculator", "calendrier", "calendar", "courrier", "mail", "thunderbird", "wordpad",
               "pense-bête", "sticky notes", "to do", "todo", "evernote", "onlyoffice", "wps", "foxit",
               "sumatra", "kindle", "horloge", "clock"],
    "outils": ["nvidia", "geforce", "amd", "radeon", "msi", "afterburner", "corsair", "icue", "logitech",
               "g hub", "razer", "synapse", "steelseries", "cpu-z", "gpu-z", "hwinfo", "hwmonitor", "crystal",
               "7-zip", "winrar", "ccleaner", "malwarebytes", "antivirus", "avast", "kaspersky", "norton",
               "bitdefender", "powertoys", "everything", "revo", "rufus", "teamviewer", "anydesk", "wireshark",
               "onedrive", "dropbox", "google drive", "icloud", "sharex", "lightshot", "greenshot",
               "wallpaper engine", "rainmeter", "nzxt", "armoury", "asus", "gigabyte", "aorus", "hyperx",
               "rog", "speccy", "samsung magician", "crucial", "wd ", "benchmark", "3dmark", "cinebench",
               "occt", "prime95", "fancontrol", "signalrgb", "openrgb", "ventoy", "balena", "macrium",
               "veeam", "keepass", "bitwarden", "1password", "proton", "nordvpn", "vpn", "winget", "ninite"],
    "systeme": ["paramètres", "parametres", "settings", "panneau de configuration", "control panel",
                "gestionnaire", "manager", "explorateur", "explorer", "outil capture", "capture d'écran",
                "snipping", "windows", "microsoft store", "store", "nettoyage", "défragment", "observateur",
                "moniteur", "informations système", "msconfig", "registre", "regedit", "services",
                "planificateur", "bureau à distance", "remote desktop", "loupe", "clavier visuel", "narrateur",
                "magnifier", "récupération", "sécurité", "security", "sauvegarde", "aide rapide", "quick assist",
                "conseils", "tips", "get help", "obtenir de l'aide", "enregistreur", "recorder", "caméra",
                "camera", "cartes", "maps", "météo", "weather", "contacts", "people", "xbox game bar",
                "game bar", "téléphone", "phone link", "lien avec le mobile", "dev home", "copilot+"],
}

# Ordre de test : les plus précis d'abord (sinon « code » attraperait « Unicode Converter », etc.)
ORDRE_TEST = ["jeux", "atelier", "creation", "discussion", "internet", "multimedia", "outils", "bureau", "dev",
              "systeme"]


def _contient_mot(texte, mot):
    """'code' doit trouver « VS Code » mais pas « Unicode ». On cherche le mot entier."""
    if " " in mot or not mot.isalnum():
        return mot in texte
    return re.search(r"(?<![a-z0-9])" + re.escape(mot) + r"(?![a-z])", texte) is not None


def categorie_auto(appli):
    if appli.get("steam") or appli.get("jeu"):
        return "jeux"
    nom = appli["nom"].lower()
    exe = os.path.basename(appli.get("cible") or "").lower()
    for cle in ORDRE_TEST:
        for mot in MOTS_CLES[cle]:
            if _contient_mot(nom, mot) or (exe and _contient_mot(exe, mot)):
                return cle
    return "autres"


# ==========================================================================
# 2. Jeux Steam installés (lecture seule des fichiers de Steam)
# ==========================================================================
STEAM_EXCLUS = {"228980", "1070560", "1391110", "1628350", "1493710", "2180100", "250820"}


def lire_jeux_steam():
    dossiers_steam = [os.path.expandvars(r"%PROGRAMFILES(X86)%\Steam"), os.path.expandvars(r"%PROGRAMFILES%\Steam")]
    steam = next((d for d in dossiers_steam if os.path.isfile(os.path.join(d, "steam.exe"))), None)
    if steam is None:
        return []
    bibliotheques = {os.path.join(steam, "steamapps")}
    try:
        with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="ignore") as f:
            for chemin in re.findall(r'"path"\s+"(.+?)"', f.read()):
                bibliotheques.add(os.path.join(chemin.replace("\\\\", "\\"), "steamapps"))
    except OSError:
        pass
    cache = os.path.join(steam, "appcache", "librarycache")
    jeux = []
    for biblio in bibliotheques:
        try:
            fichiers = [f for f in os.listdir(biblio) if f.startswith("appmanifest_") and f.endswith(".acf")]
        except OSError:
            continue
        for fichier in fichiers:
            try:
                with open(os.path.join(biblio, fichier), encoding="utf-8", errors="ignore") as f:
                    contenu = f.read(4000)
            except OSError:
                continue
            ident = re.search(r'"appid"\s+"(\d+)"', contenu)
            nom = re.search(r'"name"\s+"(.+?)"', contenu)
            if not ident or not nom or ident.group(1) in STEAM_EXCLUS:
                continue
            n = nom.group(1)
            if any(m in n.lower() for m in ("redistributable", "proton", "steam linux runtime", "steamworks")):
                continue
            jeux.append({"nom": n, "chemin": "", "cible": "", "args": "", "id": "",
                         "steam": ident.group(1), "icone": _icone_steam(cache, ident.group(1)),
                         "jaquette": _jaquette_steam(cache, ident.group(1))})
    return jeux


def _icone_steam(cache, ident):
    ancien = os.path.join(cache, f"{ident}_icon.jpg")
    if os.path.isfile(ancien):
        return ancien
    dossier = os.path.join(cache, ident)
    try:
        for f in os.listdir(dossier):       # nouvelle version de Steam : l'icône a un nom en 40 caractères
            if f.endswith(".jpg") and re.fullmatch(r"[0-9a-f]{40}\.jpg", f):
                return os.path.join(dossier, f)
    except OSError:
        pass
    return ""


def _jaquette_steam(cache, ident):
    """La jaquette verticale du jeu (celle de ta bibliothèque Steam)."""
    for chemin in (os.path.join(cache, ident, "library_600x900.jpg"), os.path.join(cache, f"{ident}_library_600x900.jpg"),
                   os.path.join(cache, ident, "header.jpg"), os.path.join(cache, f"{ident}_header.jpg")):
        if os.path.isfile(chemin):
            return chemin
    return ""


def _est_jeu_url(chemin):
    """Un raccourci .url qui pointe vers steam:// ou com.epicgames:// = un jeu."""
    if not chemin.lower().endswith(".url"):
        return False
    try:
        with open(chemin, encoding="utf-8", errors="ignore") as f:
            t = f.read(2000).lower()
        return "steam://" in t or "com.epicgames.launcher://" in t or "uplay://" in t
    except OSError:
        return False


# --------------------------------------------------------------------------
# Le ménage : ce qui n'est pas une « vraie » appli est caché (mais reste trouvable en recherche)
# --------------------------------------------------------------------------
MOTS_CACHES = ["à propos", "a propos", "about ", "configurer", "configure", "faq", "install addit", "error rep",
               "updater", "update", "mise à jour", "recovery", "repair", "réparer", "test de perf", "documentation",
               "manual", "manuel", "support", "feedback", "uninstall", "désinstall", "release notes", "license",
               "readme", "website", "debug", "crash", "safe mode", "sans échec", "(x86)", " ise", "assistance",
               "sample", "tutorial", "migration", "activation", "register", "telemetry", "planificateur",
               "téléchargement", "editeur de", "éditeur de", "copy of", "obtenir de l'aide", "get help", "conseils",
               "tips", "language", "langue", "char map", "character map", "table des caractères", "dfrgui",
               "disk cleanup", "nettoyage de disque", "administrati", "registry editor", "éditeur du registre",
               "steps recorder", "enregistreur d'actions", "system configuration", "configuration du système",
               "system information", "informations système", "windows performance", "resource monitor",
               "moniteur de ressources", "iscsi", "odbc", "component services", "services de composants",
               "event viewer", "observateur", "computer management", "gestion de l'ordinateur", "défragment",
               "defragment", "memory diagnostic", "diagnostic de la mémoire", "print management",
               "gestion de l'impression", "recovery drive", "lecteur de récupération", "task scheduler",
               "local security", "stratégie", "windows tools", "outils windows", "fax", "xps", "math input",
               "quick assist", "aide rapide", "windows media player legacy", "app recovery", "node.js command",
               "install additional", "family", "dev home", "remote desktop connection", "magnifier", "loupe",
               "narrat", "clavier visuel", "on-screen keyboard", "speech recognition", "reconnaissance vocale",
               "system control", "sécurité windows", "windows security", "rx", "copilot+", "documentation"]
RE_CACHES = [re.compile(r"^appid_\d+$"), re.compile(r"^[a-f0-9-]{20,}$")]


def est_cachee(nom):
    n = " " + nom.lower() + " "
    if any(r.match(nom.lower()) for r in RE_CACHES):
        return True
    for mot in MOTS_CACHES:
        if mot in ("rx",):
            if re.search(r"(?<![a-z])rx(?![a-z])", n):
                return True
        elif mot in n:
            return True
    return False


def _cle_nom(nom):
    """« Python 3.13 (64-bit) » et « Python 3.13 » = la même appli."""
    n = nom.lower()
    n = re.sub(r"\((32|64)[- ]?bits?\)|\b(x64|x86|64-bit|32-bit)\b", "", n)
    return re.sub(r"\s+", " ", n).strip()


SCRIPT_LOGOS = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$res = @{}
foreach ($p in Get-AppxPackage -PackageTypeFilter Main) {
  try {
    $m = [xml](Get-Content -LiteralPath (Join-Path $p.InstallLocation 'AppxManifest.xml') -Raw -ErrorAction Stop)
    foreach ($a in $m.Package.Applications.Application) {
      $ve = $a.VisualElements
      if (-not $ve) { continue }
      $logo = $ve.Square44x44Logo
      if (-not $logo) { $logo = $ve.Square150x150Logo }
      if (-not $logo) { continue }
      $chemin = Join-Path $p.InstallLocation $logo
      $dir = Split-Path $chemin
      $base = [IO.Path]::GetFileNameWithoutExtension($chemin)
      $ext = [IO.Path]::GetExtension($chemin)
      $best = Get-ChildItem -LiteralPath $dir -Filter "$base*$ext" -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notmatch 'contrast' } |
        Sort-Object @{e={ if ($_.Name -match 'altform-unplated') {0} elseif ($_.Name -match 'lightunplated') {2} else {1} }},
                    @{e={ if ($_.Name -match 'targetsize-(\d+)') { [math]::Abs(96 - [int]$matches[1]) } elseif ($_.Name -match 'scale-(\d+)') { [math]::Abs(200 - [int]$matches[1]) + 50 } else { 500 } }} |
        Select-Object -First 1
      $cle = "$($p.PackageFamilyName)!$($a.Id)"
      if ($best) { $res[$cle] = $best.FullName } elseif (Test-Path -LiteralPath $chemin) { $res[$cle] = $chemin }
    }
  } catch {}
}
$res | ConvertTo-Json -Compress
"""


def lire_logos_store():
    """Les icônes des applis du Microsoft Store (sinon on n'aurait qu'une lettre)."""
    code = base64.b64encode(SCRIPT_LOGOS.encode("utf-16-le")).decode("ascii")
    try:
        sortie = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", code],
            capture_output=True, timeout=40, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(sortie.stdout.decode("utf-8", errors="ignore") or "{}") or {}
    except Exception as e:
        log.info("Accueil : icônes du Store illisibles (%s).", e)
        return {}


def _icone_url(chemin):
    """Les raccourcis .url (jeux Steam, Epic…) indiquent leur icône dans « IconFile= »."""
    try:
        with open(chemin, encoding="utf-8", errors="ignore") as f:
            for ligne in f.read(4000).splitlines():
                if ligne.lower().startswith("iconfile="):
                    ic = os.path.expandvars(ligne.split("=", 1)[1].strip().strip('"'))
                    if os.path.isfile(ic):
                        return ic
    except OSError:
        pass
    return ""


def lire_tout():
    applis = lire_applis()
    logos = lire_logos_store()
    for a in applis:
        a["jeu"] = _est_jeu_url(a["chemin"])
        if a["chemin"].lower().endswith(".url") and not a.get("icone"):
            a["icone"] = _icone_url(a["chemin"])
        if a["id"] and a["id"] in logos:
            a["icone"] = logos[a["id"]]
    try:
        jeux = lire_jeux_steam()
    except Exception as e:
        log.info("Accueil : jeux Steam illisibles (%s).", e)
        jeux = []
    par_nom = {_cle_nom(a["nom"]): a for a in applis}
    for j in jeux:
        deja = par_nom.get(_cle_nom(j["nom"]))
        if deja is not None:                 # déjà dans le menu Démarrer : on garde son icône, on ajoute la jaquette
            deja["steam"] = j["steam"]
            deja["jaquette"] = j.get("jaquette", "")
        else:
            applis.append(j)
            par_nom[_cle_nom(j["nom"])] = j
    # doublons (« Python 3.13 » ×2, « Windows PowerShell » et sa version x86…)
    uniques, vues = [], set()
    for a in sorted(applis, key=lambda a: (len(a["nom"]), a["nom"].lower())):
        cle = _cle_nom(a["nom"])
        if cle in vues:
            continue
        vues.add(cle)
        a["cachee"] = (est_cachee(a["nom"]) and not a.get("steam")) or bool(RE_CACHES[0].match(a["nom"].lower()))
        uniques.append(a)
    uniques.sort(key=lambda a: a["nom"].lower())
    return uniques


class _Lecteur(QObject):
    fini = Signal(list)

    def lancer(self):
        threading.Thread(target=lambda: self.fini.emit(lire_tout()), daemon=True).start()


# ==========================================================================
# 3. tableau.json : ton rangement à toi
# ==========================================================================
def charger_rangement():
    r = {"categories": [{"cle": c, "nom": n} for c, n in CATEGORIES_DEFAUT], "perso": {}, "masquees": []}
    try:
        with open(FICHIER_TABLEAU, encoding="utf-8") as f:
            lu = json.load(f)
        if isinstance(lu.get("categories"), list) and lu["categories"]:
            r["categories"] = [c for c in lu["categories"] if isinstance(c, dict) and c.get("cle")]
            connues = {c["cle"] for c in r["categories"]}
            for c, n in CATEGORIES_DEFAUT:            # une catégorie ajoutée dans une future version
                if c not in connues:
                    r["categories"].append({"cle": c, "nom": n})
        r["perso"] = dict(lu.get("perso") or {})
        r["masquees"] = list(lu.get("masquees") or [])
    except (OSError, ValueError):
        pass
    return r


def enregistrer_rangement(r):
    try:
        with open(FICHIER_TABLEAU, "w", encoding="utf-8") as f:
            json.dump(r, f, indent=2, ensure_ascii=False)
    except OSError as e:
        log.warning("Tableau : impossible d'enregistrer tableau.json (%s).", e)




# ==========================================================================
# 4. Rester collé au bureau : sous TOUTES les fenêtres, mais au-dessus du fond d'écran
# ==========================================================================
WM_WINDOWPOSCHANGING = 0x0046
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0004, 0x0010
GW_HWNDPREV = 3

try:
    from ctypes import wintypes
    _u32 = ctypes.WinDLL("user32")
    _u32.GetWindow.restype = ctypes.c_void_p
    _u32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    _u32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_uint]
    _u32.IsIconic.argtypes = [ctypes.c_void_p]
    _u32.IsZoomed.argtypes = [ctypes.c_void_p]
    _u32.GetForegroundWindow.restype = ctypes.c_void_p
    _u32.IsWindow.argtypes = [ctypes.c_void_p]
    _u32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    _u32.ShowWindowAsync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _u32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    _ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p)
    _u32.EnumWindows.argtypes = [_ENUM, ctypes.c_void_p]

    class WINDOWPOS(ctypes.Structure):
        _fields_ = [("hwnd", ctypes.c_void_p), ("hwndInsertAfter", ctypes.c_void_p), ("x", ctypes.c_int),
                    ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", ctypes.c_uint)]
except (AttributeError, OSError):          # pas sous Windows (aperçus)
    _u32 = None


def couche_bureau():
    """La fenêtre la plus haute de la couche « bureau » de Windows (Progman / WorkerW)."""
    if _u32 is None:
        return None
    trouve = []

    def _rappel(h, _lp):
        buf = ctypes.create_unicode_buffer(32)
        _u32.GetClassNameW(h, buf, 32)
        if buf.value in ("Progman", "WorkerW") and _u32.IsWindowVisible(h):
            trouve.append(h)
            return False
        return True

    _u32.EnumWindows(_ENUM(_rappel), None)
    return trouve[0] if trouve else None


# ==========================================================================
# 5. Petites fenêtres de saisie (sombres)
# ==========================================================================
STYLE_RECHERCHE = theme.qss("""
QLineEdit { background: rgba(255,255,255,14); border: 1px solid rgba(255,255,255,30); border-radius: %(r)dpx;
            color: #F5F5F7; font-size: %(f)dpx; padding: 0px %(p)dpx; selection-background-color: rgba(255,255,255,60); }
QLineEdit:focus { border: 1px solid rgba(255,255,255,60); background: rgba(255,255,255,20); }
""")

STYLE_DIALOGUE = theme.qss("""
QInputDialog { background: #121214; }
QLabel { color: #EDEDED; font-size: 10pt; }
QLineEdit { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,40); border-radius: 8px;
            color: #F5F5F7; padding: 6px 10px; font-size: 11pt; }
QPushButton { background: rgba(255,255,255,20); border: none; color: #EDEDED; padding: 6px 16px; border-radius: 8px; }
QPushButton:hover { background: rgba(255,255,255,36); }
""")


def demander_texte(parent, titre, question, texte=""):
    """Petite fenêtre sombre pour taper un nom. Renvoie le texte, ou None si annulé."""
    d = QInputDialog(parent)
    d.setWindowTitle(titre)
    d.setLabelText(question)
    d.setTextValue(texte)
    d.setOkButtonText("OK")
    d.setCancelButtonText("Annuler")
    d.setStyleSheet(STYLE_DIALOGUE)
    d.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    if d.exec() != QInputDialog.DialogCode.Accepted:
        return None
    return d.textValue().strip() or None


# ==========================================================================
# 6. Une fenêtre d'accueil (une par écran)
# ==========================================================================
class Accueil(QWidget):
    """
    L'écran d'accueil, en 3 colonnes :
      gauche  : l'heure, puis un rectangle par catégorie d'applis
      milieu  : recherche web (Edge), recherche d'applis, la grille d'applis
      droite  : performances (processeur, mémoire, carte graphique, réseau, disque) + gestionnaire de tâches
    """
    COLS_MAX = 11

    def __init__(self, gestion, ecran):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setWindowTitle("Aura — Accueil")
        self.setMouseTracking(True)
        self.gestion = gestion
        self.ecran = ecran
        self.zones = {}
        self.visibles = []
        self.mode_bureau = False
        self._survol = None
        self._appui = None
        self._appui_pos = QPointF()
        self._glisse = None
        self._glisse_pos = QPointF()
        self._defil = 0.0
        self._defil_max = 0.0
        self._fond = None
        self._fondus = None
        self._scene = None
        self._dpr_fond = 1.0
        self._sale = QRegion()
        # Profondeur (bureau 3D) : le marbre glisse un peu sous les tuiles quand la souris bouge.
        self._marbre = None
        self._marge_prof = 0
        self._avec_prof = False
        self._prof = QPointF()
        self._prof_cible = QPointF()
        self._t_prof = QTimer(self, interval=40)
        self._t_prof.timeout.connect(self._prof_avance)
        self.k = 1.0

        self.web = QLineEdit(self)
        self.web.setPlaceholderText("Rechercher sur le web")
        self.web.returnPressed.connect(self._chercher_web)
        self.web.installEventFilter(self)

        self.recherche = QLineEdit(self)
        self.recherche.setPlaceholderText("Rechercher une appli")
        self.recherche.textChanged.connect(lambda _t: (self._aller(0, anime=False), self.disposer()))
        self.recherche.returnPressed.connect(self._lancer_premiere)
        self.recherche.installEventFilter(self)

        self._anim_defil = QVariantAnimation(self)
        self._anim_defil.setDuration(260)
        self._anim_defil.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim_defil.valueChanged.connect(self._sur_defil)

        self._heure = QTimer(self, interval=10_000)
        self._heure.setTimerType(Qt.TimerType.CoarseTimer)
        self._heure.timeout.connect(lambda: self.update(self._rect_heure().toRect()))
        self._z = QTimer(self, interval=3000)
        self._z.setTimerType(Qt.TimerType.CoarseTimer)
        self._z.timeout.connect(self.coller_au_bureau)
        # Fond animé léger : un reflet qui glisse, 5 images/s, SEULEMENT quand l'accueil se voit
        self._lueur = QTimer(self, interval=200)
        self._lueur.timeout.connect(self._lueur_avance)
        self._t0 = accueil_plus.maintenant()
        self._r_lueur = None

    def animer(self, oui):
        if oui and not self._lueur.isActive():
            self._lueur.start()
        elif not oui and self._lueur.isActive():
            self._lueur.stop()
            QWidget.update(self)

    def _lueur_avance(self):
        t = accueil_plus.maintenant() - self._t0
        r = accueil_plus.rect_lueur(t, self.width(), self.height())
        zone = r if self._r_lueur is None else r.united(self._r_lueur)
        self._r_lueur = r
        QWidget.update(self, zone.toAlignedRect().intersected(self.rect()))      # la scène reste propre

    # ------------------------------------------------------------------ placement
    def installer(self):
        geo = self.ecran.geometry()
        self.setGeometry(geo)
        self._regler_echelle()
        self.disposer()
        self.show()
        self.coller_au_bureau()
        self._heure.start()
        self._z.start()

    def _regler_echelle(self):
        self.k = max(0.8, min(1.3, self.height() / 1150))
        k = self.k
        for champ, h, glyphe in ((self.web, 54, "globe"), (self.recherche, 44, "loupe")):
            champ.setStyleSheet(STYLE_RECHERCHE % {"r": int(h * k / 2), "f": int((16 if champ is self.web else 14) * k),
                                                   "p": int(16 * k)})
            for a in champ.actions():
                champ.removeAction(a)
            champ.addAction(QIcon(glyphe_champ(glyphe, int(22 * k), self.devicePixelRatioF())),
                            QLineEdit.ActionPosition.LeadingPosition)
        self._fond = None

    def coller_au_bureau(self):
        if _u32 is None or not self.isVisible():
            return
        apres = self._place_z()
        if apres is not None:
            _u32.SetWindowPos(int(self.winId()), apres, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    def _place_z(self):
        """La fenêtre derrière laquelle se glisser : celle juste au-dessus du bureau Windows."""
        bureau = couche_bureau()
        moi = int(self.winId())
        if not bureau:
            return 1                                    # HWND_BOTTOM
        juste_dessus = _u32.GetWindow(bureau, GW_HWNDPREV)
        if not juste_dessus or juste_dessus == moi:
            return None
        return juste_dessus

    def nativeEvent(self, type_, message):
        if _u32 is not None and type_ == b"windows_generic_MSG":
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_WINDOWPOSCHANGING and msg.lParam:
                    wp = WINDOWPOS.from_address(msg.lParam)
                    if not wp.flags & SWP_NOZORDER:
                        apres = self._place_z()
                        if apres is None:
                            wp.flags |= SWP_NOZORDER
                        else:
                            wp.hwndInsertAfter = apres
            except Exception:
                pass
        return False, 0

    # ------------------------------------------------------------------ géométrie : les 3 colonnes
    def _marge(self):
        return 56 * self.k

    def _col_gauche(self):
        m, k = self._marge(), self.k
        return QRectF(m, m, 300 * k, self.height() - m - 110 * k)

    def _col_droite(self):
        m, k = self._marge(), self.k
        l = 430 * k
        return QRectF(self.width() - m - l, m, l, self.height() - m - 110 * k)

    def _col_milieu(self):
        g, d, k = self._col_gauche(), self._col_droite(), self.k
        return QRectF(g.right() + 56 * k, g.top(), d.left() - g.right() - 112 * k, g.height())

    def _rect_heure(self):
        g = self._col_gauche()
        return QRectF(g.left() - 4, g.top() - 20 * self.k, g.width() + 8, 172 * self.k)

    def _zone_grille(self):
        c, k = self._col_milieu(), self.k
        haut = c.top() + 54 * k + 14 * k + 44 * k + 96 * k
        return QRectF(c.left(), haut, c.width(), c.bottom() - haut)

    def disposer(self):
        g = self.gestion
        k = self.k
        self.zones = {}
        # --- milieu : les deux barres de recherche, centrées
        c = self._col_milieu()
        lb = min(c.width(), 760 * k)
        xb = c.left() + (c.width() - lb) / 2
        self.web.setGeometry(int(xb), int(c.top()), int(lb), int(54 * k))
        self.recherche.setGeometry(int(xb + lb * 0.12), int(c.top() + 68 * k), int(lb * 0.76), int(44 * k))
        # --- gauche : un rectangle par catégorie
        gc = self._col_gauche()
        y = gc.top() + 160 * k
        h, ecart = 56 * k, 10 * k
        onglets = g.onglets()
        dispo = gc.bottom() - y - 46 * k
        if onglets and len(onglets) * (h + ecart) > dispo:          # beaucoup de catégories : on serre
            h = max(38 * k, dispo / len(onglets) - ecart)
        for cat in onglets:
            self.zones["ong:" + cat["cle"]] = QRectF(gc.left(), y, gc.width(), h)
            y += h + ecart
        self.zones["ajouter"] = QRectF(gc.left(), y, gc.width(), 40 * k)
        # --- droite : gestionnaire de tâches (les lignes cliquables)
        self._disposer_taches()
        # --- grille
        filtre = self.recherche.text().strip().lower()
        zone = self._zone_grille()
        cw, ch = 106 * k, 108 * k
        cols = max(1, min(self.COLS_MAX, int(zone.width() // cw)))
        self.mode_bureau = not filtre and g.onglet == "_fichiers" and g.bureau is not None
        if filtre:
            self.visibles = [i for i, a in enumerate(g.applis) if filtre in a["_cle"]]
            self.visibles.sort(key=lambda i: (not g.applis[i]["_cle"].startswith(filtre), g.applis[i].get("cachee", False)))
        elif self.mode_bureau:
            self.visibles = list(range(len(g.bureau.fichiers)))
        else:
            self.visibles = g.membres(g.onglet)
        x0 = zone.left() + (zone.width() - cols * cw) / 2
        self._x_grille = x0
        prefixe = "fic" if self.mode_bureau else "app"
        for n, i in enumerate(self.visibles):
            self.zones[f"{prefixe}:{i}"] = QRectF(x0 + (n % cols) * cw, zone.top() + (n // cols) * ch - self._defil, cw, ch)
        lignes = -(-len(self.visibles) // cols) if self.visibles else 0
        self._defil_max = max(0.0, lignes * ch - zone.height() + 10 * k)
        self.update()

    # --- colonne de droite
    def _cartes_droite(self):
        d, k = self._col_droite(), self.k
        perf = QRectF(d.left(), d.top(), d.width(), 372 * k)
        taches = QRectF(d.left(), perf.bottom() + 18 * k, d.width(), d.bottom() - perf.bottom() - 18 * k)
        return perf, taches

    def _disposer_taches(self):
        _perf, t = self._cartes_droite()
        k = self.k
        s = self.gestion.surveillance
        y = t.top() + 62 * k
        hl = 46 * k
        self._lignes_taches = []
        for n, pr in enumerate(s.processus if s else []):
            if y + hl > t.bottom() - 10 * k:
                break
            r = QRectF(t.left() + 10 * k, y, t.width() - 20 * k, hl)
            self.zones[f"tache:{n}"] = r
            self._lignes_taches.append((r, pr))
            y += hl

    def _aller(self, valeur, anime=True):
        valeur = max(0.0, min(self._defil_max, valeur))
        if anime:
            self._anim_defil.stop()
            self._anim_defil.setStartValue(float(self._defil))
            self._anim_defil.setEndValue(float(valeur))
            self._anim_defil.start()
        else:
            self._defil = valeur

    def _sur_defil(self, v):
        self._defil = float(v)
        self.disposer()

    def surveillance_maj(self):
        """Nouvelles mesures : on ne redessine QUE la colonne de droite."""
        self._disposer_taches_sans_effacer()
        self.update(self._col_droite().adjusted(-4, -4, 4, 4).toRect())

    def _disposer_taches_sans_effacer(self):
        for nom in [z for z in self.zones if z.startswith("tache:")]:
            del self.zones[nom]
        self._disposer_taches()

    # ------------------------------------------------------------------ actions
    def _chercher_web(self):
        texte = self.web.text().strip()
        if not texte:
            return
        if " " not in texte and "." in texte and not texte.endswith("."):
            url = texte if texte.startswith(("http://", "https://")) else "https://" + texte
        else:
            moteur = self.gestion.noyau.reglage("moteur_recherche") or "google"
            base = {"bing": "https://www.bing.com/search?q=", "duckduckgo": "https://duckduckgo.com/?q=",
                    "qwant": "https://www.qwant.com/?q="}.get(moteur, "https://www.google.com/search?q=")
            url = base + urllib.parse.quote_plus(texte)
        self.web.clear()
        if not wa.lancer("msedge.exe", [url]):
            try:
                os.startfile("microsoft-edge:" + url)
            except Exception:
                os.startfile(url)

    def _lancer_premiere(self):
        if self.visibles and self.mode_bureau:
            self.gestion.ouvrir_fichier(self.visibles[0])
        elif self.visibles:
            self.gestion.lancer(self.visibles[0])

    def focus_recherche(self):
        self.activateWindow()
        wa.activer(int(self.winId()))
        self.recherche.setFocus()
        self.recherche.selectAll()

    # ------------------------------------------------------------------ souris / clavier
    def _zone_sous(self, pos):
        grille = self._zone_grille()
        for nom, r in self.zones.items():
            if nom.startswith(("app:", "fic:")) and not grille.contains(pos):
                continue
            if r.contains(pos):
                return nom
        return None

    def _repeindre(self, nom):
        r = self.zones.get(nom)
        if r is not None:
            self.update(r.adjusted(-6, -6, 6, 6).toRect())

    def mouseMoveEvent(self, event):
        pos = event.position()
        self._viser(pos)
        if self._appui and self._appui.startswith("fic:") and (pos - self._appui_pos).manhattanLength() > 8:
            n, self._appui = int(self._appui[4:]), None
            self.gestion.glisser_fichier(self, n)
            return
        if self._appui and self._appui.startswith("app:") and self._glisse is None \
                and (pos - self._appui_pos).manhattanLength() > 8:
            self._glisse = int(self._appui[4:])
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        if self._glisse is not None:
            self._glisse_pos = pos
            z = self._zone_sous(pos)
            self._survol = z if z and z.startswith("ong:") else None
            self.update()
            return
        z = self._zone_sous(pos)
        if z != self._survol:
            ancien, self._survol = self._survol, z
            self.setCursor(Qt.CursorShape.PointingHandCursor if z else Qt.CursorShape.ArrowCursor)
            self._repeindre(ancien)
            self._repeindre(z)

    def leaveEvent(self, _e):
        self._viser(None)
        if self._survol and self._glisse is None:
            ancien, self._survol = self._survol, None
            self._repeindre(ancien)

    def mousePressEvent(self, event):
        pos = event.position()
        if not self.isActiveWindow():
            self.activateWindow()
        if event.button() == Qt.MouseButton.LeftButton:
            self._appui = self._zone_sous(pos)
            self._appui_pos = pos
            self._repeindre(self._appui)
        elif event.button() == Qt.MouseButton.RightButton:
            z = self._zone_sous(pos)
            g = event.globalPosition().toPoint()
            if z and z.startswith("app:"):
                self.gestion.menu_appli(self, int(z[4:]), g)
            elif z and z.startswith("fic:"):
                self.gestion.menu_fichier(self, int(z[4:]), g)
            elif z and z.startswith("ong:"):
                self.gestion.menu_onglet(self, z[4:], g)
            elif z and z.startswith("tache:"):
                self._menu_tache(int(z[6:]), g)
            elif self._zone_grille().contains(pos) or self._col_gauche().contains(pos):
                self.gestion.menu_fond(self, g)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        appui, self._appui = self._appui, None
        if self._glisse is not None:
            i, self._glisse = self._glisse, None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            z = self._zone_sous(pos)
            if z and z.startswith("ong:"):
                self.gestion.ranger(i, z[4:])
            self.update()
            return
        z = self._zone_sous(pos)
        self._repeindre(appui)
        if z is None or z != appui:
            return
        if z.startswith("app:"):
            self.gestion.lancer(int(z[4:]))
        elif z.startswith("fic:"):
            self.gestion.ouvrir_fichier(int(z[4:]))
        elif z == "vivant_musique" and self.gestion.vivant is not None:
            self.gestion.vivant.lecture_pause()
        elif z.startswith("ong:"):
            self.recherche.clear()
            self.gestion.choisir_onglet(z[4:])
        elif z == "ajouter":
            self.gestion.nouvelle_categorie(self)
        elif z.startswith("tache:"):
            self._menu_tache(int(z[6:]), event.globalPosition().toPoint())

    def _menu_tache(self, n, pos_globale):
        if n >= len(self._lignes_taches):
            return
        pr = self._lignes_taches[n][1]
        menu = MenuMarbre(self)
        menu.setStyleSheet(STYLE_MENU)
        titre = menu.addAction(f"{pr['joli']}  ·  {len(pr['pids'])} processus")
        titre.setEnabled(False)
        menu.addSeparator()
        fermer = menu.addAction("Fermer")
        forcer = menu.addAction("Forcer la fermeture")
        choix = menu.exec(pos_globale)
        if choix in (fermer, forcer):
            from surveillance import Surveillance
            Surveillance.fermer_groupe(pr, forcer=choix is forcer)

    def wheelEvent(self, event):
        if not self._zone_grille().contains(event.position()):
            return
        cible = (self._anim_defil.endValue() if self._anim_defil.state() == QVariantAnimation.State.Running
                 else self._defil)
        self._aller(float(cible) - event.angleDelta().y() * 1.2)

    def eventFilter(self, objet, event):
        if objet in (self.recherche, self.web) and event.type() == event.Type.KeyPress \
                and event.key() == Qt.Key.Key_Escape:
            objet.clear()
            self.setFocus()
            return True
        return super().eventFilter(objet, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.recherche.clear()
        elif event.text() and event.text().isprintable():
            self.recherche.setFocus()
            self.recherche.insert(event.text())

    def resizeEvent(self, _e):
        self._fond = None

    def showEvent(self, e):
        self._sale = QRegion(self.rect())
        super().showEvent(e)

    # ------------------------------------------------------------------ dessin
    def _construire_fond(self):
        """Marbre noir plein écran + voile + vignette : dessinés une seule fois puis gardés.
        Mode léger : gardé en demi-résolution (4× moins de mémoire, le marbre est flou de toute façon)."""
        dpr = self.devicePixelRatioF() * (0.5 if self.gestion.noyau.reglage("mode_leger") else 1.0)
        self._dpr_fond = dpr
        prof = self._profondeur()
        self._avec_prof = prof
        marge = round(30 * self.k) if prof else 0
        vrai_w, vrai_h = self.width(), self.height()
        w, h = vrai_w + 2 * marge, vrai_h + 2 * marge          # en profondeur : marbre un peu plus grand que l'écran
        pm = QPixmap(int(w * dpr), int(h * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(theme.fond())
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        img = self.gestion.image_fond()
        if img is not None:
            echelle = max(w * dpr / img.width(), h * dpr / img.height())
            sw, sh = w * dpr / echelle, h * dpr / echelle
            p.drawPixmap(QRectF(0, 0, w, h), img, QRectF((img.width() - sw) / 2, (img.height() - sh) / 2, sw, sh))
        voile = QLinearGradient(0, 0, 0, h)
        voile.setColorAt(0.0, theme.voile(70))
        voile.setColorAt(0.45, theme.voile(120))
        voile.setColorAt(1.0, theme.voile(170))
        p.fillRect(QRectF(0, 0, w, h), voile)
        vignette = QRadialGradient(QPointF(w / 2, h * 0.42), max(w, h) * 0.75)
        vignette.setColorAt(0.55, QColor(0, 0, 0, 0))
        vignette.setColorAt(1.0, theme.voile(150))
        p.fillRect(QRectF(0, 0, w, h), vignette)
        reflet = QLinearGradient(0, 0, w * 0.6, h * 0.5)
        reflet.setColorAt(0.0, theme.reflet(16))
        reflet.setColorAt(0.5, theme.reflet(0))
        p.fillRect(QRectF(0, 0, w, h), reflet)
        if prof:
            # le marbre est gardé à part ; les plaques de verre vont dans un calque transparent
            p.end()
            self._marbre, self._marge_prof = pm, marge
            pm = QPixmap(int(vrai_w * dpr), int(vrai_h * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            for r in self._cartes_droite():
                plaque_verre(p, r, 22 * self.k)
            p.end()
            self._fondus = []
            self._fond = pm
            QTimer.singleShot(0, self.gestion.liberer_image_fond)
            return pm
        self._marbre = None
        # les deux grandes plaques de verre (colonne de droite)
        for r in self._cartes_droite():
            plaque_verre(p, r, 22 * self.k)
        p.end()
        # bandes de fondu en haut / bas de la grille
        z = self._zone_grille().adjusted(-20, 0, 20, 0)
        fondus = []
        for haut in (True, False):
            hb = 34 * self.k
            r = QRectF(z.left(), z.top() - 6 if haut else z.bottom() - hb + 6, z.width(), hb)
            bande = QPixmap(int(r.width() * dpr), int(hb * dpr))
            bande.setDevicePixelRatio(dpr)
            bande.fill(Qt.GlobalColor.transparent)
            q = QPainter(bande)
            q.drawPixmap(QRectF(0, 0, r.width(), hb), pm, QRectF(r.left() * dpr, r.top() * dpr, r.width() * dpr, hb * dpr))
            q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            masque = QLinearGradient(0, 0, 0, hb)
            masque.setColorAt(0.0, QColor(0, 0, 0, 255 if haut else 0))
            masque.setColorAt(1.0, QColor(0, 0, 0, 0 if haut else 255))
            q.fillRect(QRectF(0, 0, r.width(), hb), masque)
            q.end()
            fondus.append((r, bande))
        self._fondus = fondus
        self._fond = pm
        QTimer.singleShot(0, self.gestion.liberer_image_fond)
        return pm

    # ------------------------------------------------------------------ « scène » gardée en mémoire
    # Tout le contenu de l'accueil est peint UNE fois dans une image (la scène). Ensuite :
    #   • revenir au bureau = recopier la scène (rien n'est recalculé) ;
    #   • le reflet animé = recopier la scène + poser le reflet (pas de redessin des icônes/textes) ;
    #   • seule la partie qui change vraiment (heure, perfs, survol) est repeinte dans la scène.
    def update(self, *args):
        if not args:
            zone = QRegion(self.rect())
        elif len(args) == 1:
            a = args[0]
            zone = a if isinstance(a, QRegion) else QRegion(a.toAlignedRect() if isinstance(a, QRectF) else a)
        else:
            zone = QRegion(*args)
        self._sale = self._sale.united(zone)
        super().update(*args)

    def paintEvent(self, event):
        dpr = self.devicePixelRatioF()
        taille = QSize(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
        if self._scene is None or self._scene.size() != taille:
            self._scene = QPixmap(taille)
            self._scene.setDevicePixelRatio(dpr)
            self._scene.fill(Qt.GlobalColor.transparent)
            self._sale = QRegion(self.rect())
        if self._fond is None:
            self._fond = self._construire_fond()
            self._sale = QRegion(self.rect())
        if not self._sale.isEmpty():
            q = QPainter(self._scene)
            q.setClipRegion(self._sale)
            self._peindre_contenu(q, QRectF(self._sale.boundingRect()), dpr)
            q.end()
            self._sale = QRegion()
        p = QPainter(self)
        er = QRectF(event.rect())
        if self._avec_prof and self._marbre is not None:
            p.setClipRect(er)
            o = self._prof
            p.drawPixmap(QPointF(o.x() - self._marge_prof, o.y() - self._marge_prof), self._marbre)
            if not o.isNull():                     # un reflet qui glisse à l'opposé : la « vitre » au-dessus
                rg = QRadialGradient(QPointF(self.width() * 0.5 - o.x() * 14, self.height() * 0.3 - o.y() * 14),
                                     max(self.width(), self.height()) * 0.6)
                rg.setColorAt(0.0, theme.reflet(12))
                rg.setColorAt(1.0, theme.reflet(0))
                p.fillRect(er, rg)
        p.drawPixmap(er, self._scene, QRectF(er.left() * dpr, er.top() * dpr, er.width() * dpr, er.height() * dpr))
        if self._glisse is not None:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            self._dessiner_fantome(p)
        if self._lueur.isActive():
            accueil_plus.lueur(p, accueil_plus.maintenant() - self._t0, self.width(), self.height(), dpr)
        p.end()

    def _peindre_contenu(self, p, er, dpr):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._poser_fond(p, er)
        if er.intersects(self._col_gauche()):
            self._dessiner_heure(p)
            self._dessiner_categories(p)
        if er.intersects(self._col_milieu()):
            self._dessiner_titre(p)
            self._grille_fondue(p, er)
            self._dessiner_barre_defil(p)
        if er.intersects(self._col_droite()):
            self._dessiner_droite(p)

    # ------------------------------------------------------------------ profondeur (bureau 3D)
    def _profondeur(self):
        n = self.gestion.noyau
        return bool(n.reglage("accueil_profondeur")) and not n.reglage("mode_leger")

    def _poser_fond(self, p, er):
        if self._avec_prof:                        # scène transparente : le marbre est posé à part, décalé
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.fillRect(er, Qt.GlobalColor.transparent)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        df = self._dpr_fond
        p.drawPixmap(er, self._fond, QRectF(er.left() * df, er.top() * df, er.width() * df, er.height() * df))

    def _grille_fondue(self, p, er):
        """La grille d'icônes, fondue en haut et en bas."""
        zone = self._zone_grille().adjusted(-20, -6, 20, 6)
        if not self._avec_prof:
            p.save()
            p.setClipRect(zone, Qt.ClipOperation.IntersectClip)
            self._dessiner_grille(p)
            p.restore()
            for r, bande in self._fondus or []:
                if r.intersects(er):
                    p.drawPixmap(r.topLeft(), bande)
            return
        # en profondeur, le fond bouge : on efface les bords de la grille au lieu de les recouvrir
        dpr = self.devicePixelRatioF()
        calque = QPixmap(max(1, int(zone.width() * dpr)), max(1, int(zone.height() * dpr)))
        calque.setDevicePixelRatio(dpr)
        calque.fill(Qt.GlobalColor.transparent)
        q = QPainter(calque)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        q.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        q.translate(-zone.left(), -zone.top())
        self._dessiner_grille(q)
        q.resetTransform()
        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
        hb = 34 * self.k
        for haut in (True, False):
            y0 = 0 if haut else zone.height() - hb
            g = QLinearGradient(0, y0, 0, y0 + hb)
            g.setColorAt(0.0, QColor(0, 0, 0, 255 if haut else 0))
            g.setColorAt(1.0, QColor(0, 0, 0, 0 if haut else 255))
            q.fillRect(QRectF(0, y0, zone.width(), hb), g)
        q.end()
        p.save()
        p.setClipRect(er, Qt.ClipOperation.IntersectClip)
        p.drawPixmap(zone.topLeft(), calque)
        p.restore()

    def _viser(self, pos):
        """La souris bouge sur l'accueil : le marbre glisse doucement à l'opposé."""
        if not self._avec_prof or self._marbre is None:
            return
        if pos is None:
            cible = QPointF()
        else:
            a = 0.8 * self._marge_prof
            cible = QPointF(-(pos.x() / max(1, self.width()) - 0.5) * 2 * a,
                            -(pos.y() / max(1, self.height()) - 0.5) * 2 * a)
        if cible != self._prof_cible:
            self._prof_cible = cible
            if not self._t_prof.isActive():
                self._t_prof.start()

    def _prof_avance(self):
        d = self._prof_cible - self._prof
        if abs(d.x()) < 0.4 and abs(d.y()) < 0.4:
            self._prof = QPointF(self._prof_cible)
            self._t_prof.stop()                     # souris immobile : plus rien ne tourne
        else:
            self._prof = self._prof + d * 0.22
        QWidget.update(self)                        # la scène reste propre : on ne fait que la recopier

    def _dessiner_heure(self, p):
        k = self.k
        g = self._col_gauche()
        t = time.localtime()
        f = police(84 * k)
        f.setWeight(QFont.Weight.ExtraLight)
        p.setFont(f)
        p.setPen(theme.encre_douce(245))
        p.drawText(QRectF(g.left() - 4, g.top() - 24 * k, g.width() + 60 * k, 100 * k),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, time.strftime("%H:%M", t))
        p.setFont(police(18 * k))
        p.setPen(theme.encre_douce(170))
        date = f"{JOURS[t.tm_wday].capitalize()} {t.tm_mday} {MOIS[t.tm_mon - 1]}"
        p.drawText(QRectF(g.left(), g.top() + 74 * k, g.width(), 28 * k), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   date)
        if self.gestion.noyau.reglage("accueil_vivant"):
            self._dessiner_vivant(p, g, QFontMetricsF(police(18 * k)).horizontalAdvance(date))

    def _dessiner_vivant(self, p, g, largeur_date):
        """Météo au bout de la date, musique en cours juste dessous."""
        k = self.k
        v = self.gestion.vivant
        if v is None:
            return
        m = v.meteo
        if m:
            from volets import CODES_METEO, glyphe_meteo
            x = g.left() + largeur_date + 16 * k
            cy = g.top() + 88 * k
            p.save()
            glyphe_meteo(p, CODES_METEO.get(m.get("code"), ("", "nuage"))[1], QPointF(x + 12 * k, cy), 24 * k)
            p.restore()
            p.setFont(police(18 * k))
            p.setPen(theme.encre_douce(170))
            p.drawText(QRectF(x + 30 * k, cy - 14 * k, 120 * k, 28 * k), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       f"{round(m['temp'])}°")
        mu = v.musique
        z = QRectF(g.left(), g.top() + 112 * k, g.width(), 34 * k)
        if mu and mu.get("titre"):
            self.zones["vivant_musique"] = z
            if self._survol == "vivant_musique":
                fond = QPainterPath()
                fond.addRoundedRect(z.adjusted(-6 * k, -3 * k, 6 * k, 3 * k), 12 * k, 12 * k)
                p.fillPath(fond, theme.encre(16))
            poch = QRectF(z.left(), z.top() + 2 * k, 30 * k, 30 * k)
            pm = v.pochette()
            forme = QPainterPath()
            forme.addRoundedRect(poch, 7 * k, 7 * k)
            if pm is not None:
                p.save()
                p.setClipPath(forme, Qt.ClipOperation.IntersectClip)
                p.drawPixmap(poch, pm, QRectF(pm.rect()))
                p.restore()
            else:
                p.fillPath(forme, theme.encre(30))
            tx = poch.right() + 10 * k
            fm = QFontMetricsF(police(13.5 * k, gras=True))
            titre = fm.elidedText(mu["titre"], Qt.TextElideMode.ElideRight, z.right() - tx - 30 * k)
            p.setFont(police(13.5 * k, gras=True))
            p.setPen(theme.encre_douce(225))
            p.drawText(QRectF(tx, z.top(), z.right() - tx - 30 * k, 18 * k),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, titre)
            p.setFont(police(12 * k))
            p.setPen(theme.encre_douce(130))
            p.drawText(QRectF(tx, z.top() + 17 * k, z.right() - tx - 30 * k, 16 * k),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       QFontMetricsF(police(12 * k)).elidedText(mu.get("artiste") or "", Qt.TextElideMode.ElideRight,
                                                                 z.right() - tx - 30 * k))
            # petit bouton lecture / pause
            c = QPointF(z.right() - 12 * k, z.center().y())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.encre_douce(200))
            if mu.get("en_lecture"):
                p.drawRoundedRect(QRectF(c.x() - 5 * k, c.y() - 6 * k, 3.5 * k, 12 * k), 1, 1)
                p.drawRoundedRect(QRectF(c.x() + 1.5 * k, c.y() - 6 * k, 3.5 * k, 12 * k), 1, 1)
            else:
                tri = QPainterPath()
                tri.moveTo(c.x() - 4 * k, c.y() - 6.5 * k)
                tri.lineTo(c.x() + 6 * k, c.y())
                tri.lineTo(c.x() - 4 * k, c.y() + 6.5 * k)
                tri.closeSubpath()
                p.drawPath(tri)
        else:
            self.zones.pop("vivant_musique", None)

    def _dessiner_categories(self, p):
        g, k = self.gestion, self.k
        filtre = bool(self.recherche.text().strip())
        fnt, petite = police(15 * k, gras=True), police(13 * k)
        for cat in g.onglets():
            nom = "ong:" + cat["cle"]
            r = self.zones.get(nom)
            if r is None:
                continue
            actif = cat["cle"] == g.onglet and not filtre
            survol = self._survol == nom
            depot = self._glisse is not None and survol
            rayon = 16 * k
            if actif:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.encre_douce(235))
                p.drawRoundedRect(r, rayon, rayon)
            else:
                verre = QLinearGradient(r.topLeft(), r.bottomLeft())
                a = 40 if depot else (26 if survol else 13)
                verre.setColorAt(0.0, theme.reflet(a + 8))
                verre.setColorAt(1.0, theme.reflet(a))
                p.setBrush(verre)
                p.setPen(QPen(theme.encre(70 if depot else 26), 1.0))
                p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rayon, rayon)
            # 3 petites icônes de la catégorie, à droite
            bureau = cat["cle"] == "_fichiers"
            membres = list(range(len(g.bureau.fichiers))) if bureau and g.bureau else g.membres(cat["cle"])
            cote = min(26 * k, r.height() - 20 * k)
            x = r.right() - 16 * k - cote
            for i in membres[:3]:
                ic = (g.bureau.icone(g.bureau.fichiers[i]["chemin"], self.devicePixelRatioF(), int(cote)) if bureau
                      else g.icone(i, self.devicePixelRatioF(), int(cote)))
                if ic is not None:
                    p.drawPixmap(QRectF(x, r.center().y() - cote / 2, cote, cote), ic, QRectF(ic.rect()))
                x -= cote + 6 * k
            p.setFont(fnt)
            p.setPen(theme.contraire(255) if actif else (BLANC if survol else theme.encre_douce(215)))
            fm = QFontMetricsF(fnt)
            largeur_nom = x - r.left() - 18 * k
            p.drawText(QRectF(r.left() + 18 * k, r.top(), largeur_nom, r.height() * 0.62 if r.height() > 48 * k else r.height()),
                       Qt.AlignmentFlag.AlignLeft | (Qt.AlignmentFlag.AlignBottom if r.height() > 48 * k else Qt.AlignmentFlag.AlignVCenter),
                       fm.elidedText(cat["nom"], Qt.TextElideMode.ElideRight, largeur_nom))
            if r.height() > 48 * k:
                p.setFont(petite)
                p.setPen(theme.contraire(150) if actif else theme.encre_douce(110))
                p.drawText(QRectF(r.left() + 18 * k, r.top() + r.height() * 0.6, largeur_nom, r.height() * 0.32),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                           f"{len(membres)} {'élément' if bureau else 'appli'}{'s' if len(membres) > 1 else ''}")
        r = self.zones.get("ajouter")
        if r is not None:
            stylo_tirets = QPen(theme.encre(60 if self._survol == "ajouter" else 34), 1.2)
            stylo_tirets.setStyle(Qt.PenStyle.DashLine)
            p.setPen(stylo_tirets)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 14 * k, 14 * k)
            p.setFont(police(13.5 * k))
            p.setPen(theme.encre_douce(200 if self._survol == "ajouter" else 130))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "+  Nouvelle catégorie")

    def _dessiner_titre(self, p):
        g, k = self.gestion, self.k
        z = self._zone_grille()
        x = getattr(self, "_x_grille", z.left()) + 24 * k
        filtre = self.recherche.text().strip()
        if filtre:
            titre = f"« {filtre} »"
        elif self.mode_bureau:
            titre = "Bureau"
        else:
            cat = next((c for c in g.rangement["categories"] if c["cle"] == g.onglet), None)
            titre = cat["nom"] if cat else ""
        nb = len(self.visibles)
        f = police(28 * k, gras=True)
        p.setFont(f)
        p.setPen(theme.encre_douce(240))
        lt = QFontMetricsF(f).horizontalAdvance(titre)
        y = z.top() - 66 * k
        p.drawText(QRectF(x, y, lt + 4, 42 * k), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, titre)
        if g.applis:
            p.setFont(police(14 * k))
            p.setPen(theme.encre_douce(120))
            p.drawText(QRectF(x + lt + 12 * k, y + 3 * k, 200 * k, 42 * k),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       f"{nb} {'élément' if self.mode_bureau else 'appli'}{'s' if nb > 1 else ''}")

    def _dessiner_grille(self, p):
        if self.mode_bureau:
            return self._dessiner_fichiers(p)
        g, k = self.gestion, self.k
        grille = self._zone_grille().adjusted(0, -140 * k, 0, 140 * k)
        cote = 58 * k
        fnt = police(12 * k)
        fm = QFontMetricsF(fnt)
        for i in self.visibles:
            r = self.zones.get(f"app:{i}")
            if r is None or not r.intersects(grille):
                continue
            nom = f"app:{i}"
            survol = self._survol == nom and self._glisse is None
            appui = self._appui == nom and self._glisse is None
            tuile = QRectF(r.center().x() - cote / 2, r.top() + 12 * k, cote, cote)
            if appui:
                tuile = tuile.adjusted(3 * k, 3 * k, -3 * k, -3 * k)
            if i == self._glisse:
                p.setOpacity(0.25)
            self._dessiner_tuile(p, tuile, i, survol)
            p.setFont(fnt)
            p.setPen(theme.encre_douce(235 if survol else 200))
            p.drawText(QRectF(r.left() + 4, tuile.bottom() + 8 * k, r.width() - 8, 18 * k), Qt.AlignmentFlag.AlignCenter,
                       fm.elidedText(g.applis[i]["nom"], Qt.TextElideMode.ElideRight, r.width() - 10))
            p.setOpacity(1.0)
        if not self.visibles:
            p.setFont(police(16 * k))
            p.setPen(GRIS)
            txt = ("Je range tes applis…" if not g.applis else
                   "Aucune appli ne correspond." if self.recherche.text().strip() else
                   "Catégorie vide : glisse une appli sur son rectangle.")
            p.drawText(self._zone_grille().adjusted(0, 0, 0, -200 * k), Qt.AlignmentFlag.AlignCenter, txt)

    def _dessiner_fichiers(self, p):
        g, k = self.gestion, self.k
        grille = self._zone_grille().adjusted(0, -140 * k, 0, 140 * k)
        cote = 58 * k
        fnt = police(12 * k)
        fm = QFontMetricsF(fnt)
        dpr = self.devicePixelRatioF()
        for i in self.visibles:
            nom = f"fic:{i}"
            r = self.zones.get(nom)
            if r is None or not r.intersects(grille) or i >= len(g.bureau.fichiers):
                continue
            f = g.bureau.fichiers[i]
            survol = self._survol == nom
            tuile = QRectF(r.center().x() - cote / 2, r.top() + 12 * k, cote, cote)
            if self._appui == nom:
                tuile = tuile.adjusted(3 * k, 3 * k, -3 * k, -3 * k)
            forme = QPainterPath()
            forme.addRoundedRect(tuile, tuile.width() * 0.26, tuile.width() * 0.26)
            verre = QLinearGradient(tuile.topLeft(), tuile.bottomLeft())
            verre.setColorAt(0.0, theme.reflet(30 if survol else 20))
            verre.setColorAt(1.0, theme.reflet(14 if survol else 7))
            p.fillPath(forme, verre)
            pm = g.bureau.icone(f["chemin"], dpr, int(cote * 0.66))
            if pm is not None:
                w, h = pm.width() / dpr, pm.height() / dpr
                img = os.path.splitext(f["chemin"])[1].lower() in accueil_plus.IMAGES
                if img:                                         # photo : elle remplit la tuile
                    p.save()
                    p.setClipPath(forme, Qt.ClipOperation.IntersectClip)
                    kk = max(cote / max(1, w), cote / max(1, h))
                    p.drawPixmap(QRectF(tuile.center().x() - w * kk / 2, tuile.center().y() - h * kk / 2, w * kk, h * kk),
                                 pm, QRectF(pm.rect()))
                    p.restore()
                else:
                    p.drawPixmap(QRectF(tuile.center().x() - w / 2, tuile.center().y() - h / 2, w, h), pm, QRectF(pm.rect()))
            p.setFont(fnt)
            p.setPen(theme.encre_douce(235 if survol else 200))
            p.drawText(QRectF(r.left() + 4, tuile.bottom() + 8 * k, r.width() - 8, 18 * k), Qt.AlignmentFlag.AlignCenter,
                       fm.elidedText(f["nom"], Qt.TextElideMode.ElideMiddle, r.width() - 10))
        if not self.visibles:
            p.setFont(police(16 * k))
            p.setPen(GRIS)
            p.drawText(self._zone_grille().adjusted(0, 0, 0, -200 * k), Qt.AlignmentFlag.AlignCenter, "Ton Bureau est vide.")

    def _dessiner_tuile(self, p, tuile, i, survol):
        k = self.k
        rayon = tuile.width() * 0.26
        forme = QPainterPath()
        forme.addRoundedRect(tuile, rayon, rayon)
        jaquette = self.gestion.jaquette(i, self.devicePixelRatioF(), int(tuile.width()))
        if jaquette is not None:
            p.save()
            p.setClipPath(forme, Qt.ClipOperation.IntersectClip)
            p.drawPixmap(tuile, jaquette, QRectF(jaquette.rect()))
            p.restore()
            if survol:
                p.fillPath(forme, theme.encre(30))
        else:
            verre = QLinearGradient(tuile.topLeft(), tuile.bottomLeft())
            verre.setColorAt(0.0, theme.reflet(30 if survol else 20))
            verre.setColorAt(1.0, theme.reflet(14 if survol else 7))
            p.fillPath(forme, verre)
            taille = tuile.width() * 0.62
            ic = self.gestion.icone(i, self.devicePixelRatioF(), int(taille))
            cible = QRectF(tuile.center().x() - taille / 2, tuile.center().y() - taille / 2, taille, taille)
            if ic is not None:
                p.drawPixmap(cible, ic, QRectF(ic.rect()))
            else:
                f = police(tuile.height() * 0.42, fin=True)
                p.setFont(f)
                p.setPen(theme.encre_douce(220))
                p.drawText(tuile, Qt.AlignmentFlag.AlignCenter, (self.gestion.applis[i]["nom"] or "?")[0].upper())
        bord = QLinearGradient(tuile.topLeft(), tuile.bottomLeft())
        bord.setColorAt(0.0, theme.reflet(90 if survol else 60))
        bord.setColorAt(1.0, theme.reflet(12))
        p.setPen(QPen(bord, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(tuile.adjusted(0.5, 0.5, -0.5, -0.5), rayon, rayon)

    def _dessiner_barre_defil(self, p):
        if self._defil_max <= 0:
            return
        z = self._zone_grille()
        total = z.height() + self._defil_max
        h = max(50.0, z.height() * z.height() / total)
        y = z.top() + (z.height() - h) * (self._defil / self._defil_max)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.encre(46))
        p.drawRoundedRect(QRectF(z.right() + 8 * self.k, y, 4, h), 2, 2)

    def _dessiner_fantome(self, p):
        c, k = self._glisse_pos, self.k
        tuile = QRectF(c.x() - 30 * k, c.y() - 30 * k, 60 * k, 60 * k)
        p.setOpacity(0.9)
        self._dessiner_tuile(p, tuile, self._glisse, True)
        p.setOpacity(1.0)

    # --- colonne de droite
    def _dessiner_droite(self, p):
        k = self.k
        s = self.gestion.surveillance
        perf, taches = self._cartes_droite()
        pad = 22 * k
        # ---------- performances
        titre_carte(p, QRectF(perf.left() + pad, perf.top() + 16 * k, perf.width() - 2 * pad, 26 * k),
                    "Performances", s.gpu_nom if s and s.gpu_nom else "", k)
        jauges = [("Processeur", s.cpu if s else None, ""), ("Mémoire", s.ram if s else None, s.ram_txt if s else "")]
        if s and s.gpu is not None:
            jauges.append(("Carte graph.", s.gpu["charge"], f"{s.gpu['temp']} °C"))
        lc = (perf.width() - 2 * pad) / len(jauges)
        rayon = min(44 * k, lc / 2 - 12 * k)
        for n, (nom, val, detail) in enumerate(jauges):
            cx = perf.left() + pad + lc * (n + 0.5)
            cy = perf.top() + 60 * k + rayon
            anneau(p, QPointF(cx, cy), rayon, val, k)
            texte_centre(p, QRectF(cx - rayon, cy - 14 * k, 2 * rayon, 28 * k),
                         "…" if val is None else f"{round(val * 100)}%", police(19 * k, gras=True), BLANC)
            texte_centre(p, QRectF(cx - lc / 2, cy + rayon + 8 * k, lc, 18 * k), nom, police(12.5 * k), GRIS)
            if detail:
                texte_centre(p, QRectF(cx - lc / 2, cy + rayon + 26 * k, lc, 16 * k), detail, police(11.5 * k), GRIS_PALE)
        # courbe du processeur (2 dernières minutes)
        y0 = perf.top() + 60 * k + 2 * rayon + 58 * k
        courbe = QRectF(perf.left() + pad, y0, perf.width() - 2 * pad, 44 * k)
        if s and len(s.historique_cpu) > 1:
            dessiner_courbe(p, courbe, s.historique_cpu)
        # réseau + disque
        y1 = courbe.bottom() + 14 * k
        if s and s.reseau is not None:
            from surveillance import debit
            ligne_info(p, QRectF(perf.left() + pad, y1, perf.width() - 2 * pad, 20 * k), "Réseau",
                       f"↓ {debit(s.reseau[0])}    ↑ {debit(s.reseau[1])}", k)
            y1 += 26 * k
        if s and s.disque is not None:
            ligne_info(p, QRectF(perf.left() + pad, y1, perf.width() - 2 * pad, 20 * k), "Disque C:", s.disque_txt, k)
        # ---------- gestionnaire de tâches
        titre_carte(p, QRectF(taches.left() + pad, taches.top() + 16 * k, taches.width() - 2 * pad, 26 * k),
                    "Gestionnaire de tâches", "Mémoire", k)
        if s is None or not s.avec_psutil:
            texte_centre(p, QRectF(taches.left(), taches.top() + 60 * k, taches.width(), 60 * k),
                         "Pour l'activer : python -m pip install psutil", police(13 * k), GRIS)
            return
        if not self._lignes_taches:
            texte_centre(p, QRectF(taches.left(), taches.top() + 60 * k, taches.width(), 40 * k),
                         "Mesure en cours…", police(13 * k), GRIS_PALE)
        ram_max = max((pr["ram"] for _r, pr in self._lignes_taches), default=1) or 1
        for n, (r, pr) in enumerate(self._lignes_taches):
            survol = self._survol == f"tache:{n}"
            if survol:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.encre(18))
                p.drawRoundedRect(r, 12 * k, 12 * k)
            ic = self.gestion.icone_exe(pr["exe"], self.devicePixelRatioF(), int(24 * k))
            p.drawPixmap(QRectF(r.left() + 10 * k, r.center().y() - 12 * k, 24 * k, 24 * k), ic, QRectF(ic.rect()))
            lnom = r.width() - 10 * k - 34 * k - 150 * k
            nb = f"  ×{len(pr['pids'])}" if len(pr["pids"]) > 1 else ""
            p.setFont(police(13.5 * k))
            p.setPen(BLANC)
            fm = QFontMetricsF(p.font())
            nom_txt = fm.elidedText(pr["joli"], Qt.TextElideMode.ElideRight, lnom - fm.horizontalAdvance(nb))
            p.drawText(QRectF(r.left() + 44 * k, r.top(), lnom, r.height() - 8 * k),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, nom_txt)
            if nb:
                p.setPen(GRIS_PALE)
                p.drawText(QRectF(r.left() + 44 * k + fm.horizontalAdvance(nom_txt), r.top(), 60 * k, r.height() - 8 * k),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, nb)
            # petite barre de mémoire sous le nom
            barre = QRectF(r.left() + 44 * k, r.bottom() - 12 * k, lnom, 3 * k)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.encre(18))
            p.drawRoundedRect(barre, 1.5 * k, 1.5 * k)
            p.setBrush(theme.encre_douce(150))
            p.drawRoundedRect(QRectF(barre.left(), barre.top(), max(3 * k, barre.width() * pr["ram"] / ram_max), barre.height()),
                              1.5 * k, 1.5 * k)
            # chiffres
            p.setFont(police(12.5 * k))
            p.setPen(GRIS)
            p.drawText(QRectF(r.right() - 150 * k, r.top(), 60 * k, r.height()),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{pr['cpu']:.0f} %")
            p.setPen(BLANC)
            p.drawText(QRectF(r.right() - 86 * k, r.top(), 74 * k, r.height()),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, taille_memoire(pr["ram"]))


# --------------------------------------------------------------------------
# Petits outils de dessin
# --------------------------------------------------------------------------
def plaque_verre(p, r, rayon):
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    verre = QLinearGradient(r.topLeft(), r.bottomLeft())
    verre.setColorAt(0.0, theme.reflet(18))
    verre.setColorAt(1.0, theme.reflet(8))
    p.setBrush(verre)
    p.drawRoundedRect(r, rayon, rayon)
    bord = QLinearGradient(r.topLeft(), r.bottomLeft())
    bord.setColorAt(0.0, theme.reflet(80))
    bord.setColorAt(0.2, theme.reflet(26))
    bord.setColorAt(1.0, theme.reflet(12))
    p.setPen(QPen(bord, 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rayon, rayon)
    p.restore()


def titre_carte(p, r, titre, droite, k):
    p.setFont(police(15 * k, gras=True))
    p.setPen(theme.encre_douce(230))
    p.drawText(r, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, titre)
    if droite:
        p.setFont(police(12 * k))
        p.setPen(GRIS_PALE)
        p.drawText(r, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, droite)


def texte_centre(p, r, chaine, fnt, couleur):
    p.setFont(fnt)
    p.setPen(couleur)
    p.drawText(r, Qt.AlignmentFlag.AlignCenter, chaine)


def ligne_info(p, r, nom, valeur, k):
    p.setFont(police(13 * k))
    p.setPen(GRIS)
    p.drawText(r, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, nom)
    p.setPen(BLANC)
    p.drawText(r, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, valeur)


def anneau(p, c, rayon, valeur, k):
    """Jauge ronde : un anneau gris, et l'arc blanc qui se remplit (rouge doux au-dessus de 90 %)."""
    epais = max(3.0, 5 * k)
    r = QRectF(c.x() - rayon, c.y() - rayon, 2 * rayon, 2 * rayon)
    stylo_fond = QPen(theme.encre(26), epais)
    p.setPen(stylo_fond)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(r)
    if valeur is None:
        return
    couleur = QColor(255, 118, 108) if valeur > 0.9 else theme.encre_douce(235)
    stylo = QPen(couleur, epais)
    stylo.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(stylo)
    p.drawArc(r, 90 * 16, -int(360 * 16 * max(0.01, min(1.0, valeur))))


def dessiner_courbe(p, r, valeurs):
    chemin = QPainterPath()
    n = len(valeurs)
    for i, v in enumerate(valeurs):
        x = r.left() + r.width() * i / max(1, 59)
        y = r.bottom() - r.height() * max(0.0, min(1.0, v))
        chemin.moveTo(x, y) if i == 0 else chemin.lineTo(x, y)
    zone = QPainterPath(chemin)
    zone.lineTo(r.left() + r.width() * (n - 1) / 59, r.bottom())
    zone.lineTo(r.left(), r.bottom())
    zone.closeSubpath()
    degrade = QLinearGradient(r.topLeft(), r.bottomLeft())
    degrade.setColorAt(0.0, theme.reflet(40))
    degrade.setColorAt(1.0, theme.reflet(0))
    p.fillPath(zone, degrade)
    stylo = QPen(theme.encre_douce(200), 1.4)
    p.setPen(stylo)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(chemin)


def taille_memoire(octets):
    if octets >= 2 ** 30:
        return f"{octets / 2 ** 30:.1f} Go"
    return f"{octets / 2 ** 20:.0f} Mo"


def glyphe_champ(type_, taille, dpr):
    """Petite icône dans les barres de recherche : un globe (web) ou une loupe (applis)."""
    pm = QPixmap(int(taille * dpr), int(taille * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    stylo = QPen(theme.encre_douce(190), max(1.2, taille * 0.07))
    stylo.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(stylo)
    s = taille
    if type_ == "globe":
        r = QRectF(s * 0.16, s * 0.16, s * 0.68, s * 0.68)
        p.drawEllipse(r)
        p.drawEllipse(QRectF(s * 0.36, s * 0.16, s * 0.28, s * 0.68))
        p.drawLine(QPointF(s * 0.16, s * 0.5), QPointF(s * 0.84, s * 0.5))
    else:
        p.drawEllipse(QRectF(s * 0.18, s * 0.18, s * 0.46, s * 0.46))
        p.drawLine(QPointF(s * 0.57, s * 0.57), QPointF(s * 0.8, s * 0.8))
    p.end()
    return pm


# ==========================================================================
# 7. Le module : les données, les menus, Win+D
# ==========================================================================
class TableauDeBord(QObject):
    """Module « tableau_de_bord » = l'écran d'accueil. Service noyau.services['tableau_de_bord']."""

    def __init__(self, noyau):
        super().__init__()
        self.noyau = noyau
        self.applis = []
        self.rangement = charger_rangement()
        self.onglet = self.rangement.get("onglet") or "jeux"
        self.fenetres = {}
        self._icones = {}
        self._jaquettes = {}
        self._image_fond = None
        self._reduites = []
        self._lecteur = _Lecteur()
        self._lecteur.fini.connect(self._applis_lues)
        self._derniere_lecture = 0.0
        self._icones_exe = {}
        self._groupes = None
        self.surveillance = None
        self.bureau = None             # fichiers du Bureau Windows (onglet « Bureau »)
        self.vivant = None             # météo + musique sous l'heure

    # ------------------------------------------------------------------ module
    def demarrer(self):
        self.noyau.services["tableau_de_bord"] = self
        try:
            from surveillance import Surveillance
            self.surveillance = Surveillance()
            self.surveillance.leger = bool(self.noyau.reglage("mode_leger"))
            self.surveillance.mis_a_jour.connect(self._mesures_recues, Qt.ConnectionType.QueuedConnection)
        except Exception as e:
            log.warning("Accueil : surveillance du PC indisponible (%s).", e)
        # Les mesures du PC ne tournent QUE quand l'accueil se voit (pas en jeu, pas sous tes fenêtres)
        self._visibilite = QTimer(self, interval=2000)
        self._visibilite.setTimerType(Qt.TimerType.CoarseTimer)
        self._visibilite.timeout.connect(self._verifier_visibilite)
        self._visibilite.start()
        self.noyau.plein_ecran_change.connect(self._plein_ecran)
        app = QGuiApplication.instance()
        app.screenAdded.connect(lambda _e: QTimer.singleShot(500, self._reconstruire))
        app.screenRemoved.connect(lambda _e: QTimer.singleShot(500, self._reconstruire))
        app.primaryScreenChanged.connect(lambda _e: QTimer.singleShot(500, self._reconstruire))
        self.noyau.config_changee.connect(self._reconstruire)
        try:
            self.bureau = accueil_plus.BureauFichiers()
            self.bureau.leger = bool(self.noyau.reglage("mode_leger"))
            self.bureau.change.connect(self.rafraichir)
        except Exception as e:
            log.info("Accueil : fichiers du Bureau indisponibles (%s).", e)
        try:
            self.vivant = accueil_plus.Vivant(self.noyau)
            self.vivant.change.connect(
                lambda: [f.update(f._rect_heure().toRect()) for f in self.fenetres.values()])
        except Exception as e:
            log.info("Accueil : météo / musique indisponibles (%s).", e)
        self._reconstruire()
        self._lecteur.lancer()
        self._derniere_lecture = time.monotonic()

    def _plein_ecran(self, ecran):
        """En jeu : l'accueil se met en pause complète (plus aucun minuteur)."""
        en_jeu = ecran is not None
        for t in [self._visibilite] + [x for f in self.fenetres.values() for x in (f._heure, f._z)]:
            t.stop() if en_jeu else t.start()
        if en_jeu:
            for f in self.fenetres.values():
                f.animer(False)
                # le jeu cache l'accueil : on rend sa mémoire (redessiné une fois au retour)
                f._fond = None
                f._scene = None
                f._fondus = None
                f._marbre = None
        if en_jeu and self.surveillance is not None:
            self.surveillance.activer(False)

    def arreter(self):
        self.noyau.services.pop("tableau_de_bord", None)
        if self.surveillance is not None:
            self.surveillance.arreter()
        for f in self.fenetres.values():
            f.close()
        self.fenetres = {}
        self._restaurer_fenetres()

    def _ecrans_voulus(self):
        if self.noyau.reglage("accueil_tous_les_ecrans"):
            return list(QGuiApplication.screens())
        return [QGuiApplication.primaryScreen()]

    def _reconstruire(self):
        voulus = self._ecrans_voulus()
        for ecran in list(self.fenetres):
            if ecran not in voulus:
                self.fenetres.pop(ecran).close()
        classe = Accueil
        if (self.noyau.reglage("accueil_style") or "dashboard") == "dashboard":
            try:
                from accueil_dashboard import AccueilDashboard
                classe = AccueilDashboard
            except Exception as e:
                log.warning("Accueil dashboard indisponible (%s) : accueil en colonnes.", e)
        for ecran in voulus:
            f = self.fenetres.get(ecran)
            if f is not None and type(f) is not classe:          # le style a changé dans les Réglages
                f.close()
                f = None
            if f is None:
                f = classe(self, ecran)
                self.fenetres[ecran] = f
            f.installer()

    def relire(self):
        self._derniere_lecture = time.monotonic()
        self._lecteur.lancer()

    def _mesures_recues(self):
        for f in self.fenetres.values():
            f.surveillance_maj()

    def _verifier_visibilite(self):
        # Un jeu qui change la résolution (ou Windows qui change la mise à l'échelle) peut laisser
        # l'accueil à l'ancienne taille : il déborde de l'écran. On le recale tout seul.
        if not getattr(self.noyau, "plein_ecran", False):
            for ecran, f in list(self.fenetres.items()):
                try:
                    cible = ecran.geometry().getRect()
                    if f.geometry().getRect() != cible and getattr(f, "_recale_vers", None) != cible:
                        f._recale_vers = cible              # une seule tentative par taille (pas de boucle)
                        log.info("Accueil : taille de l'écran changée (%s → %s), je le recale.",
                                 f.geometry().getRect(), ecran.geometry().getRect())
                        f.installer()
                    elif f.geometry().getRect() == cible:
                        f._recale_vers = None
                except RuntimeError:                 # écran débranché entre-temps
                    pass
        visible = self.accueil_visible()
        anime = visible and bool(self.noyau.reglage("fond_anime")) and not getattr(self.noyau, "mode_jeu", False)
        for f in self.fenetres.values():
            f.animer(anime)
        if self.surveillance is None:
            return
        if visible and not getattr(self, "_surv_active", False):
            # on laisse l'accueil réapparaître d'abord, les mesures reprennent juste après
            QTimer.singleShot(700, lambda: self.surveillance.activer(self.accueil_visible()))
        elif not visible:
            self.surveillance.activer(False)
        self._surv_active = visible

    def accueil_visible(self):
        """Vrai si on voit l'accueil : il est au premier plan, ou aucune fenêtre ne le recouvre."""
        if _u32 is None:
            return True
        if getattr(self.noyau, "plein_ecran", False):
            return False
        fg = _u32.GetForegroundWindow()
        if fg:
            buf = ctypes.create_unicode_buffer(32)
            _u32.GetClassNameW(fg, buf, 32)
            if buf.value in ("Progman", "WorkerW") or wa.pid_fenetre(fg) == os.getpid():
                return True
            if _u32.IsZoomed(fg):
                return False                        # la fenêtre devant est agrandie : elle cache tout
        return True

    def icone_exe(self, exe, dpr, taille):
        cle = (exe, taille)
        if cle not in self._icones_exe:
            self._icones_exe[cle] = charger_icone(exe, os.path.basename(exe), int(taille * dpr))
        return self._icones_exe[cle]

    def liberer_image_fond(self):
        """Le fond est dessiné : on libère la grosse image de marbre (~20 Mo de mémoire en moins)."""
        if all(f._fond is not None for f in self.fenetres.values()):
            self._image_fond = None

    def image_fond(self):
        if self._image_fond is None:
            for nom in ("marbre_accueil.jpg", "marbre_noir.jpg"):
                chemin = theme.fichier_marbre(nom)
                if os.path.isfile(chemin):
                    # décodée directement à la taille utile (pas l'image 2880×1800 entière en mémoire)
                    lecteur = QImageReader(chemin)
                    taille = lecteur.size()
                    k = 0.5 if self.noyau.reglage("mode_leger") else 1.0
                    W = max((e.geometry().width() * e.devicePixelRatio() * k for e in QGuiApplication.screens()), default=1920)
                    H = max((e.geometry().height() * e.devicePixelRatio() * k for e in QGuiApplication.screens()), default=1080)
                    if taille.isValid() and taille.width() > 0:
                        e = max(W / taille.width(), H / taille.height())
                        if e < 1:
                            lecteur.setScaledSize(QSize(max(1, int(taille.width() * e + 1)), max(1, int(taille.height() * e + 1))))
                    self._image_fond = QPixmap.fromImage(lecteur.read())
                    break
            else:
                self._image_fond = QPixmap()
        return None if self._image_fond.isNull() else self._image_fond

    # ------------------------------------------------------------------ données
    def _applis_lues(self, applis):
        if not applis and self.applis:
            return
        self.applis = applis
        for a in self.applis:
            a["_cle"] = a["nom"].lower()
            a["_auto"] = categorie_auto(a)
        self._icones = {}
        self._jaquettes = {}
        self._groupes = None
        lanceur = self.noyau.services.get("lanceur")
        if lanceur is not None and hasattr(lanceur, "recevoir_applis"):
            lanceur.recevoir_applis(applis)
        if not any(c["cle"] == self.onglet for c in self.onglets()):
            self.onglet = self.onglets()[0]["cle"] if self.onglets() else "jeux"
        self.rafraichir()

    def categorie_de(self, a):
        cle = self.rangement["perso"].get(a["_cle"])
        if cle and any(c["cle"] == cle for c in self.rangement["categories"]):
            return cle
        return a["_auto"]

    def membres(self, cle):
        """Les applis d'une catégorie (calculé une fois, puis gardé jusqu'au prochain changement)."""
        if self._groupes is None:
            masquees = set(self.rangement["masquees"])
            groupes = {}
            for i, a in enumerate(self.applis):
                if a["_cle"] in masquees or (a.get("cachee") and a["_cle"] not in self.rangement["perso"]):
                    continue
                groupes.setdefault(self.categorie_de(a), []).append(i)
            self._groupes = groupes
        return self._groupes.get(cle, [])

    def onglets(self):
        """Les catégories qui ont des applis (et celles que tu as créées, même vides). + « Bureau » en premier."""
        bureau = ([{"cle": "_fichiers", "nom": "Bureau"}]
                  if self.bureau is not None and self.bureau.fichiers and self.noyau.reglage("accueil_bureau") else [])
        if not self.applis:
            return bureau + [c for c in self.rangement["categories"] if c["cle"] == "jeux"]
        return bureau + [c for c in self.rangement["categories"]
                         if c["cle"].startswith("perso_") or self.membres(c["cle"])]

    # ------------------------------------------------------------------ fichiers du Bureau
    def ouvrir_fichier(self, n):
        if self.bureau is None or n >= len(self.bureau.fichiers):
            return
        for f in self.fenetres.values():
            f.recherche.clear()
        chemin = self.bureau.fichiers[n]["chemin"]
        exp = self.noyau.services.get("explorateur")
        if exp is not None and os.path.isdir(chemin):
            exp.ouvrir(chemin)                                      # dossier → explorateur Aura
            return
        try:
            os.startfile(chemin)
        except OSError as e:
            log.info("Bureau : ouverture impossible (%s).", e)

    def glisser_fichier(self, parent, n):
        """Glisser un fichier de l'accueil vers une autre appli (Discord, navigateur, île…)."""
        if self.bureau is None or n >= len(self.bureau.fichiers):
            return
        from PySide6.QtCore import QMimeData, QUrl
        from PySide6.QtGui import QDrag
        f = self.bureau.fichiers[n]
        donnees = QMimeData()
        donnees.setUrls([QUrl.fromLocalFile(f["chemin"])])
        drag = QDrag(parent)
        drag.setMimeData(donnees)
        pm = self.bureau.icone(f["chemin"], parent.devicePixelRatioF(), 48)
        if pm is not None:
            drag.setPixmap(pm)
        drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.LinkAction, Qt.DropAction.CopyAction)

    def menu_fichier(self, parent, n, pos_globale):
        if self.bureau is None or n >= len(self.bureau.fichiers):
            return
        f = self.bureau.fichiers[n]
        menu = MenuMarbre(parent)
        titre = menu.addAction(f["nom"])
        titre.setEnabled(False)
        menu.addSeparator()
        ouvrir = menu.addAction("Ouvrir")
        montrer = menu.addAction("Afficher dans l'Explorateur")
        copier = menu.addAction("Copier le chemin")
        choix = menu.exec(pos_globale)
        if choix is ouvrir:
            self.ouvrir_fichier(n)
        elif choix is montrer:
            exp = self.noyau.services.get("explorateur")
            if exp is not None:
                exp.ouvrir(os.path.dirname(f["chemin"]))
            else:
                subprocess.Popen(["explorer.exe", "/select,", f["chemin"]])
        elif choix is copier:
            QGuiApplication.clipboard().setText(f["chemin"])

    def icone(self, i, dpr, taille):
        if i not in self._icones:
            a = self.applis[i]
            source = a.get("icone") or (a["cible"] if a["cible"] and os.path.isfile(a["cible"]) else a["chemin"])
            if not source:
                self._icones[i] = None
            else:
                pm = charger_icone(source, a["nom"], int(taille * dpr))
                self._icones[i] = pm
        return self._icones[i]

    def jaquette(self, i, dpr, taille):
        """Jeux Steam : la jaquette du jeu remplit la tuile (bien plus joli que la petite icône)."""
        a = self.applis[i]
        chemin = a.get("jaquette")
        if not chemin:
            return None
        if i not in self._jaquettes:
            pm = QPixmap(chemin)
            if pm.isNull():
                self._jaquettes[i] = None
            else:
                c = min(pm.width(), pm.height())
                carre = pm.copy((pm.width() - c) // 2, int((pm.height() - c) * 0.3), c, c)
                self._jaquettes[i] = carre.scaled(int(taille * dpr), int(taille * dpr),
                                                  Qt.AspectRatioMode.IgnoreAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation)
        return self._jaquettes[i]

    def rafraichir(self):
        self._groupes = None
        for f in self.fenetres.values():
            f.disposer()

    def enregistrer(self):
        self.rangement["onglet"] = self.onglet
        enregistrer_rangement(self.rangement)

    def choisir_onglet(self, cle):
        self.onglet = cle
        for f in self.fenetres.values():
            f._aller(0, anime=False)
        self.enregistrer()
        self.rafraichir()

    def ranger(self, i, cle):
        if cle == "_fichiers":
            return
        a = self.applis[i]
        if cle == a["_auto"] and not a.get("cachee"):
            self.rangement["perso"].pop(a["_cle"], None)
        else:
            self.rangement["perso"][a["_cle"]] = cle
        if a["_cle"] in self.rangement["masquees"]:
            self.rangement["masquees"].remove(a["_cle"])
        self.enregistrer()
        self.rafraichir()

    # ------------------------------------------------------------------ actions
    def lancer(self, i):
        a = self.applis[i]
        for f in self.fenetres.values():
            f.recherche.clear()
        self._reduites = []
        if a.get("steam") and not a["chemin"]:
            os.startfile(f"steam://rungameid/{a['steam']}")
        elif a["id"]:
            wa.lancer("explorer.exe", ["shell:AppsFolder\\" + a["id"]])
        else:
            wa.lancer(a["chemin"])

    def _fenetre_ici(self):
        ecran = QGuiApplication.screenAt(QCursor.pos())
        return self.fenetres.get(ecran) or self.fenetres.get(QGuiApplication.primaryScreen()) \
            or next(iter(self.fenetres.values()), None)

    def basculer(self, ecran=None, recherche=False):
        """Win+D / bouton grille : tout réduire pour voir l'accueil ; encore une fois → tout revient."""
        if time.monotonic() - self._derniere_lecture > 900:     # nouvelles applis ? (au plus toutes les 15 min)
            self.relire()
        ouvertes = [] if _u32 is None else [
            f["hwnd"] for f in wa.lister_fenetres(pid_a_exclure=os.getpid()) if not _u32.IsIconic(f["hwnd"])]
        f = self.fenetres.get(ecran) if ecran is not None else None
        f = f or self._fenetre_ici()
        if ouvertes:
            self._reduites = ouvertes
            for h in ouvertes:
                _u32.ShowWindowAsync(h, 6)                       # réduire
            if f is not None:
                QTimer.singleShot(120, f.focus_recherche if recherche else lambda: (f.activateWindow(),
                                                                                     wa.activer(int(f.winId()))))
        elif recherche and f is not None:
            f.focus_recherche()
        else:
            self._restaurer_fenetres()

    def montrer_recherche(self):
        """Win+Q : l'accueil devant, la recherche prête à taper."""
        self.basculer(recherche=True)

    def _restaurer_fenetres(self):
        if _u32 is None:
            return
        reduites, self._reduites = self._reduites, []
        for h in reversed(reduites):
            if _u32.IsWindow(h) and _u32.IsIconic(h):
                _u32.ShowWindowAsync(h, 4)                       # ré-afficher sans voler le focus
        if reduites and _u32.IsWindow(reduites[0]):
            QTimer.singleShot(150, lambda: wa.activer(reduites[0]))

    def nouvelle_categorie(self, parent, puis_ranger=None):
        nom = demander_texte(parent, "Nouvelle catégorie", "Nom de la catégorie :")
        if not nom:
            return None
        n = 1
        while any(c["cle"] == f"perso_{n}" for c in self.rangement["categories"]):
            n += 1
        cle = f"perso_{n}"
        autres = [c for c in self.rangement["categories"] if c["cle"] == "autres"]
        reste = [c for c in self.rangement["categories"] if c["cle"] != "autres"]
        self.rangement["categories"] = reste + [{"cle": cle, "nom": nom}] + autres
        if puis_ranger is not None:
            self.ranger(puis_ranger, cle)
        self.onglet = cle if puis_ranger is None else self.onglet
        self.enregistrer()
        self.rafraichir()
        return cle

    # ------------------------------------------------------------------ menus
    def menu_appli(self, parent, i, pos_globale):
        a = self.applis[i]
        menu = MenuMarbre(parent)
        menu.setStyleSheet(STYLE_MENU)
        ouvrir = menu.addAction("Ouvrir")
        epingler = menu.addAction("Épingler au dock") if a["cible"].lower().endswith(".exe") else None
        volets = self.noyau.services.get("volets")
        favori = menu.addAction("Ajouter aux favoris du volet") if volets is not None else None
        menu.addSeparator()
        sous = menu.addMenu("Déplacer vers")
        sous.setStyleSheet(STYLE_MENU)
        actuelle = self.categorie_de(a)
        actions = {}
        for c in self.rangement["categories"]:
            act = sous.addAction(("✓  " if c["cle"] == actuelle else "     ") + c["nom"])
            actions[act] = c["cle"]
        sous.addSeparator()
        nouvelle = sous.addAction("Nouvelle catégorie…")
        retour_auto = menu.addAction("Remettre le rangement auto") if a["_cle"] in self.rangement["perso"] else None
        masquer = menu.addAction("Masquer de l'accueil")
        choix = menu.exec(pos_globale)
        if choix is None:
            return
        if choix is ouvrir:
            self.lancer(i)
        elif choix is epingler:
            self.noyau.epingler(a["nom"], a["cible"], a["args"].split() if a["args"] else [])
        elif choix is favori:
            volets.ajouter_favori(a)
        elif choix in actions:
            self.ranger(i, actions[choix])
        elif choix is nouvelle:
            self.nouvelle_categorie(parent, puis_ranger=i)
        elif choix is retour_auto:
            self.rangement["perso"].pop(a["_cle"], None)
            self.enregistrer()
            self.rafraichir()
        elif choix is masquer:
            self.rangement["perso"].pop(a["_cle"], None)
            if a["_cle"] not in self.rangement["masquees"]:
                self.rangement["masquees"].append(a["_cle"])
            self.enregistrer()
            self.rafraichir()

    def menu_onglet(self, parent, cle, pos_globale):
        if cle == "_fichiers":
            return
        cats = self.rangement["categories"]
        idx = next(k for k, c in enumerate(cats) if c["cle"] == cle)
        menu = MenuMarbre(parent)
        menu.setStyleSheet(STYLE_MENU)
        renommer = menu.addAction("Renommer…")
        gauche = menu.addAction("Décaler à gauche") if idx > 0 else None
        droite = menu.addAction("Décaler à droite") if idx < len(cats) - 1 else None
        supprimer = menu.addAction("Supprimer la catégorie") if cle.startswith("perso_") else None
        choix = menu.exec(pos_globale)
        if choix is None:
            return
        if choix is renommer:
            nom = demander_texte(parent, "Renommer", "Nouveau nom :", cats[idx]["nom"])
            if nom:
                cats[idx]["nom"] = nom
        elif choix is gauche:
            cats[idx - 1], cats[idx] = cats[idx], cats[idx - 1]
        elif choix is droite:
            cats[idx + 1], cats[idx] = cats[idx], cats[idx + 1]
        elif choix is supprimer:
            cats.pop(idx)
            self.rangement["perso"] = {k: v for k, v in self.rangement["perso"].items() if v != cle}
            if self.onglet == cle:
                self.onglet = "jeux"
        self.enregistrer()
        self.rafraichir()

    def menu_fond(self, parent, pos_globale):
        menu = MenuMarbre(parent)
        menu.setStyleSheet(STYLE_MENU)
        nouvelle = menu.addAction("Nouvelle catégorie…")
        reafficher = menu.addAction(f"Réafficher les applis masquées ({len(self.rangement['masquees'])})") \
            if self.rangement["masquees"] else None
        tout_auto = menu.addAction("Tout remettre en rangement auto")
        menu.addSeparator()
        relire = menu.addAction("Relire la liste des applis")
        choix = menu.exec(pos_globale)
        if choix is None:
            return
        if choix is nouvelle:
            self.nouvelle_categorie(parent)
            return
        if choix is relire:
            self._lecteur.lancer()
            return
        if choix is reafficher:
            self.rangement["masquees"] = []
        elif choix is tout_auto:
            self.rangement["perso"] = {}
        self.enregistrer()
        self.rafraichir()
