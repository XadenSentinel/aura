# -*- coding: utf-8 -*-
"""
surveillance.py — Ce que l'accueil affiche à droite : processeur, mémoire, carte graphique,
réseau, disque, et le gestionnaire de tâches maison (les applis qui consomment le plus).

  • Tout est mesuré dans un fil à part (l'affichage ne rame jamais).
  • Mesures SEULEMENT quand l'accueil est visible (toutes les 2 s). En jeu : rien ne tourne.
  • Carte graphique NVIDIA : lue via la bibliothèque du pilote (nvml.dll), sans rien installer.
  • Le gestionnaire de tâches a besoin de « psutil » :  python -m pip install psutil
    (sans psutil, seuls le processeur et la mémoire s'affichent).
"""

import ctypes
import logging
import os
import shutil
import threading
import time

from PySide6.QtCore import QObject, Signal

log = logging.getLogger("aura")

try:
    import psutil
except ImportError:
    psutil = None

# Processus qu'on ne montre pas (Windows lui-même, pilotes) et qu'on ne laisse JAMAIS fermer
PROTEGES = {"system", "system idle process", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
            "services.exe", "lsass.exe", "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe",
            "memory compression", "memcompression", "sihost.exe", "ctfmon.exe", "audiodg.exe", "spoolsv.exe", "conhost.exe",
            "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "runtimebroker.exe",
            "textinputhost.exe", "taskhostw.exe", "securityhealthservice.exe", "msmpeng.exe", "nissrv.exe",
            "wudfhost.exe", "dllhost.exe", "lsaiso.exe", "secure system", "vmmem", "vmmemws",
            "applicationframehost.exe", "systemsettings.exe", "widgets.exe", "lockapp.exe", "useroobebroker.exe",
            "python.exe", "pythonw.exe", "nvcontainer.exe", "nvdisplay.container.exe", "atiesrxx.exe",
            "atieclxx.exe", "igfxcuiservice.exe", "smartscreen.exe", "sgrmbroker.exe", "wmiprvse.exe",
            "searchindexer.exe", "unsecapp.exe", "dashost.exe", "msedgewebview2.exe", "crashpad_handler.exe"}


# --------------------------------------------------------------------------
# Processeur et mémoire sans psutil (secours)
# --------------------------------------------------------------------------
class _FILETIME(ctypes.Structure):
    _fields_ = [("bas", ctypes.c_uint32), ("haut", ctypes.c_uint32)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64)]


# --------------------------------------------------------------------------
# Carte graphique NVIDIA (NVML, fourni avec le pilote)
# --------------------------------------------------------------------------
class _NvUtil(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memoire", ctypes.c_uint)]


class _NvMem(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("libre", ctypes.c_ulonglong), ("utilise", ctypes.c_ulonglong)]


class _GPU:
    def __init__(self):
        self.ok = False
        self.nom = ""
        try:
            chemins = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "nvml.dll"),
                       os.path.expandvars(r"%PROGRAMFILES%\NVIDIA Corporation\NVSMI\nvml.dll")]
            dll = next((c for c in chemins if os.path.isfile(c)), None)
            if dll is None:
                return
            self.nv = ctypes.CDLL(dll)
            if self.nv.nvmlInit_v2() != 0:
                return
            self.h = ctypes.c_void_p()
            if self.nv.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self.h)) != 0:
                return
            buf = ctypes.create_string_buffer(96)
            if self.nv.nvmlDeviceGetName(self.h, buf, 96) == 0:
                self.nom = buf.value.decode("utf-8", "ignore").replace("NVIDIA GeForce ", "")
            self.ok = True
        except Exception as e:
            log.info("Carte graphique : lecture impossible (%s).", e)

    def lire(self):
        if not self.ok:
            return None
        u, m, t = _NvUtil(), _NvMem(), ctypes.c_uint()
        try:
            self.nv.nvmlDeviceGetUtilizationRates(self.h, ctypes.byref(u))
            self.nv.nvmlDeviceGetMemoryInfo(self.h, ctypes.byref(m))
            self.nv.nvmlDeviceGetTemperature(self.h, 0, ctypes.byref(t))
            return {"charge": u.gpu / 100, "temp": t.value, "vram": m.utilise / max(1, m.total),
                    "vram_txt": f"{m.utilise / 2 ** 30:.1f} / {m.total / 2 ** 30:.0f} Go"}
        except Exception:
            return None


