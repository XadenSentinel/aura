# -*- coding: utf-8 -*-
"""
accueil_dashboard.py — L'accueil d'Aura façon « dashboard » : des tuiles de verre posées sur le marbre.

    ┌ Bonsoir Enzo ─────────── [ Rechercher une appli ou sur le web ] ── Mode jeu · Capture · Fichiers ┐
    │ Heure         │ Musique (grosse pochette, ⏮ ⏯ ⏭)     │ Performances (CPU, mémoire, carte graph.)│
    │ Reprendre : ton dernier jeu (Jouer, Stats)  │ Discord   │ Activité (les applis qui mangent)          │
    │ Applis : catégories en pastilles, puis la grille (défile à la molette)                              │
    └─────────────────────────────────────────────────────────────────────────────────────────────────────┘

C'est une variante de tableau_de_bord.Accueil : même fenêtre collée au bureau, même « scène » gardée en
mémoire, mêmes menus (clic droit), même glisser d'une appli sur une catégorie. Seule la disposition change.
Réglage accueil_style : "dashboard" (défaut) ou "colonnes" (l'ancien accueil en 3 colonnes).
"""

import ctypes
import logging
import os
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QIcon, QLinearGradient, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QLineEdit

import theme
import tableau_de_bord as tdb
from tableau_de_bord import (BLANC, GRIS, GRIS_PALE, JOURS, MOIS, STYLE_RECHERCHE, dessiner_courbe, glyphe_champ,
                             plaque_verre, police, taille_memoire)

log = logging.getLogger("aura")

ROUGE = QColor(255, 118, 108)
VERT = QColor(67, 209, 122)
BLURPLE = QColor(88, 101, 242)


def prenom_windows():
    """Le prénom affiché par Windows (« Enzo P. » → « Enzo »), sinon rien."""
    try:
        taille = ctypes.c_ulong(256)
        buf = ctypes.create_unicode_buffer(256)
        if ctypes.windll.secur32.GetUserNameExW(3, buf, ctypes.byref(taille)) and buf.value.strip():   # NameDisplay
            return buf.value.strip().split()[0].capitalize()
    except Exception:
        pass
    return ""


def bonjour():
    h = time.localtime().tm_hour
    return "Bonne nuit" if h < 5 else "Bonjour" if h < 18 else "Bonsoir"


def arrondi(p, r, rayon, couleur):
    f = QPainterPath()
    f.addRoundedRect(r, rayon, rayon)
    p.fillPath(f, couleur)
    return f


def etiquette(p, r, txt, k, couleur=None):
    """Le petit titre en capitales en haut d'une tuile."""
    f = police(11.5 * k, gras=True)
    f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.8 * k)
    p.setFont(f)
    p.setPen(couleur or theme.encre_douce(120))
    p.drawText(r, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, txt.upper())


def ecrire(p, r, txt, fnt, couleur, align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
           coupe=Qt.TextElideMode.ElideRight):
    p.setFont(fnt)
    p.setPen(couleur)
    p.drawText(r, align, QFontMetricsF(fnt).elidedText(txt or "", coupe, max(0.0, r.width())))


