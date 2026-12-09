"""Génère le tableau de bord Grafana (config/grafana/dashboards/vibralora.json).

Plus lisible qu'un long fichier JSON écrit à la main : chaque panneau est décrit
par une fonction et une requête Flux (le langage de requête d'InfluxDB 2).
Après modification :
    python config/grafana/generer_dashboard.py
    docker compose restart grafana
"""

import json
from pathlib import Path

SOURCE = {"type": "influxdb", "uid": "influxdb-vibralora"}
SORTIE = Path(__file__).parent / "dashboards" / "vibralora.json"
# Version de Grafana (docker-compose.yml). Sans elle, Grafana croit les panneaux anciens
# et les « migre », ce qui efface la configuration du graphique XY (spectre).
VERSION_GRAFANA = "11.6.0"
# Dernière valeur de chaque pompe, sans l'heure (sinon l'heure s'affiche comme une valeur)
DERNIERE_VALEUR = '\n  |> last()\n  |> drop(columns: ["_time"])'

# Couleurs des états (mêmes partout)
ETATS = {
    "NORMAL": ("green", "NORMAL"),
    "SURVEILLANCE": ("orange", "SURVEILLANCE"),
    "ALERTE": ("red", "ALERTE"),
}
DEFAUTS = {
    "bague_ext": ("red", "Bague extérieure (BPFO)"),
    "bague_int": ("red", "Bague intérieure (BPFI)"),
    "bille": ("red", "Bille (BSF)"),
    "non_identifie": ("orange", "Non identifié"),
}


def flux(mesure: str, champ: str, filtre_pompe: bool = False, suite: str = "") -> str:
    """Requête Flux standard : une mesure, un champ, sur la période affichée."""
    pompe = ' and r.pompe =~ /^${pompe:regex}$/' if filtre_pompe else ""
    return (
        'from(bucket: "vibralora")\n'
        '  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
        f'  |> filter(fn: (r) => r._measurement == "{mesure}" and r._field == "{champ}"{pompe})\n'
        '  |> keep(columns: ["_time", "_value", "pompe"])' + suite
    )


def correspondances(table: dict) -> list:
    """Valeur texte -> couleur + libellé (value mappings de Grafana)."""
    return [{"type": "value", "options": {cle: {"color": couleur, "text": texte, "index": i}
                                          for i, (cle, (couleur, texte)) in enumerate(table.items())}}]


def panneau(id_, titre, type_, x, y, w, h, requetes, options=None, defaults=None, overrides=None, description=""):
    return {
        "id": id_, "title": titre, "type": type_, "description": description,
        "pluginVersion": VERSION_GRAFANA,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "datasource": SOURCE,
        "targets": [{"refId": chr(65 + i), "datasource": SOURCE, "query": q} for i, q in enumerate(requetes)],
        "options": options or {},
        "fieldConfig": {"defaults": defaults or {}, "overrides": overrides or []},
    }


