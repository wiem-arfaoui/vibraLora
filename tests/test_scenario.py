"""Test fonctionnel du scénario de démo, SANS réseau (rapide, reproductible).

Les messages du capteur simulé vont directement au traitement (couche 4), comme
s'ils avaient traversé passerelle, ChirpStack et Mosquitto. Les ordres de
downlink reviennent au capteur au message suivant (classe A).
On vérifie que chaque pompe suit bien : NORMAL -> SURVEILLANCE -> ALERTE -> NORMAL,
avec le bon défaut identifié.
"""

import base64

import pytest

from data.download_cwru import DOSSIER
from node_sim.payload import FPORT_RESUME
from node_sim.scenario import PHASES, Deroulement
from node_sim.sensor import Capteur
from processor.rules import ALERTE, NORMAL, SURVEILLANCE
from processor.traitement import Traitement

pytestmark = pytest.mark.skipif(not DOSSIER.exists() or not any(DOSSIER.glob("*.mat")),
                                reason="données CWRU absentes (python data/download_cwru.py)")


def jouer_scenario(numero: int, traitement: Traitement) -> dict:
    """Joue le scénario d'une pompe ; renvoie les états successifs et les diagnostics."""
    capteur = Capteur(signal=None, graine=numero)
    deroulement = Deroulement(numero, capteur)
    dev_eui = f"70b3d57ed000000{numero}"
    downlinks_en_attente, etats, diagnostics, phases_vues = [], [], [], []

    for fcnt in range(400):
        if deroulement.termine:
            break
        phases_vues.append(deroulement.phase.nom)
        fport, donnees = capteur.prochain_message()
        # Downlink en file chez ChirpStack : livré dans la fenêtre de réception de cet uplink
        for fport_cmd, commande in downlinks_en_attente:
            capteur.traiter_commande(fport_cmd, commande)
        evenement = {"deviceInfo": {"deviceName": f"pompe{numero}", "devEui": dev_eui, "applicationId": "app"},
                     "fCnt": fcnt, "fPort": fport, "data": base64.b64encode(donnees).decode()}
        resultat = traitement.traiter_uplink(evenement)
        downlinks_en_attente = [(fp, d) for _, fp, d in resultat.downlinks]
        for nom, _, champs in resultat.mesures:
            if nom == "etat" and (not etats or etats[-1] != champs["etat"]):
                etats.append(champs["etat"])
            if nom == "diagnostic":
                diagnostics.append(champs["defaut"])
        deroulement.apres_message(fport)
        if numero == 1 and fcnt >= 40:     # la pompe témoin n'a pas de fin : 40 messages suffisent
            break
    return {"etats": etats, "diagnostics": diagnostics, "phases": list(dict.fromkeys(phases_vues))}


def test_pompe_temoin_reste_normale():
    r = jouer_scenario(1, Traitement())
    assert r["etats"] == [NORMAL]
    assert r["diagnostics"] == []


@pytest.mark.parametrize("numero, defaut", [(2, "bague_ext"), (3, "bague_int")])
def test_pompe_saine_naissant_severe_retour(numero, defaut):
    r = jouer_scenario(numero, Traitement())
    assert r["phases"] == [p.nom for p in PHASES[numero]]        # toutes les phases jouées
    assert r["etats"] == [NORMAL, SURVEILLANCE, ALERTE, NORMAL]   # suspicion, confirmation, retour
    assert r["diagnostics"] == [defaut]                           # un seul diagnostic, le bon
