# -*- coding: utf-8 -*-
"""
windows_api.py — Tout ce qui parle à Windows, et rien d'autre.

Ce fichier n'utilise QUE ctypes (fourni avec Python) : pas de Qt ici.
Comme ça, le script de secours restaurer_barre.py peut l'utiliser
même si PySide6 est cassé.

Ce qu'on y trouve :
  1. La barre des tâches : la trouver, la cacher, la réafficher.
  2. La « zone de travail » de chaque écran (là où les fenêtres agrandies
     ont le droit d'aller). On la modifie SANS toucher au registre :
     c'est temporaire, Windows l'oublie tout seul au redémarrage d'explorer.
  3. La liste des fenêtres ouvertes (comme Alt+Tab).
  4. Les actions sur les fenêtres : premier plan, réduire, fermer.
  5. Le lancement des applis.
  6. L'effet de flou (acrylic) derrière une fenêtre.
  7. Des petits outils : détection plein écran, instance unique,
     surveillance d'un processus, crochets d'événements Windows.

IMPORTANT : aucune fonction ici n'écrit dans le registre.
"""

import ctypes
import os
import subprocess
from ctypes import wintypes

# --------------------------------------------------------------------------
# Chargement des DLL Windows
# --------------------------------------------------------------------------
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
shell32 = ctypes.WinDLL("shell32")
version = ctypes.WinDLL("version")

LONG_PTR = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
HRESULT = ctypes.c_long

# --------------------------------------------------------------------------
# Constantes (valeurs officielles de Windows)
# --------------------------------------------------------------------------
SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOWNOACTIVATE = 4
SW_SHOW = 5
SW_MINIMIZE = 6
SW_RESTORE = 9

GWL_STYLE = -16
GWL_EXSTYLE = -20
GW_OWNER = 4
GA_ROOTOWNER = 3

WS_CHILD = 0x40000000
WS_CAPTION = 0x00C00000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000

SPI_SETWORKAREA = 0x002F
SPIF_SENDCHANGE = 0x0002          # prévient les fenêtres, mais N'ÉCRIT PAS dans le registre

MONITORINFOF_PRIMARY = 1
MONITOR_DEFAULTTONEAREST = 2

DWMWA_CLOAKED = 14
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWCP_DONOTROUND = 1
DWMWA_COLOR_NONE = 0xFFFFFFFE

WM_CLOSE = 0x0010
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
INFINITE = 0xFFFFFFFF
ERROR_ALREADY_EXISTS = 183

# Événements Windows qu'on écoute (au lieu de vérifier en boucle → 0 % CPU)
EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_SYSTEM_MINIMIZESTART = 0x0016
EVENT_SYSTEM_MINIMIZEEND = 0x0017
EVENT_OBJECT_DESTROY = 0x8001
EVENT_OBJECT_SHOW = 0x8002
EVENT_OBJECT_HIDE = 0x8003
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
OBJID_WINDOW = 0

# Accent (flou) — API non documentée mais utilisée par plein d'applis
ACCENT_DISABLED = 0
ACCENT_ENABLE_BLURBEHIND = 3
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
WCA_ACCENT_POLICY = 19

# Ces programmes recouvrent tout l'écran sans être des jeux / vidéos
PROCESSUS_PAS_PLEIN_ECRAN = {
    "screenclippinghost.exe", "snippingtool.exe", "sharex.exe", "lightshot.exe",
    "greenshot.exe", "explorer.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "lockapp.exe",
}

# Fenêtres système qu'on ne veut jamais voir dans le dock
CLASSES_IGNOREES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow",
    "TopLevelWindowForOverflowXamlIsland", "NotifyIconOverflowWindow",
}


# --------------------------------------------------------------------------
# Structures
# --------------------------------------------------------------------------
class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    def tuple(self):
        return (self.left, self.top, self.right, self.bottom)


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]


class ACCENTPOLICY(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint), ("AnimationId", ctypes.c_int)]


class WINCOMPATTRDATA(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.c_void_p),
                ("SizeOfData", ctypes.c_size_t)]


# --------------------------------------------------------------------------
# Signatures des fonctions (indispensable en 64 bits pour ne pas tronquer
# les « handles » de fenêtre)
# --------------------------------------------------------------------------
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                     ctypes.POINTER(RECT), wintypes.LPARAM)
WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                  wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
HANDLER_ROUTINE = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)


def _sig(fn, args, res):
    fn.argtypes = args
    fn.restype = res


