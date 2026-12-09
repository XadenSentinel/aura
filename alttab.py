# -*- coding: utf-8 -*-
"""
alttab.py — L'Alt+Tab d'Aura, en marbre.

Alt+Tab (et Alt+Maj+Tab pour reculer, flèches, Échap pour annuler, Entrée pour valider) :
une plaque de marbre au milieu de l'écran, avec l'aperçu EN DIRECT de chaque fenêtre
(c'est Windows qui le dessine, comme son Alt+Tab : ça ne coûte rien à Aura).
Un Alt+Tab rapide bascule direct sur la fenêtre d'avant, sans rien afficher.
Souris : survol = sélection, clic = y aller.

Pendant un jeu en plein écran, on laisse l'Alt+Tab de Windows (plus sûr avec les jeux).
"""

import logging
import math
import os

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

import theme
import windows_api as wa
from dock import charger_icone, dessiner_marbre
from panneaux import BLANC, GRIS, police, texte

log = logging.getLogger("aura")


class FenetreAltTab(QWidget):
    CARTE = (224, 172)        # une carte : aperçu + titre
    APERCU = (204, 124)
    ECART = 12
    PAD = 22
    COLS_MAX = 6
    MAX = 18

    def __init__(self, module):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Aura — Alt+Tab")
        self.setMouseTracking(True)
        self.module = module
        self.fenetres = []
        self.choix = 0
        self.cartes = []
        self.vignettes = {}            # hwnd → identifiant DWM
        self.icones = {}

    # ------------------------------------------------------------------ disposition
    def disposer(self, ecran):
        n = len(self.fenetres)
        cols = max(1, min(self.COLS_MAX, n))
        lignes = max(1, math.ceil(n / cols))
        cw, ch = self.CARTE
        w = cols * cw + (cols - 1) * self.ECART + 2 * self.PAD
        h = lignes * ch + (lignes - 1) * self.ECART + 2 * self.PAD
        geo = ecran.geometry()
        self.setGeometry(int(geo.center().x() - w / 2), int(geo.center().y() - h / 2), int(w), int(h))
        self.cartes = []
        for i in range(n):
            l, c = divmod(i, cols)
            dans_ligne = min(cols, n - l * cols)            # dernière ligne centrée
            decal = (cols - dans_ligne) * (cw + self.ECART) / 2
            x = self.PAD + decal + c * (cw + self.ECART)
            y = self.PAD + l * (ch + self.ECART)
            self.cartes.append(QRectF(x, y, cw, ch))

    def _zone_apercu(self, carte):
        aw, ah = self.APERCU
        return QRectF(carte.center().x() - aw / 2, carte.top() + 10, aw, ah)

    # ------------------------------------------------------------------ vignettes DWM
    def poser_vignettes(self):
        self.retirer_vignettes()
        moi = int(self.winId())
        dpr = self.devicePixelRatioF()
        for f, carte in zip(self.fenetres, self.cartes):
            hwnd = f["hwnd"]
            if wa.est_reduite(hwnd):
                continue                                   # réduite : Windows n'a pas d'aperçu, on met l'icône
            ident = wa.creer_vignette(moi, hwnd)
            if not ident:
                continue
            zone = self._zone_apercu(carte)
            taille = wa.taille_vignette(ident) or (16, 9)
            sw, sh = max(1, taille[0]), max(1, taille[1])
            k = min(zone.width() / sw, zone.height() / sh)
            w, h = sw * k, sh * k
            x = zone.center().x() - w / 2
            y = zone.center().y() - h / 2
            wa.placer_vignette(ident, x * dpr, y * dpr, w * dpr, h * dpr)
            self.vignettes[hwnd] = ident
        self.update()

    def retirer_vignettes(self):
        for ident in self.vignettes.values():
            wa.retirer_vignette(ident)
        self.vignettes = {}

    # ------------------------------------------------------------------ souris
    def mouseMoveEvent(self, e):
        for i, c in enumerate(self.cartes):
            if c.contains(e.position()) and i != self.choix:
                self.choix = i
                self.update()
                break

    def mousePressEvent(self, e):
        for i, c in enumerate(self.cartes):
            if c.contains(e.position()):
                self.choix = i
                self.module.terminer(True)
                return

    # ------------------------------------------------------------------ dessin
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(self.rect())
        forme = QPainterPath()
        forme.addRoundedRect(r, 26, 26)
        p.fillPath(forme, theme.fond(245))
        dessiner_marbre(p, r, forme, self.devicePixelRatioF(), centre=(0.5, 0.5), opacite=0.8)
        p.fillPath(forme, theme.voile(60))                       # un peu plus sombre : les aperçus ressortent
        reflet = QLinearGradient(r.topLeft(), r.bottomLeft())
        reflet.setColorAt(0.0, theme.reflet(26))
        reflet.setColorAt(0.35, theme.reflet(0))
        p.fillPath(forme, reflet)
        p.setPen(QPen(theme.encre(30), 1))
        p.drawPath(forme)
        for i, (f, carte) in enumerate(zip(self.fenetres, self.cartes)):
            if i == self.choix:
                fond = QPainterPath()
                fond.addRoundedRect(carte, 16, 16)
                p.fillPath(fond, theme.encre(38))
            zone = self._zone_apercu(carte)
            if f["hwnd"] not in self.vignettes:                 # pas d'aperçu : grande icône
                fond = QPainterPath()
                fond.addRoundedRect(zone, 10, 10)
                p.fillPath(fond, theme.encre(14))
                ic = self._icone(f, 56)
                if ic is not None and not ic.isNull():
                    p.drawPixmap(QRectF(zone.center().x() - 28, zone.center().y() - 28, 56, 56), ic,
                                 QRectF(ic.rect()))
            # icône + titre sous l'aperçu
            y = zone.bottom() + 10
            ic = self._icone(f, 18)
            x = carte.left() + 14
            if ic is not None and not ic.isNull():
                p.drawPixmap(QRectF(x, y + 1, 18, 18), ic, QRectF(ic.rect()))
            texte(p, QRectF(x + 24, y, carte.right() - 14 - x - 24, 20), f["titre"], police(12.5, i == self.choix),
                  BLANC if i == self.choix else GRIS)
        p.end()

    def _icone(self, f, taille):
        cle = (f["exe"], taille)
        if cle not in self.icones:
            dpr = self.devicePixelRatioF()
            try:
                self.icones[cle] = charger_icone(f["exe"], f["processus"], int(taille * dpr))
            except Exception:
                self.icones[cle] = None
        return self.icones[cle]


