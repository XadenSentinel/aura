# -*- coding: utf-8 -*-
"""
economiseur.py — L'économiseur d'écran d'Aura : du marbre, une lueur qui glisse, l'heure en grand.

Il apparaît après X minutes sans toucher clavier ni souris (réglage economiseur_minutes),
sauf si : un jeu / une vidéo est en plein écran, une musique ou vidéo joue, tu es en live,
ou une capture vidéo tourne. Le moindre geste le ferme.
Il ne verrouille rien et ne touche pas à la mise en veille de Windows.

Coût au repos : un coup d'œil toutes les 15 s. Affiché : 5 images/s, sur un fond dessiné une fois.
"""

import logging
import math
import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

import accueil_plus
import theme
import windows_api as wa

log = logging.getLogger("aura")

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]


def _fond(taille, dpr):
    """Le marbre de l'accueil, recadré à la taille de l'écran, assombri un poil. Dessiné une seule fois."""
    w, h = int(taille.width() * dpr), int(taille.height() * dpr)
    pm = QPixmap(w, h)
    pm.fill(QColor(8, 8, 10) if not theme.clair() else QColor(236, 236, 238))
    img = QImage(theme.fichier_marbre("marbre_accueil.jpg"))
    if not img.isNull():
        img = img.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        p = QPainter(pm)
        p.drawImage(0, 0, img, (img.width() - w) // 2, (img.height() - h) // 2, w, h)
        p.fillRect(0, 0, w, h, QColor(0, 0, 0, 70) if not theme.clair() else QColor(255, 255, 255, 40))
        p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


class Ecran(QWidget):
    """Un écran recouvert de marbre."""

    def __init__(self, module, ecran, heure=True):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.module = module
        self.ecran = ecran
        self.heure = heure
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.setGeometry(ecran.geometry())
        self.fond = _fond(ecran.geometry().size(), ecran.devicePixelRatio())
        self.setWindowOpacity(0.0)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        p.drawPixmap(0, 0, self.fond)
        t = accueil_plus.maintenant()
        r = accueil_plus.rect_lueur(t * 0.8, w, h)
        p.save()
        p.setOpacity(0.22 if theme.clair() else 0.10)
        p.drawPixmap(r, accueil_plus._tache_lumiere(), QRectF(0, 0, 128, 128))
        p.restore()
        if self.heure:
            self._dessiner_heure(p, w, h)
        p.end()

    def _dessiner_heure(self, p, w, h):
        # l'heure se promène très lentement (pas d'image figée qui marque l'écran)
        t = time.time()
        cx = w * (0.5 + 0.18 * math.sin(t / 97.0))
        cy = h * (0.46 + 0.14 * math.sin(t / 131.0 + 0.7))
        maint = time.localtime()
        k = max(0.6, min(w / 1920.0, h / 1080.0))
        f = QFont("Segoe UI Variable Display", int(150 * k))
        f.setWeight(QFont.Weight.Light)
        p.setFont(f)
        p.setPen(theme.encre(235))
        p.drawText(QRectF(cx - 600 * k, cy - 120 * k, 1200 * k, 200 * k),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom, time.strftime("%H:%M", maint))
        f2 = QFont("Segoe UI Variable Text", int(20 * k))
        p.setFont(f2)
        p.setPen(theme.encre(150))
        date = f"{JOURS[maint.tm_wday]} {maint.tm_mday} {MOIS[maint.tm_mon - 1]}"
        meteo = ""
        vivant = self.module.vivant()
        if vivant is not None and vivant.meteo:
            try:
                meteo = f"   ·   {round(vivant.meteo['temp'])}°"
            except Exception:
                meteo = ""
        p.drawText(QRectF(cx - 600 * k, cy + 92 * k, 1200 * k, 40 * k), Qt.AlignmentFlag.AlignHCenter, date + meteo)

    # n'importe quel clic / touche → on ferme
    def mousePressEvent(self, e):
        self.module.fermer()

    def keyPressEvent(self, e):
        self.module.fermer()


class Economiseur:
    """Module « economiseur » (service "economiseur")."""

    def __init__(self, noyau):
        self.noyau = noyau
        self.ecrans = []
        self._garde = QTimer(interval=15000)               # au repos : un coup d'œil toutes les 15 s
        self._garde.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._garde.timeout.connect(self._verifier)
        self._image = QTimer(interval=200)                 # affiché : 5 images/s
        self._image.timeout.connect(self._animer)
        self._appui = None
        self._ouvert_a = 0.0

    def demarrer(self):
        self.noyau.services["economiseur"] = self
        self._garde.start()

    def arreter(self):
        self._garde.stop()
        self.fermer()

    # ------------------------------------------------------------------ quand se montrer
    def vivant(self):
        tableau = self.noyau.services.get("tableau_de_bord")
        return getattr(tableau, "vivant", None)

    def _occupe(self):
        n = self.noyau
        if getattr(n, "plein_ecran", False) or getattr(n, "mode_jeu", False) or getattr(n, "mode_stream", False):
            return True
        video = n.services.get("video")
        if video is not None and video.debut is not None:
            return True
        systeme = n.services.get("systeme")
        musique = getattr(systeme, "musique", None)
        if musique and musique.get("en_lecture"):
            return True                                     # musique, YouTube, Netflix… → on ne coupe pas l'image
        return False

    def _verifier(self):
        if self.ecrans or not self.noyau.reglage("economiseur"):
            return
        minutes = max(1, int(self.noyau.reglage("economiseur_minutes") or 10))
        if wa.secondes_inactif() >= minutes * 60 and not self._occupe():
            self.montrer()

    # ------------------------------------------------------------------ affichage
    def montrer(self):
        if self.ecrans:
            return
        log.info("Économiseur d'écran : affiché.")
        principal = QGuiApplication.primaryScreen()
        for e in QGuiApplication.screens():
            f = Ecran(self, e, heure=True)
            self.ecrans.append(f)
            f.show()
            wa.garder_au_dessus(int(f.winId()))
        for f in self.ecrans:
            if f.ecran is principal:
                f.activateWindow()
        self._appui = wa.dernier_appui()
        self._ouvert_a = time.monotonic()
        self._image.start()

    def _animer(self):
        # un geste n'importe où (même sur une autre appli) → on ferme
        if time.monotonic() - self._ouvert_a > 0.8:
            appui = wa.dernier_appui()
            if appui is not None and self._appui is not None and appui != self._appui:
                self.fermer()
                return
        else:
            self._appui = wa.dernier_appui()
        for f in self.ecrans:
            if f.windowOpacity() < 1.0:
                f.setWindowOpacity(min(1.0, f.windowOpacity() + 0.12))     # apparition en ~1,5 s
            f.update()

    def fermer(self):
        if not self.ecrans:
            return
        self._image.stop()
        for f in self.ecrans:
            f.close()
        self.ecrans = []
        log.info("Économiseur d'écran : fermé.")
