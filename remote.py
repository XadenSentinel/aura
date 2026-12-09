# -*- coding: utf-8 -*-
"""
remote.py — Aura Remote : ton téléphone devient la télécommande d'Aura.

Sur le téléphone (même Wi-Fi que le PC), ouvre l'adresse affichée dans
Réglages → Téléphone, tape le code à 6 chiffres une seule fois, et c'est bon :
musique, volume par appli, scènes OBS et micro, lancer un jeu, capture, vidéo, mode jeu.

Sécurité :
  • éteint par défaut (réglage remote_actif) ;
  • seulement depuis ton réseau local (192.168.x.x, 10.x.x.x…), jamais depuis Internet ;
  • code d'appairage à 6 chiffres, 5 essais ratés = blocage 1 minute ;
  • chaque téléphone appairé reçoit un jeton secret (remote.json), « Oublier » les efface tous ;
  • seules quelques actions précises sont possibles (pas de commande libre).
Coût : un fil qui dort tant que personne ne se connecte.
"""

import hashlib
import ipaddress
import json
import logging
import os
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication

log = logging.getLogger("aura")

DOSSIER = os.path.dirname(os.path.abspath(__file__))
FICHIER = os.path.join(DOSSIER, "remote.json")
PAGE = os.path.join(DOSSIER, "remote.html")
MARBRE = os.path.join(DOSSIER, "marbre_noir.jpg")


