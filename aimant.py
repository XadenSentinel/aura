# -*- coding: utf-8 -*-
"""
aimant.py — Les fenêtres aimantées d'Aura.

Au clavier (la fenêtre active) :
  Win+←  /  Win+→   moitié gauche / droite (encore une fois → écran voisin)
  Win+↑             quart du haut si déjà en moitié, sinon plein écran
  Win+↓             quart du bas si en moitié, plein écran → taille d'avant, sinon réduire
  Win+Maj+← / →     envoie la fenêtre sur l'écran d'à côté, à la même place

À la souris : tire une fenêtre contre un bord de l'écran
  bord gauche / droit → moitié · coins → quart · bord du haut → plein écran.
Un aperçu en marbre montre où elle va atterrir ; lâche pour la poser.

Les fenêtres gardent une petite marge entre elles (réglage "aimant_marge", 8 par défaut).
Rien ne tourne quand tu ne tires pas de fenêtre.
"""

import logging
import os

from PySide6.QtCore import QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

import theme
import windows_api as wa
from dock import dessiner_marbre

log = logging.getLogger("aura")

VK_GAUCHE, VK_HAUT, VK_DROITE, VK_BAS = 0x25, 0x26, 0x27, 0x28
BORD = 6               # distance au bord (en vrais pixels) qui déclenche l'aimant
COIN = 0.18            # zone des coins : 18 % de la hauteur de l'écran


class Apercu(QWidget):
    """La plaque de marbre translucide qui montre où la fenêtre va se poser."""

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Aura — Aimant")
        self._fondu = QVariantAnimation(self, duration=140, startValue=0.0, endValue=1.0)
        self._fondu.valueChanged.connect(lambda v: self.setWindowOpacity(float(v)))

    def montrer(self, sous, rect):
        premiere = not self.isVisible()
        if premiere:
            self.setWindowOpacity(0.0)
            self.show()
            wa.preparer_fenetre_flottante(int(self.winId()))
        wa.poser_sous(int(self.winId()), sous, *rect)
        if premiere:
            self._fondu.start()
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        forme = QPainterPath()
        forme.addRoundedRect(r, 18, 18)
        p.fillPath(forme, theme.fond(150))
        dessiner_marbre(p, r, forme, self.devicePixelRatioF(), centre=(0.5, 0.5), opacite=0.45)
        reflet = QLinearGradient(r.topLeft(), r.bottomLeft())
        reflet.setColorAt(0.0, theme.reflet(36))
        reflet.setColorAt(0.3, theme.reflet(0))
        p.fillPath(forme, reflet)
        p.setPen(QPen(theme.encre(60), 1.2))
        p.drawPath(forme)
        p.end()


