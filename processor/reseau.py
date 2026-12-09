"""Indicateurs réseau LoRa : temps d'antenne (time on air).

Formule de la note Semtech AN1200.13 (modulation LoRa, en-tête explicite, CRC activé).
Sert au tableau de bord (état réseau) et à justifier le mode « résumé » :
un résumé occupe la radio bien moins longtemps qu'un bloc de signal brut.
"""

import math

TAILLE_ENTETE_LORAWAN = 13  # MHDR (1) + FHDR sans FOpts (7) + FPort (1) + MIC (4)


def temps_antenne(taille_phy: int, sf: int = 7, bw: int = 125_000, cr: int = 1, preambule: int = 8) -> float:
    """Durée d'émission (secondes) d'une trame de `taille_phy` octets.

    cr = 1 pour un taux de codage 4/5 (2 pour 4/6, ...).
    """
    t_symbole = (2 ** sf) / bw
    optimisation = 1 if (sf >= 11 and bw == 125_000) else 0   # Low Data Rate Optimize
    t_preambule = (preambule + 4.25) * t_symbole
    numerateur = 8 * taille_phy - 4 * sf + 28 + 16   # CRC activé, en-tête explicite
    symboles = 8 + max(math.ceil(numerateur / (4 * (sf - 2 * optimisation))) * (cr + 4), 0)
    return t_preambule + symboles * t_symbole
