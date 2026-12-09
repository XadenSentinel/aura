# -*- coding: utf-8 -*-
"""
rgb_msi.py — Petit assistant RGB pour le matériel MSI (Mystic Light).

Le SDK Mystic Light de MSI ne marche qu'avec les droits admin, alors qu'Aura tourne en
normal (sinon le glisser-déposer casse). Ce script tourne donc à part, lancé en admin
par la tâche planifiée « Aura RGB » (créée depuis Réglages → RGB → Activer MSI).

Il écoute sur 127.0.0.1:8766 (ce PC seulement) :
    "R G B"   → toutes les LED MSI en couleur fixe
    "rendre"  → remet le style d'origine (MSI Center reprend la main)
Journal : rgb_msi.log. Pour l'enlever : schtasks /delete /tn "Aura RGB" /f
"""

import ctypes
import glob
import logging
import os
import socket
import sys
import time
from ctypes import POINTER, byref, c_int, c_long, c_uint, c_void_p, c_wchar_p

DOSSIER = os.path.dirname(os.path.abspath(__file__))
PORT = 8766
logging.basicConfig(filename=os.path.join(DOSSIER, "rgb_msi.log"), level=logging.INFO,
                    format="%(asctime)s %(message)s", encoding="utf-8")
log = logging.getLogger("rgb_msi")

oleaut = ctypes.WinDLL("oleaut32")
oleaut.SysAllocString.restype = c_void_p
oleaut.SysAllocString.argtypes = [c_wchar_p]
oleaut.SysFreeString.argtypes = [c_void_p]
oleaut.SafeArrayGetLBound.argtypes = [c_void_p, c_uint, POINTER(c_long)]
oleaut.SafeArrayGetUBound.argtypes = [c_void_p, c_uint, POINTER(c_long)]
oleaut.SafeArrayGetElement.argtypes = [c_void_p, POINTER(c_long), c_void_p]
oleaut.SafeArrayDestroy.argtypes = [c_void_p]


def bstr(s):
    return oleaut.SysAllocString(s)


def lire_bstr(p):
    return ctypes.wstring_at(p) if p else ""


def liste_bstr(sa):
    """SAFEARRAY de BSTR → liste de str."""
    if not sa:
        return []
    lo, hi = c_long(), c_long()
    oleaut.SafeArrayGetLBound(sa, 1, byref(lo))
    oleaut.SafeArrayGetUBound(sa, 1, byref(hi))
    res = []
    for i in range(lo.value, hi.value + 1):
        p = c_void_p()
        idx = c_long(i)
        if oleaut.SafeArrayGetElement(sa, byref(idx), byref(p)) == 0:
            res.append(lire_bstr(p.value))
            oleaut.SysFreeString(p)
    oleaut.SafeArrayDestroy(sa)
    return res


URL_SDK = "https://download.msi.com/uti_exe/Mystic_light_SDK.zip"


