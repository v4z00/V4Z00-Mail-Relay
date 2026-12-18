# Changelog / Änderungsverlauf

## 0.2.8 — 2026-12-18

The controller can verify the add-on through its regular Stable update.
The public environment template is now `env.example` and the CI publisher
is `ci/publish-ghcr.sh`. Both are repository-only. Existing `.env` files and
relay deployments need no changes.

Der Controller kann das Add-on über sein reguläres Stable-Update prüfen.
Die öffentliche Umgebungsvorlage heißt jetzt `env.example`, das CI-Skript
liegt unter `ci/publish-ghcr.sh`. Beide bleiben im Repository. Bestehende
`.env`-Dateien und Relay-Installationen brauchen keine Anpassung.

## 0.2.7 — 2026-12-18

The stable add-on includes revision-based activation and rollback, stricter
queue safeguards, and null-sender routing for a uniquely permitted account.
The controller catalog defaults to German and retains its English translation.
The release tag triggers CI to publish versioned GHCR images. Publication does
not deploy the add-on or change running containers. The provider's `550`
response when delivering mail with an empty SMTP envelope sender remains under
investigation.

Das Stable-Add-on enthält revisionsbasierte Aktivierung mit Rückweg, strengere
Queue-Schutzprüfungen und Routing für leere SMTP-Umschlagabsender bei eindeutig
berechtigtem Konto. Der Controller-Katalog verwendet Deutsch als Standard und
behält die englische Übersetzung. Der Release-Tag startet die Veröffentlichung
versionierter GHCR-Images durch CI. Dabei werden weder das Add-on ausgerollt
noch laufende Container geändert. Die Provider-Antwort `550` bei der Zustellung
mit leerem SMTP-Umschlagabsender wird weiter untersucht.

## Unreleased / Staging – 2026-12-17

- Activation refuses an untracked `policy/current` or an inconsistent confirmed
  revision before changing the stack. The role checks this before preparing
  deployment files; the activation lock protects a second check. Restore a
  verified matching journal and policy through an approved recovery before
  retrying. Legacy stacks without `policy/current` still use normal adoption.
- Die Rolle stoppt bei einem nicht erfassten `policy/current` oder einer
  inkonsistenten bestätigten Revision vor Änderungen am Stack. Die Aktivierung
  wiederholt die Prüfung unter dem Lock. Vor erneutem Apply einen geprüften,
  passenden Journal- und Regelstand über einen freigegebenen Rückweg herstellen.
  Legacy ohne `policy/current` bleibt regulär übernehmbar.

## Unreleased / Staging – 2026-12-16

- Egress reports fixed deferral categories, including sender denied after
  missing-route default selection, without logging addresses, payloads or
  credentials. The original SMTP sender policy and retry response are kept.
  Postfix rejects new local `sendmail`/`postdrop` submissions; submit over
  the authorized Ingress instead. Existing queued mail needs a separate
  operator decision if its origin cannot be verified.
- The WIP GHCR pipeline smoke-tests and publishes worker, queue, web and
  Keepalived with commit pins. See [INSTALL.md](INSTALL.md) for registry
  Compose, tag pinning, rollback and the optional local build. Dockerfiles
  use the verified CI mirror digests; Ansible retains its existing activation
  path and queue volume.

- Egress meldet feste Kategorien, auch für abgewiesene Absender bei fehlender
  Route und Verwendung des Standardprofils. Absenderregeln und SMTP-Retry
  bleiben gleich; Adressen, Inhalte und Zugangsdaten fehlen in den Logs.
  Postfix sperrt neue lokale `sendmail`/`postdrop`-Einlieferungen. Vorhandene
  Nachrichten ohne belegte Herkunft erfordern eine separate Betreiberentscheidung.
- GHCR-WIP-Pipeline für alle vier Images nach Smoke-Tests; geprüfte
  Spiegel-Digests gelten auch für lokale Builds. [INSTALL.md](INSTALL.md)
  beschreibt Compose, Pin, Rückweg und lokalen Build. Ansible-Aktivierung und
  Queue-Volume bleiben erhalten.