_sig(user32.FindWindowW, [wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND)
_sig(user32.FindWindowExW, [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND)
_sig(user32.ShowWindow, [wintypes.HWND, ctypes.c_int], wintypes.BOOL)
_sig(user32.IsWindow, [wintypes.HWND], wintypes.BOOL)
_sig(user32.IsWindowVisible, [wintypes.HWND], wintypes.BOOL)
_sig(user32.IsIconic, [wintypes.HWND], wintypes.BOOL)
_sig(user32.IsZoomed, [wintypes.HWND], wintypes.BOOL)
_sig(user32.GetWindowLongPtrW, [wintypes.HWND, ctypes.c_int], LONG_PTR)
_sig(user32.SetWindowLongPtrW, [wintypes.HWND, ctypes.c_int, LONG_PTR], LONG_PTR)
_sig(user32.GetWindow, [wintypes.HWND, wintypes.UINT], wintypes.HWND)
_sig(user32.GetAncestor, [wintypes.HWND, wintypes.UINT], wintypes.HWND)
_sig(user32.GetWindowTextLengthW, [wintypes.HWND], ctypes.c_int)
_sig(user32.GetWindowTextW, [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int)
_sig(user32.GetClassNameW, [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int)
_sig(user32.GetWindowThreadProcessId, [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD)
_sig(user32.EnumWindows, [WNDENUMPROC, wintypes.LPARAM], wintypes.BOOL)
_sig(user32.EnumChildWindows, [wintypes.HWND, WNDENUMPROC, wintypes.LPARAM], wintypes.BOOL)
_sig(user32.GetForegroundWindow, [], wintypes.HWND)
_sig(user32.SetForegroundWindow, [wintypes.HWND], wintypes.BOOL)
_sig(user32.BringWindowToTop, [wintypes.HWND], wintypes.BOOL)
_sig(user32.AttachThreadInput, [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL], wintypes.BOOL)
_sig(user32.PostMessageW, [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL)
_sig(user32.GetWindowRect, [wintypes.HWND, ctypes.POINTER(RECT)], wintypes.BOOL)
_sig(user32.MonitorFromWindow, [wintypes.HWND, wintypes.DWORD], wintypes.HMONITOR)
_sig(user32.GetMonitorInfoW, [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)], wintypes.BOOL)
_sig(user32.EnumDisplayMonitors, [wintypes.HDC, ctypes.POINTER(RECT), MONITORENUMPROC, wintypes.LPARAM], wintypes.BOOL)
_sig(user32.SystemParametersInfoW, [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT], wintypes.BOOL)
_sig(user32.SetWinEventHook, [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, WINEVENTPROC,
                              wintypes.DWORD, wintypes.DWORD, wintypes.DWORD], wintypes.HANDLE)
_sig(user32.UnhookWinEvent, [wintypes.HANDLE], wintypes.BOOL)
_sig(user32.SetWindowRgn, [wintypes.HWND, wintypes.HRGN, wintypes.BOOL], ctypes.c_int)
_sig(user32.SetWindowPos, [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                           ctypes.c_int, ctypes.c_int, wintypes.UINT], wintypes.BOOL)
_sig(user32.SetWindowCompositionAttribute, [wintypes.HWND, ctypes.POINTER(WINCOMPATTRDATA)], wintypes.BOOL)
_sig(gdi32.CreateRoundRectRgn, [ctypes.c_int] * 6, wintypes.HRGN)
_sig(kernel32.OpenProcess, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE)
_sig(kernel32.QueryFullProcessImageNameW, [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                           ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL)
_sig(kernel32.CloseHandle, [wintypes.HANDLE], wintypes.BOOL)
_sig(kernel32.WaitForSingleObject, [wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD)
_sig(kernel32.CreateMutexW, [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR], wintypes.HANDLE)
_sig(kernel32.GetCurrentThreadId, [], wintypes.DWORD)
_sig(kernel32.SetConsoleCtrlHandler, [HANDLER_ROUTINE, wintypes.BOOL], wintypes.BOOL)
_sig(dwmapi.DwmGetWindowAttribute, [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD], HRESULT)
_sig(dwmapi.DwmSetWindowAttribute, [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD], HRESULT)
_sig(shell32.ShellExecuteW, [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                             wintypes.LPCWSTR, ctypes.c_int], ctypes.c_void_p)
_sig(version.GetFileVersionInfoSizeW, [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD)
_sig(version.GetFileVersionInfoW, [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p], wintypes.BOOL)
_sig(version.VerQueryValueW, [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                              ctypes.POINTER(wintypes.UINT)], wintypes.BOOL)


# ==========================================================================
# 1. BARRE DES TÂCHES
# ==========================================================================
def trouver_barres():
    """Renvoie la liste des barres des tâches (écran principal + écrans secondaires)."""
    barres = []
    principale = user32.FindWindowW("Shell_TrayWnd", None)
    if principale:
        barres.append(principale)
    h = None
    while True:
        h = user32.FindWindowExW(None, h, "Shell_SecondaryTrayWnd", None)
        if not h:
            break
        barres.append(h)
    return barres


def cacher_barres():
    """Cache toutes les barres visibles. Renvoie le nombre de barres qu'on a dû recacher."""
    n = 0
    for h in trouver_barres():
        if user32.IsWindowVisible(h):
            user32.ShowWindow(h, SW_HIDE)
            n += 1
    return n


def montrer_barres():
    """Réaffiche toutes les barres des tâches. Renvoie le nombre trouvé."""
    barres = trouver_barres()
    for h in barres:
        user32.ShowWindow(h, SW_SHOW)
    return len(barres)


# --- Masquage auto de la barre (la case « Masquer automatiquement » des Paramètres) ---
class APPBARDATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uCallbackMessage", wintypes.UINT),
                ("uEdge", wintypes.UINT), ("rc", wintypes.RECT), ("lParam", LONG_PTR)]


ABM_GETSTATE = 0x4
ABM_SETSTATE = 0xA
ABS_AUTOHIDE = 0x1
shell32.SHAppBarMessage.argtypes = [wintypes.DWORD, ctypes.POINTER(APPBARDATA)]
shell32.SHAppBarMessage.restype = ULONG_PTR


def etat_barre():
    """Renvoie l'état actuel de la barre (pour pouvoir le remettre pile pareil après)."""
    abd = APPBARDATA()
    abd.cbSize = ctypes.sizeof(APPBARDATA)
    return int(shell32.SHAppBarMessage(ABM_GETSTATE, ctypes.byref(abd)))


def definir_etat_barre(etat):
    """
    Règle la barre (ex : masquage auto). C'est EXACTEMENT ce que fait la case
    « Masquer automatiquement la barre des tâches » dans les Paramètres Windows.
    Aura remet la valeur d'origine en quittant.
    """
    abd = APPBARDATA()
    abd.cbSize = ctypes.sizeof(APPBARDATA)
    abd.hWnd = user32.FindWindowW("Shell_TrayWnd", None)
    abd.lParam = int(etat)
    shell32.SHAppBarMessage(ABM_SETSTATE, ctypes.byref(abd))


def rect_fenetre(hwnd):
    r = RECT()
    if user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return r.tuple()
    return None


# ==========================================================================
# 2. ÉCRANS ET ZONE DE TRAVAIL
#    Tous les nombres ici sont en VRAIS pixels (pas mis à l'échelle).
# ==========================================================================
def infos_moniteur(hmon):
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    return {
        "ecran": mi.rcMonitor.tuple(),
        "travail": mi.rcWork.tuple(),
        "principal": bool(mi.dwFlags & MONITORINFOF_PRIMARY),
    }


def lister_moniteurs():
    """Liste des écrans : [{'ecran': (g,h,d,b), 'travail': (g,h,d,b), 'principal': bool}, ...]"""
    resultat = []

    def _rappel(hmon, _hdc, _rect, _lp):
        info = infos_moniteur(hmon)
        if info:
            resultat.append(info)
        return True

    rappel = MONITORENUMPROC(_rappel)
    user32.EnumDisplayMonitors(None, None, rappel, 0)
    return resultat


def moniteur_de_fenetre(hwnd):
    hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    return infos_moniteur(hmon) if hmon else None


def definir_zone_travail(rect, prevenir=True):
    """
    Change la zone de travail de l'écran qui contient ce rectangle.
    Jamais de SPIF_UPDATEINIFILE : rien n'est écrit dans le registre, c'est 100 % temporaire.
    prevenir=True : on prévient toutes les fenêtres (elles se redimensionnent).
    ATTENTION : ça prévient aussi l'Explorateur, qui réaffiche alors sa barre.
    Donc on ne prévient qu'au démarrage et à la fermeture, jamais en boucle.
    """
    r = RECT(*[int(v) for v in rect])
    drapeaux = SPIF_SENDCHANGE if prevenir else 0
    return bool(user32.SystemParametersInfoW(SPI_SETWORKAREA, 0, ctypes.byref(r), drapeaux))


# ==========================================================================
# 3. LISTE DES FENÊTRES OUVERTES
# ==========================================================================
_cache_chemins = {}


def titre_fenetre(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def classe_fenetre(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def pid_fenetre(hwnd):
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def chemin_processus(pid):
    """Chemin complet de l'exe d'un processus (avec cache)."""
    if pid in _cache_chemins:
        return _cache_chemins[pid]
    chemin = ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if h:
        try:
            taille = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(taille)):
                chemin = buf.value
        finally:
            kernel32.CloseHandle(h)
    _cache_chemins[pid] = chemin
    return chemin


def est_masquee_par_dwm(hwnd):
    """Les applis Windows « modernes » ont parfois des fenêtres invisibles mais 'visibles'. On les filtre."""
    valeur = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(valeur), ctypes.sizeof(valeur))
    return valeur.value != 0


def est_fenetre_appli(hwnd):
    """Même logique qu'Alt+Tab : vraie fenêtre d'appli, visible, avec un titre."""
    if not user32.IsWindowVisible(hwnd):
        return False
    style = user32.GetWindowLongPtrW(hwnd, GWL_STYLE)
    if style & WS_CHILD:
        return False
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    proprio = user32.GetWindow(hwnd, GW_OWNER)
    if ex & WS_EX_APPWINDOW:
        pass  # forcée dans la barre des tâches → on la garde
    elif (ex & WS_EX_TOOLWINDOW) or proprio:
        return False
    if user32.GetWindowTextLengthW(hwnd) <= 0:
        return False
    if est_masquee_par_dwm(hwnd):
        return False
    return True


def _vrai_pid_appli_moderne(hwnd, pid_cadre):
    """Les applis du Store sont « hébergées » par ApplicationFrameHost.exe : on cherche la vraie."""
    trouve = []

    def _rappel(enfant, _lp):
        p = pid_fenetre(enfant)
        if p and p != pid_cadre:
            trouve.append(p)
            return False
        return True

    user32.EnumChildWindows(hwnd, WNDENUMPROC(_rappel), 0)
    return trouve[0] if trouve else pid_cadre


def lister_fenetres(pid_a_exclure=None):
    """
    Liste des fenêtres d'applis, de la plus en avant à la plus en arrière.
    Chaque élément : dict(hwnd, pid, exe, processus, titre, classe)
    """
    hwnds = []

    def _rappel(hwnd, _lp):
        hwnds.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(_rappel), 0)

    fenetres = []
    pids_vus = set()
    for hwnd in hwnds:
        try:
            if not est_fenetre_appli(hwnd):
                continue
            classe = classe_fenetre(hwnd)
            if classe in CLASSES_IGNOREES:
                continue
            pid = pid_fenetre(hwnd)
            if pid_a_exclure and pid == pid_a_exclure:
                continue
            exe = chemin_processus(pid)
            if exe.lower().endswith("applicationframehost.exe"):
                pid = _vrai_pid_appli_moderne(hwnd, pid)
                exe = chemin_processus(pid)
            if not exe:
                continue
            pids_vus.add(pid)
            fenetres.append({
                "hwnd": hwnd,
                "pid": pid,
                "exe": exe,
                "processus": os.path.basename(exe).lower(),
                "titre": titre_fenetre(hwnd),
                "classe": classe,
            })
        except OSError:
            continue

    # On vide le cache des processus disparus (les numéros de processus sont réutilisés)
    for pid in list(_cache_chemins):
        if pid not in pids_vus:
            _cache_chemins.pop(pid, None)
    return fenetres


_cache_descriptions = {}


def description_fichier(chemin):
    """Le « joli nom » d'un exe (ex : 'Google Chrome' pour chrome.exe). Renvoie '' si absent."""
    if chemin in _cache_descriptions:
        return _cache_descriptions[chemin]
    desc = ""
    try:
        taille = version.GetFileVersionInfoSizeW(chemin, None)
        if taille:
            buf = ctypes.create_string_buffer(taille)
            if version.GetFileVersionInfoW(chemin, 0, taille, buf):
                ptr = ctypes.c_void_p()
                lg = wintypes.UINT()
                if version.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(lg)) and lg.value >= 4:
                    langue, page = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_ushort * 2)).contents
                    cle = "\\StringFileInfo\\%04x%04x\\FileDescription" % (langue, page)
                    if version.VerQueryValueW(buf, cle, ctypes.byref(ptr), ctypes.byref(lg)) and lg.value:
                        desc = ctypes.wstring_at(ptr.value, lg.value).rstrip("\x00").strip()
    except OSError:
        desc = ""
    _cache_descriptions[chemin] = desc
    return desc


# ==========================================================================
# 4. ACTIONS SUR LES FENÊTRES
# ==========================================================================
def fenetre_premier_plan():
    h = user32.GetForegroundWindow()
    if not h:
        return None
    racine = user32.GetAncestor(h, GA_ROOTOWNER)
    return racine or h


def activer(hwnd):
    """Met une fenêtre au premier plan (et la restaure si elle est réduite)."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    if user32.SetForegroundWindow(hwnd):
        return True
    # Plan B : Windows refuse parfois. On s'« accroche » au fil de la fenêtre active.
    avant = user32.GetForegroundWindow()
    fil_avant = user32.GetWindowThreadProcessId(avant, None) if avant else 0
    mon_fil = kernel32.GetCurrentThreadId()
    attache = False
    if fil_avant and fil_avant != mon_fil:
        attache = bool(user32.AttachThreadInput(mon_fil, fil_avant, True))
    try:
        user32.BringWindowToTop(hwnd)
        ok = bool(user32.SetForegroundWindow(hwnd))
    finally:
        if attache:
            user32.AttachThreadInput(mon_fil, fil_avant, False)
    return ok


_sig(user32.keybd_event, [ctypes.c_ubyte, ctypes.c_ubyte, wintypes.DWORD, ULONG_PTR], None)
VK_LWIN = 0x5B
KEYEVENTF_KEYUP = 0x0002


def ouvrir_menu_demarrer():
    """Ouvre le menu Démarrer, exactement comme un appui sur la touche Windows."""
    user32.keybd_event(VK_LWIN, 0, 0, 0)
    user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)


def verrouiller():
    user32.LockWorkStation()


def redemarrer():
    subprocess.Popen(["shutdown", "/r", "/t", "0"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def eteindre():
    subprocess.Popen(["shutdown", "/s", "/t", "0"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def ouvrir_calendrier():
    """Ouvre le calendrier + notifications de Windows (comme Win+N)."""
    user32.keybd_event(VK_LWIN, 0, 0, 0)
    user32.keybd_event(0x4E, 0, 0, 0)
    user32.keybd_event(0x4E, 0, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)


def reduire(hwnd):
    user32.ShowWindow(hwnd, SW_MINIMIZE)


def fermer(hwnd):
    """Demande poliment à la fenêtre de se fermer (comme la croix)."""
    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)


def est_valide(hwnd):
    return bool(user32.IsWindow(hwnd))


# ==========================================================================
# 5. LANCEMENT D'APPLIS
# ==========================================================================
def lancer(exe, arguments=None, dossier=None):
    """Lance un programme comme un double-clic. Renvoie True si Windows a accepté."""
    params = subprocess.list2cmdline(arguments) if arguments else None
    dossier = dossier or os.path.dirname(exe) or None
    resultat = shell32.ShellExecuteW(None, "open", exe, params, dossier, SW_SHOWNORMAL)
    return (resultat or 0) > 32


# ==========================================================================
# 6. EFFET VERRE (flou derrière la fenêtre)
# ==========================================================================
def appliquer_flou(hwnd, mode="acrylic", couleur_abgr=0x10000000):
    """
    mode : 'acrylic' (flou Windows 11 le plus joli), 'flou' (flou simple), 'aucun'.
    couleur_abgr : teinte du flou au format 0xAABBGGRR (seulement pour acrylic).
    """
    etat = {"acrylic": ACCENT_ENABLE_ACRYLICBLURBEHIND,
            "flou": ACCENT_ENABLE_BLURBEHIND}.get(mode, ACCENT_DISABLED)
    accent = ACCENTPOLICY(etat, 0, couleur_abgr if etat == ACCENT_ENABLE_ACRYLICBLURBEHIND else 0, 0)
    data = WINCOMPATTRDATA(WCA_ACCENT_POLICY, ctypes.cast(ctypes.byref(accent), ctypes.c_void_p),
                           ctypes.sizeof(accent))
    try:
        return bool(user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data)))
    except OSError:
        return False


def arrondir_fenetre(hwnd, rayon_px, retrait_px=0):
    """Découpe la fenêtre en rectangle aux coins arrondis (le flou suit cette forme)."""
    r = rect_fenetre(hwnd)
    if not r:
        return
    largeur, hauteur = r[2] - r[0], r[3] - r[1]
    d = max(2, int(rayon_px * 2))
    rgn = gdi32.CreateRoundRectRgn(retrait_px, retrait_px, largeur - retrait_px + 1,
                                   hauteur - retrait_px + 1, d, d)
    # Windows devient propriétaire de la région : on ne la supprime pas nous-mêmes.
    user32.SetWindowRgn(hwnd, rgn, True)


def preparer_fenetre_flottante(hwnd):
    """Pas dans Alt+Tab, pas dans la barre, ne prend jamais le focus, pas de bordure Windows 11."""
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    ex = (ex | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex)
    coin = ctypes.c_int(DWMWCP_DONOTROUND)
    dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(coin), 4)
    bord = ctypes.c_uint(DWMWA_COLOR_NONE)
    dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_BORDER_COLOR, ctypes.byref(bord), 4)


def garder_au_dessus(hwnd):
    """Remet la fenêtre tout en haut de la pile 'toujours visible', sans l'activer."""
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


# ==========================================================================
# 7. PETITS OUTILS
# ==========================================================================
def est_plein_ecran(hwnd, ecran_cible, pid_a_exclure=None):
    """
    Vrai plein écran = la fenêtre recouvre TOUT l'écran (jeu, vidéo F11...).
    Une fenêtre simplement agrandie ne compte pas : elle s'arrête à la zone de
    travail, donc au-dessus du dock, et elle a une barre de titre.
    """
    if not hwnd:
        return False
    if classe_fenetre(hwnd) in ("Progman", "WorkerW", "Shell_TrayWnd"):
        return False
    if pid_a_exclure and pid_fenetre(hwnd) == pid_a_exclure:
        return False
    r = rect_fenetre(hwnd)
    if not r:
        return False
    g, h, d, b = ecran_cible
    if not (r[0] <= g and r[1] <= h and r[2] >= d and r[3] >= b):
        return False
    # Une fenêtre agrandie n'est JAMAIS du plein écran (même sans barre de titre, comme Discord ou Claude)
    if user32.IsZoomed(hwnd):
        return False
    # Les outils de capture d'écran recouvrent tout l'écran, mais ce n'est pas un jeu
    exe = os.path.basename(chemin_processus(pid_fenetre(hwnd))).lower()
    if exe in PROCESSUS_PAS_PLEIN_ECRAN:
        return False
    return True


def instance_unique(nom):
    """Renvoie un 'verrou' si on est le seul Aura lancé, sinon None."""
    h = kernel32.CreateMutexW(None, False, nom)
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return None
    return h


def processus_existe(pid):
    h = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not h:
        return False
    try:
        return kernel32.WaitForSingleObject(h, 0) != 0  # 0 = terminé
    finally:
        kernel32.CloseHandle(h)


def attendre_fin_processus(pid):
    """Attend (sans consommer de CPU) que le processus 'pid' se termine."""
    h = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not h:
        return
    try:
        kernel32.WaitForSingleObject(h, INFINITE)
    finally:
        kernel32.CloseHandle(h)


# --- Fermeture de la console (croix, Ctrl+C, déconnexion) -----------------
_gardes_console = []


def surveiller_console(fonction):
    """Appelle fonction(type_evenement) quand on ferme la console ou fait Ctrl+C."""
    def _gestionnaire(evenement):
        try:
            fonction(evenement)
        except Exception:
            pass
        return True

    rappel = HANDLER_ROUTINE(_gestionnaire)
    _gardes_console.append(rappel)  # garder une référence, sinon Python la supprime
    kernel32.SetConsoleCtrlHandler(rappel, True)


# --- Touche Windows → lanceur Aura -----------------------------------------
class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


LOWLEVELKEYBOARDPROC = ctypes.WINFUNCTYPE(LONG_PTR, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
_sig(user32.SetWindowsHookExW, [ctypes.c_int, LOWLEVELKEYBOARDPROC, wintypes.HINSTANCE, wintypes.DWORD], wintypes.HHOOK)
_sig(user32.CallNextHookEx, [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM], LONG_PTR)
_sig(user32.UnhookWindowsHookEx, [wintypes.HHOOK], wintypes.BOOL)
_sig(kernel32.GetModuleHandleW, [wintypes.LPCWSTR], wintypes.HMODULE)
WH_KEYBOARD_LL = 13
VK_RWIN = 0x5C
VK_MASQUE = 0xE8          # touche « fantôme » qui n'existe sur aucun clavier
LLKHF_INJECTED = 0x10


class CrochetToucheWindows:
    """
    Un appui SEUL sur la touche Windows appelle `rappel()` au lieu d'ouvrir le menu Démarrer.
    Les raccourcis (Win+D, Win+E, Win+Maj+S, Win+Tab...) marchent exactement comme avant.
    Astuce : au relâchement, on glisse une touche fantôme entre « Win appuyé » et « Win relâché ».
    Windows croit alors à un raccourci et n'ouvre pas son menu. Rien n'est modifié dans Windows.
    """

    def __init__(self, rappel, raccourcis=None, touches=None, alt_tab=None):
        self._rappel = rappel
        self._raccourcis = raccourcis or {}     # ex : {ord('A'): ouvrir_centre}  → Win+A ouvre le nôtre
        # touches seules (ex : volume +/-) : {vk: rappel} ; si le rappel renvoie True, Windows ne la voit pas.
        # Le dictionnaire peut être rempli plus tard par un autre module (c'est le même objet).
        self._touches = touches if touches is not None else {}
        self._touches_avalees = set()
        # Alt+Tab maison : {"debut": f(sens) -> bool, "suivant": f(sens), "fin": f(valider)} (rempli plus tard)
        self._alt_tab = alt_tab if alt_tab is not None else {}
        self._alt = False
        self._en_alt_tab = False
        self._win_appuye = False
        self._autre_touche = False
        self._avale = False                     # un de nos raccourcis a été avalé pendant cet appui
        self._avalees = set()                   # touches avalées dont on doit aussi avaler le « relâché »
        self._proc = LOWLEVELKEYBOARDPROC(self._recu)
        self._crochet = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0)

    def _recu(self, code, wparam, lparam):
        try:
            if code == 0:
                k = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if not (k.flags & LLKHF_INJECTED):
                    appui = wparam in (0x100, 0x104)
                    vk = k.vkCode
                    # ---- Alt+Tab maison
                    if vk in (0x12, 0xA4, 0xA5):                          # Alt
                        if appui:
                            self._alt = True
                        else:
                            self._alt = False
                            if self._en_alt_tab:
                                self._en_alt_tab = False
                                self._alt_tab["fin"](True)
                                # Sans touche fantôme, l'appli croirait à un Alt seul et ouvrirait son menu
                                user32.keybd_event(VK_MASQUE, 0, 0, 0)
                                user32.keybd_event(VK_MASQUE, 0, KEYEVENTF_KEYUP, 0)
                                user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
                                return 1
                    elif self._en_alt_tab and not (user32.GetAsyncKeyState(0x12) & 0x8000):
                        self._en_alt_tab = False                           # Alt relâché sans qu'on le voie
                        self._alt = False
                        self._alt_tab["fin"](True)
                    elif self._en_alt_tab and vk in (0x09, 0x25, 0x27, 0x26, 0x28, 0x1B, 0x0D):
                        if appui:
                            if vk == 0x1B:                                 # Échap : on annule
                                self._en_alt_tab = False
                                self._alt_tab["fin"](False)
                            elif vk == 0x0D:                               # Entrée : on valide
                                self._en_alt_tab = False
                                self._alt_tab["fin"](True)
                            else:
                                maj = user32.GetAsyncKeyState(0x10) & 0x8000
                                sens = -1 if (vk in (0x25, 0x26) or (vk == 0x09 and maj)) else 1
                                self._alt_tab["suivant"](sens)
                        return 1
                    elif (vk == 0x09 and appui and self._alt and not self._win_appuye
                          and "debut" in self._alt_tab):
                        maj = user32.GetAsyncKeyState(0x10) & 0x8000
                        if self._alt_tab["debut"](-1 if maj else 1):
                            self._en_alt_tab = True
                            return 1
                    if k.vkCode in self._touches and not self._win_appuye:
                        if appui:
                            if self._touches[k.vkCode]():
                                self._touches_avalees.add(k.vkCode)
                                return 1
                            self._touches_avalees.discard(k.vkCode)
                        elif k.vkCode in self._touches_avalees:
                            self._touches_avalees.discard(k.vkCode)
                            return 1
                    elif k.vkCode in (VK_LWIN, VK_RWIN):
                        if appui:
                            if not self._win_appuye:
                                self._win_appuye = True
                                self._autre_touche = False
                                self._avale = False
                        else:
                            seul = self._win_appuye and not self._autre_touche
                            avale = self._avale
                            self._win_appuye = False
                            self._avale = False
                            if avale and not seul:
                                # Windows n'a pas vu la lettre (on l'a gardée pour nous) :
                                # sans touche fantôme, il croirait à un appui seul et ouvrirait son menu.
                                user32.keybd_event(VK_MASQUE, 0, 0, 0)
                                user32.keybd_event(VK_MASQUE, 0, KEYEVENTF_KEYUP, 0)
                                user32.keybd_event(k.vkCode, 0, KEYEVENTF_KEYUP, 0)
                                return 1
                            if seul:
                                user32.keybd_event(VK_MASQUE, 0, 0, 0)
                                user32.keybd_event(VK_MASQUE, 0, KEYEVENTF_KEYUP, 0)
                                user32.keybd_event(k.vkCode, 0, KEYEVENTF_KEYUP, 0)
                                self._rappel()
                                return 1           # on avale le vrai « Win relâché »
                    elif appui and self._win_appuye:
                        self._autre_touche = True
                        rappel = self._raccourcis.get(k.vkCode)
                        if rappel is not None and rappel() is not False:     # False = « pas pour moi » (ex. Win+R sans Maj)
                            self._avale = True
                            self._avalees.add(k.vkCode)
                            return 1               # Windows ne voit pas ce raccourci
                    elif not appui and k.vkCode in self._avalees:
                        self._avalees.discard(k.vkCode)
                        return 1
        except Exception:
            pass
        return user32.CallNextHookEx(self._crochet, code, wparam, lparam)

    def arreter(self):
        if self._crochet:
            user32.UnhookWindowsHookEx(self._crochet)
            self._crochet = None


# --- Lancement au démarrage de Windows (raccourci dans le dossier Démarrage) ---
def regler_demarrage_auto(actif, script, dossier):
    """
    Ajoute (ou retire) un raccourci « Aura » dans le dossier Démarrage de Windows.
    C'est un simple fichier, comme si tu glissais un raccourci dans shell:startup.
    """
    lnk = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup", "Aura.lnk")
    if not actif:
        try:
            os.remove(lnk)
        except OSError:
            pass
        return
    import sys
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.isfile(pythonw):
        pythonw = sys.executable
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
          f"$s.TargetPath='{pythonw}';$s.Arguments='\"{script}\"';$s.WorkingDirectory='{dossier}';"
          f"$s.Description='Aura';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   capture_output=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# --- Crochets d'événements Windows ------------------------------------------
class CrochetsEvenements:
    """
    Windows nous prévient tout seul quand une fenêtre s'ouvre, se ferme,
    change de premier plan... Donc pas besoin de vérifier en boucle.
    `rappel(evenement, hwnd)` n'est appelé que pour des fenêtres (pas pour
    les petits éléments internes), pour rester léger.
    """

    PLAGES = [
        (EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND),
        (EVENT_SYSTEM_MINIMIZESTART, EVENT_SYSTEM_MINIMIZEEND),
        (EVENT_OBJECT_DESTROY, EVENT_OBJECT_HIDE),
    ]

    def __init__(self, rappel):
        self._rappel_utilisateur = rappel
        self._rappel = WINEVENTPROC(self._recu)
        self._crochets = []
        for debut, fin in self.PLAGES:
            h = user32.SetWinEventHook(debut, fin, None, self._rappel, 0, 0,
                                       WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS)
            if h:
                self._crochets.append(h)

    def _recu(self, _hook, evenement, hwnd, id_objet, id_enfant, _fil, _temps):
        if id_objet != OBJID_WINDOW or id_enfant != 0 or not hwnd:
            return
        try:
            self._rappel_utilisateur(evenement, hwnd)
        except Exception:
            pass

    def arreter(self):
        for h in self._crochets:
            user32.UnhookWinEvent(h)
        self._crochets = []


# ==========================================================================
# 8. SON : volume du PC et type de sortie (casque / haut-parleurs)
#    On parle directement au « mélangeur » de Windows (Core Audio, via COM).
#    Lecture et réglage du volume seulement : rien n'est enregistré nulle part.
# ==========================================================================
ole32 = ctypes.WinDLL("ole32")
ole32.CoCreateInstance.restype = ctypes.HRESULT        # une erreur devient une exception Python


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, texte):
        import uuid
        u = uuid.UUID(texte)
        super().__init__(u.time_low, u.time_mid, u.time_hi_version,
                         (ctypes.c_ubyte * 8)(*u.bytes[8:]))


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort), ("val", ctypes.c_void_p), ("val2", ctypes.c_void_p)]


