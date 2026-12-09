# -*- coding: utf-8 -*-
"""
maj.py — Les mises à jour automatiques d'Aura.

Aura regarde (2 min après le démarrage, puis toutes les 6 h) le fichier version.txt
du dépôt GitHub public XadenSentinel/aura (branche main). S'il est plus récent que le tien :
  • réglage maj_auto activé → téléchargement + installation en fond, puis Aura
    redémarre toute seule dès que le PC est inactif depuis 15 min (jamais en jeu, en live…) ;
  • sinon → l'île prévient, et Réglages → Système → « Chercher une mise à jour » l'installe.

Tes fichiers à toi (config.json, tableau.json, volets.json, ile.json…) ne sont JAMAIS touchés.
L'ancienne version est gardée dans le sous-dossier ancienne_version\\ (au cas où).
Coût : une petite requête web toutes les 6 h, rien d'autre.
"""

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile

from PySide6.QtCore import QObject, Qt, QTimer, Signal

log = logging.getLogger("aura")

DEPOT = "XadenSentinel/aura"
BRANCHE = "main"
VERSION_EN_LIGNE = f"https://raw.githubusercontent.com/{DEPOT}/{BRANCHE}/version.txt"
VERSION_API = f"https://api.github.com/repos/{DEPOT}/contents/version.txt?ref={BRANCHE}"
ZIP_EN_LIGNE = f"https://github.com/{DEPOT}/archive/refs/heads/{BRANCHE}.zip"
DOSSIER = os.path.dirname(os.path.abspath(__file__))
FICHIER_VERSION = os.path.join(DOSSIER, "version.txt")
FICHIER_FAITE = os.path.join(DOSSIER, "maj_faite.json")
SAUVEGARDE = os.path.join(DOSSIER, "ancienne_version")

# tes données : jamais écrasées
GARDER = {"config.json", "config.sauvegarde.json", "tableau.json", "volets.json", "ile.json",
          "etat_sauvegarde.json", "aura.log", "maj_faite.json", "remote.json", "stats_jeux.json"}
EXTENSIONS = {".py", ".jpg", ".png", ".wav", ".txt", ".md", ".json", ".ico", ".html"}


def version_locale():
    try:
        with open(FICHIER_VERSION, encoding="utf-8") as f:
            return f.read().strip() or "0"
    except Exception:
        return "0"


def _nombres(v):
    """« v1.5.2 » → (1, 5, 2)."""
    morceaux = []
    for m in str(v).strip().lstrip("vV").split("."):
        chiffres = "".join(c for c in m if c.isdigit())
        morceaux.append(int(chiffres) if chiffres else 0)
    return tuple(morceaux)


def plus_recente(distante, locale):
    return _nombres(distante) > _nombres(locale)


def _telecharger(url, accept="application/vnd.github+json", limite=None):
    req = urllib.request.Request(url, headers={"User-Agent": "Aura-mises-a-jour", "Accept": accept})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(limite) if limite else r.read()


def lire_derniere():
    """{"version", "zip"} de la version publiée : version.txt de la branche main du dépôt."""
    # D'abord l'API GitHub (toujours fraîche) ; raw.githubusercontent garde l'ancienne version
    # en cache jusqu'à 5 min, on ne s'en sert qu'en secours.
    try:
        brut = _telecharger(VERSION_API, accept="application/vnd.github.raw", limite=64)
    except Exception:
        brut = _telecharger(VERSION_EN_LIGNE, accept="text/plain", limite=64)
    version = brut.decode("utf-8", "replace").strip()
    if not version or not version[0].isdigit():
        raise ValueError("version.txt illisible")
    return {"version": version, "zip": ZIP_EN_LIGNE}


def _trouver_racine(dossier):
    """Le dossier qui contient aura.py dans l'archive (à la racine ou dans un sous-dossier)."""
    for racine, dossiers, fichiers in os.walk(dossier):
        if "aura.py" in fichiers and "windows_api.py" in fichiers:
            return racine
        if racine.count(os.sep) - dossier.count(os.sep) >= 3:
            dossiers[:] = []
    return None