class AltTab:
    """Module « alttab »."""

    def __init__(self, noyau):
        self.noyau = noyau
        self.fenetre = None
        self.actif = False
        self._montrer_plus_tard = None

    def demarrer(self):
        if not self.noyau.reglage("alt_tab_aura"):
            return
        self.fenetre = FenetreAltTab(self)
        self._montrer_plus_tard = QTimer(singleShot=True, interval=110)
        self._montrer_plus_tard.timeout.connect(self._montrer)
        rappels = self.noyau.services.setdefault("alt_tab", {})
        rappels.update(debut=self.debut, suivant=self.suivant, fin=self.terminer)
        self.noyau.services["alttab"] = self

    def arreter(self):
        rappels = self.noyau.services.get("alt_tab")
        if rappels is not None:
            rappels.clear()
        if self.fenetre is not None:
            self.fenetre.retirer_vignettes()
            self.fenetre.close()

    # ------------------------------------------------------------------ appelés par le crochet clavier
    def debut(self, sens):
        """Alt+Tab vient d'être pressé. Renvoie False pour laisser faire Windows."""
        if self.noyau.plein_ecran:
            return False
        try:
            fenetres = wa.lister_fenetres(pid_a_exclure=os.getpid())
        except Exception:
            return False
        if not fenetres:
            return False
        f = self.fenetre
        f.fenetres = fenetres[:FenetreAltTab.MAX]
        n = len(f.fenetres)
        # comme Windows : on part sur la fenêtre d'avant (la 2e de la pile)
        f.choix = (1 if sens > 0 else n - 1) % n if n > 1 else 0
        self.actif = True
        self._montrer_plus_tard.start()
        return True

    def suivant(self, sens):
        if not self.actif:
            return
        f = self.fenetre
        if f.fenetres:
            f.choix = (f.choix + sens) % len(f.fenetres)
        if not f.isVisible():
            self._montrer_plus_tard.stop()
            QTimer.singleShot(0, self._montrer)
        else:
            f.update()

    def terminer(self, valider):
        if not self.actif:
            return
        self.actif = False
        self._montrer_plus_tard.stop()
        f = self.fenetre
        cible = f.fenetres[f.choix]["hwnd"] if valider and f.fenetres else None
        QTimer.singleShot(0, lambda: self._fermer(cible))

    # ------------------------------------------------------------------
    def _montrer(self):
        if not self.actif:
            return
        f = self.fenetre
        ecran = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        premier = wa.fenetre_premier_plan()
        if premier:
            mon = wa.moniteur_de_fenetre(premier)
            if mon:
                x, y = (mon["ecran"][0] + mon["ecran"][2]) // 2, (mon["ecran"][1] + mon["ecran"][3]) // 2
                for e in QGuiApplication.screens():
                    g = e.geometry()
                    dpr = e.devicePixelRatio()
                    if g.x() * dpr <= x < (g.x() + g.width()) * dpr and g.y() * dpr <= y < (g.y() + g.height()) * dpr:
                        ecran = e
                        break
        f.disposer(ecran)
        f.show()
        wa.preparer_fenetre_flottante(int(f.winId()))
        wa.garder_au_dessus(int(f.winId()))
        f.poser_vignettes()

    def _fermer(self, cible):
        f = self.fenetre
        f.retirer_vignettes()
        f.hide()
        f.icones.clear()
        if cible and wa.est_valide(cible):
            wa.activer(cible)
