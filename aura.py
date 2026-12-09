# -*- coding: utf-8 -*-
"""
aura.py — Le chef d'orchestre d'Aura.

Il fait 4 choses :
  1. Lire config.json (et le relire tout seul quand tu le modifies).
  2. Le « Gardien » : cacher la barre Windows et la remettre TOUJOURS en partant.
  3. Le « Noyau » : il suit les fenêtres ouvertes et prévient tout le monde
     (dock aujourd'hui, tableau de bord Jarvis et Dynamic Island demain)
     grâce à des « signaux ». Chaque module écoute ce qui l'intéresse.
  4. Démarrer les modules listés dans MODULES (pour l'instant : le dock).

Lancer :  python aura.py      (avec une console, pratique pour voir les messages)
          pythonw aura.py     (sans console, une fois que tout marche)
"""

import atexit
import copy
import importlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import traceback

DOSSIER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, DOSSIER)

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal, Qt, QMetaObject  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import windows_api as wa  # noqa: E402
import restaurer_barre  # noqa: E402

FICHIER_CONFIG = os.path.join(DOSSIER, "config.json")
FICHIER_LOG = os.path.join(DOSSIER, "aura.log")

# --------------------------------------------------------------------------
# Les modules d'Aura. Pour en ajouter un plus tard, on ajoute une ligne ici :
#   ("tableau_de_bord", "TableauDeBord"),   → fichier tableau_de_bord.py
#   ("dynamic_island", "DynamicIsland"),    → fichier dynamic_island.py
# Chaque module reçoit le Noyau et a deux méthodes : demarrer() et arreter().
# On peut les activer / désactiver dans config.json → "modules".
# --------------------------------------------------------------------------
MODULES = [
    ("systeme", "Systeme"),          # musique, son, réseau (doit démarrer avant le dock)
    ("tableau_de_bord", "TableauDeBord"),   # l'écran d'accueil (en premier : il cache le bureau Windows au plus vite)
    ("lanceur", "Lanceur"),
    ("panneaux", "Panneaux"),        # centre de contrôle + calendrier (remplacent ceux de Windows)
    ("bulles", "Bulles"),            # bulles de notification en marbre
    ("volets", "Volets"),            # menus glissants de widgets aux bords de l'écran (Win+W)
    ("dock", "Dock"),
    ("dynamic_island", "DynamicIsland"),   # le petit rond en haut de l'écran qui se déplie au survol
    ("alttab", "AltTab"),            # Alt+Tab en marbre avec aperçus en direct
    ("aimant", "Aimant"),            # fenêtres aimantées (Win+flèches, glisser au bord)
    ("capture", "Capture"),          # capture d'écran maison (Win+Maj+S)
    ("video", "CaptureVideo"),       # captures vidéo (Win+Maj+R, ffmpeg)
    ("economiseur", "Economiseur"),  # économiseur d'écran marbre
    ("maj", "MisesAJour"),           # mises à jour automatiques (GitHub)
    ("remote", "Remote"),            # Aura Remote : télécommande sur le téléphone
    ("stats", "StatsJeux"),          # stats de jeu (temps par jeu, records)
    ("fps", "CompteurFPS"),          # FPS dans l'île en mode jeu (PresentMon, sans toucher au jeu)
    ("explorateur", "Explorateur"),  # explorateur de fichiers en marbre (Win+E)
    ("reglages", "Reglages"),        # la fenêtre « Réglages d'Aura »
    ("quoi_de_neuf", "QuoiDeNeuf"),  # fenêtre « Quoi de neuf » après une mise à jour
]

