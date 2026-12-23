# -*- coding: utf-8 -*-
"""
quoi_de_neuf.py — La fenêtre « Quoi de neuf » après une mise à jour d'Aura.

Au démarrage, si la version d'Aura (version.txt) est plus récente que la dernière
version vue (fichier version_vue.txt, propre à chaque PC), Aura montre une fenêtre
marbre avec les nouveautés. Une seule fois par version. Jamais pendant un jeu.
Réglage : quoi_de_neuf (True).
"""

import logging
import os
import subprocess

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

import theme

log = logging.getLogger("aura")

DOSSIER = os.path.dirname(os.path.abspath(__file__))
FICHIER_VU = os.path.join(DOSSIER, "version_vue.txt")

# (icône Segoe Fluent, lettre de secours, titre, texte)
NOUVEAUTES = {
    "3.0.4": [
        (chr(0xE7F4), "A", "Accueil toujours à la bonne taille",
         "Si un jeu change la résolution de l'écran, l'accueil ne déborde plus : il se recale tout seul en 2 secondes."),
    ],
    "3.0.3": [
        (chr(0xE945), "L", "Encore plus léger sur les petits PC",
         "Sur les PC à 8 Go, Aura se réveille moins souvent, rend sa mémoire toutes les 5 min quand tu ne touches à rien, "
         "et démarre plus vite (sans écran de démarrage ni bureau 3D)."),
    ],
    "3.0.2": [
        (chr(0xE8EA), "L", "Télécommande iPhone réparée",
         "La page téléphone ne se fige plus : la barre du bas répond toujours, double appui pour lancer un jeu, "
         "et ton téléphone reste relié (plus de code à retaper)."),
        (chr(0xE895), "M", "Mises à jour plus rapides",
         "Le bouton « Mettre à jour » voit une nouvelle version dès sa sortie."),
    ],
    "3.0.1": [
        (chr(0xE895), "M", "Bouton « Mettre à jour »",
         "Clic droit sur le dock (ou Réglages → Système) → « Mettre à jour Aura » : "
         "télécharge, installe et redémarre tout de suite, sans attendre."),
    ],
    "3.0.0": [
        (chr(0xE7F4), "3", "Bureau 3D",
         "Bouge la souris sur l'accueil : le marbre glisse doucement sous les tuiles, comme un fond en profondeur. "
         "Au repos tout reste fixe (zéro CPU). Se coupe dans Réglages → Accueil."),
        (chr(0xE8EA), "L", "Aura Link",
         "Ton iPhone et ton PC se parlent : envoie photos et fichiers vers l'île, récupère ceux du PC, "
         "partage le presse-papiers. Active Aura Remote dans Réglages → Téléphone, puis ouvre l'onglet Link."),
    ],
    "2.1.0": [
        (chr(0xEC4A), "F", "Les FPS dans l'île",
         "En mode jeu, l'île affiche tes FPS à côté du CPU et du GPU. Lus par PresentMon d'Intel, "
         "sans toucher au jeu : aucun souci avec l'anti-triche."),
        (chr(0xE7FC), "J", "Mode jeu automatique",
         "Lance un jeu en plein écran : le mode jeu s'active tout seul, et se coupe quand tu fermes le jeu."),
        (chr(0xE9D2), "B", "Bilan de fin de partie",
         "Quand tu quittes un jeu, l'île te montre le temps joué, tes FPS moyens et la température max du GPU."),
        (chr(0xE716), "D", "Discord plus discret",
         "La pastille de l'île affiche juste « 4 en vocal », sans les noms qui défilent."),
    ],
}


def _cle(v):
    try:
        return tuple(int(x) for x in v.strip().split("."))
    except Exception:
        return (0,)


