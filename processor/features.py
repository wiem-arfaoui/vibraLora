"""Indicateurs de vibration (couche 4).

- Indicateurs temporels : disent s'il y a un problème (RMS, crête, facteur de crête, Kurtosis).
- FFT et spectre d'enveloppe : disent quelle pièce est touchée.

Toutes les fonctions prennent un signal NumPy (1 dimension, en g).
"""

import numpy as np
from scipy.signal import butter, hilbert, sosfiltfilt


# ---------------------------------------------------------------------------
# Indicateurs temporels
# ---------------------------------------------------------------------------

def rms(x: np.ndarray) -> float:
    """Valeur efficace : racine de la moyenne des carrés."""
    return float(np.sqrt(np.mean(x ** 2)))


def crete(x: np.ndarray) -> float:
    """Valeur crête : plus grande valeur absolue du signal."""
    return float(np.max(np.abs(x)))


def facteur_crete(x: np.ndarray) -> float:
    """Facteur de crête = crête / RMS (chocs ponctuels par rapport au niveau moyen)."""
    return crete(x) / rms(x)


def kurtosis(x: np.ndarray) -> float:
    """Kurtosis = moyenne de ((x - moyenne) / écart-type)^4.

    Vaut environ 3 pour un signal sain (bruit gaussien), monte avec les chocs.
    """
    centre = (x - np.mean(x)) / np.std(x)
    return float(np.mean(centre ** 4))


def indicateurs_temporels(x: np.ndarray) -> dict:
    """Les 4 indicateurs d'un coup, sous forme de dictionnaire."""
    return {
        "rms": rms(x),
        "crete": crete(x),
        "facteur_crete": facteur_crete(x),
        "kurtosis": kurtosis(x),
    }


# ---------------------------------------------------------------------------
# Analyse fréquentielle
# ---------------------------------------------------------------------------

def spectre(x: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray]:
    """Spectre d'amplitude (FFT) d'un signal réel.

    Renvoie (fréquences en Hz, amplitudes). Une fenêtre de Hann limite
    les fuites spectrales ; l'amplitude est corrigée pour qu'un sinus
    d'amplitude A donne un pic d'environ A.
    """
    n = len(x)
    fenetre = np.hanning(n)
    amplitudes = np.abs(np.fft.rfft((x - np.mean(x)) * fenetre))
    amplitudes = amplitudes * 2 / np.sum(fenetre)
    frequences = np.fft.rfftfreq(n, d=1 / fs)
    return frequences, amplitudes


def enveloppe(x: np.ndarray, fs: float, bande: tuple[float, float] | None = (2000, 5000)) -> np.ndarray:
    """Enveloppe du signal (module du signal analytique de Hilbert).

    On filtre d'abord autour de la zone de résonance (2-5 kHz par défaut),
    là où les chocs du roulement ressortent le mieux. bande=None : pas de filtre.
    """
    if bande is not None:
        filtre = butter(4, bande, btype="bandpass", fs=fs, output="sos")
        x = sosfiltfilt(filtre, x)
    return np.abs(hilbert(x))


def spectre_enveloppe(x: np.ndarray, fs: float, bande: tuple[float, float] | None = (2000, 5000)) -> tuple[np.ndarray, np.ndarray]:
    """FFT de l'enveloppe : fait apparaître la cadence des chocs (BPFO, BPFI, BSF)."""
    return spectre(enveloppe(x, fs, bande), fs)
