🇬🇧 [English](INSTALL.md) | 🇩🇪 [Deutsch](INSTALL.de.md)

# V4Z00 Mail Relay installieren

[Zurück zur README](README.de.md)

> **WIP:** main (0.2.6) basiert auf `d820fecb9f7941f6ae38165868e4c7d9dffb269f`.
> Die Registry-Anleitung beschreibt die getrennte getestete Staging-Vorschau
> `3978c9340ab04614d2d62551ea9575e44472f296`; für deren Compose-Dateien den
> Stand separat auschecken. Für keinen der Stände besteht eine Produktivfreigabe.

## Inhaltsverzeichnis

- [Main: lokaler Build](#main-lokaler-build)
- [Staging: Compose und Umgebung](#staging-compose-und-umgebung)
- [Standalone initialisieren](#standalone-initialisieren)
- [HA, Update und Rückweg](#ha-update-und-rückweg)
- [Optionaler lokaler Staging-Build](#optionaler-lokaler-staging-build)
- [Zurückgestellte Queue-Nachricht untersuchen](#zurückgestellte-queue-nachricht-untersuchen)

## Main: lokaler Build

Linux mit Docker Engine ab 28 verwenden. In einem neuen dedizierten Checkout
[compose.yml](compose.yml) und [docker/bootstrap-example.sh](docker/bootstrap-example.sh)
prüfen. Das Skript ändert Besitzrechte, verweigert vorhandene Konfiguration und
verwendet seine eigenen fest eingetragenen `docker run -e`-Werte; es liest diese
nicht aus `.env`. Nur nicht geheime Beispielwerte anpassen. Zugangsdaten nie in
Umgebungsvariablen oder Befehlsargumenten ablegen.

```sh
cp examples/environment.example .env
# .env und docker/bootstrap-example.sh für die Umgebung prüfen und anpassen.
sudo sh docker/bootstrap-example.sh
# Native Dateien geschützt bereitstellen:
# secrets/egress/smtp_password: 11004:11010, 0600
# secrets/smtp.key und secrets/smtp.crt: 11003:11010, 0600
# secrets/web/admin_token: 11001:11011, 0600
docker compose --profile web up -d --build --wait
docker compose --profile web ps
```

Das separate Admin-Token besteht aus 32 zufälligen Bytes als 64 kleine
Hex-Zeichen. Die Initialisierung berechtigt keine Clients. Diese und die
Providerbindung vor dem Zustelltest ausdrücklich konfigurieren. Web und SMTP
sind standardmäßig an Loopback gebunden. Für Fernzugriff authentifizierenden
HTTPS-Proxy und Firewall einsetzen; der Proxy ersetzt nicht das Admin-Token.
Weitere Sicherheitshinweise stehen in der [README](README.de.md).

## Staging: Compose und Umgebung

Linux x86-64, Docker Engine 28+ und Compose 2.24.4+ verwenden. Das
[GHCR-Paket](https://github.com/v4z00/V4Z00-Mail-Relay/pkgs/container/v4z00-mail-relay)
ist eine WIP-Vorschau. Alle vier Images des getesteten Staging-Satzes
`sha-3978c9340ab0` wurden erfolgreich anonym geladen; die vier Digests vor
erneuter Nutzung überprüfen. Keine Veröffentlichung nach `main` und keine Produktivabnahme
wird behauptet. Sicherheitsregeln vor Freigabe eines Listeners prüfen.

Die folgenden Staging-Dateien stammen **nicht** aus dem Main-Baum:
[docker-compose.yml](https://github.com/v4z00/V4Z00-Mail-Relay/blob/3978c9340ab04614d2d62551ea9575e44472f296/docker-compose.yml)
und [.env.example](https://github.com/v4z00/V4Z00-Mail-Relay/blob/3978c9340ab04614d2d62551ea9575e44472f296/.env.example).
Sie lassen sich in ein neues dediziertes Verzeichnis kopieren oder unter dem
vollständigen Commit laden:

```sh
ref=3978c9340ab04614d2d62551ea9575e44472f296
raw="https://raw.githubusercontent.com/v4z00/V4Z00-Mail-Relay/$ref"
curl -fsSL "$raw/docker-compose.yml" -o docker-compose.yml
curl -fsSL "$raw/.env.example" -o .env.example
cp .env.example .env
```

In `.env` ausschließlich nicht geheime Werte anpassen.
`MAIL_RELAY_IMAGE_TAG=sha-3978c9340ab0` bezeichnet einen getesteten
Staging-Kandidaten. Nur dieser Staging-Pin ist hier belegt; die Verfügbarkeit
anderer Tags nicht voraussetzen. Ein Wert wählt den gesamten Satz: Worker ohne Präfix sowie
`queue-`, `web-` und `keepalived-` mit demselben Suffix. Die CI-Zusammenfassung
nennt SHA-Tags und Digests; Verfügbarkeit und alle vier Digests unabhängig
prüfen. Eine Paketversion ist nicht automatisch ein signiertes Release.

### Nicht geheime Variablen

Die acht Bootstrap-Einstellungen wirken nur bei einer neuen Initialisierung.

| Variable | Bedeutung |
|---|---|
| `MAIL_RELAY_IMAGE_TAG` | Gemeinsames Image-Tag; Standard `staging` ist beweglich. |
| `MANAGEMENT_MODE` | Konfigurationshoheit `standalone` oder `ansible`. |
| `WEB_READ_ONLY` | Bei `true` Standalone-UI schreibgeschützt; Ansible ist immer schreibgeschützt. |
| `PUBLIC_ORIGIN` | Exakte Browser-Origin, standardmäßig `http://127.0.0.1:8080`. |
| `WEB_PORT` | Webport auf Host-Loopback, standardmäßig `8080`. |
| `TRUSTED_PROXY_CIDRS` | Für Audit-Identität vertraute Proxy-Quellnetze, standardmäßig leer. |
| `SMTP_BIND` | SMTP-Bindeadresse auf dem Host, standardmäßig Loopback. |
| `SMTP_PORT_PUBLISH` | Veröffentlichter SMTP-Port, standardmäßig `1587`. |
| `NODE_ID` | Knotenkennung für Status, standardmäßig `relay-a`. |
| `RELAY_HOSTNAME` | Relay-Hostname für Bootstrap. |
| `SMTP_HOST` | Hostname der ausgehenden SMTP-Gegenstelle für Bootstrap. |
| `SMTP_PORT` | Port dieser Gegenstelle für Bootstrap. |
| `SMTP_SECURITY` | Transportmodus für Bootstrap, Beispiel `starttls`. |
| `SMTP_USERNAME` | Anmeldeidentität der Gegenstelle für Bootstrap. |
| `SMTP_PASSWORD_FILE` | Containerpfad zur nativen Passwortdatei, nicht deren Inhalt. |
| `MAIL_FROM` | Absenderadresse für Bootstrap. |
| `ALLOWED_NETWORKS` | Netzeingabe für Bootstrap; Clients werden dadurch nicht automatisch berechtigt. |

Für HA sind zusätzlich die auskommentierten `RELAY_NODE_IP` und
`RELAY_MACVLAN_NETWORK` für Knotenadresse und vorhandenes externes Macvlan-Netz
erforderlich.

```sh
docker compose -f docker-compose.yml --profile web config --quiet
docker compose -f docker-compose.yml --profile web pull
```

Bei öffentlichem Paket ist kein `docker login` nötig. Ohne UI `--profile web`
weglassen. Ein einzelnes Tag kann unabhängig geprüft werden:

```sh
docker pull ghcr.io/v4z00/v4z00-mail-relay:sha-3978c9340ab0
```

## Standalone initialisieren

Der einmalige Initialisierer richtet Verzeichnisrechte, Kontorichtlinie und eine
leere Menge an Clientregeln ein und überschreibt keinen vorhandenen Stack.
Er läuft als Docker-Betreiber und ändert den Besitzer des aktuellen Verzeichnisses
und seiner Stack-Unterverzeichnisse: ausschließlich im dedizierten Verzeichnis
ausführen. Keine Secrets in `.env` ablegen.

```sh
worker_image=$(docker compose -f docker-compose.yml config --images broker)
docker run --rm --pull never --user 0:0 --network none --env-file .env \
  --volume "$PWD:/bootstrap" "$worker_image" python -m tools.bootstrap

sudo install -o 11004 -g 11010 -m 0600 /secure/smtp-password secrets/egress/smtp_password
sudo install -o 11003 -g 11010 -m 0600 /secure/smtp.key secrets/smtp.key
sudo install -o 11003 -g 11010 -m 0600 /secure/smtp.crt secrets/smtp.crt
# Nur Webprofil: eigener 32-Byte-Zufallswert als kleine Hex-Zeichen.
sudo install -o 11001 -g 11011 -m 0600 /secure/relay-admin-token secrets/web/admin_token

docker compose -f docker-compose.yml --profile web up -d --pull never --no-build --wait
docker compose -f docker-compose.yml --profile web ps
```

`/secure/...` durch geschützte native Quelldateien ersetzen. Kontobearbeitung
erfordert `--profile web --profile standalone` und `MANAGEMENT_MODE=standalone`.
Einzelne Clients über die Betreiberrichtlinie und den unterstützten Entwurfs- und
Aktivierungsablauf freigeben; der Initialisierer selbst berechtigt keinen Client.
Bei Ansible-Hoheit verwaltet die [Ansible-Rolle](README.de.md#ansible-und-ha)
ihre Compose-Dateien und Richtlinien. Ihr Build-, Aktivierungs- und Rückweg
muss für den jeweils tatsächlich ausgecheckten Stand geprüft werden.

## HA, Update und Rückweg

Für Registry-HA die Staging-Datei
[docker-compose.ha.yml](https://github.com/v4z00/V4Z00-Mail-Relay/blob/3978c9340ab04614d2d62551ea9575e44472f296/docker-compose.ha.yml)
bei **jedem** Compose-Aufruf nach `-f docker-compose.yml` mit
`-f docker-compose.ha.yml` ergänzen. Ein vorhandenes externes Macvlan-Netz,
je Knoten eindeutige `RELAY_NODE_IP` und `NODE_ID` sowie eine geprüfte
`keepalived.conf` anhand des [Beispiels](examples/keepalived.conf) bereitstellen.
Der VIP-Pfad ersetzt den veröffentlichten SMTP-Port; die Queue bleibt lokal.
`nopreempt` verhindert den automatischen Rückwechsel auf den wieder verfügbaren
höher priorisierten Knoten. VRRP hat kein Quorum und kein Fencing.

1. Bei bestehendem Stack Projektname, Dateireihenfolge, Profile und Hoheit
   erhalten. Funktionierendes Tag, Digests, Konfiguration und Richtlinie
   dokumentieren; Wiederherstellung des dauerhaften Postfix-Spools prüfen.
2. Mit neuem Pin `config --quiet`, `pull` und zum freigegebenen Zeitpunkt
   `up -d --pull never --no-build --wait` ausführen. Lokale Gesundheit,
   tatsächlichen SMTP-/STARTTLS-Endpunkt und Zustellung unabhängig prüfen.
   Bei HA jeweils nur einen Knoten aktualisieren und prüfen.
3. Für den Rückweg vorigen getesteten Pin samt passender Compose-Dateien,
   Konfiguration und Richtlinie wiederherstellen, gegebenenfalls Images laden
   und denselben `up`-Aufruf und die Prüfungen wiederholen. Queue-Anbindung
   erhalten; niemals `down -v` für ein Image-Rollback verwenden. Ein Tagwechsel
   stellt weder Richtlinie noch Queue-Zustand wieder her.

## Optionaler lokaler Staging-Build

Einen Checkout des gewünschten Commits verwenden. Die gepinnten Basisimages
verwenden dieselben geprüften öffentlichen Spiegel wie die CI:

```sh
docker compose -f docker-compose.yml -f docker-compose.build.yml --profile web build broker queue web
docker compose -f docker-compose.yml -f docker-compose.build.yml --profile web up -d --pull never --no-build --wait
```

Bei Erstinitialisierung die lokale Worker-Referenz mit
`docker compose -f docker-compose.yml -f docker-compose.build.yml config --images broker`
ermitteln und im obigen Bootstrap verwenden. Für einen bestehenden lokalen
HA-Build die ursprüngliche Kombination `docker compose -f compose.yml -f
compose.hostdata.yml -f compose.macvlan.yml` samt Profilen, Projektnamen und
Einstellungen beibehalten. Die beiden HA-Overlays nicht vermischen.

## Zurückgestellte Queue-Nachricht untersuchen

Zuerst den gespeicherten SMTP-Umschlagabsender prüfen. Postfix kann bei leerem
Absender `MAILER-DAEMON` anzeigen; das beweist keinen nichtleeren Absender.
Ein lokal erzeugter Zustellbericht kann den leeren Absender (`<>`) und keinen
Routenheader haben. Der Versand akzeptiert ihn nur, wenn genau ein aktives Konto
den Umschlagempfänger als ursprünglichen Absender zulässt und dieses Konto auch
den Empfänger erlaubt. Eine vorhandene Route muss dasselbe Konto nennen.
Logs unterscheiden `return_account_not_unique`, `recipient_denied`,
`return_route_mismatch`, `queue_route_ambiguous` und `account_policy_unavailable`.
Beim Provider bleibt der Umschlagabsender leer.

`sender_denied_default_route` bedeutet, dass ein nichtleerer Umschlagabsender
nach Wahl des Standardprofils mangels `X-V4Z00-Route` die Absenderfreigabe
nicht erfüllt hat. Für diese Nachricht wurde keine Providerverbindung versucht.
`sender_denied` bezeichnet dieselbe Prüfung bei vorhandenem Routenheader.
Diese Logs enthalten nur Kategorienamen.

Die Untersuchung unter geschütztem Betreiberzugriff auf dem Knoten durchführen.
Eine geschützte Stichprobe anhand von Zeit und tatsächlichem SMTP-Pfad abgleichen:
annehmender Listener, aktive Richtlinienrevision, lokaler Pickup oder SMTP-Übergabe
und Zuordnung des identifizierten Clients zur erwarteten Eingangsregel.
Umschlag und Kontofreigabe lokal vergleichen. Nur Anzahlen und Kategorien
weitergeben; Queue-IDs, Adressen, vollständige Header und Nachrichteninhalte
bleiben in der geschützten Sitzung. Fehlende Route, `Received`, andere Header
oder die Loopback-Verbindung des Versands belegen keine Clientidentität und
berechtigen keine Absenderumschreibung.

Neue Nachrichten über den dokumentierten STARTTLS-Eingang einliefern; erst nach
Zuordnung des SMTP-Peers zu einem aktivierten Host wendet dieser eine explizite
Absenderregel an. Der Staging-Stand verweigert lokale Einlieferung über
`sendmail`/`postdrop`; über den Ursprung bereits angenommener Queue-Einträge
sagt dies nichts aus. Lässt sich Ursprung oder freigegebener Absender nicht
verifizieren, den Eintrag im bestehenden Queue-Lebenszyklus belassen.
Richtlinienänderung oder Behandlung bestehender Nachrichten ist eine gesonderte
Betreiberentscheidung. Keine automatische Umschreibung, Erweiterung der
Freigabeliste oder erneute Einlieferung.
