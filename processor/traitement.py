"""Logique de la couche 4 : que faire de chaque uplink reçu de ChirpStack ?

Pour chaque pompe :
- résumé (FPort 1)  -> moteur de règles -> si l'état passe en SURVEILLANCE
                       ou ALERTE : demander le mode diagnostic (downlink) ;
- fragment (FPort 2) -> réassemblage -> bloc complet : diagnostic
                       (enveloppe + FFT) -> résultat transmis aux règles.

Ce module ne fait ni MQTT ni InfluxDB : il renvoie des « mesures » à
enregistrer et des « downlinks » à envoyer. main.py s'occupe du transport.
Ainsi, toute la logique se teste sans serveur.
"""

import base64
import logging
from dataclasses import dataclass, field

from processor.decoder import (CMD_MODE_DIAGNOSTIC, FPORT_COMMANDE, Reassembleur,
                               decoder_resume)
from processor.diagnosis import diagnostiquer
from processor.reseau import TAILLE_ENTETE_LORAWAN, temps_antenne
from processor.rules import ALERTE, NORMAL, SURVEILLANCE, MoteurRegles

FPORT_RESUME = 1
FPORT_FRAGMENT = 2
FREQ_ECHANTILLONNAGE = 12_000
VITESSE_PAR_DEFAUT = 1797  # tr/min (charge 0 HP)

log = logging.getLogger("traitement")


@dataclass
class Pompe:
    """État suivi pour une pompe (un capteur)."""
    nom: str
    vitesse: float = VITESSE_PAR_DEFAUT
    regles: MoteurRegles = field(default_factory=MoteurRegles)
    reassembleur: Reassembleur = field(default_factory=Reassembleur)
    diagnostic_demande: bool = False
    dernier_diagnostic: dict | None = None


@dataclass
class Resultat:
    """Ce que main.py doit faire après un uplink."""
    mesures: list = field(default_factory=list)    # [(nom_mesure, tags, champs)]
    downlinks: list = field(default_factory=list)  # [(dev_eui, fport, données)]
    spectres: list = field(default_factory=list)   # [(nom_pompe, diagnostic)] pour le tableau de bord


NIVEAUX = {NORMAL: 0, SURVEILLANCE: 1, ALERTE: 2}   # état -> nombre (graphiques Grafana)


def mesures_etat(nom: str, decision) -> list:
    """État courant (à chaque résumé) + entrée du journal d'alarmes si l'état a changé."""
    champs = {"etat": decision.etat, "niveau": NIVEAUX.get(decision.etat, 0),
              "motifs": ",".join(decision.motifs)}
    mesures = [("etat", {"pompe": nom}, champs)]
    if decision.changement:
        mesures.append(("alarme", {"pompe": nom}, dict(champs)))
    return mesures


class Traitement:
    def __init__(self, vitesses: dict | None = None):
        self.pompes = {}
        self.vitesses = vitesses or {}   # nom de pompe -> tr/min

    def pompe(self, nom: str) -> Pompe:
        if nom not in self.pompes:
            self.pompes[nom] = Pompe(nom, self.vitesses.get(nom, VITESSE_PAR_DEFAUT))
        return self.pompes[nom]

    def traiter_uplink(self, evenement: dict) -> Resultat:
        """Traite un événement « up » de ChirpStack v4 (JSON déjà décodé)."""
        resultat = Resultat()
        infos = evenement["deviceInfo"]
        nom, dev_eui = infos["deviceName"], infos["devEui"]
        pompe = self.pompe(nom)
        fport = evenement.get("fPort")
        donnees = base64.b64decode(evenement.get("data", ""))

        resultat.mesures.append(("reseau", {"pompe": nom}, self._etat_reseau(evenement, len(donnees))))

        if fport == FPORT_RESUME:
            self._traiter_resume(pompe, dev_eui, donnees, resultat)
        elif fport == FPORT_FRAGMENT:
            self._traiter_fragment(pompe, donnees, resultat)
        return resultat

    # --- Mode normal ----------------------------------------------------------

    def _traiter_resume(self, pompe: Pompe, dev_eui: str, donnees: bytes, resultat: Resultat):
        resume = decoder_resume(donnees)
        decision = pompe.regles.mettre_a_jour(resume)
        resultat.mesures.append(("vibration", {"pompe": pompe.nom}, resume))
        resultat.mesures += mesures_etat(pompe.nom, decision)
        if decision.changement:
            log.info("%s : %s (%s)", pompe.nom, decision.etat, ", ".join(decision.motifs))

        # Un résumé reçu pendant un diagnostic = le capteur a fini son bloc.
        # S'il manque des fragments, ils ont été perdus : on pourra redemander.
        if pompe.diagnostic_demande and pompe.reassembleur.manquants():
            log.warning("%s : bloc incomplet, fragments perdus %s", pompe.nom, pompe.reassembleur.manquants())
            pompe.diagnostic_demande = False

        besoin_diagnostic = decision.etat in (SURVEILLANCE, ALERTE) and pompe.dernier_diagnostic is None
        if besoin_diagnostic and not pompe.diagnostic_demande:
            log.info("%s : demande du mode diagnostic", pompe.nom)
            resultat.downlinks.append((dev_eui, FPORT_COMMANDE, CMD_MODE_DIAGNOSTIC))
            pompe.diagnostic_demande = True
        if decision.etat not in (SURVEILLANCE, ALERTE):
            pompe.dernier_diagnostic = None   # retour à la normale : nouvel épisode possible

    # --- Mode diagnostic --------------------------------------------------------

    def _traiter_fragment(self, pompe: Pompe, donnees: bytes, resultat: Resultat):
        signal = pompe.reassembleur.ajouter(donnees)
        if signal is None:
            return
        diag = diagnostiquer(signal, FREQ_ECHANTILLONNAGE, pompe.vitesse)
        pompe.diagnostic_demande = False
        pompe.dernier_diagnostic = diag
        log.info("%s : diagnostic -> %s (rapports %s)", pompe.nom, diag["defaut"],
                 {k: round(v, 1) for k, v in diag["rapports"].items()})

        decision = pompe.regles.signaler_diagnostic(diag["defaut_trouve"])
        resultat.mesures.append(("diagnostic", {"pompe": pompe.nom},
                                 {"defaut": diag["defaut"], **{f"rapport_{k}": v for k, v in diag["rapports"].items()}}))
        resultat.spectres.append((pompe.nom, diag))
        if decision is not None:
            resultat.mesures += mesures_etat(pompe.nom, decision)

    # --- État réseau ------------------------------------------------------------

    @staticmethod
    def _etat_reseau(evenement: dict, taille_donnees: int) -> dict:
        rx = (evenement.get("rxInfo") or [{}])[0]
        lora = evenement.get("txInfo", {}).get("modulation", {}).get("lora", {})
        sf = lora.get("spreadingFactor", 7)
        bw = lora.get("bandwidth", 125_000)
        return {
            "rssi": rx.get("rssi"),
            "snr": rx.get("snr"),
            "fcnt": evenement.get("fCnt"),
            "sf": sf,
            "temps_antenne_ms": 1000 * temps_antenne(taille_donnees + TAILLE_ENTETE_LORAWAN, sf, bw),
        }
