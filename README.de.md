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
bearbeiten. Im Ansible-Modus ist die UI schreibgeschützt. Reverse Proxy und
Firewall regeln den Zugang.

## Verbindliche Sicherheitsregeln: Assume Breach

1. **Identitäten trennen.** Der Webcontainer hat keinen Docker-Socket und
   keinen Secret-Mount. Der Unix-Socket prüft die UID und nimmt feste Aufträge an.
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
| `web` (optional) | UID 11001 | Entwürfe/Audit; Laufzeit und Status nur lesend; keine Secrets |
| `broker` | UID 11002 | Fester Unix-Socket-Auftrag `activate` mit SHA-256-Revision; kein Netz/keine Secrets |
| `relay` | UID 11003 | Verpflichtendes STARTTLS und ausschließlich TLS-Serverschlüssel |
| `queue` | Postfix-Master / Postfix-Benutzer | Dauerhaftes benanntes Queue-Volume; nur lokales SMTP |
| `egress` | UID 11004 | Kontorichtlinie und native Provider-Zugangsdaten |
| `provisioner` (Standalone) | UID 11004 | Getrennter Dienst ohne Netzwerk, schreibt native Dateien |

Der Broker prüft beim Aktivieren die Kontobindungen der gespeicherten Revision.
Queue und Versand lauschen im Netzwerk-Namespace des Relays. Die UI nutzt eine
eigene Bridge. Den Zugang über Reverse Proxy und Firewall einschränken.

## Docker-Schnellstart

Ein neues eigenes Stack-Verzeichnis auf einem Linux-Docker-Host verwenden.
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
docker compose --profile web up -d --build --wait
```

Standardmäßig sind Web-Port 8080 und SMTP-Port 1587 nur an Host-Loopback gebunden.
Vor Fernzugriff einen authentifizierenden Reverse Proxy und Firewall einsetzen.
`PUBLIC_ORIGIN` auf die im Browser verwendete Origin setzen. Zur Zuordnung im
Changelog ausschließlich tatsächliche Proxy-Quellnetze freigeben; der Proxy muss
`X-Remote-User` überschreiben und Anmeldedaten/Cookies vor Weitergabe entfernen.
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
mit `no_log: true`, `diff: false` provisionieren. Nach Planprüfung
`mailrelay_server_apply: true` und ein ausdrückliches `--limit` verwenden. Die Rolle
verhindert einen stillen Wechsel der Konfigurationshoheit. Der
[private Migrationsexport](tools/migration.py) erstellt einen prüfbaren Plan und
stellt keine bestehenden Clients um. Der Client-Rollout bleibt bis zur Abnahme gesperrt.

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
