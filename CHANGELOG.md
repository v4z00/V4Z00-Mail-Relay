# Changelog / Änderungsverlauf

## s0.2.4 – 2026-12-04 – Continuous integration

CI tests Ubuntu and Debian 12/13 and builds both Docker images. No migration
is required. / CI prüft Ubuntu und Debian 12/13 und baut beide Docker-Images.
Eine Migration ist nicht nötig.

## 0.2.3 – SSH-signed releases

Reissue the current controller add-on with an SSH-signed release tag.

## 0.2.2 — 2026-11-27 — Work in Progress

Pilot / Pilotbetrieb: Keepalived VIP moved to the standby after ingress pause.
The first STARTTLS probe gap was 5.8 seconds. / Die VIP wechselte nach einer
Ingress-Pause. Die erste gemessene STARTTLS-Lücke lag bei 5,8 Sekunden.

English: The optional standalone provisioner accepts a new credential once.
Saved values stay in native files, with no API readback. Activate the draft to
switch credentials. Existing standalone stacks need the updated directory
permissions and the `standalone` Compose profile. Ansible mode stays read-only.
Images set read permissions for application files from private controller
checkouts. The Compose fix removes a duplicate `WEB_READ_ONLY` key.

Deutsch: Der optionale Standalone-Dienst nimmt neue Zugangsdaten einmalig an.
Gespeicherte Werte bleiben in nativen Dateien und sind per API nicht lesbar.
Der Wechsel erfolgt beim Aktivieren des Entwurfs. Bestehende Standalone-Stacks
benötigen die neuen Verzeichnisrechte und das Compose-Profil `standalone`.
Die Ansible-Oberfläche bleibt schreibgeschützt. Images setzen die nötigen
Leserechte auf Programmdateien aus privaten Controller-Quellen. Compose enthält
`WEB_READ_ONLY` pro Dienst nur einmal.

## 0.2.1 — 2026-11-27 — Work in Progress

English: Exclude secrets and runtime data from the Keepalived build context too.
Existing container images remain at their current application versions. No migration needed.

Deutsch: Auch der Keepalived-Build schließt Secrets und Laufzeitdaten aus dem Build-Kontext aus.
Die Anwendungsimages behalten ihre bisherigen Versionsnummern. Keine Migration nötig.

## 0.2.0 — 2026-11-27 — Work in Progress

English: Initial public development preview. Docker relay with separated UI,
activation broker, mandatory STARTTLS ingress, persistent Postfix queue and
SMTP/OAuth egress. English/German UI and documentation. Optional SHA-verified
Ansible controller add-on; installation only installs source and help, not containers.
One real SMTP delivery and queue restart were verified. Live OAuth authorization
and VIP/failover acceptance remain open. No production release or public image.

Deutsch: Erste öffentliche Entwicklungsvorschau. Docker-Relay mit getrennter UI,
Aktivierungsbroker, verpflichtendem STARTTLS-Eingang, dauerhafter Postfix-Queue und
SMTP-/OAuth-Versand. UI und Dokumentation Englisch/Deutsch. Optionales SHA-geprüftes
Controller-Add-on; der Bezug installiert nur Quellen und Hilfe, keine Container.
Echte SMTP-Zustellung und Queue-Neustart geprüft. OAuth-Rechte und VIP/Failover
noch nicht abgenommen. Keine Produktivfreigabe und kein öffentliches Image.
