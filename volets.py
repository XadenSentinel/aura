# -*- coding: utf-8 -*-
"""
volets.py — Les menus glissants d'Aura : deux volets de widgets, un à gauche, un à droite.

  • Colle la souris au bord gauche ou droit de l'écran une fraction de seconde
    → le volet glisse. Tu t'éloignes → il repart tout seul.
  • Win + W ouvre / ferme le volet de gauche (à la place des widgets de Windows).
  • En jeu ou en vidéo plein écran : les bords sont désactivés (rien ne sort en plein fight).
  • Pendant que tu traînes une fenêtre (clic gauche enfoncé) : rien ne sort non plus.

Widgets disponibles : Horloge, Météo, Calendrier, État du PC, Musique, Favoris, Notes, Minuteur.
Bouton « Modifier » en bas d'un volet : ajouter, enlever, monter / descendre, changer de côté.

Tout est rangé dans volets.json (à côté d'aura.py) : effacer ce fichier remet les volets d'origine.
Volets fermés : seul un petit coup d'œil à la position de la souris toutes les 0,15 s (~0 % CPU).
Les widgets ne se rafraîchissent QUE quand leur volet est ouvert.
"""

import calendar
import ctypes
import json
import logging
import os
import shutil
import threading
import time
import urllib.parse
import urllib.request

from PySide6.QtCore import (QEasingCurve, QObject, QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation,
                            QRectF, Qt, QTimer, Signal)
from PySide6.QtGui import QColor, QCursor, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QPlainTextEdit, QWidget

import theme
from menus import MenuMarbre
import windows_api as wa
from dock import JOURS, MOIS, FenetreDock, charger_icone
from lanceur import STYLE_MENU
from panneaux import BLANC, GRIS, GRIS_PALE, Panneau, police, stylo, texte
from tableau_de_bord import demander_texte

log = logging.getLogger("aura")
DOSSIER = os.path.dirname(os.path.abspath(__file__))
FICHIER_VOLETS = os.path.join(DOSSIER, "volets.json")

DEFAUT = {
    "gauche": ["horloge", "meteo", "calendrier", "pc"],
    "droite": ["musique", "favoris", "notes", "minuteur"],
    "ville": "",
    "notes": "",
    "favoris": [],
}


def charger_volets():
    d = json.loads(json.dumps(DEFAUT))
    try:
        with open(FICHIER_VOLETS, encoding="utf-8") as f:
            lu = json.load(f)
        for k in d:
            if k in lu and isinstance(lu[k], type(d[k])):
                d[k] = lu[k]
    except (OSError, ValueError):
        pass
    for cote in ("gauche", "droite"):
        d[cote] = [w for w in d[cote] if w in WIDGETS]
    return d


# ==========================================================================
# Les widgets. Chacun : hauteur(w), disposer(x, y, w), dessiner(p), clic(zone, pos)
# et, s'il bouge tout seul, INTERVALLE (ms) = rythme de rafraîchissement quand le volet est ouvert.
# ==========================================================================
class Widget:
    CLE = ""
    TITRE = ""
    INTERVALLE = None

    def __init__(self, volet):
        self.volet = volet
        self.r = QRectF()

    @property
    def gestion(self):
        return self.volet.gestion

    def z(self, nom):
        """Nom de zone unique dans le volet (ex. « meteo.ville »)."""
        return f"{self.CLE}.{nom}"

    def zone(self, nom, rect):
        self.volet.zones[self.z(nom)] = rect

    def hauteur(self, w):
        return 60

    def disposer(self, x, y, w):
        pass

    def dessiner(self, p):
        pass

    def clic(self, nom, pos):
        pass

    def clic_droit(self, nom, pos_globale):
        pass

    def ouvert(self):
        pass

    def ferme(self):
        pass


class Horloge(Widget):
    CLE, TITRE, INTERVALLE = "horloge", "Horloge", 5000

    def hauteur(self, w):
        return 78

    def dessiner(self, p):
        t = time.localtime()
        r = self.r
        p.setPen(BLANC)
        f = police(46)
        f.setWeight(f.Weight.Light)
        p.setFont(f)
        p.drawText(QRectF(r.left(), r.top() - 4, r.width(), 56), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   time.strftime("%H:%M", t))
        texte(p, QRectF(r.left() + 2, r.top() + 52, r.width(), 20),
              f"{JOURS[t.tm_wday].capitalize()} {t.tm_mday} {MOIS[t.tm_mon - 1]}", police(13.5), GRIS)


# --------------------------------------------------------------------------
CODES_METEO = {0: ("Ciel dégagé", "soleil"), 1: ("Plutôt dégagé", "soleil"), 2: ("Éclaircies", "eclaircie"),
               3: ("Couvert", "nuage"), 45: ("Brouillard", "brouillard"), 48: ("Brouillard givrant", "brouillard"),
               51: ("Bruine", "pluie"), 53: ("Bruine", "pluie"), 55: ("Bruine forte", "pluie"),
               56: ("Bruine verglaçante", "pluie"), 57: ("Bruine verglaçante", "pluie"),
               61: ("Pluie faible", "pluie"), 63: ("Pluie", "pluie"), 65: ("Forte pluie", "pluie"),
               66: ("Pluie verglaçante", "pluie"), 67: ("Pluie verglaçante", "pluie"),
               71: ("Neige faible", "neige"), 73: ("Neige", "neige"), 75: ("Forte neige", "neige"),
               77: ("Grésil", "neige"), 80: ("Averses", "pluie"), 81: ("Averses", "pluie"), 82: ("Grosses averses", "pluie"),
               85: ("Averses de neige", "neige"), 86: ("Averses de neige", "neige"),
               95: ("Orage", "orage"), 96: ("Orage et grêle", "orage"), 99: ("Orage et grêle", "orage")}


