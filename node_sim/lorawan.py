"""LoRaWAN 1.0.3 côté capteur : construction et lecture des trames.

Ce module joue le rôle de la « sécurité embarquée » du capteur :
- Join Request / Join Accept (activation OTAA) signés avec l'AppKey ;
- dérivation des clés de session NwkSKey (intégrité) et AppSKey (chiffrement) ;
- chiffrement AES-128 du FRMPayload et calcul du MIC en AES-CMAC ;
- compteur de trames FCnt.

Conventions :
- les identifiants (DevEUI, JoinEUI, DevAddr) sont passés en bytes dans
  l'ordre affiché par ChirpStack (big-endian) ; ils sont inversés
  (little-endian) dans la trame, comme l'exige la spécification ;
- les clés sont des bytes de 16 octets.

Référence : LoRaWAN 1.0.3 Specification, sections 4 et 6.
"""

from Crypto.Cipher import AES
from Crypto.Hash import CMAC

# Type de message (champ MHDR, 1er octet de la trame)
JOIN_REQUEST = 0x00
JOIN_ACCEPT = 0x20
UNCONFIRMED_UP = 0x40
UNCONFIRMED_DOWN = 0x60
CONFIRMED_UP = 0x80
CONFIRMED_DOWN = 0xA0

UPLINK = 0    # sens capteur -> réseau
DOWNLINK = 1  # sens réseau -> capteur


class MicInvalide(ValueError):
    """Le MIC ne correspond pas : trame falsifiée ou mauvaise clé."""


# ---------------------------------------------------------------------------
# Briques cryptographiques
# ---------------------------------------------------------------------------

def aes_chiffrer(cle: bytes, donnees: bytes) -> bytes:
    """AES-128 en mode ECB (bloc par bloc), comme dans la spécification."""
    return AES.new(cle, AES.MODE_ECB).encrypt(donnees)


def aes_dechiffrer(cle: bytes, donnees: bytes) -> bytes:
    return AES.new(cle, AES.MODE_ECB).decrypt(donnees)


def calculer_mic(cle: bytes, donnees: bytes) -> bytes:
    """MIC = 4 premiers octets de l'AES-CMAC."""
    cmac = CMAC.new(cle, ciphermod=AES)
    cmac.update(donnees)
    return cmac.digest()[:4]


def inverser(octets: bytes) -> bytes:
    """Big-endian <-> little-endian."""
    return octets[::-1]


# ---------------------------------------------------------------------------
# Activation OTAA
# ---------------------------------------------------------------------------

def construire_join_request(app_key: bytes, join_eui: bytes, dev_eui: bytes, dev_nonce: int) -> bytes:
    """Join Request : MHDR | JoinEUI | DevEUI | DevNonce | MIC (23 octets)."""
    message = (
        bytes([JOIN_REQUEST])
        + inverser(join_eui)
        + inverser(dev_eui)
        + dev_nonce.to_bytes(2, "little")
    )
    return message + calculer_mic(app_key, message)


def lire_join_accept(app_key: bytes, trame: bytes) -> dict:
    """Déchiffre et vérifie un Join Accept.

    Astuce de la spécification : le serveur « déchiffre » avec AES pour
    produire le Join Accept, donc le capteur le « chiffre » pour le lire.
    """
    if trame[0] != JOIN_ACCEPT:
        raise ValueError("ce n'est pas un Join Accept")
    clair = aes_chiffrer(app_key, trame[1:])
    contenu, mic = clair[:-4], clair[-4:]
    if calculer_mic(app_key, trame[:1] + contenu) != mic:
        raise MicInvalide("MIC du Join Accept invalide (mauvaise AppKey ?)")
    return {
        "app_nonce": contenu[0:3],                # tel que reçu (little-endian)
        "net_id": contenu[3:6],                   # tel que reçu (little-endian)
        "dev_addr": inverser(contenu[6:10]),      # big-endian, comme dans ChirpStack
        "dl_settings": contenu[10],
        "rx_delay": contenu[11],
        "cf_list": contenu[12:],                  # canaux supplémentaires EU868 (optionnel)
    }