_CLSID_MMDeviceEnumerator = GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_IMMDeviceEnumerator = GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_IAudioEndpointVolume = GUID("5CDF2C82-841E-4546-9722-0CF74078229A")
_PKEY_NomAppareil = PROPERTYKEY(GUID("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)
_PKEY_FormeAppareil = PROPERTYKEY(GUID("1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E"), 0)
_CLSCTX_ALL = 0x17


def _methode(objet, index, *types):
    """Appelle la méthode n° `index` d'un objet COM (c'est comme ça que COM marche en dessous)."""
    vtable = ctypes.cast(objet, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)
    fonction = proto(vtable[index])
    return lambda *args: fonction(objet, *args)


def _liberer(objet):
    if objet:
        vtable = ctypes.cast(objet, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])(objet)


class VolumeWindows:
    """
    Lit / règle le volume de la sortie son par défaut.
    S'adapte tout seul si tu changes de sortie (casque ↔ haut-parleurs).
    À utiliser depuis le fil principal (celui de Qt).
    """

    def __init__(self):
        ole32.CoInitializeEx(None, 0x2)            # déjà fait par Qt en général : sans effet
        self._enum = ctypes.c_void_p()
        ole32.CoCreateInstance(ctypes.byref(_CLSID_MMDeviceEnumerator), None, _CLSCTX_ALL,
                               ctypes.byref(_IID_IMMDeviceEnumerator), ctypes.byref(self._enum))
        self._id = None
        self._volume = ctypes.c_void_p()
        self.nom = ""
        self.casque = False

    def _sortie_actuelle(self):
        """Récupère la sortie par défaut ; ne refait le travail que si elle a changé."""
        appareil = ctypes.c_void_p()
        _methode(self._enum, 4, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
            0, 1, ctypes.byref(appareil))            # eRender, eMultimedia
        try:
            texte = ctypes.c_wchar_p()
            _methode(appareil, 5, ctypes.POINTER(ctypes.c_wchar_p))(ctypes.byref(texte))
            ident = texte.value
            ole32.CoTaskMemFree(texte)
            if ident == self._id and self._volume:
                return
            _liberer(self._volume)
            self._volume = ctypes.c_void_p()
            _methode(appareil, 3, ctypes.POINTER(GUID), wintypes.DWORD, ctypes.c_void_p,
                     ctypes.POINTER(ctypes.c_void_p))(
                ctypes.byref(_IID_IAudioEndpointVolume), _CLSCTX_ALL, None, ctypes.byref(self._volume))
            self._id = ident
            self.nom, self.casque = "", False
            magasin = ctypes.c_void_p()
            _methode(appareil, 4, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))(0, ctypes.byref(magasin))
            try:
                lire = _methode(magasin, 5, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))
                pv = PROPVARIANT()
                lire(ctypes.byref(_PKEY_NomAppareil), ctypes.byref(pv))
                if pv.vt == 31 and pv.val:                       # texte
                    self.nom = ctypes.wstring_at(pv.val)
                ole32.PropVariantClear(ctypes.byref(pv))
                pv = PROPVARIANT()
                lire(ctypes.byref(_PKEY_FormeAppareil), ctypes.byref(pv))
                if pv.vt == 19:                                  # nombre
                    forme = (pv.val or 0) & 0xFFFFFFFF
                    self.casque = forme in (3, 5)                # 3 = écouteurs, 5 = casque micro
                ole32.PropVariantClear(ctypes.byref(pv))
            finally:
                _liberer(magasin)
        finally:
            _liberer(appareil)

    def lire(self):
        """Renvoie (volume 0..1, muet, nom de la sortie, casque ?) ou None si pas de son."""
        try:
            self._sortie_actuelle()
            niveau = ctypes.c_float()
            _methode(self._volume, 9, ctypes.POINTER(ctypes.c_float))(ctypes.byref(niveau))
            muet = wintypes.BOOL()
            _methode(self._volume, 15, ctypes.POINTER(wintypes.BOOL))(ctypes.byref(muet))
            return float(niveau.value), bool(muet.value), self.nom, self.casque
        except OSError:
            self._id = None
            return None

    def regler(self, niveau):
        try:
            self._sortie_actuelle()
            _methode(self._volume, 7, ctypes.c_float, ctypes.c_void_p)(max(0.0, min(1.0, niveau)), None)
            if niveau > 0:
                _methode(self._volume, 14, wintypes.BOOL, ctypes.c_void_p)(False, None)
        except OSError:
            self._id = None

    def couper(self, muet):
        try:
            self._sortie_actuelle()
            _methode(self._volume, 14, wintypes.BOOL, ctypes.c_void_p)(bool(muet), None)
        except OSError:
            self._id = None


