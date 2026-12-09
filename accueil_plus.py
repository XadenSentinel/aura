# -*- coding: utf-8 -*-
"""
accueil_plus.py — Ce qui rend l'accueil « vivant » (V1.5) :
  - BureauFichiers : les vrais fichiers de ton Bureau Windows, affichés dans l'accueil (onglet « Bureau »)
  - Vivant         : météo + musique en cours, sous l'heure
  - lueur()        : le reflet de verre qui glisse très lentement sur le marbre (fond animé léger)
Tout est en lecture seule : on n'efface ni ne déplace jamais un fichier.
"""
import ctypes
import logging
import os
import time
import uuid

from PySide6.QtCore import QFileInfo, QFileSystemWatcher, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImageReader, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import QFileIconProvider

import theme

log = logging.getLogger("aura")

IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}
CACHES = {"desktop.ini", "thumbs.db"}


def _dossier_connu(guid):
    """Chemin d'un dossier Windows (Bureau, etc.), même déplacé dans OneDrive."""
    try:
        class GUID(ctypes.Structure):
            _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]
        u = uuid.UUID(guid)
        g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        chemin = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(chemin)) == 0:
            res = chemin.value
            ctypes.windll.ole32.CoTaskMemFree(chemin)
            return res
    except Exception:
        pass
    return None


def dossiers_bureau():
    perso = _dossier_connu("B4BFCC3A-DB2C-424C-B029-7FE99A87C641") \
        or os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Desktop")
    public = _dossier_connu("C4AA340D-F20F-4863-AFEF-F87EF2E6BA25") or r"C:\Users\Public\Desktop"
    return [d for d in (perso, public) if d and os.path.isdir(d)]


class BureauFichiers(QObject):
    """La liste des fichiers du Bureau, tenue à jour toute seule (Windows nous prévient d'un changement)."""
    change = Signal()

    def __init__(self):
        super().__init__()
        self.dossiers = dossiers_bureau()
        self.fichiers = []
        self._icones = {}
        self._fournisseur = None
        self.leger = False                    # mode léger : pas de miniatures de photos (icônes simples)
        self._guetteur = QFileSystemWatcher(self)
        for d in self.dossiers:
            self._guetteur.addPath(d)
        self._plus_tard = QTimer(self, singleShot=True, interval=400)
        self._plus_tard.timeout.connect(self.relire)
        self._guetteur.directoryChanged.connect(lambda _d: self._plus_tard.start())
        self.relire()

    def relire(self):
        liste = []
        for d in self.dossiers:
            try:
                for e in os.scandir(d):
                    if e.name.lower() in CACHES or e.name.startswith("~$"):
                        continue
                    try:
                        attrs = e.stat().st_file_attributes if hasattr(e.stat(), "st_file_attributes") else 0
                    except OSError:
                        attrs = 0
                    if attrs & 0x2:                                   # fichier caché
                        continue
                    nom = e.name
                    if nom.lower().endswith((".lnk", ".url")):
                        nom = nom.rsplit(".", 1)[0]
                    liste.append({"nom": nom, "chemin": e.path, "dossier": e.is_dir(),
                                  "date": e.stat().st_mtime if not e.is_dir() else 0})
            except OSError:
                pass
        liste.sort(key=lambda f: (not f["dossier"], f["nom"].lower()))
        if [f["chemin"] for f in liste] != [f["chemin"] for f in self.fichiers]:
            self._icones = {k: v for k, v in self._icones.items() if any(f["chemin"] == k[0] for f in liste)}
        self.fichiers = liste
        self.change.emit()

    def icone(self, chemin, dpr, taille):
        cle = (chemin, taille)
        if cle in self._icones:
            return self._icones[cle]
        pm = None
        px = int(taille * dpr)
        if os.path.splitext(chemin)[1].lower() in IMAGES and not self.leger:
            lecteur = QImageReader(chemin)
            lecteur.setAutoTransform(True)
            s = lecteur.size()
            if s.isValid() and s.width() > 0:
                k = px / max(s.width(), s.height())
                lecteur.setScaledSize(QSize(max(1, int(s.width() * k)), max(1, int(s.height() * k))))
            img = lecteur.read()
            if not img.isNull():
                pm = QPixmap.fromImage(img)
        if pm is None:
            if self._fournisseur is None:
                self._fournisseur = QFileIconProvider()
            ic = self._fournisseur.icon(QFileInfo(chemin))
            pm = ic.pixmap(QSize(px, px))
            if pm.isNull():
                pm = None
        self._icones[cle] = pm
        return pm


