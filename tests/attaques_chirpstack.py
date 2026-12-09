"""Démonstration des attaques contre le VRAI ChirpStack (Docker).

Pré-requis : `docker compose up -d`, provisionnement fait, passerelle simulée lancée :
    python -m gateway_sim.gateway
Puis, depuis la racine du dépôt :
    python -m tests.attaques_chirpstack

Le script joue le rôle d'un attaquant qui écoute la radio (la pompe 3 sert de victime) :
  1. trame légitime          -> doit être acceptée (1 événement "up")
  2. rejeu de la même trame  -> doit être rejeté (FCnt déjà vu)
  3. trame falsifiée         -> doit être rejetée (MIC invalide)
  4. Join avec une mauvaise AppKey -> aucun Join Accept
Un espion MQTT (utilisateur "lecteur", lecture seule) compte les événements que
ChirpStack publie : c'est la preuve que les fausses trames ne vont pas plus loin.
"""

import json
import os
import time

import paho.mqtt.client as mqtt

from node_sim.noeud import Noeud
from node_sim.payload import FPORT_RESUME, encoder_resume
from node_sim.radio import Radio
from node_sim.sensor import charger_env

ATTENTE = 4.0   # secondes laissées à ChirpStack pour traiter une trame


class Espion:
    """Client MQTT en lecture seule qui note les événements de la pompe visée."""

    def __init__(self, dev_eui: str):
        self.evenements = []
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="vibralora-espion")
        self.client.username_pw_set("lecteur", os.environ["MQTT_LECTEUR_MOT_DE_PASSE"])
        self.client.tls_set(ca_certs=os.environ["MQTT_CA"])
        self.client.on_message = lambda c, u, m: self.evenements.append(
            (m.topic.rsplit("/", 1)[-1], json.loads(m.payload)))
        self.client.connect(os.environ.get("MQTT_HOTE", "localhost"), int(os.environ.get("MQTT_PORT", "8883")))
        self.client.subscribe(f"application/+/device/{dev_eui}/event/#")
        self.client.loop_start()

    def vider(self) -> list:
        time.sleep(ATTENTE)
        evenements, self.evenements = self.evenements, []
        return evenements


class RadioEspionnee(Radio):
    """Radio qui garde une copie de la dernière trame émise (ce qu'un attaquant capterait)."""

    derniere = b""

    def envoyer(self, trame: bytes, debit: str = "SF7BW125") -> None:
        self.derniere = trame
        super().envoyer(trame, debit)


def resumer(evenements: list) -> str:
    if not evenements:
        return "aucun événement publié"
    textes = []
    for type_evt, contenu in evenements:
        if type_evt == "up":
            textes.append(f"up (FCnt={contenu.get('fCnt', 0)})")
        elif type_evt == "log":
            textes.append(f"log {contenu.get('code', '')} : {contenu.get('description', '')}")
        else:
            textes.append(type_evt)
    return " ; ".join(textes)


def executer_attaques() -> list[tuple[str, bool, str]]:
    """Joue les 4 cas ; renvoie [(nom, réussi, détail)]. Réutilisé par tests/simulation_complete.py."""
    dev_eui = os.environ["POMPE3_DEV_EUI"].lower()
    espion = Espion(dev_eui)
    radio = RadioEspionnee(os.environ.get("PASSERELLE_HOTE", "127.0.0.1"),
                           int(os.environ.get("PASSERELLE_PORT_RADIO", "1681")))
    victime = Noeud("pompe3", bytes.fromhex(dev_eui), bytes(8),
                    bytes.fromhex(os.environ["POMPE3_APP_KEY"]), radio)

    print("Join de la pompe 3 (victime)...")
    if not victime.rejoindre():
        return [("Join de la victime", False, "impossible : passerelle simulée et docker compose lancés ?")]
    espion.vider()
    resume = encoder_resume(0.07, 0.25, 3.5, 3.0, 41.0)
    resultats = []

    # 1. Trame légitime
    victime.envoyer(FPORT_RESUME, resume)
    capturee = radio.derniere
    evts = espion.vider()
    resultats.append(("1. trame légitime", "acceptée", evts))

    # 2. Rejeu : l'attaquant renvoie exactement la trame captée
    radio.envoyer(capturee)
    evts = espion.vider()
    resultats.append(("2. rejeu (même FCnt)", "rejetée", evts))

    # 3. Falsification : un octet du payload chiffré est modifié, FCnt neuf
    victime.envoyer(FPORT_RESUME, resume)
    legitime_2 = radio.derniere
    espion.vider()
    # Trame = MHDR(1) DevAddr(4) FCtrl(1) FCnt(2, octet de poids faible en 1er) ... MIC(4)
    falsifiee = bytearray(legitime_2)
    falsifiee[6] = (falsifiee[6] + 1) % 256             # FCnt + 1 (sinon rejet pour rejeu)
    falsifiee[-6] ^= 0xFF                               # payload modifié, MIC inchangé
    radio.envoyer(bytes(falsifiee))
    evts = espion.vider()
    resultats.append(("3. trame falsifiée (MIC faux)", "rejetée", evts))

    # 4. Join avec une mauvaise AppKey
    pirate = Noeud("pirate", bytes.fromhex(dev_eui), bytes(8), os.urandom(16), radio)
    reussi = pirate.rejoindre(tentatives=1)
    evts = espion.vider()
    resultats.append(("4. Join avec mauvaise AppKey", "refusé",
                      evts if not reussi else [("JOIN ACCEPTÉ !", {})]))

    espion.client.loop_stop()
    espion.client.disconnect()
    radio.fermer()
    bilan = []
    for nom, attendu, evts in resultats:
        ups = [e for e in evts if e[0] == "up"]
        ok = (len(ups) == 1) if attendu == "acceptée" else (not ups and not (evts and evts[0][0] == "JOIN ACCEPTÉ !"))
        bilan.append((f"{nom} (attendu : {attendu})", ok, resumer(evts)))
    return bilan


def main() -> None:
    charger_env()
    print()
    for nom, ok, detail in executer_attaques():
        print(f"{'OK ' if ok else 'ÉCHEC'} {nom:45s} -> {detail}")
    print("\nDétail côté serveur : docker compose logs --since 2m chirpstack")


if __name__ == "__main__":
    main()
