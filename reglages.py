# -*- coding: utf-8 -*-
"""
reglages.py — La fenêtre « Réglages d'Aura », en marbre.

Tout ce qu'on bidouillait dans config.json, avec des interrupteurs, des curseurs et des boutons.
Chaque changement est écrit tout de suite dans config.json (le reste du fichier n'est pas touché),
et Aura se met à jour tout seul. Certains réglages demandent un redémarrage : un bouton apparaît.

Ouverture : clic droit sur le dock → « Réglages d'Aura », tuile Réglages du centre de contrôle,
ou le lanceur (bouton engrenage).
"""
import logging
import os
import subprocess
import sys

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QLineEdit, QWidget

import windows_api as wa
from dock import dessiner_marbre, logo_aura
from panneaux import police, texte
from maj import version_locale
import theme

log = logging.getLogger("aura")
DOSSIER = os.path.dirname(os.path.abspath(__file__))

# Types de lignes :
#   ("bascule", clé, titre, aide)
#   ("curseur", clé, titre, aide, mini, maxi, pas, unité)
#   ("choix",   clé, titre, aide, [(valeur, texte), ...])
#   ("texte",   clé, titre, aide, secret)
#   ("bouton",  action, titre, aide, texte_du_bouton)
# Une clé dans REDEMARRAGE = il faut relancer Aura pour que ça prenne.
_noyau_reglages = None


def _rgb_info(n):
    r = _noyau_reglages.services.get("rgb") if _noyau_reglages is not None else None
    if r is None or r.corsair is None:
        return "Allume RGB synchro puis redémarre Aura"
    return r.etat()[n]


def _remote_info(quoi):
    r = _noyau_reglages.services.get("remote") if _noyau_reglages is not None else None
    if r is None:
        return "Redémarre Aura une fois"
    if quoi == "adresse":
        return r.adresse() + ("" if r.serveur is not None else "  (éteint)")
    if quoi == "code":
        return r.code if r.serveur is not None else "Allume Aura Remote d'abord"
    n = len(r.jetons)
    return f"{n} téléphone{'s' if n > 1 else ''} relié{'s' if n > 1 else ''}" if n else "Aucun"


