"""Diagnostic du roulement : quelle pièce est défaillante ?

Roulement côté entraînement du banc CWRU : SKF 6205.
Chaque défaut crée des chocs à une cadence fixe, multiple de la
fréquence de rotation fr = vitesse / 60. Dans le spectre d'enveloppe,
on cherche donc un pic près de BPFO, BSF ou BPFI (et de leurs multiples).
"""

import numpy as np

from processor.features import spectre_enveloppe

# Multiplicateurs de fr pour le SKF 6205 (valeurs du site CWRU)
MULTIPLICATEURS = {
    "BPFO": 3.585,  # bague extérieure
    "BSF": 4.714,   # bille
    "BPFI": 5.415,  # bague intérieure
}

NOMS_DEFAUTS = {
    "BPFO": "bague_ext",
    "BSF": "bille",
    "BPFI": "bague_int",
}

HARMONIQUES = (1, 2)   # on regarde f et 2f
TOLERANCE = 0.03       # ±3 % autour de la fréquence théorique (glissement, résolution)
SEUIL_RAPPORT = 4.0    # pic au moins 4 fois au-dessus du bruit de fond -> défaut


def frequences_defaut(vitesse_tr_min: float) -> dict:
    """Fréquences caractéristiques (Hz) pour une vitesse donnée.

    Exemple : 1797 tr/min -> fr = 29,95 Hz -> BPFO ≈ 107 Hz.
    """
    fr = vitesse_tr_min / 60
    return {"fr": fr, **{nom: m * fr for nom, m in MULTIPLICATEURS.items()}}


def amplitude_pres_de(frequences: np.ndarray, amplitudes: np.ndarray, f0: float) -> float:
    """Plus grande amplitude dans la bande [f0 - 3 %, f0 + 3 %] (au moins ±1 raie)."""
    pas = frequences[1] - frequences[0]
    demi_largeur = max(TOLERANCE * f0, pas)
    zone = np.abs(frequences - f0) <= demi_largeur
    return float(amplitudes[zone].max())


def diagnostiquer(signal: np.ndarray, fs: float, vitesse_tr_min: float) -> dict:
    """Analyse d'enveloppe d'un bloc de signal brut.

    Pour chaque défaut, rapport = moyenne des pics (f, 2f) / bruit de fond
    (médiane du spectre entre 10 et 500 Hz). Le plus grand rapport désigne
    la pièce touchée, s'il dépasse SEUIL_RAPPORT.
    """
    frequences, amplitudes = spectre_enveloppe(signal, fs)
    zone_utile = (frequences >= 10) & (frequences <= 500)
    bruit = float(np.median(amplitudes[zone_utile]))

    freqs = frequences_defaut(vitesse_tr_min)
    rapports = {}
    for nom in MULTIPLICATEURS:
        pics = [amplitude_pres_de(frequences, amplitudes, h * freqs[nom]) for h in HARMONIQUES]
        rapports[nom] = float(np.mean(pics) / bruit)

    meilleur = max(rapports, key=rapports.get)
    defaut_trouve = rapports[meilleur] >= SEUIL_RAPPORT
    return {
        "defaut_trouve": defaut_trouve,
        "defaut": NOMS_DEFAUTS[meilleur] if defaut_trouve else "non_identifie",
        "frequence": freqs[meilleur],
        "rapports": rapports,
        "frequences_theoriques": freqs,
        # gardés pour tracer le spectre sur le tableau de bord
        "spectre": (frequences[frequences <= 500], amplitudes[frequences <= 500]),
    }
