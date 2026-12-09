# -*- coding: utf-8 -*-
"""
discord_rpc.py — Discord dans l'île : qui est en vocal, qui parle, micro / casque / quitter.

On parle à l'appli Discord ouverte sur le PC par son « tuyau » local (\\\\.\\pipe\\discord-ipc-0),
comme le font les jeux. Rien ne passe par Internet, sauf UNE fois : l'échange du code
d'autorisation contre un jeton (discord.com), et les petites photos de profil.

Il faut une « application » Discord à toi (gratuit, 2 minutes) :
  discord.com/developers/applications → New Application → OAuth2 :
  copie Client ID et Client Secret dans Réglages d'Aura → Discord,
  et ajoute la Redirect URL  http://localhost
Au premier lancement, Discord affiche une fenêtre « Autoriser Aura ? » → Autoriser.
Le jeton est gardé dans discord.json (sur ton PC seulement).

Coût : un fil qui dort ; il se réveille quand Discord envoie quelque chose (quelqu'un parle…).
Discord fermé : une petite tentative de connexion toutes les 30 s, c'est tout.
"""

import asyncio
import json
import logging
import os
import struct
import threading
import time
import urllib.parse
import urllib.request
import uuid

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap

log = logging.getLogger("aura")

DOSSIER = os.path.dirname(os.path.abspath(__file__))
FICHIER_JETON = os.path.join(DOSSIER, "discord.json")
SCOPES = ["rpc", "rpc.voice.read", "rpc.voice.write"]
REDIRECTION = "http://localhost"
OP_HANDSHAKE, OP_FRAME, OP_CLOSE, OP_PING, OP_PONG = 0, 1, 2, 3, 4


class _Tuyau(asyncio.Protocol):
    def __init__(self, client):
        self.client = client
        self.tampon = b""
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def data_received(self, donnees):
        self.tampon += donnees
        while len(self.tampon) >= 8:
            op, n = struct.unpack("<II", self.tampon[:8])
            if len(self.tampon) < 8 + n:
                break
            corps, self.tampon = self.tampon[8:8 + n], self.tampon[8 + n:]
            try:
                msg = json.loads(corps.decode("utf-8"))
            except Exception:
                continue
            if op == OP_PING:
                self.ecrire(OP_PONG, msg)
            elif op == OP_CLOSE:
                log.info("Discord : il ferme la connexion (%s %s).", msg.get("code"), msg.get("message"))
                self.client.raison = msg.get("message") or ""
                self.transport.close()
            else:
                self.client._recu.emit(msg)

    def ecrire(self, op, obj):
        corps = json.dumps(obj).encode("utf-8")
        self.transport.write(struct.pack("<II", op, len(corps)) + corps)

    def connection_lost(self, _exc):
        self.client._perdu.emit()


