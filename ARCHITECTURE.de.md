🇬🇧 [English](ARCHITECTURE.md) | 🇩🇪 [Deutsch](ARCHITECTURE.de.md)

# V4Z00 Mail Relay – Sicherheitsarchitektur und Risikobewertung

[Zurück zur README](README.de.md)

## Inhaltsverzeichnis

- [Vertrauensgrenzen](#vertrauensgrenzen)
- [Ansible-Integration](#ansible-integration)
- [Secrets und Kontobindungen](#secrets-und-kontobindungen)
- [M365 und minimale Gegenstellenrechte](#m365-und-minimale-gegenstellenrechte)
- [Protokollierung und Reverse Proxy](#protokollierung-und-reverse-proxy)
- [Betriebsarten und Hochverfügbarkeit](#betriebsarten-und-hochverfügbarkeit)
- [Risiken und erforderliche Nachweise](#risiken-und-erforderliche-nachweise)
- [Prüfstand](#prüfstand)

Stand: 27.11.2026 nach erfolgreichem Docker-Pilot. UI (11001), Broker (11002),
SMTP-Eingang (11003), Postfix-Queue und Versand (11004) laufen getrennt. Der
Broker hat keinen Netzwerkzugang und nimmt ausschließlich `activate` plus
64-stellige Hex-Revision vom UI-UID an. Er prüft den Entwurf gegen eine vom
Betreiber bereitgestellte Kontorichtlinie. Die UI hat keine Mounts mit Mail-Secrets und
kann die aktive Laufzeitdatei nicht schreiben. SMTP-TLS und Anmeldung wurden mit
vorhandenen Ansible-Zugangsdaten geprüft; eine einzelne Testmail hat einen
Queue-Neustart überstanden und wurde vom Empfänger bestätigt. Offene Punkte:
Live-OAuth einschließlich positiver und negativer Postfachtests sowie
Verhalten bei einer Netztrennung. Der Pilot hat VIP-Übernahme und STARTTLS
nach einer Pause des aktiven Eingangs nachgewiesen.
Historische Prototypberichte gelten nicht als aktueller Betriebsnachweis.

Die Management-Bridge ist vom SMTP-Netz getrennt und sperrt direkte Kommunikation
zwischen Containern auf der Bridge. Der veröffentlichte Web-Port ist ausschließlich
über Host-Loopback gebunden. Host-Egressregeln begrenzen ausgehenden Verkehr bei
Bedarf zusätzlich. Lese- und Schreibzugriffe erfordern ein separates Admin-Token
auch hinter einem authentifizierenden HTTPS-Proxy. Der Proxy-Identitätsheader
dient nur zur Audit-Zuordnung. Ein
kompromittierter Webdienst kann weiterhin erlaubte Konfigurationsänderungen
anstoßen und den Dienst stören; die Policy begrenzt deren Rechte, verhindert aber
keinen allgemeinen Denial of Service. Eine Übernahme des Versanddienstes betrifft
dessen konfigurierte Konten. Alle Secrets dieses Dienstes liegen in seinem eigenen,
streng berechtigten nativen Dateiverzeichnis; andere Dienste erhalten dieses nicht.

## Vertrauensgrenzen

Eine vollständig übernommene Weboberfläche wird als Ausgangslage angenommen.
Der Angreifer darf im Kontext des UI-Benutzers Code ausführen können, ohne dadurch
Mailpasswörter, private Schlüssel, OAuth-Tokens, Vault-Passwörter, SSH-Agenten oder
beliebige Ausführungsrechte zu erhalten. Ein kompromittierter Host-Root oder
Container-Runtime-Administrator liegt außerhalb dieser UI-Grenze; er bleibt ein
eigenes erhebliches Restrisiko.

```mermaid
flowchart LR
    Proxy[Reverse Proxy: TLS, Anmeldung, Firewall] --> UI[Mailrelay-UI: unprivilegierte UID und Admin-Token]
    UI --> Draft[Entwürfe ohne Secrets]
    UI --> IPC[Lokaler Kanal: feste Job-IDs und Revisionen]
    IPC --> Broker[Getrennter Konfigurationsdienst]
    Draft --> Broker
    Policy[Betreiberkonfiguration: feste Kontobindungen und Grenzen] --> Broker
    Broker --> Runtime[Geprüfte aktive Konfiguration]
    Hosts[Freigegebene Hosts] --> Ingress[SMTP-Eingang: nur TLS-Serverschlüssel]
    Runtime --> Ingress
    Ingress --> Queue[Postfix: eigenes dauerhaftes Queue-Volume]
    Queue --> Egress[Ausgehender Worker: nur jeweilige Provider-Secrets]
    Runtime --> Egress
    Secrets[Docker Secrets oder streng berechtigte native Dateien] --> Egress
    Egress --> Provider[M365, Google oder SMTP-Gegenstelle]
```

UI, Konfigurationsdienst, SMTP-Eingang und ausgehender Worker erhalten verschiedene
UIDs und getrennte Mounts/PID-Namensräume. Die UI bekommt keinen Docker-Socket,
keine Host-Netzwerkrechte, keine Provider- oder TLS-Secrets und keinen Queue-Inhalt.
Ihr eigenes Admin-Token liegt in einem separaten, schreibgeschützten Mount.
`NET_ADMIN`/`NET_RAW` gehören ausschließlich zum Keepalived-Dienst. Ein gemeinsam
genutzter Netzwerk-Namespace kann für VIP und lokale SMTP-Übergaben erforderlich
sein; dadurch dürfen keine Dateisystem- oder Benutzerrechte mitgeteilt werden.

## Ansible-Integration

Eine Ansible-UI läuft ausschließlich als `ansible-ui`, die Ausführung als
`ansible-runner`. Es gibt keine gemeinsame Gruppe mit Leserechten auf Secrets.
Nur der Runner erhält den vorgesehenen Zugriff über Ansible Vault, `ssh-agent`
oder kurzlebige Kerberos-Tickets. Agent-Sockets und Ticket-Caches werden nicht
in den UI-Prozess eingebunden. Pfad-ENVs für Agent/Cache sind Referenzen und
dürfen keine Secret-Werte enthalten.

Der lokale Kanal ist beispielsweise ein Unix-Socket mit restriktiven Rechten
und Prüfung der Peer-UID. Nachrichten enthalten ausschließlich feste Job-IDs,
streng geprüfte Revisionskennungen und gegebenenfalls feste Ziel-Aliase. Beispiele
für Jobs sind `validate-mailrelay-config` und `activate-mailrelay-config`.
Der Runner ordnet sie intern festen, vertrauenswürdigen Playbooks zu.

Unzulässig sind freie Shellbefehle, Playbook-Pfade, `--extra-vars`, frei gewählte
Inventory-/Limit-Ausdrücke, Plugins, Callback-Pfade oder eine vom UI gelieferte
Prozessumgebung. Playbooks, Rollen, Collections, `ansible.cfg` und Inventories
liegen außerhalb des Schreibbereichs der UI. Eine reine Playbook-Allowlist wäre
unwirksam, wenn die UI daneben ausführbaren Ansible-Code verändern könnte.

Unvertrauenswürdige Daten werden vor einer Ansible-Übergabe strikt typisiert und
dürfen keine ausführbaren Jinja-Ausdrücke enthalten. YAML-Tags, freie Includes und
Pfadtraversal sind ausgeschlossen. Ein kompromittierter UI-Benutzer darf auch
keine Symlink-/TOCTOU-Abkürzung in den Runner erzeugen: Eingaben werden unter
festen Pfaden ohne Symlink-Folgen eingelesen, in den privaten Runner-Bereich
kopiert und dort erneut gegen die angeforderte Revision geprüft.

## Secrets und Kontobindungen

Im Ansible-Modus ist die UI schreibgeschützt. Betreiber provisionieren die
Zugangsdaten über Ansible oder geschützte Dateien. Standalone kann ein optionaler
Dienst neue Zugangsdaten über einen Unix-Socket entgegennehmen. Er hat kein
Netzwerk und kennt nur feste Aufträge für das Schreiben und die Abfrage von
Kontometadaten. Es gibt keinen Auftrag zum Lesen von Zugangsdaten. Das Formular
leert die Eingabe nach dem Versuch. Eine bereits kompromittierte Oberfläche
kann einen Wert im Moment der Eingabe abgreifen.

Es gibt kein selbst erfundenes Secret-Dateiformat und keine Zugangsdatenbank.
Private Schlüssel verwenden das native PEM-Format, Google-Credentials das
offizielle Bibliotheksformat. Klassische SMTP-Passwörter sind ausschließlich
in streng berechtigten nativen Dateien zulässig. Der vorhandene
SQLite-Entwurf enthält nur Änderungsmetadaten, keine Anmeldedaten.

Deployment-Secrets werden pro Dienst einzeln zugewiesen. Die UI erhält keine
dieser Zuweisungen. Verboten bleiben Secret-Werte in ENV, `.env`, Dockerfile,
Build-Argumenten, URL-Querystrings, CLI-Argumenten und Konfigurations-YAML.
Erlaubt sind nicht geheime Einstellungen und reine `_FILE`-Referenzen.

**Docker-Unterscheidung:** Linux-Swarm-Secrets werden dem berechtigten Dienst in
einem In-Memory-Dateisystem bereitgestellt; Docker verwaltet ihren verschlüsselten
Raft-Bestand. Normale Compose-`file:`-Secrets sind Bind-Mounts und nicht automatisch
RAM-only. Ohne Swarm gelten die ausdrücklich erlaubten nativen Dateien außerhalb
des Projekts mit Besitzerbindung und Modus 0600, oder eine bewusst provisionierte
RAM-Ablage. Bei RAM-Vorgaben ist auch das Swap-Verhalten zu berücksichtigen.
Compose darf nicht mit einer tatsächlich nicht vorhandenen RAM-Garantie beworben
werden. UID/GID/Mode einer dateibasierten Quelle müssen auf dem Host stimmen;
Compose remappt sie bei solchen Bind-Mounts nicht zuverlässig über Secret-Attribute.
[Compose-Secrets](https://docs.docker.com/compose/how-tos/use-secrets/),
[Swarm-Secrets](https://docs.docker.com/engine/swarm/secrets/),
[Compose-Spezifikation](https://docs.docker.com/reference/compose-file/container-spec/).

### Schutz gegen indirekten Secret-Abfluss

Eine Angreifer-UI könnte versuchen, eine fremde SMTP-Gegenstelle einzutragen und
ein vorhandenes Secret als Passwort dorthin senden zu lassen. Verhindert wird das
durch eine vom Betreiber geschützte Zuordnung: Kontoreferenz, Zielserver/Port,
TLS-Identität, Authentisierungsart, Anmeldeidentität und Secret-Zuweisung sind fest
aneinander gebunden. Die UI darf weder beliebige Dateipfade noch Token-Endpunkte
oder CA-/TLS-Ausnahmen vorgeben.

Im Ansible-Modus legt der Betreiber auch Quellnetze, Absender und Empfänger
fest. Standalone darf die UI diese Einstellungen ändern. Der Broker aktiviert
nur unveränderte Kontoversionen, die der Provisionierungsdienst bestätigt hat.
Wechselt die Gegenstelle oder Anmeldeidentität, ist ein neues Secret nötig.
Bei Aktivierung einer Ersetzung wird der vorherige Bezug gesperrt. Eine dabei
abgelöste, von der UI angelegte Datei wird entfernt. Betreiberdateien bleiben
in der Verantwortung des Betreibers.

## M365 und minimale Gegenstellenrechte

Bevorzugt wird Client Credentials mit Zertifikat über MSAL. Nur der ausgehende
Worker bekommt den privaten Schlüssel; Tokens bleiben in seinem Speicher.
Für zusätzliche Konten werden getrennte Bindungen und bei erforderlicher
Isolation getrennte Worker-/Secret-Zuweisungen vorgesehen. Ein Worker mit Zugriff
auf sämtliche Konten wäre keine Trennung der Schadensbereiche dieser Konten.

Microsoft dokumentiert für SMTP die scoped Rolle `Application SMTP.SendAsApp`.
Der Resource Scope wird auf das konkrete Relay-Postfach bzw. die ausdrücklich
freigegebenen Postfächer begrenzt. Der SMTP-RBAC-Weg verlangt keine zusätzlichen
unbeschränkten Entra-Claims; solche parallelen Freigaben dürfen die Begrenzung
nicht umgehen. Die tatsächliche Berechtigung muss mit einem erlaubten und einem
außerhalb des Scopes liegenden Postfach geprüft werden. Das bloße Vorhandensein
einer RBAC-Zuweisung belegt keine wirksame Begrenzung.
[SMTP App RBAC](https://learn.microsoft.com/en-us/exchange/client-developer/legacy-protocols/smtp-app-rbac-onboarding),
[Additive Berechtigungen und Prüfung](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac),
[MSAL-Zertifikatsanmeldung](https://learn.microsoft.com/en-us/entra/msal/python/advanced/client-credentials).

Google-SMTP-OAuth ist dabei gesondert zu bewerten: Der dokumentierte SMTP-Scope
`https://mail.google.com/` umfasst weitreichenden Mailzugriff. Er entspricht
keiner nur auf Versand begrenzten M365-Rolle. Für einen Pilot ist ein eigenes
Testpostfach vorzuziehen. Eine spätere Gmail-API-Anbindung mit `gmail.send` wäre
eine getrennte, enger berechtigte Versandvariante; sie ist noch nicht implementiert.
[Google SMTP OAuth](https://developers.google.com/workspace/gmail/imap/xoauth2-protocol),
[Gmail-API-Scopes](https://developers.google.com/workspace/gmail/api/auth/scopes).

## Protokollierung und Reverse Proxy

Der Reverse Proxy übernimmt Anmeldung und TLS und entfernt Authentisierungsheader
und nicht benötigte Auth-Cookies vor der Weitergabe an die UI. Nur ausdrücklich
vertraute Proxy-Adressen dürfen eine überprüfte Benutzerzuordnung als Metadatum
liefern. SMTP führt direkt zur VIP, damit die Quell-IP nicht ersetzt wird.

Keine Request-/Response-Dumps, SMTP-Debugausgaben, vollständigen Auth-Header oder
rohen Providerfehler in UI/TUI, Audit und Logs. Rückmeldungen verwenden feste
Fehlerklassen und eine Vorgangskennung. Ansible-Secret-Aufgaben tragen `no_log`;
Shell-Tracing ist deaktiviert. Core-Dumps, unnötiges Ptrace und beschreibbare
Programmdateien werden unterbunden. UI-Status enthält keine Nachrichtenkörper,
Queue-Dumps oder Secrets. Automatisierte Tests suchen synthetische Canary-Secrets
auch bei absichtlich erzeugten Fehlern in sämtlichen Ausgaben.

## Betriebsarten und Hochverfügbarkeit

Ansible und eigenständige Verwaltung bleiben zwei exklusive Schreibhoheiten.
Die Betriebseinstellung selbst liegt außerhalb der UI. Bei Ansible-Hoheit ist
die UI schreibgeschützt; im eigenständigen Modus darf nur der getrennte Dienst
eine geprüfte Revision aktivieren. Der Webserver ist optional abschaltbar.
Ein Wechsel der Hoheit benötigt Export, Abgleich und Sicherung. Getrennte Dateien
für Kontoprofile sind möglich; die gesamte Revision wird zusammen validiert und
atomisch aktiviert.

**Staging-Abgrenzung:** Der folgende Mechanismus mit unveränderlichen Policy-Revisionen
und Hold beschreibt den Kandidaten `3978c9340ab04614d2d62551ea9575e44472f296`,
nicht den Main-Stand `d820fecb9f7941f6ae38165868e4c7d9dffb269f`.
Im Ansible-Modus gehört die Kontorichtlinie zur selben
unveränderlichen Revision. Broker und Versand lösen `policy/current` je Vorgang einmal
auf und lesen beide Dateien daraus. Der Eingang erhält weiterhin nur die vom Broker
veröffentlichte Konfiguration ohne Kontorichtlinie. Bis zur Bestätigung aller drei
Dienste sperrt `runtime/hold` Annahme und Versand. Es gibt keinen bidirektionalen Dateisync mit letzter-Schreiber-gewinnt.

Macvlan nutzt das vorhandene richtige LAN/VLAN-Interface. Parent-Interface, Netz,
Knotenadressen und VIP sind Betreiberparameter. Keepalived verschiebt die VIP;
es repliziert weder Queue noch Secrets. Reines VRRP auf zwei Hosts ist nicht
split-brain-sicher. Quorum/Fencing benötigen einen eigenständigen Entwurf und
einen dritten unabhängigen Ausfallbereich. Kurze Ausfälle werden mit SMTP-Retry
abgefangen. Nach DATA bestätigte Mails bleiben in der jeweiligen Queue; nach
einem dauerhaften Verlust des Queue-Datenträgers ist ohne zusätzliche Redundanz
kein verlustfreier Betrieb zugesichert. Unklare SMTP-Bestätigungen können Duplikate
erzeugen. Es gibt keine Zusage für genau-einmal-Zustellung oder 0,5 Sekunden Failover.

## Risiken und erforderliche Nachweise

| Szenario | Begrenzung | Verbleibendes Risiko / Abnahme |
| --- | --- | --- |
| UI vollständig übernommen | Eigener UID, keine Secret-Mounts, kein Executor, feste Jobs und Kontobindungen | Frisch eingegebene Secrets und zulässige Aktionen bleiben angreifbar. Ansible-Betrieb hält auch die Eingabe außerhalb der UI. |
| Konfigurations-/Command-Injection | Strikte Datentypen, feste Pfade, unveränderbarer Ansible-Code, kein freies Jinja/CLI | Parser-, Symlink-, Race- und abgelehnte Jobfälle mit realen getrennten UIDs nachweisen |
| Secret-Abfluss an fremden SMTP-Server | Feste Bindung aus Endpoint, Identität und Secret; Egress-Allowlist | Negative Exfiltrationstests erforderlich; nur maskierte Eingabe oder Log-Redaktion genügt nicht |
| Ausgehender Worker übernommen | Nur benötigte Kontosecrets, scoped Providerrechte, getrennte Kontoworker wo nötig | Aktuell erlaubtes Postfach bleibt missbrauchbar; Limits und Rotation erforderlich |
| Runner übernommen | Nur festgelegte Aufgaben, begrenzte Ziele, vorhandene Secret-Bordmittel | Runner ist privilegierte Vertrauensgrenze; uneingeschränkte Root-SSH-Rechte würden betroffene Hosts einschließen |
| Host-Root/Container-Runtime übernommen | Host-Härtung, minimale Mounts, kein UI-Docker-Socket | Keine absolute Secret-Isolation gegenüber Host-Root; eigener Schadensfall |
| Netztrennung/Knotenausfall | Lokale dauerhafte Queues, Healthchecks, konservativer Rückwechsel | VRRP-Split-Brain und nicht replizierte Queue bleiben ohne zusätzliche Maßnahmen offen |
| Fehler/Crash/Debug | Feste Fehlermeldungen, keine Dumps, `no_log`, Canary-Tests | Transitive Bibliotheken, Proxylogs und Betriebsverfahren müssen in die Prüfung einbezogen werden |

## Prüfstand

Docker-Piloten haben die Prozess- und Mount-Trennung, die Standalone-Rotation
mit Testwerten, die Ansible-Schreibsperre, Queue-Wiederherstellung und die
VIP-Übernahme nach einer Ingress-Pause bestätigt. Die Messung vom Client ergab
im ersten Durchlauf 5,8 Sekunden zwischen erfolgreichen STARTTLS-Prüfungen.
Die Mailqueues bleiben lokal. Live-OAuth, ein Netzpartitionstest und die
Umstellung bestehender Clients sind getrennte Schritte.