_IID_IAudioSessionManager2 = GUID("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
_IID_IAudioSessionControl2 = GUID("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
_IID_ISimpleAudioVolume = GUID("87CE5498-68D6-44E5-9215-6DA47EF883D8")


def _demander(objet, iid):
    """QueryInterface : « est-ce que tu sais aussi faire ça ? » → nouvel objet COM (ou None)."""
    sortie = ctypes.c_void_p()
    try:
        _methode(objet, 0, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(iid), ctypes.byref(sortie))
    except OSError:
        return None
    return sortie if sortie else None


def _cle_appli(texte):
    """« C:\\…\\Spotify.exe » ou « MSEdge » ou « Spotify.exe » → « spotify » / « msedge »."""
    t = (texte or "").lower().replace("/", "\\").rsplit("\\", 1)[-1].rsplit("!", 1)[0]
    return t[:-4] if t.endswith(".exe") else t


class VolumeAppli:
    """
    Le volume d'UNE appli (comme dans le « mélangeur de volume » de Windows) :
    on cherche les sessions son de l'appli qui joue la musique (Edge, Spotify…)
    et on règle seulement elles. Le volume général du PC ne bouge pas.
    """

    def __init__(self, volume_windows):
        self._vw = volume_windows
        self.vus = []            # pour le journal : les applis qui ont une session son

    def _volumes(self, appli):
        """Liste des (ISimpleAudioVolume, active?) des sessions de cette appli. À libérer après."""
        cle = _cle_appli(appli)
        if len(cle) < 3:
            return []
        trouves = []
        self.vus = []
        # Toutes les sorties son actives (casque, haut-parleurs, sorties virtuelles…) :
        # une appli peut jouer sur une autre sortie que celle par défaut.
        collection = ctypes.c_void_p()
        _methode(self._vw._enum, 3, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))(
            0, 1, ctypes.byref(collection))          # eRender, DEVICE_STATE_ACTIVE
        try:
            nb = ctypes.c_uint()
            _methode(collection, 3, ctypes.POINTER(ctypes.c_uint))(ctypes.byref(nb))
            for k in range(nb.value):
                appareil = ctypes.c_void_p()
                try:
                    _methode(collection, 4, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))(k, ctypes.byref(appareil))
                    self._sessions_de(appareil, cle, trouves)
                except OSError:
                    pass
                finally:
                    _liberer(appareil)
        finally:
            _liberer(collection)
        trouves.sort(key=lambda v: not v[1])          # les sessions qui jouent en premier
        return trouves

    def _sessions_de(self, appareil, cle, trouves):
        gest = ctypes.c_void_p()
        enum = ctypes.c_void_p()
        try:
            _methode(appareil, 3, ctypes.POINTER(GUID), wintypes.DWORD, ctypes.c_void_p,
                     ctypes.POINTER(ctypes.c_void_p))(
                ctypes.byref(_IID_IAudioSessionManager2), _CLSCTX_ALL, None, ctypes.byref(gest))
            _methode(gest, 5, ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(enum))
            nombre = ctypes.c_int()
            _methode(enum, 3, ctypes.POINTER(ctypes.c_int))(ctypes.byref(nombre))
            for i in range(nombre.value):
                ctrl = ctypes.c_void_p()
                _methode(enum, 4, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(i, ctypes.byref(ctrl))
                ctrl2 = _demander(ctrl, _IID_IAudioSessionControl2)
                try:
                    if ctrl2 is None:
                        continue
                    pid = wintypes.DWORD()
                    try:
                        _methode(ctrl2, 14, ctypes.POINTER(wintypes.DWORD))(ctypes.byref(pid))
                    except OSError:
                        continue
                    if not pid.value:
                        continue
                    chemin = chemin_processus(pid.value) or ""
                    nom = _cle_appli(chemin)
                    self.vus.append(nom or f"pid {pid.value}")
                    if cle is not None and (not nom or not (nom == cle or (len(nom) >= 4 and (nom in cle or cle in nom)))):
                        continue
                    if cle is None and not nom:
                        continue
                    etat = ctypes.c_int()
                    _methode(ctrl2, 3, ctypes.POINTER(ctypes.c_int))(ctypes.byref(etat))
                    if etat.value == 2:                     # session expirée (appli fermée)
                        continue
                    vol = _demander(ctrl2, _IID_ISimpleAudioVolume)
                    if vol is not None:
                        trouves.append((vol, etat.value == 1) if cle is not None else (vol, etat.value == 1, nom, chemin))
                finally:
                    _liberer(ctrl2)
                    _liberer(ctrl)
        finally:
            _liberer(enum)
            _liberer(gest)

    def lister(self):
        """Le mixeur : [{cle, chemin, volume, muet, active}] pour chaque appli qui a du son (toutes sorties)."""
        trouves = []
        collection = ctypes.c_void_p()
        try:
            _methode(self._vw._enum, 3, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))(
                0, 1, ctypes.byref(collection))
            nb = ctypes.c_uint()
            _methode(collection, 3, ctypes.POINTER(ctypes.c_uint))(ctypes.byref(nb))
            for k in range(nb.value):
                appareil = ctypes.c_void_p()
                try:
                    _methode(collection, 4, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))(k, ctypes.byref(appareil))
                    self._sessions_de(appareil, None, trouves)
                except OSError:
                    pass
                finally:
                    _liberer(appareil)
        except OSError:
            pass
        finally:
            _liberer(collection)
        applis = {}
        for vol, active, nom, chemin in trouves:
            try:
                niveau = ctypes.c_float()
                muet = wintypes.BOOL()
                _methode(vol, 4, ctypes.POINTER(ctypes.c_float))(ctypes.byref(niveau))
                _methode(vol, 6, ctypes.POINTER(wintypes.BOOL))(ctypes.byref(muet))
                a = applis.get(nom)
                if a is None:
                    applis[nom] = {"cle": nom, "chemin": chemin, "volume": float(niveau.value),
                                   "muet": bool(muet.value), "active": active}
                elif active and not a["active"]:
                    a.update(volume=float(niveau.value), muet=bool(muet.value), active=True)
            except OSError:
                pass
            finally:
                _liberer(vol)
        return sorted(applis.values(), key=lambda a: (not a["active"], a["cle"]))

    def lire(self, appli):
        """(volume 0..1, muet) de l'appli, ou None si elle n'a pas de son en cours."""
        try:
            vols = self._volumes(appli)
        except OSError:
            return None
        try:
            if not vols:
                return None
            niveau = ctypes.c_float()
            muet = wintypes.BOOL()
            _methode(vols[0][0], 4, ctypes.POINTER(ctypes.c_float))(ctypes.byref(niveau))
            _methode(vols[0][0], 6, ctypes.POINTER(wintypes.BOOL))(ctypes.byref(muet))
            return float(niveau.value), bool(muet.value)
        except OSError:
            return None
        finally:
            for v, _a in vols:
                _liberer(v)

    def regler(self, appli, niveau=None, muet=None):
        """Change le volume (0..1) et/ou le muet de toutes les sessions son de l'appli."""
        try:
            vols = self._volumes(appli)
        except OSError:
            return False
        try:
            for v, _a in vols:
                if niveau is not None:
                    _methode(v, 3, ctypes.c_float, ctypes.c_void_p)(max(0.0, min(1.0, niveau)), None)
                    if niveau > 0 and muet is None:
                        _methode(v, 5, wintypes.BOOL, ctypes.c_void_p)(False, None)
                if muet is not None:
                    _methode(v, 5, wintypes.BOOL, ctypes.c_void_p)(bool(muet), None)
            return bool(vols)
        except OSError:
            return False
        finally:
            for v, _a in vols:
                _liberer(v)


