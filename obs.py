# -*- coding: utf-8 -*-
"""
obs.py — Petit client OBS pour Aura (serveur WebSocket intégré à OBS 28 et plus).

Dans OBS : Outils → Paramètres du serveur WebSocket → « Activer le serveur WebSocket »,
puis recopie le mot de passe dans config.json → "obs_mot_de_passe" (port par défaut 4455).

Ce qu'on fait : lire les scènes, changer de scène, savoir si tu es en LIVE
(et depuis combien de temps), couper / remettre ton micro.
On ne se connecte que si OBS est ouvert (vérifié toutes les 15 s, sans rien lancer).
"""

import base64
import hashlib
import json
import logging
import time

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtNetwork import QAbstractSocket

log = logging.getLogger("aura")

try:
    from PySide6.QtWebSockets import QWebSocket
except ImportError:            # très vieux PySide6
    QWebSocket = None


class ClientOBS(QObject):
    change = Signal()                 # quelque chose a bougé (scènes, live, micro, connexion)

    def __init__(self, noyau):
        super().__init__()
        self.noyau = noyau
        self.connecte = False
        self.erreur = ""
        self.scenes = []
        self.scene = ""
        self.live = False
        self.debut_live = None
        self.micro = ""               # nom de la source micro dans OBS
        self.micro_muet = False
        self._ws = None
        self._id = 0
        self._attente = {}
        self._minuteur = QTimer(self, interval=15000)
        self._minuteur.setTimerType(Qt.TimerType.CoarseTimer)
        self._minuteur.timeout.connect(self._verifier)

    # ------------------------------------------------------------------ connexion
    def demarrer(self):
        if QWebSocket is None:
            self.erreur = "QtWebSockets manquant"
            return
        self._minuteur.start()
        QTimer.singleShot(3000, self._verifier)

    def arreter(self):
        self._minuteur.stop()
        if self._ws is not None:
            self._ws.close()

    def obs_ouvert(self):
        for a in self.noyau.applis:
            if a.processus in ("obs64.exe", "obs.exe", "obs32.exe") and a.fenetres:
                return True
        return False

    def _verifier(self):
        if self.connecte or (self._ws is not None and self._ws.state() != QAbstractSocket.SocketState.UnconnectedState):
            return
        if not self.obs_ouvert():
            if self.erreur != "OBS fermé":
                self.erreur = "OBS fermé"
                self.change.emit()
            return
        port = int(self.noyau.reglage("obs_port") or 4455)
        self._ws = QWebSocket()
        self._ws.textMessageReceived.connect(self._recu)
        self._ws.disconnected.connect(self._perdu)
        erreur = getattr(self._ws, "errorOccurred", None) or getattr(self._ws, "error", None)
        if erreur is not None:
            erreur.connect(lambda *_a: QTimer.singleShot(0, self._perdu))
        self._ws.open(QUrl(f"ws://127.0.0.1:{port}"))

    def _perdu(self):
        if self._ws is None:
            return
        avant = self.connecte
        self.connecte = False
        self.live = False
        if self._ws is not None:
            self._ws.deleteLater()
            self._ws = None
        if not self.erreur or self.erreur == "OBS fermé":
            self.erreur = "Serveur WebSocket d'OBS pas activé"
        if avant:
            log.info("OBS : déconnecté.")
        self.change.emit()

    def _envoyer(self, op, d):
        if self._ws is not None:
            self._ws.sendTextMessage(json.dumps({"op": op, "d": d}))

    def requete(self, type_, donnees=None, suite=None):
        if not self.connecte:
            return
        self._id += 1
        rid = str(self._id)
        if suite is not None:
            self._attente[rid] = suite
        self._envoyer(6, {"requestType": type_, "requestId": rid, "requestData": donnees or {}})

    def _recu(self, texte):
        try:
            msg = json.loads(texte)
        except ValueError:
            return
        op, d = msg.get("op"), msg.get("d", {})
        if op == 0:                                   # Hello : on s'identifie (avec mot de passe si demandé)
            ident = {"rpcVersion": 1, "eventSubscriptions": 4 | 8 | 64}   # scènes, entrées, sorties
            auth = d.get("authentication")
            if auth:
                mdp = str(self.noyau.reglage("obs_mot_de_passe") or "")
                if not mdp:
                    self.erreur = "Mot de passe OBS manquant"
                    self.change.emit()
                    self._ws.close()
                    return
                secret = base64.b64encode(hashlib.sha256((mdp + auth["salt"]).encode()).digest()).decode()
                ident["authentication"] = base64.b64encode(
                    hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
            self._envoyer(1, ident)
        elif op == 2:                                 # Identified : c'est bon
            self.connecte = True
            self.erreur = ""
            log.info("OBS : connecté.")
            self._tout_relire()
        elif op == 7:                                 # réponse à une requête
            suite = self._attente.pop(d.get("requestId"), None)
            if suite is not None and d.get("requestStatus", {}).get("result"):
                suite(d.get("responseData") or {})
        elif op == 5:                                 # événement
            self._evenement(d.get("eventType"), d.get("eventData") or {})

    def _tout_relire(self):
        self.requete("GetSceneList", suite=self._scenes_recues)
        self.requete("GetStreamStatus", suite=self._statut_recu)
        self.requete("GetSpecialInputs", suite=self._entrees_recues)
        self.change.emit()

    def _scenes_recues(self, d):
        # OBS les donne de bas en haut : on remet dans l'ordre de la liste d'OBS
        self.scenes = [s["sceneName"] for s in sorted(d.get("scenes", []), key=lambda s: -s.get("sceneIndex", 0))]
        self.scene = d.get("currentProgramSceneName", "")
        self.change.emit()

    def _statut_recu(self, d):
        self.live = bool(d.get("outputActive"))
        self.debut_live = time.time() - d.get("outputDuration", 0) / 1000 if self.live else None
        self.change.emit()

    def _entrees_recues(self, d):
        self.micro = d.get("mic1") or ""
        if self.micro:
            self.requete("GetInputMute", {"inputName": self.micro}, suite=self._muet_recu)

    def _muet_recu(self, d):
        self.micro_muet = bool(d.get("inputMuted"))
        self.change.emit()

    def _evenement(self, type_, d):
        if type_ == "CurrentProgramSceneChanged":
            self.scene = d.get("sceneName", "")
        elif type_ in ("SceneCreated", "SceneRemoved", "SceneNameChanged", "SceneListChanged"):
            self.requete("GetSceneList", suite=self._scenes_recues)
            return
        elif type_ == "StreamStateChanged":
            actif = bool(d.get("outputActive"))
            if actif and not self.live:
                self.debut_live = time.time()
            self.live = actif
            if not actif:
                self.debut_live = None
        elif type_ == "InputMuteStateChanged" and d.get("inputName") == self.micro:
            self.micro_muet = bool(d.get("inputMuted"))
        else:
            return
        self.change.emit()

    # ------------------------------------------------------------------ actions
    def changer_scene(self, nom):
        self.requete("SetCurrentProgramScene", {"sceneName": nom})

    def basculer_micro(self):
        if self.micro:
            self.requete("ToggleInputMute", {"inputName": self.micro})

    def duree_live(self):
        if not self.live or self.debut_live is None:
            return ""
        s = int(time.time() - self.debut_live)
        return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"
