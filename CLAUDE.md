# VibraLoRa – Contexte du projet pour Claude Code

Projet tutoré I-IoT (GSI-3, ENICarthage, enseignant M. Montassar NAJARI).
Guide complet (étapes, stack, sécurité) : https://claude.ai/artifact/RdteTqP9q66cdCpo9U65fw

## Échéances
- Dépôt Classroom (ZIP + rapport + slides) : 10 décembre 2026, 23:59
- Soutenance : vendredi 11 décembre 2026, 8h30, salle L112 (10 min + démo obligatoire)
- Groupe : binôme ou trinôme ; chaque membre doit pouvoir expliquer sa partie

## Le projet
Maintenance prédictive de moteurs de pompes à eau dans des stations éloignées.
Les vibrations (jeu CWRU Bearing, 12 kHz, côté entraînement, charges 0–3 HP) sont
envoyées par LoRaWAN, analysées en Python, et affichées dans un tableau de bord.
100 % simulation logicielle : aucun matériel.

Points originaux (à préserver) :
1. Boucle adaptative : mode normal = résumé ~20 octets (RMS, Kurtosis, facteur de crête,
   température simulée). Si anomalie suspectée → downlink "mode diagnostic" → le nœud envoie
   un bloc de signal brut fragmenté (fragments numérotés, réassemblés côté Python) → retour
   en mode normal ensuite.
2. Diagnostic par analyse d'enveloppe (Hilbert) + FFT : pics BPFO ≈ 3,585×fr, BSF ≈ 4,714×fr,
   BPFI ≈ 5,415×fr (fr ≈ 30 Hz à 1797 tr/min ; recalculer fr par charge).
3. IA : Random Forest (scikit-learn) sur les features ; train charges 0–2 HP, test 3 HP ;
   modèle sauvegardé en modele.pkl. L'IA NE remplace PAS le moteur de règles (exigé).
4. Sécurité démontrée : attaques par rejeu (FCnt) et trame falsifiée (MIC) rejetées par
   ChirpStack ; Mosquitto avec TLS (8883), identifiant/mot de passe, ACL.

## Architecture (5 couches imposées par le cahier des charges)
1. node_sim/ : capteur simulé Python. LoRaWAN 1.0.3, OTAA (Join Request/Accept,
   dérivation NwkSKey/AppSKey), FRMPayload chiffré AES-128, MIC AES-CMAC (pycryptodome),
   compteur FCnt. Plan EU868 (utilisé en Tunisie). Payload max ~222 octets.
2. gateway_sim/ : passerelle simulée, protocole UDP Semtech (PUSH_DATA/PULL_DATA/PULL_RESP)
   vers ChirpStack Gateway Bridge port 1700, RSSI/SNR aléatoires, pertes optionnelles.
3. Docker Compose : ChirpStack v4 (+ Gateway Bridge, PostgreSQL, Redis, REST API),
   Mosquitto (TLS), InfluxDB, Grafana. Topic uplink :
   application/{application_id}/device/{dev_eui}/event/up
4. processor/ : paho-mqtt ; features.py (RMS, crête, facteur de crête, Kurtosis, FFT,
   enveloppe) ; rules.py (fenêtre glissante, seuils statiques et dynamiques, hystérésis,
   états NORMAL/SURVEILLANCE/ALERTE) ; diagnosis.py ; ml.py ; écriture InfluxDB ;
   envoi des downlinks via ChirpStack.
5. Tableau de bord Grafana (sur InfluxDB) ou Streamlit : temps réel, spectre FFT avec
   lignes BPFO/BPFI/BSF, historique RMS/facteur de crête/Kurtosis, état et alarmes,
   évolution des anomalies, état réseau (RSSI, SNR, temps d'antenne).

Scénario de démo : 3 pompes ; pompe saine → défaut naissant → défaut sévère → retour normal.

## Structure du dépôt
README.md, CLAUDE.md, docker-compose.yml, .env.example (jamais de vrais secrets dans Git),
config/ (chirpstack, mosquitto, grafana), data/ (CWRU, non versionné + script de téléchargement),
node_sim/, gateway_sim/, processor/, dashboard/, notebooks/, tests/ (pytest + attaques), docs/.

## Conventions
- Python 3.11+, VS Code, environnement virtuel .venv, dépendances dans requirements.txt
- Code et commentaires clairs et simples : les étudiants doivent pouvoir l'expliquer au jury
- Commits petits et fréquents ; un membre = une partie (A : couches 1–3 + sécurité,
  B : couche 4 + IA, C : couche 5 + tests + documentation)
- Chaque étape doit être reproductible en suivant uniquement le README

## Planning
- Phase 0 (21–22 nov) : installation, dépôt GitHub, lecture CWRU
- Phase 1 (23–29 nov) : Docker, ChirpStack, nœud + passerelle simulés, Mosquitto TLS
- Phase 2 (30 nov–4 déc) : traitement, règles, downlink, diagnostic, IA, pytest
- Phase 3 (5–7 déc) : tableau de bord, scénarios, tests de sécurité, Postman
- Phase 4 (8–10 déc) : README, rapport (≤ 30 pages, 8 parties), slides, vidéo, ZIP

## État actuel
Couches 1 à 5 réalisées et testées de bout en bout (55 tests pytest, simulation complète 28/28,
collection Postman 21/21, attaques rejetées). Diagnostic tolérant aux fragments perdus (≤ 4 sur 41).
Reste : IA Random Forest (processor/ml.py, modele.pkl), conçue mais pas encore implémentée.