# ==========================================================================
# 9. PETITS RACCOURCIS WINDOWS et titres des fenêtres cachées
# ==========================================================================
def raccourci_windows(touche):
    """Simule Win + touche (ex : 'A' = réglages rapides : son, Wi-Fi, Bluetooth...)."""
    vk = ord(touche.upper())
    user32.keybd_event(VK_LWIN, 0, 0, 0)
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)


_cache_pid_processus = {}


def titres_par_processus(processus, motif):
    """
    Titres des fenêtres (même cachées, ex : Discord réduit près de l'horloge) qui
    correspondent à `motif` (expression régulière), rangés par nom de processus.
    On ne cherche le processus que pour les titres qui collent : c'est très léger.
    """
    resultats = {}
    trouves = []

    def _rappel(hwnd, _lp):
        n = user32.GetWindowTextLengthW(hwnd)
        if 0 < n < 400:
            titre = titre_fenetre(hwnd)
            if motif.search(titre):
                trouves.append((hwnd, titre))
        return True

    user32.EnumWindows(WNDENUMPROC(_rappel), 0)
    for hwnd, titre in trouves:
        pid = pid_fenetre(hwnd)
        nom = _cache_pid_processus.get(pid)
        if nom is None:
            nom = os.path.basename(chemin_processus(pid)).lower()
            _cache_pid_processus[pid] = nom
        if nom in processus:
            resultats.setdefault(nom, []).append(titre)
    if len(_cache_pid_processus) > 500:
        _cache_pid_processus.clear()
    return resultats


