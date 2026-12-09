"""Simulation et vérification de TOUT le projet, de bout en bout (≈ 6 minutes).

Pré-requis : `docker compose up -d` et provisionnement ChirpStack faits (voir README),
aucun autre processor / passerelle / capteur lancé à la main.
    python -m tests.simulation_complete
    python -m tests.simulation_complete --periode 5      (plus lent, plus proche du réel)

Étapes :
  1. Les serveurs répondent-ils ? (ChirpStack, API REST, Mosquitto TLS, InfluxDB, Grafana)
  2. Lancement de la passerelle simulée et du processor (couche 4)
  3. Scénario 3 pompes : témoin saine ; pompes 2 et 3 : saine -> défaut naissant
     -> défaut sévère -> retour normal (voir node_sim/scenario.py)
  4. Vérifications dans InfluxDB (états, alarmes, diagnostics, spectres, réseau)
     et dans Grafana (le tableau de bord lit bien les données)
  5. Attaques : rejeu, trame falsifiée, Join avec mauvaise AppKey
Un bilan OK / ÉCHEC est affiché à la fin ; code de sortie 0 si tout est OK.
"""

import argparse
import base64
import csv
import io
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

import paho.mqtt.client as mqtt

from node_sim import scenario
from node_sim.sensor import charger_env
from tests.attaques_chirpstack import executer_attaques

DUREE_MAX = 20 * 60          # secondes : au-delà, le scénario est considéré bloqué
bilan: list[tuple[str, bool, str]] = []


def verifier(nom: str, ok: bool, detail: str = "") -> bool:
    bilan.append((nom, bool(ok), detail))
    print(f"  {'OK   ' if ok else 'ÉCHEC'} {nom}" + (f" : {detail}" if detail else ""), flush=True)
    return bool(ok)


# --- Petits outils HTTP / MQTT / InfluxDB ----------------------------------------

def http(url: str, entetes: dict | None = None, corps: dict | None = None) -> tuple[int, bytes]:
    donnees = json.dumps(corps).encode() if corps is not None else None
    requete = urllib.request.Request(url, data=donnees, headers={"Content-Type": "application/json",
                                                                  **(entetes or {})})
    try:
        with urllib.request.urlopen(requete, timeout=10) as reponse:
            return reponse.status, reponse.read()
    except urllib.error.HTTPError as erreur:
        return erreur.code, erreur.read()
    except OSError as erreur:
        return 0, str(erreur).encode()


def basique(utilisateur: str, mot_de_passe: str) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"{utilisateur}:{mot_de_passe}".encode()).decode()}


def flux(requete: str) -> list[dict]:
    """Exécute une requête Flux ; renvoie les lignes sous forme de dictionnaires."""
    code, texte = http(os.environ["INFLUXDB_URL"] + "/api/v2/query?org=" + os.environ.get("INFLUXDB_ORG", "vibralora"),
                       {"Authorization": "Token " + os.environ["INFLUXDB_TOKEN"], "Accept": "application/csv"},
                       {"query": requete})
    if code != 200:
        raise RuntimeError(f"InfluxDB {code} : {texte[:200]!r}")
    lignes = [l for l in csv.reader(io.StringIO(texte.decode())) if l and not l[0].startswith("#")]
    if not lignes:
        return []
    entete = lignes[0]
    return [dict(zip(entete, l)) for l in lignes[1:] if l != entete]


def client_mqtt(utilisateur: str | None, mot_de_passe: str | None, nom: str) -> tuple[mqtt.Client, list]:
    """Connexion TLS à Mosquitto ; renvoie (client, [code de connexion])."""
    resultat = []
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=nom)
    if utilisateur:
        client.username_pw_set(utilisateur, mot_de_passe)
    client.tls_set(ca_certs=os.environ["MQTT_CA"])
    client.on_connect = lambda c, u, f, rc, p: resultat.append(rc)
    client.connect(os.environ.get("MQTT_HOTE", "localhost"), int(os.environ.get("MQTT_PORT", "8883")))
    client.loop_start()
    for _ in range(50):
        if resultat:
            break
        time.sleep(0.1)
    return client, resultat


# --- 1. Serveurs -------------------------------------------------------------------