# Réglages par défaut (utilisés si config.json est absent ou incomplet)
REGLAGES_DEFAUT = {
    "taille_icones": 36,
    "grossissement": 1.25,
    "effet_loupe_voisines": 0.3,
    "espacement": 12,
    "marge_bas": 12,
    "rayon_coins": 24,
    "flou": "aucun",
    "couleur_verre": "#1A1D26",
    "opacite_verre": 0.72,
    "masquage_auto": True,
    "bouton_demarrer": True,
    "dock_sur_tous_les_ecrans": True,
    "reflet": 0.18,
    "matiere": "marbre",
    "touche_windows_ouvre_aura": True,
    "afficher_heure": True,
    "afficher_musique": True,
    "afficher_son_reseau": True,
    "pastilles_notifications": True,
    "bulles_notifications": True,
    "son_notifications": True,
    "volume_notifications": 30,          # 0 à 100 (le ting était trop fort à 100)
    "lancer_au_demarrage": True,
    "cacher_en_plein_ecran": True,
    "afficher_point_appli_ouverte": True,
    "bouton_tableau": True,
    "accueil_tous_les_ecrans": False,
    "mode_eco": True,
    "volets_bords": True,
    "volets_delai_ms": 280,
    "dynamic_island": True,
    "logo_aura": "perle_blanche",
    "ile_reactions": True,           # l'île s'allonge toute seule (morceau, volume, notif)
    "ile_notifications": True,       # les notifs passent par l'île au lieu des bulles en haut à droite
    "ile_touches_volume": True,      # touches volume du clavier → bulle de l'île au lieu de celle de Windows
    "obs_port": 4455,
    "obs_mot_de_passe": "",
    "alt_tab_aura": True,            # false = on garde l'Alt+Tab de Windows
    "fenetres_aimantees": True,
    "aimant_marge": 8,               # écart entre les fenêtres aimantées
    "capture_aura": True,            # Win+Maj+S → capture d'Aura
    "capture_video": True,           # Win+Maj+R → vidéo (ffmpeg)
    "economiseur": True,             # économiseur d'écran marbre
    "economiseur_minutes": 10,
    "maj_verifier": True,            # regarder s'il y a une nouvelle version (toutes les 6 h)
    "maj_auto": True,                # l'installer toute seule
    "discord_ile": True,             # Discord dans l'île (appli Discord perso à créer, voir Réglages)
    "discord_client_id": "",
    "discord_client_secret": "",
    "stats_jeux": True,              # compter le temps de jeu
    "accueil_style": "dashboard",
    "accueil_profondeur": True,      # bureau 3D : le marbre glisse sous les tuiles quand la souris bouge    # dashboard (tuiles) / colonnes (l'ancien accueil)
    "prenom": "",                    # « Bonsoir … » (vide = le prénom de Windows)
    "explorateur_aura": True,        # Win+E ouvre l'explorateur Aura
    "explorateur_vue": "icones",     # icones / liste
    "fps": True,
    "mode_jeu_auto": True,           # le mode jeu s'active tout seul quand un jeu passe en plein écran
    "quoi_de_neuf": True,                     # compteur de FPS dans l'île (mode jeu, PresentMon)
    "presentmon_chemin": "",
    "ecran_demarrage": True,         # marbre + perle pendant le chargement d'Aura
    "remote_actif": False,           # Aura Remote (téléphone sur le même Wi-Fi)
    "remote_port": 8765,
    "theme": "noir",                 # "noir" ou "blanc" (marbre) — redémarrer Aura après changement
    "moteur_recherche": "google",
    "mode_stream_auto": True,        # quand OBS passe LIVE : notifs coupées, presse-papiers masqué…
    "stream_couper_notifs": True,
    "stream_cacher_presse": True,
    "mode_leger": False,             # True sur les petits PC (voir PETIT_PC)
    "fond_anime": False,              # le reflet qui glisse doucement sur l'accueil (coupé en jeu / sous les fenêtres)
    "accueil_vivant": True,          # météo + musique sous l'heure
    "accueil_bureau": True,          # onglet « Bureau » avec tes vrais fichiers
    "ville_meteo": "",               # vide = la ville choisie dans le volet météo
}

_sorties_log = [logging.FileHandler(FICHIER_LOG, encoding="utf-8", mode="w")]
if sys.stdout is not None:                       # avec pythonw il n'y a pas de console
    _sorties_log.append(logging.StreamHandler(sys.stdout))
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                    handlers=_sorties_log)
log = logging.getLogger("aura")


# ==========================================================================
# 1. CONFIGURATION
# ==========================================================================
def _developper(chemin):
    """Remplace %LOCALAPPDATA%, %APPDATA%, %PROGRAMFILES%... par les vrais dossiers."""
    return os.path.normpath(os.path.expandvars(os.path.expanduser(chemin))) if chemin else ""


# Sur un PC avec peu de mémoire (8 Go), ces réglages sont coupés par défaut (on peut les rallumer dans Réglages).
PETIT_PC = {
    "mode_leger": True,              # accueil en demi-résolution, pas de miniatures, mesures plus espacées
    "fond_anime": False,             # le reflet qui glisse sur l'accueil
    "accueil_tous_les_ecrans": False,
    "ecran_demarrage": False,        # l'écran de démarrage animé (le bureau arrive plus vite sans)
    "accueil_profondeur": False,     # le bureau 3D (redessine le fond quand la souris bouge)
}


def charger_config():
    """Lit config.json. S'il est cassé, on garde les réglages par défaut au lieu de planter."""
    config = {"reglages": dict(REGLAGES_DEFAUT), "applis_epinglees": [], "modules": {},
              "processus_ignores": []}
    try:
        with open(FICHIER_CONFIG, encoding="utf-8") as f:
            lu = json.load(f)
        config["reglages"].update(lu.get("reglages", {}))
        config["applis_epinglees"] = lu.get("applis_epinglees", [])
        config["modules"] = lu.get("modules", {})
        config["processus_ignores"] = [p.lower() for p in lu.get("processus_ignores", [])]
    except FileNotFoundError:
        log.warning("config.json introuvable : réglages par défaut.")
    except ValueError as e:
        log.error("config.json mal écrit (%s). Réglages par défaut utilisés.", e)
    return config


