🇬🇧 [English](README.md) | 🇩🇪 [Deutsch](README.de.md)

# V4Z00 Mail Relay

[![CI (staging)](https://github.com/v4z00/V4Z00-Mail-Relay/actions/workflows/ci.yml/badge.svg?branch=staging)](https://github.com/v4z00/V4Z00-Mail-Relay/actions/workflows/ci.yml?query=branch%3Astaging)

> **WORK IN PROGRESS (WIP)** — Development preview; not a production release.

`main` (0.2.6) is based on `d820fecb9f7941f6ae38165868e4c7d9dffb269f`.
Registry Compose, revision activation and rollback described below are a
separate tested staging preview at `3978c9340ab04614d2d62551ea9575e44472f296`,
not features of main (0.2.6). Neither is approved for production.

## Contents

- [Security rules](#mandatory-security-rules-assume-breach)
- [Languages](#languages)
- [Design and current state](#design-and-current-state)
- [Docker quick start](#docker-quick-start)
- [Ansible and HA](#ansible-and-ha)
- [OAuth](#oauth)
- [Optional Ansible Update Checker add-on](#optional-ansible-update-checker-add-on)
- [Local tests](#local-tests)
- [License](#license)
- [Ecosystem](#ecosystem)

Installation and recovery: [INSTALL.md](INSTALL.md). Security architecture:
[ARCHITECTURE.md](ARCHITECTURE.md).

Receive system notifications over TLS, map source hosts to outgoing mail accounts,
and manage non-secret configuration through a web UI or Ansible.

A first Docker pilot on two hosts verified SMTP delivery and queue recovery on
2026-11-27. A later pilot verified STARTTLS through a Keepalived VIP after an
ingress failure. Live OAuth testing is still open.

Choose one configuration owner. In standalone mode, the web UI edits YAML and
can set or replace mail credentials when the optional provisioner is running.
In Ansible mode the UI is read-only. All admin API access requires the relay's
own admin token, including when using an authenticated proxy or host loopback.

## Mandatory security rules: Assume Breach

1. **Separate identities.** The web container has no Docker socket, SMTP/TLS
   keys or provider secret mounts. It reads only its own admin token. Its
   Unix-socket jobs accept fixed operations and validate the peer UID.
   An Ansible UI must run as `ansible-ui`, with a separate `ansible-runner` that
   accepts only allowlisted jobs. Keep SSH keys, agent sockets, Kerberos tickets
   and Vault passwords outside the UI.
2. **Use native credential files.** Use Docker Secrets or owner-only files with
   mode `0600`. Use Vault, `ssh-agent` or short-lived Kerberos tickets for Ansible.
   Skip custom credential stores and plaintext secret environment variables.
3. **Keep secrets out of outputs.** The standalone form sends a new value once
   and clears the input. No stored value goes back to the browser or into YAML,
   exports, logs, audit records or CLI arguments. The UI can see a new value while
   it is being entered. Use HTTPS for remote input and `no_log` when provisioning
   through Ansible.
4. **Bind credentials to their destination.** A new TLS endpoint or login
   identity requires a new credential. Ansible owns account policy in managed
   mode. For M365, prefer certificate authentication and limit Exchange Online
   App RBAC role `Application SMTP.SendAsApp` to the relay mailbox. Test allowed
   and denied mailboxes.

## Languages

English and German are first-class project languages. Keep `README.md` and
`README.de.md` aligned. User-interface text belongs in the matching language
catalogs under [app/static/locales/](app/static/locales/), with stable message IDs,
matching placeholders and no executable translations. English is the fallback;
users can choose their UI language without changing mail configuration.
Configuration keys, API error codes, protocol responses and job IDs remain
language-neutral. New languages use the same catalog mechanism.
The initial UI language follows the browser preference; an explicit selection
is saved locally. To add a language, register it in `locales/index.json`, provide
the complete catalog and run the key/placeholder and language-switch tests.

## Design and current state

| Path | Purpose |
| --- | --- |
| [app/](app/) | Relay, management API and configuration |
| [ansible/](ansible/) | Deployment and client automation |
| [docker/](docker/) | Container assets |
| [tools/](tools/) | Bootstrap and migration utilities |
| [tests/](tests/) | Automated checks |
| [examples/](examples/) | Example configuration |

- [Security architecture and risk assessment](ARCHITECTURE.md)
- [Prototype configuration contract](app/config.py)
- [Split YAML examples](examples/mailrelay.yml) and [fixed-layout compiler](app/bundle.py)
- [Private migration export tool](tools/migration.py)
- [Ansible deployment role](ansible/deploy.yml)

The web UI and provisioner are optional.

| Service | Identity | Access |
| --- | --- | --- |
| `web` (optional) | UID 11001 | Drafts/audit; read-only runtime, status and web admin token |
| `broker` | UID 11002 | Fixed Unix-socket `activate` job + SHA-256 revision; no network/secrets |
| `relay` | UID 11003 | Mandatory STARTTLS ingress and server TLS key only |
| `queue` | Postfix master / Postfix users | Persistent named queue volume; local SMTP only |
| `egress` | UID 11004 | Operator account policy and native provider credentials only |
| `provisioner` (Standalone) | UID 11004 | Separate service, no network, writes native files |

The broker activates saved revisions after checking their account bindings.
Queue and egress listen only inside the relay network namespace. Web traffic
uses a separate management bridge with inter-container communication disabled.
Keep the authenticated reverse proxy on the host's loopback path and apply
host firewall and, where required, web egress rules.

## Docker quick start

Main uses a local build from [compose.yml](compose.yml) on Linux with Docker
Engine 28 or later. Work only in a new dedicated checkout: the reviewed
[bootstrap example](docker/bootstrap-example.sh) changes ownership and refuses
existing configuration. Edit its non-secret settings; its `docker run -e`
values are hard-coded and do **not** come from `.env`. Never put passwords in
either file or on the command line. Before starting, securely provision the SMTP
password, TLS key and certificate and, if using the web profile, a separate
32-byte random admin token encoded as 64 lowercase hex characters.

```sh
cp examples/environment.example .env
# Review and edit .env and docker/bootstrap-example.sh for your environment.
sudo sh docker/bootstrap-example.sh
# Provision secrets/egress/smtp_password as 11004:11010 mode 0600,
# secrets/smtp.key and secrets/smtp.crt as 11003:11010 mode 0600,
# and secrets/web/admin_token as 11001:11011 mode 0600.
docker compose --profile web up -d --build --wait
docker compose --profile web ps
```

The initializer does not authorize clients. Configure approved clients and
provider bindings before testing delivery. Inspect logs without exposing
credentials or message data. See [INSTALL.md](INSTALL.md).

### Separate staging registry preview

The following is a **staging preview**, not the main installation path. Check out
`3978c9340ab04614d2d62551ea9575e44472f296` in a separate directory before
using its files. Use Linux (x86-64), Docker Engine 28 or later, and Compose 2.24.4 or later.
The [GHCR package](https://github.com/v4z00/V4Z00-Mail-Relay/pkgs/container/v4z00-mail-relay)
is a **WIP** preview. All four images for tested staging pin `sha-3978c9340ab0`
were pulled anonymously; recheck all four digests before use. Copy [docker-compose.yml](https://github.com/v4z00/V4Z00-Mail-Relay/blob/3978c9340ab04614d2d62551ea9575e44472f296/docker-compose.yml)
and [.env.example](https://github.com/v4z00/V4Z00-Mail-Relay/blob/3978c9340ab04614d2d62551ea9575e44472f296/.env.example) into a new dedicated directory. From the pinned checkout:

```sh
cp .env.example .env
# Set MAIL_RELAY_IMAGE_TAG=sha-3978c9340ab0 in .env after digest verification.
docker compose -f docker-compose.yml --profile web pull
```

Follow [INSTALL.md](INSTALL.md) to bootstrap policy, install native credentials and
start the services. It also covers copying the files without Git, HA, pinning and
rollback, and the optional local-build overlay (no Docker Hub dependency).

The web port always publishes to `127.0.0.1`; `WEB_PORT` selects the port
(default 8080). SMTP defaults to loopback port 1587. For remote web access,
use an authenticated HTTPS reverse proxy and firewall. Set `PUBLIC_ORIGIN` to
the browser-facing origin. Use a proxy authentication scheme independent of the
relay admin token. Forward the client's `X-Mailrelay-Admin-Token` header;
never add it at the proxy or log it. Strip proxy authentication headers and
cookies before forwarding unless independently required. For audit attribution,
configure only actual proxy source CIDRs in `TRUSTED_PROXY_CIDRS` and overwrite
`X-Remote-User` with the authenticated proxy identity. This header grants no access.

Generate a distinct random 32-byte value in your password manager or secret
management workflow and encode it as 64 lowercase hexadecimal characters
(an optional final newline is accepted). Store it in the owner-only file shown
in `secrets/web/admin_token` as described in [INSTALL.md](INSTALL.md). Existing stacks need a root-owned `secrets/web` directory (mode `0711`)
before enabling the updated web service. Replace the token file atomically for
rotation; requests using the old value then fail. Omit `--profile web` to omit the UI.

Enter the token in the UI after the proxy login. The UI holds it in tab memory
until locking or reload. API clients supply the token header for reads, including
status and exports, and mutations. Mutations still require the configured Origin
and JSON. Only the login shell, static assets and minimal `/health` probe are
public over the app listener. The container healthcheck separately validates the
token file. Missing or invalid token configuration keeps the API closed.
When disabling an already running main UI, also run `docker compose --profile web stop web`.
Use `WEB_READ_ONLY=true` for standalone read-only viewing;
`MANAGEMENT_MODE=ansible` enforces read-only behavior in both API and broker.

For standalone account editing, start the optional service:

```sh
docker compose --profile web --profile standalone up -d --build --wait
```

Open **Delivery profiles**, edit or add an account, then save and activate the YAML
draft. Leave the credential field empty to keep the stored value for an unchanged
endpoint and login. M365 PEM and Google authorized-user JSON can be supplied as
native files. Rotate by entering a fresh value and activating the resulting draft.
Keep using `--profile web` alone if credentials are provisioned outside the UI.
By default the files are disk-backed. For memory-backed storage, provision a
separate tmpfs and plan for credential recovery after a restart.

Existing standalone setups need the `account-ipc` directory and the policy owner
configured by the updated Ansible role. Ansible-owned setups use only the web
profile. Their credentials remain operator-provisioned.

## Ansible and HA

The [deployment role](ansible/roles/mailrelay_server/) accepts `mailrelay_server_configuration`
and `mailrelay_server_accounts` without secret values. Provision TLS files for UID 11003
and outbound native files for UID 11004 separately through a protected Ansible
`no_log: true`, `diff: false` workflow. When web is enabled, pre-provision
the admin token file for UID 11001 as above; the role checks its metadata without
reading it. Set `mailrelay_server_apply: true` and an explicit
`--limit` after reviewing the plan. The role prevents implicit ownership changes.
[Private migration export](tools/migration.py) creates a reviewable plan and does
not switch existing client systems. Client rollout remains guarded until accepted.

### Activation and rollback

This subsection describes staging candidate
`3978c9340ab04614d2d62551ea9575e44472f296`, not main (0.2.6).

In Ansible mode the mail configuration and the account policy form one immutable
revision below `policy/revisions/`. The role validates exactly this pair in the new
image, without network or credentials. It then pauses SMTP, switches the
`policy/current` reference and waits until broker, ingress and egress report the new
revision. Clients can see temporary `451` replies or connection failures and should retry.
The Keepalived probe excludes a held node; the internal start probe remains available.
Queued mail stays on its original node.
Invalid input leaves the active revision unchanged. If the containers do not become
healthy or the run is interrupted, the same or the next run returns to the last
confirmed files, images and revision. The queue volume is kept. An unfinished
activation keeps SMTP on hold until then, including after a host reboot.

Applying the role recreates the project containers even when the revision has not
changed. Before removing a profile, changing a delivery account or tightening an existing
sender or recipient policy, drain the queue on that node. An upgrade with unchanged
delivery bindings keeps the queue. Preserve the existing Compose project name, so it
still points at the same queue volume. The role saves running image IDs for rollback. Each HA node activates separately. If the
previous release can no longer start, correct the cause or set
`mailrelay_server_abandon_rollback: true` for one run to repair forward. The check
covers schema and bindings; it does not test the provider login.

Standalone setups receive the supplied pair only on first installation. Later runs
keep the account policy, draft, active YAML and account versions. Change them in the
UI or in the files; changed `mailrelay_server_accounts` values are not applied.

### Delivery reports with a null SMTP sender

The following delivery-report behavior describes the same staging candidate;
do not assume it applies to main (0.2.6).

Ingress still requires an authorized source and TLS. It preserves `MAIL FROM:<>`
and writes the source's configured route after removing client-supplied route
headers. Postfix can also generate a delivery report without that route header.

For a null sender, egress only uses an active account whose sender allowlist
contains the exact SMTP envelope recipient (the original allowed sender).
Exactly one active account must match, before applying its recipient allowlist.
An empty recipient list adds no restriction; an existing list must contain the
address. If the route header is present, it must appear once and name that same
account. Message headers cannot establish account ownership. Missing policy,
missing or ambiguous ownership, a conflicting route or a denied recipient
defers the message with `451`. Egress keeps `MAIL FROM:<>` when sending to the
provider. The default profile and existing checks still apply to ordinary mail
without a route. Existing queue and provider restrictions still apply.

### Message size

The following size-limit behavior describes the staging candidate.

Clients may send up to 10 MiB, as announced by `SIZE`. After the header rewrite the
relay accepts up to 10.25 MiB for the local queue, whose own limit is 11 MiB. Larger
messages are rejected with `552 5.3.4` before queueing. Egress compares the final
message with the size the provider announces under TLS and reports an excess as a
permanent error without sending `DATA`. Without such an announcement, local
acceptance does not guarantee delivery.

The [Macvlan/Keepalived overlay](compose.macvlan.yml) requires an existing network,
free node addresses, VIP and operator VRRP configuration. Automated HA deployment
requires Ansible ownership so both nodes have one configuration source. Standalone
web edits and queues stay on their own node. In the pilot, the standby took over
when the active ingress was paused. The first run measured 5.8 seconds between
successful STARTTLS probes at the old and new nodes. Network partitions remain
untested. VRRP has no quorum or fencing.

## OAuth

M365 uses the official MSAL client-credentials flow. A native PEM key in
`secret_file` plus `certificate_thumbprint` selects certificate authentication;
without the thumbprint the file supplies an app secret. Prefer the certificate.
Use Exchange App RBAC `Application SMTP.SendAsApp` scoped to the relay mailbox,
with both permitted and denied mailbox tests. Additional broad Entra grants are
additive and must not undermine the restriction.
See [Microsoft SMTP App RBAC onboarding](https://learn.microsoft.com/en-us/exchange/client-developer/legacy-protocols/smtp-app-rbac-onboarding)
and [MSAL credentials](https://learn.microsoft.com/en-us/entra/msal/python/advanced/client-credentials).
Google uses its official authorized-user credential fields and the fixed Google
token endpoint. Tokens stay in worker memory. OAuth is covered by mock regression
tests; neither provider has been accepted in a live tenant for this pilot.

## Optional Ansible Update Checker add-on

The public source repository is [v4z00/V4Z00-Mail-Relay](https://github.com/v4z00/V4Z00-Mail-Relay).
On an add-on-capable controller (Allgm 0.8.1 or later), add these two lines to
the existing local `versions.txt`; retain every existing row and the empty token field:

```text
# addon=MailRelay
MailRelay|0.0.0|https://github.com/v4z00/V4Z00-Mail-Relay.git|
```

Preview and review the complete registered-module update before applying it:

```sh
bin/control update-check --remote
bin/control update-check --apply
bin/control module-versions
bin/control mail-relay --help
```

The add-on contract and SHA-256 manifest install source under
`playbooks/services/mailrelay` and the separate `mail-relay` help command.
Downloading/updating this add-on does not start containers, import secrets,
send messages or switch existing clients. Deployment remains an explicit,
limited Ansible run. `main` and `staging` are both WIP; no production acceptance
is implied by registering the module. Existing registered modules participate in
the same update transaction, so review their proposed changes too.

## Local tests

Use an isolated Python environment. Do not supply production credentials.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q
node --test tests/i18n.test.cjs
```

In the separate staging checkout, Compose combinations can be rendered without
starting a container (`python3 tests/compose_matrix.py docker compose`).
The candidate's CI also runs the role, a
rollback and size-limit messages against real containers on a disposable runner.

SMTP tests bind temporary loopback ports. Provider authentication is simulated.
Ansible syntax can be checked independently:

```sh
ansible-playbook -i localhost, ansible/deploy.yml --syntax-check
ansible-playbook -i localhost, ansible/clients.yml --syntax-check
ansible-playbook -i localhost, ansible/migrate.yml --syntax-check
```

Production installation and client migration remain separate later steps. No existing Ansible repository is bundled into this application.

## License

Released under the [MIT License](LICENSE).

## Ecosystem

| Project | Purpose |
|---|---|
| [Ansible-Allgm](https://github.com/v4z00/Ansible-Allgm/blob/main/README.md) | Controller, inventory and signed updates |
| [Ansible-Homelab](https://github.com/v4z00/Ansible-Homelab/blob/main/README.md) | Additional infrastructure roles for the controller |
| [Ansible-TUI](https://github.com/v4z00/Ansible-TUI/blob/main/README.md) | Terminal interface, catalog and jobs |
| [Ansible-SSS](https://github.com/v4z00/Ansible-SSS/blob/main/README.md) | Secret sharing as a separate project or add-on |
| [Windows-Core-DC](https://github.com/v4z00/Windows-Core-DC/blob/main/README.md) | PowerShell tools for domain controllers |
| [V4Z00-Mail-Relay](README.md) | SMTP relay with Postfix and Compose (WIP) |
