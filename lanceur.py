# -*- coding: utf-8 -*-
"""
lanceur.py — Le lanceur d'applis d'Aura (il remplace le menu Démarrer de Windows).

On l'ouvre en cliquant sur le logo Aura, tout à gauche du dock.
  - Une barre de recherche : tu tapes, la liste se filtre, Entrée lance la 1re appli.
  - Toutes tes applis en grille (raccourcis du menu Démarrer + applis du Microsoft Store).
  - Clic droit sur une appli → « Épingler au dock ».
  - En bas : Verrouiller, Redémarrer, Éteindre.
  - Échap ou clic ailleurs → il se ferme en fondu.

La liste des applis est lue en arrière-plan (via PowerShell, sans rien modifier),
donc l'ouverture reste instantanée.
"""

import base64
import math
import random
import json
import os
import subprocess
import threading
import time

from PySide6.QtCore import (QEasingCurve, QObject, QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation,
                            QRectF, QSize, Qt, QTimer, Signal)
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QIcon, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QPushButton, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

import theme
from menus import MenuMarbre
import windows_api as wa
from dock import charger_icone, dessiner_marbre

# --------------------------------------------------------------------------
# Lecture de la liste des applis (PowerShell, lecture seule)
# --------------------------------------------------------------------------
SCRIPT_APPLIS = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$sh = New-Object -ComObject WScript.Shell
$dossiers = @("$env:ProgramData\Microsoft\Windows\Start Menu\Programs",
              "$env:APPDATA\Microsoft\Windows\Start Menu\Programs")
