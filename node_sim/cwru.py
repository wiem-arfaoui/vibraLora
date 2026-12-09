"""Lecture des fichiers CWRU (.mat) téléchargés par data/download_cwru.py.

Chaque fichier contient plusieurs signaux ; on garde celui de
l'accéléromètre côté entraînement (clé '..._DE_time'), en g.
"""

import numpy as np
from scipy.io import loadmat

from data.download_cwru import DOSSIER, FICHIERS, nom_fichier

FREQ_ECHANTILLONNAGE = 12_000  # Hz

ETATS = ("sain", "bague_int", "bille", "bague_ext")

# Vitesse nominale du moteur pour chaque charge (tr/min), d'après le site CWRU.
# Sert si le fichier ne contient pas la vitesse mesurée.
VITESSE_NOMINALE = {0: 1797, 1: 1772, 2: 1750, 3: 1730}


def charger_signal(etat: str, charge: int) -> tuple[np.ndarray, float]:
    """Renvoie (signal en g, vitesse en tr/min) pour un état et une charge (0 à 3 HP)."""
    numero = FICHIERS[(etat, charge)]
    chemin = DOSSIER / nom_fichier(etat, charge)
    if not chemin.exists():
        raise FileNotFoundError(f"{chemin} absent : lancez d'abord python data/download_cwru.py")

    contenu = loadmat(chemin)

    # Certains fichiers contiennent aussi le signal d'un autre essai
    # (ex. 99.mat contient X098 et X099) : on cherche d'abord le bon numéro.
    cle = f"X{numero:03d}_DE_time"
    if cle not in contenu:
        cle = next(k for k in contenu if k.endswith("_DE_time"))
    signal = contenu[cle].ravel().astype(np.float64)

    cle_vitesse = f"X{numero:03d}RPM"
    if cle_vitesse in contenu:
        vitesse = float(contenu[cle_vitesse].ravel()[0])
    else:
        vitesse = float(VITESSE_NOMINALE[charge])

    return signal, vitesse
