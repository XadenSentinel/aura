# -*- coding: utf-8 -*-
"""
panneaux.py — Les panneaux d'Aura qui remplacent ceux de Windows :

  • Centre de contrôle (clic sur le son ou le Wi-Fi du dock, ou Win+A) :
    la musique en grand, le volume avec un curseur, et des tuiles
    Wi-Fi / Bluetooth / Capture d'écran / Paramètres.
  • Calendrier (clic sur l'heure, ou Win+N) : l'heure en grand, le mois,
    et tes notifications Windows (si tu autorises Aura à les lire).

Même matière que le dock et le lanceur : marbre noir sous une vitre.
Tout est dessiné à la main (pas de boutons Windows), et rien ne tourne
quand les panneaux sont fermés.
"""

import calendar
import os
import time

from PySide6.QtCore import (QEasingCurve, QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation, QRect,
                            QRectF, Qt, QTimer)
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

import theme
import windows_api as wa
from dock import JOURS, MOIS, FenetreDock, dessiner_marbre

BLANC = theme.encre_douce(240)
GRIS = theme.gris(150)
GRIS_PALE = theme.gris(90)


def police(px, gras=False):
    f = QFont()
    f.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
    f.setPixelSize(int(px))
    f.setWeight(QFont.Weight.DemiBold if gras else QFont.Weight.Normal)
    return f


def stylo(alpha=235, largeur=1.6):
    s = QPen(theme.encre_douce(alpha), largeur)
    s.setCapStyle(Qt.PenCapStyle.RoundCap)
    s.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return s


def texte(p, rect, chaine, fnt, couleur, align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter):
    p.setFont(fnt)
    p.setPen(couleur)
    fm = QFontMetricsF(fnt)
    p.drawText(rect, align, fm.elidedText(chaine, Qt.TextElideMode.ElideRight, rect.width()))


