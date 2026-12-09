# -*- coding: utf-8 -*-
"""
explorateur.py — L'explorateur de fichiers d'Aura, en marbre.

Win+E (ou « Ouvrir le dossier » depuis l'accueil) ouvre une fenêtre à onglets :
  • à gauche : Accès rapide (Bureau, Documents, Téléchargements…) et tes disques ;
  • en haut  : ◀ ▶ ↑, le chemin (tape-en un), la recherche dans le dossier ;
  • au milieu : tes fichiers en grandes icônes ou en liste.
Double-clic = ouvrir · glisser = vers Discord, l'île, le bureau… · déposer = copier / déplacer ici.
Ctrl+C / Ctrl+X / Ctrl+V, Suppr (→ corbeille, récupérable), F2 renommer, Ctrl+Maj+N nouveau dossier,
Ctrl+T nouvel onglet, Ctrl+W fermer l'onglet, Ctrl+L chemin, Ctrl+F chercher, Retour arrière = dossier parent.
Les copies / déplacements / suppressions passent par Windows (barre de progression, « Remplacer ? »,
Ctrl+Z dans l'Explorateur…) : rien n'est effacé pour de vrai.
L'Explorateur de Windows reste là (clic droit → « Ouvrir dans l'Explorateur Windows »).
"""

import ctypes
import logging
import os
import string
import subprocess
import threading

from PySide6.QtCore import (QDir, QEvent, QMimeData, QModelIndex, QObject, QPointF, QRectF, QSize, Qt, QThreadPool,
                            QTimer, QUrl, Signal)
from PySide6.QtGui import (QColor, QDrag, QFont, QFontMetricsF, QGuiApplication, QImageReader, QKeySequence,
                           QLinearGradient,
                           QPainter, QPainterPath, QPen, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QFileSystemModel, QLineEdit, QListView, QStyle,
                               QStyledItemDelegate, QWidget)

import theme
from menus import MenuMarbre

log = logging.getLogger("aura")

LARGEUR, HAUTEUR = 1120, 700
BARRE = 46            # onglets
OUTILS = 50           # ◀ ▶ ↑ chemin recherche
TITRE = 58            # nom du dossier en grand
COTE = 214            # colonne de gauche
RAYON = 22
BORD = 6              # zone pour redimensionner


