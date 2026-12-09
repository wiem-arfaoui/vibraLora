"""Test d'intégration : capteur -> passerelle (UDP Semtech) -> faux serveur réseau.

Vérifie la boucle adaptative complète sans Docker :
Join OTAA, résumé en mode normal, downlink « mode diagnostic »,
envoi des fragments, réassemblage, retour en mode normal, rejet du rejeu.
"""

import time

import numpy as np
import pytest

import node_sim.noeud as noeud_module
from gateway_sim.gateway import Passerelle
from node_sim.noeud import Noeud
from node_sim.payload import CMD_MODE_DIAGNOSTIC, FPORT_COMMANDE, FPORT_FRAGMENT, FPORT_RESUME, TAILLE_BLOC
from node_sim.radio import Radio
from node_sim.sensor import DIAGNOSTIC, NORMAL, Capteur
from processor.decoder import Reassembleur, decoder_resume
from tests.faux_chirpstack import FauxChirpStack

APP_KEY = bytes.fromhex("2B7E151628AED2A6ABF7158809CF4F3C")
DEV_EUI = bytes.fromhex("70B3D57ED0000001")


@pytest.fixture
def chaine(monkeypatch):
    # Écoutes courtes : tout est local, les réponses arrivent en quelques ms
    monkeypatch.setattr(noeud_module, "ECOUTE_JOIN", 1.0)
    monkeypatch.setattr(noeud_module, "ECOUTE_DONNEES", 0.3)

    serveur = FauxChirpStack({"pompe-test": (DEV_EUI, APP_KEY)})
    passerelle = Passerelle(bytes.fromhex("0016C001FF000001"), "127.0.0.1", serveur.port, port_radio=0)
    passerelle.demarrer()
    while serveur.passerelle is None:   # attendre le premier PULL_DATA
        time.sleep(0.05)

    radio = Radio("127.0.0.1", passerelle.radio.getsockname()[1])
    noeud = Noeud("pompe-test", DEV_EUI, bytes(8), APP_KEY, radio)
    yield serveur, noeud, radio
    radio.fermer()
    passerelle.arreter()
    serveur.arreter()


def test_boucle_adaptative_complete(chaine):
    serveur, noeud, radio = chaine
    capteur = Capteur(np.random.default_rng(0).normal(scale=0.07, size=50_000), graine=0)

    # 1. Activation OTAA
    assert noeud.rejoindre()

    # 2. Mode normal : un résumé arrive, déchiffré, au serveur
    noeud.envoyer(*capteur.prochain_message())
    _, fport, payload = serveur.recus[-1]
    assert fport == FPORT_RESUME
    assert decoder_resume(payload)["rms"] == pytest.approx(0.07, rel=0.05)

    # 3. Le serveur demande le mode diagnostic (downlink après le prochain uplink)
    serveur.mettre_en_file(DEV_EUI, FPORT_COMMANDE, bytes([CMD_MODE_DIAGNOSTIC]))
    for fport_recu, commande in noeud.envoyer(*capteur.prochain_message()):
        capteur.traiter_commande(fport_recu, commande)
    assert capteur.mode == DIAGNOSTIC

    # 4. Envoi des fragments et réassemblage côté serveur
    reassembleur, signal = Reassembleur(), None
    while capteur.mode == DIAGNOSTIC:
        noeud.envoyer(*capteur.prochain_message())
        _, fport, payload = serveur.recus[-1]
        assert fport == FPORT_FRAGMENT
        signal = reassembleur.ajouter(payload)
    assert signal is not None and len(signal) == TAILLE_BLOC

    # 5. Retour automatique en mode normal
    assert capteur.mode == NORMAL
    noeud.envoyer(*capteur.prochain_message())
    assert serveur.recus[-1][1] == FPORT_RESUME
    assert serveur.rejets == []


def test_rejeu_et_falsification_rejetes(chaine):
    serveur, noeud, radio = chaine
    assert noeud.rejoindre()

    # On espionne la trame envoyée sur la « radio »
    trames_envoyees = []
    envoyer_original = radio.envoyer
    radio.envoyer = lambda trame, **kw: (trames_envoyees.append(trame), envoyer_original(trame, **kw))
    noeud.envoyer(FPORT_RESUME, b"donnees")
    nb_acceptes = len(serveur.recus)

    # Attaque 1 : l'attaquant renvoie exactement la même trame
    envoyer_original(trames_envoyees[-1])
    # Attaque 2 : l'attaquant modifie un octet du payload chiffré
    falsifiee = bytearray(trames_envoyees[-1])
    falsifiee[-6] ^= 0x01
    envoyer_original(bytes(falsifiee))

    time.sleep(0.5)
    assert len(serveur.recus) == nb_acceptes
    assert serveur.rejets == ["FCnt déjà vu", "MIC invalide"]


def test_join_avec_mauvaise_cle_refuse(chaine):
    serveur, noeud, radio = chaine
    noeud.app_key = bytes(16)   # capteur pirate avec une fausse AppKey
    assert not noeud.rejoindre(tentatives=1)
    assert serveur.rejets == ["join: MIC invalide"]
