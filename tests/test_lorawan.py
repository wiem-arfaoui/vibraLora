"""Tests de la cryptographie LoRaWAN du capteur simulé.

Le « serveur » ici est une imitation minimale de ChirpStack, juste pour
vérifier que le capteur et le réseau se comprennent, et que le rejeu et
la falsification sont bien détectables.
"""

import pytest

from node_sim.lorawan import (CONFIRMED_DOWN, JOIN_ACCEPT, MicInvalide,
                              aes_dechiffrer, calculer_mic, construire_join_request,
                              construire_trame, construire_uplink,
                              deriver_cles_session, inverser, lire_join_accept,
                              lire_trame)

APP_KEY = bytes.fromhex("2B7E151628AED2A6ABF7158809CF4F3C")
JOIN_EUI = bytes.fromhex("0000000000000000")
DEV_EUI = bytes.fromhex("70B3D57ED0000001")


# --- Imitation du serveur réseau -------------------------------------------

def serveur_join_accept(app_key, app_nonce, net_id, dev_addr):
    contenu = app_nonce + net_id + inverser(dev_addr) + bytes([0x00, 0x01])
    mic = calculer_mic(app_key, bytes([JOIN_ACCEPT]) + contenu)
    # Le serveur utilise AES « déchiffrer » pour produire le Join Accept
    return bytes([JOIN_ACCEPT]) + aes_dechiffrer(app_key, contenu + mic)


class ServeurSimple:
    """Vérifie le MIC et refuse un FCnt déjà vu, comme ChirpStack."""

    def __init__(self, nwk_skey, app_skey):
        self.nwk_skey, self.app_skey = nwk_skey, app_skey
        self.dernier_fcnt = -1

    def recevoir(self, trame):
        infos = lire_trame(self.nwk_skey, self.app_skey, trame)  # lève MicInvalide
        if infos["fcnt"] <= self.dernier_fcnt:
            raise ValueError("rejeu détecté : FCnt déjà vu")
        self.dernier_fcnt = infos["fcnt"]
        return infos["payload"]


# --- Tests ------------------------------------------------------------------

def test_vecteur_connu():
    # Trame publique (bibliothèque lora-packet) : payload "test"
    trame = bytes.fromhex("40F17DBE4900020001954378762B11FF0D")
    nwk_skey = bytes.fromhex("44024241ed4ce9a68c6a8bc055233fd3")
    app_skey = bytes.fromhex("ec925802ae430ca77fd3dd73cb2cc588")
    infos = lire_trame(nwk_skey, app_skey, trame)
    assert infos["dev_addr"] == bytes.fromhex("49BE7DF1")
    assert infos["fcnt"] == 2
    assert infos["fport"] == 1
    assert infos["payload"] == b"test"
    # Et on sait reconstruire exactement la même trame
    assert construire_uplink(nwk_skey, app_skey, infos["dev_addr"], 2, 1, b"test") == trame


def test_join_request_format():
    trame = construire_join_request(APP_KEY, JOIN_EUI, DEV_EUI, dev_nonce=0x1234)
    assert len(trame) == 23
    assert trame[0] == 0x00
    assert trame[9:17] == inverser(DEV_EUI)       # DevEUI en little-endian
    assert calculer_mic(APP_KEY, trame[:-4]) == trame[-4:]


def test_join_accept_et_cles_de_session():
    dev_addr = bytes.fromhex("01ABCDEF")
    app_nonce, net_id = bytes.fromhex("A1B2C3"), bytes.fromhex("000000")
    trame = serveur_join_accept(APP_KEY, app_nonce, net_id, dev_addr)

    infos = lire_join_accept(APP_KEY, trame)
    assert infos["dev_addr"] == dev_addr
    assert infos["app_nonce"] == app_nonce

    nwk_skey, app_skey = deriver_cles_session(APP_KEY, app_nonce, net_id, 0x1234)
    assert len(nwk_skey) == len(app_skey) == 16
    assert nwk_skey != app_skey


def test_join_accept_mauvaise_cle_refuse():
    trame = serveur_join_accept(APP_KEY, b"\x01\x02\x03", b"\x00\x00\x00", b"\x01\x02\x03\x04")
    with pytest.raises(MicInvalide):
        lire_join_accept(bytes(16), trame)


def _session():
    return deriver_cles_session(APP_KEY, bytes.fromhex("A1B2C3"), bytes(3), 0x1234)


def test_uplink_chiffre_et_relu():
    nwk_skey, app_skey = _session()
    dev_addr = bytes.fromhex("01ABCDEF")
    donnees = b"resume de 19 octets"
    trame = construire_uplink(nwk_skey, app_skey, dev_addr, fcnt=5, fport=1, payload=donnees)
    assert donnees not in trame                      # le contenu est bien chiffré
    assert ServeurSimple(nwk_skey, app_skey).recevoir(trame) == donnees


def test_attaque_par_rejeu_rejetee():
    nwk_skey, app_skey = _session()
    serveur = ServeurSimple(nwk_skey, app_skey)
    trame = construire_uplink(nwk_skey, app_skey, b"\x01\x02\x03\x04", fcnt=1, fport=1, payload=b"ok")
    serveur.recevoir(trame)
    with pytest.raises(ValueError, match="rejeu"):
        serveur.recevoir(trame)  # même trame renvoyée par l'attaquant


def test_trame_falsifiee_rejetee():
    nwk_skey, app_skey = _session()
    trame = bytearray(construire_uplink(nwk_skey, app_skey, b"\x01\x02\x03\x04", fcnt=1, fport=1, payload=b"ok"))
    trame[10] ^= 0xFF  # l'attaquant modifie un octet du payload
    with pytest.raises(MicInvalide):
        ServeurSimple(nwk_skey, app_skey).recevoir(bytes(trame))


def test_downlink_lu_par_le_capteur():
    nwk_skey, app_skey = _session()
    dev_addr = b"\x01\x02\x03\x04"
    ordre = b"\x10\x01"  # exemple : « passe en mode diagnostic »
    trame = construire_trame(nwk_skey, app_skey, dev_addr, fcnt=0, fport=10,
                             payload=ordre, mhdr=CONFIRMED_DOWN)
    infos = lire_trame(nwk_skey, app_skey, trame)
    assert infos["payload"] == ordre
    assert infos["fport"] == 10


def test_reponses_commandes_mac():
    from node_sim.lorawan import repondre_commandes_mac
    # LinkADRReq (4 octets de paramètres) puis DevStatusReq (aucun paramètre)
    commandes = bytes([0x03, 0x50, 0x07, 0x00, 0x01, 0x06])
    assert repondre_commandes_mac(commandes) == bytes([0x03, 0x07, 0x06, 254, 10])
