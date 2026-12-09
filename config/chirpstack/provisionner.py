"""Enregistre la passerelle et les 3 pompes dans ChirpStack, via l'API REST.

À lancer une fois, après `docker compose up -d`, depuis la racine du dépôt :
    python config/chirpstack/provisionner.py

Ce que le script crée (s'il ne l'a pas déjà créé) :
  - la passerelle GATEWAY_EUI ;
  - un profil d'appareil "Capteur vibration" (EU868, LoRaWAN 1.0.3, OTAA) ;
  - l'application "VibraLoRa" ;
  - les appareils pompe1..3 avec leur AppKey (lues dans .env).

Le jeton d'API (CHIRPSTACK_API_TOKEN) se crée avec :
    docker compose exec chirpstack chirpstack -c /etc/chirpstack create-api-key --name vibralora
"""

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

NOM_APPLICATION = "VibraLoRa"
NOM_PROFIL = "Capteur vibration"


def charger_env(chemin: str = ".env") -> None:
    """Copie les lignes CLE=valeur du fichier .env dans les variables d'environnement."""
    if not Path(chemin).exists():
        return
    for ligne in Path(chemin).read_text(encoding="utf-8").splitlines():
        if "=" in ligne and not ligne.lstrip().startswith("#"):
            cle, valeur = ligne.split("=", 1)
            os.environ.setdefault(cle.strip(), valeur.strip())


def api(methode: str, chemin: str, corps: dict | None = None) -> dict:
    """Appelle l'API REST de ChirpStack et renvoie la réponse JSON."""
    url = os.environ.get("CHIRPSTACK_API_URL", "http://localhost:8090") + chemin
    donnees = json.dumps(corps).encode() if corps is not None else None
    requete = urllib.request.Request(url, data=donnees, method=methode, headers={
        "Content-Type": "application/json",
        "Grpc-Metadata-Authorization": "Bearer " + os.environ["CHIRPSTACK_API_TOKEN"],
    })
    with urllib.request.urlopen(requete, timeout=10) as reponse:
        return json.loads(reponse.read() or b"{}")


def creer(chemin: str, corps: dict, description: str) -> dict | None:
    """POST ; si l'objet existe déjà, on le signale et on continue."""
    try:
        resultat = api("POST", chemin, corps)
        print(f"  créé       : {description}")
        return resultat
    except urllib.error.HTTPError as erreur:
        message = erreur.read().decode(errors="replace")
        if erreur.code == 409 or "already exists" in message or "duplicate key" in message:
            print(f"  existe déjà : {description}")
            return None
        raise SystemExit(f"Erreur {erreur.code} pour {description} : {message}")


def trouver(chemin: str, nom: str) -> str | None:
    """Cherche un objet par son nom dans une liste de l'API ; renvoie son id."""
    for objet in api("GET", chemin)["result"]:
        if objet["name"] == nom:
            return objet["id"]
    return None


def main() -> None:
    charger_env()
    if not os.environ.get("CHIRPSTACK_API_TOKEN"):
        raise SystemExit("CHIRPSTACK_API_TOKEN est vide dans .env (voir l'aide en haut du script).")

    # Le "tenant" (organisation) créé par défaut par ChirpStack
    tenant_id = api("GET", "/api/tenants?limit=10")["result"][0]["id"]
    print("Tenant :", tenant_id)

    # 1. Passerelle
    gateway_eui = os.environ.get("GATEWAY_EUI", "0016C001FF000001").lower()
    creer("/api/gateways", {"gateway": {
        "gatewayId": gateway_eui, "name": "passerelle-station", "tenantId": tenant_id,
        "description": "Passerelle simulée (gateway_sim)", "statsInterval": 30,
    }}, f"passerelle {gateway_eui}")

    # 2. Profil d'appareil : décrit la façon dont le capteur parle LoRaWAN
    profil_id = trouver(f"/api/device-profiles?tenantId={tenant_id}&limit=100", NOM_PROFIL)
    if profil_id is None:
        profil_id = creer("/api/device-profiles", {"deviceProfile": {
            "tenantId": tenant_id, "name": NOM_PROFIL, "region": "EU868",
            "macVersion": "LORAWAN_1_0_3", "regParamsRevision": "A",
            "adrAlgorithmId": "default", "supportsOtaa": True,
            "uplinkInterval": 60, "flushQueueOnActivate": True,
        }}, f"profil '{NOM_PROFIL}'")["id"]
    else:
        print(f"  existe déjà : profil '{NOM_PROFIL}'")

    # 3. Application : regroupe les capteurs ; son id apparaît dans les topics MQTT
    application_id = trouver(f"/api/applications?tenantId={tenant_id}&limit=100", NOM_APPLICATION)
    if application_id is None:
        application_id = creer("/api/applications", {"application": {
            "tenantId": tenant_id, "name": NOM_APPLICATION,
            "description": "Maintenance prédictive des pompes",
        }}, f"application '{NOM_APPLICATION}'")["id"]
    else:
        print(f"  existe déjà : application '{NOM_APPLICATION}'")

    # 4. Appareils + clés OTAA
    for n in (1, 2, 3):
        dev_eui = os.environ.get(f"POMPE{n}_DEV_EUI", "").lower()
        app_key = os.environ.get(f"POMPE{n}_APP_KEY", "")
        if not dev_eui or len(app_key) != 32:
            print(f"  ignorée    : pompe{n} (DevEUI ou AppKey manquante dans .env)")
            continue
        creer("/api/devices", {"device": {
            "devEui": dev_eui, "name": f"pompe{n}", "applicationId": application_id,
            "deviceProfileId": profil_id,
            "skipFcntCheck": False,   # contrôle du FCnt actif : protège contre le rejeu
        }}, f"appareil pompe{n} ({dev_eui})")
        # En LoRaWAN 1.0.x, ChirpStack v4 attend l'AppKey dans le champ "nwkKey".
        cles = {"deviceKeys": {"nwkKey": app_key, "appKey": app_key}}
        try:
            api("POST", f"/api/devices/{dev_eui}/keys", cles)
        except urllib.error.HTTPError:
            api("PUT", f"/api/devices/{dev_eui}/keys", cles)   # clés déjà présentes : mise à jour

    print("\nApplication id :", application_id)
    print("Topic des uplinks : application/" + application_id + "/device/+/event/up")
    print("Interface web : http://localhost:8080 (admin / admin au premier lancement)")


if __name__ == "__main__":
    main()
