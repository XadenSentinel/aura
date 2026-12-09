# -*- coding: utf-8 -*-
"""
dynamic_island.py — La Dynamic Island d'Aura.

Au repos : un tout petit rond noir en haut au milieu de l'écran principal.
Il s'allonge tout seul pour montrer ce qui se passe :
  • pastille orange + nom de l'appli qui utilise ton MICRO, verte pour la CAMÉRA ;
  • point rouge « LIVE 1:02:33 » quand tu streames avec OBS ;
  • en mode jeu : CPU / GPU / température par-dessus le jeu.
Et il « réagit » quelques secondes : nouveau morceau, volume (touches du clavier), notification.

Souris dessus → l'île se déplie, avec 5 pages (icônes en bas) :
  Accueil (heure, musique, volume de l'appli qui joue) · Presse-papiers · Dépôt de fichiers
  · Stream (scènes OBS, micro, LIVE) · Jeu (mode jeu).

Léger : rien ne tourne au repos (le micro/caméra est signalé par Windows lui-même,
le presse-papiers aussi). Un minuteur d'1 s ne tourne que si l'île est ouverte,
si tu es en LIVE, ou en mode jeu.
"""

import json
import logging
import os
import time

from PySide6.QtCore import (QEasingCurve, QFileInfo, QMimeData, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl,
                            QVariantAnimation, Signal)
from PySide6.QtGui import (QColor, QDrag, QFont, QFontDatabase, QFontMetricsF, QGuiApplication, QImage,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRegion)
from PySide6.QtWidgets import QFileIconProvider, QWidget

import windows_api as wa
from dock import JOURS, MOIS, dessiner_marbre
from panneaux import police, texte

# L'île reste noire quel que soit le thème (comme sur un téléphone) : ses couleurs sont fixes.
BLANC = QColor(245, 245, 247, 240)
GRIS = QColor(220, 220, 228, 150)
GRIS_PALE = QColor(220, 220, 228, 90)


def stylo(alpha=235, largeur=1.6):
    s = QPen(QColor(245, 245, 247, alpha), largeur)
    s.setCapStyle(Qt.PenCapStyle.RoundCap)
    s.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return s

log = logging.getLogger("aura")

NOIR = QColor(8, 8, 10)
ORANGE = QColor(255, 159, 10)      # micro (comme sur iPhone)
VERT = QColor(48, 209, 88)         # caméra
ROUGE = QColor(255, 69, 58)        # LIVE
VIOLET = QColor(175, 130, 255)     # mode jeu
BLURPLE = QColor(88, 101, 242)     # Discord

DOSSIER = os.path.dirname(os.path.abspath(__file__))
FICHIER_ILE = os.path.join(DOSSIER, "ile.json")

ONGLETS = [("accueil", "", "A"), ("presse", "", "P"), ("depot", "", "D"),
           ("stream", "", "S"), ("jeu", "", "J"), ("discord", "\ue7f6", "V")]
GLYPHE_MICRO, GLYPHE_MICRO_COUPE = "", ""

VK_VOLUME_MUET, VK_VOLUME_BAS, VK_VOLUME_HAUT = 0xAD, 0xAE, 0xAF

_famille_icones = None


def police_icones(px):
    """La police d'icônes de Windows 11 (Segoe Fluent Icons), ou celle de Windows 10 en secours."""
    global _famille_icones
    if _famille_icones is None:
        familles = set(QFontDatabase.families())
        _famille_icones = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in familles), "")
    f = QFont(_famille_icones or "Segoe UI")
    f.setPixelSize(int(px))
    return f


def glyphe(p, rect, code, secours, couleur, px=15):
    police_icones(px)
    if _famille_icones:
        texte(p, rect, code, police_icones(px), couleur, Qt.AlignmentFlag.AlignCenter)
    else:
        texte(p, rect, secours, police(px * 0.85, True), couleur, Qt.AlignmentFlag.AlignCenter)


def _melange(a, b, t):
    return a + (b - a) * t


