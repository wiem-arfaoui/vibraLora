"""Faux serveur réseau minimal, pour développer et tester SANS Docker.

Il remplace ChirpStack (+ Gateway Bridge) pendant le développement :
- côté passerelle : protocole UDP Semtech (port 1700) ;
- sécurité d'un serveur réseau : MIC du Join Request, MIC des données,
  compteur FCnt (anti-rejeu), une session par capteur ;
- côté application (optionnel) : publie les uplinks sur MQTT au même
  format JSON que ChirpStack v4, et reçoit les ordres de downlink :
      application/{id}/device/{dev_eui}/event/up
      application/{id}/device/{dev_eui}/command/down

Ce n'est PAS ChirpStack : la démo finale et les preuves de sécurité
se feront avec le vrai ChirpStack (Docker).

Lancement (depuis la racine du dépôt, Mosquitto démarré, .env rempli) :
    python -m tests.faux_chirpstack
"""

import base64
import json
import logging
import os
import socket
import threading
import uuid
from datetime import datetime, timezone

from gateway_sim import semtech
from node_sim.lorawan import (JOIN_ACCEPT, JOIN_REQUEST, UNCONFIRMED_DOWN, MicInvalide,
                              aes_dechiffrer, calculer_mic, construire_trame,
                              deriver_cles_session, inverser, lire_trame)

log = logging.getLogger("faux-chirpstack")


class Session:
    """État d'un capteur connu du serveur."""

    def __init__(self, nom: str, dev_eui: bytes, app_key: bytes, dev_addr: bytes):
        self.nom, self.dev_eui, self.app_key, self.dev_addr = nom, dev_eui, app_key, dev_addr
        self.nwk_skey = self.app_skey = None
        self.dernier_fcnt = -1
        self.fcnt_down = 0
        self.downlinks_en_attente = []   # [(fport, payload)]