# ==========================================================================
# 10. MICRO ET CAMÉRA : quelle appli les utilise en ce moment ?
#     Windows le note lui-même (c'est ce qui affiche l'icône micro de la barre).
#     On LIT seulement ces infos, rien n'est modifié. Un fil attend que Windows
#     signale un changement : aucune vérification en boucle.
# ==========================================================================
advapi32 = ctypes.WinDLL("advapi32")
_sig(advapi32.RegNotifyChangeKeyValue, [wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD, wintypes.HANDLE, wintypes.BOOL],
     wintypes.LONG)
_sig(kernel32.CreateEventW, [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR], wintypes.HANDLE)

_CLE_CONSENTEMENT = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"


def _joli_nom_appli(cle):
    """« C:#Program Files#Discord#Discord.exe » → « Discord » ; « Microsoft.WindowsCamera_8wek… » → « WindowsCamera »."""
    if "#" in cle:
        base = cle.rsplit("#", 1)[-1]
        base = base[:-4] if base.lower().endswith(".exe") else base
        return base[:1].upper() + base[1:]
    base = cle.split("_", 1)[0]
    return base.rsplit(".", 1)[-1] or base


def appareils_utilises(ignorer=()):
    """{'micro': ['Discord', …], 'camera': [...]} : les applis qui utilisent le micro / la webcam MAINTENANT."""
    import winreg
    resultat = {"micro": [], "camera": []}
    for type_, sous in (("micro", "microphone"), ("camera", "webcam")):
        noms = []
        try:
            racine = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _CLE_CONSENTEMENT + "\\" + sous)
        except OSError:
            continue

        def parcourir(cle, chemin):
            i = 0
            while True:
                try:
                    nom = winreg.EnumKey(cle, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(cle, nom) as sc:
                        if nom == "NonPackaged":
                            parcourir(sc, nom)
                            continue
                        try:
                            arret, _t = winreg.QueryValueEx(sc, "LastUsedTimeStop")
                            debut, _t = winreg.QueryValueEx(sc, "LastUsedTimeStart")
                        except OSError:
                            continue
                        if arret == 0 and debut:
                            joli = _joli_nom_appli(nom)
                            if joli.lower() not in ignorer and joli not in noms:
                                noms.append(joli)
                except OSError:
                    pass

        with racine:
            parcourir(racine, "")
        resultat[type_] = noms
    return resultat


class GuetteurMicroCamera:
    """Appelle rappel(dict) (depuis un fil à part !) chaque fois que l'usage du micro / de la webcam change."""

    def __init__(self, rappel, ignorer=("python", "pythonw")):
        import threading
        self._rappel = rappel
        self._ignorer = tuple(ignorer)
        self._stop = False
        self._dernier = None
        self._fil = threading.Thread(target=self._boucle, name="aura-micro-camera", daemon=True)
        self._fil.start()

    def _boucle(self):
        import winreg
        try:
            cle = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _CLE_CONSENTEMENT, 0, winreg.KEY_NOTIFY | winreg.KEY_READ)
        except OSError:
            return
        evenement = kernel32.CreateEventW(None, False, False, None)
        try:
            while not self._stop:
                # on demande à Windows de nous réveiller au prochain changement (dans toute la branche)
                advapi32.RegNotifyChangeKeyValue(int(cle), True, 0x4 | 0x1, evenement, True)
                self._verifier()
                while not self._stop and kernel32.WaitForSingleObject(evenement, 3000) != 0:
                    pass
        finally:
            kernel32.CloseHandle(evenement)
            cle.Close()

    def _verifier(self):
        try:
            etat = appareils_utilises(self._ignorer)
        except Exception:
            return
        if etat != self._dernier:
            self._dernier = etat
            self._rappel(etat)

    def arreter(self):
        self._stop = True