class Appli:
    """Une icône du dock : appli épinglée et/ou appli ouverte."""

    def __init__(self, cle, nom, exe, arguments=None, processus=None, classe=None,
                 icone=None, epinglee=False, index_config=None):
        self.cle = cle                      # identifiant unique (ex: "p:Discord" ou "o:chrome.exe")
        self.nom = nom
        self.exe = exe
        self.arguments = arguments or []
        self.processus = (processus or os.path.basename(exe)).lower()
        self.classe = classe                # filtre facultatif sur le type de fenêtre
        self.icone = icone or exe           # fichier d'où on tire l'icône
        self.epinglee = epinglee
        self.index_config = index_config    # position dans config.json
        self.fenetres = []                  # fenêtres ouvertes (de la plus en avant à la plus en arrière)
        self.pastille = 0                   # notifications : 0 = rien, -1 = un point, n = un chiffre

    @property
    def ouverte(self):
        return bool(self.fenetres)

    def correspond(self, fenetre):
        if fenetre["processus"] != self.processus:
            return False
        return not self.classe or fenetre["classe"] == self.classe


def resoudre_appli_epinglee(entree, index):
    """Transforme une ligne de config.json en Appli. Renvoie None si l'appli n'est pas installée."""
    nom = entree.get("nom", "Appli")
    candidats = entree.get("exe", [])
    if isinstance(candidats, str):
        candidats = [candidats]
    exe = next((_developper(c) for c in candidats if os.path.isfile(_developper(c))), None)
    if not exe:
        log.info("Appli « %s » ignorée : pas trouvée sur ce PC.", nom)
        return None
    icone = _developper(entree.get("icone", ""))
    if icone and not os.path.isfile(icone):
        icone = None
    return Appli(cle="p:" + nom, nom=nom, exe=exe, arguments=entree.get("arguments", []),
                 processus=entree.get("processus"), classe=entree.get("classe_fenetre"),
                 icone=icone, epinglee=True, index_config=index)