class FauxChirpStack:
    def __init__(self, appareils: dict, port: int = 0, application_id: str = "vibralora-dev"):
        """appareils : {nom: (dev_eui, app_key)} en bytes."""
        self.sessions = {}
        for i, (nom, (dev_eui, app_key)) in enumerate(appareils.items(), start=1):
            dev_addr = bytes.fromhex(f"01ABCD{i:02X}")
            self.sessions[dev_eui] = Session(nom, dev_eui, app_key, dev_addr)
        self.application_id = application_id
        self.mqtt = None

        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.1", port))
        self.port = self.socket.getsockname()[1]
        self.passerelle = None           # adresse apprise grâce au PULL_DATA
        self.recus = []                  # [(nom, fport, payload)] acceptés
        self.rejets = []                 # raisons des trames refusées
        self.actif = True
        threading.Thread(target=self._boucle, daemon=True).start()

    def arreter(self):
        self.actif = False
        self.socket.close()
        if self.mqtt:
            self.mqtt.loop_stop()
            self.mqtt.disconnect()

    def mettre_en_file(self, dev_eui: bytes, fport: int, payload: bytes):
        """Downlink envoyé au capteur après son prochain uplink (classe A)."""
        self.sessions[dev_eui].downlinks_en_attente.append((fport, payload))

    # --- Côté passerelle (UDP Semtech) -----------------------------------------

    def _boucle(self):
        while self.actif:
            try:
                donnees, adresse = self.socket.recvfrom(65535)
                p = semtech.lire_paquet(donnees)
            except (OSError, ValueError):
                continue
            if p["type"] == semtech.PULL_DATA:
                self.passerelle = adresse
                self.socket.sendto(semtech.paquet(semtech.PULL_ACK, jeton=p["jeton"]), adresse)
            elif p["type"] == semtech.PUSH_DATA:
                self.socket.sendto(semtech.paquet(semtech.PUSH_ACK, jeton=p["jeton"]), adresse)
                # Notre passerelle utilise le même port UDP pour PUSH et PULL :
                # on peut donc retenir son adresse avant même le premier PULL_DATA.
                self.passerelle = self.passerelle or adresse
                for rx in (p["json"] or {}).get("rxpk", []):
                    try:
                        self._traiter_trame(base64.b64decode(rx["data"]), rx, p["eui"])
                    except Exception:   # une trame bizarre ne doit pas arrêter le serveur
                        log.exception("erreur sur une trame")

    def _envoyer_downlink(self, trame: bytes, tmst: int):
        txpk = {"imme": False, "tmst": (tmst + 1_000_000) & 0xFFFFFFFF, "freq": 868.1, "rfch": 0,
                "powe": 14, "modu": "LORA", "datr": "SF7BW125", "codr": "4/5", "ipol": True,
                "size": len(trame), "data": base64.b64encode(trame).decode()}
        self.socket.sendto(semtech.paquet(semtech.PULL_RESP, contenu={"txpk": txpk}), self.passerelle)

    def _traiter_trame(self, trame: bytes, rx: dict, gateway_eui: bytes):
        if trame[0] == JOIN_REQUEST:
            self._traiter_join(trame, rx["tmst"])
            return

        dev_addr = inverser(trame[1:5])
        session = next((s for s in self.sessions.values() if s.dev_addr == dev_addr and s.nwk_skey), None)
        if session is None:
            self.rejets.append("DevAddr inconnu")
            return
        try:
            infos = lire_trame(session.nwk_skey, session.app_skey, trame)
        except MicInvalide:
            self.rejets.append("MIC invalide")
            log.warning("%s : trame rejetée, MIC invalide", session.nom)
            return
        if infos["fcnt"] <= session.dernier_fcnt:
            self.rejets.append("FCnt déjà vu")
            log.warning("%s : trame rejetée, FCnt %d déjà vu (rejeu)", session.nom, infos["fcnt"])
            return
        session.dernier_fcnt = infos["fcnt"]
        self.recus.append((session.nom, infos["fport"], infos["payload"]))
        log.info("%s : uplink FCnt=%d FPort=%s %d octets", session.nom, infos["fcnt"], infos["fport"], len(infos["payload"]))
        self._publier_uplink(session, infos, rx, gateway_eui)

        if session.downlinks_en_attente:
            fport, payload = session.downlinks_en_attente.pop(0)
            self._envoyer_downlink(construire_trame(session.nwk_skey, session.app_skey, session.dev_addr,
                                                    session.fcnt_down, fport, payload, UNCONFIRMED_DOWN), rx["tmst"])
            log.info("%s : downlink FPort=%d %s", session.nom, fport, payload.hex())
            session.fcnt_down += 1

    def _traiter_join(self, trame: bytes, tmst: int):
        session = self.sessions.get(inverser(trame[9:17]))
        if session is None:
            self.rejets.append("join: DevEUI inconnu")
            return
        if calculer_mic(session.app_key, trame[:-4]) != trame[-4:]:
            self.rejets.append("join: MIC invalide")
            log.warning("%s : Join refusé, MIC invalide (mauvaise AppKey)", session.nom)
            return
        dev_nonce = int.from_bytes(trame[17:19], "little")
        app_nonce, net_id = os.urandom(3), bytes(3)
        session.nwk_skey, session.app_skey = deriver_cles_session(session.app_key, app_nonce, net_id, dev_nonce)
        session.dernier_fcnt, session.fcnt_down = -1, 0
        contenu = app_nonce + net_id + inverser(session.dev_addr) + bytes([0x00, 0x01])
        mic = calculer_mic(session.app_key, bytes([JOIN_ACCEPT]) + contenu)
        self._envoyer_downlink(bytes([JOIN_ACCEPT]) + aes_dechiffrer(session.app_key, contenu + mic), tmst)
        log.info("%s : Join accepté, DevAddr=%s", session.nom, session.dev_addr.hex().upper())

    # --- Côté application (MQTT, format ChirpStack v4) ----------------------------

    def connecter_mqtt(self, hote: str, port: int, utilisateur: str, mot_de_passe: str, ca: str | None):
        import paho.mqtt.client as mqtt   # importé ici : inutile pour les tests sans MQTT

        self.mqtt = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="faux-chirpstack")
        self.mqtt.username_pw_set(utilisateur, mot_de_passe)
        if ca:
            self.mqtt.tls_set(ca_certs=ca)
        topic = f"application/{self.application_id}/device/+/command/down"
        self.mqtt.on_connect = lambda client, *_: client.subscribe(topic)
        self.mqtt.on_message = self._recevoir_commande
        self.mqtt.connect(hote, port)
        self.mqtt.loop_start()

    def _recevoir_commande(self, client, userdata, message):
        commande = json.loads(message.payload)
        dev_eui = bytes.fromhex(commande["devEui"])
        if dev_eui in self.sessions:
            self.mettre_en_file(dev_eui, commande["fPort"], base64.b64decode(commande["data"]))
            log.info("%s : downlink mis en file", self.sessions[dev_eui].nom)

    def _publier_uplink(self, session: Session, infos: dict, rx: dict, gateway_eui: bytes):
        if self.mqtt is None:
            return
        dev_eui = session.dev_eui.hex()
        sf = int(rx["datr"].split("BW")[0][2:])
        evenement = {
            "deduplicationId": str(uuid.uuid4()),
            "time": datetime.now(timezone.utc).isoformat(),
            "deviceInfo": {"applicationId": self.application_id, "applicationName": "vibralora",
                           "deviceName": session.nom, "devEui": dev_eui},
            "devAddr": session.dev_addr.hex(),
            "fCnt": infos["fcnt"],
            "fPort": infos["fport"],
            "data": base64.b64encode(infos["payload"]).decode(),
            "rxInfo": [{"gatewayId": gateway_eui.hex(), "rssi": rx["rssi"], "snr": rx["lsnr"]}],
            "txInfo": {"frequency": int(rx["freq"] * 1_000_000),
                       "modulation": {"lora": {"bandwidth": 125000, "spreadingFactor": sf, "codeRate": "CR_4_5"}}},
        }
        self.mqtt.publish(f"application/{self.application_id}/device/{dev_eui}/event/up", json.dumps(evenement))


def main():
    from processor.main import charger_env

    charger_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", datefmt="%H:%M:%S")
    appareils = {}
    for n in (1, 2, 3):
        dev_eui, app_key = os.environ.get(f"POMPE{n}_DEV_EUI"), os.environ.get(f"POMPE{n}_APP_KEY")
        if dev_eui and app_key and "REMPLACER" not in app_key:
            appareils[f"pompe{n}"] = (bytes.fromhex(dev_eui), bytes.fromhex(app_key))
    serveur = FauxChirpStack(appareils, port=1700,
                             application_id=os.environ.get("CHIRPSTACK_APPLICATION_ID", "vibralora-dev"))
    serveur.connecter_mqtt(os.environ.get("MQTT_HOTE", "localhost"), int(os.environ.get("MQTT_PORT", "8883")),
                           "chirpstack", os.environ["MQTT_CHIRPSTACK_MOT_DE_PASSE"], os.environ.get("MQTT_CA"))
    log.info("faux ChirpStack : UDP Semtech sur le port 1700, %d capteurs : %s",
             len(appareils), ", ".join(appareils))
    threading.Event().wait()


if __name__ == "__main__":
    main()
