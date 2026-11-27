[English](README.md) | [Deutsch](README.de.md)

# V4Z00 Mail Relay

> **WORK IN PROGRESS (WIP)** — Entwicklungsvorschau; keine Produktivfreigabe.

Systemmeldungen über TLS annehmen, Quellhosts ausgehenden Mailkonten zuordnen
und die Konfiguration ohne Secrets über eine Weboberfläche oder Ansible pflegen.

**Docker-Pilot auf zwei Hosts am 27.11.2026 geprüft.** Eine freigegebene
SMTP-Testmail hat einen Postfix-Queue-Neustart überstanden und ist angekommen.
Der Pilot funktioniert; produktive Abnahme, echte OAuth-Berechtigungsprüfung und
VIP-Umschaltung stehen noch aus.

Der Stack enthält Postfix-Warteschlangen, getrennte SMTP-Eingangs- und Versandprozesse,
optionales Keepalived/Macvlan, mehrere ausgehende Konten und genau eine
Konfigurationshoheit. Unter Ansible-Hoheit ist die Weboberfläche schreibgeschützt;
im eigenständigen Betrieb lässt sie sich vollständig abschalten. Anmeldung und
Zugriffsschutz übernehmen Reverse Proxy und Firewall. Es gibt keine interne
Benutzerverwaltung.

Der Webprozess darf keine Provider-Secrets, privaten Schlüssel, Agent-Sockets
oder allgemeinen Ausführungsrechte erhalten. Neue Konten werden außerhalb der
UI über Docker Secrets oder geschützte native Dateien provisioniert. Die UI
wählt ausschließlich vom Betreiber vorbereitete Kontobindungen. Secret-Werte
in Umgebungsvariablen und eigene Zugangsdaten-Speicher sind verboten.

## Verbindliche Sicherheitsregeln: Assume Breach

Ausgangspunkt ist eine vollständig kompromittierte UI. Diese Regeln gelten für
jede Implementierung, jedes Deployment und jede spätere Erweiterung:

1. **Prozesse und Identitäten trennen.** Eine Ansible-UI läuft unprivilegiert als
   `ansible-ui`, die Ausführung getrennt als `ansible-runner`. Die UI kann keine
   SSH-Schlüssel, Agent-Sockets, Keytabs, Ticket-Caches oder Vault-Passwortdateien
   lesen. Ein lokaler Kanal akzeptiert ausschließlich freigegebene Playbook-/Job-
   Namen. Der Runner löst feste Pfade und Ziele aus betreibereigenem Code auf.
   Freie Shellbefehle, Parameter, Pfade, Plugins oder durch die UI beschreibbare
   Ausführungskonfiguration sind ausgeschlossen.
2. **Kein eigener Zugangsdaten-Speicher und keine Klartext-Secret-ENV.** Keine
   Zugangsdatenbank und kein eigenes Secret-Format implementieren. Auf dem Host
   Ansible Vault, `ssh-agent` und kurzlebige Kerberos-Tickets nutzen. Mailprozesse
   erhalten ausschließlich die benötigten Docker Secrets oder nativen Schlüssel-/
   Zugangsdaten-Dateien mit Modus `0600` und passendem Besitzer. Die UI erhält
   keine Secret-Mounts, Uploads oder Secret-Eingabefelder. In ENV sind nur nicht
   geheime Einstellungen und Dateireferenzen erlaubt. Swarm mountet Linux-Secrets
   im RAM; Compose-Datei-Secrets sind Bind-Mounts. Eine geforderte RAM-Ablage muss
   deshalb ausdrücklich provisioniert werden.
3. **Keine Secret-Offenlegung.** Passwörter, private Schlüssel, Tokens und
   vollständige Authentisierungsheader dürfen weder in UI/TUI, Fehlern, Logs,
   Audit-Einträgen, Dumps noch CLI-Argumenten erscheinen. Nur freigegebene
   Statusfelder, Ablaufzeit, Fehlercodes und optional öffentliche Zertifikats-
   Fingerabdrücke ausgeben. Sensible Ansible-Aufgaben verwenden `no_log`;
   Fehlerpfade werden mit synthetischen Canary-Secrets geprüft.
4. **Schadensbereich begrenzen.** Jedes Konto ist außerhalb der UI an erlaubte
   Gegenstellen, TLS-Identitäten, Absender und Quellnetze gebunden. Für M365
   Client Credentials mit Zertifikat und die Exchange-Online-App-RBAC-Rolle
   `Application SMTP.SendAsApp` bevorzugen, auf das Relay-Postfach begrenzt.
   Erlaubten und abgewiesenen Postfachzugriff prüfen und zusätzliche tenantweite
   Grants ausschließen.

