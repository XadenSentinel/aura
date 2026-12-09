# -*- coding: utf-8 -*-
"""
stats.py — Les stats de jeu d'Aura.

Aura repère tout seul quand un jeu passe au premier plan (Steam, Riot, Epic, EA,
Ubisoft, Battle.net, Rockstar, Roblox, Minecraft… ou n'importe quelle appli de ta
catégorie « Jeux »). Le temps compte tant que le jeu est lancé, comme sur Steam.
À la fin, l'île affiche « VALORANT · 1 h 12 ».

La fenêtre « Stats de jeu » (clic droit sur le dock) montre : ta semaine jour par jour,
le temps par jeu, ta plus longue session et ta série de jours.
Données : stats_jeux.json (juste des durées, rien d'autre).
Coût : rien au repos ; un coup d'œil toutes les 30 s pendant qu'un jeu tourne.
"""

import json
import logging
import os
import re
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

import theme
import windows_api as wa

log = logging.getLogger("aura")

DOSSIER = os.path.dirname(os.path.abspath(__file__))
FICHIER = os.path.join(DOSSIER, "stats_jeux.json")

# dossiers typiques des jeux
CHEMINS_JEUX = ("\\steamapps\\common\\", "\\riot games\\", "\\epic games\\", "\\ea games\\", "\\electronic arts\\",
                "\\ubisoft game launcher\\games\\", "\\ubisoft\\", "\\battle.net\\", "\\blizzard", "\\rockstar games\\",
                "\\gog galaxy\\games\\", "\\xboxgames\\", "\\roblox\\versions\\", "\\.minecraft\\", "\\mojang",
                "\\fivem", "\\citizenfx", "\\games\\", "\\jeux\\")
# jamais des jeux, même en plein écran
PAS_JEUX = {"msedge.exe", "chrome.exe", "firefox.exe", "opera.exe", "brave.exe", "vlc.exe", "mpc-hc64.exe",
            "explorer.exe", "obs64.exe", "discord.exe", "spotify.exe", "code.exe", "applicationframehost.exe",
            "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "riotclientservices.exe", "riotclientux.exe",
            "battle.net.exe", "eadesktop.exe", "medal.exe", "powerpnt.exe", "mstsc.exe", "python.exe", "pythonw.exe",
            "unitycrashhandler64.exe", "crashreportclient.exe", "riot client.exe", "riotclientuxrender.exe",
            "riotclientcrashhandler.exe", "vgtray.exe", "upc.exe", "ubisoftconnect.exe", "overwolf.exe", "eabackgroundservice.exe",
            "galaxyclient.exe", "rockstarlauncher.exe", "launcher.exe", "curseforge.exe", "medal.exe", "playnite.desktopapp.exe"}
# des lanceurs déjà comptés par erreur dans d'anciennes stats : on ne les montre plus
NOMS_LANCEURS = {"riot client", "client riot", "steam", "epic games launcher", "battle.net", "ubisoft connect", "ea",
                 "ea app", "overwolf", "curseforge", "rockstar games launcher", "gog galaxy"}
JOURS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]


def duree_txt(s):
    s = int(s)
    if s < 3600:
        return f"{max(1, s // 60)} min"
    h, m = s // 3600, s // 60 % 60
    return f"{h} h {m:02d}" if m else f"{h} h"


def _nom_steam(exe):
    """…\\steamapps\\common\\<Dossier>\\… → le vrai nom du jeu (lu dans appmanifest)."""
    bas = exe.lower()
    i = bas.find("\\steamapps\\common\\")
    if i < 0:
        return None
    steamapps = exe[:i + len("\\steamapps")]
    dossier = exe[i + len("\\steamapps\\common\\"):].split("\\")[0]
    try:
        for f in os.listdir(steamapps):
            if f.startswith("appmanifest_") and f.endswith(".acf"):
                with open(os.path.join(steamapps, f), encoding="utf-8", errors="ignore") as fh:
                    contenu = fh.read(4000)
                inst = re.search(r'"installdir"\s+"(.+?)"', contenu)
                if inst and inst.group(1).lower() == dossier.lower():
                    nom = re.search(r'"name"\s+"(.+?)"', contenu)
                    if nom:
                        return nom.group(1)
    except OSError:
        pass
    return dossier


