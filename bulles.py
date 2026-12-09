# -*- coding: utf-8 -*-
"""
bulles.py — Les bulles de notification d'Aura (elles remplacent celles de Windows).

Quand une notif arrive (Discord, mails, captures d'écran...), une petite plaque
de marbre glisse en haut à droite de l'écran principal :
  • clic dessus     → ouvre l'appli et retire la notif ;
  • petite croix    → ferme juste la bulle (la notif reste dans le calendrier) ;
  • souris dessus   → elle attend que tu aies fini de lire ;
  • 3 bulles max empilées ; pendant un jeu en plein écran : aucune bulle.

Pour ne plus voir celles de Windows, il suffit d'activer « Ne pas déranger »
dans Windows (voir LISEZMOI) : les notifs arrivent quand même dans Aura.
"""

import logging
import os
import time

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

import theme
import windows_api as wa

log = logging.getLogger("aura")
from panneaux import BLANC, GRIS, GRIS_PALE, Panneau, police, stylo, texte


class Bulle(Panneau):
    LARGEUR = 372
    PAD = 14
    RAYON = 18.0
    DUREE = 6.5          # secondes à l'écran

    def __init__(self, gestion, notif):
        super().__init__(gestion.noyau, "Aura — Notification")
        self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.gestion = gestion
        self.notif = notif
        self.logo = None
        if notif.get("logo"):
            pm = QPixmap()
            if pm.loadFromData(notif["logo"]):
                self.logo = pm
        self._reste = self.DUREE
        self._depuis = None
        self._minuteur = QTimer(self, singleShot=True)
        self._minuteur.timeout.connect(self._expirer)
        self._redisposer(garder_bas=False)

    # --- disposition / dessin
    def disposer(self, x, y, w):
        self.zones["bulle"] = QRectF(x - self.PAD, y - self.PAD, w + 2 * self.PAD, 0)   # hauteur fixée plus bas
        self.zones["fermer"] = QRectF(x + w - 22, y - 4, 24, 24)
        h = 18 + 20
        if self.notif.get("texte"):
            fm = QFontMetricsF(police(12.5))
            lignes = 1 if fm.horizontalAdvance(self.notif["texte"]) <= w - 50 else 2
            h += 4 + lignes * fm.height()
        h = max(h, 40)
        self.zones["bulle"].setHeight(h + 2 * self.PAD)
        return h

    def dessiner(self, p):
        r = self.contenu().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)
        x, y, w = r.left(), r.top(), r.width()
        n = self.notif
        # logo de l'appli (ou sa première lettre)
        logo = QRectF(x, y + 2, 34, 34)
        forme = QPainterPath()
        forme.addRoundedRect(logo, 9, 9)
        p.save()
        p.setClipPath(forme)
        if self.logo is not None:
            p.fillPath(forme, theme.encre(18))
            p.drawPixmap(logo.adjusted(3, 3, -3, -3), self.logo, QRectF(self.logo.rect()))
        else:
            p.fillPath(forme, theme.encre(30))
            texte(p, logo, (n["appli"][:1] or "•").upper(), police(16, True), BLANC, Qt.AlignmentFlag.AlignCenter)
        p.restore()
        tx = logo.right() + 12
        tw = x + w - tx
        survol = self._survol is not None
        texte(p, QRectF(tx, y, tw - (28 if survol else 70), 16), n["appli"], police(11.5, True), GRIS)
        if not survol:
            texte(p, QRectF(x + w - 70, y, 70, 16), "maintenant", police(11), GRIS_PALE,
                  Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        texte(p, QRectF(tx, y + 17, tw, 20), n["titre"] or n["appli"], police(13.5, True), BLANC)
        if n.get("texte"):
            fnt = police(12.5)
            fm = QFontMetricsF(fnt)
            zone = QRectF(tx, y + 40, tw, 2 * fm.height())
            corps = fm.elidedText(n["texte"], Qt.TextElideMode.ElideRight, tw * 1.85)
            p.setFont(fnt)
            p.setPen(GRIS)
            p.drawText(zone, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, corps)
        if survol:
            f = self.zones["fermer"]
            self.rond(p, f.center(), 11, "fermer")
            c = f.center()
            p.setPen(stylo(210, 1.5))
            p.drawLine(c + QPointF(-4, -4), c + QPointF(4, 4))
            p.drawLine(c + QPointF(-4, 4), c + QPointF(4, -4))

    # --- vie de la bulle
    def apparaitre(self, x, y):
        self.setWindowOpacity(0.0)
        self.move(x + 40, y)
        self.show()
        wa.preparer_fenetre_flottante(int(self.winId()))     # ne vole jamais le focus (jeux, frappe)
        self._animer(QPoint(x, y), 1.0)
        self._lancer_compte()

    def glisser_vers(self, x, y):
        if not self._ferme_en_cours:
            self._animer(QPoint(x, y), 1.0)

    def _lancer_compte(self):
        self._depuis = time.monotonic()
        self._minuteur.start(int(self._reste * 1000))

    def enterEvent(self, _event):
        if self._depuis is not None:                  # on met le compte à rebours en pause
            self._reste = max(1.5, self._reste - (time.monotonic() - self._depuis))
            self._depuis = None
            self._minuteur.stop()
        self._survol = "bulle"
        self.update()

    def leaveEvent(self, _event):
        self._survol = None
        self.update()
        if not self._ferme_en_cours:
            self._reste = max(self._reste, 2.0)
            self._lancer_compte()

    def mouseMoveEvent(self, event):
        z = "fermer" if self.zones["fermer"].contains(event.position()) else "bulle"
        if z != self._survol:
            self._survol = z
            self.update()

    def _expirer(self):
        self.fermer()

    def fermer(self):
        if not self.isVisible() or self._ferme_en_cours:
            return
        self._ferme_en_cours = True
        self._minuteur.stop()
        self._animer(self.pos() + QPoint(40, 0), 0.0, a_la_fin=self._fin_fermeture)

    def apres_fermeture(self):
        self.gestion.retirer(self)
        self.deleteLater()

    def changeEvent(self, event):                     # pas de fermeture « perte de focus » ici
        QWidget.changeEvent(self, event)

    def clic(self, zone, pos):
        if zone == "fermer":
            self.fermer()
            return
        self.gestion.ouvrir_appli(self.notif)
        self.fermer()


class Bulles:
    """Module « bulles » : écoute systeme.nouvelle_notification et affiche les bulles."""
    MAX = 3

    def __init__(self, noyau):
        self.noyau = noyau
        self.bulles = []
        noyau.services["bulles"] = self

    def demarrer(self):
        systeme = self.noyau.services.get("systeme")
        if systeme is None or not self.noyau.reglage("bulles_notifications"):
            return
        systeme.nouvelle_notification.connect(self.afficher)
        systeme.surveiller_notifications()

    def arreter(self):
        for b in list(self.bulles):
            b.close()
        self.bulles = []

    def _ecran(self):
        return QGuiApplication.primaryScreen().availableGeometry()

    def afficher(self, notif):
        if self.noyau.plein_ecran or getattr(self.noyau, "mode_jeu", False):    # en jeu : ni bulle ni son
            return
        if getattr(self.noyau, "mode_stream", False) and self.noyau.reglage("stream_couper_notifs"):
            return                                    # en live : rien à l'écran ni dans le micro
        if self.noyau.services.get("ile") is not None and self.noyau.reglage("ile_notifications"):
            self._ting()                              # c'est l'île qui montre la notif
            return
        if len(self.bulles) >= self.MAX:
            self.bulles[0].fermer()
        self._ting()
        b = Bulle(self, notif)
        self.bulles.append(b)
        geo = self._ecran()
        x = geo.x() + geo.width() - b.width() + Bulle.MARGE - 14
        y = self._y_de(len(self.bulles) - 1)
        b.apparaitre(x, y)

    def _ting(self):
        """Le petit « ti-ting » (ting.wav), joué en arrière-plan : ne bloque rien.
        Volume réglable (réglage volume_notifications, 0-100) : on prépare une copie adoucie du son."""
        if not self.noyau.reglage("son_notifications"):
            return
        chemin = self._ting_au_volume()
        if not chemin:
            return
        try:
            import winsound
            winsound.PlaySound(chemin, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except Exception:
            pass

    def _ting_au_volume(self):
        source = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ting.wav")
        if not os.path.isfile(source):
            return None
        try:
            vol = max(0, min(100, int(self.noyau.reglage("volume_notifications"))))
        except (TypeError, ValueError):
            vol = 30
        if vol == 0:
            return None
        if vol >= 100:
            return source
        if getattr(self, "_ting_vol", None) == vol and os.path.isfile(self._ting_chemin):
            return self._ting_chemin
        try:
            import array
            import tempfile
            import wave
            with wave.open(source, "rb") as f:
                params = f.getparams()
                donnees = array.array("h", f.readframes(f.getnframes()))
            gain = (vol / 100) ** 2                       # l'oreille entend en « log » : 50 % sonne vraiment à moitié
            donnees = array.array("h", (int(x * gain) for x in donnees))
            sortie = os.path.join(tempfile.gettempdir(), f"aura_ting_{vol}.wav")
            with wave.open(sortie, "wb") as f:
                f.setparams(params)
                f.writeframes(donnees.tobytes())
            self._ting_vol, self._ting_chemin = vol, sortie
            return sortie
        except Exception as e:
            log.info("Son des notifs : volume impossible à appliquer (%s)", e)
            return source

    def _y_de(self, index):
        geo = self._ecran()
        y = geo.y() + 14 - Bulle.MARGE
        for b in self.bulles[:index]:
            y += b.height() - 2 * Bulle.MARGE + 10
        return y

    def retirer(self, bulle):
        if bulle in self.bulles:
            self.bulles.remove(bulle)
        geo = self._ecran()
        for i, b in enumerate(self.bulles):          # les autres remontent en douceur
            b.glisser_vers(geo.x() + geo.width() - b.width() + Bulle.MARGE - 14, self._y_de(i))

    def ouvrir_appli(self, notif):
        """Clic sur la bulle : on ramène l'appli devant (ou on la lance) et on retire la notif."""
        nom = notif["appli"].lower()
        for a in self.noyau.applis:
            base = a.processus.rsplit(".", 1)[0]
            if a.nom.lower() in nom or nom in a.nom.lower() or (base and base in nom):
                if a.fenetres:
                    wa.activer(a.fenetres[0])
                else:
                    self.noyau.lancer(a)
                break
        systeme = self.noyau.services.get("systeme")
        if systeme is not None:
            systeme.effacer_notification(notif["id"])