# ==========================================================================
# Opérations sur les fichiers, faites par Windows (corbeille, progression, conflits)
# ==========================================================================
FO_MOVE, FO_COPY, FO_DELETE = 1, 2, 3
FOF_ALLOWUNDO, FOF_NOCONFIRMMKDIR = 0x40, 0x200


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_wchar_p),
                ("pTo", ctypes.c_wchar_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", ctypes.c_int),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p)]


def operation_windows(action, sources, destination=None, hwnd=0):
    """Copier / déplacer / mettre à la corbeille, avec la fenêtre de progression de Windows (dans un fil)."""
    sources = [os.path.normpath(s) for s in sources if s]
    if not sources:
        return

    def fil():
        try:
            op = _SHFILEOPSTRUCTW()
            op.hwnd = hwnd
            op.wFunc = action
            op.pFrom = "\0".join(sources) + "\0\0"
            op.pTo = (os.path.normpath(destination) + "\0\0") if destination else None
            op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMMKDIR
            r = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
            if r:
                log.info("Explorateur : opération %s terminée avec le code %s.", action, r)
        except Exception as e:
            log.warning("Explorateur : opération impossible (%s).", e)
    threading.Thread(target=fil, daemon=True).start()


def dossier_connu(guid, secours):
    try:
        import accueil_plus
        return accueil_plus._dossier_connu(guid) or secours
    except Exception:
        return secours


def acces_rapide():
    perso = os.environ.get("USERPROFILE", os.path.expanduser("~"))
    liste = [("Bureau", dossier_connu("B4BFCC3A-DB2C-424C-B029-7FE99A87C641", os.path.join(perso, "Desktop")), ""),
             ("Téléchargements", dossier_connu("374DE290-123F-4565-9164-39C4925E467B", os.path.join(perso, "Downloads")), ""),
             ("Documents", dossier_connu("FDD39AD0-238F-46AF-ADB4-6C85480369C7", os.path.join(perso, "Documents")), ""),
             ("Images", dossier_connu("33E28130-4E1E-4676-835A-98395C3BC3BB", os.path.join(perso, "Pictures")), ""),
             ("Vidéos", dossier_connu("18989B1D-99B5-455B-841C-AB7C74E4DDFC", os.path.join(perso, "Videos")), ""),
             ("Musique", dossier_connu("4BD8D571-6D19-48D3-BE97-422220080E43", os.path.join(perso, "Music")), ""),
             ("Dossier perso", perso, "")]
    return [(n, c, g) for n, c, g in liste if c and os.path.isdir(c)]


def disques():
    sortie = []
    try:
        masque = ctypes.windll.kernel32.GetLogicalDrives()
        for i, lettre in enumerate(string.ascii_uppercase):
            if masque & (1 << i):
                sortie.append(f"{lettre}:\\")
    except Exception:
        sortie = [QDir.rootPath()]
    return sortie


def nom_disque(racine):
    try:
        buf = ctypes.create_unicode_buffer(261)
        if ctypes.windll.kernel32.GetVolumeInformationW(racine, buf, 261, None, None, None, None, 0) and buf.value:
            return f"{buf.value} ({racine[:2]})"
    except Exception:
        pass
    return f"Disque ({racine[:2]})"


def _rgba(c):
    return f"rgba({c.red()},{c.green()},{c.blue()},{c.alpha()})"


def police(px, gras=False):
    from panneaux import police as p
    return p(px, gras)


def glyphe(p, rect, code, secours, couleur, px):
    from dynamic_island import glyphe as g
    g(p, rect, code, secours, couleur, px)


# ==========================================================================
# Icônes maison (dossiers et fichiers en verre, miniatures de photos)
# ==========================================================================
IMAGES = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".jfif", ".ico"}
FAMILLES = (  # (extensions, glyphe Segoe Fluent, lettre de secours)
    (IMAGES | {".heic", ".tif", ".tiff", ".svg", ".psd"}, "", "▣"),
    ({".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".flv"}, "", "▶"),
    ({".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".wma"}, "", "♪"),
    ({".zip", ".rar", ".7z", ".tar", ".gz", ".iso"}, "", "▤"),
    ({".py", ".js", ".ts", ".html", ".css", ".json", ".ps1", ".bat", ".cmd", ".c", ".cpp", ".cs", ".java", ".xml",
      ".yml", ".yaml", ".ini", ".cfg", ".md"}, "", "</>"),
    ({".pdf"}, "", "P"),
    ({".doc", ".docx", ".odt", ".rtf", ".txt", ".log"}, "", "≡"),
    ({".xls", ".xlsx", ".csv", ".ods"}, "", "▦"),
    ({".ppt", ".pptx", ".odp"}, "", "▭"),
)
APPLIS = {".exe", ".lnk", ".url", ".msi", ".appref-ms"}


def _famille(ext):
    for exts, code, secours in FAMILLES:
        if ext in exts:
            return code, secours
    return "", ""


def dessiner_dossier(p, r):
    """Un dossier en verre : languette, dos plus sombre, face avant bombée avec reflet."""
    w, h = r.width(), r.height() * 0.80
    x, y = r.left(), r.top() + (r.height() - h) / 2
    ray = max(3.0, w * 0.09)
    dos = QPainterPath()
    dos.moveTo(x + ray, y)
    dos.lineTo(x + w * 0.38, y)
    dos.lineTo(x + w * 0.46, y + h * 0.13)
    dos.lineTo(x + w - ray, y + h * 0.13)
    dos.quadTo(x + w, y + h * 0.13, x + w, y + h * 0.13 + ray)
    dos.lineTo(x + w, y + h - ray)
    dos.quadTo(x + w, y + h, x + w - ray, y + h)
    dos.lineTo(x + ray, y + h)
    dos.quadTo(x, y + h, x, y + h - ray)
    dos.lineTo(x, y + ray)
    dos.quadTo(x, y, x + ray, y)
    p.fillPath(dos, theme.fond())
    p.fillPath(dos, theme.encre(52))
    # une feuille qui dépasse
    feuille = QPainterPath()
    feuille.addRoundedRect(QRectF(x + w * 0.10, y + h * 0.20, w * 0.80, h * 0.5), ray * 0.6, ray * 0.6)
    p.fillPath(feuille, QColor(238, 238, 240))
    face = QPainterPath()
    face.addRoundedRect(QRectF(x, y + h * 0.30, w, h * 0.70), ray, ray)
    g = QLinearGradient(QPointF(0, y + h * 0.30), QPointF(0, y + h))
    g.setColorAt(0, theme.encre(105))
    g.setColorAt(1, theme.encre(58))
    p.fillPath(face, theme.fond())
    p.fillPath(face, g)
    p.setPen(QPen(theme.encre(170), 1))
    p.drawLine(QPointF(x + ray, y + h * 0.30 + 0.5), QPointF(x + w - ray, y + h * 0.30 + 0.5))


def dessiner_carte(p, r, ext, icone_appli=None):
    """Un fichier : une carte en verre au coin plié, le pictogramme du type et l'extension."""
    from panneaux import texte
    w = r.height() * 0.78
    c = QRectF(r.center().x() - w / 2, r.top(), w, r.height())
    pli = w * 0.28
    ray = max(3.0, w * 0.1)
    carte = QPainterPath()
    carte.moveTo(c.left() + ray, c.top())
    carte.lineTo(c.right() - pli, c.top())
    carte.lineTo(c.right(), c.top() + pli)
    carte.lineTo(c.right(), c.bottom() - ray)
    carte.quadTo(c.right(), c.bottom(), c.right() - ray, c.bottom())
    carte.lineTo(c.left() + ray, c.bottom())
    carte.quadTo(c.left(), c.bottom(), c.left(), c.bottom() - ray)
    carte.lineTo(c.left(), c.top() + ray)
    carte.quadTo(c.left(), c.top(), c.left() + ray, c.top())
    g = QLinearGradient(c.topLeft(), c.bottomRight())
    g.setColorAt(0, theme.encre(62))
    g.setColorAt(1, theme.encre(26))
    p.fillPath(carte, theme.fond())
    p.fillPath(carte, g)
    p.setPen(QPen(theme.encre(70), 1))
    p.drawPath(carte)
    coin = QPainterPath()
    coin.moveTo(c.right() - pli, c.top())
    coin.lineTo(c.right() - pli, c.top() + pli - ray * 0.5)
    coin.quadTo(c.right() - pli, c.top() + pli, c.right() - pli + ray * 0.5, c.top() + pli)
    coin.lineTo(c.right(), c.top() + pli)
    coin.closeSubpath()
    p.fillPath(coin, theme.encre(95))
    if icone_appli is not None and not icone_appli.isNull():
        cote = w * 0.62
        icone_appli.paint(p, QRectF(c.center().x() - cote / 2, c.top() + c.height() * 0.24, cote, cote).toRect())
        return
    code, secours = _famille(ext)
    grand = r.height() >= 40
    zone = QRectF(c.left(), c.top() + c.height() * (0.16 if grand else 0.12), c.width(), c.height() * 0.46)
    if grand or secours:
        glyphe(p, zone, code, secours or "·", theme.encre(215), c.height() * (0.28 if grand else 0.36))
    if grand and ext:
        etiquette = ext[1:5].upper()
        texte(p, QRectF(c.left(), c.bottom() - c.height() * 0.36, c.width(), c.height() * 0.28), etiquette,
              police(max(7.0, c.height() * 0.15), True), theme.encre(170), Qt.AlignmentFlag.AlignCenter)


class _Miniatures(QObject):
    """Miniatures des photos, lues dans un fil à part (jamais l'interface qui attend)."""
    prete = Signal(str)
    MAX = 400

    def __init__(self, parent):
        super().__init__(parent)
        self.cache = {}            # chemin → QImage (None = impossible)
        self._en_cours = set()
        self._fil = QThreadPool(self)
        self._fil.setMaxThreadCount(2)

    def obtenir(self, chemin):
        if chemin in self.cache:
            return self.cache[chemin]
        if chemin not in self._en_cours:
            self._en_cours.add(chemin)
            self._fil.start(lambda c=chemin: self._lire(c))
        return None

    def _lire(self, chemin):
        img = None
        try:
            if os.path.getsize(chemin) < 60 * 1024 * 1024:
                lecteur = QImageReader(chemin)
                lecteur.setAutoTransform(True)
                t = lecteur.size()
                if t.isValid() and t.width() > 0 and t.height() > 0:
                    k = 160 / max(t.width(), t.height())
                    if k < 1:
                        lecteur.setScaledSize(QSize(max(1, int(t.width() * k)), max(1, int(t.height() * k))))
                img = lecteur.read()
                if img.isNull():
                    img = None
        except Exception:
            img = None
        if len(self.cache) > self.MAX:
            self.cache.clear()
        self.cache[chemin] = img
        self._en_cours.discard(chemin)
        try:
            self.prete.emit(chemin)
        except RuntimeError:
            pass


def dessiner_miniature(p, r, img):
    t = img.size()
    k = min(r.width() / t.width(), r.height() / t.height())
    w, h = t.width() * k, t.height() * k
    z = QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h)
    f = QPainterPath()
    ray = max(3.0, min(w, h) * 0.1)
    f.addRoundedRect(z, ray, ray)
    p.save()
    p.setClipPath(f)
    p.drawImage(z, img)
    p.restore()
    p.setPen(QPen(theme.encre(60), 1))
    p.drawPath(f)


# ==========================================================================
# Dessin d'un fichier (grande icône ou ligne)
# ==========================================================================
class _Dessin(QStyledItemDelegate):
    def __init__(self, fenetre):
        super().__init__(fenetre)
        self.f = fenetre

    def sizeHint(self, option, index):
        return QSize(114, 118) if self.f.mode == "icones" else QSize(600, 36)

    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(option.rect).adjusted(3, 3, -3, -3)
        choisi = bool(option.state & QStyle.StateFlag.State_Selected)
        survol = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if choisi or survol:
            fond = QPainterPath()
            fond.addRoundedRect(r, 12 if self.f.mode == "icones" else 9, 12 if self.f.mode == "icones" else 9)
            p.fillPath(fond, theme.encre(40 if choisi else 18))
            if choisi:
                p.setPen(QPen(theme.encre(50), 1))
                p.drawPath(fond)
        icone = index.data(Qt.ItemDataRole.DecorationRole)
        nom = index.data(Qt.ItemDataRole.DisplayRole) or ""
        coupe = self.f.coupes and self.f.modele.filePath(index) in self.f.coupes
        if coupe:
            p.setOpacity(0.45)
        if self.f.mode == "icones":
            ic = QRectF(r.center().x() - 28, r.top() + 8, 56, 54)
            self._icone(p, ic, index, icone)
            fm = QFontMetricsF(police(12))
            p.setFont(police(12))
            p.setPen(theme.encre(235))
            zone = QRectF(r.left() + 4, ic.bottom() + 6, r.width() - 8, 34)
            lignes = self._deux_lignes(nom, fm, zone.width())
            p.drawText(zone, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, lignes)
        else:
            ic = QRectF(r.left() + 8, r.center().y() - 11, 22, 22)
            self._icone(p, ic, index, icone)
            m = self.f.modele
            col = r.width()
            fm = QFontMetricsF(police(12.5))
            p.setFont(police(12.5))
            p.setPen(theme.encre(235))
            p.drawText(QRectF(ic.right() + 10, r.top(), col * 0.52, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       fm.elidedText(nom, Qt.TextElideMode.ElideMiddle, col * 0.52 - 10))
            p.setFont(police(11.5))
            p.setPen(theme.encre(140))
            date = m.lastModified(index).toString("dd/MM/yyyy HH:mm")
            p.drawText(QRectF(r.left() + col * 0.58, r.top(), col * 0.2, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, date)
            taille = "" if m.isDir(index) else _taille(m.size(index))
            p.drawText(QRectF(r.left() + col * 0.8, r.top(), col * 0.18, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, taille)
        p.restore()

    def _icone(self, p, ic, index, icone):
        m = self.f.modele
        chemin = m.filePath(index)
        if m.isDir(index):
            if len(chemin) <= 3 and chemin[1:2] == ":":          # un disque
                if icone is not None:
                    icone.paint(p, ic.toRect())
                return
            dessiner_dossier(p, ic)
            return
        ext = os.path.splitext(chemin)[1].lower()
        if ext in IMAGES and self.f.miniatures is not None:
            img = self.f.miniatures.obtenir(chemin)
            if img is not None:
                dessiner_miniature(p, ic.adjusted(0, 2, 0, -2) if ic.height() > 30 else ic, img)
                return
        dessiner_carte(p, ic, ext, icone if ext in APPLIS else None)

    @staticmethod
    def _deux_lignes(nom, fm, largeur):
        if fm.horizontalAdvance(nom) <= largeur:
            return nom
        # coupe en deux lignes, la 2e raccourcie au milieu
        mots, l1 = nom, ""
        for i in range(len(nom), 0, -1):
            if fm.horizontalAdvance(nom[:i]) <= largeur:
                l1, mots = nom[:i], nom[i:]
                break
        return l1 + "\n" + fm.elidedText(mots, Qt.TextElideMode.ElideMiddle, largeur)

    def createEditor(self, parent, option, index):
        ed = QLineEdit(parent)
        ed.setFont(police(12.5))
        ed.setStyleSheet(f"QLineEdit {{ background: {_rgba(theme.fond())}; color: {_rgba(theme.encre(240))};"
                         f" border: 1px solid {_rgba(theme.encre(90))}; border-radius: 6px; padding: 2px 6px; }}")
        return ed

    def updateEditorGeometry(self, editor, option, index):
        r = option.rect
        if self.f.mode == "icones":
            editor.setGeometry(r.left() + 2, r.top() + 70, r.width() - 4, 26)
        else:
            editor.setGeometry(r.left() + 36, r.top() + 4, int(r.width() * 0.5), r.height() - 8)

    def setEditorData(self, editor, index):
        nom = index.data(Qt.ItemDataRole.EditRole) or ""
        editor.setText(nom)
        base, ext = os.path.splitext(nom)
        editor.setSelection(0, len(base) if ext and not self.f.modele.isDir(index) else len(nom))


def _taille(n):
    for unite in ("o", "Ko", "Mo", "Go", "To"):
        if n < 1024 or unite == "To":
            return f"{n:.0f} {unite}" if unite == "o" else f"{n:.1f} {unite}".replace(".0 ", " ").replace(".", ",")
        n /= 1024


# ==========================================================================
# La vue (liste / grille) qui accepte qu'on dépose des fichiers
# ==========================================================================
class _Vue(QListView):
    def __init__(self, fenetre):
        super().__init__(fenetre)
        self.f = fenetre
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self.setMouseTracking(True)
        self.setUniformItemSizes(True)
        self.setFrameShape(QListView.Shape.NoFrame)
        self.viewport().setAutoFillBackground(False)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    def startDrag(self, actions):
        chemins = self.f.selection()
        if not chemins:
            return
        donnees = QMimeData()
        donnees.setUrls([QUrl.fromLocalFile(c) for c in chemins])
        drag = QDrag(self)
        drag.setMimeData(donnees)
        ic = self.f.modele.fileIcon(self.currentIndex())
        if not ic.isNull():
            drag.setPixmap(ic.pixmap(48, 48))
        drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction, Qt.DropAction.CopyAction)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if not urls:
            return
        cible = self.f.dossier
        sous = self.indexAt(e.position().toPoint())
        if sous.isValid() and self.f.modele.isDir(sous):
            cible = self.f.modele.filePath(sous)
        if any(os.path.normcase(os.path.dirname(os.path.normpath(u))) == os.path.normcase(os.path.normpath(cible))
               for u in urls):
            return                                     # déposé dans son propre dossier : rien à faire
        meme_disque = all(os.path.splitdrive(u)[0].lower() == os.path.splitdrive(cible)[0].lower() for u in urls)
        deplacer = meme_disque and not (e.modifiers() & Qt.KeyboardModifier.ControlModifier)
        operation_windows(FO_MOVE if deplacer else FO_COPY, urls, cible, int(self.f.winId()))
        e.acceptProposedAction()


# ==========================================================================
# La fenêtre
# ==========================================================================
class FenetreExplorateur(QWidget):
    def __init__(self, module, dossier=None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Fichiers — Aura")
        self.setMouseTracking(True)
        self.setMinimumSize(720, 440)
        self.resize(LARGEUR, HAUTEUR)
        self.module = module
        self.mode = module.noyau.reglage("explorateur_vue") or "icones"
        self.zones = {}
        self._survol = None
        self.coupes = set()
        self.onglets = []                      # [{"dossier", "avant": [], "apres": []}]
        self.actif = 0

        self.modele = QFileSystemModel(self)
        self.modele.setReadOnly(False)
        self.modele.setFilter(QDir.Filter.AllEntries | QDir.Filter.NoDotAndDotDot | QDir.Filter.AllDirs)
        self.modele.setNameFilterDisables(False)
        self.modele.directoryLoaded.connect(lambda _c: self.update())
        self.miniatures = None if module.noyau.reglage("mode_leger") else _Miniatures(self)
        if self.miniatures is not None:
            self.miniatures.prete.connect(lambda _c: self.vue.viewport().update(), Qt.ConnectionType.QueuedConnection)

        self.vue = _Vue(self)
        self.vue.setModel(self.modele)
        self.vue.setItemDelegate(_Dessin(self))
        self.vue.doubleClicked.connect(self._double_clic)
        self.vue.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.vue.customContextMenuRequested.connect(self._menu)
        self.vue.selectionModel().selectionChanged.connect(lambda *_: self.update())
        self.vue.setStyleSheet(self._style_vue())
        self._appliquer_mode()

        self.chemin = QLineEdit(self)
        self.chemin.returnPressed.connect(self._chemin_tape)
        self.recherche = QLineEdit(self)
        self.recherche.setPlaceholderText("Rechercher ici")
        self.recherche.textChanged.connect(self._filtrer)
        for champ in (self.chemin, self.recherche):
            champ.setFont(police(12.5))
            champ.setStyleSheet(self._style_champ())

        for touches, action in (("Backspace", self.monter), ("Alt+Left", self.reculer), ("Alt+Right", self.avancer),
                                ("Alt+Up", self.monter), ("Delete", self.corbeille), ("F2", self.renommer),
                                ("Ctrl+C", lambda: self.copier(False)), ("Ctrl+X", lambda: self.copier(True)),
                                ("Ctrl+V", self.coller), ("Ctrl+Shift+N", self.nouveau_dossier),
                                ("Ctrl+T", lambda: self.nouvel_onglet(self.dossier)), ("Ctrl+W", self.fermer_onglet),
                                ("Ctrl+L", lambda: (self.chemin.setFocus(), self.chemin.selectAll())),
                                ("Ctrl+F", lambda: self.recherche.setFocus()), ("F5", lambda: self.aller(self.dossier, False)),
                                ("Return", self._ouvrir_selection), ("Escape", self._echap)):
            QShortcut(QKeySequence(touches), self, activated=action,
                      context=Qt.ShortcutContext.WindowShortcut)
        rapides = acces_rapide()
        self.nouvel_onglet(dossier or (rapides[0][1] if rapides else QDir.homePath()))
        self._placer()

    # ------------------------------------------------------------------ styles
    def _style_vue(self):
        return (f"QListView {{ background: transparent; border: none; outline: none; color: {_rgba(theme.encre(235))}; }}"
                f"QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px 2px; }}"
                f"QScrollBar::handle:vertical {{ background: {_rgba(theme.encre(50))}; border-radius: 3px; min-height: 30px; }}"
                f"QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page "
                f"{{ background: none; height: 0; }}")

    def _style_champ(self):
        return (f"QLineEdit {{ background: {_rgba(theme.encre(14))}; border: 1px solid {_rgba(theme.encre(30))};"
                f" border-radius: 11px; padding: 0 12px; color: {_rgba(theme.encre(235))};"
                f" selection-background-color: rgba(120,140,255,120); }}"
                f"QLineEdit:focus {{ border: 1px solid {_rgba(theme.encre(70))}; }}")

    def _appliquer_mode(self):
        if self.mode == "icones":
            self.vue.setViewMode(QListView.ViewMode.IconMode)
            self.vue.setFlow(QListView.Flow.LeftToRight)
            self.vue.setWrapping(True)
            self.vue.setResizeMode(QListView.ResizeMode.Adjust)
            self.vue.setGridSize(QSize(118, 122))
            self.vue.setSpacing(0)
            self.vue.setMovement(QListView.Movement.Static)
        else:
            self.vue.setViewMode(QListView.ViewMode.ListMode)
            self.vue.setFlow(QListView.Flow.TopToBottom)
            self.vue.setWrapping(False)
            self.vue.setGridSize(QSize())
            self.vue.setSpacing(0)
        self.vue.setDragEnabled(True)
        self.vue.setAcceptDrops(True)
        self.vue.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)

    # ------------------------------------------------------------------ onglets & navigation
    @property
    def dossier(self):
        return self.onglets[self.actif]["dossier"]

    def nouvel_onglet(self, dossier):
        self.onglets.append({"dossier": dossier, "avant": [], "apres": []})
        self.actif = len(self.onglets) - 1
        self.aller(dossier, historique=False)

    def fermer_onglet(self, i=None):
        i = self.actif if i is None else i
        if len(self.onglets) <= 1:
            self.close()
            return
        self.onglets.pop(i)
        self.actif = min(self.actif if self.actif < i else self.actif - 1, len(self.onglets) - 1)
        self.aller(self.dossier, historique=False)

    def changer_onglet(self, i):
        self.actif = i
        self.aller(self.dossier, historique=False)

    def aller(self, dossier, historique=True):
        if not dossier or not os.path.isdir(dossier):
            self.update()
            return
        dossier = os.path.normpath(dossier)
        o = self.onglets[self.actif]
        if historique and os.path.normcase(dossier) != os.path.normcase(o["dossier"]):
            o["avant"].append(o["dossier"])
            o["apres"] = []
        o["dossier"] = dossier
        self.recherche.blockSignals(True)
        self.recherche.clear()
        self.recherche.blockSignals(False)
        self.modele.setNameFilters([])
        racine = self.modele.setRootPath(dossier)
        self.vue.setRootIndex(racine)
        self.vue.clearSelection()
        self.chemin.setText(dossier)
        self.setWindowTitle(f"{os.path.basename(dossier) or dossier} — Aura")
        self.update()

    def reculer(self):
        o = self.onglets[self.actif]
        if o["avant"]:
            o["apres"].append(o["dossier"])
            self.aller(o["avant"].pop(), historique=False)

    def avancer(self):
        o = self.onglets[self.actif]
        if o["apres"]:
            o["avant"].append(o["dossier"])
            self.aller(o["apres"].pop(), historique=False)

    def monter(self):
        if self.focusWidget() in (self.chemin, self.recherche):
            return
        parent = os.path.dirname(self.dossier.rstrip("\\/"))
        if parent and os.path.normcase(parent) != os.path.normcase(self.dossier):
            self.aller(parent)

    def _chemin_tape(self):
        texte = os.path.expandvars(self.chemin.text().strip().strip('"'))
        if os.path.isdir(texte):
            self.aller(texte)
            self.vue.setFocus()
        elif os.path.isfile(texte):
            _ouvrir(texte)
        else:
            self.chemin.setText(self.dossier)

    def _filtrer(self, texte):
        self.modele.setNameFilters([f"*{texte}*"] if texte else [])

    def _echap(self):
        if self.recherche.text():
            self.recherche.clear()
        elif self.coupes:
            self.coupes = set()
            self.vue.viewport().update()
        else:
            self.vue.clearSelection()

    # ------------------------------------------------------------------ fichiers
    def selection(self):
        return [self.modele.filePath(i) for i in self.vue.selectionModel().selectedIndexes()]

    def _double_clic(self, index):
        chemin = self.modele.filePath(index)
        if self.modele.isDir(index):
            self.aller(chemin)
        else:
            _ouvrir(chemin)

    def _ouvrir_selection(self):
        if self.focusWidget() in (self.chemin, self.recherche):
            return
        idx = self.vue.selectionModel().selectedIndexes()
        if len(idx) == 1:
            self._double_clic(idx[0])
        else:
            for i in idx:
                if not self.modele.isDir(i):
                    _ouvrir(self.modele.filePath(i))

    def copier(self, couper):
        chemins = self.selection()
        if not chemins:
            return
        donnees = QMimeData()
        donnees.setUrls([QUrl.fromLocalFile(c) for c in chemins])
        # « Preferred DropEffect » : 2 = couper, 5 = copier (compris par l'Explorateur Windows)
        donnees.setData('application/x-qt-windows-mime;value="Preferred DropEffect"',
                        (2 if couper else 5).to_bytes(4, "little"))
        QGuiApplication.clipboard().setMimeData(donnees)
        self.coupes = set(chemins) if couper else set()
        self.vue.viewport().update()

    def coller(self):
        if self.focusWidget() in (self.chemin, self.recherche):
            return
        donnees = QGuiApplication.clipboard().mimeData()
        if donnees is None or not donnees.hasUrls():
            return
        sources = [u.toLocalFile() for u in donnees.urls() if u.isLocalFile()]
        effet = donnees.data('application/x-qt-windows-mime;value="Preferred DropEffect"')
        couper = bool(self.coupes) or (len(effet) >= 4 and int.from_bytes(bytes(effet)[:4], "little") == 2)
        operation_windows(FO_MOVE if couper else FO_COPY, sources, self.dossier, int(self.winId()))
        if couper:
            self.coupes = set()
            QGuiApplication.clipboard().clear()

    def corbeille(self):
        if self.focusWidget() in (self.chemin, self.recherche):
            return
        chemins = self.selection()
        if chemins:
            operation_windows(FO_DELETE, chemins, None, int(self.winId()))

    def renommer(self):
        idx = self.vue.currentIndex()
        if idx.isValid():
            self.vue.edit(idx)

    def nouveau_dossier(self):
        nom, n = "Nouveau dossier", 2
        while os.path.exists(os.path.join(self.dossier, nom)):
            nom, n = f"Nouveau dossier ({n})", n + 1
        idx = self.modele.mkdir(self.vue.rootIndex(), nom)
        if idx.isValid():
            self.vue.setCurrentIndex(idx)
            QTimer.singleShot(150, lambda: self.vue.edit(idx))

    def _menu(self, pos):
        index = self.vue.indexAt(pos)
        if index.isValid() and not self.vue.selectionModel().isSelected(index):
            self.vue.setCurrentIndex(index)
        chemins = self.selection() if index.isValid() else []
        menu = MenuMarbre(self)
        actions = {}
        if chemins:
            un = chemins[0]
            actions[menu.addAction("Ouvrir")] = self._ouvrir_selection
            if len(chemins) == 1 and os.path.isdir(un):
                actions[menu.addAction("Ouvrir dans un nouvel onglet")] = lambda: self.nouvel_onglet(un)
            if len(chemins) == 1 and os.path.isfile(un):
                actions[menu.addAction("Ouvrir avec…")] = lambda: subprocess.Popen(
                    ["rundll32.exe", "shell32.dll,OpenAs_RunDLL", un])
            menu.addSeparator()
            actions[menu.addAction("Couper")] = lambda: self.copier(True)
            actions[menu.addAction("Copier")] = lambda: self.copier(False)
            actions[menu.addAction("Copier le chemin")] = lambda: QGuiApplication.clipboard().setText(
                "\n".join(f'"{c}"' if " " in c else c for c in chemins))
            ile = self.module.noyau.services.get("ile")
            if ile is not None:
                actions[menu.addAction("Poser dans l'île")] = lambda: ile.ajouter_fichiers(chemins)
            menu.addSeparator()
            if len(chemins) == 1:
                actions[menu.addAction("Renommer")] = self.renommer
            actions[menu.addAction("Mettre à la corbeille")] = self.corbeille
            menu.addSeparator()
            actions[menu.addAction("Afficher dans l'Explorateur Windows")] = lambda: subprocess.Popen(
                ["explorer.exe", "/select,", os.path.normpath(un)])
            actions[menu.addAction("Propriétés")] = lambda: _proprietes(un)
        else:
            coller = menu.addAction("Coller")
            d = QGuiApplication.clipboard().mimeData()
            coller.setEnabled(bool(d is not None and d.hasUrls()))
            actions[coller] = self.coller
            actions[menu.addAction("Nouveau dossier")] = self.nouveau_dossier
            menu.addSeparator()
            actions[menu.addAction("Grandes icônes" if self.mode == "liste" else "Liste détaillée")] = self.basculer_mode
            actions[menu.addAction("Ouvrir dans l'Explorateur Windows")] = lambda: subprocess.Popen(
                ["explorer.exe", self.dossier])
            actions[menu.addAction("Terminal ici")] = lambda: subprocess.Popen(
                ["wt.exe", "-d", self.dossier]) if _existe("wt.exe") else subprocess.Popen(
                ["powershell.exe", "-NoExit", "-Command", f"Set-Location -LiteralPath '{self.dossier}'"])
        choix = menu.exec(self.vue.viewport().mapToGlobal(pos))
        if choix in actions:
            try:
                actions[choix]()
            except Exception as e:
                log.info("Explorateur : %s", e)

    def basculer_mode(self):
        self.mode = "liste" if self.mode == "icones" else "icones"
        self.module.noyau._ecrire_config(lambda cfg: cfg.setdefault("reglages", {}).update(explorateur_vue=self.mode))
        self._appliquer_mode()
        self.vue.reset()
        self.vue.setRootIndex(self.modele.index(self.dossier))
        self.update()

    # ------------------------------------------------------------------ géométrie
    def _placer(self):
        w, h = self.width(), self.height()
        self.vue.setGeometry(COTE + 8, BARRE + OUTILS + TITRE, w - COTE - 18, h - BARRE - OUTILS - TITRE - 36)
        x = COTE + 8 + 3 * 38 + 10
        self.chemin.setGeometry(x, BARRE + 10, max(200, w - x - 260), 32)
        self.recherche.setGeometry(w - 238, BARRE + 10, 222, 32)

    def resizeEvent(self, e):
        self._placer()
        super().resizeEvent(e)

    # ------------------------------------------------------------------ dessin
    def paintEvent(self, _e):
        from dock import dessiner_marbre
        from panneaux import texte
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.zones = {}
        w, h = self.width(), self.height()
        agrandie = self.isMaximized()
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        forme = QPainterPath()
        forme.addRoundedRect(r, 0 if agrandie else RAYON, 0 if agrandie else RAYON)
        p.fillPath(forme, theme.fond())
        dessiner_marbre(p, r, forme, self.devicePixelRatioF(), centre=(0.45, 0.4), opacite=0.95)
        reflet = QLinearGradient(r.topLeft(), r.bottomLeft())
        reflet.setColorAt(0.0, theme.reflet(24))
        reflet.setColorAt(0.3, theme.reflet(0))
        p.fillPath(forme, reflet)
        if not agrandie:
            p.setPen(QPen(theme.encre(34), 1))
            p.drawPath(forme)

        # --- onglets
        x = 18.0
        fm = QFontMetricsF(police(12.5))
        for i, o in enumerate(self.onglets):
            nom = os.path.basename(o["dossier"].rstrip("\\/")) or o["dossier"]
            lw = min(200.0, max(110.0, fm.horizontalAdvance(nom) + 54))
            zone = QRectF(x, 9, lw, 30)
            self.zones[f"onglet:{i}"] = zone
            actif = i == self.actif
            if actif or self._survol == f"onglet:{i}":
                f = QPainterPath()
                f.addRoundedRect(zone, 11, 11)
                p.fillPath(f, theme.encre(32 if actif else 14))
            texte(p, QRectF(zone.left() + 14, zone.top(), lw - 40, 30), nom, police(12.5, actif),
                  theme.encre(240 if actif else 160))
            croix = QRectF(zone.right() - 24, zone.top() + 7, 16, 16)
            self.zones[f"fermer_onglet:{i}"] = croix
            if actif or self._survol in (f"onglet:{i}", f"fermer_onglet:{i}"):
                self._croix(p, croix.center(), 3.5, 200 if self._survol == f"fermer_onglet:{i}" else 130)
            x += lw + 6
        plus = QRectF(x + 2, 12, 24, 24)
        self.zones["plus"] = plus
        p.setPen(QPen(theme.encre(200 if self._survol == "plus" else 130), 1.5))
        c = plus.center()
        p.drawLine(QPointF(c.x() - 5, c.y()), QPointF(c.x() + 5, c.y()))
        p.drawLine(QPointF(c.x(), c.y() - 5), QPointF(c.x(), c.y() + 5))
        self._fin_onglets = plus.right() + 8

        # boutons de fenêtre
        for k, (cle, code) in enumerate((("fermer", ""), ("agrandir", "" if agrandie else ""),
                                         ("reduire", ""))):
            zone = QRectF(w - 16 - (k + 1) * 40, 9, 36, 30)
            self.zones[cle] = zone
            if self._survol == cle:
                f = QPainterPath()
                f.addRoundedRect(zone, 10, 10)
                p.fillPath(f, QColor(255, 69, 58, 200) if cle == "fermer" else theme.encre(24))
            glyphe(p, zone, code, {"fermer": "×", "agrandir": "□", "reduire": "–"}[cle], theme.encre(220), 10)

        # --- colonne de gauche
        col = QPainterPath()
        col.addRoundedRect(QRectF(10, BARRE + 6, COTE - 14, h - BARRE - 16), 16, 16)
        p.fillPath(col, theme.voile(38))
        y = BARRE + 20
        texte(p, QRectF(28, y, COTE, 16), "ACCÈS RAPIDE", police(10.5, True), theme.encre(110))
        y += 22
        actuel = os.path.normcase(self.dossier)
        for nom, chemin, code in acces_rapide():
            y = self._entree(p, f"lieu:{chemin}", y, nom, code, os.path.normcase(chemin) == actuel)
        y += 12
        texte(p, QRectF(28, y, COTE, 16), "DISQUES", police(10.5, True), theme.encre(110))
        y += 22
        for racine in disques():
            if y > h - 60:
                break
            y = self._entree(p, f"lieu:{racine}", y, nom_disque(racine), "", os.path.normcase(racine) == actuel,
                             jauge=self._espace(racine, ratio=True))

        # --- barre d'outils ◀ ▶ ↑ + liste / icônes
        o = self.onglets[self.actif]
        for k, (cle, code, secours, actif) in enumerate((("reculer", "", "<", bool(o["avant"])),
                                                         ("avancer", "", ">", bool(o["apres"])),
                                                         ("monter", "", "^", True))):
            zone = QRectF(COTE + 8 + k * 38, BARRE + 10, 34, 32)
            self.zones[cle] = zone
            if self._survol == cle and actif:
                f = QPainterPath()
                f.addRoundedRect(zone, 10, 10)
                p.fillPath(f, theme.encre(22))
            glyphe(p, zone, code, secours, theme.encre(225 if actif else 80), 13)

        # --- titre : le dossier en grand, puis le compte
        nom = os.path.basename(self.dossier.rstrip("\\/")) or nom_disque(self.dossier)
        tx = COTE + 22
        texte(p, QRectF(tx, BARRE + OUTILS + 2, w - tx - 30, 34), nom, police(24, True), theme.encre(245))
        n = self.modele.rowCount(self.vue.rootIndex())
        sel = len(self.vue.selectionModel().selectedIndexes())
        sous = f"{n} élément{'s' if n > 1 else ''}"
        if sel:
            sous += f"  ·  {sel} sélectionné{'s' if sel > 1 else ''}"
        libre = self._espace(self.dossier)
        if libre:
            sous += f"  ·  {libre[0]} libres sur {libre[1]}"
        texte(p, QRectF(tx, BARRE + OUTILS + 34, w - tx - 30, 18), sous, police(11.5), theme.encre(125))
        g = QLinearGradient(QPointF(tx, 0), QPointF(w - 20, 0))          # filet discret sous le titre
        g.setColorAt(0, theme.encre(40))
        g.setColorAt(1, theme.encre(0))
        p.fillRect(QRectF(tx, BARRE + OUTILS + TITRE - 4, w - tx - 20, 1), g)
        mode = QRectF(w - 50, h - 34, 34, 28)
        self.zones["mode"] = mode
        if self._survol == "mode":
            f = QPainterPath()
            f.addRoundedRect(mode, 9, 9)
            p.fillPath(f, theme.encre(20))
        glyphe(p, mode, "" if self.mode == "icones" else "", "≡" if self.mode == "icones" else "▦",
               theme.encre(200), 12)
        p.end()

    def _entree(self, p, cle, y, nom, code, actif, jauge=None):
        from panneaux import texte
        haut = 44 if jauge is not None else 32
        zone = QRectF(18, y, COTE - 30, haut)
        self.zones[cle] = zone
        if actif or self._survol == cle:
            f = QPainterPath()
            f.addRoundedRect(zone, 10, 10)
            p.fillPath(f, theme.encre(30 if actif else 14))
        ligne = QRectF(zone.left(), zone.top() + (4 if jauge is not None else 0), zone.width(), 24 if jauge is not None else 32)
        glyphe(p, QRectF(ligne.left() + 8, ligne.top(), 22, ligne.height()), code, nom[:1], theme.encre(200), 13)
        texte(p, QRectF(ligne.left() + 38, ligne.top(), ligne.width() - 42, ligne.height()), nom, police(12.5, actif),
              theme.encre(240 if actif else 190))
        if jauge is not None:
            fond = QRectF(zone.left() + 38, zone.bottom() - 12, zone.width() - 50, 4)
            f = QPainterPath()
            f.addRoundedRect(fond, 2, 2)
            p.fillPath(f, theme.encre(26))
            if jauge > 0:
                plein = QPainterPath()
                plein.addRoundedRect(QRectF(fond.left(), fond.top(), max(4.0, fond.width() * jauge), 4), 2, 2)
                p.fillPath(plein, QColor(255, 120, 100, 210) if jauge > 0.9 else theme.encre(170))
        return y + haut + 2

    def _espace(self, chemin, ratio=False):
        """Place libre du disque (texte « 120 Go ») ou taux d'occupation ; relu toutes les 30 s au plus."""
        import shutil
        import time
        lecteur = os.path.splitdrive(chemin)[0]
        racine = lecteur + "\\" if lecteur else os.sep
        cache = self.__dict__.setdefault("_cache_disques", {})
        t = time.monotonic()
        if racine not in cache or t - cache[racine][0] > 30:
            try:
                u = shutil.disk_usage(racine)
                cache[racine] = (t, u.free, u.total)
            except Exception:
                cache[racine] = (t, 0, 0)
        _t, libre, total = cache[racine]
        if not total:
            return None
        if ratio:
            return 1 - libre / total
        return _taille(libre), _taille(total)

    def _croix(self, p, c, t, alpha):
        p.setPen(QPen(theme.encre(alpha), 1.4))
        p.drawLine(QPointF(c.x() - t, c.y() - t), QPointF(c.x() + t, c.y() + t))
        p.drawLine(QPointF(c.x() + t, c.y() - t), QPointF(c.x() - t, c.y() + t))

    # ------------------------------------------------------------------ souris
    def _zone_a(self, pos):
        for cle in sorted(self.zones, key=lambda k: not k.startswith("fermer_onglet")):
            if self.zones[cle].contains(pos):
                return cle
        return None

    def _bords(self, pos):
        if self.isMaximized():
            return Qt.Edge(0)
        b = Qt.Edge(0)
        if pos.x() < BORD:
            b |= Qt.Edge.LeftEdge
        if pos.x() > self.width() - BORD:
            b |= Qt.Edge.RightEdge
        if pos.y() < BORD:
            b |= Qt.Edge.TopEdge
        if pos.y() > self.height() - BORD:
            b |= Qt.Edge.BottomEdge
        return b

    def mouseMoveEvent(self, e):
        pos = e.position()
        bords = self._bords(pos)
        formes = {Qt.Edge.LeftEdge: Qt.CursorShape.SizeHorCursor, Qt.Edge.RightEdge: Qt.CursorShape.SizeHorCursor,
                  Qt.Edge.TopEdge: Qt.CursorShape.SizeVerCursor, Qt.Edge.BottomEdge: Qt.CursorShape.SizeVerCursor}
        if bords in (Qt.Edge.LeftEdge | Qt.Edge.TopEdge, Qt.Edge.RightEdge | Qt.Edge.BottomEdge):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        elif bords in (Qt.Edge.RightEdge | Qt.Edge.TopEdge, Qt.Edge.LeftEdge | Qt.Edge.BottomEdge):
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
        elif bords in formes:
            self.setCursor(formes[bords])
        else:
            self.unsetCursor()
        z = self._zone_a(pos)
        if z != self._survol:
            self._survol = z
            self.update()

    def leaveEvent(self, _e):
        self._survol = None
        self.update()

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            if e.button() == Qt.MouseButton.MiddleButton:
                z = self._zone_a(e.position())
                if z and z.startswith("onglet:"):
                    self.fermer_onglet(int(z.split(":")[1]))
            elif e.button() == Qt.MouseButton.BackButton:
                self.reculer()
            elif e.button() == Qt.MouseButton.ForwardButton:
                self.avancer()
            return
        pos = e.position()
        bords = self._bords(pos)
        if bords != Qt.Edge(0) and self.windowHandle() is not None:
            self.windowHandle().startSystemResize(bords)
            return
        z = self._zone_a(pos)
        if z is None:
            if pos.y() < BARRE and self.windowHandle() is not None:
                self.windowHandle().startSystemMove()        # glisser = déplacer (et Windows aimante au bord)
            return
        nom, _, n = z.partition(":")
        if nom == "onglet":
            self.changer_onglet(int(n))
        elif nom == "fermer_onglet":
            self.fermer_onglet(int(n))
        elif nom == "plus":
            self.nouvel_onglet(self.dossier)
        elif nom == "lieu":
            self.aller(n if len(n) > 1 else z[5:])
        elif nom in ("reculer", "avancer", "monter"):
            getattr(self, nom)()
        elif nom == "mode":
            self.basculer_mode()
        elif nom == "fermer":
            self.close()
        elif nom == "agrandir":
            self.showNormal() if self.isMaximized() else self.showMaximized()
        elif nom == "reduire":
            self.showMinimized()

    def mouseDoubleClickEvent(self, e):
        if e.position().y() < BARRE and self._zone_a(e.position()) is None:
            self.showNormal() if self.isMaximized() else self.showMaximized()

    def changeEvent(self, e):
        if e.type() == QEvent.Type.WindowStateChange:
            self.update()
        super().changeEvent(e)

    def closeEvent(self, e):
        self.module.fenetre_fermee(self)
        super().closeEvent(e)


def _ouvrir(chemin):
    try:
        os.startfile(chemin)
    except OSError as e:
        log.info("Explorateur : ouverture impossible (%s).", e)


def _proprietes(chemin):
    try:
        class _SHELLEXECUTEINFOW(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint32), ("fMask", ctypes.c_ulong), ("hwnd", ctypes.c_void_p),
                        ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p), ("lpParameters", ctypes.c_wchar_p),
                        ("lpDirectory", ctypes.c_wchar_p), ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p),
                        ("lpIDList", ctypes.c_void_p), ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
                        ("dwHotKey", ctypes.c_uint32), ("hIcon", ctypes.c_void_p), ("hProcess", ctypes.c_void_p)]
        info = _SHELLEXECUTEINFOW()
        info.cbSize = ctypes.sizeof(info)
        info.fMask = 0x0000000C                                  # SEE_MASK_INVOKEIDLIST
        info.lpVerb = "properties"
        info.lpFile = os.path.normpath(chemin)
        info.nShow = 1
        ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info))
    except Exception as e:
        log.info("Explorateur : propriétés impossibles (%s).", e)


def _existe(exe):
    import shutil
    return shutil.which(exe) is not None


class Explorateur:
    """Module « explorateur » (service "explorateur")."""

    def __init__(self, noyau):
        self.noyau = noyau
        self.fenetres = []

    def demarrer(self):
        if not self.noyau.reglage("explorateur_aura"):
            return
        self.noyau.services["explorateur"] = self

    def arreter(self):
        for f in list(self.fenetres):
            f.close()

    def ouvrir(self, dossier=None):
        f = FenetreExplorateur(self, dossier)
        self.fenetres.append(f)
        ecran = QGuiApplication.primaryScreen()
        try:
            from PySide6.QtGui import QCursor
            ecran = QGuiApplication.screenAt(QCursor.pos()) or ecran
        except Exception:
            pass
        g = ecran.availableGeometry()
        decal = 28 * (len(self.fenetres) - 1)
        f.move(g.x() + (g.width() - f.width()) // 2 + decal, g.y() + (g.height() - f.height()) // 2 + decal)
        f.show()
        f.raise_()
        f.activateWindow()
        f.vue.setFocus()
        return f

    def fenetre_fermee(self, f):
        if f in self.fenetres:
            self.fenetres.remove(f)
        f.deleteLater()
