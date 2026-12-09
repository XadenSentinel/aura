# -*- coding: utf-8 -*-
"""
rgb.py — RGB synchro : les LED du PC suivent ce qui se passe dans Aura.

Moments (du plus important au moins important) :
  notif Discord (flash bleu 1 s) > GPU chaud (orange, > rgb_gpu_max °C) > LIVE (rouge)
  > mode jeu (violet fixe) > musique (2 couleurs de la pochette) > repos (blanc perle).

Matériel :
  • Corsair (iCUE)   : SDK officiel iCUE (pip install cuesdk), dans Aura directement.
                       Dans iCUE : Réglages → « Activer le SDK ».
  • MSI (Mystic Light) : le SDK de MSI exige les droits admin. Aura lance donc un petit
                       assistant à part (rgb_msi.py) via la tâche planifiée « Aura RGB »,
                       créée une seule fois (Réglages → RGB → « Activer MSI »). Aura lui
                       envoie les couleurs sur 127.0.0.1:8766.

Couleurs fixes uniquement (aucune animation) : rien ne tourne tant que le moment ne change pas.
Réglages : rgb (False), rgb_luminosite (100), rgb_gpu_max (83), rgb_musique (True).
"""

import colorsys
import logging
import os
import socket
import subprocess
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

log = logging.getLogger("aura")

DOSSIER = os.path.dirname(os.path.abspath(__file__))
PORT_MSI = 8766
TACHE_MSI = "Aura RGB"
CREATE_NO_WINDOW = 0x08000000

BLANC_PERLE = (235, 235, 245)
ROUGE_LIVE = (255, 20, 35)
VIOLET_JEU = (150, 90, 255)
BLEU_DISCORD = (88, 101, 242)
ORANGE_CHAUD = (255, 110, 0)


def couleurs_pochette(donnees):
    """Les 2 couleurs marquantes d'une pochette (bytes PNG/JPG), poussées pour des LED."""
    img = QImage.fromData(donnees) if donnees else QImage()
    if img.isNull():
        return None
    img = img.scaled(12, 12).convertToFormat(QImage.Format.Format_RGB32)
    pix = []
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            h, s, v = colorsys.rgb_to_hsv(c.red() / 255, c.green() / 255, c.blue() / 255)
            pix.append((s * v, h, s, v))
    pix.sort(reverse=True)
    vives = pix[:max(6, len(pix) // 3)]
    _p, h1, s1, _v1 = vives[0]
    # la 2e : la plus éloignée en teinte parmi les couleurs vives
    _p, h2, s2, _v2 = max(vives, key=lambda t: min(abs(t[1] - h1), 1 - abs(t[1] - h1)) * t[0])
    if min(abs(h2 - h1), 1 - abs(h2 - h1)) < 0.06:
        h2, s2 = h1, s1

    def led(h, s):
        if s < 0.18:                                  # pochette grise / noire : blanc doux
            return BLANC_PERLE
        r, g, b = colorsys.hsv_to_rgb(h, max(0.75, s), 1.0)
        return (round(r * 255), round(g * 255), round(b * 255))
    return led(h1, s1), led(h2, s2)


# ---------------------------------------------------------------------- Corsair
class Corsair:
    """Toutes les LED Corsair via le SDK iCUE (fil à part : le SDK rappelle depuis le sien)."""

    def __init__(self):
        self.ok = False
        self.erreur = ""
        self.appareils = []                 # [(device_id, [(led_id, x normalisé)])]
        self._sdk = None
        self._verrou = threading.Lock()
        try:
            from cuesdk import CueSdk
            self._sdk = CueSdk()
        except Exception as e:
            self.erreur = "cuesdk absent (pip install cuesdk)"
            log.info("RGB Corsair : %s (%s).", self.erreur, e)
            return
        try:
            self._sdk.connect(self._etat)
        except Exception as e:
            self.erreur = str(e)

    def _etat(self, evt):
        try:
            from cuesdk import CorsairSessionState
            connecte = evt.state == CorsairSessionState.CSS_Connected
        except Exception:
            connecte = False
        if connecte and not self.ok:
            threading.Thread(target=self._lister, daemon=True).start()
        elif not connecte:
            self.ok = False

    def _lister(self):
        from cuesdk import CorsairDeviceFilter, CorsairDeviceType, CorsairError
        with self._verrou:
            devs, err = None, None
            for essai in range(6):                  # iCUE liste ses appareils quelques secondes après la connexion
                devs, err = self._sdk.get_devices(CorsairDeviceFilter(device_type_mask=CorsairDeviceType.CDT_All))
                if err == CorsairError.CE_Success and devs:
                    break
                time.sleep(3)
            if err != CorsairError.CE_Success:
                self.erreur = f"iCUE : {err} (active le SDK dans les réglages d'iCUE)"
                log.info("RGB Corsair : %s", self.erreur)
                return
            if not devs:
                self.erreur = "iCUE ne voit aucun appareil"
                log.info("RGB Corsair : %s", self.erreur)
                return
            try:
                self._sdk.set_layer_priority(200)       # au-dessus de MSI Center (LEDKeeper2), qui parle aussi à iCUE
            except Exception:
                pass
            self.appareils = []
            for d in devs:
                leds, e2 = self._sdk.get_led_positions(d.device_id)
                if e2 == CorsairError.CE_Success and leds:
                    xs = [l.cx for l in leds]
                    x0, x1 = min(xs), max(xs)
                    self.appareils.append((d.device_id, [(l.id, (l.cx - x0) / (x1 - x0) if x1 > x0 else 0.0)
                                                         for l in leds]))
            self.ok = bool(self.appareils)
            log.info("RGB Corsair : %d appareil(s) (%s).", len(self.appareils),
                     ", ".join(d.model for d in devs))

    def appliquer(self, c1, c2):
        if not self.ok:
            return
        from cuesdk import CorsairLedColor

        def melange(t):
            return tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))
        with self._verrou:
            for dev, leds in self.appareils:
                couleurs = [CorsairLedColor(id=i, r=c[0], g=c[1], b=c[2], a=255)
                            for i, x in leds for c in (melange(x),)]
                try:
                    self._sdk.set_led_colors(dev, couleurs)
                except Exception as e:
                    log.debug("RGB Corsair : %s", e)

    def fermer(self):
        try:
            if self._sdk is not None:
                self._sdk.disconnect()
        except Exception:
            pass