## s0.2.7 – 2026-12-16

Ansible deployments now validate and activate mail configuration and account policy
as one revision. SMTP pauses with a temporary `451` until all services confirm it; a
failed or interrupted run returns to the last confirmed release and keeps the queue.
Messages that grow beyond the queue limit, or exceed the size announced by the
provider, are rejected permanently instead of being retried. The pilot checks its
once marker in the pilot directory and restarts egress only after stopping it itself.

Update: Deploy through the Ansible role. In Ansible mode the new images do not start
with the previous file layout alone; the role adopts it as the first rollback release.
Plan for recreated containers. Standalone runs no longer overwrite the account policy
with `mailrelay_server_accounts`.

Ansible-Deployments prüfen und aktivieren Mailkonfiguration und Kontorichtlinie jetzt
als gemeinsame Revision. SMTP pausiert mit einem vorübergehenden `451`, bis alle Dienste
sie bestätigen. Ein fehlgeschlagener oder abgebrochener Lauf kehrt zum zuletzt
bestätigten Stand zurück und behält die Queue. Nachrichten über der Queue-Grenze oder
der vom Provider angekündigten Größe werden dauerhaft abgewiesen statt wiederholt. Der
Pilot prüft seinen Einmalmarker im Pilotverzeichnis und startet den Versand nur neu,
wenn er ihn selbst angehalten hat.

Update: Über die Ansible-Rolle ausrollen. Im Ansible-Modus starten die neuen Images
nicht allein mit der bisherigen Dateiablage; die Rolle übernimmt sie als ersten
Rückfallstand. Neu erstellte Container einplanen. Standalone-Läufe überschreiben die
Kontorichtlinie nicht mehr mit `mailrelay_server_accounts`.

**Staging follow-up (review H1–H3, M1–M3):** Deployments stage each run separately,
check the running image IDs and restore them without moving shared image tags.
Changes to delivery accounts or restrictions require an empty queue. Unchanged
bindings keep queued mail. The VIP health probe respects the SMTP hold. Postfix
receives DATA only after accepting all recipients; the pilot verifies the original
egress container before sending and restoring it.

**Staging-Nachtrag (Review H1–H3, M1–M3):** Jeder Lauf erhält eigene Release-Dateien.
Der Rückweg prüft und nutzt die laufenden Image-IDs ohne gemeinsame Tags umzuhängen.
Geänderte Versandkonten oder engere Freigaben erfordern eine leere Queue. Bei
unveränderter Bindung bleibt die Queue erhalten. Die VIP-Prüfung beachtet den
SMTP-Hold. Postfix erhält DATA erst nach Annahme aller Empfänger; der Pilot prüft
vor Versand und Rückgabe die Identität des ursprünglichen Egress-Containers.

**Staging controller catalog:** The staging command uses the German catalog title as
the default metadata title and retains its English translation. No deployment
steps are required.

**Staging-Controller-Katalog:** Der Staging-Befehl verwendet den deutschen Katalogtitel
als Standardtitel in den Metadaten und behält die englische Übersetzung bei.
Es sind keine Deployment-Schritte nötig.

**Queued delivery reports:** Egress preserves the SMTP null sender and uses an
account only when its active sender policy uniquely matches the envelope recipient.
The recipient allowlist and any explicit route must also match. Ineligible reports
stay deferred; the default profile is not used for delivery reports with a null sender.
Use the regular image update; no queue migration or flush is needed.

**Rückläufer in der Queue:** Der Versand erhält den leeren SMTP-Absender und
verwendet ein Konto nur, wenn dessen aktive Absenderfreigabe eindeutig zum
Umschlagempfänger passt. Empfängerfreigabe und explizite Route müssen ebenfalls
passen. Nicht freigegebene Rückläufer bleiben zurückgestellt; für Rückläufer mit
leerem Absender greift das Standardprofil nicht. Reguläres Image-Update; keine
Queue-Migration und kein Queue-Flush nötig.