class Ile(QWidget):
    LARGEUR = 500          # fenêtre fixe et invisible : l'île grandit dedans (seule l'île capte la souris)
    HAUTEUR = 190
    HAUT = 6
    ROND = 12
    OUVERTE = (440, 152)
    ZONE = 112             # hauteur de la page (le reste = rangée d'onglets)
    PAD = 18

    micro_camera_change = Signal(object)      # émis depuis le fil qui guette Windows

    def __init__(self, module):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Aura — Île")
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.module = module
        self.noyau = module.noyau
        self.resize(self.LARGEUR, self.HAUTEUR)

        self.vue = "repos"                 # repos / reaction / ouverte
        self.page = "accueil"
        self.reaction = None               # dict : type + données
        self.zones = {}
        self._survol = None
        self.pochette = None
        self._cle_pochette = None
        self._titre_avant = None
        self.son_etat = None
        self._glisse_volume = False
        self._appui_depot = None
        self.micro_camera = {"micro": [], "camera": []}
        self.stats = None                  # mode jeu
        self.presse = []                   # [(type, valeur)] du plus récent au plus vieux (en mémoire seulement)
        self._presse_ignorer = False
        self.depot = []
        self._icones_depot = {}
        self._charger()

        self._p = 1.0
        self._de = self._vers = self._cible()
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._pas)
        self._ouvrir_plus_tard = QTimer(self, singleShot=True, interval=70)
        self._ouvrir_plus_tard.timeout.connect(lambda: self.aller("ouverte"))
        self._fermer_plus_tard = QTimer(self, singleShot=True, interval=380)
        self._fermer_plus_tard.timeout.connect(self._refermer)
        self._fin_reaction = QTimer(self, singleShot=True)
        self._fin_reaction.timeout.connect(self._reaction_finie)
        self._garde_jeu = QTimer(self, interval=150)     # en partie : l'île devient « fantôme » pour la souris
        self._garde_jeu.timeout.connect(self._verifier_jeu)
        self._traversable = False
        self._tic = QTimer(self, interval=1000)
        self._tic.setTimerType(Qt.TimerType.CoarseTimer)
        self._tic.timeout.connect(self._tic_tac)
        self._n_tic = 0
        self.micro_camera_change.connect(self._micro_camera)
        self._appliquer_masque()

    # ================================================================== services
    @property
    def systeme(self):
        return self.noyau.services.get("systeme")

    @property
    def obs(self):
        return self.module.obs

    @property
    def discord(self):
        return getattr(self.module, "discord", None)

    def discord_change(self):
        if self.vue == "repos":
            self._animer()
        else:
            self.update()

    @property
    def musique(self):
        s = self.systeme
        return getattr(s, "musique", None) if s is not None else None

    @property
    def mode_jeu(self):
        return getattr(self.noyau, "mode_jeu", False)

    # ================================================================== rangement (dépôt)
    def _charger(self):
        try:
            with open(FICHIER_ILE, encoding="utf-8") as f:
                d = json.load(f)
            self.depot = [c for c in d.get("depot", []) if os.path.exists(c)]
        except (OSError, ValueError):
            self.depot = []

    def _sauver(self):
        try:
            with open(FICHIER_ILE, "w", encoding="utf-8") as f:
                json.dump({"depot": self.depot}, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    # ================================================================== géométrie
    def placer(self):
        ecran = getattr(self, "ecran", None)
        if ecran not in QGuiApplication.screens():
            ecran = self.ecran = QGuiApplication.primaryScreen()
        geo = ecran.geometry()
        self.move(geo.x() + (geo.width() - self.LARGEUR) // 2, geo.y())

    def indicateurs(self):
        """Ce qui s'affiche dans la pilule au repos : [(couleur, texte)]."""
        items = []
        for nom in self.micro_camera.get("micro", []):
            items.append((ORANGE, nom))
        for nom in self.micro_camera.get("camera", []):
            if (ORANGE, nom) in items:
                items[items.index((ORANGE, nom))] = (VERT, nom)       # caméra + micro : le vert l'emporte
            else:
                items.append((VERT, nom))
        if self.obs is not None and self.obs.live:
            items.append((ROUGE, "LIVE " + self.obs.duree_live()))
        dc = self.discord
        if dc is not None and dc.salon:
            n = len(dc.membres)            # pas les noms de qui parle : ça bougeait sans arrêt
            items.append((BLURPLE, ("Micro coupé · " if dc.micro_coupe else "") + f"{n} en vocal"))
        rec = self._video_en_cours()
        if rec is not None:
            items.append((ROUGE, "REC " + rec))
        if self.mode_jeu and self.stats:
            st = self.stats
            t = f"{st['fps']} FPS  ·  " if st.get("fps") else ""
            t += f"CPU {round(st['cpu'] * 100)} %"
            if st.get("gpu") is not None:
                t += f"  ·  GPU {round(st['gpu'] * 100)} %  ·  {st['temp']}°"
            items.append((VIOLET, t))
        return items

    def _taille_reaction(self):
        t = (self.reaction or {}).get("type")
        if t == "texte":
            w = QFontMetricsF(police(12.5, True)).horizontalAdvance(self.reaction.get("texte", "")) + 44
            return (min(460.0, max(200.0, w)), 38)
        return {"musique": (340, 48), "volume": (280, 38), "notif": (390, 58), "capture": (330, 58),
                "bilan": (420, 78)}.get(t, (280, 38))

    def _cible(self):
        if self.vue == "ouverte":
            w, h = self.OUVERTE
        elif self.vue == "reaction" and self.reaction:
            w, h = self._taille_reaction()
        else:
            items = self.indicateurs()
            if items:
                fm = QFontMetricsF(police(12, True))
                w = 22 + sum(14 + fm.horizontalAdvance(t) for _c, t in items) + 13 * (len(items) - 1)
                w, h = min(460.0, w), 26
            else:
                w = h = self.ROND
        return QRectF((self.LARGEUR - w) / 2, self.HAUT, w, h)

    def forme(self):
        p = self._p
        de, vers = self._de, self._vers
        w = max(self.ROND, _melange(de.width(), vers.width(), p))
        h = max(self.ROND, _melange(de.height(), vers.height(), p))
        return QRectF((self.LARGEUR - w) / 2, self.HAUT, w, h)

    def _zone_capte(self, r):
        if r.width() <= self.ROND + 1:
            return QRect(int(r.center().x() - 60), 0, 120, int(r.bottom() + 16))     # facile à attraper (souris, fichier)
        return r.adjusted(-2, -self.HAUT, 2, 6).toAlignedRect()

    def _appliquer_masque(self):
        self.setMask(QRegion(self._zone_capte(self.forme())))

    # ================================================================== changements d'état
    def aller(self, vue):
        if vue == "ouverte" and self.noyau.plein_ecran and not self.mode_jeu:
            return
        if vue == "reaction" and not self.reaction:
            vue = "repos"
        self.vue = vue
        if vue == "ouverte":
            self._rafraichir()
            wa.garder_au_dessus(int(self.winId()))
        self._regler_tic()
        self._animer()

    def _animer(self):
        cible = self._cible()
        if cible == self._vers and self._anim.state() != QVariantAnimation.State.Running:
            self._appliquer_masque()
            self.update()
            return
        self._de = self.forme()
        self._vers = cible
        grandit = cible.width() * cible.height() > self._de.width() * self._de.height()
        self._anim.stop()
        self._p = 0.0
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(420 if grandit else 280)
        self._anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.OutBack if grandit else QEasingCurve.Type.InOutCubic))
        self._anim.start()

    def _pas(self, v):
        self._p = float(v)
        self._appliquer_masque()
        self.update()

    def _ajuster_sans_animation(self):
        """La pilule du repos change un peu de largeur (chrono du LIVE…) : on suit sans rebond."""
        if self._anim.state() == QVariantAnimation.State.Running:
            return
        self._de = self._vers = self._cible()
        self._p = 1.0
        self._appliquer_masque()
        self.update()

    def _refermer(self):
        if self._glisse_volume or self._appui_depot is not None:
            return
        self.aller("reaction" if self.reaction else "repos")

    def replier_tout_de_suite(self):
        self._anim.stop()
        for m in (self._ouvrir_plus_tard, self._fermer_plus_tard, self._fin_reaction):
            m.stop()
        self.reaction = None
        self.vue = "repos"
        self._de = self._vers = self._cible()
        self._p = 1.0
        self._regler_tic()
        self._appliquer_masque()
        self.update()

    # ------------------------------------------------------------------ réactions (quelques secondes)
    def reagir(self, type_, duree=3.0, **donnees):
        if not self.isVisible() or self.vue == "ouverte":
            return
        self.reaction = dict(donnees, type=type_)
        self._fin_reaction.start(int(duree * 1000))
        self.aller("reaction")

    def _reaction_finie(self):
        self.reaction = None
        if self.vue == "reaction":
            self.aller("repos")

    # ------------------------------------------------------------------ minuteur (seulement si utile)
    def _regler_tic(self):
        besoin = self.vue == "ouverte" or self.mode_jeu or (self.obs is not None and self.obs.live) \
            or self._video_en_cours() is not None
        if besoin and not self._tic.isActive():
            self._tic.start()
        elif not besoin:
            self._tic.stop()

    def _video_en_cours(self):
        video = self.noyau.services.get("video")
        return video.duree() if video is not None else None

    def video_change(self):
        """Appelé par video.py au début / à la fin d'un enregistrement."""
        self._regler_tic()
        if self.vue == "repos":
            self._animer()
        else:
            self.update()

    def _tic_tac(self):
        self._n_tic += 1
        if self.mode_jeu and self._n_tic % 2 == 0:
            self.stats = self.module.lire_stats()
            wa.garder_au_dessus(int(self.winId()))
        if self.vue == "ouverte":
            self._rafraichir()
        elif self.vue == "repos":
            self._ajuster_sans_animation()

    # ================================================================== données
    def _rafraichir(self):
        s = self.systeme
        if s is not None:
            try:
                self.son_etat = s.son_musique() if self.musique else s.son()
            except Exception as ex:
                log.warning("Île : lecture du son impossible (%r)", ex)
                self.son_etat = None
        if self.page == "jeu" and not self.mode_jeu:
            self.stats = self.module.lire_stats()
        self.update()

    def musique_changee(self, info):
        cle = (info or {}).get("titre"), (info or {}).get("artiste")
        if cle != self._cle_pochette:
            self._cle_pochette = cle
            self.pochette = None
            if info and info.get("pochette"):
                pm = QPixmap()
                if pm.loadFromData(info["pochette"]):
                    self.pochette = pm
        titre = (info or {}).get("titre")
        if titre and self._titre_avant is not None and titre != self._titre_avant and info.get("en_lecture", True) \
                and self.noyau.reglage("ile_reactions") and not self.mode_jeu:
            self.reagir("musique")
        if titre:
            self._titre_avant = titre
        elif self._titre_avant is None:
            self._titre_avant = ""
        if self.vue != "repos":
            self.update()

    def _micro_camera(self, etat):
        self.micro_camera = etat
        if self.vue == "repos":
            self._animer()

    @property
    def en_stream(self):
        """Mode stream auto : OBS est en LIVE et le réglage est actif."""
        return bool(self.obs is not None and self.obs.live and self.noyau.reglage("mode_stream_auto"))

    def obs_change(self):
        live = self.en_stream
        if live != getattr(self.noyau, "mode_stream", False):
            self.noyau.mode_stream = live
            log.info("Mode stream %s.", "activé (LIVE)" if live else "terminé")
            morceaux = []
            if live and self.noyau.reglage("stream_couper_notifs"):
                morceaux.append("notifs coupées")
            if live and self.noyau.reglage("stream_cacher_presse"):
                morceaux.append("presse-papiers masqué")
            if live:
                self.reaction = None
                self.reagir("texte", duree=4.0, texte="● En direct" + (" · " + ", ".join(morceaux) if morceaux else ""))
            else:
                self.reagir("texte", duree=3.0, texte="Stream terminé · bon boulot 👏")
        self._regler_tic()
        if self.vue == "repos":
            self._animer()
        else:
            self.update()

    def notification(self, notif):
        if self.mode_jeu or self.noyau.plein_ecran or not self.noyau.reglage("ile_reactions"):
            return
        if self.en_stream and self.noyau.reglage("stream_couper_notifs"):
            return
        logo = None
        if notif.get("logo"):
            pm = QPixmap()
            if pm.loadFromData(notif["logo"]):
                logo = pm
        self.reagir("notif", duree=5.0, notif=notif, logo=logo)

    def touche_volume(self, vk):
        s = self.systeme
        if s is None:
            return
        if vk == VK_VOLUME_MUET:
            s.basculer_muet()
        else:
            s.regler_volume(0.02 if vk == VK_VOLUME_HAUT else -0.02)
        etat = s.son()
        if etat:
            if self.vue == "ouverte":
                self._rafraichir()
            else:
                self.reagir("volume", duree=1.8, vol=etat[0], muet=etat[1])

    # ------------------------------------------------------------------ presse-papiers
    def presse_change(self):
        if self._presse_ignorer:
            self._presse_ignorer = False
            return
        mime = QGuiApplication.clipboard().mimeData()
        if mime is None:
            return
        # les gestionnaires de mots de passe demandent à ne pas être retenus : on respecte
        if any("ExcludeClipboardContentFromMonitorProcessing" in f or "Clipboard Viewer Ignore" in f
               for f in mime.formats()):
            return
        element = None
        if mime.hasImage():
            donnee = mime.imageData()
            img = donnee.toImage() if hasattr(donnee, "toImage") else QImage(donnee) if donnee is not None else QImage()
            if not img.isNull():
                element = ("image", img)
        elif mime.hasText():
            t = mime.text().strip()
            if t:
                element = ("texte", t[:2000])
        if element is None:
            return
        if element[0] == "texte":
            self.presse = [e for e in self.presse if not (e[0] == "texte" and e[1] == element[1])]
        self.presse.insert(0, element)
        del self.presse[8:]
        if self.vue == "ouverte" and self.page == "presse":
            self.update()

    def recopier(self, i):
        if i >= len(self.presse):
            return
        type_, valeur = self.presse[i]
        self._presse_ignorer = True
        if type_ == "image":
            QGuiApplication.clipboard().setImage(valeur)
        else:
            QGuiApplication.clipboard().setText(valeur)
        self.presse.insert(0, self.presse.pop(i))
        self.update()

    # ------------------------------------------------------------------ dépôt de fichiers
    def ajouter_fichiers(self, chemins):
        for c in chemins:
            c = os.path.normpath(c)
            if c in self.depot:
                self.depot.remove(c)
            self.depot.insert(0, c)
        del self.depot[14:]
        self._sauver()
        self.update()

    def _icone_fichier(self, chemin):
        pm = self._icones_depot.get(chemin)
        if pm is None:
            ic = QFileIconProvider().icon(QFileInfo(chemin))
            pm = ic.pixmap(QSize(64, 64)) if not ic.isNull() else QPixmap()
            self._icones_depot[chemin] = pm
        return pm

    # ================================================================== souris
    # ------------------------------------------------------------------ jeu en plein écran
    def regler_garde_jeu(self):
        """Mode jeu + jeu en plein écran : on surveille si le jeu cache la souris (= tu es en pleine partie)."""
        if self.mode_jeu and self.noyau.plein_ecran:
            if not self._garde_jeu.isActive():
                self._garde_jeu.start()
            self._verifier_jeu()
        else:
            self._garde_jeu.stop()
            self._rendre_traversable(False)

    def _verifier_jeu(self):
        self._rendre_traversable(not wa.curseur_visible())

    def _rendre_traversable(self, oui):
        if oui == self._traversable:
            return
        self._traversable = oui
        wa.traverser_souris(int(self.winId()), oui)
        if oui:
            self._ouvrir_plus_tard.stop()
            if self.vue == "ouverte":
                self.aller("repos")

    def enterEvent(self, _e):
        self._fermer_plus_tard.stop()
        if self._traversable:
            return
        if self.vue != "ouverte":
            self._ouvrir_plus_tard.start()

    def leaveEvent(self, _e):
        self._ouvrir_plus_tard.stop()
        self._survol = None
        self._fermer_plus_tard.start()
        self.update()

    def _zone_a(self, pos):
        if self.vue != "ouverte" or self._p < 0.9:
            return None
        for nom, r in self.zones.items():
            if r.contains(pos):
                return nom
        return None

    def mouseMoveEvent(self, e):
        if self._glisse_volume:
            self._volume_a(e.position().x())
            return
        if self._appui_depot is not None:
            i, depart = self._appui_depot
            if (e.position() - depart).manhattanLength() > 6:
                self._appui_depot = None
                self._glisser_fichier(i)
            return
        z = self._zone_a(e.position())
        if z != self._survol:
            self._survol = z
            self.setCursor(Qt.CursorShape.PointingHandCursor if z else Qt.CursorShape.ArrowCursor)
            self.update()

    def mousePressEvent(self, e):
        if self.vue != "ouverte":
            if self.vue == "reaction" and self.reaction and self.reaction["type"] == "notif":
                self._ouvrir_notif(self.reaction["notif"])
                self._fin_reaction.stop()
                self._reaction_finie()
                return
            if self.vue == "reaction" and self.reaction and self.reaction["type"] == "capture" \
                    and self.reaction.get("chemin"):
                try:
                    os.startfile(self.reaction["chemin"])
                except (OSError, AttributeError):
                    pass
                self._fin_reaction.stop()
                self._reaction_finie()
                return
            self._ouvrir_plus_tard.stop()
            self.aller("ouverte")
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        z = self._zone_a(e.position())
        if z is None:
            return
        s = self.systeme
        nom, _, n = z.partition(":")
        if nom == "onglet":
            self.page = n
        elif nom == "depot":
            self._appui_depot = (int(n), e.position())
        elif nom == "depot_x":
            i = int(n)
            if i < len(self.depot):
                self.depot.pop(i)
                self._sauver()
        elif nom == "presse":
            self.recopier(int(n))
        elif nom == "scene" and self.obs is not None:
            if int(n) < len(self.obs.scenes):
                self.obs.changer_scene(self.obs.scenes[int(n)])
        elif nom == "stream_micro" and self.obs is not None:
            self.obs.basculer_micro()
        elif nom == "jeu_bascule":
            self.module.basculer_mode_jeu()
        elif nom.startswith("discord_") and self.discord is not None:
            {"discord_micro": self.discord.basculer_micro, "discord_casque": self.discord.basculer_casque,
             "discord_quitter": self.discord.quitter_salon}.get(nom, lambda: None)()
        elif s is not None and nom in ("prec", "lecture", "suiv"):
            {"prec": s.precedent, "lecture": s.lecture_pause, "suiv": s.suivant}[nom]()
        elif s is not None and nom == "hp":
            if self.musique:
                s.basculer_muet_musique()
            else:
                s.basculer_muet()
        elif nom == "volume":
            self._glisse_volume = True
            self._volume_a(e.position().x())
        self._rafraichir()

    def mouseReleaseEvent(self, _e):
        self._glisse_volume = False
        if self._appui_depot is not None:
            i = self._appui_depot[0]
            self._appui_depot = None
            if i < len(self.depot):
                try:
                    os.startfile(self.depot[i])
                except (OSError, AttributeError):
                    pass
        if not self.underMouse():
            self._fermer_plus_tard.start()

    def wheelEvent(self, e):
        s = self.systeme
        if s is None or self.vue != "ouverte":
            return
        cran = e.angleDelta().y() / 120
        if cran:
            if self.musique:
                s.regler_volume_musique(0.04 * cran)
            else:
                s.regler_volume(0.04 * cran)
            self._rafraichir()

    def _volume_a(self, x):
        s = self.systeme
        r = self.zones.get("volume")
        if s is None or r is None or not self.son_etat:
            return
        barre = r.adjusted(4, 0, -4, 0)
        voulu = max(0.0, min(1.0, (x - barre.left()) / barre.width()))
        if self.musique:
            s.regler_volume_musique(voulu - self.son_etat[0])
        else:
            s.regler_volume(voulu - self.son_etat[0])
        self._rafraichir()

    def _glisser_fichier(self, i):
        if i >= len(self.depot):
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(self.depot[i])])
        drag = QDrag(self)
        drag.setMimeData(mime)
        pm = self._icone_fichier(self.depot[i])
        if not pm.isNull():
            drag.setPixmap(pm.scaled(40, 40, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))
        drag.exec(Qt.DropAction.CopyAction)

    def _ouvrir_notif(self, notif):
        bulles = self.noyau.services.get("bulles")
        if bulles is not None:
            bulles.ouvrir_appli(notif)

    # ------------------------------------------------------------------ glisser-déposer vers l'île
    def dragEnterEvent(self, e):
        log.info("Île : fichier qui arrive (%s)", ", ".join(e.mimeData().formats()[:4]))
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._fermer_plus_tard.stop()
            self.page = "depot"
            if self.vue != "ouverte":
                self.aller("ouverte")
            else:
                self.update()

    def nativeEvent(self, type_evt, message):
        # Aura lancé en admin : les fichiers arrivent par WM_DROPFILES (voir windows_api.autoriser_depot_admin).
        try:
            msg = wa.MSG.from_address(int(message))
            if msg.message == wa.WM_DROPFILES:
                chemins = wa.fichiers_deposes(msg.wParam)
                log.info("Île : %d fichier(s) déposé(s)", len(chemins))
                if chemins:
                    self.ajouter_fichiers(chemins)
                    self.page = "depot"
                    self.aller("ouverte")
                    self._fermer_plus_tard.stop()
                return True, 0
        except Exception:
            pass
        return False, 0

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragLeaveEvent(self, _e):
        self._fermer_plus_tard.start()

    def dropEvent(self, e):
        chemins = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if chemins:
            self.ajouter_fichiers(chemins)
            e.acceptProposedAction()

    # ================================================================== dessin
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = self.forme()
        # Windows ignore les pixels 100 % transparents (souris ET glisser-déposer passent à travers) :
        # on peint une zone quasi invisible autour de l'île pour qu'elle attrape bien le fichier.
        p.fillRect(self._zone_capte(r), QColor(0, 0, 0, 1))
        grand = r.height() > 30
        rayon = r.height() / 2 if not grand else min(r.height() / 2, 30.0)
        chemin = QPainterPath()
        chemin.addRoundedRect(r, rayon, rayon)
        p.fillPath(chemin, NOIR)
        if grand:
            force = min(1.0, (r.height() - 30) / 60)
            dessiner_marbre(p, r, chemin, self.devicePixelRatioF(), centre=(0.5, 0.18), opacite=0.55 * force, noir=True)
            reflet = QLinearGradient(r.topLeft(), r.bottomLeft())
            reflet.setColorAt(0.0, QColor(255, 255, 255, int(24 * force)))
            reflet.setColorAt(0.4, QColor(255, 255, 255, 0))
            p.fillPath(chemin, reflet)
        p.setPen(QPen(QColor(255, 255, 255, 28), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(chemin)
        self.zones = {}
        opacite = max(0.0, min(1.0, (self._p - 0.55) / 0.4))
        if opacite > 0:
            p.save()
            p.setClipPath(chemin)
            p.setOpacity(opacite)
            v = self._vers
            if self.vue == "ouverte":
                self._dessiner_ouverte(p, v)
            elif self.vue == "reaction" and self.reaction:
                self._dessiner_reaction(p, v)
            else:
                self._dessiner_indicateurs(p, v)
            p.restore()
        p.end()

    # ------------------------------------------------------------------ repos : pastilles
    def _dessiner_indicateurs(self, p, r):
        items = self.indicateurs()
        if not items or r.height() < 20:
            return
        fnt = police(12, True)
        fm = QFontMetricsF(fnt)
        x = r.left() + 11
        cy = r.center().y()
        for couleur, t in items:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(couleur)
            p.drawEllipse(QPointF(x + 3.5, cy), 3.5, 3.5)
            largeur = fm.horizontalAdvance(t) + 2
            texte(p, QRectF(x + 12, r.top(), largeur, r.height()), t, fnt, BLANC)
            x += 14 + largeur + 13

    # ------------------------------------------------------------------ réactions
    def _dessiner_reaction(self, p, r):
        t = self.reaction["type"]
        if t == "musique" and self.musique:
            m = self.musique
            poch = QRectF(r.left() + 10, r.top() + 8, 32, 32)
            self._dessiner_pochette(p, poch, 8)
            texte(p, QRectF(poch.right() + 10, r.top() + 6, r.width() - 110, 19), m.get("titre", ""),
                  police(13, True), BLANC)
            texte(p, QRectF(poch.right() + 10, r.top() + 24, r.width() - 110, 17), m.get("artiste", ""),
                  police(11.5), GRIS)
            p.setPen(Qt.PenStyle.NoPen)                    # petit égaliseur (immobile : zéro calcul)
            p.setBrush(VERT)
            bx = r.right() - 34
            for k, hb in enumerate((10, 16, 7, 13)):
                p.drawRoundedRect(QRectF(bx + k * 5, r.center().y() - hb / 2, 3, hb), 1.5, 1.5)
        elif t == "volume":
            self._dessiner_volume(p, QRectF(r.left() + 14, r.top() + 7, r.width() - 66, 24),
                                  (self.reaction["vol"], self.reaction["muet"]), zone=False)
            texte(p, QRectF(r.right() - 50, r.top(), 36, r.height()),
                  "muet" if self.reaction["muet"] else f"{round(self.reaction['vol'] * 100)}", police(12, True),
                  GRIS, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        elif t == "notif":
            n = self.reaction["notif"]
            logo = QRectF(r.left() + 12, r.top() + 12, 34, 34)
            forme = QPainterPath()
            forme.addRoundedRect(logo, 9, 9)
            p.save()
            p.setClipPath(forme)
            p.fillPath(forme, QColor(255, 255, 255, 22))
            if self.reaction.get("logo") is not None:
                pm = self.reaction["logo"]
                p.drawPixmap(logo.adjusted(3, 3, -3, -3), pm, QRectF(pm.rect()))
            else:
                texte(p, logo, (n.get("appli", "")[:1] or "•").upper(), police(16, True), BLANC,
                      Qt.AlignmentFlag.AlignCenter)
            p.restore()
            tx = logo.right() + 11
            tw = r.right() - 20 - tx
            texte(p, QRectF(tx, r.top() + 9, tw, 19), n.get("titre") or n.get("appli", ""), police(13, True), BLANC)
            texte(p, QRectF(tx, r.top() + 29, tw, 18), n.get("texte") or n.get("appli", ""), police(12), GRIS)
        elif t == "capture":
            img = self.reaction["image"]
            zone = QRectF(r.left() + 12, r.top() + 9, 64, 40)
            k = min(zone.width() / max(1, img.width()), zone.height() / max(1, img.height()))
            w, h = img.width() * k, img.height() * k
            vign = QRectF(zone.center().x() - w / 2, zone.center().y() - h / 2, w, h)
            forme = QPainterPath()
            forme.addRoundedRect(vign, 6, 6)
            p.save()
            p.setClipPath(forme)
            p.drawPixmap(vign, img, QRectF(img.rect()))
            p.restore()
            tx = zone.right() + 12
            texte(p, QRectF(tx, r.top() + 10, r.right() - 18 - tx, 19), "Capture copiée", police(13, True), BLANC)
            texte(p, QRectF(tx, r.top() + 30, r.right() - 18 - tx, 18),
                  "Enregistrée · aussi dans le dépôt" if self.reaction.get("chemin") else "Copiée (pas enregistrée)",
                  police(12), GRIS)
        elif t == "bilan":
            b = self.reaction
            texte(p, QRectF(r.left() + 22, r.top() + 10, r.width() - 44, 16), "FIN DE PARTIE",
                  police(10, True), GRIS)
            texte(p, QRectF(r.left() + 22, r.top() + 10, r.width() - 44, 16), b.get("jeu", ""),
                  police(11.5, True), BLANC, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            cases = [(b.get("temps", "–"), "de jeu")]
            if b.get("fps"):
                cases.append((f"{b['fps']}", "FPS moyens"))
            if b.get("temp") is not None:
                cases.append((f"{b['temp']}°", "GPU max"))
            pas = (r.width() - 44) / len(cases)
            for k, (val, nom) in enumerate(cases):
                x = r.left() + 22 + k * pas
                if k:
                    p.fillRect(QRectF(x - 1, r.top() + 36, 1, 30), QColor(255, 255, 255, 30))
                texte(p, QRectF(x, r.top() + 32, pas, 24), val, police(17, True), BLANC, Qt.AlignmentFlag.AlignCenter)
                texte(p, QRectF(x, r.top() + 55, pas, 15), nom, police(10.5), GRIS, Qt.AlignmentFlag.AlignCenter)
        else:
            texte(p, r, self.reaction.get("texte", ""), police(12.5, True), BLANC, Qt.AlignmentFlag.AlignCenter)

    # ------------------------------------------------------------------ île ouverte
    def _dessiner_ouverte(self, p, r):
        page = QRectF(r.left(), r.top(), r.width(), self.ZONE)
        {"accueil": self._page_accueil, "presse": self._page_presse, "depot": self._page_depot,
         "stream": self._page_stream, "jeu": self._page_jeu,
         "discord": self._page_discord}.get(self.page, self._page_accueil)(p, page)
        y = r.top() + self.ZONE + 4                       # rangée d'onglets
        pas = 46
        x0 = r.center().x() - pas * (len(ONGLETS) - 1) / 2
        for k, (nom, code, secours) in enumerate(ONGLETS):
            c = QPointF(x0 + k * pas, y + 15)
            zone = QRectF(c.x() - 17, c.y() - 15, 34, 30)
            self.zones["onglet:" + nom] = zone
            actif = nom == self.page
            if actif or self._survol == "onglet:" + nom:
                fond = QPainterPath()
                fond.addRoundedRect(zone, 12, 12)
                p.fillPath(fond, QColor(255, 255, 255, 34 if actif else 18))
            couleur = BLANC if actif else GRIS
            if nom == "stream" and self.obs is not None and self.obs.live:
                couleur = ROUGE
            if nom == "jeu" and self.mode_jeu:
                couleur = VIOLET
            if nom == "discord" and self.discord is not None and self.discord.salon:
                couleur = BLURPLE
            glyphe(p, zone, code, secours, couleur, 15)

    def _dessiner_pochette(self, p, poch, rayon):
        forme = QPainterPath()
        forme.addRoundedRect(poch, rayon, rayon)
        p.save()
        p.setClipPath(forme)
        if self.pochette is not None:
            pm = self.pochette
            cote = min(pm.width(), pm.height())
            p.drawPixmap(poch, pm, QRectF((pm.width() - cote) / 2, (pm.height() - cote) / 2, cote, cote))
        else:
            p.fillPath(forme, QColor(255, 255, 255, 26))
            texte(p, poch, "♪", police(poch.height() * 0.42), GRIS, Qt.AlignmentFlag.AlignCenter)
        p.restore()

    def _heure_date(self):
        lt = time.localtime()
        return time.strftime("%H:%M", lt), f"{JOURS[lt.tm_wday]} {lt.tm_mday} {MOIS[lt.tm_mon - 1]}"

    def _page_accueil(self, p, c):
        pad = self.PAD
        heure, date = self._heure_date()
        m = self.musique
        if not m:
            texte(p, QRectF(c.left() + pad + 4, c.top() + 16, 160, 40), heure, police(34, True), BLANC)
            texte(p, QRectF(c.left() + pad + 6, c.top() + 58, 220, 18), date, police(12.5), GRIS)
            if self.son_etat:
                self._dessiner_volume(p, QRectF(c.right() - pad - 170, c.top() + 34, 170, 24), self.son_etat)
            return
        poch = QRectF(c.left() + pad, c.top() + 14, 54, 54)
        self._dessiner_pochette(p, poch, 12)
        cy = poch.center().y()
        xs = c.right() - pad - 16
        for nom, x in (("suiv", xs), ("lecture", xs - 38), ("prec", xs - 76)):
            zone = QRectF(x - 17, cy - 17, 34, 34)
            self.zones[nom] = zone
            if self._survol == nom:
                fond = QPainterPath()
                fond.addEllipse(zone)
                p.fillPath(fond, QColor(255, 255, 255, 28))
            self._glyphe_lecture(p, nom, zone.center(), m.get("en_lecture"))
        tx = poch.right() + 14
        tw = (xs - 76 - 22) - tx
        texte(p, QRectF(tx, poch.top() + 7, tw, 21), m.get("titre", ""), police(15, True), BLANC)
        texte(p, QRectF(tx, poch.top() + 29, tw, 18), m.get("artiste", ""), police(12.5), GRIS)
        bas = c.top() + 82
        texte(p, QRectF(poch.left() + 2, bas, 48, 20), heure, police(13, True), BLANC)
        texte(p, QRectF(poch.left() + 50, bas, 150, 20), date, police(12), GRIS_PALE)
        if self.son_etat:
            self._dessiner_volume(p, QRectF(c.right() - pad - 170, bas - 2, 170, 24), self.son_etat)

    def _page_presse(self, p, c):
        pad = self.PAD + 4
        if self.en_stream and self.noyau.reglage("stream_cacher_presse"):
            texte(p, c, "Masqué pendant le live", police(13), GRIS, Qt.AlignmentFlag.AlignCenter)
            return
        if not self.presse:
            texte(p, c, "Rien de copié pour l'instant", police(13), GRIS, Qt.AlignmentFlag.AlignCenter)
            return
        y = c.top() + 12
        for i, (type_, valeur) in enumerate(self.presse[:4]):
            ligne = QRectF(c.left() + pad - 8, y, c.width() - 2 * pad + 16, 23)
            cle = f"presse:{i}"
            self.zones[cle] = ligne
            if self._survol == cle:
                fond = QPainterPath()
                fond.addRoundedRect(ligne, 8, 8)
                p.fillPath(fond, QColor(255, 255, 255, 24))
            couleur = BLANC if i == 0 else GRIS
            if type_ == "image":
                vign = QRectF(ligne.left() + 8, ligne.top() + 3, 26, 17)
                p.drawImage(vign, valeur, QRectF(valeur.rect()))
                texte(p, QRectF(vign.right() + 8, ligne.top(), 300, 23),
                      f"Image {valeur.width()} × {valeur.height()}", police(12.5), couleur)
            else:
                texte(p, ligne.adjusted(8, 0, -60, 0), " ".join(valeur.split()), police(12.5), couleur)
            if self._survol == cle:
                texte(p, ligne.adjusted(0, 0, -8, 0), "copier", police(11, True), GRIS,
                      Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            y += 24

    def _page_depot(self, p, c):
        if not self.depot:
            texte(p, QRectF(c.left(), c.top() + 30, c.width(), 22), "Glisse un fichier sur l'île",
                  police(14, True), BLANC, Qt.AlignmentFlag.AlignCenter)
            texte(p, QRectF(c.left(), c.top() + 54, c.width(), 20), "il restera ici, prêt à être reglissé ailleurs",
                  police(12), GRIS, Qt.AlignmentFlag.AlignCenter)
            return
        cellule = 58
        n = min(len(self.depot), 7)
        x0 = c.center().x() - cellule * n / 2
        croix = {}
        for i, chemin in enumerate(self.depot[:7]):
            case = QRectF(x0 + i * cellule, c.top() + 12, cellule, 88)
            self.zones[f"depot:{i}"] = case
            survol = self._survol in (f"depot:{i}", f"depot_x:{i}")
            if survol:
                fond = QPainterPath()
                fond.addRoundedRect(case.adjusted(2, 0, -2, 0), 12, 12)
                p.fillPath(fond, QColor(255, 255, 255, 22))
            pm = self._icone_fichier(chemin)
            ic = QRectF(case.center().x() - 20, case.top() + 8, 40, 40)
            if not pm.isNull():
                p.drawPixmap(ic, pm, QRectF(pm.rect()))
            nom = os.path.basename(chemin) or chemin
            fm = QFontMetricsF(police(10.5))
            p.setFont(police(10.5))
            p.setPen(BLANC if survol else GRIS)
            p.drawText(QRectF(case.left() + 3, ic.bottom() + 5, case.width() - 6, 16),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                       fm.elidedText(nom, Qt.TextElideMode.ElideMiddle, case.width() - 6))
            if survol:
                x = QRectF(case.right() - 18, case.top() + 2, 16, 16)
                croix[f"depot_x:{i}"] = x
                rond = QPainterPath()
                rond.addEllipse(x)
                p.fillPath(rond, QColor(255, 255, 255, 60 if self._survol == f"depot_x:{i}" else 34))
                p.setPen(stylo(230, 1.3))
                cx = x.center()
                p.drawLine(cx + QPointF(-3, -3), cx + QPointF(3, 3))
                p.drawLine(cx + QPointF(-3, 3), cx + QPointF(3, -3))
        # les croix passent avant les cases quand on cherche ce qui est cliqué
        self.zones = {**croix, **self.zones}

    def _page_stream(self, p, c):
        pad = self.PAD + 4
        o = self.obs
        if o is None or not o.connecte:
            texte(p, QRectF(c.left() + pad, c.top() + 18, c.width() - 2 * pad, 22), "OBS n'est pas relié",
                  police(15, True), BLANC)
            msg = o.erreur if o is not None and o.erreur else "OBS fermé"
            texte(p, QRectF(c.left() + pad, c.top() + 42, c.width() - 2 * pad, 18), msg, police(12.5), GRIS)
            texte(p, QRectF(c.left() + pad, c.top() + 64, c.width() - 2 * pad, 18),
                  "Dans OBS : Outils → Paramètres du serveur WebSocket", police(12), GRIS_PALE)
            return
        y = c.top() + 14
        if o.live:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ROUGE)
            p.drawEllipse(QPointF(c.left() + pad + 5, y + 11), 5, 5)
            texte(p, QRectF(c.left() + pad + 16, y, 220, 22), "EN DIRECT  " + o.duree_live(), police(14, True), BLANC)
        else:
            texte(p, QRectF(c.left() + pad, y, 200, 22), "Hors ligne", police(14, True), GRIS)
        if o.micro:
            bouton = QRectF(c.right() - pad - 104, y - 2, 96, 28)
            self.zones["stream_micro"] = bouton
            fond = QPainterPath()
            fond.addRoundedRect(bouton, 14, 14)
            p.fillPath(fond, QColor(255, 69, 58, 90) if o.micro_muet else
                       QColor(255, 255, 255, 40 if self._survol == "stream_micro" else 24))
            glyphe(p, QRectF(bouton.left() + 8, bouton.top(), 22, bouton.height()),
                   GLYPHE_MICRO_COUPE if o.micro_muet else GLYPHE_MICRO, "M", BLANC, 13)
            texte(p, QRectF(bouton.left() + 32, bouton.top(), 60, bouton.height()),
                  "coupé" if o.micro_muet else "micro", police(12, True), BLANC)
        fnt = police(12.5, True)
        fm = QFontMetricsF(fnt)
        x, y = c.left() + pad, c.top() + 48
        for i, nom in enumerate(o.scenes):
            w = min(fm.horizontalAdvance(nom) + 26, c.width() - 2 * pad)
            if x + w > c.right() - pad:
                x, y = c.left() + pad, y + 32
                if y > c.bottom() - 26:
                    break
            pastille = QRectF(x, y, w, 27)
            self.zones[f"scene:{i}"] = pastille
            fond = QPainterPath()
            fond.addRoundedRect(pastille, 13.5, 13.5)
            actuelle = nom == o.scene
            if actuelle:
                p.fillPath(fond, QColor(245, 245, 247, 235))
            else:
                p.fillPath(fond, QColor(255, 255, 255, 38 if self._survol == f"scene:{i}" else 20))
            texte(p, pastille.adjusted(8, 0, -8, 0), nom, fnt, NOIR if actuelle else BLANC,
                  Qt.AlignmentFlag.AlignCenter)
            x += w + 8

    def _page_jeu(self, p, c):
        pad = self.PAD + 4
        on = self.mode_jeu
        bouton = QRectF(c.left() + pad, c.top() + 18, 160, 44)
        self.zones["jeu_bascule"] = bouton
        fond = QPainterPath()
        fond.addRoundedRect(bouton, 22, 22)
        p.fillPath(fond, QColor(175, 130, 255, 150) if on else
                   QColor(255, 255, 255, 40 if self._survol == "jeu_bascule" else 24))
        glyphe(p, QRectF(bouton.left() + 12, bouton.top(), 26, bouton.height()), "", "J", BLANC, 16)
        texte(p, QRectF(bouton.left() + 42, bouton.top(), 114, bouton.height()),
              "Mode jeu : ON" if on else "Mode jeu : OFF", police(13, True), BLANC)
        p.setFont(police(11))
        p.setPen(GRIS_PALE)
        p.drawText(QRectF(c.left() + pad + 4, c.top() + 68, 190, 36),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                   "Notifs coupées · l'île reste\naffichée pendant le jeu" if on else
                   "Coupe les notifs et affiche\ntes stats par-dessus le jeu")
        st = self.stats or {}
        lignes = [("CPU", f"{round(st['cpu'] * 100)} %" if "cpu" in st else "–"),
                  ("RAM", f"{round(st['ram'] * 100)} %" if "ram" in st else "–"),
                  ("GPU", f"{round(st['gpu'] * 100)} %" if st.get("gpu") is not None else "–"),
                  ("Temp. GPU", f"{st['temp']} °C" if st.get("temp") is not None else "–"),
                  ("FPS", str(st["fps"]) if st.get("fps") else
                   {"absent": "PresentMon ?", "droits": "droits ?"}.get(st.get("fps_etat"), "–"))]
        x = c.left() + 220
        for k, (nom, val) in enumerate(lignes):
            yy = c.top() + 8 + k * 18
            texte(p, QRectF(x, yy, 90, 18), nom, police(12), GRIS)
            texte(p, QRectF(x + 90, yy, c.right() - pad - x - 90, 18), val, police(12.5, True), BLANC,
                  Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def _page_discord(self, p, c):
        pad = self.PAD + 4
        dc = self.discord
        if dc is None or not dc.connecte or not dc.salon:
            titre = "Pas en vocal" if dc is not None and dc.connecte else "Discord n'est pas relié"
            aide = "Rejoins un salon vocal : il s'affichera ici" if dc is not None and dc.connecte else \
                (dc.message if dc is not None and dc.message else "Réglages d'Aura → Discord")
            texte(p, QRectF(c.left() + pad, c.top() + 26, c.width() - 2 * pad, 22), titre, police(15, True), BLANC)
            texte(p, QRectF(c.left() + pad, c.top() + 50, c.width() - 2 * pad, 18), aide, police(12.5), GRIS)
            return
        texte(p, QRectF(c.left() + pad, c.top() + 10, c.width() - 2 * pad - 130, 22), dc.salon["nom"],
              police(14, True), BLANC)
        # boutons micro / casque / quitter
        x = c.right() - pad
        for cle, code, secours, rouge in (("discord_quitter", "\ue778", "X", True),
                                          ("discord_casque", "\ue7f6", "C", dc.casque_coupe),
                                          ("discord_micro", GLYPHE_MICRO_COUPE if dc.micro_coupe else GLYPHE_MICRO, "M",
                                           dc.micro_coupe)):
            zone = QRectF(x - 34, c.top() + 6, 34, 30)
            x -= 40
            self.zones[cle] = zone
            fond = QPainterPath()
            fond.addRoundedRect(zone, 12, 12)
            if cle == "discord_quitter":
                p.fillPath(fond, QColor(255, 69, 58, 150 if self._survol == cle else 110))
            else:
                p.fillPath(fond, QColor(255, 69, 58, 110) if rouge else
                           QColor(255, 255, 255, 40 if self._survol == cle else 22))
            glyphe(p, zone, code, secours, BLANC, 14)
        # les membres
        membres = sorted(dc.membres.items(), key=lambda kv: (not kv[1]["parle"], kv[1]["nom"].lower()))
        cote, pas = 40, 58
        n = min(len(membres), int((c.width() - 2 * pad) // pas))
        x0 = c.left() + pad
        for k, (uid, m) in enumerate(membres[:n]):
            case = QRectF(x0 + k * pas + (pas - cote) / 2, c.top() + 46, cote, cote)
            if m["parle"]:
                p.setPen(QPen(QColor(48, 209, 88), 2.4))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(case.adjusted(-3, -3, 3, 3))
            forme = QPainterPath()
            forme.addEllipse(case)
            pm = dc.avatars.get(uid)
            p.save()
            p.setClipPath(forme)
            if pm is not None:
                p.drawPixmap(case, pm, QRectF(pm.rect()))
            else:
                p.fillPath(forme, BLURPLE)
                texte(p, case, (m["nom"][:1] or "?").upper(), police(15, True), BLANC, Qt.AlignmentFlag.AlignCenter)
            p.restore()
            if m["muet"] or m["sourd"]:
                rond = QRectF(case.right() - 13, case.bottom() - 13, 16, 16)
                f = QPainterPath()
                f.addEllipse(rond)
                p.fillPath(f, ROUGE)
                glyphe(p, rond, "\ue7f6" if m["sourd"] else GLYPHE_MICRO_COUPE, "x", BLANC, 8)
            fm = QFontMetricsF(police(10.5))
            p.setFont(police(10.5, m["parle"]))
            p.setPen(BLANC if m["parle"] else GRIS)
            p.drawText(QRectF(x0 + k * pas, case.bottom() + 5, pas, 16), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                       fm.elidedText(m["nom"], Qt.TextElideMode.ElideRight, pas - 4))
        if len(membres) > n:
            texte(p, QRectF(c.right() - pad - 40, c.top() + 56, 40, 20), f"+{len(membres) - n}", police(12, True), GRIS,
                  Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    # ------------------------------------------------------------------ petits dessins
    def _glyphe_lecture(self, p, nom, centre, en_lecture):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BLANC)
        x, y = centre.x(), centre.y()
        if nom == "lecture":
            if en_lecture:
                p.drawRoundedRect(QRectF(x - 6, y - 7, 4, 14), 1.5, 1.5)
                p.drawRoundedRect(QRectF(x + 2, y - 7, 4, 14), 1.5, 1.5)
            else:
                tri = QPainterPath()
                tri.moveTo(x - 4.5, y - 7.5)
                tri.lineTo(x + 7.5, y)
                tri.lineTo(x - 4.5, y + 7.5)
                tri.closeSubpath()
                p.drawPath(tri)
            return
        sens = 1 if nom == "suiv" else -1
        for dx in (-5, 2):
            tri = QPainterPath()
            a = x + sens * dx
            tri.moveTo(a, y - 5.5)
            tri.lineTo(a + sens * 7, y)
            tri.lineTo(a, y + 5.5)
            tri.closeSubpath()
            p.drawPath(tri)
        p.drawRect(QRectF(x + sens * 9 - 1, y - 5.5, 2, 11))

    def _dessiner_volume(self, p, r, etat, zone=True):
        vol, muet = etat[0], etat[1]
        hp = QRectF(r.left(), r.top(), 24, r.height())
        c = hp.center()
        if zone:
            self.zones["hp"] = hp
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(GRIS if muet else BLANC)
        corps = QPainterPath()
        corps.moveTo(c.x() - 7, c.y() - 3)
        corps.lineTo(c.x() - 4, c.y() - 3)
        corps.lineTo(c.x() + 1, c.y() - 7)
        corps.lineTo(c.x() + 1, c.y() + 7)
        corps.lineTo(c.x() - 4, c.y() + 3)
        corps.lineTo(c.x() - 7, c.y() + 3)
        corps.closeSubpath()
        p.drawPath(corps)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if muet:
            p.setPen(stylo(200, 1.5))
            p.drawLine(QPointF(c.x() + 4, c.y() - 3.5), QPointF(c.x() + 10, c.y() + 3.5))
            p.drawLine(QPointF(c.x() + 4, c.y() + 3.5), QPointF(c.x() + 10, c.y() - 3.5))
        else:
            p.setPen(stylo(220, 1.5))
            p.drawArc(QRectF(c.x() - 3, c.y() - 5, 10, 10), -50 * 16, 100 * 16)
            if vol > 0.5:
                p.drawArc(QRectF(c.x() - 5, c.y() - 8.5, 17, 17), -50 * 16, 100 * 16)
        barre = QRectF(hp.right() + 8, r.center().y() - 3, r.width() - hp.width() - 8, 6)
        if zone:
            self.zones["volume"] = barre.adjusted(-4, -9, 4, 9)
        fond = QPainterPath()
        fond.addRoundedRect(barre, 3, 3)
        p.fillPath(fond, QColor(255, 255, 255, 40))
        plein = QRectF(barre.left(), barre.top(), max(6.0, barre.width() * (0 if muet else vol)), barre.height())
        pp = QPainterPath()
        pp.addRoundedRect(plein, 3, 3)
        p.fillPath(pp, QColor(245, 245, 247, 120 if muet else 230))


class Fantome(QWidget):
    """Petit rond sur les AUTRES écrans : on le survole (ou on y glisse un fichier) et la vraie île arrive ici."""
    LARGEUR, HAUTEUR = 120, 34

    def __init__(self, module, ecran):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Aura — Île (autre écran)")
        self.setAcceptDrops(True)
        self.module = module
        self.ecran = ecran
        self.resize(self.LARGEUR, self.HAUTEUR)
        self.placer()

    def placer(self):
        geo = self.ecran.geometry()
        self.move(geo.x() + (geo.width() - self.LARGEUR) // 2, geo.y())

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(0, 0, 0, 1))          # zone quasi invisible qui attrape souris et fichiers
        r = QRectF((self.LARGEUR - Ile.ROND) / 2, Ile.HAUT, Ile.ROND, Ile.ROND)
        p.setPen(QPen(QColor(255, 255, 255, 28), 1))
        p.setBrush(NOIR)
        p.drawEllipse(r)

    def enterEvent(self, _e):
        self.module.amener_ile(self.ecran)

    def dragEnterEvent(self, e):
        e.ignore()
        self.module.amener_ile(self.ecran)


class DynamicIsland:
    """Module « dynamic_island »."""

    def __init__(self, noyau):
        self.noyau = noyau
        self.ile = None
        self.obs = None
        self._guetteur = None
        self._gpu = None
        self.fantomes = {}
        self._cache = False
        noyau.mode_jeu = False

    def demarrer(self):
        if not self.noyau.reglage("dynamic_island"):
            return
        self.ile = Ile(self)
        self.ile.placer()
        self.ile.show()
        wa.preparer_fenetre_flottante(int(self.ile.winId()))
        if wa.est_admin():
            # Qt enregistre son glisser-déposer OLE un peu après : on repasse derrière pour être sûr.
            QTimer.singleShot(0, self._depot_admin)
            QTimer.singleShot(1500, self._depot_admin)
        s = self.noyau.services.get("systeme")
        if s is not None:
            s.musique_changee.connect(self.ile.musique_changee)
            self.ile.musique_changee(getattr(s, "musique", None))
            if self.noyau.reglage("ile_notifications"):
                s.nouvelle_notification.connect(self.ile.notification)
        self.noyau.plein_ecran_change.connect(self._plein_ecran)
        app = QGuiApplication.instance()
        app.primaryScreenChanged.connect(lambda _e: self._ecrans_changent())
        app.screenAdded.connect(lambda _e: self._ecrans_changent())
        app.screenRemoved.connect(lambda _e: QTimer.singleShot(0, self._ecrans_changent))
        self._ecrans_branches = set()
        self._brancher_ecrans()
        self._maj_fantomes()
        QGuiApplication.clipboard().dataChanged.connect(self.ile.presse_change)
        # touches volume du clavier : notre bulle à la place de celle de Windows
        if self.noyau.reglage("ile_touches_volume"):
            touches = self.noyau.services.setdefault("touches", {})
            for vk in (VK_VOLUME_MUET, VK_VOLUME_BAS, VK_VOLUME_HAUT):
                touches[vk] = self._fabrique_touche(vk)
        try:
            self._guetteur = wa.GuetteurMicroCamera(self.ile.micro_camera_change.emit)
        except Exception as e:
            log.info("Île : micro/caméra non surveillés (%s).", e)
        try:
            from obs import ClientOBS
            self.obs = ClientOBS(self.noyau)
            self.obs.change.connect(self.ile.obs_change)
            self.obs.demarrer()
        except Exception as e:
            log.info("Île : OBS indisponible (%s).", e)
            self.obs = None
        self.discord = None
        if self.noyau.reglage("discord_ile"):
            try:
                from discord_rpc import ClientDiscord
                self.discord = ClientDiscord(self.noyau)
                self.discord.change.connect(self.ile.discord_change)
                self.discord.demarrer()
            except Exception as e:
                log.info("Île : Discord indisponible (%s).", e)
                self.discord = None
        self.noyau.services["ile"] = self.ile
        self._diagnostic_glisser()

    # ------------------------------------------------------------------ plusieurs écrans
    def _ecrans_changent(self):
        if self.ile is None:
            return
        for ec in list(self.fantomes):
            if ec not in QGuiApplication.screens():
                self.fantomes.pop(ec).close()
        self._brancher_ecrans()
        self.ile.placer()
        for f in self.fantomes.values():
            f.placer()
        self._maj_fantomes()

    def _brancher_ecrans(self):
        for ec in QGuiApplication.screens():
            if id(ec) not in self._ecrans_branches:
                self._ecrans_branches.add(id(ec))
                ec.geometryChanged.connect(lambda _g: self._ecrans_changent())

    def _maj_fantomes(self):
        """Un petit rond sur chaque écran où la vraie île n'est pas."""
        if self.ile is None:
            return
        for ec in QGuiApplication.screens():
            f = self.fantomes.get(ec)
            if ec is self.ile.ecran or self._cache:
                if f is not None:
                    f.hide()
                continue
            if f is None:
                f = self.fantomes[ec] = Fantome(self, ec)
            if not f.isVisible():
                f.placer()
                f.show()
                wa.preparer_fenetre_flottante(int(f.winId()))
            wa.garder_au_dessus(int(f.winId()))

    def amener_ile(self, ecran):
        """La vraie île saute sur l'écran survolé et s'ouvre."""
        if self.ile is None or self._cache or ecran is self.ile.ecran:
            return
        self.ile.replier_tout_de_suite()
        self.ile.ecran = ecran
        self.ile.placer()
        self._maj_fantomes()
        self.ile.show()
        wa.garder_au_dessus(int(self.ile.winId()))
        self.ile.update()
        self.ile._ouvrir_plus_tard.start()

    def _depot_admin(self):
        if self.ile is not None:
            ok = wa.autoriser_depot_admin(int(self.ile.winId()))
            log.info("Île : dépôt de fichiers en mode admin %s", "activé" if ok else "REFUSÉ par Windows")

    def _diagnostic_glisser(self):
        """Pour le journal : est-ce que Windows nous laisse recevoir des fichiers glissés ?"""
        try:
            import ctypes
            admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
            res = ctypes.windll.ole32.OleInitialize(None) & 0xFFFFFFFF
            etat = {0: "ok (1re fois !)", 1: "ok", 0x80010106: "CASSÉ (mauvais mode COM)"}.get(res, hex(res))
            log.info("Île / glisser-déposer : OLE %s, Aura en administrateur : %s, accepte les fichiers : %s",
                     etat, "OUI" if admin else "non", self.ile.acceptDrops())
            log.info("Île / droits : Aura = %s, Explorateur = %s", wa.niveau_integrite(),
                     wa.niveau_integrite(wa.pid_explorateur()))
        except Exception as e:
            log.info("Île / glisser-déposer : diagnostic impossible (%s)", e)

    def _fabrique_touche(self, vk):
        def rappel():
            s = self.noyau.services.get("systeme")
            if self.ile is None or s is None or getattr(s, "_son", None) is None:
                return False               # on ne sait pas régler le son : on laisse faire Windows
            QTimer.singleShot(0, lambda: self.ile.touche_volume(vk))
            return True                    # Windows ne voit pas la touche : pas sa bulle de volume
        return rappel

    # ------------------------------------------------------------------ mode jeu
    def regler_mode_jeu(self, on):
        """Active / coupe le mode jeu (utilisé par le mode jeu automatique)."""
        if bool(self.noyau.mode_jeu) != bool(on):
            self.basculer_mode_jeu()

    def basculer_mode_jeu(self):
        self.noyau.mode_jeu = not self.noyau.mode_jeu
        log.info("Mode jeu %s.", "activé" if self.noyau.mode_jeu else "désactivé")
        f = self.noyau.services.get("fps")
        if f is not None:
            f.verifier()
        self.ile.stats = self.lire_stats()
        self.ile._regler_tic()
        self.ile.update()
        if self.noyau.plein_ecran:          # un jeu est déjà en plein écran : on applique tout de suite
            self._plein_ecran(getattr(self.noyau, "ecran_plein", None) or True)
        self.ile.regler_garde_jeu()

    def lire_stats(self):
        st = {}
        try:
            import psutil
            st["cpu"] = psutil.cpu_percent(None) / 100
            st["ram"] = psutil.virtual_memory().percent / 100
        except Exception:
            pass
        if self._gpu is None:
            try:
                from surveillance import _GPU
                self._gpu = _GPU()
            except Exception:
                self._gpu = False
        g = self._gpu.lire() if self._gpu else None
        st["gpu"] = g["charge"] if g else None
        st["temp"] = g["temp"] if g else None
        if "cpu" not in st:
            st["cpu"] = 0.0
        f = self.noyau.services.get("fps")
        st["fps"] = f.fps if f is not None else None
        st["fps_etat"] = f.etat if f is not None else None
        s = self.noyau.services.get("stats")
        if s is not None:
            s.noter(st)                     # pour le bilan de fin de partie (GPU max…)
        return st

    def _plein_ecran(self, ecran):
        if self.ile is None:
            return
        if ecran is not None and not self.noyau.mode_jeu:
            self.ile.replier_tout_de_suite()
            self.ile.hide()
            self._cache = True
        else:
            self._cache = False
            self.ile.placer()
            self.ile.show()
            wa.garder_au_dessus(int(self.ile.winId()))
        self.ile.regler_garde_jeu()
        self._maj_fantomes()

    def arreter(self):
        if self._guetteur is not None:
            self._guetteur.arreter()
        if self.obs is not None:
            self.obs.arreter()
        if getattr(self, "discord", None) is not None:
            self.discord.arreter()
        for f in self.fantomes.values():
            f.close()
        self.fantomes = {}
        if self.ile is not None:
            self.ile.close()
            self.ile = None