# ==========================================================================
# 2. LE GARDIEN DE LA BARRE DES TÂCHES
# ==========================================================================
class Gardien:
    """
    - Cache la barre Windows et réserve la place du dock en bas de l'écran.
    - Si Windows réaffiche sa barre, il la recache (avec un frein anti-boucle).
    - Remet TOUT comme avant en partant (et un processus « gardien » séparé
      le fait aussi si Aura meurt brutalement).
    """

    def __init__(self):
        self.actif = False
        self.reserves = {}             # écran (vrais pixels) → place réservée en bas pour son dock
        self._recaches = []            # horaires des derniers « recachages » (frein anti-boucle)
        self._reapplications = []      # pareil pour la zone de travail
        self._processus_gardien = None

    def demarrer(self):
        # Si une session précédente a planté sans ranger : on range d'abord.
        if restaurer_barre.etat_existe():
            log.warning("Aura n'avait pas été fermé proprement la dernière fois : je remets tout d'aplomb d'abord.")
            restaurer_barre.restaurer()
            time.sleep(0.3)
        etat = restaurer_barre.sauvegarder_etat()
        self.actif = True
        self._lancer_processus_gardien()
        # Masquage auto pendant Aura : Windows ne réclame plus de place en bas,
        # donc il arrête de se battre avec nous (fini le yoyo). Remis d'origine en quittant.
        wa.definir_etat_barre(etat["etat_barre"] | wa.ABS_AUTOHIDE)
        time.sleep(0.2)
        n = wa.cacher_barres()
        log.info("Barre(s) des tâches cachée(s) : %d", n)
        # La zone de travail sera réglée dès que le dock aura donné sa taille.

    def _lancer_processus_gardien(self):
        """Petit processus séparé qui remet la barre si Aura meurt d'un coup."""
        python = sys.executable
        pythonw = os.path.join(os.path.dirname(python), "pythonw.exe")
        if os.path.isfile(pythonw):
            python = pythonw
        try:
            self._processus_gardien = subprocess.Popen(
                [python, os.path.join(DOSSIER, "restaurer_barre.py"), "--surveiller", str(os.getpid())],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), close_fds=True)
        except OSError as e:
            log.warning("Impossible de lancer le processus gardien (%s). Le reste fonctionne quand même.", e)

    def definir_reserve(self, pixels, ecran=None):
        """Réserve 'pixels' en bas de l'écran 'ecran' (rectangle en vrais pixels)."""
        if ecran is None:
            principal = [m for m in wa.lister_moniteurs() if m["principal"]]
            ecran = principal[0]["ecran"] if principal else None
        if ecran is None:
            return
        cle = tuple(ecran)
        valeur = max(0, int(pixels))
        if self.reserves.get(cle, 0) == valeur and cle in self.reserves:
            return
        self.reserves[cle] = valeur
        if self.actif:
            self.appliquer_zones(force=True)

    def _zones_voulues(self):
        zones = []
        for m in wa.lister_moniteurs():
            g, h, d, b = m["ecran"]
            b -= self.reserves.get(tuple(m["ecran"]), 0)
            zones.append((m, (g, h, d, b)))
        return zones

    def appliquer_zones(self, force=False):
        """
        Windows prévient TOUTES les fenêtres quand la zone change. Si une appli
        traîne à répondre, ça peut bloquer plusieurs secondes : on le fait donc
        en arrière-plan pour que le dock reste fluide.
        """
        a_faire = [voulue for m, voulue in self._zones_voulues()
                   if force or tuple(m["travail"]) != tuple(voulue)]
        if a_faire:
            threading.Thread(target=self._appliquer_en_fond, args=(a_faire,), daemon=True).start()

    _verrou_zones = threading.Lock()

    def _appliquer_en_fond(self, zones, prevenir=True):
        with self._verrou_zones:
            if not self.actif:
                return
            for z in zones:
                wa.definir_zone_travail(z, prevenir)

    def verifier(self):
        """Appelé régulièrement (toutes les 3 s) et dès que Windows réaffiche sa barre."""
        if not self.actif:
            return
        maintenant = time.monotonic()
        # Frein anti-boucle : si on recache plus de 15 fois en 10 s, on ralentit.
        self._recaches = [t for t in self._recaches if maintenant - t < 10]
        if len(self._recaches) < 15:
            if wa.cacher_barres():
                self._recaches.append(maintenant)
                log.info("Windows a réaffiché sa barre : recachée.")
        # Zone de travail : si Windows la remet tout seul, on la recorrige (max 6 fois / minute)
        self._reapplications = [t for t in self._reapplications if maintenant - t < 60]
        if len(self._reapplications) < 6 and not self._verrou_zones.locked():
            a_faire = [v for m, v in self._zones_voulues() if tuple(m["travail"]) != tuple(v)]
            if a_faire:
                # Correction SILENCIEUSE (sans prévenir l'Explorateur), sinon il réaffiche
                # sa barre, on la recache, il la réaffiche... et l'écran fait le yoyo.
                self._reapplications.append(maintenant)
                threading.Thread(target=self._appliquer_en_fond, args=(a_faire, False), daemon=True).start()

    def restaurer(self):
        """Remet tout comme avant. Sans danger si appelé plusieurs fois."""
        if not self.actif:
            return
        self.actif = False
        with self._verrou_zones:      # on attend qu'un éventuel réglage en cours se termine
            pass
        try:
            restaurer_barre.restaurer()
            log.info("Barre des tâches Windows remise en place. 👋")
        except Exception:
            log.error("Erreur pendant la restauration :\n%s", traceback.format_exc())
            wa.montrer_barres()