Zugriffsschutz durch Reverse Proxy und Firewall ergänzt diese Grenzen. Er
ersetzt die Prozesstrennung nicht. Die tatsächlichen UID-/Mount-Grenzen und die Abwehr fremder IPC-Aufträge wurden
in Docker geprüft. Gegenstellen-Rechte und HA-Umgebung benötigen eigene Abnahmen. Details stehen im
[vollständigen Sicherheitsentwurf](ARCHITECTURE.de.md).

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

Der Stack besteht aus fünf Diensten, gebaut aus drei Dockerfile-Zielen:

| Dienst | Identität | Zugriff |
| --- | --- | --- |
| `web` (optional) | UID 11001 | Entwürfe/Audit; Laufzeit und Status nur lesend; keine Secrets |
| `broker` | UID 11002 | Fester Unix-Socket-Auftrag `activate` mit SHA-256-Revision; kein Netz/keine Secrets |
| `relay` | UID 11003 | Verpflichtendes STARTTLS und ausschließlich TLS-Serverschlüssel |
| `queue` | Postfix-Master / Postfix-Benutzer | Dauerhaftes benanntes Queue-Volume; nur lokales SMTP |
| `egress` | UID 11004 | Kontorichtlinie und native Provider-Zugangsdaten |

Der Broker prüft Linux-Peer-Identität, begrenzte Nachrichten, sichere Entwurfsdateien,
Revisionshash und feste Kontobindungen. Über die UI geänderte SMTP-Gegenstellen,
Identitäten, Secret-Zuordnungen, Quellnetze oder Absender dürfen die Betreiber-
richtlinie nicht erweitern. Die Webseite bietet keinerlei Ansible-Ausführung an.
Die UI hat ein eigenes Bridge-Netz. Queue und Versand teilen ausschließlich den
Netzwerk-Namespace des Eingangs und lauschen auf Loopback. Das Bridge-Netz sperrt
den Internet-Ausgang einer kompromittierten UI nicht; falls erforderlich, diesen
zusätzlich durch Host-Regeln beschränken.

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

Erlaubte Hosts und Absender in der UI eintragen, Entwurf speichern und aktivieren.
Kontogegenstellen und Zugangsdaten liegen beim Betreiber; Hostregeln dürfen
`policy/accounts.yml` ausschließlich einschränken. Weitere SMTP-/OAuth-Konten
benötigen außerhalb der UI provisionierte native Dateien und Kontobindungen sowie
einen geprüften Broker-/Versand-Neustart. Vertrauliche Dateien gehören weder ins
Git noch in Images. Native Dateien liegen auf dem Datenträger; für geforderte
RAM-Ablage ausdrücklich tmpfs oder Swarm-Secrets provisionieren.

## Ansible und HA

Die [Deployment-Rolle](ansible/roles/mailrelay_server/) nimmt `mailrelay_configuration`
und `mailrelay_accounts` ohne Secret-Werte entgegen. TLS-Dateien für UID 11003
und Versanddateien für UID 11004 gesondert über einen geschützten Ansible-Ablauf
mit `no_log: true`, `diff: false` provisionieren. Nach Planprüfung
`mailrelay_apply: true` und ein ausdrückliches `--limit` verwenden. Die Rolle
verhindert einen stillen Wechsel der Konfigurationshoheit. Der
[private Migrationsexport](tools/migration.py) erstellt einen prüfbaren Plan und
stellt keine bestehenden Clients um. Der Client-Rollout bleibt bis zur Abnahme gesperrt.

Das [Macvlan-/Keepalived-Overlay](compose.macvlan.yml) benötigt ein vorhandenes Netz,
freie Knotenadressen, VIP und eine betreibereigene VRRP-Konfiguration. Automatisiertes
HA-Deployment setzt Ansible-Hoheit für eine gemeinsame Konfigurationsquelle voraus.
Eigenständige Webänderungen werden nicht repliziert. VRRP hat weder Quorum noch
Fencing und verhindert bei Netztrennung keinen Split Brain. Die Queues bleiben
knotenlokal. Es gibt keine Zusage für Subsekunden-Umschaltung, Verlustfreiheit oder
Deduplizierung. Der VIP-Betrieb wurde im Ziel-LAN noch nicht geprüft.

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
