# -*- coding: utf-8 -*-
"""
fps.py — Le compteur de FPS de l'île (mode jeu).

Comment ça marche, sans toucher au jeu :
  Aura lance « PresentMon » (outil gratuit d'Intel) qui écoute Windows lui-même
  (les événements ETW), pas le jeu. Rien n'est injecté dans le jeu : aucun souci
  avec les anti-triche (Vanguard, EAC, BattlEye…).

Quand : seulement en mode jeu ET quand un jeu est en plein écran. Le reste du
temps, PresentMon n'est pas lancé du tout → 0 % CPU.

Prérequis (une fois) :
  1. winget install Intel.PresentMon.Console
  2. être dans le groupe « Utilisateurs du journal de performances »
     (net localgroup "Performance Log Users" <ton compte> /add, puis se reconnecter)
  Sinon le compteur reste simplement éteint.
Réglages : fps (True), presentmon_chemin ("" = cherche tout seul).
"""

import glob
import logging
import os
import shutil
import subprocess
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

import windows_api as wa

log = logging.getLogger("aura")

CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL = 0x00004000
SESSION = "AuraFPS"


def trouver_presentmon(chemin_reglage=""):
    """Cherche PresentMon (console). Renvoie le chemin de l'exe ou None."""
    if chemin_reglage and os.path.isfile(chemin_reglage):
        return chemin_reglage
    for nom in ("PresentMon", "PresentMon-x64", "presentmon"):
        p = shutil.which(nom)
        if p:
            return p
    local = os.environ.get("LOCALAPPDATA", "")
    ici = os.path.dirname(os.path.abspath(__file__))
    motifs = [os.path.join(local, "Microsoft", "WinGet", "Links", "PresentMon*.exe"),
              os.path.join(local, "Microsoft", "WinGet", "Packages", "Intel.PresentMon*", "**", "PresentMon*.exe"),
              os.path.join(ici, "outils", "PresentMon*.exe"),
              os.path.join(ici, "PresentMon*.exe")]
    for m in motifs:
        trouves = [f for f in glob.glob(m, recursive=True)
                   if not any(x in os.path.basename(f).lower() for x in ("service", "capture", "ui", "arm"))]
        if trouves:
            return sorted(trouves)[-1]          # la version la plus récente en dernier (ordre des noms)
    return None


class _Lecteur:
    """Lit la sortie CSV de PresentMon dans un fil à part et calcule les FPS."""

    def __init__(self, exe, pid, rappel_fin):
        self.fps = None
        self.erreur = None
        self.somme = 0
        self.n = 0
        self._fini = rappel_fin
        self._stop = False
        args = [exe, "--process_id", str(pid), "--output_stdout", "--no_console_stats",
                "--session_name", SESSION, "--stop_existing_session", "--terminate_on_proc_exit"]
        self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                     bufsize=1, creationflags=CREATE_NO_WINDOW | BELOW_NORMAL)
        self.pid_jeu = pid
        threading.Thread(target=self._lire, daemon=True, name="aura-fps").start()

    def _lire(self):
        idx_ms = idx_sc = None
        fenetre = {}                 # swapchain → [somme ms, nb images]
        debut = time.monotonic()
        derniere_ligne = ""
        try:
            for ligne in self.proc.stdout:
                if self._stop:
                    break
                ligne = ligne.strip()
                if not ligne:
                    continue
                if idx_ms is None:
                    cols = [c.strip().lower() for c in ligne.split(",")]
                    if "msbetweenpresents" in cols:
                        idx_ms = cols.index("msbetweenpresents")
                        idx_sc = cols.index("swapchainaddress") if "swapchainaddress" in cols else None
                    else:
                        derniere_ligne = ligne          # message d'erreur avant l'en-tête
                    continue
                parts = ligne.split(",")
                try:
                    ms = float(parts[idx_ms])
                except (ValueError, IndexError):
                    continue
                if ms <= 0 or ms > 1000:
                    continue
                sc = parts[idx_sc] if idx_sc is not None and idx_sc < len(parts) else "0"
                f = fenetre.setdefault(sc, [0.0, 0])
                f[0] += ms
                f[1] += 1
                maintenant = time.monotonic()
                if maintenant - debut >= 1.0:
                    somme, n = max(fenetre.values(), key=lambda v: v[1])   # la swapchain principale
                    self.fps = round(1000.0 * n / somme) if somme > 0 else None
                    if self.fps:
                        self.somme += self.fps
                        self.n += 1
                    fenetre.clear()
                    debut = maintenant
        except Exception as e:
            derniere_ligne = str(e)
        if idx_ms is None and not self._stop:
            self.erreur = derniere_ligne or "PresentMon s'est arrêté"
        self.fps = None
        self._fini(self)

    def arreter(self):
        self._stop = True
        try:
            self.proc.terminate()
        except Exception:
            pass