**CI:** Debian checks and Docker builds use digest-pinned mirrors of the same
base images to avoid Docker Hub rate limits. Production Dockerfiles are unchanged.

**CI:** Debian-Prüfungen und Docker-Builds nutzen per Digest fixierte Spiegel
derselben Basis-Images, um Docker-Hub-Limits zu vermeiden. Die produktiven
Dockerfiles bleiben unverändert.

## 0.2.6 – 2026-12-16

The web API now requires a relay-specific admin token for reads and mutations,
including on loopback and in read-only mode. The web port publishes only to host
loopback on a dedicated management bridge. Provision `secrets/web/admin_token`
before enabling web and configure the authenticated proxy to forward the token header.

Die Web-API erfordert jetzt ein eigenes Relay-Admin-Token für Lese- und
Schreibzugriffe, auch über Loopback und im Lesemodus. Der Web-Port wird über eine
eigene Management-Bridge ausschließlich an Host-Loopback veröffentlicht. Vor dem
Aktivieren der Weboberfläche `secrets/web/admin_token` bereitstellen und den
authentifizierenden Proxy für die Weitergabe des Token-Headers konfigurieren.

## 0.2.5 – 2026-12-06

Distribute the project under MIT and enforce repository lint and formatting in CI.

Veröffentlicht das Projekt unter MIT und prüft Ruff-Regeln und Formatierung in CI.

## 2026-12-06 – Documentation / Dokumentation

Mail Relay is now distributed under the MIT license.

Mail Relay steht jetzt unter der MIT-Lizenz.

## 2026-12-06 – CI and dependencies / CI und Abhängigkeiten

CI checks repository Ruff settings and formatting. Weekly grouped dependency updates target staging.

CI prüft die Ruff-Regeln des Repositories und die Formatierung. Wöchentlich gruppierte Abhängigkeitsupdates zielen auf staging.

## 0.2.4 – 2026-12-04 – Continuous integration

CI tests Ubuntu and Debian 12/13 and builds both Docker images. No migration
is required. / CI prüft Ubuntu und Debian 12/13 und baut beide Docker-Images.
Eine Migration ist nicht nötig.

### Inventory and pilot fixes / Inventar- und Pilotkorrekturen

English. Server role inventory variables now use `mailrelay_server_`. The
corresponding `mailrelay_` names are deprecated and still work as fallbacks.
Use the new names for new inventory entries. Existing inventories can migrate
gradually. The pilot queue check now propagates errors from either side of the
pipe. Credential retirement and queue counting log generic debug messages on
failure. Ruff checks the project's import, exception and YAML loading rules.

Deutsch. Inventarvariablen der Serverrolle beginnen jetzt mit `mailrelay_server_`.
Die entsprechenden Namen mit `mailrelay_` sind veraltet und funktionieren als
Fallback weiter. Neue Inventareinträge sollen das neue Präfix verwenden.
Bestehende Inventare können schrittweise umgestellt werden. Die Pilotprüfung
meldet Fehler auf beiden Seiten der Pipe. Fehler beim Ausmustern von Zugangsdaten
oder Zählen von Queue-Einträgen werden ohne sensible Details auf Debug-Level
protokolliert. Ruff prüft die Projektregeln für Imports, Exceptions und YAML-Loader.

The renamed inventory variables share these suffixes. / Die umbenannten
Inventarvariablen haben diese gemeinsamen Suffixe.

- `root`, `source_dir`, `management_mode`, `apply`, `configuration`, `accounts`
- `web_enabled`, `web_read_only`, `public_origin`, `web_bind`, `web_port`, `smtp_bind`, `smtp_port`, `trusted_proxies`
- `node_id`, `ha_enabled`, `macvlan_network`, `node_ip`, `peer_ip`, `vip`, `vrrp_id`, `vrrp_priority`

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
