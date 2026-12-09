# -*- coding: utf-8 -*-
"""
demarrage.py — L'écran de démarrage d'Aura.

Pendant qu'Aura se charge, chaque écran est recouvert de marbre avec la perle
et « Aura » au centre : on ne voit plus le bureau Windows clignoter.
Dès que tout est prêt (au moins ~1,2 s pour que ce soit joli), tout s'efface en douceur.
Réglage : ecran_demarrage.
"""

import time

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImageReader, QLinearGradient, QPainter, QPixmap, QRadialGradient
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication, QWidget

import theme

DUREE_MINI = 1.2          # secondes d'affichage minimum
FONDU = 650               # ms pour disparaître


def _marbre(w, h):
    lecteur = QImageReader(theme.fichier_marbre("marbre_accueil.jpg"))
    t = lecteur.size()
    if t.isValid() and t.width() > 0:
        e = max(w / t.width(), h / t.height())
        if e < 1:
            lecteur.setScaledSize(QSize(int(t.width() * e + 1), int(t.height() * e + 1)))
    img = lecteur.read()
    return None if img.isNull() else img


class _Voile(QWidget):
    def __init__(self, ecran, logo, principal):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setGeometry(ecran.geometry())
        self.principal = principal
        dpr = ecran.devicePixelRatio()
        g = ecran.geometry()
        self.fond = QPixmap(int(g.width() * dpr), int(g.height() * dpr))
        self.fond.setDevicePixelRatio(dpr)
        self.fond.fill(theme.fond())
        p = QPainter(self.fond)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w, h = g.width(), g.height()
        img = _marbre(w * dpr, h * dpr)
        if img is not None:
            sw, sh = min(img.width(), w * dpr), min(img.height(), h * dpr)
            p.drawImage(QRectF(0, 0, w, h), img, QRectF((img.width() - sw) / 2, (img.height() - sh) / 2, sw, sh))
        voile = QLinearGradient(0, 0, 0, h)
        voile.setColorAt(0.0, theme.voile(110))
        voile.setColorAt(1.0, theme.voile(190))
        p.fillRect(QRectF(0, 0, w, h), voile)
        if principal:
            k = max(0.7, min(1.4, h / 1080))
            c = QRectF(w / 2 - 90 * k, h * 0.42 - 90 * k, 180 * k, 180 * k)
            lueur = QRadialGradient(c.center(), 160 * k)
            lueur.setColorAt(0.0, QColor(255, 255, 255, 34 if not theme.clair() else 0))
            lueur.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(c.adjusted(-90 * k, -90 * k, 90 * k, 90 * k), lueur)
            p.drawPixmap(c.adjusted(30 * k, 30 * k, -30 * k, -30 * k), logo, QRectF(logo.rect()))
            f = QFont("Segoe UI Variable Display", int(40 * k))
            f.setWeight(QFont.Weight.ExtraLight)
            f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 135)
            p.setFont(f)
            p.setPen(theme.encre(235))
            p.drawText(QRectF(0, c.bottom() + 6 * k, w, 70 * k), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "AURA")
        p.end()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.fond)
        p.end()


class EcranDemarrage:
    def __init__(self, logo_style="perle_blanche"):
        self.debut = time.monotonic()
        self.voiles = []
        try:
            from dock import logo_aura
            logo = logo_aura(240, logo_style)
        except Exception:
            logo = QPixmap(240, 240)
            logo.fill(Qt.GlobalColor.transparent)
        principal = QGuiApplication.primaryScreen()
        for e in QGuiApplication.screens():
            v = _Voile(e, logo, e is principal)
            v.show()
            self.voiles.append(v)
        QApplication.processEvents()          # affiché tout de suite, avant le chargement des modules

    def finir(self):
        """À appeler quand Aura est prêt : on attend la durée mini puis tout s'efface."""
        reste = max(0, int((DUREE_MINI - (time.monotonic() - self.debut)) * 1000))
        QTimer.singleShot(reste, self._effacer)

    def _effacer(self):
        self._anims = []
        for v in self.voiles:
            a = QPropertyAnimation(v, b"windowOpacity")
            a.setDuration(FONDU)
            a.setStartValue(1.0)
            a.setEndValue(0.0)
            a.setEasingCurve(QEasingCurve.Type.InOutCubic)
            a.finished.connect(v.close)
            a.finished.connect(v.deleteLater)
            a.start()
            self._anims.append(a)
        QTimer.singleShot(FONDU + 200, self._liberer)

    def _liberer(self):
        self.voiles = []
        self._anims = []