# ==========================================================================
# 3. LE NOYAU (partagé par tous les modules)
# ==========================================================================
class Noyau(QObject):
    """
    Le « cerveau » partagé. Les modules s'abonnent à ses signaux :
      applis_changees()          → la liste des applis / fenêtres a changé
      premier_plan_change(hwnd)  → une autre fenêtre est passée devant
      plein_ecran_change(rect)   → un jeu / une vidéo passe en plein écran (rect = son écran
                                   en vrais pixels) ou en sort (None)
      config_changee()           → config.json a été modifié
      lancement_demarre(cle)     → on vient de lancer une appli (pour l'animation)
    """

    applis_changees = Signal()
    premier_plan_change = Signal(object)
    plein_ecran_change = Signal(object)
    config_changee = Signal()
    lancement_demarre = Signal(str)
    _evenement_windows = Signal(int, object)   # interne : passe les événements Windows au bon fil

    def __init__(self, app, gardien):
        super().__init__()
        self.app = app
        self.gardien = gardien
        self.config = charger_config()
        self.applis = []                 # liste affichée : épinglées puis ouvertes non épinglées
        self._epinglees = []
        self._ouvertes = {}              # processus → Appli (non épinglées, ordre d'apparition)
        self.premier_plan = None
        self.plein_ecran = False
        self._signature = None
        self.ecran_plein = None          # écran où tourne un jeu / une vidéo plein écran
        self.services = {}               # les modules s'y enregistrent (ex : 'lanceur')

        self._construire_epinglees()

        # Rafraîchissement « groupé » : plein d'événements d'un coup = un seul rafraîchissement
        self._minuteur_rafraichir = QTimer(self, singleShot=True, interval=120)
        self._minuteur_rafraichir.timeout.connect(self.rafraichir)

        # Petit contrôle toutes les 0,5 s (plein écran) ; sécurité toutes les 3 s.
        # Coût : quelques microsecondes → ~0 % CPU.
        self._tic = 0
        self._minuteur = QTimer(self, interval=500)
        self._minuteur.setTimerType(Qt.TimerType.CoarseTimer)
        self._minuteur.timeout.connect(self._controle_regulier)

        # Surveillance de config.json
        self._observateur = QFileSystemWatcher([FICHIER_CONFIG], self)
        self._observateur.fileChanged.connect(lambda _p: self._minuteur_config.start())
        self._minuteur_config = QTimer(self, singleShot=True, interval=300)
        self._minuteur_config.timeout.connect(self.recharger_config)

        self._evenement_windows.connect(self._traiter_evenement, Qt.ConnectionType.QueuedConnection)
        self._crochets = None

    # ---------------------------------------------------------------- démarrage
    def demarrer(self):
        self._crochets = wa.CrochetsEvenements(lambda ev, h: self._evenement_windows.emit(ev, h))
        if self.reglage("mode_leger"):               # petit PC : coup d'œil 1×/s au lieu de 2×/s
            self._minuteur.setInterval(1000)
        self._minuteur.start()
        self.mettre_a_jour_moniteur()
        self.rafraichir()

    def arreter(self):
        self._minuteur.stop()
        if self._crochets:
            self._crochets.arreter()
            self._crochets = None

    def mettre_a_jour_moniteur(self):
        principal = [m for m in wa.lister_moniteurs() if m["principal"]]
        self.moniteur_dock = principal[0] if principal else None

    # ---------------------------------------------------------------- config
    def reglage(self, nom):
        return self.config["reglages"].get(nom, REGLAGES_DEFAUT.get(nom))

    def _construire_epinglees(self):
        self._epinglees = []
        noms_vus = set()
        for i, entree in enumerate(self.config["applis_epinglees"]):
            try:
                appli = resoudre_appli_epinglee(entree, i)
            except Exception as e:
                log.warning("Entrée %d de config.json ignorée (%s).", i, e)
                appli = None
            if appli and appli.cle not in noms_vus:
                noms_vus.add(appli.cle)
                self._epinglees.append(appli)

    def recharger_config(self):
        # Certains éditeurs remplacent le fichier : on le re-surveille.
        if FICHIER_CONFIG not in self._observateur.files() and os.path.exists(FICHIER_CONFIG):
            self._observateur.addPath(FICHIER_CONFIG)
        log.info("config.json modifié : je recharge.")
        self.config = charger_config()
        self._construire_epinglees()
        self._ouvertes.clear()
        self._signature = None
        self.config_changee.emit()
        self.rafraichir()

    def _ecrire_config(self, modifier):
        """Modifie config.json en douceur (garde tout le reste intact)."""
        try:
            with open(FICHIER_CONFIG, encoding="utf-8") as f:
                brut = json.load(f)
        except (OSError, ValueError):
            brut = {"reglages": dict(REGLAGES_DEFAUT), "applis_epinglees": []}
        nouveau = copy.deepcopy(brut)
        modifier(nouveau)
        with open(FICHIER_CONFIG, "w", encoding="utf-8") as f:
            json.dump(nouveau, f, indent=2, ensure_ascii=False)
        self.recharger_config()

    # ---------------------------------------------------------------- événements Windows
    def _traiter_evenement(self, evenement, hwnd):
        if evenement == wa.EVENT_OBJECT_SHOW and hwnd in wa.trouver_barres():
            QTimer.singleShot(30, self.gardien.verifier)   # Windows a réaffiché sa barre
            return
        if evenement == wa.EVENT_SYSTEM_FOREGROUND:
            self._verifier_plein_ecran()
        self._minuteur_rafraichir.start()

    def _controle_regulier(self):
        self._tic += 1
        self._verifier_plein_ecran()
        if self._tic % (3 if self._minuteur.interval() >= 1000 else 6) == 0:   # toutes les 3 secondes
            self.gardien.verifier()
            self.rafraichir()

    def _verifier_plein_ecran(self):
        fg = wa.fenetre_premier_plan()
        ecran = None
        if fg:
            mon = wa.moniteur_de_fenetre(fg)
            if mon and wa.est_plein_ecran(fg, mon["ecran"], os.getpid()):
                ecran = tuple(mon["ecran"])
        if ecran != self.ecran_plein:
            self.ecran_plein = ecran
            self.plein_ecran = ecran is not None
            log.info("Plein écran %s.", "détecté : le dock de cet écran se cache" if ecran else "terminé : le dock revient")
            self.plein_ecran_change.emit(ecran)
        if fg != self.premier_plan:
            self.premier_plan = fg
            self.premier_plan_change.emit(fg)

    # ---------------------------------------------------------------- fenêtres → applis
    def rafraichir(self):
        try:
            fenetres = wa.lister_fenetres(pid_a_exclure=os.getpid())
        except Exception:
            log.error("Erreur en listant les fenêtres :\n%s", traceback.format_exc())
            return
        ignores = set(self.config.get("processus_ignores", []))
        for a in self._epinglees:
            a.fenetres = []
        for a in self._ouvertes.values():
            a.fenetres = []

        for f in fenetres:
            proc = f["processus"]
            if proc in ignores:
                continue
            # L'Explorateur gère aussi le bureau : on ne garde que ses vraies fenêtres de dossiers.
            if proc == "explorer.exe" and f["classe"] != "CabinetWClass":
                continue
            appli = next((a for a in self._epinglees if a.correspond(f)), None)
            if appli is None:
                appli = self._ouvertes.get(proc)
                if appli is None:
                    nom = wa.description_fichier(f["exe"]) or os.path.splitext(os.path.basename(f["exe"]))[0].capitalize()
                    appli = Appli(cle="o:" + proc, nom=nom, exe=f["exe"], processus=proc)
                    self._ouvertes[proc] = appli
            appli.fenetres.append(f["hwnd"])

        for proc in [p for p, a in self._ouvertes.items() if not a.fenetres]:
            del self._ouvertes[proc]

        self.applis = self._epinglees + list(self._ouvertes.values())
        self._calculer_pastilles(fenetres)
        signature = tuple((a.cle, tuple(a.fenetres), a.pastille) for a in self.applis)
        if signature != self._signature:
            self._signature = signature
            self.applis_changees.emit()

    # « (3) Discord | #général » → 3 messages ;  « • Discord | ... » → des messages non lus
    MOTIF_PASTILLE = re.compile(r"^\s*(?:\((\d+)\+?\)|(\u2022))\s")

    def _calculer_pastilles(self, fenetres):
        """Les applis de discussion écrivent leurs messages non lus dans le titre de leur fenêtre."""
        for a in self.applis:
            a.pastille = 0
        if not self.reglage("pastilles_notifications"):
            return
        titres = {}
        for f in fenetres:
            titres.setdefault(f["processus"], []).append(f["titre"])
        # Applis épinglées réduites près de l'horloge (ex : Discord) : leur fenêtre est cachée
        cachees = {a.processus for a in self._epinglees if not a.fenetres}
        if cachees:
            try:
                for proc, liste in wa.titres_par_processus(cachees, self.MOTIF_PASTILLE).items():
                    titres.setdefault(proc, []).extend(liste)
            except Exception:
                pass
        for a in self.applis:
            for titre in titres.get(a.processus, []):
                m = self.MOTIF_PASTILLE.match(titre)
                if m:
                    n = int(m.group(1)) if m.group(1) else -1
                    a.pastille = max(a.pastille, n) if a.pastille else n
                    if n > 0 and a.pastille < 0:
                        a.pastille = n

    # ---------------------------------------------------------------- actions (utilisables par tous les modules)
    def cliquer_appli(self, appli):
        """Pas ouverte → lancer ; en arrière-plan → premier plan ; déjà devant → réduire."""
        fenetres = [h for h in appli.fenetres if wa.est_valide(h)]
        if not fenetres:
            self.lancer(appli)
            return
        fg = wa.fenetre_premier_plan()
        if fg in fenetres and not wa.user32.IsIconic(fg):
            wa.reduire(fg)
        else:
            wa.activer(fenetres[0])
        self._minuteur_rafraichir.start()

    def lancer(self, appli):
        ok = wa.lancer(appli.exe, appli.arguments)
        if ok:
            log.info("Lancement de %s", appli.nom)
            self.lancement_demarre.emit(appli.cle)
        else:
            log.warning("Windows a refusé de lancer %s (%s)", appli.nom, appli.exe)

    def fermer_fenetre(self, appli, toutes=False):
        for h in (appli.fenetres if toutes else appli.fenetres[:1]):
            wa.fermer(h)
        QTimer.singleShot(400, self.rafraichir)

    def basculer_epingle(self, appli):
        if appli.epinglee:
            idx = appli.index_config

            def modifier(cfg):
                liste = cfg.get("applis_epinglees", [])
                if idx is not None and 0 <= idx < len(liste):
                    liste.pop(idx)
            log.info("%s détachée du dock.", appli.nom)
        else:
            entree = {"nom": appli.nom, "exe": appli.exe, "processus": appli.processus}

            def modifier(cfg):
                cfg.setdefault("applis_epinglees", []).append(entree)
            log.info("%s épinglée au dock.", appli.nom)
        self._ecrire_config(modifier)

    def epingler(self, nom, exe, arguments=None, processus=None):
        entree = {"nom": nom, "exe": exe}
        if arguments:
            entree["arguments"] = arguments
        if processus:
            entree["processus"] = processus
        log.info("%s épinglée au dock.", nom)
        self._ecrire_config(lambda cfg: cfg.setdefault("applis_epinglees", []).append(entree))

    def ouvrir_reglages(self, section=None):
        r = self.services.get("reglages")
        if r is not None:
            r.ouvrir(section)
        else:
            self.ouvrir_config()

    def ouvrir_config(self):
        wa.lancer("notepad.exe", [FICHIER_CONFIG], DOSSIER)

    def quitter(self):
        log.info("Fermeture d'Aura demandée.")
        self.app.quit()


