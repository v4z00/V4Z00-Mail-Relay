🇬🇧 [English](INSTALL.md) | 🇩🇪 [Deutsch](INSTALL.de.md)

# Install V4Z00 Mail Relay

[Back to README](README.md)

**WIP:** main (0.2.6) is based on `d820fecb9f7941f6ae38165868e4c7d9dffb269f`.
The registry procedure describes the separate tested staging preview
`3978c9340ab04614d2d62551ea9575e44472f296`; check it out separately before
using its Compose files. Neither version is approved for production.

## Contents

- [Main: local build](#main-local-build)
- [Staging registry preview](#staging-registry-preview)
- [Copy Compose and `.env`](#copy-compose-and-env)
- [Initialize a new standalone stack](#initialize-a-new-standalone-stack)
- [HA, update and rollback](#ha-update-and-rollback)
- [Optional local build](#optional-local-build)
- [Diagnose a deferred queue entry](#diagnose-a-deferred-queue-entry)

> **WORK IN PROGRESS (WIP)** — Development preview.

Use Linux x86-64, Docker Engine 28+, and Docker Compose 2.24.4+. The
[GHCR package](https://github.com/v4z00/V4Z00-Mail-Relay/pkgs/container/v4z00-mail-relay)
provided four images for the tested `sha-3978c9340ab0` staging set in successful
anonymous pulls. Recheck all four digests before use. The Compose defaults
bind SMTP and web to loopback. Review the [security rules](README.md#mandatory-security-rules-assume-breach)
before making either listener remotely reachable.

## Main: local build

Use Linux with Docker Engine 28 or later and a new dedicated checkout. Review
[compose.yml](compose.yml) and [docker/bootstrap-example.sh](docker/bootstrap-example.sh).
The bootstrap changes ownership and refuses existing configuration. Edit its
non-secret settings: the script passes hard-coded `docker run -e` values and
does not read these settings from `.env`. Never put secrets in environment
variables or command arguments. Provision the native files before starting.

```sh
cp examples/environment.example .env
# Review and edit .env and docker/bootstrap-example.sh.
sudo sh docker/bootstrap-example.sh
# Provision secrets/egress/smtp_password as 11004:11010 mode 0600,
# secrets/smtp.key and secrets/smtp.crt as 11003:11010 mode 0600,
# and secrets/web/admin_token as 11001:11011 mode 0600.
docker compose --profile web up -d --build --wait
docker compose --profile web ps
```

The separate admin token is 32 random bytes encoded as 64 lowercase hex
characters. The initializer authorizes no clients. Configure approved clients
and provider bindings before testing delivery. SMTP and web bind to loopback by
default; remote access requires an authenticated HTTPS proxy and firewall,
and the proxy does not replace the admin token. See the [README](README.md).

## Staging registry preview

The remaining registry procedures use the separate staging checkout, not main.

## Copy Compose and `.env`

In a new dedicated directory, copy [docker-compose.yml](https://github.com/v4z00/V4Z00-Mail-Relay/blob/3978c9340ab04614d2d62551ea9575e44472f296/docker-compose.yml) and
[.env.example](https://github.com/v4z00/V4Z00-Mail-Relay/blob/3978c9340ab04614d2d62551ea9575e44472f296/.env.example), or download them directly:

```sh
ref=3978c9340ab04614d2d62551ea9575e44472f296
raw="https://raw.githubusercontent.com/v4z00/V4Z00-Mail-Relay/$ref"
curl -fsSL "$raw/docker-compose.yml" -o docker-compose.yml
curl -fsSL "$raw/.env.example" -o .env.example
cp .env.example .env
```

Edit `.env`: set `MAIL_RELAY_IMAGE_TAG=sha-3978c9340ab0` and configure the
non-secret SMTP/provider and TLS hostname settings for your site. Only this
staging pin is established here; do not assume other tags are available. One tag
selects the whole set: the worker tag has no prefix; the companion image tags
use `queue-`, `web-` or `keepalived-` before the same value. The CI publish
summary lists the tested SHA tags and their digests.

`sha-3978c9340ab0` is a tested staging candidate, not a claim that it has
been published to `main` or approved for production. Verify availability and
the four matching image digests independently before use.

### Non-secret staging settings

The staging `.env.example` contains these 17 settings. Values in `.env` must
not contain passwords or private keys; the password setting is a file path.
The eight bootstrap settings are consumed only when initializing a new stack.

| Variable | Meaning |
|---|---|
| `MAIL_RELAY_IMAGE_TAG` | Shared tag suffix for the image set; default `staging` moves. |
| `MANAGEMENT_MODE` | Configuration ownership: `standalone` or `ansible`. |
| `WEB_READ_ONLY` | Disables standalone web writes when true; Ansible mode is always read-only. |
| `PUBLIC_ORIGIN` | Exact browser-facing origin, default `http://127.0.0.1:8080`. |
| `WEB_PORT` | Host loopback web port, default `8080`. |
| `TRUSTED_PROXY_CIDRS` | Proxy source CIDRs trusted for audit identity, empty by default. |
| `SMTP_BIND` | Host SMTP bind address, loopback by default. |
| `SMTP_PORT_PUBLISH` | Published SMTP port, default `1587`. |
| `NODE_ID` | Node identifier for status, default `relay-a`. |
| `RELAY_HOSTNAME` | Bootstrap relay hostname. |
| `SMTP_HOST` | Bootstrap upstream SMTP hostname. |
| `SMTP_PORT` | Bootstrap upstream SMTP port. |
| `SMTP_SECURITY` | Bootstrap transport mode, example `starttls`. |
| `SMTP_USERNAME` | Bootstrap upstream login identity. |
| `SMTP_PASSWORD_FILE` | Path inside the container to the native password file, not its contents. |
| `MAIL_FROM` | Bootstrap sender address. |
| `ALLOWED_NETWORKS` | Bootstrap network input; initialization still does not authorize clients. |

Two additional commented HA settings, `RELAY_NODE_IP` and
`RELAY_MACVLAN_NETWORK`, identify the node address and existing external
macvlan network. They are required by the HA overlay.

```sh
docker compose -f docker-compose.yml --profile web config --quiet
docker compose -f docker-compose.yml --profile web pull
```

No `docker login` is needed for a public package. Skip `--profile web` if you
do not want the UI. To validate a single tag independently, for example:

```sh
docker pull ghcr.io/v4z00/v4z00-mail-relay:sha-3978c9340ab0
```

## Initialize a new standalone stack

The one-time initializer prepares directory permissions, account policy and an
empty set of client rules. It refuses to overwrite an existing stack. This
command runs as the Docker operator: it changes ownership of the current
directory and its stack subdirectories; use it only in the dedicated directory.
Keep secret values out of `.env`.

```sh
worker_image=$(docker compose -f docker-compose.yml config --images broker)
docker run --rm --pull never --user 0:0 --network none --env-file .env \
  --volume "$PWD:/bootstrap" "$worker_image" python -m tools.bootstrap

sudo install -o 11004 -g 11010 -m 0600 /secure/smtp-password secrets/egress/smtp_password
sudo install -o 11003 -g 11010 -m 0600 /secure/smtp.key secrets/smtp.key
sudo install -o 11003 -g 11010 -m 0600 /secure/smtp.crt secrets/smtp.crt
# Web profile only; use a distinct 32-byte value encoded as lowercase hex.
sudo install -o 11001 -g 11011 -m 0600 /secure/relay-admin-token secrets/web/admin_token

docker compose -f docker-compose.yml --profile web up -d --pull never --no-build --wait
docker compose -f docker-compose.yml --profile web ps
```

Replace `/secure/...` with paths to your protected native files. Enabling
account editing requires `--profile web --profile standalone` with
`MANAGEMENT_MODE=standalone`. Authorize individual clients through the
operator policy and the supported draft/activation flow. The initializer does
not authorize a client. For Ansible-owned installations, use the
[Ansible role](README.md#ansible-and-ha), whose existing source build,
activation and rollback path still owns its Compose files and policy.

## HA, update and rollback

For registry-based HA, add [docker-compose.ha.yml](https://github.com/v4z00/V4Z00-Mail-Relay/blob/3978c9340ab04614d2d62551ea9575e44472f296/docker-compose.ha.yml) with
`-f docker-compose.ha.yml` after `-f docker-compose.yml` on **every** Compose
command. Provide an existing external macvlan network, a unique
`RELAY_NODE_IP` and `NODE_ID` per node, and a reviewed per-node `keepalived.conf`
based on [the example](examples/keepalived.conf). This replaces the published
SMTP port with the VIP path. Each node retains its own queue.
The example uses `nopreempt`: a recovered higher-priority node does not
automatically take the VIP back. VRRP has neither quorum nor fencing; plan
separately for a network partition.

1. For an existing stack, preserve the project name (`-p` if originally set),
   file/overlay order, profiles, and current owner. Record the working tag,
   image digests, configuration and policy; verify the recovery procedure for
   the node's persistent Postfix spool before changing an image or policy.
2. With the new pin in `.env`, run `config --quiet`, `pull`, and, at the approved
   change time, `up -d --pull never --no-build --wait`, as shown above. Confirm
   local health, the actual SMTP/STARTTLS endpoint and delivery independently.
   In HA, update and verify one node at a time.
3. If needed, restore the previous tested pin and matching Compose/configuration
   and policy. Pull the set if it is not already local and run the same `up`
   and checks. Preserve the existing queue attachment and never use `down -v`
   for an image rollback. A tag change does not restore policy or queue state.

## Optional local build

Use a checkout of the desired commit. The pinned bases use the same verified
public mirrors as CI. To build in a standalone checkout:

```sh
docker compose -f docker-compose.yml -f docker-compose.build.yml --profile web build broker queue web
docker compose -f docker-compose.yml -f docker-compose.build.yml --profile web up -d --pull never --no-build --wait
```

For first-time initialization, obtain the local worker reference with
`docker compose -f docker-compose.yml -f docker-compose.build.yml config --images broker`
and use that reference in the bootstrap command above. For an existing local
HA build, retain the original form:
`docker compose -f compose.yml -f compose.hostdata.yml -f compose.macvlan.yml` with
its existing profiles, project name and settings. Do not mix the two HA overlays.

## Diagnose a deferred queue entry

Check the stored SMTP envelope sender first. Postfix may display
`MAILER-DAEMON` in queue output for an empty envelope sender; that display
alone does not establish a non-null sender. A locally generated delivery
report can have an empty sender (`<>` on SMTP) and no route header.
Egress accepts it for delivery only if exactly one active account allows the
envelope recipient as an original sender, and that account also permits the
recipient. If present, the route must name the same account. Logs distinguish
`return_account_not_unique`, `recipient_denied`, `return_route_mismatch`,
`queue_route_ambiguous` and `account_policy_unavailable`. The report retains
its empty envelope sender at the provider.

The egress log category `sender_denied_default_route` means a non-null
envelope sender failed the account allowlist after egress selected the default
profile because the queued message lacked `X-V4Z00-Route`. No provider
connection was attempted for that message. `sender_denied` means the same
check failed with a route header present. These logs contain only category names.

Keep the investigation on the node under operator access. Correlate a
protected sample with the time and effective SMTP submission path: which
listener accepted it, which policy revision was active then, whether the
queue shows local pickup or SMTP handoff, and whether an identified client
was matched to the expected Ingress rule. Compare the SMTP envelope and
account allowlist locally. Report only counts and categories; queue IDs,
addresses, full headers and message contents stay in the protected session.
The absence of a route cannot identify the original source. Neither
`Received`, other message headers, nor the loopback egress connection proves
a client identity or authorizes a sender rewrite.

For new messages, submit via the documented STARTTLS ingress; it applies an
explicit sender rule only after matching the SMTP peer to an enabled host.
Postfix now denies local `sendmail`/`postdrop` submission. This cannot tell
whether existing queued mail was submitted locally, and leaves previously
accepted queue entries in place. If the origin or approved sender cannot
be verified, keep the item in the existing queue lifecycle. Any policy
change or handling of existing mail is a separate operator decision; there
is no automatic rewrite, allowlist change or resubmission.