SECTIONS = [
    ("apparence", "Apparence", "", [
        ("choix", "theme", "Matière", "Le marbre de toute l'interface",
         [("noir", "Marbre noir"), ("blanc", "Marbre blanc")]),
        ("choix", "logo_aura", "Logo Aura", "Le bouton tout à gauche du dock",
         [("perle_blanche", "Perle blanche"), ("perle_noire", "Perle noire"), ("halo", "Halo")]),
        ("curseur", "taille_icones", "Taille des icônes du dock", "", 28, 48, 1, " px"),
        ("curseur", "grossissement", "Effet loupe au survol", "1 = pas de loupe", 1.0, 1.6, 0.05, "×"),
        ("bascule", "ecran_demarrage", "Écran de démarrage", "Marbre et perle pendant qu'Aura se charge"),
        ("bascule", "economiseur", "Économiseur d'écran marbre", "Jamais pendant un jeu, une vidéo ou un live"),
        ("curseur", "economiseur_minutes", "Économiseur après", "", 1, 60, 1, " min"),
        ("bouton", "economiseur_voir", "Voir l'économiseur", "Bouge la souris pour le fermer", "Voir"),
    ]),
    ("dock", "Dock", "", [
        ("bascule", "masquage_auto", "Cacher le dock", "Il revient quand la souris touche le bas de l'écran"),
        ("bascule", "dock_sur_tous_les_ecrans", "Un dock sur chaque écran", ""),
        ("bascule", "afficher_musique", "Mini-lecteur de musique", ""),
        ("bascule", "afficher_son_reseau", "Son et Wi-Fi", ""),
        ("bascule", "afficher_heure", "Heure et date", ""),
        ("bascule", "pastilles_notifications", "Pastilles rouges sur les icônes", "Messages non lus"),
        ("bascule", "afficher_point_appli_ouverte", "Point sous les applis ouvertes", ""),
        ("bascule", "bouton_tableau", "Bouton de l'accueil", "La grille à côté du logo"),
    ]),
    ("accueil", "Accueil", "", [
        ("choix", "accueil_style", "Style de l'accueil", "",
         [("dashboard", "Dashboard (tuiles)"), ("colonnes", "3 colonnes")]),
        ("texte", "prenom", "Ton prénom", "Pour le « Bonsoir … » de l'accueil", False),
        ("bascule", "accueil_profondeur", "Bureau 3D", "Le marbre glisse en relief sous les tuiles quand tu bouges la souris"),
        ("bascule", "accueil_tous_les_ecrans", "Accueil sur tous les écrans", ""),
        ("choix", "moteur_recherche", "Moteur de recherche web", "",
         [("google", "Google"), ("bing", "Bing"), ("duckduckgo", "DuckDuckGo"), ("qwant", "Qwant")]),
        ("bascule", "fond_anime", "Fond animé", "Un reflet glisse doucement sur le marbre"),
        ("bascule", "accueil_vivant", "Météo et musique sous l'heure", ""),
        ("texte", "ville_meteo", "Ville pour la météo", "Ex. : Lyon", False),
        ("bascule", "accueil_bureau", "Fichiers du Bureau", "Un onglet « Bureau » avec tes fichiers"),
        ("bascule", "volets_bords", "Volets de widgets aux bords", "Souris collée au bord gauche ou droit"),
    ]),
    ("ile", "Dynamic Island", "", [
        ("bascule", "dynamic_island", "Dynamic Island", "Le petit rond en haut de l'écran"),
        ("bascule", "ile_reactions", "Réactions automatiques", "Nouveau morceau, volume, capture…"),
        ("bascule", "ile_notifications", "Notifications dans l'île", "Sinon : bulles en haut à droite"),
        ("bascule", "fps", "FPS en mode jeu", "Lus par PresentMon, sans toucher au jeu (anti-triche OK)"),
        ("bascule", "mode_jeu_auto", "Mode jeu automatique", "S'active quand un jeu passe en plein écran"),
        ("bascule", "ile_touches_volume", "Touches volume du clavier", "Affiche le volume dans l'île"),
    ]),
    ("notifs", "Notifications", "", [
        ("bascule", "bulles_notifications", "Afficher les notifications", ""),
        ("bascule", "son_notifications", "Son des notifications", "Le petit « ti-ting »"),
        ("curseur", "volume_notifications", "Volume du son", "", 0, 100, 5, " %"),
        ("bouton", "ecouter_ting", "Tester le son", "", "Écouter"),
    ]),
    ("stream", "Stream", "", [
        ("bascule", "mode_stream_auto", "Mode stream automatique", "Quand tu passes LIVE dans OBS"),
        ("bascule", "stream_couper_notifs", "Couper les notifications en live", "Rien ne s'affiche à l'écran du stream"),
        ("bascule", "stream_cacher_presse", "Masquer le presse-papiers en live", "Pour ne pas montrer un mot de passe copié"),
        ("texte", "obs_mot_de_passe", "Mot de passe OBS", "OBS → Outils → Paramètres du serveur WebSocket", True),
    ]),
    ("fenetres", "Fenêtres & touches", "", [
        ("bascule", "touche_windows_ouvre_aura", "Touche Windows → lanceur Aura", ""),
        ("bascule", "alt_tab_aura", "Alt+Tab en marbre", "Sinon : celui de Windows"),
        ("bascule", "fenetres_aimantees", "Fenêtres aimantées", "Win + flèches, glisser au bord"),
        ("curseur", "aimant_marge", "Écart entre fenêtres aimantées", "", 0, 24, 1, " px"),
        ("bascule", "capture_aura", "Capture d'écran Aura", "Win + Maj + S"),
        ("bascule", "capture_video", "Captures vidéo", "Win + Maj + R · encore une fois = stop · demande ffmpeg"),
        ("bascule", "explorateur_aura", "Explorateur en marbre", "Win + E · sinon : l'Explorateur Windows"),
    ]),
    ("discord", "Discord", "", [
        ("bascule", "discord_ile", "Discord dans l'île", "Qui parle, micro, casque, quitter le vocal"),
        ("bouton", "discord_portail", "1. Crée ton appli Discord", "New Application → OAuth2 → Redirect : http://localhost", "Ouvrir"),
        ("texte", "discord_client_id", "2. Client ID", "Onglet OAuth2 de ton appli", False),
        ("texte", "discord_client_secret", "3. Client Secret", "« Reset Secret » puis copie-le ici", True),
        ("bouton", "discord_delier", "Délier Discord", "Oublie l'autorisation donnée à Aura", "Délier"),
    ]),
    ("rgb", "Lumières RGB", "\uea80", [
        ("bascule", "rgb", "RGB synchro", "Tes LED suivent Aura : musique, LIVE, mode jeu, notifs Discord"),
        ("bascule", "rgb_musique", "Couleurs de la musique", "Les LED prennent les couleurs de la pochette"),
        ("curseur", "rgb_luminosite", "Luminosité", "", 10, 100, 5, " %"),
        ("curseur", "rgb_gpu_max", "Alerte GPU chaud (mode jeu)", "Orange au-dessus de", 70, 95, 1, " °C"),
        ("bouton", "rgb_icue", "Corsair (iCUE)", lambda: _rgb_info(0), "Aide"),
        ("bouton", "rgb_msi", "MSI (Mystic Light)", lambda: _rgb_info(1), "Activer MSI"),
    ]),
    ("telephone", "Téléphone", "", [
        ("bascule", "remote_actif", "Aura Remote", "Ton téléphone devient la télécommande (même Wi-Fi)"),
        ("bouton", "remote_adresse", "Adresse à ouvrir sur le téléphone", lambda: _remote_info("adresse"), "Copier"),
        ("bouton", "remote_code", "Code pour relier le téléphone", lambda: _remote_info("code"), "Nouveau"),
        ("bouton", "remote_oublier", "Téléphones reliés", lambda: _remote_info("appareils"), "Oublier"),
    ]),
    ("systeme", "Système", "", [
        ("bascule", "lancer_au_demarrage", "Lancer Aura avec Windows", ""),
        ("bascule", "mode_eco", "Mode éco", "Aura passe toujours après tes jeux"),
        ("bascule", "stats_jeux", "Stats de jeu", "Compte ton temps par jeu (clic droit sur le dock)"),
        ("bascule", "mode_leger", "Mode léger", "Moins de mémoire (auto sur les PC à 8 Go)"),
        ("bascule", "maj_auto", "Mises à jour automatiques", "Installées en fond, actives au redémarrage"),
        ("bouton", "maj_chercher", "Chercher une mise à jour", "Version actuelle : " + version_locale(), "Vérifier"),
        ("bascule", "cacher_en_plein_ecran", "Se cacher en plein écran", "Jeux, vidéos"),
        ("bouton", "config", "Fichier de réglages", "Pour les réglages avancés", "Ouvrir"),
        ("bouton", "redemarrer", "Redémarrer Aura", "", "Redémarrer"),
        ("bouton", "quitter", "Quitter Aura", "La barre Windows revient", "Quitter"),
    ]),
]
REDEMARRAGE = {"theme", "dynamic_island", "ile_touches_volume", "alt_tab_aura", "fenetres_aimantees",
               "capture_aura", "capture_video", "mode_eco", "mode_leger", "stats_jeux", "accueil_profondeur", "rgb", "explorateur_aura", "discord_ile", "accueil_tous_les_ecrans", "dock_sur_tous_les_ecrans",
               "touche_windows_ouvre_aura", "volets_bords", "ile_notifications"}