# ==========================================================================
# 11. VIGNETTES EN DIRECT (comme Alt+Tab) : Windows dessine lui-même l'aperçu
#     d'une fenêtre dans la nôtre. Ça ne coûte rien à Aura, et rien quand c'est caché.
# ==========================================================================
class _DWM_THUMBNAIL_PROPERTIES(ctypes.Structure):
    _fields_ = [("dwFlags", wintypes.DWORD), ("rcDestination", RECT), ("rcSource", RECT),
                ("opacity", ctypes.c_ubyte), ("fVisible", wintypes.BOOL), ("fSourceClientAreaOnly", wintypes.BOOL)]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


_sig(dwmapi.DwmRegisterThumbnail, [wintypes.HWND, wintypes.HWND, ctypes.POINTER(ctypes.c_void_p)], HRESULT)
_sig(dwmapi.DwmUnregisterThumbnail, [ctypes.c_void_p], HRESULT)
_sig(dwmapi.DwmUpdateThumbnailProperties, [ctypes.c_void_p, ctypes.POINTER(_DWM_THUMBNAIL_PROPERTIES)], HRESULT)
_sig(dwmapi.DwmQueryThumbnailSourceSize, [ctypes.c_void_p, ctypes.POINTER(_SIZE)], HRESULT)


def creer_vignette(dest, source):
    """Relie l'aperçu de la fenêtre `source` à notre fenêtre `dest`. Renvoie un identifiant (ou None)."""
    h = ctypes.c_void_p()
    try:
        if dwmapi.DwmRegisterThumbnail(dest, source, ctypes.byref(h)) != 0 or not h.value:
            return None
    except OSError:
        return None
    return h.value


def taille_vignette(ident):
    t = _SIZE()
    try:
        if dwmapi.DwmQueryThumbnailSourceSize(ctypes.c_void_p(ident), ctypes.byref(t)) == 0:
            return t.cx, t.cy
    except OSError:
        pass
    return None


def placer_vignette(ident, x, y, w, h, opacite=255):
    """Position en VRAIS pixels dans notre fenêtre."""
    pr = _DWM_THUMBNAIL_PROPERTIES()
    pr.dwFlags = 0x1 | 0x4 | 0x8 | 0x10          # destination, opacité, visible, zone client seulement
    pr.rcDestination = RECT(int(x), int(y), int(x + w), int(y + h))
    pr.opacity = int(opacite)
    pr.fVisible = True
    pr.fSourceClientAreaOnly = False
    try:
        dwmapi.DwmUpdateThumbnailProperties(ctypes.c_void_p(ident), ctypes.byref(pr))
    except OSError:
        pass


def retirer_vignette(ident):
    try:
        dwmapi.DwmUnregisterThumbnail(ctypes.c_void_p(ident))
    except OSError:
        pass


def est_reduite(hwnd):
    return bool(user32.IsIconic(hwnd))


# ==========================================================================
# 12. FENÊTRES AIMANTÉES : déplacer / redimensionner une fenêtre proprement.
#     Tout en VRAIS pixels. Windows ajoute une bordure invisible (~7 px) autour
#     des fenêtres : on la compense pour que ce qu'on VOIT tombe pile au bon endroit.
# ==========================================================================
EVENT_SYSTEM_MOVESIZESTART = 0x000A
EVENT_SYSTEM_MOVESIZEEND = 0x000B
DWMWA_EXTENDED_FRAME_BOUNDS = 9
SW_MAXIMIZE = 3


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def position_souris():
    pt = _POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def bouton_gauche_enfonce():
    return bool(user32.GetAsyncKeyState(0x01) & 0x8000)