def ip_locale():
    """L'adresse du PC sur le Wi-Fi / le réseau de la maison (aucun paquet n'est envoyé)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def _reseau_local(ip):
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        return a.is_private or a.is_loopback or a.is_link_local
    except ValueError:
        return False


def _png(pixmap):
    if pixmap is None or pixmap.isNull():
        return None
    octets = QByteArray()
    tampon = QBuffer(octets)
    tampon.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(tampon, "PNG")
    return bytes(octets.data())


class _Pont(QObject):
    """Fait passer une demande du fil web vers le fil de Qt (là où vivent la musique, OBS, etc.)."""
    demande = Signal(object)

    def __init__(self):
        super().__init__()
        self.demande.connect(self._executer, Qt.ConnectionType.QueuedConnection)

    def _executer(self, boite):
        try:
            boite["resultat"] = boite["fn"]()
        except Exception as e:
            log.info("Remote : %r", e)
            boite["erreur"] = str(e)
        boite["fini"].set()

    def appeler(self, fn, attente=3.0):
        boite = {"fn": fn, "fini": threading.Event()}
        self.demande.emit(boite)
        if not boite["fini"].wait(attente):
            raise TimeoutError("Aura ne répond pas")
        if "erreur" in boite:
            raise RuntimeError(boite["erreur"])
        return boite.get("resultat")


class Remote(QObject):
    """Module « remote » (service "remote")."""

    def __init__(self, noyau):
        super().__init__()
        self.noyau = noyau
        self.pont = _Pont()
        self.serveur = None
        self.fil = None
        self.code = f"{secrets.randbelow(10 ** 6):06d}"
        self.jetons = {}
        self._rates = []
        self._lire()

    # ------------------------------------------------------------------ module
    def demarrer(self):
        self.noyau.services["remote"] = self
        self.noyau.config_changee.connect(self._suivre_reglage)
        self._suivre_reglage()

    def arreter(self):
        self._eteindre()

    def _suivre_reglage(self):
        if self.noyau.reglage("remote_actif"):
            self._allumer()
        else:
            self._eteindre()

    def port(self):
        try:
            return int(self.noyau.reglage("remote_port") or 8765)
        except (TypeError, ValueError):
            return 8765

    def adresse(self):
        return f"http://{ip_locale()}:{self.port()}"

    def _allumer(self):
        if self.serveur is not None:
            return
        module = self

        class Gestionnaire(_Gestionnaire):
            remote = module
        try:
            self.serveur = ThreadingHTTPServer(("0.0.0.0", self.port()), Gestionnaire)
        except OSError as e:
            log.warning("Remote : port %s indisponible (%s).", self.port(), e)
            self.serveur = None
            return
        self.serveur.daemon_threads = True
        self.fil = threading.Thread(target=self.serveur.serve_forever, kwargs={"poll_interval": 1.0}, daemon=True)
        self.fil.start()
        log.info("Aura Remote : en écoute sur %s (code %s).", self.adresse(), self.code)

    def _eteindre(self):
        if self.serveur is None:
            return
        serveur, self.serveur = self.serveur, None
        threading.Thread(target=lambda: (serveur.shutdown(), serveur.server_close()), daemon=True).start()
        log.info("Aura Remote : éteint.")

    # ------------------------------------------------------------------ appairage
    def _lire(self):
        try:
            with open(FICHIER, encoding="utf-8") as f:
                self.jetons = json.load(f).get("jetons", {})
        except Exception:
            self.jetons = {}

    def _ecrire(self):
        try:
            with open(FICHIER, "w", encoding="utf-8") as f:
                json.dump({"jetons": self.jetons}, f, ensure_ascii=False, indent=1)
        except Exception as e:
            log.warning("Remote : impossible d'enregistrer remote.json (%s).", e)

    @staticmethod
    def _empreinte(jeton):
        return hashlib.sha256(jeton.encode("utf-8")).hexdigest()

    def jeton_valide(self, jeton):
        return bool(jeton) and self._empreinte(jeton) in self.jetons

    def appairer(self, code, appareil):
        """Renvoie un jeton si le code est bon, None sinon (avec anti-force-brute)."""
        maintenant = time.monotonic()
        self._rates = [t for t in self._rates if maintenant - t < 60]
        if len(self._rates) >= 5:
            return "bloque"
        if not secrets.compare_digest(str(code).strip(), self.code):
            self._rates.append(maintenant)
            return None
        jeton = secrets.token_urlsafe(32)
        self.jetons[self._empreinte(jeton)] = {"appareil": appareil[:60], "depuis": time.strftime("%Y-%m-%d %H:%M")}
        self._ecrire()
        self.nouveau_code()                       # un code ne sert qu'une fois
        log.info("Aura Remote : nouveau téléphone appairé (%s).", appareil[:60])
        ile = self.noyau.services.get("ile")
        if ile is not None:
            self.pont.demande.emit({"fn": lambda: ile.reagir("texte", duree=3.5, texte="📱 Téléphone relié à Aura"),
                                    "fini": threading.Event()})
        return jeton

    def nouveau_code(self):
        self.code = f"{secrets.randbelow(10 ** 6):06d}"
        return self.code

    def oublier_tous(self):
        self.jetons = {}
        self._ecrire()

    # ------------------------------------------------------------------ état (fil Qt)
    def _systeme(self):
        return self.noyau.services.get("systeme")

    def _ile(self):
        return self.noyau.services.get("ile")

    def _obs(self):
        ile = self._ile()
        return getattr(ile, "obs", None) if ile is not None else None

    def _tableau(self):
        return self.noyau.services.get("tableau_de_bord")

    def _mix(self):
        s = self._systeme()
        va = getattr(s, "_son_appli", None) if s is not None else None
        if va is None or not hasattr(va, "lister"):
            return []
        try:
            from panneaux import CentreControle
            ignores, noms = CentreControle.IGNORES, CentreControle.NOMS
        except Exception:
            ignores, noms = set(), {}
        windir = os.environ.get("WINDIR", r"C:\Windows").lower()
        sortie = []
        for m in va.lister():
            if m["cle"] in ignores or (m["chemin"] or "").lower().startswith(windir + "\\system32"):
                continue
            sortie.append({"cle": m["cle"], "nom": noms.get(m["cle"], m["cle"][:1].upper() + m["cle"][1:]),
                           "volume": round(m["volume"], 2), "muet": bool(m["muet"])})
        return sortie[:8]

    def _jeux(self):
        t = self._tableau()
        if t is None:
            return []
        try:
            return [{"i": i, "nom": t.applis[i]["nom"]} for i in t.membres("jeux")]
        except Exception:
            return []

    def etat(self):
        s = self._systeme()
        musique = None
        if s is not None and s.musique:
            m = s.musique
            poch = m.get("pochette")
            musique = {"titre": m.get("titre", ""), "artiste": m.get("artiste", ""),
                       "en_lecture": bool(m.get("en_lecture")), "appli": m.get("appli", ""),
                       "pochette": hashlib.md5(poch).hexdigest()[:10] if isinstance(poch, (bytes, bytearray)) else None}
            vm = s.son_musique()
            if vm:
                musique["volume"] = round(vm[0], 2)
        son = s.son() if s is not None else None
        obs = self._obs()
        video = self.noyau.services.get("video")
        return {
            "musique": musique,
            "volume": {"niveau": round(son[0], 2), "muet": bool(son[1])} if son else None,
            "mixeur": self._mix(),
            "obs": {"connecte": obs.connecte, "live": obs.live, "duree": obs.duree_live(), "scenes": obs.scenes,
                    "scene": obs.scene, "micro": bool(obs.micro), "micro_muet": obs.micro_muet} if obs else None,
            "jeux": self._jeux(),
            "mode_jeu": bool(getattr(self.noyau, "mode_jeu", False)),
            "video": video.duree() if video is not None else None,
            "video_dispo": video is not None,
            "capture_dispo": self.noyau.services.get("capture") is not None,
        }

    def pochette(self):
        s = self._systeme()
        m = s.musique if s is not None else None
        poch = (m or {}).get("pochette")
        return bytes(poch) if isinstance(poch, (bytes, bytearray)) else None

    def jaquette(self, i):
        t = self._tableau()
        if t is None or i not in t.membres("jeux"):
            return None
        pm = t.jaquette(i, 1.0, 240)
        if pm is None:
            pm = t.icone(i, 1.0, 96)
        return _png(pm)

    # ------------------------------------------------------------------ actions (fil Qt)
    def agir(self, d):
        a = d.get("action")
        s = self._systeme()
        if a in ("lecture", "suivant", "precedent") and s is not None:
            getattr(s, {"lecture": "lecture_pause", "suivant": "suivant", "precedent": "precedent"}[a])()
        elif a == "volume_musique" and s is not None:
            vm = s.son_musique()
            if vm:
                s.regler_volume_musique(max(0.0, min(1.0, float(d["v"]))) - vm[0])
        elif a == "volume" and s is not None and s._son is not None:
            s._son.regler(round(max(0.0, min(1.0, float(d["v"]))) * 50) / 50)
            s._son_cache = (0.0, None)
        elif a == "muet" and s is not None:
            s.basculer_muet()
        elif a in ("appli_volume", "appli_muet") and s is not None and s._son_appli is not None:
            cle = str(d.get("cle", ""))
            if cle not in {m["cle"] for m in self._mix()}:
                return False
            if a == "appli_volume":
                s._son_appli.regler(cle, niveau=max(0.0, min(1.0, float(d["v"]))))
            else:
                actuel = next((m for m in self._mix() if m["cle"] == cle), None)
                s._son_appli.regler(cle, muet=not (actuel or {}).get("muet"))
        elif a == "scene":
            obs = self._obs()
            if obs is not None and d.get("nom") in obs.scenes:
                obs.changer_scene(d["nom"])
        elif a == "micro":
            obs = self._obs()
            if obs is not None:
                obs.basculer_micro()
        elif a == "jouer":
            t = self._tableau()
            i = int(d.get("i", -1))
            if t is None or i not in t.membres("jeux"):
                return False
            t.lancer(i)
        elif a == "capture":
            c = self.noyau.services.get("capture")
            if c is None:
                return False
            image = QGuiApplication.primaryScreen().grabWindow(0)
            c._ranger(image)
        elif a == "video":
            v = self.noyau.services.get("video")
            if v is None:
                return False
            if v.proc is not None:
                v.basculer()
            else:
                e = QGuiApplication.primaryScreen()
                g, dpr = e.geometry(), e.devicePixelRatio()
                v._lancer((int(g.x() * dpr), int(g.y() * dpr), int(g.width() * dpr), int(g.height() * dpr)))
        elif a == "mode_jeu":
            ile = self._ile()
            if ile is None:
                return False
            ile.module.basculer_mode_jeu()
        elif a == "verrouiller":
            import windows_api as wa
            wa.verrouiller()
        else:
            return False
        return True


class _Gestionnaire(BaseHTTPRequestHandler):
    remote = None                       # rempli par Remote._allumer
    server_version = "Aura"
    sys_version = ""

    def log_message(self, *args):       # pas de bavardage dans la console
        pass

    def _envoyer(self, code, corps, type_="application/json; charset=utf-8", cache=False):
        if isinstance(corps, (dict, list)):
            corps = json.dumps(corps, ensure_ascii=False).encode("utf-8")
        elif isinstance(corps, str):
            corps = corps.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", type_)
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(corps)

    def _autorise_reseau(self):
        if not _reseau_local(self.client_address[0]):
            self._envoyer(403, {"erreur": "réseau local seulement"})
            return False
        return True

    def _jeton_ok(self):
        if self.remote.jeton_valide(self.headers.get("X-Aura-Jeton", "")):
            return True
        self._envoyer(401, {"erreur": "pas appairé"})
        return False

    def do_GET(self):
        if not self._autorise_reseau():
            return
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            try:
                with open(PAGE, "rb") as f:
                    self._envoyer(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                self._envoyer(500, "remote.html manquant", "text/plain; charset=utf-8")
            return
        if url.path == "/marbre.jpg":
            try:
                with open(MARBRE, "rb") as f:
                    self._envoyer(200, f.read(), "image/jpeg", cache=True)
            except OSError:
                self._envoyer(404, b"", "image/jpeg")
            return
        if not self._jeton_ok():
            return
        r = self.remote
        try:
            if url.path == "/api/etat":
                self._envoyer(200, r.pont.appeler(r.etat))
            elif url.path == "/api/pochette":
                img = r.pont.appeler(r.pochette)
                if img:
                    type_ = "image/png" if img[:4] == b"\x89PNG" else "image/jpeg"
                    self._envoyer(200, img, type_, cache=True)
                else:
                    self._envoyer(404, b"", "image/png")
            elif url.path == "/api/jaquette":
                i = int(parse_qs(url.query).get("i", ["-1"])[0])
                img = r.pont.appeler(lambda: r.jaquette(i))
                self._envoyer(200, img, "image/png", cache=True) if img else self._envoyer(404, b"", "image/png")
            else:
                self._envoyer(404, {"erreur": "inconnu"})
        except Exception as e:
            self._envoyer(503, {"erreur": str(e)})

    def do_POST(self):
        if not self._autorise_reseau():
            return
        try:
            n = min(int(self.headers.get("Content-Length", "0")), 4096)
            d = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if not isinstance(d, dict):
                raise ValueError
        except Exception:
            self._envoyer(400, {"erreur": "demande illisible"})
            return
        r = self.remote
        path = urlparse(self.path).path
        if path == "/api/appairer":
            jeton = r.appairer(d.get("code", ""), self.headers.get("User-Agent", "téléphone"))
            if jeton == "bloque":
                self._envoyer(429, {"erreur": "trop d'essais, attends 1 minute"})
            elif jeton:
                self._envoyer(200, {"jeton": jeton})
            else:
                self._envoyer(403, {"erreur": "mauvais code"})
            return
        if not self._jeton_ok():
            return
        if path == "/api/action":
            try:
                ok = r.pont.appeler(lambda: r.agir(d))
                self._envoyer(200 if ok else 400, {"ok": bool(ok)})
            except Exception as e:
                self._envoyer(503, {"erreur": str(e)})
        else:
            self._envoyer(404, {"erreur": "inconnu"})
