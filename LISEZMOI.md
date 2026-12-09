# Aura — Étapes 1 et 2 : dock, tableau de bord et menus glissants

## Les fichiers
| Fichier | Rôle |
|---|---|
| `aura.py` | Le chef d'orchestre : config, gardien de la barre Windows, noyau partagé, modules |
| `windows_api.py` | Tout ce qui parle à Windows (barre, zone de travail, fenêtres, flou). Pas de Qt. |
| `dock.py` | Le dock : verre, icônes, ressorts iOS, bulle, menu clic droit |
| `config.json` | Applis épinglées + réglages (rechargé tout seul quand tu enregistres) |
| `tableau_de_bord.py` | Toutes les applis rangées par catégories (bouton grille du dock, ou Win+Q) |
| `volets.py` | Les menus glissants de widgets aux bords gauche/droit de l'écran (ou Win+W) |
| `restaurer_barre.py` | Le bouton panique : remet la barre et la zone de travail d'origine |

Créés automatiquement : `aura.log` (journal), `etat_sauvegarde.json` (l'état d'origine, effacé à la fermeture propre),
`tableau.json` (ton rangement des applis) et `volets.json` (tes widgets, notes, favoris, ville météo).
Effacer `tableau.json` ou `volets.json` remet le réglage d'origine.

## Réglages de l'étape 2 (dans config.json → reglages, facultatifs)
- `bouton_tableau` : false pour enlever le bouton grille du dock.
- `volets_bords` : false pour que les volets ne sortent plus quand la souris touche le bord (Win+W marche toujours).
- `volets_delai_ms` : temps à rester au bord avant que le volet sorte (280 par défaut).

## Installer et lancer (PowerShell, dans le dossier Aura)
```powershell
python -m pip install PySide6
python aura.py
```
Sans console, une fois que tout marche : `pythonw aura.py`

## Quitter
Clic droit sur une icône → « Quitter Aura (remettre la barre Windows) ». Ou Ctrl+C / fermer la console.

## Si ça foire
1. `python restaurer_barre.py`
2. Sinon : Ctrl+Maj+Échap → onglet Processus → « Explorateur Windows » → clic droit → Redémarrer.
   (S'il n'est pas dans la liste : Fichier → Exécuter une nouvelle tâche → `explorer.exe`.)

Rien n'est écrit dans le registre : un redémarrage du PC remet aussi tout d'origine.

## Brancher un futur module (tableau de bord, Dynamic Island)
Créer `tableau_de_bord.py` avec une classe `TableauDeBord(noyau)` qui a `demarrer()` et `arreter()`,
puis ajouter `("tableau_de_bord", "TableauDeBord")` dans `MODULES` de `aura.py`.
Le module écoute les signaux du noyau : `applis_changees`, `premier_plan_change`, `plein_ecran_change`,
`config_changee`, `lancement_demarre`, et peut appeler `noyau.cliquer_appli()`, `noyau.lancer()`...
