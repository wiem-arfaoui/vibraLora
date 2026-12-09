# VibraLoRa – Maintenance prédictive I-IoT sur LoRaWAN

Projet tutoré I-IoT (GSI-3, ENICarthage, 2026).

Ce projet détecte les pannes de moteurs de pompes à eau à partir de leurs
vibrations. Les vibrations viennent du jeu de données CWRU. Un capteur et
une passerelle simulés les envoient par LoRaWAN, puis Python les analyse
et un tableau de bord les affiche. Tout est en simulation logicielle : aucun
matériel n'est nécessaire.

## Architecture (5 couches)

| Couche | Dossier | Rôle |
|---|---|---|
| 1. Capteur simulé | `node_sim/` | Lit CWRU, calcule le résumé, trames LoRaWAN 1.0.3 (OTAA, AES-128, MIC) |
| 2. Passerelle simulée | `gateway_sim/` | UDP Semtech vers ChirpStack (port 1700), RSSI/SNR simulés |
| 3. Réseau | `docker-compose.yml`, `config/` | ChirpStack v4, Mosquitto (TLS), InfluxDB, Grafana |
| 4. Traitement | `processor/` | Indicateurs, règles d'alerte, diagnostic, IA, downlinks |
| 5. Tableau de bord | `dashboard/` | Temps réel, spectre FFT, historique, alarmes |

## Avancement

- [x] Squelette du dépôt, dépendances, `.env.example`
- [x] Téléchargement et lecture des données CWRU
- [x] Indicateurs : RMS, crête, facteur de crête, Kurtosis, FFT, spectre d'enveloppe
- [x] Format des messages : résumé 19 octets, fragments du mode diagnostic, commandes downlink
- [x] Cryptographie LoRaWAN du capteur : Join OTAA, clés de session, AES-128, MIC, FCnt, commandes MAC
- [x] Capteur simulé complet (modes normal et diagnostic, fragments numérotés)
- [x] Passerelle simulée (UDP Semtech, RSSI/SNR aléatoires, pertes optionnelles)
- [x] Moteur de règles (fenêtre glissante, seuils statiques et dynamiques, hystérésis, états)
- [x] Diagnostic par enveloppe (BPFO, BSF, BPFI) et réassemblage des fragments
- [x] Logique de traitement (règles -> downlink -> diagnostic) + temps d'antenne
- [x] Test de bout en bout local (capteur -> passerelle -> faux serveur réseau), rejeu et falsification rejetés
- [x] Docker Compose : ChirpStack v4, Gateway Bridge, API REST, PostgreSQL, Redis, Mosquitto TLS
- [x] Chaîne réelle : capteur -> passerelle -> ChirpStack -> Mosquitto -> `processor` -> downlink -> diagnostic
- [x] Attaques sur le vrai ChirpStack : rejeu, trame falsifiée, Join avec mauvaise AppKey (toutes rejetées)
- [x] InfluxDB + Grafana : écriture des mesures, tableau de bord (états, indicateurs, spectre, alarmes, réseau)
- [ ] IA (Random Forest)
- [x] Scénario de démo 3 pompes (saine -> défaut naissant -> sévère -> retour normal)
- [x] Simulation complète automatique de tout le projet avec bilan OK / ÉCHEC
- [x] Collection Postman (API REST ChirpStack) et accès MQTT Explorer en lecture seule

## Installation