class Vivant(QObject):
    """Météo (Open-Meteo, toutes les 30 min, seulement si une ville est choisie) + musique en cours."""
    change = Signal()

    def __init__(self, noyau):
        super().__init__()
        self.noyau = noyau
        self.meteo = None
        self._dl = None
        self._pochette = None
        self._pochette_octets = None
        self._minuteur = QTimer(self, interval=30 * 60 * 1000)
        self._minuteur.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._minuteur.timeout.connect(self.lire_meteo)
        self._minuteur.start()
        s = noyau.services.get("systeme")
        if s is not None:
            s.musique_changee.connect(lambda _m: self.change.emit())
        QTimer.singleShot(3000, self.lire_meteo)

    def ville(self):
        v = (self.noyau.reglage("ville_meteo") or "").strip()
        if not v:
            volets = self.noyau.services.get("volets")
            v = ((getattr(volets, "donnees", None) or {}).get("ville") or "").strip()
        return v

    def lire_meteo(self):
        ville = self.ville()
        if not ville or not self.noyau.reglage("accueil_vivant"):
            return
        try:
            from volets import _Telechargeur
        except Exception:
            return
        if self._dl is None:
            self._dl = _Telechargeur()
            self._dl.fini.connect(self._meteo_lue)
        self._dl.lancer(ville)

    def _meteo_lue(self, d):
        if d and "erreur" not in d:
            self.meteo = d
            self.change.emit()

    @property
    def musique(self):
        s = self.noyau.services.get("systeme")
        return getattr(s, "musique", None) if s is not None else None

    def pochette(self):
        m = self.musique or {}
        octets = m.get("pochette")
        if octets != self._pochette_octets:
            self._pochette_octets, self._pochette = octets, None
            pm = QPixmap()
            if octets and pm.loadFromData(octets):
                c = min(pm.width(), pm.height())
                self._pochette = pm.copy((pm.width() - c) // 2, (pm.height() - c) // 2, c, c)
        return self._pochette

    def lecture_pause(self):
        s = self.noyau.services.get("systeme")
        if s is not None:
            s.lecture_pause()


# ------------------------------------------------------------------ fond animé : un reflet qui glisse
_tache = None


def _tache_lumiere():
    """Une tache de lumière douce, calculée UNE fois en petit (128 px) puis agrandie : presque rien à dessiner."""
    global _tache
    if _tache is None:
        _tache = QPixmap(128, 128)
        _tache.fill(Qt.GlobalColor.transparent)
        p = QPainter(_tache)
        g = QRadialGradient(QPointF(64, 64), 64)
        g.setColorAt(0.0, QColor(255, 255, 255, 255))
        g.setColorAt(0.35, QColor(255, 255, 255, 120))
        g.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(0, 0, 128, 128, g)
        p.end()
    return _tache


def rect_lueur(t, w, h):
    """Où est la lueur au temps t (secondes) : une boucle lente (~2 min), jamais deux fois pareille."""
    import math
    taille = max(w, h) * 0.9
    cx = w * (0.5 + 0.38 * math.sin(t / 19.0))
    cy = h * (0.42 + 0.30 * math.sin(t / 27.0 + 1.3))
    return QRectF(cx - taille / 2, cy - taille / 2, taille, taille)


_tache_prete = {}


def lueur(p, t, w, h, dpr=1.0):
    """Pose le reflet. La tache est agrandie UNE fois à la bonne taille (ensuite : simple copie, pas de mise à l'échelle)."""
    r = rect_lueur(t, w, h)
    cle = (int(r.width()), round(dpr, 2))
    pm = _tache_prete.get(cle)
    if pm is None:
        _tache_prete.clear()
        cote = max(1, int(r.width() * dpr * 0.5))                 # moitié de la résolution : flou de toute façon
        pm = _tache_lumiere().scaled(cote, cote, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
        _tache_prete[cle] = pm
    p.save()
    p.setOpacity(0.16 if theme.clair() else 0.075)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    p.drawPixmap(r, pm, QRectF(pm.rect()))
    p.restore()


def maintenant():
    return time.monotonic()