def courbe(id_, titre, x, y, w, h, mesure, champ, unite="none", seuil=None, description=""):
    """Graphique temporel d'un indicateur, une courbe par pompe, avec un seuil éventuel."""
    seuils = {"mode": "absolute", "steps": [{"color": "green", "value": None}]}
    if seuil is not None:
        seuils["steps"].append({"color": "red", "value": seuil})
    return panneau(
        id_, titre, "timeseries", x, y, w, h, [flux(mesure, champ)],
        options={"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                 "tooltip": {"mode": "multi"}},
        defaults={"unit": unite, "displayName": "${__field.labels.pompe}", "thresholds": seuils,
                  "color": {"mode": "palette-classic"},
                  "custom": {"lineWidth": 2, "showPoints": "never", "spanNulls": True,
                             "thresholdsStyle": {"mode": "line+area" if seuil is not None else "off"},
                             "fillOpacity": 0}},
        description=description,
    )


def spectre():
    """Dernier spectre d'enveloppe de la pompe choisie + lignes BPFO / BSF / BPFI."""
    def requete(serie, nom):
        return (
            'from(bucket: "vibralora")\n'
            '  |> range(start: 1970-01-01T00:00:00Z, stop: 1970-01-02T00:00:00Z)\n'
            f'  |> filter(fn: (r) => r._measurement == "spectre" and r.pompe == "${{pompe}}" and r.serie == "{serie}")\n'
            '  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")\n'
            '  |> group()\n'
            f'  |> map(fn: (r) => ({{"Fréquence (Hz)": r.frequence, "{nom}": r.amplitude}}))'
        )
    noms = [("spectre", "Spectre d'enveloppe"), ("BPFO", "BPFO (bague ext.)"),
            ("BSF", "BSF (bille)"), ("BPFI", "BPFI (bague int.)")]
    couleurs = {"Spectre d'enveloppe": "blue", "BPFO (bague ext.)": "red",
                "BSF (bille)": "purple", "BPFI (bague int.)": "orange"}
    series = [{"frame": {"matcher": {"id": "byIndex", "options": i}},
               "x": {"matcher": {"id": "byName", "options": "Fréquence (Hz)"}},
               "y": {"matcher": {"id": "byName", "options": nom}}}
              for i, (_, nom) in enumerate(noms)]
    overrides = [{"matcher": {"id": "byName", "options": nom},
                  "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": couleur}}]
                  + ([{"id": "custom.show", "value": "points"}, {"id": "custom.pointSize", "value": {"fixed": 4}}]
                     if nom != "Spectre d'enveloppe" else [])}
                 for nom, couleur in couleurs.items()]
    return panneau(
        10, "Spectre d'enveloppe (FFT) – dernier diagnostic de ${pompe}", "xychart", 0, 21, 16, 11,
        [requete(serie, nom) for serie, nom in noms],
        options={"mapping": "manual", "series": series,
                 "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                 "tooltip": {"mode": "single"}},
        defaults={"custom": {"show": "lines", "lineWidth": 1, "pointSize": {"fixed": 3},
                             "axisLabel": ""},
                  "color": {"mode": "palette-classic"}},
        overrides=overrides,
        description="Mode diagnostic : bloc de signal brut envoyé en fragments, enveloppe (Hilbert) puis FFT. "
                    "Un pic sur une ligne pointillée désigne le roulement défectueux.",
    )


def tableau_de_bord() -> dict:
    p = []

    # Ligne 1 : état actuel et dernier diagnostic de chaque pompe
    p.append(panneau(
        1, "État des pompes", "stat", 0, 0, 12, 5, [flux("etat", "etat", suite=DERNIERE_VALEUR)],
        options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "/.*/", "values": False},
                 "colorMode": "background", "graphMode": "none", "textMode": "value_and_name",
                 "justifyMode": "center", "orientation": "horizontal"},
        defaults={"displayName": "${__field.labels.pompe}", "mappings": correspondances(ETATS),
                  "color": {"mode": "thresholds"},
                  "thresholds": {"mode": "absolute", "steps": [{"color": "text", "value": None}]}},
        description="Dernier état calculé par le moteur de règles (fenêtre glissante, seuils, hystérésis).",
    ))
    p.append(panneau(
        2, "Dernier diagnostic", "stat", 12, 0, 12, 5, [flux("diagnostic", "defaut", suite=DERNIERE_VALEUR)],
        options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "/.*/", "values": False},
                 "colorMode": "background", "graphMode": "none", "textMode": "value_and_name",
                 "justifyMode": "center", "orientation": "horizontal"},
        defaults={"displayName": "${__field.labels.pompe}", "mappings": correspondances(DEFAUTS),
                  "color": {"mode": "thresholds"},
                  "thresholds": {"mode": "absolute", "steps": [{"color": "text", "value": None}]}},
        description="Résultat de l'analyse d'enveloppe sur le dernier bloc brut reçu.",
    ))

    # Ligne 2 : évolution des états (anomalies dans le temps)
    p.append(panneau(
        3, "Évolution des états", "state-timeline", 0, 5, 24, 6, [flux("etat", "etat")],
        options={"showValue": "auto", "mergeValues": True, "rowHeight": 0.8,
                 "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True}},
        defaults={"displayName": "${__field.labels.pompe}", "mappings": correspondances(ETATS),
                  "color": {"mode": "thresholds"},
                  "thresholds": {"mode": "absolute", "steps": [{"color": "text", "value": None}]},
                  "custom": {"fillOpacity": 80, "lineWidth": 0}},
    ))

    # Ligne 3 : indicateurs du mode normal (résumé de 19 octets)
    p.append(courbe(4, "RMS (g)", 0, 11, 8, 10, "vibration", "rms", seuil=0.30,
                    description="Énergie de la vibration. Seuil statique : 0,30 g."))
    p.append(courbe(5, "Kurtosis", 8, 11, 8, 10, "vibration", "kurtosis", seuil=4.0,
                    description="≈ 3 pour un roulement sain ; augmente avec les chocs. Seuil : 4."))
    p.append(courbe(6, "Facteur de crête", 16, 11, 8, 10, "vibration", "facteur_crete", seuil=6.0,
                    description="Crête / RMS. Seuil : 6."))

    # Ligne 4 : spectre + journal des alarmes
    p.append(spectre())
    p.append(panneau(
        11, "Journal des alarmes", "table", 16, 21, 8, 11,
        ['from(bucket: "vibralora")\n'
         '  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
         '  |> filter(fn: (r) => r._measurement == "alarme" and (r._field == "etat" or r._field == "motifs"))\n'
         '  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")\n'
         '  |> group()\n'
         '  |> keep(columns: ["_time", "pompe", "etat", "motifs"])\n'
         '  |> sort(columns: ["_time"], desc: true)\n'
         '  |> limit(n: 50)'],
        options={"showHeader": True, "cellHeight": "sm"},
        overrides=[
            {"matcher": {"id": "byName", "options": "_time"},
             "properties": [{"id": "displayName", "value": "Heure"}, {"id": "custom.width", "value": 150}]},
            {"matcher": {"id": "byName", "options": "pompe"}, "properties": [{"id": "displayName", "value": "Pompe"}]},
            {"matcher": {"id": "byName", "options": "etat"},
             "properties": [{"id": "displayName", "value": "Nouvel état"},
                            {"id": "mappings", "value": correspondances(ETATS)},
                            {"id": "custom.cellOptions", "value": {"type": "color-text"}}]},
            {"matcher": {"id": "byName", "options": "motifs"}, "properties": [{"id": "displayName", "value": "Motifs"}]},
        ],
        description="Une ligne à chaque changement d'état (pas à chaque message).",
    ))

    # Ligne 5 : température et état du réseau LoRaWAN
    p.append(courbe(7, "Température (°C)", 0, 32, 6, 8, "vibration", "temperature", unite="celsius"))
    p.append(courbe(8, "RSSI (dBm)", 6, 32, 6, 8, "reseau", "rssi", unite="dBm",
                    description="Puissance reçue par la passerelle."))
    p.append(courbe(9, "SNR (dB)", 12, 32, 6, 8, "reseau", "snr", unite="dB",
                    description="Rapport signal/bruit à la passerelle."))
    p.append(panneau(
        12, "Temps d'antenne cumulé", "bargauge", 18, 32, 6, 8,
        [flux("reseau", "temps_antenne_ms", suite="\n  |> sum()")],
        options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                 "orientation": "horizontal", "displayMode": "basic", "showUnfilled": True},
        defaults={"unit": "ms", "displayName": "${__field.labels.pompe}", "min": 0,
                  "color": {"mode": "palette-classic"}},
        description="Somme des durées d'émission sur la période (SF7, 125 kHz). "
                    "Le mode diagnostic coûte beaucoup plus que le mode normal.",
    ))

    variable_pompe = {
        "name": "pompe", "label": "Pompe (spectre)", "type": "query", "datasource": SOURCE,
        "query": 'import "influxdata/influxdb/schema"\nschema.tagValues(bucket: "vibralora", tag: "pompe")',
        "definition": "pompes", "refresh": 2, "sort": 1, "multi": False, "includeAll": False,
        "current": {"text": "pompe2", "value": "pompe2"},
    }
    return {
        "uid": "vibralora", "title": "VibraLoRa – Surveillance des pompes", "tags": ["vibralora"],
        "timezone": "browser", "refresh": "10s", "schemaVersion": 39, "editable": True,
        "time": {"from": "now-30m", "to": "now"},
        "templating": {"list": [variable_pompe]},
        "panels": p,
    }


if __name__ == "__main__":
    SORTIE.parent.mkdir(parents=True, exist_ok=True)
    SORTIE.write_text(json.dumps(tableau_de_bord(), indent=2, ensure_ascii=False), encoding="utf-8")
    print("écrit :", SORTIE)