# ==========================================================================
# La base commune : une plaque de marbre qui s'ouvre au-dessus du dock
# ==========================================================================
class Panneau(QWidget):
    MARGE = 16
    LARGEUR = 344
    PAD = 18
    RAYON = 22.0
    OUTILS_CAPTURE = {"screenclippinghost.exe", "snippingtool.exe", "sharex.exe", "lightshot.exe",
                      "greenshot.exe", "obs64.exe", "gamebar.exe", "gamebarftserver.exe"}

    def __init__(self, noyau, titre):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(titre)
        self.setMouseTracking(True)
        self.noyau = noyau
        self.zones = {}            # nom → QRectF (là où on peut cliquer)
        self._survol = None
        self._appui = None
        self._anim = None
        self._ferme_en_cours = False
        self._bas = 0
        self._haut_ecran = 0
        self.resize(self.LARGEUR + 2 * self.MARGE, 200)

    @property
    def systeme(self):
        return self.noyau.services.get("systeme")

    # --- à écrire dans chaque panneau
    def disposer(self, x, y, largeur):
        """Range les zones, renvoie la hauteur du contenu."""
        return 0

    def dessiner(self, p):
        pass

    def clic(self, zone, pos):
        pass

    def avant_ouverture(self):
        pass

    # --- géométrie
    def _redisposer(self, garder_bas=True):
        self.zones = {}
        m, pad = self.MARGE, self.PAD
        h = self.disposer(m + pad, m + pad, self.LARGEUR - 2 * pad)
        hauteur = int(h + 2 * pad + 2 * m)
        if hauteur != self.height():
            if garder_bas and self.isVisible():
                # Le panneau grandit vers le HAUT (le bas reste collé au dock).
                # Si l'animation d'ouverture tourne encore, on la relance vers la nouvelle place,
                # sinon elle ramènerait le panneau à l'ancienne hauteur… et il passerait sous l'écran.
                y = max(self._haut_ecran, self._bas - hauteur)
                ouverture_en_cours = (self._anim is not None and not self._ferme_en_cours
                                      and self._anim.state() == QParallelAnimationGroup.State.Running)
                if ouverture_en_cours:
                    self._anim.stop()
                self.setGeometry(self.x(), y + (8 if ouverture_en_cours else 0), self.width(), hauteur)
                if ouverture_en_cours:
                    self._animer(QPoint(self.x(), y), 1.0)
            else:
                self.resize(self.width(), hauteur)
        self.update()

    def contenu(self):
        m = self.MARGE
        return QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)

    # --- ouverture / fermeture
    def basculer(self, ecran, x_centre, haut_dock):
        if self.isVisible() and not self._ferme_en_cours:
            self.fermer()
            return
        for nom in ("lanceur", "centre_controle", "calendrier"):      # un seul panneau à la fois
            autre = self.noyau.services.get(nom)
            if autre is not None and autre is not self and autre.isVisible():
                autre.fermer()
        self.avant_ouverture()
        self._redisposer(garder_bas=False)
        geo = ecran.geometry()
        x = int(max(geo.x() + 8, min(geo.x() + geo.width() - self.width() - 8, x_centre - self.width() / 2)))
        self._bas = int(haut_dock) + self.MARGE - 10
        self._haut_ecran = geo.y() + 10
        y = max(self._haut_ecran, self._bas - self.height())
        self._ferme_en_cours = False
        self.setWindowOpacity(0.0)
        self.move(x, y + 18)
        self.show()
        self.raise_()
        self.activateWindow()
        wa.activer(int(self.winId()))
        self._animer(QPoint(x, y), 1.0)

    def fermer(self):
        if not self.isVisible() or self._ferme_en_cours:
            return
        self._ferme_en_cours = True
        self._animer(self.pos() + QPoint(0, 14), 0.0, a_la_fin=self._fin_fermeture)

    def _fin_fermeture(self):
        if self._ferme_en_cours:
            self.hide()
            self._ferme_en_cours = False
            self.apres_fermeture()

    def apres_fermeture(self):
        pass

    def _animer(self, position, opacite, a_la_fin=None):
        if self._anim is not None:
            self._anim.stop()
        groupe = QParallelAnimationGroup(self)
        for prop, fin in ((b"pos", position), (b"windowOpacity", opacite)):
            anim = QPropertyAnimation(self, prop)
            anim.setDuration(190 if opacite else 140)
            anim.setEndValue(fin)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            groupe.addAnimation(anim)
        if a_la_fin:
            groupe.finished.connect(a_la_fin)
        groupe.start()
        self._anim = groupe

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.fermer()

    def changeEvent(self, event):
        if event.type() == event.Type.ActivationChange and not self.isActiveWindow() and self.isVisible():
            QTimer.singleShot(150, self._verifier_perte_focus)
        super().changeEvent(event)

    def _verifier_perte_focus(self):
        if not self.isVisible() or self.isActiveWindow() or self._ferme_en_cours:
            return
        fg = wa.user32.GetForegroundWindow()
        exe = os.path.basename(wa.chemin_processus(wa.pid_fenetre(fg))).lower() if fg else ""
        if exe in self.OUTILS_CAPTURE:
            QTimer.singleShot(400, self._verifier_perte_focus)
            return
        if fg and wa.pid_fenetre(fg) == os.getpid():
            return
        self.fermer()

    # --- souris
    def _zone_sous(self, pos):
        for nom, r in reversed(list(self.zones.items())):
            if r.contains(pos):
                return nom
        return None

    def mouseMoveEvent(self, event):
        z = self._zone_sous(event.position())
        if z != self._survol:
            self._survol = z
            self.setCursor(Qt.CursorShape.PointingHandCursor if z else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, _event):
        self._survol = None
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._appui = self._zone_sous(event.position())
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        z = self._zone_sous(event.position())
        appui, self._appui = self._appui, None
        self.update()
        if z is not None and z == appui:
            self.clic(z, event.position())

    # --- dessin
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._dessiner_plaque(p)
        self.dessiner(p)
        p.end()

    def _dessiner_plaque(self, p):
        m, rayon = self.MARGE, self.RAYON
        rect = self.contenu()
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(1, m):                                   # ombre douce
            p.setBrush(QColor(0, 0, 0, max(1, int(16 * (1 - i / m) ** 1.8))))
            p.drawRoundedRect(rect.adjusted(-i, -i + 6, i, i + 6), rayon + i, rayon + i)
        forme = QPainterPath()
        forme.addRoundedRect(rect, rayon, rayon)
        if not dessiner_marbre(p, rect, forme, self.devicePixelRatioF(), centre=(0.55, 0.45)):
            p.fillPath(forme, theme.fond(240))
        p.save()
        p.setClipPath(forme)
        reflet = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        reflet.setColorAt(0.0, theme.reflet(34))
        reflet.setColorAt(0.22, theme.reflet(7))
        reflet.setColorAt(0.5, theme.reflet(0))
        p.fillRect(rect, reflet)
        p.restore()
        bord = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bord.setColorAt(0.0, theme.reflet(120))
        bord.setColorAt(0.15, theme.reflet(36))
        bord.setColorAt(1.0, theme.reflet(14))
        p.setPen(QPen(bord, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), rayon, rayon)

    def carte(self, p, r, nom=None, rayon=14):
        """Un petit bloc de verre clair (s'éclaire au survol)."""
        fond = 16
        if nom is not None and self._survol == nom:
            fond = 30 if self._appui != nom else 42
        p.setPen(QPen(theme.encre(22), 1.0))
        p.setBrush(theme.encre(fond))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rayon, rayon)

    def rond(self, p, c, rayon, nom):
        if self._survol == nom or self._appui == nom:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.encre(48 if self._appui == nom else 26))
            p.drawEllipse(c, rayon, rayon)


