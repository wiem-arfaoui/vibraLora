"""Scénario de démonstration : 3 pompes qui évoluent en même temps.

    pompe1 : saine tout le long (pompe témoin)
    pompe2 : saine -> défaut naissant -> défaut sévère -> retour normal   (bague extérieure)
    pompe3 : saine -> défaut naissant -> défaut sévère -> retour normal   (bague intérieure)

« Retour normal » = le roulement a été remplacé : le capteur relit un signal sain.

Défaut naissant : les données CWRU ne contiennent qu'un défaut déjà bien installé.
On simule un défaut qui commence en ajoutant au signal sain une fraction de la
signature du défaut (10 % ou 30 %). Les indicateurs restent SOUS les seuils
statiques (seule la surveillance dynamique réagit), mais l'analyse d'enveloppe
reconnaît déjà le défaut : c'est tout l'intérêt de la boucle adaptative.
Défaut sévère : l'enregistrement CWRU complet.

La durée de chaque phase est comptée en résumés (mode normal) : les fragments du
mode diagnostic ne comptent pas, une phase ne se termine donc jamais au milieu
d'un bloc. Le moteur de règles apprend sa référence sur les 10 premiers résumés :
la première phase « saine » en contient au moins 12.

Lancement (passerelle simulée, processor et serveurs démarrés) :
    python -m node_sim.scenario
    python -m node_sim.scenario --periode 2 --periode-fragments 0.5   (démo plus courte)
"""

import argparse
import logging
import os
import threading
import time
from dataclasses import dataclass

import numpy as np

from node_sim.cwru import charger_signal
from node_sim.noeud import Noeud
from node_sim.payload import FPORT_RESUME
from node_sim.radio import Radio
from node_sim.sensor import DIAGNOSTIC, Capteur, charger_env, variable

log = logging.getLogger("scenario")


@dataclass
class Phase:
    nom: str
    etat: str          # enregistrement CWRU : "sain", "bague_ext", "bague_int", "bille"
    gravite: float     # 0 = sain, 1 = défaut complet ; entre les deux = défaut naissant
    resumes: int       # durée de la phase en nombre de résumés (0 = jusqu'à la fin)


PHASES = {
    1: [Phase("saine (témoin)", "sain", 0.0, 0)],
    2: [Phase("saine", "sain", 0.0, 12),
        Phase("défaut naissant", "bague_ext", 0.10, 12),
        Phase("défaut sévère", "bague_ext", 1.0, 8),
        Phase("retour normal (roulement remplacé)", "sain", 0.0, 10)],
    3: [Phase("saine", "sain", 0.0, 16),
        Phase("défaut naissant", "bague_int", 0.30, 12),
        Phase("défaut sévère", "bague_int", 1.0, 8),
        Phase("retour normal (roulement remplacé)", "sain", 0.0, 10)],
}


def signal_phase(phase: Phase, charge: int = 0) -> tuple[np.ndarray, float]:
    """Signal rejoué pendant une phase : sain + gravité x signature du défaut."""
    sain, vitesse = charger_signal("sain", charge)
    if phase.gravite == 0:
        return sain, vitesse
    defaut, vitesse = charger_signal(phase.etat, charge)
    if phase.gravite >= 1:
        return defaut, vitesse
    n = min(len(sain), len(defaut))
    return sain[:n] + phase.gravite * defaut[:n], vitesse


class Deroulement:
    """Avance dans les phases d'une pompe ; indépendant du réseau (testable seul)."""

    def __init__(self, numero: int, capteur: Capteur, charge: int = 0):
        self.numero, self.capteur, self.charge = numero, capteur, charge
        self.phases = PHASES[numero]
        self.index = -1
        self.resumes_dans_phase = 0
        self.passer_a(0)

    @property
    def phase(self) -> Phase:
        return self.phases[self.index]

    @property
    def termine(self) -> bool:
        derniere = self.index == len(self.phases) - 1
        return derniere and self.phase.resumes and self.resumes_dans_phase >= self.phase.resumes

    def passer_a(self, index: int) -> None:
        self.index, self.resumes_dans_phase = index, 0
        signal, _ = signal_phase(self.phase, self.charge)
        self.capteur.changer_signal(signal)
        log.info("pompe%d : phase %d/%d « %s »", self.numero, index + 1, len(self.phases), self.phase.nom)

    def apres_message(self, fport: int) -> None:
        """À appeler après chaque uplink : compte les résumés et change de phase."""
        if fport == FPORT_RESUME:
            self.resumes_dans_phase += 1
        fin_de_phase = self.phase.resumes and self.resumes_dans_phase >= self.phase.resumes
        if fin_de_phase and self.capteur.mode != DIAGNOSTIC and self.index < len(self.phases) - 1:
            self.passer_a(self.index + 1)