# ==========================================================================
# 4. LÉGÈRETÉ ET LANCEMENT AUTOMATIQUE
# ==========================================================================
def mode_eco():
    """
    Aura passe toujours APRÈS tes jeux et OBS :
      - priorité « en dessous de la normale »,
      - « mode efficacité » de Windows 11 (Aura tourne sur les petits cœurs économes du i7).
    Rien n'est modifié dans Windows : ça ne concerne que le programme Aura, et s'arrête avec lui.
    """
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        h = k32.GetCurrentProcess()
        k32.SetPriorityClass(ctypes.c_void_p(h), 0x00004000)            # BELOW_NORMAL_PRIORITY_CLASS

        class _Etranglement(ctypes.Structure):
            _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]
        e = _Etranglement(1, 1, 1)                                     # EXECUTION_SPEED → EcoQoS
        k32.SetProcessInformation(ctypes.c_void_p(h), 4, ctypes.byref(e), ctypes.sizeof(e))
        log.info("Mode éco : Aura passe après tes jeux (priorité basse + mode efficacité).")
    except Exception as e:
        log.info("Mode éco indisponible (%s).", e)


def alleger_memoire():
    """Après le démarrage : on jette ce qui a servi une seule fois (listes, images de départ…)."""
    try:
        import ctypes
        import gc
        gc.collect()
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetProcessWorkingSetSize(ctypes.c_void_p(k32.GetCurrentProcess()), ctypes.c_size_t(-1), ctypes.c_size_t(-1))
    except Exception:
        pass


