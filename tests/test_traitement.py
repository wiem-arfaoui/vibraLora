"""Tests de la couche 4 avec des événements au format ChirpStack v4 (event/up)."""

import base64

import numpy as np
import pytest

from node_sim.payload import encoder_resume, fragmenter
from processor.decoder import CMD_MODE_DIAGNOSTIC, FPORT_COMMANDE
from processor.diagnosis import frequences_defaut
from processor.reseau import temps_antenne
from processor.rules import ALERTE, NORMAL, SURVEILLANCE
from processor.traitement import Traitement
from tests.test_diagnosis import signal_roulement

DEV_EUI = "70b3d57ed0000001"
rng = np.random.default_rng(2)


def evenement(fport, donnees, fcnt=0):
    """Événement minimal tel que publié par ChirpStack sur .../event/up."""
    return {
        "deviceInfo": {"deviceName": "pompe1", "devEui": DEV_EUI, "applicationId": "app"},
        "fCnt": fcnt, "fPort": fport, "data": base64.b64encode(donnees).decode(),
        "rxInfo": [{"gatewayId": "0016c001ff000001", "rssi": -95, "snr": 5.5}],
        "txInfo": {"frequency": 868100000,
                   "modulation": {"lora": {"bandwidth": 125000, "spreadingFactor": 7, "codeRate": "CR_4_5"}}},
    }


def resume(rms=0.07, kurtosis=3.0):
    bruit = lambda v: v * (1 + 0.01 * rng.normal())
    return encoder_resume(bruit(rms), bruit(4 * rms), bruit(4.2), bruit(kurtosis), 41.0)


def etat(resultat):
    return [champs["etat"] for nom, _, champs in resultat.mesures if nom == "etat"][-1]


def test_temps_antenne_sf7():
    # Valeur de référence des calculateurs LoRa : 13 octets en SF7/125 kHz ≈ 46,3 ms
    assert temps_antenne(13, sf=7) * 1000 == pytest.approx(46.3, abs=0.1)
    # Le résumé (19 + 13 octets) occupe ~5 fois moins la radio qu'un fragment (204 + 13)
    assert temps_antenne(217) > 4 * temps_antenne(32)


def test_pompe_saine_aucun_downlink():
    traitement = Traitement()
    for i in range(20):
        r = traitement.traiter_uplink(evenement(1, resume(), i))
        assert r.downlinks == []
    assert etat(r) == NORMAL


def test_boucle_adaptative_jusqu_au_diagnostic():
    traitement = Traitement()
    for i in range(10):                       # période de référence saine
        traitement.traiter_uplink(evenement(1, resume(), i))

    # Le RMS monte : SURVEILLANCE -> une seule demande de mode diagnostic
    downlinks, alarmes = [], []
    for i in range(10, 20):
        r = traitement.traiter_uplink(evenement(1, resume(rms=0.10), i))
        downlinks += r.downlinks
        alarmes += [c["etat"] for nom, _, c in r.mesures if nom == "alarme"]
    assert etat(r) == SURVEILLANCE
    assert downlinks == [(DEV_EUI, FPORT_COMMANDE, CMD_MODE_DIAGNOSTIC)]

    # Le capteur envoie un bloc avec un défaut de bague extérieure
    bloc = signal_roulement(frequences_defaut(1797)["BPFO"])
    for f in fragmenter(bloc, numero_bloc=1):
        r = traitement.traiter_uplink(evenement(2, f))
    diagnostic = [c for nom, _, c in r.mesures if nom == "diagnostic"][0]
    assert diagnostic["defaut"] == "bague_ext"
    assert etat(r) == ALERTE
    # Tableau de bord : spectre transmis, alarme journalisée à chaque changement d'état
    assert r.spectres and r.spectres[0][0] == "pompe1"
    assert alarmes == [SURVEILLANCE]
    assert [c["etat"] for nom, _, c in r.mesures if nom == "alarme"] == [ALERTE]


def test_mesures_reseau():
    r = Traitement().traiter_uplink(evenement(1, resume()))
    reseau = [c for nom, _, c in r.mesures if nom == "reseau"][0]
    assert reseau["rssi"] == -95 and reseau["snr"] == 5.5
    assert reseau["temps_antenne_ms"] > 0