def telecharger_sdk():
    """Télécharge et décompresse le SDK de MSI dans outils\\MysticLight (si absent)."""
    import urllib.request
    import zipfile
    cible = os.path.join(DOSSIER, "outils", "MysticLight")
    os.makedirs(cible, exist_ok=True)
    zipf = os.path.join(DOSSIER, "outils", "Mystic_light_SDK.zip")
    for essai in range(5):
        try:
            req = urllib.request.Request(URL_SDK, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            with urllib.request.urlopen(req, timeout=60) as r, open(zipf, "wb") as f:
                f.write(r.read())
            with zipfile.ZipFile(zipf) as z:
                z.extractall(cible)
            log.info("SDK MSI téléchargé.")
            return True
        except Exception as e:
            log.warning("Téléchargement du SDK MSI raté (%s), essai %d.", e, essai + 1)
            time.sleep(20)
    return False


def charger_sdk():
    motifs = [os.path.join(DOSSIER, "outils", "MysticLight", "**", "MysticLight_SDK_x64.dll"),
              os.path.join(DOSSIER, "MysticLight_SDK_x64.dll")]
    for m in motifs:
        trouves = glob.glob(m, recursive=True)
        if trouves:
            dll = trouves[0]
            os.add_dll_directory(os.path.dirname(dll))
            sdk = ctypes.WinDLL(dll)
            for nom in ("MLAPI_Initialize", "MLAPI_GetDeviceInfo", "MLAPI_SetLedColor", "MLAPI_SetLedStyle",
                        "MLAPI_GetLedStyle"):
                getattr(sdk, nom).restype = c_int
            sdk.MLAPI_GetDeviceInfo.argtypes = [POINTER(c_void_p), POINTER(c_void_p)]
            sdk.MLAPI_SetLedColor.argtypes = [c_void_p, c_uint, c_uint, c_uint, c_uint]
            sdk.MLAPI_SetLedStyle.argtypes = [c_void_p, c_uint, c_void_p]
            sdk.MLAPI_GetLedStyle.argtypes = [c_void_p, c_uint, POINTER(c_void_p)]
            log.info("SDK : %s", dll)
            return sdk
    log.error("MysticLight_SDK_x64.dll introuvable dans outils\\MysticLight.")
    return None


class Mystic:
    def __init__(self, sdk):
        self.sdk = sdk
        self.leds = []                       # [(type BSTR, index)]
        self.styles = {}                     # (type, index) → style d'origine
        for essai in range(30):              # MSI Center met parfois du temps à démarrer
            r = sdk.MLAPI_Initialize()
            if r == 0:
                break
            log.info("Initialize : %s (essai %d)", r, essai + 1)
            time.sleep(5)
        else:
            raise RuntimeError("MLAPI_Initialize a échoué (MSI Center / Mystic Light installé ?)")
        types, compte = c_void_p(), c_void_p()
        r = sdk.MLAPI_GetDeviceInfo(byref(types), byref(compte))
        noms, nb = liste_bstr(types.value), liste_bstr(compte.value)
        for t, n in zip(noms, nb):
            b = bstr(t)
            for i in range(int(n or 0)):
                self.leds.append((b, i))
                s = c_void_p()
                if sdk.MLAPI_GetLedStyle(b, i, byref(s)) == 0:
                    self.styles[(b, i)] = lire_bstr(s.value)
        log.info("Appareils MSI : %s", ", ".join(f"{t} ({n} LED)" for t, n in zip(noms, nb)) or "aucun")
        self._steady = bstr("Steady")

    def couleur(self, r, g, b):
        for t, i in self.leds:
            self.sdk.MLAPI_SetLedStyle(t, i, self._steady)
            self.sdk.MLAPI_SetLedColor(t, i, r, g, b)

    def rendre(self):
        for (t, i), s in self.styles.items():
            if s:
                self.sdk.MLAPI_SetLedStyle(t, i, bstr(s))


def main():
    sdk = charger_sdk()
    if sdk is None and telecharger_sdk():
        sdk = charger_sdk()
    if sdk is None:
        sys.exit(1)
    try:
        m = Mystic(sdk)
    except Exception as e:
        log.error("%s", e)
        sys.exit(1)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind(("127.0.0.1", PORT))
    except OSError:
        log.info("Déjà lancé.")
        sys.exit(0)
    srv.listen(4)
    log.info("Prêt sur 127.0.0.1:%d", PORT)
    while True:
        c, _a = srv.accept()
        with c:
            c.settimeout(2)
            try:
                ligne = c.recv(64).decode(errors="ignore").strip()
            except OSError:
                continue
        if ligne == "rendre":
            m.rendre()
            continue
        try:
            r, g, b = (max(0, min(255, int(x))) for x in ligne.split()[:3])
        except ValueError:
            continue
        try:
            m.couleur(r, g, b)
        except Exception as e:
            log.warning("couleur : %s", e)


if __name__ == "__main__":
    main()