LARGEUR, HAUTEUR = 860, 580
GAUCHE = 220            # colonne des sections
LIGNE = 64
RAYON = 26


class FenetreReglages(QWidget):
    def __init__(self, noyau):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Réglages d'Aura")
        self.setMouseTracking(True)
        self.noyau = noyau
        global _noyau_reglages
        _noyau_reglages = noyau
        self.resize(LARGEUR, HAUTEUR)
        self.section = SECTIONS[0][0]
        self.zones = {}
        self._survol = None
        self._defile = 0.0
        self._defile_max = 0.0
        self._glisse = None              # (clé, rect du rail, item) pendant qu'on tire un curseur
        self._deplace = None             # déplacement de la fenêtre
        self._a_redemarrer = False
        self._valeurs = {}               # valeurs en cours (avant écriture)
        self._ecrire_plus_tard = QTimer(self, singleShot=True, interval=350)
        self._ecrire_plus_tard.timeout.connect(self._ecrire)
        self._champs = {}
        self._logo = None

    # ------------------------------------------------------------------ valeurs
    def valeur(self, cle):
        if cle in self._valeurs:
            return self._valeurs[cle]
        return self.noyau.reglage(cle)

    def changer(self, cle, val, tout_de_suite=False):
        if self.valeur(cle) == val:
            return
        self._valeurs[cle] = val
        if cle in REDEMARRAGE:
            self._a_redemarrer = True
        if tout_de_suite:
            self._ecrire()
        else:
            self._ecrire_plus_tard.start()
        self.update()

    def _ecrire(self):
        if not self._valeurs:
            return
        a_ecrire, self._valeurs = dict(self._valeurs), {}
        log.info("Réglages : %s", ", ".join(f"{k} = {v if k not in ('obs_mot_de_passe', 'discord_client_secret') else '•••'}"
                                            for k, v in a_ecrire.items()))
        self.noyau._ecrire_config(lambda cfg: cfg.setdefault("reglages", {}).update(a_ecrire))

    # ------------------------------------------------------------------ ouverture
    def ouvrir(self, section=None):
        if section:
            self.section = section
        ecran = QGuiApplication.screenAt(wa_position_souris()) or QGuiApplication.primaryScreen()
        g = ecran.availableGeometry()
        if not self.isVisible():
            self.move(g.x() + (g.width() - LARGEUR) // 2, g.y() + (g.height() - HAUTEUR) // 2)
        self._defile = 0
        self._placer_champs()
        self.show()
        self.raise_()
        self.activateWindow()
        try:
            wa.activer(int(self.winId()))
        except Exception:
            pass

    def closeEvent(self, e):
        self._ecrire()
        super().closeEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()

    # ------------------------------------------------------------------ champs texte (mot de passe OBS)
    def _placer_champs(self):
        for c in self._champs.values():
            c.hide()
        items = self._items()
        y0 = self._y_liste()
        for i, it in enumerate(items):
            if it[0] != "texte":
                continue
            cle = it[1]
            champ = self._champs.get(cle)
            if champ is None:
                champ = QLineEdit(self)
                champ.setFont(police(13))
                if it[4]:
                    champ.setEchoMode(QLineEdit.EchoMode.Password)
                champ.setStyleSheet(self._style_champ())
                champ.textEdited.connect(lambda t, k=cle: self.changer(k, t))
                self._champs[cle] = champ
            champ.setText(str(self.valeur(cle) or ""))
            y = y0 + i * LIGNE - self._defile
            champ.setGeometry(LARGEUR - 34 - 230, int(y + (LIGNE - 34) / 2), 230, 34)
            haut, bas = y0 - 4, HAUTEUR - 40
            champ.setVisible(y >= haut and y + LIGNE <= bas + 8)

    def _style_champ(self):
        t = theme.encre(235)
        f = theme.encre(18)
        b = theme.encre(40)
        return (f"QLineEdit {{ background: rgba({f.red()},{f.green()},{f.blue()},{f.alpha()}); "
                f"border: 1px solid rgba({b.red()},{b.green()},{b.blue()},{b.alpha()}); border-radius: 10px; "
                f"padding: 0 12px; color: rgba({t.red()},{t.green()},{t.blue()},{t.alpha()}); "
                f"selection-background-color: rgba(120,140,255,120); }}")

    # ------------------------------------------------------------------ géométrie
    def _items(self):
        return next(s[3] for s in SECTIONS if s[0] == self.section)

    def _y_liste(self):
        return 92

    # ------------------------------------------------------------------ dessin
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.zones = {}
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        forme = QPainterPath()
        forme.addRoundedRect(r, RAYON, RAYON)
        p.fillPath(forme, theme.fond())
        dessiner_marbre(p, r, forme, self.devicePixelRatioF(), centre=(0.35, 0.4), opacite=0.95)
        reflet = QLinearGradient(r.topLeft(), r.bottomLeft())
        reflet.setColorAt(0.0, theme.reflet(26))
        reflet.setColorAt(0.35, theme.reflet(0))
        p.fillPath(forme, reflet)
        p.setPen(QPen(theme.encre(34), 1))
        p.drawPath(forme)

        # colonne de gauche (un peu plus sombre / plus claire)
        col = QPainterPath()
        col.addRoundedRect(QRectF(10, 10, GAUCHE - 10, HAUTEUR - 20), 18, 18)
        p.fillPath(col, theme.voile(40))

        if self._logo is None:
            self._logo = logo_aura(int(30 * self.devicePixelRatioF()), self.noyau.reglage("logo_aura"))
            self._logo.setDevicePixelRatio(self.devicePixelRatioF())
        p.drawPixmap(QPointF(28, 30), self._logo)
        texte(p, QRectF(68, 26, GAUCHE - 70, 22), "Aura", police(17, True), theme.encre(240))
        texte(p, QRectF(68, 46, GAUCHE - 70, 16), "Réglages", police(12), theme.encre(140))

        y = 92
        for cle, titre, icone, _items in SECTIONS:
            z = QRectF(20, y, GAUCHE - 30, 38)
            self.zones[("section", cle)] = z
            actif = cle == self.section
            if actif or self._survol == ("section", cle):
                pill = QPainterPath()
                pill.addRoundedRect(z, 11, 11)
                p.fillPath(pill, theme.encre(34 if actif else 16))
            from dynamic_island import glyphe
            glyphe(p, QRectF(z.x() + 8, z.y(), 26, z.height()), icone, titre[0], theme.encre(235 if actif else 160), 15)
            texte(p, QRectF(z.x() + 40, z.y(), z.width() - 44, z.height()), titre,
                  police(13, actif), theme.encre(240 if actif else 175))
            y += min(42, (HAUTEUR - 120) / len(SECTIONS))

        # titre de la section + bouton fermer
        titre = next(s[1] for s in SECTIONS if s[0] == self.section)
        texte(p, QRectF(GAUCHE + 34, 26, 400, 40), titre, police(24, True), theme.encre(242))
        zf = QRectF(LARGEUR - 56, 22, 34, 34)
        self.zones[("fermer",)] = zf
        if self._survol == ("fermer",):
            rond = QPainterPath()
            rond.addEllipse(zf)
            p.fillPath(rond, theme.encre(26))
        st = QPen(theme.encre(200), 1.6)
        st.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(st)
        c = zf.center()
        p.drawLine(QPointF(c.x() - 6, c.y() - 6), QPointF(c.x() + 6, c.y() + 6))
        p.drawLine(QPointF(c.x() + 6, c.y() - 6), QPointF(c.x() - 6, c.y() + 6))

        # lignes de réglages (avec défilement)
        items = self._items()
        y0 = self._y_liste()
        bas = HAUTEUR - (78 if self._a_redemarrer else 24)
        self._defile_max = max(0.0, y0 + len(items) * LIGNE - bas)
        self._defile = max(0.0, min(self._defile, self._defile_max))
        p.save()
        p.setClipRect(QRectF(GAUCHE + 10, y0 - 6, LARGEUR - GAUCHE - 20, bas - y0 + 6))
        x0, x1 = GAUCHE + 34, LARGEUR - 34
        for i, it in enumerate(items):
            y = y0 + i * LIGNE - self._defile
            ligne = QRectF(x0, y, x1 - x0, LIGNE)
            if i:
                p.setPen(QPen(theme.encre(18), 1))
                p.drawLine(QPointF(x0, y), QPointF(x1, y))
            self._dessiner_item(p, it, ligne)
        p.restore()

        if self._a_redemarrer:
            barre = QRectF(GAUCHE + 24, HAUTEUR - 70, LARGEUR - GAUCHE - 48, 50)
            fond = QPainterPath()
            fond.addRoundedRect(barre, 14, 14)
            p.fillPath(fond, theme.encre(20))
            texte(p, QRectF(barre.x() + 18, barre.y(), barre.width() - 180, barre.height()),
                  "Redémarre Aura pour appliquer certains changements.", police(13), theme.encre(200))
            zb = QRectF(barre.right() - 142, barre.y() + 9, 130, 32)
            self._dessiner_bouton(p, zb, "Redémarrer", ("action", "redemarrer"), plein=True)

    def _dessiner_item(self, p, it, ligne):
        genre, cle, titre, aide = it[0], it[1], it[2], it[3]
        if callable(aide):
            aide = aide()
        largeur_ctrl = 250 if genre in ("choix", "curseur", "texte") else 110
        zt = QRectF(ligne.x(), ligne.y(), ligne.width() - largeur_ctrl - 20, ligne.height())
        if aide:
            texte(p, QRectF(zt.x(), zt.y() + 13, zt.width(), 20), titre, police(14), theme.encre(238))
            texte(p, QRectF(zt.x(), zt.y() + 33, zt.width(), 18), aide, police(12), theme.encre(130))
        else:
            texte(p, zt, titre, police(14), theme.encre(238))
        cy = ligne.center().y()
        droite = ligne.right()
        if genre == "bascule":
            z = QRectF(droite - 46, cy - 13, 46, 26)
            self.zones[("bascule", cle)] = z
            on = bool(self.valeur(cle))
            rail = QPainterPath()
            rail.addRoundedRect(z, 13, 13)
            p.fillPath(rail, theme.accent() if on else theme.encre(36))
            if self._survol == ("bascule", cle):
                p.fillPath(rail, theme.encre(14))
            bx = z.right() - 23 if on else z.x() + 3
            rond = QPainterPath()
            rond.addEllipse(QRectF(bx, z.y() + 3, 20, 20))
            p.fillPath(rond, theme.contraire(250) if on else theme.encre(235))
        elif genre == "curseur":
            mini, maxi, _pas, unite = it[4], it[5], it[6], it[7]
            val = self.valeur(cle)
            try:
                val = float(val)
            except (TypeError, ValueError):
                val = float(mini)
            zr = QRectF(droite - 250, cy - 14, 190, 28)
            self.zones[("curseur", cle)] = zr
            t = max(0.0, min(1.0, (val - mini) / (maxi - mini)))
            rail = QPainterPath()
            rail.addRoundedRect(QRectF(zr.x(), cy - 2.5, zr.width(), 5), 2.5, 2.5)
            p.fillPath(rail, theme.encre(36))
            plein = QPainterPath()
            plein.addRoundedRect(QRectF(zr.x(), cy - 2.5, max(5.0, zr.width() * t), 5), 2.5, 2.5)
            p.fillPath(plein, theme.accent())
            pouce = QPainterPath()
            pouce.addEllipse(QPointF(zr.x() + zr.width() * t, cy), 9, 9)
            p.fillPath(pouce, theme.encre(250))
            p.setPen(QPen(theme.contraire(60), 1))
            p.drawPath(pouce)
            if isinstance(it[6], float):
                txt = f"{val:.2f}".rstrip("0").rstrip(".") + unite
            else:
                txt = f"{int(round(val))}{unite}"
            texte(p, QRectF(droite - 54, cy - 12, 54, 24), txt, police(13, True), theme.encre(220),
                  Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        elif genre == "choix":
            options = it[4]
            val = self.valeur(cle)
            fnt = police(12, True)
            from PySide6.QtGui import QFontMetricsF
            fm = QFontMetricsF(fnt)
            larg = [fm.horizontalAdvance(t) + 24 for _v, t in options]
            total = sum(larg) + 4
            x = droite - total
            fond = QPainterPath()
            fond.addRoundedRect(QRectF(x, cy - 16, total, 32), 11, 11)
            p.fillPath(fond, theme.encre(22))
            x += 2
            for (v, t), w in zip(options, larg):
                z = QRectF(x, cy - 14, w, 28)
                self.zones[("choix", cle, v)] = z
                actif = v == val
                if actif:
                    pill = QPainterPath()
                    pill.addRoundedRect(z, 9, 9)
                    p.fillPath(pill, theme.encre(60))
                elif self._survol == ("choix", cle, v):
                    pill = QPainterPath()
                    pill.addRoundedRect(z, 9, 9)
                    p.fillPath(pill, theme.encre(20))
                texte(p, z, t, fnt, theme.encre(245 if actif else 160), Qt.AlignmentFlag.AlignCenter)
                x += w
        elif genre == "bouton":
            z = QRectF(droite - 110, cy - 16, 110, 32)
            self._dessiner_bouton(p, z, it[4], ("action", cle), plein=cle == "quitter")

    def _dessiner_bouton(self, p, z, libelle, zone, plein=False):
        self.zones[zone] = z
        b = QPainterPath()
        b.addRoundedRect(z, 10, 10)
        survol = self._survol == zone
        if plein:
            p.fillPath(b, theme.accent())
            if survol:
                p.fillPath(b, theme.contraire(40))
            couleur = theme.contraire(250)
        else:
            p.fillPath(b, theme.encre(40 if survol else 26))
            couleur = theme.encre(235)
        texte(p, z, libelle, police(13, True), couleur, Qt.AlignmentFlag.AlignCenter)

    # ------------------------------------------------------------------ souris
    def _zone_a(self, pos):
        for nom, z in self.zones.items():
            if nom[0] in ("bascule", "curseur", "choix") or (nom[0] == "action" and nom[1] != "redemarrer"):
                bas = HAUTEUR - (78 if self._a_redemarrer else 24)
                if not (self._y_liste() - 6 <= pos.y() <= bas):
                    continue
            zz = z.adjusted(-4, -6, 4, 6) if nom[0] == "curseur" else z
            if zz.contains(pos):
                return nom
        return None

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._glisse:
            self._curseur_vers(pos.x())
            return
        if self._deplace is not None:
            self.move((e.globalPosition() - self._deplace).toPoint())
            return
        z = self._zone_a(pos)
        if z != self._survol:
            self._survol = z
            self.setCursor(Qt.CursorShape.PointingHandCursor if z else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, _e):
        self._survol = None
        self.update()

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pos = e.position()
        z = self._zone_a(pos)
        if z is None:
            if pos.y() < 80:
                self._deplace = e.globalPosition() - QPointF(self.pos())
            return
        if z[0] == "curseur":
            it = next(i for i in self._items() if i[0] == "curseur" and i[1] == z[1])
            self._glisse = (z[1], self.zones[z], it)
            self._curseur_vers(pos.x())

    def mouseReleaseEvent(self, e):
        if self._deplace is not None:
            self._deplace = None
            return
        if self._glisse:
            self._glisse = None
            self._ecrire()
            return
        z = self._zone_a(e.position())
        if z is None:
            return
        if z[0] == "section":
            self.section = z[1]
            self._defile = 0
            self._placer_champs()
            self.update()
        elif z[0] == "fermer":
            self.close()
        elif z[0] == "bascule":
            self.changer(z[1], not bool(self.valeur(z[1])), tout_de_suite=True)
        elif z[0] == "choix":
            self.changer(z[1], z[2], tout_de_suite=True)
            if z[1] == "logo_aura":
                self._logo = None
        elif z[0] == "action":
            self._action(z[1])

    def wheelEvent(self, e):
        self._defile = max(0.0, min(self._defile_max, self._defile - e.angleDelta().y() / 2))
        self._placer_champs()
        self.update()

    def _curseur_vers(self, x):
        cle, zr, it = self._glisse
        mini, maxi, pas = it[4], it[5], it[6]
        t = max(0.0, min(1.0, (x - zr.x()) / zr.width()))
        val = mini + round((maxi - mini) * t / pas) * pas
        val = round(val, 2) if isinstance(pas, float) else int(val)
        if cle in self._valeurs and self._valeurs[cle] == val:
            return
        self._valeurs[cle] = val           # on écrit au lâcher (évite de tout reconstruire à chaque pixel)
        self.update()

    # ------------------------------------------------------------------ boutons
    def _action(self, nom):
        if nom == "ecouter_ting":
            self._ecrire()
            QTimer.singleShot(400, self._ecouter)
        elif nom == "config":
            self.noyau.ouvrir_config()
        elif nom == "discord_portail":
            try:
                os.startfile("https://discord.com/developers/applications")
            except Exception:
                pass
        elif nom == "rgb_icue":
            try:
                os.startfile("https://help.corsair.com/hc/fr-fr/articles/360048062271")
            except Exception:
                pass
        elif nom == "rgb_msi":
            import rgb
            rgb.installer_msi()
        elif nom == "discord_delier":
            try:
                os.remove(os.path.join(os.path.dirname(os.path.abspath(__file__)), "discord.json"))
            except OSError:
                pass
        elif nom.startswith("remote_"):
            r = self.noyau.services.get("remote")
            if r is not None:
                if nom == "remote_adresse":
                    QGuiApplication.clipboard().setText(r.adresse())
                elif nom == "remote_code":
                    r.nouveau_code()
                elif nom == "remote_oublier":
                    r.oublier_tous()
            self.update()
        elif nom == "maj_chercher":
            maj = self.noyau.services.get("maj")
            if maj is not None:
                maj.verifier(a_la_main=True)
        elif nom == "economiseur_voir":
            eco = self.noyau.services.get("economiseur")
            if eco is not None:
                QTimer.singleShot(300, eco.montrer)
        elif nom == "redemarrer":
            self._ecrire()
            redemarrer(self.noyau)
        elif nom == "quitter":
            self._ecrire()
            self.noyau.quitter()

    def _ecouter(self):
        bulles = self.noyau.services.get("bulles")
        if bulles is not None:
            bulles._ting()


def wa_position_souris():
    from PySide6.QtGui import QCursor
    return QCursor.pos()


def redemarrer(noyau):
    """Relance Aura proprement : via la tâche « Aura » (sans droits admin) si elle existe, sinon directement."""
    sans_fenetre = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    detache = getattr(subprocess, "DETACHED_PROCESS", 0)
    try:
        tache = subprocess.run(["schtasks", "/query", "/tn", "Aura"], capture_output=True, timeout=10,
                               creationflags=sans_fenetre).returncode == 0
    except Exception:
        tache = False
    if tache:
        commande = 'ping -n 3 127.0.0.1 >nul & schtasks /run /tn Aura'
    else:
        pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.isfile(pythonw):
            pythonw = sys.executable
        commande = f'ping -n 3 127.0.0.1 >nul & start "" "{pythonw}" "{os.path.join(DOSSIER, "aura.py")}"'
    log.info("Redémarrage d'Aura demandé (%s).", "tâche Aura" if tache else "direct")
    try:
        subprocess.Popen(f'cmd /c "{commande}"', cwd=DOSSIER, creationflags=sans_fenetre | detache, close_fds=True)
    except Exception as e:
        log.info("Redémarrage impossible (%s).", e)
        return
    noyau.quitter()


class Reglages:
    """Module « reglages » : crée la fenêtre à la demande (rien en mémoire tant qu'on ne l'ouvre pas)."""

    def __init__(self, noyau):
        self.noyau = noyau
        self.fenetre = None

    def ouvrir(self, section=None):
        if self.fenetre is None:
            self.fenetre = FenetreReglages(self.noyau)
        self.fenetre.ouvrir(section)

    def demarrer(self):
        self.noyau.services["reglages"] = self

    def arreter(self):
        self.noyau.services.pop("reglages", None)
        if self.fenetre is not None:
            self.fenetre.close()
            self.fenetre = None
