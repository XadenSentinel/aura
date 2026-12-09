# -*- coding: utf-8 -*-
"""
video.py — Les captures vidéo d'Aura (Win+Maj+R).

Win+Maj+R : l'écran se fige comme pour une capture, tu choisis une zone
(glisser), une fenêtre (clic) ou tout l'écran (Entrée), et ça filme.
Pendant l'enregistrement l'île affiche « ● REC 0:12 ». Win+Maj+R encore = stop.
La vidéo (.mp4) va dans Vidéos\\Captures et dans le dépôt de l'île.

Le travail est fait par ffmpeg (gratuit) : winget install Gyan.FFmpeg
On essaie d'abord l'encodeur de la carte graphique NVIDIA (CPU quasi à 0),
sinon x264 en mode « ultrafast ». Pas de son pour l'instant (image seulement).
"""

import glob
import logging
import os
import shutil
import subprocess
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

log = logging.getLogger("aura")

SANS_FENETRE = 0x08000000           # CREATE_NO_WINDOW : pas de console noire


def trouver_ffmpeg():
    """ffmpeg.exe : dans le PATH, dans les liens winget, dans les paquets winget, ou à côté d'Aura."""
    chemin = shutil.which("ffmpeg")
    if chemin:
        return chemin
    local = os.environ.get("LOCALAPPDATA", "")
    candidats = [os.path.join(local, "Microsoft", "WinGet", "Links", "ffmpeg.exe"),
                 os.path.join(os.path.dirname(os.path.abspath(__file__)), "ffmpeg.exe")]
    candidats += sorted(glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages",
                                               "*FFmpeg*", "*", "bin", "ffmpeg.exe")), reverse=True)
    for c in candidats:
        if c and os.path.isfile(c):
            return c
    return None


def dossier_videos():
    base = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Videos")
    dossier = os.path.join(base, "Captures")                 # même dossier que la Game Bar
    os.makedirs(dossier, exist_ok=True)
    return dossier


class CaptureVideo(QObject):
    """Module « video » (service "video")."""

    _fini = Signal(str, bool)           # chemin, réussi — renvoyé du fil d'attente vers Qt

    def __init__(self, noyau):
        super().__init__()
        self.noyau = noyau
        self.proc = None
        self.debut = None
        self.chemin = None
        self.zone = None
        self._essai_gpu = True
        self._fini.connect(self._apres)

    # ------------------------------------------------------------------ module
    def demarrer(self):
        if not self.noyau.reglage("capture_video"):
            return
        self.noyau.services["video"] = self

    def arreter(self):
        if self.proc is not None:
            self._stopper(attendre=True)

    # ------------------------------------------------------------------ pour l'île
    def duree(self):
        """« 1:23 » pendant un enregistrement, sinon None."""
        if self.debut is None:
            return None
        s = int(time.monotonic() - self.debut)
        return f"{s // 60}:{s % 60:02d}"

    def _ile(self):
        return self.noyau.services.get("ile")

    def _dire(self, texte, duree=3.5):
        ile = self._ile()
        if ile is not None:
            ile.reagir("texte", duree=duree, texte=texte)

    # ------------------------------------------------------------------ Win+Maj+R
    def basculer(self):
        if self.proc is not None:
            self._stopper()
            return
        if trouver_ffmpeg() is None:
            log.warning("Vidéo : ffmpeg introuvable (winget install Gyan.FFmpeg).")
            self._dire("Il manque ffmpeg · winget install Gyan.FFmpeg", 5.0)
            return
        capture = self.noyau.services.get("capture")
        if capture is None:
            self._dire("Active la capture d'Aura dans les Réglages")
            return
        capture.choisir_zone(self._lancer)

    # ------------------------------------------------------------------ enregistrement
    def _commande(self, ffmpeg, gpu):
        x, y, w, h = self.zone
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
               "-f", "gdigrab", "-framerate", "30", "-draw_mouse", "1",
               "-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{w}x{h}",
               "-i", "desktop"]
        if gpu:
            cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23"]
        else:
            cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "23"]
        cmd += ["-pix_fmt", "yuv420p", "-movflags", "+faststart", self.chemin]
        return cmd

    def _lancer(self, zone, gpu=True):
        x, y, w, h = zone
        w, h = w - w % 2, h - h % 2                               # x264/nvenc veulent des tailles paires
        if w < 32 or h < 32:
            self._dire("Zone trop petite pour filmer")
            return
        self.zone = (x, y, w, h)
        self.chemin = os.path.join(dossier_videos(), time.strftime("Capture %Y-%m-%d %H-%M-%S.mp4"))
        env = dict(os.environ, __COMPAT_LAYER="HighDpiAware")    # ffmpeg voit les vrais pixels (écrans à 125 %, 150 %…)
        try:
            self.proc = subprocess.Popen(self._commande(trouver_ffmpeg(), gpu), stdin=subprocess.PIPE,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                         creationflags=SANS_FENETRE, env=env)
        except Exception as e:
            log.warning("Vidéo : impossible de lancer ffmpeg (%s).", e)
            self.proc = None
            self._dire("Impossible de lancer ffmpeg")
            return
        self._essai_gpu = gpu
        self.debut = time.monotonic()
        log.info("Vidéo : enregistrement %s (%s) → %s", self.zone, "NVENC" if gpu else "x264", self.chemin)
        ile = self._ile()
        if ile is not None:
            ile.video_change()
        threading.Thread(target=self._surveiller, args=(self.proc,), daemon=True).start()

    def _surveiller(self, proc):
        """Attend la fin de ffmpeg (stop demandé ou plantage) sans bloquer Aura."""
        erreur = b""
        try:
            erreur = proc.stderr.read() or b""
        except Exception:
            pass
        proc.wait()
        if erreur:
            log.info("Vidéo : ffmpeg dit : %s", erreur.decode("utf-8", "replace").strip()[-400:])
        ok = proc.returncode == 0 and os.path.isfile(self.chemin or "") and os.path.getsize(self.chemin) > 0
        self._fini.emit(self.chemin or "", ok)

    def _stopper(self, attendre=False):
        proc = self.proc
        if proc is None:
            return
        try:
            proc.stdin.write(b"q")                              # « q » = ffmpeg finit proprement le fichier
            proc.stdin.flush()
            proc.stdin.close()
        except Exception:
            pass

        def secours():
            try:
                proc.wait(10)
            except Exception:
                proc.kill()
        if attendre:
            secours()
        else:
            threading.Thread(target=secours, daemon=True).start()

    def _apres(self, chemin, ok):
        duree = time.monotonic() - (self.debut or time.monotonic())
        self.proc = None
        self.debut = None
        ile = self._ile()
        if ile is not None:
            ile.video_change()
        if not ok and self._essai_gpu and duree < 3:
            log.info("Vidéo : NVENC indisponible, on passe à x264.")
            try:
                if chemin and os.path.isfile(chemin):
                    os.remove(chemin)
            except Exception:
                pass
            self._lancer(self.zone, gpu=False)
            return
        if not ok:
            self._dire("L'enregistrement a échoué (voir aura.log)")
            return
        log.info("Vidéo : enregistrée (%.0f s) %s", duree, chemin)
        if ile is not None:
            ile.ajouter_fichiers([chemin])
        self._dire(f"Vidéo enregistrée · {int(duree) // 60}:{int(duree) % 60:02d} · Vidéos\\Captures")
