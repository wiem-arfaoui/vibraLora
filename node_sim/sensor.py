"""Capteur de vibration simulé d'une pompe (couche 1).

Le capteur rejoue un enregistrement CWRU et fonctionne en deux modes :
- NORMAL     : toutes les `periode` secondes, il calcule un résumé de
               19 octets (RMS, crête, facteur de crête, Kurtosis, température).
- DIAGNOSTIC : sur ordre du serveur (downlink), il envoie un bloc de signal
               brut en fragments numérotés, puis revient en mode NORMAL.

Lancement (depuis la racine du dépôt, la passerelle simulée doit tourner) :
    python -m node_sim.sensor --pompe 1 --etat sain --charge 0
Les clés sont lues dans .env (POMPE1_DEV_EUI, POMPE1_APP_KEY, ...).
"""

import argparse
import logging
import os
import time
from pathlib import Path

import numpy as np

from node_sim.cwru import ETATS, FREQ_ECHANTILLONNAGE, charger_signal
from node_sim.noeud import Noeud
from node_sim.payload import (CMD_MODE_DIAGNOSTIC, CMD_MODE_NORMAL, FPORT_COMMANDE,
                              FPORT_FRAGMENT, FPORT_RESUME, TAILLE_BLOC,
                              encoder_resume, fragmenter)
from node_sim.radio import Radio
from processor.features import indicateurs_temporels

NORMAL = "NORMAL"
DIAGNOSTIC = "DIAGNOSTIC"

TAILLE_FENETRE = FREQ_ECHANTILLONNAGE  # 1 s de signal par résumé


class Capteur:
    """Logique applicative du capteur (indépendante du réseau)."""

    def __init__(self, signal: np.ndarray, graine: int | None = None):
        self.signal = signal
        self.position = 0
        self.mode = NORMAL
        self.fragments_a_envoyer = []
        self.numero_bloc = 0
        self.hasard = np.random.default_rng(graine)

    def changer_signal(self, signal: np.ndarray) -> None:
        """Change l'état de la pompe rejouée (utile pour les scénarios de démo)."""
        self.signal, self.position = signal, 0

    def _lire(self, n: int) -> np.ndarray:
        """Lit les n échantillons suivants en bouclant sur l'enregistrement."""
        indices = (self.position + np.arange(n)) % len(self.signal)
        self.position = (self.position + n) % len(self.signal)
        return self.signal[indices]

    def temperature(self, rms: float) -> float:
        """Température simulée : 40 °C + échauffement lié aux vibrations + bruit."""
        return 40 + 30 * max(0.0, rms - 0.07) + self.hasard.normal(0, 0.2)

    def prochain_message(self) -> tuple[int, bytes]:
        """(FPort, données) du prochain uplink selon le mode."""
        if self.mode == DIAGNOSTIC and self.fragments_a_envoyer:
            fragment = self.fragments_a_envoyer.pop(0)
            if not self.fragments_a_envoyer:
                self.mode = NORMAL  # bloc terminé : retour automatique en mode normal
            return FPORT_FRAGMENT, fragment

        ind = indicateurs_temporels(self._lire(TAILLE_FENETRE))
        resume = encoder_resume(ind["rms"], ind["crete"], ind["facteur_crete"],
                                ind["kurtosis"], self.temperature(ind["rms"]))
        return FPORT_RESUME, resume

    def traiter_commande(self, fport: int, donnees: bytes) -> None:
        if fport != FPORT_COMMANDE or not donnees:
            return
        if donnees[0] == CMD_MODE_DIAGNOSTIC:
            self.numero_bloc = (self.numero_bloc + 1) % 256
            self.fragments_a_envoyer = fragmenter(self._lire(TAILLE_BLOC), self.numero_bloc)
            self.mode = DIAGNOSTIC
        elif donnees[0] == CMD_MODE_NORMAL:
            self.fragments_a_envoyer = []
            self.mode = NORMAL


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------

def charger_env(chemin: Path = Path(".env")) -> None:
    """Lit un fichier .env simple (CLE=valeur) sans écraser les variables existantes."""
    if not chemin.exists():
        return
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        ligne = ligne.strip()
        if ligne and not ligne.startswith("#") and "=" in ligne:
            cle, valeur = ligne.split("=", 1)
            os.environ.setdefault(cle.strip(), valeur.strip())


def variable(nom: str) -> str:
    valeur = os.environ.get(nom)
    if not valeur:
        raise SystemExit(f"Variable {nom} manquante : complétez le fichier .env (voir .env.example)")
    return valeur


def main() -> None:
    charger_env()
    parser = argparse.ArgumentParser(description="Capteur de vibration LoRaWAN simulé")
    parser.add_argument("--pompe", type=int, default=1, help="numéro de pompe (1, 2, 3)")
    parser.add_argument("--etat", choices=ETATS, default="sain", help="enregistrement CWRU rejoué")
    parser.add_argument("--charge", type=int, choices=range(4), default=0, help="charge du moteur (HP)")
    parser.add_argument("--periode", type=float, default=10, help="secondes entre deux résumés")
    parser.add_argument("--periode-fragments", type=float, default=1, help="secondes entre deux fragments")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(name)s %(message)s", datefmt="%H:%M:%S")

    prefixe = f"POMPE{args.pompe}_"
    radio = Radio(os.environ.get("PASSERELLE_HOTE", "127.0.0.1"),
                  int(os.environ.get("PASSERELLE_PORT_RADIO", "1681")))
    noeud = Noeud(
        nom=f"pompe{args.pompe}",
        dev_eui=bytes.fromhex(variable(prefixe + "DEV_EUI")),
        join_eui=bytes.fromhex(os.environ.get(prefixe + "JOIN_EUI", "0000000000000000")),
        app_key=bytes.fromhex(variable(prefixe + "APP_KEY")),
        radio=radio,
    )
    signal, vitesse = charger_signal(args.etat, args.charge)
    capteur = Capteur(signal)
    noeud.log.info("rejoue CWRU '%s' %d HP (%.0f tr/min)", args.etat, args.charge, vitesse)

    while not noeud.rejoindre():
        noeud.log.warning("nouvel essai de Join dans 10 s")
        time.sleep(10)

    while True:
        fport, donnees = capteur.prochain_message()
        if fport == FPORT_RESUME:
            noeud.log.info("résumé envoyé (%d octets)", len(donnees))
        else:
            noeud.log.info("fragment %d/%d envoyé", donnees[2] + 1, donnees[3])
        for fport_recu, commande in noeud.envoyer(fport, donnees):
            capteur.traiter_commande(fport_recu, commande)
            noeud.log.info("mode : %s", capteur.mode)
        time.sleep(args.periode_fragments if capteur.mode == DIAGNOSTIC else args.periode)


if __name__ == "__main__":
    main()