class AccueilDashboard(tdb.Accueil):
    """L'accueil en tuiles. Hérite de tout le reste de l'accueil classique."""

    def __init__(self, gestion, ecran):
        super().__init__(gestion, ecran)
        self.web.hide()
        self.recherche.setPlaceholderText("Rechercher une appli, ou sur le web avec Entrée")
        self.tuiles = {}
        self._prenom = None
        self._dc_branche = False
        self._jaquette_jeu = (None, None)            # (chemin, QPixmap)
        self._lignes_taches = []

    # ------------------------------------------------------------------ géométrie
    def _regler_echelle(self):
        super()._regler_echelle()
        k = self.k
        self.recherche.setStyleSheet(STYLE_RECHERCHE % {"r": int(26 * k), "f": int(15 * k), "p": int(16 * k)})
        for a in self.recherche.actions():
            self.recherche.removeAction(a)
        self.recherche.addAction(QIcon(glyphe_champ("loupe", int(22 * k), self.devicePixelRatioF())),
                                 QLineEdit.ActionPosition.LeadingPosition)

    def _marge(self):
        return 48 * self.k

    def _calculer_tuiles(self):
        k, m = self.k, self._marge()
        w, h = self.width(), self.height()
        gap = 18 * k
        haut = m + 56 * k + 26 * k
        bas = h - 110 * k
        colw = (w - 2 * m - 11 * gap) / 12

        def cel(col, n, y, hh):
            return QRectF(m + col * (colw + gap), y, n * colw + (n - 1) * gap, hh)

        h1 = max(200 * k, min(250 * k, (bas - haut) * 0.30))
        h2 = max(190 * k, min(236 * k, (bas - haut) * 0.28))
        y2 = haut + h1 + gap
        y3 = y2 + h2 + gap
        self.tuiles = {
            "heure": cel(0, 3, haut, h1), "musique": cel(3, 5, haut, h1), "perf": cel(8, 4, haut, h1),
            "jeu": cel(0, 5, y2, h2), "discord": cel(5, 3, y2, h2), "activite": cel(8, 4, y2, h2),
            "applis": cel(0, 12, y3, max(120 * k, bas - y3)),
        }
        self._barre = QRectF(m, m, w - 2 * m, 56 * k)

    def _col_gauche(self):                         # le clic droit « fond » marche dans la tuile des applis
        return self.tuiles.get("applis", QRectF())

    def _col_droite(self):
        return self.tuiles.get("perf", QRectF()).united(self.tuiles.get("activite", QRectF()))

    def _col_milieu(self):
        return self.tuiles.get("applis", QRectF())

    def _rect_heure(self):                         # repeint par la minuterie et quand la musique / météo change
        return self.tuiles.get("heure", QRectF()).united(self.tuiles.get("musique", QRectF())).united(
            getattr(self, "_barre", QRectF()))

    def _cartes_droite(self):                      # les plaques de verre dessinées UNE fois dans le fond
        return list(self.tuiles.values())

    def _zone_grille(self):
        t, k = self.tuiles.get("applis"), self.k
        if t is None:
            return QRectF()
        return QRectF(t.left() + 18 * k, t.top() + 78 * k, t.width() - 36 * k, t.height() - 88 * k)

    # ------------------------------------------------------------------ disposition
    def disposer(self):
        g, k = self.gestion, self.k
        self._calculer_tuiles()
        self.zones = {}
        b = self._barre
        # --- barre du haut : boutons à droite, recherche au milieu
        x = b.right()
        for cle, nom in (("fichiers", "Fichiers"), ("capture", "Capture"), ("mode_jeu", "Mode jeu")):
            lw = QFontMetricsF(police(13.5 * k, gras=True)).horizontalAdvance(nom) + 36 * k
            self.zones["haut:" + cle] = QRectF(x - lw, b.center().y() - 20 * k, lw, 40 * k)
            x -= lw + 10 * k
        gauche = b.left() + 400 * k
        lr = min(820 * k, x - 30 * k - gauche)
        self.recherche.setGeometry(int(gauche + (x - 30 * k - gauche - lr) / 2), int(b.center().y() - 26 * k),
                                   int(lr), int(52 * k))
        # --- musique : ⏮ ⏯ ⏭
        mu = self.tuiles["musique"]
        pad = 22 * k
        cote = mu.height() - 2 * pad
        tx = mu.left() + pad + cote + 22 * k
        yb = mu.bottom() - pad - 46 * k
        self.zones["mus_prec"] = QRectF(tx, yb + 4 * k, 40 * k, 40 * k)
        self.zones["vivant_musique"] = QRectF(tx + 50 * k, yb - 2 * k, 50 * k, 50 * k)
        self.zones["mus_suiv"] = QRectF(tx + 110 * k, yb + 4 * k, 40 * k, 40 * k)
        # --- jeu : Jouer / Stats
        j = self.tuiles["jeu"]
        self.zones["jeu_jouer"] = QRectF(j.left() + 24 * k, j.bottom() - 24 * k - 44 * k, 110 * k, 44 * k)
        self.zones["jeu_stats"] = QRectF(j.left() + 24 * k + 122 * k, j.bottom() - 24 * k - 44 * k, 136 * k, 44 * k)
        # --- discord : micro / casque
        d = self.tuiles["discord"]
        self.zones["dc_micro"] = QRectF(d.right() - 20 * k - 76 * k, d.top() + 16 * k, 36 * k, 30 * k)
        self.zones["dc_casque"] = QRectF(d.right() - 20 * k - 36 * k, d.top() + 16 * k, 36 * k, 30 * k)
        # --- applis : les catégories en pastilles
        t = self.tuiles["applis"]
        x, y = t.left() + 24 * k, t.top() + 20 * k
        x += QFontMetricsF(police(11.5 * k, gras=True)).horizontalAdvance("APPLIS") + 26 * k
        fnt = QFontMetricsF(police(13 * k, gras=True))
        for cat in g.onglets():
            lw = fnt.horizontalAdvance(cat["nom"]) + 34 * k
            if x + lw > t.right() - 70 * k:
                break
            self.zones["ong:" + cat["cle"]] = QRectF(x, y, lw, 36 * k)
            x += lw + 8 * k
        self.zones["ajouter"] = QRectF(x, y, 36 * k, 36 * k)
        # --- activité : les lignes cliquables
        self._disposer_taches()
        # --- la grille (comme l'accueil classique)
        filtre = self.recherche.text().strip().lower()
        zone = self._zone_grille()
        cw, ch = 104 * k, 104 * k
        cols = max(1, int(zone.width() // cw))
        self.mode_bureau = not filtre and g.onglet == "_fichiers" and g.bureau is not None
        if filtre:
            self.visibles = [i for i, a in enumerate(g.applis) if filtre in a["_cle"]]
            self.visibles.sort(key=lambda i: (not g.applis[i]["_cle"].startswith(filtre), g.applis[i].get("cachee", False)))
        elif self.mode_bureau:
            self.visibles = list(range(len(g.bureau.fichiers)))
        else:
            self.visibles = g.membres(g.onglet)
        x0 = zone.left() + (zone.width() - cols * cw) / 2
        self._x_grille = x0
        prefixe = "fic" if self.mode_bureau else "app"
        for n, i in enumerate(self.visibles):
            self.zones[f"{prefixe}:{i}"] = QRectF(x0 + (n % cols) * cw, zone.top() + (n // cols) * ch - self._defil, cw, ch)
        lignes = -(-len(self.visibles) // cols) if self.visibles else 0
        self._defil_max = max(0.0, lignes * ch - zone.height() + 10 * k)
        self._brancher_discord()
        self.update()

    def _disposer_taches(self):
        a, k = self.tuiles.get("activite"), self.k
        if a is None:
            return
        s = self.gestion.surveillance
        y = a.top() + 52 * k
        hl = 34 * k
        self._lignes_taches = []
        for n, pr in enumerate(s.processus if s else []):
            if y + hl > a.bottom() - 12 * k:
                break
            r = QRectF(a.left() + 12 * k, y, a.width() - 24 * k, hl)
            self.zones[f"tache:{n}"] = r
            self._lignes_taches.append((r, pr))
            y += hl

    def surveillance_maj(self):
        self._disposer_taches_sans_effacer()
        self.update(self._col_droite().adjusted(-4, -4, 4, 4).toRect())

    def _brancher_discord(self):
        if self._dc_branche:
            return
        dc = self._discord()
        if dc is not None:
            dc.change.connect(lambda: self.update(self.tuiles.get("discord", QRectF()).toAlignedRect()))
            self._dc_branche = True

    def _discord(self):
        ile = self.gestion.noyau.services.get("ile")
        return getattr(getattr(ile, "module", None), "discord", None)

    def _zone_sous(self, pos):
        z = super()._zone_sous(pos)
        if z is None:
            return None
        if z in ("mus_prec", "vivant_musique", "mus_suiv"):
            v = self.gestion.vivant
            if v is None or not (v.musique or {}).get("titre"):
                return None
        elif z in ("dc_micro", "dc_casque"):
            dc = self._discord()
            if dc is None or not dc.connecte:
                return None
        elif z == "jeu_jouer":
            if self._dernier_jeu()[1] is None:
                return None
        elif z == "jeu_stats":
            if self._dernier_jeu()[0] is None:
                return None
        return z

    # ------------------------------------------------------------------ actions
    def _lancer_premiere(self):
        if self.recherche.text().strip() and not self.visibles:
            self.web.setText(self.recherche.text())        # aucune appli : on cherche sur le web
            self.recherche.clear()
            self._chercher_web()
            return
        super()._lancer_premiere()

    def _dernier_jeu(self):
        st = self.gestion.noyau.services.get("stats")
        if st is None:
            return None, None
        try:
            jeux = st.resume()["jeux"]
        except Exception:
            return None, None
        if not jeux:
            return None, None
        dernier = max(jeux, key=lambda j: j["dernier"])
        nom = dernier["jeu"].casefold()
        g = self.gestion
        appli = next((i for i, a in enumerate(g.applis) if a["nom"].casefold() == nom), None)
        if appli is None:
            appli = next((i for i, a in enumerate(g.applis) if nom in a["nom"].casefold() or a["nom"].casefold() in nom), None)
        return dernier, appli

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._glisse is None:
            z = self._zone_sous(event.position())
            if z is not None and z == self._appui:
                noyau = self.gestion.noyau
                if z == "haut:mode_jeu":
                    ile = noyau.services.get("ile")
                    module = getattr(ile, "module", None)
                    if module is not None:
                        module.basculer_mode_jeu()
                    else:
                        noyau.mode_jeu = not getattr(noyau, "mode_jeu", False)
                    self._appui = None
                    self.update(self._barre.toAlignedRect())
                    return
                actions = {
                    "haut:capture": lambda: getattr(noyau.services.get("capture"), "commencer", lambda: None)(),
                    "haut:fichiers": lambda: getattr(noyau.services.get("explorateur"), "ouvrir",
                                                     lambda: os.startfile(os.path.expanduser("~")))(),
                    "mus_prec": lambda: getattr(noyau.services.get("systeme"), "precedent", lambda: None)(),
                    "mus_suiv": lambda: getattr(noyau.services.get("systeme"), "suivant", lambda: None)(),
                    "jeu_stats": lambda: getattr(noyau.services.get("stats"), "ouvrir", lambda: None)(),
                    "jeu_jouer": self._jouer,
                    "dc_micro": lambda: getattr(self._discord(), "basculer_micro", lambda: None)(),
                    "dc_casque": lambda: getattr(self._discord(), "basculer_casque", lambda: None)(),
                }
                if z in actions:
                    self._appui = None
                    self._repeindre(z)
                    QTimer.singleShot(0, actions[z])
                    return
        super().mouseReleaseEvent(event)

    def _jouer(self):
        _j, appli = self._dernier_jeu()
        if appli is not None:
            self.gestion.lancer(appli)

    # ------------------------------------------------------------------ dessin
    def _peindre_contenu(self, p, er, dpr):
        from PySide6.QtGui import QPainter
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        df = self._dpr_fond
        p.drawPixmap(er, self._fond, QRectF(er.left() * df, er.top() * df, er.width() * df, er.height() * df))
        t = self.tuiles
        if er.intersects(self._barre):
            self._dessiner_barre(p)
        for nom, fn in (("heure", self._t_heure), ("musique", self._t_musique), ("perf", self._t_perf),
                        ("jeu", self._t_jeu), ("discord", self._t_discord), ("activite", self._t_activite)):
            if er.intersects(t[nom]):
                p.save()
                p.setClipRect(t[nom], Qt.ClipOperation.IntersectClip)
                try:
                    fn(p, t[nom])
                except Exception as e:                 # une tuile qui plante ne doit pas tout casser
                    log.warning("Accueil : tuile %s (%s).", nom, e)
                p.restore()
        if er.intersects(t["applis"]):
            self._t_applis(p, t["applis"])
            p.save()
            p.setClipRect(self._zone_grille().adjusted(-20, -6, 20, 6), Qt.ClipOperation.IntersectClip)
            self._dessiner_grille(p)
            p.restore()
            for r, bande in self._fondus or []:
                if r.intersects(er):
                    p.drawPixmap(r.topLeft(), bande)
            self._dessiner_barre_defil(p)

    def _pastille(self, p, r, nom, actif, survol, fnt=None):
        k = self.k
        rayon = r.height() / 2
        if actif:
            arrondi(p, r, rayon, theme.encre_douce(235))
        else:
            arrondi(p, r, rayon, theme.reflet(34 if survol else 14))
            p.setPen(QPen(theme.encre(44 if survol else 26), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rayon, rayon)
        p.setFont(fnt or police(13 * k, gras=True))
        p.setPen(theme.contraire(255) if actif else theme.encre_douce(225 if survol else 200))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, nom)

    def _dessiner_barre(self, p):
        k, b = self.k, self._barre
        if self._prenom is None:
            self._prenom = (self.gestion.noyau.reglage("prenom") or "").strip() or prenom_windows()
        salut = f"{bonjour()} {self._prenom}".strip()
        ecrire(p, QRectF(b.left(), b.top() - 2 * k, 390 * k, 34 * k), salut, police(28 * k, gras=True), theme.encre_douce(245))
        t = time.localtime()
        ligne = f"{JOURS[t.tm_wday].capitalize()} {t.tm_mday} {MOIS[t.tm_mon - 1]}"
        v = self.gestion.vivant
        if v is not None and v.meteo:
            ligne += f"  ·  {round(v.meteo['temp'])}°"
            ville = v.ville()
            if ville:
                ligne += f" à {ville.split(',')[0].strip().capitalize()}"
        ecrire(p, QRectF(b.left(), b.top() + 34 * k, 390 * k, 20 * k), ligne, police(14 * k), theme.encre_douce(140))
        jeu = bool(getattr(self.gestion.noyau, "mode_jeu", False))
        for cle, nom in (("mode_jeu", "Mode jeu"), ("capture", "Capture"), ("fichiers", "Fichiers")):
            z = self.zones.get("haut:" + cle)
            if z is not None:
                self._pastille(p, z, nom, cle == "mode_jeu" and jeu, self._survol == "haut:" + cle,
                               police(13.5 * k, gras=True))

    def _t_heure(self, p, r):
        k = self.k
        pad = 24 * k
        etiquette(p, QRectF(r.left() + pad, r.top() + 18 * k, r.width(), 20 * k), "Heure", k)
        f = police(min(96 * k, r.height() * 0.42))
        f.setWeight(QFont.Weight.Light)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -3 * k)
        p.setFont(f)
        p.setPen(theme.encre_douce(245))
        p.drawText(QRectF(r.left() + pad - 4 * k, r.top() + 40 * k, r.width() - pad, r.height() - 90 * k),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, time.strftime("%H:%M"))
        v = self.gestion.vivant
        bas = ""
        if v is not None and v.meteo:
            m = v.meteo
            try:
                from volets import CODES_METEO
                bas = CODES_METEO.get(m.get("code"), ("",))[0]
            except Exception:
                bas = ""
            bas = f"{round(m['temp'])}°  {bas}".strip()
        else:
            bas = time.strftime("%d/%m/%Y")
        ecrire(p, QRectF(r.left() + pad, r.bottom() - 40 * k, r.width() - 2 * pad, 20 * k), bas,
               police(13.5 * k), theme.encre_douce(150))

    def _t_musique(self, p, r):
        k = self.k
        pad = 22 * k
        v = self.gestion.vivant
        mu = (v.musique if v is not None else None) or {}
        cote = r.height() - 2 * pad
        poch = QRectF(r.left() + pad, r.top() + pad, cote, cote)
        forme = QPainterPath()
        forme.addRoundedRect(poch, 18 * k, 18 * k)
        pm = v.pochette() if v is not None and mu.get("titre") else None
        if pm is not None:
            p.save()
            p.setClipPath(forme, Qt.ClipOperation.IntersectClip)
            p.drawPixmap(poch, pm, QRectF(pm.rect()))
            p.restore()
        else:
            p.fillPath(forme, theme.reflet(16))
            p.setPen(theme.encre_douce(90))
            p.setFont(police(cote * 0.34))
            p.drawText(poch, Qt.AlignmentFlag.AlignCenter, "♪")
        p.setPen(QPen(theme.encre(40), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(forme)
        tx = poch.right() + 22 * k
        lw = r.right() - pad - tx
        if not mu.get("titre"):
            etiquette(p, QRectF(tx, r.top() + pad, lw, 18 * k), "Musique", k)
            ecrire(p, QRectF(tx, r.top() + pad + 34 * k, lw, 32 * k), "Rien en lecture", police(22 * k, gras=True),
                   theme.encre_douce(200))
            ecrire(p, QRectF(tx, r.top() + pad + 68 * k, lw, 20 * k), "Lance Spotify ou une vidéo, elle s'affiche ici.",
                   police(13 * k), theme.encre_douce(120))
            return
        appli = (mu.get("appli") or "").split("!")[-1].split(".")[0]
        appli = {"SpotifyAB": "Spotify", "msedge": "Edge", "chrome": "Chrome", "firefox": "Firefox"}.get(appli, appli)
        etiquette(p, QRectF(tx, r.top() + pad, lw, 18 * k),
                  ("En écoute" if mu.get("en_lecture") else "En pause") + (f" · {appli}" if appli else ""), k,
                  VERT if mu.get("en_lecture") else None)
        ecrire(p, QRectF(tx, r.top() + pad + 28 * k, lw, 36 * k), mu.get("titre"), police(25 * k, gras=True),
               theme.encre_douce(245))
        ecrire(p, QRectF(tx, r.top() + pad + 64 * k, lw, 22 * k), mu.get("artiste") or "", police(15 * k),
               theme.encre_douce(150))
        # boutons
        for z in ("mus_prec", "mus_suiv"):
            b = self.zones[z]
            arrondi(p, b, b.height() / 2, theme.reflet(34 if self._survol == z else 16))
            self._fleches(p, b.center(), 6 * k, z == "mus_suiv")
        b = self.zones["vivant_musique"]
        arrondi(p, b, b.height() / 2, theme.encre_douce(245 if self._survol == "vivant_musique" else 228))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.contraire(255))
        c = b.center()
        if mu.get("en_lecture"):
            p.drawRoundedRect(QRectF(c.x() - 6 * k, c.y() - 8 * k, 4.5 * k, 16 * k), 1.5, 1.5)
            p.drawRoundedRect(QRectF(c.x() + 1.5 * k, c.y() - 8 * k, 4.5 * k, 16 * k), 1.5, 1.5)
        else:
            tri = QPainterPath()
            tri.moveTo(c.x() - 5 * k, c.y() - 8.5 * k)
            tri.lineTo(c.x() + 8 * k, c.y())
            tri.lineTo(c.x() - 5 * k, c.y() + 8.5 * k)
            tri.closeSubpath()
            p.drawPath(tri)

    def _fleches(self, p, c, t, avant):
        """⏮ / ⏭ dessinés (deux triangles et une barre)."""
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.encre_douce(225))
        s = 1 if avant else -1
        tri = QPainterPath()
        tri.moveTo(c.x() - s * t, c.y() - t)
        tri.lineTo(c.x() + s * t * 0.7, c.y())
        tri.lineTo(c.x() - s * t, c.y() + t)
        tri.closeSubpath()
        p.drawPath(tri)
        x = c.x() + s * t * 0.7
        p.drawRoundedRect(QRectF(min(x, x + s * 2.2), c.y() - t, 2.2, 2 * t), 1, 1)

    def _t_perf(self, p, r):
        k = self.k
        pad = 22 * k
        s = self.gestion.surveillance
        etiquette(p, QRectF(r.left() + pad, r.top() + 18 * k, r.width(), 20 * k), "Performances", k)
        if s is not None and s.gpu_nom:
            ecrire(p, QRectF(r.left() + pad, r.top() + 18 * k, r.width() - 2 * pad, 20 * k), s.gpu_nom,
                   police(12 * k), GRIS_PALE, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        jauges = [("Processeur", s.cpu if s else None, ""), ("Mémoire", s.ram if s else None, s.ram_txt if s else "")]
        if s and s.gpu is not None:
            jauges.append(("Carte graph.", s.gpu["charge"], f"{s.gpu['temp']} °C"))
        gap = 10 * k
        bw = (r.width() - 2 * pad - gap * (len(jauges) - 1)) / len(jauges)
        bh = min(122 * k, r.height() - 52 * k - 62 * k)
        for n, (nom, val, detail) in enumerate(jauges):
            b = QRectF(r.left() + pad + n * (bw + gap), r.top() + 50 * k, bw, bh)
            arrondi(p, b, 16 * k, theme.reflet(10))
            ix = b.left() + 14 * k
            ecrire(p, QRectF(ix, b.top() + 10 * k, bw - 20 * k, 18 * k), nom, police(12 * k), GRIS)
            ecrire(p, QRectF(ix, b.top() + 30 * k, bw - 20 * k, 40 * k), "…" if val is None else f"{round(val * 100)} %",
                   police(28 * k, gras=True), BLANC)
            jauge = QRectF(ix, b.top() + 76 * k, bw - 28 * k, 5 * k)
            arrondi(p, jauge, 2.5 * k, theme.encre(22))
            if val is not None:
                arrondi(p, QRectF(jauge.left(), jauge.top(), max(5 * k, jauge.width() * min(1.0, val)), jauge.height()),
                        2.5 * k, ROUGE if val > 0.9 else theme.encre_douce(225))
            if detail and b.height() > 100 * k:
                ecrire(p, QRectF(ix, b.top() + 88 * k, bw - 20 * k, 18 * k), detail, police(11.5 * k), GRIS_PALE)
        courbe = QRectF(r.left() + pad, r.top() + 50 * k + bh + 14 * k, r.width() - 2 * pad,
                        r.bottom() - pad - (r.top() + 50 * k + bh + 14 * k))
        if s and len(s.historique_cpu) > 1 and courbe.height() > 12 * k:
            dessiner_courbe(p, courbe, s.historique_cpu)

    def _t_jeu(self, p, r):
        k = self.k
        pad = 24 * k
        jeu, appli = self._dernier_jeu()
        # la jaquette du jeu en fond, qui s'efface vers la gauche
        a = self.gestion.applis[appli] if appli is not None and appli < len(self.gestion.applis) else None
        chemin = a.get("jaquette") if a else None
        if chemin:
            if self._jaquette_jeu[0] != chemin:
                self._jaquette_jeu = (chemin, QPixmap(chemin))
            pm = self._jaquette_jeu[1]
            if pm is not None and not pm.isNull():
                forme = QPainterPath()
                forme.addRoundedRect(r, 22 * k, 22 * k)
                p.save()
                p.setClipPath(forme, Qt.ClipOperation.IntersectClip)
                ech = max(r.width() * 0.62 / pm.width(), r.height() / pm.height())
                w, h = pm.width() * ech, pm.height() * ech
                p.setOpacity(0.55)
                p.drawPixmap(QRectF(r.right() - w, r.center().y() - h / 2, w, h), pm, QRectF(pm.rect()))
                p.setOpacity(1.0)
                fondu = QLinearGradient(r.left() + r.width() * 0.3, 0, r.right(), 0)
                fondu.setColorAt(0.0, QColor(10, 10, 10, 255))
                fondu.setColorAt(0.45, QColor(10, 10, 10, 150))
                fondu.setColorAt(1.0, QColor(10, 10, 10, 40))
                p.fillRect(QRectF(r.left() + r.width() * 0.3, r.top(), r.width() * 0.7, r.height()), fondu)
                p.restore()
        etiquette(p, QRectF(r.left() + pad, r.top() + 20 * k, r.width(), 20 * k), "Reprendre", k, ROUGE)
        if jeu is None:
            ecrire(p, QRectF(r.left() + pad, r.top() + 56 * k, r.width() - 2 * pad, 40 * k), "Aucune partie encore",
                   police(28 * k, gras=True), BLANC)
            ecrire(p, QRectF(r.left() + pad, r.top() + 98 * k, r.width() - 2 * pad, 20 * k),
                   "Lance un jeu : Aura compte ton temps et te le propose ici.", police(13.5 * k), GRIS)
            return
        from stats import duree_txt
        il_y_a = time.time() - jeu["dernier"]
        quand = ("à l'instant" if il_y_a < 120 else f"il y a {int(il_y_a // 60)} min" if il_y_a < 3600
                 else f"il y a {int(il_y_a // 3600)} h" if il_y_a < 86400 else f"il y a {int(il_y_a // 86400)} j")
        ecrire(p, QRectF(r.left() + pad, r.top() + 20 * k, r.width() - 2 * pad, 20 * k), "Dernière partie " + quand,
               police(12.5 * k), GRIS, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        ecrire(p, QRectF(r.left() + pad, r.top() + 50 * k, r.width() * 0.75, 52 * k), jeu["jeu"].upper(),
               police(38 * k, gras=True), BLANC)
        details = f"{duree_txt(jeu['semaine'])} cette semaine  ·  {duree_txt(jeu['total'])} au total  ·  {jeu['n']} sessions"
        ecrire(p, QRectF(r.left() + pad, r.top() + 104 * k, r.width() - 2 * pad, 20 * k), details, police(13.5 * k),
               theme.encre_douce(190))
        if appli is not None:
            self._bouton(p, "jeu_jouer", "Jouer", True)
        self._bouton(p, "jeu_stats", "Stats de jeu", False)

    def _bouton(self, p, cle, nom, plein):
        z = self.zones.get(cle)
        if z is None:
            return
        self._pastille(p, z, nom, plein, self._survol == cle, police(14 * self.k, gras=True))

    def _t_discord(self, p, r):
        k = self.k
        pad = 20 * k
        dc = self._discord()
        etiquette(p, QRectF(r.left() + pad, r.top() + 22 * k, r.width(), 18 * k), "Discord", k, QColor(166, 173, 255))
        if dc is None or not dc.connecte:
            msg = "Pas relié · Réglages → Discord" if dc is None or not getattr(dc, "message", "") else dc.message
            ecrire(p, QRectF(r.left() + pad, r.top() + 56 * k, r.width() - 2 * pad, 22 * k), "Pas connecté",
                   police(18 * k, gras=True), BLANC)
            p.setFont(police(12.5 * k))
            p.setPen(GRIS)
            p.drawText(QRectF(r.left() + pad, r.top() + 84 * k, r.width() - 2 * pad, r.height() - 100 * k),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, msg)
            return
        for cle, coupe, lettre in (("dc_micro", dc.micro_coupe, "M"), ("dc_casque", dc.casque_coupe, "C")):
            z = self.zones[cle]
            arrondi(p, z, 10 * k, QColor(255, 80, 80, 170) if coupe else theme.reflet(30 if self._survol == cle else 14))
            from dynamic_island import glyphe
            glyphe(p, z, "" if cle == "dc_micro" else "", lettre, theme.encre_douce(230), 13 * k)
        if not dc.salon:
            ecrire(p, QRectF(r.left() + pad, r.top() + 60 * k, r.width() - 2 * pad, 24 * k), "Pas en vocal",
                   police(18 * k, gras=True), BLANC)
            ecrire(p, QRectF(r.left() + pad, r.top() + 88 * k, r.width() - 2 * pad, 20 * k),
                   "Rejoins un salon, tes potes s'affichent ici.", police(12.5 * k), GRIS)
            return
        ecrire(p, QRectF(r.left() + pad, r.top() + 54 * k, r.width() - 2 * pad, 22 * k), dc.salon.get("nom") or "Vocal",
               police(15 * k, gras=True), BLANC)
        y = r.top() + 88 * k
        hl = 36 * k
        membres = list(dc.membres.items())
        for uid, m in membres:
            if y + hl > r.bottom() - 8 * k:
                reste = len(membres) - membres.index((uid, m))
                ecrire(p, QRectF(r.left() + pad, y - 6 * k, r.width(), 18 * k), f"+ {reste} autres", police(12 * k), GRIS)
                break
            av = QRectF(r.left() + pad, y + 2 * k, 30 * k, 30 * k)
            if m.get("parle"):
                p.setPen(QPen(VERT, 2.2 * k))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(av.adjusted(-3 * k, -3 * k, 3 * k, 3 * k))
            rond = QPainterPath()
            rond.addEllipse(av)
            pm = dc.avatars.get(uid)
            if pm is not None and not pm.isNull():
                p.save()
                p.setClipPath(rond, Qt.ClipOperation.IntersectClip)
                p.drawPixmap(av, pm, QRectF(pm.rect()))
                p.restore()
            else:
                p.fillPath(rond, BLURPLE)
                p.setFont(police(12 * k, gras=True))
                p.setPen(BLANC)
                p.drawText(av, Qt.AlignmentFlag.AlignCenter, (m.get("nom") or "?")[:1].upper())
            etat = "parle" if m.get("parle") else "sourdine" if m.get("sourd") else "micro coupé" if m.get("muet") else ""
            ecrire(p, QRectF(av.right() + 12 * k, y, r.width() * 0.5, hl), m.get("nom") or "?", police(13.5 * k),
                   theme.encre_douce(235 if m.get("parle") else 200))
            if etat:
                ecrire(p, QRectF(r.left(), y, r.width() - pad, hl), etat, police(11.5 * k),
                       VERT if etat == "parle" else GRIS_PALE, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            y += hl

    def _t_activite(self, p, r):
        k = self.k
        pad = 22 * k
        s = self.gestion.surveillance
        etiquette(p, QRectF(r.left() + pad, r.top() + 20 * k, r.width(), 18 * k), "Activité", k)
        ecrire(p, QRectF(r.left(), r.top() + 20 * k, r.width() - pad, 18 * k), "Mémoire", police(12 * k), GRIS_PALE,
               Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if s is None or not s.avec_psutil:
            ecrire(p, QRectF(r.left() + pad, r.top() + 60 * k, r.width() - 2 * pad, 20 * k),
                   "Pour l'activer : python -m pip install psutil", police(12.5 * k), GRIS)
            return
        if not self._lignes_taches:
            ecrire(p, QRectF(r.left() + pad, r.top() + 60 * k, r.width() - 2 * pad, 20 * k), "Mesure en cours…",
                   police(12.5 * k), GRIS_PALE)
            return
        ram_max = max((pr["ram"] for _r, pr in self._lignes_taches), default=1) or 1
        for n, (l, pr) in enumerate(self._lignes_taches):
            if self._survol == f"tache:{n}":
                arrondi(p, l, 10 * k, theme.encre(16))
            ic = self.gestion.icone_exe(pr["exe"], self.devicePixelRatioF(), int(20 * k))
            p.drawPixmap(QRectF(l.left() + 8 * k, l.center().y() - 10 * k, 20 * k, 20 * k), ic, QRectF(ic.rect()))
            lnom = l.width() * 0.42
            ecrire(p, QRectF(l.left() + 38 * k, l.top(), lnom, l.height()), pr["joli"], police(13 * k), BLANC)
            barre = QRectF(l.left() + 38 * k + lnom + 10 * k, l.center().y() - 2 * k,
                           l.width() - (38 * k + lnom + 10 * k) - 84 * k, 4 * k)
            arrondi(p, barre, 2 * k, theme.encre(18))
            arrondi(p, QRectF(barre.left(), barre.top(), max(4 * k, barre.width() * pr["ram"] / ram_max), barre.height()),
                    2 * k, theme.encre_douce(170))
            ecrire(p, QRectF(l.right() - 76 * k, l.top(), 68 * k, l.height()), taille_memoire(pr["ram"]),
                   police(12.5 * k), GRIS, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def _t_applis(self, p, r):
        g, k = self.gestion, self.k
        filtre = self.recherche.text().strip()
        etiquette(p, QRectF(r.left() + 24 * k, r.top() + 20 * k, 120 * k, 36 * k), "Applis", k)
        for cat in g.onglets():
            nom = "ong:" + cat["cle"]
            z = self.zones.get(nom)
            if z is None:
                continue
            depot = self._glisse is not None and self._survol == nom
            self._pastille(p, z, cat["nom"], (cat["cle"] == g.onglet and not filtre) or depot, self._survol == nom)
        z = self.zones.get("ajouter")
        if z is not None:
            stylo = QPen(theme.encre(60 if self._survol == "ajouter" else 34), 1.2)
            stylo.setStyle(Qt.PenStyle.DashLine)
            p.setPen(stylo)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(z.adjusted(0.5, 0.5, -0.5, -0.5))
            p.setPen(QPen(theme.encre_douce(200 if self._survol == "ajouter" else 130), 1.5))
            c = z.center()
            p.drawLine(QPointF(c.x() - 5 * k, c.y()), QPointF(c.x() + 5 * k, c.y()))
            p.drawLine(QPointF(c.x(), c.y() - 5 * k), QPointF(c.x(), c.y() + 5 * k))
        if filtre:
            nb = len(self.visibles)
            txt = (f"{nb} résultat{'s' if nb > 1 else ''} pour « {filtre} »" if nb
                   else f"Aucune appli · Entrée pour chercher « {filtre} » sur le web")
            ecrire(p, QRectF(r.left() + 24 * k, r.top() + 20 * k, r.width() - 48 * k, 36 * k), txt, police(13 * k), GRIS,
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def _dessiner_titre(self, p):
        pass
