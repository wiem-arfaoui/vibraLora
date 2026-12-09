"""Passerelle LoRaWAN simulée (couche 2).

Côté radio : reçoit les trames des capteurs simulés (UDP local, port 1681).
Côté réseau : les transmet à ChirpStack Gateway Bridge en UDP Semtech (port 1700),
en ajoutant un RSSI et un SNR aléatoires, avec des pertes optionnelles.
Les downlinks (PULL_RESP) sont diffusés à tous les capteurs connus.

La passerelle ne déchiffre RIEN : elle n'a aucune clé, elle transporte seulement.

Lancement (depuis la racine du dépôt) :
    python -m gateway_sim.gateway --perte 0.05
"""

import argparse
import base64
import json
import logging
import os
import random
import socket
import threading
import time

from gateway_sim import semtech

log = logging.getLogger("passerelle")

INTERVALLE_PULL = 10   # s : « je suis là », pour recevoir les downlinks
INTERVALLE_STAT = 30   # s : statistiques envoyées à ChirpStack


class Passerelle:
    def __init__(self, gateway_eui: bytes, hote_serveur: str = "127.0.0.1", port_serveur: int = 1700,
                 port_radio: int = 1681, perte: float = 0.0,
                 rssi_moyen: float = -95, snr_moyen: float = 5):
        self.eui = gateway_eui
        self.serveur = (hote_serveur, port_serveur)
        self.perte = perte
        self.rssi_moyen, self.snr_moyen = rssi_moyen, snr_moyen

        self.radio = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.radio.bind(("127.0.0.1", port_radio))
        self.reseau = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.reseau.bind(("0.0.0.0", 0))

        self.capteurs = set()   # adresses (hôte, port) des capteurs déjà entendus
        self.recus = self.transmis = self.emis = 0
        self.actif = False

    @staticmethod
    def horloge_us() -> int:
        """Compteur interne en microsecondes (champ tmst), sur 32 bits."""
        return int(time.monotonic() * 1_000_000) & 0xFFFFFFFF

    # --- Capteurs -> ChirpStack -------------------------------------------------

    def _boucle_radio(self):
        while self.actif:
            try:
                donnees, adresse = self.radio.recvfrom(4096)
            except (OSError, ConnectionResetError):
                continue
            self.capteurs.add(adresse)
            message = json.loads(donnees)
            trame = base64.b64decode(message["phy"])
            self.recus += 1

            if random.random() < self.perte:
                log.info("trame perdue (perte simulée), %d octets", len(trame))
                continue

            rssi = random.gauss(self.rssi_moyen, 5)
            snr = random.gauss(self.snr_moyen, 2)
            rx = semtech.rxpk(trame, self.horloge_us(), message["freq"], message["datr"], rssi, snr)
            self.reseau.sendto(semtech.paquet(semtech.PUSH_DATA, self.eui, {"rxpk": [rx]}), self.serveur)
            self.transmis += 1
            log.info("uplink %d octets -> serveur (RSSI %d dBm, SNR %.1f dB)", len(trame), rx["rssi"], rx["lsnr"])

    # --- ChirpStack -> capteurs -------------------------------------------------

    def _boucle_reseau(self):
        while self.actif:
            try:
                donnees, _ = self.reseau.recvfrom(65535)
                p = semtech.lire_paquet(donnees)
            except (OSError, ConnectionResetError, ValueError):
                continue
            if p["type"] == semtech.PULL_RESP:
                self._emettre_downlink(p)
            else:
                log.debug("reçu %s", semtech.NOMS.get(p["type"], p["type"]))

    def _emettre_downlink(self, p: dict):
        txpk = p["json"]["txpk"]
        trame = base64.b64decode(txpk["data"])
        message = json.dumps({"phy": txpk["data"]}).encode()
        for capteur in list(self.capteurs):   # diffusion radio : tous les capteurs entendent
            self.radio.sendto(message, capteur)
        self.emis += 1
        log.info("downlink %d octets -> capteurs (%.3f MHz, %s)", len(trame), txpk["freq"], txpk["datr"])
        ack = {"txpk_ack": {"error": "NONE"}}
        self.reseau.sendto(semtech.paquet(semtech.TX_ACK, self.eui, ack, jeton=p["jeton"]), self.serveur)

    # --- Messages périodiques ----------------------------------------------------

    def _boucle_periodique(self):
        dernier_stat = 0.0
        while self.actif:
            self.reseau.sendto(semtech.paquet(semtech.PULL_DATA, self.eui), self.serveur)
            if time.monotonic() - dernier_stat >= INTERVALLE_STAT:
                contenu = {"stat": semtech.stat(self.recus, self.transmis, self.emis)}
                self.reseau.sendto(semtech.paquet(semtech.PUSH_DATA, self.eui, contenu), self.serveur)
                dernier_stat = time.monotonic()
            time.sleep(INTERVALLE_PULL)

    # --- Démarrage / arrêt ----------------------------------------------------

    def demarrer(self):
        self.actif = True
        for cible in (self._boucle_radio, self._boucle_reseau, self._boucle_periodique):
            threading.Thread(target=cible, daemon=True).start()
        log.info("passerelle %s : radio 127.0.0.1:%d -> serveur %s:%d",
                 self.eui.hex().upper(), self.radio.getsockname()[1], *self.serveur)

    def arreter(self):
        self.actif = False
        self.radio.close()
        self.reseau.close()


def main():
    parser = argparse.ArgumentParser(description="Passerelle LoRaWAN simulée (UDP Semtech)")
    parser.add_argument("--eui", default=os.environ.get("GATEWAY_EUI", "0016C001FF000001"))
    parser.add_argument("--serveur", default=os.environ.get("CHIRPSTACK_GW_HOTE", "127.0.0.1"))
    parser.add_argument("--port-serveur", type=int, default=1700)
    parser.add_argument("--port-radio", type=int, default=1681)
    parser.add_argument("--perte", type=float, default=0.0, help="probabilité de perdre une trame (0 à 1)")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(name)s %(message)s", datefmt="%H:%M:%S")
    passerelle = Passerelle(bytes.fromhex(args.eui), args.serveur, args.port_serveur,
                            args.port_radio, args.perte)
    passerelle.demarrer()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        passerelle.arreter()


if __name__ == "__main__":
    main()