class _Telechargeur(QObject):
    fini = Signal(object)

    def lancer(self, ville):
        threading.Thread(target=lambda: self.fini.emit(self._lire(ville)), daemon=True).start()

    @staticmethod
    def _json(url):
        req = urllib.request.Request(url, headers={"User-Agent": "Aura-meteo"})
        with urllib.request.urlopen(req, timeout=8) as rep:
            return json.loads(rep.read().decode("utf-8"))

    def _lire(self, ville):
        try:
            g = self._json("https://geocoding-api.open-meteo.com/v1/search?count=1&language=fr&name="
                           + urllib.parse.quote(ville))
            if not g.get("results"):
                return {"erreur": f"Ville « {ville} » introuvable"}
            lieu = g["results"][0]
            m = self._json(f"https://api.open-meteo.com/v1/forecast?latitude={lieu['latitude']}"
                           f"&longitude={lieu['longitude']}&current=temperature_2m,weather_code"
                           f"&hourly=temperature_2m,weather_code&daily=temperature_2m_max,temperature_2m_min"
                           f"&forecast_days=2&timezone=auto")
            heure = time.strftime("%Y-%m-%dT%H:00")
            heures = m["hourly"]["time"]
            debut = heures.index(heure) if heure in heures else 0
            prochaines = [(heures[k][11:13] + " h", m["hourly"]["temperature_2m"][k], m["hourly"]["weather_code"][k])
                          for k in range(debut + 1, min(len(heures), debut + 13), 3)]
            return {"ville": lieu["name"], "temp": m["current"]["temperature_2m"],
                    "code": m["current"]["weather_code"], "max": m["daily"]["temperature_2m_max"][0],
                    "min": m["daily"]["temperature_2m_min"][0], "heures": prochaines, "quand": time.time()}
        except Exception as e:
            log.info("Météo : lecture impossible (%s).", e)
            return {"erreur": "Pas de connexion à la météo"}


def glyphe_meteo(p, type_, c, s):
    """Petits pictos météo dessinés au trait (même style que les icônes du dock)."""
    p.save()
    p.setPen(stylo(225, max(1.3, s * 0.07)))
    p.setBrush(Qt.BrushStyle.NoBrush)
    if type_ in ("soleil", "eclaircie"):
        sc = QPointF(c.x() - (s * 0.12 if type_ == "eclaircie" else 0), c.y() - (s * 0.1 if type_ == "eclaircie" else 0))
        rs = s * (0.2 if type_ == "soleil" else 0.16)
        p.drawEllipse(sc, rs, rs)
        import math
        for k in range(8):
            a = k * math.pi / 4
            p.drawLine(QPointF(sc.x() + math.cos(a) * rs * 1.5, sc.y() + math.sin(a) * rs * 1.5),
                       QPointF(sc.x() + math.cos(a) * rs * 2.0, sc.y() + math.sin(a) * rs * 2.0))
    if type_ in ("eclaircie", "nuage", "pluie", "neige", "orage", "brouillard"):
        chemin = QPainterPath()
        w, h = s * 0.62, s * 0.32
        x0, y0 = c.x() - w / 2 + (s * 0.08 if type_ == "eclaircie" else 0), c.y() + (s * 0.08 if type_ == "eclaircie" else -s * 0.06)
        chemin.moveTo(x0 + h * 0.5, y0 + h)
        chemin.lineTo(x0 + w - h * 0.5, y0 + h)
        chemin.arcTo(QRectF(x0 + w - h, y0 + h * 0.2, h * 0.8, h * 0.8), 270, 180)
        chemin.arcTo(QRectF(x0 + w * 0.3, y0 - h * 0.3, w * 0.5, w * 0.5), 20, 140)
        chemin.arcTo(QRectF(x0, y0 + h * 0.15, h * 0.85, h * 0.85), 90, 180)
        if type_ == "eclaircie":
            p.setBrush(theme.fond(255))
        p.drawPath(chemin)
        p.setBrush(Qt.BrushStyle.NoBrush)
        bas = y0 + h + s * 0.08
        if type_ == "pluie":
            for k in range(3):
                x = x0 + w * (0.3 + k * 0.2)
                p.drawLine(QPointF(x, bas), QPointF(x - s * 0.05, bas + s * 0.14))
        elif type_ == "neige":
            for k in range(3):
                p.drawPoint(QPointF(x0 + w * (0.3 + k * 0.2), bas + s * 0.06))
        elif type_ == "orage":
            p.drawPolyline([QPointF(c.x() + s * 0.02, bas - s * 0.02), QPointF(c.x() - s * 0.06, bas + s * 0.1),
                            QPointF(c.x() + s * 0.04, bas + s * 0.1), QPointF(c.x() - s * 0.04, bas + s * 0.22)])
        elif type_ == "brouillard":
            for k in range(2):
                p.drawLine(QPointF(x0 + w * 0.1, bas + k * s * 0.08), QPointF(x0 + w * 0.9, bas + k * s * 0.08))
    p.restore()


class Meteo(Widget):
    CLE, TITRE = "meteo", "Météo"
    VALIDITE = 30 * 60

    def __init__(self, volet):
        super().__init__(volet)
        self._dl = _Telechargeur()
        self._dl.fini.connect(self._recu)
        self._en_cours = False

    @property
    def donnees(self):
        return self.gestion.cache_meteo

    def ouvert(self):
        ville = self.gestion.donnees["ville"]
        d = self.donnees
        if ville and not self._en_cours and (d is None or d.get("_ville") != ville
                                             or time.time() - d.get("quand", 0) > self.VALIDITE):
            self._en_cours = True
            self._dl.lancer(ville)

    def _recu(self, d):
        self._en_cours = False
        d["_ville"] = self.gestion.donnees["ville"]
        if "erreur" in d:
            d["quand"] = time.time() - self.VALIDITE + 120      # on réessaie dans 2 min
        self.gestion.cache_meteo = d
        self.gestion.redisposer()

    def hauteur(self, w):
        d = self.donnees
        if not self.gestion.donnees["ville"] or d is None or "erreur" in d:
            return 54
        return 150

    def disposer(self, x, y, w):
        self.zone("ville", QRectF(x - 6, y - 6, w + 12, self.hauteur(w) + 12))

    def dessiner(self, p):
        r, d = self.r, self.donnees
        if not self.gestion.donnees["ville"]:
            texte(p, QRectF(r.left(), r.top(), r.width(), 22), "Clique pour choisir ta ville", police(14), BLANC)
            texte(p, QRectF(r.left(), r.top() + 24, r.width(), 20), "Météo gratuite, sans compte", police(12), GRIS_PALE)
            return
        if d is None or "erreur" in d:
            texte(p, QRectF(r.left(), r.top(), r.width(), 22), self.gestion.donnees["ville"], police(14, True), BLANC)
            texte(p, QRectF(r.left(), r.top() + 24, r.width(), 20),
                  "Chargement…" if d is None else d["erreur"], police(12), GRIS_PALE)
            return
        libelle, picto = CODES_METEO.get(d["code"], ("", "nuage"))
        texte(p, QRectF(r.left(), r.top(), r.width() - 70, 20), d["ville"], police(13.5, True), BLANC)
        f = police(42)
        f.setWeight(f.Weight.Light)
        texte(p, QRectF(r.left(), r.top() + 18, 140, 52), f"{round(d['temp'])}°", f, BLANC)
        texte(p, QRectF(r.left() + 110, r.top() + 26, r.width() - 170, 18), libelle, police(12.5), GRIS)
        texte(p, QRectF(r.left() + 110, r.top() + 46, r.width() - 170, 18),
              f"↑ {round(d['max'])}°   ↓ {round(d['min'])}°", police(12), GRIS_PALE)
        glyphe_meteo(p, picto, QPointF(r.right() - 32, r.top() + 42), 54)
        # prochaines heures
        hs = d.get("heures") or []
        if hs:
            cw = r.width() / len(hs)
            for k, (h, t, code) in enumerate(hs):
                cx = r.left() + cw * (k + 0.5)
                texte(p, QRectF(cx - cw / 2, r.top() + 84, cw, 16), h, police(11), GRIS_PALE, Qt.AlignmentFlag.AlignCenter)
                glyphe_meteo(p, CODES_METEO.get(code, ("", "nuage"))[1], QPointF(cx, r.top() + 112), 26)
                texte(p, QRectF(cx - cw / 2, r.top() + 128, cw, 18), f"{round(t)}°", police(12), BLANC,
                      Qt.AlignmentFlag.AlignCenter)

    def clic(self, nom, pos):
        ville = demander_texte(self.volet, "Météo", "Ta ville (ex : Lyon, Lille, Marseille) :",
                               self.gestion.donnees["ville"])
        if ville:
            self.gestion.donnees["ville"] = ville
            self.gestion.cache_meteo = None
            self.gestion.enregistrer()
            self.ouvert()
            self.gestion.redisposer()