# ==========================================================================
# Centre de contrôle
# ==========================================================================
class CentreControle(Panneau):
    TUILES = (("wifi", "Wi-Fi"), ("bluetooth", "Bluetooth"),
              ("capture", "Capture"), ("parametres", "Paramètres"))

    def __init__(self, noyau):
        super().__init__(noyau, "Aura — Centre de contrôle")
        self._glisse = False
        self._minuteur = QTimer(self, interval=1000)     # volume changé au clavier : relu 1×/s, panneau ouvert
        self._minuteur.setTimerType(Qt.TimerType.CoarseTimer)
        self._minuteur.timeout.connect(self._relire_son)
        self._son = None
        self._pochette = None
        self._pochette_octets = None
        self._mix = []                 # mixeur : une ligne par appli qui fait du son
        self._glisse_mix = None

    def demarrer(self):
        if self.systeme is not None:
            self.systeme.musique_changee.connect(lambda _m: self.isVisible() and self._redisposer())
            self.systeme.reseau_change.connect(lambda _r: self.update())

    def avant_ouverture(self):
        self._son = self.systeme.son() if self.systeme else None
        self._mix = self._lire_mix()
        self._minuteur.start()

    def apres_fermeture(self):
        self._minuteur.stop()

    def _relire_son(self):
        if self.systeme is not None and not self._glisse and self._glisse_mix is None:
            son = self.systeme.son()
            mix = self._lire_mix()
            if [m["cle"] for m in mix] != [m["cle"] for m in self._mix]:
                self._mix = mix
                self._son = son
                self._redisposer()
                return
            if son != self._son or mix != self._mix:
                self._son, self._mix = son, mix
                self.update()

    # --- mixeur de volume (une ligne par appli)
    IGNORES = {"ledkeeper2", "hxn-srv-audio-engine", "shellexperiencehost", "audiodg", "svchost",
               "systemsettings", "nvcontainer", "rtkaudioservice64", "nahimicsvc64", "searchhost"}
    NOMS = {"msedge": "Edge", "chrome": "Chrome", "firefox": "Firefox", "obs64": "OBS", "spotify": "Spotify",
            "discord": "Discord", "steamwebhelper": "Steam", "steam": "Steam", "vlc": "VLC", "brave": "Brave",
            "opera": "Opera", "medal": "Medal", "teams": "Teams", "ms-teams": "Teams", "whatsapp": "WhatsApp"}
    MAX_MIX = 6

    def _lire_mix(self):
        s = self.systeme
        va = getattr(s, "_son_appli", None) if s is not None else None
        if va is None or not hasattr(va, "lister"):
            return []
        try:
            liste = va.lister()
        except Exception:
            return []
        windir = os.environ.get("WINDIR", r"C:\Windows").lower()
        propre = [m for m in liste if m["cle"] not in self.IGNORES
                  and not (m["chemin"] or "").lower().startswith(windir + "\\system32")]
        return propre[:self.MAX_MIX]

    def _nom_mix(self, m):
        return self.NOMS.get(m["cle"], m["cle"][:1].upper() + m["cle"][1:])

    @property
    def musique(self):
        return self.systeme.musique if self.systeme else None

    # --- disposition
    def disposer(self, x, y, w):
        y0 = y
        if self.musique:
            r = QRectF(x, y, w, 96)
            self.zones["carte_musique"] = QRectF(x, y, w, 96)
            self.zones["pochette"] = QRectF(x + 12, y + 12, 72, 72)
            bx = x + 98
            for i, nom in enumerate(("precedent", "lecture", "suivant")):
                self.zones[nom] = QRectF(bx + i * 40, r.bottom() - 42, 34, 34)
            y += 96 + 14
        # volume
        self.zones["muet"] = QRectF(x, y, 32, 32)
        self.zones["curseur"] = QRectF(x + 40, y + 4, w - 40 - 46, 24)
        y += 32
        self.zones["sortie"] = QRectF(x + 40, y + 2, w - 40, 18)
        y += 20 + 16
        if self._mix:
            self.zones["titre_mix"] = QRectF(x, y, w, 18)
            y += 24
            for m in self._mix:
                cle = m["cle"]
                self.zones["mixmuet:" + cle] = QRectF(x, y, 30, 30)
                self.zones["mix:" + cle] = QRectF(x + 120, y + 3, w - 120 - 46, 24)
                y += 34
            y += 12
        # tuiles 2 × 2
        tw, th = (w - 10) / 2, 62
        for i, (nom, _t) in enumerate(self.TUILES):
            self.zones["tuile_" + nom] = QRectF(x + (i % 2) * (tw + 10), y + (i // 2) * (th + 10), tw, th)
        y += 2 * th + 10
        return y - y0

    # --- dessin
    def dessiner(self, p):
        m = self.musique
        if m:
            self._dessiner_musique(p, m)
        self._dessiner_volume(p)
        if self._mix:
            self._dessiner_mix(p)
        for nom, titre in self.TUILES:
            self._dessiner_tuile(p, nom, titre)

    def _dessiner_musique(self, p, m):
        carte = self.zones["carte_musique"]
        self.carte(p, carte, rayon=16)
        poch = self.zones["pochette"]
        octets = m.get("pochette")
        if octets != self._pochette_octets:
            from PySide6.QtGui import QPixmap
            self._pochette_octets, self._pochette = octets, None
            pm = QPixmap()
            if octets and pm.loadFromData(octets):
                c = min(pm.width(), pm.height())
                self._pochette = pm.copy((pm.width() - c) // 2, (pm.height() - c) // 2, c, c)
        forme = QPainterPath()
        forme.addRoundedRect(poch, 12, 12)
        p.save()
        p.setClipPath(forme)
        if self._pochette is not None:
            p.drawPixmap(poch, self._pochette, QRectF(self._pochette.rect()))
        else:
            fond = QLinearGradient(poch.topLeft(), poch.bottomRight())
            fond.setColorAt(0, QColor(70, 74, 92))
            fond.setColorAt(1, QColor(28, 30, 40))
            p.fillPath(forme, fond)
            FenetreDock._glyphe_note(p, poch.center(), 36)
        p.restore()
        if self._survol == "pochette":
            p.setPen(QPen(theme.encre(120), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(poch, 12, 12)
        tx = poch.right() + 14
        tw = carte.right() - 14 - tx
        texte(p, QRectF(tx, carte.top() + 12, tw, 20), m["titre"], police(14.5, True), BLANC)
        texte(p, QRectF(tx, carte.top() + 32, tw, 18), m.get("artiste") or "", police(12.5), GRIS)
        for nom in ("precedent", "lecture", "suivant"):
            r = self.zones[nom]
            self.rond(p, r.center(), 17, nom)
            FenetreDock._glyphe_lecteur(p, nom, r.center(), 18 if nom == "lecture" else 13,
                                        bool(m["en_lecture"]))

    def _dessiner_volume(self, p):
        son = self._son
        vol, muet, nom, casque = son if son else (0.0, True, "Pas de sortie son", False)
        r = self.zones["muet"]
        self.rond(p, r.center(), 16, "muet")
        p.save()
        p.translate(r.center())
        FenetreDock._glyphe_son(FenetreDock, p, 17, vol, muet, casque)
        p.restore()
        c = self.zones["curseur"]
        cy = c.center().y()
        niveau = 0.0 if muet else vol
        piste = QRectF(c.left(), cy - 3, c.width(), 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.encre(34))
        p.drawRoundedRect(piste, 3, 3)
        plein = QRectF(piste.left(), piste.top(), max(6.0, piste.width() * niveau), 6)
        p.setBrush(theme.encre_douce(225))
        p.drawRoundedRect(plein, 3, 3)
        bouton = QPointF(piste.left() + piste.width() * niveau, cy)
        grand = self._survol == "curseur" or self._glisse
        p.setBrush(QColor(0, 0, 0, 60))
        p.drawEllipse(bouton + QPointF(0, 1), 9 if grand else 8, 9 if grand else 8)
        p.setBrush(theme.encre(255))
        p.drawEllipse(bouton, 8 if grand else 7, 8 if grand else 7)
        texte(p, QRectF(c.right() + 8, c.top(), 40, c.height()),
              "muet" if muet else f"{round(vol * 100)} %", police(12.5, True), BLANC,
              Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        s = self.zones["sortie"]
        couleur = BLANC if self._survol == "sortie" else GRIS
        texte(p, s, f"{nom}  ›", police(11.5), couleur)

    def _dessiner_mix(self, p):
        texte(p, self.zones["titre_mix"], "Mixeur", police(12, True), GRIS)
        from dock import charger_icone
        for m in self._mix:
            cle = m["cle"]
            b = self.zones["mixmuet:" + cle]
            if self._survol == "mixmuet:" + cle:
                fond = QPainterPath()
                fond.addRoundedRect(b, 8, 8)
                p.fillPath(fond, theme.encre(22))
            dpr = self.devicePixelRatioF()
            pm = charger_icone(m["chemin"], cle, int(22 * dpr))
            if pm is not None and not pm.isNull():
                p.save()
                if m["muet"]:
                    p.setOpacity(0.35)
                p.drawPixmap(QRectF(b.center().x() - 11, b.center().y() - 11, 22, 22), pm, QRectF(pm.rect()))
                p.restore()
            texte(p, QRectF(b.right() + 8, b.top(), 76, b.height()), self._nom_mix(m), police(12.5),
                  GRIS if m["muet"] else BLANC)
            c = self.zones["mix:" + cle]
            cy = c.center().y()
            niveau = 0.0 if m["muet"] else m["volume"]
            piste = QRectF(c.left(), cy - 2.5, c.width(), 5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.encre(30))
            p.drawRoundedRect(piste, 2.5, 2.5)
            p.setBrush(theme.encre_douce(200 if m["active"] else 140))
            p.drawRoundedRect(QRectF(piste.left(), piste.top(), max(5.0, piste.width() * niveau), 5), 2.5, 2.5)
            grand = self._survol == "mix:" + cle or self._glisse_mix == cle
            p.setBrush(theme.encre(255))
            p.drawEllipse(QPointF(piste.left() + piste.width() * niveau, cy), 7 if grand else 6, 7 if grand else 6)
            texte(p, QRectF(c.right() + 8, c.top(), 40, c.height()),
                  "muet" if m["muet"] else f"{round(m['volume'] * 100)} %", police(11.5, True), GRIS,
                  Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def _mix_depuis(self, cle, x):
        c = self.zones.get("mix:" + cle)
        va = getattr(self.systeme, "_son_appli", None)
        if c is None or va is None:
            return
        niveau = max(0.0, min(1.0, (x - c.left()) / c.width()))
        va.regler(cle, niveau=niveau)
        for m in self._mix:
            if m["cle"] == cle:
                m["volume"], m["muet"] = niveau, False if niveau > 0 else m["muet"]
        self.update()

    def _dessiner_tuile(self, p, nom, titre):
        r = self.zones["tuile_" + nom]
        self.carte(p, r, "tuile_" + nom)
        sous_titre = ""
        icone = QPointF(r.left() + 26, r.center().y())
        p.save()
        p.translate(icone)
        if nom == "wifi":
            reseau = (self.systeme.reseau if self.systeme else None) or {"type": "aucun", "barres": 0,
                                                                         "nom": "", "internet": False}
            FenetreDock._glyphe_reseau(FenetreDock, p, 20, reseau)
            if reseau["type"] == "wifi":
                sous_titre = reseau["nom"] or "Connecté"
            elif reseau["type"] == "cable":
                titre, sous_titre = "Câble", "Connecté" if reseau["internet"] else "Pas d'Internet"
            else:
                sous_titre = "Déconnecté"
        elif nom == "bluetooth":
            self._glyphe_bluetooth(p, 18)
            sous_titre = "Appareils"
        elif nom == "capture":
            self._glyphe_capture(p, 18)
            sous_titre = "Zone de l'écran"
        else:
            self._glyphe_engrenage(p, 18)
            sous_titre = "Windows"
        p.restore()
        tx = r.left() + 48
        texte(p, QRectF(tx, r.top() + 13, r.right() - tx - 8, 19), titre, police(13, True), BLANC)
        texte(p, QRectF(tx, r.top() + 32, r.right() - tx - 8, 17), sous_titre, police(11.5), GRIS)

    @staticmethod
    def _glyphe_bluetooth(p, s):
        h = s / 2
        chemin = QPainterPath()
        chemin.moveTo(-h * 0.5, -h * 0.45)
        chemin.lineTo(h * 0.5, h * 0.45)
        chemin.lineTo(0, h)
        chemin.lineTo(0, -h)
        chemin.lineTo(h * 0.5, -h * 0.45)
        chemin.lineTo(-h * 0.5, h * 0.45)
        p.setPen(stylo(235, 1.7))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(chemin)

    @staticmethod
    def _glyphe_capture(p, s):
        h = s / 2
        trait = stylo(235, 1.7)
        trait.setDashPattern([2.2, 2.0])
        p.setPen(trait)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(-h, -h * 0.75, 2 * h, 1.5 * h), 2.5, 2.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.encre_douce(235))
        p.drawEllipse(QPointF(h * 0.95, h * 0.7), h * 0.32, h * 0.32)

    @staticmethod
    def _glyphe_engrenage(p, s):
        h = s / 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.encre_douce(235))
        for i in range(8):
            p.save()
            p.rotate(i * 45)
            p.drawRoundedRect(QRectF(-h * 0.17, -h, h * 0.34, h * 0.5), 1, 1)
            p.restore()
        p.setPen(stylo(235, h * 0.32))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(0, 0), h * 0.6, h * 0.6)

    # --- actions
    def _volume_depuis(self, x):
        c = self.zones["curseur"]
        niveau = max(0.0, min(1.0, (x - c.left()) / c.width()))
        if self.systeme is not None and self._son is not None:
            self.systeme.regler_volume(niveau - self._son[0])
            self._son = self.systeme.son()
            self.update()

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if self._appui == "curseur":
            self._glisse = True
            self._volume_depuis(event.position().x())
        elif isinstance(self._appui, str) and self._appui.startswith("mix:"):
            self._glisse_mix = self._appui[4:]
            self._mix_depuis(self._glisse_mix, event.position().x())

    def mouseMoveEvent(self, event):
        if self._glisse:
            self._volume_depuis(event.position().x())
            return
        if self._glisse_mix is not None:
            self._mix_depuis(self._glisse_mix, event.position().x())
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._glisse or self._glisse_mix is not None:
            self._glisse = False
            self._glisse_mix = None
            self._appui = None
            self.update()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        crans = event.angleDelta().y() / 120.0
        if crans and self.systeme is not None:
            self.systeme.regler_volume(0.02 * crans)
            self._son = self.systeme.son()
            self.update()

    def clic(self, zone, pos):
        s = self.systeme
        if zone == "muet" and s:
            s.basculer_muet()
            self._son = s.son()
            self.update()
        elif zone in ("precedent", "lecture", "suivant") and s:
            {"precedent": s.precedent, "lecture": s.lecture_pause, "suivant": s.suivant}[zone]()
            self.update()
        elif zone == "pochette":
            self.fermer()
            dock = self.noyau.services.get("dock")
            if dock is not None:
                dock.ouvrir_source_musique()
        elif zone == "sortie":
            self._ouvrir("ms-settings:sound")
        elif zone.startswith("mixmuet:") and s:
            cle = zone[8:]
            m = next((m for m in self._mix if m["cle"] == cle), None)
            va = getattr(s, "_son_appli", None)
            if m is not None and va is not None:
                va.regler(cle, muet=not m["muet"])
                m["muet"] = not m["muet"]
                self.update()
        elif zone == "tuile_wifi":
            self._ouvrir("ms-settings:network-wifi"
                         if (s and s.reseau and s.reseau["type"] == "wifi") else "ms-settings:network")
        elif zone == "tuile_bluetooth":
            self._ouvrir("ms-settings:bluetooth")
        elif zone == "tuile_capture":
            self.fermer()
            capture = self.noyau.services.get("capture")
            if capture is not None and hasattr(capture, "commencer"):
                QTimer.singleShot(250, capture.commencer)
            else:
                QTimer.singleShot(250, lambda: wa.lancer("ms-screenclip:"))
        elif zone == "tuile_parametres":
            self._ouvrir("ms-settings:")

    def _ouvrir(self, adresse):
        self.fermer()
        wa.lancer(adresse)


# ==========================================================================
# Calendrier + notifications
# ==========================================================================
class Calendrier(Panneau):
    MAX_NOTIFS = 5

    def __init__(self, noyau):
        super().__init__(noyau, "Aura — Calendrier")
        self._mois = None            # (année, mois) affiché
        self._minuteur = QTimer(self, interval=3000)    # nouvelles notifs : relu toutes les 3 s, panneau ouvert
        self._minuteur.setTimerType(Qt.TimerType.CoarseTimer)
        self._minuteur.timeout.connect(self._relire)

    def demarrer(self):
        if self.systeme is not None:
            self.systeme.notifications_changees.connect(lambda _n: self.isVisible() and self._redisposer())

    def avant_ouverture(self):
        t = time.localtime()
        self._mois = (t.tm_year, t.tm_mon)
        self._minuteur.start()
        self._relire()

    def apres_fermeture(self):
        self._minuteur.stop()

    def _relire(self):
        if self.systeme is not None:
            self.systeme.lire_notifications()
        self.update()                          # l'heure aussi

    @property
    def notifs(self):
        if self.systeme is None:
            return {"etat": "absent", "liste": []}
        return self.systeme.notifications

    # --- disposition
    def disposer(self, x, y, w):
        y0 = y
        y += 64 + 12                                         # heure + date
        self.zones["mois_prec"] = QRectF(x + w - 64, y, 28, 28)
        self.zones["mois_suiv"] = QRectF(x + w - 30, y, 28, 28)
        self.zones["titre_mois"] = QRectF(x, y, w - 70, 28)
        y += 28 + 6 + 22                                     # titre du mois + jours de la semaine
        self._grille = QRectF(x, y, w, 6 * 34)
        y += 6 * 34 + 14
        n = self._notifs_dispo = self.notifs
        if n["etat"] == "absent":
            return y - 14 - y0
        self._y_notifs = y
        y += 26
        if n["etat"] == "refus":
            self.zones["autoriser"] = QRectF(x, y, w, 46)
            y += 46
        elif not n["liste"]:
            y += 36
        else:
            self.zones["effacer_tout"] = QRectF(x + w - 92, self._y_notifs, 92, 22)
            for i, notif in enumerate(n["liste"][:self.MAX_NOTIFS]):
                self.zones[f"notif_{i}"] = QRectF(x, y, w, 62)
                self.zones[f"fermer_{i}"] = QRectF(x + w - 30, y + 6, 24, 24)
                y += 62 + 8
            y -= 8
        return y - y0

    # --- dessin
    def dessiner(self, p):
        r = self.contenu().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)
        x, w = r.left(), r.width()
        t = time.localtime()
        texte(p, QRectF(x, r.top() - 4, w, 44), f"{t.tm_hour:02d}:{t.tm_min:02d}", police(38), BLANC)
        texte(p, QRectF(x, r.top() + 40, w, 22),
              f"{JOURS[t.tm_wday].capitalize()} {t.tm_mday} {MOIS[t.tm_mon - 1]} {t.tm_year}", police(14), GRIS)
        self._dessiner_mois(p, x, w, t)
        self._dessiner_notifs(p, x, w)

    def _dessiner_mois(self, p, x, w, t):
        annee, mois = self._mois
        texte(p, self.zones["titre_mois"], f"{MOIS[mois - 1].capitalize()} {annee}", police(14, True), BLANC)
        for nom, sens in (("mois_prec", -1), ("mois_suiv", 1)):
            z = self.zones[nom]
            self.rond(p, z.center(), 14, nom)
            c = z.center()
            p.setPen(stylo(220, 1.7))
            d = 3.5 * sens
            p.drawPolyline([QPointF(c.x() - d, c.y() - 6), QPointF(c.x() + d, c.y()), QPointF(c.x() - d, c.y() + 6)])
        g = self._grille
        cw = w / 7
        for i, lettre in enumerate("LMMJVSD"):
            texte(p, QRectF(x + i * cw, g.top() - 22, cw, 18), lettre, police(11.5, True), GRIS_PALE,
                  Qt.AlignmentFlag.AlignCenter)
        semaines = calendar.Calendar(firstweekday=0).monthdatescalendar(annee, mois)
        while len(semaines) < 6:
            import datetime
            dernier = semaines[-1][-1]
            semaines.append([dernier + datetime.timedelta(days=k + 1) for k in range(7)])
        for ligne, semaine in enumerate(semaines[:6]):
            for col, jour in enumerate(semaine):
                case = QRectF(x + col * cw, g.top() + ligne * 34, cw, 34)
                aujourdhui = (jour.year, jour.month, jour.day) == (t.tm_year, t.tm_mon, t.tm_mday)
                if aujourdhui:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(theme.encre_douce(235))
                    p.drawEllipse(case.center(), 14, 14)
                    couleur = theme.contraire(255)
                elif jour.month != mois:
                    couleur = theme.gris(55)
                elif col >= 5:
                    couleur = GRIS
                else:
                    couleur = BLANC
                texte(p, case, str(jour.day), police(13, aujourdhui), couleur, Qt.AlignmentFlag.AlignCenter)

    def _dessiner_notifs(self, p, x, w):
        n = getattr(self, "_notifs_dispo", None) or {"etat": "absent", "liste": []}
        if n["etat"] == "absent":
            return
        y = self._y_notifs
        ligne = QLinearGradient(x, 0, x + w, 0)
        ligne.setColorAt(0.0, theme.reflet(0))
        ligne.setColorAt(0.5, theme.reflet(34))
        ligne.setColorAt(1.0, theme.reflet(0))
        p.setPen(QPen(ligne, 1.0))
        p.drawLine(QPointF(x, y - 7.5), QPointF(x + w, y - 7.5))
        texte(p, QRectF(x, y, w, 22), "Notifications", police(14, True), BLANC)
        if "effacer_tout" in self.zones:
            z = self.zones["effacer_tout"]
            couleur = BLANC if self._survol == "effacer_tout" else GRIS
            texte(p, z, "Tout effacer", police(12), couleur, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        y += 26
        if n["etat"] == "refus":
            z = self.zones["autoriser"]
            self.carte(p, z, "autoriser", 12)
            texte(p, QRectF(z.left() + 12, z.top() + 6, z.width() - 24, 18),
                  "Autorise Aura à lire tes notifications", police(12.5, True), BLANC)
            texte(p, QRectF(z.left() + 12, z.top() + 24, z.width() - 24, 16),
                  "Clique ici, puis active l'accès aux notifications", police(11.5), GRIS)
            return
        if not n["liste"]:
            texte(p, QRectF(x, y, w, 30), "Rien de nouveau 🌙", police(12.5), GRIS, Qt.AlignmentFlag.AlignCenter)
            return
        for i, notif in enumerate(n["liste"][:self.MAX_NOTIFS]):
            z = self.zones[f"notif_{i}"]
            self.carte(p, z, None, 12)
            texte(p, QRectF(z.left() + 12, z.top() + 7, z.width() - 90, 16), notif["appli"], police(11, True), GRIS)
            texte(p, QRectF(z.right() - 80, z.top() + 7, 44, 16), notif["heure"], police(11), GRIS_PALE,
                  Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            texte(p, QRectF(z.left() + 12, z.top() + 23, z.width() - 24, 18), notif["titre"], police(13, True), BLANC)
            texte(p, QRectF(z.left() + 12, z.top() + 41, z.width() - 24, 16), notif["texte"], police(12), GRIS)
            f = self.zones[f"fermer_{i}"]
            if self._survol in (f"notif_{i}", f"fermer_{i}"):
                self.rond(p, f.center(), 11, f"fermer_{i}")
                c = f.center()
                p.setPen(stylo(200, 1.5))
                p.drawLine(c + QPointF(-4, -4), c + QPointF(4, 4))
                p.drawLine(c + QPointF(-4, 4), c + QPointF(4, -4))

    # --- actions
    def clic(self, zone, pos):
        if zone in ("mois_prec", "mois_suiv"):
            a, m = self._mois
            m += -1 if zone == "mois_prec" else 1
            if m == 0:
                a, m = a - 1, 12
            elif m == 13:
                a, m = a + 1, 1
            self._mois = (a, m)
            self.update()
        elif zone == "titre_mois":
            t = time.localtime()
            self._mois = (t.tm_year, t.tm_mon)
            self.update()
        elif zone == "autoriser":
            self.fermer()
            wa.lancer("ms-settings:privacy-notifications")
        elif zone == "effacer_tout" and self.systeme:
            self.systeme.effacer_notification(None)
        elif zone.startswith("fermer_") and self.systeme:
            i = int(zone.split("_")[1])
            liste = self._notifs_dispo["liste"]
            if i < len(liste):
                self.systeme.effacer_notification(liste[i]["id"])


# ==========================================================================
# Le module, tel que vu par aura.py
# ==========================================================================
class Panneaux:
    def __init__(self, noyau):
        self.noyau = noyau
        self.centre = CentreControle(noyau)
        self.calendrier = Calendrier(noyau)

    def demarrer(self):
        self.noyau.services["centre_controle"] = self.centre
        self.noyau.services["calendrier"] = self.calendrier
        self.centre.demarrer()
        self.calendrier.demarrer()

    def arreter(self):
        for nom in ("centre_controle", "calendrier"):
            self.noyau.services.pop(nom, None)
        self.centre.close()
        self.calendrier.close()