def regler_lancement_auto(actif):
    """
    Lancement automatique d'Aura dès l'ouverture de ta session, via le Planificateur de tâches
    (tâche « Aura », visible et supprimable dans le Planificateur). C'est plus rapide que le dossier
    Démarrage, que Windows fait attendre plusieurs secondes. Si Windows refuse, on garde le dossier Démarrage.
    """
    from xml.sax.saxutils import escape
    lnk = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup", "Aura.lnk")
    sans_fenetre = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def schtasks(*args):
        return subprocess.run(["schtasks", *args], capture_output=True, timeout=30, creationflags=sans_fenetre)

    try:
        if not actif:
            schtasks("/delete", "/tn", "Aura", "/f")
            wa.regler_demarrage_auto(False, "", DOSSIER)
            return
        if schtasks("/query", "/tn", "Aura").returncode == 0:
            if os.path.exists(lnk):
                wa.regler_demarrage_auto(False, "", DOSSIER)          # pas de double lancement
            return
        pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.isfile(pythonw):
            pythonw = sys.executable
        utilisateur = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\")
        xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Aura : ton interface (dock, accueil, volets). Lancée à l'ouverture de session.</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{escape(utilisateur)}</UserId></LogonTrigger></Triggers>
  <Principals><Principal id="Auteur"><UserId>{escape(utilisateur)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>4</Priority>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
  </Settings>
  <Actions Context="Auteur"><Exec><Command>{escape(pythonw)}</Command><Arguments>"{escape(os.path.join(DOSSIER, "aura.py"))}"</Arguments><WorkingDirectory>{escape(DOSSIER)}</WorkingDirectory></Exec></Actions>
</Task>"""
        fichier = os.path.join(DOSSIER, "tache_aura.xml")
        with open(fichier, "w", encoding="utf-16") as f:
            f.write(xml)
        r = schtasks("/create", "/tn", "Aura", "/xml", fichier, "/f")
        try:
            os.remove(fichier)
        except OSError:
            pass
        if r.returncode == 0:
            wa.regler_demarrage_auto(False, "", DOSSIER)               # le raccourci du dossier Démarrage ne sert plus
            log.info("Lancement auto : tâche « Aura » créée (démarre dès l'ouverture de session).")
        else:
            log.info("Lancement auto : tâche refusée par Windows (%s), je garde le dossier Démarrage.",
                     r.stderr.decode("cp850", "ignore").strip())
            wa.regler_demarrage_auto(True, os.path.join(DOSSIER, "aura.py"), DOSSIER)
    except Exception as e:
        log.info("Lancement auto : %s", e)
        wa.regler_demarrage_auto(True, os.path.join(DOSSIER, "aura.py"), DOSSIER)


# ==========================================================================
# 5. DÉMARRAGE
# ==========================================================================
def main():
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    from PySide6.QtCore import qInstallMessageHandler

    vus = set()

    def _message_qt(_type, _ctx, msg):          # les avertissements de Qt vont dans le journal (une fois chacun)
        if msg not in vus and len(vus) < 40:
            vus.add(msg)
            log.info("Qt : %s", msg)
    qInstallMessageHandler(_message_qt)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Aura")

    verrou = wa.instance_unique("Aura_Dock_Instance_Unique")
    if verrou is None:
        log.warning("Aura tourne déjà ! Ferme-le d'abord (clic droit sur une icône → Quitter Aura).")
        return 1

    gardien = Gardien()
    atexit.register(gardien.restaurer)                       # fermeture « normale » de Python

    def _console_fermee(_evenement):                         # croix de la console, Ctrl+C
        gardien.restaurer()
        QMetaObject.invokeMethod(app, "quit", Qt.ConnectionType.QueuedConnection)
    wa.surveiller_console(_console_fermee)

    def _erreur_non_prevue(type_, valeur, tb):               # une erreur ne fait pas tout planter
        log.error("Erreur inattendue :\n%s", "".join(traceback.format_exception(type_, valeur, tb)))
    sys.excepthook = _erreur_non_prevue

    modules = []
    noyau = None
    code = 0
    try:
        t0 = time.perf_counter()
        try:
            ram = wa.ram_totale_go()
        except Exception:
            ram = 16.0
        if ram < 12:                                      # petit PC (8 Go…) : réglages par défaut plus légers
            REGLAGES_DEFAUT.update(PETIT_PC)
            log.info("Petit PC (%.0f Go de RAM) : version légère par défaut.", ram)
        noyau = Noyau(app, gardien)
        import theme
        theme.appliquer(noyau.reglage("theme"))          # marbre noir ou blanc (avant de dessiner quoi que ce soit)
        ecran_demarrage = None
        if noyau.reglage("ecran_demarrage"):
            try:
                from demarrage import EcranDemarrage
                ecran_demarrage = EcranDemarrage(noyau.reglage("logo_aura") or "perle_blanche")
            except Exception as e:
                log.info("Écran de démarrage indisponible (%s).", e)
        gardien.demarrer()
        log.info("Gardien prêt (%.2f s)", time.perf_counter() - t0)
        noyau.demarrer()
        log.info("Noyau prêt (%.2f s)", time.perf_counter() - t0)
        actifs = noyau.config.get("modules", {})
        for nom_fichier, nom_classe in MODULES:
            if actifs.get(nom_fichier, True) is False:
                continue
            try:
                classe = getattr(importlib.import_module(nom_fichier), nom_classe)
                module = classe(noyau)
                module.demarrer()
            except Exception:
                # Un module qui plante ne doit pas emporter tout Aura (le dock continue de marcher)
                log.error("Module « %s » en panne, je continue sans lui :\n%s", nom_fichier, traceback.format_exc())
                continue
            modules.append(module)
            log.info("Module « %s » démarré (%.2f s).", nom_fichier, time.perf_counter() - t0)

        app.aboutToQuit.connect(gardien.restaurer)

        # Lancement automatique au démarrage de Windows (en arrière-plan, ne ralentit rien)
        actif = bool(noyau.reglage("lancer_au_demarrage"))
        threading.Thread(target=regler_lancement_auto, args=(actif,), daemon=True).start()
        if noyau.reglage("mode_eco") is not False:
            mode_eco()
        QTimer.singleShot(20_000, alleger_memoire)          # une fois tout chargé : on rend la mémoire inutile
        # un jeu passe en plein écran : Aura rend sa mémoire à Windows (utile sur les PC à 8 Go)
        noyau.plein_ecran_change.connect(lambda e: e is not None and QTimer.singleShot(2000, alleger_memoire))
        if noyau.reglage("mode_leger"):
            # petit PC : toutes les 5 min, si tu ne touches à rien depuis 1 min, Aura rend sa mémoire inutile
            menage = QTimer(app, interval=5 * 60 * 1000)
            menage.setTimerType(Qt.TimerType.VeryCoarseTimer)
            menage.timeout.connect(lambda: wa.secondes_inactif() >= 60 and alleger_memoire())
            menage.start()
        log.info("Démarrage automatique avec Windows : %s", "activé" if actif else "désactivé")
        log.info("Aura est lancé ✨  (pour quitter : clic droit sur une icône → Quitter Aura)")
        if ecran_demarrage is not None:
            ecran_demarrage.finir()
        code = app.exec()
    except Exception:
        log.error("Aura a planté :\n%s", traceback.format_exc())
        code = 1
    finally:
        for module in reversed(modules):
            try:
                module.arreter()
            except Exception:
                pass
        if noyau:
            noyau.arreter()
        gardien.restaurer()
    return code


if __name__ == "__main__":
    sys.exit(main())
