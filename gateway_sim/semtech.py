"""Protocole UDP Semtech (« packet forwarder ») entre passerelle et serveur.

Chaque paquet UDP commence par 4 octets :
    version (2) | jeton aléatoire (2 octets) | identifiant du type de paquet
puis, selon le type, l'EUI de la passerelle (8 octets) et/ou du JSON.

    passerelle -> serveur : PUSH_DATA (trames reçues), PULL_DATA (« je suis là »),
                            TX_ACK (downlink bien émis)
    serveur -> passerelle : PUSH_ACK, PULL_ACK, PULL_RESP (downlink à émettre)

Le serveur répond aux PULL_DATA par l'adresse/port d'où ils viennent : c'est
ainsi qu'il sait où envoyer les PULL_RESP (la passerelle peut être derrière un NAT).
"""

import base64
import json
import os
from datetime import datetime, timezone

VERSION = 2

PUSH_DATA = 0x00
PUSH_ACK = 0x01
PULL_DATA = 0x02
PULL_RESP = 0x03
PULL_ACK = 0x04
TX_ACK = 0x05

NOMS = {PUSH_DATA: "PUSH_DATA", PUSH_ACK: "PUSH_ACK", PULL_DATA: "PULL_DATA",
        PULL_RESP: "PULL_RESP", PULL_ACK: "PULL_ACK", TX_ACK: "TX_ACK"}


def nouveau_jeton() -> bytes:
    return os.urandom(2)


def paquet(type_paquet: int, gateway_eui: bytes | None = None, contenu: dict | None = None,
           jeton: bytes | None = None) -> bytes:
    """Assemble un paquet Semtech."""
    octets = bytes([VERSION]) + (jeton or nouveau_jeton()) + bytes([type_paquet])
    if gateway_eui is not None:
        octets += gateway_eui
    if contenu is not None:
        octets += json.dumps(contenu, separators=(",", ":")).encode()
    return octets


def lire_paquet(octets: bytes) -> dict:
    """Découpe un paquet Semtech -> {type, jeton, eui, json}."""
    if len(octets) < 4 or octets[0] != VERSION:
        raise ValueError("paquet Semtech invalide")
    type_paquet = octets[3]
    reste = octets[4:]
    eui = None
    if type_paquet in (PUSH_DATA, PULL_DATA, TX_ACK):   # paquets envoyés par la passerelle
        eui, reste = reste[:8], reste[8:]
    return {
        "type": type_paquet,
        "jeton": octets[1:3],
        "eui": eui,
        "json": json.loads(reste) if reste else None,
    }


def rxpk(trame: bytes, tmst: int, freq: float, datr: str, rssi: float, snr: float) -> dict:
    """Description d'une trame reçue par la radio (champ "rxpk" du PUSH_DATA)."""
    return {
        "time": datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "tmst": tmst,          # horloge interne de la passerelle (µs)
        "chan": 0,
        "rfch": 0,
        "freq": freq,          # MHz
        "stat": 1,             # CRC correct
        "modu": "LORA",
        "datr": datr,          # ex. "SF7BW125"
        "codr": "4/5",
        "rssi": round(rssi),   # dBm
        "lsnr": round(snr, 1), # dB
        "size": len(trame),
        "data": base64.b64encode(trame).decode(),
    }


def stat(recus: int, transmis: int, emis: int) -> dict:
    """Statistiques de la passerelle (champ "stat" du PUSH_DATA)."""
    return {
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S GMT"),
        "rxnb": recus, "rxok": recus, "rxfw": transmis,
        "ackr": 100.0, "dwnb": emis, "txnb": emis,
    }