# --------------------------------------------------------------------------
class Calendrier(Widget):
    CLE, TITRE = "calendrier", "Calendrier"

    def __init__(self, volet):
        super().__init__(volet)
        self.decalage = 0

    def ferme(self):
        self.decalage = 0

    def _mois(self):
        t = time.localtime()
        m = t.tm_year * 12 + (t.tm_mon - 1) + self.decalage
        return m // 12, m % 12 + 1

    def hauteur(self, w):
        annee, mois = self._mois()
        return 30 + 22 + len(calendar.monthcalendar(annee, mois)) * 30

    def disposer(self, x, y, w):
        self.zone("precedent", QRectF(x + w - 60, y, 28, 26))
        self.zone("suivant", QRectF(x + w - 28, y, 28, 26))
        self.zone("titre", QRectF(x, y, w - 70, 26))

    def dessiner(self, p):
        r = self.r
        annee, mois = self._mois()
        texte(p, QRectF(r.left(), r.top(), r.width() - 70, 26), f"{MOIS[mois - 1].capitalize()} {annee}",
              police(14, True), BLANC)
        for nom, sens in (("precedent", -1), ("suivant", 1)):
            zr = self.volet.zones[self.z(nom)]
            self.volet.rond(p, zr.center(), 13, self.z(nom))
            c = zr.center()
            p.setPen(stylo(200, 1.6))
            p.drawPolyline([QPointF(c.x() + 2.5 * sens * -1, c.y() - 5), QPointF(c.x() + 2.5 * sens, c.y()),
                            QPointF(c.x() + 2.5 * sens * -1, c.y() + 5)])
        cw = r.width() / 7
        for k, j in enumerate("LMMJVSD"):
            texte(p, QRectF(r.left() + k * cw, r.top() + 32, cw, 18), j, police(11, True), GRIS_PALE,
                  Qt.AlignmentFlag.AlignCenter)
        t = time.localtime()
        for li, semaine in enumerate(calendar.monthcalendar(annee, mois)):
            for k, jour in enumerate(semaine):
                if not jour:
                    continue
                c = QPointF(r.left() + (k + 0.5) * cw, r.top() + 52 + li * 30 + 15)
                aujourdhui = (jour, mois, annee) == (t.tm_mday, t.tm_mon, t.tm_year)
                if aujourdhui:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(theme.encre_douce(235))
                    p.drawEllipse(c, 13, 13)
                couleur = theme.contraire(255) if aujourdhui else (GRIS if k >= 5 else BLANC)
                texte(p, QRectF(c.x() - 15, c.y() - 10, 30, 20), str(jour), police(12.5, aujourdhui), couleur,
                      Qt.AlignmentFlag.AlignCenter)

    def clic(self, nom, pos):
        if nom == "precedent":
            self.decalage -= 1
        elif nom == "suivant":
            self.decalage += 1
        elif nom == "titre":
            self.decalage = 0
        self.gestion.redisposer()


# --------------------------------------------------------------------------
class _FILETIME(ctypes.Structure):
    _fields_ = [("bas", ctypes.c_uint32), ("haut", ctypes.c_uint32)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64)]


def _ft(f):
    return (f.haut << 32) | f.bas