# ---------------------------------------------------------------------- MSI
class MSI:
    """Parle à l'assistant rgb_msi.py (lancé en admin par la tâche « Aura RGB »)."""

    def __init__(self):
        self.ok = False
        self.lance = False

    def demarrer_assistant(self):
        try:
            r = subprocess.run(["schtasks", "/run", "/tn", TACHE_MSI], capture_output=True,
                               creationflags=CREATE_NO_WINDOW, timeout=10)
            self.lance = r.returncode == 0
            if not self.lance:
                log.info("RGB MSI : tâche « %s » absente (Réglages → RGB → Activer MSI).", TACHE_MSI)
        except Exception as e:
            log.info("RGB MSI : %s", e)

    def appliquer(self, c1, _c2):
        if not self.lance:
            return
        def envoyer():
            try:
                with socket.create_connection(("127.0.0.1", PORT_MSI), timeout=1.5) as s:
                    s.sendall(f"{c1[0]} {c1[1]} {c1[2]}\n".encode())
                    self.ok = True
            except OSError:
                self.ok = False
        threading.Thread(target=envoyer, daemon=True).start()

    def fermer(self):
        if self.lance:
            try:
                with socket.create_connection(("127.0.0.1", PORT_MSI), timeout=1) as s:
                    s.sendall(b"rendre\n")          # rend la main à MSI Center
            except OSError:
                pass


def installer_msi():
    """Crée (une fois, fenêtre admin) la tâche « Aura RGB » qui lance rgb_msi.py en admin à l'ouverture
    de session, et télécharge le SDK MSI dans outils\\MysticLight. Annulable : schtasks /delete /tn "Aura RGB"."""
    import sys
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.isfile(pyw):
        pyw = sys.executable
    script = os.path.join(DOSSIER, "rgb_msi.py")
    cible = os.path.join(DOSSIER, "outils", "MysticLight")
    zipf = os.path.join(DOSSIER, "outils", "Mystic_light_SDK.zip")
    ps = (f"$ErrorActionPreference='Continue'; "
          f"New-Item -ItemType Directory -Force -Path '{cible}' | Out-Null; "
          f"if (-not (Get-ChildItem -Recurse -Path '{cible}' -Filter 'MysticLight_SDK_x64.dll' -ErrorAction SilentlyContinue)) {{ "
          f"Invoke-WebRequest -UseBasicParsing 'https://download.msi.com/uti_exe/Mystic_light_SDK.zip' -OutFile '{zipf}'; "
          f"Expand-Archive -Force '{zipf}' '{cible}' }}; "
          f"$a = New-ScheduledTaskAction -Execute '{pyw}' -Argument '\"{script}\"' -WorkingDirectory '{DOSSIER}'; "
          f"$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
          f"$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -RunLevel Highest -LogonType Interactive; "
          f"$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit 0 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries; "
          f"Register-ScheduledTask -TaskName '{TACHE_MSI}' -Action $a -Trigger $t -Principal $p -Settings $s -Force | Out-Null; "
          f"Start-ScheduledTask -TaskName '{TACHE_MSI}'; "
          f"Write-Host 'RGB MSI active !' -ForegroundColor Green; Start-Sleep 4")
    import base64
    code = base64.b64encode(ps.encode("utf-16-le")).decode()
    subprocess.Popen(["powershell", "-NoProfile", "-Command",
                      f"Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -EncodedCommand {code}'"],
                     creationflags=CREATE_NO_WINDOW)