class PompeSimulee(threading.Thread):
    """Une pompe complète : capteur + nœud LoRaWAN + déroulement du scénario."""

    def __init__(self, numero: int, periode: float, periode_fragments: float, arret: threading.Event,
                 charge: int = 0, continuer: bool = True):
        super().__init__(name=f"pompe{numero}", daemon=True)
        self.numero, self.periode, self.periode_fragments, self.arret = numero, periode, periode_fragments, arret
        self.continuer = continuer   # True : après la dernière phase, la pompe continue d'émettre (démo)
        self.fini = False            # True quand toutes les phases ont été jouées
        prefixe = f"POMPE{numero}_"
        radio = Radio(os.environ.get("PASSERELLE_HOTE", "127.0.0.1"),
                      int(os.environ.get("PASSERELLE_PORT_RADIO", "1681")))
        self.noeud = Noeud(f"pompe{numero}", bytes.fromhex(variable(prefixe + "DEV_EUI")),
                           bytes.fromhex(os.environ.get(prefixe + "JOIN_EUI", "0000000000000000")),
                           bytes.fromhex(variable(prefixe + "APP_KEY")), radio)
        self.capteur = Capteur(np.zeros(1), graine=numero)
        self.deroulement = Deroulement(numero, self.capteur, charge)
        self.messages = 0

    def run(self) -> None:
        while not self.noeud.rejoindre():
            if self.arret.wait(10):
                return
        while not self.arret.is_set():
            if self.deroulement.termine and not self.fini:
                self.fini = True
                self.noeud.log.info("scénario terminé (%d messages)%s", self.messages,
                                    " : la pompe continue en mode sain" if self.continuer else "")
                if not self.continuer:
                    break
            fport, donnees = self.capteur.prochain_message()
            for fport_recu, commande in self.noeud.envoyer(fport, donnees):
                self.capteur.traiter_commande(fport_recu, commande)
                self.noeud.log.info("ordre reçu -> mode %s", self.capteur.mode)
            self.messages += 1
            self.deroulement.apres_message(fport)
            self.arret.wait(self.periode_fragments if self.capteur.mode == DIAGNOSTIC else self.periode)


def lancer(numeros=(1, 2, 3), periode: float = 3, periode_fragments: float = 0.5,
           arret: threading.Event | None = None, continuer: bool = True) -> list[PompeSimulee]:
    """Démarre les pompes du scénario (threads).

    continuer=True (démo) : une fois le scénario joué, les pompes restent saines et
    continuent d'émettre jusqu'à l'arrêt. continuer=False (test) : elles s'arrêtent.
    """
    arret = arret or threading.Event()
    pompes = [PompeSimulee(n, periode, periode_fragments, arret, continuer=continuer) for n in numeros]
    for p in pompes:
        p.start()
    return pompes


def main() -> None:
    charger_env()
    parser = argparse.ArgumentParser(description="Scénario de démo : 3 pompes")
    parser.add_argument("--periode", type=float, default=3, help="secondes entre deux résumés")
    parser.add_argument("--periode-fragments", type=float, default=0.5, help="secondes entre deux fragments")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)-9s %(message)s", datefmt="%H:%M:%S")

    arret = threading.Event()
    pompes = lancer(periode=args.periode, periode_fragments=args.periode_fragments, arret=arret)
    try:
        # Le scénario est fini quand les pompes 2 et 3 ont parcouru toutes leurs phases
        while not all(p.fini for p in pompes if p.numero != 1):
            time.sleep(1)
        log.info("scénario terminé : les 3 pompes continuent en mode sain, Ctrl+C pour arrêter")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        arret.set()


if __name__ == "__main__":
    main()
