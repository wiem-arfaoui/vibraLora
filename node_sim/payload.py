"""Format des données applicatives (FRMPayload) échangées avec le capteur.

1) Mode normal : un résumé de 19 octets (FPort 1)

    octet  0      : type de message (0x01 = résumé)
    octets 1-4    : RMS              (float32, g)
    octets 5-8    : valeur crête     (float32, g)
    octets 9-12   : facteur de crête (float32)
    octets 13-16  : Kurtosis         (float32)
    octets 17-18  : température      (int16, centièmes de °C)

2) Mode diagnostic : un bloc de signal brut découpé en fragments (FPort 2)

    octet  0      : type de message (0x02 = fragment)
    octet  1      : numéro du bloc (0-255, change à chaque nouveau bloc)
    octet  2      : numéro du fragment (0, 1, 2, ...)
    octet  3      : nombre total de fragments du bloc
    octets 4-...  : échantillons int16 (1 unité = 1/4096 g, donc ±8 g max)

   100 échantillons par fragment -> 4 + 200 = 204 octets (< 222, limite EU868 en DR5).
   Un bloc de 4096 échantillons (0,34 s à 12 kHz) fait 41 fragments.

3) Commandes downlink du serveur (FPort 10) : 1 octet
    0x00 = revenir en mode normal, 0x01 = passer en mode diagnostic

Tous les nombres sont en big-endian (ordre réseau), d'où le '>' dans struct.
Le décodage côté serveur est dans processor/decoder.py.
"""

import struct

import numpy as np

# --- Résumé (mode normal) ---------------------------------------------------
TYPE_RESUME = 0x01
FPORT_RESUME = 1
FORMAT_RESUME = ">Bffffh"
TAILLE_RESUME = struct.calcsize(FORMAT_RESUME)  # 19 octets

# --- Fragments (mode diagnostic) --------------------------------------------
TYPE_FRAGMENT = 0x02
FPORT_FRAGMENT = 2
FORMAT_ENTETE_FRAGMENT = ">BBBB"
ECHELLE = 4096                  # 1 g = 4096 unités int16
ECHANTILLONS_PAR_FRAGMENT = 100
TAILLE_BLOC = 4096              # échantillons envoyés par diagnostic

# --- Commandes downlink -----------------------------------------------------
FPORT_COMMANDE = 10
CMD_MODE_NORMAL = 0x00
CMD_MODE_DIAGNOSTIC = 0x01


def encoder_resume(rms: float, crete: float, facteur_crete: float,
                   kurtosis: float, temperature: float) -> bytes:
    """Construit le résumé binaire de 19 octets."""
    return struct.pack(
        FORMAT_RESUME,
        TYPE_RESUME,
        rms,
        crete,
        facteur_crete,
        kurtosis,
        round(temperature * 100),
    )


def fragmenter(signal: np.ndarray, numero_bloc: int) -> list[bytes]:
    """Découpe un bloc de signal brut en fragments numérotés."""
    entiers = np.clip(np.round(signal * ECHELLE), -32768, 32767).astype(">i2")
    morceaux = [entiers[i:i + ECHANTILLONS_PAR_FRAGMENT]
                for i in range(0, len(entiers), ECHANTILLONS_PAR_FRAGMENT)]
    total = len(morceaux)
    return [
        struct.pack(FORMAT_ENTETE_FRAGMENT, TYPE_FRAGMENT, numero_bloc % 256, index, total)
        + morceau.tobytes()
        for index, morceau in enumerate(morceaux)
    ]