def verifier_serveurs() -> bool:
    print("\n1. Serveurs (docker compose)")
    jeton = {"Grpc-Metadata-Authorization": "Bearer " + os.environ.get("CHIRPSTACK_API_TOKEN", "")}
    ok = verifier("ChirpStack : interface web (port 8080)", http("http://localhost:8080/")[0] == 200)
    code, texte = http(os.environ.get("CHIRPSTACK_API_URL", "http://localhost:8090") + "/api/tenants?limit=1", jeton)
    ok &= verifier("ChirpStack : API REST avec jeton (port 8090)", code == 200, f"HTTP {code}")

    client, rc = client_mqtt("lecteur", os.environ["MQTT_LECTEUR_MOT_DE_PASSE"], "verif-lecteur")
    ok &= verifier("Mosquitto : connexion TLS + mot de passe (8883)", rc and not rc[0].is_failure, str(rc))
    client.loop_stop(), client.disconnect()
    client, rc = client_mqtt(None, None, "verif-anonyme")
    verifier("Mosquitto : connexion anonyme refusée", rc and rc[0].is_failure, str(rc))
    client.loop_stop(), client.disconnect()

    code, texte = http(os.environ["INFLUXDB_URL"] + "/health")
    ok &= verifier("InfluxDB : en service (8086)", code == 200 and b'"pass"' in texte)
    ok &= verifier("Grafana : en service (3000)", http("http://localhost:3000/api/health")[0] == 200)
    code, _ = http("http://localhost:3000/api/dashboards/uid/vibralora")
    verifier("Grafana : accès refusé sans connexion", code == 401, f"HTTP {code}")
    code, _ = http("http://localhost:3000/api/dashboards/uid/vibralora",
                   basique("admin", os.environ.get("GRAFANA_MOT_DE_PASSE", "")))
    ok &= verifier("Grafana : tableau de bord VibraLoRa présent", code == 200, f"HTTP {code}")
    return ok


# --- 2 et 3. Chaîne complète + scénario ---------------------------------------------

class Espion:
    """Abonné MQTT en lecture seule : compte uplinks et ordres de downlink par pompe."""

    def __init__(self):
        self.uplinks, self.downlinks = defaultdict(int), defaultdict(int)
        self.client, _ = client_mqtt("lecteur", os.environ["MQTT_LECTEUR_MOT_DE_PASSE"], "verif-espion")
        self.client.on_message = self.recevoir
        self.client.subscribe("application/+/device/+/event/up")
        self.client.subscribe("application/+/device/+/command/down")

    def recevoir(self, client, userdata, message):
        if message.topic.endswith("/event/up"):
            self.uplinks[json.loads(message.payload)["deviceInfo"]["deviceName"]] += 1
        else:
            self.downlinks[message.topic.split("/")[3]] += 1


def lancer_programme(module: str, journal: Path) -> subprocess.Popen:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    return subprocess.Popen([sys.executable, "-m", module], stdout=open(journal, "w", encoding="utf-8"),
                            stderr=subprocess.STDOUT, env=env)


def etats_actuels() -> str:
    try:
        lignes = flux('from(bucket: "vibralora") |> range(start: -2m)'
                      ' |> filter(fn: (r) => r._measurement == "etat" and r._field == "etat") |> last()')
        return ", ".join(f"{l['pompe']}={l['_value']}" for l in sorted(lignes, key=lambda l: l["pompe"]))
    except RuntimeError:
        return "?"


def jouer_scenario(periode: float, periode_fragments: float) -> list:
    print(f"\n3. Scénario 3 pompes (résumé toutes les {periode} s) : suivez-le aussi sur http://localhost:3000")
    arret = threading.Event()
    pompes = scenario.lancer(periode=periode, periode_fragments=periode_fragments, arret=arret, continuer=False)
    debut = time.time()
    while not all(p.fini for p in pompes if p.numero != 1) and time.time() - debut < DUREE_MAX:
        time.sleep(30)
        phases = ", ".join(f"pompe{p.numero}: {p.deroulement.phase.nom}" for p in pompes)
        print(f"  [{int(time.time() - debut):4d} s] {phases}\n           états : {etats_actuels()}", flush=True)
    time.sleep(2 * periode)            # derniers messages traités
    arret.set()
    for p in pompes:
        p.join(timeout=10)
    verifier("Scénario terminé à temps", time.time() - debut < DUREE_MAX, f"{int(time.time() - debut)} s")
    return pompes


# --- 4. Vérifications des résultats --------------------------------------------------