$liste = foreach ($d in $dossiers) {
  Get-ChildItem -Path $d -Recurse -Include *.lnk,*.url -ErrorAction SilentlyContinue | ForEach-Object {
    $cible = ''; $args2 = ''
    if ($_.Extension -eq '.lnk') { try { $l = $sh.CreateShortcut($_.FullName); $cible = $l.TargetPath; $args2 = $l.Arguments } catch {} }
    [pscustomobject]@{ n = $_.BaseName; p = $_.FullName; t = $cible; a = $args2; id = '' }
  }
}
$store = Get-StartApps | Where-Object { $_.AppID -like '*!*' } | ForEach-Object {
  [pscustomobject]@{ n = $_.Name; p = ''; t = ''; a = ''; id = $_.AppID }
}
@(@($liste) + @($store)) | ConvertTo-Json -Compress
"""

MOTS_EXCLUS = ("uninstall", "désinstall", "desinstall", "readme", "lisez-moi", "help", "aide ",
               "documentation", "website", "site web", "release notes", "license", "licence")


def lire_applis():
    """Renvoie la liste triée des applis installées : [{nom, chemin, cible, args, id}]."""
    code = base64.b64encode(SCRIPT_APPLIS.encode("utf-16-le")).decode("ascii")
    try:
        sortie = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", code],
            capture_output=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        brut = json.loads(sortie.stdout.decode("utf-8", errors="ignore") or "[]")
    except Exception:
        return []
    if isinstance(brut, dict):
        brut = [brut]
    applis, vus = [], set()
    for e in brut:
        nom = (e.get("n") or "").strip()
        if not nom or any(m in nom.lower() for m in MOTS_EXCLUS):
            continue
        cible = e.get("t") or ""
        chemin = e.get("p") or ""
        if chemin.lower().endswith(".lnk") and cible and not cible.lower().endswith(".exe"):
            continue  # raccourci vers un document ou un dossier : pas une appli
        cle = nom.lower()
        if cle in vus:
            continue
        vus.add(cle)
        applis.append({"nom": nom, "chemin": chemin, "cible": cible, "args": e.get("a") or "", "id": e.get("id") or ""})
    applis.sort(key=lambda a: a["nom"].lower())
    return applis


class _Lecteur(QObject):
    fini = Signal(list)

    def lancer(self):
        threading.Thread(target=lambda: self.fini.emit(lire_applis()), daemon=True).start()


# --------------------------------------------------------------------------
# La fenêtre du lanceur
# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
# Marbre noir : texture générée par le code (pas d'image à télécharger)
# --------------------------------------------------------------------------
def texture_marbre(largeur, hauteur, dpr=1.0, graine=7):
    """Fabrique une plaque de marbre noir veinée de blanc, toujours identique (graine fixe)."""
    w, h = max(1, int(largeur * dpr)), max(1, int(hauteur * dpr))
    pm = QPixmap(w, h)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    fond = QLinearGradient(0, 0, w, h)
    fond.setColorAt(0.0, QColor(22, 22, 25))
    fond.setColorAt(0.5, QColor(11, 11, 13))
    fond.setColorAt(1.0, QColor(5, 5, 6))
    p.fillRect(0, 0, w, h, fond)
    # nuages plus clairs dans la pierre
    alea = random.Random(graine)
    for _ in range(5):
        c = QRadialGradient(alea.uniform(0, w), alea.uniform(0, h), alea.uniform(w * 0.2, w * 0.5))
        c.setColorAt(0.0, QColor(60, 60, 68, 26))
        c.setColorAt(1.0, QColor(60, 60, 68, 0))
        p.fillRect(0, 0, w, h, c)

    def tracer(chemin, epaisseur, opacite):
        # halo diffus + trait fin = veine réaliste
        for largeur_trait, alpha in ((epaisseur * 6, opacite * 0.08), (epaisseur * 2.5, opacite * 0.22),
                                     (epaisseur, opacite)):
            p.setPen(QPen(QColor(228, 228, 235, int(alpha)), largeur_trait * dpr,
                          Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPath(chemin)

    def veine(x, y, direction, longueur, epaisseur, opacite, branches):
        """Une veine longue, presque droite, qui ondule doucement et se ramifie."""
        chemin = QPainterPath()
        chemin.moveTo(x, y)
        points = []
        pas = longueur / 10
        for _ in range(10):
            direction += alea.uniform(-0.18, 0.18)
            nx, ny = x + pas * math.cos(direction), y + pas * math.sin(direction)
            cx = (x + nx) / 2 + alea.uniform(-0.25, 0.25) * pas
            cy = (y + ny) / 2 + alea.uniform(-0.25, 0.25) * pas
            chemin.quadTo(cx, cy, nx, ny)
            points.append((nx, ny, direction))
            x, y = nx, ny
        tracer(chemin, epaisseur, opacite)
        for _ in range(branches):
            bx, by, bd = alea.choice(points[1:-1])
            veine(bx, by, bd + alea.choice((-1, 1)) * alea.uniform(0.35, 0.8),
                  longueur * alea.uniform(0.15, 0.35), epaisseur * 0.55, opacite * 0.7, 0)

    diagonale = math.atan2(h, w) * 0.55
    for i in range(2):                                     # deux grandes veines en diagonale
        veine(-0.1 * w, alea.uniform(0.05, 0.6) * h + i * 0.3 * h, diagonale + alea.uniform(-0.15, 0.15),
              1.35 * math.hypot(w, h), 1.0, 75, 4)
    for _ in range(5):                                     # quelques fils très fins
        veine(alea.uniform(-0.1, 0.8) * w, alea.uniform(0, 1) * h, diagonale + alea.uniform(-0.4, 0.4),
              alea.uniform(0.2, 0.5) * w, 0.35, 34, 1)
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


# Style « marbre noir + liquid glass » : épuré, juste la pierre, le verre et la lumière
STYLE = theme.qss("""
QLineEdit { background: transparent; border: none; color: #F5F5F7; font-size: 15pt; font-weight: 300; padding: 2px 4px;
            selection-background-color: rgba(255,255,255,60); }
