🇬🇧 [English](ARCHITECTURE.md) | 🇩🇪 [Deutsch](ARCHITECTURE.de.md)

# V4Z00 Mail Relay: security architecture and risk assessment

[Back to README](README.md)

## Contents

- [Trust boundaries](#trust-boundaries)
- [Ansible integration](#ansible-integration)
- [Secrets and account bindings](#secrets-and-account-bindings)
- [M365 and minimal provider permissions](#m365-and-minimal-provider-permissions)
- [Logging and reverse proxy](#logging-and-reverse-proxy)
- [Operating modes and high availability](#operating-modes-and-high-availability)
- [Risks and required evidence](#risks-and-required-evidence)
- [Verification status](#verification-status)

As of 2026-11-27 following a successful Docker pilot, the UI (11001), broker
(11002), SMTP ingress (11003), Postfix queue and egress (11004) run separately.
The broker has no network access and accepts only `activate` plus a 64-digit
hexadecimal revision from the UI UID. It checks drafts against operator-provided
account policy. The UI has no mail-secret mounts and cannot write the active
runtime file. SMTP TLS and authentication were tested with existing Ansible
credentials; one test message survived a queue restart and was confirmed by
the recipient. Live OAuth, including allowed and denied mailbox tests, and
network partition behavior remain open. The pilot demonstrated VIP takeover
and STARTTLS after pausing active ingress. Historical prototype reports are not
evidence of current operation.

The management bridge is separate from the SMTP network and blocks direct
inter-container communication on that bridge. The published web port binds only
to host loopback. Host egress rules can further restrict outbound traffic.
Reads and writes require a separate admin token even behind an authenticated
HTTPS proxy. The proxy identity header is only audit metadata. A compromised web
service can still initiate permitted configuration changes and disrupt service;
policy limits its authority but does not prevent general denial of service.
Compromise of egress affects its configured accounts. All its secrets reside in
its own tightly permissioned native file directory, not provided to other services.

## Trust boundaries

Assume the web interface is fully compromised. The attacker can execute code as
the UI user but must not thereby obtain mail passwords, private keys, OAuth
tokens, Vault passwords, SSH agents or arbitrary execution rights. Compromised
host root or container-runtime administrator is outside this UI boundary and
remains a separate major residual risk.

```mermaid
flowchart LR
    Proxy[Reverse proxy: TLS, authentication, firewall] --> UI[Mail relay UI: unprivileged UID and admin token]
    UI --> Draft[Secret-free drafts]
    UI --> IPC[Local channel: fixed job IDs and revisions]
    IPC --> Broker[Separate configuration service]
    Draft --> Broker
    Policy[Operator configuration: fixed account bindings and limits] --> Broker
    Broker --> Runtime[Validated active configuration]
    Hosts[Authorized hosts] --> Ingress[SMTP ingress: TLS server key only]
    Runtime --> Ingress
    Ingress --> Queue[Postfix: dedicated persistent queue volume]
    Queue --> Egress[Outbound worker: provider secrets only]
    Runtime --> Egress
    Secrets[Docker Secrets or tightly permissioned native files] --> Egress
    Egress --> Provider[M365, Google or SMTP provider]
```

UI, configuration service, ingress and egress use distinct UIDs and separate
mounts/PID namespaces. The UI receives no Docker socket, host networking,
provider or TLS secrets, or queue content. Its own admin token is a separate
read-only mount. `NET_ADMIN`/`NET_RAW` belong only to Keepalived. A shared
network namespace may be needed for VIP and local SMTP handoffs; this must not
share filesystem or user permissions.

## Ansible integration

An Ansible UI runs only as `ansible-ui`, execution as `ansible-runner`. They
share no group with secret-read access. Only the runner receives intended access
through Ansible Vault, `ssh-agent` or short-lived Kerberos tickets. Agent sockets
and ticket caches are not mounted into the UI process. Agent/cache path
environment variables are references and must not contain secret values.

The local channel can be a Unix socket with restrictive permissions and peer
UID checking. Messages contain only fixed job IDs, strictly checked revisions
and, if needed, fixed target aliases. Example jobs are
`validate-mailrelay-config` and `activate-mailrelay-config`. The runner maps
these internally to fixed trusted playbooks.

Free shell commands, playbook paths, `--extra-vars`, arbitrary inventory or
limit expressions, plugins, callback paths and UI-supplied process environments
are forbidden. Playbooks, roles, collections, `ansible.cfg` and inventories
are outside the UI's writable area. A playbook allowlist alone is ineffective
if the UI can also modify executable Ansible code.

Untrusted data is strictly typed before Ansible handoff and must contain no
executable Jinja expressions. YAML tags, free includes and path traversal are
excluded. A compromised UI user must not create symlink/TOCTOU shortcuts into
the runner: inputs are read from fixed paths without following symlinks,
copied into the private runner area and checked again against the requested revision.

## Secrets and account bindings

In Ansible mode the UI is read-only. Operators provision credentials through
Ansible or protected files. In standalone mode an optional service can receive
new credentials over a Unix socket. It has no network and knows only fixed
jobs to write and query account metadata. There is no credential-read job.
The form clears its input after the attempt. An already compromised UI can
capture a value while it is being entered.

There is no invented secret file format or credential database. Private keys
use native PEM, Google credentials the official library format. Classic SMTP
passwords are allowed only in tightly permissioned native files. The existing
SQLite draft contains change metadata, not credentials.

Deployment secrets are assigned individually per service; the UI receives
none of those assignments. Secret values remain forbidden in ENV, `.env`,
Dockerfiles, build arguments, URL query strings, CLI arguments and configuration
YAML. Non-secret settings and `_FILE` references are allowed.

**Docker distinction:** Linux Swarm secrets are presented to authorized services
in an in-memory filesystem and Docker manages their encrypted Raft store.
Ordinary Compose `file:` secrets are bind mounts and are not automatically
RAM-only. Without Swarm, use explicitly permitted native files outside the
project with correct ownership and mode 0600, or deliberately provision
RAM-backed storage. Consider swap when RAM-only storage is required. Do not
claim a RAM guarantee that Compose does not provide. Host UID/GID/mode must
be correct; Compose does not reliably remap file-backed bind mounts using
secret attributes. See [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/),
[Swarm secrets](https://docs.docker.com/engine/swarm/secrets/) and the
[Compose specification](https://docs.docker.com/reference/compose-file/container-spec/).

### Protection against indirect secret exfiltration

An attacker-controlled UI could attempt to enter a foreign SMTP endpoint and
send an existing secret there as a password. An operator-protected binding
prevents this: account reference, destination host/port, TLS identity,
authentication method, login identity and secret assignment are fixed together.
The UI cannot specify arbitrary file paths, token endpoints or CA/TLS exceptions.

In Ansible mode the operator also sets source networks, senders and recipients.
In standalone mode the UI can change these settings. The broker activates only
unchanged account versions confirmed by the provisioner. Changing destination
or login identity requires a new secret. Activation of a replacement disables
the previous reference. A superseded UI-created file is removed; operator files
remain the operator's responsibility.

## M365 and minimal provider permissions

Prefer client credentials with a certificate through MSAL. Only the outbound
worker gets the private key; tokens remain in its memory. Additional accounts
use separate bindings and, where isolation is needed, separate worker/secret
assignments. One worker with access to all accounts does not isolate those
accounts' blast radii.

Microsoft documents the scoped `Application SMTP.SendAsApp` role for SMTP.
Limit the resource scope to the specific relay mailbox or explicitly approved
mailboxes. The SMTP RBAC path needs no additional unrestricted Entra claims;
parallel grants must not bypass the limit. Test actual access with both an
allowed mailbox and one outside scope. The existence of an RBAC assignment
alone does not prove effective restriction.
[SMTP App RBAC](https://learn.microsoft.com/en-us/exchange/client-developer/legacy-protocols/smtp-app-rbac-onboarding),
[additive permissions and verification](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac),
[MSAL certificate authentication](https://learn.microsoft.com/en-us/entra/msal/python/advanced/client-credentials).

Assess Google SMTP OAuth separately: the documented SMTP scope
`https://mail.google.com/` grants broad mail access, not an M365 send-only role.
A dedicated test mailbox is preferable for a pilot. A later Gmail API
integration using `gmail.send` would be a separate, more narrowly privileged
delivery method; it has not been implemented.
[Google SMTP OAuth](https://developers.google.com/workspace/gmail/imap/xoauth2-protocol),
[Gmail API scopes](https://developers.google.com/workspace/gmail/api/auth/scopes).

## Logging and reverse proxy

The reverse proxy handles authentication and TLS and strips authentication
headers and unnecessary auth cookies before forwarding to the UI. Only
explicitly trusted proxy addresses may supply a verified user attribution as
metadata. SMTP goes directly to the VIP so the source IP is not replaced.

Do not expose request/response dumps, SMTP debug output, complete authorization
headers or raw provider errors in UI/TUI, audit or logs. Responses use fixed
error classes and a correlation ID. Ansible secret tasks use `no_log`; shell
tracing is disabled. Core dumps, unnecessary ptrace and writable program files
are prevented. UI status contains no message bodies, queue dumps or secrets.
Automated tests search all outputs for synthetic canary secrets, including
deliberately generated errors.

## Operating modes and high availability

Ansible and standalone management are mutually exclusive configuration owners.
The mode setting itself is outside the UI. Under Ansible ownership the UI is
read-only; in standalone mode only the separate service may activate a validated
revision. The web server is optional. Changing ownership requires export,
comparison and backup. Separate account-profile files are possible; the
entire revision is validated together and activated atomically.

**Staging distinction:** the following immutable policy-revision and hold
mechanism describes candidate `3978c9340ab04614d2d62551ea9575e44472f296`;
do not assume it exists in main `d820fecb9f7941f6ae38165868e4c7d9dffb269f`.
In Ansible mode account policy belongs to the same immutable revision. Broker
and egress resolve `policy/current` once per operation and read both files from
it. Ingress receives only the configuration published by the broker, without
account policy. Until all three services confirm, `runtime/hold` blocks
acceptance and delivery. There is no bidirectional last-writer-wins file sync.

Macvlan uses the existing correct LAN/VLAN interface. Parent interface, network,
node addresses and VIP are operator parameters. Keepalived moves the VIP; it
replicates neither queue nor secrets. Plain VRRP on two hosts is not split-brain
safe. Quorum/fencing require a separate design and a third independent failure
domain. SMTP retry covers brief outages. Mail accepted after DATA remains in
the respective queue; permanent loss of the queue disk has no lossless
guarantee without extra redundancy. Unclear SMTP acknowledgments can produce
duplicates. There is no exactly-once or 0.5-second failover guarantee.

## Risks and required evidence

| Scenario | Mitigation | Residual risk / acceptance |
| --- | --- | --- |
| UI fully compromised | Own UID, no secret mounts or executor, fixed jobs and account bindings | Newly entered secrets and permitted actions remain exposed. Ansible operation keeps entry outside the UI. |
| Configuration/command injection | Strict types, fixed paths, immutable Ansible code, no free Jinja/CLI | Demonstrate parser, symlink, race and rejected-job cases with real separated UIDs. |
| Secret exfiltration to foreign SMTP server | Fixed endpoint, identity and secret binding; egress allowlist | Negative exfiltration tests required; masking or log redaction alone is insufficient. |
| Outbound worker compromised | Only needed account secrets, scoped provider permissions, separate account workers where needed | Currently permitted mailbox remains usable; limits and rotation needed. |
| Runner compromised | Fixed jobs, restricted targets, existing secret mechanisms | Runner is a privileged boundary; unrestricted root SSH would include affected hosts. |
| Host root/container runtime compromised | Host hardening, minimal mounts, no UI Docker socket | No absolute secret isolation against host root; separate incident. |
| Network partition/node failure | Local persistent queues, health checks, conservative failback | VRRP split brain and non-replicated queues remain open without further measures. |
| Error/crash/debug | Fixed errors, no dumps, `no_log`, canary tests | Include transitive libraries, proxy logs and operating procedures in verification. |

## Verification status

Docker pilots confirmed process and mount separation, standalone rotation with
test values, Ansible write protection, queue recovery and VIP takeover after an
ingress pause. In the first client measurement, 5.8 seconds elapsed between
successful STARTTLS probes. Mail queues remain local. Live OAuth, network
partition testing and migration of existing clients are separate future steps.