def version_actuelle():
    try:
        with open(os.path.join(DOSSIER, "version.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def version_vue():
    try:
        with open(FICHIER_VU, encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def marquer_vue(v):
    try:
        with open(FICHIER_VU, "w", encoding="utf-8") as f:
            f.write(v)
    except Exception as e:
        log.warning("Quoi de neuf : impossible d'écrire version_vue.txt (%s).", e)


def fps_prets():
    """(PresentMon trouvé, compte dans le groupe « journal de performances »)."""
    try:
        import fps
        exe = fps.trouver_presentmon() is not None
    except Exception:
        exe = False
    try:
        sortie = subprocess.run(["whoami", "/groups"], capture_output=True, text=True, timeout=5,
                                creationflags=0x08000000).stdout
        groupe = "S-1-5-32-559" in sortie
    except Exception:
        groupe = False
    return exe, groupe


class QuoiDeNeuf:
    """Module « quoi_de_neuf »."""

    def __init__(self, noyau):
        self.noyau = noyau
        self.fenetre = None
        self._essais = 0

    def demarrer(self):
        self.noyau.services["quoi_de_neuf"] = self
        if not self.noyau.reglage("quoi_de_neuf"):
            return
        v = version_actuelle()
        if v and v in NOUVEAUTES and _cle(v) > _cle(version_vue() or "0"):
            QTimer.singleShot(6000, lambda: self._montrer(v))

    def arreter(self):
        if self.fenetre is not None:
            self.fenetre.close()

    def _montrer(self, v):
        if self.noyau.plein_ecran or getattr(self.noyau, "mode_jeu", False):
            self._essais += 1
            if self._essais < 60:                       # on réessaie toutes les minutes pendant 1 h
                QTimer.singleShot(60_000, lambda: self._montrer(v))
            return
        self.ouvrir(v)

    def ouvrir(self, v=None):
        v = v or version_actuelle()
        if v not in NOUVEAUTES:
            return
        if self.fenetre is None:
            self.fenetre = FenetreNouveautes(self, v)
        self.fenetre.ouvrir()
        marquer_vue(v)


LARGEUR = 600


class FenetreNouveautes(QWidget):
    def __init__(self, module, version):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
                         | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Quoi de neuf — Aura")
        self.module = module
        self.version = version
        self.points = NOUVEAUTES[version]
        self.exe_ok, self.groupe_ok = fps_prets()
        self.besoin_fps = not (self.exe_ok and self.groupe_ok)
        self.fps_lance = False
        self.zones = {}
        self._survol = None
        self._deplace = None
        self.setMouseTracking(True)
        self.resize(LARGEUR, self._hauteur())

    def _hauteur(self):
        return 150 + len(self.points) * 86 + (64 if self.besoin_fps else 0) + 86

    def ouvrir(self):
        ecran = QGuiApplication.primaryScreen()
        g = ecran.availableGeometry()
        self.move(g.x() + (g.width() - self.width()) // 2, g.y() + (g.height() - self.height()) // 2)
        self.show()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------------ souris
    def _zone(self, pos):
        for nom, r in self.zones.items():
            if r.contains(pos):
                return nom
        return None

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.close()

    def mousePressEvent(self, e):
        z = self._zone(e.position())
        if z in ("fermer", "ok"):
            self.close()
            return
        if z == "fps":
            self._activer_fps()
            return
        self._deplace = e.globalPosition() - QPointF(self.pos())

    def mouseMoveEvent(self, e):
        if self._deplace is not None:
            self.move((e.globalPosition() - self._deplace).toPoint())
            return
        z = self._zone(e.position())
        if z != self._survol:
            self._survol = z
            self.setCursor(Qt.CursorShape.PointingHandCursor if z else Qt.CursorShape.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, _e):
        self._deplace = None

    def _activer_fps(self):
        """Installe PresentMon + ajoute le compte au groupe (une fenêtre admin, Windows demande « Oui »)."""
        if self.fps_lance:
            return
        compte = os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")
        cmds = []
        if not self.exe_ok:
            cmds.append("winget install -e --id Intel.PresentMon.Console "
                        "--accept-source-agreements --accept-package-agreements")
        if not self.groupe_ok:
            cmds.append(f"Add-LocalGroupMember -SID S-1-5-32-559 -Member '{compte}' -ErrorAction SilentlyContinue")
        cmds.append("Write-Host ''; Write-Host 'C est fait ! Redemarre le PC pour activer les FPS.' "
                    "-ForegroundColor Green; Start-Sleep 6")
        script = "; ".join(cmds).replace('"', '\\"')
        try:
            subprocess.Popen(["powershell", "-NoProfile", "-Command",
                              f'Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -Command {script}"'],
                             creationflags=0x08000000)
            self.fps_lance = True
            log.info("Quoi de neuf : installation des FPS lancée.")
        except Exception as e:
            log.warning("Quoi de neuf : impossible de lancer l'installation des FPS (%s).", e)
        self.update()

    # ------------------------------------------------------------------ dessin
    def paintEvent(self, _e):
        from dock import dessiner_marbre, logo_aura
        from dynamic_island import glyphe
        from panneaux import police, texte
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        forme = QPainterPath()
        forme.addRoundedRect(r, 28, 28)
        p.fillPath(forme, theme.fond())
        dessiner_marbre(p, r, forme, self.devicePixelRatioF(), centre=(0.5, 0.3), opacite=0.95)
        reflet = QLinearGradient(r.topLeft(), r.bottomLeft())
        reflet.setColorAt(0.0, theme.reflet(28))
        reflet.setColorAt(0.3, theme.reflet(0))
        p.fillPath(forme, reflet)
        p.setPen(QPen(theme.encre(34), 1))
        p.drawPath(forme)
        self.zones = {}
        G, D = 40, self.width() - 40

        # en-tête : la perle + titre
        try:
            logo = logo_aura(44)
            p.drawPixmap(QRectF(G, 36, 44, 44), logo, QRectF(logo.rect()))
        except Exception:
            pass
        texte(p, QRectF(G + 60, 34, 400, 30), "Quoi de neuf", police(26, True), theme.encre(242))
        texte(p, QRectF(G + 60, 66, 400, 18), f"Aura {self.version}", police(13), theme.encre(140))
        self.zones["fermer"] = QRectF(D - 24, 40, 26, 26)
        stylo = QPen(theme.encre(170), 1.6)
        stylo.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(stylo)
        c = self.zones["fermer"].center()
        p.drawLine(QPointF(c.x() - 6, c.y() - 6), QPointF(c.x() + 6, c.y() + 6))
        p.drawLine(QPointF(c.x() + 6, c.y() - 6), QPointF(c.x() - 6, c.y() + 6))

        # les nouveautés
        y = 118
        for code, secours, titre, desc in self.points:
            tuile = QRectF(G, y + 4, 46, 46)
            f = QPainterPath()
            f.addRoundedRect(tuile, 14, 14)
            fond = QLinearGradient(tuile.topLeft(), tuile.bottomLeft())
            fond.setColorAt(0, theme.encre(34))
            fond.setColorAt(1, theme.encre(14))
            p.fillPath(f, fond)
            p.setPen(QPen(theme.encre(30), 1))
            p.drawPath(f)
            glyphe(p, tuile, code, secours, theme.encre(235), 20)
            tx = tuile.right() + 18
            texte(p, QRectF(tx, y, D - tx, 22), titre, police(15, True), theme.encre(240))
            p.setFont(police(12.5))
            p.setPen(theme.encre(150))
            p.drawText(QRectF(tx, y + 24, D - tx, 44), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
                       | Qt.TextFlag.TextWordWrap, desc)
            y += 86

        # activer les FPS (seulement s'il manque quelque chose)
        if self.besoin_fps:
            carte = QRectF(G, y + 2, D - G, 50)
            f = QPainterPath()
            f.addRoundedRect(carte, 16, 16)
            p.fillPath(f, theme.encre(12))
            p.setPen(QPen(theme.encre(26), 1))
            p.drawPath(f)
            txt = ("Fenêtre admin lancée : clique « Oui », puis redémarre le PC" if self.fps_lance else
                   "Pour voir tes FPS, il faut PresentMon (1 clic)")
            texte(p, QRectF(carte.left() + 18, carte.top(), carte.width() - 190, carte.height()), txt,
                  police(12.5), theme.encre(185))
            if not self.fps_lance:
                b = QRectF(carte.right() - 160, carte.top() + 9, 148, 32)
                self.zones["fps"] = b
                fb = QPainterPath()
                fb.addRoundedRect(b, 16, 16)
                p.fillPath(fb, theme.encre(60 if self._survol == "fps" else 38))
                texte(p, b, "Activer les FPS", police(12.5, True), theme.encre(240), Qt.AlignmentFlag.AlignCenter)
            y += 64

        # bouton final
        b = QRectF((self.width() - 200) / 2, self.height() - 74, 200, 44)
        self.zones["ok"] = b
        fb = QPainterPath()
        fb.addRoundedRect(b, 22, 22)
        p.fillPath(fb, theme.encre(235 if self._survol == "ok" else 215))
        texte(p, b, "C'est parti", police(14, True), theme.fond(), Qt.AlignmentFlag.AlignCenter)
        p.end()