class Aimant:
    """Module « aimant »."""

    def __init__(self, noyau):
        self.noyau = noyau
        self.apercu = None
        self._crochet = None
        self._tire = None                 # fenêtre qu'on est en train de tirer
        self._debut = None                # (taille au départ, agrandie au départ)
        self._zone = None                 # (moniteur, nom de zone) visée pendant le glisser
        self._suivi = QTimer(interval=35)
        self._suivi.timeout.connect(self._suivre)
        self.etats = {}                   # hwnd → (rect visible posé, nom de zone)
        self.avant = {}                   # hwnd → rect visible avant le 1er aimantage

    # ------------------------------------------------------------------ module
    def demarrer(self):
        if not self.noyau.reglage("fenetres_aimantees"):
            return
        self.apercu = Apercu()
        self._crochet = wa.CrochetDeplacement(lambda debut, h: QTimer.singleShot(0, lambda: self._deplacement(debut, h)))
        self.noyau.services["aimant"] = self

    def arreter(self):
        self._suivi.stop()
        if self._crochet is not None:
            self._crochet.arreter()
        if self.apercu is not None:
            self.apercu.close()

    # ------------------------------------------------------------------ géométrie
    def _marge(self, hwnd):
        return round(int(self.noyau.reglage("aimant_marge") or 8) * wa.dpi_fenetre(hwnd) / 96)

    def rect_zone(self, travail, nom, m):
        g, h, d, b = travail
        mx, my = (g + d) // 2, (h + b) // 2
        demi = m // 2
        return {
            "gauche": (g + m, h + m, mx - demi, b - m),
            "droite": (mx + demi, h + m, d - m, b - m),
            "haut_gauche": (g + m, h + m, mx - demi, my - demi),
            "bas_gauche": (g + m, my + demi, mx - demi, b - m),
            "haut_droite": (mx + demi, h + m, d - m, my - demi),
            "bas_droite": (mx + demi, my + demi, d - m, b - m),
            "max": (g + m, h + m, d - m, b - m),          # (seulement pour l'aperçu : on agrandit pour de vrai)
        }[nom]

    @staticmethod
    def _moniteurs():
        return sorted(wa.lister_moniteurs(), key=lambda mo: (mo["ecran"][0], mo["ecran"][1]))

    def _moniteur_de(self, hwnd):
        mo = wa.moniteur_de_fenetre(hwnd)
        if mo is None:
            return None
        for m in self._moniteurs():
            if m["ecran"] == mo["ecran"]:
                return m
        return mo

    def _voisin(self, mo, sens):
        liste = self._moniteurs()
        try:
            i = [m["ecran"] for m in liste].index(mo["ecran"])
        except ValueError:
            return None
        j = i + sens
        return liste[j] if 0 <= j < len(liste) else None

    def poser(self, hwnd, mo, nom):
        if hwnd not in self.etats and not wa.est_agrandie(hwnd):
            self.avant[hwnd] = wa.cadre_visible(hwnd)
        if nom == "max":
            if wa.moniteur_de_fenetre(hwnd)["ecran"] != mo["ecran"]:
                self.poser(hwnd, mo, "gauche")               # on la passe d'abord sur le bon écran
            wa.agrandir(hwnd)
            self.etats[hwnd] = (None, "max")
            return
        rect = self.rect_zone(mo["travail"], nom, self._marge(hwnd))
        wa.placer_fenetre(hwnd, *rect)
        self.etats[hwnd] = (rect, nom)

    def zone_actuelle(self, hwnd):
        if wa.est_agrandie(hwnd):
            return "max"
        etat = self.etats.get(hwnd)
        if not etat or etat[0] is None:
            return None
        visible = wa.cadre_visible(hwnd)
        if visible and all(abs(a - b) <= 6 for a, b in zip(visible, etat[0])):
            return etat[1]
        self.etats.pop(hwnd, None)                           # elle a été bougée à la main depuis
        return None

    def liberer(self, hwnd):
        """Remet la fenêtre à sa taille d'avant l'aimant."""
        self.etats.pop(hwnd, None)
        avant = self.avant.pop(hwnd, None)
        if wa.est_agrandie(hwnd):
            wa.restaurer(hwnd)
        if avant:
            wa.placer_fenetre(hwnd, *avant)

    # ------------------------------------------------------------------ clavier
    def _cible_clavier(self):
        hwnd = wa.fenetre_premier_plan()
        if not hwnd or wa.pid_fenetre(hwnd) == os.getpid() or not wa.est_fenetre_appli(hwnd):
            return None
        return hwnd

    def fleche(self, vk):
        hwnd = self._cible_clavier()
        if hwnd is None:
            return
        mo = self._moniteur_de(hwnd)
        if mo is None:
            return
        zone = self.zone_actuelle(hwnd)
        if wa.touche_enfoncee(0x10) and vk in (VK_GAUCHE, VK_DROITE):          # Maj : écran voisin
            voisin = self._voisin(mo, -1 if vk == VK_GAUCHE else 1)
            if voisin is not None:
                if zone:
                    self.poser(hwnd, voisin, zone)
                else:
                    v = wa.cadre_visible(hwnd)
                    w, h = v[2] - v[0], v[3] - v[1]
                    t = voisin["travail"]
                    cx, cy = (t[0] + t[2]) // 2, (t[1] + t[3]) // 2
                    wa.placer_fenetre(hwnd, cx - w // 2, cy - h // 2, cx + w // 2, cy + h // 2)
            return
        if vk == VK_GAUCHE:
            if zone == "gauche":
                voisin = self._voisin(mo, -1)
                if voisin is not None:
                    self.poser(hwnd, voisin, "droite")
            elif zone == "droite":
                self.liberer(hwnd)
            elif zone in ("haut_droite", "bas_droite"):
                self.poser(hwnd, mo, zone.replace("droite", "gauche"))
            else:
                self.poser(hwnd, mo, "gauche")
        elif vk == VK_DROITE:
            if zone == "droite":
                voisin = self._voisin(mo, 1)
                if voisin is not None:
                    self.poser(hwnd, voisin, "gauche")
            elif zone == "gauche":
                self.liberer(hwnd)
            elif zone in ("haut_gauche", "bas_gauche"):
                self.poser(hwnd, mo, zone.replace("gauche", "droite"))
            else:
                self.poser(hwnd, mo, "droite")
        elif vk == VK_HAUT:
            suite = {"gauche": "haut_gauche", "droite": "haut_droite", "bas_gauche": "gauche",
                     "bas_droite": "droite", None: "max"}
            if zone in suite:
                self.poser(hwnd, mo, suite[zone])
        elif vk == VK_BAS:
            if zone == "max":
                self.liberer(hwnd)
            elif zone in ("gauche", "droite", "haut_gauche", "haut_droite"):
                suite = {"gauche": "bas_gauche", "droite": "bas_droite", "haut_gauche": "gauche",
                         "haut_droite": "droite"}
                self.poser(hwnd, mo, suite[zone])
            else:
                wa.reduire(hwnd)

    # ------------------------------------------------------------------ souris (glisser au bord)
    def _deplacement(self, debut, hwnd):
        if debut:
            if wa.pid_fenetre(hwnd) == os.getpid() or not wa.est_fenetre_appli(hwnd):
                return
            v = wa.cadre_visible(hwnd)
            self._tire = hwnd
            self._debut = ((v[2] - v[0], v[3] - v[1]) if v else None, wa.est_agrandie(hwnd))
            self._zone = None
            self._suivi.start()
            return
        if hwnd != self._tire:
            return
        self._suivi.stop()
        zone = self._zone
        self._tire = self._zone = None
        self.apercu.hide()
        if zone is not None:
            mo, nom = zone
            QTimer.singleShot(30, lambda: self.poser(hwnd, mo, nom))      # après Windows, pour avoir le dernier mot
        else:
            self.etats.pop(hwnd, None)

    def _redimensionne(self):
        """Vrai si on est en train de changer la TAILLE (pas de déplacer) : là, pas d'aimant."""
        taille, agrandie = self._debut
        if agrandie or taille is None:
            return False
        v = wa.cadre_visible(self._tire)
        return v is not None and (abs((v[2] - v[0]) - taille[0]) > 2 or abs((v[3] - v[1]) - taille[1]) > 2)

    def _suivre(self):
        if self._tire is None:
            self._suivi.stop()
            return
        x, y = wa.position_souris()
        zone = None
        if not self._redimensionne():
            for mo in self._moniteurs():
                g, h, d, b = mo["ecran"]
                if not (g <= x < d and h <= y < b):
                    continue
                coin = (b - h) * COIN
                if x <= g + BORD:
                    zone = (mo, "haut_gauche" if y < h + coin else "bas_gauche" if y > b - coin else "gauche")
                elif x >= d - 1 - BORD:
                    zone = (mo, "haut_droite" if y < h + coin else "bas_droite" if y > b - coin else "droite")
                elif y <= h + BORD:
                    zone = (mo, "max")
                break
        cle = (zone[0]["ecran"], zone[1]) if zone else None
        if cle == ((self._zone[0]["ecran"], self._zone[1]) if self._zone else None):
            return
        self._zone = zone
        if zone is None:
            self.apercu.hide()
        else:
            self.apercu.montrer(self._tire, self.rect_zone(zone[0]["travail"], zone[1], self._marge(self._tire)))
