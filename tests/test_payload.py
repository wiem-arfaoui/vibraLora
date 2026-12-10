"""Ce que le capteur encode doit être relu à l'identique par le serveur."""

import numpy as np
import pytest

from node_sim.payload import (ECHELLE, TAILLE_BLOC, TAILLE_RESUME,
                              encoder_resume, fragmenter)
from processor.decoder import Reassembleur, decoder_resume


def test_taille_resume():
    assert TAILLE_RESUME == 19
    assert len(encoder_resume(0.07, 0.3, 4.2, 3.1, 45.25)) == 19


def test_aller_retour():
    octets = encoder_resume(rms=0.0732, crete=0.31, facteur_crete=4.23, kurtosis=3.05, temperature=45.27)
    resume = decoder_resume(octets)
    assert resume["rms"] == pytest.approx(0.0732, rel=1e-6)
    assert resume["crete"] == pytest.approx(0.31, rel=1e-6)
    assert resume["facteur_crete"] == pytest.approx(4.23, rel=1e-6)
    assert resume["kurtosis"] == pytest.approx(3.05, rel=1e-6)
    assert resume["temperature"] == pytest.approx(45.27)


def test_mauvaise_taille_refusee():
    with pytest.raises(ValueError):
        decoder_resume(b"\x01\x02\x03")


# --- Fragments du mode diagnostic -------------------------------------------

def bloc_test():
    return np.random.default_rng(0).normal(scale=0.5, size=TAILLE_BLOC)


def test_fragments_tiennent_dans_une_trame():
    fragments = fragmenter(bloc_test(), numero_bloc=1)
    assert len(fragments) == 41
    assert max(len(f) for f in fragments) <= 222


def test_reassemblage_dans_le_desordre():
    signal = bloc_test()
    fragments = fragmenter(signal, numero_bloc=7)
    reassembleur = Reassembleur()
    resultat = None
    for f in reversed(fragments):
        resultat = reassembleur.ajouter(f)
    assert resultat is not None
    # Erreur de quantification int16 : au plus une demi-unité
    assert np.max(np.abs(resultat - signal)) <= 0.5 / ECHELLE + 1e-12


def test_fragment_perdu_bloc_incomplet():
    fragments = fragmenter(bloc_test(), numero_bloc=3)
    reassembleur = Reassembleur()
    for f in fragments[:10] + fragments[11:]:   # le fragment 10 est perdu
        assert reassembleur.ajouter(f) is None
    assert reassembleur.manquants() == [10]


def test_completer_remplit_les_trous_de_zeros():
    signal = bloc_test()
    fragments = fragmenter(signal, numero_bloc=4)
    reassembleur = Reassembleur()
    for f in fragments[:10] + fragments[11:]:   # le fragment 10 est perdu
        reassembleur.ajouter(f)
    complet = reassembleur.completer()
    assert len(complet) == TAILLE_BLOC
    assert np.all(complet[1000:1100] == 0)      # le trou
    assert np.max(np.abs(complet[:1000] - signal[:1000])) <= 0.5 / ECHELLE + 1e-12
    assert reassembleur.manquants() == []       # bloc oublié après usage


def test_nouveau_bloc_remplace_bloc_incomplet():
    reassembleur = Reassembleur()
    for f in fragmenter(bloc_test(), numero_bloc=1)[:5]:
        reassembleur.ajouter(f)
    resultat = None
    for f in fragmenter(bloc_test(), numero_bloc=2):
        resultat = reassembleur.ajouter(f)
    assert resultat is not None and len(resultat) == TAILLE_BLOC
