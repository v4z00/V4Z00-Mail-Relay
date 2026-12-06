[English](README.md) | [Deutsch](README.de.md)

# V4Z00 Mail Relay

[![CI (staging)](https://github.com/v4z00/V4Z00-Mail-Relay/actions/workflows/ci.yml/badge.svg?branch=staging)](https://github.com/v4z00/V4Z00-Mail-Relay/actions/workflows/ci.yml?query=branch%3Astaging)

> **WORK IN PROGRESS (WIP)** — Development preview; not a production release.

Receive system notifications over TLS, map source hosts to outgoing mail accounts,
and manage non-secret configuration through a web UI or Ansible.

A first Docker pilot on two hosts verified SMTP delivery and queue recovery on
2026-11-27. A later pilot verified STARTTLS through a Keepalived VIP after an
ingress failure. Live OAuth testing is still open.

Choose one configuration owner. In standalone mode, the web UI edits YAML and
can set or replace mail credentials when the optional provisioner is running.
In Ansible mode the UI is read-only. A reverse proxy and firewall handle access.

## Mandatory security rules: Assume Breach

1. **Separate identities.** The web container has no Docker socket or secret
   mount. Its Unix-socket jobs accept fixed operations and validate the peer UID.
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

- [Security architecture and risk assessment (German)](ARCHITECTURE.de.md)
- [Prototype configuration contract](app/config.py)
- [Split YAML examples](examples/mailrelay.yml) and [fixed-layout compiler](app/bundle.py)
- [Private migration export tool](tools/migration.py)
- [Ansible deployment role](ansible/deploy.yml)

The web UI and provisioner are optional.

| Service | Identity | Access |
| --- | --- | --- |
| `web` (optional) | UID 11001 | Drafts/audit; runtime and status read-only; no secrets |
| `broker` | UID 11002 | Fixed Unix-socket `activate` job + SHA-256 revision; no network/secrets |
| `relay` | UID 11003 | Mandatory STARTTLS ingress and server TLS key only |
| `queue` | Postfix master / Postfix users | Persistent named queue volume; local SMTP only |
| `egress` | UID 11004 | Operator account policy and native provider credentials only |
| `provisioner` (Standalone) | UID 11004 | Separate service, no network, writes native files |

The broker activates saved revisions after checking their account bindings.
Queue and egress listen only inside the relay network namespace. Web traffic
uses a separate bridge. Limit access with the reverse proxy and firewall.

## Docker quick start

Use a new dedicated stack directory on a Linux Docker host. Images are built
from this repository; the public source is available on GitHub; no container image or release has been published yet.
Review and adapt [docker/bootstrap-example.sh](docker/bootstrap-example.sh).
It uses non-secret SMTP environment settings to generate operator policy and an
empty host configuration. It rejects existing configuration and secret ENV values.
No client is authorized automatically.

```sh
cp examples/environment.example .env
# Edit the non-secret settings in .env and docker/bootstrap-example.sh.
sudo sh docker/bootstrap-example.sh
# Securely provision existing native files; never put password values in commands.
sudo install -o 11004 -g 11010 -m 0600 /secure/smtp-password secrets/egress/smtp_password
sudo install -o 11003 -g 11010 -m 0600 /secure/smtp.key secrets/smtp.key
sudo install -o 11003 -g 11010 -m 0600 /secure/smtp.crt secrets/smtp.crt
docker compose --profile web up -d --build --wait
```

Defaults bind web port 8080 and SMTP port 1587 to host loopback. Place the web
service behind an authenticated reverse proxy and firewall before remote access.
Set `PUBLIC_ORIGIN` to the browser-facing origin. Configure only actual proxy
source CIDRs for attribution; the proxy must overwrite `X-Remote-User` and strip
credentials/cookies before forwarding. Omit `--profile web` to omit the UI.
When disabling an already running UI, also run `docker compose stop web`.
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
`no_log: true`, `diff: false` workflow. Set `mailrelay_server_apply: true` and an explicit
`--limit` after reviewing the plan. The role prevents implicit ownership changes.
[Private migration export](tools/migration.py) creates a reviewable plan and does
not switch existing client systems. Client rollout remains guarded until accepted.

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