# ---------------------------------------------------------------------- module
class RGB(QObject):
    """Module « rgb » (service "rgb")."""
    _flash_fini = Signal()

    def __init__(self, noyau):
        super().__init__()
        self.noyau = noyau
        self.corsair = None
        self.msi = None
        self.couleurs = None
        self.moment = "repos"
        self._flash = None
        self._pochette = None
        self._cache_pochette = (None, None)
        self._regard = QTimer(self, interval=2000)        # quelques lectures d'attributs : ~0 % CPU
        self._regard.timeout.connect(self.recalculer)
        self._fin_flash = QTimer(self, singleShot=True, interval=1000)
        self._fin_flash.timeout.connect(self._finir_flash)

    def demarrer(self):
        self.noyau.services["rgb"] = self
        if not self.noyau.reglage("rgb"):
            return
        QTimer.singleShot(4000, self._brancher)            # après le démarrage d'Aura

    def _brancher(self):
        self.corsair = Corsair()
        self.msi = MSI()
        threading.Thread(target=self.msi.demarrer_assistant, daemon=True).start()
        sysm = self.noyau.services.get("systeme")
        if sysm is not None:
            sysm.musique_changee.connect(lambda _m: self.recalculer())
            sysm.nouvelle_notification.connect(self._notif)
        self._regard.start()
        QTimer.singleShot(1500, self.recalculer)

    def arreter(self):
        self._regard.stop()
        for b in (self.corsair, self.msi):
            if b is not None:
                b.fermer()

    # ------------------------------------------------------------------
    def _notif(self, n):
        if "discord" in (n.get("appli") or "").lower():
            self._flash = (BLEU_DISCORD, BLEU_DISCORD)
            self._envoyer(self._flash, "notif Discord")
            self._fin_flash.start()

    def _finir_flash(self):
        self._flash = None
        self.couleurs = None                                   # force le renvoi de la scène d'avant
        self.recalculer()

    def _musique(self):
        if not self.noyau.reglage("rgb_musique"):
            return None
        m = getattr(self.noyau.services.get("systeme"), "musique", None) or {}
        if not m.get("en_lecture"):
            return None
        poch = m.get("pochette")
        if poch is None:
            return None
        if self._cache_pochette[0] is not poch:
            self._cache_pochette = (poch, couleurs_pochette(poch))
        return self._cache_pochette[1]

    def recalculer(self):
        if self._flash is not None:
            return
        n = self.noyau
        ile = n.services.get("ile")
        st = getattr(ile, "stats", None) or {}
        obs = getattr(getattr(ile, "module", None), "obs", None)
        if st.get("temp") is not None and st["temp"] >= (n.reglage("rgb_gpu_max") or 83) and getattr(n, "mode_jeu", False):
            c, moment = (ORANGE_CHAUD, ORANGE_CHAUD), "GPU chaud"
        elif obs is not None and obs.live:
            c, moment = (ROUGE_LIVE, ROUGE_LIVE), "LIVE"
        elif getattr(n, "mode_jeu", False):
            c, moment = (VIOLET_JEU, VIOLET_JEU), "mode jeu"
        else:
            mus = self._musique()
            c, moment = (mus, "musique") if mus else ((BLANC_PERLE, BLANC_PERLE), "repos")
        self.moment = moment
        self._envoyer(c, moment)

    def _envoyer(self, c, moment):
        lum = max(0, min(100, self.noyau.reglage("rgb_luminosite") or 100)) / 100
        c = tuple(tuple(round(v * lum) for v in x) for x in c)
        if c == self.couleurs:
            return
        self.couleurs = c
        log.debug("RGB : %s %s", moment, c)
        for b in (self.corsair, self.msi):
            if b is not None:
                try:
                    b.appliquer(*c)
                except Exception as e:
                    log.debug("RGB : %s", e)

    def etat(self):
        """Pour les Réglages : (Corsair, MSI) en texte."""
        cor = "connecté" if self.corsair is not None and self.corsair.ok else \
            (self.corsair.erreur if self.corsair is not None and self.corsair.erreur else "pas trouvé")
        msi = "connecté" if self.msi is not None and self.msi.ok else "pas activé"
        return cor, msi
