"""Tests des indicateurs sur des signaux dont on connaît le résultat exact."""

import numpy as np
import pytest

from processor.features import (crete, facteur_crete, kurtosis, rms,
                                spectre, spectre_enveloppe)

FS = 12_000
t = np.arange(FS) / FS  # 1 seconde -> résolution FFT de 1 Hz


def sinus(frequence, amplitude=1.0):
    return amplitude * np.sin(2 * np.pi * frequence * t)


def test_rms_sinus():
    # RMS d'un sinus d'amplitude A = A / racine(2)
    assert rms(sinus(50, 2.0)) == pytest.approx(2.0 / np.sqrt(2), rel=1e-6)


def test_crete_et_facteur_crete_sinus():
    x = sinus(50, 2.0)
    assert crete(x) == pytest.approx(2.0, rel=1e-3)
    assert facteur_crete(x) == pytest.approx(np.sqrt(2), rel=1e-3)


def test_kurtosis_sinus():
    # Valeur théorique pour un sinus : 1,5
    assert kurtosis(sinus(50)) == pytest.approx(1.5, rel=1e-3)


def test_kurtosis_bruit_gaussien_proche_de_3():
    bruit = np.random.default_rng(0).normal(size=200_000)
    assert kurtosis(bruit) == pytest.approx(3.0, abs=0.05)


def test_kurtosis_monte_avec_des_chocs():
    rng = np.random.default_rng(0)
    bruit = rng.normal(size=FS)
    avec_chocs = bruit.copy()
    avec_chocs[::1000] += 15  # un choc tous les 1000 échantillons
    assert kurtosis(avec_chocs) > kurtosis(bruit) + 2


def test_spectre_trouve_le_pic():
    f, a = spectre(sinus(107, 0.8), FS)
    assert f[np.argmax(a)] == pytest.approx(107)
    assert a.max() == pytest.approx(0.8, rel=1e-2)


def test_spectre_enveloppe_trouve_la_cadence_des_chocs():
    # Porteuse à 3 kHz (résonance) modulée à 107 Hz (cadence des chocs, comme BPFO)
    x = (1 + 0.5 * np.cos(2 * np.pi * 107 * t)) * sinus(3000)
    f, a = spectre_enveloppe(x, FS)
    zone = f > 20  # on ignore les très basses fréquences
    assert f[zone][np.argmax(a[zone])] == pytest.approx(107)
