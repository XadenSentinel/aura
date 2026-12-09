# -*- coding: utf-8 -*-
"""
dock.py — Le dock « liquid glass » d'Aura.

Comment il est construit (2 fenêtres superposées, invisibles pour Windows) :

  ┌──────────── FenetreDock (calque du dessus, transparente) ─────────────┐
  │   bulle du nom, icônes qui grossissent / sautent, reflets, bordure,   │
  │   ombre, petits points... C'est elle qui reçoit la souris.            │
  └───────────────────────────────────────────────────────────────────────┘
        ┌─────── FenetreVerre (juste en dessous, pile la forme du dock) ──┐
        │   ne dessine rien : elle demande juste à Windows de FLOUTER     │
        │   ce qu'il y a derrière (effet acrylic de Windows 11).          │
        └─────────────────────────────────────────────────────────────────┘

Les animations utilisent de vrais « ressorts » (comme iOS) : chaque valeur
(taille, hauteur, transparence...) est tirée vers sa cible avec un léger
rebond. Le minuteur d'animation ne tourne QUE pendant qu'une animation est
en cours : quand tu ne touches pas au dock, il ne consomme rien.
"""

import math
import os
import time

from PySide6.QtCore import (QElapsedTimer, QFileInfo, QPoint, QPointF, QPropertyAnimation, QRect,
                            QRectF, QSize, Qt, QTimer)
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QIcon,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QRadialGradient, QRegion)
from PySide6.QtWidgets import QFileIconProvider, QMenu, QWidget

import theme
from menus import MenuMarbre
import windows_api as wa


# ==========================================================================
# Ressort : le cœur des animations « à la iOS »
# ==========================================================================
class Ressort:
    """Une valeur qui rejoint sa cible comme un ressort (avec ou sans rebond)."""

    def __init__(self, valeur=0.0, raideur=380.0, amortissement=24.0, precision=0.001):
        self.valeur = float(valeur)
        self.cible = float(valeur)
        self.vitesse = 0.0
        self.k = raideur
        self.c = amortissement
        self.precision = precision

    def fixer(self, v):
        self.valeur = self.cible = float(v)
        self.vitesse = 0.0

    def au_repos(self):
        return self.valeur == self.cible and self.vitesse == 0.0

    def avancer(self, dt):
        """Fait avancer le temps de dt secondes. Renvoie True si ça bouge encore."""
        if self.au_repos():
            return False
        pas = max(1, int(dt * 240) + 1)      # petits pas = calcul stable
        h = dt / pas
        for _ in range(pas):
            acceleration = -self.k * (self.valeur - self.cible) - self.c * self.vitesse
            self.vitesse += acceleration * h
            self.valeur += self.vitesse * h
        if abs(self.valeur - self.cible) < self.precision and abs(self.vitesse) < self.precision * 8:
            self.fixer(self.cible)
            return False
        return True


# Réglages des ressorts (raideur, amortissement) : moins d'amortissement = plus de rebond
RESSORT_SURVOL = (380.0, 23.0)     # grossissement : léger rebond iOS
RESSORT_APPUI = (650.0, 22.0)      # clic : s'enfonce puis rebondit
RESSORT_DOUX = (220.0, 29.7)       # fondus : sans rebond
RESSORT_PLACE = (260.0, 32.0)      # déplacements / largeur : glissé fluide


def ressort(preset, valeur=0.0, precision=0.001):
    return Ressort(valeur, preset[0], preset[1], precision)


# ==========================================================================
# Icônes en haute définition
# ==========================================================================
_fournisseur_icones = None
_cache_icones = {}


def _icone_de_secours(nom, taille):
    """Si on ne trouve aucune icône : un joli carré arrondi avec l'initiale."""
    pm = QPixmap(taille, taille)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    teinte = (sum(ord(c) for c in nom) * 37) % 360
    grad = QLinearGradient(0, 0, 0, taille)
    grad.setColorAt(0, QColor.fromHsv(teinte, 140, 235))
    grad.setColorAt(1, QColor.fromHsv(teinte, 200, 170))
    p.setBrush(grad)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(0, 0, taille, taille), taille * 0.23, taille * 0.23)
    f = QFont("Segoe UI")
    f.setPixelSize(int(taille * 0.5))
    f.setBold(True)
    p.setFont(f)
    p.setPen(theme.encre(255))
    p.drawText(QRectF(0, 0, taille, taille), Qt.AlignmentFlag.AlignCenter, (nom or "?")[0].upper())
    p.end()
    return pm


def charger_icone(chemin, nom, taille_px):
    """
    Récupère la plus grande icône dispo (jusqu'à 256 px) et la réduit
    proprement à la taille voulue → jamais floue.
    """
    global _fournisseur_icones
    cle = (chemin or "", "" if chemin else nom, taille_px)
    if cle in _cache_icones:
        return _cache_icones[cle]

    pm = QPixmap()
    try:
        ext = os.path.splitext(chemin or "")[1].lower()
        if chemin and ext in (".ico", ".png", ".jpg", ".jpeg", ".svg"):
            icone = QIcon(chemin)
        elif chemin:
            if _fournisseur_icones is None:
                _fournisseur_icones = QFileIconProvider()
            icone = _fournisseur_icones.icon(QFileInfo(chemin))
        else:
            icone = QIcon()
        tailles = icone.availableSizes()
        plus_grande = max(tailles, key=lambda s: s.width()) if tailles else QSize(256, 256)
        if plus_grande.width() < 256:
            plus_grande = QSize(256, 256)
        pm = icone.pixmap(plus_grande)
        if not pm.isNull():
            pm.setDevicePixelRatio(1.0)
            # Certaines vieilles applis n'ont qu'une petite icône posée dans un coin
            # d'une grande image vide : on recadre sur la partie utile.
            masque = pm.mask()
            if not masque.isNull():
                utile = QRegion(masque).boundingRect()
                if not utile.isEmpty() and utile.width() < pm.width() * 0.6 and utile.height() < pm.height() * 0.6:
                    cote = max(utile.width(), utile.height())
                    pm = pm.copy(QRect(utile.x(), utile.y(), cote, cote))
    except Exception:
        pm = QPixmap()

    if pm.isNull():
        pm = _icone_de_secours(nom, taille_px)
    else:
        pm = pm.scaled(taille_px, taille_px, Qt.AspectRatioMode.KeepAspectRatio,
                       Qt.TransformationMode.SmoothTransformation)
    _cache_icones[cle] = pm
    return pm


class _BoutonDemarrer:
    """Le bouton Windows (menu Démarrer) tout à gauche du dock."""
    pastille = 0
    cle = "|demarrer|"
    nom = "Aura"
    epinglee = True
    fenetres = []
    ouverte = False
    icone = None


BOUTON_DEMARRER = _BoutonDemarrer()


class _BoutonTableau(_BoutonDemarrer):
    """Le bouton « grille » juste après l'orbe : ouvre le tableau de bord (toutes les applis)."""
    cle = "|tableau|"
    nom = "Accueil"


BOUTON_TABLEAU = _BoutonTableau()
BOUTONS_AURA = (BOUTON_DEMARRER, BOUTON_TABLEAU)


def logo_grille(taille):
    """Icône du tableau de bord : 9 petits carrés arrondis sur une pastille de verre sombre."""
    pm = QPixmap(taille, taille)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    fond = QRectF(taille * 0.1, taille * 0.1, taille * 0.8, taille * 0.8)
    grad = QLinearGradient(fond.topLeft(), fond.bottomLeft())
    grad.setColorAt(0.0, theme.reflet(46))
    grad.setColorAt(1.0, theme.reflet(14))
    p.setPen(QPen(theme.encre(60), max(1.0, taille * 0.012)))
    p.setBrush(grad)
    p.drawRoundedRect(fond, taille * 0.22, taille * 0.22)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(theme.encre_douce(235))
    case = taille * 0.13
    ecart = taille * 0.07
    debut = taille / 2 - (3 * case + 2 * ecart) / 2
    for i in range(3):
        for j in range(3):
            p.drawRoundedRect(QRectF(debut + i * (case + ecart), debut + j * (case + ecart), case, case),
                              case * 0.3, case * 0.3)
    p.end()
    return pm

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]
MOIS_COURTS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août",
               "sept.", "oct.", "nov.", "déc."]


class _Horloge:
    """L'heure et la date, tout à droite du dock. Clic = calendrier et notifications."""
    cle = "|horloge|"
    epinglee = False
    fenetres = []
    ouverte = False
    icone = None

    @property
    def nom(self):
        t = time.localtime()
        return f"{JOURS[t.tm_wday].capitalize()} {t.tm_mday} {MOIS[t.tm_mon - 1]} {t.tm_year}"


HORLOGE = _Horloge()
HORLOGE.pastille = 0


class _Widget:
    """Un petit bloc d'infos à droite du dock (musique, son, réseau)."""
    epinglee = False
    fenetres = []
    ouverte = False
    icone = None
    pastille = 0

    def __init__(self, cle):
        self.cle = cle
        self.nom = ""


MUSIQUE = _Widget("|musique|")
SON = _Widget("|son|")
RESEAU = _Widget("|reseau|")
WIDGETS = (MUSIQUE, SON, RESEAU, HORLOGE)    # dans l'ordre, de gauche à droite


STYLE_LOGO = "perle_blanche"          # réglage "logo_aura" : "halo", "perle_noire" ou "perle_blanche"


