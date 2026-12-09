"""Tests du diagnostic sur des signaux synthétiques de roulement.

Un défaut est simulé par des chocs périodiques (à la cadence du défaut)
qui excitent une résonance à 3,5 kHz, noyés dans du bruit.
"""

import numpy as np
import pytest

from processor.diagnosis import diagnostiquer, frequences_defaut

FS = 12_000
VITESSE = 1797
N = 4096  # taille d'un bloc envoyé en mode diagnostic


def signal_roulement(cadence_hz=None, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(N) / FS
    x = 0.05 * rng.normal(size=N)
    if cadence_hz:
        for t_choc in np.arange(0, t[-1], 1 / cadence_hz):
            dt = t - t_choc
            choc = (dt >= 0) * np.exp(-dt * 800) * np.sin(2 * np.pi * 3500 * dt)
            x += 0.5 * choc
    return x


def test_frequences_a_1797_tr_min():
    f = frequences_defaut(VITESSE)
    assert f["BPFO"] == pytest.approx(107.4, abs=0.5)
    assert f["BSF"] == pytest.approx(141.2, abs=0.5)
    assert f["BPFI"] == pytest.approx(162.2, abs=0.5)


def test_roulement_sain():
    resultat = diagnostiquer(signal_roulement(), FS, VITESSE)
    assert not resultat["defaut_trouve"]
    assert resultat["defaut"] == "non_identifie"


@pytest.mark.parametrize("sigle, attendu", [("BPFO", "bague_ext"), ("BPFI", "bague_int"), ("BSF", "bille")])
def test_defaut_identifie(sigle, attendu):
    cadence = frequences_defaut(VITESSE)[sigle]
    resultat = diagnostiquer(signal_roulement(cadence), FS, VITESSE)
    assert resultat["defaut_trouve"]
    assert resultat["defaut"] == attendu