QListWidget { background: transparent; border: none; outline: 0; }
QScrollBar:vertical { background: transparent; width: 4px; margin: 2px 0; }
QScrollBar::handle:vertical { background: rgba(255,255,255,45); border-radius: 2px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: none; height: 0; }
QPushButton { background: transparent; border: none; color: rgba(255,255,255,110); padding: 4px 9px;
              border-radius: 8px; font-size: 9pt; }
QPushButton:hover { background: rgba(255,255,255,14); color: white; }
QPushButton#eteindre:hover { color: #FF6B6B; }
QLabel { color: rgba(255,255,255,90); font-size: 9pt; }
""")

STYLE_MENU = theme.qss("""
QMenu { background: rgba(14,14,16,248); border: 1px solid rgba(255,255,255,30); border-radius: 12px;
        padding: 5px; color: #EDEDED; }
QMenu::item { padding: 6px 16px; border-radius: 6px; }
QMenu::item:selected { background: rgba(255,255,255,22); }
""")


class DessinLigne(QStyledItemDelegate):
    """Une ligne par appli : petite icône + nom. On dessine nous-mêmes pour un rendu net."""
    HAUTEUR = 38
    ICONE = 22

    def __init__(self, parent=None):
        super().__init__(parent)
        self.police = QFont()
        self.police.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
        self.police.setPixelSize(13)
        self.petite = QFont(self.police)
        self.petite.setPixelSize(11)

    def sizeHint(self, option, _index):
        return QSize(max(10, option.rect.width()), self.HAUTEUR)

    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(option.rect).adjusted(2, 1, -2, -1)
        choisi = bool(option.state & QStyle.StateFlag.State_Selected)
        if choisi:
            verre = QLinearGradient(r.topLeft(), r.bottomLeft())
            verre.setColorAt(0.0, theme.reflet(30))
            verre.setColorAt(1.0, theme.reflet(12))
            p.setBrush(verre)
            p.setPen(QPen(theme.encre(38), 1.0))
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        elif option.state & QStyle.StateFlag.State_MouseOver:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.encre(10))
            p.drawRoundedRect(r, 10, 10)
        icone = index.data(Qt.ItemDataRole.DecorationRole)
        zone = QRectF(r.left() + 10, r.center().y() - self.ICONE / 2, self.ICONE, self.ICONE)
        if isinstance(icone, QIcon) and not icone.isNull():
            dpr = p.device().devicePixelRatioF() if p.device() else 1.0
            pm = icone.pixmap(QSize(int(self.ICONE * dpr), int(self.ICONE * dpr)))
            p.drawPixmap(zone, pm, QRectF(pm.rect()))
        droite = r.right() - 12
        if choisi:
            p.setFont(self.petite)
            p.setPen(theme.encre(90))
            indice = "Entrée ↵"
            lg = QFontMetricsF(self.petite).horizontalAdvance(indice)
            p.drawText(QRectF(droite - lg, r.top(), lg, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, indice)
            droite -= lg + 12
        p.setFont(self.police)
        p.setPen(theme.encre_douce(255))
        x = zone.right() + 12
        texte = QFontMetricsF(self.police).elidedText(index.data(Qt.ItemDataRole.DisplayRole) or "",
                                                      Qt.TextElideMode.ElideRight, droite - x)
        p.drawText(QRectF(x, r.top(), droite - x, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, texte)
        p.restore()


class Lanceur(QWidget):
    """Module « lanceur » : le dock l'appelle via noyau.services['lanceur'].basculer(...)."""

    MARGE = 16          # place pour l'ombre autour du panneau
    LARGEUR = 560
    HAUTEUR = 470

    def __init__(self, noyau):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Aura — Lanceur")
        self.noyau = noyau
        self.applis = []
        self._derniere_lecture = 0.0
        self._icones_a_charger = []
        self._ferme_en_cours = False
        self.resize(self.LARGEUR + 2 * self.MARGE, self.HAUTEUR + 2 * self.MARGE)
        self.setStyleSheet(STYLE)

        racine = QVBoxLayout(self)
        racine.setContentsMargins(self.MARGE + 14, self.MARGE + 14, self.MARGE + 14, self.MARGE + 10)
        racine.setSpacing(14)

        self.recherche = QLineEdit()
        self.recherche.setPlaceholderText("Rechercher…")
        self.recherche.textChanged.connect(self._filtrer)
        self.recherche.returnPressed.connect(self._lancer_selection)
        self.recherche.installEventFilter(self)
        racine.addWidget(self.recherche)

        self.liste = QListWidget()
        self.liste.setViewMode(QListWidget.ViewMode.ListMode)
        self.liste.setIconSize(QSize(DessinLigne.ICONE, DessinLigne.ICONE))
        self.liste.setItemDelegate(DessinLigne(self.liste))
        self.liste.setUniformItemSizes(True)
        self.liste.setMouseTracking(True)
        self.liste.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.liste.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.liste.itemClicked.connect(lambda it: self._lancer(it))
        self.liste.installEventFilter(self)
        self.liste.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.liste.customContextMenuRequested.connect(self._menu_appli)
        racine.addWidget(self.liste, 1)

        self.info = QLabel("Chargement de tes applis…")
        self.info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        racine.addWidget(self.info)

        bas = QHBoxLayout()
        bas.setSpacing(2)
        self.compteur = QLabel("")
        bas.addWidget(self.compteur)
        bas.addStretch(1)
        for texte, action, ident in (("Réglages", lambda: self.noyau.ouvrir_reglages(), "reglages"),
                                     ("Verrouiller", wa.verrouiller, "verrouiller"),
                                     ("Redémarrer", wa.redemarrer, "redemarrer"),
                                     ("Éteindre", wa.eteindre, "eteindre")):
            b = QPushButton(texte)
            b.setObjectName(ident)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, a=action: (self.fermer(), a()))
            bas.addWidget(b)
        racine.addLayout(bas)

        self._lecteur = _Lecteur()
        self._lecteur.fini.connect(self._applis_lues)
        self._minuteur_icones = QTimer(self, interval=15)
        self._minuteur_icones.timeout.connect(self._charger_quelques_icones)
        self._anim = None
        self._marbre = None

    # ------------------------------------------------------------------ module
    def demarrer(self):
        self.noyau.services["lanceur"] = self
        self._derniere_lecture = time.monotonic()
        # Si l'accueil est là, c'est lui qui lit la liste des applis et nous la passe (un seul PowerShell)
        if self.noyau.services.get("tableau_de_bord") is None:
            self._lecteur.lancer()

    def recevoir_applis(self, applis):
        """Appelé par l'accueil : même liste, sans les applis cachées (désinstalleurs, outils…)."""
        self._derniere_lecture = time.monotonic()
        self._applis_lues([a for a in applis if not a.get("cachee")])

    def arreter(self):
        self.noyau.services.pop("lanceur", None)
        self.close()

    # ------------------------------------------------------------------ liste des applis
    def _applis_lues(self, applis):
        if not applis and self.applis:
            return
        if [a["nom"] for a in applis] == [a["nom"] for a in self.applis]:
            return
        self.applis = applis
        self.liste.clear()
        self._icones_a_charger = []
        for a in applis:
            it = QListWidgetItem(a["nom"])
            it.setData(Qt.ItemDataRole.UserRole, a)
            it.setToolTip(a["nom"])
            self.liste.addItem(it)
            self._icones_a_charger.append(it)
        self.compteur.setText(f"{len(applis)} applis")
        self.info.setVisible(not applis)
        self.info.setText("Aucune appli trouvée." if not applis else "")
        self._filtrer(self.recherche.text())
        if self.isVisible():
            self._minuteur_icones.start()

    def _charger_quelques_icones(self):
        """Les icônes arrivent par petits paquets : l'ouverture reste instantanée."""
        dpr = self.devicePixelRatioF()
        for _ in range(8):
            if not self._icones_a_charger:
                self._minuteur_icones.stop()
                return
            it = self._icones_a_charger.pop(0)
            a = it.data(Qt.ItemDataRole.UserRole)
            source = a["cible"] if a["cible"] and os.path.isfile(a["cible"]) else a["chemin"]
            it.setIcon(QIcon(charger_icone(source, a["nom"], int(DessinLigne.ICONE * dpr))))

    def _filtrer(self, texte):
        t = texte.strip().lower()
        premier = None
        for i in range(self.liste.count()):
            it = self.liste.item(i)
            cache = bool(t) and t not in it.text().lower()
            it.setHidden(cache)
            if not cache and premier is None:
                premier = it
        if premier is not None:
            self.liste.setCurrentItem(premier)
            self.liste.scrollToItem(premier)

    # ------------------------------------------------------------------ actions
    def _lancer_selection(self):
        it = self.liste.currentItem()
        if it is not None and not it.isHidden():
            self._lancer(it)

    def _lancer(self, it):
        a = it.data(Qt.ItemDataRole.UserRole)
        self.fermer()
        if a["id"]:
            wa.lancer("explorer.exe", ["shell:AppsFolder\\" + a["id"]])
        else:
            wa.lancer(a["chemin"])

    def _menu_appli(self, pos):
        it = self.liste.itemAt(pos)
        if it is None:
            return
        a = it.data(Qt.ItemDataRole.UserRole)
        menu = MenuMarbre(self)
        menu.setStyleSheet(STYLE_MENU)
        ouvrir = menu.addAction("Ouvrir")
        epingler = None
        if a["cible"].lower().endswith(".exe"):
            epingler = menu.addAction("Épingler au dock")
        choix = menu.exec(self.liste.viewport().mapToGlobal(pos))
        if choix is ouvrir:
            self._lancer(it)
        elif epingler is not None and choix is epingler:
            arguments = a["args"].split() if a["args"] else []
            self.noyau.epingler(a["nom"], a["cible"], arguments)

    # ------------------------------------------------------------------ ouverture / fermeture
    def basculer(self, ecran, haut_dock):
        """Ouvre le lanceur sur 'ecran', juste au-dessus du dock (ou le ferme s'il est ouvert)."""
        if self.isVisible() and not self._ferme_en_cours:
            self.fermer()
            return
        if time.monotonic() - self._derniere_lecture > 600:     # nouvelles applis installées ?
            self._derniere_lecture = time.monotonic()
            accueil = self.noyau.services.get("tableau_de_bord")
            if accueil is not None:
                accueil.relire()
            else:
                self._lecteur.lancer()
        geo = ecran.geometry()
        x = geo.x() + (geo.width() - self.width()) // 2
        y = int(haut_dock) - self.height() + self.MARGE - 10
        y = max(geo.y() + 10, y)
        self._ferme_en_cours = False
        self.recherche.clear()
        self.setWindowOpacity(0.0)
        self.move(x, y + 18)
        self.show()
        self.raise_()
        self.activateWindow()
        wa.activer(int(self.winId()))
        self.recherche.setFocus()
        if self._icones_a_charger:
            self._minuteur_icones.start()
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

    # ------------------------------------------------------------------ clavier / focus
    def eventFilter(self, objet, event):
        if objet is self.recherche and event.type() == event.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.fermer()
                return True
            if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Left, Qt.Key.Key_Right):
                self.liste.setFocus()
                self.liste.keyPressEvent(event)
                return True
        if objet is getattr(self, "liste", None) and event.type() == event.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._lancer_selection()
                return True
            if event.key() == Qt.Key.Key_Escape:
                self.fermer()
                return True
        return super().eventFilter(objet, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.fermer()
        elif event.text() and event.text().isprintable() and not self.recherche.hasFocus():
            self.recherche.setFocus()
            self.recherche.insert(event.text())
        else:
            super().keyPressEvent(event)

    def changeEvent(self, event):
        # Clic ailleurs → on ferme (comme le menu Démarrer)
        if event.type() == event.Type.ActivationChange and not self.isActiveWindow() and self.isVisible():
            QTimer.singleShot(150, self._verifier_perte_focus)
        super().changeEvent(event)

    OUTILS_CAPTURE = {"screenclippinghost.exe", "snippingtool.exe", "sharex.exe", "lightshot.exe",
                      "greenshot.exe", "obs64.exe", "gamebar.exe", "gamebarftserver.exe"}

    def _verifier_perte_focus(self):
        """On ne ferme PAS le lanceur si c'est un outil de capture d'écran qui a pris la main."""
        if not self.isVisible() or self.isActiveWindow() or self._ferme_en_cours:
            return
        fg = wa.user32.GetForegroundWindow()
        exe = os.path.basename(wa.chemin_processus(wa.pid_fenetre(fg))).lower() if fg else ""
        if exe in self.OUTILS_CAPTURE:
            QTimer.singleShot(400, self._verifier_perte_focus)   # on attend la fin de la capture
            return
        if fg and wa.pid_fenetre(fg) == os.getpid():
            return
        self.fermer()

    # ------------------------------------------------------------------ dessin du verre
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        m = self.MARGE
        rect = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)
        rayon = 22.0
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(1, m):                                   # ombre douce
            p.setBrush(QColor(0, 0, 0, max(1, int(16 * (1 - i / m) ** 1.8))))
            p.drawRoundedRect(rect.adjusted(-i, -i + 6, i, i + 6), rayon + i, rayon + i)
        forme = QPainterPath()
        forme.addRoundedRect(rect, rayon, rayon)

        # 1) la plaque de marbre noir
        dpr = self.devicePixelRatioF()
        if not dessiner_marbre(p, rect, forme, dpr, centre=(0.62, 0.55)):
            if self._marbre is None or self._marbre.width() != int(rect.width() * dpr):
                self._marbre = texture_marbre(rect.width(), rect.height(), dpr)   # secours sans image
            p.save()
            p.setClipPath(forme)
            p.drawPixmap(rect.topLeft(), self._marbre)
            p.restore()
        p.save()
        p.setClipPath(forme)
        # 2) le verre : reflet brillant en haut, comme une vitre posée sur la pierre
        reflet = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        reflet.setColorAt(0.0, theme.reflet(34))
        reflet.setColorAt(0.22, theme.reflet(7))
        reflet.setColorAt(0.5, theme.reflet(0))
        p.fillRect(rect, reflet)
        diag = QLinearGradient(rect.topLeft(), rect.bottomRight())
        diag.setColorAt(0.0, theme.reflet(0))
        diag.setColorAt(0.48, theme.reflet(0))
        diag.setColorAt(0.5, theme.reflet(9))
        diag.setColorAt(0.56, theme.reflet(0))
        p.fillRect(rect, diag)
        p.restore()
        # 3) liseré de lumière : vif en haut, presque invisible en bas
        bord = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bord.setColorAt(0.0, theme.reflet(120))
        bord.setColorAt(0.15, theme.reflet(36))
        bord.setColorAt(1.0, theme.reflet(14))
        p.setPen(QPen(bord, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), rayon, rayon)
        # trait fin sous la recherche
        y = self.recherche.geometry().bottom() + 7.5
        ligne = QLinearGradient(rect.left(), 0, rect.right(), 0)
        ligne.setColorAt(0.0, theme.reflet(0))
        ligne.setColorAt(0.5, theme.reflet(34))
        ligne.setColorAt(1.0, theme.reflet(0))
        p.setPen(QPen(ligne, 1.0))
        p.drawLine(QPointF(rect.left() + 16, y), QPointF(rect.right() - 16, y))
        p.end()
