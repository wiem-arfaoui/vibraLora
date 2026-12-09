"""Moteur de règles : décide QUAND alerter (couche 4).

Principe, pour chaque pompe :
1. Fenêtre glissante : on travaille sur la moyenne des N derniers résumés,
   pas sur un seul, pour lisser le bruit.
2. Seuil dynamique (détection précoce) : moyenne + 3 écarts-types de la
   période saine de référence de CETTE pompe -> état SURVEILLANCE.
3. Seuil statique (valeur absolue, ex. Kurtosis > 4) -> état ALERTE.
   L'état ALERTE est aussi atteint si le diagnostic (FFT d'enveloppe)
   confirme un défaut pendant la SURVEILLANCE.
4. Hystérésis : on entre dans un état au-dessus du seuil HAUT et on n'en
   sort qu'en dessous du seuil BAS. Ça évite une alerte qui clignote.

    NORMAL  ->  SURVEILLANCE (mode diagnostic demandé)  ->  ALERTE
       ^______________________|___________________________|
                     retour quand les valeurs redescendent
"""

from collections import deque
from dataclasses import dataclass, field

import numpy as np

NORMAL = "NORMAL"
SURVEILLANCE = "SURVEILLANCE"
ALERTE = "ALERTE"

INDICATEURS = ("rms", "kurtosis", "facteur_crete")

# Seuils statiques HAUTS (entrée en ALERTE). Le seuil bas vaut 90 % du haut.
SEUILS_STATIQUES = {
    "rms": 0.30,          # g
    "kurtosis": 4.0,      # ~3 pour un roulement sain
    "facteur_crete": 6.0,
}
MARGE_HYSTERESIS = 0.10

TAILLE_FENETRE = 5      # nombre de résumés moyennés
TAILLE_REFERENCE = 10   # résumés sains utilisés pour apprendre la référence


@dataclass
class Seuils:
    """Seuils haut et bas pour chaque indicateur."""
    haut: dict
    bas: dict


@dataclass
class Decision:
    """Résultat du moteur de règles après un nouveau résumé."""
    etat: str
    changement: bool                 # True si l'état vient de changer
    moyennes: dict                   # moyennes sur la fenêtre glissante
    motifs: list = field(default_factory=list)  # indicateurs au-dessus des seuils


class MoteurRegles:
    """Moteur de règles pour UNE pompe."""

    def __init__(self, taille_fenetre: int = TAILLE_FENETRE,
                 taille_reference: int = TAILLE_REFERENCE):
        self.fenetre = deque(maxlen=taille_fenetre)
        self.taille_reference = taille_reference
        self.reference = []          # résumés sains collectés au démarrage
        self.seuils_dynamiques = None
        self.seuils_statiques = Seuils(
            haut=dict(SEUILS_STATIQUES),
            bas={k: v * (1 - MARGE_HYSTERESIS) for k, v in SEUILS_STATIQUES.items()},
        )
        self.etat = NORMAL
        self.defaut_confirme = False

    # --- Référence saine -----------------------------------------------------

    def apprendre_reference(self, resumes: list[dict]) -> None:
        """Calcule les seuils dynamiques à partir de résumés sains.

        haut = moyenne + 3 écarts-types, bas = moyenne + 2 écarts-types.
        L'écart-type est au minimum 3 % de la moyenne : sinon, une référence
        très stable donnerait des seuils trop serrés (fausses alertes).
        """
        haut, bas = {}, {}
        for nom in INDICATEURS:
            valeurs = np.array([r[nom] for r in resumes])
            moyenne = valeurs.mean()
            ecart = max(valeurs.std(), 0.03 * abs(moyenne))
            haut[nom] = float(moyenne + 3 * ecart)
            bas[nom] = float(moyenne + 2 * ecart)
        self.seuils_dynamiques = Seuils(haut=haut, bas=bas)

    @property
    def reference_prete(self) -> bool:
        return self.seuils_dynamiques is not None

    # --- Traitement d'un résumé ----------------------------------------------

    def mettre_a_jour(self, resume: dict) -> Decision:
        """Ajoute un résumé reçu et renvoie l'état de la pompe."""
        # Phase d'apprentissage : les premiers résumés servent de référence
        if not self.reference_prete:
            self.reference.append(resume)
            if len(self.reference) >= self.taille_reference:
                self.apprendre_reference(self.reference)

        self.fenetre.append(resume)
        moyennes = {nom: float(np.mean([r[nom] for r in self.fenetre])) for nom in INDICATEURS}

        ancien = self.etat
        motifs = self._calculer_etat(moyennes)
        return Decision(self.etat, self.etat != ancien, moyennes, motifs)

    def signaler_diagnostic(self, defaut_trouve: bool) -> Decision | None:
        """Résultat de l'analyse du signal brut (mode diagnostic).

        Un défaut confirmé pendant la SURVEILLANCE fait passer en ALERTE.
        """
        if not defaut_trouve or self.etat != SURVEILLANCE:
            return None
        self.defaut_confirme = True
        self.etat = ALERTE
        return Decision(ALERTE, True, {}, ["diagnostic"])

    # --- Machine à états avec hystérésis --------------------------------------

    @staticmethod
    def _au_dessus(moyennes: dict, seuils: dict) -> list:
        return [nom for nom in INDICATEURS if moyennes[nom] > seuils[nom]]

    def _calculer_etat(self, moyennes: dict) -> list:
        statique, dynamique = self.seuils_statiques, self.seuils_dynamiques

        alerte_haut = self._au_dessus(moyennes, statique.haut)
        alerte_bas = self._au_dessus(moyennes, statique.bas)
        if dynamique is None:   # pas encore de référence : seuils statiques seuls
            surv_haut, surv_bas = [], []
        else:
            surv_haut = self._au_dessus(moyennes, dynamique.haut)
            surv_bas = self._au_dessus(moyennes, dynamique.bas)

        if self.etat == NORMAL:
            if alerte_haut:
                self.etat = ALERTE
                return alerte_haut
            if surv_haut:
                self.etat = SURVEILLANCE
                return surv_haut
            return []

        if self.etat == SURVEILLANCE:
            if alerte_haut:
                self.etat = ALERTE
                return alerte_haut
            if not surv_bas:
                self.etat = NORMAL
                return []
            return surv_bas

        # État ALERTE : on reste tant qu'un seuil bas est dépassé
        # (ou qu'un défaut a été confirmé et que les valeurs restent hautes).
        if alerte_bas:
            return alerte_bas
        if self.defaut_confirme and surv_bas:
            return surv_bas
        if surv_bas:
            self.etat = SURVEILLANCE
            return surv_bas
        self.etat = NORMAL
        self.defaut_confirme = False   # retour à la normale (ex. après réparation)
        return []
