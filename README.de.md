[English](README.md) | [Deutsch](README.de.md)

# V4Z00 Mail Relay

[![CI (staging)](https://github.com/v4z00/V4Z00-Mail-Relay/actions/workflows/ci.yml/badge.svg?branch=staging)](https://github.com/v4z00/V4Z00-Mail-Relay/actions/workflows/ci.yml?query=branch%3Astaging)

> **WORK IN PROGRESS (WIP)** — Entwicklungsvorschau; keine Produktivfreigabe.

Systemmeldungen über TLS annehmen, Quellhosts ausgehenden Mailkonten zuordnen
und die Konfiguration ohne Secrets über eine Weboberfläche oder Ansible pflegen.

Ein erster Docker-Pilot auf zwei Hosts hat am 27.11.2026 SMTP-Zustellung
und Queue-Wiederherstellung bestätigt. Ein weiterer Test hat STARTTLS über die
Keepalived-VIP nach Ausfall des aktiven Eingangs geprüft. Live-OAuth ist offen.

Die Konfiguration gehört entweder Standalone oder Ansible. Standalone lassen
sich YAML und mit dem optionalen Provisionierungsdienst auch Mail-Zugangsdaten
bearbeiten. Im Ansible-Modus ist die UI schreibgeschützt. Auch hinter einem
authentifizierenden Proxy und über Host-Loopback erfordert jeder Admin-API-Zugriff
das eigene Admin-Token des Relays.

## Verbindliche Sicherheitsregeln: Assume Breach

1. **Identitäten trennen.** Der Webcontainer hat keinen Docker-Socket und
   keinen Mount mit SMTP-/TLS-Schlüsseln oder Provider-Secrets. Er liest nur das
   eigene Admin-Token. Der Unix-Socket prüft die UID und nimmt feste Aufträge an.
   Eine Ansible-UI läuft als `ansible-ui`. Der getrennte `ansible-runner`
   nimmt nur freigegebene Aufträge an. SSH-Schlüssel, Agent-Sockets,
   Kerberos-Tickets und Vault-Passwörter bleiben außerhalb der UI.
2. **Native Zugangsdaten-Dateien verwenden.** Docker Secrets oder Dateien mit
   passenden Besitzern und Modus `0600` verwenden. Für Ansible eignen sich Vault,
   `ssh-agent` und kurzlebige Kerberos-Tickets. Keine eigene Secret-Datenbank und
   keine Klartext-Secrets in Umgebungsvariablen.
3. **Secrets aus Ausgaben heraushalten.** Das Standalone-Formular überträgt einen
   neuen Wert einmal und leert die Eingabe. Gespeicherte Werte gelangen weder
   zurück in den Browser noch in YAML, Export, Logs, Changelog und CLI-Argumente.
   Die UI kann neue Werte während der Eingabe sehen. Für Fernzugriff HTTPS und
   beim Provisionieren über Ansible `no_log` verwenden.
4. **Zugangsdaten an ihre Gegenstelle binden.** Bei einer anderen TLS-Gegenstelle
   oder Anmeldeidentität sind neue Zugangsdaten nötig. Im verwalteten Modus legt
   Ansible die Kontorichtlinie fest. Für M365 Zertifikate bevorzugen und die
   Exchange-Online-App-RBAC-Rolle `Application SMTP.SendAsApp` auf das
   Relay-Postfach beschränken. Erlaubte und abgewiesene Postfächer testen.

## Sprachen

Englisch und Deutsch sind gleichberechtigte Projektsprachen. `README.md` und
`README.de.md` werden gemeinsam gepflegt. Oberflächentexte liegen in passenden
Sprachdateien unter [app/static/locales/](app/static/locales/), mit stabilen
Nachrichtenkennungen, gleichen Platzhaltern und ohne ausführbare Übersetzungen.
Englisch dient als Rückfallsprache. Die UI-Sprache lässt sich ändern, ohne die
Mailkonfiguration zu verändern. Konfigurationsschlüssel, API-Fehlercodes,
Protokollantworten und Job-IDs bleiben sprachneutral. Weitere Sprachen verwenden
denselben Katalogmechanismus.
Die erste UI-Sprache folgt der Browsersprache; eine ausdrückliche Auswahl wird
lokal gespeichert. Weitere Sprachen in `locales/index.json` anmelden, den
vollständigen Katalog ergänzen und die Kennungs-/Platzhalter- und Sprachwechseltests
ausführen.

## Entwurf und tatsächlicher Stand

- [Sicherheitsarchitektur und Risikobewertung](ARCHITECTURE.de.md)
- [Konfigurationsvertrag des Prototyps](app/config.py)
- [YAML-Beispiel](examples/mailrelay.yml) und [Compiler für getrennte Dateien](app/bundle.py)
- [Werkzeug für einen privaten Migrationsentwurf](tools/migration.py)
- [Ansible-Deployment-Rolle](ansible/deploy.yml)

Der Stack umfasst fünf Dienste und einen optionalen Provisionierungsdienst.

| Dienst | Identität | Zugriff |
| --- | --- | --- |
| `web` (optional) | UID 11001 | Entwürfe/Audit; Laufzeit, Status und Web-Admin-Token nur lesend |
| `broker` | UID 11002 | Fester Unix-Socket-Auftrag `activate` mit SHA-256-Revision; kein Netz/keine Secrets |
| `relay` | UID 11003 | Verpflichtendes STARTTLS und ausschließlich TLS-Serverschlüssel |
| `queue` | Postfix-Master / Postfix-Benutzer | Dauerhaftes benanntes Queue-Volume; nur lokales SMTP |
| `egress` | UID 11004 | Kontorichtlinie und native Provider-Zugangsdaten |
| `provisioner` (Standalone) | UID 11004 | Getrennter Dienst ohne Netzwerk, schreibt native Dateien |

Der Broker prüft beim Aktivieren die Kontobindungen der gespeicherten Revision.
Queue und Versand lauschen im Netzwerk-Namespace des Relays. Die UI nutzt eine
eigene Management-Bridge mit gesperrter Kommunikation zwischen Containern.
Den authentifizierenden Reverse Proxy über Host-Loopback anbinden und die
Host-Firewall sowie bei Bedarf Egress-Regeln für die UI einsetzen.

## Docker-Schnellstart

Ein neues eigenes Stack-Verzeichnis auf Linux mit Docker Engine ab Version 28
verwenden, damit veröffentlichte Loopback-Ports nicht von außen erreichbar sind.
Die Images werden aus diesem Repository gebaut; der Quellcode ist öffentlich auf GitHub; ein Container-Image und GitHub-Release
sind noch nicht veröffentlicht. [docker/bootstrap-example.sh](docker/bootstrap-example.sh)
prüfen und anpassen. Das Skript erzeugt aus nicht geheimen SMTP-Umgebungswerten
Kontorichtlinie und leere Hostkonfiguration. Vorhandene Konfiguration und Secret-
ENV-Werte werden abgewiesen. Es wird kein Client automatisch freigegeben.

```sh
cp examples/environment.example .env
# Nicht geheime Einstellungen in .env und docker/bootstrap-example.sh anpassen.
sudo sh docker/bootstrap-example.sh
# Vorhandene native Dateien sicher übernehmen; keine Passwortwerte in Befehle schreiben.
sudo install -o 11004 -g 11010 -m 0600 /secure/smtp-password secrets/egress/smtp_password
sudo install -o 11003 -g 11010 -m 0600 /secure/smtp.key secrets/smtp.key
sudo install -o 11003 -g 11010 -m 0600 /secure/smtp.crt secrets/smtp.crt
sudo install -o 11001 -g 11011 -m 0600 /secure/relay-admin-token secrets/web/admin_token
docker compose --profile web up -d --build --wait
```

Der Web-Port wird immer an `127.0.0.1` gebunden; `WEB_PORT` legt den Port fest
(standardmäßig 8080). SMTP verwendet standardmäßig Loopback-Port 1587. Für
Fernzugriff einen authentifizierenden HTTPS-Reverse-Proxy und eine Firewall
einsetzen. `PUBLIC_ORIGIN` auf die im Browser verwendete Origin setzen. Die
Proxy-Anmeldung muss unabhängig vom Relay-Admin-Token sein. Der Proxy reicht
den Client-Header `X-Mailrelay-Admin-Token` weiter, ohne ihn zu setzen oder zu
protokollieren. Proxy-Anmeldeheader und -Cookies vor der Weitergabe entfernen,
sofern sie nicht anderweitig benötigt werden. Für die Zuordnung im Changelog
nur tatsächliche Proxy-Quellnetze in `TRUSTED_PROXY_CIDRS` freigeben und
`X-Remote-User` mit der authentifizierten Proxy-Identität überschreiben. Dieser
Header erteilt keine Zugriffsrechte.

Im Passwortmanager oder geschützten Secret-Ablauf einen eigenen Zufallswert
mit 32 Bytes erzeugen und als 64 kleingeschriebene Hex-Zeichen codieren (ein
abschließender Zeilenumbruch ist zulässig). Den Wert in der oben gezeigten
Datei ablegen. Bestehende Stacks brauchen vor Aktivierung des neuen Webdienstes
ein `root` gehörendes Verzeichnis `secrets/web` (Modus `0711`). Zur Rotation die
Token-Datei atomar ersetzen; Anfragen mit dem alten Wert schlagen danach fehl.

Nach der Proxy-Anmeldung das Token in der UI eingeben. Die UI hält es nur bis
zum Sperren oder Neuladen im Tab-Speicher. API-Clients senden den Token-Header
bei Lesezugriffen, auch für Status und Exporte, sowie bei Änderungen. Letztere
erfordern weiterhin die konfigurierte Origin und JSON. Ohne Token sind nur die
Anmeldeseite, statische Dateien und der minimale `/health`-Endpunkt erreichbar.
Der Container-Healthcheck prüft zusätzlich die Token-Datei. Ohne gültig
bereitgestelltes Token bleibt die API gesperrt.

Ohne `--profile web` startet keine UI. Eine bereits laufende UI zusätzlich mit
`docker compose stop web` stoppen. `WEB_READ_ONLY=true` erlaubt eigenständige
Leseansicht. `MANAGEMENT_MODE=ansible` erzwingt Schreibschutz in API und Broker.

Für die Kontobearbeitung im Standalone-Modus den optionalen Dienst starten:

```sh
docker compose --profile web --profile standalone up -d --build --wait
```

Unter **Versandprofile** ein Konto bearbeiten oder hinzufügen. Anschließend den
YAML-Entwurf speichern und aktivieren. Bei gleicher Gegenstelle und Identität
lässt ein leeres Secret-Feld die gespeicherten Zugangsdaten bestehen. M365-PEM
und Google-Authorized-User-JSON lassen sich als native Dateien eingeben.
Zur Rotation einen neuen Wert eingeben und den Entwurf aktivieren.
Für extern provisionierte Zugangsdaten genügt `--profile web`.
Native Dateien liegen standardmäßig auf dem Datenträger. Bei tmpfs die
Wiederherstellung der Zugangsdaten nach einem Neustart einplanen.

Bestehende Standalone-Installationen brauchen das Verzeichnis `account-ipc`
und die Rechte auf `policy`, die die aktualisierte Ansible-Rolle setzt.
Ansible-verwaltete Installationen verwenden nur das Web-Profil und bekommen ihre
Zugangsdaten vom Betreiber.

## Ansible und HA

Die [Deployment-Rolle](ansible/roles/mailrelay_server/) nimmt `mailrelay_server_configuration`
und `mailrelay_server_accounts` ohne Secret-Werte entgegen. TLS-Dateien für UID 11003
und Versanddateien für UID 11004 gesondert über einen geschützten Ansible-Ablauf
mit `no_log: true`, `diff: false` provisionieren. Für den Webdienst die obige
Admin-Token-Datei für UID 11001 vorab provisionieren. Die Rolle prüft die
Metadaten, ohne die Datei zu lesen. Nach Planprüfung
`mailrelay_server_apply: true` und ein ausdrückliches `--limit` verwenden. Die Rolle
verhindert einen stillen Wechsel der Konfigurationshoheit. Der
[private Migrationsexport](tools/migration.py) erstellt einen prüfbaren Plan und
stellt keine bestehenden Clients um. Der Client-Rollout bleibt bis zur Abnahme gesperrt.

### Aktivierung und Rückweg

Im Ansible-Modus bilden Mailkonfiguration und Kontorichtlinie eine gemeinsame,
unveränderliche Revision unter `policy/revisions/`. Die Rolle prüft genau dieses Paar
im neuen Image ohne Netz und Zugangsdaten. Danach hält sie SMTP an, wechselt die
Referenz `policy/current` und wartet, bis Broker, Eingang und Versand die neue Revision
melden. Clients können vorübergehend `451` oder Verbindungsfehler sehen und sollten
erneut zustellen. Die Keepalived-Prüfung schließt einen gesperrten Knoten aus; die
interne Startprüfung bleibt verfügbar. Die Queue bleibt auf ihrem Knoten. Ungültige Eingaben lassen die aktive Revision unverändert. Werden die Container
nicht bereit oder bricht der Lauf ab, stellt derselbe oder der nächste Lauf die zuletzt
bestätigten Dateien, Images und Revision wieder her. Das Queue-Volume bleibt erhalten.
Bis dahin hält eine unfertige Aktivierung SMTP an, auch nach einem Host-Neustart.

Die Rolle erstellt die Projektcontainer auch bei unveränderter Revision neu. Vor dem Entfernen eines Profils, einem Kontowechsel oder engeren Absender- bzw.
Empfängerfreigaben die Queue je Knoten leerlaufen lassen. Bei unveränderten
Zustellbindungen bleibt sie erhalten. Der Compose-Projektname muss gleich bleiben,
damit der Stack weiter dasselbe Queue-Volume nutzt. Die Rolle sichert die laufenden
Image-IDs für den Rückweg. Jeder HA-Knoten aktiviert für sich. Startet der
vorherige Stand nicht mehr, die Ursache beheben oder für einen Lauf
`mailrelay_server_abandon_rollback: true` setzen und vorwärts reparieren. Die Prüfung
umfasst Schema und Bindungen, nicht die Anmeldung beim Provider.

Standalone übernimmt das angegebene Paar nur bei der Erstinstallation. Spätere Läufe
behalten Kontorichtlinie, Entwurf, aktive YAML und Kontoversionen. Änderungen erfolgen
in der UI oder in den Dateien; geänderte `mailrelay_server_accounts` wirken dort nicht.

### Rückläufer mit leerem SMTP-Absender

Der Eingang verlangt weiterhin eine zugelassene Quelle und TLS. Er erhält
`MAIL FROM:<>` und setzt die zur Quelle gehörende Route, nachdem er vom Client
gelieferte Routenheader entfernt hat. Postfix kann auch einen Rückläufer ohne
diesen Routenheader erzeugen.

Bei leerem Absender verwendet der Versand nur ein aktives Konto, dessen
Absenderfreigabe exakt den SMTP-Umschlagempfänger enthält (den ursprünglichen
zugelassenen Absender). Genau ein aktives Konto muss passen, bevor dessen
Empfängerfreigabe geprüft wird. Eine leere Empfängerliste schränkt nicht zusätzlich
ein; eine vorhandene Liste muss die Adresse enthalten. Ist ein Routenheader
vorhanden, muss er genau einmal vorkommen und dasselbe Konto nennen. Nachrichtenheader
belegen keine Kontobindung. Fehlende Richtlinie, fehlende oder mehrdeutige Bindung,
abweichende Route oder ein gesperrter Empfänger führen zur Rückstellung mit `451`.
Beim Provider bleibt `MAIL FROM:<>` erhalten. Für normale Nachrichten ohne
Routenheader gelten weiterhin das Standardprofil und die bisherigen Prüfungen.
Bestehende Queue- und Providerregeln gelten weiterhin.

### Nachrichtengröße

Clients dürfen bis zu 10 MiB senden, wie per `SIZE` angekündigt. Nach dem Header-Umbau
nimmt das Relay bis zu 10,25 MiB für die lokale Queue an, deren eigene Grenze bei 11 MiB
liegt. Größere Nachrichten weist es vor der Queue mit `552 5.3.4` ab. Der Versand
vergleicht die fertige Nachricht mit der Größe, die der Provider unter TLS ankündigt,
und meldet eine Überschreitung ohne `DATA` als dauerhaften Fehler. Ohne diese Angabe
garantiert die lokale Annahme keine Zustellung.

Das [Macvlan-/Keepalived-Overlay](compose.macvlan.yml) benötigt ein vorhandenes Netz,
freie Knotenadressen, VIP und eine betreibereigene VRRP-Konfiguration. Automatisiertes
HA-Deployment setzt Ansible-Hoheit für eine gemeinsame Konfigurationsquelle voraus.
Eigenständige Webänderungen und Queues bleiben knotenlokal. Im Pilot hat der
Standby übernommen, als der aktive Eingang pausiert wurde. Im ersten Durchlauf
lagen 5,8 Sekunden zwischen erfolgreichen STARTTLS-Prüfungen am alten und neuen
Knoten. Netztrennungen wurden bisher nicht getestet. VRRP hat kein Quorum und
kein Fencing.

## OAuth

M365 verwendet den offiziellen MSAL-Client-Credentials-Flow. Ein nativer PEM-Key
in `secret_file` zusammen mit `certificate_thumbprint` aktiviert Zertifikatsauthentifizierung;
ohne Fingerabdruck enthält die Datei ein App-Secret. Zertifikat bevorzugen.
Exchange-App-RBAC `Application SMTP.SendAsApp` auf das Relay-Postfach beschränken
und erlaubten wie abgewiesenen Postfachzugriff testen. Zusätzliche breite Entra-
Grants wirken additiv und dürfen die Begrenzung nicht aushebeln.
Siehe [Microsoft SMTP App RBAC](https://learn.microsoft.com/en-us/exchange/client-developer/legacy-protocols/smtp-app-rbac-onboarding)
und [MSAL-Zugangsdaten](https://learn.microsoft.com/en-us/entra/msal/python/advanced/client-credentials).
Google verwendet offizielle Authorized-User-Felder und den festen Google-Token-
Endpunkt. Tokens bleiben im RAM des Versanddienstes. OAuth ist durch simulierte
Regressionstests geprüft; eine echte Tenant-Abnahme beider Anbieter steht aus.

## Optionales Add-on für den Ansible Update Checker

Die öffentliche Quelle ist [v4z00/V4Z00-Mail-Relay](https://github.com/v4z00/V4Z00-Mail-Relay).
Auf einem Add-on-fähigen Controller (Allgm ab 0.8.1) diese zwei Zeilen in der
vorhandenen lokalen `versions.txt` ergänzen; alle bisherigen Zeilen und das
leere Token-Feld erhalten:

```text
# addon=MailRelay
MailRelay|0.0.0|https://github.com/v4z00/V4Z00-Mail-Relay.git|
```

Das vollständige Update der registrierten Module erst ansehen, dann übernehmen:

```sh
bin/control update-check --remote
bin/control update-check --apply
bin/control module-versions
bin/control mail-relay --help
```

Add-on-Vertrag und SHA-256-Manifest installieren die Quellen unter
`playbooks/services/mailrelay` und den eigenen Hilfebefehl `mail-relay`.
Der Bezug startet keine Container, importiert keine Secrets, versendet keine
Nachricht und stellt keine Clients um. Das Deployment bleibt ein ausdrücklich
begrenzter Ansible-Auftrag. Auch `main` und `staging` sind WIP; die Registrierung
bedeutet keine Produktivabnahme. Bereits registrierte Module gehören zur gleichen
Update-Transaktion; deren vorgeschlagene Änderungen ebenfalls prüfen.

## Lokale Tests

Eine isolierte Python-Umgebung verwenden. Keine produktiven Zugangsdaten übergeben.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q
node --test tests/i18n.test.cjs
```

Compose-Kombinationen lassen sich ohne Containerstart prüfen
(`python3 tests/compose_matrix.py docker compose`). Die CI führt außerdem Rolle,
Rückweg und Nachrichten an der Größengrenze mit echten Containern auf einem
Wegwerf-Runner aus.

SMTP-Tests verwenden temporäre Loopback-Ports. Die Provider-Anmeldung wird
simuliert. Die Ansible-Syntax lässt sich unabhängig prüfen:

```sh
ansible-playbook -i localhost, ansible/deploy.yml --syntax-check
ansible-playbook -i localhost, ansible/clients.yml --syntax-check
ansible-playbook -i localhost, ansible/migrate.yml --syntax-check
```

Produktive Installation und Clientmigration bleiben eigene spätere Schritte. Die Anwendung enthält keines der vorhandenen Ansible-Repositories.

## Lizenz

Veröffentlicht unter der [MIT-Lizenz](LICENSE).