def deriver_cles_session(app_key: bytes, app_nonce: bytes, net_id: bytes, dev_nonce: int) -> tuple[bytes, bytes]:
    """Calcule (NwkSKey, AppSKey) à partir de l'AppKey. L'AppKey ne circule jamais.

    Clé = AES(AppKey, préfixe | AppNonce | NetID | DevNonce | zéros)
    avec préfixe 0x01 pour NwkSKey et 0x02 pour AppSKey.
    """
    base = app_nonce + net_id + dev_nonce.to_bytes(2, "little")
    bourrage = bytes(16 - 1 - len(base))
    nwk_skey = aes_chiffrer(app_key, b"\x01" + base + bourrage)
    app_skey = aes_chiffrer(app_key, b"\x02" + base + bourrage)
    return nwk_skey, app_skey


# ---------------------------------------------------------------------------
# Trames de données (uplink et downlink)
# ---------------------------------------------------------------------------

def _bloc(prefixe: int, sens: int, dev_addr: bytes, fcnt: int, dernier: int) -> bytes:
    """Bloc de 16 octets utilisé pour le chiffrement (A_i) et le MIC (B0)."""
    return (
        bytes([prefixe, 0, 0, 0, 0, sens])
        + inverser(dev_addr)
        + fcnt.to_bytes(4, "little")
        + bytes([0, dernier])
    )


def chiffrer_payload(cle: bytes, dev_addr: bytes, fcnt: int, sens: int, payload: bytes) -> bytes:
    """Chiffre (ou déchiffre : c'est la même opération) le FRMPayload.

    On génère une suite de blocs S_i = AES(clé, A_i) et on fait un XOR
    avec les données (principe du mode compteur).
    """
    resultat = bytearray()
    for debut in range(0, len(payload), 16):
        numero_bloc = debut // 16 + 1
        s = aes_chiffrer(cle, _bloc(0x01, sens, dev_addr, fcnt, numero_bloc))
        morceau = payload[debut:debut + 16]
        resultat += bytes(a ^ b for a, b in zip(morceau, s))
    return bytes(resultat)


def mic_donnees(nwk_skey: bytes, dev_addr: bytes, fcnt: int, sens: int, message: bytes) -> bytes:
    """MIC d'une trame de données : AES-CMAC(NwkSKey, B0 | message)."""
    b0 = _bloc(0x49, sens, dev_addr, fcnt, len(message))
    return calculer_mic(nwk_skey, b0 + message)


def construire_trame(nwk_skey: bytes, app_skey: bytes, dev_addr: bytes, fcnt: int,
                     fport: int, payload: bytes, mhdr: int = UNCONFIRMED_UP,
                     fctrl: int = 0x00, fopts: bytes = b"") -> bytes:
    """Trame de données : MHDR | DevAddr | FCtrl | FCnt | FOpts | FPort | FRMPayload chiffré | MIC.

    FPort 0 = commandes MAC (chiffrées avec NwkSKey), FPort >= 1 = données (AppSKey).
    """
    sens = UPLINK if mhdr in (UNCONFIRMED_UP, CONFIRMED_UP) else DOWNLINK
    cle = nwk_skey if fport == 0 else app_skey
    fctrl = (fctrl & 0xF0) | len(fopts)
    message = (
        bytes([mhdr])
        + inverser(dev_addr)
        + bytes([fctrl])
        + (fcnt & 0xFFFF).to_bytes(2, "little")   # seuls les 16 bits de poids faible sont transmis
        + fopts
        + bytes([fport])
        + chiffrer_payload(cle, dev_addr, fcnt, sens, payload)
    )
    return message + mic_donnees(nwk_skey, dev_addr, fcnt, sens, message)


def construire_uplink(nwk_skey: bytes, app_skey: bytes, dev_addr: bytes, fcnt: int,
                      fport: int, payload: bytes, confirme: bool = False) -> bytes:
    mhdr = CONFIRMED_UP if confirme else UNCONFIRMED_UP
    return construire_trame(nwk_skey, app_skey, dev_addr, fcnt, fport, payload, mhdr)


