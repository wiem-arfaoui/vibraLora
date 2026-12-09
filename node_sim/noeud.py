"""Session LoRaWAN d'un capteur : activation OTAA, envoi, réception.

S'appuie sur lorawan.py (crypto) et radio.py (transport simulé).
Classe A : le capteur n'écoute qu'après avoir envoyé un uplink.
"""

import logging
import random

from node_sim.lorawan import (CONFIRMED_DOWN, JOIN_ACCEPT, UNCONFIRMED_DOWN,
                              UNCONFIRMED_UP, MicInvalide, construire_join_request,
                              construire_trame, deriver_cles_session, inverser,
                              lire_join_accept, lire_trame, repondre_commandes_mac)

# Durées d'écoute après un envoi (s). ChirpStack répond au Join en ~5 s
# (JOIN_ACCEPT_DELAY1) et aux données en ~1 s (RECEIVE_DELAY1).
ECOUTE_JOIN = 7.0
ECOUTE_DONNEES = 2.0

TAILLE_MAX_FOPTS = 15


class Noeud:
    def __init__(self, nom: str, dev_eui: bytes, join_eui: bytes, app_key: bytes, radio):
        self.nom = nom
        self.dev_eui, self.join_eui, self.app_key = dev_eui, join_eui, app_key
        self.radio = radio
        self.log = logging.getLogger(nom)

        # État de la session (rempli par le Join)
        self.dev_addr = None
        self.nwk_skey = self.app_skey = None
        self.fcnt_up = 0          # compteur des trames envoyées
        self.fcnt_down = -1       # dernier compteur reçu du réseau
        self.ack_a_envoyer = False
        self.reponses_mac = b""

    @property
    def connecte(self) -> bool:
        return self.dev_addr is not None

    # --- Activation OTAA ------------------------------------------------------

    def rejoindre(self, tentatives: int = 5) -> bool:
        for essai in range(1, tentatives + 1):
            dev_nonce = random.randint(0, 0xFFFF)  # LoRaWAN 1.0.3 : nombre aléatoire
            self.log.info("Join Request (essai %d, DevNonce=%04X)", essai, dev_nonce)
            self.radio.envoyer(construire_join_request(self.app_key, self.join_eui, self.dev_eui, dev_nonce))

            for trame in self.radio.recevoir(ECOUTE_JOIN):
                if trame[0] != JOIN_ACCEPT:
                    continue
                try:
                    accept = lire_join_accept(self.app_key, trame)
                except MicInvalide:
                    continue  # Join Accept destiné à un autre capteur
                self.dev_addr = accept["dev_addr"]
                self.nwk_skey, self.app_skey = deriver_cles_session(
                    self.app_key, accept["app_nonce"], accept["net_id"], dev_nonce)
                self.fcnt_up, self.fcnt_down = 0, -1
                self.log.info("Join accepté : DevAddr=%s", self.dev_addr.hex().upper())
                return True
            self.log.warning("Pas de Join Accept")
        return False

    # --- Échange de données ---------------------------------------------------

    def envoyer(self, fport: int, payload: bytes) -> list[tuple[int, bytes]]:
        """Envoie un uplink, écoute la réponse, renvoie les downlinks applicatifs [(fport, données)]."""
        fopts = self.reponses_mac[:TAILLE_MAX_FOPTS]
        fctrl = 0x20 if self.ack_a_envoyer else 0x00   # bit ACK
        trame = construire_trame(self.nwk_skey, self.app_skey, self.dev_addr, self.fcnt_up,
                                 fport, payload, UNCONFIRMED_UP, fctrl, fopts)
        self.radio.envoyer(trame)
        self.log.debug("uplink FCnt=%d FPort=%d (%d octets)", self.fcnt_up, fport, len(payload))
        self.fcnt_up += 1
        self.reponses_mac, self.ack_a_envoyer = b"", False

        recus = []
        for trame in self.radio.recevoir(ECOUTE_DONNEES):
            resultat = self._lire_downlink(trame)
            if resultat is not None:
                recus.append(resultat)
        return recus

    def _lire_downlink(self, trame: bytes):
        if trame[0] not in (UNCONFIRMED_DOWN, CONFIRMED_DOWN) or len(trame) < 12:
            return None
        if inverser(trame[1:5]) != self.dev_addr:
            return None  # trame pour un autre capteur
        try:
            infos = lire_trame(self.nwk_skey, self.app_skey, trame)
        except MicInvalide:
            self.log.warning("downlink rejeté : MIC invalide")
            return None
        if infos["fcnt"] <= self.fcnt_down:
            self.log.warning("downlink rejeté : FCnt %d déjà vu (rejeu ?)", infos["fcnt"])
            return None
        self.fcnt_down = infos["fcnt"]

        if trame[0] == CONFIRMED_DOWN:
            self.ack_a_envoyer = True
        # Commandes MAC : dans FOpts, ou dans le payload si FPort = 0
        self.reponses_mac += repondre_commandes_mac(infos["fopts"])
        if infos["fport"] == 0:
            self.reponses_mac += repondre_commandes_mac(infos["payload"])
            return None
        if infos["fport"] is None:
            return None
        self.log.info("downlink FPort=%d : %s", infos["fport"], infos["payload"].hex())
        return infos["fport"], infos["payload"]
