"""Tests de la mise en forme des mesures pour InfluxDB (line protocol)."""

import numpy as np

from processor.stockage import SECONDE_NS, ligne, lignes_mesures, lignes_spectre


def test_ligne_simple():
    texte = ligne("vibration", {"pompe": "pompe2"}, {"rms": 0.31, "kurtosis": 5}, 123)
    assert texte == "vibration,pompe=pompe2 rms=0.31,kurtosis=5.0 123"


def test_texte_et_echappement():
    texte = ligne("etat", {"pompe": "pompe 1"}, {"etat": "ALERTE", "motifs": 'rms,"x"'}, 1)
    assert texte == 'etat,pompe=pompe\\ 1 etat="ALERTE",motifs="rms,\\"x\\"" 1'


def test_valeurs_vides_ignorees():
    assert ligne("reseau", {"pompe": "p"}, {"rssi": None, "snr": float("nan")}, 1) is None
    assert ligne("reseau", {"pompe": "p"}, {"rssi": None, "snr": 4.5}, 1) == "reseau,pompe=p snr=4.5 1"


def test_horodatages_distincts():
    mesures = [("reseau", {"pompe": "p"}, {"rssi": -90}), ("etat", {"pompe": "p"}, {"etat": "NORMAL"})]
    lignes = lignes_mesures(mesures, 1000)
    assert [l.rsplit(" ", 1)[1] for l in lignes] == ["1000", "1001"]


def test_spectre_horodatages_fixes():
    """Le spectre a des horodatages fixes : un nouveau diagnostic écrase l'ancien."""
    f = np.array([0.0, 10.0, 20.0])
    a = np.array([5.0, 1.0, 2.0])
    lignes = lignes_spectre("pompe2", f, a, {"BPFO": 107.4, "BSF": 141.2, "BPFI": 162.2})
    spectre = [l for l in lignes if "serie=spectre" in l]
    assert [l.rsplit(" ", 1)[1] for l in spectre] == ["0", str(SECONDE_NS), str(2 * SECONDE_NS)]
    bpfo = [l for l in lignes if "serie=BPFO" in l]
    assert all("frequence=107.4" in l for l in bpfo)
    assert "amplitude=2.0" in bpfo[-1]          # hauteur = plus haut pic hors continu (f > 5 Hz)