class ClientDiscord(QObject):
    change = Signal()
    _recu = Signal(object)
    _perdu = Signal()
    _jeton_recu = Signal(object)
    _avatar_recu = Signal(str, object)

    def __init__(self, noyau):
        super().__init__()
        self.noyau = noyau
        self.connecte = False          # tuyau ouvert ET authentifié
        self.message = ""              # aide / erreur à afficher dans l'île
        self.moi = None
        self.salon = None              # {"id", "nom"}
        self.membres = {}              # id → {"nom", "avatar", "muet", "sourd", "parle"}
        self.micro_coupe = False
        self.casque_coupe = False
        self.avatars = {}              # id → QPixmap
        self._boucle = None
        self._tuyau = None
        self._attente = {}             # nonce → fonction
        self._recu.connect(self._traiter, Qt.ConnectionType.QueuedConnection)
        self._perdu.connect(self._deconnecte, Qt.ConnectionType.QueuedConnection)
        self._jeton_recu.connect(self._jeton_obtenu, Qt.ConnectionType.QueuedConnection)
        self._avatar_recu.connect(self._avatar_obtenu, Qt.ConnectionType.QueuedConnection)
        self._relance = QTimer(self, interval=30_000)
        self._relance.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._relance.timeout.connect(self._essayer)

    # ------------------------------------------------------------------ réglages
    def _id(self):
        return str(self.noyau.reglage("discord_client_id") or "").strip()

    def _secret(self):
        return str(self.noyau.reglage("discord_client_secret") or "").strip()

    def configure(self):
        return bool(self._id() and self._secret())

    # ------------------------------------------------------------------ cycle de vie
    def demarrer(self):
        self._boucle = asyncio.ProactorEventLoop() if hasattr(asyncio, "ProactorEventLoop") else asyncio.new_event_loop()
        threading.Thread(target=self._boucle.run_forever, daemon=True, name="aura-discord").start()
        self.noyau.config_changee.connect(self._essayer)
        self._relance.start()
        QTimer.singleShot(4000, self._essayer)

    def arreter(self):
        self._relance.stop()
        if self._boucle is not None:
            if self._tuyau is not None and self._tuyau.transport is not None:
                self._boucle.call_soon_threadsafe(self._tuyau.transport.close)
            self._boucle.call_soon_threadsafe(self._boucle.stop)

    def _essayer(self):
        if self._tuyau is not None or self._boucle is None:
            return
        if not self.configure():
            self.message = "Ajoute ton appli Discord dans Réglages → Discord"
            return
        futur = asyncio.run_coroutine_threadsafe(self._ouvrir(), self._boucle)

        def fini(f):
            e = f.exception()
            if e is not None:
                log.warning("Discord : connexion impossible (%r).", e)
        futur.add_done_callback(fini)

    async def _ouvrir(self):
        boucle = asyncio.get_running_loop()
        for n in range(10):
            try:
                _t, proto = await boucle.create_pipe_connection(lambda: _Tuyau(self), rf"\\.\pipe\discord-ipc-{n}")
            except (OSError, AttributeError, NotImplementedError):
                continue
            proto.transport = _t          # connection_made n'est appelé qu'au tour suivant : on écrit tout de suite
            self._tuyau = proto
            if not getattr(self, "_dit_ouvert", False):
                log.info("Discord : tuyau discord-ipc-%d ouvert, poignée de main (appli %s).", n, self._id())
                self._dit_ouvert = True
            proto.ecrire(OP_HANDSHAKE, {"v": 1, "client_id": self._id()})
            return
        if self.message != "Discord n'est pas ouvert":
            log.info("Discord : aucun tuyau discord-ipc trouvé (Discord est fermé ?).")
        self.message = "Discord n'est pas ouvert"

    def _deconnecte(self):
        self._tuyau = None
        if self.connecte or self.salon:
            log.info("Discord : déconnecté.")
        self.connecte = False
        self.salon = None
        self.membres = {}
        self._attente = {}
        raison = getattr(self, "raison", "")
        self.message = f"Discord refuse : {raison}" if raison else "Discord n'est pas ouvert"
        self.raison = ""
        self._dit_ouvert = False
        self.change.emit()

    # ------------------------------------------------------------------ envoi
    def envoyer(self, cmd, args=None, evt=None, suite=None):
        if self._tuyau is None:
            return
        nonce = str(uuid.uuid4())
        msg = {"cmd": cmd, "args": args or {}, "nonce": nonce}
        if evt:
            msg["evt"] = evt
        if suite is not None:
            self._attente[nonce] = suite
        tuyau = self._tuyau
        self._boucle.call_soon_threadsafe(tuyau.ecrire, OP_FRAME, msg)

    # ------------------------------------------------------------------ réception
    def _traiter(self, msg):
        cmd, evt, d = msg.get("cmd"), msg.get("evt"), msg.get("data") or {}
        suite = self._attente.pop(msg.get("nonce"), None)
        if evt == "ERROR":
            log.info("Discord : erreur %s (%s).", d.get("code"), d.get("message"))
            if cmd == "AUTHENTICATE":
                self._autoriser()              # jeton périmé → on redemande
            elif cmd == "AUTHORIZE":
                self.message = "Autorisation refusée dans Discord"
                self.change.emit()
            return
        if suite is not None:
            suite(d)
            return
        if cmd == "DISPATCH":
            if evt == "READY":
                log.info("Discord : prêt (connecté à l'appli Discord).")
                jeton = self._lire_jeton()
                if jeton.get("access_token") and jeton.get("expire", 0) > time.time() + 60:
                    self.envoyer("AUTHENTICATE", {"access_token": jeton["access_token"]}, suite=self._authentifie)
                elif jeton.get("refresh_token"):
                    self._echanger({"grant_type": "refresh_token", "refresh_token": jeton["refresh_token"]})
                else:
                    self._autoriser()
            elif evt == "VOICE_CHANNEL_SELECT":
                self._lire_salon()
            elif evt in ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE"):
                self._membre(d)
                self.change.emit()
            elif evt == "VOICE_STATE_DELETE":
                self.membres.pop(((d.get("user") or {}).get("id")), None)
                self.change.emit()
            elif evt in ("SPEAKING_START", "SPEAKING_STOP"):
                m = self.membres.get(d.get("user_id"))
                if m is not None:
                    m["parle"] = evt == "SPEAKING_START"
                    self.change.emit()
            elif evt == "VOICE_SETTINGS_UPDATE":
                self._reglages_voix(d)

    # ------------------------------------------------------------------ autorisation
    def _autoriser(self):
        log.info("Discord : je demande l'autorisation (fenêtre dans Discord).")
        self.message = "Accepte « Autoriser » dans la fenêtre Discord"
        self.change.emit()
        self.envoyer("AUTHORIZE", {"client_id": self._id(), "scopes": SCOPES}, suite=self._code_recu)

    def _code_recu(self, d):
        code = d.get("code")
        if code:
            self._echanger({"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECTION})

    def _echanger(self, champs):
        """Code (ou ancien jeton) → nouveau jeton, via discord.com (dans un fil : pas de blocage)."""
        donnees = dict(champs, client_id=self._id(), client_secret=self._secret())

        def fil():
            try:
                req = urllib.request.Request("https://discord.com/api/oauth2/token",
                                             data=urllib.parse.urlencode(donnees).encode("ascii"),
                                             headers={"Content-Type": "application/x-www-form-urlencoded",
                                                      "User-Agent": "Aura (local)"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    self._jeton_recu.emit(json.loads(r.read().decode("utf-8")))
            except Exception as e:
                log.info("Discord : échange du jeton raté (%s).", e)
                self._jeton_recu.emit({})
        threading.Thread(target=fil, daemon=True).start()

    def _jeton_obtenu(self, j):
        if not j.get("access_token"):
            self.message = "Vérifie Client ID / Secret et la Redirect URL http://localhost"
            self._effacer_jeton()
            self.change.emit()
            return
        j["expire"] = time.time() + int(j.get("expires_in", 604800))
        try:
            with open(FICHIER_JETON, "w", encoding="utf-8") as f:
                json.dump({k: j[k] for k in ("access_token", "refresh_token", "expire") if k in j}, f)
        except OSError:
            pass
        self.envoyer("AUTHENTICATE", {"access_token": j["access_token"]}, suite=self._authentifie)

    def _lire_jeton(self):
        try:
            with open(FICHIER_JETON, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _effacer_jeton(self):
        try:
            os.remove(FICHIER_JETON)
        except OSError:
            pass

    def _authentifie(self, d):
        self.moi = (d.get("user") or {}).get("id")
        self.connecte = True
        self.message = ""
        log.info("Discord : relié.")
        self.envoyer("SUBSCRIBE", evt="VOICE_CHANNEL_SELECT")
        self.envoyer("SUBSCRIBE", evt="VOICE_SETTINGS_UPDATE")
        self.envoyer("GET_VOICE_SETTINGS", suite=self._reglages_voix)
        self._lire_salon()
        self.change.emit()

    # ------------------------------------------------------------------ salon vocal
    def _lire_salon(self):
        self.envoyer("GET_SELECTED_VOICE_CHANNEL", suite=self._salon_recu)

    def _salon_recu(self, d):
        ancien = (self.salon or {}).get("id")
        if not d or not d.get("id"):
            if ancien:
                self._abonner(ancien, False)
            self.salon = None
            self.membres = {}
            self.change.emit()
            return
        if ancien and ancien != d["id"]:
            self._abonner(ancien, False)
        self.salon = {"id": d["id"], "nom": d.get("name") or "Salon vocal"}
        self.membres = {}
        for vs in d.get("voice_states") or []:
            self._membre(vs)
        if ancien != d["id"]:
            self._abonner(d["id"], True)
        self.change.emit()

    def _abonner(self, salon, oui):
        for evt in ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE", "SPEAKING_START", "SPEAKING_STOP"):
            self.envoyer("SUBSCRIBE" if oui else "UNSUBSCRIBE", {"channel_id": salon}, evt=evt)

    def _membre(self, vs):
        u = vs.get("user") or {}
        uid = u.get("id")
        if not uid:
            return
        etat = vs.get("voice_state") or {}
        ancien = self.membres.get(uid, {})
        self.membres[uid] = {
            "nom": vs.get("nick") or u.get("global_name") or u.get("username") or "?",
            "avatar": u.get("avatar"),
            "muet": bool(etat.get("self_mute") or etat.get("mute") or vs.get("mute")),
            "sourd": bool(etat.get("self_deaf") or etat.get("deaf")),
            "parle": ancien.get("parle", False),
            "moi": uid == self.moi,
        }
        if uid not in self.avatars and u.get("avatar"):
            self._charger_avatar(uid, u["avatar"])

    def _charger_avatar(self, uid, avatar):
        self.avatars[uid] = None

        def fil():
            try:
                url = f"https://cdn.discordapp.com/avatars/{uid}/{avatar}.png?size=64"
                req = urllib.request.Request(url, headers={"User-Agent": "Aura (local)"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    self._avatar_recu.emit(uid, r.read(512_000))
            except Exception:
                pass
        threading.Thread(target=fil, daemon=True).start()

    def _avatar_obtenu(self, uid, octets):
        pm = QPixmap()
        if pm.loadFromData(octets):
            self.avatars[uid] = pm
            self.change.emit()

    def _reglages_voix(self, d):
        if "mute" in d:
            self.micro_coupe = bool(d["mute"])
        if "deaf" in d:
            self.casque_coupe = bool(d["deaf"])
        self.change.emit()

    # ------------------------------------------------------------------ pour l'île
    def qui_parle(self):
        return [m["nom"] for m in self.membres.values() if m["parle"] and not m.get("moi")]

    # ------------------------------------------------------------------ actions
    def basculer_micro(self):
        self.envoyer("SET_VOICE_SETTINGS", {"mute": not self.micro_coupe}, suite=self._reglages_voix)

    def basculer_casque(self):
        self.envoyer("SET_VOICE_SETTINGS", {"deaf": not self.casque_coupe}, suite=self._reglages_voix)

    def quitter_salon(self):
        self.envoyer("SELECT_VOICE_CHANNEL", {"channel_id": None, "force": True})