def nom_du_jeu(exe):
    nom = _nom_steam(exe)
    if nom:
        return nom
    bas = exe.lower()
    for repere, joli in (("\\valorant\\", "VALORANT"), ("\\league of legends\\", "League of Legends"),
                         ("\\fortnite", "Fortnite"), ("\\roblox\\", "Roblox"), ("\\.minecraft\\", "Minecraft"),
                         ("\\mojang", "Minecraft"), ("\\fivem", "FiveM"), ("\\citizenfx", "FiveM"),
                         ("\\rocket league", "Rocket League"), ("\\overwatch", "Overwatch")):
        if repere in bas:
            return joli
    desc = ""
    try:
        desc = wa.description_fichier(exe) or ""
    except Exception:
        pass
    if desc and len(desc) < 40 and "shipping" not in desc.lower() and "launcher" not in desc.lower():
        return desc
    morceaux = [m for m in exe.split("\\")[:-1] if m.lower() not in ("binaries", "win64", "win32", "bin", "x64", "live",
                                                                    "game", "retail", "client")]
    return morceaux[-1] if morceaux else os.path.splitext(os.path.basename(exe))[0]


class StatsJeux:
    """Module « stats » (service "stats")."""

    def __init__(self, noyau):
        self.noyau = noyau
        self.donnees = {"sessions": []}
        self.en_cours = {}                   # pid → {"jeu", "exe", "debut"}
        self.fenetre = None
        self._auto = False                   # le mode jeu a été activé par nous (on le coupera)
        self._garde = QTimer(interval=30_000)
        self._garde.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._garde.timeout.connect(self._verifier_fins)
        self._lire()

    # ------------------------------------------------------------------ module
    def demarrer(self):
        if not self.noyau.reglage("stats_jeux"):
            return
        self.noyau.services["stats"] = self
        self.noyau.plein_ecran_change.connect(self._plein_ecran)
        self.noyau.premier_plan_change.connect(lambda _h: self._regarder())

    def _plein_ecran(self, ecran):
        if ecran is not None:
            self._regarder()
        elif self.en_cours:                  # le jeu vient peut-être de se fermer : on vérifie vite
            QTimer.singleShot(2500, self._verifier_fins)
            QTimer.singleShot(8000, self._verifier_fins)

    def noter(self, st):
        """Appelé par l'île en mode jeu (toutes les ~2 s) : on garde le pic du GPU."""
        t = st.get("temp")
        if t is None:
            return
        for s in self.en_cours.values():
            s["temp"] = max(s.get("temp") or 0, t)

    def arreter(self):
        for pid in list(self.en_cours):
            self._finir(pid, annoncer=False)

    # ------------------------------------------------------------------ données
    def _lire(self):
        try:
            with open(FICHIER, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d.get("sessions"), list):
                self.donnees = d
        except Exception:
            pass

    def _ecrire(self):
        self.donnees["sessions"] = self.donnees["sessions"][-3000:]
        try:
            with open(FICHIER, "w", encoding="utf-8") as f:
                json.dump(self.donnees, f, ensure_ascii=False)
        except Exception as e:
            log.warning("Stats : impossible d'enregistrer (%s).", e)

    # ------------------------------------------------------------------ repérage
    def _exes_jeux_accueil(self):
        t = self.noyau.services.get("tableau_de_bord")
        exes = set()
        try:
            for i in t.membres("jeux"):
                c = (t.applis[i].get("cible") or t.applis[i].get("chemin") or "").lower()
                if c.endswith(".exe"):
                    exes.add(c)
        except Exception:
            pass
        return exes

    def est_un_jeu(self, exe):
        bas = exe.lower()
        if not bas or os.path.basename(bas) in PAS_JEUX or "\\windows\\" in bas:
            return False
        return any(c in bas for c in CHEMINS_JEUX) or bas in self._exes_jeux_accueil()

    def _regarder(self):
        """Un jeu vient de passer au premier plan (souvent en plein écran) ?"""
        hwnd = getattr(self.noyau, "premier_plan", None)
        if not hwnd or not getattr(self.noyau, "plein_ecran", False) and not getattr(self.noyau, "mode_jeu", False):
            return
        try:
            pid = wa.pid_fenetre(hwnd)
            if not pid or pid in self.en_cours or pid == os.getpid():
                return
            exe = wa.chemin_processus(pid) or ""
        except Exception:
            return
        if not self.est_un_jeu(exe):
            return
        jeu = nom_du_jeu(exe)
        self.en_cours[pid] = {"jeu": jeu, "exe": exe, "debut": time.time()}
        log.info("Stats : %s lancé (%s).", jeu, exe)
        ile = self.noyau.services.get("ile")
        if self.noyau.reglage("mode_jeu_auto") and ile is not None and not getattr(self.noyau, "mode_jeu", False):
            log.info("Mode jeu automatique : %s.", jeu)
            ile.module.regler_mode_jeu(True)
            self._auto = True
        if not self._garde.isActive():
            self._garde.start()

    def _verifier_fins(self):
        for pid in list(self.en_cours):
            if not wa.processus_existe(pid):
                self._finir(pid)
        if not self.en_cours:
            self._garde.stop()

    def _finir(self, pid, annoncer=True):
        s = self.en_cours.pop(pid, None)
        if s is None:
            return
        ile = self.noyau.services.get("ile")
        if self._auto and not self.en_cours:
            self._auto = False
            if ile is not None and getattr(self.noyau, "mode_jeu", False):
                log.info("Mode jeu automatique : coupé (%s fermé).", s["jeu"])
                ile.module.regler_mode_jeu(False)
        f = self.noyau.services.get("fps")
        fps = f.moyenne(pid, oublier=True) if f is not None else None
        duree = time.time() - s["debut"]
        if duree < 60:
            return
        session = {"jeu": s["jeu"], "debut": int(s["debut"]), "duree": int(duree)}
        if fps:
            session["fps"] = fps
        if s.get("temp"):
            session["temp"] = s["temp"]
        self.donnees["sessions"].append(session)
        self._ecrire()
        log.info("Stats : %s · %s (FPS moyen %s, GPU max %s).", s["jeu"], duree_txt(duree), fps, s.get("temp"))
        if annoncer and ile is not None:
            ile.reagir("bilan", duree=7.0, jeu=s["jeu"], temps=duree_txt(duree), fps=fps, temp=s.get("temp"))
        if self.fenetre is not None and self.fenetre.isVisible():
            self.fenetre.update()

    # ------------------------------------------------------------------ calculs
    def sessions(self):
        """Les sessions finies + celles en cours (jusqu'à maintenant)."""
        maint = time.time()
        return self.donnees["sessions"] + [{"jeu": s["jeu"], "debut": int(s["debut"]), "duree": int(maint - s["debut"])}
                                           for s in self.en_cours.values()]

    def resume(self):
        sess = self.sessions()
        maint = time.localtime()
        minuit = time.mktime((maint.tm_year, maint.tm_mon, maint.tm_mday, 0, 0, 0, 0, 0, -1))
        lundi = minuit - maint.tm_wday * 86400
        jours = [0] * 7
        par_jeu = {}
        record = None
        jours_joues = set()
        sess = [s for s in sess if s["jeu"].casefold() not in NOMS_LANCEURS]
        for s in sess:
            j = par_jeu.setdefault(s["jeu"], {"jeu": s["jeu"], "total": 0, "semaine": 0, "dernier": 0, "record": 0, "n": 0})
            j["total"] += s["duree"]
            j["n"] += 1
            j["dernier"] = max(j["dernier"], s["debut"] + s["duree"])
            j["record"] = max(j["record"], s["duree"])
            if s.get("fps"):
                j["fps_s"] = j.get("fps_s", 0) + s["fps"] * s["duree"]
                j["fps_d"] = j.get("fps_d", 0) + s["duree"]
            if record is None or s["duree"] > record["duree"]:
                record = s
            jours_joues.add(time.strftime("%Y-%m-%d", time.localtime(s["debut"])))
            if s["debut"] >= lundi:
                jours[min(6, int((s["debut"] - lundi) // 86400))] += s["duree"]
                j["semaine"] += s["duree"]
        serie = 0
        t = minuit
        if time.strftime("%Y-%m-%d", time.localtime(t)) not in jours_joues:
            t -= 86400                                   # pas encore joué aujourd'hui : la série d'hier compte
        while time.strftime("%Y-%m-%d", time.localtime(t)) in jours_joues:
            serie += 1
            t -= 86400
        for j in par_jeu.values():
            j["fps"] = round(j.pop("fps_s") / j.pop("fps_d")) if j.get("fps_d") else None
        jeux = sorted(par_jeu.values(), key=lambda j: (j["semaine"], j["total"]), reverse=True)
        return {"jours": jours, "semaine": sum(jours), "total": sum(j["total"] for j in jeux),
                "jeux": jeux, "record": record, "serie": serie, "aujourdhui": maint.tm_wday}

    # ------------------------------------------------------------------ fenêtre
    def ouvrir(self):
        if self.fenetre is None:
            self.fenetre = FenetreStats(self)
        self.fenetre.ouvrir()


LARGEUR, HAUTEUR = 860, 580


class FenetreStats(QWidget):
    def __init__(self, module):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Stats de jeu — Aura")
        self.module = module
        self.resize(LARGEUR, HAUTEUR)
        self._deplace = None
        self._fermer = QRectF()

    def ouvrir(self):
        ecran = QGuiApplication.primaryScreen()
        try:
            from PySide6.QtGui import QCursor
            ecran = QGuiApplication.screenAt(QCursor.pos()) or ecran
        except Exception:
            pass
        g = ecran.availableGeometry()
        if not self.isVisible():
            self.move(g.x() + (g.width() - LARGEUR) // 2, g.y() + (g.height() - HAUTEUR) // 2)
        self.show()
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()

    def mousePressEvent(self, e):
        if self._fermer.contains(e.position()):
            self.close()
            return
        self._deplace = e.globalPosition() - QPointF(self.pos())

    def mouseMoveEvent(self, e):
        if self._deplace is not None:
            self.move((e.globalPosition() - self._deplace).toPoint())

    def mouseReleaseEvent(self, _e):
        self._deplace = None

    def paintEvent(self, _e):
        from dock import dessiner_marbre
        from panneaux import police, texte
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        forme = QPainterPath()
        forme.addRoundedRect(r, 26, 26)
        p.fillPath(forme, theme.fond())
        dessiner_marbre(p, r, forme, self.devicePixelRatioF(), centre=(0.6, 0.45), opacite=0.95)
        reflet = QLinearGradient(r.topLeft(), r.bottomLeft())
        reflet.setColorAt(0.0, theme.reflet(26))
        reflet.setColorAt(0.35, theme.reflet(0))
        p.fillPath(forme, reflet)
        p.setPen(QPen(theme.encre(34), 1))
        p.drawPath(forme)

        d = self.module.resume()
        G, D = 36, LARGEUR - 36
        texte(p, QRectF(G, 26, 400, 40), "Stats de jeu", police(26, True), theme.encre(240))
        sous = f"Cette semaine : {duree_txt(d['semaine']) if d['semaine'] else '0 min'}   ·   Au total : " \
               f"{duree_txt(d['total']) if d['total'] else '0 min'}"
        texte(p, QRectF(G, 64, 600, 20), sous, police(13), theme.encre(150))
        # croix
        self._fermer = QRectF(D - 26, 30, 26, 26)
        stylo = QPen(theme.encre(170), 1.6)
        stylo.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(stylo)
        c = self._fermer.center()
        p.drawLine(QPointF(c.x() - 6, c.y() - 6), QPointF(c.x() + 6, c.y() + 6))
        p.drawLine(QPointF(c.x() + 6, c.y() - 6), QPointF(c.x() - 6, c.y() + 6))

        # --- la semaine, jour par jour
        carte = QRectF(G, 104, 360, 250)
        self._carte(p, carte)
        texte(p, QRectF(carte.left() + 18, carte.top() + 14, 300, 18), "TA SEMAINE", police(11, True), theme.encre(130))
        maxi = max(d["jours"] + [3600])
        bas = carte.bottom() - 38
        haut_max = 150
        pas = (carte.width() - 36) / 7
        for i, s in enumerate(d["jours"]):
            x = carte.left() + 18 + i * pas + pas * 0.22
            l = pas * 0.56
            h = max(4.0, haut_max * s / maxi) if s else 4.0
            barre = QPainterPath()
            barre.addRoundedRect(QRectF(x, bas - h, l, h), 6, 6)
            p.fillPath(barre, theme.encre(225 if i == d["aujourdhui"] else 120 if s else 30))
            if s:
                texte(p, QRectF(x - 14, bas - h - 20, l + 28, 16), duree_txt(s).replace(" min", "m").replace(" h ", "h"),
                      police(10.5), theme.encre(170), Qt.AlignmentFlag.AlignHCenter)
            texte(p, QRectF(x - 10, bas + 8, l + 20, 16), JOURS[i], police(11.5, i == d["aujourdhui"]),
                  theme.encre(220 if i == d["aujourdhui"] else 130), Qt.AlignmentFlag.AlignHCenter)

        # --- records
        rec = QRectF(G, 368, 360, 176)
        self._carte(p, rec)
        texte(p, QRectF(rec.left() + 18, rec.top() + 14, 300, 18), "RECORDS", police(11, True), theme.encre(130))
        lignes = []
        if d["record"]:
            quand = time.strftime("%d/%m", time.localtime(d["record"]["debut"]))
            lignes.append(("Plus longue session", f"{d['record']['jeu']} · {duree_txt(d['record']['duree'])} ({quand})"))
        else:
            lignes.append(("Plus longue session", "—"))
        lignes.append(("Série", f"{d['serie']} jour{'s' if d['serie'] > 1 else ''} d'affilée" if d["serie"] else "—"))
        lignes.append(("Sessions", str(len(self.module.sessions()))))
        for k, (a, b) in enumerate(lignes):
            y = rec.top() + 46 + k * 40
            texte(p, QRectF(rec.left() + 18, y, 140, 20), a, police(12.5), theme.encre(140))
            texte(p, QRectF(rec.left() + 18, y + 17, rec.width() - 36, 20), b, police(14, True), theme.encre(235))

        # --- par jeu
        liste = QRectF(G + 376, 104, D - G - 376, 440)
        self._carte(p, liste)
        texte(p, QRectF(liste.left() + 18, liste.top() + 14, 300, 18), "PAR JEU", police(11, True), theme.encre(130))
        texte(p, QRectF(liste.right() - 160, liste.top() + 14, 142, 18), "semaine · total", police(11), theme.encre(110),
              Qt.AlignmentFlag.AlignRight)
        jeux = d["jeux"][:7]
        if not jeux:
            p.setFont(police(13))
            p.setPen(theme.encre(140))
            p.drawText(liste.adjusted(20, 40, -20, -20), Qt.AlignmentFlag.AlignCenter,
                       "Lance un jeu en plein écran :\nAura compte ton temps tout seul.")
        maxi_j = max([j["total"] for j in jeux] + [1])
        for k, j in enumerate(jeux):
            y = liste.top() + 46 + k * 55
            texte(p, QRectF(liste.left() + 18, y, liste.width() - 150, 20), j["jeu"], police(14, True), theme.encre(238))
            dernier = time.strftime("%d/%m", time.localtime(j["dernier"])) if j["dernier"] else ""
            texte(p, QRectF(liste.left() + 18, y + 19, liste.width() - 150, 16),
                  f"{j['n']} session{'s' if j['n'] > 1 else ''} · dernière le {dernier}"
                  + (f" · {j['fps']} FPS moy." if j.get("fps") else ""), police(11), theme.encre(125))
            texte(p, QRectF(liste.right() - 160, y, 142, 20),
                  f"{duree_txt(j['semaine']) if j['semaine'] else '—'}  ·  {duree_txt(j['total'])}",
                  police(12.5), theme.encre(205), Qt.AlignmentFlag.AlignRight)
            rail = QRectF(liste.left() + 18, y + 40, liste.width() - 36, 3)
            fond = QPainterPath()
            fond.addRoundedRect(rail, 1.5, 1.5)
            p.fillPath(fond, theme.encre(22))
            plein = QPainterPath()
            plein.addRoundedRect(QRectF(rail.left(), rail.top(), max(3.0, rail.width() * j["total"] / maxi_j), 3), 1.5, 1.5)
            p.fillPath(plein, theme.encre(190))
        p.end()

    def _carte(self, p, r):
        f = QPainterPath()
        f.addRoundedRect(r, 18, 18)
        p.fillPath(f, theme.encre(12))
        p.setPen(QPen(theme.encre(26), 1))
        p.drawPath(f)