def touche_enfoncee(vk):
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint32)]


def dernier_appui():
    """Le « tic » Windows de la dernière touche / du dernier mouvement de souris (n'importe quelle appli)."""
    info = _LASTINPUTINFO(ctypes.sizeof(_LASTINPUTINFO), 0)
    if user32.GetLastInputInfo(ctypes.byref(info)):
        return info.dwTime
    return None


class _CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("flags", ctypes.c_uint), ("hCursor", ctypes.c_void_p),
                ("ptScreenPos", _POINT)]


def curseur_visible():
    """False quand un jeu cache la souris (en pleine partie : viseur au centre, pas de flèche)."""
    info = _CURSORINFO()
    info.cbSize = ctypes.sizeof(_CURSORINFO)
    if not user32.GetCursorInfo(ctypes.byref(info)):
        return True
    return bool(info.flags & 0x1)                 # CURSOR_SHOWING


def traverser_souris(hwnd, oui):
    """oui = la fenêtre laisse passer TOUS les clics / survols (comme si elle n'était pas là)."""
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    nouveau = (ex | 0x20 | 0x80000) if oui else (ex & ~0x20)      # WS_EX_TRANSPARENT (+ WS_EX_LAYERED)
    if nouveau != ex:
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, nouveau)


class _MEMSTATEX(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64)]


def ram_totale_go():
    m = _MEMSTATEX()
    m.dwLength = ctypes.sizeof(m)
    if kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return m.ullTotalPhys / 2 ** 30
    return 16.0


def secondes_inactif():
    """Depuis combien de secondes personne n'a touché ni clavier ni souris."""
    t = dernier_appui()
    if t is None:
        return 0.0
    return ((kernel32.GetTickCount() - t) & 0xFFFFFFFF) / 1000.0


def cadre_visible(hwnd):
    """Le rectangle qu'on voit vraiment (sans la bordure invisible)."""
    r = RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) == 0:
        return r.tuple()
    return rect_fenetre(hwnd)


def est_agrandie(hwnd):
    return bool(user32.IsZoomed(hwnd))


def agrandir(hwnd):
    user32.ShowWindow(hwnd, SW_MAXIMIZE)


def restaurer(hwnd):
    user32.ShowWindow(hwnd, SW_RESTORE)


def placer_fenetre(hwnd, g, h, d, b):
    """Place la partie VISIBLE de la fenêtre dans le rectangle (g, h, d, b)."""
    if user32.IsZoomed(hwnd) or user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    exterieur = rect_fenetre(hwnd)
    visible = cadre_visible(hwnd)
    if not exterieur or not visible:
        return
    dg, dh = visible[0] - exterieur[0], visible[1] - exterieur[1]
    dd, db = exterieur[2] - visible[2], exterieur[3] - visible[3]
    user32.SetWindowPos(hwnd, None, int(g - dg), int(h - dh), int(d - g + dg + dd), int(b - h + dh + db),
                        0x0004 | SWP_NOACTIVATE)                # SWP_NOZORDER


def poser_sous(fenetre, sous, g, h, d, b):
    """Place notre fenêtre `fenetre` juste SOUS la fenêtre `sous` (l'aperçu reste derrière celle qu'on tire)."""
    user32.SetWindowPos(fenetre, sous, int(g), int(h), int(d - g), int(b - h), SWP_NOACTIVATE | 0x0040)   # SHOWWINDOW


def dpi_fenetre(hwnd):
    try:
        return user32.GetDpiForWindow(hwnd) or 96
    except (AttributeError, OSError):
        return 96


class CrochetDeplacement:
    """Prévient quand l'utilisateur commence / finit de tirer une fenêtre (rappel(debut: bool, hwnd))."""

    def __init__(self, rappel):
        self._rappel_utilisateur = rappel
        self._rappel = WINEVENTPROC(self._recu)
        self._h = user32.SetWinEventHook(EVENT_SYSTEM_MOVESIZESTART, EVENT_SYSTEM_MOVESIZEEND, None, self._rappel,
                                         0, 0, WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS)

    def _recu(self, _hook, evenement, hwnd, id_objet, id_enfant, _fil, _temps):
        if id_objet != OBJID_WINDOW or id_enfant != 0 or not hwnd:
            return
        try:
            self._rappel_utilisateur(evenement == EVENT_SYSTEM_MOVESIZESTART, hwnd)
        except Exception:
            pass

    def arreter(self):
        if self._h:
            user32.UnhookWinEvent(self._h)
            self._h = None


# ---------------------------------------------------------------------------- glisser-déposer quand Aura est admin
# Windows interdit à l'Explorateur (non admin) de « lâcher » un fichier sur une fenêtre admin via OLE.
# Le vieux système WM_DROPFILES, lui, peut être autorisé fenêtre par fenêtre (ChangeWindowMessageFilterEx).
WM_DROPFILES = 0x0233
_WM_COPYDATA = 0x004A
_WM_COPYGLOBALDATA = 0x0049


def est_admin():
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def autoriser_depot_admin(hwnd):
    """Bascule la fenêtre sur WM_DROPFILES et laisse passer ces messages malgré la différence de droits."""
    try:
        ctypes.windll.ole32.RevokeDragDrop(wintypes.HWND(hwnd))
        shell32.DragAcceptFiles(wintypes.HWND(hwnd), True)
        filtre = user32.ChangeWindowMessageFilterEx
        filtre.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.DWORD, ctypes.c_void_p]
        ok = all(filtre(hwnd, m, 1, None) for m in (WM_DROPFILES, _WM_COPYDATA, _WM_COPYGLOBALDATA))
        return ok
    except Exception:
        return False


def fichiers_deposes(hdrop):
    """Lit les chemins d'un WM_DROPFILES puis libère la poignée."""
    chemins = []
    try:
        q = shell32.DragQueryFileW
        q.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        q.restype = wintypes.UINT
        n = q(hdrop, 0xFFFFFFFF, None, 0)
        for i in range(n):
            taille = q(hdrop, i, None, 0) + 1
            buf = ctypes.create_unicode_buffer(taille)
            q(hdrop, i, buf, taille)
            chemins.append(buf.value)
    finally:
        shell32.DragFinish.argtypes = [ctypes.c_void_p]
        shell32.DragFinish(hdrop)
    return chemins


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
                ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt", wintypes.POINT)]


def niveau_integrite(pid=None):
    """Niveau de droits d'un processus : 'moyen' (normal), 'élevé' (admin), etc. Pour le journal."""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        h = k32.GetCurrentProcess() if pid is None else k32.OpenProcess(0x1000, False, pid)
        if not h:
            return "?"
        jeton = wintypes.HANDLE()
        adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        if not adv.OpenProcessToken(h, 0x0008, ctypes.byref(jeton)):
            return "?"
        buf = ctypes.create_string_buffer(256)
        n = wintypes.DWORD()
        adv.GetTokenInformation(jeton, 25, buf, 256, ctypes.byref(n))
        psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        adv.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        adv.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
        nb = adv.GetSidSubAuthorityCount(ctypes.c_void_p(psid))[0]
        rid = adv.GetSidSubAuthority(ctypes.c_void_p(psid), nb - 1)[0]
        k32.CloseHandle(jeton)
        return {0x2000: "moyen (normal)", 0x3000: "élevé (admin)", 0x4000: "système", 0x1000: "bas"}.get(rid, hex(rid))
    except Exception as e:
        return f"? ({e})"


def pid_explorateur():
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(user32.GetShellWindow(), ctypes.byref(pid))
    return pid.value


def fenetre_sous_souris():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    h = user32.WindowFromPoint(pt) or 0
    racine = user32.GetAncestor(h, 2) if h else 0
    return pt.x, pt.y, int(racine or 0)
