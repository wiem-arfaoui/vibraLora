"""Décodage des données reçues du capteur (inverse de node_sim/payload.py).

ChirpStack publie sur MQTT le FRMPayload déchiffré, encodé en base64
dans le champ "data". Ce module transforme ces octets en valeurs utiles,
et réassemble les fragments du mode diagnostic.
"""

import struct

import numpy as np

TYPE_RESUME = 0x01
FORMAT_RESUME = ">Bffffh"
TAILLE_RESUME = struct.calcsize(FORMAT_RESUME)

TYPE_FRAGMENT = 0x02
FORMAT_ENTETE_FRAGMENT = ">BBBB"
TAILLE_ENTETE_FRAGMENT = struct.calcsize(FORMAT_ENTETE_FRAGMENT)
ECHELLE = 4096

# Commandes downlink (à envoyer via ChirpStack sur le FPort 10)
FPORT_COMMANDE = 10
CMD_MODE_NORMAL = bytes([0x00])
CMD_MODE_DIAGNOSTIC = bytes([0x01])


def decoder_resume(octets: bytes) -> dict:
    """Résumé de 19 octets -> dictionnaire d'indicateurs."""
    if len(octets) != TAILLE_RESUME:
        raise ValueError(f"résumé de {len(octets)} octets, {TAILLE_RESUME} attendus")
    type_msg, rms, crete, facteur_crete, kurtosis, temp_centiemes = struct.unpack(FORMAT_RESUME, octets)
    if type_msg != TYPE_RESUME:
        raise ValueError(f"type de message inattendu : {type_msg:#04x}")
    return {
        "rms": rms,
        "crete": crete,
        "facteur_crete": facteur_crete,
        "kurtosis": kurtosis,
        "temperature": temp_centiemes / 100,
    }


def decoder_fragment(octets: bytes) -> dict:
    """Fragment -> {bloc, index, total, echantillons (en g)}."""
    type_msg, bloc, index, total = struct.unpack(FORMAT_ENTETE_FRAGMENT, octets[:TAILLE_ENTETE_FRAGMENT])
    if type_msg != TYPE_FRAGMENT:
        raise ValueError(f"type de message inattendu : {type_msg:#04x}")
    entiers = np.frombuffer(octets[TAILLE_ENTETE_FRAGMENT:], dtype=">i2")
    return {"bloc": bloc, "index": index, "total": total, "echantillons": entiers / ECHELLE}


class Reassembleur:
    """Reconstitue le bloc de signal brut d'UNE pompe à partir des fragments.

    Les fragments peuvent arriver dans le désordre. Si un nouveau bloc
    commence alors que l'ancien est incomplet (fragments perdus),
    l'ancien est abandonné.
    """

    def __init__(self):
        self.bloc = None
        self.total = 0
        self.fragments = {}

    def ajouter(self, octets: bytes) -> np.ndarray | None:
        """Ajoute un fragment ; renvoie le signal complet quand tout est arrivé."""
        f = decoder_fragment(octets)
        if f["bloc"] != self.bloc:
            self.bloc, self.total, self.fragments = f["bloc"], f["total"], {}
        self.fragments[f["index"]] = f["echantillons"]

        if len(self.fragments) < self.total:
            return None
        signal = np.concatenate([self.fragments[i] for i in range(self.total)])
        self.vider()
        return signal

    def completer(self) -> np.ndarray | None:
        """Bloc incomplet : remplace chaque fragment perdu par des zéros.

        Un trou de 100 échantillons ne représente que 2,4 % d'un bloc de
        41 fragments : les pics BPFO/BPFI restent visibles dans le spectre
        d'enveloppe. On peut donc diagnostiquer quand même, au lieu de
        redemander tout le bloc (et de risquer de perdre encore un fragment).
        Renvoie None s'il n'y a aucun fragment.
        """
        if not self.fragments:
            return None
        taille = max(len(e) for e in self.fragments.values())
        morceaux = [self.fragments.get(i, np.zeros(taille)) for i in range(self.total)]
        self.vider()
        return np.concatenate(morceaux)

    def vider(self) -> None:
        """Oublie le bloc en cours."""
        self.bloc, self.total, self.fragments = None, 0, {}

    def manquants(self) -> list[int]:
        """Numéros des fragments pas encore reçus pour le bloc en cours."""
        return [i for i in range(self.total) if i not in self.fragments]