# --------------------------------------------------------------------------
class Surveillance(QObject):
    mis_a_jour = Signal()

    INTERVALLE = 2.0
    leger = False

    def __init__(self):
        super().__init__()
        self.cpu = None
        self.ram = None
        self.ram_txt = ""
        self.gpu = None
        self.gpu_nom = ""
        self.reseau = None            # (descendant octets/s, montant octets/s)
        self.disque = None
        self.disque_txt = ""
        self.processus = []           # [{nom, exe, pids, cpu, ram}]
        self.historique_cpu = []      # 60 dernières valeurs (2 minutes)
        self.avec_psutil = psutil is not None
        self._actif = threading.Event()
        self._stop = False
        self._avant_cpu = None
        self._avant_net = None
        self._gpu = None
        self._noms = {}
        self._fil = threading.Thread(target=self._boucle, name="aura-surveillance", daemon=True)
        self._fil.start()

    def activer(self, oui):
        if oui:
            self._actif.set()
        else:
            self._actif.clear()

    def arreter(self):
        self._stop = True
        self._actif.set()

    # ------------------------------------------------------------------ le fil
    def _boucle(self):
        while not self._stop:
            self._actif.wait()
            if self._stop:
                return
            debut = time.monotonic()
            try:
                self._mesurer()
                self.mis_a_jour.emit()
            except Exception as e:
                log.info("Surveillance : %s", e)
            time.sleep(max(0.2, self.INTERVALLE - (time.monotonic() - debut)))

    def _mesurer(self):
        if self._gpu is None:
            self._gpu = _GPU()
            self.gpu_nom = self._gpu.nom
        self.gpu = self._gpu.lire()
        if psutil is not None:
            self.cpu = psutil.cpu_percent(None) / 100
            vm = psutil.virtual_memory()
            self.ram = vm.percent / 100
            self.ram_txt = f"{(vm.total - vm.available) / 2 ** 30:.1f} / {vm.total / 2 ** 30:.0f} Go"
            net = psutil.net_io_counters()
            maintenant = time.monotonic()
            if self._avant_net is not None:
                dt = max(0.1, maintenant - self._avant_net[0])
                self.reseau = ((net.bytes_recv - self._avant_net[1]) / dt, (net.bytes_sent - self._avant_net[2]) / dt)
            self._avant_net = (maintenant, net.bytes_recv, net.bytes_sent)
            self._tour = getattr(self, "_tour", 0) + 1
            if self._tour % (4 if self.leger else 2) == 1 or not self.processus:     # gestionnaire : 4 s (8 s en mode léger)
                self.processus = self._lire_processus()
        else:
            self._cpu_ram_ctypes()
        self.historique_cpu = (self.historique_cpu + [self.cpu or 0.0])[-60:]
        try:
            u = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
            self.disque = u.used / u.total
            self.disque_txt = f"{u.free / 2 ** 30:.0f} Go libres"
        except Exception:
            pass

    def _cpu_ram_ctypes(self):
        try:
            k32 = ctypes.windll.kernel32
            i, n, u = _FILETIME(), _FILETIME(), _FILETIME()
            k32.GetSystemTimes(ctypes.byref(i), ctypes.byref(n), ctypes.byref(u))
            f = lambda x: (x.haut << 32) | x.bas
            maintenant = (f(i), f(n) + f(u))
            if self._avant_cpu is not None:
                d_i, d_t = maintenant[0] - self._avant_cpu[0], maintenant[1] - self._avant_cpu[1]
                if d_t > 0:
                    self.cpu = max(0.0, min(1.0, 1 - d_i / d_t))
            self._avant_cpu = maintenant
            m = _MEMORYSTATUSEX()
            m.dwLength = ctypes.sizeof(m)
            k32.GlobalMemoryStatusEx(ctypes.byref(m))
            self.ram = m.dwMemoryLoad / 100
            self.ram_txt = f"{(m.ullTotalPhys - m.ullAvailPhys) / 2 ** 30:.1f} / {m.ullTotalPhys / 2 ** 30:.0f} Go"
        except Exception:
            pass

    def _lire_processus(self):
        """Les applis regroupées par nom (chrome.exe ×25 = une ligne), triées par mémoire."""
        coeurs = psutil.cpu_count() or 1
        groupes = {}
        moi = os.getpid()
        windir = os.environ.get("WINDIR", r"C:\Windows").lower()
        exes = getattr(self, "_exes", {})
        vus = {}
        for n, p in enumerate(psutil.process_iter(["name", "memory_info"])):
            if n % 15 == 14:
                time.sleep(0.001)                       # on laisse respirer l'interface (pas d'à-coup)
            try:
                nom = (p.info["name"] or "").lower()
                cle = (p.pid, nom)
                exe = exes.get(cle)
                if exe is None:                          # le chemin d'un processus ne change pas : lu une seule fois
                    try:
                        exe = p.exe() or ""
                    except (psutil.AccessDenied, psutil.ZombieProcess):
                        exe = ""
                vus[cle] = exe
                if p.pid in (0, 4, moi) or nom in PROTEGES or not exe or exe.lower().startswith(windir):
                    continue
                ram = p.info["memory_info"].rss if p.info["memory_info"] else 0
                cpu = p.cpu_percent(None) / coeurs
                g = groupes.setdefault(nom, {"nom": nom, "exe": exe, "pids": [], "cpu": 0.0, "ram": 0})
                g["pids"].append(p.pid)
                g["cpu"] += cpu
                g["ram"] += ram
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        self._exes = vus
        liste = sorted(groupes.values(), key=lambda g: g["ram"], reverse=True)[:12]
        for g in liste:
            if g["exe"] not in self._noms:
                try:
                    import windows_api as wa
                    self._noms[g["exe"]] = wa.description_fichier(g["exe"]) or ""
                except Exception:
                    self._noms[g["exe"]] = ""
            joli = self._noms[g["exe"]]
            g["joli"] = joli if joli and len(joli) < 40 else os.path.splitext(g["nom"])[0].capitalize()
        return liste

    # ------------------------------------------------------------------ actions
    @staticmethod
    def fermer_groupe(groupe, forcer=False):
        """Ferme toutes les fenêtres / processus d'une appli (jamais ceux de Windows)."""
        if psutil is None or groupe["nom"] in PROTEGES:
            return 0
        n = 0
        for pid in groupe["pids"]:
            try:
                p = psutil.Process(pid)
                (p.kill if forcer else p.terminate)()
                n += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return n


def debit(octets_s):
    if octets_s is None:
        return "…"
    if octets_s >= 1024 ** 2:
        return f"{octets_s / 1024 ** 2:.1f} Mo/s"
    return f"{octets_s / 1024:.0f} Ko/s"
