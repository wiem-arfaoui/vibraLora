# Prépare la sécurité de Mosquitto : certificats TLS + fichier de mots de passe.
# À lancer depuis la racine du dépôt, après avoir rempli .env :
#     powershell -ExecutionPolicy Bypass -File config/mosquitto/initialiser.ps1
#
# Les fichiers produits (certs/, passwd) sont secrets : ils ne vont PAS dans Git.

$ErrorActionPreference = "Stop"
$dossier = "config/mosquitto"
$certs = "$dossier/certs"
New-Item -ItemType Directory -Force $certs | Out-Null

# --- 1. Lecture du fichier .env --------------------------------------------
$env_vars = @{}
Get-Content ".env" | Where-Object { $_ -match "^\s*[^#].*=" } | ForEach-Object {
    $cle, $valeur = $_ -split "=", 2
    $env_vars[$cle.Trim()] = $valeur.Trim()
}

# --- 2. Certificats TLS (OpenSSL fourni avec Git for Windows) ---------------
$openssl = (Get-Command openssl -ErrorAction SilentlyContinue).Source
if (-not $openssl) { $openssl = "C:\Program Files\Git\mingw64\bin\openssl.exe" }

if (-not (Test-Path "$certs/serveur.crt")) {
    Write-Host "Génération des certificats TLS..."
    # Autorité de certification (CA) du projet, valable 1 an
    & $openssl req -x509 -newkey rsa:2048 -nodes -days 365 `
        -keyout "$certs/ca.key" -out "$certs/ca.crt" -subj "/CN=VibraLoRa CA"
    # Certificat du broker, signé par la CA ; valable pour localhost et le nom Docker "mosquitto"
    & $openssl req -newkey rsa:2048 -nodes `
        -keyout "$certs/serveur.key" -out "$certs/serveur.csr" -subj "/CN=localhost"
    Set-Content -Encoding ascii "$certs/san.ext" "subjectAltName=DNS:localhost,DNS:mosquitto,IP:127.0.0.1"
    & $openssl x509 -req -in "$certs/serveur.csr" -CA "$certs/ca.crt" -CAkey "$certs/ca.key" `
        -CAcreateserial -out "$certs/serveur.crt" -days 365 -extfile "$certs/san.ext"
    Remove-Item "$certs/serveur.csr", "$certs/san.ext"
} else {
    Write-Host "Certificats déjà présents."
}

# --- 3. Mots de passe (hachés par mosquitto_passwd) -------------------------
# On utilise de préférence l'outil de l'image Docker eclipse-mosquitto:2.0 :
# son format de hachage est lu à la fois par Mosquitto 2.0 (Docker) et 2.1 (Windows),
# alors que le format de l'outil Windows 2.1 n'est PAS lu par l'image Docker 2.0.
$utilisateurs = @{
    "processor"  = $env_vars["MQTT_MOT_DE_PASSE"]
    "chirpstack" = $env_vars["MQTT_CHIRPSTACK_MOT_DE_PASSE"]
    "lecteur"    = $env_vars["MQTT_LECTEUR_MOT_DE_PASSE"]
}
foreach ($nom in $utilisateurs.Keys) {
    $mdp = $utilisateurs[$nom]
    if (-not $mdp -or $mdp -eq "REMPLACER") { throw "Mot de passe MQTT de '$nom' manquant dans .env" }
}

$docker = Get-Command docker -ErrorAction SilentlyContinue
docker info *> $null
if ($docker -and $?) {
    $commandes = ($utilisateurs.Keys | ForEach-Object { "mosquitto_passwd -b /tmp/p $_ '$($utilisateurs[$_])'" }) -join " && "
    $contenu = docker run --rm eclipse-mosquitto:2.0 sh -c "touch /tmp/p && chmod 0700 /tmp/p && $commandes && cat /tmp/p"
    [IO.File]::WriteAllText("$PWD/$dossier/passwd", ($contenu -join "`n") + "`n")
} else {
    Write-Host "Docker absent : utilisation de mosquitto_passwd de Windows (non lisible par l'image Docker 2.0)."
    $passwd = "C:\Program Files\mosquitto\mosquitto_passwd.exe"
    if (-not (Test-Path $passwd)) { throw "mosquitto_passwd introuvable : installez Mosquitto." }
    if (Test-Path "$dossier/passwd") { Remove-Item "$dossier/passwd" }
    New-Item -ItemType File "$dossier/passwd" | Out-Null
    foreach ($nom in $utilisateurs.Keys) { & $passwd -b "$dossier/passwd" $nom $utilisateurs[$nom] }
}
Write-Host "OK : certificats dans $certs, utilisateurs : $($utilisateurs.Keys -join ', ')"
