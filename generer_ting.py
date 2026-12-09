# -*- coding: utf-8 -*-
"""generer_ting.py — Fabrique ting.wav : le petit son cristallin des notifications d'Aura.
Un son de clochette : deux notes aiguës qui s'éteignent doucement (aucun fichier externe)."""
import os
import wave

import numpy as np

TAUX = 44100


def note(freq, duree, decroissance, volume):
    t = np.arange(int(TAUX * duree)) / TAUX
    # une clochette = la note + quelques harmoniques « métalliques » qui s'éteignent plus vite
    son = (np.sin(2 * np.pi * freq * t)
           + 0.35 * np.sin(2 * np.pi * freq * 2.76 * t) * np.exp(-t * decroissance * 2.5)
           + 0.15 * np.sin(2 * np.pi * freq * 5.40 * t) * np.exp(-t * decroissance * 4))
    attaque = np.minimum(1.0, t / 0.004)                 # pas de « clic » au début
    return volume * son * attaque * np.exp(-t * decroissance)


duree = 0.9
total = np.zeros(int(TAUX * duree))
a = note(1568.0, duree, 6.5, 0.32)                          # sol
total += a
decalage = int(TAUX * 0.075)
b = note(2093.0, duree - 0.075, 7.5, 0.26)                  # do, juste après : « ti-ting »
total[decalage:decalage + len(b)] += b
total = total / max(1e-9, np.abs(total).max()) * 0.55       # assez doux
donnees = (total * 32767).astype(np.int16)

chemin = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ting.wav")
with wave.open(chemin, "wb") as f:
    f.setnchannels(1)
    f.setsampwidth(2)
    f.setframerate(TAUX)
    f.writeframes(donnees.tobytes())
print("ting.wav créé :", chemin)
