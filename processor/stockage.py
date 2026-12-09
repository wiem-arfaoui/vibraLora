"""Écriture des mesures dans InfluxDB 2 (base de données de séries temporelles).

On utilise directement l'API HTTP d'InfluxDB avec le « line protocol », un format
texte très simple, une ligne par point :

    vibration,pompe=pompe2 rms=0.31,kurtosis=5.2 1733750000000000000
    └ mesure ┘└─ tags ──┘ └──── champs ───────┘ └ horodatage (ns) ┘

- les tags servent à filtrer (ici : le nom de la pompe) ;
- les champs sont les valeurs (nombres ou textes).

Le spectre d'enveloppe est stocké comme une « photo » : chaque point reçoit un
horodatage FIXE (le n-ième point du spectre à n secondes après le 1er janvier 1970).
Un nouveau diagnostic écrase donc le précédent : Grafana affiche toujours le dernier.
"""

import logging
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np

log = logging.getLogger("stockage")

SECONDE_NS = 1_000_000_000
POINTS_PAR_LIGNE_DEFAUT = 15   # chaque ligne BPFO/BSF/BPFI = 15 points verticaux


# --- Mise en forme « line protocol » ------------------------------------------

def _echapper_tag(texte: str) -> str:
    return str(texte).replace("\\", "\\\\").replace(",", "\\,").replace("=", "\\=").replace(" ", "\\ ")


def _valeur(valeur) -> str | None:
    """Champ -> texte. Tous les nombres sont écrits en flottants (évite les conflits de type)."""
    if valeur is None:
        return None
    if isinstance(valeur, (bool, np.bool_)):
        return "true" if valeur else "false"
    if isinstance(valeur, (int, float, np.integer, np.floating)):
        return repr(float(valeur)) if np.isfinite(valeur) else None
    texte = str(valeur).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{texte}"'


def ligne(mesure: str, tags: dict, champs: dict, horodatage_ns: int) -> str | None:
    """Construit une ligne de line protocol ; None s'il n'y a aucun champ valide."""
    morceaux_champs = []
    for cle, valeur in champs.items():
        texte = _valeur(valeur)
        if texte is not None:
            morceaux_champs.append(f"{_echapper_tag(cle)}={texte}")
    if not morceaux_champs:
        return None
    texte_tags = "".join(f",{_echapper_tag(k)}={_echapper_tag(v)}" for k, v in sorted(tags.items()))
    return f"{_echapper_tag(mesure)}{texte_tags} {','.join(morceaux_champs)} {horodatage_ns}"


def lignes_mesures(mesures: list, maintenant_ns: int) -> list[str]:
    """Mesures du traitement [(nom, tags, champs)] -> lignes.

    Chaque mesure reçoit un horodatage différent (+1 ns) pour que deux mesures
    du même uplink ne s'écrasent pas.
    """
    resultat = []
    for i, (nom, tags, champs) in enumerate(mesures):
        texte = ligne(nom, tags, champs, maintenant_ns + i)
        if texte:
            resultat.append(texte)
    return resultat


def lignes_spectre(pompe: str, frequences, amplitudes, frequences_defaut: dict) -> list[str]:
    """Spectre d'enveloppe + lignes verticales BPFO/BSF/BPFI (horodatages fixes)."""
    resultat = []
    for i, (f, a) in enumerate(zip(frequences, amplitudes)):
        resultat.append(ligne("spectre", {"pompe": pompe, "serie": "spectre"},
                              {"frequence": f, "amplitude": a}, i * SECONDE_NS))
    # Hauteur des lignes : le plus haut pic du spectre (hors composante continue)
    frequences, amplitudes = np.asarray(frequences), np.asarray(amplitudes)
    hauteur = float(amplitudes[frequences > 5].max()) if np.any(frequences > 5) else 1.0
    for nom in ("BPFO", "BSF", "BPFI"):
        for k in range(POINTS_PAR_LIGNE_DEFAUT):
            y = hauteur * k / (POINTS_PAR_LIGNE_DEFAUT - 1)
            resultat.append(ligne("spectre", {"pompe": pompe, "serie": nom},
                                  {"frequence": frequences_defaut[nom], "amplitude": y}, k * SECONDE_NS))
    return resultat


# --- Envoi à InfluxDB -----------------------------------------------------------

class StockageInflux:
    def __init__(self, url: str, organisation: str, bucket: str, jeton: str):
        parametres = urllib.parse.urlencode({"org": organisation, "bucket": bucket, "precision": "ns"})
        self.url_ecriture = f"{url.rstrip('/')}/api/v2/write?{parametres}"
        self.jeton = jeton

    def ecrire(self, lignes: list[str]) -> bool:
        """Envoie les lignes ; en cas d'erreur, on journalise et le traitement continue."""
        if not lignes:
            return True
        requete = urllib.request.Request(self.url_ecriture, data="\n".join(lignes).encode(), method="POST",
                                         headers={"Authorization": "Token " + self.jeton,
                                                  "Content-Type": "text/plain; charset=utf-8"})
        try:
            with urllib.request.urlopen(requete, timeout=5):
                return True
        except (urllib.error.URLError, OSError) as erreur:
            detail = erreur.read().decode(errors="replace") if isinstance(erreur, urllib.error.HTTPError) else erreur
            log.warning("écriture InfluxDB impossible : %s", detail)
            return False

    def enregistrer(self, resultat) -> None:
        """Enregistre tout ce que le traitement a produit pour un uplink."""
        lignes = lignes_mesures(resultat.mesures, time.time_ns())
        for pompe, diag in resultat.spectres:
            frequences, amplitudes = diag["spectre"]
            lignes += lignes_spectre(pompe, frequences, amplitudes, diag["frequences_theoriques"])
        self.ecrire(lignes)
