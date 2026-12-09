# -*- coding: utf-8 -*-
"""
restaurer_barre.py — Le bouton « panique » d'Aura.

Remet la barre des tâches Windows et la zone de travail des écrans
exactement comme avant. N'utilise PAS PySide6 : marche même si Aura est cassé.

Utilisation manuelle (dans PowerShell, depuis le dossier Aura) :
    python restaurer_barre.py

Aura s'en sert aussi tout seul :
  - à chaque fermeture, normale ou sur erreur ;
  - en mode « gardien » (--surveiller PID) : un tout petit processus séparé
    attend qu'Aura s'arrête, et si Aura meurt brutalement (plantage,
    fin de tâche...), il remet tout en place. Il ne consomme pas de CPU :
    il dort jusqu'à la fin d'Aura.
"""

import json
import os
import subprocess
import sys
import time

DOSSIER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, DOSSIER)

import windows_api as wa  # noqa: E402

FICHIER_ETAT = os.path.join(DOSSIER, "etat_sauvegarde.json")


# --------------------------------------------------------------------------
# Sauvegarde (appelée par Aura au démarrage, AVANT de toucher à quoi que ce soit)
# --------------------------------------------------------------------------
def sauvegarder_etat():
    etat = {
        "date": time.strftime("%Y-%m-%d %H:%M:%S"),
        "pid_aura": os.getpid(),
        "etat_barre": wa.etat_barre(),          # masquage auto d'origine (oui / non)
        "moniteurs": [{"ecran": list(m["ecran"]), "travail": list(m["travail"])}
                      for m in wa.lister_moniteurs()],
    }
    with open(FICHIER_ETAT, "w", encoding="utf-8") as f:
        json.dump(etat, f, indent=2)
    return etat


def etat_existe():
    return os.path.exists(FICHIER_ETAT)


# --------------------------------------------------------------------------
# Restauration
# --------------------------------------------------------------------------
def _zone_calculee(ecran, barres_rects):
    """Si on n'a pas de sauvegarde : on recalcule la zone de travail à partir de la barre."""
    g, h, d, b = ecran
    travail = [g, h, d, b]
    for (bg, bh, bd, bb) in barres_rects:
        cx, cy = (bg + bd) / 2, (bh + bb) / 2
        if not (g <= cx <= d and h <= cy <= b):
            continue  # cette barre est sur un autre écran
        largeur, hauteur = bd - bg, bb - bh
        if largeur >= hauteur:          # barre horizontale
            if cy > (h + b) / 2:
                travail[3] = min(travail[3], bh)   # en bas
            else:
                travail[1] = max(travail[1], bb)   # en haut
        else:                           # barre verticale
            if cx > (g + d) / 2:
                travail[2] = min(travail[2], bg)   # à droite
            else:
                travail[0] = max(travail[0], bd)   # à gauche
    return travail


def restaurer(verbeux=False):
    """Remet tout comme avant. On peut l'appeler 10 fois de suite sans danger."""
    def dire(msg):
        if verbeux:
            print(msg)

    # 0) Remettre la case « masquage auto » comme elle était avant Aura
    if etat_existe():
        try:
            with open(FICHIER_ETAT, encoding="utf-8") as f:
                origine = json.load(f).get("etat_barre")
            if origine is not None:
                wa.definir_etat_barre(origine)
                dire("✅ Réglage « masquage auto » de la barre remis comme avant.")
        except (OSError, ValueError):
            pass

    # 1) Réafficher les barres des tâches
    n = wa.montrer_barres()
    if n:
        dire(f"✅ {n} barre(s) des tâches réaffichée(s).")
    else:
        dire("⚠️  Aucune barre trouvée : l'Explorateur Windows semble arrêté. Je le relance...")
        subprocess.Popen(["explorer.exe"], close_fds=True)
        dire("✅ explorer.exe relancé (la barre revient dans quelques secondes).")
        _effacer_etat()
        return

    # 2) Remettre la zone de travail de chaque écran
    time.sleep(0.15)  # laisse le temps à la barre de se redessiner
    sauvegarde = None
    if etat_existe():
        try:
            with open(FICHIER_ETAT, encoding="utf-8") as f:
                sauvegarde = json.load(f)
        except (OSError, ValueError):
            sauvegarde = None

    barres_rects = [r for r in (wa.rect_fenetre(h) for h in wa.trouver_barres()) if r]
    for m in wa.lister_moniteurs():
        travail = None
        if sauvegarde:
            for s in sauvegarde.get("moniteurs", []):
                if tuple(s["ecran"]) == tuple(m["ecran"]):
                    travail = s["travail"]
                    break
        if travail is None:
            travail = _zone_calculee(m["ecran"], barres_rects)
        wa.definir_zone_travail(travail)
    dire("✅ Zone de travail des écrans remise d'origine.")
    _effacer_etat()


def _effacer_etat():
    try:
        os.remove(FICHIER_ETAT)
    except OSError:
        pass


# --------------------------------------------------------------------------
# Mode gardien
# --------------------------------------------------------------------------
def surveiller(pid):
    wa.attendre_fin_processus(pid)   # dort sans CPU jusqu'à la fin d'Aura
    time.sleep(0.3)
    # Aura efface le fichier d'état quand il se ferme proprement.
    # S'il est encore là, c'est qu'Aura est mort sans ranger : on range.
    if etat_existe():
        restaurer()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--surveiller":
        surveiller(int(sys.argv[2]))
    else:
        print("🛟 Restauration de la barre des tâches Windows...")
        restaurer(verbeux=True)
        print("C'est bon, tout est remis comme avant. 👍")
