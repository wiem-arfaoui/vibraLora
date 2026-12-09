"""Téléchargement des fichiers CWRU utilisés par VibraLoRa.

Source : Case Western Reserve University Bearing Data Center
https://engineering.case.edu/bearingdatacenter

On prend 16 fichiers : 4 états du roulement x 4 charges (0 à 3 HP),
échantillonnage 12 kHz, accéléromètre côté entraînement (Drive End),
défauts de 0,007 pouce.

Utilisation (depuis la racine du dépôt) :
    python data/download_cwru.py
"""

from pathlib import Path
import urllib.request

BASE_URL = "https://engineering.case.edu/sites/default/files/{numero}.mat"
DOSSIER = Path(__file__).parent / "cwru"
ESSAIS = 5  # tentatives par fichier si la connexion coupe

# Numéro de fichier CWRU pour chaque (état, charge en HP)
FICHIERS = {
    ("sain", 0): 97,       ("sain", 1): 98,       ("sain", 2): 99,       ("sain", 3): 100,
    ("bague_int", 0): 105, ("bague_int", 1): 106, ("bague_int", 2): 107, ("bague_int", 3): 108,
    ("bille", 0): 118,     ("bille", 1): 119,     ("bille", 2): 120,     ("bille", 3): 121,
    ("bague_ext", 0): 130, ("bague_ext", 1): 131, ("bague_ext", 2): 132, ("bague_ext", 3): 133,
}


def nom_fichier(etat: str, charge: int) -> str:
    """Nom local du fichier, par exemple 'bague_ext_1hp.mat'."""
    return f"{etat}_{charge}hp.mat"


def telecharger_tout() -> None:
    DOSSIER.mkdir(parents=True, exist_ok=True)
    # Ordre : charge 0 HP pour les 4 états d'abord (suffit pour l'exploration)
    for (etat, charge), numero in sorted(FICHIERS.items(), key=lambda item: item[0][1]):
        destination = DOSSIER / nom_fichier(etat, charge)
        if destination.exists():
            print(f"déjà présent : {destination.name}")
            continue
        url = BASE_URL.format(numero=numero)
        print(f"téléchargement : {url} -> {destination.name}")
        # On écrit d'abord dans un fichier temporaire pour ne pas garder
        # un fichier à moitié téléchargé si la connexion coupe.
        temporaire = destination.with_suffix(".part")
        for essai in range(1, ESSAIS + 1):
            try:
                urllib.request.urlretrieve(url, temporaire)
                break
            except OSError as erreur:   # coupure réseau : on réessaie
                print(f"  essai {essai}/{ESSAIS} échoué : {erreur}")
                if essai == ESSAIS:
                    raise
        temporaire.rename(destination)
    print(f"Terminé : {len(FICHIERS)} fichiers dans {DOSSIER}")


if __name__ == "__main__":
    telecharger_tout()