def _sphere_marbre(p, c, r, claire=False):
    """Une bille de marbre poli : texture + ombre de sphère + reflet brillant."""
    forme = QPainterPath()
    forme.addEllipse(c, r, r)
    img = image_marbre()
    if img is not None:
        if claire:
            im = img.toImage().copy(0, 0, min(img.width(), 600), min(img.height(), 600))
            im.invertPixels()
            img = QPixmap.fromImage(im)
        cote = min(img.width(), img.height(), 420)
        p.save()
        p.setClipPath(forme)
        p.drawPixmap(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), img,
                     QRectF(img.width() * 0.3, img.height() * 0.3, cote, cote))
        p.restore()
    else:
        p.fillPath(forme, QColor(235, 235, 238) if claire else QColor(14, 14, 16))
    # volume : plus sombre sur les bords, comme une vraie bille
    ombre = QRadialGradient(QPointF(c.x() - r * 0.25, c.y() - r * 0.3), r * 1.35)
    ombre.setColorAt(0.0, QColor(255, 255, 255, 0))
    ombre.setColorAt(0.65, QColor(0, 0, 0, 40 if claire else 60))
    ombre.setColorAt(1.0, QColor(0, 0, 0, 150 if claire else 200))
    p.fillPath(forme, ombre)
    # reflet de verre en haut à gauche
    reflet = QRadialGradient(QPointF(c.x() - r * 0.32, c.y() - r * 0.42), r * 0.55)
    reflet.setColorAt(0.0, QColor(255, 255, 255, 200))
    reflet.setColorAt(0.45, QColor(255, 255, 255, 60))
    reflet.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillPath(forme, reflet)
    # petit liseré argenté
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 70 if not claire else 120), max(1.0, r * 0.05)))
    p.drawEllipse(c, r, r)


def logo_aura(taille, style=None):
    """Le logo d'Aura : une bille de marbre poli (avec un halo blanc doux en style « halo »)."""
    style = style or STYLE_LOGO
    pm = QPixmap(taille, taille)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    c = QPointF(taille / 2, taille / 2)
    p.setPen(Qt.PenStyle.NoPen)
    if style == "halo":
        halo = QRadialGradient(c, taille * 0.5)
        halo.setColorAt(0.50, QColor(255, 255, 255, 120))
        halo.setColorAt(0.62, QColor(255, 255, 255, 45))
        halo.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(halo)
        p.drawEllipse(c, taille * 0.5, taille * 0.5)
        _sphere_marbre(p, c, taille * 0.34)
    else:
        _sphere_marbre(p, c, taille * 0.42, claire=(style == "perle_blanche"))
    p.end()
    return pm


# ==========================================================================
# Marbre noir (image marbre_noir.jpg, partagée par le dock et le lanceur)
# ==========================================================================
_image_marbre = None


_image_marbre_noir = None


def image_marbre(noir=False):
    """L'image de marbre du thème (noir=True : toujours le marbre noir, ex. pour l'île)."""
    global _image_marbre, _image_marbre_noir
    if noir and theme.clair():
        if _image_marbre_noir is None:
            chemin = os.path.join(os.path.dirname(os.path.abspath(__file__)), "marbre_noir.jpg")
            _image_marbre_noir = QPixmap(chemin) if os.path.isfile(chemin) else QPixmap()
        return None if _image_marbre_noir.isNull() else _image_marbre_noir
    if _image_marbre is None:
        chemin = theme.fichier_marbre("marbre_noir.jpg")
        _image_marbre = QPixmap(chemin) if os.path.isfile(chemin) else QPixmap()
    return None if _image_marbre.isNull() else _image_marbre


def dessiner_marbre(p, rect, forme, dpr, centre=(0.5, 0.5), opacite=0.97, noir=False):
    """Pose un morceau de marbre dans 'forme'. Renvoie False si l'image est absente."""
    img = image_marbre(noir)
    if img is None:
        return False
    sw = min(img.width(), rect.width() * dpr)
    sh = min(img.height(), rect.height() * dpr)
    cx = max(sw / 2, min(img.width() - sw / 2, img.width() * centre[0]))
    cy = max(sh / 2, min(img.height() - sh / 2, img.height() * centre[1]))
    p.save()
    p.setClipPath(forme)
    p.setOpacity(opacite)
    p.drawPixmap(rect, img, QRectF(cx - sw / 2, cy - sh / 2, sw, sh))
    p.restore()
    return True


# ==========================================================================
# Un élément du dock (une icône, ou le séparateur)
# ==========================================================================
class Element:
    def __init__(self, cle, appli=None, separateur=False):
        self.cle = cle
        self.appli = appli
        self.separateur = separateur
        self.pixmap = None
        self.sortie = False                               # en train de disparaître
        self.apparition = ressort(RESSORT_DOUX, 0.0)      # 0 = invisible, 1 = là
        self.apparition.cible = 1.0
        self.x = ressort(RESSORT_PLACE, 0.0, precision=0.05)   # position (depuis le centre du dock)
        self.echelle = ressort(RESSORT_SURVOL, 1.0)
        self.montee = ressort(RESSORT_SURVOL, 0.0, precision=0.05)
        self.appui = ressort(RESSORT_APPUI, 1.0)
        self.point = ressort(RESSORT_DOUX, 0.0)           # le petit point « appli ouverte »
        self.pastille = ressort(RESSORT_APPUI, 0.0)       # la pastille rouge des notifications
        self.pastille_n = 0
        self.saut_debut = None                             # animation de lancement
        self.saut_fin = None

    def ressorts(self):
        return (self.apparition, self.x, self.echelle, self.montee, self.appui, self.point, self.pastille)


# ==========================================================================
# La fenêtre de verre (le flou)
# ==========================================================================
class FenetreVerre(QWidget):
    def __init__(self, mode_flou, couleur):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.mode_flou = mode_flou
        self.couleur = couleur
        self._rayon = 0
        self._derniere_taille = None

    def preparer(self):
        hwnd = int(self.winId())
        wa.preparer_fenetre_flottante(hwnd)
        c = self.couleur
        abgr = (0x30 << 24) | (c.blue() << 16) | (c.green() << 8) | c.red()   # légère teinte dans le flou
        wa.appliquer_flou(hwnd, self.mode_flou, abgr)

    def placer(self, rect, rayon_logique):
        """rect en coordonnées écran (logiques). Redécoupe les coins arrondis si la taille change."""
        if self.geometry() != rect:
            self.setGeometry(rect)
        taille = (rect.width(), rect.height(), rayon_logique)
        if taille != self._derniere_taille:
            self._derniere_taille = taille
            dpr = self.devicePixelRatioF()
            # retrait de 1 px : le flou reste bien caché sous la bordure dessinée au-dessus
            wa.arrondir_fenetre(int(self.winId()), rayon_logique * dpr, retrait_px=1)

    def paintEvent(self, _event):
        pass  # rien à dessiner : Windows s'occupe du flou


