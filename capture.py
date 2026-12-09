# -*- coding: utf-8 -*-
"""
capture.py — La capture d'écran d'Aura (Win+Maj+S, à la place de l'outil Capture de Windows).

L'écran se fige et s'assombrit :
  • glisse pour choisir une zone ;
  • un simple clic prend la fenêtre sous la souris (elle s'éclaire au survol) ;
  • Entrée = tout l'écran · Échap ou clic droit = annuler.
La capture est copiée (Ctrl+V direct), enregistrée dans Images\\Captures d'écran,
posée dans le dépôt de l'île, et l'île la montre 3 secondes.
"""

import logging
import os
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

import windows_api as wa
from panneaux import police, texte

# le voile de capture est toujours sombre : couleurs fixes, quel que soit le thème
BLANC = QColor(245, 245, 247, 240)
GRIS = QColor(220, 220, 228, 150)

log = logging.getLogger("aura")


def dossier_captures():
    base = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Pictures")
    dossier = os.path.join(base, "Screenshots")             # = « Captures d'écran » dans l'explorateur
    os.makedirs(dossier, exist_ok=True)
    return dossier


class Voile(QWidget):
    """Un écran figé, assombri, sur lequel on choisit ce qu'on capture."""

    def __init__(self, module, ecran, image):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setWindowTitle("Aura — Capture")
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.module = module
        self.ecran = ecran
        self.image = image                    # QPixmap de l'écran entier (avec son échelle)
        self.depart = None
        self.selection = None                 # QRectF en coordonnées du voile
        self.survol = None                    # QRectF de la fenêtre sous la souris
        self._origine = None                  # coin haut-gauche du voile en vrais pixels
        self.setGeometry(ecran.geometry())

    def ouvrir(self):
        self.showFullScreen()
        hwnd = int(self.winId())
        r = wa.rect_fenetre(hwnd)
        self._origine = (r[0], r[1]) if r else (0, 0)
        wa.activer(hwnd)
        self.activateWindow()
        self.setFocus()

    # ------------------------------------------------------------------ conversions
    def _vers_local(self, rect_phys):
        dpr = self.devicePixelRatioF()
        ox, oy = self._origine
        g, h, d, b = rect_phys
        return QRectF((g - ox) / dpr, (h - oy) / dpr, (d - g) / dpr, (b - h) / dpr).intersected(QRectF(self.rect()))

    def _fenetre_sous(self, pos):
        dpr = self.devicePixelRatioF()
        x, y = self._origine[0] + pos.x() * dpr, self._origine[1] + pos.y() * dpr
        for rect in self.module.fenetres:
            if rect[0] <= x < rect[2] and rect[1] <= y < rect[3]:
                r = self._vers_local(rect)
                return r if r.width() > 4 and r.height() > 4 else None
        return None

    # ------------------------------------------------------------------ souris / clavier
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.module.annuler()
            return
        self.depart = e.position()
        self.selection = None

    def mouseMoveEvent(self, e):
        if self.depart is not None:
            self.selection = QRectF(self.depart, e.position()).normalized()
            self.survol = None
        else:
            self.survol = self._fenetre_sous(e.position())
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or self.depart is None:
            return
        sel = self.selection
        self.depart = None
        if sel is not None and sel.width() > 4 and sel.height() > 4:
            self.module.terminer(self, sel)
        else:                                               # simple clic : la fenêtre, sinon l'écran entier
            self.module.terminer(self, self._fenetre_sous(e.position()) or QRectF(self.rect()))

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.module.annuler()
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.module.terminer(self, QRectF(self.rect()))

    # ------------------------------------------------------------------ dessin
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        p.drawPixmap(r, self.image, QRectF(self.image.rect()))
        clair = self.selection or self.survol
        voile = QPainterPath()
        voile.addRect(r)
        if clair is not None:
            trou = QPainterPath()
            trou.addRoundedRect(clair, 4, 4)
            voile = voile.subtracted(trou)
        p.fillPath(voile, QColor(0, 0, 0, 115))
        if clair is not None:
            p.setPen(QPen(QColor(255, 255, 255, 210), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(clair, 4, 4)
            dpr = self.devicePixelRatioF()
            t = f"{round(clair.width() * dpr)} × {round(clair.height() * dpr)}"
            self._pastille(p, QPointF(clair.center().x(), min(r.bottom() - 24, clair.bottom() + 22)), t)
        self._pastille(p, QPointF(r.center().x(), r.top() + 34),
                       ("● Zone à FILMER  ·  Glisse pour une zone  ·  Clic = fenêtre  ·  Entrée = écran entier  ·  Échap = annuler"
                        if self.module.rappel_video else
                        "Glisse pour une zone  ·  Clic = fenêtre  ·  Entrée = écran entier  ·  Échap = annuler"))
        p.end()

    def _pastille(self, p, centre, chaine):
        fnt = police(12.5, True)
        w = QFontMetricsF(fnt).horizontalAdvance(chaine) + 28
        z = QRectF(centre.x() - w / 2, centre.y() - 15, w, 30)
        forme = QPainterPath()
        forme.addRoundedRect(z, 15, 15)
        p.fillPath(forme, QColor(10, 10, 12, 220))
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.drawPath(forme)
        texte(p, z, chaine, fnt, BLANC, Qt.AlignmentFlag.AlignCenter)


class Capture:
    """Module « capture »."""

    def __init__(self, noyau):
        self.noyau = noyau
        self.voiles = []
        self.fenetres = []
        self.rappel_video = None        # mode « vidéo » : on rend la zone choisie (en vrais pixels) au lieu de capturer

    def demarrer(self):
        if not self.noyau.reglage("capture_aura"):
            return
        self.noyau.services["capture"] = self

    def arreter(self):
        self.annuler()

    def commencer(self):
        if self.voiles:
            return
        # 1) on fige tous les écrans AVANT d'afficher quoi que ce soit
        images = [(e, e.grabWindow(0)) for e in QGuiApplication.screens()]
        # 2) les fenêtres (pour le clic = fenêtre entière), de la plus en avant à la plus en arrière
        self.fenetres = []
        try:
            for f in wa.lister_fenetres(pid_a_exclure=os.getpid()):
                if not wa.est_reduite(f["hwnd"]):
                    r = wa.cadre_visible(f["hwnd"])
                    if r:
                        self.fenetres.append(r)
        except Exception:
            pass
        for ecran, image in images:
            v = Voile(self, ecran, image)
            self.voiles.append(v)
            v.ouvrir()
        sous_souris = QGuiApplication.screenAt(QCursor.pos())
        for v in self.voiles:
            if v.ecran is sous_souris:
                wa.activer(int(v.winId()))
                v.activateWindow()

    def annuler(self):
        if self.rappel_video is not None and not self.voiles:
            self.rappel_video = None
        for v in self.voiles:
            v.close()
            v.deleteLater()
        self.voiles = []

    def choisir_zone(self, rappel):
        """Pour la capture vidéo : même voile, mais on renvoie la zone (x, y, l, h en vrais pixels)."""
        self.rappel_video = rappel
        self.commencer()

    def terminer(self, voile, rect):
        if self.rappel_video is not None:
            rappel, self.rappel_video = self.rappel_video, None
            dpr = voile.devicePixelRatioF()
            ox, oy = voile._origine
            zone = (int(ox + rect.x() * dpr), int(oy + rect.y() * dpr), int(rect.width() * dpr), int(rect.height() * dpr))
            self.annuler()
            QTimer.singleShot(150, lambda: rappel(zone))
            return
        dpr = voile.image.devicePixelRatio() or voile.devicePixelRatioF()
        k = voile.image.width() / max(1.0, voile.width())             # vrais pixels par point du voile
        morceau = voile.image.copy(int(rect.x() * k), int(rect.y() * k), int(rect.width() * k), int(rect.height() * k))
        morceau.setDevicePixelRatio(1.0)
        self.annuler()
        QTimer.singleShot(0, lambda: self._ranger(morceau))

    def _ranger(self, image):
        nom = time.strftime("Capture %Y-%m-%d %H-%M-%S.png")
        chemin = os.path.join(dossier_captures(), nom)
        try:
            image.save(chemin, "PNG")
        except Exception as e:
            log.warning("Capture : enregistrement impossible (%s).", e)
            chemin = None
        QGuiApplication.clipboard().setPixmap(image)
        ile = self.noyau.services.get("ile")
        if ile is not None:
            if chemin:
                ile.ajouter_fichiers([chemin])
            ile.reagir("capture", duree=3.0, image=image, chemin=chemin)
        log.info("Capture : %s", chemin or "copiée seulement")