def lire_trame(nwk_skey: bytes, app_skey: bytes, trame: bytes, fcnt_haut: int = 0) -> dict:
    """Vérifie le MIC puis déchiffre une trame de données (uplink ou downlink).

    fcnt_haut : 16 bits de poids fort du compteur, connus du récepteur
    (0 tant que moins de 65 536 trames ont été échangées).
    """
    mhdr = trame[0]
    if mhdr not in (UNCONFIRMED_UP, CONFIRMED_UP, UNCONFIRMED_DOWN, CONFIRMED_DOWN):
        raise ValueError(f"type de trame non géré : {mhdr:#04x}")
    sens = UPLINK if mhdr in (UNCONFIRMED_UP, CONFIRMED_UP) else DOWNLINK

    message, mic = trame[:-4], trame[-4:]
    dev_addr = inverser(message[1:5])
    fctrl = message[5]
    fcnt = (fcnt_haut << 16) | int.from_bytes(message[6:8], "little")
    taille_fopts = fctrl & 0x0F
    fopts = message[8:8 + taille_fopts]
    reste = message[8 + taille_fopts:]

    if mic_donnees(nwk_skey, dev_addr, fcnt, sens, message) != mic:
        raise MicInvalide("MIC invalide : trame modifiée ou mauvaise clé")

    fport = reste[0] if reste else None
    payload = b""
    if fport is not None:
        cle = nwk_skey if fport == 0 else app_skey
        payload = chiffrer_payload(cle, dev_addr, fcnt, sens, reste[1:])

    return {
        "mhdr": mhdr,
        "dev_addr": dev_addr,
        "fctrl": fctrl,
        "ack": bool(fctrl & 0x20),
        "fcnt": fcnt,
        "fopts": fopts,
        "fport": fport,
        "payload": payload,
    }


# ---------------------------------------------------------------------------
# Commandes MAC (gestion du réseau, envoyées par ChirpStack)
# ---------------------------------------------------------------------------

# Taille (octets) des paramètres de chaque commande reçue du serveur
TAILLE_COMMANDES_MAC = {
    0x02: 2,  # LinkCheckAns
    0x03: 4,  # LinkADRReq
    0x04: 1,  # DutyCycleReq
    0x05: 4,  # RXParamSetupReq
    0x06: 0,  # DevStatusReq
    0x07: 5,  # NewChannelReq
    0x08: 1,  # RXTimingSetupReq
    0x09: 1,  # TxParamSetupReq
    0x0A: 4,  # DlChannelReq
    0x0D: 5,  # DeviceTimeAns
}

# Réponse du capteur : on accepte tout (le capteur simulé n'a pas de vraie radio)
REPONSES_MAC = {
    0x03: b"\x03\x07",   # LinkADRAns : puissance, débit et canaux acceptés
    0x04: b"\x04",       # DutyCycleAns
    0x05: b"\x05\x07",   # RXParamSetupAns : tout accepté
    0x07: b"\x07\x03",   # NewChannelAns : canal accepté
    0x08: b"\x08",       # RXTimingSetupAns
    0x09: b"\x09",       # TxParamSetupAns
    0x0A: b"\x0A\x03",   # DlChannelAns
}


def repondre_commandes_mac(commandes: bytes, batterie: int = 254, marge_snr: int = 10) -> bytes:
    """Lit les commandes MAC reçues et prépare les réponses (à mettre dans FOpts).

    batterie : 1-254 (254 = pleine), marge_snr : en dB.
    """
    reponses = b""
    i = 0
    while i < len(commandes):
        cid = commandes[i]
        if cid not in TAILLE_COMMANDES_MAC:
            break  # commande inconnue : on ne peut pas lire la suite
        if cid == 0x06:  # DevStatusReq -> DevStatusAns
            reponses += bytes([0x06, batterie, marge_snr & 0x3F])
        elif cid in REPONSES_MAC:
            reponses += REPONSES_MAC[cid]
        i += 1 + TAILLE_COMMANDES_MAC[cid]
    return reponses