class EtatPC(Widget):
    CLE, TITRE, INTERVALLE = "pc", "État du PC", 2000

    def __init__(self, volet):
        super().__init__(volet)
        self._avant = None
        self.cpu = self.ram = self.disque = None
        self.ram_txt = self.disque_txt = ""

    def ouvert(self):
        self._mesurer()

    def _mesurer(self):
        try:
            k32 = ctypes.windll.kernel32
            inactif, noyau_, user = _FILETIME(), _FILETIME(), _FILETIME()
            k32.GetSystemTimes(ctypes.byref(inactif), ctypes.byref(noyau_), ctypes.byref(user))
            maintenant = (_ft(inactif), _ft(noyau_) + _ft(user))
            if self._avant is not None:
                d_inactif, d_total = maintenant[0] - self._avant[0], maintenant[1] - self._avant[1]
                if d_total > 0:
                    self.cpu = max(0.0, min(1.0, 1 - d_inactif / d_total))
            self._avant = maintenant
            m = _MEMORYSTATUSEX()
            m.dwLength = ctypes.sizeof(m)
            k32.GlobalMemoryStatusEx(ctypes.byref(m))
            self.ram = m.dwMemoryLoad / 100
            utilise = (m.ullTotalPhys - m.ullAvailPhys) / 2 ** 30
            self.ram_txt = f"{utilise:.1f} / {m.ullTotalPhys / 2 ** 30:.0f} Go"
        except Exception:
            pass
        try:
            u = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
            self.disque = u.used / u.total
            self.disque_txt = f"{u.free / 2 ** 30:.0f} Go libres"
        except Exception:
            pass

    def hauteur(self, w):
        return 3 * 38 - 6

    def dessiner(self, p):
        r = self.r
        lignes = (("Processeur", self.cpu, f"{round(self.cpu * 100)} %" if self.cpu is not None else "…"),
                  ("Mémoire", self.ram, self.ram_txt),
                  ("Disque", self.disque, self.disque_txt))
        for k, (nom, val, detail) in enumerate(lignes):
            y = r.top() + k * 38
            texte(p, QRectF(r.left(), y, 120, 18), nom, police(12.5), BLANC)
            texte(p, QRectF(r.left() + 110, y, r.width() - 110, 18), detail, police(11.5), GRIS_PALE,
                  Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            barre = QRectF(r.left(), y + 22, r.width(), 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.encre(22))
            p.drawRoundedRect(barre, 3, 3)
            if val is not None:
                alerte = val > 0.9
                p.setBrush(QColor(255, 120, 110, 230) if alerte else theme.encre_douce(215))
                p.drawRoundedRect(QRectF(barre.left(), barre.top(), max(6.0, barre.width() * val), 6), 3, 3)


# --------------------------------------------------------------------------
class Musique(Widget):
    CLE, TITRE = "musique", "Musique"

    def __init__(self, volet):
        super().__init__(volet)
        self._pochette = None
        self._octets = None

    @property
    def m(self):
        s = self.volet.noyau.services.get("systeme")
        return s.musique if s else None

    def hauteur(self, w):
        return 76 if self.m else 22

    def disposer(self, x, y, w):
        if self.m:
            self.zone("pochette", QRectF(x, y, 76, 76))
            for k, nom in enumerate(("precedent", "lecture", "suivant")):
                self.zone(nom, QRectF(x + 90 + k * 40, y + 44, 34, 34))

    def dessiner(self, p):
        r, m = self.r, self.m
        if not m:
            texte(p, QRectF(r.left(), r.top(), r.width(), 22), "Rien en lecture", police(13), GRIS_PALE)
            return
        octets = m.get("pochette")
        if octets != self._octets:
            self._octets, self._pochette = octets, None
            pm = QPixmap()
            if octets and pm.loadFromData(octets):
                c = min(pm.width(), pm.height())
                self._pochette = pm.copy((pm.width() - c) // 2, (pm.height() - c) // 2, c, c)
        poch = QRectF(r.left(), r.top(), 76, 76)
        forme = QPainterPath()
        forme.addRoundedRect(poch, 12, 12)
        p.save()
        p.setClipPath(forme)
        if self._pochette is not None:
            p.drawPixmap(poch, self._pochette, QRectF(self._pochette.rect()))
        else:
            p.fillPath(forme, QColor(50, 52, 64))
            FenetreDock._glyphe_note(p, poch.center(), 32)
        p.restore()
        tx = poch.right() + 14
        texte(p, QRectF(tx, r.top() + 2, r.right() - tx, 20), m["titre"], police(14, True), BLANC)
        texte(p, QRectF(tx, r.top() + 22, r.right() - tx, 18), m.get("artiste") or "", police(12.5), GRIS)
        for nom in ("precedent", "lecture", "suivant"):
            zr = self.volet.zones[self.z(nom)]
            self.volet.rond(p, zr.center(), 17, self.z(nom))
            FenetreDock._glyphe_lecteur(p, nom, zr.center(), 17 if nom == "lecture" else 12, bool(m["en_lecture"]))

    def clic(self, nom, pos):
        s = self.volet.noyau.services.get("systeme")
        if s is None:
            return
        if nom == "lecture":
            s.lecture_pause()
        elif nom == "suivant":
            s.suivant()
        elif nom == "precedent":
            s.precedent()
        elif nom == "pochette":
            dock = self.volet.noyau.services.get("dock")
            if dock is not None:
                dock.ouvrir_source_musique()


# --------------------------------------------------------------------------
class Favoris(Widget):
    CLE, TITRE = "favoris", "Favoris"
    ICONE, CASE = 40, 66

    def _par_ligne(self, w):
        return max(1, int(w // self.CASE))

    def hauteur(self, w):
        n = len(self.gestion.donnees["favoris"])
        if not n:
            return 40
        return -(-n // self._par_ligne(w)) * 72

    def disposer(self, x, y, w):
        pl = self._par_ligne(w)
        x0 = x + (w - pl * self.CASE) / 2
        for k, _a in enumerate(self.gestion.donnees["favoris"]):
            self.zone(f"app{k}", QRectF(x0 + (k % pl) * self.CASE, y + (k // pl) * 72, self.CASE, 70))

    def dessiner(self, p):
        r = self.r
        favs = self.gestion.donnees["favoris"]
        if not favs:
            texte(p, QRectF(r.left(), r.top(), r.width(), 18), "Aucun favori pour l'instant", police(13), GRIS)
            texte(p, QRectF(r.left(), r.top() + 20, r.width(), 18),
                  "Tableau de bord → clic droit sur une appli", police(11.5), GRIS_PALE)
            return
        dpr = self.volet.devicePixelRatioF()
        fm = QFontMetricsF(police(11))
        for k, a in enumerate(favs):
            zr = self.volet.zones[self.z(f"app{k}")]
            if self.volet._survol == self.z(f"app{k}"):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.encre(22))
                p.drawRoundedRect(zr, 12, 12)
            source = a.get("icone") or (a.get("cible") if a.get("cible") and os.path.isfile(a["cible"]) else a.get("chemin"))
            ic = charger_icone(source, a["nom"], int(self.ICONE * dpr))
            p.drawPixmap(QRectF(zr.center().x() - self.ICONE / 2, zr.top() + 6, self.ICONE, self.ICONE), ic,
                         QRectF(ic.rect()))
            p.setFont(police(11))
            p.setPen(theme.encre_douce(200))
            p.drawText(QRectF(zr.left() + 2, zr.top() + 50, zr.width() - 4, 16), Qt.AlignmentFlag.AlignCenter,
                       fm.elidedText(a["nom"], Qt.TextElideMode.ElideRight, zr.width() - 4))

    def clic(self, nom, pos):
        if not nom.startswith("app"):
            return
        a = self.gestion.donnees["favoris"][int(nom[3:])]
        self.volet.fermer()
        if a.get("steam") and not a.get("chemin"):
            os.startfile(f"steam://rungameid/{a['steam']}")
        elif a.get("id"):
            wa.lancer("explorer.exe", ["shell:AppsFolder\\" + a["id"]])
        else:
            wa.lancer(a.get("chemin") or a.get("cible"))

    def clic_droit(self, nom, pos_globale):
        if not nom.startswith("app"):
            return
        k = int(nom[3:])
        menu = MenuMarbre(self.volet)
        menu.setStyleSheet(STYLE_MENU)
        gauche = menu.addAction("Décaler à gauche") if k > 0 else None
        droite = menu.addAction("Décaler à droite") if k < len(self.gestion.donnees["favoris"]) - 1 else None
        retirer = menu.addAction("Retirer des favoris")
        choix = menu.exec(pos_globale)
        favs = self.gestion.donnees["favoris"]
        if choix is None:
            return
        if choix is retirer:
            favs.pop(k)
        elif choix is gauche:
            favs[k - 1], favs[k] = favs[k], favs[k - 1]
        elif choix is droite:
            favs[k + 1], favs[k] = favs[k], favs[k + 1]
        self.gestion.enregistrer()
        self.gestion.redisposer()


# --------------------------------------------------------------------------
STYLE_NOTES = theme.qss("""
QPlainTextEdit { background: rgba(255,255,255,10); border: 1px solid rgba(255,255,255,18); border-radius: 12px;
                 color: #F0F0F3; padding: 6px; font-size: 10.5pt; selection-background-color: rgba(255,255,255,60); }
QPlainTextEdit:focus { border: 1px solid rgba(255,255,255,40); }
QScrollBar:vertical { background: transparent; width: 4px; margin: 4px 2px; }
QScrollBar::handle:vertical { background: rgba(255,255,255,45); border-radius: 2px; min-height: 20px; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: none; height: 0; }
""")


class Notes(Widget):
    CLE, TITRE = "notes", "Notes"

    def __init__(self, volet):
        super().__init__(volet)
        self.edit = QPlainTextEdit(volet)
        self.edit.setStyleSheet(STYLE_NOTES)
        self.edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.edit.setPlaceholderText("Note un truc ici… (enregistré tout seul)")
        self.edit.setPlainText(self.gestion.donnees["notes"])
        self.edit.hide()
        self._minuteur = QTimer(self.edit, singleShot=True, interval=800)
        self._minuteur.timeout.connect(self._sauver)
        self.edit.textChanged.connect(self._minuteur.start)

    def _sauver(self):
        self.gestion.donnees["notes"] = self.edit.toPlainText()
        self.gestion.enregistrer()

    def hauteur(self, w):
        return 150

    def disposer(self, x, y, w):
        self.edit.setGeometry(int(x - 4), int(y), int(w + 8), 150)
        m = self.volet.MARGE
        self.edit.setVisible(y >= m and y + 150 <= self.volet.height() - m)

    def retirer(self):
        self._sauver()
        self.edit.hide()
        self.edit.deleteLater()


# --------------------------------------------------------------------------
class Minuteur(Widget):
    CLE, TITRE = "minuteur", "Minuteur"
    PRESETS = (5, 10, 15, 25, 45)

    def __init__(self, volet):
        super().__init__(volet)

    @property
    def g(self):
        return self.gestion.minuteur

    def hauteur(self, w):
        return 96

    def disposer(self, x, y, w):
        bw = (w - 8 * (len(self.PRESETS) - 1)) / len(self.PRESETS)
        for k, mn in enumerate(self.PRESETS):
            self.zone(f"p{mn}", QRectF(x + k * (bw + 8), y + 62, bw, 30))
        self.zone("lecture", QRectF(x + w - 84, y + 6, 38, 38))
        self.zone("zero", QRectF(x + w - 40, y + 6, 38, 38))

    def dessiner(self, p):
        r = self.r
        reste = self.g.reste()
        mn, s = divmod(int(round(reste)), 60)
        f = police(40)
        f.setWeight(f.Weight.Light)
        texte(p, QRectF(r.left(), r.top(), 160, 50), f"{mn:02d}:{s:02d}", f,
              BLANC if self.g.total else GRIS_PALE)
        # barre de progression
        if self.g.total:
            barre = QRectF(r.left(), r.top() + 50, r.width() - 96, 3)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.encre(22))
            p.drawRoundedRect(barre, 1.5, 1.5)
            p.setBrush(theme.encre_douce(200))
            p.drawRoundedRect(QRectF(barre.left(), barre.top(), barre.width() * (reste / self.g.total), 3), 1.5, 1.5)
        for nom in ("lecture", "zero"):
            zr = self.volet.zones[self.z(nom)]
            self.volet.carte(p, zr, self.z(nom), rayon=19)
            c = zr.center()
            p.setPen(stylo(220, 1.8))
            if nom == "lecture":
                if self.g.en_marche:
                    p.drawLine(QPointF(c.x() - 4, c.y() - 7), QPointF(c.x() - 4, c.y() + 7))
                    p.drawLine(QPointF(c.x() + 4, c.y() - 7), QPointF(c.x() + 4, c.y() + 7))
                else:
                    tri = QPainterPath()
                    tri.moveTo(c.x() - 4, c.y() - 7)
                    tri.lineTo(c.x() + 7, c.y())
                    tri.lineTo(c.x() - 4, c.y() + 7)
                    tri.closeSubpath()
                    p.setBrush(theme.encre_douce(220))
                    p.drawPath(tri)
                    p.setBrush(Qt.BrushStyle.NoBrush)
            else:
                p.drawArc(QRectF(c.x() - 7, c.y() - 7, 14, 14), 100 * 16, 290 * 16)
                p.drawLine(QPointF(c.x() - 2, c.y() - 9), QPointF(c.x() + 1, c.y() - 6.5))
        for mn in self.PRESETS:
            zr = self.volet.zones[self.z(f"p{mn}")]
            self.volet.carte(p, zr, self.z(f"p{mn}"), rayon=15)
            texte(p, zr, f"{mn} min", police(12), BLANC, Qt.AlignmentFlag.AlignCenter)

    def clic(self, nom, pos):
        if nom.startswith("p"):
            self.g.regler(int(nom[1:]) * 60)
        elif nom == "lecture":
            self.g.basculer()
        elif nom == "zero":
            self.g.regler(0)
        self.volet.update()


class _Minuteur(QObject):
    """Le décompte vit ici (pas dans le widget) : il continue volet fermé."""

    def __init__(self, gestion):
        super().__init__()
        self.gestion = gestion
        self.total = 0
        self._fin = None
        self._reste_pause = 0
        self.en_marche = False
        self._tic = QTimer(self, interval=1000)
        self._tic.timeout.connect(self._verifier)

    def reste(self):
        if self.en_marche:
            return max(0.0, self._fin - time.monotonic())
        return self._reste_pause

    def regler(self, secondes):
        self.total = secondes
        self._reste_pause = secondes
        self.en_marche = False
        self._tic.stop()
        if secondes:
            self.basculer()

    def basculer(self):
        if not self.total:
            return
        if self.en_marche:
            self._reste_pause = self.reste()
            self.en_marche = False
            self._tic.stop()
        else:
            self._fin = time.monotonic() + (self._reste_pause or self.total)
            self.en_marche = True
            self._tic.start()

    def _verifier(self):
        if self.reste() <= 0:
            self.en_marche = False
            self._tic.stop()
            self._reste_pause = 0
            self.total = 0
            self.gestion.sonner()
        self.gestion.rafraichir_si_visible("minuteur")


WIDGETS = {c.CLE: c for c in (Horloge, Meteo, Calendrier, EtatPC, Musique, Favoris, Notes, Minuteur)}


# ==========================================================================
# Un volet (gauche ou droite)
# ==========================================================================
class Volet(Panneau):
    LARGEUR = 340
    PAD = 18
    TITRE_W = 26          # hauteur du petit titre au-dessus de chaque widget
    ECART = 12

    def __init__(self, gestion, cote):
        super().__init__(gestion.noyau, f"Aura — Volet {cote}")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.gestion = gestion
        self.cote = cote
        self.widgets = []
        self.edition = False
        self.par_clavier = False
        self._souris_entree = False
        self._ecran = None
        self._defil = 0.0
        self._contenu_h = 0.0
        self._titres = {}
        self.reconstruire()

    # --- widgets
    def reconstruire(self):
        anciens = {w.CLE: w for w in self.widgets}
        voulus = self.gestion.donnees[self.cote]
        self.widgets = [anciens.pop(c) if c in anciens else WIDGETS[c](self) for c in voulus]
        for w in anciens.values():
            if hasattr(w, "retirer"):
                w.retirer()
        if self.isVisible():
            for w in self.widgets:
                w.ouvert()
            self.redisposer()

    def widget(self, cle):
        return next((w for w in self.widgets if w.CLE == cle), None)

    # --- géométrie : la plaque prend sa hauteur, centrée verticalement sur l'écran
    def disposer(self, x, y, w):
        y0 = y
        y -= self._defil
        self._titres = {}
        for wd in self.widgets:
            self._titres[wd.CLE] = QRectF(x, y, w, self.TITRE_W - 6)
            if self.edition:
                for k, nom in enumerate(("cote", "bas", "haut", "retirer")):
                    self.zones[f"ed.{nom}.{wd.CLE}"] = QRectF(x + w - 24 - k * 28, y - 3, 24, 24)
            y += self.TITRE_W
            h = wd.hauteur(w)
            wd.r = QRectF(x, y, w, h)
            wd.disposer(x, y, w)
            y += h + self.PAD + self.ECART
        y -= self.ECART
        self.zones["modifier"] = QRectF(x + (w - 120) / 2, y - 6, 120, 30)
        if self.edition:
            self.zones["ajouter"] = QRectF(x, y - 6, (w - 10) / 2, 30)
            self.zones["modifier"] = QRectF(x + (w + 10) / 2, y - 6, (w - 10) / 2, 30)
        y += 30
        self._contenu_h = y + self._defil - y0
        return self._contenu_h

    def redisposer(self):
        if not self.isVisible():
            return
        self.zones = {}
        m, pad = self.MARGE, self.PAD
        geo = self._ecran.availableGeometry() if self._ecran else self.screen().availableGeometry()
        hmax = geo.height() - 24
        h = self.disposer(m + pad, m + pad, self.LARGEUR - 2 * pad)
        total = min(hmax, int(h + 2 * pad + 2 * m))
        defil_max = max(0.0, h + 2 * pad + 2 * m - hmax)
        if self._defil > defil_max:
            self._defil = defil_max
            self.zones = {}
            self.disposer(m + pad, m + pad, self.LARGEUR - 2 * pad)
        y = geo.y() + (geo.height() - total) // 2
        if (self.height(), self.y()) != (total, y) and not self._anim_en_cours():
            self.setGeometry(self.x(), y, self.width(), total)
        elif self.height() != total:
            self.resize(self.width(), total)
        self.update()

    def _anim_en_cours(self):
        return self._anim is not None and self._anim.state() == QParallelAnimationGroup.State.Running

    def _x_ouvert(self, geo):
        if self.cote == "gauche":
            return geo.x() + 10 - self.MARGE
        return geo.x() + geo.width() - 10 - self.width() + self.MARGE

    def _x_ferme(self, geo):
        return geo.x() - self.width() if self.cote == "gauche" else geo.x() + geo.width()

    # --- ouverture / fermeture : glisse depuis le bord
    def ouvrir(self, ecran, par_clavier=False):
        if self.isVisible() and not self._ferme_en_cours:
            return
        self._ecran = ecran
        self.par_clavier = par_clavier
        self._souris_entree = False
        self._ferme_en_cours = False
        self.edition = False
        self._defil = 0.0
        geo = ecran.availableGeometry()
        for w in self.widgets:
            w.ouvert()
        self.zones = {}
        h = self.disposer(self.MARGE + self.PAD, self.MARGE + self.PAD, self.LARGEUR - 2 * self.PAD)
        total = min(geo.height() - 24, int(h + 2 * self.PAD + 2 * self.MARGE))
        y = geo.y() + (geo.height() - total) // 2
        self.setGeometry(self._x_ferme(geo), y, self.width(), total)
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        if par_clavier:
            self.activateWindow()
            wa.activer(int(self.winId()))
        self.redisposer()
        self._animer(QPoint(self._x_ouvert(geo), y), 1.0)
        self.gestion.volet_ouvert(self)

    def fermer(self):
        if not self.isVisible() or self._ferme_en_cours:
            return
        self._ferme_en_cours = True
        geo = (self._ecran or self.screen()).availableGeometry()
        self._animer(QPoint(self._x_ferme(geo), self.y()), 0.0, a_la_fin=self._fin_fermeture)

    def apres_fermeture(self):
        self.edition = False
        for w in self.widgets:
            w.ferme()
        self.gestion.volet_ferme(self)

    def _animer(self, position, opacite, a_la_fin=None):
        if self._anim is not None:
            self._anim.stop()
        groupe = QParallelAnimationGroup(self)
        for prop, fin, duree in ((b"pos", position, 260 if opacite else 200),
                                 (b"windowOpacity", opacite, 180 if opacite else 200)):
            anim = QPropertyAnimation(self, prop)
            anim.setDuration(duree)
            anim.setEndValue(fin)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic if opacite else QEasingCurve.Type.InCubic)
            groupe.addAnimation(anim)
        if a_la_fin:
            groupe.finished.connect(a_la_fin)
        groupe.start()
        self._anim = groupe

    def _verifier_perte_focus(self):
        if self.edition or QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None:
            return
        if self.par_clavier:
            super()._verifier_perte_focus()

    # --- souris
    def mousePressEvent(self, event):
        if not self.isActiveWindow():
            self.activateWindow()          # pour pouvoir taper dans les notes
        if event.button() == Qt.MouseButton.RightButton:
            z = self._zone_sous(event.position())
            if z and "." in z and not z.startswith(("ed.", "titre.")):
                cle, nom = z.split(".", 1)
                w = self.widget(cle)
                if w is not None:
                    w.clic_droit(nom, event.globalPosition().toPoint())
            return
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        avant = self._defil
        self._defil = max(0.0, self._defil - event.angleDelta().y() * 0.8)
        if self._defil != avant:
            self.redisposer()

    def clic(self, zone, pos):
        if zone == "modifier":
            self.edition = not self.edition
            self.redisposer()
            return
        if zone == "ajouter":
            self._menu_ajouter()
            return
        if zone.startswith("ed."):
            _ed, action, cle = zone.split(".")
            self.gestion.editer(self.cote, cle, action)
            return
        if zone.startswith("titre."):
            return
        cle, nom = zone.split(".", 1)
        w = self.widget(cle)
        if w is not None:
            w.clic(nom, pos)

    def _menu_ajouter(self):
        menu = MenuMarbre(self)
        menu.setStyleSheet(STYLE_MENU)
        presents = set(self.gestion.donnees["gauche"]) | set(self.gestion.donnees["droite"])
        actions = {}
        for cle, classe in WIDGETS.items():
            if cle not in presents:
                actions[menu.addAction(classe.TITRE)] = cle
        if not actions:
            menu.addAction("Tous les widgets sont déjà là").setEnabled(False)
        r = self.zones["ajouter"]
        choix = menu.exec(self.mapToGlobal(QPoint(int(r.left()), int(r.bottom()) + 4)))
        if choix in actions:
            self.gestion.donnees[self.cote].append(actions[choix])
            self.gestion.enregistrer()
            self.reconstruire()

    # --- dessin
    def dessiner(self, p):
        m = self.MARGE
        p.save()
        p.setClipRect(QRectF(m, m + 2, self.width() - 2 * m, self.height() - 2 * m - 4))
        for wd in self.widgets:
            zt = self._titres.get(wd.CLE)
            if zt is None:
                continue
            texte(p, zt, wd.TITRE.upper(), police(10.5, True), GRIS_PALE)
            if self.edition:
                self._dessiner_boutons_edition(p, wd.CLE)
            p.save()
            wd.dessiner(p)
            p.restore()
            # fin trait de séparation
            y = wd.r.bottom() + (self.PAD + self.ECART) / 2
            if wd is not self.widgets[-1]:
                p.setPen(QPen(theme.encre(18), 1.0))
                p.drawLine(QPointF(wd.r.left(), y), QPointF(wd.r.right(), y))
        for nom, libelle in (("ajouter", "+  Ajouter"), ("modifier", "Terminé" if self.edition else "Modifier")):
            r = self.zones.get(nom)
            if r is not None:
                self.carte(p, r, nom, rayon=15)
                texte(p, r, libelle, police(12), BLANC if self._survol == nom else GRIS, Qt.AlignmentFlag.AlignCenter)
        p.restore()

    def _dessiner_boutons_edition(self, p, cle):
        for action in ("cote", "bas", "haut", "retirer"):
            r = self.zones[f"ed.{action}.{cle}"]
            nom = f"ed.{action}.{cle}"
            p.setPen(Qt.PenStyle.NoPen)
            fond = 40 if self._survol == nom else 20
            p.setBrush(QColor(255, 90, 80, 200) if action == "retirer" and self._survol == nom
                       else theme.encre(fond))
            p.drawEllipse(r.center(), 11, 11)
            c = r.center()
            p.setPen(stylo(230, 1.6))
            if action == "retirer":
                p.drawLine(QPointF(c.x() - 4.5, c.y()), QPointF(c.x() + 4.5, c.y()))
            elif action in ("haut", "bas"):
                s = -1 if action == "haut" else 1
                p.drawPolyline([QPointF(c.x() - 4.5, c.y() - 2 * s), QPointF(c.x(), c.y() + 2.5 * s),
                                QPointF(c.x() + 4.5, c.y() - 2 * s)])
            else:                                   # changer de côté : ⇄
                p.drawLine(QPointF(c.x() - 5, c.y() - 2.5), QPointF(c.x() + 5, c.y() - 2.5))
                p.drawLine(QPointF(c.x() + 2.5, c.y() - 5), QPointF(c.x() + 5, c.y() - 2.5))
                p.drawLine(QPointF(c.x() - 5, c.y() + 2.5), QPointF(c.x() + 5, c.y() + 2.5))
                p.drawLine(QPointF(c.x() - 2.5, c.y() + 5), QPointF(c.x() - 5, c.y() + 2.5))


# ==========================================================================
# Le module : surveille les bords de l'écran et gère les deux volets
# ==========================================================================
class Volets(QObject):
    DELAI_BORD = 280          # ms à rester collé au bord avant que ça sorte
    DELAI_SORTIE = 550        # ms hors du volet avant qu'il reparte
    MARGE_SORTIE = 40         # px de tolérance autour du volet

    def __init__(self, noyau):
        super().__init__()
        self.noyau = noyau
        self.donnees = charger_volets()
        self.cache_meteo = None
        self.minuteur = _Minuteur(self)
        self.volets = {}
        self._bord = None                  # (côté, écran, depuis quand)
        self._dehors_depuis = None
        self._ouvert = None
        self._minuteur_bord = QTimer(self, interval=250 if noyau.reglage("mode_leger") else 150)
        self._minuteur_bord.setTimerType(Qt.TimerType.CoarseTimer)
        self._minuteur_bord.timeout.connect(self._surveiller)
        self._minuteur_widgets = QTimer(self, interval=1000)
        self._minuteur_widgets.timeout.connect(self._rafraichir_widgets)
        self._tic = 0
        self._sauvegarde = QTimer(self, singleShot=True, interval=400)
        self._sauvegarde.timeout.connect(self._ecrire)

    # --- module
    def demarrer(self):
        self.noyau.services["volets"] = self
        self.volets = {c: Volet(self, c) for c in ("gauche", "droite")}
        s = self.noyau.services.get("systeme")
        if s is not None:
            s.musique_changee.connect(lambda _m: self.rafraichir_si_visible("musique", redisposer=True))
        self._minuteur_bord.start()
        self.noyau.plein_ecran_change.connect(self._plein_ecran)

    def _plein_ecran(self, ecran):
        """En jeu / vidéo plein écran : on arrête complètement de surveiller les bords."""
        if ecran is not None:
            self._minuteur_bord.stop()
            for v in self.volets.values():
                v.fermer()
        else:
            self._minuteur_bord.start()

    def arreter(self):
        self._minuteur_bord.stop()
        self._ecrire()
        self.noyau.services.pop("volets", None)
        for v in self.volets.values():
            v.close()

    # --- données
    def enregistrer(self):
        self._sauvegarde.start()

    def _ecrire(self):
        try:
            with open(FICHIER_VOLETS, "w", encoding="utf-8") as f:
                json.dump(self.donnees, f, indent=2, ensure_ascii=False)
        except OSError as e:
            log.warning("Volets : impossible d'enregistrer volets.json (%s).", e)

    def ajouter_favori(self, appli):
        cles = ("nom", "chemin", "cible", "args", "id", "steam", "icone")
        fav = {k: appli.get(k) for k in cles if appli.get(k)}
        if not any(f["nom"] == fav["nom"] for f in self.donnees["favoris"]):
            self.donnees["favoris"].append(fav)
            self.enregistrer()
        if "favoris" not in self.donnees["gauche"] and "favoris" not in self.donnees["droite"]:
            self.donnees["droite"].insert(0, "favoris")
            self.enregistrer()
            self.volets["droite"].reconstruire()
        self.redisposer()

    def editer(self, cote, cle, action):
        liste = self.donnees[cote]
        k = liste.index(cle)
        if action == "retirer":
            liste.pop(k)
        elif action == "haut" and k > 0:
            liste[k - 1], liste[k] = liste[k], liste[k - 1]
        elif action == "bas" and k < len(liste) - 1:
            liste[k + 1], liste[k] = liste[k], liste[k + 1]
        elif action == "cote":
            liste.pop(k)
            autre = "droite" if cote == "gauche" else "gauche"
            self.donnees[autre].append(cle)
            self.volets[autre].reconstruire()
        self.enregistrer()
        self.volets[cote].reconstruire()

    def sonner(self):
        """Fin du minuteur : 3 « ting » et le volet qui contient le minuteur sort."""
        chemin = os.path.join(DOSSIER, "ting.wav")
        try:
            import winsound
            for k in range(3):
                QTimer.singleShot(k * 700, lambda: winsound.PlaySound(
                    chemin, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT))
        except Exception:
            pass
        if not self.noyau.plein_ecran:
            for cote, v in self.volets.items():
                if v.widget("minuteur") is not None and not v.isVisible():
                    ecran = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
                    v.ouvrir(ecran)
                    break

    def redisposer(self):
        for v in self.volets.values():
            v.redisposer()

    def rafraichir_si_visible(self, cle, redisposer=False):
        for v in self.volets.values():
            if v.isVisible() and v.widget(cle) is not None:
                v.redisposer() if redisposer else v.update()

    # --- ouverture
    def basculer(self, cote="gauche"):
        """Win + W : ouvre / ferme le volet sur l'écran de la souris."""
        v = self.volets.get(cote)
        if v is None:
            return
        if v.isVisible() and not v._ferme_en_cours:
            v.fermer()
            return
        ecran = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        v.ouvrir(ecran, par_clavier=True)

    def volet_ouvert(self, v):
        self._ouvert = v
        self._dehors_depuis = None
        self._minuteur_widgets.start()
        self._minuteur_bord.setInterval(100)

    def volet_ferme(self, v):
        if self._ouvert is v:
            self._ouvert = None
        if not any(x.isVisible() and not x._ferme_en_cours for x in self.volets.values()):
            self._minuteur_widgets.stop()
            self._minuteur_bord.setInterval(250 if self.noyau.reglage("mode_leger") else 150)

    def _rafraichir_widgets(self):
        self._tic += 1
        for v in self.volets.values():
            if not v.isVisible():
                continue
            change = False
            for w in v.widgets:
                if w.INTERVALLE and (self._tic * 1000) % w.INTERVALLE == 0:
                    if isinstance(w, EtatPC):
                        w._mesurer()
                    change = True
            if change:
                v.update()

    # --- la surveillance des bords (~7 coups d'œil par seconde, rien d'autre)
    def _surveiller(self):
        pos = QCursor.pos()
        ouvert = self._ouvert if self._ouvert is not None and self._ouvert.isVisible() else None
        if ouvert is not None:
            self._surveiller_sortie(ouvert, pos)
            return
        if self.noyau.plein_ecran or self.noyau.reglage("volets_bords") is False:
            self._bord = None
            return
        ecran = QGuiApplication.screenAt(pos)
        if ecran is None:
            self._bord = None
            return
        geo = ecran.geometry()
        cote = None
        dans_la_hauteur = geo.y() + geo.height() * 0.12 < pos.y() < geo.y() + geo.height() * 0.88
        if dans_la_hauteur and pos.x() <= geo.x() and QGuiApplication.screenAt(QPoint(pos.x() - 4, pos.y())) is None:
            cote = "gauche"
        elif dans_la_hauteur and pos.x() >= geo.x() + geo.width() - 1 \
                and QGuiApplication.screenAt(QPoint(pos.x() + 4, pos.y())) is None:
            cote = "droite"
        if cote is None or self._bouton_souris_enfonce():
            self._bord = None
            return
        maintenant = time.monotonic()
        if self._bord is None or self._bord[0] != cote or self._bord[1] is not ecran:
            self._bord = (cote, ecran, maintenant)
            return
        delai = self.noyau.reglage("volets_delai_ms") or self.DELAI_BORD
        if (maintenant - self._bord[2]) * 1000 >= delai:
            self._bord = None
            v = self.volets[cote]
            for autre in self.volets.values():
                if autre is not v and autre.isVisible():
                    autre.fermer()
            v.ouvrir(ecran)

    def _surveiller_sortie(self, v, pos):
        if v._ferme_en_cours:
            return
        zone = v.geometry().adjusted(v.MARGE - self.MARGE_SORTIE, v.MARGE - self.MARGE_SORTIE,
                                     -v.MARGE + self.MARGE_SORTIE, -v.MARGE + self.MARGE_SORTIE)
        if zone.contains(pos):
            v._souris_entree = True
            self._dehors_depuis = None
            return
        if v.edition or v.par_clavier and not v._souris_entree:
            return
        if QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None:
            self._dehors_depuis = None
            return
        if self._dehors_depuis is None:
            self._dehors_depuis = time.monotonic()
        elif (time.monotonic() - self._dehors_depuis) * 1000 > self.DELAI_SORTIE:
            self._dehors_depuis = None
            v.fermer()

    @staticmethod
    def _bouton_souris_enfonce():
        """Clic gauche enfoncé = tu traînes une fenêtre vers le bord (ancrage Windows) : on ne sort pas."""
        try:
            return bool(wa.user32.GetAsyncKeyState(0x01) & 0x8000)
        except Exception:
            return False