# ==========================================================================
# La fenêtre principale du dock
# ==========================================================================
class FenetreDock(QWidget):
    def __init__(self, noyau, ecran):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setWindowTitle("Aura Dock")

        self.noyau = noyau
        self._ecran_qt = ecran           # l'écran sur lequel CE dock est posé
        self._moniteur = None            # le même écran vu par Windows (vrais pixels)
        self._en_plein_ecran = False
        self.elements = []
        self.separateur = Element("|separateur|", separateur=True)
        self.separateur.apparition.fixer(0.0)
        self._sep_present = False

        self.largeur = ressort(RESSORT_PLACE, 0.0, precision=0.05)
        self.masque = ressort(RESSORT_PLACE, 1.0)          # 1 = caché en bas, 0 = visible
        self.masque.cible = 0.0                            # au démarrage : il monte en douceur
        self.bulle_opacite = ressort(RESSORT_DOUX, 0.0)
        self.bulle_x = ressort(RESSORT_PLACE, 0.0, precision=0.05)
        self.bulle_texte = ""
        self.bulle_element = None

        self._souris = None            # position de la souris (ou None)
        self._survole = None           # élément sous la souris
        self._appuye = None            # élément sur lequel on a cliqué
        self._visible = False
        self._y_base = 0

        self._horloge = QTimer(self)
        self._horloge.setTimerType(Qt.TimerType.PreciseTimer)
        self._horloge.setInterval(16)  # ~60 images / seconde, seulement pendant les animations
        self._horloge.timeout.connect(self._tic)
        self._chrono = QElapsedTimer()
        self._temps = QElapsedTimer()
        self._temps.start()

        self._region = None
        self._menu_ouvert = False
        self._quitte_depuis = None
        self._auto_minuteur = QTimer(self)
        self._auto_minuteur.setTimerType(Qt.TimerType.CoarseTimer)
        self._auto_minuteur.setInterval(200 if noyau.reglage("mode_leger") else 120)   # quelques coups d'œil / s
        self._auto_minuteur.timeout.connect(self._verifier_auto)
        self._minuteur_heure = QTimer(self, singleShot=True)
        self._minuteur_heure.setTimerType(Qt.TimerType.CoarseTimer)
        self._minuteur_heure.timeout.connect(self._tic_minute)
        self._minuteur_heure.start(int(60000 - (time.time() % 60) * 1000) + 50)

        self._minuteur_son = QTimer(self)
        self._minuteur_son.setTimerType(Qt.TimerType.CoarseTimer)
        self._minuteur_son.setInterval(2000)     # le volume : relu seulement quand le dock est visible
        self._minuteur_son.timeout.connect(self._rafraichir_son)

        self._systeme = getattr(noyau, "services", {}).get("systeme")
        self.musique = None
        self._pochette = None
        self._pochette_octets = None
        self.son_etat = None
        self.reseau_etat = None
        self._zone_survol = None       # bouton du mini-lecteur sous la souris
        self._zone_appui = None

        self._lire_reglages()
        self.verre = FenetreVerre(self.mode_flou, self.couleur_verre)

        if self._systeme is not None:
            self._systeme.musique_changee.connect(self._musique_changee)
            self._systeme.reseau_change.connect(self._reseau_change)
            self.musique = self._systeme.musique
            self.reseau_etat = self._systeme.reseau
            self.son_etat = self._systeme.son()
            self._preparer_pochette()
            self._noms_widgets()

        noyau.applis_changees.connect(self._synchroniser)
        noyau.lancement_demarre.connect(self._demarrer_saut)
        noyau.plein_ecran_change.connect(self._plein_ecran)
        noyau.premier_plan_change.connect(lambda _h: self._garder_au_dessus())
        noyau.config_changee.connect(self._config_changee)
        self._ecran_connecte = None

    # ------------------------------------------------------------------ réglages
    def _lire_reglages(self):
        r = self.noyau.reglage
        self.t = float(max(24, min(128, r("taille_icones"))))
        self.g = float(max(1.0, min(2.0, r("grossissement"))))
        self.loupe = float(max(0.0, min(0.9, r("effet_loupe_voisines"))))
        self.espacement = float(max(0, r("espacement")))
        self.marge_bas = float(max(0, r("marge_bas")))
        self.rayon = float(max(0, r("rayon_coins")))
        self.mode_flou = str(r("flou")).lower()
        self.couleur_verre = QColor(r("couleur_verre"))
        if not self.couleur_verre.isValid():
            self.couleur_verre = QColor("#12141C")
        self.couleur_verre.setAlphaF(max(0.02, min(1.0, float(r("opacite_verre")))))
        self.reflet = float(max(0.0, min(1.0, r("reflet"))))
        self.matiere = str(r("matiere") or "marbre").lower()
        self.afficher_heure = bool(r("afficher_heure"))
        self.afficher_musique = bool(r("afficher_musique"))
        self.afficher_son_reseau = bool(r("afficher_son_reseau"))
        self.points_actifs = bool(r("afficher_point_appli_ouverte"))
        self.cacher_plein_ecran = bool(r("cacher_en_plein_ecran"))
        self.auto = bool(r("masquage_auto"))
        self.bouton_demarrer = bool(r("bouton_demarrer"))

        t = self.t
        self.pad_haut = round(t * 0.20)
        self.pad_bas = round(t * 0.30)
        self.pad_cote = max(14.0, round(t * 0.42))
        self.hauteur_pill = t + self.pad_haut + self.pad_bas
        self.pas = t + self.espacement
        self.montee_max = t * 0.20
        self.hauteur_saut = t * 0.40
        # Place au-dessus du dock pour les icônes qui grossissent + la bulle du nom
        self.marge_haut = math.ceil(max(t * (self.g - 1) + self.montee_max, self.hauteur_saut) + 50)
        self.hauteur_fenetre = int(self.marge_haut + self.hauteur_pill + self.marge_bas)
        self.police = QFont()
        self.police.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
        self.police.setPointSizeF(9.5)
        self.police.setWeight(QFont.Weight.DemiBold)

    def _config_changee(self):
        ancien_flou = self.mode_flou
        self._lire_reglages()
        for e in self.elements:
            if e.appli:
                e.pixmap = self._pixmap_pour(e.appli)
        self.verre.couleur = self.couleur_verre
        if self.mode_flou != ancien_flou:
            self.verre.mode_flou = self.mode_flou
            if self._visible:
                if self._avec_verre():
                    self.verre.show()
                    self.verre.preparer()
                else:
                    self.verre.hide()
        self._placer()
        self._synchroniser()
        self._regler_auto()

    # ------------------------------------------------------------------ démarrage / arrêt
    def lancer(self):
        self._placer()
        self._synchroniser()
        self.largeur.fixer(self.largeur.cible)
        for e in self.elements:
            e.x.fixer(e.x.cible)
        self._montrer()
        self._animer()
        self._regler_auto()

    def _regler_auto(self):
        if self.auto:
            self._auto_minuteur.start()
        else:
            self._auto_minuteur.stop()
            if not (self._en_plein_ecran and self.cacher_plein_ecran):
                self._afficher_dock(True)

    def fermer(self):
        if self._moniteur:
            self.noyau.gardien.definir_reserve(0, self._moniteur)
        self._horloge.stop()
        self._auto_minuteur.stop()
        self.verre.close()
        self.close()

    def _ecran(self):
        return self._ecran_qt

    def _ecran_change(self):
        self.noyau.mettre_a_jour_moniteur()
        self._placer()

    def _placer(self):
        """Positionne le dock en bas de l'écran principal et réserve sa place."""
        ecran = self._ecran()
        if self._ecran_connecte is not ecran:
            if self._ecran_connecte is not None:
                try:
                    self._ecran_connecte.geometryChanged.disconnect(self._sur_geometrie)
                except (RuntimeError, TypeError):
                    pass
            ecran.geometryChanged.connect(self._sur_geometrie)
            self._ecran_connecte = ecran
        geo = ecran.geometry()                 # tout l'écran (la barre Windows est cachée)
        self._y_base = geo.y() + geo.height() - self.hauteur_fenetre
        self.setGeometry(geo.x(), self._y_base + int(self._decalage_masque()), geo.width(), self.hauteur_fenetre)
        # Les fenêtres agrandies s'arrêteront juste au-dessus du dock (+ 6 px d'air)
        reserve = 0 if self.auto else (self.hauteur_pill + self.marge_bas + 6) * ecran.devicePixelRatio()
        self.winId()
        info = wa.moniteur_de_fenetre(int(self.winId()))
        if info:
            self._moniteur = tuple(info["ecran"])
            self.noyau.gardien.definir_reserve(round(reserve), self._moniteur)
        self._region = None
        self._placer_verre()
        self._mettre_a_jour_region()
        self.update()

    def _sur_geometrie(self, _rect):
        self.noyau.mettre_a_jour_moniteur()
        self._placer()

    def _decalage_masque(self):
        return self.masque.valeur * (self.hauteur_pill + self.marge_bas + 30)

    def _montrer(self):
        if self._visible:
            return
        self._visible = True
        self._rafraichir_son()
        self._minuteur_son.start()
        self.winId()
        if self._avec_verre():
            self.verre.winId()
            self.verre.show()
            self.verre.preparer()
        self.show()
        wa.preparer_fenetre_flottante(int(self.winId()))
        self._placer_verre(force=True)
        self._garder_au_dessus()

    def _cacher(self):
        if not self._visible:
            return
        self._visible = False
        self._minuteur_son.stop()
        self.verre.hide()
        self.hide()

    def _garder_au_dessus(self):
        if self._visible:
            if self.verre.isVisible():
                wa.garder_au_dessus(int(self.verre.winId()))
            wa.garder_au_dessus(int(self.winId()))

    # ------------------------------------------------------------------ géométrie
    def _rect_pill(self):
        w = max(self.largeur.valeur, self.t * 0.5)
        cx = self.width() / 2
        return QRectF(cx - w / 2, self.marge_haut, w, self.hauteur_pill)

    def _avec_verre(self):
        return self.mode_flou in ("acrylic", "flou")

    def _placer_verre(self, force=False):
        if (not self._visible and not force) or not self._avec_verre():
            return
        pill = self._rect_pill()
        rect = QRect(int(round(self.x() + pill.x())), int(round(self.y() + pill.y())),
                     int(round(pill.width())), int(round(pill.height())))
        self.verre.placer(rect, min(self.rayon, pill.height() / 2))

    def _rayon_effectif(self, pill):
        return min(self.rayon, pill.height() / 2)

    # ------------------------------------------------------------------ synchronisation avec le noyau
    def _pixmap_pour(self, appli):
        dpr = self._ecran().devicePixelRatio()
        taille_px = int(math.ceil(self.t * self.g * 1.05 * dpr))
        if appli is BOUTON_DEMARRER:
            return logo_aura(taille_px, self.noyau.reglage("logo_aura"))
        if appli is BOUTON_TABLEAU:
            return logo_grille(taille_px)
        if appli in WIDGETS:
            return None
        return charger_icone(appli.icone, appli.nom, taille_px)

    def _synchroniser(self):
        tableau = ([BOUTON_TABLEAU] if self.noyau.services.get("tableau_de_bord") is not None
                   and self.noyau.reglage("bouton_tableau") is not False else [])
        applis = (([BOUTON_DEMARRER] if self.bouton_demarrer else []) + tableau + list(self.noyau.applis)
                  + self._widgets_voulus())
        existants = {e.cle: e for e in self.elements if not e.separateur}
        nouveaux = []
        for appli in applis:
            e = existants.pop(appli.cle, None)
            if e is None:
                e = Element(appli.cle, appli)
                e.pixmap = self._pixmap_pour(appli)
                e._nouveau = True
            e.appli = appli
            if e.sortie:
                e.sortie = False
                e.apparition.cible = 1.0
            e.point.cible = 1.0 if (appli.ouverte and self.points_actifs) else 0.0
            n = getattr(appli, "pastille", 0)
            if n:
                e.pastille_n = n
            e.pastille.cible = 1.0 if n else 0.0
            if appli.ouverte and e.saut_debut is not None and e.saut_fin is None:
                self._finir_saut(e)
            nouveaux.append(e)

        # Ceux qui ne sont plus là disparaissent en douceur
        partants = list(existants.values())
        for e in partants:
            e.sortie = True
            e.apparition.cible = 0.0
            e.echelle.cible = 1.0
            e.montee.cible = 0.0

        widgets = [e for e in nouveaux if e.appli in WIDGETS]
        epinglees = [e for e in nouveaux if e.appli.epinglee]
        ouvertes = [e for e in nouveaux if not e.appli.epinglee and e.appli not in WIDGETS]
        self._sep_present = bool(epinglees and ouvertes)
        self.separateur.apparition.cible = 1.0 if self._sep_present else 0.0
        self.elements = epinglees + [self.separateur] + ouvertes + widgets + [e for e in partants]
        self._disposer()
        self._mettre_a_jour_survol()
        self._animer()

    def _widgets_voulus(self):
        w = []
        if self.afficher_musique and self.musique:
            w.append(MUSIQUE)
        if self.afficher_son_reseau and self.son_etat is not None:
            w.append(SON)
        if self.afficher_son_reseau and self.reseau_etat:
            w.append(RESEAU)
        if self.afficher_heure:
            w.append(HORLOGE)
        return w

    def _ecart_avant(self, e, precedent):
        """Espace entre deux éléments (un peu plus d'air avant la zone d'infos, moins entre son et réseau)."""
        if precedent is None:
            return 0.0
        if e.separateur or precedent.separateur:
            return self.espacement * 1.3
        if e.appli in WIDGETS and precedent.appli not in WIDGETS:
            return self.espacement * 1.6
        if e.appli is RESEAU and precedent.appli is SON:
            return self.espacement * 0.3
        return self.espacement

    def _disposer(self):
        """Calcule où chaque icône doit aller (les déplacements sont animés)."""
        presents = [e for e in self.elements if not e.sortie and (not e.separateur or self._sep_present)]
        positions = []
        curseur, precedent = 0.0, None
        for e in presents:
            w = self._largeur_element(e)
            curseur += self._ecart_avant(e, precedent)
            positions.append((e, curseur + w / 2))
            curseur += w
            precedent = e
        total = curseur
        for e, centre in positions:
            centre -= total / 2
            if getattr(e, "_nouveau", False):
                e.x.fixer(centre)                   # une nouvelle icône apparaît directement à sa place
                e._nouveau = False
            else:
                e.x.cible = centre
        if not self.separateur.sortie and not self._sep_present and self.separateur.apparition.valeur < 0.01:
            self.separateur.x.fixer(0)
        vide = not positions
        self.largeur.cible = (self.t + 2 * self.pad_cote) if vide else total + 2 * self.pad_cote

    def _largeur_element(self, e):
        if e.separateur:
            return 1.0
        if e.appli is HORLOGE:
            return self.t * 1.5
        if e.appli is MUSIQUE:
            return self.t * 5.8
        if e.appli is SON or e.appli is RESEAU:
            return self.t * 0.72
        return self.t

    # ------------------------------------------------------------------ musique / son / réseau
    def _musique_changee(self, info):
        self.musique = info
        self._preparer_pochette()
        self._noms_widgets()
        self._synchroniser()
        self.update()

    def _reseau_change(self, info):
        self.reseau_etat = info
        self._noms_widgets()
        self._synchroniser()

    def _rafraichir_son(self):
        if self._systeme is None:
            return
        etat = self._systeme.son()
        if etat != self.son_etat:
            present_avant = self.son_etat is not None
            self.son_etat = etat
            self._noms_widgets()
            if (etat is not None) != present_avant:
                self._synchroniser()
            else:
                if self.bulle_element is not None and self.bulle_element.appli is SON:
                    self.bulle_texte = SON.nom
                self.update()

    def _noms_widgets(self):
        """Le texte de la bulle quand on survole chaque bloc d'infos."""
        m = self.musique
        if m:
            MUSIQUE.nom = m["titre"] + (f" — {m['artiste']}" if m.get("artiste") else "")
        if self.son_etat is not None:
            vol, muet, nom, _casque = self.son_etat
            SON.nom = ("Son coupé" if muet else f"Volume {round(vol * 100)} %") + (f" · {nom}" if nom else "")
        r = self.reseau_etat
        if r:
            if r["type"] == "wifi":
                RESEAU.nom = f"Wi-Fi · {r['nom']}" if r["nom"] else "Wi-Fi"
            elif r["type"] == "cable":
                RESEAU.nom = "Câble réseau" + ("" if r["internet"] else " · pas d'Internet")
            else:
                RESEAU.nom = "Pas de connexion"
            if r["type"] == "wifi" and not r["internet"]:
                RESEAU.nom += " · pas d'Internet"

    def _preparer_pochette(self):
        octets = (self.musique or {}).get("pochette")
        if octets == self._pochette_octets:
            return
        self._pochette_octets = octets
        self._pochette = None
        if octets:
            pm = QPixmap()
            if pm.loadFromData(octets):
                cote = min(pm.width(), pm.height())          # on recadre en carré, au centre
                pm = pm.copy((pm.width() - cote) // 2, (pm.height() - cote) // 2, cote, cote)
                taille = int(math.ceil(self.t * 1.2 * self._ecran().devicePixelRatio()))
                self._pochette = pm.scaled(taille, taille, Qt.AspectRatioMode.IgnoreAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation)

    def _geometrie_musique(self, e, pill):
        """Où sont la pochette, le texte et les 3 boutons dans le mini-lecteur."""
        t = self.t
        w = self._largeur_element(e)
        gauche = pill.center().x() + e.x.valeur - w / 2
        cy = pill.top() + self.pad_haut + t / 2
        c = t * 0.86
        pochette = QRectF(gauche, cy - c / 2, c, c)
        b = t * 0.62
        boutons = {}
        for i, zone in enumerate(("precedent", "lecture", "suivant")):
            bx = gauche + w - 3 * b + b * (i + 0.5)
            boutons[zone] = QRectF(bx - b / 2, cy - b / 2, b, b)
        texte = QRectF(pochette.right() + t * 0.24, cy - t / 2,
                       (gauche + w - 3 * b) - (pochette.right() + t * 0.24) - t * 0.08, t)
        return pochette, texte, boutons

    def _zone_musique(self, e, pos):
        if pos is None or e is None or e.appli is not MUSIQUE:
            return None
        _p, _t, boutons = self._geometrie_musique(e, self._rect_pill())
        for zone, r in boutons.items():
            if pos.x() >= r.left() and pos.x() <= r.right():
                return zone
        return "pochette"

    def _ouvrir_source_musique(self):
        """Clic sur la pochette : on ramène devant l'appli qui joue (Spotify, navigateur...)."""
        source = (self.musique or {}).get("appli", "").lower()
        for a in self.noyau.applis:
            base = a.processus.rsplit(".", 1)[0]
            if base and base in source and a.fenetres:
                wa.activer(a.fenetres[0])
                return

    # ------------------------------------------------------------------ animation
    def _animer(self):
        if not self._horloge.isActive():
            self._chrono.restart()
            self._horloge.start()

    def _tic(self):
        dt = min(0.05, max(0.001, self._chrono.restart() / 1000.0))
        bouge = False
        for e in self.elements + ([self.separateur] if self.separateur not in self.elements else []):
            for r in e.ressorts():
                bouge |= r.avancer(dt)
            if e.saut_debut is not None:
                bouge = True
                self._avancer_saut(e)
        largeur_avant = self.largeur.valeur
        bouge |= self.largeur.avancer(dt)
        masque_avant = self.masque.valeur
        bouge |= self.masque.avancer(dt)
        bouge |= self.bulle_opacite.avancer(dt)
        bouge |= self.bulle_x.avancer(dt)

        # On retire les icônes qui ont fini de disparaître
        self.elements = [e for e in self.elements
                         if not (e.sortie and e.apparition.cible == 0 and e.apparition.valeur < 0.01)]

        # Glissement vers le bas / le haut (plein écran)
        if self.masque.valeur != masque_avant:
            if self.masque.cible == 0 and not self._visible:
                self._montrer()
            self.move(self.x(), self._y_base + int(self._decalage_masque()))
            if self.masque.cible == 1 and self.masque.au_repos():
                self._cacher()
        if self.largeur.valeur != largeur_avant or self.masque.valeur != masque_avant:
            self._placer_verre()

        self._mettre_a_jour_region()
        self.update()
        if not bouge:
            self._horloge.stop()     # plus rien ne bouge → 0 % CPU

    # ------------------------------------------------------------------ saut de lancement
    PERIODE_SAUT = 0.48

    def _demarrer_saut(self, cle):
        for e in self.elements:
            if e.cle == cle:
                e.saut_debut = self._temps.elapsed() / 1000.0
                e.saut_fin = None
                self._animer()

    def _finir_saut(self, e):
        """L'appli est ouverte : on termine le saut en cours puis on s'arrête."""
        ecoule = self._temps.elapsed() / 1000.0 - e.saut_debut
        e.saut_fin = math.ceil(max(ecoule, 0.01) / self.PERIODE_SAUT) * self.PERIODE_SAUT

    def _avancer_saut(self, e):
        ecoule = self._temps.elapsed() / 1000.0 - e.saut_debut
        fin = e.saut_fin if e.saut_fin is not None else 2 * self.PERIODE_SAUT
        if ecoule >= min(fin, 2 * self.PERIODE_SAUT):
            e.saut_debut = None
            e.saut_fin = None

    def _hauteur_saut(self, e):
        if e.saut_debut is None:
            return 0.0
        ecoule = self._temps.elapsed() / 1000.0 - e.saut_debut
        n = int(ecoule / self.PERIODE_SAUT)
        phase = (ecoule % self.PERIODE_SAUT) / self.PERIODE_SAUT
        amplitude = self.hauteur_saut * (0.65 ** n)
        return amplitude * math.sin(math.pi * phase) ** 0.85

    # ------------------------------------------------------------------ souris
    def _element_sous(self, pos):
        if pos is None:
            return None
        pill = self._rect_pill()
        zone = pill.adjusted(0, -(self.t * (self.g - 1) + self.montee_max), 0, 0)
        if not zone.contains(pos):
            return None
        cx = pill.center().x()
        meilleur, distance = None, float("inf")
        for e in self.elements:
            if e.separateur or e.sortie:
                continue
            d = abs(pos.x() - (cx + e.x.cible))
            if d <= (self._largeur_element(e) + self.espacement) / 2 and d < distance:
                meilleur, distance = e, d
        return meilleur

    def _mettre_a_jour_survol(self):
        pos = self._souris
        survole = self._element_sous(pos) if pos is not None else None
        pill = self._rect_pill()
        dans_dock = pos is not None and pill.adjusted(0, -self.t * 0.6, 0, 0).contains(pos)
        cx = pill.center().x()
        if self.loupe > 0.001:
            sigma2 = -1.0 / (2.0 * math.log(self.loupe))
        for e in self.elements:
            if e.separateur or e.sortie:
                continue
            if e.appli in WIDGETS:
                continue                       # les blocs d'infos ne grossissent pas
            if not dans_dock:
                influence = 0.0
            else:
                d = abs(pos.x() - (cx + e.x.cible)) / self.pas
                if self.loupe > 0.001:
                    influence = math.exp(-(d * d) / (2 * sigma2))
                    if e is survole:
                        influence = max(influence, 0.92)
                else:
                    influence = 1.0 if e is survole else 0.0
            e.echelle.cible = 1.0 + (self.g - 1.0) * influence
            e.montee.cible = self.montee_max * influence

        # Bulle avec le nom de l'appli
        self._zone_survol = self._zone_musique(survole, pos)
        if survole is not None and survole is not self._appuye:
            cible_x = cx + survole.x.cible
            texte = survole.appli.nom
            if self._zone_survol in ("precedent", "lecture", "suivant"):
                _p, _t, boutons = self._geometrie_musique(survole, pill)
                cible_x = boutons[self._zone_survol].center().x()
                en_lecture = bool(self.musique and self.musique["en_lecture"])
                texte = {"precedent": "Précédent", "suivant": "Suivant",
                         "lecture": "Pause" if en_lecture else "Lecture"}[self._zone_survol]
            if self.bulle_opacite.valeur < 0.05:
                self.bulle_x.fixer(cible_x)
            else:
                self.bulle_x.cible = cible_x
            self.bulle_texte = texte
            self.bulle_element = survole
            self.bulle_opacite.cible = 1.0
        else:
            self.bulle_opacite.cible = 0.0
        self._survole = survole
        self._mettre_a_jour_region()
        self._animer()

    def mouseMoveEvent(self, event):
        self._souris = event.position()
        self._mettre_a_jour_survol()

    def enterEvent(self, event):
        self._souris = event.position()
        self._mettre_a_jour_survol()

    def leaveEvent(self, _event):
        self._souris = None
        self._mettre_a_jour_survol()

    def mousePressEvent(self, event):
        e = self._element_sous(event.position())
        if event.button() == Qt.MouseButton.LeftButton and e is not None:
            self._appuye = e
            self._zone_appui = self._zone_musique(e, event.position())
            if e.appli is not MUSIQUE:
                e.appui.cible = 0.9                # l'icône s'enfonce
            self.bulle_opacite.cible = 0.0
            self._animer()
        elif event.button() == Qt.MouseButton.RightButton:
            self._menu(e)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._appuye is None:
            return
        e = self._appuye
        self._appuye = None
        e.appui.cible = 1.0                        # ... et revient avec un rebond
        e.appui.vitesse = 1.2
        self._animer()
        if self._element_sous(event.position()) is e and e.appli is not None:
            if e.appli is BOUTON_DEMARRER:
                self.ouvrir_lanceur()
            elif e.appli is BOUTON_TABLEAU:
                tableau = self.noyau.services.get("tableau_de_bord")
                if tableau is not None:
                    tableau.basculer(self._ecran())
            elif e.appli is HORLOGE:
                self.ouvrir_panneau("calendrier", e)
            elif e.appli is SON or e.appli is RESEAU:
                self.ouvrir_panneau("centre_controle", e)
            elif e.appli is MUSIQUE:
                zone = self._zone_musique(e, event.position())
                if zone == self._zone_appui and self._systeme is not None:
                    if zone == "lecture":
                        self._systeme.lecture_pause()
                    elif zone == "suivant":
                        self._systeme.suivant()
                    elif zone == "precedent":
                        self._systeme.precedent()
                    else:
                        self._ouvrir_source_musique()
            else:
                self.noyau.cliquer_appli(e.appli)

    def wheelEvent(self, event):
        """Molette sur l'icône du son = volume + / − (2 % par cran)."""
        e = self._element_sous(event.position())
        if e is None or e.appli is not SON or self._systeme is None:
            return
        crans = event.angleDelta().y() / 120.0
        if not crans:
            return
        etat = self._systeme.regler_volume(0.02 * crans)
        if etat is not None:
            self.son_etat = etat
            self._noms_widgets()
            self.bulle_texte = SON.nom
            self.bulle_element = e
            self.bulle_opacite.cible = 1.0
            self._animer()
            self.update()

    # ------------------------------------------------------------------ menu clic droit (en verre)
    STYLE_MENU = theme.qss("""
        QMenu { background: rgba(24, 26, 34, 170); border: 1px solid rgba(255, 255, 255, 46);
                border-radius: 14px; padding: 6px; color: white; }
        QMenu::item { padding: 7px 22px 7px 14px; border-radius: 8px; background: transparent; }
        QMenu::item:selected { background: rgba(255, 255, 255, 34); }
        QMenu::item:disabled { color: rgba(255, 255, 255, 100); }
        QMenu::separator { height: 1px; background: rgba(255, 255, 255, 32); margin: 5px 10px; }
    """)

    def _menu(self, e):
        avant = wa.fenetre_premier_plan()
        menu = MenuMarbre(self)
        menu.setWindowFlags(menu.windowFlags() | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.NoDropShadowWindowHint)
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        menu.setStyleSheet(self.STYLE_MENU)
        menu.setFont(self.police)

        actions = {}
        appli = e.appli if e is not None else None
        if appli is SON and self._systeme is not None:
            muet = bool(self.son_etat and self.son_etat[1])
            actions[menu.addAction("Remettre le son" if muet else "Couper le son")] = self._systeme.basculer_muet
            menu.addSeparator()
        if appli in BOUTONS_AURA or appli in WIDGETS:
            appli = None
        if appli is not None:
            titre = menu.addAction(appli.nom)
            titre.setEnabled(False)
            menu.addSeparator()
            if appli.ouverte:
                actions[menu.addAction("Fermer la fenêtre")] = lambda: self.noyau.fermer_fenetre(appli)
                if len(appli.fenetres) > 1:
                    actions[menu.addAction(f"Fermer les {len(appli.fenetres)} fenêtres")] = \
                        lambda: self.noyau.fermer_fenetre(appli, toutes=True)
            texte = "Détacher du dock" if appli.epinglee else "Épingler au dock"
            actions[menu.addAction(texte)] = lambda: self.noyau.basculer_epingle(appli)
            menu.addSeparator()
        if self.noyau.services.get("stats") is not None:
            actions[menu.addAction("Stats de jeu")] = self.noyau.services["stats"].ouvrir
        actions[menu.addAction("Réglages d'Aura")] = self.noyau.ouvrir_reglages
        if self.noyau.services.get("maj") is not None:
            actions[menu.addAction("Mettre à jour Aura")] = lambda: self.noyau.services["maj"].verifier(a_la_main=True)
        menu.addSeparator()
        actions[menu.addAction("Quitter Aura (remettre la barre Windows)")] = self.noyau.quitter

        # Position : centré au-dessus de l'icône (ou de la souris)
        taille = menu.sizeHint()
        pill = self._rect_pill()
        x_local = pill.center().x() + e.x.valeur if e is not None else (self._souris.x() if self._souris else pill.center().x())
        haut = self.mapToGlobal(QPoint(int(x_local), int(pill.top())))
        pos = QPoint(int(haut.x() - taille.width() / 2), int(haut.y() - taille.height() - 12))

        # Effet verre + fondu d'apparition (une fois la fenêtre du menu créée)
        menu.setWindowOpacity(0.0)

        def _vitrer():
            hwnd = int(menu.winId())
            wa.arrondir_fenetre(hwnd, 14 * menu.devicePixelRatioF())
            c = self.couleur_verre
            wa.appliquer_flou(hwnd, self.mode_flou, (0x40 << 24) | (c.blue() << 16) | (c.green() << 8) | c.red())
            anim = QPropertyAnimation(menu, b"windowOpacity", menu)
            anim.setDuration(140)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.start()
        QTimer.singleShot(0, _vitrer)

        self.bulle_opacite.cible = 0.0
        self._animer()
        self._menu_ouvert = True
        choix = menu.exec(pos)
        self._menu_ouvert = False
        action = actions.get(choix)

        # Le menu a pu prendre le focus : on le rend à la fenêtre d'avant
        apres = wa.fenetre_premier_plan()
        if apres and wa.pid_fenetre(apres) == os.getpid() and avant and wa.est_valide(avant):
            if action is None or action not in (self.noyau.quitter,):
                wa.activer(avant)
        menu.deleteLater()

        self._souris = self.mapFromGlobal(QCursor.pos()).toPointF()
        if not self.rect().contains(self._souris.toPoint()):
            self._souris = None
        self._mettre_a_jour_survol()
        if action:
            action()

    # ------------------------------------------------------------------ plein écran
    def ouvrir_lanceur(self):
        """Ouvre / ferme le lanceur Aura au-dessus de ce dock."""
        lanceur = self.noyau.services.get("lanceur")
        if lanceur is None:
            wa.ouvrir_menu_demarrer()
            return
        if not lanceur.isVisible():
            self._afficher_dock(True)          # le dock sort aussi (masquage auto)
        lanceur.basculer(self._ecran(), self._y_base + self._rect_pill().top())

    def ouvrir_panneau(self, nom, e=None):
        """Ouvre le centre de contrôle ou le calendrier d'Aura au-dessus de l'élément cliqué."""
        panneau = self.noyau.services.get(nom)
        if panneau is None:                                # module absent : panneaux de Windows
            if nom == "calendrier":
                wa.ouvrir_calendrier()
            else:
                wa.raccourci_windows("A")
            return
        if e is None:
            cible = HORLOGE if nom == "calendrier" else SON
            e = next((x for x in self.elements if x.appli is cible and not x.sortie), None)
        pill = self._rect_pill()
        x_local = pill.center().x() + (e.x.cible if e is not None else pill.width() / 2 - 120)
        if not panneau.isVisible():
            self._afficher_dock(True)
        x_global = self.mapToGlobal(QPoint(int(x_local), 0)).x()
        panneau.basculer(self._ecran(), x_global, self._y_base + pill.top())

    def _afficher_dock(self, visible):
        self.masque.cible = 0.0 if visible else 1.0
        if visible and not self._visible:
            self._montrer()
        self._animer()

    def _plein_ecran(self, ecran_plein):
        actif = ecran_plein is not None and tuple(ecran_plein) == self._moniteur
        if actif == self._en_plein_ecran:
            return
        self._en_plein_ecran = actif
        if not self.cacher_plein_ecran:
            return
        if actif:
            self._afficher_dock(False)
            self._auto_minuteur.stop()          # en jeu : le dock ne regarde même plus la souris
        elif not self.auto:
            self._afficher_dock(True)
        else:
            self._auto_minuteur.start()

    def _verifier_auto(self):
        """Masquage auto : le dock sort quand la souris touche le bas de l'écran."""
        if self._en_plein_ecran and self.cacher_plein_ecran:
            return
        pos = QCursor.pos()
        geo = self._ecran().geometry()
        if self.masque.cible >= 1.0:
            en_bas = pos.y() >= geo.y() + geo.height() - 2
            au_milieu = abs(pos.x() - (geo.x() + geo.width() / 2)) <= self.largeur.cible / 2 + 60
            if en_bas and au_milieu:
                self._quitte_depuis = None
                self._afficher_dock(True)
            return
        pill = self._rect_pill()
        zone = QRectF(self.x() + pill.x() - 30, self.y() + pill.y() - self.t * 0.8,
                      pill.width() + 60, pill.height() + self.marge_bas + self.t * 0.8 + 10)
        lanceur_ouvert = any(self.noyau.services.get(n) is not None and self.noyau.services[n].isVisible()
                             for n in ("lanceur", "centre_controle", "calendrier"))
        if zone.contains(QPointF(pos)) or self._menu_ouvert or self._appuye is not None or lanceur_ouvert:
            self._quitte_depuis = None
        elif self._quitte_depuis is None:
            self._quitte_depuis = self._temps.elapsed()
        elif self._temps.elapsed() - self._quitte_depuis > 900:
            self._quitte_depuis = None
            self._afficher_dock(False)

    # ------------------------------------------------------------------ zone cliquable
    def _mettre_a_jour_region(self):
        """
        La fenêtre du dock est large, mais SEULE la zone du dock attrape la souris.
        Tout le reste laisse passer les clics vers tes fenêtres.
        La zone au-dessus ne s'ouvre que pendant le survol (pour la bulle et le grossissement).
        """
        pill = self._rect_pill()
        region = QRegion(pill.adjusted(-14, -6, 14, self.marge_bas).toAlignedRect())
        actif = (self._souris is not None or self.bulle_opacite.valeur > 0.01
                 or any(e.saut_debut is not None or e.echelle.valeur > 1.002
                        for e in self.elements if not e.separateur))
        if actif:
            haut = QRectF(pill.left() - 90, 0, pill.width() + 180, pill.top() + 1).toAlignedRect()
            region = region.united(QRegion(haut))
        if region != self._region:
            self._region = region
            self.setMask(region)

    # ------------------------------------------------------------------ dessin
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        pill = self._rect_pill()
        rayon = self._rayon_effectif(pill)
        forme = QPainterPath()
        forme.addRoundedRect(pill, rayon, rayon)

        self._dessiner_ombre(p, pill, rayon, forme)
        self._dessiner_verre(p, pill, forme)
        self._dessiner_separateur(p, pill)
        self._dessiner_icones(p, pill)
        self._dessiner_bulle(p, pill)
        p.end()

    def _dessiner_ombre(self, p, pill, rayon, forme):
        p.save()
        exterieur = QPainterPath()
        exterieur.addRect(QRectF(self.rect()))
        p.setClipPath(exterieur.subtracted(forme))
        p.setPen(Qt.PenStyle.NoPen)
        couches = 12
        for i in range(1, couches + 1):
            alpha = int(9 * (1 - i / (couches + 1)) ** 1.5) + 1
            p.setBrush(QColor(0, 0, 0, alpha))
            r = pill.adjusted(-i, -i * 0.5 + 3, i, i + 3)
            p.drawRoundedRect(r, rayon + i, rayon + i)
        p.restore()

    def _dessiner_verre(self, p, pill, forme):
        # 1) la matière : marbre noir (par défaut) ou verre teinté
        if not (self.matiere == "marbre"
                and dessiner_marbre(p, pill, forme, self.devicePixelRatioF(), centre=(0.42, 0.30))):
            p.fillPath(forme, self.couleur_verre)
        # 2) dégradé brillant du haut vers le bas
        brillance = QLinearGradient(pill.topLeft(), pill.bottomLeft())
        brillance.setColorAt(0.0, theme.reflet(int(255 * self.reflet)))
        brillance.setColorAt(0.45, theme.reflet(int(255 * self.reflet * 0.22)))
        brillance.setColorAt(1.0, theme.reflet(0))
        p.fillPath(forme, brillance)
        # 3) fine bordure claire : reflet de lumière en haut, presque invisible en bas
        bord = QLinearGradient(pill.topLeft(), pill.bottomLeft())
        bord.setColorAt(0.0, theme.reflet(150))
        bord.setColorAt(0.25, theme.reflet(48))
        bord.setColorAt(1.0, theme.reflet(22))
        stylo = QPen(bord, 1.0)
        p.setPen(stylo)
        p.setBrush(Qt.BrushStyle.NoBrush)
        interieur = pill.adjusted(0.5, 0.5, -0.5, -0.5)
        r = self._rayon_effectif(interieur)
        p.drawRoundedRect(interieur, r, r)

    def _dessiner_separateur(self, p, pill):
        a = self.separateur.apparition.valeur
        if a <= 0.01:
            return
        x = pill.center().x() + self.separateur.x.valeur
        p.setPen(QPen(theme.encre(int(60 * min(1.0, a))), 1.0))
        marge = self.hauteur_pill * 0.22
        p.drawLine(QPointF(x, pill.top() + marge), QPointF(x, pill.bottom() - marge))

    def _rect_icone(self, e, pill):
        a = max(0.0, min(1.0, e.apparition.valeur))
        taille = self.t * e.echelle.valeur * (0.55 + 0.45 * a)
        cx = pill.center().x() + e.x.valeur
        bas = pill.top() + self.pad_haut + self.t - e.montee.valeur - self._hauteur_saut(e)
        rect = QRectF(cx - taille / 2, bas - taille, taille, taille)
        # l'appui rétrécit l'icône autour de son centre
        s = e.appui.valeur
        if s != 1.0:
            c = rect.center()
            rect = QRectF(c.x() - rect.width() * s / 2, c.y() - rect.height() * s / 2,
                          rect.width() * s, rect.height() * s)
        return rect

    def _dessiner_icones(self, p, pill):
        for e in self.elements:
            if e.separateur:
                continue
            a = max(0.0, min(1.0, e.apparition.valeur))
            if a <= 0.01:
                continue
            if e.appli is HORLOGE:
                self._dessiner_horloge(p, pill, e, a)
                continue
            if e.appli is MUSIQUE:
                self._dessiner_musique(p, pill, e, a)
                continue
            if e.appli is SON or e.appli is RESEAU:
                self._dessiner_statut(p, pill, e, a)
                continue
            rect = self._rect_icone(e, pill)
            p.setOpacity(a)
            if e.pixmap is not None:
                p.drawPixmap(rect, e.pixmap, QRectF(e.pixmap.rect()))
            # petit point lumineux sous les applis ouvertes
            pt = e.point.valeur * a
            if pt > 0.01:
                centre = QPointF(pill.center().x() + e.x.valeur, pill.bottom() - self.pad_bas * 0.42)
                halo = QRadialGradient(centre, 6.0)
                halo.setColorAt(0.0, theme.reflet(int(150 * pt)))
                halo.setColorAt(0.5, QColor(200, 225, 255, int(55 * pt)))
                halo.setColorAt(1.0, QColor(200, 225, 255, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(centre, 6.0, 6.0)
                p.setBrush(theme.encre(int(240 * pt)))
                p.drawEllipse(centre, 2.2, 2.2)
            if e.pastille.valeur > 0.01:
                self._dessiner_pastille(p, rect, e)
            p.setOpacity(1.0)

    def _dessiner_horloge(self, p, pill, e, a):
        t = time.localtime()
        cx = pill.center().x() + e.x.valeur
        p.save()
        p.setOpacity(a)
        s = e.appui.valeur
        p.translate(cx, pill.center().y())
        p.scale(s, s)
        heure = QFont(self.police)
        heure.setPixelSize(max(11, int(self.t * 0.42)))
        heure.setWeight(QFont.Weight.DemiBold)
        date = QFont(self.police)
        date.setPixelSize(max(9, int(self.t * 0.28)))
        date.setWeight(QFont.Weight.Normal)
        lg = self.t * 1.5
        h1 = QFontMetricsF(heure).height()
        h2 = QFontMetricsF(date).height()
        haut = -(h1 + h2) / 2
        p.setFont(heure)
        p.setPen(theme.encre_douce(240))
        p.drawText(QRectF(-lg / 2, haut, lg, h1), Qt.AlignmentFlag.AlignCenter, f"{t.tm_hour:02d}:{t.tm_min:02d}")
        p.setFont(date)
        p.setPen(theme.gris(150))
        p.drawText(QRectF(-lg / 2, haut + h1 - 1, lg, h2), Qt.AlignmentFlag.AlignCenter,
                   f"{JOURS[t.tm_wday][:3]}. {t.tm_mday} {MOIS_COURTS[t.tm_mon - 1]}")
        p.restore()

    # --- pastille rouge des notifications (comme sur iPhone)
    def _dessiner_pastille(self, p, rect, e):
        s = max(0.0, e.pastille.valeur)
        n = e.pastille_n
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        if n > 0:
            texte = str(n) if n < 100 else "99+"
            police = QFont(self.police)
            police.setPixelSize(max(9, int(self.t * 0.30)))
            police.setWeight(QFont.Weight.Bold)
            h = self.t * 0.44
            w = max(h, QFontMetricsF(police).horizontalAdvance(texte) + h * 0.55)
        else:
            texte, h = "", self.t * 0.26
            w = h
        centre = QPointF(rect.right() - rect.width() * 0.10, rect.top() + rect.height() * 0.10)
        p.translate(centre)
        p.scale(s, s)
        forme = QRectF(-w / 2, -h / 2, w, h)
        p.setBrush(QColor(0, 0, 0, 70))                             # petite ombre
        p.drawRoundedRect(forme.adjusted(-0.5, 0.5, 0.5, 1.5), h / 2, h / 2)
        degrade = QLinearGradient(forme.topLeft(), forme.bottomLeft())
        degrade.setColorAt(0.0, QColor(255, 92, 80))
        degrade.setColorAt(1.0, QColor(230, 38, 30))
        p.setBrush(degrade)
        p.drawRoundedRect(forme, h / 2, h / 2)
        if texte:
            p.setFont(police)
            p.setPen(theme.encre(255))
            p.drawText(forme, Qt.AlignmentFlag.AlignCenter, texte)
        p.restore()

    # --- mini-lecteur musique
    def _dessiner_musique(self, p, pill, e, a):
        m = self.musique
        if not m:
            return
        t = self.t
        pochette, zone_texte, boutons = self._geometrie_musique(e, pill)
        p.save()
        p.setOpacity(a)
        # pochette arrondie
        rayon = pochette.width() * 0.24
        forme = QPainterPath()
        forme.addRoundedRect(pochette, rayon, rayon)
        p.save()
        p.setClipPath(forme)
        if self._pochette is not None:
            p.drawPixmap(pochette, self._pochette, QRectF(self._pochette.rect()))
        else:
            fond = QLinearGradient(pochette.topLeft(), pochette.bottomRight())
            fond.setColorAt(0, QColor(70, 74, 92))
            fond.setColorAt(1, QColor(28, 30, 40))
            p.fillPath(forme, fond)
            self._glyphe_note(p, pochette.center(), pochette.width() * 0.5)
        p.restore()
        p.setPen(QPen(theme.encre(40), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(pochette.adjusted(0.5, 0.5, -0.5, -0.5), rayon, rayon)

        # titre + artiste
        titre = QFont(self.police)
        titre.setPixelSize(max(10, int(t * 0.34)))
        titre.setWeight(QFont.Weight.DemiBold)
        artiste = QFont(self.police)
        artiste.setPixelSize(max(9, int(t * 0.29)))
        artiste.setWeight(QFont.Weight.Normal)
        f1, f2 = QFontMetricsF(titre), QFontMetricsF(artiste)
        larg = zone_texte.width()
        lignes = [(titre, f1, m["titre"], theme.encre_douce(240))]
        if m.get("artiste"):
            lignes.append((artiste, f2, m["artiste"], theme.gris(150)))
        hauteur = sum(fm.height() for _, fm, _, _ in lignes)
        y = zone_texte.center().y() - hauteur / 2
        for police, fm, texte, couleur in lignes:
            p.setFont(police)
            p.setPen(couleur)
            p.drawText(QRectF(zone_texte.left(), y, larg, fm.height()),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(texte, Qt.TextElideMode.ElideRight, larg))
            y += fm.height() - 1

        # boutons ⏮ ⏯ ⏭
        survole = self._survole is e
        for zone, r in boutons.items():
            appuye = self._appuye is e and self._zone_appui == zone
            if (survole and self._zone_survol == zone) or appuye:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.encre(60 if appuye else 30))
                p.drawEllipse(r.center(), r.width() * 0.48, r.width() * 0.48)
            taille = r.width() * (0.46 if zone == "lecture" else 0.36) * (0.88 if appuye else 1.0)
            self._glyphe_lecteur(p, zone, r.center(), taille, bool(m["en_lecture"]))
        p.restore()

    @staticmethod
    def _glyphe_lecteur(p, zone, c, s, en_lecture):
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.encre_douce(235))
        p.translate(c)

        def triangle(x0, x1, h):
            chemin = QPainterPath()
            chemin.moveTo(x0, -h)
            chemin.lineTo(x1, 0)
            chemin.lineTo(x0, h)
            chemin.closeSubpath()
            return chemin

        h = s / 2
        if zone == "lecture":
            if en_lecture:                                    # pause : deux barres
                p.drawRoundedRect(QRectF(-h * 0.78, -h, h * 0.56, 2 * h), h * 0.18, h * 0.18)
                p.drawRoundedRect(QRectF(h * 0.22, -h, h * 0.56, 2 * h), h * 0.18, h * 0.18)
            else:                                             # lecture : un triangle
                p.drawPath(triangle(-h * 0.7, h * 0.95, h))
        else:
            if zone == "precedent":
                p.scale(-1, 1)
            p.drawPath(triangle(-h, 0, h * 0.8))
            p.drawPath(triangle(0, h, h * 0.8))
            p.drawRoundedRect(QRectF(h * 0.95, -h * 0.8, h * 0.22, h * 1.6), h * 0.08, h * 0.08)
        p.restore()

    @staticmethod
    def _glyphe_note(p, c, s):
        """Une note de musique, quand il n'y a pas de pochette."""
        p.save()
        p.translate(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.encre(200))
        p.drawEllipse(QPointF(-s * 0.18, s * 0.28), s * 0.2, s * 0.15)
        p.drawRect(QRectF(-s * 0.02, -s * 0.38, s * 0.07, s * 0.66))
        chemin = QPainterPath()
        chemin.moveTo(-s * 0.02, -s * 0.38)
        chemin.quadTo(s * 0.25, -s * 0.30, s * 0.30, -s * 0.05)
        chemin.quadTo(s * 0.18, -s * 0.18, s * 0.05, -s * 0.18)
        chemin.closeSubpath()
        p.drawPath(chemin)
        p.restore()

    # --- son et réseau
    def _dessiner_statut(self, p, pill, e, a):
        t = self.t
        cx = pill.center().x() + e.x.valeur
        cy = pill.top() + self.pad_haut + t / 2
        p.save()
        p.setOpacity(a)
        s = e.appui.valeur
        p.translate(cx, cy)
        p.scale(s, s)
        if self._survole is e:                                     # léger halo au survol
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.encre(26))
            p.drawEllipse(QPointF(0, 0), t * 0.38, t * 0.38)
        taille = t * 0.48
        if e.appli is SON and self.son_etat is not None:
            vol, muet, _nom, casque = self.son_etat
            self._glyphe_son(p, taille, vol, muet, casque)
        elif e.appli is RESEAU and self.reseau_etat:
            self._glyphe_reseau(p, taille, self.reseau_etat)
        p.restore()

    @staticmethod
    def _stylo(alpha=235, largeur=1.6):
        stylo = QPen(theme.encre_douce(alpha), largeur)
        stylo.setCapStyle(Qt.PenCapStyle.RoundCap)
        stylo.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return stylo

    def _glyphe_son(self, p, s, vol, muet, casque):
        h = s / 2
        blanc = theme.encre_douce(235)
        if casque:
            p.setPen(self._stylo(235, max(1.6, s * 0.09)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(-h * 0.85, -h * 0.85, h * 1.7, h * 1.7), 0, 180 * 16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(blanc)
            for signe in (-1, 1):
                p.drawRoundedRect(QRectF(signe * h * 0.85 - h * 0.22, -h * 0.05, h * 0.44, h * 0.85),
                                  h * 0.16, h * 0.16)
            if muet:
                p.setPen(self._stylo(240, max(1.8, s * 0.1)))
                p.drawLine(QPointF(-h, -h), QPointF(h, h))
            return
        # haut-parleur
        p.translate(-h * 0.35, 0)
        corps = QPainterPath()
        corps.moveTo(-h * 0.62, -h * 0.30)
        corps.lineTo(-h * 0.28, -h * 0.30)
        corps.lineTo(h * 0.12, -h * 0.72)
        corps.lineTo(h * 0.12, h * 0.72)
        corps.lineTo(-h * 0.28, h * 0.30)
        corps.lineTo(-h * 0.62, h * 0.30)
        corps.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(blanc)
        p.drawPath(corps)
        if muet:
            p.setPen(self._stylo(235, max(1.6, s * 0.09)))
            p.drawLine(QPointF(h * 0.42, -h * 0.28), QPointF(h * 0.98, h * 0.28))
            p.drawLine(QPointF(h * 0.42, h * 0.28), QPointF(h * 0.98, -h * 0.28))
            return
        actives = 0 if vol <= 0.001 else (1 if vol < 0.34 else (2 if vol < 0.67 else 3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i, r in enumerate((h * 0.42, h * 0.78, h * 1.14)):
            p.setPen(self._stylo(235 if i < actives else 55, max(1.5, s * 0.085)))
            p.drawArc(QRectF(h * 0.12 - r, -r, 2 * r, 2 * r), -40 * 16, 80 * 16)

    def _glyphe_reseau(self, p, s, r):
        h = s / 2
        if r["type"] == "cable":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.encre_douce(235 if r["internet"] else 120))
            p.drawRoundedRect(QRectF(-h * 0.32, -h * 0.9, h * 0.64, h * 0.52), h * 0.1, h * 0.1)
            for x in (-h * 0.75, h * 0.11):
                p.drawRoundedRect(QRectF(x, h * 0.38, h * 0.64, h * 0.52), h * 0.1, h * 0.1)
            p.setPen(self._stylo(235 if r["internet"] else 120, max(1.4, s * 0.075)))
            p.drawLine(QPointF(0, -h * 0.38), QPointF(0, h * 0.1))
            p.drawLine(QPointF(-h * 0.43, h * 0.1), QPointF(h * 0.43, h * 0.1))
            p.drawLine(QPointF(-h * 0.43, h * 0.1), QPointF(-h * 0.43, h * 0.38))
            p.drawLine(QPointF(h * 0.43, h * 0.1), QPointF(h * 0.43, h * 0.38))
            return
        # Wi-Fi : 3 arcs + un point, les arcs s'allument selon le signal
        barres = r["barres"] if r["type"] == "wifi" else 0
        actifs = 0 if barres <= 0 else (1 if barres <= 1 else (2 if barres <= 3 else 3))
        base = QPointF(0, h * 0.72)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i, rayon in enumerate((h * 0.62, h * 1.05, h * 1.48)):
            allume = i < actifs and r["type"] == "wifi"
            p.setPen(self._stylo(235 if allume else 55, max(1.6, s * 0.09)))
            p.drawArc(QRectF(base.x() - rayon, base.y() - rayon, 2 * rayon, 2 * rayon), 50 * 16, 80 * 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.encre_douce(235 if r["type"] == "wifi" else 70))
        p.drawEllipse(base, h * 0.14, h * 0.14)
        if r["type"] != "wifi":                                    # pas de connexion : barré
            p.setPen(self._stylo(220, max(1.6, s * 0.09)))
            p.drawLine(QPointF(-h * 0.8, -h * 0.75), QPointF(h * 0.8, h * 0.75))

    def _tic_minute(self):
        """Redessine l'heure pile à chaque nouvelle minute (1 réveil par minute, rien de plus)."""
        if self.afficher_heure and self._visible:
            self.update()
        self._minuteur_heure.start(int(60000 - (time.time() % 60) * 1000) + 50)

    def _dessiner_bulle(self, p, pill):
        op = self.bulle_opacite.valeur
        if op <= 0.01 or not self.bulle_texte:
            return
        p.save()
        p.setFont(self.police)
        fm = QFontMetricsF(self.police)
        largeur = fm.horizontalAdvance(self.bulle_texte) + 26
        hauteur = fm.height() + 12
        e = self.bulle_element
        haut_icone = self._rect_icone(e, pill).top() if (e is not None and e in self.elements) else pill.top()
        y = haut_icone - 10 - hauteur + (1 - op) * 6       # monte légèrement en apparaissant
        rect = QRectF(self.bulle_x.valeur - largeur / 2, y, largeur, hauteur)
        rect.moveLeft(max(4, min(self.width() - largeur - 4, rect.left())))
        r = hauteur / 2
        p.setOpacity(op)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(1, 5):                                 # ombre douce
            p.setBrush(QColor(0, 0, 0, 10))
            p.drawRoundedRect(rect.adjusted(-i, -i + 2, i, i + 2), r + i, r + i)
        p.setBrush(theme.fond(215))
        p.drawRoundedRect(rect, r, r)
        brillance = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        brillance.setColorAt(0, theme.reflet(40))
        brillance.setColorAt(1, theme.reflet(0))
        p.setBrush(brillance)
        p.drawRoundedRect(rect, r, r)
        bord = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bord.setColorAt(0, theme.reflet(120))
        bord.setColorAt(1, theme.reflet(25))
        p.setPen(QPen(bord, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), r, r)
        p.setPen(theme.encre(235))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.bulle_texte)
        p.restore()


# ==========================================================================
# Le module « Dock » tel que vu par aura.py
# (les futurs modules — tableau de bord, Dynamic Island — auront la même forme)
# ==========================================================================
class Dock:
    """Un dock par écran (ou seulement sur l'écran principal, au choix dans config.json)."""

    def __init__(self, noyau):
        self.noyau = noyau
        self.fenetres = {}

    def demarrer(self):
        app = QGuiApplication.instance()
        app.screenAdded.connect(lambda _e: self._reconstruire())
        app.screenRemoved.connect(lambda _e: self._reconstruire())
        app.primaryScreenChanged.connect(lambda _e: self._reconstruire())
        self.noyau.config_changee.connect(self._reconstruire)
        self.noyau.config_changee.connect(self._regler_touche_windows)
        self.noyau.services["dock"] = self
        self._clavier = None
        self._reconstruire()
        self._regler_touche_windows()

    def _regler_touche_windows(self):
        """Touche Windows seule → lanceur Aura (réglage touche_windows_ouvre_aura)."""
        voulu = bool(self.noyau.reglage("touche_windows_ouvre_aura"))
        if voulu and self._clavier is None:
            self._clavier = wa.CrochetToucheWindows(
                lambda: QTimer.singleShot(0, self.ouvrir_lanceur_ici),
                raccourcis={0x41: lambda: QTimer.singleShot(0, lambda: self.ouvrir_panneau_ici("centre_controle")),
                            0x4E: lambda: QTimer.singleShot(0, lambda: self.ouvrir_panneau_ici("calendrier")),
                            0x51: lambda: QTimer.singleShot(0, self.ouvrir_tableau_ici),          # Win+Q
                            0x53: self._win_s,                                                     # Win+S / Win+Maj+S
                            0x45: self._win_e,                                                     # Win+E → explorateur Aura
                            0x52: self._win_r,                                                     # Win+Maj+R (Win+R reste à Windows)
                            0x57: lambda: QTimer.singleShot(0, self.ouvrir_volet_ici),            # Win+W
                            0x44: lambda: QTimer.singleShot(0, self.montrer_accueil),             # Win+D
                            0x25: lambda: self._service_plus_tard("aimant", "fleche", 0x25),      # Win+flèches
                            0x26: lambda: self._service_plus_tard("aimant", "fleche", 0x26),
                            0x27: lambda: self._service_plus_tard("aimant", "fleche", 0x27),
                            0x28: lambda: self._service_plus_tard("aimant", "fleche", 0x28)},
                touches=self.noyau.services.setdefault("touches", {}),
                alt_tab=self.noyau.services.setdefault("alt_tab", {}))       # rempli par alttab.py     # rempli par l'île (touches volume)
        elif not voulu and self._clavier is not None:
            self._clavier.arreter()
            self._clavier = None

    def _service_plus_tard(self, nom, methode, *args):
        """Appelle un autre module (aimant, capture…) juste après le crochet clavier, s'il est là."""
        svc = self.noyau.services.get(nom)
        if svc is not None:
            QTimer.singleShot(0, lambda: getattr(svc, methode)(*args))

    def _win_s(self):
        if wa.touche_enfoncee(0x10) and self.noyau.services.get("capture") is not None:      # Win+Maj+S
            self._service_plus_tard("capture", "commencer")
        else:
            QTimer.singleShot(0, self.ouvrir_tableau_ici)                                     # Win+S

    def _win_e(self):
        if self.noyau.services.get("explorateur") is None:
            return False                                                                      # explorateur Windows
        self._service_plus_tard("explorateur", "ouvrir")

    def _win_r(self):
        if not wa.touche_enfoncee(0x10) or self.noyau.services.get("video") is None:
            return False                                                                      # Win+R normal → Windows
        self._service_plus_tard("video", "basculer")

    def _fenetre_ici(self):
        ecran = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        return self.fenetres.get(ecran) or next(iter(self.fenetres.values()), None)

    def ouvrir_panneau_ici(self, nom):
        """Win+A → centre de contrôle, Win+N → calendrier (les nôtres, pas ceux de Windows)."""
        f = self._fenetre_ici()
        if f is not None:
            f.ouvrir_panneau(nom)

    def ouvrir_tableau_ici(self):
        """Win+Q → l'accueil devant, recherche prête."""
        tableau = self.noyau.services.get("tableau_de_bord")
        if tableau is not None:
            tableau.montrer_recherche()

    def montrer_accueil(self):
        """Win+D → tout se réduit et l'accueil Aura apparaît (encore une fois → tout revient)."""
        tableau = self.noyau.services.get("tableau_de_bord")
        if tableau is not None:
            tableau.basculer()
        else:
            wa.raccourci_windows("D")

    def ouvrir_volet_ici(self):
        """Win+W → volet de widgets de gauche (à la place des widgets Windows)."""
        volets = self.noyau.services.get("volets")
        if volets is not None:
            volets.basculer("gauche")

    def ouvrir_source_musique(self):
        f = self._fenetre_ici()
        if f is not None:
            f._ouvrir_source_musique()

    def ouvrir_lanceur_ici(self):
        """Ouvre le lanceur sur l'écran où se trouve la souris."""
        ecran = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        f = self.fenetres.get(ecran) or next(iter(self.fenetres.values()), None)
        if f is not None:
            f.ouvrir_lanceur()

    def _ecrans_voulus(self):
        if self.noyau.reglage("dock_sur_tous_les_ecrans"):
            return list(QGuiApplication.screens())
        return [QGuiApplication.primaryScreen()]

    def _reconstruire(self):
        voulus = self._ecrans_voulus()
        for ecran in list(self.fenetres):
            if ecran not in voulus:
                self.fenetres.pop(ecran).fermer()
        for ecran in voulus:
            if ecran not in self.fenetres:
                f = FenetreDock(self.noyau, ecran)
                self.fenetres[ecran] = f
                f.lancer()

    def arreter(self):
        if self._clavier is not None:
            self._clavier.arreter()
            self._clavier = None
        for f in self.fenetres.values():
            f.fermer()
        self.fenetres = {}
