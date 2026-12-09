"""Liaison radio simulée entre les capteurs et la passerelle.

Dans la réalité, la trame LoRa voyage par ondes radio. Ici, elle voyage
en UDP sur la machine locale, sous forme d'un petit message JSON :

    capteur -> passerelle : {"phy": "<trame en base64>", "freq": 868.1, "datr": "SF7BW125"}
    passerelle -> capteur : {"phy": "<trame en base64>"}

Comme en radio, la passerelle diffuse chaque downlink à TOUS les capteurs :
chaque capteur garde uniquement les trames qui lui sont destinées
(bonne adresse DevAddr et MIC valide).
"""

import base64
import json
import random
import socket
import time

# Canaux par défaut du plan EU868
CANAUX_EU868 = (868.1, 868.3, 868.5)
# DR5 = SF7, 125 kHz : jusqu'à 222 octets de données
DEBIT_DR5 = "SF7BW125"


class Radio:
    def __init__(self, hote_passerelle: str = "127.0.0.1", port_passerelle: int = 1681):
        self.passerelle = (hote_passerelle, port_passerelle)
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.1", 0))  # port libre choisi par le système

    def envoyer(self, trame: bytes, debit: str = DEBIT_DR5) -> None:
        message = {
            "phy": base64.b64encode(trame).decode(),
            "freq": random.choice(CANAUX_EU868),
            "datr": debit,
        }
        self.socket.sendto(json.dumps(message).encode(), self.passerelle)

    def recevoir(self, duree: float) -> list[bytes]:
        """Écoute pendant `duree` secondes et renvoie les trames reçues."""
        trames = []
        fin = time.monotonic() + duree
        while (reste := fin - time.monotonic()) > 0:
            self.socket.settimeout(reste)
            try:
                donnees, _ = self.socket.recvfrom(4096)
            except (socket.timeout, ConnectionResetError):
                continue
            trames.append(base64.b64decode(json.loads(donnees)["phy"]))
        return trames

    def fermer(self) -> None:
        self.socket.close()