def installer(info):
    """Télécharge et pose la nouvelle version par-dessus. Renvoie None si OK, sinon le message d'erreur."""
    travail = os.path.join(tempfile.gettempdir(), "aura_maj")
    shutil.rmtree(travail, ignore_errors=True)
    os.makedirs(travail, exist_ok=True)
    archive = os.path.join(travail, "maj.zip")
    with open(archive, "wb") as f:
        f.write(_telecharger(info["zip"], accept="*/*", limite=300 * 1024 * 1024))
    with zipfile.ZipFile(archive) as z:
        z.extractall(os.path.join(travail, "x"))       # extractall ignore les chemins « ../ » et absolus
    source = _trouver_racine(os.path.join(travail, "x"))
    if source is None:
        return "archive sans aura.py"

    # 1) on garde l'ancienne version
    shutil.rmtree(SAUVEGARDE, ignore_errors=True)
    os.makedirs(SAUVEGARDE, exist_ok=True)
    for nom in os.listdir(DOSSIER):
        chemin = os.path.join(DOSSIER, nom)
        if os.path.isfile(chemin) and nom not in GARDER and os.path.splitext(nom)[1].lower() in EXTENSIONS:
            shutil.copy2(chemin, os.path.join(SAUVEGARDE, nom))

    # 2) on pose la nouvelle (fichiers du haut seulement, jamais tes données)
    ancien_req = _lire(os.path.join(DOSSIER, "requirements.txt"))
    for nom in os.listdir(source):
        chemin = os.path.join(source, nom)
        if os.path.isfile(chemin) and nom not in GARDER and os.path.splitext(nom)[1].lower() in EXTENSIONS:
            shutil.copy2(chemin, os.path.join(DOSSIER, nom))
    with open(FICHIER_VERSION, "w", encoding="utf-8") as f:
        f.write(info["version"].lstrip("vV"))

    # 3) nouvelles bibliothèques Python ? (seulement si la liste a changé)
    nouveau_req = _lire(os.path.join(DOSSIER, "requirements.txt"))
    if nouveau_req and nouveau_req != ancien_req:
        python = sys.executable.replace("pythonw.exe", "python.exe")
        try:
            subprocess.run([python, "-m", "pip", "install", "--user", "--quiet", "-r",
                            os.path.join(DOSSIER, "requirements.txt")],
                           timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as e:
            log.warning("Mise à jour : pip a échoué (%s).", e)
    shutil.rmtree(travail, ignore_errors=True)
    return None


def _lire(chemin):
    try:
        with open(chemin, encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


class MisesAJour(QObject):
    """Module « maj » (service "maj")."""

    _lu = Signal(object, object, bool)         # info (ou None), erreur, demandé à la main
    _installe = Signal(object, object)         # info, erreur

    def __init__(self, noyau):
        super().__init__()
        self.noyau = noyau
        self.version = version_locale()
        self.dispo = None                      # info de la version plus récente, si il y en a une
        self.installee = None                  # version posée, en attente de redémarrage
        self.occupe = False
        self._lu.connect(self._apres_lecture)
        self._installe.connect(self._apres_installation)
        self._minuteur = QTimer(self, interval=6 * 3600 * 1000)
        self._minuteur.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._minuteur.timeout.connect(self.verifier)
        self._attente = QTimer(self, interval=5 * 60 * 1000)      # redémarrage auto quand tu n'es pas là
        self._attente.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._attente.timeout.connect(self._redemarrer_si_absent)

    def demarrer(self):
        self.noyau.services["maj"] = self
        log.info("Aura version %s.", self.version)
        QTimer.singleShot(4000, self._annoncer_maj_faite)
        if self.noyau.reglage("maj_verifier"):
            QTimer.singleShot(2 * 60 * 1000, self.verifier)
            self._minuteur.start()

    def arreter(self):
        self._minuteur.stop()
        self._attente.stop()

    def _dire(self, texte, duree=4.0):
        ile = self.noyau.services.get("ile")
        if ile is not None:
            ile.reagir("texte", duree=duree, texte=texte)

    def _annoncer_maj_faite(self):
        if os.path.isfile(FICHIER_FAITE):
            try:
                with open(FICHIER_FAITE, encoding="utf-8") as f:
                    d = json.load(f)
                os.remove(FICHIER_FAITE)
                self._dire(f"Aura mise à jour en {d.get('vers', self.version)} ✨", 5.0)
            except Exception:
                pass

    # ------------------------------------------------------------------ vérifier
    def verifier(self, a_la_main=False):
        if self.occupe:
            return
        self.occupe = True

        def fil():
            try:
                self._lu.emit(lire_derniere(), None, a_la_main)
            except Exception as e:
                self._lu.emit(None, str(e), a_la_main)
        threading.Thread(target=fil, daemon=True).start()

    def _apres_lecture(self, info, erreur, a_la_main):
        self.occupe = False
        if info is None:
            log.info("Mise à jour : vérification impossible (%s).", erreur)
            if a_la_main:
                self._dire("Impossible de joindre GitHub")
            return
        if self.installee and a_la_main:
            self._redemarrer_maintenant()
            return
        if self.installee or not plus_recente(info["version"], self.version):
            log.info("Mise à jour : à jour (%s, dernière %s).", self.version, info["version"])
            if a_la_main:
                self._dire(f"Aura est à jour · {self.version}")
            return
        self.dispo = info
        log.info("Mise à jour : %s disponible.", info["version"])
        if self.noyau.reglage("maj_auto") or a_la_main:
            self.installer_maintenant(a_la_main)
        else:
            self._dire(f"Mise à jour {info['version']} dispo · Réglages → Système", 6.0)

    # ------------------------------------------------------------------ installer
    def installer_maintenant(self, a_la_main=False):
        if self.dispo is None or self.occupe:
            return
        self.occupe = True
        self._a_la_main = a_la_main
        info = self.dispo
        self._dire(f"Téléchargement de la mise à jour {info['version']}…")

        def fil():
            try:
                self._installe.emit(info, installer(info))
            except Exception as e:
                self._installe.emit(info, str(e))
        threading.Thread(target=fil, daemon=True).start()

    def _apres_installation(self, info, erreur):
        self.occupe = False
        if erreur:
            log.warning("Mise à jour : échec (%s).", erreur)
            self._dire("La mise à jour a échoué (voir aura.log)")
            return
        self.installee = info["version"].lstrip("vV")
        self.dispo = None
        try:
            with open(FICHIER_FAITE, "w", encoding="utf-8") as f:
                json.dump({"de": self.version, "vers": self.installee}, f)
        except Exception:
            pass
        log.info("Mise à jour : %s installée, active au prochain redémarrage.", self.installee)
        if getattr(self, "_a_la_main", False):
            self._redemarrer_maintenant()       # bouton « Mettre à jour » : on redémarre tout de suite
            return
        self._dire(f"Mise à jour {self.installee} prête · active au prochain redémarrage", 6.0)
        self._attente.start()

    def _redemarrer_maintenant(self):
        self._attente.stop()
        self._dire(f"Mise à jour {self.installee} installée · Aura redémarre…", 3.0)
        log.info("Mise à jour : redémarrage d'Aura (demandé).")

        def go():
            from reglages import redemarrer
            redemarrer(self.noyau)
        QTimer.singleShot(2500, go)

    def _redemarrer_si_absent(self):
        import windows_api as wa
        eco = self.noyau.services.get("economiseur")
        occupe = eco._occupe() if eco is not None else getattr(self.noyau, "plein_ecran", False)
        if wa.secondes_inactif() >= 15 * 60 and not occupe:
            self._attente.stop()
            log.info("Mise à jour : redémarrage d'Aura (PC inactif).")
            from reglages import redemarrer
            redemarrer(self.noyau)
