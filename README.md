[English](README.md) | [Deutsch](README.de.md)

# V4Z00 Mail Relay

> **WORK IN PROGRESS (WIP)** — Development preview; not a production release.

Receive system notifications over TLS, map source hosts to outgoing mail accounts,
and manage non-secret configuration through a web UI or Ansible.

**Docker pilot verified on two hosts on 2026-11-27.** One authorized SMTP
message survived a Postfix queue restart and was received. This is a working
pilot, with production acceptance, live OAuth authorization and VIP failover still open.

The stack uses Postfix queues, separate SMTP ingress and egress workers,
optional Keepalived/Macvlan, multiple provider accounts, and exactly one source of
configuration authority. Ansible ownership makes the web UI read-only; standalone
operation can disable the web service entirely. Authentication belongs to the
reverse proxy and firewall. There are no internal user accounts.

The web process must never receive provider secrets, private keys, agent sockets,
or arbitrary execution privileges. New accounts are provisioned outside the UI
using Docker Secrets or protected native credential files. The UI selects only
operator-provisioned account bindings. Secret values in environment variables and
custom credential stores are forbidden.

## Mandatory security rules: Assume Breach

Treat a fully compromised UI as the starting point. These rules apply to every
implementation, deployment and future extension:

1. **Separate processes and identities.** An Ansible UI runs as unprivileged
   `ansible-ui`; execution runs separately as `ansible-runner`. The UI cannot read
   SSH keys, agent sockets, keytabs, ticket caches or Vault password files. A local
   channel accepts only allowlisted playbook/job names. The runner resolves fixed
   paths and targets from operator-owned code. No free shell commands, parameters,
   paths, plugins or UI-writable execution configuration are accepted.
2. **No custom credential store or plaintext secret ENV.** Never implement a
   credential database or custom secret format. Use Ansible Vault, `ssh-agent`
   and short-lived Kerberos tickets on the host. Mail workers receive only their
   required Docker Secrets or native key/credential files with mode `0600` and
   correct ownership. The UI has no secret mounts, uploads or secret input fields.
   Only non-secret settings and file references may be environment variables.
   Swarm mounts Linux secrets in memory; Compose file secrets are bind mounts,
   so RAM-only storage must be provisioned explicitly where required.
3. **No secret disclosure.** Passwords, private keys, tokens and complete
   authentication headers must not appear in UI/TUI, errors, logs, audit records,
   dumps or CLI arguments. Expose only approved status fields, expiry, error codes
   and optional public certificate fingerprints. Use `no_log` for sensitive
   Ansible tasks and verify failure paths with synthetic canary secrets.
4. **Limit the impact of a breach.** Bind each account to approved endpoints,
   TLS identities, sender addresses and source networks outside UI control.
   Prefer M365 Client Credentials with a certificate and Exchange Online App RBAC
   role `Application SMTP.SendAsApp` scoped to the relay mailbox. Check both
   permitted and denied mailbox access and exclude additional tenant-wide grants.

Reverse-proxy/firewall access control supplements these boundaries. It does not
replace process isolation. Actual UID/mount boundaries and malicious IPC rejection were checked in Docker.
Provider permissions and the HA environment still need separate acceptance. See the [full security design](ARCHITECTURE.de.md).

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

The stack contains five services, built from three Dockerfile targets:

| Service | Identity | Access |
| --- | --- | --- |
| `web` (optional) | UID 11001 | Drafts/audit; runtime and status read-only; no secrets |
| `broker` | UID 11002 | Fixed Unix-socket `activate` job + SHA-256 revision; no network/secrets |
| `relay` | UID 11003 | Mandatory STARTTLS ingress and server TLS key only |
| `queue` | Postfix master / Postfix users | Persistent named queue volume; local SMTP only |
| `egress` | UID 11004 | Operator account policy and native provider credentials only |

The broker checks Linux peer credentials, bounded messages, safe draft files,
revision hashes and fixed account bindings. UI-controlled SMTP endpoints,
identities, secret assignments, source ranges or senders cannot expand the
operator policy. No Ansible execution is exposed through the web service.
The UI has its own bridge network; the queue and outbound listener share only
the ingress network namespace and listen on loopback. The bridge does not provide
an outbound Internet firewall for a compromised UI; use host egress controls if required.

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

Add allowed hosts and sender mappings in the UI, save the draft and activate it.
Account endpoints and credentials are operator-owned; host rules may only narrow
`policy/accounts.yml`. Additional SMTP/OAuth accounts require provisioning their
native files and account bindings outside the UI, followed by a reviewed broker/
egress restart. Never place confidential files in source control or image builds.
The native-file option is disk-backed; use an explicitly provisioned tmpfs or
Swarm secrets if RAM-only storage is required.

## Ansible and HA

The [deployment role](ansible/roles/mailrelay_server/) accepts `mailrelay_configuration`
and `mailrelay_accounts` without secret values. Provision TLS files for UID 11003
and outbound native files for UID 11004 separately through a protected Ansible
`no_log: true`, `diff: false` workflow. Set `mailrelay_apply: true` and an explicit
`--limit` after reviewing the plan. The role prevents implicit ownership changes.
[Private migration export](tools/migration.py) creates a reviewable plan and does
not switch existing client systems. Client rollout remains guarded until accepted.

The [Macvlan/Keepalived overlay](compose.macvlan.yml) requires an existing network,
free node addresses, VIP and operator VRRP configuration. Automated HA deployment
requires Ansible ownership so both nodes have one configuration source. Standalone
web edits are not replicated. VRRP has no quorum/fencing; it cannot prevent split
brain during a network partition. Queues are local to each node. No subsecond
failover or zero-loss/deduplication guarantee is claimed. VIP behavior has not yet
been tested in the target LAN.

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
