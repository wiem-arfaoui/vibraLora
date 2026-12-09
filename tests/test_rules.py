"""Tests du moteur de règles : états, seuils dynamiques/statiques, hystérésis."""

import numpy as np

from processor.rules import ALERTE, NORMAL, SURVEILLANCE, MoteurRegles

rng = np.random.default_rng(1)


def resume(rms=0.07, kurtosis=3.0, facteur_crete=4.2, bruit=0.01):
    """Résumé sain par défaut, avec un petit bruit relatif."""
    return {
        "rms": rms * (1 + bruit * rng.normal()),
        "kurtosis": kurtosis * (1 + bruit * rng.normal()),
        "facteur_crete": facteur_crete * (1 + bruit * rng.normal()),
    }


def moteur_avec_reference():
    moteur = MoteurRegles()
    for _ in range(moteur.taille_reference):
        moteur.mettre_a_jour(resume())
    assert moteur.reference_prete
    return moteur


def envoyer(moteur, n, **valeurs):
    for _ in range(n):
        decision = moteur.mettre_a_jour(resume(**valeurs))
    return decision


def test_pompe_saine_reste_normale():
    moteur = moteur_avec_reference()
    assert envoyer(moteur, 30).etat == NORMAL


def test_hausse_moderee_passe_en_surveillance():
    # RMS +40 % : au-dessus du seuil dynamique, sous le seuil statique (0,30 g)
    moteur = moteur_avec_reference()
    decision = envoyer(moteur, 10, rms=0.10)
    assert decision.etat == SURVEILLANCE
    assert "rms" in decision.motifs


def test_kurtosis_eleve_passe_en_alerte():
    moteur = moteur_avec_reference()
    assert envoyer(moteur, 10, kurtosis=6.0).etat == ALERTE


def test_une_seule_valeur_aberrante_est_lissee():
    # La fenêtre glissante (moyenne de 5) absorbe un pic isolé
    moteur = moteur_avec_reference()
    envoyer(moteur, 5)
    assert moteur.mettre_a_jour(resume(kurtosis=6.0)).etat != ALERTE


def test_hysteresis_pas_de_clignotement():
    moteur = moteur_avec_reference()
    envoyer(moteur, 10, kurtosis=4.5)
    assert moteur.etat == ALERTE
    # Kurtosis 3,8 : sous le seuil haut (4,0) mais au-dessus du seuil bas (3,6)
    assert envoyer(moteur, 10, kurtosis=3.8).etat == ALERTE
    # Bien redescendu : retour à la normale
    assert envoyer(moteur, 10).etat == NORMAL


def test_diagnostic_confirme_passe_en_alerte_puis_retour_normal():
    moteur = moteur_avec_reference()
    envoyer(moteur, 10, rms=0.10)
    assert moteur.etat == SURVEILLANCE
    decision = moteur.signaler_diagnostic(defaut_trouve=True)
    assert decision.etat == ALERTE and decision.changement
    # Toujours au-dessus du seuil dynamique : on reste en ALERTE
    assert envoyer(moteur, 5, rms=0.10).etat == ALERTE
    # Après réparation : retour à la normale
    assert envoyer(moteur, 10).etat == NORMAL


def test_diagnostic_sans_defaut_ne_change_rien():
    moteur = moteur_avec_reference()
    envoyer(moteur, 10, rms=0.10)
    assert moteur.signaler_diagnostic(defaut_trouve=False) is None
    assert moteur.etat == SURVEILLANCE


def test_changements_progressifs_signales_une_seule_fois():
    # La moyenne glissante monte peu à peu : SURVEILLANCE d'abord, puis ALERTE,
    # et chaque changement n'est signalé qu'une fois.
    moteur = moteur_avec_reference()
    decisions = [moteur.mettre_a_jour(resume(kurtosis=6.0)) for _ in range(10)]
    assert [d.etat for d in decisions if d.changement] == [SURVEILLANCE, ALERTE]