class CompteurFPS(QObject):
    _termine = Signal(object)

    def __init__(self, noyau):
        super().__init__()
        self.noyau = noyau
        self.lecteur = None
        self.exe = None
        self.etat = "eteint"            # eteint / absent / droits / actif
        self._echecs = 0
        self.cumul = {}                 # pid du jeu → [somme des FPS, nb de secondes] (pour le bilan)
        self._verif = QTimer(self, singleShot=True, interval=400)
        self._verif.timeout.connect(self.verifier)
        self._termine.connect(self._apres_fin)

    def demarrer(self):
        self.noyau.services["fps"] = self
        self.noyau.plein_ecran_change.connect(lambda _e: self._verif.start())
        self.noyau.premier_plan_change.connect(lambda _f: self._verif.start())

    def arreter(self):
        self._couper()

    # ------------------------------------------------------------------
    @property
    def fps(self):
        return self.lecteur.fps if self.lecteur is not None else None

    def verifier(self):
        """À appeler quand le mode jeu / le plein écran / la fenêtre active change."""
        voulu = (self.noyau.reglage("fps") and getattr(self.noyau, "mode_jeu", False)
                 and self.noyau.plein_ecran)
        pid = None
        if voulu:
            fg = wa.fenetre_premier_plan()
            pid = wa.pid_fenetre(fg) if fg else None
            if pid == os.getpid():
                pid = None
        if not voulu:
            self._couper()
            return
        if not pid:                      # Aura elle-même au premier plan : on garde le compteur
            return
        if self.lecteur is not None and self.lecteur.pid_jeu == pid:
            return
        self._couper()
        if self._echecs >= 3:            # pas la peine d'insister (droits manquants…)
            return
        if self.exe is None or not os.path.isfile(self.exe):
            self.exe = trouver_presentmon(self.noyau.reglage("presentmon_chemin") or "")
        if not self.exe:
            if self.etat != "absent":
                log.info("FPS : PresentMon introuvable (winget install Intel.PresentMon.Console).")
            self.etat = "absent"
            return
        try:
            self.lecteur = _Lecteur(self.exe, pid, self._termine.emit)
            self.etat = "actif"
            log.info("FPS : PresentMon lancé sur le pid %s.", pid)
        except Exception as e:
            log.warning("FPS : impossible de lancer PresentMon (%s).", e)
            self.lecteur = None
            self._echecs += 1

    def _apres_fin(self, lecteur):
        if lecteur is not self.lecteur:
            return
        self._garder(lecteur)
        self.lecteur = None
        if lecteur.erreur:
            self._echecs += 1
            texte = lecteur.erreur.lower()
            self.etat = "droits" if ("performance log users" in texte or "administ" in texte
                                     or "access" in texte or "privilege" in texte) else "eteint"
            log.warning("FPS : PresentMon refuse : %s", lecteur.erreur[:200])
        else:
            self.etat = "eteint"

    def _garder(self, lecteur):
        c = self.cumul.setdefault(lecteur.pid_jeu, [0, 0])
        c[0] += lecteur.somme
        c[1] += lecteur.n
        lecteur.somme = lecteur.n = 0

    def moyenne(self, pid, oublier=False):
        """FPS moyen d'un jeu depuis son lancement (None si pas mesuré)."""
        somme, n = self.cumul.get(pid, [0, 0])
        if self.lecteur is not None and self.lecteur.pid_jeu == pid:
            somme, n = somme + self.lecteur.somme, n + self.lecteur.n
        if oublier:
            self.cumul.pop(pid, None)
        return round(somme / n) if n >= 10 else None

    def _couper(self):
        if self.lecteur is not None:
            self._garder(self.lecteur)
            self.lecteur.arreter()
            self.lecteur = None
        if self.etat == "actif":
            self.etat = "eteint"
        if not getattr(self.noyau, "mode_jeu", False):
            self._echecs = 0             # on retentera à la prochaine partie
