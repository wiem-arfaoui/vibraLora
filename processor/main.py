"""Application de traitement (couche 4) : branchement MQTT autour de traitement.py.

- s'abonne aux uplinks déchiffrés publiés par ChirpStack :
      application/{application_id}/device/{dev_eui}/event/up
- envoie les ordres au capteur via ChirpStack (file des downlinks) :
      application/{application_id}/device/{dev_eui}/command/down

- enregistre les mesures dans InfluxDB (lues ensuite par Grafana).

Connexion à Mosquitto en TLS (port 8883) avec identifiant et mot de passe.
Configuration dans .env (voir .env.example).

Lancement (depuis la racine du dépôt) :
    python -m processor.main
"""

import base64
import json
import logging
import os
from pathlib import Path

import paho.mqtt.client as mqtt

from processor.stockage import StockageInflux
from processor.traitement import Traitement

log = logging.getLogger("processor")

TOPIC_UPLINKS = "application/+/device/+/event/up"


def charger_env(chemin: Path = Path(".env")) -> None:
    """Lit un fichier .env simple (CLE=valeur) sans écraser les variables existantes."""
    if not chemin.exists():
        return
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        ligne = ligne.strip()
        if ligne and not ligne.startswith("#") and "=" in ligne:
            cle, valeur = ligne.split("=", 1)
            os.environ.setdefault(cle.strip(), valeur.strip())


def creer_stockage() -> StockageInflux | None:
    """Connexion à InfluxDB si INFLUXDB_TOKEN est renseigné dans .env, sinon aucun stockage."""
    if not os.environ.get("INFLUXDB_TOKEN"):
        log.warning("INFLUXDB_TOKEN absent : les mesures ne seront pas enregistrées")
        return None
    url = os.environ.get("INFLUXDB_URL", "http://localhost:8086")
    log.info("mesures enregistrées dans InfluxDB (%s)", url)
    return StockageInflux(url, os.environ.get("INFLUXDB_ORG", "vibralora"),
                          os.environ.get("INFLUXDB_BUCKET", "vibralora"), os.environ["INFLUXDB_TOKEN"])


def main() -> None:
    charger_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", datefmt="%H:%M:%S")
    traitement = Traitement()
    stockage = creer_stockage()

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.error("connexion MQTT refusée : %s", reason_code)
            return
        log.info("connecté à MQTT, abonnement à %s", TOPIC_UPLINKS)
        client.subscribe(TOPIC_UPLINKS)

    def on_message(client, userdata, message):
        evenement = json.loads(message.payload)
        try:
            resultat = traitement.traiter_uplink(evenement)
        except ValueError as erreur:   # payload mal formé : on l'ignore
            log.warning("uplink ignoré : %s", erreur)
            return
        if stockage:
            stockage.enregistrer(resultat)
        application_id = evenement["deviceInfo"]["applicationId"]
        for dev_eui, fport, donnees in resultat.downlinks:
            topic = f"application/{application_id}/device/{dev_eui}/command/down"
            commande = {"devEui": dev_eui, "confirmed": False, "fPort": fport,
                        "data": base64.b64encode(donnees).decode()}
            client.publish(topic, json.dumps(commande))
            log.info("downlink mis en file pour %s : %s", dev_eui, donnees.hex())

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="vibralora-processor")
    client.username_pw_set(os.environ.get("MQTT_UTILISATEUR"), os.environ.get("MQTT_MOT_DE_PASSE"))
    if os.environ.get("MQTT_CA"):
        client.tls_set(ca_certs=os.environ["MQTT_CA"])   # TLS : vérifie le certificat du broker
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(os.environ.get("MQTT_HOTE", "localhost"), int(os.environ.get("MQTT_PORT", "8883")))
    client.loop_forever()


if __name__ == "__main__":
    main()