def verifier_resultats(debut: str, espion: Espion) -> None:
    print("\n4. Résultats (InfluxDB, Grafana, MQTT)")
    plage = f'from(bucket: "vibralora") |> range(start: {debut})'
    alarmes = defaultdict(list)
    for l in sorted(flux(plage + ' |> filter(fn: (r) => r._measurement == "alarme" and r._field == "etat")'),
                    key=lambda l: l["_time"]):
        alarmes[l["pompe"]].append(l["_value"])
    diagnostics = defaultdict(list)
    for l in sorted(flux(plage + ' |> filter(fn: (r) => r._measurement == "diagnostic" and r._field == "defaut")'),
                    key=lambda l: l["_time"]):
        diagnostics[l["pompe"]].append(l["_value"])
    dernier_etat = {l["pompe"]: l["_value"] for l in
                    flux(plage + ' |> filter(fn: (r) => r._measurement == "etat" and r._field == "etat") |> last()')}
    reseau = {l["pompe"]: int(l["_value"]) for l in
              flux(plage + ' |> filter(fn: (r) => r._measurement == "reseau" and r._field == "rssi") |> count()')}
    spectres = {l["pompe"]: int(l["_value"]) for l in
                flux('from(bucket: "vibralora") |> range(start: 1970-01-01T00:00:00Z, stop: 1970-01-02T00:00:00Z)'
                     ' |> filter(fn: (r) => r._measurement == "spectre" and r.serie == "spectre"'
                     ' and r._field == "amplitude") |> count()')}

    attendu = ["SURVEILLANCE", "ALERTE", "NORMAL"]
    verifier("pompe1 (témoin) : aucune alarme, reste NORMAL",
             not alarmes["pompe1"] and dernier_etat.get("pompe1") == "NORMAL",
             f"alarmes {alarmes['pompe1']}, état final {dernier_etat.get('pompe1')}")
    verifier("pompe1 : aucun mode diagnostic demandé", espion.downlinks["70b3d57ed0000001"] == 0
             and not diagnostics["pompe1"])
    for pompe, defaut, dev_eui in (("pompe2", "bague_ext", "70b3d57ed0000002"),
                                   ("pompe3", "bague_int", "70b3d57ed0000003")):
        verifier(f"{pompe} : NORMAL -> SURVEILLANCE -> ALERTE -> NORMAL", alarmes[pompe] == attendu,
                 " -> ".join(["NORMAL"] + alarmes[pompe]))
        verifier(f"{pompe} : downlink « mode diagnostic » envoyé", espion.downlinks[dev_eui] >= 1,
                 f"{espion.downlinks[dev_eui]} ordre(s)")
        verifier(f"{pompe} : diagnostic par enveloppe = {defaut}", diagnostics[pompe][:1] == [defaut],
                 str(diagnostics[pompe]))
        verifier(f"{pompe} : spectre disponible pour le tableau de bord", spectres.get(pompe, 0) > 100,
                 f"{spectres.get(pompe, 0)} points")
    for pompe in ("pompe1", "pompe2", "pompe3"):
        verifier(f"{pompe} : uplinks reçus (MQTT) et état réseau enregistré",
                 espion.uplinks[pompe] > 10 and reseau.get(pompe, 0) > 10,
                 f"{espion.uplinks[pompe]} uplinks, {reseau.get(pompe, 0)} mesures RSSI")

    # Grafana interroge InfluxDB comme le ferait le tableau de bord
    code, texte = http("http://localhost:3000/api/ds/query", basique("admin", os.environ.get("GRAFANA_MOT_DE_PASSE", "")),
                       {"from": "now-1h", "to": "now", "queries": [{
                           "refId": "A", "datasource": {"uid": "influxdb-vibralora"},
                           "query": 'from(bucket: "vibralora") |> range(start: -1h) |> filter(fn: (r) => '
                                    'r._measurement == "vibration" and r._field == "rms") |> count()'}]})
    series = len(json.loads(texte)["results"]["A"].get("frames", [])) if code == 200 else 0
    verifier("Grafana lit les mesures dans InfluxDB", code == 200 and series == 3, f"HTTP {code}, {series} pompes")


# --- Programme principal ----------------------------------------------------------------

def main() -> int:
    charger_env()
    parser = argparse.ArgumentParser(description="Simulation complète VibraLoRa")
    parser.add_argument("--periode", type=float, default=3, help="secondes entre deux résumés")
    parser.add_argument("--periode-fragments", type=float, default=0.5)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    print("=== VibraLoRa : simulation complète du projet ===")
    if not verifier_serveurs():
        print("\nServeurs indisponibles : lancez `docker compose up -d` (voir README).")
        return 1

    # Les spectres ont des horodatages fixes : on efface ceux des essais précédents
    http(os.environ["INFLUXDB_URL"] + "/api/v2/delete?org=vibralora&bucket=vibralora",
         {"Authorization": "Token " + os.environ["INFLUXDB_TOKEN"]},
         {"start": "1970-01-01T00:00:00Z", "stop": "1970-01-02T00:00:00Z", "predicate": '_measurement="spectre"'})

    print("\n2. Lancement de la passerelle simulée et du processor")
    dossier = Path(tempfile.mkdtemp(prefix="vibralora_"))
    processus = [lancer_programme("processor.main", dossier / "processor.log"),
                 lancer_programme("gateway_sim.gateway", dossier / "passerelle.log")]
    print(f"  journaux : {dossier}")
    debut = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 5))
    time.sleep(4)
    verifier("processor et passerelle démarrés", all(p.poll() is None for p in processus))
    espion = Espion()
    try:
        jouer_scenario(args.periode, args.periode_fragments)
        time.sleep(3)
        verifier_resultats(debut, espion)
        print("\n5. Attaques contre ChirpStack (pompe 3 victime)")
        for nom, ok, detail in executer_attaques():
            verifier(nom, ok, detail)
    finally:
        espion.client.loop_stop()
        espion.client.disconnect()
        for p in processus:
            p.terminate()

    reussis = sum(ok for _, ok, _ in bilan)
    print(f"\n=== BILAN : {reussis}/{len(bilan)} vérifications réussies ===")
    for nom, ok, detail in bilan:
        if not ok:
            print(f"  ÉCHEC : {nom} ({detail})")
    return 0 if reussis == len(bilan) else 1


if __name__ == "__main__":
    sys.exit(main())
