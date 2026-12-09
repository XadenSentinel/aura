# -*- coding: utf-8 -*-
"""
theme.py — Les couleurs d'Aura selon la matière choisie (réglage "theme" : "noir" ou "blanc").

Partout dans Aura, au lieu d'écrire « blanc transparent » en dur, on demande :
  encre(a)     → la couleur du texte et des traits (blanc sur marbre noir, presque noir sur marbre blanc)
  fond()       → la couleur pleine sous le marbre
  voile(a)     → pour assombrir/éclaircir une zone (ombre douce)
  reflet(a)    → le reflet du verre (toujours blanc)
  contraire(a) → l'inverse de l'encre (texte posé sur un bouton « plein »)
Le thème est choisi une fois au démarrage (changer = redémarrer Aura).
"""
import os

from PySide6.QtGui import QColor

ACTUEL = "blanc" if os.environ.get("AURA_THEME") == "blanc" else "noir"   # (variable = aperçus de test)
DOSSIER = os.path.dirname(os.path.abspath(__file__))


def appliquer(nom):
    global ACTUEL
    ACTUEL = "blanc" if str(nom).lower() == "blanc" else "noir"


def clair():
    return ACTUEL == "blanc"


def _a(a):
    return max(0, min(255, int(a)))


def encre(a=240):
    if clair():
        # sur fond clair, les traits très légers doivent être un peu plus marqués pour se voir
        return QColor(22, 22, 26, _a(a * 1.15 if a < 120 else a))
    return QColor(255, 255, 255, _a(a))


def encre_douce(a=240):
    """Le blanc cassé des textes (245, 245, 247) ou son équivalent sombre."""
    if clair():
        return QColor(28, 28, 32, _a(a))
    return QColor(245, 245, 247, _a(a))


def gris(a=150):
    if clair():
        return QColor(60, 60, 68, _a(a * 1.1))
    return QColor(220, 220, 228, _a(a))


def fond(a=255):
    return QColor(232, 232, 235, _a(a)) if clair() else QColor(8, 8, 10, _a(a))


def voile(a=40):
    """Ombre douce posée sur le marbre (colonne, zones creuses)."""
    return QColor(0, 0, 0, _a(a * 0.35)) if clair() else QColor(0, 0, 0, _a(a))


def reflet(a=24):
    return QColor(255, 255, 255, _a(a * (1.6 if clair() else 1)))


def contraire(a=250):
    return QColor(250, 250, 252, _a(a)) if clair() else QColor(14, 14, 16, _a(a))


def accent(a=230):
    return encre(a)


def fichier_marbre(nom="marbre_noir.jpg"):
    """marbre_noir.jpg → marbre_blanc.jpg (et marbre_accueil.jpg → marbre_accueil_blanc.jpg) si besoin."""
    if not clair():
        return os.path.join(DOSSIER, nom)
    variante = nom.replace("marbre_noir", "marbre_blanc") if "marbre_noir" in nom else nom.replace(".jpg", "_blanc.jpg")
    chemin = os.path.join(DOSSIER, variante)
    return chemin if os.path.isfile(chemin) else os.path.join(DOSSIER, nom)


def qss(feuille):
    """Adapte une feuille de style Qt (écrite pour le marbre noir) au thème actuel."""
    if not clair():
        return feuille
    import re
    s = re.sub(r"rgba\(\s*255\s*,\s*255\s*,\s*255\s*,", "rgba(22, 22, 26,", feuille)
    for c in ("#F5F5F7", "#EDEDED", "#F0F0F3", "#FFFFFF", "#ffffff"):
        s = s.replace(c, "#1C1C20")
    s = re.sub(r"color:\s*white", "color: #1C1C20", s)
    s = s.replace("#121214", "#ECECEE")
    s = re.sub(r"rgba\(\s*14\s*,\s*14\s*,\s*16\s*,", "rgba(236, 236, 238,", s)
    s = re.sub(r"rgba\(\s*24\s*,\s*26\s*,\s*34\s*,\s*170\)", "rgba(236, 236, 238, 210)", s)
    return s