Prérequis : Python 3.13 (versions de `requirements.txt` testées avec 3.13), Git,
VS Code (extensions Python et Jupyter), Mosquitto pour Windows (https://mosquitto.org/download/).

```powershell
git clone <url-du-depot> vibralora
cd vibralora
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # Linux/macOS : source .venv/bin/activate
python -m pip install -r requirements.txt
```

Si PowerShell refuse d'activer l'environnement :
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## Données CWRU

Les fichiers ne sont pas publiés dans Git. Pour les télécharger (16 fichiers, environ 70 Mo) :

```powershell
python data/download_cwru.py
```

Les fichiers téléchargés sont : roulement sain, bague intérieure, bille et bague extérieure
(défauts de 0,007 pouce), à 12 kHz côté entraînement, pour les charges 0 à 3 HP.
Ils sont enregistrés dans `data/cwru/`.

## Utilisation (état actuel)

```powershell
# Tests unitaires et test de bout en bout local (sans Docker)
python -m pytest

# Exploration des données : indicateurs + spectre d'enveloppe sain / défaut
python notebooks/01_exploration_cwru.py
```

### Développement sans Docker (PC avec peu de RAM)

ChirpStack n'existe pas pour Windows. Pendant le développement, `tests/faux_chirpstack.py`
le remplace : il parle UDP Semtech avec la passerelle, vérifie MIC et FCnt, et publie
sur Mosquitto au même format JSON que ChirpStack v4. Seul Mosquitto est installé
(installeur Windows : https://mosquitto.org/download/).

1. Configuration (une seule fois) :

   ```powershell
   Copy-Item .env.example .env      # puis remplacer les REMPLACER (AppKey, mots de passe)
   powershell -ExecutionPolicy Bypass -File config/mosquitto/initialiser.ps1
   ```

   Le script génère les certificats TLS (`config/mosquitto/certs/`) et le fichier
   de mots de passe. Ces fichiers sont secrets et ne vont pas dans Git.

2. Lancement, un terminal par commande, depuis la racine du dépôt :

   ```powershell
   & "C:\Program Files\mosquitto\mosquitto.exe" -c config/mosquitto/mosquitto-local.conf -v
   python -m tests.faux_chirpstack                      # remplace ChirpStack (port 1700)
   python -m gateway_sim.gateway                        # couche 2
   python -m node_sim.sensor --pompe 1 --etat sain      # couche 1 (une commande par pompe)
   python -m processor.main                             # couche 4
   ```

   Mosquitto tourne peut-être déjà comme service Windows sur le port 1883. Le port 8883
   utilisé ici est différent, il n'y a donc pas de conflit. Le service peut être arrêté
   (`Stop-Service mosquitto`) puisque le projet n'utilise que le port 8883.

### Avec Docker (vrai ChirpStack)

Le vrai ChirpStack remplace le faux : même passerelle, mêmes capteurs, même
`processor`, aucune modification du code. Les serveurs (≈ 150 Mo de RAM) tournent
dans Docker ; le capteur, la passerelle et le `processor` tournent sur le PC.

1. Compléter `.env` : `POSTGRES_MOT_DE_PASSE`, `CHIRPSTACK_API_SECRET`,
   `INFLUXDB_TOKEN`, `INFLUXDB_MOT_DE_PASSE`, `GRAFANA_MOT_DE_PASSE`
   (valeurs aléatoires), puis préparer Mosquitto (Docker Desktop ouvert) :
   ```powershell
   powershell -ExecutionPolicy Bypass -File config/mosquitto/initialiser.ps1
   ```
2. Démarrer les serveurs (arrêter avant le Mosquitto lancé à la main sur 8883) :
   ```powershell
   docker compose up -d
   docker compose ps
   ```
3. Une seule fois : créer un jeton d'API, le copier dans `.env`
   (`CHIRPSTACK_API_TOKEN=...`), puis enregistrer passerelle et pompes :
   ```powershell
   docker compose exec chirpstack chirpstack -c /etc/chirpstack create-api-key --name vibralora
   python config/chirpstack/provisionner.py
   ```
4. Lancer la chaîne (un terminal chacun) :
   ```powershell
   python -m processor.main
   python -m gateway_sim.gateway
   python -m node_sim.sensor --pompe 2 --etat bague_ext --charge 0
   ```
5. Démonstration des attaques (passerelle lancée) :
   ```powershell
   python -m tests.attaques_chirpstack
   ```

| Adresse | Contenu |
|---|---|
| **http://localhost:3000** | **Tableau de bord Grafana** (utilisateur `admin`, mot de passe `GRAFANA_MOT_DE_PASSE` de `.env`) |
| http://localhost:8086 | Interface InfluxDB (`admin` / `INFLUXDB_MOT_DE_PASSE`) : explorer les mesures brutes |
| http://localhost:8080 | Interface web ChirpStack (admin / admin au 1er lancement, à changer) : passerelle, appareils, trames LoRaWAN en direct |
| http://localhost:8090 | API REST ChirpStack (Postman) |
| localhost:8883 | Mosquitto, TLS + mot de passe (MQTT Explorer avec `lecteur` et `ca.crt`) |
| udp://localhost:1700 | Gateway Bridge (la passerelle simulée y envoie) |

Arrêt : `docker compose down` (les données restent dans les volumes).

**Tableau de bord Grafana** : créé automatiquement au démarrage (source InfluxDB
et tableau « VibraLoRa – Surveillance des pompes », rafraîchi toutes les 10 s).
Il montre l'état de chaque pompe, le dernier diagnostic, l'évolution des états,
RMS / Kurtosis / facteur de crête avec leurs seuils, le spectre d'enveloppe du
dernier diagnostic avec les lignes BPFO / BSF / BPFI, le journal des alarmes,
la température, le RSSI, le SNR et le temps d'antenne. Pour le modifier :
éditer `config/grafana/generer_dashboard.py`, puis
`python config/grafana/generer_dashboard.py` (Grafana recharge le fichier seul).

### Scénario de démo et simulation complète

Le scénario fait évoluer 3 pompes en même temps (`node_sim/scenario.py`) :

| Pompe | Déroulement |
|---|---|
| pompe1 | saine tout le long (témoin) |
| pompe2 | saine -> défaut naissant (10 % de la signature bague extérieure) -> défaut sévère (CWRU complet) -> retour normal |
| pompe3 | idem avec la bague intérieure (défaut naissant à 30 %) |

Résultat attendu pour les pompes 2 et 3 : NORMAL -> SURVEILLANCE (seuils dynamiques)
-> mode diagnostic (downlink + 41 fragments) -> défaut identifié -> ALERTE
-> NORMAL après le remplacement du roulement.

```powershell
# Sans réseau (quelques secondes) : la logique du scénario
python -m pytest tests/test_scenario.py

# Tout le projet en vrai (≈ 6 min) : serveurs, passerelle, processor, scénario,
# vérifications InfluxDB / Grafana / MQTT, puis attaques. Bilan OK / ÉCHEC à la fin.
# (docker compose up -d ; aucun autre processor/passerelle/capteur lancé)
python -m tests.simulation_complete

# Démo devant le jury : processor et passerelle dans deux terminaux, puis
python -m node_sim.scenario
# et suivre http://localhost:3000 (Grafana) en parallèle.
```

### Postman : l'API REST de ChirpStack

Collection : `docs/postman/VibraLoRa.postman_collection.json` (Postman -> Import).
Coller le jeton d'API (`CHIRPSTACK_API_TOKEN` de `.env`) dans la variable `token`
de la collection, puis lancer la collection entière (Run) : 11 requêtes, 21 tests.

| Dossier | Ce qui est montré |
|---|---|
| 1. Consultation | organisation, passerelle, application, les 3 pompes, profil EU868 / LoRaWAN 1.0.3 / OTAA, anti-rejeu actif |
| 2. Ordre au capteur | mettre en file le downlink « mode diagnostic » (FPort 10, `AQ==` = 0x01), voir la file, la vider |
| 3. Sécurité | sans jeton ou avec un faux jeton : HTTP 401 |

En ligne de commande : `npx newman run docs/postman/VibraLoRa.postman_collection.json --env-var token=...`

### MQTT Explorer : voir les messages passer (lecture seule)

Nouvelle connexion :

| Champ | Valeur |
|---|---|
| Host / Port | `localhost` / `8883` |
| Encryption (tls) | activé, *Validate certificate* activé |
| Advanced -> Certificates -> Server Certificate (CA) | `config/mosquitto/certs/ca.crt` |
| Username / Password | `lecteur` / `MQTT_LECTEUR_MOT_DE_PASSE` de `.env` |

On voit en direct `application/{id}/device/{devEui}/event/up` (uplinks déchiffrés
par ChirpStack, en JSON) et `.../command/down` (ordres du processor).
Sécurité : le compte `lecteur` voit tout mais ne peut rien publier (ACL) ;
un message publié depuis MQTT Explorer n'arrive nulle part.

## Structure du dépôt

```
config/       configuration ChirpStack, Mosquitto, Grafana
data/         script de téléchargement CWRU (données non versionnées)
node_sim/     capteur simulé : sensor.py (application), noeud.py (session LoRaWAN),
              lorawan.py (crypto), payload.py (formats), radio.py, cwru.py
gateway_sim/  passerelle simulée : gateway.py, semtech.py (protocole UDP)
processor/    features.py, rules.py, diagnosis.py, decoder.py, traitement.py,
              reseau.py (temps d'antenne), main.py (MQTT) ; ml.py à venir
dashboard/    tableau de bord
notebooks/    exploration CWRU, entraînement IA
tests/        pytest, faux serveur réseau, (scripts d'attaques à venir)
docs/         schémas, captures, rapport
```
